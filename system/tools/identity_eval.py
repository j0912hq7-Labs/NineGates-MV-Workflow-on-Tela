"""Unified Section 5.3 CHR-A01 Identity Decision Table for stills, video clips, and qa.json gates.

Shared single source of truth imported by both `review.py` and `lmv.py` (`qa_gate()`).
Stdlib + `system\\qc\\lib312` (`numpy`, `cv2`); UTF-8 without BOM, LF line endings.
Machine checks ONLY hold obvious errors (`approval=False` always); never auto-approves.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import sys
from typing import Any, Mapping, Sequence

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
QC_LIB = BASE.parent / "qc" / "lib312"
for _p in (str(BASE), str(QC_LIB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import job_proc  # noqa: E402

os.environ.update(job_proc.temp_env(ROOT))

PASS_THRESHOLD = 0.72
HOLD_THRESHOLD = 0.45
MIN_IDENTITY_EYE_PX = 80.0
MIN_REVIEW_EYE_PX = 40.0
MIN_FEATURE_EYE_PX = 30.0
CLOSEUP_PAD_RATIO = 0.25
VIDEO_CONSECUTIVE_HOLD_FRAMES = 6
VIDEO_CONSECUTIVE_REVIEW_FRAMES = 6

LICENSE_TIERS: tuple[str, ...] = ("internal", "release")
POSES: tuple[str, ...] = ("frontal", "profile", "turn", "tilt_up", "back", "occluded")
NON_FRONTAL_POSES: frozenset[str] = frozenset({"profile", "turn", "tilt_up", "occluded"})
EXEMPT_VIDEO_POSES: frozenset[str] = frozenset(
    {
        "profile",
        "turn",
        "tilt_up",
        "back",
        "occluded",
        "extreme_closeup",
        "extreme-closeup",
        "closeup_no_face",
    }
)
NONCOMMERCIAL_QC_KEYS: frozenset[str] = frozenset({"det", "r50"})
NONCOMMERCIAL_QC_FILENAMES: frozenset[str] = frozenset({"det_10g.onnx", "w600k_r50.onnx"})
YUNET_ASSET_KEYS: tuple[str, ...] = ("yunet", "det.yunet", "qc.yunet")


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    s = str(val).strip()
    if not s or s.lower() in ("none", "null", "nan", ""):
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def _to_int(val: Any, default: int = 0) -> int:
    f = _to_float(val)
    return int(round(f)) if f is not None else default


def _parse_bool_strict(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("false", "0"):
        return False
    if s in ("true", "1"):
        return True
    return None


def _sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _load_registry_db(root: str | os.PathLike[str] = ROOT) -> dict[str, Any]:
    reg_p = Path(root) / "system" / "config" / "registry.json"
    if not reg_p.is_file():
        return {}
    return json.loads(reg_p.read_text(encoding="utf-8-sig"))


def normalize_license_tier(license_tier: str) -> str:
    tier = str(license_tier or "internal").strip().lower()
    if tier not in LICENSE_TIERS:
        raise ValueError(f"invalid license_tier={license_tier!r}; expected one of {LICENSE_TIERS}")
    return tier


def normalize_pose(pose: str | None) -> str:
    p = str(pose or "frontal").strip().lower()
    aliases = {
        "front": "frontal",
        "正面": "frontal",
        "正脸": "frontal",
        "侧脸": "profile",
        "侧面": "profile",
        "回头": "turn",
        "转身": "turn",
        "仰头": "tilt_up",
        "仰视": "tilt_up",
        "背面": "back",
        "背身": "back",
        "遮挡": "occluded",
        "有意遮挡": "occluded",
        "贴脸特写": "extreme_closeup",
    }
    p = aliases.get(p, p)
    if p not in POSES and p not in EXEMPT_VIDEO_POSES:
        raise ValueError(f"invalid pose={pose!r}; expected one of {POSES}")
    return p


def pad_black_border_25(bgr: Any, ratio: float = CLOSEUP_PAD_RATIO) -> tuple[Any, int, int]:
    """Pad `bgr` with a 25% black border on all 4 sides (`BORDER_CONSTANT`, `(0, 0, 0)`).

    Matches `evidence\\rescore\\pad.py` (`py, px = int(h * 0.25), int(w * 0.25)`).
    Returns `(padded_bgr, px, py)` so detected landmarks/boxes can be shifted by `(-px, -py)`.
    """
    import cv2

    if ratio <= 0:
        raise ValueError("pad ratio must be > 0")
    h, w = bgr.shape[:2]
    py, px = int(h * ratio), int(w * ratio)
    padded = cv2.copyMakeBorder(
        bgr, py, py, px, px, cv2.BORDER_CONSTANT, value=(0, 0, 0)
    )
    return padded, px, py


def resolve_release_yunet_path(
    db: Mapping[str, Any] | None = None,
    root: str | os.PathLike[str] = ROOT,
) -> Path | None:
    """Locate a registered, verified MIT YuNet ONNX model in `registry.json` for `release` tier.

    Strictly requires registration in `registry.json` (Hard Rule 20 / MAJOR-7); never accepts
    unregistered arbitrary files on disk and never touches `det_10g.onnx`.
    """
    root_path = Path(root)
    eff_db = _load_registry_db(root_path) if db is None else db
    assets = eff_db.get("assets", {}) if isinstance(eff_db, Mapping) else {}
    if not isinstance(assets, Mapping):
        return None
    for key in YUNET_ASSET_KEYS:
        if key not in assets:
            continue
        row = assets[key]
        if not isinstance(row, Mapping):
            continue
        if row.get("release_ok") != "可":
            continue
        if row.get("role", "production") != "production":
            continue
        if "path" not in row or "bytes" not in row or "sha256" not in row:
            continue
        raw_p = Path(str(row["path"]))
        cand = raw_p if raw_p.is_absolute() else (root_path / raw_p)
        if cand.name.lower() in NONCOMMERCIAL_QC_FILENAMES:
            raise ValueError(f"release 模式严禁将非商用检测器登记为 YuNet: {cand}")
        if not cand.is_file():
            continue
        if cand.stat().st_size != int(row["bytes"]):
            raise ValueError(f"YuNet 文件尺寸不符: {cand}")
        if _sha256_file(cand) != str(row["sha256"]).strip().lower():
            raise ValueError(f"YuNet SHA-256 校验失败: {cand}")
        return cand
    return None


def assert_release_safe_models(license_tier: str, loaded_keys: Sequence[str]) -> None:
    """Hard-block loading InsightFace non-commercial weights (`det_10g`, `w600k_r50`) or `mp` in `release`."""
    tier = normalize_license_tier(license_tier)
    if tier != "release":
        return
    for key in loaded_keys:
        k_low = str(key).strip().lower()
        base = os.path.basename(k_low)
        if k_low in NONCOMMERCIAL_QC_KEYS or base in NONCOMMERCIAL_QC_FILENAMES:
            raise ValueError(
                f"release 许可档严禁加载 InsightFace 非商用模型 ({key})；仅允许已登记 YuNet + AuraFace (glintr100)"
            )
        if k_low == "mp" or base == "face_landmarker.task":
            raise ValueError(
                "release 许可档严禁加载 release_ok='待核' 的 MediaPipe 模型 (face_landmarker.task)"
            )


def is_protagonist_match(
    r50_head: float | None,
    r100_head: float | None,
    *,
    license_tier: str = "internal",
    threshold: float = HOLD_THRESHOLD,
) -> bool:
    """Return True if a detected face matches CHR-A01 `HEAD-FLAT` at `>= 0.45`."""
    tier = normalize_license_tier(license_tier)
    if tier == "release":
        return r100_head is not None and r100_head >= threshold
    scores = [s for s in (r50_head, r100_head) if s is not None]
    return bool(scores) and max(scores) >= threshold


def _count_protagonist_faces(row: Mapping[str, Any], faces: int) -> int:
    if "protagonist_faces" in row and row.get("protagonist_faces") is not None and str(row.get("protagonist_faces")).strip() != "":
        return _to_int(row.get("protagonist_faces"), 0)
    if faces >= 2:
        return faces
    if faces == 1:
        r50 = _to_float(row.get("r50_head"))
        r100 = _to_float(row.get("r100_head"))
        if r50 is None and r100 is None:
            return 1
        return 1 if max(x for x in (r50, r100) if x is not None) >= HOLD_THRESHOLD else 0
    return 0


def evaluate_still_row(
    row: Mapping[str, Any],
    *,
    license_tier: str = "internal",
    pose: str = "frontal",
    is_closeup: bool = False,
    solo: bool = True,
) -> dict[str, Any]:
    """Evaluate a single still image measurement row per Section 5.3 Decision Table.

    Strict evaluation order:
      1. `license_tier` (`internal` vs `release`; missing YuNet in `release` -> `未检查`)
      2. Face detected? (close-up 0-face after 25% black-border retry -> `review_needed` / `'复核'`, NOT `'hold'`)
      3. Multi-face check (`solo=True` with `faces >= 2` OR `protagonist_faces >= 2` -> `'hold'` / `E_FACE_COUNT`)
      4. Pose / orientation (`back` -> `'not_applicable'`; `profile`/`turn`/`tilt_up`/`occluded` -> `'review_needed'`)
      5. `eye_px` (`< 40` -> `'not_identity_shot'`; `40 <= eye_px < 80` -> `'review_needed'`; `>= 80` frontal 3-tier)
    """
    tier_mode = normalize_license_tier(license_tier)
    norm_pose = normalize_pose(pose or row.get("pose"))
    closeup = bool(is_closeup or _parse_bool_strict(row.get("is_closeup")) or norm_pose in ("extreme_closeup", "extreme-closeup"))
    is_solo = bool(solo if "solo" not in row or row.get("solo") in (None, "") else _parse_bool_strict(row.get("solo")))

    used_noncomm = _parse_bool_strict(row.get("used_noncommercial_models"))
    if tier_mode == "release" and (used_noncomm is True or _to_float(row.get("r50_head")) is not None):
        raise ValueError("release 模式严禁使用非商用模型 w600k_r50 / det_10g")

    if tier_mode == "release" and (
        row.get("detector_status") == "release_detector_missing"
        or row.get("status") == "未检查"
        or row.get("decision") == "release_detector_missing"
    ):
        return {
            "kind": "still",
            "license_tier": tier_mode,
            "pose": norm_pose,
            "is_closeup": closeup,
            "solo": is_solo,
            "status": "未检查",
            "tier": "未检查",
            "decision": "release_detector_missing",
            "machine_screen": "uninspected",
            "state_identity": "未检查",
            "fault_code": "E_TOOL",
            "faces": 0,
            "protagonist_faces": 0,
            "eye_px": None,
            "r50_head": None,
            "r100_head": None,
            "r50_views": None,
            "r100_views": None,
            "padded_retry": bool(_parse_bool_strict(row.get("padded_retry"))),
            "approval": False,
            "reason": "release 档未登记商用合规 YuNet 检测器，严禁回退 det_10g / w600k_r50",
        }

    faces = _to_int(row.get("faces"), 0)
    protagonist_faces = _count_protagonist_faces(row, faces)
    eye_px = _to_float(row.get("eye_px"))
    r50_head = None if tier_mode == "release" else _to_float(row.get("r50_head"))
    r100_head = _to_float(row.get("r100_head"))
    r50_views = None if tier_mode == "release" else _to_float(row.get("r50_views"))
    r100_views = _to_float(row.get("r100_views"))
    padded_retry = bool(_parse_bool_strict(row.get("padded_retry")))

    base_out: dict[str, Any] = {
        "kind": "still",
        "license_tier": tier_mode,
        "pose": norm_pose,
        "is_closeup": closeup,
        "solo": is_solo,
        "faces": faces,
        "protagonist_faces": protagonist_faces,
        "eye_px": eye_px,
        "r50_head": r50_head,
        "r100_head": r100_head,
        "r50_views": r50_views,
        "r100_views": r100_views,
        "padded_retry": padded_retry,
        "approval": False,
    }

    # Step 2 & 3: multi-face check (BLOCKING-2: solo stills strictly hold whenever faces >= 2)
    if (is_solo and faces >= 2) or protagonist_faces >= 2:
        reason_detail = (
            f"单人定妆检测到多张人脸 (faces={faces}, protagonist_faces={protagonist_faces})"
            if (is_solo and faces >= 2)
            else f"检测到多张主角脸 (protagonist_faces={protagonist_faces}, faces={faces})"
        )
        return {
            **base_out,
            "status": "拦下",
            "tier": "拦下",
            "decision": "hold",
            "machine_screen": "hold",
            "state_identity": "拦截",
            "fault_code": "E_FACE_COUNT",
            "reason": reason_detail,
        }

    if faces == 0:
        if norm_pose == "back":
            return {
                **base_out,
                "status": "不适用",
                "tier": "不适用",
                "decision": "not_applicable",
                "machine_screen": "review",
                "state_identity": "待你看",
                "fault_code": None,
                "reason": "背面镜头无正脸，身份分记不适用，改查发型、体型与配饰",
            }
        if closeup:
            return {
                **base_out,
                "status": "复核",
                "tier": "复核",
                "decision": "review_needed",
                "machine_screen": "review",
                "state_identity": "待你看",
                "fault_code": None,
                "reason": "贴脸特写补 25% 黑边重试后仍未检出人脸，标复核与母图并排人工确认（不自动拦下）",
            }
        if norm_pose in NON_FRONTAL_POSES:
            return {
                **base_out,
                "status": "复核",
                "tier": "复核",
                "decision": "review_needed",
                "machine_screen": "review",
                "state_identity": "待你看",
                "fault_code": None,
                "reason": f"非正脸朝向 ({norm_pose}) 未检出人脸，不因此自动拦下，交人工并排核对",
            }
        return {
            **base_out,
            "status": "拦下",
            "tier": "拦下",
            "decision": "hold",
            "machine_screen": "hold",
            "state_identity": "拦截",
            "fault_code": "E_FACE_COUNT",
            "reason": "正脸非贴脸特写未检出任何人脸",
        }

    # Step 4: Pose / orientation (face detected, valid face count)
    if norm_pose == "back":
        return {
            **base_out,
            "status": "不适用",
            "tier": "不适用",
            "decision": "not_applicable",
            "machine_screen": "review",
            "state_identity": "待你看",
            "fault_code": None,
            "reason": "背面镜头身份分记不适用，改查发型、体型与配饰",
        }

    if norm_pose in NON_FRONTAL_POSES:
        return {
            **base_out,
            "status": "复核",
            "tier": "复核",
            "decision": "review_needed",
            "machine_screen": "review",
            "state_identity": "待你看",
            "fault_code": None,
            "reason": f"{norm_pose} 朝向分数仅供参考，不自动拦下，与母图并排由用户定",
        }

    # Step 5: eye_px thresholds (frontal)
    if eye_px is None or eye_px < MIN_REVIEW_EYE_PX:
        return {
            **base_out,
            "status": "复核",
            "tier": "非身份镜",
            "decision": "not_identity_shot",
            "machine_screen": "review",
            "state_identity": "待你看",
            "fault_code": "E_SMALL_FACE",
            "reason": f"眼距 {eye_px} px < 40 px，不当身份镜，按氛围镜审或走裁头重画/T5 补脸",
        }

    if eye_px < MIN_IDENTITY_EYE_PX:
        return {
            **base_out,
            "status": "复核",
            "tier": "复核",
            "decision": "review_needed",
            "machine_screen": "review",
            "state_identity": "待你看",
            "fault_code": None,
            "reason": f"正脸眼距 {eye_px} px 位于 [40, 80) px 区间，分数仅供参考，标复核放大给用户看",
        }

    # Frontal, eye_px >= 80 px
    if tier_mode == "release":
        if r100_head is None:
            return {
                **base_out,
                "status": "复核",
                "tier": "复核",
                "decision": "review_needed",
                "machine_screen": "review",
                "state_identity": "待你看",
                "fault_code": None,
                "reason": "release 档缺少 AuraFace 特征分，交人工并排复核",
            }
        return {
            **base_out,
            "status": "复核",
            "tier": "复核",
            "decision": "review_needed",
            "machine_screen": "review",
            "state_identity": "待你看",
            "fault_code": None,
            "reason": f"release 档仅用 AuraFace (r100_head={r100_head:.4f})，I7 标定前不自动放行亦不按分自动拦下，一律并排看图",
        }

    # Internal tier, frontal, eye_px >= 80 px
    if r50_head is None or r100_head is None:
        return {
            **base_out,
            "status": "拦下",
            "tier": "拦下",
            "decision": "hold",
            "machine_screen": "hold",
            "state_identity": "拦截",
            "fault_code": "E_FACE_COUNT",
            "reason": "正脸眼距 >= 80 px 但未能提取有效双模型特征",
        }

    if r50_head >= PASS_THRESHOLD and r100_head >= PASS_THRESHOLD:
        return {
            **base_out,
            "status": "过线",
            "tier": "过线",
            "decision": "pass_to_human",
            "machine_screen": "review",
            "state_identity": "待你看",
            "fault_code": None,
            "reason": f"双模型对 HEAD-FLAT 均 >= 0.72 (r50={r50_head:.4f}, r100={r100_head:.4f})，过线待用户确认（非自动批准）",
        }

    if r50_head < HOLD_THRESHOLD or r100_head < HOLD_THRESHOLD:
        return {
            **base_out,
            "status": "拦下",
            "tier": "拦下",
            "decision": "hold",
            "machine_screen": "hold",
            "state_identity": "拦截",
            "fault_code": "E_ID_DRIFT",
            "reason": f"存在模型对 HEAD-FLAT < 0.45 (r50={r50_head:.4f}, r100={r100_head:.4f})，机器拦下",
        }

    return {
        **base_out,
        "status": "复核",
        "tier": "复核",
        "decision": "review_needed",
        "machine_screen": "review",
        "state_identity": "待你看",
        "fault_code": None,
        "reason": f"分数位于复核档 (r50={r50_head:.4f}, r100={r100_head:.4f})，与母图并排交用户定",
    }


def _resolve_frame_annotation(
    frame_idx: int,
    row: Mapping[str, Any],
    annotations: Any = None,
) -> str:
    row_ann = row.get("pose") or row.get("annotation")
    if row_ann:
        return normalize_pose(str(row_ann))
    if annotations is None:
        return "frontal"
    if isinstance(annotations, str):
        return normalize_pose(annotations)
    if isinstance(annotations, Mapping):
        if frame_idx in annotations:
            return normalize_pose(str(annotations[frame_idx]))
        if str(frame_idx) in annotations:
            return normalize_pose(str(annotations[str(frame_idx)]))
        if "default_pose" in annotations:
            return normalize_pose(str(annotations["default_pose"]))
        spans = annotations.get("spans")
        if isinstance(spans, Sequence):
            return _resolve_frame_annotation(frame_idx, row, spans)
        return "frontal"
    if isinstance(annotations, Sequence):
        for item in annotations:
            if isinstance(item, Mapping):
                start = item.get("start", item.get("from", item.get("start_frame")))
                end = item.get("end", item.get("to", item.get("end_frame")))
                pose_val = item.get("pose", item.get("annotation", item.get("kind")))
                if start is not None and end is not None and pose_val:
                    if int(start) <= frame_idx <= int(end):
                        return normalize_pose(str(pose_val))
    return "frontal"


def _extract_contiguous_runs(items: Sequence[tuple[int, bool]]) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    cur_frames: list[int] = []
    for fidx, flag in items:
        if flag:
            cur_frames.append(fidx)
        elif cur_frames:
            spans.append(
                {
                    "start_frame": cur_frames[0],
                    "end_frame": cur_frames[-1],
                    "length": len(cur_frames),
                    "frames": list(cur_frames),
                }
            )
            cur_frames = []
    if cur_frames:
        spans.append(
            {
                "start_frame": cur_frames[0],
                "end_frame": cur_frames[-1],
                "length": len(cur_frames),
                "frames": list(cur_frames),
            }
        )
    return spans


def evaluate_video_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    license_tier: str = "internal",
    trim_head: int = 0,
    trim_tail: int = 0,
    annotations: Any = None,
) -> dict[str, Any]:
    """Evaluate per-frame video measurements per Section 5.3 #5 & SKILL.md Rule 11."""
    tier_mode = normalize_license_tier(license_tier)
    th = int(trim_head or 0)
    tt = int(trim_tail or 0)
    if th < 0 or tt < 0:
        raise ValueError("trim_head and trim_tail must be >= 0")

    total_frames = len(rows)
    if total_frames == 0:
        raise ValueError("video rows cannot be empty")
    if th + tt >= total_frames:
        raise ValueError(
            f"trim_head ({th}) + trim_tail ({tt}) >= total_frames ({total_frames})"
        )

    if tier_mode == "release" and any(
        r.get("detector_status") == "release_detector_missing"
        or r.get("status") == "未检查"
        or r.get("decision") == "release_detector_missing"
        for r in rows
    ):
        return {
            "kind": "video",
            "license_tier": tier_mode,
            "status": "未检查",
            "tier": "未检查",
            "decision": "release_detector_missing",
            "machine_screen": "uninspected",
            "state_identity": "未检查",
            "fault_code": "E_TOOL",
            "total_frames": total_frames,
            "trim_head": th,
            "trim_tail": tt,
            "active_frame_count": total_frames - th - tt,
            "multi_protagonist_frames": [],
            "hold_low_score_spans": [],
            "hold_missing_face_spans": [],
            "hold_combined_spans": [],
            "flagged_frames": [],
            "scattered_low_frames": [],
            "scattered_missing_frames": [],
            "review_spans": [],
            "longest_below_hold_run": 0,
            "longest_missing_face_run": 0,
            "longest_review_run": 0,
            "approval": False,
            "reason": "release 档未登记商用合规 YuNet 检测器，严禁加载 det_10g / w600k_r50",
        }

    end_idx = total_frames - tt if tt > 0 else total_frames
    active_rows = list(rows[th:end_idx])

    multi_protagonist_frames: list[int] = []
    missing_flags: list[tuple[int, bool]] = []
    low_flags: list[tuple[int, bool]] = []
    combined_bad_flags: list[tuple[int, bool]] = []
    review_band_flags: list[tuple[int, bool]] = []

    frontal80_r50: list[float] = []
    frontal80_r100: list[float] = []
    evaluated_frontal80_count = 0
    exempt_count = 0
    back_count = 0
    small_face_lt40_count = 0
    medium_face_40_80_count = 0

    for idx_in_slice, row in enumerate(active_rows):
        used_noncomm = _parse_bool_strict(row.get("used_noncommercial_models"))
        if tier_mode == "release" and (used_noncomm is True or _to_float(row.get("r50_head")) is not None):
            raise ValueError("release 模式严禁使用非商用模型 w600k_r50 / det_10g")

        fidx = _to_int(row.get("frame"), th + idx_in_slice)
        pose = _resolve_frame_annotation(fidx, row, annotations)
        is_exempt = pose in EXEMPT_VIDEO_POSES
        if is_exempt:
            exempt_count += 1
        if pose == "back":
            back_count += 1

        faces = _to_int(row.get("faces"), 0)
        p_faces = _count_protagonist_faces(row, faces)
        if p_faces >= 2:
            multi_protagonist_frames.append(fidx)

        eye_px = _to_float(row.get("eye_px"))
        r50 = None if tier_mode == "release" else _to_float(row.get("r50_head"))
        r100 = _to_float(row.get("r100_head"))

        is_missing = False
        is_low = False
        is_rev_band = False

        if not is_exempt:
            if faces == 0:
                is_missing = True
            elif p_faces < 2:
                if eye_px is None or eye_px < MIN_REVIEW_EYE_PX:
                    small_face_lt40_count += 1
                elif eye_px < MIN_IDENTITY_EYE_PX:
                    medium_face_40_80_count += 1
                else:
                    evaluated_frontal80_count += 1
                    if tier_mode == "internal":
                        if r50 is None or r100 is None:
                            is_missing = True
                        else:
                            frontal80_r50.append(r50)
                            frontal80_r100.append(r100)
                            min_sc = min(r50, r100)
                            if min_sc < HOLD_THRESHOLD:
                                is_low = True
                            elif min_sc < PASS_THRESHOLD:
                                is_rev_band = True
                    else:
                        if r100 is None:
                            is_missing = True
                        else:
                            frontal80_r100.append(r100)
                            if r100 < PASS_THRESHOLD:
                                is_rev_band = True

        missing_flags.append((fidx, is_missing))
        low_flags.append((fidx, is_low))
        combined_bad_flags.append((fidx, is_missing or is_low))
        review_band_flags.append((fidx, is_rev_band))

    missing_runs = _extract_contiguous_runs(missing_flags)
    low_runs = _extract_contiguous_runs(low_flags)
    combined_runs = _extract_contiguous_runs(combined_bad_flags)
    review_runs = _extract_contiguous_runs(review_band_flags)

    hold_low_score_spans = [s for s in low_runs if s["length"] >= VIDEO_CONSECUTIVE_HOLD_FRAMES]
    hold_missing_face_spans = [s for s in missing_runs if s["length"] >= VIDEO_CONSECUTIVE_HOLD_FRAMES]
    hold_combined_spans = [s for s in combined_runs if s["length"] >= VIDEO_CONSECUTIVE_HOLD_FRAMES]

    scattered_low_frames = sorted(
        f for s in low_runs if 1 <= s["length"] < VIDEO_CONSECUTIVE_HOLD_FRAMES for f in s["frames"]
    )
    scattered_missing_frames = sorted(
        f for s in missing_runs if 1 <= s["length"] < VIDEO_CONSECUTIVE_HOLD_FRAMES for f in s["frames"]
    )
    flagged_set = set(scattered_low_frames) | set(scattered_missing_frames)
    for s in combined_runs:
        if 1 <= s["length"] < VIDEO_CONSECUTIVE_HOLD_FRAMES:
            flagged_set.update(s["frames"])
    flagged_frames = sorted(flagged_set)

    review_spans = [
        {
            "start_frame": s["start_frame"],
            "end_frame": s["end_frame"],
            "length": s["length"],
        }
        for s in review_runs
        if s["length"] >= VIDEO_CONSECUTIVE_REVIEW_FRAMES
    ]

    longest_low = max((s["length"] for s in low_runs), default=0)
    longest_missing = max((s["length"] for s in missing_runs), default=0)
    longest_review = max((s["length"] for s in review_runs), default=0)

    is_hold = bool(
        multi_protagonist_frames
        or hold_low_score_spans
        or hold_missing_face_spans
        or hold_combined_spans
    )

    if is_hold:
        reasons: list[str] = []
        fault_code = "E_ID_DRIFT"
        if multi_protagonist_frames:
            fault_code = "E_FACE_COUNT"
            reasons.append(f"同框出现 >=2 张主角脸: 帧 {multi_protagonist_frames[:10]}")
        if hold_missing_face_spans:
            if not multi_protagonist_frames and not hold_low_score_spans:
                fault_code = "E_FACE_COUNT"
            reasons.append(
                f"连续 >=6 帧失检人脸: {[(s['start_frame'], s['end_frame']) for s in hold_missing_face_spans]}"
            )
        if hold_low_score_spans:
            reasons.append(
                f"连续 >=6 帧低于 0.45 拦截线: {[(s['start_frame'], s['end_frame']) for s in hold_low_score_spans]}"
            )
        elif hold_combined_spans and not hold_missing_face_spans:
            reasons.append(
                f"连续 >=6 帧落在拦下档或丢脸: {[(s['start_frame'], s['end_frame']) for s in hold_combined_spans]}"
            )
        decision = "hold"
        tier_label = "拦下"
        status_label = "拦下"
        machine_screen = "hold"
        state_identity = "拦截"
        reason_str = "；".join(reasons)
    else:
        fault_code = None
        machine_screen = "review"
        state_identity = "待你看"
        active_n = len(active_rows)
        if back_count == active_n:
            decision = "not_applicable"
            tier_label = "不适用"
            status_label = "不适用"
            reason_str = "整镜背面，身份分记不适用"
        elif evaluated_frontal80_count == 0:
            if small_face_lt40_count > 0 and medium_face_40_80_count == 0 and exempt_count == 0:
                decision = "not_identity_shot"
                tier_label = "非身份镜"
                status_label = "复核"
                fault_code = "E_SMALL_FACE"
                reason_str = "有效帧眼距均 < 40 px，不当身份镜"
            else:
                decision = "review_needed"
                tier_label = "复核"
                status_label = "复核"
                reason_str = "无眼距 >= 80 px 的正脸评分帧，交用户复核"
        elif tier_mode == "release":
            decision = "review_needed"
            tier_label = "复核"
            status_label = "复核"
            reason_str = "release 档 AuraFace 未标定前不自动放行，交人工原速与并排复核"
        else:
            med_r50 = statistics.median(frontal80_r50) if frontal80_r50 else 0.0
            med_r100 = statistics.median(frontal80_r100) if frontal80_r100 else 0.0
            if (
                not flagged_frames
                and not review_spans
                and med_r50 >= PASS_THRESHOLD
                and med_r100 >= PASS_THRESHOLD
            ):
                decision = "pass_to_human"
                tier_label = "过线"
                status_label = "过线"
                reason_str = (
                    f"正脸中位数过线 (r50={med_r50:.4f}, r100={med_r100:.4f}) 且无复核/异常帧段，待用户看片确认"
                )
            else:
                decision = "review_needed"
                tier_label = "复核"
                status_label = "复核"
                parts: list[str] = [f"r50_med={med_r50:.4f}, r100_med={med_r100:.4f}"]
                if flagged_frames:
                    parts.append(f"零散低分/丢脸帧={flagged_frames}")
                if review_spans:
                    parts.append(
                        f"连续>=6帧复核段={[(s['start_frame'], s['end_frame']) for s in review_spans]}"
                    )
                reason_str = "复核: " + "；".join(parts)

    return {
        "kind": "video",
        "license_tier": tier_mode,
        "status": status_label,
        "tier": tier_label,
        "decision": decision,
        "machine_screen": machine_screen,
        "state_identity": state_identity,
        "fault_code": fault_code,
        "total_frames": total_frames,
        "trim_head": th,
        "trim_tail": tt,
        "active_frame_count": len(active_rows),
        "evaluated_frontal80_frames": evaluated_frontal80_count,
        "multi_protagonist_frames": multi_protagonist_frames,
        "hold_low_score_spans": [
            {"start_frame": s["start_frame"], "end_frame": s["end_frame"], "length": s["length"]}
            for s in hold_low_score_spans
        ],
        "hold_missing_face_spans": [
            {"start_frame": s["start_frame"], "end_frame": s["end_frame"], "length": s["length"]}
            for s in hold_missing_face_spans
        ],
        "hold_combined_spans": [
            {"start_frame": s["start_frame"], "end_frame": s["end_frame"], "length": s["length"]}
            for s in hold_combined_spans
        ],
        "flagged_frames": flagged_frames,
        "scattered_low_frames": scattered_low_frames,
        "scattered_missing_frames": scattered_missing_frames,
        "review_spans": review_spans,
        "longest_below_hold_run": longest_low,
        "longest_missing_face_run": longest_missing,
        "longest_review_run": longest_review,
        "approval": False,
        "reason": reason_str,
    }


def load_metrics_csv(csv_path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    p = Path(csv_path)
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        return [dict(row) for row in csv.DictReader(fh)]


def evaluate_qa_payload(
    proof: Mapping[str, Any],
    *,
    license_tier: str | None = None,
    metrics_csv_path: str | os.PathLike[str] | None = None,
    is_still: bool | None = None,
    solo: bool | None = None,
    db: Mapping[str, Any] | None = None,
    root: str | os.PathLike[str] = ROOT,
) -> dict[str, Any]:
    """Evaluate a `qa.json` payload (both new v7.0 and existing legacy `qa.json` + `metrics.csv`).

    Under `license_tier == 'release'`, strictly hard-rejects (`ValueError`) any `qa.json` that was
    not produced in `release` mode (`proof.license_tier == 'release'` and
    `proof.used_noncommercial_models is False`) or when YuNet is unregistered/absent in `registry.json`.
    """
    eff_tier = normalize_license_tier(license_tier or str(proof.get("license_tier") or "internal"))
    pose = str(proof.get("pose") or "frontal")
    is_closeup = bool(proof.get("is_closeup", False))
    eff_solo = bool(proof.get("solo", True) if solo is None else solo)
    trim_head = int(proof.get("trim_head", 0) or 0)
    trim_tail = int(proof.get("trim_tail", 0) or 0)
    annotations = proof.get("annotations")

    if is_still is None:
        if "source" in proof or "audio_in_engine" in proof or "raw_sha256" in proof:
            is_still = False
        elif isinstance(proof.get("identity_eval"), Mapping):
            is_still = proof["identity_eval"].get("kind") == "still"
        else:
            is_still = int(proof.get("frame_count", 1) or 1) == 1

    rows: list[dict[str, Any]] | None = None
    if isinstance(proof.get("rows"), Sequence) and not isinstance(proof.get("rows"), (str, bytes)):
        rows = [dict(r) for r in proof["rows"]]
    elif metrics_csv_path is not None and Path(metrics_csv_path).is_file():
        rows = load_metrics_csv(metrics_csv_path)

    # BLOCKING-1: prevent internal/InsightFace qa.json from ever laundering into release!
    if eff_tier == "release":
        if (
            proof.get("status") == "未检查"
            or proof.get("decision") == "release_detector_missing"
            or (
                isinstance(proof.get("identity_eval"), Mapping)
                and proof["identity_eval"].get("decision") == "release_detector_missing"
            )
        ):
            raise ValueError("release 档身份质检状态为 '未检查' (缺少已登记 YuNet 检测器)，拒绝放行")
        if str(proof.get("license_tier") or "").strip().lower() != "release":
            raise ValueError(
                f"release 档严禁沿用非 release 质检记录 (proof.license_tier={proof.get('license_tier')!r})；请用 --license-tier release 重跑 review"
            )
        if proof.get("used_noncommercial_models") is not False:
            raise ValueError(
                f"release 档要求 used_noncommercial_models is False，拒绝 {proof.get('used_noncommercial_models')!r}（严禁加载 det_10g / w600k_r50）"
            )
        summary_blk = proof.get("summary") if isinstance(proof.get("summary"), Mapping) else {}
        if "r50_head" in (summary_blk or {}) or "r50_views" in (summary_blk or {}):
            raise ValueError("release 档检测到 InsightFace w600k_r50 指标残留，拒绝放行")
        if resolve_release_yunet_path(db, root) is None:
            raise ValueError("release 档要求在 registry.json 登记商用合规 YuNet 检测器，当前未登记或文件缺失")
        if rows:
            for r in rows:
                if (
                    str(r.get("license_tier") or "").strip().lower() != "release"
                    or _parse_bool_strict(r.get("used_noncommercial_models")) is not False
                    or _to_float(r.get("r50_head")) is not None
                ):
                    raise ValueError("release 档 metrics.csv 含非 release 或非商用模型记录，拒绝放行")

    if rows:
        if is_still:
            return evaluate_still_row(
                rows[0],
                license_tier=eff_tier,
                pose=pose,
                is_closeup=is_closeup,
                solo=eff_solo,
            )
        return evaluate_video_rows(
            rows,
            license_tier=eff_tier,
            trim_head=trim_head,
            trim_tail=trim_tail,
            annotations=annotations,
        )

    existing_eval = proof.get("identity_eval")
    if isinstance(existing_eval, Mapping) and existing_eval.get("license_tier") == eff_tier:
        out = dict(existing_eval)
        out["approval"] = False
        return out

    summary = proof.get("summary", {}) if isinstance(proof.get("summary"), Mapping) else {}
    fc = max(1, int(proof.get("frame_count", 1) or 1))

    def _med(key: str) -> float | None:
        blk = summary.get(key)
        return _to_float(blk.get("median")) if isinstance(blk, Mapping) else None

    if is_still:
        synth_row = {
            "faces": _to_int(_med("faces"), 0),
            "protagonist_faces": _med("protagonist_faces"),
            "eye_px": _med("eye_px"),
            "r50_head": _med("r50_head"),
            "r100_head": _med("r100_head"),
            "r50_views": _med("r50_views"),
            "r100_views": _med("r100_views"),
            "padded_retry": bool(proof.get("padded_retry", False)),
            "used_noncommercial_models": proof.get("used_noncommercial_models"),
        }
        return evaluate_still_row(
            synth_row,
            license_tier=eff_tier,
            pose=pose,
            is_closeup=is_closeup,
            solo=eff_solo,
        )

    invalid_set = {int(x) for x in (proof.get("invalid") or ())}
    faces_max = _to_int(
        summary.get("faces", {}).get("max") if isinstance(summary.get("faces"), Mapping) else 1,
        1,
    )
    med_eye = _med("eye_px")
    med_r50 = _med("r50_head")
    med_r100 = _med("r100_head")
    synth_rows: list[dict[str, Any]] = []
    for idx in range(fc):
        if idx in invalid_set:
            synth_rows.append(
                {
                    "frame": idx,
                    "faces": 0,
                    "used_noncommercial_models": proof.get("used_noncommercial_models"),
                }
            )
        else:
            synth_rows.append(
                {
                    "frame": idx,
                    "faces": faces_max if idx == 0 and faces_max >= 2 else 1,
                    "eye_px": med_eye,
                    "r50_head": med_r50,
                    "r100_head": med_r100,
                    "used_noncommercial_models": proof.get("used_noncommercial_models"),
                }
            )
    return evaluate_video_rows(
        synth_rows,
        license_tier=eff_tier,
        trim_head=trim_head,
        trim_tail=trim_tail,
        annotations=annotations,
    )
