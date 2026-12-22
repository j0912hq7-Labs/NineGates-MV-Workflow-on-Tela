"""LMV / one local reference studio. Python 3.12+, Windows, stdlib. No server."""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


from contextlib import contextmanager
import argparse
import datetime
from fractions import Fraction
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import time
import wave

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

ROOT = TOOLS.parents[1]
SYS = ROOT / 'system'
MODELS = ROOT / 'assets/models/tela'
JOBS = ROOT / 'var/jobs'
PROJECT = ROOT / 'projects/DEMO-R1'

import job_proc  # noqa: E402
import state_db  # noqa: E402
import identity_eval  # noqa: E402

os.environ.update(job_proc.temp_env(ROOT))

AUDIO_STYLES = ('auto', 'a', 'b', 'c', 'legacy')

EIGHT_PARTS_ALIASES = {
    '腰和接缝': '腰和衣服接缝',
    '膝': '膝盖',
    '脚与地面': '脚与地面接触处',
}

FORBIDDEN_PROJECT_DRIVES = frozenset(site_policy.DRIVES)
PROTECTED_P_DIR_RELPATHS = (
    *site_policy.ROOT_DIRS,
    'assets/music',
    'assets/previz',
    'archive/audit',
    '.planning',
)
PROTECTED_PART_SUBSTRINGS = (
    *site_policy.PART_SUBSTRINGS_LOW,
)

ANATOMY_DEFECT_TERMS = (
    '脱出鞋',
    '脚鞋分离',
    '腿鞋融合',
    '多指',
    '六指',
    '断指',
    '少指',
    '多肢',
    '断肢',
    '穿模',
    '扭曲',
    '畸形',
    '不合格',
    '缺陷',
    '废片',
)

ACCESSORY_DEFECT_TERMS = (
    '戴反',
    '左右反',
    '镜像翻转',
    '耳垂耳钉',
    '耳垂有耳钉',
    '耳垂有钉',
    '新增耳钉',
    '多出耳钉',
    '多一颗耳钉',
    '缺银球',
    '银球缺失',
    '漏了耳',
    '漏掉耳',
    '漏耳',
    '缺耳',
    '缺银链',
    '银链缺失',
    '缺素圈',
    '素圈缺失',
    '配饰缺失',
    '配饰戴反',
    '配饰错误',
    '配饰不对',
    '配饰不符',
    '配饰错',
    '戒指跑位',
    '戒指错',
    '没戴',
    '漏戴',
)

ACCESSORY_DEFECT_RE = re.compile(
    r'(?:(?<!无)(?<!未见)(?:漏了|漏掉|漏戴|缺失|丢了|少了|没戴).{0,8}(?:耳|银球|银链|素圈|戒指|配饰))'
    r'|(?:(?:耳骨|耳钉|银球|银链|素圈|戒指|配饰).{0,6}(?:缺失|漏了|丢了|不对|不符|错误|戴反|跑位|消失))'
)

ACCESSORY_UNCHECKED_TERMS = (
    '配饰未检查',
    '配饰未查',
    '未核配饰',
    '没看配饰',
)

CLIP_APPROVAL_GATE_NAMES = set(state_db._CLIP_SELECTION_GATES)
MASTER_APPROVAL_GATE_NAMES = set(state_db._MASTER_DELIVER_GATES) | {'终版'}
_MACHINE_ONLY_CLIP_CHECKS = frozenset({'flash', 'tone', 'audio_xcorr', 'mouth_motion', 'multi_person'})

FORWARDED_TOOLS: dict[str, tuple[str, list[str] | None]] = {
    'review': ('review', None),
    'cuts': ('cuts', None),
    'lint': ('lint', None),
    'gates': ('gates', None),
    'shots': ('shots', None),
    'clean': ('clean', None),
    'learn': ('learn', None),
    'doctor': ('doctor', None),
    'sync-skills': ('sync_skills', None),
    'beats': ('beats', None),
    'align': ('align', None),
    'subs': ('subs', None),
    'mg': ('mg', None),
    'previz': ('render_shot', ['--mode', 'previz']),
    'render3d': ('render_shot', ['--mode', 'render3d']),
    'matte': ('matte', None),
    'track': ('track', None),
    'post': ('post', None),
    'deliver': ('deliver', None),
}


def require(value, message):
    if not value:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def save(path, data):
    with Path(path).open('x', encoding='utf8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write('\n')


def write_json_atomic(path, data):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'{target.name}.tmp.{os.getpid()}')
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    try:
        with tmp.open('wb') as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def checked(row, full=True):
    raw = Path(row['path'])
    p = raw if raw.is_absolute() else (ROOT / raw)
    require(p.is_file() and p.stat().st_size == row['bytes'], f'缺失或尺寸不符 {p}')
    if full:
        require(sha(p) == row['sha256'], f'文件校验失败 {p}')
    return p


def asset(k, full=False):
    return checked(DB['assets'][k], full)


# 可以没有的两样：自己训练的角色 LoRA，自己编译的带结构控制的出图引擎
OPTIONAL_ASSETS = {
    'image.id3250': '角色 LoRA',
    'sd.q21fun': '带结构控制的出图引擎（要自己编译，见 patches\\README.md）',
}


def unregistered(k):
    """登记表里的占位行：没有这一行，或字节数是 0（还没登记的角色母图、角色 LoRA）。"""
    row = DB['assets'].get(k)
    return row is None or int(row.get('bytes') or 0) == 0


def on_disk(k):
    raw = Path(DB['assets'][k]['path'])
    return (raw if raw.is_absolute() else (ROOT / raw)).is_file()


def first_run_report(character=True):
    """这个工作区还缺什么才能开工；不缺就返回空表。只看文件在不在，大小和哈希由 check、doctor 核。"""
    core = ('ffmpeg', 'ffprobe', 'tela', 'sd')
    engines = [k for k in core if k in DB['assets'] and not on_disk(k)]
    models = [
        k
        for k in DB['assets']
        if k not in core and k not in OPTIONAL_ASSETS and not k.startswith('anchor.') and not on_disk(k)
    ]
    lines = []
    if engines:
        lines.append(f'引擎和媒体工具缺 {len(engines)} 个（{"、".join(engines)}）：跑 install.cmd')
    if models:
        lines.append(f'模型缺 {len(models)} 个（{"、".join(models)}）：跑 install.cmd -Models')
    if character and unregistered('anchor.head-flat'):
        lines.append('还没登记角色母图：照 INSTALL.md 第 5 节跑 install.cmd -Character')
    return lines


class NotInstalled(Exception):
    """这个工作区还没装齐。lines 写着缺什么、该跑哪条命令。"""

    def __init__(self, lines):
        super().__init__('这个工作区还没装齐：' + '；'.join(lines))
        self.lines = list(lines)


def stop_if_not_installed(character=True):
    lack = first_run_report(character)
    if lack:
        raise NotInstalled(lack)


def inspect_media(p):
    return json.loads(
        sp.check_output(
            [asset('ffprobe'), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', p]
        )
    )


def stream(p, kind):
    streams = [s for s in inspect_media(p)['streams'] if s['codec_type'] == kind]
    require(len(streams) == 1, f'{p} 必须有且仅有一个 {kind} 流')
    return streams[0]


def validate_clip(p, w, h, n):
    data = json.loads(
        sp.check_output(
            [
                asset('ffprobe'),
                '-v',
                'error',
                '-count_frames',
                '-select_streams',
                'v',
                '-show_streams',
                '-of',
                'json',
                p,
            ]
        )
    )
    require(len(data['streams']) == 1, '需单视频轨')
    s = data['streams'][0]
    require(
        (s['width'], s['height'], int(s.get('nb_read_frames', -1))) == (w, h, n)
        and Fraction(s['avg_frame_rate']) == Fraction(24, 1)
        and abs(float(s.get('duration', -1)) - n / 24) < 1 / 240,
        f'视频不匹配 {p}',
    )
    pts = json.loads(
        sp.check_output(
            [
                asset('ffprobe'),
                '-v',
                'error',
                '-select_streams',
                'v',
                '-show_entries',
                'frame=best_effort_timestamp_time',
                '-of',
                'json',
                p,
            ]
        )
    )['frames']
    require(
        len(pts) == n
        and all(abs(float(row['best_effort_timestamp_time']) - idx / 24) < 0.0002 for idx, row in enumerate(pts)),
        '逐帧 PTS 断裂或不在 24 fps 时钟上',
    )
    return {
        k: s.get(k)
        for k in (
            'width',
            'height',
            'nb_frames',
            'nb_read_frames',
            'pix_fmt',
            'avg_frame_rate',
            'duration',
            'start_time',
            'color_space',
            'color_range',
        )
    }


def path_id(name):
    require(
        re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,47}', name) and not Path(name).is_reserved(),
        '任务名需为安全英文短名',
    )
    p = JOBS / name
    require(p.resolve().parent == JOBS.resolve() and p.resolve() == p, '拒绝重解析路径')
    return p


def _reject_raw_forbidden_drive(raw_path: str | os.PathLike[str], label: str = '路径') -> None:
    """Reject `C:`, `E:`, `F:` prefixes in-memory BEFORE `Path.resolve()` touches any volume."""
    s = str(raw_path).strip().lstrip('\\\\?\\')
    if len(s) >= 2 and s[1] == ':' and s[0].isalpha():
        raw_drv = s[:2].upper()
        require(raw_drv not in FORBIDDEN_PROJECT_DRIVES, f'严禁在受限盘符 {raw_drv} 访问或写入{label} (Hard Rule 19): {raw_path}')
    drv_prop = Path(str(raw_path)).drive.upper()
    if drv_prop:
        require(drv_prop not in FORBIDDEN_PROJECT_DRIVES, f'严禁在受限盘符 {drv_prop} 访问或写入{label} (Hard Rule 19): {raw_path}')


def assert_safe_project_dir(p: Path) -> Path:
    """Block `C:`/`E:`/`F:` (pre- and post-resolve), `..` traversal, and protected P-class directories."""
    _reject_raw_forbidden_drive(p, '项目状态')
    resolved = p.resolve()
    drv = resolved.drive.upper()
    require(drv not in FORBIDDEN_PROJECT_DRIVES, f'严禁在受限盘符 {drv} 读写项目状态 (Hard Rule 19): {resolved}')
    require(drv == ROOT.resolve().drive.upper(), f'项目目录必须位于工作区盘符 {ROOT.drive}: {resolved}')

    for part in resolved.parts:
        low_part = part.lower()
        for sub in PROTECTED_PART_SUBSTRINGS:
            require(sub not in low_part, f'受保护资产目录 ({sub}) 只读，严禁作为项目目录: {resolved}')
        require(not site_policy.has_protected_prefix(part), f'受保护歌曲作品目录只读，严禁作为项目目录: {resolved}')

    root_res = ROOT.resolve()
    for rel in PROTECTED_P_DIR_RELPATHS:
        prot = (root_res / rel).resolve()
        require(
            resolved != prot and not resolved.is_relative_to(prot),
            f'受保护目录 ({rel}) 只读，严禁作为项目写状态目录: {resolved}',
        )

    projects_root = (root_res / 'projects').resolve()
    scratch_root = (root_res / 'var' / 'cache').resolve()
    allowed = (
        (resolved.is_relative_to(projects_root) and resolved != projects_root)
        or (resolved.is_relative_to(scratch_root) and resolved != scratch_root)
    )
    require(
        allowed,
        f'项目目录必须位于 <LMV>\\projects\\<项目ID>（或测试区 var\\cache\\...）: {resolved}',
    )
    return resolved


def resolve_project_dir(project_arg=None) -> Path:
    if project_arg is None or not str(project_arg).strip():
        return assert_safe_project_dir(PROJECT)
    raw = str(project_arg).strip()
    _reject_raw_forbidden_drive(raw, '项目状态')
    raw_parts = Path(raw).parts
    require('..' not in raw_parts, f'拒绝含 .. 的项目路径遍历: {raw!r}')
    cand = Path(raw)
    if cand.is_absolute():
        return assert_safe_project_dir(cand)
    if '/' in raw or '\\' in raw:
        return assert_safe_project_dir(ROOT / cand)
    require(
        not any(ch in raw for ch in '<>:"/\\|?*')
        and not any(ord(ch) < 32 for ch in raw)
        and raw not in ('.', '..')
        and not Path(raw).is_reserved(),
        f'非法项目 ID: {raw!r}',
    )
    if (ROOT / raw).exists() and not (ROOT / 'projects' / raw).exists():
        assert_safe_project_dir(ROOT / raw)
    return assert_safe_project_dir(ROOT / 'projects' / raw)


def project_file(name, project_dir=None):
    require(re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', name), '提示词文件名无效')
    base = PROJECT if project_dir is None else Path(project_dir)
    p = base / 'prompts' / (name + '.txt')
    require(p.is_file(), f'缺少提示文件 {p}')
    return p


def cmdstrings(a):
    return [str(t) for t in a]


def ffmpeg(args):
    cmd = cmdstrings([asset('ffmpeg'), '-nostdin', '-v', 'error', '-n', *args])
    sp.run(cmd, check=True)
    return cmd


def res():
    """Return free MiB for `ram`, `commit`, `workspace` (D:), and `system` (C:).

    Enforces `system >= 4096` MiB (4 GiB C: floor, Hard Rule 18 / Defect #1).
    """
    return job_proc.system_resources(ROOT, enforce=True, min_system_mib=job_proc.MIN_SYSTEM_DRIVE_MIB)


@contextmanager
def single_gpu(job_name='lmv', *, wait: bool = True, poll_s: float = 0.5):
    lock_path = ROOT / 'var/gpu.lock'
    host = os.environ.get('LMV_HOST', 'lmv')
    init_params = inspect.signature(job_proc.GpuLock.__init__).parameters
    if 'wait' in init_params:
        kwargs = {'host': host, 'job': job_name, 'wait': wait}
        if 'poll_s' in init_params:
            kwargs['poll_s'] = poll_s
        with job_proc.GpuLock(lock_path, **kwargs) as lk:
            yield lk
        return

    while True:
        lk = job_proc.GpuLock(lock_path, host=host, job=job_name)
        try:
            lk.acquire()
            break
        except job_proc.GpuLockBusyError:
            if not wait:
                raise
            time.sleep(poll_s)
    try:
        yield lk
    finally:
        lk.release()


def environment(dest):
    base_env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(('TELA_', 'H3_', 'COMFYUI_', 'SDCPP_'))
    }
    env = job_proc.temp_env(ROOT, base_env)
    cache = ROOT / 'var/cache'
    for p in (cache / 'tela', cache / 'cuda', ROOT / 'var/spill'):
        p.mkdir(exist_ok=True, parents=True)
    env.update(
        TELA_MODELS=str(MODELS),
        TELA_OFFLINE='1',
        COMFYUI_MODELS='off',
        HF_HUB_CACHE='off',
        HF_HUB_OFFLINE='1',
        TRANSFORMERS_OFFLINE='1',
        TELA_FFMPEG=str(asset('ffmpeg')),
        TELA_FFPROBE=str(asset('ffprobe')),
        TELA_SPILL_DIR=str(ROOT / 'var/spill'),
        TELA_OUTPUT_DIR=str(dest),
        TELA_CACHE=str(cache / 'tela'),
        CUDA_CACHE_PATH=str(cache / 'cuda'),
        OMP_NUM_THREADS='4',
        GGML_CUDA_DISABLE_GRAPHS='1',
    )
    return env


def _verify_balanced_d_tags(txt: str) -> int:
    """Verify exact balanced, non-nested `<d>...</d>` tag pairs and non-empty dialogue spans."""
    tokens = list(re.finditer(r'<(/?)d>', txt))
    if not tokens:
        require('<d' not in txt and '</d' not in txt, '提示词存在残缺的 <d> 或 </d> 标签')
        return 0
    depth = 0
    open_end = 0
    pairs = 0
    for m in tokens:
        is_close = m.group(1) == '/'
        if not is_close:
            require(depth == 0, '提示词 <d>...</d> 标签禁止嵌套或漏写闭合 </d>')
            depth = 1
            open_end = m.end()
        else:
            require(depth == 1, '提示词出现未配对的闭合 </d> 标签')
            inner = txt[open_end : m.start()].strip()
            require(bool(inner), '提示词 <d>...</d> 内部歌词不能为空')
            depth = 0
            pairs += 1
    require(depth == 0, '提示词 <d>...</d> 标签未闭合')
    return pairs


def validate_audio_prompt_style(txt: str, audio_style: str = 'auto') -> tuple[str, list[str]]:
    """Validate prompt audio tags per Section 3.6 styles `a`/`b`/`c`/`legacy`/`auto` (Defect #3)."""
    require(audio_style in AUDIO_STYLES, f'未知音频提示写法 {audio_style}')
    require(not txt.startswith('\ufeff'), '视频提示请用 UTF-8 无 BOM')
    require(
        '<Picture 1>' in txt and '<Picture 2>' not in txt and '<Audio 2>' not in txt,
        '提示与单图单人声输入不符',
    )
    d_pair_count = _verify_balanced_d_tags(txt)

    has_audio1 = '<Audio 1>' in txt
    has_s1 = '(S1)' in txt
    has_d = d_pair_count > 0
    warnings: list[str] = []

    if audio_style == 'a':
        require(
            not has_audio1 and not has_s1 and not has_d,
            '写法 a (--audio drive.wav) 禁止包含 <Audio 1>、(S1) 或 <d>',
        )
        return 'a', warnings

    if audio_style == 'b':
        require(
            has_audio1 and not has_s1 and not has_d,
            '写法 b (--ref drive.wav --audio forced) 必须包含 <Audio 1> 且禁止包含 (S1) 或 <d>',
        )
        return 'b', warnings

    if audio_style == 'c':
        require(
            has_audio1 and has_s1 and has_d,
            '写法 c (--ref drive.wav --audio forced) 必须同时包含 <Audio 1>、(S1) 与 <d>...</d>',
        )
        return 'c', warnings

    if audio_style == 'legacy':
        require(has_audio1, 'legacy 模式提示词缺少 <Audio 1>')
        warnings.append(
            'legacy 提示词包含 <Audio 1> 但走 --audio drive.wav（Tela 0.5.25 该传法不创建 <Audio 1> 标签，V13 对照后迁移）'
        )
        return 'legacy', warnings

    # audio_style == 'auto'
    if not has_audio1:
        require(
            not has_s1 and not has_d,
            '未写 <Audio 1> 的写法 a 提示词不能混入 (S1) 或 <d>',
        )
        return 'a', warnings
    if has_s1 and has_d:
        return 'c', warnings
    if not has_s1 and not has_d:
        warnings.append(
            'auto 检测到旧版提示词含 <Audio 1> 且无 (S1)/<d>，按兼容 legacy (--audio drive.wav) 处理；如需写法乙请显式传 --audio-style b'
        )
        return 'legacy', warnings
    raise ValueError('提示词同时使用 <Audio 1> 时，(S1) 与 <d>...</d> 必须成对出现（写法 c）或同时省略（写法 b/legacy）')


def _get_project_tier_readonly(project_dir: Path) -> str:
    if not (project_dir / 'state.db').is_file():
        return 'internal'
    meta = state_db.get_project_meta(project_dir)
    return str(meta['license_tier']) if meta else 'internal'


def _lookup_asset_or_challenger(key: str) -> dict:
    if key in DB['assets']:
        return DB['assets'][key]
    if key == 'video.v3' and (SYS / 'config/challenger.json').is_file():
        chal = dict(read(SYS / 'config/challenger.json'))
        chal.setdefault('release_ok', '待核')
        chal.setdefault('role', 'candidate')
        chal.setdefault('license', 'MiniMax H3 Community License (excludes EU/UK/KR/US)')
        return chal
    raise ValueError(f'模型或组件键未在 registry.json 登记 (Hard Rule 20): {key!r}')


def _check_project_release_models(project_dir: Path, used_keys) -> str:
    proj_tier = _get_project_tier_readonly(project_dir)
    if proj_tier == 'release':
        bad = []
        for k in used_keys:
            row = _lookup_asset_or_challenger(k)
            if row.get('release_ok') != '可' or row.get('role', 'production') != 'production':
                bad.append(f"{k}(release_ok={row.get('release_ok')!r}, role={row.get('role', 'production')!r})")
        require(not bad, 'release 项目严禁使用非可商用或非生产模型 (Hard Rule 20): ' + ', '.join(bad))
    return proj_tier


def _require_gpu_render_auth(project_dir: Path, required_gate: str) -> dict:
    """Require an active user `'出图'` or `'出视频'` approval row in `state.db` before production GPU run."""
    require(
        (project_dir / 'state.db').is_file(),
        f'缺少有效的用户 "{required_gate}" 授权记录 (Hard Rule 1 & 4): 请先用 LMV.cmd approve --gate {required_gate} 登记用户原话',
    )
    ev = state_db.evaluate_approvals(project_dir)
    matches = [
        row
        for row in ev['active']
        if row['kind'] == 'approval' and str(row['gate']).strip() == required_gate
    ]
    require(
        bool(matches),
        f'缺少有效的用户 "{required_gate}" 授权记录（或此前授权已撤销）: 请先用 LMV.cmd approve --gate {required_gate} 登记用户原话',
    )
    return matches[-1]


def _run_pre_gpu_lint(kind: str, cmd: list, roles: list[str], *, trial: bool, proj_tier: str, audio_style: str | None = None):
    """Run `lint.py` programmatic checks fail-closed before launching any GPU render (BLOCKING-6)."""
    import lint as lint_mod

    compat = read(SYS / 'skills/live-action-mv/data/compat.json')
    # Build disambiguated registry view so `da36a8e\sd-cli.exe` (`sd`) never collides with `q21fun\sd-cli.exe` (`sd.q21fun`)
    reg_assets = dict(DB['assets'])
    if 'sd' in roles and 'sd.q21fun' not in roles and 'sd.q21fun' in reg_assets:
        reg_assets.pop('sd.q21fun', None)
    reg_view = dict(DB, assets=reg_assets)
    pins = {k: _lookup_asset_or_challenger(k)['sha256'] for k in roles}
    plan_obj = {'argv': cmdstrings(cmd), 'asset_pins': pins, 'trial': bool(trial)}

    if kind == 'still':
        rep = lint_mod.lint_still_plan(plan_obj, compat=compat, registry=reg_view)
    else:
        rep = lint_mod.lint_video_plan(
            plan_obj,
            compat=compat,
            registry=reg_view,
            audio_style=audio_style,
        )
    lic_errs, _lic_warns = lint_mod.check_license_tier(
        project_tier=proj_tier,
        model_keys=roles,
        registry=reg_view,
        licenses_db=read(SYS / 'skills/live-action-mv/data/licenses.json'),
        is_trial=bool(trial),
    )
    all_errs = list(rep.get('errors') or []) + list(lic_errs or [])
    if all_errs:
        formatted = '; '.join(f"{e.get('code')}: {e.get('message')}" for e in all_errs)
        raise ValueError(f'送显卡前 lint 检查未通过: {formatted}')


def launch(cmd, dest, inputs, used, timeout, *, project: str | None = None):
    cmd = cmdstrings(cmd)
    dest = Path(dest)
    require(not dest.exists(), f'作业名已存在 {dest.name}')
    print('SHA-256', ', '.join(used), flush=True)
    pins = {}
    for k in used:
        f = asset(k)
        pins[k] = sha(f)
        require(pins[k] == DB['assets'][k]['sha256'], f'权重或程序指纹不符 {f}')
        if DB['assets'][k]['path'].startswith('assets/models/tela/'):
            require(
                f.resolve().is_relative_to(MODELS.resolve()) and not f.is_symlink(),
                f'模型越出共享库 {f}',
            )
    free = res()
    require(
        free['ram'] >= 16500
        and free['commit'] >= 30000
        and free['workspace'] >= 6500
        and free['system'] >= job_proc.MIN_SYSTEM_DRIVE_MIB,
        f'资源不足 {free}',
    )
    require(not dest.exists(), f'目标已存在，请换任务名 {dest}')
    env = environment(dest)
    with single_gpu(dest.name, wait=True):
        vram_info = job_proc.query_gpu_vram_mib(
            ROOT / 'var/gpu.lock',
            threshold_mib=job_proc.UNOWNED_VRAM_THRESHOLD_MIB,
            force_unlocked_check=True,
        )
        if vram_info.get('unowned_vram_alert'):
            raise RuntimeError(vram_info['warning'])

        dest.mkdir(parents=True, exist_ok=False)
        plan = dict(
            argv=cmd,
            source_sha256={str(p): sha(p) for p in inputs},
            asset_pins=pins,
            measurement='full sha256 before rendering',
            initial_mib=free,
            started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        if project and str(project).strip():
            plan['project'] = str(project).strip()
        save(dest / 'plan.json', plan)
        print(f'渲染 {dest.name}  可用资源 MiB {free}', flush=True)
        low = free.copy()

        def _poll_resources():
            nonlocal low
            x = job_proc.system_resources(ROOT, enforce=False)
            low = {k: min(v, x[k]) for k, v in low.items()}
            if (
                x['workspace'] < 4300
                or x['commit'] < 6400
                or x['ram'] < 2850
                or x['system'] < job_proc.MIN_SYSTEM_DRIVE_MIB
            ):
                return f'stop at {x}'
            return True

        jr = job_proc.run_in_job(
            cmd,
            cwd=dest,
            env=env,
            log_file=dest / 'engine.log',
            timeout=timeout,
            poll_fn=_poll_resources,
            poll_interval_s=0.3,
        )
        halt = jr['stop_reason'] or ''
        summary = dict(
            returncode=jr['returncode'],
            minimum_mib=low,
            elapsed_s=round(float(jr['elapsed_s']), 2),
            stop=halt,
        )
        save(dest / 'run.json', summary)
        print(summary, flush=True)
        require(jr['returncode'] == 0 and not halt, f'渲染未完成，查看 {dest}/engine.log')
        require(all(sha(Path(p)) == h for p, h in plan['source_sha256'].items()), '输入在渲染时被改动')


def portrait(a):
    trial = bool(getattr(a, 'trial', False))
    require(
        a.vae == 'texture' or trial,
        '生产定妆只允许 --vae texture；官方 stock VAE 仅允许显式加 --trial 作实验对照 (Defect #5)',
    )
    is_trial = bool(trial or a.vae == 'stock')
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    c = read(proj_dir / 'looks.json')[a.look]
    promptfile = project_file(c['prompt'], proj_dir)
    prompt = promptfile.read_text('utf-8-sig').strip()
    require('<lora:' not in prompt.lower(), 'LoRA 在造型配置里单独管理')
    require(c['width'] % 32 == 0 and c['height'] % 32 == 0, '宽和高都应为 32 的倍数')
    factor = float(c['weight'])
    require(0 <= factor <= 1.2 and 1 <= int(c['steps']) <= 80, '检查图片参数')
    # 角色 LoRA 登记了就带上并核对它是否整份生效；没登记（占位行，0 字节）就只靠母图参考
    use_lora = not unregistered('image.id3250')
    lora_roles, lora_args = [], []
    if use_lora:
        prompt += f"\n <lora:{asset('image.id3250').stem}:{factor:g}>"
        lora_roles = ['image.id3250']
        lora_args = ['--lora-model-dir', asset('image.id3250').parent, '--lora-apply-mode', 'auto']
    target = path_id(a.job)
    ref = asset(c['reference'], True)
    vae = 'image.' + a.vae
    output = target / 'portrait.png'
    roles = ['sd', 'image.qwen21', vae, 'text.shared8', *lora_roles, c['reference']]
    proj_tier = _check_project_release_models(proj_dir, roles)
    cmd = [
        asset('sd'),
        '--diffusion-model',
        asset('image.qwen21'),
        '--vae',
        asset(vae),
        '--llm',
        asset('text.shared8'),
        *lora_args,
        '--cfg-scale',
        '1',
        '--sampling-method',
        'euler',
        '--offload-to-cpu',
        '--max-vram',
        '8',
        '--max-ram',
        '23',
        '--steps',
        c['steps'],
        '--seed',
        a.seed,
        '-W',
        c['width'],
        '-H',
        c['height'],
        '-v',
        '-p',
        prompt,
        '-o',
        output,
        '-r',
        ref,
        '--vae-tiling',
        '--vae-tile-size',
        '512x512',
    ]
    _run_pre_gpu_lint('still', cmd, roles, trial=is_trial, proj_tier=proj_tier)
    _require_gpu_render_auth(proj_dir, '出图')

    launch(cmd, target, [ref, promptfile], roles, 1350, project=proj_dir.name)
    log = (target / 'engine.log').read_text('utf8', errors='replace')
    if use_lora:
        # 引擎每载入一份 LoRA 报一行 "(已套用 / 总数)"；两个数相等才算整份生效（作者那份是 384 / 384）
        applied = re.findall(
            r'\((\d+) / (\d+)\) LoRA tensors have been applied, lora_file_path = ' + re.escape(str(asset('image.id3250'))),
            log,
        )
        require(
            any(n == total and int(total) > 0 for n, total in applied),
            '校验未发现完整角色 LoRA',
        )
    s = stream(output, 'video')
    require([s['width'], s['height']] == [c['width'], c['height']], '定妆图尺寸异常')
    out_sha = sha(output)
    res_payload = dict(file=output.name, sha256=out_sha, width=s['width'], height=s['height'])
    if is_trial:
        res_payload['trial'] = True
    save(target / 'result.json', res_payload)
    if is_trial:
        save(target / 'purpose.json', dict(trial=True, approved=False, vae=a.vae, look=a.look))

    if state_db.get_project_meta(proj_dir) is None:
        state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by='system')
    _register_job_lineage(
        proj_dir,
        target,
        output,
        out_sha,
        kind='still',
        is_trial=is_trial,
        recorded_by='system',
    )


def song(a):
    res()
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    spec = read(proj_dir / 'song.json')
    seg = spec['segments'][a.segment]
    n = int(seg['frames'])
    start = int(seg['start'])
    require(0 <= start and 39 <= n <= 226 and (n - 5) % 17 == 0 and spec['fps'] == 24, '时钟错误')
    dest = path_id(a.job)
    audio = dest / 'drive.wav'
    mix = dest / 'mix.wav'
    original = {k: checked(v) for k, v in spec['inputs'].items()}
    for k in ('vocals', 'master'):
        s = stream(original[k], 'audio')
        require(
            int(s['sample_rate']) == 48000
            and s['channels'] == 2
            and int(s['duration_ts']) >= (start + n) * 2000,
            '音源需为同步的 48kHz 立体声 WAV，且覆盖全片',
        )
    dest.mkdir(exist_ok=False, parents=True)
    cmds = []
    for key, rate, out, codec in [
        ('vocals', 32000, audio, 'pcm_s16le'),
        ('master', 48000, mix, 'pcm_s24le'),
    ]:
        af = f'atrim=start_sample={start*2000}:end_sample={(start+n)*2000},asetpts=PTS-STARTPTS,aresample={rate}'
        cmds.append(
            ffmpeg(['-i', original[key], '-map', '0:a:0', '-af', af, '-c:a', codec, '-ar', rate, '-ac', 2, out])
        )
        require(abs(int(stream(out, 'audio')['duration_ts']) - n * rate / 24) <= 1, '裁切采样数异常')
    rec = dict(
        segment=a.segment,
        start_frame=start,
        frames=n,
        fps=24,
        inputs=spec['inputs'],
        ffmpeg=cmds,
        drive=sha(audio),
        mix=sha(mix),
        drive_samples=int(stream(audio, 'audio')['duration_ts']),
        mix_samples=int(stream(mix, 'audio')['duration_ts']),
    )
    save(dest / 'song.json', rec)
    print(a.segment, start, n, rec['drive'], rec['mix'])


PROFILES = {
    'base16': (16, 'euler', '12/3', '', '', 12),
    'base25': (25, 'euler', '12/3', '', '', 20),
    'pika6': (6, 'lcm', '12/3', 'speed.pika6', '1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0', 4),
    'any4': (4, 'euler', '12/3', 'speed.any4', '1.0,0.968944,0.905660,0.705882,0.0', 0),
    'light8': (
        8,
        'euler',
        '6/3',
        'speed.light8',
        '1.0,0.976744,0.947368,0.909091,0.857143,0.782609,0.666667,0.461538,0.0',
        6,
    ),
    'turbo8': (8, 'euler', '12/3', 'speed.hd8', '', 6),
    'lite4': (4, 'euler', '12/3', 'speed.r4', '', 0),
}


def recipe(profile, mode, cache, control=False):
    n, sampler, shift, lora, knots, s1 = PROFILES[profile]
    require(mode in ('split', 'super', 'x2', 'direct'), '未知放大方式')
    require(cache in ('off', 'liteca', 'spectral', 'dna', 'spark'), '未知加速模式')
    require(
        not control or mode in ('direct', 'x2') and cache == 'off' and profile == 'base16',
        '控制片先单独测试',
    )
    require(not knots or len(knots.split(',')) == n + 1, '采样表长度错误')
    require(
        cache == 'off' or (mode == 'direct' and profile in ('base16', 'base25')),
        '缓存加速只在基础单采中隔离测试',
    )
    if mode in ('split', 'super'):
        require(0 < s1 < n, '4 步只做单采或纯放大')
    if mode == 'super':
        require(profile == 'base16', '超采请用 16 步')
    w, h = (1152, 672) if mode == 'super' else (960, 544) if mode != 'direct' else (960, 544)
    W, H = (w, h) if mode == 'direct' else (w * 2, h * 2)
    return n, sampler, shift, lora, knots, s1, w, h, W, H


def activate_challenger():
    pin = read(SYS / 'config/challenger.json')
    require(
        pin['sha256'] == '3aa181e678330a715906865a68e6189fcc1202498092e9b98fe2e7eec095230c'
        and pin['bytes'] == 20967647456,
        'V3 复赛记录错误',
    )
    require((ROOT / pin['path']).parent == MODELS / 'diffusion_models', 'V3 复赛位置无效')
    checked(pin, False)
    DB['assets']['video.v3'] = pin
    DB['video']['v3'] = 'video.v3'


def check_db():
    require(DB['default'] in DB['video'], '默认视频模型无效')
    registered = {asset(k).resolve() for k in DB['video'].values()}
    found = {
        p.resolve()
        for p in (MODELS / 'diffusion_models').iterdir()
        if p.is_file() and p.suffix.lower() in ('.safetensors', '.gguf', '.pt', '.bin', '.ckpt')
    }
    require(registered == found, '视频主权重目录与登记表不一致')
    require(len(set(DB['video'].values())) == len(DB['video']), '同一权重重复登记')


def qa_gate(job, *, license_tier=None):
    """Verify job media + qa.json + metrics.csv integrity and evaluate Section 5.3 3-tier table (Defect #7)."""
    d = path_id(job)
    result = read(d / 'result.json')
    proof = read(d / 'qa.json')
    still = 'sha256' in result
    p = d / ('portrait.png' if still else 'master.mp4')
    h = sha(p)
    require(
        proof.get('job') == job and proof.get('input_sha256') == h == result['sha256' if still else 'final_sha256'],
        '审核和文件不一致',
    )
    if not still and 'raw_sha256' in proof:
        require(
            proof['raw_sha256'] == result['raw_sha256'] == sha(d / 'candidate.mp4'),
            'candidate.mp4 哈希与审核记录不一致',
        )
    require(proof['csv_sha256'] == sha(d / 'metrics.csv'), '指标被改动')
    refs = proof.get('refs') or {}
    require('anchor.head-flat' in refs, '缺少正脸母图 HEAD-FLAT 哈希记录')
    require(
        all(k in DB['assets'] and DB['assets'][k]['sha256'] == v for k, v in refs.items()),
        '母图记录有变化',
    )
    require(proof.get('approval') is False, '机器审核记录的 approval 必须恒为 False')
    verdict = identity_eval.evaluate_qa_payload(
        proof,
        license_tier=license_tier,
        metrics_csv_path=d / 'metrics.csv',
        is_still=still,
        db=DB,
        root=ROOT,
    )
    require(
        verdict['machine_screen'] != 'uninspected',
        f"身份未检查 ({verdict.get('decision')}): {verdict.get('reason')}",
    )
    require(
        verdict['machine_screen'] == 'review',
        f"该作业被 5.3 身份门禁拦下 ({verdict.get('tier')} / {verdict.get('fault_code')}): {verdict.get('reason')}",
    )
    return dict(job=job, sha256=h, qa_sha256=sha(d / 'qa.json'), type='still' if still else 'clip')


def inspect_selection(d, proof):
    decision = read(d / 'selection.json')
    require(
        decision['evidence'] == proof
        and decision['decision'] == 'selected'
        and decision['by'].strip()
        and decision['note'].strip(),
        '定妆选择无效或已过期',
    )


def _load_and_normalize_eight_parts(arg_val, job_dir: Path) -> dict[str, str]:
    raw_obj = None
    if arg_val is not None and str(arg_val).strip():
        s = str(arg_val).strip()
        cand_path = Path(s)
        if not s.startswith('{') and cand_path.is_file():
            raw_obj = read(cand_path)
        else:
            raw_obj = json.loads(s)
    elif (job_dir / 'eight_parts.json').is_file():
        raw_obj = read(job_dir / 'eight_parts.json')
    else:
        raise ValueError(
            f'缺少八处放大检查记录 (Hard Rule 10): 请传 --eight-parts <json文件或JSON串> 或先生成 {job_dir / "eight_parts.json"}'
        )
    require(isinstance(raw_obj, dict), '八处放大记录必须为 JSON 对象')
    mapped = {}
    for k, v in raw_obj.items():
        canon_k = EIGHT_PARTS_ALIASES.get(str(k).strip(), str(k).strip())
        mapped[canon_k] = v
    return state_db.validate_eight_parts(mapped)


_CLAUSE_SPLIT_RE = re.compile(r'[，,。；;！!？?|\n]+|(?:但是|不过|只是|但|却)')
_CLAUSE_NEGATION_RE = re.compile(r'(?:无|未见|未发现|没有|并无|绝无|不存在|不|非|零)')


def _has_unnegated_term(text: str, term: str) -> bool:
    """Return True only if `term` appears in a clause without preceding negation (e.g. `无穿模` / `未见多指` -> False)."""
    for clause in _CLAUSE_SPLIT_RE.split(text):
        c = clause.strip()
        if not c or term not in c:
            continue
        start = 0
        while True:
            idx = c.find(term, start)
            if idx < 0:
                break
            prefix = c[:idx]
            if not _CLAUSE_NEGATION_RE.search(prefix):
                return True
            start = idx + len(term)
    return False


_OFF_FRAME_TERMS = ('画外', '不在画内', '未入画', '画面外', '未露出', '不入镜')
_ACCESSORY_INSPECTED_TERMS = (
    '银球',
    '耳骨',
    '耳钉',
    '耳垂',
    '银链',
    '手链',
    '素圈',
    '戒指',
    '细戒',
    '无名指',
    '配饰',
    '饰品',
    '无首饰',
    '无配饰',
    '在位',
)


def _derive_still_hard_checks_from_eight_parts(
    eight_norm: dict[str, str],
    note: str,
    *,
    accessories_flag: str = 'auto',
    accessories_ok: bool = False,
) -> dict[str, str]:
    """Derive `still_geometry` and `accessories` statuses from `eight_parts` instead of hardcoding `'通过'`."""
    all_text = ' | '.join(eight_norm.values())
    for bad_anat in ANATOMY_DEFECT_TERMS:
        if _has_unnegated_term(all_text, bad_anat):
            raise ValueError(f'八处放大记录包含解剖/穿模硬缺陷 ({bad_anat!r})，严禁放行入选 (Hard Rule 11)')

    ear_hand_text = f"{eight_norm.get('左右耳', '')} | {eight_norm.get('左右手', '')} | {note}"
    for bad_acc in ACCESSORY_DEFECT_TERMS:
        if _has_unnegated_term(ear_hand_text, bad_acc):
            raise ValueError(f'八处放大记录或意见包含配饰缺陷 ({bad_acc!r})，严禁直接放行 (Hard Rule 2 & 12)')
    for clause in _CLAUSE_SPLIT_RE.split(ear_hand_text):
        m_acc = ACCESSORY_DEFECT_RE.search(clause)
        if m_acc and not _CLAUSE_NEGATION_RE.search(clause[: m_acc.start()]):
            raise ValueError(f'八处放大记录或意见包含配饰缺陷 ({m_acc.group(0)!r})，严禁直接放行 (Hard Rule 2 & 12)')

    if accessories_flag in ('失败', '拦截'):
        return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': '失败'}
    if accessories_flag == '未检查' or any(u in ear_hand_text for u in ACCESSORY_UNCHECKED_TERMS):
        return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': '未检查'}
    if accessories_ok or accessories_flag == '通过':
        return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': '通过'}

    ear_txt = str(eight_norm.get('左右耳', '')).strip()
    hand_txt = str(eight_norm.get('左右手', '')).strip()
    ear_off = any(t in ear_txt for t in _OFF_FRAME_TERMS)
    hand_off = any(t in hand_txt for t in _OFF_FRAME_TERMS)
    if ear_off and hand_off:
        acc_status = '不适用'
    else:
        ear_checked = ear_off or any(t in ear_txt for t in _ACCESSORY_INSPECTED_TERMS)
        hand_checked = hand_off or any(t in hand_txt for t in _ACCESSORY_INSPECTED_TERMS)
        acc_status = '通过' if (ear_checked and hand_checked) else '未检查'
    return {'still_identity': '通过', 'still_geometry': '通过', 'accessories': acc_status}


def _model_meta_for_pins(pins: dict) -> dict[str, dict[str, str]]:
    """Validate every key in `plan.json` `asset_pins` against `registry.json` (`challenger.json` for `video.v3`)."""
    require(isinstance(pins, dict) and len(pins) > 0, 'plan.json asset_pins 为空，拒绝溯源不明产物')
    out = {}
    for k, pin_sha in pins.items():
        row = _lookup_asset_or_challenger(k)
        require(
            str(pin_sha).strip().lower() == str(row['sha256']).strip().lower(),
            f'plan.json 模型指纹与登记表不符: {k}',
        )
        out[k] = {
            'sha256': row['sha256'],
            'release_ok': row.get('release_ok', '待核'),
            'role': row.get('role', 'production'),
            'license': row.get('license', '待核'),
        }
    return out


def _classify_source_input(proj_dir: Path, src_path_str: str, s_norm: str) -> tuple[str, str, dict]:
    """Classify a `plan.json` `source_sha256` entry without laundering unknown files as `release_ok='可'`."""
    for asset_key, asset_row in DB['assets'].items():
        if str(asset_row.get('sha256', '')).lower() == s_norm:
            rel_ok = asset_row.get('release_ok', '待核')
            role = asset_row.get('role', 'production')
            tier = 'release' if (rel_ok == '可' and role == 'production') else 'internal'
            return 'registered_asset', tier, {'asset_key': asset_key, 'release_ok': rel_ok, 'role': role}

    sp_cand = Path(src_path_str)
    if sp_cand.is_file() and sha(sp_cand) == s_norm:
        res_p = sp_cand.resolve()
        # Verified project prompt text file
        for p_root in (proj_dir.resolve() / 'prompts', PROJECT.resolve() / 'prompts'):
            if p_root.is_dir() and res_p.is_relative_to(p_root) and res_p.suffix.lower() == '.txt':
                return 'prompt_text', 'release', {'release_ok': '可', 'unknown_lineage': False}
        # Verified song job stem (drive.wav / mix.wav backed by song.json)
        if res_p.is_relative_to(JOBS.resolve()) and (res_p.parent / 'song.json').is_file():
            s_rec = read(res_p.parent / 'song.json')
            if s_norm in (str(s_rec.get('drive', '')).lower(), str(s_rec.get('mix', '')).lower()):
                return 'audio_stem', 'internal', {'release_ok': '待核', 'unknown_lineage': False}

    # Unknown external source: NEVER mark release_ok='可' or license_tier='release' (BLOCKING-3)!
    return 'unknown_source', 'internal', {'release_ok': '不可', 'unknown_lineage': True}


def _register_job_lineage(
    proj_dir: Path,
    job_dir: Path,
    artifact_path: Path,
    artifact_sha: str,
    *,
    kind: str,
    is_trial: bool,
    extra_parent_shas: list[str] | None = None,
    require_known_sources: bool = False,
    recorded_by: str = 'system',
) -> list[str]:
    """Register a rendered job artifact in `state.db` failing closed on missing/unregistered `plan.json`."""
    plan_file = job_dir / 'plan.json'
    require(plan_file.is_file(), f'缺少渲染溯源记录 {plan_file}，拒绝登记来源不明的产物 (BLOCKING-3)')
    plan = read(plan_file)
    require(isinstance(plan, dict) and bool(plan), f'plan.json 为空或损坏: {plan_file}')
    pins = plan.get('asset_pins')
    src_map = plan.get('source_sha256')
    require(
        isinstance(pins, dict) and len(pins) > 0 and isinstance(src_map, dict) and len(src_map) > 0,
        f'plan.json 缺少完整的 asset_pins 或 source_sha256: {plan_file}',
    )
    models_meta = _model_meta_for_pins(pins)
    proj_tier = _get_project_tier_readonly(proj_dir)

    parent_shas: list[str] = []
    unknown_inputs: list[str] = []
    for src_path_str, src_sha in src_map.items():
        s_norm = str(src_sha).strip().lower()
        if s_norm == artifact_sha:
            continue
        existing_parent = state_db.get_artifact(proj_dir, s_norm)
        if existing_parent is None:
            p_kind, p_tier, p_meta = _classify_source_input(proj_dir, src_path_str, s_norm)
            if p_meta.get('unknown_lineage'):
                unknown_inputs.append(f'{src_path_str}({s_norm[:12]})')
            state_db.register_artifact(
                proj_dir,
                path=src_path_str,
                kind=p_kind,
                sha256=s_norm,
                is_trial=False,
                license_tier=p_tier,
                parent_sha256s=[],
                metadata=p_meta,
                recorded_by=recorded_by,
            )
        else:
            try:
                ex_meta = json.loads(existing_parent.get('metadata_json') or '{}')
            except ValueError:
                ex_meta = {}
            if ex_meta.get('unknown_lineage'):
                unknown_inputs.append(f'{src_path_str}({s_norm[:12]})')
        if s_norm not in parent_shas:
            parent_shas.append(s_norm)

    if (require_known_sources or proj_tier == 'release') and unknown_inputs:
        raise ValueError(f'来源链包含未登记外部输入 (unknown_lineage): {", ".join(unknown_inputs)}')

    for extra_sha in extra_parent_shas or ():
        s_norm = str(extra_sha).strip().lower()
        if s_norm and s_norm != artifact_sha and s_norm not in parent_shas:
            if state_db.get_artifact(proj_dir, s_norm) is not None:
                parent_shas.append(s_norm)

    art_meta: dict = {'job': job_dir.name, 'models': models_meta}
    if unknown_inputs:
        art_meta['unknown_lineage'] = True

    state_db.register_artifact(
        proj_dir,
        path=str(artifact_path),
        kind=kind,
        sha256=artifact_sha,
        is_trial=is_trial,
        license_tier='internal' if unknown_inputs else proj_tier,
        parent_sha256s=parent_shas,
        metadata=art_meta,
        recorded_by=recorded_by,
    )
    return parent_shas


def select(a):
    reviewer = a.reviewer.strip()
    require(reviewer, '记录实际复核人')
    quote = state_db.validate_quote(a.note, require_human_substance=True)
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    proj_tier = _get_project_tier_readonly(proj_dir)

    custom_golden = getattr(a, 'golden_out', None)
    if custom_golden is not None and str(custom_golden).strip():
        raw_g = str(custom_golden).strip()
        _reject_raw_forbidden_drive(raw_g, '--golden-out')
        require('..' not in Path(raw_g).parts, f'拒绝含 .. 的 --golden-out 路径遍历: {raw_g!r}')
        cand_g = Path(raw_g)
        assert_safe_golden = (cand_g if cand_g.is_absolute() else (proj_dir / cand_g)).resolve()
        if hasattr(state_db, '_assert_safe_write_dir'):
            state_db._assert_safe_write_dir(assert_safe_golden.parent, target_file=assert_safe_golden)
        require(
            assert_safe_golden.drive.upper() not in FORBIDDEN_PROJECT_DRIVES
            and assert_safe_golden.is_relative_to(ROOT.resolve()),
            f'--golden-out 必须位于工作区 {ROOT} 内: {assert_safe_golden}',
        )
        require(
            not assert_safe_golden.is_relative_to(SYS.resolve()),
            f'--golden-out 严禁覆写 system 目录: {assert_safe_golden}',
        )
        for rel in PROTECTED_P_DIR_RELPATHS:
            prot = (ROOT / rel).resolve()
            require(
                assert_safe_golden != prot and not assert_safe_golden.is_relative_to(prot),
                f'--golden-out 严禁写入受保护目录 ({rel}): {assert_safe_golden}',
            )
        require(
            not any(
                site_policy.has_protected_prefix(part) or any(sub in part.lower() for sub in PROTECTED_PART_SUBSTRINGS)
                for part in assert_safe_golden.parts
            ),
            f'--golden-out 严禁写入受保护资产目录: {assert_safe_golden}',
        )
        golden_path = assert_safe_golden
    else:
        golden_path = (SYS / 'skills/live-action-mv/data/golden.jsonl').resolve()

    d = path_id(a.job)
    result = read(d / 'result.json')
    purpose = read(d / 'purpose.json') if (d / 'purpose.json').is_file() else {}
    require(not result.get('trial') and not purpose.get('trial'), '试拍产物 (--trial) 严禁转正入选 (Section 六.2)')

    # MAJOR-10 & BLOCKING-3: Validate plan.json lineage and release model compliance BEFORE
    # writing eight_parts.json, copying portrait.png, or committing any state.db / golden.jsonl rows!
    require((d / 'plan.json').is_file(), f'缺少渲染溯源记录 {d / "plan.json"}，拒绝入选来源不明产物')
    plan = read(d / 'plan.json')
    pins = plan.get('asset_pins')
    src_map = plan.get('source_sha256')
    require(
        isinstance(pins, dict) and len(pins) > 0 and isinstance(src_map, dict) and len(src_map) > 0,
        f'plan.json 缺少完整的 asset_pins 或 source_sha256: {d / "plan.json"}',
    )
    _model_meta_for_pins(pins)
    _check_project_release_models(proj_dir, list(pins.keys()))

    if (proj_dir / 'state.db').is_file() and 'sha256' in result:
        existing_art = state_db.get_artifact(proj_dir, result['sha256'])
        if existing_art is not None:
            require(int(existing_art.get('is_trial', 0)) == 0, '该文件在 state.db 中已标记为试拍产物，严禁入选')

    evidence = qa_gate(a.job, license_tier=proj_tier)
    require(evidence['type'] == 'still', '选择操作仅用于定妆图')
    eight_norm = _load_and_normalize_eight_parts(getattr(a, 'eight_parts', None), d)
    hard_checks_map = _derive_still_hard_checks_from_eight_parts(
        eight_norm,
        quote,
        accessories_flag=getattr(a, 'accessories', 'auto'),
        accessories_ok=bool(getattr(a, 'accessories_ok', False)),
    )
    require(
        hard_checks_map['accessories'] in ('通过', '不适用'),
        f"配饰检查未通过或未核对 (accessories={hard_checks_map['accessories']!r})，拒绝直接入选",
    )

    # Pre-check unknown source inputs before touching disk!
    for src_path_str, src_sha in src_map.items():
        s_norm = str(src_sha).strip().lower()
        if s_norm == evidence['sha256']:
            continue
        existing_p = state_db.get_artifact(proj_dir, s_norm) if (proj_dir / 'state.db').is_file() else None
        if existing_p is None:
            _, _, p_meta = _classify_source_input(proj_dir, src_path_str, s_norm)
            require(not p_meta.get('unknown_lineage'), f'定妆来源包含未登记外部输入: {src_path_str}')

    if state_db.get_project_meta(proj_dir) is None:
        state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=reviewer)

    write_json_atomic(d / 'eight_parts.json', eight_norm)

    shot_id = (getattr(a, 'shot', None) or a.job).strip()
    ver_id = (getattr(a, 'version', None) or 'v001').strip()
    src_photo = d / 'portrait.png'

    copied_path = None
    if not getattr(a, 'no_copy', False):
        dst_dir = proj_dir / 'shots' / shot_id / ver_id
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst_photo = dst_dir / 'portrait.png'
        shutil.copy2(src_photo, dst_photo)
        require(sha(dst_photo) == evidence['sha256'], f'项目目录定妆副本哈希不一致 {dst_photo}')
        copied_path = dst_photo

    downscaled_sha = None
    for ds_cand in (d / 'portrait_960x544.png', d / 'downscaled.png'):
        if ds_cand.is_file():
            downscaled_sha = sha(ds_cand)
            if copied_path is not None:
                dst_ds = copied_path.with_name(ds_cand.name)
                shutil.copy2(ds_cand, dst_ds)
                require(sha(dst_ds) == downscaled_sha, '缩小版定妆副本哈希不一致')
            break

    parent_shas = _register_job_lineage(
        proj_dir,
        d,
        copied_path or src_photo,
        evidence['sha256'],
        kind='still',
        is_trial=False,
        require_known_sources=True,
        recorded_by=reviewer,
    )
    app_inputs = list(parent_shas)
    if downscaled_sha:
        app_inputs.append({'downscaled_960x544_sha256': downscaled_sha})

    app_row = state_db.record_approval(
        proj_dir,
        gate='5',
        scope=f'still:{shot_id}/{ver_id} ({a.job})',
        quote=quote,
        recorded_by=reviewer,
        kind='approval',
        shot=shot_id,
        version=ver_id,
        inputs=app_inputs,
        output_sha256=evidence['sha256'],
    )
    state_db.record_version_state(
        proj_dir,
        shot=shot_id,
        version=ver_id,
        file_sha256=evidence['sha256'],
        file_path=copied_path or src_photo,
        execution='成功',
        identity='你确认',
        geometry='你确认',
        art='通过',
        selection='入选',
        eight_parts=eight_norm,
        p0_open_count=0,
        hard_checks=hard_checks_map,
        recorded_by=reviewer,
    )
    ok, reasons, _ = state_db.gate(
        'still_to_video',
        proj_dir,
        shot=shot_id,
        version=ver_id,
        file_path=copied_path or src_photo,
        file_sha256=evidence['sha256'],
    )
    require(ok, '定妆登记后未通过 still_to_video 门禁: ' + '; '.join(reasons))

    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    sel_payload = dict(
        evidence=evidence,
        decision='selected',
        by=reviewer,
        note=quote,
        utc=now_utc,
        project=str(proj_dir),
        shot=shot_id,
        version=ver_id,
        approval_id=app_row['id'],
        eight_parts=eight_norm,
        copied_to=str(copied_path) if copied_path else None,
        downscaled_sha256=downscaled_sha,
    )
    write_json_atomic(d / 'selection.json', sel_payload)

    run_info = read(d / 'run.json') if (d / 'run.json').is_file() else {}
    argv = plan.get('argv') or []
    seed_val = None
    prompt_val = None
    for flag in ('--seed', '-s'):
        if flag in argv:
            try:
                seed_val = int(argv[argv.index(flag) + 1])
            except (ValueError, IndexError):
                pass
    if '-p' in argv:
        try:
            prompt_val = argv[argv.index('-p') + 1]
        except IndexError:
            pass
    elif '--prompt-file' in argv:
        try:
            pf = Path(argv[argv.index('--prompt-file') + 1])
            prompt_val = pf.read_text('utf-8-sig').strip() if pf.is_file() else str(pf)
        except (OSError, IndexError):
            pass

    golden_path.parent.mkdir(parents=True, exist_ok=True)
    golden_entry = {
        'recorded_utc': now_utc,
        'project': proj_dir.name,
        'job': a.job,
        'shot': shot_id,
        'version': ver_id,
        'sha256': evidence['sha256'],
        'downscaled_sha256': downscaled_sha,
        'qa_sha256': evidence['qa_sha256'],
        'approval_id': app_row['id'],
        'prompt': prompt_val,
        'reference_sha256s': parent_shas,
        'seed': seed_val,
        'recipe': {
            'width': result.get('width'),
            'height': result.get('height'),
            'asset_pins': pins,
        },
        'elapsed_s': run_info.get('elapsed_s'),
        'reviewer': reviewer,
        'quote': quote,
    }
    with golden_path.open('a', encoding='utf-8', newline='\n') as gf:
        gf.write(json.dumps(golden_entry, ensure_ascii=False) + '\n')

    print(f"已登记本张定妆的人工选择 (approval #{app_row['id']})，视频仍需独立复核")


def _verify_clip_qa_record(meta_dir: Path, resolved_file: Path, proj_tier: str) -> tuple[dict, dict]:
    """Validate full `qa.json` + `metrics.csv` + `result.json` integrity and evaluate 5.3 under `proj_tier`."""
    qa_path = meta_dir / 'qa.json'
    csv_path = meta_dir / 'metrics.csv'
    require(qa_path.is_file(), f'缺少机器复核记录 {qa_path}，请先运行 LMV.cmd review')
    require(csv_path.is_file(), f'缺少逐帧指标文件 {csv_path}')
    q = read(qa_path)
    require(q.get('approval') is False, '机器审核记录的 approval 必须恒为 False')
    require(q.get('csv_sha256') == sha(csv_path), 'metrics.csv 指标被改动，与 qa.json 不一致')
    refs = q.get('refs') or {}
    require('anchor.head-flat' in refs, 'qa.json 缺少正脸母图 anchor.head-flat 哈希记录')
    require(
        all(k in DB['assets'] and DB['assets'][k]['sha256'] == v for k, v in refs.items()),
        'qa.json 母图记录与登记表不符',
    )
    cand_sha = sha(resolved_file)
    require(bool(cand_sha) and len(cand_sha) == 64, 'candidate.mp4 SHA-256 计算异常')
    raw_q_sha = str(q.get('raw_sha256') or '').strip().lower()
    in_q_sha = str(q.get('input_sha256') or '').strip().lower()
    if (meta_dir / 'result.json').is_file():
        res_doc = read(meta_dir / 'result.json')
        res_raw = str(res_doc.get('raw_sha256') or '').strip().lower()
        res_fin = str(res_doc.get('final_sha256') or '').strip().lower()
        require(bool(res_raw) and res_raw == cand_sha, 'candidate.mp4 与 result.json raw_sha256 不一致')
        if (meta_dir / 'master.mp4').is_file():
            m_sha = sha(meta_dir / 'master.mp4')
            require(
                bool(in_q_sha) and in_q_sha == m_sha == res_fin,
                'qa.json input_sha256 与 master.mp4 / result.json 不一致',
            )
        else:
            require(
                (bool(raw_q_sha) and raw_q_sha == cand_sha) or (bool(in_q_sha) and in_q_sha == cand_sha),
                'qa.json 缺少与 candidate.mp4 匹配的 raw_sha256 / input_sha256',
            )
    else:
        if (meta_dir / 'master.mp4').is_file():
            m_sha = sha(meta_dir / 'master.mp4')
            require(bool(raw_q_sha) and raw_q_sha == cand_sha, '无 result.json 时 qa.json 必须含匹配 candidate.mp4 的 raw_sha256')
            require(bool(in_q_sha) and in_q_sha == m_sha, 'qa.json input_sha256 与 master.mp4 不一致')
        else:
            require(
                bool(raw_q_sha) or bool(in_q_sha),
                'qa.json 缺少非空的 raw_sha256 或 input_sha256 视频绑定指纹',
            )
            if raw_q_sha:
                require(raw_q_sha == cand_sha, 'qa.json raw_sha256 与 candidate.mp4 哈希不一致')
            if in_q_sha:
                require(in_q_sha == cand_sha, 'qa.json input_sha256 与 candidate.mp4 哈希不一致')
    if 'raw_sha256' in q:
        require(bool(raw_q_sha) and raw_q_sha == cand_sha, 'qa.json raw_sha256 与 candidate.mp4 哈希不一致')

    verdict = identity_eval.evaluate_qa_payload(
        q,
        license_tier=proj_tier,
        metrics_csv_path=csv_path,
        is_still=False,
        db=DB,
        root=ROOT,
    )
    require(
        verdict['machine_screen'] != 'uninspected',
        f"视频身份未检查 ({verdict.get('decision')}): {verdict.get('reason')}",
    )
    require(
        verdict['machine_screen'] == 'review',
        f"该视频被 5.3 身份门禁拦下 ({verdict.get('tier')}): {verdict.get('reason')}",
    )
    return q, verdict


def _is_fail_status(val) -> bool:
    return str(val).strip().lower() in ('失败', '拦截', '不通过', 'fail', 'failed', 'hold', 'block', 'blocked', 'false')


def _derive_clip_hard_checks_for_approval(
    meta_dir: Path | None,
    resolved_file: Path,
    hard_checks_arg: str | None,
    *,
    proj_tier: str,
    require_qa_file: bool,
    sync_na: bool = False,
    active_exc_items: set[str] | None = None,
) -> dict[str, str]:
    """Derive 16.4 clip hard checks defaulting missing checks to `'未检查'` (NEVER fabricating `'通过'`)."""
    exc_items = active_exc_items or set()
    checks = {code: '未检查' for code in state_db.CLIP_HARD_CHECKS_16_4}

    cand_sha = sha(resolved_file)
    if meta_dir is not None and (require_qa_file or (meta_dir / 'qa.json').is_file()):
        q, verdict = _verify_clip_qa_record(meta_dir, resolved_file, proj_tier)
        checks['multi_person'] = '失败' if verdict.get('multi_protagonist_frames') else '通过'
        checks['face_size'] = '待你看' if verdict.get('decision') == 'not_identity_shot' else '通过'
        au_eng = q.get('audio_in_engine')
        if isinstance(au_eng, dict) and au_eng.get('lag_ms') is not None:
            au_lag = float(au_eng['lag_ms'])
            au_corr = au_eng.get('correlation')
            checks['audio_xcorr'] = (
                '失败' if (abs(au_lag) > 42.0 or (au_corr is not None and float(au_corr) < 0.5)) else '通过'
            )

    if meta_dir is not None and (meta_dir / 'gates.json').is_file():
        g_doc = read(meta_dir / 'gates.json')
        require(isinstance(g_doc, dict), f'gates.json 格式无效: {meta_dir / "gates.json"}')
        g_vsha = str(g_doc.get('video_sha256') or '').strip().lower()
        require(
            bool(g_vsha) and g_vsha == cand_sha,
            f'gates.json 缺少或错配 video_sha256 ({g_vsha[:16] if g_vsha else "missing"} != {cand_sha[:16]})',
        )

        fl = g_doc.get('flash_safety')
        if isinstance(fl, dict):
            if fl.get('passed') is False or fl.get('severity') == 'fail' or fl.get('code') == 'E_FLASH':
                checks['flash'] = '失败'
            elif fl.get('passed') is True:
                checks['flash'] = '通过'

        td = g_doc.get('tonal_drift')
        if isinstance(td, dict):
            if td.get('status') == '未检查' or td.get('severity') == 'unchecked':
                checks['tone'] = '未检查'
            elif td.get('severity') == 'fail':
                checks['tone'] = '失败'
            elif td.get('status') == '已检查':
                checks['tone'] = '通过'

        lip = g_doc.get('lip_motion_check')
        if isinstance(lip, dict):
            lip_codes = set(lip.get('codes') or ())
            xc = lip.get('audio_xcorr')
            if 'E_LIP_WRONG_LINE' in lip_codes:
                checks['audio_xcorr'] = '失败'
            elif isinstance(xc, dict) and xc.get('lag_ms') is not None:
                xc_fail = abs(float(xc['lag_ms'])) > 42.0 or (
                    xc.get('correlation') is not None and float(xc['correlation']) < 0.5
                )
                if xc_fail:
                    checks['audio_xcorr'] = '失败'
                elif not _is_fail_status(checks['audio_xcorr']):
                    checks['audio_xcorr'] = '通过'

            if 'E_LIP_FROZEN' in lip_codes or (lip.get('hard_fail') is True and 'E_LIP_WRONG_LINE' not in lip_codes):
                checks['mouth_motion'] = '失败'
            elif lip.get('status') == '未检查' or lip.get('mouth_detector_status') == '未检查':
                checks['mouth_motion'] = '未检查'
            elif lip.get('status') == '已检查' and 'E_LIP_FROZEN' not in lip_codes:
                checks['mouth_motion'] = '通过'

        for code in state_db.CLIP_HARD_CHECKS_16_4:
            if code in g_doc and not isinstance(g_doc[code], dict):
                val_s = str(g_doc[code])
                if not (_is_fail_status(checks[code]) and not _is_fail_status(val_s)):
                    checks[code] = val_s

    if hard_checks_arg:
        parsed = (
            read(Path(hard_checks_arg))
            if not hard_checks_arg.strip().startswith('{') and Path(hard_checks_arg).is_file()
            else json.loads(hard_checks_arg)
        )
        require(isinstance(parsed, dict), '--hard-checks 必须为 JSON 对象')
        for k, v in parsed.items():
            ks, vs = str(k), str(v)
            cur_v = checks.get(ks, '未检查')
            # Never allow CLI --hard-checks to overwrite a machine-detected failure from qa.json / gates.json
            if ks in checks and _is_fail_status(cur_v) and not _is_fail_status(vs):
                continue
            if _is_fail_status(vs):
                checks[ks] = vs
                continue
            # BLOCKING-R3-1: Block CLI --hard-checks from promoting machine '未检查' checks to '通过';
            # human confirmation via --hard-checks is ONLY permitted on '待你看' items (e.g. face_size == '待你看')!
            if ks in _MACHINE_ONLY_CLIP_CHECKS and cur_v == '未检查':
                raise ValueError(
                    f'--hard-checks 严禁将机器必检项 {ks!r} 从 未检查 改为 {vs!r}；请先运行 review + gates 或走 --kind exception 破例'
                )
            if ks in state_db.CLIP_HARD_CHECKS_16_4 and cur_v == '未检查':
                raise ValueError(
                    f'--hard-checks 仅允许确认处于 待你看 的人工复核项，严禁跳过机器检查 ({ks!r}=未检查)'
                )
            checks[ks] = vs

    if sync_na:
        for sync_code in ('audio_xcorr', 'mouth_motion'):
            if checks.get(sync_code) == '未检查':
                checks[sync_code] = '不适用'

    failed = [k for k, v in checks.items() if _is_fail_status(v) and k not in exc_items]
    require(not failed, f'镜头存在未通过的 16.4 硬检查项 {failed}，请先返修或显式走 --kind exception 单项破例')

    unchecked = [
        code
        for code in state_db.CLIP_HARD_CHECKS_16_4
        if checks.get(code, '未检查') not in ('通过', '合格', 'pass', 'passed', 'ok', 'true')
        and not (sync_na and code in ('audio_xcorr', 'mouth_motion') and checks.get(code) == '不适用')
        and code not in exc_items
    ]
    require(
        not unchecked,
        f'镜头 16.4 硬检查存在未检查/待定项 {unchecked}（请先运行 review + gates 生成 qa.json/gates.json 或登记单项破例）',
    )
    return checks


def _verify_upstream_stills_for_clip(
    proj_dir: Path,
    proj_tier: str,
    clip_meta_dir: Path | None,
    inputs_list: list,
    existing_art: dict | None,
) -> list[str]:
    """Collect and verify all upstream still SHA-256s via `state_db.gate('still_to_video')` before clip approval."""
    still_shas: list[str] = []

    def _add_still(raw_s) -> None:
        s = str(raw_s or '').strip().lower()
        if re.fullmatch(r'[0-9a-f]{64}', s) and s not in still_shas:
            still_shas.append(s)

    if clip_meta_dir is not None:
        if (clip_meta_dir / 'purpose.json').is_file():
            p_doc = read(clip_meta_dir / 'purpose.json')
            if isinstance(p_doc.get('still'), dict):
                _add_still(p_doc['still'].get('sha256'))
        if (clip_meta_dir / 'plan.json').is_file():
            pl_doc = read(clip_meta_dir / 'plan.json')
            for src_p, src_h in (pl_doc.get('source_sha256') or {}).items():
                if Path(src_p).suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                    _add_still(src_h)

    if existing_art is not None and (proj_dir / 'state.db').is_file():
        try:
            ex_parents = json.loads(existing_art.get('parent_sha256s_json') or '[]')
        except ValueError:
            ex_parents = []
        for p_sha in ex_parents:
            p_art = state_db.get_artifact(proj_dir, str(p_sha).strip().lower())
            if p_art and str(p_art.get('kind', '')).lower() in ('still', 'portrait', 'look', 'first_frame', 'keyframe'):
                _add_still(p_sha)

    for item in inputs_list:
        if isinstance(item, str) and re.fullmatch(r'[0-9a-f]{64}', item.strip().lower()):
            s_cand = item.strip().lower()
            if (proj_dir / 'state.db').is_file():
                p_art = state_db.get_artifact(proj_dir, s_cand)
                if p_art is not None and str(p_art.get('kind', '')).lower() not in (
                    'still',
                    'portrait',
                    'look',
                    'first_frame',
                    'keyframe',
                ):
                    continue
            _add_still(s_cand)

    require(
        len(still_shas) >= 1,
        '视频入选批准缺少已登记的上游首帧定妆溯源 (Hard Rule 14): 请先通过 select 批准首帧定妆并在 --inputs 或 plan.json 关联',
    )
    require((proj_dir / 'state.db').is_file(), '项目 state.db 尚不存在，上游首帧定妆未通过 select 入选')

    for s_sha in still_shas:
        st_art = state_db.get_artifact(proj_dir, s_sha)
        require(
            st_art is not None,
            f'上游首帧定妆 ({s_sha[:16]}) 尚未通过 select 登记入选，严禁直接批准下游视频',
        )
        raw_st_path = st_art.get('path') or ''
        require(bool(raw_st_path), f'上游首帧定妆 ({s_sha[:16]}) 缺少磁盘路径记录')
        st_p = Path(raw_st_path)
        resolved_st_p = st_p if st_p.is_absolute() else (proj_dir / st_p)
        ok_st, st_reasons, _ = state_db.gate(
            'still_to_video',
            proj_dir,
            file_path=resolved_st_p,
            file_sha256=s_sha,
            project_license_tier=proj_tier,
        )
        require(
            ok_st,
            f'上游首帧定妆 ({s_sha[:16]}) 未通过 still_to_video 放行门禁: {"; ".join(st_reasons)}',
        )
    return still_shas


def cmd_approve(a):
    proj_dir = resolve_project_dir(a.project)
    proj_tier = _get_project_tier_readonly(proj_dir)

    gate_norm = str(a.gate).strip()
    still_sel_gates = state_db._STILL_SELECTION_GATES
    if a.kind == 'approval' and (gate_norm in still_sel_gates or gate_norm.lower() in still_sel_gates):
        raise ValueError(
            '定妆入选 (Gate 5 / 定妆) 必须通过 LMV.cmd select <job> --eight-parts ... 登记，严禁用 approve 绕过 qa_gate 与八处放大检查'
        )

    # BLOCKING-R3-1: Validate --stage-gate against state_db._gate_group(a.gate) BEFORE writing anything
    if a.stage_gate is not None:
        sg_num = int(a.stage_gate)
        require(1 <= sg_num <= 9, f'--stage-gate 必须在 1..9 之间: {sg_num}')
        grp = (
            'gate:9'
            if (gate_norm in MASTER_APPROVAL_GATE_NAMES or gate_norm.lower() in MASTER_APPROVAL_GATE_NAMES)
            else state_db._gate_group(gate_norm)
        )
        require(
            grp == f'gate:{sg_num}' or grp.startswith(f'gate:{sg_num}:'),
            f'--stage-gate {sg_num} 与 --gate {a.gate!r} ({grp}) 不一致，严禁跨闸门串绑',
        )
        if sg_num in state_db.NON_DELEGABLE_STAGE_GATES and a.kind != 'approval':
            raise ValueError(f'闸门 {sg_num} 为不可代办/破例闸门，必须使用直接 --kind approval')

    # Pre-validate quote before any artifact/DB mutations
    state_db.validate_quote(a.quote, require_human_substance=True)

    out_sha = a.sha256.strip().lower() if (a.sha256 and a.sha256.strip() not in ('', '无文件')) else a.sha256
    resolved_file: Path | None = None
    jdir: Path | None = None

    if a.job:
        jdir = path_id(a.job)
        res_doc = read(jdir / 'result.json') if (jdir / 'result.json').is_file() else {}
        purp_doc = read(jdir / 'purpose.json') if (jdir / 'purpose.json').is_file() else {}
        require(
            not res_doc.get('trial') and not purp_doc.get('trial'),
            f'作业 {a.job} 为试拍产物 (--trial)，严禁登记正式批准 (BLOCKING-6)',
        )
        if (jdir / 'candidate.mp4').is_file():
            resolved_file = jdir / 'candidate.mp4'
        elif (jdir / 'portrait.png').is_file():
            resolved_file = jdir / 'portrait.png'
        elif (jdir / 'master.mp4').is_file():
            raise ValueError(
                f'E_FORBIDDEN_MASTER_MP4: 作业 {a.job} 仅见 8 位 yuv420p 试听片 master.mp4，严禁代替 candidate.mp4 登记批准'
            )
        require(resolved_file is not None, f'作业 {a.job} 中未找到可绑定产物')
        disk_sha = sha(resolved_file)
        if out_sha and out_sha not in ('', '无文件'):
            require(
                disk_sha == out_sha,
                f'批准绑定文件 {resolved_file.name} 磁盘哈希 {disk_sha[:16]} 与传入 --sha256 {out_sha[:16]} 不一致',
            )
        out_sha = disk_sha
    elif a.file:
        _reject_raw_forbidden_drive(a.file, '--file')
        require('..' not in Path(str(a.file)).parts, f'拒绝含 .. 的 --file 路径: {a.file!r}')
        fp = Path(a.file)
        resolved_file = (fp if fp.is_absolute() else (proj_dir / fp)).resolve()
        require(resolved_file.is_file(), f'批准绑定文件不存在 {resolved_file}')
        require(
            resolved_file.name.lower() != 'master.mp4',
            f'E_FORBIDDEN_MASTER_MP4: 严禁将 8 位 yuv420p 试听片 master.mp4 作为批准绑定对象 ({resolved_file})',
        )
        p_res_doc = read(resolved_file.parent / 'result.json') if (resolved_file.parent / 'result.json').is_file() else {}
        p_purp_doc = read(resolved_file.parent / 'purpose.json') if (resolved_file.parent / 'purpose.json').is_file() else {}
        require(
            not p_res_doc.get('trial') and not p_purp_doc.get('trial'),
            f'文件 {resolved_file} 所在作业为试拍产物 (--trial)，严禁登记正式批准',
        )
        disk_sha = sha(resolved_file)
        if out_sha and out_sha not in ('', '无文件'):
            require(
                disk_sha == out_sha,
                f'批准绑定文件 {resolved_file.name} 磁盘哈希 {disk_sha[:16]} 与传入 --sha256 {out_sha[:16]} 不一致',
            )
        out_sha = disk_sha

    existing_art = None
    if (
        out_sha
        and out_sha not in ('', '无文件')
        and re.fullmatch(r'[0-9a-f]{64}', str(out_sha))
        and (proj_dir / 'state.db').is_file()
    ):
        existing_art = state_db.get_artifact(proj_dir, out_sha)
        if existing_art is not None:
            require(
                int(existing_art.get('is_trial', 0)) == 0,
                f'文件 {out_sha[:16]} 在 state.db 中已标记为试拍产物 (is_trial=1)，严禁登记正式批准',
            )

    inputs_list = []
    for item in a.inputs or ():
        s = str(item).strip()
        if not s:
            continue
        if s.startswith('[') or s.startswith('{'):
            parsed = json.loads(s)
            if isinstance(parsed, list):
                inputs_list.extend(parsed)
            else:
                inputs_list.append(parsed)
        else:
            inputs_list.append(s)

    is_master_gate_target = gate_norm in MASTER_APPROVAL_GATE_NAMES or gate_norm.lower() in MASTER_APPROVAL_GATE_NAMES
    is_clip_gate_target = gate_norm in CLIP_APPROVAL_GATE_NAMES or gate_norm.lower() in CLIP_APPROVAL_GATE_NAMES
    is_clip_gate = (a.kind == 'approval' and is_clip_gate_target) or bool(getattr(a, 'record_clip_state', False))
    is_master_gate = a.kind == 'approval' and is_master_gate_target

    if is_clip_gate:
        require(
            resolved_file is not None and out_sha and out_sha not in ('', '无文件'),
            '视频入选批准 (Gate 6) 必须通过 --job 或 --file 绑定 candidate.mp4',
        )
        require(
            resolved_file.name.lower() != 'master.mp4',
            f'E_FORBIDDEN_MASTER_MP4: 严禁绑定试听片 {resolved_file}',
        )
        shot_id = (a.shot or a.job or '').strip()
        ver_id = (a.version or 'v001').strip()
        require(bool(shot_id), '视频入选批准记录状态时必须提供 --shot 或 --job')
        if not bool(getattr(a, 'unwatched', False)):
            pass
        elif gate_norm in CLIP_APPROVAL_GATE_NAMES or gate_norm.lower() in CLIP_APPROVAL_GATE_NAMES:
            # Gate 6 --unwatched only validates rough-cut eligibility, never clip_to_final_edit
            pass

        clip_meta_dir = jdir if jdir is not None else resolved_file.parent
        has_valid_plan = (clip_meta_dir / 'plan.json').is_file()
        still_shas = _verify_upstream_stills_for_clip(
            proj_dir,
            proj_tier,
            clip_meta_dir if has_valid_plan or jdir is not None else None,
            inputs_list,
            existing_art,
        )
        for s_sha in still_shas:
            if s_sha not in inputs_list:
                inputs_list.append(s_sha)

        if has_valid_plan:
            plan_doc = read(clip_meta_dir / 'plan.json')
            pins = plan_doc.get('asset_pins')
            src_map_pre = plan_doc.get('source_sha256')
            require(
                isinstance(pins, dict) and len(pins) > 0 and isinstance(src_map_pre, dict) and len(src_map_pre) > 0,
                'plan.json 缺少有效的 asset_pins 或 source_sha256',
            )
            _model_meta_for_pins(pins)
            _check_project_release_models(proj_dir, list(pins.keys()))
            if proj_tier == 'release':
                for src_path_str, src_sha_val in src_map_pre.items():
                    s_n = str(src_sha_val).strip().lower()
                    if s_n == out_sha:
                        continue
                    ex_p = state_db.get_artifact(proj_dir, s_n) if (proj_dir / 'state.db').is_file() else None
                    if ex_p is None:
                        _, p_t, p_m = _classify_source_input(proj_dir, src_path_str, s_n)
                        require(
                            not p_m.get('unknown_lineage') and p_t == 'release',
                            f'release 项目拒绝来源未核验的计划输入: {src_path_str}',
                        )

        active_exc_items: set[str] = set()
        if (proj_dir / 'state.db').is_file():
            ev_pre = state_db.evaluate_approvals(proj_dir)
            for app_r in ev_pre['active']:
                if (
                    app_r.get('kind') == 'exception'
                    and (app_r.get('output_sha256') or '').lower() == out_sha
                    and app_r.get('exception_item')
                    and str(app_r.get('shot') or '').strip() == shot_id
                    and str(app_r.get('version') or '').strip() == ver_id
                ):
                    active_exc_items.add(str(app_r['exception_item']))

        sync_na_flag = bool(getattr(a, 'sync_na_reason', None))
        # BLOCKING-R3-1: Unconditionally require verified qa.json + metrics.csv for clip approvals
        hard_checks = _derive_clip_hard_checks_for_approval(
            clip_meta_dir,
            resolved_file,
            getattr(a, 'hard_checks', None),
            proj_tier=proj_tier,
            require_qa_file=True,
            sync_na=sync_na_flag,
            active_exc_items=active_exc_items,
        )

        # Pre-check lineage BEFORE writing approvals/version_states!
        if not has_valid_plan:
            if state_db.get_project_meta(proj_dir) is None:
                state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=a.by)
            if existing_art is None:
                state_db.register_artifact(
                    proj_dir,
                    path=str(resolved_file),
                    kind='clip',
                    sha256=out_sha,
                    is_trial=False,
                    license_tier='internal',
                    parent_sha256s=still_shas,
                    metadata={'unknown_lineage': True, 'release_ok': '不可'},
                    recorded_by=a.by,
                )
            lineage_chk = state_db.inspect_lineage(proj_dir, out_sha)
            require(
                not lineage_chk['unknown_ancestors'],
                f'文件 {resolved_file.name} ({out_sha[:16]}) 缺少已登记的渲染来源链 (unknown_lineage)，拒绝登记正式视频入选批准',
            )
            require(not lineage_chk['is_trial'], f'文件 {resolved_file.name} 来源链含试拍节点 (is_trial)，拒绝批准')
            if proj_tier == 'release':
                require(
                    lineage_chk['license_tier'] == 'release'
                    and not lineage_chk['internal_nodes']
                    and not lineage_chk['non_release_model_nodes'],
                    f'release 项目拒绝批准包含 internal 或非可商用节点的视频文件 ({out_sha[:16]})',
                )
        else:
            if state_db.get_project_meta(proj_dir) is None:
                state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=a.by)
            parent_shas_registered = _register_job_lineage(
                proj_dir,
                clip_meta_dir,
                resolved_file,
                out_sha,
                kind='clip',
                is_trial=False,
                extra_parent_shas=still_shas,
                require_known_sources=True,
                recorded_by=a.by,
            )
            lineage_chk = state_db.inspect_lineage(proj_dir, out_sha)
            require(not lineage_chk['unknown_ancestors'] and not lineage_chk['is_trial'], '视频来源链校验未通过')
            if proj_tier == 'release':
                require(
                    lineage_chk['license_tier'] == 'release'
                    and not lineage_chk['internal_nodes']
                    and not lineage_chk['non_release_model_nodes'],
                    f'release 项目拒绝批准包含 internal 或非可商用节点的视频文件 ({out_sha[:16]})',
                )
            for p_sha in parent_shas_registered:
                if p_sha not in inputs_list:
                    inputs_list.append(p_sha)
    else:
        if is_master_gate:
            require(
                resolved_file is not None and out_sha and out_sha not in ('', '无文件'),
                '终版交付批准 (Gate 9) 必须通过 --file 绑定成片母版 (如 master.mov)',
            )
            require(
                existing_art is not None,
                f'成片母版 {resolved_file.name} ({out_sha[:16]}) 尚未在 state.db 登记来源链，请先通过 post.py 生成正式母版',
            )
            m_lineage = state_db.inspect_lineage(proj_dir, out_sha)
            require(
                not m_lineage['unknown_ancestors']
                and not m_lineage['is_trial']
                and not m_lineage.get('preview_watermark_nodes'),
                f'成片母版来源链包含未登记/试拍/粗剪水印节点，严禁登记 Gate 9 批准: {m_lineage}',
            )
            if proj_tier == 'release':
                require(
                    m_lineage['license_tier'] == 'release'
                    and not m_lineage['internal_nodes']
                    and not m_lineage['non_release_model_nodes'],
                    f'release 项目拒绝包含 internal 或非可商用节点的成片母版 ({out_sha[:16]})',
                )

        if state_db.get_project_meta(proj_dir) is None:
            state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by=a.by)
        if resolved_file is not None and out_sha and out_sha not in ('', '无文件') and existing_art is None:
            if jdir is not None and (jdir / 'plan.json').is_file():
                _register_job_lineage(
                    proj_dir,
                    jdir,
                    resolved_file,
                    out_sha,
                    kind='still' if resolved_file.suffix.lower() == '.png' else 'clip',
                    is_trial=False,
                    require_known_sources=(proj_tier == 'release'),
                    recorded_by=a.by,
                )
            else:
                state_db.register_artifact(
                    proj_dir,
                    path=str(resolved_file),
                    kind='external_file',
                    sha256=out_sha,
                    is_trial=False,
                    license_tier='internal',
                    parent_sha256s=[
                        s for s in inputs_list if isinstance(s, str) and re.fullmatch(r'[0-9a-f]{64}', s.lower())
                    ],
                    metadata={'unknown_lineage': True, 'release_ok': '不可'},
                    recorded_by=a.by,
                )
                if proj_tier == 'release':
                    raise ValueError(
                        f'release 项目严禁为无完整渲染溯源 (unknown_lineage) 的外部文件登记批准: {resolved_file}'
                    )

    # Determine effective (shot, version) for approval/exception rows (MAJOR-R3-4: Gate 9 defaults to MASTER / stem)
    if is_clip_gate:
        eff_app_shot = (a.shot or a.job or '').strip() or None
        eff_app_ver = (a.version or 'v001').strip() or None
    elif is_master_gate_target:
        eff_app_shot = (a.shot or 'MASTER').strip()
        eff_app_ver = (a.version or (resolved_file.stem if resolved_file is not None else 'master')).strip()
    elif a.kind == 'exception' and (is_clip_gate_target or a.job):
        eff_app_shot = (a.shot or a.job or '').strip() or None
        eff_app_ver = (a.version or ('v001' if eff_app_shot else '')).strip() or None
    else:
        eff_app_shot = a.shot
        eff_app_ver = a.version

    eff_gate_val = '交付' if gate_norm == '终版' else a.gate
    row = state_db.record_approval(
        proj_dir,
        gate=eff_gate_val,
        scope=a.scope,
        quote=a.quote,
        recorded_by=a.by,
        kind=a.kind,
        shot=eff_app_shot,
        version=eff_app_ver,
        inputs=inputs_list,
        output_sha256=out_sha,
        exception_item=a.exception_item,
    )

    if is_clip_gate and out_sha and out_sha not in ('', '无文件'):
        shot_id = str(eff_app_shot)
        ver_id = str(eff_app_ver or 'v001')
        sync_val = '不适用' if getattr(a, 'sync_na_reason', None) else '你确认'
        na_reasons = {'sync': a.sync_na_reason} if getattr(a, 'sync_na_reason', None) else None
        state_db.record_version_state(
            proj_dir,
            shot=shot_id,
            version=ver_id,
            file_sha256=out_sha,
            file_path=resolved_file,
            execution='成功',
            identity='你确认',
            geometry='你确认',
            art='通过',
            sync=sync_val,
            selection='入选',
            full_speed_watched=not bool(getattr(a, 'unwatched', False)),
            p0_open_count=0,
            hard_checks=hard_checks,
            na_reasons=na_reasons,
            approval_id=row['id'],
            recorded_by=a.by,
        )
        target_gate = 'clip_to_rough_cut' if getattr(a, 'unwatched', False) else 'clip_to_final_edit'
        ok_clip, clip_reasons, _ = state_db.gate(
            target_gate,
            proj_dir,
            shot=shot_id,
            version=ver_id,
            file_path=resolved_file,
            file_sha256=out_sha,
            project_license_tier=proj_tier,
        )
        require(ok_clip, f'镜头登记后未通过 {target_gate} 校验: ' + '; '.join(clip_reasons))
    elif is_master_gate and resolved_file is not None and out_sha and out_sha not in ('', '无文件'):
        m_shot = str(eff_app_shot or 'MASTER')
        m_ver = str(eff_app_ver or resolved_file.stem)
        prev_vs = state_db.get_latest_version_state(proj_dir, shot=m_shot, version=m_ver, file_sha256=out_sha)
        prev_hard: dict[str, str] = {}
        prev_na = None
        if prev_vs is not None:
            try:
                prev_hard = dict(json.loads(prev_vs.get('hard_checks_json') or '{}'))
            except ValueError:
                prev_hard = {}
            try:
                loaded_na = json.loads(prev_vs.get('na_reasons_json') or '{}')
                prev_na = loaded_na if loaded_na else None
            except ValueError:
                prev_na = None
        if getattr(a, 'hard_checks', None):
            hc_raw = str(a.hard_checks).strip()
            hc_obj = read(Path(hc_raw)) if not hc_raw.startswith('{') and Path(hc_raw).is_file() else json.loads(hc_raw)
            require(isinstance(hc_obj, dict), '--hard-checks 必须为 JSON 对象')
            for hk, hv in hc_obj.items():
                hks, hvs = str(hk), str(hv)
                if hks in prev_hard and _is_fail_status(prev_hard[hks]) and not _is_fail_status(hvs):
                    continue
                prev_hard[hks] = hvs
        state_db.record_version_state(
            proj_dir,
            shot=m_shot,
            version=m_ver,
            file_sha256=out_sha,
            file_path=resolved_file,
            execution='成功',
            identity=str(prev_vs['identity']) if prev_vs and prev_vs.get('identity') not in (None, '未检查') else '你确认',
            geometry=str(prev_vs['geometry']) if prev_vs and prev_vs.get('geometry') not in (None, '未检查') else '你确认',
            art='通过',
            sync=str(prev_vs['sync']) if prev_vs and prev_vs.get('sync') not in (None, '未检查') else '你确认',
            selection='入选',
            full_speed_watched=not bool(getattr(a, 'unwatched', False)),
            p0_open_count=int(prev_vs['p0_open_count']) if prev_vs and prev_vs.get('p0_open_count') is not None else 0,
            hard_checks=prev_hard if prev_hard else None,
            na_reasons=prev_na,
            approval_id=row['id'],
            recorded_by=a.by,
        )

    if a.stage_gate is not None:
        st_label = '代办通过' if a.kind == 'delegate' else '已批准'
        if int(a.stage_gate) == 4:
            raw_g = str(a.gate).strip()
            is_whole_g4 = (
                (
                    ':' not in raw_g
                    and raw_g not in state_db.GATE_4_SUBITEM_ALIASES
                    and state_db._parse_gate_head(raw_g) == 4
                )
                or (
                    ':' in raw_g
                    and raw_g.split(':', 1)[1].strip().lower() in ('', '全部', 'all', '*')
                )
            )
            gnum_chk, g4_subs = state_db.normalize_gate_4_subitems(raw_g)
            if not is_whole_g4 and gnum_chk == 4 and g4_subs:
                for sub in sorted(g4_subs):
                    state_db.record_stage_gate(
                        proj_dir,
                        gate_num=4,
                        subitem=sub,
                        status=st_label,
                        approval_id=row['id'],
                        note=a.scope,
                        recorded_by=a.by,
                    )
            else:
                state_db.record_stage_gate(
                    proj_dir,
                    gate_num=4,
                    status=st_label,
                    approval_id=row['id'],
                    note=a.scope,
                    recorded_by=a.by,
                )
        else:
            state_db.record_stage_gate(
                proj_dir,
                gate_num=a.stage_gate,
                status=st_label,
                approval_id=row['id'],
                note=a.scope,
                recorded_by=a.by,
            )

    print(json.dumps(row, ensure_ascii=False))


def cmd_revoke(a):
    proj_dir = resolve_project_dir(a.project)
    raw_id = str(a.approval_id).strip().lstrip('#')
    require(raw_id.isdigit(), f'无效批准编号: {a.approval_id}')
    rev_row = state_db.revoke(proj_dir, int(raw_id), a.quote, a.by)
    ev = state_db.evaluate_approvals(proj_dir)
    out = {
        'revoke_record': rev_row,
        'revoked_ids': sorted(ev['revoked_ids']),
        'cascade_revoked_ids': sorted(ev['cascade_revoked_ids']),
    }
    print(json.dumps(out, ensure_ascii=False))


def inspector():
    entries = read(SYS / 'config/bin-inventory.json')
    qc = read(SYS / 'config/qc-runtime.json')
    for root, files in [(ROOT, entries), (SYS / 'qc/lib312', qc['paths'])]:
        for rel, h in files.items():
            p = root / rel
            require(
                p.resolve().is_relative_to(root.resolve())
                and p.is_file()
                and not p.is_symlink()
                and sha(p) == h,
                f'组件校验失败 {p}',
            )
    print('runtime files verified', len(entries), 'qc verified', len(qc['paths']))


def history(project_dir=None):
    base = PROJECT if project_dir is None else resolve_project_dir(project_dir)
    q = base / 'handoff'
    if not q.is_dir():
        return 0, None, None
    events = sorted(q.glob('*.json'))
    count = 0
    prev = None
    last = None
    for i, name in enumerate(events, 1):
        require(name.name == f'{i:06d}.json', '交接记录序号缺失')
        data = read(name)
        require(data['revision'] == i and data['previous_sha256'] == prev, '交接记录断开')
        count = i
        prev = sha(name)
        last = data
    return count, prev, last


def relay(a):
    require(a.text.strip() and a.next_step.strip(), '请写明已经完成的事与下一步')
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    n, prior, _ = history(proj_dir)
    require(a.after == n, '已有其他端更新。先运行 status 读取新进度')
    entry = dict(
        revision=n + 1,
        previous_sha256=prior,
        host=a.host,
        summary=a.text,
        next_step=a.next_step,
        recorded_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    retry_count = getattr(a, 'retry_count', None)
    if retry_count is not None:
        require(0 <= int(retry_count) <= 3, f'retry_count 必须在 0..3 之间，收到 {retry_count}')
        entry['retry_count'] = int(retry_count)
    for opt_key in ('chosen', 'rationale', 'stop_kind', 'rules_version', 'waiting_on'):
        val = getattr(a, opt_key, None)
        if val is not None:
            entry[opt_key] = str(val)
    unverified = getattr(a, 'unverified', None)
    if unverified is not None:
        entry['unverified'] = [str(item) for item in unverified]

    handoff_schema_path = SYS / 'skills/live-action-mv/templates/handoff.schema.json'
    if handoff_schema_path.is_file():
        import shots as shots_mod

        h_errs = shots_mod.validate_against_schema(entry, read(handoff_schema_path))
        require(not h_errs, f'交接记录未通过 handoff.schema.json 校验: {"; ".join(h_errs)}')

    project_handoff = proj_dir / 'handoff'
    project_handoff.mkdir(exist_ok=True, parents=True)
    save(project_handoff / f'{n+1:06d}.json', entry)
    print('revision', n + 1)


def _format_job_status_line(
    p: Path,
    eval_tier: str,
    *,
    has_db: bool,
    ev: dict,
    active_sel_shas: set[str],
    revoked_sel_shas: set[str],
    check_proj_revocation: bool,
) -> str:
    state = '未完成'
    if (p / 'qa.json').is_file():
        try:
            q_obj = read(p / 'qa.json')
            verdict = identity_eval.evaluate_qa_payload(
                q_obj,
                license_tier=eval_tier,
                metrics_csv_path=p / 'metrics.csv',
                db=DB,
                root=ROOT,
            )
            state = f"{verdict['machine_screen']} ({verdict['tier']})"
        except (ValueError, KeyError, OSError) as exc:
            state = f'qa异常 ({exc})'
    elif (p / 'song.json').is_file():
        state = '音频段'
    elif (p / 'result.json').is_file():
        state = '未复核'
    if (p / 'selection.json').is_file():
        try:
            sel_doc = read(p / 'selection.json')
            inspect_selection(p, qa_gate(p.name, license_tier=eval_tier))
            sel_sha = str((sel_doc.get('evidence') or {}).get('sha256') or '').lower()
            sel_app_id = sel_doc.get('approval_id')
            if check_proj_revocation and sel_app_id is not None and int(sel_app_id) in ev['revoked_ids']:
                state += ' / 批准已撤销'
            elif (
                check_proj_revocation
                and has_db
                and sel_sha
                and (sel_sha in revoked_sel_shas or sel_sha in ev.get('revoked_output_shas', set()))
                and sel_sha not in active_sel_shas
            ):
                state += ' / 批准已撤销'
            else:
                state += ' / 已选作定妆'
        except (ValueError, KeyError, OSError):
            state += ' / 定妆选择已失效'
    return state


def status(project_arg=None):
    stop_if_not_installed(character=False)
    check_db()
    proj_dir = resolve_project_dir(project_arg)
    proj_tier = _get_project_tier_readonly(proj_dir)
    print(f'{proj_dir.name} | Tela |', DB['default'], '| available:', ','.join(DB['video']))
    print('工作区', ROOT)
    if unregistered('anchor.head-flat'):
        print('角色 还没登记母图：照 INSTALL.md 第 5 节跑 install.cmd -Character')
    if (proj_dir / 'handoff').is_dir():
        print('交接', json.dumps(history(proj_dir)[2], ensure_ascii=False))
    if (proj_dir / 'song.json').is_file():
        print('歌曲分段', json.dumps(read(proj_dir / 'song.json').get('segments', {}), ensure_ascii=False))
    if (proj_dir / 'looks.json').is_file():
        print('定妆配方', ','.join(read(proj_dir / 'looks.json').keys()))

    has_db = (proj_dir / 'state.db').is_file()
    registered_shas: set[str] = set()
    if has_db:
        md_path = state_db.ensure_state_md_fresh(proj_dir)
        ev = state_db.evaluate_approvals(proj_dir)
        conn_ro = state_db.connect(proj_dir, init_schema=False)
        try:
            for r_art in conn_ro.execute('SELECT LOWER(sha256) AS sha FROM artifacts;').fetchall():
                if r_art['sha']:
                    registered_shas.add(str(r_art['sha']).strip().lower())
        finally:
            conn_ro.close()
    else:
        md_path = proj_dir / 'STATE.md'
        ev = {'active': [], 'by_id': {}, 'revoked_ids': set(), 'revoked_output_shas': set()}

    active_apps = ev['active']
    print(f'状态账本 {md_path} | 有效批准 {len(active_apps)} 条 | 已撤销/失效 {len(ev["revoked_ids"])} 条')
    for app in active_apps:
        sha_disp = (app['output_sha256'][:16] + '…') if app.get('output_sha256') else '无文件'
        print(
            f"  批准 #{app['id']} [{app['kind']}] gate={app['gate']} scope={app['scope']} "
            f"sha256={sha_disp} by={app['recorded_by']} 原话={json.dumps(app['quote'], ensure_ascii=False)}"
        )

    lock_state = job_proc.GpuLock.inspect(ROOT / 'var/gpu.lock')
    if lock_state['locked']:
        print('显卡锁 占用中', json.dumps(lock_state['metadata'], ensure_ascii=False))

    still_sel_gates = state_db._STILL_SELECTION_GATES

    def _is_still_gate(g_raw) -> bool:
        gs = str(g_raw or '').strip()
        return gs in still_sel_gates or gs.lower() in still_sel_gates

    active_sel_shas = {
        (row.get('output_sha256') or '').lower()
        for row in active_apps
        if row.get('kind') == 'approval' and row.get('output_sha256') and _is_still_gate(row.get('gate'))
    }
    revoked_sel_shas = {
        (row.get('output_sha256') or '').lower()
        for row in (ev.get('by_id') or {}).values()
        if row.get('kind') == 'approval'
        and row.get('effective_status') != 'active'
        and row.get('output_sha256')
        and _is_still_gate(row.get('gate'))
    }

    if JOBS.is_dir():
        own_jobs: list[Path] = []
        global_jobs: list[tuple[Path, str | None]] = []
        for p in sorted(JOBS.iterdir()):
            if not p.is_dir():
                continue
            job_owner: str | None = None
            for meta_name in ('plan.json', 'qa.json', 'selection.json'):
                mp = p / meta_name
                if mp.is_file():
                    try:
                        m_obj = read(mp)
                        if isinstance(m_obj, dict):
                            pv = m_obj.get('project')
                            if isinstance(pv, str) and pv.strip():
                                job_owner = pv.strip()
                                break
                    except (OSError, ValueError):
                        pass
            if job_owner is None and registered_shas:
                job_shas: set[str] = set()
                for rname, keys in (
                    ('result.json', ('sha256', 'final_sha256', 'raw_sha256')),
                    ('qa.json', ('input_sha256', 'raw_sha256')),
                ):
                    rp = p / rname
                    if rp.is_file():
                        try:
                            robj = read(rp)
                            if isinstance(robj, dict):
                                for k in keys:
                                    sv = robj.get(k)
                                    if isinstance(sv, str) and sv.strip():
                                        job_shas.add(sv.strip().lower())
                        except (OSError, ValueError):
                            pass
                if job_shas & registered_shas:
                    job_owner = proj_dir.name

            if job_owner == proj_dir.name:
                own_jobs.append(p)
            else:
                global_jobs.append((p, job_owner))

        print(f'本片已登记/归属作业 ({proj_dir.name}):')
        if own_jobs:
            for p in own_jobs:
                st_str = _format_job_status_line(
                    p,
                    proj_tier,
                    has_db=has_db,
                    ev=ev,
                    active_sel_shas=active_sel_shas,
                    revoked_sel_shas=revoked_sel_shas,
                    check_proj_revocation=True,
                )
                print(p.name, st_str)
        else:
            print('  (无)')

        print('全局历史 var\\jobs\\（未标归属/他片作业，不代表本片进度）:')
        if global_jobs:
            for p, owner_name in global_jobs:
                hist_tier = 'internal'
                if owner_name:
                    try:
                        owner_dir = resolve_project_dir(owner_name)
                        if (owner_dir / 'state.db').is_file():
                            hist_tier = _get_project_tier_readonly(owner_dir)
                    except (ValueError, OSError):
                        hist_tier = 'internal'
                st_str = _format_job_status_line(
                    p,
                    hist_tier,
                    has_db=has_db,
                    ev=ev,
                    active_sel_shas=active_sel_shas,
                    revoked_sel_shas=revoked_sel_shas,
                    check_proj_revocation=False,
                )
                print(p.name, st_str)
        else:
            print('  (无)')


def table():
    for name, v in PROFILES.items():
        modes = []
        for option in ('direct', 'x2', 'split', 'super'):
            try:
                recipe(name, option, 'off')
                modes.append(option)
            except ValueError:
                pass
        print(name, v[0], v[1], v[2], v[3] or 'no-lora', ','.join(modes))
    print('配方允许组合并不代表实拍通过。双采 12+4 只属于 base16。')


def film(a):
    if a.model == 'v3':
        require(a.trial, 'Singularity V3 只允许显式 --trial 复赛')
        activate_challenger()
    check_db()
    proj_dir = resolve_project_dir(getattr(a, 'project', None))
    proj_tier = _get_project_tier_readonly(proj_dir)

    dest = path_id(a.job)
    photodir = path_id(a.photo)
    photo = photodir / 'portrait.png'
    photo_res = read(photodir / 'result.json')
    photo_purpose = read(photodir / 'purpose.json') if (photodir / 'purpose.json').is_file() else {}
    require(sha(photo) == photo_res['sha256'], '定妆图指纹变化')
    proof = qa_gate(a.photo, license_tier=proj_tier)
    require(proof['type'] == 'still', '只能使用静态定妆')
    if not a.trial and not a.plan:
        require(
            not photo_res.get('trial') and not photo_purpose.get('trial'),
            '试拍定妆 (--trial) 严禁用于正式视频生成',
        )
        require((photodir / 'selection.json').is_file(), '定妆尚未选定。如只做技术测试使用 --trial')
        inspect_selection(photodir, proof)
        sel_data = read(photodir / 'selection.json')
        ok, reasons, _ = state_db.gate(
            'still_to_video',
            proj_dir,
            shot=sel_data.get('shot'),
            version=sel_data.get('version'),
            file_path=photo,
            file_sha256=proof['sha256'],
        )
        require(ok, '定妆未通过 state.db 放行门禁 (still_to_video): ' + '; '.join(reasons))

    src = path_id(a.song)
    record = read(src / 'song.json')
    drive, mix = src / 'drive.wav', src / 'mix.wav'
    frames = record['frames']
    require(record['fps'] == 24 and 39 <= frames <= 226 and (frames - 5) % 17 == 0, '帧数应遵循 17k+5')
    require(sha(drive) == record['drive'] and sha(mix) == record['mix'], '音源校验失败')
    with wave.open(str(drive), 'rb') as f:
        require(
            f.getframerate() == 32000
            and f.getnchannels() == 2
            and f.getsampwidth() == 2
            and abs(f.getnframes() - frames * 32000 / 24) <= 1,
            '主唱需 32k 双声道 PCM16，与影片同长',
        )
    verses = {s: s for s in ('hook', 'verse', 'irisA', 'irisB', 'irisC', 'irisD')}
    if a.prompt in verses and (proj_dir / 'song.json').is_file():
        require(verses[a.prompt] == record['segment'], '唱段提示与音轨不一致')
    if a.prompt.startswith('iris') and (proj_dir / 'prompts' / f'{a.prompt}Look.txt').is_file():
        require(
            project_file(a.prompt + 'Look', proj_dir) in [Path(q) for q in read(photodir / 'plan.json')['source_sha256']],
            '请为本镜单独定妆，禁止挪用其他造型',
        )
    if (proj_dir / 'song.json').is_file():
        locked = read(proj_dir / 'song.json')
        require(
            locked['inputs'] == record['inputs']
            and locked['segments'][record['segment']] == {'start': record['start_frame'], 'frames': frames},
            '音乐时钟与项目文件不匹配',
        )

    prompt = project_file(a.prompt, proj_dir)
    txt = prompt.read_text('utf8')
    audio_style = getattr(a, 'audio_style', 'auto')
    resolved_style, style_warnings = validate_audio_prompt_style(txt, audio_style)
    for w_msg in style_warnings:
        print(f'LMV warning | {w_msg}', file=sys.stderr)

    n, sampler, shift, lora, knots, s1, w, h, W, H = recipe(
        a.profile, a.mode, a.cache, a.control is not None
    )
    model = DB['video'][a.model]
    require(asset(model).resolve().parent == (MODELS / 'diffusion_models').resolve(), '主权重越出指定目录')
    used = ['tela', 'ffmpeg', 'ffprobe', model, 'video.vae', 'sound.vae', 'text.shared8', 'text.plato']
    inputs = [photo, drive, mix, prompt]

    def fn(k):
        return asset(k).name

    raw = dest / 'candidate.mp4'
    if resolved_style in ('b', 'c'):
        audio_cli = ['--ref', drive, '--audio', 'forced']
    else:
        audio_cli = ['--audio', drive]

    cmd = [
        asset('tela'),
        'render',
        '--models',
        MODELS,
        '--offline',
        '--preview',
        'off',
        '--preload-codecs',
        'off',
        '--gpu-limit',
        f'{a.duty}%',
        '--vram-budget',
        f'{a.vram}gb',
        '--ram-budget',
        '28gb',
        '--spill-dir',
        ROOT / 'var/spill',
        '--checkpoint',
        fn(model),
        '--quant',
        'dit=int8',
        '--quant',
        'text=int8',
        '--text-encoder',
        fn('text.shared8'),
        '--plato-key',
        fn('text.plato'),
        '--quant',
        'vae-video-dec=int8',
        '--video-vae',
        fn('video.vae'),
        '--video-vae-decode',
        fn('video.vae'),
        '--audio-vae',
        fn('sound.vae'),
        '--metadata',
        'sidecar',
        '--seed',
        a.seed,
        '--ref',
        os.path.relpath(photo, dest) + ':' + a.ref_size,
        *audio_cli,
        '--size',
        f'{w}x{h}',
        '--frames',
        frames,
        '--prompt',
        '@' + str(prompt),
        '--crf',
        '12',
        '--pix-fmt',
        'yuv444p',
        '--spectral',
        'on' if a.cache == 'spectral' else 'off',
        '--spark',
        'on' if a.cache == 'spark' else 'off',
        '--ref-cache',
        'dna' if a.cache == 'dna' else 'off',
        '--step-cache',
        'liteca' if a.cache == 'liteca' else 'off',
        '-o',
        raw,
        '--lora',
        fn(lora) + ':1.0:fold' if lora else 'none',
        '--sampler',
        sampler,
        '--cfg',
        '1',
        '--shift',
        shift,
    ]
    if lora:
        used.append(lora)
    if not a.loose:
        cmd += ['--first-frame', photo]
    cmd += ['--knots', knots] if knots else ['--steps', n]
    if a.mode != 'direct':
        used.append('up.3d')
        up = fn('up.3d') + (f':{s1}+{n-s1}:size={W}x{H}' if a.mode != 'x2' else ':x2')
        cmd += ['--latent-upscaler', up]
    if a.control:
        guide = a.control.resolve(strict=True)
        validate_clip(guide, w, h, frames)
        require(len(inspect_media(guide)['streams']) == 1, '请用无声控制片')
        used.append('video.control')
        inputs.append(guide)
        cmd += ['--controlnet', fn('video.control') + ':0.5:0.0:0.7', '--control', guide]
    for k in used:
        asset(k)
    _check_project_release_models(proj_dir, used)
    _run_pre_gpu_lint('video', cmd, used, trial=bool(a.trial), proj_tier=proj_tier, audio_style=resolved_style)
    if a.plan:
        print(json.dumps(cmdstrings(cmd), ensure_ascii=False))
        return
    _require_gpu_render_auth(proj_dir, '出视频')

    launch(cmd, dest, inputs, used, 3600, project=proj_dir.name)
    finish(dest, frames, mix, fn(model), a.seed, w, h, W, H, a.mode, n, s1)
    meta_opts = read(dest / 'candidate.json')['options']
    require(
        f'gpu-limit={a.duty}%' in meta_opts and f'vram-budget={a.vram}gb' in meta_opts,
        '运行预算与计划不符',
    )
    save(
        dest / 'purpose.json',
        dict(
            still=proof,
            trial=a.trial,
            approved=False,
            profile=a.profile,
            mode=a.mode,
            cache=a.cache,
            duty=a.duty,
            vram=a.vram,
            audio_style=resolved_style,
        ),
    )
    res_rec = read(dest / 'result.json')
    is_trial_clip = bool(a.trial or photo_res.get('trial') or photo_purpose.get('trial'))
    if state_db.get_project_meta(proj_dir) is None:
        state_db.init_project(proj_dir, license_tier=proj_tier, recorded_by='system')
    for clip_file, clip_sha in ((dest / 'candidate.mp4', res_rec['raw_sha256']), (dest / 'master.mp4', res_rec['final_sha256'])):
        _register_job_lineage(
            proj_dir,
            dest,
            clip_file,
            clip_sha,
            kind='clip',
            is_trial=is_trial_clip,
            extra_parent_shas=[proof['sha256']],
            recorded_by='system',
        )


def finish(dest, frames, mix, model, seed, w, h, W, H, mode, n, s1):
    raw = dest / 'candidate.mp4'
    out = dest / 'master.mp4'
    meta = read(dest / 'candidate.json')
    log = (dest / 'engine.log').read_text('utf8', errors='replace')
    require(
        meta.get('model') == model
        and meta.get('seed') == seed
        and meta.get('frames') == frames
        and meta['tela_version'] == '0.5.25',
        '检查引擎返回的模型、种子、长度和版本',
    )
    loads = dict(re.findall(r'^model (\w+)=(.*?) \[.*?\]\s*$', log, re.M))
    wanted = {
        'checkpoint': MODELS / 'diffusion_models' / model,
        'text_encoder': asset('text.shared8'),
        'plato_key': asset('text.plato'),
        'video_vae_decode': asset('video.vae'),
        'audio_vae': asset('sound.vae'),
    }
    if mode != 'direct':
        wanted['latent_upscaler'] = asset('up.3d')
    actual = read(dest / 'plan.json')
    choices = [k for k in actual['asset_pins'] if k.startswith('speed.')]
    require(len(choices) <= 1, '多支加速权重')
    if choices:
        wanted['lora'] = asset(choices[0])
    else:
        require('lora' not in loads, '非预期 LoRA')
    for k, p in wanted.items():
        require(k in loads and Path(loads[k]).resolve() == p.resolve(), f'实际加载文件不符 {k} {loads.get(k)}')
    require(
        log.count('audio_refs count=1 mode=forced') == (2 if mode in ('split', 'super') else 1),
        '检查双采的人声条件和窗口',
    )
    require(meta['cfg'] == 1 and meta['pix_fmt'] == 'yuv444p', '渲染配置不符')
    raw_info = validate_clip(raw, W, H, frames)
    require(raw_info['pix_fmt'] == 'yuv444p', '母片像素格式不符')
    opts = meta['options']
    args0 = actual['argv']
    for k in (
        'lora',
        'sampler',
        'shift',
        'spectral',
        'spark',
        'step-cache',
        'ref-cache',
        'knots',
        'gpu-limit',
        'vram-budget',
    ):
        if '--' + k in args0:
            require(k + '=' + args0[args0.index('--' + k) + 1] in opts, f'实跑选项不符 {k}')
    require(
        f'steps={n}' in opts or any(x.startswith('knots=') and len(x[6:].split(',')) == n + 1 for x in opts),
        '采样步数不符',
    )
    if mode in ('split', 'super'):
        require(any(x.endswith(f':{s1}+{n-s1}:size={W}x{H}') for x in opts), '双采比例不符')
        require(f'latent_upscaler src={w}x{h} dst={W}x{H}' in log, '没有在日志中识别到放大')
    vf = (
        'crop=1920:1080:0:4'
        if W == 1920
        else 'crop=2304:1296:0:24,scale=1920:1080:flags=lanczos'
        if W == 2304
        else 'crop=960:540:0:2'
    )
    args = ffmpeg(
        [
            '-i',
            raw,
            '-i',
            mix,
            '-map',
            '0:v:0',
            '-map',
            '1:a:0',
            '-map_metadata',
            '-1',
            '-vf',
            vf + ',setsar=1,format=yuv420p',
            '-c:v',
            'libx264',
            '-preset',
            'medium',
            '-threads',
            '5',
            '-crf',
            '12',
            '-c:a',
            'aac',
            '-b:a',
            '256k',
            '-ar',
            '48000',
            '-movflags',
            '+faststart',
            out,
        ]
    )
    vi = validate_clip(out, 1920 if W >= 1920 else 960, 1080 if W >= 1920 else 540, frames)
    au = stream(out, 'audio')
    require(
        int(au['sample_rate']) == 48000
        and abs(float(au['duration']) - frames / 24) < 0.024
        and abs(float(au['start_time']) - float(vi['start_time'])) < 0.002,
        '检查 AAC 轨和起点',
    )
    save(
        dest / 'result.json',
        dict(
            model=model,
            seed=seed,
            steps=n,
            mode=mode,
            split=[s1, n - s1] if mode in ('split', 'super') else None,
            raw=raw_info,
            final=vi,
            raw_sha256=sha(raw),
            final_sha256=sha(out),
            audio_s=au['duration'],
            audio_pts=au['start_time'],
            ffmpeg=args,
            forced_passes=log.count('audio_refs count=1 mode=forced'),
            engine_log_sha256=sha(dest / 'engine.log'),
        ),
    )
    print('完成', out)


def witness(path):
    plan = read(path / 'plan.json')
    result = read(path / 'result.json')
    cmd = plan['argv'].copy()
    require(cmd[1] == 'render' and cmd.count('--checkpoint') == cmd.count('-o') == 1, '渲染命令不完整')
    ck = cmd.index('--checkpoint') + 1
    require(cmd[ck] == result['model'] and Path(cmd[cmd.index('-o') + 1]).parent == path, '模型或目标被改写')
    for flag in ['--checkpoint', '-o']:
        cmd[cmd.index(flag) + 1] = '*'
    common = {k: v for k, v in plan['asset_pins'].items() if k not in ('video.h3', 'video.v3')}
    main = [v for k, v in plan['asset_pins'].items() if k in ('video.h3', 'video.v3')]
    require(len(main) == 1 and plan.get('measurement') == 'full sha256 before rendering', '需要实际验过每一份权重的指纹')
    require(
        sha(path / 'master.mp4') == result['final_sha256']
        and sha(path / 'candidate.mp4') == result['raw_sha256']
        and sha(path / 'engine.log') == result['engine_log_sha256'],
        '媒体或日志已改变',
    )
    data = read(path / 'candidate.json')
    return main[0], dict(
        argv=cmd,
        inputs=plan['source_sha256'],
        other_assets=common,
        retained_prompt=data['prompt'],
        seed=data['seed'],
        refs=data['refs'],
        mode=result['mode'],
        steps=result['steps'],
        calls=result['forced_passes'],
        split=result['split'],
        raw=result['raw'],
        final=result['final'],
    )


def compare(a):
    left, right = path_id(a.left), path_id(a.right)
    h1, replay1 = witness(left)
    h2, replay2 = witness(right)
    require(h1 != h2, '两份主权重内容相同')
    require(
        replay1 == replay2,
        '对照组差异超限 ' + ','.join(k for k in replay1 if replay1[k] != replay2.get(k)),
    )
    require(replay1['steps'] == 16 and replay1['split'] == [12, 4] and replay1['calls'] == 2, '不是 12+4 真歌双采')
    path = left / ('paired-' + a.right + '.json')
    obj = dict(left=a.left, right=a.right, checkpoints=[h1, h2], only_changed=['--checkpoint', '-o'], context=replay1)
    if path.exists():
        require(read(path) == obj, '此前的对照记录不同')
    else:
        save(path, obj)
    print('同条件对照通过', a.left, a.right)


def _dispatch_forwarded(op: str, rest_argv: list[str]) -> int:
    mod_name, prefix = FORWARDED_TOOLS[op]
    call_argv = list(prefix or []) + list(rest_argv)
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as exc:
        if exc.name == mod_name:
            raise RuntimeError(f'子命令 {op} 对应的模块 system\\tools\\{mod_name}.py 尚未安装') from exc
        raise
    fn = getattr(mod, 'main', None)
    require(callable(fn), f'{mod_name}.py 缺少可调用的 main(argv)')
    rc = fn(call_argv)
    return int(rc) if isinstance(rc, int) else 0


DB = read(SYS / 'config/registry.json')


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in FORWARDED_TOOLS:
        return _dispatch_forwarded(raw_argv[0], raw_argv[1:])

    ap = argparse.ArgumentParser(description='LMV | 九闸 NineGates：Tela + MiniMax-H3 真人 MV 工作流')
    sub = ap.add_subparsers(dest='op', required=True)

    p = sub.add_parser('status', help='查看项目进度、有效批准账本与作业状态')
    p.add_argument('--project', default=None, help='项目目录或项目 ID（默认 DEMO-R1）')

    sub.add_parser('profiles', help='列出 Tela 视频档位与双采模式组合')

    p = sub.add_parser('handoff', help='写入跨客户端追加式交接记录')
    p.add_argument('--host', required=True, choices=['codex', 'claude', 'agy', 'operator'])
    p.add_argument('--after', required=True, type=int)
    p.add_argument('--text', required=True)
    p.add_argument('--next-step', required=True)
    p.add_argument('--project', default=None, help='项目目录或项目 ID（默认 DEMO-R1）')
    p.add_argument('--chosen', default=None, help='可选：已选方案名称')
    p.add_argument('--rationale', default=None, help='可选：选案理由或依据')
    p.add_argument('--unverified', nargs='*', default=None, help='可选：尚未验证事项列表')
    p.add_argument('--stop-kind', choices=['none', 'strike_3', 'tool_limit_verified', 'blocker'], default=None, help='可选：停步类型')
    p.add_argument('--retry-count', type=int, default=None, help='可选：当前重试计次 (0..3)')
    p.add_argument('--rules-version', default=None, help='可选：规则版本号')
    p.add_argument('--waiting-on', default=None, help='可选：等待用户决定事项')

    p = sub.add_parser('approve', help='登记用户原话批准、代办或单文件单项破例 (state.db)')
    p.add_argument('--project', default=None, help='项目目录或项目 ID（默认 DEMO-R1）')
    p.add_argument('--kind', choices=['approval', 'delegate', 'exception'], default='approval')
    p.add_argument('--gate', required=True, help='闸门或授权类型（如 方案/出图/出视频/1..9/定妆/视频/交付）')
    p.add_argument('--scope', required=True, help='授权范围（哪几镜、几张、哪一项）')
    p.add_argument('--quote', required=True, help='用户对话原话（严禁敷衍词）')
    p.add_argument('--by', default='operator', help='记录端（operator/claude/codex/agy）')
    p.add_argument('--shot', default=None)
    p.add_argument('--version', default=None)
    p.add_argument('--job', default=None, help='可选：从 var\\jobs\\<job> 自动绑定产物哈希 (视频默认绑 candidate.mp4)')
    p.add_argument('--file', default=None, help='可选：从磁盘文件自动计算绑定 SHA-256')
    p.add_argument('--sha256', default=None, help='输出文件 64 位 SHA-256 或 无文件')
    p.add_argument('--inputs', nargs='*', default=None, help='上游输入 SHA-256 或依赖批准编号')
    p.add_argument('--exception-item', default=None, help='破例放行项（仅 --kind exception 时必填）')
    p.add_argument('--stage-gate', type=int, choices=range(1, 10), default=None, help='同步写入流程闸门 1..9')
    p.add_argument('--record-clip-state', action='store_true', help='显式登记视频镜头 candidate.mp4 的入选七维状态')
    p.add_argument('--unwatched', action='store_true', help='标记尚未完成原速完整看片 (full_speed_watched=0)')
    p.add_argument('--sync-na-reason', default=None, help='非演唱镜头口型不适用原因（绑定本条用户批准）')
    p.add_argument('--hard-checks', default=None, help='可选：16.4 硬检查项 JSON 对象或路径')

    p = sub.add_parser('revoke', help='撤销某条批准并级联作废依赖它的下游放行 (state.db)')
    p.add_argument('approval_id', help='要撤销的批准编号（如 3 或 #3）')
    p.add_argument('--quote', required=True, help='用户撤销原话')
    p.add_argument('--by', default='operator', help='记录端（operator/claude/codex/agy）')
    p.add_argument('--project', default=None, help='项目目录或项目 ID（默认 DEMO-R1）')

    p = sub.add_parser('select', help='核验八处放大记录并登记用户选定的定妆图 (state.db + golden.jsonl)')
    p.add_argument('job')
    p.add_argument('--reviewer', required=True)
    p.add_argument('--note', required=True, help='用户选图原话与理由')
    p.add_argument('--eight-parts', default=None, help='八处放大 JSON 文件路径或 JSON 字符串')
    p.add_argument('--accessories-ok', action='store_true', help='显式确认固定配饰件数与人物自身左右无误')
    p.add_argument('--accessories', choices=['auto', '通过', '未检查', '失败'], default='auto')
    p.add_argument('--project', default=None, help='项目目录或项目 ID（默认 DEMO-R1）')
    p.add_argument('--shot', default=None, help='镜头或造型编号（默认同 job 名）')
    p.add_argument('--version', default='v001', help='版本号（默认 v001）')
    p.add_argument('--no-copy', action='store_true', help='不复制定妆副本到项目目录')
    p.add_argument('--golden-out', default=None, help=argparse.SUPPRESS)

    p = sub.add_parser('compare', help='校验同条件双底模 A/B 对照记录')
    p.add_argument('left')
    p.add_argument('right')

    p = sub.add_parser('check', help='核对登记表权重、二进制组件与系统资源')
    p.add_argument('--sha', action='store_true')
    p.add_argument('--all', action='store_true')

    p = sub.add_parser('song', help='按 24fps/48kHz 时钟裁切干声 drive.wav 与混音 mix.wav')
    p.add_argument('job')
    p.add_argument('--segment', default='hook')
    p.add_argument('--project', default=None, help='项目目录或项目 ID（默认 DEMO-R1）')

    still_allow_stock = '--trial' in raw_argv
    p = sub.add_parser('still', help='运行定妆生图（生产固定 texture VAE；stock 仅限 --trial）')
    p.add_argument('job')
    p.add_argument('--look', default='glass')
    p.add_argument('--seed', type=int, default=138021)
    p.add_argument(
        '--vae',
        choices=['texture', 'stock'] if still_allow_stock else ['texture'],
        default='texture',
        help='生产固定 texture；stock 仅在同时传 --trial 时开放对照',
    )
    p.add_argument('--trial', action='store_true', help='技术试拍（产物永久标记 trial，不进成片）')
    p.add_argument('--project', default=None)

    p = sub.add_parser('video', help='运行 Tela H3 真歌驱动视频渲染')
    p.add_argument('job')
    p.add_argument('--model', choices=['standard', 'v3'], default=DB['default'])
    p.add_argument('--photo', required=True, help='定妆作业名')
    p.add_argument('--song', required=True, help='音频作业名')
    p.add_argument('--prompt', default='hook')
    p.add_argument('--audio-style', choices=list(AUDIO_STYLES), default='auto', help='3.6 口型提示词写法 (auto/a/b/c/legacy)')
    p.add_argument('--seed', type=int, default=138021)
    p.add_argument('--profile', choices=sorted(PROFILES), default='base16')
    p.add_argument('--duty', type=int, choices=[65, 100], default=100)
    p.add_argument('--vram', type=int, choices=[8, 10], default=8)
    p.add_argument('--trial', action='store_true', help='技术验证。仍要过身份筛查，不代表采纳或交付')
    p.add_argument('--mode', choices=['split', 'super', 'direct', 'x2'], default='split')
    p.add_argument('--ref-size', choices=['match', 'max'], default='match')
    p.add_argument('--loose', action='store_true', help='不把同一张定妆图再作首帧约束')
    p.add_argument('--control', type=Path)
    p.add_argument('--cache', choices=['off', 'liteca', 'dna', 'spark', 'spectral'], default='off')
    p.add_argument('--plan', action='store_true')
    p.add_argument('--project', default=None)

    for fwd_name in FORWARDED_TOOLS:
        fp = sub.add_parser(fwd_name, help=f'转发至 system\\tools\\{FORWARDED_TOOLS[fwd_name][0]}.py')
        fp.add_argument('rest', nargs=argparse.REMAINDER)

    a = ap.parse_args(raw_argv)
    require(0 <= getattr(a, 'seed', 0) < 2**32, '种子必须在 uint32 范围')
    if a.op == 'check':
        stop_if_not_installed()
        check_db()
        if a.all and a.sha:
            inspector()
        required = {
            'ffmpeg',
            'ffprobe',
            'sd',
            'tela',
            'image.qwen21',
            'image.texture',
            'text.shared8',
            'up.3d',
            'text.plato',
            'anchor.head-flat',
            'video.vae',
            'sound.vae',
            DB['video'][DB['default']],
        }
        # 角色 LoRA 和正面全身母图：登记了才查
        required |= {k for k in ('image.id3250', 'anchor.body-front') if not unregistered(k)}
        roles = set(DB['assets']) if a.all else required
        skipped = 0
        for k in sorted(roles):
            if unregistered(k) or (k in OPTIONAL_ASSETS and not on_disk(k)):
                skipped += 1
                print(k, '没登记或没装（可选），跳过', flush=True)
                continue
            p_asset = asset(k, a.sha)
            print(k, p_asset.name, flush=True)
        if (PROJECT / 'song.json').is_file():
            for k, v in read(PROJECT / 'song.json')['inputs'].items():
                checked(v, True)
        else:
            print(f'没有 {PROJECT.name} 这个项目，歌曲输入没有核对')
        print('active', DB['default'], 'verified', len(roles) - skipped, 'sha256' if a.sha else 'sizes', res())
    elif a.op == 'select':
        select(a)
    elif a.op == 'approve':
        cmd_approve(a)
    elif a.op == 'revoke':
        cmd_revoke(a)
    elif a.op == 'profiles':
        table()
    elif a.op == 'status':
        status(a.project)
    elif a.op == 'handoff':
        relay(a)
    elif a.op == 'compare':
        compare(a)
    elif a.op == 'still':
        portrait(a)
    elif a.op == 'song':
        song(a)
    elif a.op == 'video':
        film(a)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except NotInstalled as err:
        print('这个工作区还没装齐，先补上再开工：')
        for line in err.lines:
            print('  ' + line)
        print('补完再跑 .\\LMV.cmd status。安装说明在 INSTALL.md。')
        sys.exit(2)
    except (OSError, RuntimeError, ValueError, KeyError, sp.CalledProcessError) as err:
        print(f'LMV stopped | {err}', file=sys.stderr)
        sys.exit(2)
