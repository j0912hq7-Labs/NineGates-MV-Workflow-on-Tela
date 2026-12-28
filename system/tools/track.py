"""LMV Point, MediaPipe Face-Envelope, and Blender Planar Tracker (`track.json` Appendix F.6).

Implements:
- Pyramidal Lucas-Kanade (`cv2.calcOpticalFlowPyrLK`) point & multi-point patch tracker with forward-backward
  consistency check (`scale` and `rot` emitted ONLY when `>= 2` points are tracked, per Section 10.4 & F.6!);
- MediaPipe `FaceLandmarker` whole-shot face bounding-box & union motion-envelope tracker (for lyric avoidance);
- Blender `MovieClip` planar corner-pin importer (converting bottom-left -> top-left normalized `[TL, TR, BR, BL]`);
- Strict `track.schema.json` validator & banned-tracker guard (rejects non-commercial `CoTracker3` & InsightFace);
- Continuous float-second interpolation `sample_track(track_data, t_sec)` (never rounding to integer frames,
  smoothly fading `opacity` to `0.0` and holding position on low confidence);
- 24-frame planar corner-slip validator (`< 2.0 px` acceptance gate, Section 10.4 & 10.9).

UTF-8 no BOM, LF, Python 3.12+. Exposes `def main(argv=None) -> int:`.
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
from bisect import bisect_right
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = TOOLS_DIR.parent.parent
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

LIB312_DIR = DEFAULT_ROOT / "system" / "qc" / "lib312"
for _p in (str(TOOLS_DIR), str(LIB312_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import job_proc  # noqa: E402

# Ensure ALL temp/cache env vars (TEMP, TMP, TMPDIR, MPLCONFIGDIR, XDG_CACHE_HOME, CUDA_CACHE_PATH, HF_HOME, TORCH_HOME)
# stay on <LMV>\var\cache before importing numpy / cv2 / mediapipe
os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")

try:
    import state_db  # noqa: E402
except ImportError:
    state_db = None  # type: ignore[assignment]

import numpy as np  # noqa: E402
import cv2  # noqa: E402

cv2.setNumThreads(1)

LICENSE_TIERS: tuple[str, ...] = ("internal", "release")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_PROTECTED_ROOT_TOPDIRS: frozenset[str] = frozenset(
    {
        "system",
        *site_policy.ROOT_DIRS_LOW,
        ".planning",
        "assets",
        "archive",
        ".claude",
        ".agents",
        ".codex",
    }
)
_PROTECTED_PART_EXACT: frozenset[str] = frozenset(
    {
        *site_policy.ROOT_DIRS_LOW,
        ".planning",
    }
)
_PROTECTED_SEGMENT_SUBSTRINGS: tuple[str, ...] = (
    *site_policy.PART_SUBSTRINGS_LOW,
)

TRACK_HEADER: dict[str, str] = {
    "time": "秒，从这一镜剪辑入点算起",
    "origin": "左上角，x 向右，y 向下",
    "unit": "占画面宽高的比例",
    "rotation": "度，顺时针为正",
}
PLANE_ORDER_LABEL = "左上、右上、右下、左下"
CAMERA_SPACE_LABEL = "Blender，米，Z 朝上"

BANNED_TRACKERS: dict[str, str] = {
    "cotracker": "CoTracker3 为非商用许可 (Section 10.4 禁用)",
    "cotracker3": "CoTracker3 为非商用许可 (Section 10.4 禁用)",
    "insightface": "InsightFace 关键点模型为非商用研究许可 (Section 10.4 禁用)",
}


class TrackResult(dict):
    """Dict-compatible result whose boolean truthiness reflects `bool(self.get('ok'))`."""

    def __bool__(self) -> bool:
        return bool(self.get("ok", False))

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def _sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _assert_safe_write_path(
    target: str | os.PathLike[str],
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    is_dir: bool = False,
    context: str = "output",
) -> Path:
    """Enforce Hard Rule 19 (site-protected drives forbidden), strict `<LMV>` containment, and P-class write blocks."""
    raw_s = str(target).strip()
    if not raw_s or "\x00" in raw_s:
        raise ValueError(f"{context}: 路径不能为空")
    s_clean = raw_s[4:] if raw_s.startswith("\\\\?\\") else raw_s
    if raw_s.startswith("\\\\") and not raw_s.startswith("\\\\?\\"):
        raise ValueError(f"硬规则 19 拦截 ({context}): 禁止写入 UNC 路径 ({raw_s!r})")
    m_drv = re.match(r"^([A-Za-z]):", s_clean)
    raw_drv = (m_drv.group(1).upper() + ":") if m_drv else os.path.splitdrive(os.path.abspath(s_clean))[0].upper()
    if raw_drv in site_policy.DRIVES:
        raise ValueError(f"硬规则 19 拦截 ({context}): 严禁写入受保护盘符 {raw_drv} ({raw_s!r})")

    ws_root = DEFAULT_ROOT.resolve()
    ws_drv = ws_root.drive.upper()
    if ws_drv and raw_drv != ws_drv:
        raise ValueError(f"硬规则 19 拦截 ({context}): 仅允许写入 {ws_drv} 工作区，拒绝 {raw_drv} ({raw_s!r})")

    resolved = Path(raw_s).resolve()
    res_drv = resolved.drive.upper()
    if res_drv in site_policy.DRIVES or (ws_drv and res_drv != ws_drv):
        raise ValueError(f"硬规则 19 拦截 ({context}): 解析后落在禁止写入盘符 {res_drv} ({resolved})")

    root_res = Path(root).resolve()
    if not resolved.is_relative_to(ws_root):
        raise ValueError(f"写保护拦截 ({context}): 路径必须位于工作区 {ws_root} 内 ({resolved})")
    if not resolved.is_relative_to(root_res):
        raise ValueError(f"写保护拦截 ({context}): 路径必须位于工作区 {root_res} 内 ({resolved})")
    if resolved == ws_root or resolved == root_res or (not is_dir and resolved.parent == ws_root):
        raise ValueError(f"写保护拦截 ({context}): 严禁直接覆盖或写入工作区根目录 ({resolved})")

    rel_parts = resolved.relative_to(ws_root).parts
    top = rel_parts[0]
    if top.lower() in _PROTECTED_ROOT_TOPDIRS or site_policy.has_protected_prefix(top):
        raise ValueError(f"P 级/系统只读保护拦截 ({context}): 禁止写入受保护目录 {top!r} ({resolved})")
    parts_low = tuple(p.lower() for p in rel_parts)
    for part, part_low in zip(rel_parts, parts_low):
        if part_low in _PROTECTED_PART_EXACT or site_policy.has_protected_prefix(part):
            raise ValueError(f"P 级只读保护拦截 ({context}): 禁止写入受保护目录 {part!r} ({resolved})")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"P 级资产只读保护拦截 ({context}): 禁止写入受保护目录 {part!r} ({resolved})")
    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"P 级只读保护拦截 ({context}): 禁止写入受保护归档/音乐目录 ({resolved})")
    if "deliver" in parts_low and (is_dir or resolved.exists()):
        raise ValueError(f"交付母版保护拦截 ({context}): 禁止指向或覆盖受保护 */deliver/* 目录 ({resolved})")

    if state_db is not None and hasattr(state_db, "_assert_safe_write_dir"):
        if is_dir:
            state_db._assert_safe_write_dir(resolved, forbid_deliver_dir=True)
        else:
            state_db._assert_safe_write_dir(resolved.parent, target_file=resolved)
    return resolved


def _resolve_safe_project_dir(
    project_arg: str | os.PathLike[str],
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> Path:
    raw = str(project_arg).strip()
    if not raw or "\x00" in raw:
        raise ValueError("--project 不能为空")
    norm_raw = raw[4:] if raw.startswith("\\\\?\\") else raw
    if norm_raw[:2].upper() in site_policy.DRIVES:
        raise ValueError(f"硬规则 19 拦截: --project 禁止指向 受保护的盘 ({raw!r})")
    if any(seg == ".." for seg in re.split(r"[\\/]+", norm_raw)):
        raise ValueError(f"路径穿越拦截: --project 禁止包含 '..' ({raw!r})")
    root_res = Path(root).resolve()
    cand = Path(norm_raw)
    if cand.is_absolute():
        target = cand
    elif (root_res / cand).is_dir() or "/" in norm_raw or "\\" in norm_raw:
        target = root_res / cand
    else:
        target = root_res / "projects" / norm_raw
    return _assert_safe_write_path(target, root=root_res, is_dir=True, context="--project")


def _normalize_license_tier(license_tier: str | None) -> str:
    tier = str(license_tier or "internal").strip().lower()
    if tier not in LICENSE_TIERS:
        raise ValueError(f"无效 --license-tier={license_tier!r}（仅允许 'internal' 或 'release'）")
    return tier


def _resolve_effective_license_tier(
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> str:
    db_tier = ""
    proj_name = ""
    if project is not None and str(project).strip():
        proj_dir = _resolve_safe_project_dir(project, root=root)
        proj_name = proj_dir.name
        if state_db is not None and hasattr(state_db, "get_project_meta"):
            meta = state_db.get_project_meta(proj_dir)
            if isinstance(meta, Mapping):
                db_tier = str(meta.get("license_tier") or "").strip().lower()
    if license_tier is None:
        return db_tier if db_tier in LICENSE_TIERS else "internal"
    norm_lt = _normalize_license_tier(license_tier)
    if db_tier == "release" and norm_lt != "release":
        raise ValueError(
            f"E_LICENSE: 项目 {proj_name!r} 在 state.db 中为 release 档，严禁降级为 --license-tier {norm_lt!r} (Hard Rule 20)"
        )
    return norm_lt


def check_tracker_compliance(name: str) -> None:
    norm = re.sub(r"[\s\-_]+", "", (name or "").strip().lower())
    for banned, reason in BANNED_TRACKERS.items():
        if norm == banned or banned in norm:
            raise ValueError(f"禁用跟踪工具 {name!r}: {reason}")


def build_empty_track_doc(shot: str | None = None) -> dict[str, Any]:
    doc: dict[str, Any] = {}
    if shot:
        doc["shot"] = str(shot)
    doc.update(TRACK_HEADER)
    doc["points"] = []
    doc["planes"] = []
    doc["camera"] = {"space": CAMERA_SPACE_LABEL, "keys": []}
    return doc


def _unwrap_track_doc(track_data: Mapping[str, Any]) -> Mapping[str, Any]:
    if "track" in track_data and isinstance(track_data["track"], Mapping) and "points" not in track_data:
        return track_data["track"]
    return track_data


def validate_track_schema(track_input: Mapping[str, Any] | str | os.PathLike[str]) -> TrackResult:
    """Validate `track.json` strictly against `templates/track.schema.json` (`additionalProperties: false`)."""
    if isinstance(track_input, (str, os.PathLike)):
        p = Path(track_input)
        doc = json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else json.loads(str(track_input))
    else:
        doc = dict(track_input)

    errors: list[str] = []
    allowed_root = {"shot", "time", "origin", "unit", "rotation", "points", "planes", "camera"}
    req_root = {"time", "origin", "unit", "rotation", "points", "planes", "camera"}

    missing = sorted(req_root - set(doc.keys()))
    extra = sorted(set(doc.keys()) - allowed_root)
    if missing:
        errors.append(f"缺少顶层必填字段: {missing}")
    if extra:
        errors.append(f"存在未允许的顶层额外字段: {extra}")

    for k in ("time", "origin", "unit", "rotation"):
        if k in doc and (not isinstance(doc[k], str) or not doc[k].strip()):
            errors.append(f"顶层字段 {k} 必须为非空字符串")
    if "shot" in doc and (not isinstance(doc["shot"], str) or not doc["shot"].strip()):
        errors.append("shot 必须为非空字符串")

    pts = doc.get("points")
    if not isinstance(pts, list):
        errors.append("points 必须为数组")
    else:
        for i, pt in enumerate(pts):
            if not isinstance(pt, Mapping):
                errors.append(f"points[{i}] 必须为对象")
                continue
            if set(pt.keys()) != {"id", "keys"}:
                errors.append(f"points[{i}] 字段必须严格为 ['id', 'keys']，实际 {sorted(pt.keys())}")
            keys = pt.get("keys")
            if not isinstance(keys, list) or len(keys) < 1:
                errors.append(f"points[{i}].keys 必须为非空数组")
                continue
            for j, kf in enumerate(keys):
                if not isinstance(kf, Mapping):
                    errors.append(f"points[{i}].keys[{j}] 必须为对象")
                    continue
                extra_k = set(kf.keys()) - {"t", "x", "y", "conf", "scale", "rot"}
                miss_k = {"t", "x", "y", "conf"} - set(kf.keys())
                if miss_k or extra_k:
                    errors.append(f"points[{i}].keys[{j}] 字段非法: missing={sorted(miss_k)}, extra={sorted(extra_k)}")
                    continue
                if float(kf["t"]) < 0.0:
                    errors.append(f"points[{i}].keys[{j}].t < 0")
                if not (0.0 <= float(kf["conf"]) <= 1.0):
                    errors.append(f"points[{i}].keys[{j}].conf 超出 [0, 1]")
                if "scale" in kf and float(kf["scale"]) <= 0.0:
                    errors.append(f"points[{i}].keys[{j}].scale 必须 > 0")

    pls = doc.get("planes")
    if not isinstance(pls, list):
        errors.append("planes 必须为数组")
    else:
        for i, pl in enumerate(pls):
            if not isinstance(pl, Mapping):
                errors.append(f"planes[{i}] 必须为对象")
                continue
            if set(pl.keys()) != {"id", "order", "keys"}:
                errors.append(f"planes[{i}] 字段必须严格为 ['id', 'order', 'keys']，实际 {sorted(pl.keys())}")
            keys = pl.get("keys")
            if not isinstance(keys, list) or len(keys) < 1:
                errors.append(f"planes[{i}].keys 必须为非空数组")
                continue
            for j, kf in enumerate(keys):
                if not isinstance(kf, Mapping) or set(kf.keys()) != {"t", "xy", "conf"}:
                    errors.append(f"planes[{i}].keys[{j}] 字段必须严格为 ['t', 'xy', 'conf']")
                    continue
                xy = kf["xy"]
                if (
                    not isinstance(xy, list)
                    or len(xy) != 4
                    or any(not isinstance(c, list) or len(c) != 2 for c in xy)
                ):
                    errors.append(f"planes[{i}].keys[{j}].xy 必须为 4x2 角点数组")
                if not (0.0 <= float(kf["conf"]) <= 1.0):
                    errors.append(f"planes[{i}].keys[{j}].conf 超出 [0, 1]")

    cam = doc.get("camera")
    if cam is not None:
        if not isinstance(cam, Mapping):
            errors.append("camera 必须为对象或 null")
        else:
            extra_c = set(cam.keys()) - {"space", "solve_error_px", "keys"}
            miss_c = {"space", "keys"} - set(cam.keys())
            if miss_c or extra_c:
                errors.append(f"camera 字段非法: missing={sorted(miss_c)}, extra={sorted(extra_c)}")

    return TrackResult(ok=len(errors) == 0, errors=errors)


# ---------------------------------------------------------------------------
# 1. Frame Loader & Pyramidal Lucas-Kanade Point Tracker (Section 10.4)
# ---------------------------------------------------------------------------

def _imread_unicode(path: Path) -> np.ndarray:
    buf = np.fromfile(str(path), dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"无法读取图像: {path}")
    return bgr


def _load_bgr_sequence(video_or_frames: str | os.PathLike[str] | Sequence[np.ndarray]) -> list[np.ndarray]:
    if not isinstance(video_or_frames, (str, os.PathLike)):
        frames = [np.asarray(f, dtype=np.uint8) for f in video_or_frames]
        if not frames:
            raise ValueError("输入帧序列为空")
        return frames

    p = Path(video_or_frames).resolve()
    if p.is_dir():
        imgs = sorted(f for f in p.iterdir() if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"))
        if not imgs:
            raise ValueError(f"目录中无图像帧: {p}")
        return [_imread_unicode(f) for f in imgs]
    if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
        return [_imread_unicode(p)]

    cap = cv2.VideoCapture(str(p), cv2.CAP_FFMPEG)
    out: list[np.ndarray] = []
    try:
        while True:
            ok, bgr = cap.read()
            if not ok or bgr is None:
                break
            out.append(bgr)
    finally:
        cap.release()
    if not out:
        raise ValueError(f"未能解码视频帧: {p}")
    return out


def _similarity_2d_scale_rot_deg(ref_pts_px: np.ndarray, cur_pts_px: np.ndarray) -> tuple[float, float]:
    """Compute 2D similarity `scale > 0` and clockwise-positive `rot` (deg) for `>= 2` points."""
    u = ref_pts_px.astype(np.float64) - ref_pts_px.mean(axis=0, keepdims=True)
    v = cur_pts_px.astype(np.float64) - cur_pts_px.mean(axis=0, keepdims=True)
    denom = float(np.sum(u * u))
    if denom <= 1e-8:
        return 1.0, 0.0
    h_mat = u.T @ v
    u_svd, s_vals, vt_svd = np.linalg.svd(h_mat)
    r_mat = vt_svd.T @ u_svd.T
    if np.linalg.det(r_mat) < 0:
        vt_svd[-1, :] *= -1.0
        s_vals[-1] *= -1.0
        r_mat = vt_svd.T @ u_svd.T
    scale = max(1e-4, float(np.sum(s_vals) / denom))
    # Top-left origin (x right, y down): clockwise rotation by +theta maps (1,0)->(cos,+sin), so R[1,0] = +sin(theta)
    rot_deg = math.degrees(math.atan2(float(r_mat[1, 0]), float(r_mat[0, 0])))
    return scale, rot_deg


def track_points_pyr_lk(
    video_or_frames: str | os.PathLike[str] | Sequence[np.ndarray],
    init_points: Sequence[Sequence[float]],
    *,
    point_id: str = "point_1",
    fps: float = 24.0,
    normalized_input: bool | None = None,
    fb_thresh_px: float = 1.5,
    win_size: tuple[int, int] = (21, 21),
    max_level: int = 3,
) -> dict[str, Any]:
    """Track 1 or `>= 2` points via pyramidal Lucas-Kanade with forward-backward consistency check.

    CRITICAL (Section 10.4 & Appendix F.6):
    - `len(init_points) == 1`: outputs `{t, x, y, conf}` ONLY (NO `scale` or `rot`!).
    - `len(init_points) >= 2`: outputs `{t, x, y, conf, scale, rot}`!
    """
    frames = _load_bgr_sequence(video_or_frames)
    if not init_points:
        raise ValueError("init_points 不能为空")
    h, w = frames[0].shape[:2]
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f for f in frames]

    pts_arr = np.asarray(init_points, dtype=np.float32).reshape(-1, 2)
    n_pts = int(len(pts_arr))
    is_norm = (
        bool(normalized_input)
        if normalized_input is not None
        else bool(np.all(pts_arr >= 0.0) and np.all(pts_arr <= 1.0))
    )
    if is_norm:
        pts_px = np.column_stack([pts_arr[:, 0] * float(w), pts_arr[:, 1] * float(h)]).astype(np.float32)
    else:
        pts_px = pts_arr.copy()

    ref_pts_px = pts_px.copy()
    cur_pts = pts_px.reshape(-1, 1, 2)
    alive = np.ones((n_pts,), dtype=bool)
    confs = np.ones((n_pts,), dtype=np.float32)
    last_scale = 1.0
    last_rot = 0.0

    lk_params = dict(
        winSize=tuple(int(v) for v in win_size),
        maxLevel=int(max_level),
        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01),
    )

    keys: list[dict[str, Any]] = []

    for f_idx in range(len(grays)):
        if f_idx > 0:
            if np.any(alive):
                p1, st_fwd, _ = cv2.calcOpticalFlowPyrLK(grays[f_idx - 1], grays[f_idx], cur_pts, None, **lk_params)
                p0_back, st_bwd, _ = cv2.calcOpticalFlowPyrLK(grays[f_idx], grays[f_idx - 1], p1, None, **lk_params)
                fb_dist = np.linalg.norm(cur_pts[:, 0, :] - p0_back[:, 0, :], axis=-1)

                for k in range(n_pts):
                    if not alive[k]:
                        confs[k] = 0.0
                        continue
                    ok_step = (
                        st_fwd is not None
                        and st_bwd is not None
                        and int(st_fwd[k, 0]) == 1
                        and int(st_bwd[k, 0]) == 1
                    )
                    nx, ny = float(p1[k, 0, 0]), float(p1[k, 0, 1])
                    in_bounds = (0.0 <= nx < float(w)) and (0.0 <= ny < float(h))
                    if not ok_step or not in_bounds or float(fb_dist[k]) > 4.0 * fb_thresh_px:
                        alive[k] = False
                        confs[k] = 0.0
                    else:
                        cur_pts[k, 0, 0] = nx
                        cur_pts[k, 0, 1] = ny
                        confs[k] = float(np.clip(math.exp(-float(fb_dist[k]) / max(1e-4, fb_thresh_px)), 0.0, 1.0))
            else:
                confs[:] = 0.0

        active_idx = np.flatnonzero(alive)
        if active_idx.size > 0:
            weights = np.maximum(confs[active_idx], 1e-4)
            cx = float(np.average(cur_pts[active_idx, 0, 0], weights=weights))
            cy = float(np.average(cur_pts[active_idx, 0, 1], weights=weights))
            agg_conf = float(np.mean(confs))
        else:
            cx = float(np.mean(cur_pts[:, 0, 0]))
            cy = float(np.mean(cur_pts[:, 0, 1]))
            agg_conf = 0.0

        entry: dict[str, Any] = {
            "t": round(f_idx / float(fps), 6),
            "x": round(cx / float(w), 6),
            "y": round(cy / float(h), 6),
            "conf": round(float(np.clip(agg_conf, 0.0, 1.0)), 4),
        }

        if n_pts >= 2:
            if active_idx.size >= 2:
                sc, rt = _similarity_2d_scale_rot_deg(ref_pts_px[active_idx], cur_pts[active_idx, 0, :])
                last_scale, last_rot = sc, rt
            entry["scale"] = round(max(1e-4, last_scale), 6)
            entry["rot"] = round(last_rot, 4)

        keys.append(entry)

    return {"id": str(point_id), "keys": keys}


# ---------------------------------------------------------------------------
# 2. MediaPipe Whole-Shot Face-BBox Envelope Tracker (Section 8.5 #5 & 10.4)
# ---------------------------------------------------------------------------

def _load_registry_assets(root: Path = DEFAULT_ROOT) -> dict[str, Any]:
    reg_path = root / "system" / "config" / "registry.json"
    if not reg_path.is_file():
        return {}
    try:
        reg = json.loads(reg_path.read_text(encoding="utf-8-sig"))
        assets = reg.get("assets")
        return dict(assets) if isinstance(assets, Mapping) else {}
    except (OSError, ValueError):
        return {}


def _resolve_and_verify_face_model(
    model_path: str | os.PathLike[str] | None,
    *,
    license_tier: str,
    root: Path = DEFAULT_ROOT,
) -> Path:
    """Resolve face tracker model and enforce `release`-tier registry + SHA-256 + `release_ok=='可'` + `role=='production'`."""
    reg_assets = _load_registry_assets(root)

    if model_path is None:
        mp_row = reg_assets.get("mp")
        if license_tier == "release":
            if not isinstance(mp_row, Mapping) or not mp_row.get("path"):
                raise ValueError(
                    "E_LICENSE: release 档拒绝加载未在 registry.json 登记的 MediaPipe 模型 'mp' (Hard Rule 20)"
                )
            rel_ok = str(mp_row.get("release_ok") or "").strip()
            role = str(mp_row.get("role") or "").strip()
            if rel_ok != "可":
                raise ValueError(
                    f"E_LICENSE: release 公开项目门禁拦截：MediaPipe 模型 'mp' 的 release_ok={rel_ok!r} (!= '可')，禁止在 release 档加载 (Hard Rule 20)"
                )
            if role != "production":
                raise ValueError(
                    f"E_LICENSE: release 公开项目门禁拦截：MediaPipe 模型 'mp' 的 role={role!r} (!= 'production')，禁止在 release 档加载 (Hard Rule 20)"
                )
            raw_rel = Path(str(mp_row["path"]))
            p = (raw_rel if raw_rel.is_absolute() else (root / raw_rel)).resolve()
            if not p.is_file():
                raise FileNotFoundError(f"未找到已登记的 MediaPipe 模型文件: {p}")
            reg_sha = str(mp_row.get("sha256") or "").strip().lower()
            actual_sha = _sha256_file(p).lower()
            if not _HEX64_RE.match(reg_sha) or reg_sha == "0" * 64 or actual_sha != reg_sha:
                raise ValueError(
                    f"E_LICENSE: MediaPipe 模型 'mp' 实际 SHA-256 ({actual_sha}) 与 registry.json ({reg_sha!r}) 不一致 ({p})"
                )
            return p

        # internal tier
        if isinstance(mp_row, Mapping) and mp_row.get("path"):
            raw_rel = Path(str(mp_row["path"]))
            p = (raw_rel if raw_rel.is_absolute() else (root / raw_rel)).resolve()
            if p.is_file():
                reg_sha = str(mp_row.get("sha256") or "").strip().lower()
                if _HEX64_RE.match(reg_sha) and reg_sha != "0" * 64:
                    actual_sha = _sha256_file(p).lower()
                    if actual_sha != reg_sha:
                        raise ValueError(
                            f"MediaPipe 模型 'mp' 实际 SHA-256 ({actual_sha}) 与 registry.json ({reg_sha}) 不一致 ({p})"
                        )
                return p
        fallback = root / "system" / "qc" / "mediapipe" / "face_landmarker.task"
        if fallback.is_file():
            return fallback.resolve()
        raise FileNotFoundError(f"未找到已登记的 MediaPipe 人脸网格模型: {fallback}")

    # Explicit `model_path` supplied
    raw_m = str(model_path).strip()
    m_clean = raw_m[4:] if raw_m.startswith("\\\\?\\") else raw_m
    if re.match(r"^[eEfF]:", m_clean):
        raise ValueError(f"硬规则 19 拦截: 禁止从受保护盘符读取模型 ({raw_m!r})")
    cand_p = Path(raw_m).resolve()

    matched_key: str | None = None
    matched_row: Mapping[str, Any] | None = None
    for rk, row in reg_assets.items():
        if not isinstance(row, Mapping) or not row.get("path"):
            continue
        rp = Path(str(row["path"]))
        reg_p = (rp if rp.is_absolute() else (root / rp)).resolve()
        if reg_p == cand_p:
            matched_key = str(rk)
            matched_row = row
            break

    if license_tier == "release":
        if matched_row is None:
            raise ValueError(
                f"E_LICENSE: release 档拒绝加载未在 registry.json 登记的任意模型路径: {cand_p} (Hard Rule 20)"
            )
        if not cand_p.is_file():
            raise FileNotFoundError(f"已登记的人脸模型文件不存在: {cand_p}")
        reg_sha = str(matched_row.get("sha256") or "").strip().lower()
        actual_sha = _sha256_file(cand_p).lower()
        if not _HEX64_RE.match(reg_sha) or reg_sha == "0" * 64 or actual_sha != reg_sha:
            raise ValueError(
                f"E_LICENSE: 模型 {matched_key!r} 实际 SHA-256 ({actual_sha}) 与 registry.json ({reg_sha!r}) 不一致 ({cand_p})"
            )
        rel_ok = str(matched_row.get("release_ok") or "").strip()
        role = str(matched_row.get("role") or "").strip()
        if rel_ok != "可":
            raise ValueError(
                f"E_LICENSE: release 档拒绝加载模型 {matched_key!r} (release_ok={rel_ok!r} != '可') (Hard Rule 20)"
            )
        if role != "production":
            raise ValueError(
                f"E_LICENSE: release 档拒绝加载非生产级模型 {matched_key!r} (role={role!r} != 'production') (Hard Rule 20)"
            )
        return cand_p

    if not cand_p.is_file():
        raise FileNotFoundError(f"指定的人脸网格模型不存在: {cand_p}")
    if matched_row is not None:
        reg_sha = str(matched_row.get("sha256") or "").strip().lower()
        if _HEX64_RE.match(reg_sha) and reg_sha != "0" * 64:
            actual_sha = _sha256_file(cand_p).lower()
            if actual_sha != reg_sha:
                raise ValueError(
                    f"模型 {matched_key!r} 实际 SHA-256 ({actual_sha}) 与 registry.json ({reg_sha}) 不一致 ({cand_p})"
                )
    return cand_p


def _box_to_corners(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    """Return 4 corners in Appendix F.6 order: 左上、右上、右下、左下 (`[TL, TR, BR, BL]`)."""
    rx0, ry0, rx1, ry1 = round(x0, 6), round(y0, 6), round(x1, 6), round(y1, 6)
    return [[rx0, ry0], [rx1, ry0], [rx1, ry1], [rx0, ry1]]


def track_face_envelope(
    video_or_frames: str | os.PathLike[str] | Sequence[np.ndarray],
    *,
    fps: float = 24.0,
    pad_ratio: float = 0.08,
    model_path: str | os.PathLike[str] | None = None,
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> dict[str, Any]:
    """Track face bbox across whole shot via MediaPipe `FaceLandmarker` for lyric avoidance."""
    root_path = Path(root).resolve()
    tier = _resolve_effective_license_tier(license_tier, project, root=root_path)
    task_file = _resolve_and_verify_face_model(model_path, license_tier=tier, root=root_path)

    import mediapipe as mp  # noqa: E402

    frames = _load_bgr_sequence(video_or_frames)

    opts = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=Path(task_file).read_bytes()),
        num_faces=1,
        running_mode=mp.tasks.vision.RunningMode.IMAGE,
    )

    bbox_keys: list[dict[str, Any]] = []
    center_keys: list[dict[str, Any]] = []
    union_x0, union_y0, union_x1, union_y1 = 1.0, 1.0, 0.0, 0.0
    detected_count = 0
    last_box = (0.40, 0.25, 0.60, 0.55)

    with mp.tasks.vision.FaceLandmarker.create_from_options(opts) as landmarker:
        for f_idx, bgr in enumerate(frames):
            rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            res = landmarker.detect(mp_img)
            t_sec = round(f_idx / float(fps), 6)

            if res.face_landmarks:
                lms = res.face_landmarks[0]
                xs = [float(p.x) for p in lms]
                ys = [float(p.y) for p in lms]
                raw_w = max(1e-4, max(xs) - min(xs))
                raw_h = max(1e-4, max(ys) - min(ys))
                x0 = max(0.0, min(xs) - pad_ratio * raw_w)
                y0 = max(0.0, min(ys) - pad_ratio * raw_h)
                x1 = min(1.0, max(xs) + pad_ratio * raw_w)
                y1 = min(1.0, max(ys) + pad_ratio * raw_h)

                last_box = (x0, y0, x1, y1)
                union_x0 = min(union_x0, x0)
                union_y0 = min(union_y0, y0)
                union_x1 = max(union_x1, x1)
                union_y1 = max(union_y1, y1)
                detected_count += 1

                bbox_keys.append({"t": t_sec, "xy": _box_to_corners(x0, y0, x1, y1), "conf": 0.98})
                center_keys.append(
                    {
                        "t": t_sec,
                        "x": round(0.5 * (x0 + x1), 6),
                        "y": round(0.5 * (y0 + y1), 6),
                        "conf": 0.98,
                    }
                )
            else:
                x0, y0, x1, y1 = last_box
                bbox_keys.append({"t": t_sec, "xy": _box_to_corners(x0, y0, x1, y1), "conf": 0.0})
                center_keys.append(
                    {
                        "t": t_sec,
                        "x": round(0.5 * (x0 + x1), 6),
                        "y": round(0.5 * (y0 + y1), 6),
                        "conf": 0.0,
                    }
                )

    if detected_count == 0:
        env_box = (0.0, 0.0, 0.0, 0.0)
        env_conf = 0.0
    else:
        env_box = (union_x0, union_y0, union_x1, union_y1)
        env_conf = round(detected_count / float(len(frames)), 4)

    envelope_plane = {
        "id": "face_envelope",
        "order": PLANE_ORDER_LABEL,
        "keys": [{"t": 0.0, "xy": _box_to_corners(*env_box), "conf": env_conf}],
    }
    bbox_plane = {
        "id": "face_bbox",
        "order": PLANE_ORDER_LABEL,
        "keys": bbox_keys,
    }
    center_point = {
        "id": "face_center",
        "keys": center_keys,
    }
    return {
        "detected_frames": detected_count,
        "total_frames": len(frames),
        "envelope_bbox": [round(v, 6) for v in env_box],
        "point": center_point,
        "planes": [bbox_plane, envelope_plane],
    }


# ---------------------------------------------------------------------------
# 3. Blender Planar Corner-Pin Importer (Section 10.4 & Appendix F.6)
# ---------------------------------------------------------------------------

def _order_quad_tl_tr_br_bl(corners_4x2: Sequence[Sequence[float]], declared_order: str) -> list[list[float]]:
    pts = [[float(c[0]), float(c[1])] for c in corners_4x2]
    if len(pts) != 4:
        raise ValueError(f"平面跟踪角点必须为 4 个，收到 {len(pts)}")
    ord_norm = (declared_order or "").strip().upper()
    if ord_norm in ("TL_TR_BR_BL", "左上、右上、右下、左下"):
        return [[round(p[0], 6), round(p[1], 6)] for p in pts]
    if ord_norm == "BL_BR_TR_TL":
        # Blender MovieClip PlaneTrackMarker.corners standard order: [bottom-left, bottom-right, top-right, top-left]
        reordered = [pts[3], pts[2], pts[1], pts[0]]
        return [[round(p[0], 6), round(p[1], 6)] for p in reordered]

    # Geometric sort in top-left (x right, y down) space: top two have smaller y, bottom two have larger y
    by_y = sorted(pts, key=lambda p: (p[1], p[0]))
    top2 = sorted(by_y[:2], key=lambda p: p[0])
    bot2 = sorted(by_y[2:], key=lambda p: p[0])
    tl, tr = top2[0], top2[1]
    bl, br = bot2[0], bot2[1]
    return [[round(p[0], 6), round(p[1], 6)] for p in (tl, tr, br, bl)]


def import_blender_planar(
    source_input: str | os.PathLike[str] | Mapping[str, Any] | Sequence[Any],
    *,
    plane_id: str = "screen_1",
    width: int = 1920,
    height: int = 1080,
    fps: float = 24.0,
    start_frame: int = 0,
    origin: str | None = None,
    corner_order: str | None = None,
) -> list[dict[str, Any]]:
    """Convert Blender `MovieClip` planar corner-pin export into Appendix F.6 `planes` entries."""
    if isinstance(source_input, (str, os.PathLike)):
        p = Path(source_input)
        raw = json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else json.loads(str(source_input))
    else:
        raw = source_input

    if isinstance(raw, Mapping):
        src_origin = str(origin or raw.get("origin") or "bottom_left").lower()
        src_order = str(corner_order or raw.get("corner_order") or raw.get("order") or "BL_BR_TR_TL")
        src_fps = float(raw.get("fps", fps))
        src_start = int(raw.get("start_frame", start_frame))
        src_w = float(raw.get("width", width))
        src_h = float(raw.get("height", height))
        tracks_raw = raw.get("plane_tracks") or raw.get("planes") or [raw]
    else:
        src_origin = str(origin or "bottom_left").lower()
        src_order = str(corner_order or "BL_BR_TR_TL")
        src_fps = float(fps)
        src_start = int(start_frame)
        src_w, src_h = float(width), float(height)
        tracks_raw = [{"id": plane_id, "markers": list(raw)}]

    is_bottom_left = "bottom" in src_origin or "左下" in src_origin
    planes_out: list[dict[str, Any]] = []

    for idx, tr in enumerate(tracks_raw):
        if not isinstance(tr, Mapping):
            continue
        pid = str(tr.get("id") or tr.get("name") or (plane_id if idx == 0 else f"{plane_id}_{idx + 1}"))
        tr_order = str(corner_order or tr.get("corner_order") or tr.get("order") or src_order)
        markers = tr.get("markers") or tr.get("keys") or tr.get("frames") or []
        keys_out: list[dict[str, Any]] = []

        for m in markers:
            if not isinstance(m, Mapping):
                continue
            if "t" in m:
                t_sec = max(0.0, float(m["t"]))
            else:
                fr = float(m.get("frame", 0))
                t_sec = max(0.0, (fr - float(src_start)) / src_fps)

            corners = m.get("corners") if "corners" in m else m.get("xy")
            if not isinstance(corners, Sequence) or len(corners) != 4:
                continue

            pts = [[float(c[0]), float(c[1])] for c in corners]
            is_px = any(abs(c[0]) > 2.0 or abs(c[1]) > 2.0 for c in pts)
            norm_pts: list[list[float]] = []
            for cx, cy in pts:
                u = cx / src_w if is_px else cx
                v = cy / src_h if is_px else cy
                if is_bottom_left:
                    v = 1.0 - v
                norm_pts.append([u, v])

            ordered_xy = _order_quad_tl_tr_br_bl(norm_pts, tr_order)
            muted = bool(m.get("mute", False))
            conf = 0.0 if muted else float(np.clip(float(m.get("conf", 0.98)), 0.0, 1.0))
            keys_out.append({"t": round(t_sec, 6), "xy": ordered_xy, "conf": round(conf, 4)})

        keys_out.sort(key=lambda item: item["t"])
        if keys_out:
            planes_out.append({"id": pid, "order": PLANE_ORDER_LABEL, "keys": keys_out})

    if not planes_out:
        raise ValueError("未能从 Blender 平面跟踪数据中解析出有效角点轨迹")
    return planes_out


# ---------------------------------------------------------------------------
# 4. Continuous Float-Second Interpolation `sample_track` (Section 10.4)
# ---------------------------------------------------------------------------

def _conf_to_opacity(conf: float, low_conf_threshold: float = 0.5, fade_floor: float = 0.2) -> float:
    if conf >= low_conf_threshold:
        return 1.0
    if conf <= fade_floor:
        return 0.0
    span = max(1e-6, low_conf_threshold - fade_floor)
    u = (conf - fade_floor) / span
    return float(u * u * (3.0 - 2.0 * u))


def _lerp_angle_deg(a0: float, a1: float, u: float) -> float:
    diff = ((a1 - a0 + 180.0) % 360.0) - 180.0
    return a0 + diff * u


def _interp_key_pair(keys: Sequence[Mapping[str, Any]], t_sec: float) -> tuple[Mapping[str, Any], Mapping[str, Any], float, bool]:
    ts = [float(k["t"]) for k in keys]
    if t_sec <= ts[0]:
        in_range = t_sec >= ts[0] - 1e-6
        return keys[0], keys[0], 0.0, in_range
    if t_sec >= ts[-1]:
        in_range = t_sec <= ts[-1] + 1e-6
        return keys[-1], keys[-1], 0.0, in_range
    hi = bisect_right(ts, t_sec)
    lo = max(0, hi - 1)
    k0, k1 = keys[lo], keys[hi]
    dt = float(k1["t"]) - float(k0["t"])
    u = (t_sec - float(k0["t"])) / dt if dt > 1e-9 else 0.0
    return k0, k1, float(np.clip(u, 0.0, 1.0)), True


def _sample_point_track(
    pt_track: Mapping[str, Any],
    t_sec: float,
    *,
    low_conf_threshold: float,
    fade_floor: float,
) -> dict[str, Any]:
    keys = pt_track.get("keys") or []
    if not keys:
        return {"id": pt_track.get("id"), "kind": "point", "t": float(t_sec), "conf": 0.0, "opacity": 0.0, "visible": False}

    k0, k1, u, in_range = _interp_key_pair(keys, t_sec)
    c0, c1 = float(k0.get("conf", 1.0)), float(k1.get("conf", 1.0))
    conf = ((1.0 - u) * c0 + u * c1) if in_range else 0.0
    opacity = _conf_to_opacity(conf, low_conf_threshold=low_conf_threshold, fade_floor=fade_floor)

    # Anti-jump position hold when entering/leaving lost tracking (conf <= fade_floor)
    pos_u = u
    if c1 <= fade_floor < c0:
        pos_u = 0.0
    elif c0 <= fade_floor < c1:
        pos_u = 1.0

    x = (1.0 - pos_u) * float(k0["x"]) + pos_u * float(k1["x"])
    y = (1.0 - pos_u) * float(k0["y"]) + pos_u * float(k1["y"])

    out: dict[str, Any] = {
        "id": pt_track.get("id"),
        "kind": "point",
        "t": float(t_sec),
        "x": float(x),
        "y": float(y),
        "conf": float(conf),
        "opacity": round(opacity, 6),
        "visible": opacity > 0.0,
    }
    if "scale" in k0 and "scale" in k1:
        out["scale"] = float((1.0 - pos_u) * float(k0["scale"]) + pos_u * float(k1["scale"]))
    if "rot" in k0 and "rot" in k1:
        out["rot"] = float(_lerp_angle_deg(float(k0["rot"]), float(k1["rot"]), pos_u))
    return out


def _sample_plane_track(
    pl_track: Mapping[str, Any],
    t_sec: float,
    *,
    low_conf_threshold: float,
    fade_floor: float,
) -> dict[str, Any]:
    keys = pl_track.get("keys") or []
    if not keys:
        return {"id": pl_track.get("id"), "kind": "plane", "t": float(t_sec), "conf": 0.0, "opacity": 0.0, "visible": False}

    k0, k1, u, in_range = _interp_key_pair(keys, t_sec)
    c0, c1 = float(k0.get("conf", 1.0)), float(k1.get("conf", 1.0))
    conf = ((1.0 - u) * c0 + u * c1) if in_range else 0.0
    opacity = _conf_to_opacity(conf, low_conf_threshold=low_conf_threshold, fade_floor=fade_floor)

    pos_u = 0.0 if (c1 <= fade_floor < c0) else (1.0 if (c0 <= fade_floor < c1) else u)
    xy0 = np.asarray(k0["xy"], dtype=np.float64)
    xy1 = np.asarray(k1["xy"], dtype=np.float64)
    xy = ((1.0 - pos_u) * xy0 + pos_u * xy1).tolist()

    return {
        "id": pl_track.get("id"),
        "kind": "plane",
        "order": pl_track.get("order", PLANE_ORDER_LABEL),
        "t": float(t_sec),
        "xy": xy,
        "conf": float(conf),
        "opacity": round(opacity, 6),
        "visible": opacity > 0.0,
    }


def _sample_camera_track(cam_track: Mapping[str, Any] | None, t_sec: float) -> dict[str, Any] | None:
    if not isinstance(cam_track, Mapping) or not cam_track.get("keys"):
        return None
    k0, k1, u, _ = _interp_key_pair(cam_track["keys"], t_sec)
    p0, p1 = np.asarray(k0["pos"], dtype=np.float64), np.asarray(k1["pos"], dtype=np.float64)
    e0, e1 = [float(v) for v in k0["euler_deg"]], [float(v) for v in k1["euler_deg"]]
    return {
        "kind": "camera",
        "space": cam_track.get("space", CAMERA_SPACE_LABEL),
        "t": float(t_sec),
        "pos": ((1.0 - u) * p0 + u * p1).tolist(),
        "euler_deg": [_lerp_angle_deg(a, b, u) for a, b in zip(e0, e1)],
        "lens_mm": float((1.0 - u) * float(k0["lens_mm"]) + u * float(k1["lens_mm"])),
    }


def sample_track(
    track_data: Mapping[str, Any],
    t_sec: float,
    *,
    target_id: str | None = None,
    low_conf_threshold: float = 0.5,
    fade_floor: float = 0.2,
) -> dict[str, Any]:
    """Sample `track.json` at continuous float seconds `t_sec` (NEVER rounding to integer frames!)."""
    t = float(t_sec)
    doc = _unwrap_track_doc(track_data)

    # Support passing an individual point/plane dict directly (`{"id": "...", "keys": [...]}`)
    if "keys" in doc and "points" not in doc and "planes" not in doc:
        first_k = (doc.get("keys") or [{}])[0]
        if "xy" in first_k:
            return _sample_plane_track(doc, t, low_conf_threshold=low_conf_threshold, fade_floor=fade_floor)
        return _sample_point_track(doc, t, low_conf_threshold=low_conf_threshold, fade_floor=fade_floor)

    points_out: dict[str, dict[str, Any]] = {}
    for pt in doc.get("points") or []:
        sampled = _sample_point_track(pt, t, low_conf_threshold=low_conf_threshold, fade_floor=fade_floor)
        points_out[str(pt["id"])] = sampled
        if target_id is not None and str(pt["id"]) == target_id:
            return sampled

    planes_out: dict[str, dict[str, Any]] = {}
    for pl in doc.get("planes") or []:
        sampled = _sample_plane_track(pl, t, low_conf_threshold=low_conf_threshold, fade_floor=fade_floor)
        planes_out[str(pl["id"])] = sampled
        if target_id is not None and str(pl["id"]) == target_id:
            return sampled

    if target_id is not None:
        raise KeyError(f"track.json 中不存在目标轨迹 id={target_id!r}")

    return {
        "t": t,
        "points": points_out,
        "planes": planes_out,
        "camera": _sample_camera_track(doc.get("camera"), t),
    }


# ---------------------------------------------------------------------------
# 5. 24-Frame Planar Corner-Slip Validator (`< 2.0 px`, Section 10.4 & 10.9)
# ---------------------------------------------------------------------------

def validate_planar_stability(
    track_input: Mapping[str, Any] | str | os.PathLike[str],
    *,
    plane_id: str | None = None,
    width: int = 1920,
    height: int = 1080,
    window_frames: int = 24,
    max_slip_px: float = 2.0,
    reference_corners_px: np.ndarray | Sequence[Any] | None = None,
) -> TrackResult:
    """Verify planar track has `>= 24` consecutive frames with corner slip `< 2.0 px`."""
    if isinstance(track_input, (str, os.PathLike)):
        p = Path(track_input)
        raw = json.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else json.loads(str(track_input))
    else:
        raw = track_input

    doc = _unwrap_track_doc(raw)
    planes = list(doc.get("planes") or [])
    if plane_id is not None:
        planes = [pl for pl in planes if str(pl.get("id")) == plane_id]
    else:
        # Exclude face_envelope / face_bbox by default when screen planes exist
        non_face = [pl for pl in planes if not str(pl.get("id", "")).startswith("face_")]
        if non_face:
            planes = non_face

    if not planes:
        return TrackResult(ok=False, errors=["未找到待核验的平面跟踪轨迹 (planes)"])

    errors: list[str] = []
    plane_reports: list[dict[str, Any]] = []
    ref_arr = np.asarray(reference_corners_px, dtype=np.float64) if reference_corners_px is not None else None

    for pl in planes:
        pid = str(pl.get("id", "plane"))
        keys = pl.get("keys") or []
        n = len(keys)
        if n < window_frames:
            errors.append(f"平面 {pid}: 帧数不足 {window_frames} 帧 (实测 {n} 帧)")
            plane_reports.append({"id": pid, "frames": n, "ok": False, "max_slip_px": None})
            continue

        ts = np.array([float(k["t"]) for k in keys], dtype=np.float64)
        confs = np.array([float(k.get("conf", 1.0)) for k in keys], dtype=np.float64)
        xy_norm = np.array([k["xy"] for k in keys], dtype=np.float64)  # (N, 4, 2)
        xy_px = np.empty_like(xy_norm)
        xy_px[..., 0] = xy_norm[..., 0] * float(width)
        xy_px[..., 1] = xy_norm[..., 1] * float(height)

        if ref_arr is not None and ref_arr.shape == xy_px.shape:
            slips = np.linalg.norm(xy_px - ref_arr, axis=-1)  # (N, 4)
            worst_window_slip = 0.0
            best_clean_run = 0
            cur_run = 0
            for i in range(n):
                frame_slip = float(slips[i].max())
                worst_window_slip = max(worst_window_slip, frame_slip)
                if confs[i] >= 0.5 and frame_slip < max_slip_px:
                    cur_run += 1
                    best_clean_run = max(best_clean_run, cur_run)
                else:
                    cur_run = 0
        else:
            # Sliding 24-frame smooth camera-motion trajectory fit (covers locked camera + slow push/pull per 10.4)
            worst_window_slip = 0.0
            clean_windows = 0
            for s in range(0, n - window_frames + 1):
                e = s + window_frames
                t_win = ts[s:e] - ts[s]
                c_win = confs[s:e]
                pts_win = xy_px[s:e]  # (W, 4, 2)
                if float(c_win.min()) < 0.5:
                    worst_window_slip = max(worst_window_slip, 999.0)
                    continue
                basis = np.column_stack([np.ones_like(t_win), t_win, t_win * t_win])  # quadratic slow push/pull
                win_max = 0.0
                for corner_idx in range(4):
                    coef_x, *_ = np.linalg.lstsq(basis, pts_win[:, corner_idx, 0], rcond=None)
                    coef_y, *_ = np.linalg.lstsq(basis, pts_win[:, corner_idx, 1], rcond=None)
                    res_x = pts_win[:, corner_idx, 0] - basis @ coef_x
                    res_y = pts_win[:, corner_idx, 1] - basis @ coef_y
                    err_px = np.hypot(res_x, res_y)
                    win_max = max(win_max, float(err_px.max()))
                worst_window_slip = max(worst_window_slip, win_max)
                if win_max < max_slip_px:
                    clean_windows += 1
            best_clean_run = (window_frames + clean_windows - 1) if clean_windows > 0 else 0

        pl_ok = (worst_window_slip < max_slip_px) and (best_clean_run >= window_frames)
        if not pl_ok:
            errors.append(
                f"平面 {pid} 边角滑动超标: max_slip={worst_window_slip:.3f} px >= {max_slip_px:.1f} px "
                f"(连续稳定帧={best_clean_run}, 要求 >= {window_frames})"
            )
        plane_reports.append(
            {
                "id": pid,
                "frames": n,
                "ok": pl_ok,
                "max_slip_px": round(worst_window_slip, 4),
                "threshold_px": max_slip_px,
                "max_consecutive_stable_frames": best_clean_run,
            }
        )

    return TrackResult(ok=len(errors) == 0, planes=plane_reports, errors=errors)


# ---------------------------------------------------------------------------
# 6. CLI Entry Point
# ---------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
    os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")
    ap = argparse.ArgumentParser(description="LMV 点/人脸包络/Blender 平面跟踪器与 track.json 验收")
    ap.add_argument("--input", type=Path, help="输入视频或帧目录")
    ap.add_argument("--out", type=Path, help="输出 Appendix F.6 track.json 路径")
    ap.add_argument("--project", type=str, default=None, help="可选项目名或目录（自动从项目 state.db 推断 license_tier）")
    ap.add_argument(
        "--license-tier",
        choices=["internal", "release"],
        default=None,
        help="许可档位: internal | release（release 档严禁加载非商用/待核 MediaPipe mp 或未登记模型）",
    )
    ap.add_argument("--shot", type=str, help="可选镜头编号 (如 S03)")
    ap.add_argument("--fps", type=float, default=24.0, help="帧率 (默认 24.0)")
    ap.add_argument("--tracker", default="pyrlk", help="跟踪模式: pyrlk | face | planar")
    ap.add_argument("--id", default="track_1", help="轨迹 ID (如 earring / screen_1)")
    ap.add_argument(
        "--points",
        type=str,
        help="初始点坐标 JSON 或分号列表，如 '0.5,0.3' (单点，不输出 scale/rot) 或 '0.4,0.3;0.6,0.3' (>=2 点输出 scale/rot)",
    )
    ap.add_argument("--import-blender-planar", type=Path, help="导入 Blender MovieClip 导出的平面四点 JSON")
    ap.add_argument("--face", action="store_true", help="同时运行 MediaPipe 全镜人脸框与避让包络跟踪")
    ap.add_argument("--sample", type=Path, help="对已有 track.json 在指定连续浮点秒 --t 处插值采样")
    ap.add_argument("--t", type=float, help="--sample 对应的浮点秒时刻 (绝不按整帧取整)")
    ap.add_argument("--target-id", type=str, help="--sample 可选目标轨迹 ID")
    ap.add_argument("--validate-slip", type=Path, help="对 track.json 运行连续 24 帧 < 2.0 px 边角滑动验收")
    ap.add_argument("--validate-schema", type=Path, help="校验 track.json 是否符合 templates/track.schema.json")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)

    args = ap.parse_args(list(argv) if argv is not None else None)

    try:
        effective_tier = _resolve_effective_license_tier(args.license_tier, args.project, root=DEFAULT_ROOT)
        check_tracker_compliance(args.tracker)

        out_p: Path | None = None
        if args.out is not None:
            out_p = _assert_safe_write_path(args.out, root=DEFAULT_ROOT, is_dir=False, context="track_out")

        if args.validate_schema:
            res = validate_track_schema(args.validate_schema)
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        if args.validate_slip:
            res = validate_planar_stability(
                args.validate_slip,
                plane_id=args.target_id,
                width=args.width,
                height=args.height,
            )
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        if args.sample:
            if args.t is None:
                raise ValueError("--sample 需要同时指定 --t <浮点秒>")
            doc = json.loads(args.sample.read_text(encoding="utf-8-sig"))
            sampled = sample_track(doc, args.t, target_id=args.target_id)
            print(json.dumps(sampled, ensure_ascii=False, indent=2))
            return 0

        doc = build_empty_track_doc(shot=args.shot)
        did_work = False

        if args.import_blender_planar:
            doc["planes"].extend(
                import_blender_planar(
                    args.import_blender_planar,
                    plane_id=args.id,
                    width=args.width,
                    height=args.height,
                    fps=args.fps,
                )
            )
            did_work = True

        if args.input:
            mode = args.tracker.strip().lower()
            if mode == "pyrlk" and args.points:
                raw_p = args.points.strip()
                if raw_p.startswith("["):
                    pts_list = json.loads(raw_p)
                else:
                    pts_list = [[float(c) for c in pair.split(",")] for pair in raw_p.split(";") if pair.strip()]
                pt_entry = track_points_pyr_lk(args.input, pts_list, point_id=args.id, fps=args.fps)
                doc["points"].append(pt_entry)
                did_work = True

            if mode == "face" or args.face:
                face_res = track_face_envelope(
                    args.input,
                    fps=args.fps,
                    license_tier=effective_tier,
                    project=args.project,
                )
                doc["points"].append(face_res["point"])
                doc["planes"].extend(face_res["planes"])
                did_work = True

        if did_work:
            s_chk = validate_track_schema(doc)
            if not s_chk.ok:
                raise RuntimeError(f"生成的 track.json 未通过 schema 校验: {s_chk.errors}")
            if out_p is not None:
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            print(json.dumps(doc, ensure_ascii=False, indent=2))
            return 0

        ap.print_help()
        return 2
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"track error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
