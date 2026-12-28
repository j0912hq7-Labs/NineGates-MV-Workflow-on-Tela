"""Verify a frame-exact edit plan (`story.json` or v7.0 `edit.json`) against locked local media.

Does not create media. Exposes `compile_cuts(d, track, maxsamples)` (100% compatible with
`selftest.py`), `validate_edit_plan(...)` (Appendix F.5), and `main(argv=None) -> int`.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping

TOOLS = Path(__file__).resolve().parent
QC_LIB = TOOLS.parent / 'qc' / 'lib312'
for _p in (str(TOOLS), str(QC_LIB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lmv import (  # noqa: E402
    AUDIO_STYLES,
    ROOT,
    asset,
    checked,
    project_file,
    read,
    require,
    resolve_project_dir,
    sha,
    stream,
    validate_audio_prompt_style,
)
import film as fm  # noqa: E402
import shots  # noqa: E402
import state_db  # noqa: E402

VALID_CUT_REASONS: tuple[str, ...] = (
    '动作中切',
    '舞句切',
    '换气切',
    '鼓回来切',
    '匹配剪',
    '视线切',
)

FORBIDDEN_SINGING_TRANSITIONS: frozenset[str] = frozenset(
    {'dissolve', 'fade', 'xfade', 'crossfade', '叠化'}
)

VALID_LAYER_ALPHAS: frozenset[str] = frozenset({'straight', 'premultiplied'})
VALID_LAYER_DOMAINS: frozenset[str] = frozenset({'linear', 'display'})
VALID_LAYER_BLENDS: frozenset[str] = frozenset({'over', 'light'})
VALID_LAYER_STAGES: frozenset[str] = frozenset({'composite', 'graphics'})
MAX_DESIGNED_TRANSITION_TYPES = 3
DEAD_HANDLE_LUMA_DIFF_FLOOR = 0.15


def compile_cuts(d, track, maxsamples):
    require(
        d['status'] == 'design_only' and d['fps'] == track['fps'] == 24 and d['master_hz'] == 48000,
        '格式与时钟不一致',
    )
    cursor = d['from_frame']
    require(0 <= cursor < d['until_frame'] <= cursor + 240, '单条片长不合规')
    rows = []
    for row in d['shots']:
        a, b = row['range']
        n = row['render']
        name = row['id']
        require(name not in [t['id'] for t in rows], '镜头 ID 重复')
        require(a == cursor and 0 < b - a <= n and 39 <= n <= 226 and (n - 5) % 17 == 0, '空隙、重叠或无效帧数')
        require((a + n) * 2000 <= maxsamples, '素材不足以覆盖把手')
        require(track['segments'][name] == {'start': a, 'frames': n}, '音轨分段与分镜冲突')
        require(all(row[k].strip() for k in ['lens', 'action', 'meaning', 'check', 'ref']), '缺少镜头设计')
        rows.append(
            dict(
                id=name,
                start=a,
                stop=b,
                render=n,
                cut=b - a,
                tail=n - (b - a),
                samples=[a * 2000, b * 2000],
            )
        )
        cursor = b
    require(cursor == d['until_frame'] and rows, '剪辑长度不符')
    return rows


def _normalize_sha64(val: Any, label: str) -> str:
    s = str(val or '').strip().lower()
    require(bool(re.fullmatch(r'[0-9a-f]{64}', s)), f'{label} SHA-256 格式无效: {val!r}')
    return s


def _verify_path_or_sequence_sha256(path_spec: str, expected_sha: str, project_dir: Path, label: str, start: int = 0, frames: int | None = None) -> Path:
    """The fingerprint of a sequence is that of the frames the layer uses, worked out by the program that renders them. Two rules for it, and one list could never satisfy both."""
    exp = _normalize_sha64(expected_sha, label)
    resolved = shots.locate(path_spec, project_dir)
    if '#' in str(resolved) or '%' in resolved.name:
        import post
        actual, _, _, files = post._compute_asset_or_sequence_digest(resolved, start_frame=start, frames=frames)
        require(exp == actual, f'{label} 这一串图和剪辑表里写的指纹对不上，现在是 {actual}（从第 {start} 张起用 {frames or len(files)} 张）。换过图就把新指纹写进去')
        return files[0]
    actual = sha(resolved)
    require(actual == exp, f'{label} SHA-256 校验失败 ({resolved.name}): disk={actual[:16]} != expected={exp[:16]}')
    return resolved


def _eval_frame_map(map_points: Any, frames: int, shot_label: str) -> list[int]:
    require(
        isinstance(map_points, list) and len(map_points) >= 1,
        f'{shot_label} 缺少有效的 map 折线',
    )
    pts: list[tuple[int, int]] = []
    for pair in map_points:
        require(
            isinstance(pair, (list, tuple))
            and len(pair) == 2
            and isinstance(pair[0], int)
            and not isinstance(pair[0], bool)
            and isinstance(pair[1], int)
            and not isinstance(pair[1], bool),
            f'{shot_label} map 端点必须为整数对 [out_local, src_frame]: {pair!r}',
        )
        pts.append((int(pair[0]), int(pair[1])))

    if frames == 1:
        require(pts[0][0] == 0, f'{shot_label} 单帧 map 起点必须为 0')
        return [pts[0][1]]

    require(len(pts) >= 2, f'{shot_label} frames={frames} 的 map 至少需要首尾两个端点')
    require(pts[0][0] == 0 and pts[-1][0] == frames - 1, f'{shot_label} map 必须精确覆盖 [0, {frames - 1}]')
    for (x0, _), (x1, _) in zip(pts, pts[1:]):
        require(x1 > x0, f'{shot_label} map 输出帧坐标必须严格递增')

    deltas = [y1 - y0 for (_, y0), (_, y1) in zip(pts, pts[1:])]
    non_zero = [d for d in deltas if d != 0]
    if non_zero:
        require(
            all(d >= 0 for d in deltas) or all(d <= 0 for d in deltas),
            f'{shot_label} map 源帧方向不能在同一镜内往返折返',
        )

    mapped: list[int] = []
    seg_idx = 0
    for k in range(frames):
        while seg_idx + 1 < len(pts) - 1 and k > pts[seg_idx + 1][0]:
            seg_idx += 1
        x0, y0 = pts[seg_idx]
        x1, y1 = pts[seg_idx + 1]
        t = (k - x0) / (x1 - x0)
        src_f = int(round(y0 + t * (y1 - y0)))
        mapped.append(src_f)
    return mapped


def _detect_clip_singing(clip: Mapping[str, Any], resolved_clip: Path | None) -> bool:
    s_field = clip.get('singing')
    if isinstance(s_field, bool):
        return s_field
    if isinstance(s_field, Mapping):
        return bool(s_field.get('on', False))
    if resolved_clip is not None:
        for cand in (resolved_clip.parent / 'shot.json', resolved_clip.parent.parent / 'shot.json'):
            if cand.is_file():
                try:
                    s_doc = read(cand)
                    sing = s_doc.get('singing')
                    if isinstance(sing, bool):
                        return sing
                    if isinstance(sing, Mapping):
                        return bool(sing.get('on', False))
                except (OSError, ValueError):
                    pass
    return False


def _probe_source_frame_count(clip: Mapping[str, Any], resolved_clip: Path | None, shot_label: str) -> int | None:
    if clip.get('source_frames') is not None:
        n = int(clip['source_frames'])
        require(n > 0, f'{shot_label} source_frames 必须 > 0')
        return n
    if resolved_clip is not None and resolved_clip.is_file():
        s = stream(resolved_clip, 'video')
        if s.get('nb_frames') and str(s['nb_frames']).isdigit():
            return int(s['nb_frames'])
        if s.get('duration'):
            return max(1, int(round(float(s['duration']) * 24)))
    if resolved_clip is not None:
        shot_json = resolved_clip.parent / 'shot.json'
        if shot_json.is_file():
            s_doc = read(shot_json)
            gen_f = (s_doc.get('time') or {}).get('gen_frames')
            if gen_f is not None:
                return int(gen_f)
    return None


def _ingest_dead_block(blk: Mapping[str, Any], dead: set[int], src_total: int | None) -> None:
    eff_total = src_total
    if eff_total is None and blk.get('frame_count') is not None:
        eff_total = int(blk['frame_count'])
    for f in blk.get('dead_frames') or ():
        dead.add(int(f))
    for f in blk.get('duplicate_frames') or ():
        dead.add(int(f))
    dh = int(blk.get('dead_head_frames', 0) or 0)
    for idx in range(max(0, dh)):
        dead.add(idx)
    dt = int(blk.get('dead_tail_frames', 0) or 0)
    if eff_total is not None and dt > 0:
        for idx in range(max(0, eff_total - dt), eff_total):
            dead.add(idx)
    for span in blk.get('frozen_mid_spans') or ():
        if isinstance(span, (list, tuple)) and len(span) == 2:
            for idx in range(int(span[0]), int(span[1]) + 1):
                dead.add(idx)
        elif isinstance(span, Mapping) and 'start' in span and 'end' in span:
            for idx in range(int(span['start']), int(span['end']) + 1):
                dead.add(idx)


def _collect_dead_frames_meta(clip: Mapping[str, Any], resolved_clip: Path | None, src_total: int | None) -> set[int]:
    """Collect dead/frozen/duplicate frame indices from clip inline metadata AND `gates.json` (including nested `motion_activity`)."""
    dead: set[int] = set()
    _ingest_dead_block(clip, dead, src_total)
    if isinstance(clip.get('motion_activity'), Mapping):
        _ingest_dead_block(clip['motion_activity'], dead, src_total)

    if resolved_clip is not None:
        gates_json = resolved_clip.parent / 'gates.json'
        if gates_json.is_file():
            try:
                g_doc = read(gates_json)
                if isinstance(g_doc, Mapping):
                    _ingest_dead_block(g_doc, dead, src_total)
                    if isinstance(g_doc.get('motion_activity'), Mapping):
                        _ingest_dead_block(g_doc['motion_activity'], dead, src_total)
            except (OSError, ValueError):
                pass
    return dead


def _verify_video_handle_not_frozen(
    video_path: Path,
    frame_indices: list[int],
    shot_label: str,
) -> None:
    """Decode adjacent handle frames via OpenCV and verify none are dead/frozen duplicates."""
    ordered = sorted(set(frame_indices))
    if not video_path.is_file() or len(ordered) < 2:
        return
    try:
        import cv2
        import numpy as np
    except ImportError:
        return

    lo = ordered[0]
    hi = ordered[-1]
    cap = cv2.VideoCapture(str(video_path), cv2.CAP_FFMPEG)
    if not cap.isOpened():
        return
    grays: dict[int, Any] = {}
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, lo)
        for idx in range(lo, hi + 1):
            ok, bgr = cap.read()
            require(ok and bgr is not None, f'{shot_label} 转场把手帧 {idx} 解码失败')
            grays[idx] = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype('float32')
    finally:
        cap.release()

    for a_f, b_f in zip(frame_indices, frame_indices[1:]):
        if a_f in grays and b_f in grays:
            mad = float(np.mean(np.abs(grays[b_f] - grays[a_f])))
            require(
                mad >= DEAD_HANDLE_LUMA_DIFF_FLOOR,
                f'{shot_label} 转场把手存在静止死帧/重复帧 (源帧 {a_f}->{b_f} 平均亮度差={mad:.4f} < {DEAD_HANDLE_LUMA_DIFF_FLOOR})',
            )


def _infer_version_from_source(clip: Mapping[str, Any]) -> str | None:
    if clip.get('version') is not None:
        return str(clip['version'])
    src = str(clip.get('source', '')).replace('\\', '/')
    m = re.search(r'/(v\d+)/', src)
    return m.group(1) if m else None


def validate_edit_plan(
    edit_path: str | Path,
    *,
    project_dir: str | Path | None = None,
    final: bool = False,
    allow_excerpt: bool = False,
) -> dict[str, Any]:
    """Validate a v7.0 `edit.json` file against Appendix F.5, Section 7.2–7.4, and Section 15.6 gates."""
    ep = Path(edit_path).resolve()
    require(ep.is_file(), f'edit.json 不存在: {ep}')
    edit = read(ep)
    require(isinstance(edit, dict), 'edit.json 顶层必须为 JSON 对象')

    if project_dir is not None:
        proj_dir = resolve_project_dir(project_dir)
    elif ep.parent.name == 'edit' and (
        (ep.parent.parent / 'state.db').exists()
        or ep.parent.parent.parent == (ROOT / 'projects')
        or ep.parent.parent.is_relative_to(ROOT / 'var/cache')
    ):
        proj_dir = resolve_project_dir(ep.parent.parent)
    else:
        proj_dir = next((p for p in ep.parents if (p / 'state.db').is_file()), None)
        require(proj_dir, '看不出这份剪辑表是哪部片子的，加上 --project 名字')
        proj_dir = resolve_project_dir(proj_dir)

    require(edit.get('fps') == 24 and edit.get('sample_rate') == 48000, 'edit.json 必须锁定 24 fps 与 48000 Hz')
    size = edit.get('size')
    require(
        isinstance(size, list)
        and len(size) == 2
        and all(isinstance(x, int) and x > 0 and x % 2 == 0 for x in size),
        f'画面尺寸无效: {size!r}',
    )

    tail_frames = int(edit.get('tail_frames', 0))
    require(tail_frames >= 0, 'tail_frames 不能为负数')
    song_blk = edit.get('song')
    require(isinstance(song_blk, Mapping), '缺少 song 字段')
    samples = int(song_blk['samples'])
    require(samples > 0, '歌曲总采样数必须 > 0')
    expected_total = fm.song_frames(samples) + tail_frames
    total_frames = int(edit['total_frames'])
    require(
        total_frames == expected_total,
        f'total_frames 写的是 {total_frames}，应该是 {expected_total}：歌 {samples} 个采样，每 2000 个一帧，除不尽进一'
        + (f'，再加片尾 {tail_frames} 帧' if tail_frames else ''),
    )

    song_path = _verify_path_or_sequence_sha256(
        str(song_blk['file']), str(song_blk['sha256']), proj_dir, 'song.file'
    )
    s_au = stream(song_path, 'audio')
    require(
        int(s_au['sample_rate']) == 48000 and int(s_au['channels']) == 2,
        f'歌曲母带必须为 48kHz 双声道: {song_path}',
    )
    if s_au.get('duration_ts') is not None:
        require(
            int(s_au['duration_ts']) == samples,
            f"歌曲采样数与磁盘文件不符: edit.json={samples} != disk={s_au['duration_ts']}",
        )

    clips = edit.get('clips')
    require(isinstance(clips, list) and len(clips) > 0, 'edit.json clips 不能为空')

    is_excerpt = bool(allow_excerpt or edit.get('excerpt', False) or ('from_frame' in edit or 'until_frame' in edit))
    start_bound = int(edit.get('from_frame', clips[0]['out_frame'] if is_excerpt else 0))
    end_bound = int(edit.get('until_frame', (clips[-1]['out_frame'] + clips[-1]['frames']) if is_excerpt else total_frames - tail_frames))  # after the song the picture is black: post draws it
    require(0 <= start_bound < end_bound <= total_frames, f'时间线范围越界 [{start_bound}, {end_bound}) vs total={total_frames}')
    if final:
        require(
            not is_excerpt and start_bound == 0 and end_bound == total_frames - tail_frames,
            f'正式剪辑 (--final) 必须无空洞铺满整首：第 0 到 {total_frames - tail_frames} 帧',
        )

    cursor = start_bound
    parsed_clips: list[dict[str, Any]] = []
    designed_transition_types: set[str] = set()

    for idx, clip in enumerate(clips):
        require(isinstance(clip, Mapping), f'clip[{idx}] 必须为对象')
        shot = str(clip.get('shot', '')).strip()
        require(bool(shot), f'clip[{idx}] 缺少 shot 镜号')
        label = f'clip[{idx}]({shot})'

        raw_source_str = str(clip.get('source', '')).strip()
        require(
            Path(raw_source_str).name.lower() != 'master.mp4',
            f'E_FORBIDDEN_MASTER_MP4: {label} 严禁使用已二次压缩的 4:2:0 master.mp4 作为剪辑源，必须使用 yuv444p candidate.mp4 (Section 7.1)',
        )

        out_f = int(clip['out_frame'])
        n_f = int(clip['frames'])
        require(n_f > 0 and n_f <= 240, f'{label} 单镜帧数必须在 1..240 范围内，当前={n_f}')
        require(out_f >= 0 and out_f + n_f <= total_frames, f'{label} 区间 [{out_f}, {out_f + n_f}) 超出总帧数 {total_frames}')
        require(
            out_f == cursor,
            f'时间线在 {label} 处存在空洞或重叠: 期望起点 {cursor}，实际 out_frame={out_f}',
        )

        reason = clip.get('cut_reason')
        if idx == 0 and out_f == 0 and reason in (None, ''):
            pass
        else:
            require(
                reason in VALID_CUT_REASONS,
                f'{label} cut_reason={reason!r} 非法；必须属于 7.3 六种切点理由 {list(VALID_CUT_REASONS)}',
            )

        clip_path = _verify_path_or_sequence_sha256(
            raw_source_str, str(clip['sha256']), proj_dir, f'{label}.source'
        )
        require(
            clip_path.name.lower() != 'master.mp4',
            f'E_FORBIDDEN_MASTER_MP4: {label} 严禁引用 master.mp4 ({clip_path})',
        )
        src_total = _probe_source_frame_count(clip, clip_path, label)
        if clip_path.suffix.lower() in ('.mp4', '.mov', '.mkv') and clip_path.is_file():
            picture = stream(clip_path, 'video')
            seen = [int(picture.get('width') or 0), int(picture.get('height') or 0)]
            require(not all(seen) or not fm.turned(seen, size), f'{label} 是{"竖" if seen[1] > seen[0] else "横"}的（{seen[0]}×{seen[1]}），剪辑表的 size 写的是 {size}，会裁掉大半个画面。size 改成 {size[::-1]}')
        mapped = _eval_frame_map(clip.get('map'), n_f, label)
        require(min(mapped) >= 0, f'{label} map 源帧号不能 < 0 (min={min(mapped)})')
        if src_total is not None:
            require(
                max(mapped) < src_total,
                f'{label} map 源帧越界: max={max(mapped)} >= source_frames={src_total}',
            )

        is_singing = _detect_clip_singing(clip, clip_path)
        if is_singing:
            src0 = mapped[0]
            require(
                mapped == [src0 + k for k in range(n_f)],
                f'{label} 为对口型镜头，严禁变速、定格或倒放（map 必须严格 1:1 递增）',
            )

        tr = clip.get('transition_out') or {'type': 'cut'}
        require(isinstance(tr, Mapping) and tr.get('type'), f'{label} transition_out 缺少 type')
        tr_type = str(tr['type']).strip()
        tr_frames = int(tr.get('frames', 0) or 0)
        if tr_type != 'cut':
            designed_transition_types.add(tr_type)
            require(
                tr_frames >= 2 and tr_frames % 2 == 0,
                f'{label} 带时长转场 ({tr_type}) frames={tr_frames} 必须为 >=2 的偶数帧 (前后各 N/2)',
            )
        else:
            require(tr_frames == 0, f'{label} 硬切 (cut) 不能设置转场帧数 frames={tr_frames}')

        if is_singing and tr_type.lower() in FORBIDDEN_SINGING_TRANSITIONS:
            raise ValueError(f'{label} 对口型镜头严禁使用叠化转场 ({tr_type})')

        dead_meta = _collect_dead_frames_meta(clip, clip_path, src_total)
        active_dead = sorted(set(mapped) & dead_meta)
        require(not active_dead, f'{label} 正片区间使用了已标记的死帧: {active_dead[:10]}')

        parsed_clips.append(
            {
                'index': idx,
                'shot': shot,
                'version': _infer_version_from_source(clip),
                'label': label,
                'path': clip_path,
                'sha256': str(clip['sha256']).strip().lower(),
                'out_frame': out_f,
                'frames': n_f,
                'mapped': mapped,
                'src_total': src_total,
                'is_singing': is_singing,
                'tr_type': tr_type,
                'tr_frames': tr_frames,
                'dead_meta': dead_meta,
            }
        )
        cursor = out_f + n_f

    require(
        cursor == end_bound,
        f'时间线末尾未对齐目标终点: 最后一镜结束于 {cursor} != {end_bound}',
    )
    require(
        len(designed_transition_types) <= MAX_DESIGNED_TRANSITION_TYPES,
        f'全片设计转场种类超标 ({len(designed_transition_types)} > {MAX_DESIGNED_TRANSITION_TYPES}): {sorted(designed_transition_types)}',
    )

    # Check N/2 centered transition handles between clip[i] and clip[i + 1] (respecting forward OR reversed map slope!)
    for idx, pc in enumerate(parsed_clips):
        if pc['tr_type'] == 'cut':
            continue
        require(idx + 1 < len(parsed_clips), f"{pc['label']} 为最后一镜，不能挂双镜转场 {pc['tr_type']}")
        nxt = parsed_clips[idx + 1]
        if nxt['is_singing'] and pc['tr_type'].lower() in FORBIDDEN_SINGING_TRANSITIONS:
            raise ValueError(f"{nxt['label']} 对口型镜头入口严禁使用叠化转场 ({pc['tr_type']})")

        half = pc['tr_frames'] // 2
        require(
            pc['frames'] >= half and nxt['frames'] >= half,
            f"转场 {pc['label']}->{nxt['label']} 半宽 {half} 帧超过镜头本身长度",
        )

        end_dir = -1 if (len(pc['mapped']) >= 2 and pc['mapped'][-1] < pc['mapped'][0]) else 1
        cur_end_src = pc['mapped'][-1]
        tail_handle_frames = [cur_end_src + end_dir * k for k in range(1, half + 1)]
        require(
            min(tail_handle_frames) >= 0,
            f"{pc['label']} 倒放片尾把手不足: 转场需源帧 {tail_handle_frames} (< 0)",
        )
        if pc['src_total'] is not None:
            require(
                max(tail_handle_frames) < pc['src_total'],
                f"{pc['label']} 片尾把手不足: 转场需多用源帧 {tail_handle_frames}，但源片总帧数仅 {pc['src_total']}",
            )
        dead_tail_hit = sorted(set(tail_handle_frames) & pc['dead_meta'])
        require(not dead_tail_hit, f"{pc['label']} 转场片尾把手落入死帧: {dead_tail_hit}")
        _verify_video_handle_not_frozen(
            pc['path'], [cur_end_src, *tail_handle_frames], f"{pc['label']}片尾把手"
        )

        start_dir = -1 if (len(nxt['mapped']) >= 2 and nxt['mapped'][-1] < nxt['mapped'][0]) else 1
        nxt_start_src = nxt['mapped'][0]
        head_handle_frames = [nxt_start_src - start_dir * (half - k) for k in range(half)]
        require(
            min(head_handle_frames) >= 0,
            f"{nxt['label']} 片头把手不足: 转场需多用源帧 {head_handle_frames} (< 0)",
        )
        if nxt['src_total'] is not None:
            require(
                max(head_handle_frames) < nxt['src_total'],
                f"{nxt['label']} 倒放片头把手越界: 转场需源帧 {head_handle_frames} >= {nxt['src_total']}",
            )
        dead_head_hit = sorted(set(head_handle_frames) & nxt['dead_meta'])
        require(not dead_head_hit, f"{nxt['label']} 转场片头把手落入死帧: {dead_head_hit}")
        _verify_video_handle_not_frozen(
            nxt['path'], [*head_handle_frames, nxt_start_src], f"{nxt['label']}片头把手"
        )

    # Validate compositing & graphics layers (Appendix F.5 #5)
    layers = edit.get('layers') or []
    require(isinstance(layers, list), 'layers 必须为数组')
    for l_idx, layer in enumerate(layers):
        require(isinstance(layer, Mapping), f'layer[{l_idx}] 必须为对象')
        llabel = f'layer[{l_idx}]'
        for req_k in ('file', 'sha256', 'out_frame', 'frames', 'alpha', 'domain', 'blend', 'stage'):
            require(req_k in layer and layer[req_k] is not None, f'{llabel} 缺少必填字段 {req_k}')
        require(layer['alpha'] in VALID_LAYER_ALPHAS, f"{llabel} alpha={layer['alpha']!r} 非法")
        require(layer['domain'] in VALID_LAYER_DOMAINS, f"{llabel} domain={layer['domain']!r} 非法")
        require(layer['blend'] in VALID_LAYER_BLENDS, f"{llabel} blend={layer['blend']!r} 非法")
        require(layer['stage'] in VALID_LAYER_STAGES, f"{llabel} stage={layer['stage']!r} 非法")
        if layer['stage'] == 'composite':
            require(layer['domain'] == 'linear', f'{llabel} composite 阶段图层必须在线性光 (linear) 中合成')
        if layer['stage'] == 'graphics':
            require(layer['domain'] == 'display', f'{llabel} graphics 阶段歌词/图形必须在显示域 (display) 中叠加')
        l_out = int(layer['out_frame'])
        l_n = int(layer['frames'])
        require(0 <= l_out and l_n > 0 and l_out + l_n <= total_frames, f'{llabel} 时间区间越界')
        _verify_path_or_sequence_sha256(str(layer['file']), str(layer['sha256']), proj_dir, f'{llabel}.file', int(layer['source_in']), l_n)

    grade = edit.get('grade')
    if isinstance(grade, Mapping) and grade.get('lut'):
        require(
            grade.get('lut_input') == 'display',
            f"3D LUT 必须吃显示值 (lut_input='display')，拒绝 {grade.get('lut_input')!r} (Section 11.1)",
        )

    # BLOCKING-4: ALWAYS enforce state_db.gate('clip_to_rough_cut' when not final, 'clip_to_final_edit' when final)!
    transition_gate = 'clip_to_final_edit' if final else 'clip_to_rough_cut'
    gate_checked = 0
    for pc in parsed_clips:
        ok, reasons, _ = state_db.gate(
            transition_gate,
            proj_dir,
            shot=pc['shot'],
            version=pc['version'],
            file_path=pc['path'],
            file_sha256=pc['sha256'],
        )
        require(
            ok,
            f"镜头 {pc['shot']} 未通过 {transition_gate} 放行门禁: " + '; '.join(reasons),
        )
        gate_checked += 1

    return {
        'ok': True,
        'edit_path': str(ep),
        'project_dir': str(proj_dir),
        'gate_enforced': transition_gate,
        'total_frames': total_frames,
        'tail_frames': tail_frames,
        'song_samples': samples,
        'clip_count': len(parsed_clips),
        'layer_count': len(layers),
        'designed_transitions': sorted(designed_transition_types),
        'rough_gate_checked': 0 if final else gate_checked,
        'final_gate_checked': gate_checked if final else 0,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description='核验帧精确剪辑表（默认 story.json 设计表，或 --edit 校验 edit.json）'
    )
    ap.add_argument('--edit', type=Path, default=None, help='校验 edit.json')
    ap.add_argument('--project', default=None, help='项目名；剪辑表就在片子文件夹里时可以不写')
    ap.add_argument('--final', action='store_true', help='对每个镜头执行 state_db.gate(clip_to_final_edit)')
    ap.add_argument('--excerpt', action='store_true', help='允许 edit.json 只校验连续片段子区间')
    ap.add_argument(
        '--audio-style',
        choices=list(AUDIO_STYLES),
        default='auto',
        help='3.6 口型提示词写法检查 (auto/a/b/c/legacy)',
    )
    a = ap.parse_args(argv)

    if a.edit is not None:
        report = validate_edit_plan(
            a.edit,
            project_dir=a.project,
            final=a.final,
            allow_excerpt=a.excerpt,
        )
        print(json.dumps(report, ensure_ascii=False))
        return 0

    proj_dir = resolve_project_dir(a.project)
    d = read(proj_dir / 'story.json')
    track = read(proj_dir / 'song.json')
    length = []
    for role in ('master', 'vocals'):
        s = stream(checked(track['inputs'][role]), 'audio')
        require(
            s['sample_rate'] == '48000' and s['time_base'] == '1/48000' and s['channels'] == 2,
            '音源规格不符',
        )
        length.append(int(s['duration_ts']))
    rows = compile_cuts(d, track, min(length))
    print(d['title'], '| 设计待拍，非成片')
    warned = False
    for index, row in enumerate(rows):
        asset(d['shots'][index]['ref'], True)
        text = project_file(row['id'], proj_dir).read_text('utf8')
        _, warnings = validate_audio_prompt_style(text, a.audio_style)
        if warnings and not warned:
            print(f'LMV cuts note | {warnings[0]}', file=sys.stderr)
            warned = True
        print(
            row['id'],
            f"[{row['start']},{row['stop']})",
            'render',
            row['render'],
            'use',
            row['cut'],
            'trim tail',
            row['tail'],
        )
    print('edit frames', sum(t['cut'] for t in rows), 'source samples', rows[0]['samples'][0], rows[-1]['samples'][1])
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, RuntimeError) as exc:
        print('LMV cuts stopped |', exc, file=sys.stderr)
        sys.exit(2)
