"""Offline shot review. Keep measurements only. Recognition vectors stay in RAM."""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
from pathlib import Path
import subprocess as sp
import sys

BASE = Path(__file__).resolve().parent
sys.path[:0] = [str(BASE), str(BASE.parent / 'qc/lib312')]

import job_proc  # noqa: E402
import lmv  # noqa: E402
from lmv import ROOT, DB, asset, read, require, sha, path_id  # noqa: E402
import identity_eval  # noqa: E402
import state_db  # noqa: E402

os.environ.update(job_proc.temp_env(ROOT))
os.environ['OMP_NUM_THREADS'] = '1'
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import numpy as np  # noqa: E402
import cv2  # noqa: E402
import onnxruntime as ort  # noqa: E402
import mediapipe as mp  # noqa: E402

cv2.setNumThreads(1)

VIEWS = [
    'anchor.head-flat',
    'anchor.body-upper',
    'anchor.body-front',
    'anchor.body-3q-left',
    'anchor.body-3q-right',
]


def net(k, *, license_tier='internal'):
    identity_eval.assert_release_safe_models(license_tier, [k])
    opt = ort.SessionOptions()
    opt.inter_op_num_threads = 1
    opt.intra_op_num_threads = 2
    opt.log_severity_level = 3
    opt.add_session_config_entry('session.intra_op.allow_spinning', '0')
    return ort.InferenceSession(str(asset(k, True)), opt, providers=['CPUExecutionProvider'])


def infer(session, tensor):
    return session.run(None, {session.get_inputs()[0].name: tensor})


def read_img(p):
    bgr = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
    require(bgr is not None, f'无法解析 {p}')
    return bgr


def align5(xy):
    targets = np.array(
        [
            [38.2946, 51.6963],
            [73.5318, 51.5014],
            [56.0252, 71.7366],
            [41.5493, 92.3655],
            [70.7299, 92.2041],
        ],
        np.float64,
    )
    src = xy.astype(np.float64)
    u = src - src.mean(0)
    v = targets - targets.mean(0)
    left, s, right = np.linalg.svd(u.T @ v)
    t = right.T @ left.T
    require(np.linalg.det(t) > 0 and (u * u).sum() > 1, '不可靠的脸部对齐')
    m = t * s.sum() / (u * u).sum()
    return np.column_stack((m, targets.mean(0) - m @ src.mean(0))).astype('float32')


def scalar(x):
    return round(float(x), 5) if x is not None and np.isfinite(x) else None


def visibility(bgr, points):
    luma = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype('float32')
    y = cv2.warpAffine(luma, align5(points) * 2, (224, 224))
    eye = np.hstack([y[77:122, 44:105], y[77:122, 119:180]])
    cheeks = np.hstack([y[127:153, 57:86], y[127:153, 138:167]])
    patch = y[60:155, 50:174]
    grad = cv2.magnitude(cv2.Sobel(eye, cv2.CV_32F, 1, 0), cv2.Sobel(eye, cv2.CV_32F, 0, 1)) / 8
    g = float(np.percentile(grad, 95))
    return dict(
        eye_gradient=scalar(g),
        cheek_luma=scalar(np.median(cheeks)),
        skin_250=scalar((patch >= 250).mean()),
        cheek_delta=scalar(abs(float(np.median(y[127:153, 57:86])) - float(np.median(y[127:153, 138:167])))),
        eye_contrast=scalar(eye.std()),
    )


def parity(y, x0, y0, size):
    x, y1 = round(x0) - size, round(y0) - size
    p = y[y1 - 1 : y1 + 2 * size + 1, x - 1 : x + 2 * size + 1].astype(np.float64)
    if p.shape != (2 * size + 2, 2 * size + 2):
        return None
    z = p[1:-1, 1:-1] - 0.25 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
    return scalar(np.std([z[a::2, b::2].mean() for a in (0, 1) for b in (0, 1)]))


class Cast:
    """Face detector + CHR-A01 embedder enforcing `internal` vs `release` licensing rules."""

    def __init__(self, license_tier: str = 'internal'):
        self.license_tier = identity_eval.normalize_license_tier(license_tier)
        self.detector_missing = False
        self.used_noncommercial_models: bool | None = None
        self.det = None
        self.yunet = None
        self.yunet_path: Path | None = None
        self.model_names: tuple[str, ...] = ()
        self.id_models: list = []
        self.ref = None

        if self.license_tier == 'release':
            # Section 5.3 & 12.2: NEVER load det_10g or w600k_r50 in release mode!
            self.yunet_path = identity_eval.resolve_release_yunet_path(DB, ROOT)
            if self.yunet_path is None or not hasattr(cv2, 'FaceDetectorYN'):
                self.detector_missing = True
                self.used_noncommercial_models = None
                return
            identity_eval.assert_release_safe_models('release', ['r100', str(self.yunet_path)])
            self.yunet = cv2.FaceDetectorYN.create(
                str(self.yunet_path), '', (320, 320), 0.52, 0.4, 5000
            )
            self.model_names = ('r100',)
            self.id_models = [net('r100', license_tier='release')]
            self.used_noncommercial_models = False
        else:
            self.det = net('det', license_tier='internal')
            self.model_names = ('r50', 'r100')
            self.id_models = [
                net('r50', license_tier='internal'),
                net('r100', license_tier='internal'),
            ]
            self.used_noncommercial_models = True

        refs = []
        for view in VIEWS:
            im = read_img(asset(view, True))
            found = self.faces(im)
            if not found and self.license_tier == 'release':
                padded, px, py = identity_eval.pad_black_border_25(im)
                p_found = self.faces(padded)
                found = [
                    (
                        [b[0] - px, b[1] - py, b[2], b[3]],
                        pts - np.array([[px, py]], dtype=pts.dtype),
                        sc,
                    )
                    for b, pts, sc in p_found
                ]
            require(
                len(found) >= 1 and np.linalg.norm(found[0][1][0] - found[0][1][1]) >= 30,
                view,
            )
            best = max(found, key=lambda item: item[0][2] * item[0][3])
            refs.append(self.features(im, best[1]))
        self.ref = np.stack(refs)

    def _faces_yunet(self, bgr):
        height, width = bgr.shape[:2]
        # Multi-scale (640, 1280) detection across medium/close and full-body shots (MAJOR-7),
        # with 320 fallback for ultra-large faces exceeding YuNet's ~300 px receptive field (12.2).
        boxes: list[list[float]] = []
        scores: list[float] = []
        landmarks: list[np.ndarray] = []

        for target_max in (640, 1280):
            scale = min(1.0, target_max / max(height, width))
            w_s = max(32, round(width * scale))
            h_s = max(32, round(height * scale))
            work = cv2.resize(bgr, (w_s, h_s)) if scale < 1.0 else bgr
            self.yunet.setInputSize((w_s, h_s))
            _, raw = self.yunet.detect(work)
            if raw is None or len(raw) == 0:
                continue
            for row in raw:
                bx, by, bw, bh = (
                    float(row[0]) / scale,
                    float(row[1]) / scale,
                    float(row[2]) / scale,
                    float(row[3]) / scale,
                )
                if min(bw, bh) < 42:
                    continue
                pts = np.array(
                    [
                        [row[4] / scale, row[5] / scale],
                        [row[6] / scale, row[7] / scale],
                        [row[8] / scale, row[9] / scale],
                        [row[10] / scale, row[11] / scale],
                        [row[12] / scale, row[13] / scale],
                    ],
                    dtype='float32',
                )
                boxes.append([bx, by, bw, bh])
                scores.append(float(row[14]))
                landmarks.append(pts)

        if not boxes and max(height, width) > 320:
            scale = 320 / max(height, width)
            w_s, h_s = max(32, round(width * scale)), max(32, round(height * scale))
            work = cv2.resize(bgr, (w_s, h_s))
            self.yunet.setInputSize((w_s, h_s))
            _, raw = self.yunet.detect(work)
            if raw is not None and len(raw) > 0:
                for row in raw:
                    bx, by, bw, bh = (
                        float(row[0]) / scale,
                        float(row[1]) / scale,
                        float(row[2]) / scale,
                        float(row[3]) / scale,
                    )
                    if min(bw, bh) < 42:
                        continue
                    pts = np.array(
                        [
                            [row[4] / scale, row[5] / scale],
                            [row[6] / scale, row[7] / scale],
                            [row[8] / scale, row[9] / scale],
                            [row[10] / scale, row[11] / scale],
                            [row[12] / scale, row[13] / scale],
                        ],
                        dtype='float32',
                    )
                    boxes.append([bx, by, bw, bh])
                    scores.append(float(row[14]))
                    landmarks.append(pts)

        if not boxes:
            return []
        good = np.asarray(cv2.dnn.NMSBoxes(boxes, scores, 0.52, 0.4)).ravel()
        return [(boxes[i], landmarks[i], scores[i]) for i in good]

    def faces(self, bgr):
        if self.detector_missing:
            return []
        if self.license_tier == 'release':
            return self._faces_yunet(bgr)
        height, width = bgr.shape[:2]
        scale = 640 / max(height, width)
        w, h = round(width * scale), round(height * scale)
        tile = np.zeros((640, 640, 3), dtype=np.uint8)
        tile[:h, :w] = cv2.resize(bgr, (w, h))
        tensor = cv2.dnn.blobFromImage(tile, 1 / 128, (640, 640), (127.5,) * 3, swapRB=True)
        outs = infer(self.det, tensor)
        boxes = []
        scores = []
        landmarks = []
        for idx, jump in enumerate([8, 16, 32]):
            conf = outs[idx].reshape(-1)
            hits = np.flatnonzero(conf > 0.52)
            cells = hits // 2
            span = 640 // jump
            centers = (np.column_stack((cells % span, cells // span)) * jump).astype('float32')
            dist = outs[idx + 3].reshape(-1, 4)[hits] * jump
            boxes.extend((np.column_stack((centers - dist[:, :2], dist[:, :2] + dist[:, 2:])) / scale).tolist())
            scores.extend(conf[hits].tolist())
            landmarks.extend((centers[:, None, :] + outs[idx + 6].reshape(-1, 5, 2)[hits] * jump) / scale)
        if not boxes:
            return []
        good = np.asarray(cv2.dnn.NMSBoxes(boxes, scores, 0.52, 0.4)).ravel()
        return [(boxes[i], landmarks[i], scores[i]) for i in good if min(boxes[i][2:]) >= 42]

    def features(self, bgr, xy):
        tile = cv2.warpAffine(bgr, align5(xy), (112, 112), flags=cv2.INTER_LINEAR)
        batch = cv2.dnn.blobFromImage(tile, 1 / 127.5, (112, 112), (127.5,) * 3, swapRB=True)
        vectors = []
        for model in self.id_models:
            z = infer(model, batch)[0].ravel()
            s = float(np.linalg.norm(z))
            require(z.size == 512 and math.isfinite(s) and s > 1e-6, '身份特征不可用')
            vectors.append(z / s)
        return np.stack(vectors)

    def measure(self, bgr, landmarker, ref=None, *, is_closeup: bool = False):
        if self.detector_missing:
            return {
                'license_tier': self.license_tier,
                'used_noncommercial_models': None,
                'faces': 0,
                'protagonist_faces': 0,
                'detector_status': 'release_detector_missing',
                'status': '未检查',
            }, None

        faces = self.faces(bgr)
        padded_retry = False
        if len(faces) == 0 and is_closeup:
            padded_bgr, px, py = identity_eval.pad_black_border_25(bgr)
            padded_retry = True
            p_faces = self.faces(padded_bgr)
            if p_faces:
                shift = np.array([[px, py]], dtype='float32')
                faces = [
                    ([box[0] - px, box[1] - py, box[2], box[3]], pts.astype('float32') - shift, conf)
                    for box, pts, conf in p_faces
                ]

        info: dict = {
            'license_tier': self.license_tier,
            'used_noncommercial_models': self.used_noncommercial_models,
            'faces': len(faces),
        }
        if padded_retry:
            info['padded_retry'] = True
        if len(faces) == 0:
            info['protagonist_faces'] = 0
            return info, None

        scored_candidates = []
        protagonist_count = 0
        for box, pts, conf in faces:
            d_cand = float(np.linalg.norm(pts[0] - pts[1]))
            vec_cand = None
            sim_cand = None
            r50_h = None
            r100_h = None
            if d_cand >= identity_eval.MIN_FEATURE_EYE_PX:
                try:
                    vec_cand = self.features(bgr, pts)
                    sim_cand = np.sum(self.ref * vec_cand[None, :, :], axis=2)
                    for j, mname in enumerate(self.model_names):
                        if mname == 'r50':
                            r50_h = float(sim_cand[0, j])
                        elif mname == 'r100':
                            r100_h = float(sim_cand[0, j])
                    if identity_eval.is_protagonist_match(
                        r50_h, r100_h, license_tier=self.license_tier
                    ):
                        protagonist_count += 1
                except ValueError:
                    vec_cand = None
            best_sim = max(
                [x for x in (r50_h, r100_h) if x is not None],
                default=-1.0,
            )
            scored_candidates.append((best_sim, box[2] * box[3], box, pts, conf, d_cand, vec_cand, sim_cand))

        info['protagonist_faces'] = protagonist_count
        scored_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, _, (l, t, w, h), pts, confidence, d, vec, sim = scored_candidates[0]

        info.update(
            eye_px=scalar(d),
            confidence=scalar(confidence),
            center_x=scalar(l + w / 2),
            center_y=scalar(t + h / 2),
            face_h=scalar(h),
        )
        if d < identity_eval.MIN_FEATURE_EYE_PX or vec is None or sim is None:
            return info, None

        for j, name in enumerate(self.model_names):
            info[name + '_head'] = scalar(sim[0, j])
            info[name + '_views'] = scalar(np.median(sim[1:, j]))
            if ref is not None:
                info[name + '_shot'] = scalar(ref[j] @ vec[j])

        info.update(visibility(bgr, pts))

        if landmarker is not None:
            rows_h, cols_w = bgr.shape[:2]
            x = max(0, int(l - w * 0.6))
            y = max(0, int(t - h * 0.6))
            x2 = min(cols_w, int(l + w * 1.60))
            y2 = min(rows_h, int(t + h * 1.60))
            if x2 > x + 8 and y2 > y + 8:
                roi = bgr[y:y2, x:x2]
                rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
                found = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                if found.face_landmarks:
                    xy = np.array([(x + p.x * roi.shape[1], y + p.y * roi.shape[0]) for p in found.face_landmarks[0]])
                    sep = lambda a_i, b_i: float(np.linalg.norm(xy[a_i] - xy[b_i]))
                    mouth = sep(61, 291)
                    gap = sep(13, 14)
                    lum = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                    rad = max(4, min(26, round(d * 0.14)))
                    stripes = [parity(lum, *xy[i], rad) for i in (50, 280)]
                    info.update(
                        lip_ratio=scalar(gap / max(mouth, 1)),
                        lip_gap_px=scalar(gap),
                        mouth_width=scalar(mouth / d),
                        lip_x=scalar(xy[13, 0]),
                        lip_y=scalar(xy[13, 1]),
                        cheek_parity=scalar(np.mean(stripes)) if None not in stripes else None,
                    )
        return info, vec


def audio(path, rate):
    cmd = [
        asset('ffmpeg'),
        '-nostdin',
        '-v',
        '-8',
        '-i',
        path,
        '-map',
        '0:a:0',
        '-ar',
        str(rate),
        '-ac',
        '1',
        '-f',
        'f32le',
        'pipe:1',
    ]
    return np.frombuffer(sp.check_output(cmd), dtype='<f4').astype('float64')


def lag(src, out, rate):
    n = min(len(src), len(out))
    a = src[:n] - src[:n].mean()
    b = out[:n] - out[:n].mean()
    lim = min(round(0.25 * rate), n - 1)
    fft = 1 << (2 * n - 1).bit_length()
    c = np.fft.irfft(np.conj(np.fft.rfft(a, fft)) * np.fft.rfft(b, fft), fft)
    c /= np.linalg.norm(a) * np.linalg.norm(b) + 1e-12
    shift = int(np.argmax(np.r_[c[-lim:], c[: lim + 1]])) - lim
    return dict(
        lag_samples=shift,
        lag_ms=scalar(1000 * shift / rate),
        rate=rate,
        correlation=scalar(c[shift]),
        input_samples=len(src),
        output_samples=len(out),
    )


def stats(rows, key):
    v = [
        e[key]
        for e in rows
        if e.get(key) is not None and not isinstance(e.get(key), (bool, str))
    ]
    if not v:
        return dict(n=0)
    return dict(
        n=len(v),
        p10=scalar(np.percentile(v, 10)),
        median=scalar(np.median(v)),
        p90=scalar(np.percentile(v, 90)),
        min=scalar(min(v)),
        max=scalar(max(v)),
    )


def lip_review(rows, record):
    runs = []
    if record['segment'] == 'hook':
        for m, x, two, end in [
            (18.37, 18.52, 18.93, 19.48),
            (19.48, 19.63, 20.05, 20.60),
            (20.60, 20.75, 21.10, 21.34),
        ]:
            def window(s, e):
                return [r for r in rows if s <= r['track_s'] < e and r.get('lip_ratio') is not None]

            segment = window(m - 0.042, x + 0.042)
            full = window(m, end)
            closed = min(segment, key=lambda k: k['lip_ratio']) if segment else {}
            runs.append(
                dict(
                    lrc_m=m,
                    lrc_x=x,
                    lrc_two=two,
                    nearest_low_frame=closed.get('frame'),
                    min_ratio=closed.get('lip_ratio'),
                    max_ratio=stats(full, 'lip_ratio').get('max'),
                    min_gap_px=closed.get('lip_gap_px'),
                    x_median_width=stats(window(x, two), 'mouth_width').get('median'),
                    two_median_width=stats(window(two, end), 'mouth_width').get('median'),
                )
            )
    diffs = [
        abs(a['lip_ratio'] - b['lip_ratio'])
        for a, b in zip(rows, rows[1:])
        if a.get('lip_ratio') is not None and b.get('lip_ratio') is not None
    ]
    return dict(
        markers=runs,
        largest_adjacent_change=scalar(max(diffs)) if diffs else None,
        tracked=sum(f.get('lip_ratio') is not None for f in rows),
    )


def _strip_tela_ref_modifiers(spec: str) -> str:
    """Strip optional Tela `:modifier` suffixes while preserving Windows `X:` drive prefixes."""
    s = str(spec).strip()
    if len(s) >= 2 and s[1] == ':' and s[0].isalpha():
        return s[:2] + s[2:].split(':', 1)[0]
    return s.split(':', 1)[0]


def _resolve_clip_inputs_from_argv(folder: Path, argv: list[str]) -> tuple[Path, Path]:
    ref_paths = [_strip_tela_ref_modifiers(argv[i + 1]) for i, tok in enumerate(argv[:-1]) if tok == '--ref']
    img_refs = [rp for rp in ref_paths if not rp.lower().endswith('.wav')]
    wav_refs = [rp for rp in ref_paths if rp.lower().endswith('.wav')]
    require(len(img_refs) >= 1, '渲染计划缺少图片 --ref')
    raw_photo = Path(img_refs[0])
    photo = raw_photo.resolve() if raw_photo.is_absolute() else (folder / raw_photo).resolve()

    audio_val = argv[argv.index('--audio') + 1]
    if audio_val == 'forced':
        require(len(wav_refs) == 1, 'forced 音频模式缺少唯一 wav --ref')
        raw_stem = Path(wav_refs[0])
    else:
        raw_stem = Path(_strip_tela_ref_modifiers(audio_val))
    stem = raw_stem.resolve() if raw_stem.is_absolute() else (folder / raw_stem).resolve()
    return photo, stem


def measure_dir(
    job: str,
    cast: Cast,
    mesh,
    *,
    license_tier: str = 'internal',
    pose: str = 'frontal',
    is_closeup: bool = False,
    solo: bool = True,
    trim_head: int = 0,
    trim_tail: int = 0,
    record_state: bool = False,
    project_arg: str | None = None,
    shot_arg: str | None = None,
    version_arg: str | None = None,
):
    job_proc.system_resources(ROOT, enforce=True, min_system_mib=job_proc.MIN_SYSTEM_DRIVE_MIB)
    tier_mode = identity_eval.normalize_license_tier(license_tier)
    norm_pose = identity_eval.normalize_pose(pose)
    folder = path_id(job)
    record = read(folder / 'result.json')
    is_clip = 'raw_sha256' in record
    evidence: dict = {
        'job': job,
        'license_tier': tier_mode,
        'used_noncommercial_models': cast.used_noncommercial_models,
        'pose': norm_pose,
        'is_closeup': bool(is_closeup),
        'solo': bool(solo),
        'trim_head': int(trim_head),
        'trim_tail': int(trim_tail),
        'lip_landmarks_status': '已检查' if mesh is not None else '未检查',
        'refs': {view: DB['assets'][view]['sha256'] for view in VIEWS},
    }

    if is_clip:
        plan = read(folder / 'plan.json')
        argv = plan['argv']
        photo, stem = _resolve_clip_inputs_from_argv(folder, argv)
        mix = stem.with_name('mix.wav')
        for p in (photo, stem, mix):
            expected_sha = plan['source_sha256'].get(str(p))
            if expected_sha is None:
                for kp, vp in plan['source_sha256'].items():
                    if Path(kp).resolve() == p.resolve():
                        expected_sha = vp
                        break
            require(expected_sha is not None and sha(p) == expected_sha, f'源文件变动 {p}')

        ref_vec = None
        if not cast.detector_missing:
            ref_vec = cast.measure(read_img(photo), mesh, is_closeup=True)[1]

        source = read(stem.parent / 'song.json')
        raw = folder / 'candidate.mp4'
        final = folder / 'master.mp4'
        require(
            sha(raw) == record['raw_sha256'] and sha(final) == record['final_sha256'],
            '成片内容变化',
        )
        vocals = audio(stem, 32000)
        evidence['audio_in_engine'] = lag(vocals, audio(raw, 32000), 32000)
        evidence['master_audio'] = lag(audio(mix, 48000), audio(final, 48000), 48000)
        evidence['source'] = source['segment']
        evidence['raw_sha256'] = record['raw_sha256']
        evidence['final_sha256'] = record['final_sha256']
        evidence['input_sha256'] = record['final_sha256']

        cap = cv2.VideoCapture(str(final), cv2.CAP_FFMPEG)
        rows = []
        try:
            for index in range(source['frames']):
                success, bgr = cap.read()
                require(success, '逐帧解码不完整')
                start = round(index * 32000 / 24)
                samples = vocals[start : round((index + 1) * 32000 / 24)]
                db_val = scalar(10 * np.log10(np.mean(samples**2) + 1e-12))
                face, _ = cast.measure(bgr, mesh, ref_vec, is_closeup=is_closeup)
                row_entry = dict(
                    frame=index,
                    track_s=scalar((source['start_frame'] + index) / 24),
                    voice_db=db_val,
                    **face,
                )
                if norm_pose != 'frontal':
                    row_entry['pose'] = norm_pose
                elif is_closeup:
                    row_entry['pose'] = 'extreme_closeup' if face.get('faces', 0) == 0 else 'frontal'
                rows.append(row_entry)
            require(not cap.read()[0], '多余帧')
        finally:
            cap.release()
        if mesh is not None:
            evidence['lips'] = lip_review(rows, source)
        else:
            evidence['lips'] = {
                'status': '未检查',
                'reason': 'release 档不加载 release_ok=待核 的 MediaPipe 人脸网格模型',
                'markers': [],
                'largest_adjacent_change': None,
                'tracked': 0,
            }
        verdict = identity_eval.evaluate_video_rows(
            rows,
            license_tier=tier_mode,
            trim_head=trim_head,
            trim_tail=trim_tail,
            annotations={'default_pose': norm_pose} if norm_pose != 'frontal' else None,
        )
        target_state_file = raw
        target_state_sha = record['raw_sha256']
        target_kind = 'clip'
    else:
        p = folder / 'portrait.png'
        require(sha(p) == record['sha256'], '定妆图变动')
        evidence['input_sha256'] = record['sha256']
        measured, _ = cast.measure(read_img(p), mesh, is_closeup=is_closeup)
        measured['solo'] = bool(solo)
        rows = [dict(frame=0, **measured)]
        verdict = identity_eval.evaluate_still_row(
            rows[0],
            license_tier=tier_mode,
            pose=norm_pose,
            is_closeup=is_closeup,
            solo=solo,
        )
        target_state_file = p
        target_state_sha = record['sha256']
        target_kind = 'still'

    keys = sorted(set(k for row in rows for k in row))
    evidence['frame_count'] = len(rows)
    evidence['summary'] = {
        k: stats(rows, k)
        for k in keys
        if k not in ('frame', 'track_s', 'license_tier', 'used_noncommercial_models', 'pose', 'status', 'detector_status', 'solo')
    }
    evidence['worst_head_frames'] = [
        r['frame']
        for r in sorted(
            (x for x in rows if x.get('r100_head') is not None),
            key=lambda row: row['r100_head'],
        )[:6]
    ]
    evidence['invalid'] = [row['frame'] for row in rows if row.get('r100_head') is None]
    evidence['identity_eval'] = verdict
    evidence['tier'] = verdict['tier']
    evidence['status'] = verdict['status']
    evidence['machine_screen'] = verdict['machine_screen']
    evidence['approval'] = False

    with (folder / 'metrics.csv').open('w', encoding='utf-8-sig', newline='') as p_csv:
        writer = csv.DictWriter(p_csv, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)
    evidence['csv_sha256'] = sha(folder / 'metrics.csv')
    with (folder / 'qa.json').open('w', encoding='utf-8', newline='\n') as qf:
        qf.write(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')

    if record_state:
        proj_dir = lmv.resolve_project_dir(project_arg)
        if state_db.get_project_meta(proj_dir) is None:
            state_db.init_project(proj_dir, license_tier=tier_mode, recorded_by='system')
        purpose = read(folder / 'purpose.json') if (folder / 'purpose.json').is_file() else {}
        is_trial_item = bool(record.get('trial') or purpose.get('trial'))
        extra_parents = []
        if is_clip and isinstance(purpose.get('still'), dict) and purpose['still'].get('sha256'):
            extra_parents.append(purpose['still']['sha256'])
        lmv._register_job_lineage(
            proj_dir,
            folder,
            target_state_file,
            target_state_sha,
            kind=target_kind,
            is_trial=is_trial_item,
            extra_parent_shas=extra_parents,
            recorded_by='qc_auto',
        )
        state_db.record_version_state(
            proj_dir,
            shot=(shot_arg or job).strip(),
            version=(version_arg or 'v001').strip(),
            file_sha256=target_state_sha,
            file_path=target_state_file,
            execution='成功',
            identity=verdict['state_identity'],
            recorded_by='qc_auto',
        )

    metrics = evidence['summary']
    print(
        job,
        'n',
        len(rows),
        evidence['machine_screen'],
        evidence['tier'],
        {
            k: metrics.get(k, {}).get('median')
            for k in (
                'eye_px',
                'r50_head',
                'r100_head',
                'r50_views',
                'r100_views',
                'lip_ratio',
                'skin_250',
                'cheek_parity',
            )
        },
        flush=True,
    )
    return evidence


def main(argv: list[str] | None = None) -> int:
    job_proc.system_resources(ROOT, enforce=True, min_system_mib=job_proc.MIN_SYSTEM_DRIVE_MIB)
    ap = argparse.ArgumentParser(
        description='CPU 检查 CHR-A01 连续性与 5.3 三档身份判定（不存人脸向量，approval 恒为 False）'
    )
    ap.add_argument('jobs', nargs='+')
    ap.add_argument('--license-tier', choices=['internal', 'release'], default='internal')
    ap.add_argument(
        '--pose',
        choices=['frontal', 'profile', 'turn', 'tilt_up', 'back', 'occluded'],
        default='frontal',
    )
    ap.add_argument('--closeup', action='store_true', help='贴脸特写：0 脸时自动补 25%% 黑边重试一次，仍 0 脸标复核不拦')
    ap.add_argument('--multi-person', action='store_true', help='多人同框镜（默认单人定妆 solo=True 见到 >=2 脸即拦）')
    ap.add_argument('--trim-head', type=int, default=0, help='视频片头先裁掉的坏帧数')
    ap.add_argument('--trim-tail', type=int, default=0, help='视频片尾先裁掉的坏帧数')
    ap.add_argument('--record-state', action='store_true', help='同步将机器初筛状态写入项目 state.db (candidate.mp4 / portrait.png)')
    ap.add_argument('--project', default=None, help='项目目录或项目 ID（--record-state 时使用，默认 DEMO-R1）')
    ap.add_argument('--shot', default=None, help='镜头编号（--record-state 时可选，默认同 job 名）')
    ap.add_argument('--version', default='v001', help='版本号（默认 v001）')
    a = ap.parse_args(argv)

    solo_mode = not a.multi_person
    detector = Cast(license_tier=a.license_tier)
    # MAJOR-7: Under release mode, NEVER load asset('mp') (release_ok='待核')!
    if detector.detector_missing or a.license_tier == 'release':
        for name in a.jobs:
            measure_dir(
                name,
                detector,
                None,
                license_tier=a.license_tier,
                pose=a.pose,
                is_closeup=a.closeup,
                solo=solo_mode,
                trim_head=a.trim_head,
                trim_tail=a.trim_tail,
                record_state=a.record_state,
                project_arg=a.project,
                shot_arg=a.shot,
                version_arg=a.version,
            )
        return 0

    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(asset('mp', True))),
        num_faces=1,
        running_mode=mp.tasks.vision.RunningMode.IMAGE,
    )
    with mp.tasks.vision.FaceLandmarker.create_from_options(options) as mesh:
        for name in a.jobs:
            measure_dir(
                name,
                detector,
                mesh,
                license_tier=a.license_tier,
                pose=a.pose,
                is_closeup=a.closeup,
                solo=solo_mode,
                trim_head=a.trim_head,
                trim_tail=a.trim_tail,
                record_state=a.record_state,
                project_arg=a.project,
                shot_arg=a.shot,
                version_arg=a.version,
            )
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError, sp.CalledProcessError) as err:
        print(f'LMV review stopped | {err}', file=sys.stderr)
        sys.exit(2)
