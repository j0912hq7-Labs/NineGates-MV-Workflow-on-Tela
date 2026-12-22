"""LMV 7.0 Objective Media Quality Gates & Inspection Board Generator (`gates.py`).

Implements:
1. `tonal_drift(video_or_frames, first_frame, *, flash_frames=None, calibrated=False)`
   + `style_board_compare(sources, *, out_board=None, calibrated=False)`
2. `motion_activity(video_path)` — camera-motion-compensated foreground DIS optical flow
3. `flash_safety(video_path, *, fps=24.0)` — rolling 1s (24-frame) full-frame, >=25% local, and saturated red flash check (>2/s hard fail)
4. `lip_motion_check(video_path, vocals_wav, *, sung_windows=None)` — FFT waveform cross-correlation (`E_LIP_WRONG_LINE`) + active-vocal mouth opening/flow check (`E_LIP_FROZEN`)
5. `still_telemetry(image_path)` — Section 4.6 six still metrics (2px phase residual, >=250 highlight clip %, Laplacian sharpness, p5 dark level, 2/4/8px FFT periodic energy ratio, 512px tile-seam ratio)
6. `make_review_board(candidate_img, canon_img, out_dir)` — side-by-side canon comparison PNG + 8-part magnification crop sheet PNG + `eight_parts.template.json`

Stdlib + `<LMV>\\system\\qc\\lib312` (`numpy`, `cv2`, optional `onnxruntime`/`mediapipe`/`PIL`),
Windows Python 3.12+, UTF-8 no BOM, strict LF (`\\n`).
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import fnmatch
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import wave
from typing import Any, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[1]
QC_LIB = BASE_DIR.parent / "qc" / "lib312"
for _p in (str(BASE_DIR), str(QC_LIB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import job_proc
import state_db

# Route temp/cache dirs exclusively to <LMV>\var\cache (all 8 env keys) and enforce C: >= 4096 MiB floor
_TMP_ENV = job_proc.temp_env(ROOT)
os.environ.update(_TMP_ENV)
job_proc.system_resources(ROOT, enforce=True)
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import cv2
import numpy as np

cv2.setNumThreads(1)

try:
    import onnxruntime as ort
except ImportError:
    ort = None  # type: ignore[assignment]

try:
    import mediapipe as mp
except ImportError:
    mp = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]

REGISTRY_PATH = ROOT / "system" / "config" / "registry.json"
LICENSE_TIERS: tuple[str, ...] = ("internal", "release")
YUNET_REGISTRY_KEYS: tuple[str, ...] = ("yunet", "det.yunet", "qc.yunet")
NONCOMMERCIAL_QC_FILENAMES: frozenset[str] = frozenset({"det_10g.onnx", "w600k_r50.onnx"})

PROTECTED_WRITE_TOPDIRS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    *site_policy.PREFIX_GLOBS,
    ".planning",
    ".agents",
    ".claude",
    ".codex",
    "archive",
    "assets",
    "system",
    *site_policy.SUBSTRING_GLOBS,
)

PROTECTED_SEGMENT_PATTERNS: tuple[str, ...] = (
    *site_policy.SUBSTRING_GLOBS,
    *site_policy.ROOT_DIRS,
)


def _normalize_license_tier(license_tier: str | None) -> str:
    tier = str(license_tier or "internal").strip().lower()
    if tier not in LICENSE_TIERS:
        raise ValueError(f"无效 --license-tier={license_tier!r}（仅允许 'internal' 或 'release'）")
    return tier


def _extract_drive_letter(raw_path: str | os.PathLike[str]) -> str:
    s = str(raw_path).strip()
    if s.startswith("\\\\?\\"):
        s = s[4:]
    m = re.match(r"^([A-Za-z]):", s)
    if m:
        return m.group(1).upper()
    try:
        drv = Path(s).resolve().drive
        if drv and drv[0].isalpha():
            return drv[0].upper()
    except OSError:
        pass
    return ""


def _assert_safe_write_path(
    target: str | os.PathLike[str],
    *,
    context: str = "output",
    is_dir: bool = False,
) -> Path:
    """Enforce Hard Rule 19 (site-protected drives forbidden) & P-class read-only protection on all gate outputs."""
    raw_s = str(target).strip()
    if not raw_s:
        raise ValueError(f"{context} 输出路径不能为空")
    norm_raw = raw_s[4:] if raw_s.startswith("\\\\?\\") else raw_s
    if any(seg == ".." for seg in re.split(r"[\\/]+", norm_raw)):
        raise ValueError(f"路径穿越拦截：{context} 禁止包含 '..' ({raw_s!r})")
    drv_raw = _extract_drive_letter(raw_s)
    if drv_raw in site_policy.DRIVE_LETTERS:
        raise ValueError(f"硬规则 19 写保护拦截：{context} 禁止写入 {drv_raw} 盘路径 ({raw_s!r})")

    resolved = Path(raw_s).resolve()
    drv = _extract_drive_letter(resolved)
    if drv != site_policy.WORKSPACE_LETTER:
        raise ValueError(f"硬规则 19 写保护拦截：{context} 仅允许写入 <LMV> 工作区，拒绝 {drv or '?'} 盘 ({raw_s!r})")

    root_res = ROOT.resolve()
    if not resolved.is_relative_to(root_res):
        raise ValueError(f"写保护拦截：{context} 禁止写入 <LMV> 工作区外部路径 ({str(resolved)!r})")

    rel_parts = resolved.relative_to(root_res).parts
    if not rel_parts or (not is_dir and len(rel_parts) < 2):
        raise ValueError(f"写保护拦截：{context} 不能直接写入工作区根目录 ({str(resolved)!r})")

    top = rel_parts[0]
    for pat in PROTECTED_WRITE_TOPDIRS:
        if fnmatch.fnmatchcase(top, pat) or fnmatch.fnmatchcase(top.lower(), pat.lower()):
            raise ValueError(f"P 级只读资产写保护拦截：{context} 禁止写入受保护目录 {top!r} ({str(resolved)!r})")

    for part in rel_parts:
        for pat in PROTECTED_SEGMENT_PATTERNS:
            if fnmatch.fnmatchcase(part, pat) or fnmatch.fnmatchcase(part.lower(), pat.lower()):
                raise ValueError(f"P 级只读资产写保护拦截：{context} 禁止写入受保护路径 ({str(resolved)!r})")

    if hasattr(state_db, "_assert_safe_write_dir"):
        if is_dir:
            state_db._assert_safe_write_dir(
                resolved,
                forbid_deliver_dir=True,
                target_file=resolved / "eight_parts.template.json",
            )
        else:
            state_db._assert_safe_write_dir(
                resolved.parent,
                target_file=resolved,
            )

    return resolved


def _load_registry() -> dict[str, Any]:
    if not REGISTRY_PATH.is_file():
        return {"assets": {}}
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8-sig"))


def _asset_path(key: str) -> Path | None:
    reg = _load_registry()
    row = (reg.get("assets") or {}).get(key)
    if not isinstance(row, Mapping) or not row.get("path"):
        return None
    raw = Path(str(row["path"]))
    p = raw if raw.is_absolute() else (ROOT / raw)
    return p if p.is_file() else None


def _sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def read_bgr(image_or_path: str | os.PathLike[str] | np.ndarray) -> np.ndarray:
    if isinstance(image_or_path, np.ndarray):
        return image_or_path.copy()
    p = Path(image_or_path)
    if not p.is_file():
        raise FileNotFoundError(f"图像文件不存在: {p}")
    buf = np.fromfile(str(p), dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"无法解码图像: {p}")
    return bgr


def write_png(path: Path, bgr: np.ndarray) -> None:
    safe_path = _assert_safe_write_path(path, context="write_png")
    safe_path.parent.mkdir(parents=True, exist_ok=True)
    ok, enc = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError(f"PNG 编码失败: {safe_path}")
    enc.tofile(str(safe_path))


def _iter_video_frames(
    video_or_frames: str | os.PathLike[str] | Sequence[Any],
) -> tuple[list[np.ndarray], float]:
    """Load BGR frames and FPS from a video file, directory of images, or list of frames."""
    if isinstance(video_or_frames, (str, os.PathLike)):
        p = Path(video_or_frames)
        if p.is_dir():
            imgs = sorted(
                x for x in p.iterdir() if x.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp")
            )
            return [read_bgr(x) for x in imgs], 24.0
        if not p.is_file():
            raise FileNotFoundError(f"视频文件不存在: {p}")
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            raise ValueError(f"无法打开视频: {p}")
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if not math.isfinite(fps) or fps <= 1.0:
            fps = 24.0
        frames: list[np.ndarray] = []
        try:
            while True:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                frames.append(frame)
        finally:
            cap.release()
        return frames, fps

    out: list[np.ndarray] = []
    for item in video_or_frames:
        out.append(read_bgr(item))
    return out, 24.0


_DET_SESSION_CACHE: dict[str, Any] = {}


def _resolve_release_yunet_path() -> Path | None:
    """Locate a registered `release_ok=='可'` & explicit `role=='production'` YuNet ONNX detector with verified SHA-256."""
    reg = _load_registry()
    assets = reg.get("assets") if isinstance(reg.get("assets"), Mapping) else {}
    for key in YUNET_REGISTRY_KEYS:
        row = assets.get(key)
        if not isinstance(row, Mapping):
            continue
        if row.get("release_ok") != "可":
            continue
        # R3: require explicit role == 'production' (never default missing role to 'production')
        if row.get("role") != "production":
            continue
        raw_p_str = str(row.get("path") or "").strip()
        if not raw_p_str:
            continue
        expected_sha = str(row.get("sha256") or "").strip().lower()
        if len(expected_sha) != 64 or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            continue
        raw_p = Path(raw_p_str)
        cand = raw_p if raw_p.is_absolute() else (ROOT / raw_p)
        if cand.name.lower() in NONCOMMERCIAL_QC_FILENAMES:
            raise ValueError(f"release 模式严禁将非商用模型伪装登记为 YuNet: {cand}")
        if not cand.is_file():
            continue
        if "bytes" in row and row["bytes"] is not None and cand.stat().st_size != int(row["bytes"]):
            continue
        if _sha256_file(cand) != expected_sha:
            continue
        return cand
    return None


def _detect_faces(
    bgr: np.ndarray,
    *,
    license_tier: str = "internal",
) -> tuple[list[tuple[float, float, float, float, np.ndarray | None]], str, str | None]:
    """Detect faces `(x, y, w, h, kps5)` with strict license-tier compliance.

    Under `license_tier == 'release'`, NEVER loads `det_10g.onnx` (`release_ok='不可'`) or Haar fallback;
    uses registered `release_ok=='可'` YuNet if available, otherwise returns `([], '未检查', None)`.
    """
    tier = _normalize_license_tier(license_tier)
    h_img, w_img = bgr.shape[:2]

    if tier == "release":
        yunet_path = _resolve_release_yunet_path()
        if yunet_path is None or not hasattr(cv2, "FaceDetectorYN"):
            return [], "未检查", None
        detector = cv2.FaceDetectorYN.create(str(yunet_path), "", (w_img, h_img), 0.50, 0.40, 5000)
        _, raw_faces = detector.detect(bgr)
        results_yn: list[tuple[float, float, float, float, np.ndarray | None]] = []
        if raw_faces is not None:
            for row in raw_faces:
                bx, by, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
                if min(bw, bh) >= 24:
                    kps5 = np.asarray(row[4:14], dtype=np.float32).reshape(5, 2)
                    results_yn.append((bx, by, bw, bh, kps5))
            results_yn.sort(key=lambda r: r[2] * r[3], reverse=True)
        return results_yn, "已检查", "yunet"

    det_path = _asset_path("det")
    if ort is not None and det_path is not None:
        key = str(det_path)
        sess = _DET_SESSION_CACHE.get(key)
        if sess is None:
            opt = ort.SessionOptions()
            opt.inter_op_num_threads = 1
            opt.intra_op_num_threads = 2
            opt.log_severity_level = 3
            sess = ort.InferenceSession(key, opt, providers=["CPUExecutionProvider"])
            _DET_SESSION_CACHE[key] = sess

        scale = 640.0 / max(h_img, w_img)
        rw, rh = max(1, round(w_img * scale)), max(1, round(h_img * scale))
        tile = np.zeros((640, 640, 3), dtype=np.uint8)
        tile[:rh, :rw] = cv2.resize(bgr, (rw, rh))
        tensor = cv2.dnn.blobFromImage(tile, 1.0 / 128.0, (640, 640), (127.5, 127.5, 127.5), swapRB=True)
        outs = sess.run(None, {sess.get_inputs()[0].name: tensor})

        boxes: list[list[float]] = []
        scores: list[float] = []
        landmarks: list[np.ndarray] = []
        for idx, stride in enumerate((8, 16, 32)):
            conf = outs[idx].reshape(-1)
            hits = np.flatnonzero(conf > 0.50)
            if hits.size == 0:
                continue
            cells = hits // 2
            span = 640 // stride
            centers = (np.column_stack((cells % span, cells // span)) * stride).astype(np.float32)
            dist = outs[idx + 3].reshape(-1, 4)[hits] * stride
            xywh = np.column_stack((centers - dist[:, :2], dist[:, :2] + dist[:, 2:])) / scale
            boxes.extend(xywh.tolist())
            scores.extend(conf[hits].tolist())
            kps = (centers[:, None, :] + outs[idx + 6].reshape(-1, 5, 2)[hits] * stride) / scale
            landmarks.extend(kps)
        if boxes:
            nms = cv2.dnn.NMSBoxes(boxes, scores, 0.50, 0.40)
            if len(nms) > 0:
                indices = np.asarray(nms).ravel().tolist()
                results = []
                for i in indices:
                    bx, by, bw, bh = boxes[i]
                    if min(bw, bh) >= 24:
                        results.append((float(bx), float(by), float(bw), float(bh), landmarks[i]))
                results.sort(key=lambda r: r[2] * r[3], reverse=True)
                return results, "已检查", "det_10g"
        return [], "已检查", "det_10g"

    # Fallback (internal tier only): OpenCV built-in frontal face Haar cascade if present
    cascade_xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if cascade_xml.is_file():
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        casc = cv2.CascadeClassifier(str(cascade_xml))
        rects = casc.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(32, 32))
        if len(rects) > 0:
            res = [(float(x), float(y), float(w), float(h), None) for (x, y, w, h) in rects]
            res.sort(key=lambda r: r[2] * r[3], reverse=True)
            return res, "已检查", "haar"
        return [], "已检查", "haar"
    return [], "未检查", None


def _detect_faces_scrfd(bgr: np.ndarray) -> list[tuple[float, float, float, float, np.ndarray | None]]:
    faces, _, _ = _detect_faces(bgr, license_tier="internal")
    return faces


def _match_aspect_resize(src: np.ndarray, target_w: int, target_h: int) -> np.ndarray:
    """Center-crop slightly mismatched padding (e.g. 1920x1088 vs 1920x1080) then resize."""
    sh, sw = src.shape[:2]
    if (sw, sh) == (target_w, target_h):
        return src
    target_ar = target_w / float(target_h)
    src_ar = sw / float(sh)
    cropped = src
    if abs(src_ar - target_ar) > 0.002:
        if src_ar > target_ar:
            new_w = max(1, round(sh * target_ar))
            x0 = (sw - new_w) // 2
            cropped = src[:, x0 : x0 + new_w]
        else:
            new_h = max(1, round(sw / target_ar))
            y0 = (sh - new_h) // 2
            cropped = src[y0 : y0 + new_h, :]
    return cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_AREA)


def _estimate_warp_to_ref(ref_gray: np.ndarray, cur_gray: np.ndarray) -> np.ndarray:
    """Estimate 2x3 affine warp mapping `cur_gray` -> `ref_gray` (camera motion compensation)."""
    h, w = ref_gray.shape[:2]
    scale = min(1.0, 480.0 / max(h, w))
    if scale < 1.0:
        sw, sh = max(32, round(w * scale)), max(32, round(h * scale))
        r_small = cv2.resize(ref_gray, (sw, sh), interpolation=cv2.INTER_AREA)
        c_small = cv2.resize(cur_gray, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        scale = 1.0
        r_small, c_small = ref_gray, cur_gray

    pts_c = cv2.goodFeaturesToTrack(c_small, maxCorners=240, qualityLevel=0.01, minDistance=12)
    if pts_c is not None and len(pts_c) >= 12:
        pts_r, st, _ = cv2.calcOpticalFlowPyrLK(c_small, r_small, pts_c, None)
        if pts_r is not None and st is not None:
            good = st.ravel() == 1
            if int(np.sum(good)) >= 8:
                M_small, inliers = cv2.estimateAffinePartial2D(
                    pts_c[good], pts_r[good], method=cv2.RANSAC, ransacReprojThreshold=3.0
                )
                if M_small is not None and inliers is not None and int(np.sum(inliers)) >= 6:
                    det = float(M_small[0, 0] * M_small[1, 1] - M_small[0, 1] * M_small[1, 0])
                    if 0.45 <= det <= 2.2:
                        M = M_small.astype(np.float32)
                        M[0, 2] /= scale
                        M[1, 2] /= scale
                        return M

    warp = np.eye(2, 3, dtype=np.float32)
    try:
        criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 1e-3)
        _, warp_ecc = cv2.findTransformECC(
            c_small.astype(np.float32),
            r_small.astype(np.float32),
            warp.copy(),
            cv2.MOTION_TRANSLATION,
            criteria,
        )
        warp_ecc[0, 2] /= scale
        warp_ecc[1, 2] /= scale
        return warp_ecc
    except cv2.error:
        pass

    shift, _ = cv2.phaseCorrelate(np.float32(c_small), np.float32(r_small))
    warp[0, 2] = float(shift[0]) / scale
    warp[1, 2] = float(shift[1]) / scale
    return warp


def tonal_drift(
    video_or_frames: str | os.PathLike[str] | Sequence[Any],
    first_frame: str | os.PathLike[str] | np.ndarray | None = None,
    *,
    flash_frames: Iterable[int] | None = None,
    calibrated: bool = False,
    license_tier: str = "internal",
) -> dict[str, Any]:
    """Section 16.3 motion-compensated shared-region tonal drift check vs `first_frame`."""
    tier = _normalize_license_tier(license_tier)
    frames, _ = _iter_video_frames(video_or_frames)
    if not frames:
        raise ValueError("视频中没有任何帧")

    h, w = frames[0].shape[:2]
    ref_bgr = _match_aspect_resize(read_bgr(first_frame), w, h) if first_frame is not None else frames[0].copy()
    ref_gray = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2GRAY)
    ref_lab = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)

    # Build exclusion mask on reference frame: face bbox (+35% margin) + bright practicals (>=235)
    static_ref_mask = np.ones((h, w), dtype=bool)
    faces, face_det_status, face_det_model = _detect_faces(ref_bgr, license_tier=tier)
    for fx, fy, fw, fh, _ in faces:
        pad_x, pad_y = fw * 0.35, fh * 0.35
        x0 = max(0, int(fx - pad_x))
        y0 = max(0, int(fy - pad_y))
        x1 = min(w, int(fx + fw + pad_x))
        y1 = min(h, int(fy + fh + pad_y))
        static_ref_mask[y0:y1, x0:x1] = False

    static_ref_mask &= ref_gray < 235

    if float(np.percentile(ref_gray, 95)) < 18.0 or float(static_ref_mask.mean()) < 0.05:
        return {
            "status": "未检查",
            "reason": "首帧过暗或剔除人脸/灯具后可比背景像素不足 (<5%)",
            "calibrated": calibrated,
            "severity": "unchecked",
            "code": None,
            "frame_count": len(frames),
        }

    skip_set = set(int(i) for i in (flash_frames or ()))
    ones_mask = np.ones((h, w), dtype=np.uint8) * 255
    per_frame: list[dict[str, Any]] = []

    for idx, frame in enumerate(frames):
        if idx in skip_set:
            continue
        cur_bgr = frame if frame.shape[:2] == (h, w) else _match_aspect_resize(frame, w, h)
        cur_gray = cv2.cvtColor(cur_bgr, cv2.COLOR_BGR2GRAY)

        M = np.eye(2, 3, dtype=np.float32) if (idx == 0 and first_frame is None) else _estimate_warp_to_ref(ref_gray, cur_gray)
        warped_bgr = cv2.warpAffine(cur_bgr, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
        warped_valid = cv2.warpAffine(ones_mask, M, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

        warped_gray = cv2.cvtColor(warped_bgr, cv2.COLOR_BGR2GRAY)
        shared = static_ref_mask & (warped_valid == 255) & (warped_gray < 235)
        shared_ratio = float(shared.mean())
        if shared_ratio < 0.05:
            continue

        r_vals = ref_gray[shared].astype(np.float32)
        c_vals = warped_gray[shared].astype(np.float32)
        p5_ref = float(np.percentile(r_vals, 5))
        p95_ref = float(np.percentile(r_vals, 95))
        p5_cur = float(np.percentile(c_vals, 5))
        p95_cur = float(np.percentile(c_vals, 95))

        p5_shift = p5_cur - p5_ref
        pixel_deltas = c_vals - r_vals
        luma_median_shift = float(np.median(pixel_deltas))
        # On low-key true-black frames (p5_ref <= 16), global darkening (-18/255) clamps p5_cur at 0;
        # measure unclipped shadow/midtone shift on ref pixels >= 16 so darkening is never masked by 0-floor!
        non_floor = r_vals >= 16.0
        if int(non_floor.sum()) >= 64:
            non_floor_shift = float(np.median(pixel_deltas[non_floor]))
        else:
            non_floor_shift = luma_median_shift
        black_shift = max((p5_shift, luma_median_shift, non_floor_shift), key=abs)

        span_ref = max(p95_ref - p5_ref, 4.0)
        span_cur = max(p95_cur - p5_cur, 0.0)
        contrast_pct = 100.0 * (span_cur / span_ref)

        warped_lab = cv2.cvtColor(warped_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        ab_delta = float(
            np.mean(
                np.hypot(
                    warped_lab[..., 1][shared] - ref_lab[..., 1][shared],
                    warped_lab[..., 2][shared] - ref_lab[..., 2][shared],
                )
            )
        )

        per_frame.append(
            {
                "frame": idx,
                "shared_ratio": round(shared_ratio, 4),
                "black_shift": round(black_shift, 3),
                "p5_shift": round(p5_shift, 3),
                "luma_shift": round(non_floor_shift, 3),
                "contrast_retention_pct": round(contrast_pct, 2),
                "color_diff": round(ab_delta, 3),
            }
        )

    if not per_frame:
        return {
            "status": "未检查",
            "reason": "运动补偿后无足够共同可见静止区域",
            "calibrated": calibrated,
            "severity": "unchecked",
            "code": None,
            "frame_count": len(frames),
        }

    worst_black = max(per_frame, key=lambda r: abs(r["black_shift"]))
    worst_contrast = min(per_frame, key=lambda r: r["contrast_retention_pct"])
    max_abs_black = abs(float(worst_black["black_shift"]))
    min_contrast = float(worst_contrast["contrast_retention_pct"])
    median_black = float(np.median([r["black_shift"] for r in per_frame]))
    median_contrast = float(np.median([r["contrast_retention_pct"] for r in per_frame]))
    max_color = max(float(r["color_diff"]) for r in per_frame)

    if max_abs_black > 12.0 or min_contrast < 80.0:
        raw_level = "fail"
        code: str | None = "E_TONE"
        severity = "fail" if calibrated else "warn_uncalibrated"
    elif max_abs_black > 8.0 or min_contrast < 88.0:
        raw_level = "warn"
        code = "E_TONE"
        severity = "warn" if calibrated else "warn_uncalibrated"
    else:
        raw_level = "ok"
        code = None
        severity = "ok"

    return {
        "status": "已检查",
        "license_tier": tier,
        "face_detector_status": face_det_status,
        "face_detector": face_det_model,
        "calibrated": calibrated,
        "raw_level": raw_level,
        "severity": severity,
        "code": code,
        "frame_count": len(frames),
        "evaluated_frames": len(per_frame),
        "skipped_flash_frames": sorted(skip_set),
        "median_black_shift": round(median_black, 3),
        "worst_black_shift": worst_black["black_shift"],
        "worst_black_frame": worst_black["frame"],
        "median_contrast_retention_pct": round(median_contrast, 2),
        "min_contrast_retention_pct": round(min_contrast, 2),
        "min_contrast_frame": worst_contrast["frame"],
        "max_color_diff": round(max_color, 3),
    }


def style_board_compare(
    sources: Sequence[str | os.PathLike[str] | np.ndarray],
    *,
    out_board: str | os.PathLike[str] | None = None,
    calibrated: bool = False,
) -> dict[str, Any]:
    """Cross-shot style comparison (`Section 16.3 #6`: luma 5/8, color 4/6)."""
    if len(sources) < 2:
        raise ValueError("跨镜风格对照至少需要 2 张/条素材")

    frames_bgr: list[np.ndarray] = []
    labels: list[str] = []
    for idx, src in enumerate(sources):
        if isinstance(src, np.ndarray):
            frames_bgr.append(src.copy())
            labels.append(f"shot_{idx}")
        else:
            p = Path(src)
            labels.append(p.stem)
            if p.suffix.lower() in (".mp4", ".mov", ".mkv", ".avi", ".webm"):
                vframes, _ = _iter_video_frames(p)
                frames_bgr.append(vframes[len(vframes) // 2])
            else:
                frames_bgr.append(read_bgr(p))

    stats: list[tuple[float, float, float]] = []
    for bgr in frames_bgr:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        mask = (gray >= 8) & (gray < 235)
        if not np.any(mask):
            mask = np.ones_like(gray, dtype=bool)
        stats.append(
            (
                float(np.median(gray[mask])),
                float(np.median(lab[..., 1][mask])),
                float(np.median(lab[..., 2][mask])),
            )
        )

    pairs: list[dict[str, Any]] = []
    max_luma_diff = 0.0
    max_color_diff = 0.0
    for i in range(len(stats)):
        for j in range(i + 1, len(stats)):
            dl = abs(stats[i][0] - stats[j][0])
            dc = math.hypot(stats[i][1] - stats[j][1], stats[i][2] - stats[j][2])
            max_luma_diff = max(max_luma_diff, dl)
            max_color_diff = max(max_color_diff, dc)
            if dl >= 8.0 or dc >= 6.0:
                lvl = "fail" if calibrated else "warn_uncalibrated"
            elif dl >= 5.0 or dc >= 4.0:
                lvl = "warn" if calibrated else "warn_uncalibrated"
            else:
                lvl = "ok"
            pairs.append(
                {
                    "pair": [labels[i], labels[j]],
                    "luma_diff": round(dl, 3),
                    "color_diff": round(dc, 3),
                    "severity": lvl,
                }
            )

    if out_board is not None:
        thumbs = [_match_aspect_resize(im, 640, 360) for im in frames_bgr]
        board = np.hstack(thumbs)
        write_png(Path(out_board), board)

    worst_sev = "ok"
    if max_luma_diff >= 8.0 or max_color_diff >= 6.0:
        worst_sev = "fail" if calibrated else "warn_uncalibrated"
    elif max_luma_diff >= 5.0 or max_color_diff >= 4.0:
        worst_sev = "warn" if calibrated else "warn_uncalibrated"

    return {
        "calibrated": calibrated,
        "severity": worst_sev,
        "code": "E_TONE" if worst_sev != "ok" else None,
        "max_luma_diff": round(max_luma_diff, 3),
        "max_color_diff": round(max_color_diff, 3),
        "pairs": pairs,
        "board_path": str(out_board) if out_board is not None else None,
    }


def motion_activity(video_path: str | os.PathLike[str] | Sequence[Any]) -> dict[str, Any]:
    """Camera-motion-compensated foreground DIS optical flow + black/duplicate/luma-jump audit."""
    frames, fps = _iter_video_frames(video_path)
    if not frames:
        raise ValueError("视频为空，无法检测运动活性")

    h0, w0 = frames[0].shape[:2]
    # Use ~480px width for fast & accurate DIS dense flow, scaled to 1080p-equivalent pixels
    aw = 480
    ah = max(64, round(h0 * (aw / float(w0))))
    sx = 1920.0 / float(aw)
    sy = 1080.0 / float(ah)

    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)

    # Outer 15% border mask used to estimate global camera translation/pan/zoom
    border_mask = np.zeros((ah, aw), dtype=bool)
    bx, by = max(4, round(aw * 0.15)), max(4, round(ah * 0.15))
    border_mask[:by, :] = True
    border_mask[-by:, :] = True
    border_mask[:, :bx] = True
    border_mask[:, -bx:] = True
    ys_grid, xs_grid = np.mgrid[0:ah, 0:aw].astype(np.float32)
    A_border = np.column_stack(
        (xs_grid[border_mask], ys_grid[border_mask], np.ones(int(border_mask.sum()), dtype=np.float32))
    )
    A_full = np.column_stack((xs_grid.ravel(), ys_grid.ravel(), np.ones(ah * aw, dtype=np.float32)))

    grays_full = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    grays_small = [cv2.resize(g, (aw, ah), interpolation=cv2.INTER_AREA) for g in grays_full]

    black_frames: list[int] = []
    luma_means: list[float] = []
    for idx, g in enumerate(grays_full):
        m_val = float(g.mean())
        luma_means.append(m_val)
        if m_val < 5.0 and float(np.percentile(g, 99)) < 12.0:
            black_frames.append(idx)

    luma_jumps: list[dict[str, Any]] = []
    duplicate_frames: list[int] = []
    fg_p95_per_step: list[float] = []

    for idx in range(1, len(frames)):
        dluma = abs(luma_means[idx] - luma_means[idx - 1])
        if dluma > 28.0:
            luma_jumps.append({"frame": idx, "luma_jump": round(dluma, 2)})

        mad = float(np.mean(np.abs(grays_small[idx].astype(np.float32) - grays_small[idx - 1].astype(np.float32))))
        if mad < 0.25:
            duplicate_frames.append(idx)

        flow = dis.calc(grays_small[idx - 1], grays_small[idx], None)
        u = flow[..., 0] * sx
        v = flow[..., 1] * sy

        # Robustly fit affine background camera flow on border ring (2-pass IRLS trimming foreground outliers)
        ub = u[border_mask]
        vb = v[border_mask]
        coef_u, _, _, _ = np.linalg.lstsq(A_border, ub, rcond=None)
        coef_v, _, _, _ = np.linalg.lstsq(A_border, vb, rcond=None)
        res_b = np.hypot(ub - A_border @ coef_u, vb - A_border @ coef_v)
        inlier = res_b <= max(1.5, float(np.percentile(res_b, 70)))
        if int(inlier.sum()) >= 32:
            coef_u, _, _, _ = np.linalg.lstsq(A_border[inlier], ub[inlier], rcond=None)
            coef_v, _, _, _ = np.linalg.lstsq(A_border[inlier], vb[inlier], rcond=None)

        u_cam = (A_full @ coef_u).reshape(ah, aw)
        v_cam = (A_full @ coef_v).reshape(ah, aw)
        fg_mag = np.hypot(u - u_cam, v - v_cam)
        fg_p95_per_step.append(float(np.percentile(fg_mag, 95)))

    dead_thresh = 0.75  # 1080p-equiv pixels/frame
    dead_head = 0
    for val in fg_p95_per_step:
        if val < dead_thresh:
            dead_head += 1
        else:
            break

    dead_tail = 0
    for val in reversed(fg_p95_per_step):
        if val < dead_thresh:
            dead_tail += 1
        else:
            break

    # Frozen mid-shot spans (>= 6 consecutive low-motion transitions strictly between active head and tail)
    frozen_mid_spans: list[list[int]] = []
    start_i = dead_head
    end_i = max(start_i, len(fg_p95_per_step) - dead_tail)
    run_start: int | None = None
    for step_idx in range(start_i, end_i):
        if fg_p95_per_step[step_idx] < 0.65:
            if run_start is None:
                run_start = step_idx
        else:
            if run_start is not None and (step_idx - run_start) >= 6:
                frozen_mid_spans.append([run_start, step_idx])
            run_start = None
    if run_start is not None and (end_i - run_start) >= 6:
        frozen_mid_spans.append([run_start, end_i])

    is_static_issue = (
        dead_head >= 12
        or dead_tail >= 12
        or len(frozen_mid_spans) > 0
        or len(duplicate_frames) >= 3
        or (len(fg_p95_per_step) > 0 and float(np.median(fg_p95_per_step)) < 0.60)
    )

    return {
        "frame_count": len(frames),
        "fps": round(fps, 3),
        "dead_head_frames": dead_head,
        "dead_tail_frames": dead_tail,
        "frozen_mid_spans": frozen_mid_spans,
        "duplicate_frames": duplicate_frames,
        "black_frames": black_frames,
        "luma_jumps": luma_jumps,
        "fg_flow_p95_median_px": round(float(np.median(fg_p95_per_step)), 3) if fg_p95_per_step else 0.0,
        "fg_flow_p95_max_px": round(float(max(fg_p95_per_step)), 3) if fg_p95_per_step else 0.0,
        "code": "E_STATIC" if is_static_issue else None,
        "severity": "warn" if (is_static_issue or black_frames or luma_jumps) else "ok",
    }


def _count_opposing_flashes_in_window(signed_steps: Sequence[int]) -> float:
    """Count flash pairs in a 1-second window from signed transitions `{-1, 0, +1}`.

    Collapses consecutive same-polarity transitions (e.g. multi-frame fade up = single `+1`).
    A single step change (`[+1]`) = `0.0` flashes; `[+1, -1]` = `1.0` flash;
    `[+1, -1, +1, -1]` = `2.0` flashes; `>= 5` collapsed alternating transitions (`>= 2.5` flashes)
    exceeds the `<= 2` flashes/s LMV safety ceiling.
    """
    collapsed: list[int] = []
    for s in signed_steps:
        if s == 0:
            continue
        if not collapsed or collapsed[-1] != s:
            collapsed.append(s)
    if len(collapsed) < 2:
        return 0.0
    return len(collapsed) / 2.0


def flash_safety(
    video_path: str | os.PathLike[str] | Sequence[Any],
    *,
    fps: float = 24.0,
) -> dict[str, Any]:
    """Scan rolling 1-second (24-frame) windows for full-frame, >=25% local, and saturated red flashes.

    Hard-fails (`passed=False`, `code='E_FLASH'`) if `> 2.0` flashes occur in any 1-second window!
    """
    frames, detected_fps = _iter_video_frames(video_path)
    if len(frames) < 2:
        return {
            "passed": True,
            "code": None,
            "severity": "ok",
            "frame_count": len(frames),
            "window_frames": max(2, int(round(fps))),
            "max_flashes_per_1s": 0.0,
            "worst_window": None,
        }

    eff_fps = fps if fps > 0 else detected_fps
    win_frames = max(2, int(round(eff_fps)))  # 24 frames = 23 frame-to-frame steps

    # Downsample spatially to ~320x180 to preserve >=25% area geometry accurately and fast
    small_rgb: list[np.ndarray] = []
    small_luma: list[np.ndarray] = []
    small_sat_red: list[np.ndarray] = []

    for f in frames:
        sm = cv2.resize(f, (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)
        b, g, r = sm[..., 0], sm[..., 1], sm[..., 2]
        # Rec.709 luma on 0..255
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        denom = np.maximum(r + g + b, 1.0)
        # Saturated red mask per WCAG/ITU red flash definition: R/(R+G+B) >= 0.8 and R high
        sat_r = ((r / denom) >= 0.78) & (r >= 155.0) & ((r - np.maximum(g, b)) >= 90.0)
        small_rgb.append(sm)
        small_luma.append(y)
        small_sat_red.append(sat_r.astype(np.float32))

    full_luma_signs: list[int] = []
    local_area_signs: list[int] = []
    red_flash_signs: list[int] = []

    for idx in range(1, len(frames)):
        y_prev, y_cur = small_luma[idx - 1], small_luma[idx]
        dy_mean = float(y_cur.mean() - y_prev.mean())
        darker_mean = min(float(y_prev.mean()), float(y_cur.mean()))
        if abs(dy_mean) >= 25.5 and darker_mean < 210.0:
            full_luma_signs.append(1 if dy_mean > 0 else -1)
        else:
            full_luma_signs.append(0)

        dy_pix = y_cur - y_prev
        pos_area = float((dy_pix >= 30.0).mean())
        neg_area = float((dy_pix <= -30.0).mean())
        if pos_area >= 0.25 and pos_area >= neg_area:
            local_area_signs.append(1)
        elif neg_area >= 0.25:
            local_area_signs.append(-1)
        else:
            local_area_signs.append(0)

        dr_pix = small_sat_red[idx] - small_sat_red[idx - 1]
        r_on = float((dr_pix > 0.5).mean())
        r_off = float((dr_pix < -0.5).mean())
        # Also catch full-frame red dominance jump even if slightly mixed with dark background
        r_dom_prev = float((small_rgb[idx - 1][..., 2] - np.maximum(small_rgb[idx - 1][..., 1], small_rgb[idx - 1][..., 0])).mean())
        r_dom_cur = float((small_rgb[idx][..., 2] - np.maximum(small_rgb[idx][..., 1], small_rgb[idx][..., 0])).mean())
        dr_dom = r_dom_cur - r_dom_prev
        if r_on >= 0.25 or dr_dom >= 35.0:
            red_flash_signs.append(1)
        elif r_off >= 0.25 or dr_dom <= -35.0:
            red_flash_signs.append(-1)
        else:
            red_flash_signs.append(0)

    n_steps = len(full_luma_signs)
    win_steps = max(1, win_frames - 1)
    max_full = 0.0
    max_local = 0.0
    max_red = 0.0
    max_overall = 0.0
    worst_window: dict[str, Any] | None = None

    num_windows = max(1, n_steps - win_steps + 1)
    for w_start in range(num_windows):
        w_end = min(n_steps, w_start + win_steps)
        c_full = _count_opposing_flashes_in_window(full_luma_signs[w_start:w_end])
        c_local = _count_opposing_flashes_in_window(local_area_signs[w_start:w_end])
        c_red = _count_opposing_flashes_in_window(red_flash_signs[w_start:w_end])
        # Combined channel step sign (any flash trigger on that frame transition)
        combined = [
            full_luma_signs[k] or local_area_signs[k] or red_flash_signs[k]
            for k in range(w_start, w_end)
        ]
        c_comb = max(c_full, c_local, c_red, _count_opposing_flashes_in_window(combined))
        max_full = max(max_full, c_full)
        max_local = max(max_local, c_local)
        max_red = max(max_red, c_red)
        if c_comb > max_overall:
            max_overall = c_comb
            worst_window = {
                "start_frame": w_start,
                "end_frame": w_end,
                "flashes": c_comb,
                "full_luma_flashes": c_full,
                "local_area_flashes": c_local,
                "red_flashes": c_red,
            }

    passed = max_overall <= 2.0
    return {
        "passed": passed,
        "code": None if passed else "E_FLASH",
        "severity": "ok" if passed else "fail",
        "frame_count": len(frames),
        "fps": round(eff_fps, 3),
        "window_frames": win_frames,
        "max_flashes_per_1s": max_overall,
        "max_full_luma_flashes_per_1s": max_full,
        "max_local_area_flashes_per_1s": max_local,
        "max_red_flashes_per_1s": max_red,
        "worst_window": worst_window,
    }


def _decode_audio_mono(path: Path, target_rate: int = 32000) -> np.ndarray | None:
    """Decode audio stream to float64 mono `[-1, 1]` at `target_rate`, returning `None` if no audio track."""
    if not path.is_file():
        raise FileNotFoundError(f"媒体文件不存在: {path}")

    # Fast pure-Python wave reader for standard 16/24/32-bit PCM WAV when sample rate matches
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                nframes = wf.getnframes()
                if sw in (2, 4) and sr > 0 and nframes > 0:
                    raw = wf.readframes(nframes)
                    if sw == 2:
                        arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
                    else:
                        arr = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
                    if ch > 1:
                        arr = arr.reshape(-1, ch).mean(axis=1)
                    if sr == target_rate:
                        return arr
        except wave.Error:
            pass

    ffmpeg_bin = _asset_path("ffmpeg") or (ROOT / "system" / "media" / "bin" / "ffmpeg.exe")
    if not ffmpeg_bin.is_file():
        return None
    cmd = [
        str(ffmpeg_bin),
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-ar",
        str(target_rate),
        "-ac",
        "1",
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = sp.run(cmd, capture_output=True, env=_TMP_ENV, creationflags=getattr(sp, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0 or not proc.stdout:
        return None
    return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float64)


def _waveform_xcorr(ref_pcm: np.ndarray, cur_pcm: np.ndarray, rate: int) -> dict[str, Any]:
    """FFT waveform cross-correlation with prefix-sum local-overlap L2 normalization (Section 6.1 & F10)."""
    n = min(len(ref_pcm), len(cur_pcm))
    if n < 64:
        return {"lag_samples": 0, "lag_ms": 0.0, "correlation": 0.0, "rate": rate}

    a = ref_pcm[:n].astype(np.float64, copy=False)
    b = cur_pcm[:n].astype(np.float64, copy=False)
    full_var_a = float(np.sum((a - a.mean()) ** 2))
    full_var_b = float(np.sum((b - b.mean()) ** 2))
    if full_var_a < 1e-12 or full_var_b < 1e-12:
        return {"lag_samples": 0, "lag_ms": 0.0, "correlation": 0.0, "rate": rate}

    min_overlap = max(64, min(n // 3, rate // 4))
    lim = min(round(2.0 * rate), n - min_overlap)
    if lim < 0:
        lim = 0

    fft_len = 1 << (2 * n - 1).bit_length()
    raw_xcorr = np.fft.irfft(np.conj(np.fft.rfft(a, fft_len)) * np.fft.rfft(b, fft_len), fft_len)

    pa = np.concatenate(([0.0], np.cumsum(a)))
    pa2 = np.concatenate(([0.0], np.cumsum(a * a)))
    pb = np.concatenate(([0.0], np.cumsum(b)))
    pb2 = np.concatenate(([0.0], np.cumsum(b * b)))

    shifts = np.arange(-lim, lim + 1, dtype=np.int64)
    raw_win = np.r_[raw_xcorr[fft_len - lim : fft_len], raw_xcorr[: lim + 1]] if lim > 0 else raw_xcorr[:1]

    # Overlap slice indices:
    # shift >= 0: a[0 : n - shift] vs b[shift : n]
    # shift <  0: a[-shift : n]    vs b[0 : n + shift]
    a_start = np.maximum(0, -shifts)
    a_end = n - np.maximum(0, shifts)
    b_start = np.maximum(0, shifts)
    b_end = n - np.maximum(0, -shifts)
    m = (a_end - a_start).astype(np.float64)

    su = pa[a_end] - pa[a_start]
    su2 = pa2[a_end] - pa2[a_start]
    sv = pb[b_end] - pb[b_start]
    sv2 = pb2[b_end] - pb2[b_start]

    cov = raw_win - (su * sv) / m
    var_u = np.maximum(0.0, su2 - (su * su) / m)
    var_v = np.maximum(0.0, sv2 - (sv * sv) / m)
    denom = np.sqrt(var_u * var_v)

    min_energy_a = 1e-6 * full_var_a
    min_energy_b = 1e-6 * full_var_b
    valid = (var_u >= min_energy_a) & (var_v >= min_energy_b) & (denom > 1e-12)
    norm_corr = np.where(valid, cov / np.maximum(denom, 1e-12), -2.0)

    peak_idx = int(np.argmax(norm_corr))
    if valid[peak_idx]:
        peak_val = float(norm_corr[peak_idx])
        near_peak = np.flatnonzero(valid & (norm_corr >= peak_val - 1e-3))
        # Break periodic-tone alias ties in favor of smallest |lag| (maximum signal overlap)
        best_idx = int(near_peak[int(np.argmin(np.abs(shifts[near_peak])))])
    else:
        best_idx = peak_idx
    shift = int(shifts[best_idx])
    best_corr = float(norm_corr[best_idx]) if valid[best_idx] else 0.0
    zero_corr = float(norm_corr[lim]) if valid[lim] else 0.0

    return {
        "lag_samples": shift,
        "lag_ms": round(1000.0 * shift / float(rate), 3),
        "correlation": round(best_corr, 5),
        "zero_lag_correlation": round(zero_corr, 5),
        "rate": rate,
    }


def lip_motion_check(
    video_path: str | os.PathLike[str],
    vocals_wav: str | os.PathLike[str],
    *,
    sung_windows: Sequence[tuple[float, float]] | None = None,
    license_tier: str = "internal",
) -> dict[str, Any]:
    """Check both waveform alignment (`E_LIP_WRONG_LINE`) and active-vocal mouth opening (`E_LIP_FROZEN`).

    Under `license_tier == 'release'`, NEVER loads `det_10g.onnx` (`release_ok='不可'`) or MediaPipe `mp`
    (`release_ok='待核'`). If registered YuNet is absent in `release`, returns `'未检查'` for face/mouth
    detectors per Hard Rule 21 without pretending mouth motion passed.
    """
    tier = _normalize_license_tier(license_tier)
    v_path = Path(video_path)
    w_path = Path(vocals_wav)
    frames, fps = _iter_video_frames(v_path)
    if not frames:
        raise ValueError(f"视频无有效帧: {v_path}")

    rate = 32000
    vocals = _decode_audio_mono(w_path, rate)
    if vocals is None or len(vocals) == 0:
        raise ValueError(f"无法解码干声音频: {w_path}")

    vid_audio = _decode_audio_mono(v_path, rate)
    codes: list[str] = []
    if vid_audio is not None and len(vid_audio) >= 64:
        xcorr = _waveform_xcorr(vocals, vid_audio, rate)
        xcorr["status"] = "已检查"
        if xcorr["correlation"] < 0.50 or abs(xcorr["lag_ms"]) > 42.0:
            codes.append("E_LIP_WRONG_LINE")
    else:
        xcorr = {"status": "未检查", "reason": "视频文件不含内嵌音轨"}

    # Determine active vocal frames (voice_db >= -28.0 dBFS, optionally bounded by sung_windows)
    active_frames: list[int] = []
    frame_dbs: list[float] = []
    for idx in range(len(frames)):
        s0 = round(idx * rate / fps)
        s1 = min(len(vocals), round((idx + 1) * rate / fps))
        seg = vocals[s0:s1]
        db = float(10.0 * np.log10(np.mean(seg * seg) + 1e-12)) if seg.size > 0 else -120.0
        frame_dbs.append(db)

        in_window = True
        if sung_windows:
            t_sec = idx / fps
            dur_s = len(frames) / fps
            in_window = False
            for ws, we in sung_windows:
                if we > dur_s + 1.0:  # interpreted as frame indices
                    if ws <= idx < we:
                        in_window = True
                        break
                else:
                    if ws <= t_sec <= we:
                        in_window = True
                        break
        if in_window and db >= -28.0:
            active_frames.append(idx)

    # Check detector availability under license_tier BEFORE loading any ONNX or MediaPipe model
    if tier == "release":
        yunet_path = _resolve_release_yunet_path()
        if yunet_path is None or not hasattr(cv2, "FaceDetectorYN"):
            hard_fail = len(codes) > 0
            return {
                "status": "拦截" if hard_fail else "未检查",
                "license_tier": tier,
                "face_detector_status": "未检查",
                "mouth_detector_status": "未检查",
                "landmark_status": "未检查",
                "reason": "release 许可档禁用非商用 det_10g 与待核 mp (face_landmarker.task)，且当前未登记商用 YuNet 检测器",
                "passed": False if hard_fail else None,
                "hard_fail": hard_fail,
                "codes": codes,
                "primary_code": codes[0] if codes else None,
                "severity": "fail" if hard_fail else "unchecked",
                "frame_count": len(frames),
                "active_vocal_frames": len(active_frames),
                "max_voice_db": round(max(frame_dbs), 2) if frame_dbs else -120.0,
                "audio_xcorr": xcorr,
                "landmark_tracked_frames": 0,
                "active_lip_ratio_std": None,
                "active_lip_ratio_range": None,
                "active_mouth_flow_p90_px": None,
                "active_mouth_luma_diff_p90": None,
                "human_full_speed_watch_required": True,
            }

    # Measure mouth motion via MediaPipe landmarks (ONLY in internal tier; mp has release_ok='待核') + mouth-ROI optical flow
    mp_task = None if tier == "release" else _asset_path("mp")
    lip_ratios: dict[int, float] = {}
    mouth_boxes: dict[int, tuple[int, int, int, int, int, int, int, int]] = {}
    face_det_status = "未检查"
    face_det_model: str | None = None

    landmarker = None
    if tier == "internal" and mp is not None and mp_task is not None:
        try:
            opts = mp.tasks.vision.FaceLandmarkerOptions(
                base_options=mp.tasks.vision.BaseOptions(model_asset_path=str(mp_task)),
                num_faces=1,
                running_mode=mp.tasks.vision.RunningMode.IMAGE,
            )
            landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(opts)
        except Exception:
            landmarker = None

    landmark_status = "已检查" if landmarker is not None else "未检查"

    try:
        for idx, bgr in enumerate(frames):
            fh, fw = bgr.shape[:2]
            faces, f_st, f_mod = _detect_faces(bgr, license_tier=tier)
            face_det_status = f_st
            face_det_model = f_mod
            if faces:
                lx, ty, bw, bh, _ = faces[0]
            else:
                # Fallback central portrait zone when testing synthetic face/mouth fixtures in internal tier
                bw, bh = fw * 0.36, fh * 0.45
                lx, ty = (fw - bw) * 0.5, fh * 0.18

            # Upper-face reference box (forehead/eyes) & lower-face mouth ROI box
            ux0, uy0 = max(0, int(lx + bw * 0.15)), max(0, int(ty + bh * 0.10))
            ux1, uy1 = min(fw, int(lx + bw * 0.85)), min(fh, int(ty + bh * 0.48))
            mx0, my0 = max(0, int(lx + bw * 0.18)), max(0, int(ty + bh * 0.58))
            mx1, my1 = min(fw, int(lx + bw * 0.82)), min(fh, int(ty + bh * 0.96))
            mouth_boxes[idx] = (mx0, my0, mx1, my1, ux0, uy0, ux1, uy1)

            if landmarker is not None and faces:
                rx0 = max(0, int(lx - bw * 0.5))
                ry0 = max(0, int(ty - bh * 0.5))
                rx1 = min(fw, int(lx + bw * 1.5))
                ry1 = min(fh, int(ty + bh * 1.5))
                roi_rgb = cv2.cvtColor(bgr[ry0:ry1, rx0:rx1], cv2.COLOR_BGR2RGB)
                det_res = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=roi_rgb))
                if det_res.face_landmarks:
                    pts = np.array(
                        [(rx0 + p.x * roi_rgb.shape[1], ry0 + p.y * roi_rgb.shape[0]) for p in det_res.face_landmarks[0]]
                    )
                    m_width = float(np.linalg.norm(pts[61] - pts[291]))
                    m_gap = float(np.linalg.norm(pts[13] - pts[14]))
                    lip_ratios[idx] = m_gap / max(m_width, 1.0)
                    pad_m = max(8, int(m_width * 0.35))
                    mx0 = max(0, int(min(pts[61, 0], pts[291, 0]) - pad_m))
                    mx1 = min(fw, int(max(pts[61, 0], pts[291, 0]) + pad_m))
                    my0 = max(0, int(min(pts[13, 1], pts[0, 1]) - pad_m))
                    my1 = min(fh, int(max(pts[14, 1], pts[17, 1]) + pad_m))
                    mouth_boxes[idx] = (mx0, my0, mx1, my1, ux0, uy0, ux1, uy1)
    finally:
        if landmarker is not None:
            landmarker.close()

    # Compute head-motion-compensated vertical mouth optical flow + mouth frame-diff across active frames
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    active_mouth_flows: list[float] = []
    active_mouth_diffs: list[float] = []

    active_set = set(active_frames)
    for idx in range(1, len(frames)):
        if idx not in active_set and (idx - 1) not in active_set:
            continue
        mx0, my0, mx1, my1, ux0, uy0, ux1, uy1 = mouth_boxes[idx]
        if (mx1 - mx0) < 12 or (my1 - my0) < 12:
            continue
        # Run DIS on face region encompassing both upper face and mouth
        fx0, fy0 = min(mx0, ux0), min(my0, uy0)
        fx1, fy1 = max(mx1, ux1), max(my1, uy1)
        if (fx1 - fx0) < 16 or (fy1 - fy0) < 16:
            continue
        flow = dis.calc(
            np.ascontiguousarray(grays[idx - 1][fy0:fy1, fx0:fx1]),
            np.ascontiguousarray(grays[idx][fy0:fy1, fx0:fx1]),
            None,
        )
        u_slice = flow[uy0 - fy0 : uy1 - fy0, ux0 - fx0 : ux1 - fx0]
        m_slice = flow[my0 - fy0 : my1 - fy0, mx0 - fx0 : mx1 - fx0]
        if m_slice.size == 0:
            continue
        head_dx = float(np.median(u_slice[..., 0])) if u_slice.size > 0 else 0.0
        head_dy = float(np.median(u_slice[..., 1])) if u_slice.size > 0 else 0.0
        rel_mag = np.hypot(m_slice[..., 0] - head_dx, m_slice[..., 1] - head_dy)
        active_mouth_flows.append(float(np.percentile(rel_mag, 90)))

        diff_m = np.abs(
            grays[idx][my0:my1, mx0:mx1].astype(np.float32)
            - grays[idx - 1][my0:my1, mx0:mx1].astype(np.float32)
        )
        active_mouth_diffs.append(float(np.percentile(diff_m, 90)))

    active_lip_vals = [lip_ratios[i] for i in active_frames if i in lip_ratios]
    lip_ratio_std = float(np.std(active_lip_vals)) if len(active_lip_vals) >= 3 else None
    lip_ratio_range = (
        float(max(active_lip_vals) - min(active_lip_vals)) if len(active_lip_vals) >= 3 else None
    )
    mouth_flow_p90 = float(np.percentile(active_mouth_flows, 90)) if active_mouth_flows else 0.0
    mouth_diff_p90 = float(np.percentile(active_mouth_diffs, 90)) if active_mouth_diffs else 0.0

    if len(active_frames) >= 4:
        if lip_ratio_std is not None:
            frozen = lip_ratio_std < 0.008 and (lip_ratio_range or 0.0) < 0.025 and mouth_flow_p90 < 0.35
        else:
            frozen = mouth_flow_p90 < 0.35 and mouth_diff_p90 < 2.0
        if frozen:
            codes.append("E_LIP_FROZEN")

    hard_fail = len(codes) > 0
    return {
        "status": "拦截" if hard_fail else "已检查",
        "license_tier": tier,
        "face_detector_status": face_det_status,
        "face_detector": face_det_model,
        "mouth_detector_status": "已检查",
        "landmark_status": landmark_status,
        "passed": not hard_fail,
        "hard_fail": hard_fail,
        "codes": codes,
        "primary_code": codes[0] if codes else None,
        "severity": "fail" if hard_fail else "ok",
        "frame_count": len(frames),
        "active_vocal_frames": len(active_frames),
        "max_voice_db": round(max(frame_dbs), 2) if frame_dbs else -120.0,
        "audio_xcorr": xcorr,
        "landmark_tracked_frames": len(lip_ratios),
        "active_lip_ratio_std": round(lip_ratio_std, 5) if lip_ratio_std is not None else None,
        "active_lip_ratio_range": round(lip_ratio_range, 5) if lip_ratio_range is not None else None,
        "active_mouth_flow_p90_px": round(mouth_flow_p90, 4),
        "active_mouth_luma_diff_p90": round(mouth_diff_p90, 3),
        "human_full_speed_watch_required": True,
    }


def _checkerboard_2px_residual(gray: np.ndarray) -> float:
    """Section 4.6 2-pixel phase parity residual (consistent with `review.py` `parity()`)."""
    p = gray.astype(np.float64)
    if p.shape[0] < 8 or p.shape[1] < 8:
        return 0.0
    z = p[1:-1, 1:-1] - 0.25 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
    means = [float(z[a::2, b::2].mean()) for a in (0, 1) for b in (0, 1)]
    return float(np.std(means))


def _fft_periodic_ratios(gray: np.ndarray) -> dict[str, float]:
    """Measure 2px, 4px, and 8px spatial period FFT spike energy vs local spectral baseline."""
    h, w = gray.shape[:2]
    # Center crop up to 1024x1024 power-of-2 patch for clean exact 2/4/8px DFT bin alignment
    side_h = min(1024, (h // 16) * 16)
    side_w = min(1024, (w // 16) * 16)
    if side_h < 64 or side_w < 64:
        return {"period_2px_ratio": 1.0, "period_4px_ratio": 1.0, "period_8px_ratio": 1.0, "max_ratio": 1.0}
    y0 = (h - side_h) // 2
    x0 = (w - side_w) // 2
    patch = gray[y0 : y0 + side_h, x0 : x0 + side_w].astype(np.float64)
    patch -= patch.mean()
    win = np.outer(np.hanning(side_h), np.hanning(side_w))
    mag = np.abs(np.fft.fft2(patch * win))

    out: dict[str, float] = {}
    for period in (2, 4, 8):
        fx = side_w // period
        fy = side_h // period
        # Check horizontal, vertical, and diagonal harmonics vs surrounding +-12 bin neighborhood excluding peak
        ratios_p: list[float] = []
        for cy, cx in ((0, fx), (fy, 0), (fy, fx)):
            ys = [(cy + dy) % side_h for dy in range(-10, 11)]
            xs = [(cx + dx) % side_w for dx in range(-10, 11)]
            sub = mag[np.ix_(ys, xs)]
            peak = float(np.max(sub[9:12, 9:12]))
            mask = np.ones_like(sub, dtype=bool)
            mask[8:13, 8:13] = False
            base = max(float(np.median(sub[mask])), 1e-9)
            ratios_p.append(peak / base)
        out[f"period_{period}px_ratio"] = round(max(ratios_p), 3)

    out["max_ratio"] = round(max(out["period_2px_ratio"], out["period_4px_ratio"], out["period_8px_ratio"]), 3)
    return out


def _tile_seam_512_ratio(bgr: np.ndarray) -> dict[str, float]:
    """Detect 512-pixel VAE tiling seam discontinuities (`F46`, threshold `<= 1.15`)."""
    h, w = bgr.shape[:2]
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)

    edge_ratios: list[float] = []
    brightness_ratios: list[float] = []

    for x in range(512, w - 16, 512):
        seam_step = float(np.mean(np.linalg.norm(lab[:, x] - lab[:, x - 1], axis=-1)))
        ctrl_left = float(np.mean(np.linalg.norm(lab[:, x - 7] - lab[:, x - 8], axis=-1)))
        ctrl_right = float(np.mean(np.linalg.norm(lab[:, x + 8] - lab[:, x + 7], axis=-1)))
        ctrl = max(0.5 * (ctrl_left + ctrl_right), 0.5)
        edge_ratios.append(seam_step / ctrl)

        m_left = max(float(gray[:, x - 8 : x].mean()), 1.0)
        m_right = max(float(gray[:, x : x + 8].mean()), 1.0)
        brightness_ratios.append(max(m_left, m_right) / min(m_left, m_right))

    for y in range(512, h - 16, 512):
        seam_step = float(np.mean(np.linalg.norm(lab[y, :] - lab[y - 1, :], axis=-1)))
        ctrl_up = float(np.mean(np.linalg.norm(lab[y - 7, :] - lab[y - 8, :], axis=-1)))
        ctrl_dn = float(np.mean(np.linalg.norm(lab[y + 8, :] - lab[y + 7, :], axis=-1)))
        ctrl = max(0.5 * (ctrl_up + ctrl_dn), 0.5)
        edge_ratios.append(seam_step / ctrl)

        m_up = max(float(gray[y - 8 : y, :].mean()), 1.0)
        m_dn = max(float(gray[y : y + 8, :].mean()), 1.0)
        brightness_ratios.append(max(m_up, m_dn) / min(m_up, m_dn))

    b_ratio = max(brightness_ratios) if brightness_ratios else 1.0
    e_ratio = max(edge_ratios) if edge_ratios else 1.0
    return {
        "brightness_ratio": round(b_ratio, 4),
        "edge_jump_ratio": round(e_ratio, 4),
    }


def still_telemetry(
    image_path: str | os.PathLike[str] | np.ndarray,
    *,
    license_tier: str = "internal",
) -> dict[str, Any]:
    """Compute all 6 Section 4.6 still image telemetry metrics (uncalibrated warning screen)."""
    tier = _normalize_license_tier(license_tier)
    bgr = read_bgr(image_path)
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray_f32 = gray.astype(np.float32)

    phase_2px = _checkerboard_2px_residual(gray)
    frame_clip_pct = 100.0 * float((gray >= 250).mean())

    faces, face_det_status, face_det_model = _detect_faces(bgr, license_tier=tier)
    face_clip_pct: float | None = None
    if faces:
        fx, fy, fw, fh, _ = faces[0]
        x0, y0 = max(0, int(fx + fw * 0.12)), max(0, int(fy + fh * 0.12))
        x1, y1 = min(w, int(fx + fw * 0.88)), min(h, int(fy + fh * 0.88))
        if x1 > x0 and y1 > y0:
            face_clip_pct = 100.0 * float((gray[y0:y1, x0:x1] >= 250).mean())

    lap_var = float(cv2.Laplacian(gray_f32, cv2.CV_32F).var())
    dark_p5 = float(np.percentile(gray_f32, 5))
    fft_info = _fft_periodic_ratios(gray)
    seam_info = _tile_seam_512_ratio(bgr)

    warnings: list[dict[str, str]] = []
    if phase_2px >= 0.50:
        warnings.append({"code": "E_GRID", "message": f"2px 棋盘格相位残差 {phase_2px:.3f} >= 0.50 初值"})
    eff_clip = face_clip_pct if face_clip_pct is not None else frame_clip_pct
    if face_clip_pct is not None and face_clip_pct > 0.05:
        warnings.append({"code": "E_OIL", "message": f"脸部过曝 (>=250) 像素占比 {face_clip_pct:.3f}% > 0.05% 初值"})
    elif face_clip_pct is None and eff_clip > 0.50:
        warnings.append({"code": "E_OIL", "message": f"全幅高光过曝 (>=250) 占比 {frame_clip_pct:.3f}%"})
    if lap_var < 140.0:
        warnings.append({"code": "E_SMALL_FACE", "message": f"拉普拉斯清晰度方差 {lap_var:.1f} < 140 初值"})
    if dark_p5 > 16.0:
        warnings.append({"code": "E_TONE", "message": f"暗部第 5 百分位黑位 {dark_p5:.1f}/255 > 16 初值（黑位抬灰风险）"})
    if fft_info["max_ratio"] > 3.5:
        warnings.append({"code": "E_GRID", "message": f"2/4/8px 频谱周期尖峰比 {fft_info['max_ratio']:.2f}x 显著高于邻域基线"})
    if seam_info["brightness_ratio"] > 1.15 or seam_info["edge_jump_ratio"] > 2.2:
        warnings.append(
            {
                "code": "E_GRID",
                "message": f"512px 分块边界异常 (亮度比={seam_info['brightness_ratio']:.3f}, 跃变比={seam_info['edge_jump_ratio']:.2f}，F46)",
            }
        )

    return {
        "width": w,
        "height": h,
        "license_tier": tier,
        "face_detector_status": face_det_status,
        "face_detector": face_det_model,
        "faces_detected": len(faces) if face_det_status != "未检查" else None,
        "phase_residual_2px": round(phase_2px, 5),
        "frame_highlight_clip_pct": round(frame_clip_pct, 4),
        "face_highlight_clip_pct": round(face_clip_pct, 4) if face_clip_pct is not None else None,
        "face_highlight_clip_status": "未检查" if face_det_status == "未检查" else "已检查",
        "laplacian_sharpness_var": round(lap_var, 2),
        "dark_p5": round(dark_p5, 2),
        "fft_periodic": fft_info,
        "tile_seam_512": seam_info,
        "tile_seam_512_brightness_ratio": seam_info["brightness_ratio"],
        "warnings": warnings,
        "severity": "warn_uncalibrated" if warnings else "ok",
    }


def _draw_label_bar(tile_bgr: np.ndarray, text: str, bar_h: int = 36) -> np.ndarray:
    """Render a dark header bar with Unicode Chinese/English caption onto a BGR tile."""
    h, w = tile_bgr.shape[:2]
    bar = np.full((bar_h, w, 3), (24, 24, 24), dtype=np.uint8)

    if Image is not None and ImageDraw is not None and ImageFont is not None:
        pil_bar = Image.fromarray(cv2.cvtColor(bar, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil_bar)
        font = None
        for font_candidate in (
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
            r"C:\Windows\Fonts\malgun.ttf",
        ):
            if os.path.isfile(font_candidate):
                try:
                    font = ImageFont.truetype(font_candidate, 18)
                    break
                except OSError:
                    continue
        if font is None:
            font = ImageFont.load_default()
        draw.text((10, 7), text, fill=(240, 240, 240), font=font)
        bar = cv2.cvtColor(np.asarray(pil_bar), cv2.COLOR_RGB2BGR)
    else:
        ascii_text = text.encode("ascii", errors="replace").decode("ascii")
        cv2.putText(bar, ascii_text, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (240, 240, 240), 1, cv2.LINE_AA)

    return np.vstack((bar, tile_bgr))


def _crop_clamped_zoom(bgr: np.ndarray, cx: float, cy: float, half_w: float, half_h: float, out_w: int = 420, out_h: int = 340) -> np.ndarray:
    h, w = bgr.shape[:2]
    hw = max(24.0, min(half_w, w * 0.5))
    hh = max(24.0, min(half_h, h * 0.5))
    x0 = int(round(max(0.0, min(w - 2 * hw, cx - hw))))
    y0 = int(round(max(0.0, min(h - 2 * hh, cy - hh))))
    x1 = min(w, int(round(x0 + 2 * hw)))
    y1 = min(h, int(round(y0 + 2 * hh)))
    patch = bgr[y0:y1, x0:x1]
    if patch.size == 0:
        return np.zeros((out_h, out_w, 3), dtype=np.uint8)
    # Preserve aspect inside out_w x out_h with neutral dark-gray letterbox
    ph, pw = patch.shape[:2]
    scale = min(out_w / float(pw), out_h / float(ph))
    nw, nh = max(1, round(pw * scale)), max(1, round(ph * scale))
    interp = cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA
    resized = cv2.resize(patch, (nw, nh), interpolation=interp)
    canvas = np.full((out_h, out_w, 3), (32, 32, 32), dtype=np.uint8)
    ox, oy = (out_w - nw) // 2, (out_h - nh) // 2
    canvas[oy : oy + nh, ox : ox + nw] = resized
    return canvas


def make_review_board(
    candidate_img: str | os.PathLike[str],
    canon_img: str | os.PathLike[str] | None,
    out_dir: str | os.PathLike[str],
    *,
    license_tier: str = "internal",
) -> dict[str, Any]:
    """Generate side-by-side canon comparison PNG + 8-part magnification crop sheet + template JSON."""
    tier = _normalize_license_tier(license_tier)
    out_p = _assert_safe_write_path(out_dir, context="make_review_board(--out-dir)", is_dir=True)
    cand_path = Path(candidate_img)
    if canon_img is None or not str(canon_img).strip():
        resolved_canon = _asset_path("anchor.head-flat")
        if resolved_canon is None:
            raise FileNotFoundError("未提供 canon_img 且无法从 registry.json 定位 anchor.head-flat")
        canon_path = resolved_canon
    else:
        canon_path = Path(canon_img)

    cand_bgr = read_bgr(cand_path)
    canon_bgr = read_bgr(canon_path)
    cand_sha = _sha256_file(cand_path)
    canon_sha = _sha256_file(canon_path)

    out_p.mkdir(parents=True, exist_ok=True)

    # 1. Side-by-side full + matched-face board
    target_h = 960
    def _scale_to_h(im: np.ndarray, th: int) -> np.ndarray:
        ih, iw = im.shape[:2]
        tw = max(64, round(iw * (th / float(ih))))
        return cv2.resize(im, (tw, th), interpolation=cv2.INTER_AREA)

    left_panel = _draw_label_bar(
        _scale_to_h(canon_bgr, target_h),
        f"母图 CANON ({canon_path.name}) | sha256:{canon_sha[:12]}",
    )
    right_panel = _draw_label_bar(
        _scale_to_h(cand_bgr, target_h),
        f"候选图 CANDIDATE ({cand_path.name}) | sha256:{cand_sha[:12]}",
    )

    cand_faces, face_det_status, face_det_model = _detect_faces(cand_bgr, license_tier=tier)
    canon_faces, _, _ = _detect_faces(canon_bgr, license_tier=tier)

    panels = [left_panel, np.full((left_panel.shape[0], 8, 3), (60, 60, 60), dtype=np.uint8), right_panel]
    if cand_faces and canon_faces:
        cfx, cfy, cfw, cfh, _ = canon_faces[0]
        xfx, xfy, xfw, xfh, _ = cand_faces[0]
        c_face_tile = _draw_label_bar(
            _crop_clamped_zoom(canon_bgr, cfx + cfw * 0.5, cfy + cfh * 0.5, cfw * 0.85, cfh * 0.85, 480, 462),
            "母图正脸同尺寸放大",
        )
        x_face_tile = _draw_label_bar(
            _crop_clamped_zoom(cand_bgr, xfx + xfw * 0.5, xfy + xfh * 0.5, xfw * 0.85, xfh * 0.85, 480, 462),
            "候选正脸同尺寸放大",
        )
        face_col = np.vstack((c_face_tile, x_face_tile))
        # Pad/trim face_col height to match left_panel
        diff_h = left_panel.shape[0] - face_col.shape[0]
        if diff_h > 0:
            face_col = np.vstack((face_col, np.full((diff_h, face_col.shape[1], 3), (24, 24, 24), dtype=np.uint8)))
        elif diff_h < 0:
            face_col = face_col[: left_panel.shape[0], :]
        panels.extend([np.full((left_panel.shape[0], 8, 3), (60, 60, 60), dtype=np.uint8), face_col])

    side_by_side = np.hstack(panels)
    side_by_side_path = out_p / "canon_side_by_side.png"
    write_png(side_by_side_path, side_by_side)

    # 2. 8-part magnification crop sheet (state_db.EIGHT_PARTS)
    ch, cw = cand_bgr.shape[:2]
    if cand_faces:
        fx, fy, fw, fh, kps = cand_faces[0]
        fcx = fx + fw * 0.5
        fcy = fy + fh * 0.5
        # Estimate whether candidate is full-body, half-body, or close-up based on head-to-canvas ratio
        body_span_below = (ch - (fy + fh)) / max(fh, 1.0)
        is_full_body = body_span_below >= 3.8
        is_half_body = 1.4 <= body_span_below < 3.8
    else:
        fcx, fcy = cw * 0.5, ch * 0.20
        fw, fh = cw * 0.22, ch * 0.16
        fx, fy = fcx - fw * 0.5, fcy - fh * 0.5
        kps = None
        is_full_body = ch >= cw
        is_half_body = False

    if kps is not None and len(kps) >= 5:
        eye_cx = float(0.5 * (kps[0][0] + kps[1][0]))
        eye_cy = float(0.5 * (kps[0][1] + kps[1][1]))
        mouth_cx = float(0.5 * (kps[3][0] + kps[4][0]))
        mouth_cy = float(0.5 * (kps[3][1] + kps[4][1]))
    else:
        eye_cx, eye_cy = fcx, fy + fh * 0.40
        mouth_cx, mouth_cy = fcx, fy + fh * 0.76

    # Define 8 anatomical magnification regions in exact state_db.EIGHT_PARTS order
    crop_specs: list[tuple[str, float, float, float, float, str]] = [
        ("双眼", eye_cx, eye_cy, fw * 0.55, fh * 0.28, ""),
        ("嘴", mouth_cx, mouth_cy, fw * 0.42, fh * 0.25, ""),
        ("左右耳", fcx, eye_cy + fh * 0.08, fw * 0.92, fh * 0.36, "核右上耳骨银球/耳垂无钉"),
        (
            "左右手",
            fcx,
            min(ch * 0.56, fcy + fh * (2.6 if is_full_body else 1.8)),
            min(cw * 0.45, fw * 2.4),
            min(ch * 0.22, fh * 1.35),
            "数每手5指/左腕链/右无名指圈",
        ),
        (
            "腰和衣服接缝",
            fcx,
            min(ch * 0.52, fcy + fh * 2.4) if (is_full_body or is_half_body) else ch * 0.85,
            min(cw * 0.36, fw * 1.8),
            min(ch * 0.18, fh * 1.1),
            "" if (is_full_body or is_half_body) else "若画外填'画外'",
        ),
        (
            "膝盖",
            fcx,
            min(ch * 0.74, fcy + fh * 4.4) if is_full_body else ch * 0.88,
            min(cw * 0.32, fw * 1.6),
            min(ch * 0.16, fh * 1.0),
            "" if is_full_body else "若画外填'画外'",
        ),
        (
            "脚和鞋",
            fcx,
            ch * 0.90 if is_full_body else ch * 0.92,
            min(cw * 0.34, fw * 1.7),
            ch * 0.10,
            "核脚脱鞋细缝/腿靴融合" if is_full_body else "若画外填'画外'",
        ),
        (
            "脚与地面接触处",
            fcx,
            ch * 0.95 if is_full_body else ch * 0.95,
            min(cw * 0.38, fw * 1.9),
            ch * 0.06,
            "核落地接触暗影/悬空" if is_full_body else "若画外填'画外'",
        ),
    ]

    tiles: list[np.ndarray] = []
    for idx, (part_name, cx_p, cy_p, hw_p, hh_p, note) in enumerate(crop_specs, 1):
        zoom_tile = _crop_clamped_zoom(cand_bgr, cx_p, cy_p, hw_p, hh_p, 440, 340)
        caption = f"{idx}. {part_name}" + (f" ({note})" if note else "")
        tiles.append(_draw_label_bar(zoom_tile, caption))

    row1 = np.hstack(tiles[:4])
    row2 = np.hstack(tiles[4:])
    eight_parts_png_path = out_p / "eight_parts_crops.png"
    write_png(eight_parts_png_path, np.vstack((row1, row2)))

    # 3. Write eight_parts.template.json requiring explicit human/AI inspection observations
    template_payload = {
        "candidate_path": str(cand_path),
        "candidate_sha256": cand_sha,
        "canon_path": str(canon_path),
        "canon_sha256": canon_sha,
        "license_tier": tier,
        "face_detector_status": face_det_status,
        "face_detector": face_det_model,
        "side_by_side_board": str(side_by_side_path),
        "eight_parts_board": str(eight_parts_png_path),
        "instructions": "请对照八处放大图逐项填写具体肉眼观察（未入画部位必须填 '画外'；留空或填 '未检查' 将被 select 门禁直接拒收）",
        "eight_parts": {part: "" for part in state_db.EIGHT_PARTS},
    }
    template_json_path = _assert_safe_write_path(out_p / "eight_parts.template.json", context="eight_parts.template.json")
    template_bytes = (json.dumps(template_payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    template_json_path.write_bytes(template_bytes)

    return {
        "ok": True,
        "license_tier": tier,
        "face_detector_status": face_det_status,
        "face_detector": face_det_model,
        "candidate_sha256": cand_sha,
        "canon_sha256": canon_sha,
        "side_by_side_png": str(side_by_side_path),
        "eight_parts_png": str(eight_parts_png_path),
        "eight_parts_template_json": str(template_json_path),
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="gates.py",
        description="LMV 7.0 客观画质/音画门禁与八处放大对照板生成器",
    )
    ap.add_argument("--video", default="", help="待检查视频路径（运行运动活性与闪光安全检查；配 --first-frame 跑影调漂移；配 --vocals 跑口型检查）")
    ap.add_argument("--first-frame", default="", help="首帧定妆图路径（配合 --video 执行 16.3 运动补偿影调漂移检查）")
    ap.add_argument("--flash-frames", default="", help="逗号分隔的有意白闪帧号（影调检查自动跳过）")
    ap.add_argument("--calibrated", action="store_true", help="G2b 标定完成后启用影调硬门禁级别")
    ap.add_argument("--vocals", default="", help="主唱干声 WAV 路径（配合 --video 执行口型波形互相关与嘴部冻结硬门禁）")
    ap.add_argument("--still", default="", help="待测静图路径（输出 4.6 六项静图遥测指标）")
    ap.add_argument("--style-compare", nargs="+", default=[], help="跨镜风格对照（传入 >=2 张静图或视频路径）")
    ap.add_argument("--board-candidate", default="", help="生成母图并排+八处放大审图板的候选图路径")
    ap.add_argument("--board-canon", default="", help="母图路径（默认自动取登记表 anchor.head-flat）")
    ap.add_argument("--out-dir", default="", help="对照板或报告输出目录（默认 <LMV>\\var\\cache\\review_boards\\<stem>）")
    ap.add_argument(
        "--license-tier",
        choices=["internal", "release"],
        default="internal",
        help="许可档位（release 档严禁加载非商用 det_10g 与待核 mp，缺商用 YuNet 时标 '未检查'）",
    )
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(ROOT))
    ap = build_parser()
    args = ap.parse_args(list(argv) if argv is not None else None)

    if not any((args.video, args.still, args.style_compare, args.board_candidate)):
        ap.print_help(sys.stderr)
        return 2

    report: dict[str, Any] = {"ok": True, "license_tier": args.license_tier}
    hard_failed = False

    try:
        job_proc.system_resources(ROOT, enforce=True)
        tier = _normalize_license_tier(args.license_tier)

        if args.still:
            report["still_telemetry"] = still_telemetry(args.still, license_tier=tier)

        if args.board_candidate:
            raw_stem = Path(args.board_candidate).stem or "candidate"
            safe_stem = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "_", raw_stem).strip("._") or "candidate"
            out_d = (
                Path(args.out_dir)
                if args.out_dir
                else (ROOT / "var" / "cache" / "review_boards" / safe_stem)
            )
            report["review_board"] = make_review_board(
                args.board_candidate,
                args.board_canon or None,
                out_d,
                license_tier=tier,
            )

        if args.style_compare:
            out_b = (Path(args.out_dir) / "style_compare_board.png") if args.out_dir else None
            sc = style_board_compare(args.style_compare, out_board=out_b, calibrated=args.calibrated)
            report["style_compare"] = sc
            if sc["severity"] == "fail":
                hard_failed = True

        if args.video:
            vid_p = Path(args.video)
            if vid_p.is_file():
                report["video_sha256"] = _sha256_file(vid_p)
            fl_res = flash_safety(args.video)
            mo_res = motion_activity(args.video)
            report["flash_safety"] = fl_res
            report["motion_activity"] = mo_res
            if not fl_res["passed"]:
                hard_failed = True

            if args.first_frame:
                ff_list = [int(x.strip()) for x in args.flash_frames.split(",") if x.strip().isdigit()]
                td_res = tonal_drift(
                    args.video,
                    args.first_frame,
                    flash_frames=ff_list,
                    calibrated=args.calibrated,
                    license_tier=tier,
                )
                report["tonal_drift"] = td_res
                if td_res.get("severity") == "fail":
                    hard_failed = True

            if args.vocals:
                lip_res = lip_motion_check(args.video, args.vocals, license_tier=tier)
                report["lip_motion_check"] = lip_res
                if lip_res["hard_fail"]:
                    hard_failed = True

        report["ok"] = not hard_failed
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            verdict = "PASS" if report["ok"] else "FAIL"
            print(f"[gates {verdict}]")
            for k, v in report.items():
                if k == "ok":
                    continue
                print(f"  {k}: {json.dumps(v, ensure_ascii=False)}")
        return 0 if report["ok"] else 2

    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[gates 错误] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
