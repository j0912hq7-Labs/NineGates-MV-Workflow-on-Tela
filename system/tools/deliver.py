"""LMV Delivery Encoder & 10-Item Section 11.8 Read-Only Self-Check (`deliver.py`).

Responsibilities:
  1. Pre-encode & post-encode release gate enforcement (`state_db.gate('master_to_deliver', ...)`)
     at **START** AND again at **END** of delivery to catch mid-encode revocations (Section 15.6 #2),
     unconditionally refusing any preview-watermarked file (`is_preview_watermark`).
  2. Strict `license_tier` enforcement (Section 12.4 & 11.10):
     - `internal`: outputs ONLY `*_internal.mp4` (forbids public platform identifiers) and marks
       Check #9 `'不适用'`.
     - `release`: verifies EVERY model/asset in lineage has `release_ok == '可'` across
       `registry.json`, `licenses.json`, `artifacts`, and `credits.json`, and requires Section 11.10
       compliance metadata (`region_ok`, visible `AI 生成` label, `credits.json`).
  3. Appendix A16 H.264 MP4 platform encoding with `setparams` BT.709 tags, `libx264` High L4.1
     CRF 14 (`-maxrate 35M -bufsize 70M -bf 2 -g 12 -flags +cgop`) or `--max-gb <float>` 2-pass
     bitrate cap (`min(30, 7760*max_gb/sec - 0.384)` Mbps, `-passlogfile` in `<LMV>\\var\\jobs\\`),
     AAC 384k 48 kHz, `+faststart+use_metadata_tags`, and `-metadata AIGC=<GB 45438-2025 JSON>`
     passed via `argv` list.
  4. All 10 Section 11.8 read-only checks (`deliver.py --check <mp4> --master-wav <wav> ...`):
     1) `encode_spec` (H.264 High L4.1, yuv420p, CFR 24fps, exact frames, GOP<=12, B<=2, moov<mdat)
     2) `color_tags` (BT.709 primaries/trc/space/tv + no illegal dark clip)
     3) `audio_master_sync` (48 kHz stereo + FFT waveform cross-correlation `<= 1.0 ms` & zero drift)
     4) `loudness_true_peak` (decoded AAC `ebur128` integrated LUFS & true peak dBTP)
     5) `black_freeze_flash_jump` (black frames, frozen spans, `<= 2/s` flash safety, luma jumps)
     6) `clean_master_ocr` (runs EasyOCR if installed, else honestly reports `'未检查'`)
     7) `platform_vmaf` (MP4 vs archive master `libvmaf`, or honest PSNR/SSIM fallback)
     8) `subtitles_check` (validates SRT/VTT/ASS via `subs.py` hook + Section 8.8 & font `cmap`)
     9) `ai_label_credits` (`>=54 px` & `>=48f` head/tail AI label + `AIGC` read-back + `credits.json`;
        `'不适用'` on `internal`)
    10) `human_full_speed_watch` (reads `state.db`, reports `'未看'` unless explicitly recorded!)

UTF-8 no BOM, strict LF, Windows Python 3.12+, stdlib + `system\\qc\\lib312` (`numpy`, `cv2`).
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import ctypes
from ctypes import wintypes as _wintypes
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import time
from typing import Any, Callable, Collection, Mapping, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
ROOT = TOOLS_DIR.parents[1]
QC_LIB = ROOT / "system" / "qc" / "lib312"

for _p in (str(TOOLS_DIR), str(QC_LIB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cv2  # type: ignore[import-not-found]
import numpy as np  # type: ignore[import-not-found]

import film as fm
import job_proc
import reel
import rights
import state_db
import words

os.environ.update(job_proc.temp_env(ROOT))

FFMPEG_BIN = ROOT / "system" / "media" / "bin" / "ffmpeg.exe"
FFPROBE_BIN = ROOT / "system" / "media" / "bin" / "ffprobe.exe"
REGISTRY_PATH = ROOT / "system" / "config" / "registry.json"
LICENSES_DATA_PATH = ROOT / "system" / "skills" / "live-action-mv" / "data" / "licenses.json"
JOBS_DIR = ROOT / "var" / "jobs"
EASYOCR_CACHE_DIR = ROOT / "var" / "cache" / "easyocr"
EASYOCR_USER_NETWORK_DIR = EASYOCR_CACHE_DIR / "user_network"

_FORBIDDEN_WRITE_DRIVES: frozenset[str] = frozenset(site_policy.DRIVES)
_PROTECTED_ROOT_SUBDIRS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    ".planning",
    "assets",
    "archive",
    "system",
    ".claude",
    ".agents",
    ".codex",
)
_PROTECTED_SEGMENT_SUBSTRINGS: tuple[str, ...] = (
    *site_policy.PART_SUBSTRINGS_LOW,
    *site_policy.ROOT_DIRS_LOW,
)
_WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)

FORBIDDEN_INTERNAL_PLATFORM_TOKENS: tuple[str, ...] = (
    "youtube",
    "shorts",
    "tiktok",
    "reels",
    "melon",
    "genie",
    "bilibili",
    "vimeo",
)


# ---------------------------------------------------------------------------
# Helpers: Media Probing, ISO BMFF Atom Inspection & AIGC Metadata Builder
# ---------------------------------------------------------------------------


def _assert_safe_lmv_path(
    raw_path: str | os.PathLike[str],
    *,
    is_dir: bool,
    label: str = "path",
) -> Path:
    """Enforce Hard Rule 19 on `--project`, `--out`, `.tmp.<pid>.mp4`, and cache directories."""
    raw_str = str(raw_path).strip()
    if not raw_str or raw_str == ":memory:":
        raise ValueError(f"{label} must be a valid filesystem path inside <LMV>")
    if raw_str.startswith("\\\\"):
        raise ValueError(f"严禁使用 UNC 网络路径 ({label}): {raw_str} (Hard Rule 19)")

    root_res = ROOT.resolve()
    ws_drive = root_res.drive.upper()
    raw_prefix = raw_str[:2].upper()
    abs_drive = os.path.splitdrive(os.path.abspath(raw_str))[0].upper()
    for drv in (raw_prefix if raw_prefix.endswith(":") else "", abs_drive):
        if drv in _FORBIDDEN_WRITE_DRIVES:
            raise ValueError(f"严禁在受保护盘符 {drv} 上读写项目/输出路径 ({label}): {raw_str} (Hard Rule 19)")
    if ws_drive and abs_drive != ws_drive:
        raise ValueError(f"严禁使用工作区盘符 {ws_drive} 以外的路径 ({label}): {raw_str} (Hard Rule 19)")

    rp = Path(raw_str).resolve()
    res_drive = rp.drive.upper()
    if res_drive in _FORBIDDEN_WRITE_DRIVES or (ws_drive and res_drive != ws_drive):
        raise ValueError(f"路径解析后落在受保护/外部盘符 {res_drive} ({label}): {rp} (Hard Rule 19)")
    if not rp.is_relative_to(root_res):
        raise ValueError(f"严禁在工作区 {root_res} 以外写入或指向项目目录 ({label}): {rp} (Hard Rule 19)")
    if rp == root_res:
        raise ValueError(f"严禁直接使用工作区根目录 {root_res} 作为 {label}")
    if not is_dir and rp.parent == root_res:
        raise ValueError(f"严禁直接在工作区根目录写入输出文件 ({label}): {rp}")
    if rp == (root_res / "system") or rp.is_relative_to(root_res / "system"):
        raise ValueError(f"严禁写入只读系统目录 <LMV>\\system\\ ({label}): {rp} (Hard Rule 19)")

    stem_up = rp.name.split(".", 1)[0].upper()
    if stem_up in _WINDOWS_RESERVED_STEMS:
        raise ValueError(f"非法 Windows 保留设备名 ({label}): {rp.name}")

    rel_parts = rp.relative_to(root_res).parts
    prot_root_low = {s.lower() for s in _PROTECTED_ROOT_SUBDIRS}
    if rel_parts:
        first = rel_parts[0]
        if first.lower() in prot_root_low or site_policy.has_protected_prefix(first):
            raise ValueError(f"严禁在受保护 P 类目录 {first} 内写入 ({label}): {rp} (Hard Rule 19)")

    parts_low = tuple(p.lower() for p in rp.parts)
    for part, part_low in zip(rp.parts, parts_low):
        if part_low in (*site_policy.ROOT_DIRS_LOW, ".planning") or site_policy.has_protected_prefix(part):
            raise ValueError(f"严禁在受保护 P 类目录 ({part}) 内写入 ({label}): {rp} (Hard Rule 19)")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"严禁在受保护资产目录 ({part}) 内写入 ({label}): {rp} (Hard Rule 19)")
    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"严禁在受保护只读目录内写入 ({label}): {rp} (Hard Rule 19)")

    if is_dir:
        state_db._assert_safe_write_dir(rp, forbid_deliver_dir=True)
    else:
        state_db._assert_safe_write_dir(rp.parent, target_file=rp)
    return rp


def _assert_not_immutable_delivered_master(
    target: Path,
    project_dir: Path | None,
    *,
    forbid_any_existing_delivery: bool = False,
) -> None:
    """Forbid overwriting any already-delivered immutable master, clean master, delivery MP4, or read-only file."""
    if not target.exists():
        return
    if target.is_dir():
        raise PermissionError(f"输出路径已存在且为目录，拒绝覆盖: {target}")
    if forbid_any_existing_delivery:
        raise PermissionError(f"交付母版与成片只读，严禁覆盖已存在的文件: {target}。换一个 --out 名字再跑 (Hard Rule 19)")
    if not os.access(target, os.W_OK):
        raise PermissionError(f"交付母版或只读文件严禁覆盖: {target} (Hard Rule 19)")

    root_res = ROOT.resolve()
    cand_dbs: list[Path] = []
    if project_dir is not None and state_db._db_exists(project_dir):
        cand_dbs.append(project_dir.resolve())
    for anc in target.parents:
        if anc == root_res or not anc.is_relative_to(root_res):
            break
        if state_db._db_exists(anc) and anc not in cand_dbs:
            cand_dbs.append(anc)

    ex_sha = state_db.sha256_file(target)
    for db_dir in cand_dbs:
        conn = state_db.connect(db_dir, init_schema=False)
        try:
            deliv_vs = conn.execute(
                "SELECT 1 FROM version_states WHERE file_sha256 = ? AND delivery = '已交付' LIMIT 1;",
                (ex_sha,),
            ).fetchone()
            if deliv_vs is not None:
                raise PermissionError(f"交付母版只读，严禁覆盖已交付母版: {target} (Hard Rule 19)")

            art = conn.execute("SELECT kind FROM artifacts WHERE sha256 = ?;", (ex_sha,)).fetchone()
            if art is not None and str(art["kind"]).strip().lower() in (
                "delivery_mp4",
                "delivered_mp4",
                "deliver_mp4",
            ):
                raise PermissionError(f"已交付成片只读，严禁覆盖: {target} (Hard Rule 19)")

            delivered_parent_shas: set[str] = set()
            deliv_mp4_rows = conn.execute(
                "SELECT parent_sha256s_json FROM artifacts "
                "WHERE lower(kind) IN ('delivery_mp4', 'delivered_mp4', 'deliver_mp4');"
            ).fetchall()
            for drow in deliv_mp4_rows:
                try:
                    d_parents = json.loads(drow["parent_sha256s_json"] or "[]")
                except ValueError:
                    d_parents = []
                if isinstance(d_parents, list):
                    for p_sha in d_parents:
                        ps = str(p_sha).strip().lower()
                        if ps:
                            delivered_parent_shas.add(ps)
                if ex_sha in delivered_parent_shas:
                    raise PermissionError(f"交付母版只读，严禁覆盖已导出成片的母版: {target} (Hard Rule 19)")

            delivered_masters = conn.execute(
                "SELECT a.sha256, a.metadata_json FROM artifacts a "
                "LEFT JOIN version_states v ON v.file_sha256 = a.sha256 AND v.delivery = '已交付' "
                "WHERE v.id IS NOT NULL OR lower(a.kind) IN ('master', 'final_master');"
            ).fetchall()
            for mrow in delivered_masters:
                m_sha = str(mrow["sha256"] or "").strip().lower()
                is_m_deliv = m_sha in delivered_parent_shas
                if not is_m_deliv:
                    v_hit_m = conn.execute(
                        "SELECT 1 FROM version_states WHERE file_sha256 = ? AND delivery = '已交付' LIMIT 1;",
                        (m_sha,),
                    ).fetchone()
                    is_m_deliv = v_hit_m is not None
                if not is_m_deliv:
                    continue
                try:
                    mmeta = json.loads(mrow["metadata_json"] or "{}")
                except ValueError:
                    mmeta = {}
                if isinstance(mmeta, Mapping):
                    cm_sha = str(mmeta.get("clean_master_sha256") or "").strip().lower()
                    if cm_sha and cm_sha == ex_sha:
                        raise PermissionError(f"已交付母版关联的干净母版只读，严禁覆盖: {target} (Hard Rule 19)")

            all_arts = conn.execute("SELECT sha256, path, kind FROM artifacts;").fetchall()
            for arow in all_arts:
                ap_raw = Path(str(arow["path"]))
                ap_res = (ap_raw if ap_raw.is_absolute() else (db_dir / ap_raw)).resolve()
                if ap_res == target:
                    if str(arow["kind"]).strip().lower() in ("delivery_mp4", "delivered_mp4", "deliver_mp4"):
                        raise PermissionError(f"已交付成片路径只读，严禁覆盖: {target} (Hard Rule 19)")
                    a_sha = str(arow["sha256"]).strip().lower()
                    if a_sha in delivered_parent_shas:
                        raise PermissionError(f"已交付母版路径只读，严禁覆盖: {target} (Hard Rule 19)")
                    v_hit = conn.execute(
                        "SELECT 1 FROM version_states WHERE file_sha256 = ? AND delivery = '已交付' LIMIT 1;",
                        (a_sha,),
                    ).fetchone()
                    if v_hit is not None:
                        raise PermissionError(f"已交付母版路径只读，严禁覆盖: {target} (Hard Rule 19)")
        finally:
            conn.close()

    if not target.is_relative_to(root_res / "var" / "cache"):
        if "deliver" in tuple(p.lower() for p in target.parts):
            raise PermissionError(f"交付母版目录内已存在文件只读，严禁覆盖: {target} (Hard Rule 19)")


def _ffprobe(args: Sequence[str], path: Path) -> dict[str, Any]:
    env = job_proc.temp_env(ROOT)
    r = sp.run(
        [str(FFPROBE_BIN), "-v", "error", *args, "-of", "json", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {r.stderr.strip()[:400]}")
    return json.loads(r.stdout)


def parse_mp4_top_level_atoms(mp4_path: Path) -> list[dict[str, Any]]:
    """Read top-level ISO BMFF / QuickTime atoms (`ftyp`, `moov`, `mdat`, ...) without modifying file."""
    atoms: list[dict[str, Any]] = []
    total_size = mp4_path.stat().st_size
    with mp4_path.open("rb") as f:
        offset = 0
        while offset + 8 <= total_size:
            f.seek(offset)
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            size32, box_type_b = struct.unpack(">I4s", hdr)
            box_type = box_type_b.decode("latin-1", errors="replace")
            if size32 == 1:
                ext = f.read(8)
                if len(ext) < 8:
                    break
                box_size = struct.unpack(">Q", ext)[0]
            elif size32 == 0:
                box_size = total_size - offset
            else:
                box_size = size32
            if box_size < 8:
                break
            atoms.append({"type": box_type, "offset": offset, "size": box_size})
            offset += box_size
    return atoms


def build_aigc_metadata_json(
    *,
    producer: str,
    produce_id: str,
    propagator: str | None = None,
    propagate_id: str | None = None,
    label: str = "1",
    reserved_code_1: str = "",
    reserved_code_2: str = "",
) -> str:
    """Build compact GB 45438-2025 Annex E `AIGC` JSON payload (Appendix A16)."""
    prod = producer.strip() or "LMV-Studio"
    pid = produce_id.strip() or "LMV-001"
    prop = (propagator if propagator is not None else prod).strip() or prod
    ppid = (propagate_id if propagate_id is not None else pid).strip() or pid
    payload = {
        "AIGC": {
            "Label": str(label),
            "ContentProducer": prod,
            "ProduceID": pid,
            "ReservedCode1": reserved_code_1,
            "ContentPropagator": prop,
            "PropagateID": ppid,
            "ReservedCode2": reserved_code_2,
        }
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _extract_aigc_tag(format_tags: Mapping[str, Any] | None) -> tuple[bool, dict[str, Any] | None, str]:
    if not isinstance(format_tags, Mapping):
        return False, None, "MP4 format.tags 为空，未读到 AIGC 元数据"
    raw_val = None
    for k, v in format_tags.items():
        if str(k).upper() == "AIGC":
            raw_val = v
            break
    if raw_val is None or not str(raw_val).strip():
        return False, None, "MP4 未包含 AIGC 元数据字段"
    try:
        parsed = json.loads(str(raw_val))
    except ValueError as exc:
        return False, None, f"AIGC 元数据不是合法 JSON: {exc}"
    inner = parsed.get("AIGC") if isinstance(parsed, Mapping) else None
    if not isinstance(inner, Mapping):
        return False, None, "AIGC JSON 缺少顶层 'AIGC' 对象"
    req_keys = (
        "Label",
        "ContentProducer",
        "ProduceID",
        "ReservedCode1",
        "ContentPropagator",
        "PropagateID",
        "ReservedCode2",
    )
    missing = [k for k in req_keys if k not in inner]
    if missing:
        return False, dict(inner), f"AIGC JSON 缺少国标附录 E 字段: {missing}"
    if str(inner.get("Label")) != "1":
        return False, dict(inner), f"AIGC.Label={inner.get('Label')!r} != '1'"
    for non_empty_k in ("ContentProducer", "ProduceID", "ContentPropagator", "PropagateID"):
        if not str(inner.get(non_empty_k, "")).strip():
            return False, dict(inner), f"AIGC.{non_empty_k} 不能为空"
    return True, dict(inner), "OK"


# ---------------------------------------------------------------------------
# Audio Cross-Correlation & EBU R128 Measurement
# ---------------------------------------------------------------------------


def _decode_mono_f32(media_path: Path, rate: int = 48000) -> np.ndarray:
    env = job_proc.temp_env(ROOT)
    r = sp.run(
        [
            str(FFMPEG_BIN),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(media_path),
            "-map",
            "0:a:0",
            "-af",
            f"aresample={rate}:async=1:first_pts=0",
            "-ac",
            "1",
            "-ar",
            str(rate),
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Audio decode failed on {media_path}: {r.stderr.decode(errors='replace')[:300]}")
    return np.frombuffer(r.stdout, dtype="<f4").copy()


def _fft_xcorr_window(ref: np.ndarray, tgt: np.ndarray, rate: int = 48000, max_lag_s: float = 0.5) -> dict[str, float]:
    """FFT waveform cross-correlation with prefix-sum local-overlap L2 Pearson normalization."""
    n = min(len(ref), len(tgt))
    if n < 256:
        return {"lag_samples": 0.0, "lag_ms": 0.0, "peak_correlation": 0.0}
    a = ref[:n].astype(np.float64, copy=False)
    b = tgt[:n].astype(np.float64, copy=False)
    full_var_a = float(np.sum((a - np.mean(a)) ** 2))
    full_var_b = float(np.sum((b - np.mean(b)) ** 2))
    if full_var_a < 1e-12 or full_var_b < 1e-12:
        both_silent = float(np.max(np.abs(ref[:n]))) < 1e-6 and float(np.max(np.abs(tgt[:n]))) < 1e-6
        return {"lag_samples": 0.0, "lag_ms": 0.0, "peak_correlation": 1.0 if both_silent else 0.0}

    min_overlap = max(64, min(n // 4, rate // 4))
    max_lag = min(int(round(max_lag_s * rate)), max(0, n - min_overlap))
    nfft = 1 << (2 * n - 1).bit_length()
    # raw[k] = sum_i a[i] * b[i + k] -> positive shift means target lags behind ref by +shift samples
    raw = np.fft.irfft(np.conj(np.fft.rfft(a, nfft)) * np.fft.rfft(b, nfft), nfft)

    pa = np.concatenate(([0.0], np.cumsum(a)))
    pa2 = np.concatenate(([0.0], np.cumsum(a * a)))
    pb = np.concatenate(([0.0], np.cumsum(b)))
    pb2 = np.concatenate(([0.0], np.cumsum(b * b)))

    shifts = np.arange(-max_lag, max_lag + 1, dtype=np.int64)
    raw_win = np.r_[raw[nfft - max_lag : nfft], raw[: max_lag + 1]] if max_lag > 0 else raw[:1]

    a0 = np.maximum(0, -shifts)
    a1 = n - np.maximum(0, shifts)
    b0 = np.maximum(0, shifts)
    b1 = n - np.maximum(0, -shifts)
    ov = (a1 - a0).astype(np.float64)

    su = pa[a1] - pa[a0]
    su2 = pa2[a1] - pa2[a0]
    sv = pb[b1] - pb[b0]
    sv2 = pb2[b1] - pb2[b0]

    cov = raw_win - (su * sv) / ov
    var_u = np.maximum(0.0, su2 - (su * su) / ov)
    var_v = np.maximum(0.0, sv2 - (sv * sv) / ov)
    denom = np.sqrt(var_u * var_v)

    valid = (ov >= min_overlap) & (var_u >= 1e-6 * full_var_a) & (var_v >= 1e-6 * full_var_b) & (denom > 1e-12)
    norm_corr = np.where(valid, np.clip(cov / np.maximum(denom, 1e-12), -1.0, 1.0), -2.0)

    peak_idx = int(np.argmax(norm_corr))
    if not valid[peak_idx]:
        return {"lag_samples": 0.0, "lag_ms": 0.0, "peak_correlation": 0.0}

    peak_val = float(norm_corr[peak_idx])
    # Break sustained periodic-tone alias ties in favor of maximum signal overlap (smallest |lag|)
    # using 2e-4 tolerance so true onset lag (1.0) strictly beats pre-onset silent overlap (~0.9994).
    near_peak = np.flatnonzero(valid & (norm_corr >= peak_val - 2e-4))
    best_idx = int(near_peak[int(np.argmin(np.abs(shifts[near_peak])))])
    lag_samples = int(shifts[best_idx])
    corr = float(norm_corr[best_idx])

    # Parabolic sub-sample refinement around chosen peak
    sub_shift = 0.0
    if 0 < best_idx < len(norm_corr) - 1 and valid[best_idx - 1] and valid[best_idx + 1]:
        y0, y1, y2 = float(norm_corr[best_idx - 1]), corr, float(norm_corr[best_idx + 1])
        curv = y0 - 2.0 * y1 + y2
        if curv < -1e-12:
            sub_shift = min(max(0.5 * (y0 - y2) / curv, -0.5), 0.5)

    exact_samples = float(lag_samples) + sub_shift
    lag_ms = exact_samples * 1000.0 / float(rate)
    return {
        "lag_samples": round(exact_samples, 3),
        "lag_ms": round(lag_ms, 4),
        "peak_correlation": round(corr, 6),
    }


def measure_ebur128(media_path: Path) -> dict[str, float]:
    """Measure decoded audio integrated loudness (LUFS) & true peak (dBTP) via FFmpeg `ebur128`."""
    env = job_proc.temp_env(ROOT)
    r = sp.run(
        [
            str(FFMPEG_BIN),
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-i",
            str(media_path),
            "-map",
            "0:a:0",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "NUL",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(f"FFmpeg ebur128 failed on {media_path}: {r.stderr[-400:]}")

    # Parse final Summary block
    summary_pos = r.stderr.rfind("Summary:")
    tail_txt = r.stderr[summary_pos:] if summary_pos >= 0 else r.stderr
    m_i = re.search(r"I:\s*([-\d\.]+|-inf)\s*LUFS", tail_txt)
    m_tp = re.search(r"Peak:\s*([-\d\.]+|-inf)\s*dBFS", tail_txt)
    if not m_i or not m_tp:
        raise RuntimeError(f"Unable to parse ebur128 summary from FFmpeg output on {media_path}")
    i_lufs = float("-inf") if m_i.group(1) == "-inf" else float(m_i.group(1))
    tp_dbtp = float("-inf") if m_tp.group(1) == "-inf" else float(m_tp.group(1))
    return {"integrated_lufs": i_lufs, "true_peak_dbtp": tp_dbtp}


# ---------------------------------------------------------------------------
# Subtitle & TrueType/OpenType cmap Validator (Section 8.8 / Check #8)
# ---------------------------------------------------------------------------


def parse_ttf_cmap_codepoints(font_path: Path) -> set[int]:
    """Pure-Python stdlib TrueType/OpenType `cmap` table parser (formats 4 & 12)."""
    data = font_path.read_bytes()
    if len(data) < 12:
        raise ValueError(f"Font file too small: {font_path}")
    # Support TTC collection header (ttcf) by selecting font 0 offset
    base_off = 0
    if data[:4] == b"ttcf":
        if len(data) < 16:
            raise ValueError(f"Corrupt TTC header: {font_path}")
        num_fonts = struct.unpack_from(">I", data, 8)[0]
        if num_fonts < 1:
            raise ValueError(f"Empty TTC font collection: {font_path}")
        base_off = struct.unpack_from(">I", data, 12)[0]

    num_tables = struct.unpack_from(">H", data, base_off + 4)[0]
    cmap_offset = None
    for i in range(num_tables):
        rec_off = base_off + 12 + i * 16
        tag, _, tbl_off, _ = struct.unpack_from(">4sIII", data, rec_off)
        if tag == b"cmap":
            cmap_offset = tbl_off
            break
    if cmap_offset is None:
        raise ValueError(f"Font {font_path} contains no cmap table")

    _, num_sub = struct.unpack_from(">HH", data, cmap_offset)
    cps: set[int] = set()
    for i in range(num_sub):
        _, _, sub_rel = struct.unpack_from(">HHI", data, cmap_offset + 4 + i * 8)
        sub_off = cmap_offset + sub_rel
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt == 4:
            seg_count_x2 = struct.unpack_from(">H", data, sub_off + 6)[0]
            seg_count = seg_count_x2 // 2
            end_off = sub_off + 14
            start_off = end_off + seg_count_x2 + 2
            delta_off = start_off + seg_count_x2
            range_off = delta_off + seg_count_x2
            for s_idx in range(seg_count):
                end_c = struct.unpack_from(">H", data, end_off + 2 * s_idx)[0]
                start_c = struct.unpack_from(">H", data, start_off + 2 * s_idx)[0]
                id_delta = struct.unpack_from(">h", data, delta_off + 2 * s_idx)[0]
                id_roff = struct.unpack_from(">H", data, range_off + 2 * s_idx)[0]
                if start_c == 0xFFFF and end_c == 0xFFFF:
                    continue
                if id_roff == 0:
                    for cp in range(start_c, end_c + 1):
                        if (cp + id_delta) & 0xFFFF:
                            cps.add(cp)
                else:
                    cur_ro_pos = range_off + 2 * s_idx
                    for cp in range(start_c, end_c + 1):
                        glyph_addr = cur_ro_pos + id_roff + 2 * (cp - start_c)
                        if glyph_addr + 2 <= len(data):
                            gid = struct.unpack_from(">H", data, glyph_addr)[0]
                            if gid != 0 and ((gid + id_delta) & 0xFFFF) != 0:
                                cps.add(cp)
        elif fmt == 12:
            n_groups = struct.unpack_from(">I", data, sub_off + 12)[0]
            grp_off = sub_off + 16
            for g_idx in range(n_groups):
                start_c, end_c, start_gid = struct.unpack_from(">III", data, grp_off + 12 * g_idx)
                for cp in range(start_c, end_c + 1):
                    if (start_gid + (cp - start_c)) != 0:
                        cps.add(cp)
    return cps


def _parse_ts_sec(ts: str) -> float:
    s = ts.strip().replace(",", ".")
    parts = s.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60.0 + float(parts[1])
    return float(parts[0])


def _validate_single_subtitle_fallback(sub_path: Path, font_cps: set[int] | None) -> list[str]:
    issues: list[str] = []
    raw = sub_path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        issues.append(f"{sub_path.name}: 含 UTF-8 BOM")
    txt = raw.decode("utf-8", errors="replace")
    ext = sub_path.suffix.lower()

    cues: list[tuple[float, float, str]] = []
    if ext in (".srt", ".vtt"):
        blocks = re.split(r"\r?\n\r?\n+", txt.strip())
        for blk in blocks:
            lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
            if not lines or lines[0].upper().startswith("WEBVTT"):
                continue
            arrow_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
            if arrow_idx is None:
                continue
            left, right = lines[arrow_idx].split("-->", 1)
            t0 = _parse_ts_sec(left.split()[0])
            t1 = _parse_ts_sec(right.split()[0])
            body = "\n".join(lines[arrow_idx + 1 :])
            cues.append((t0, t1, body))
    elif ext == ".ass":
        for ln in txt.splitlines():
            if ln.startswith("Dialogue:"):
                fields = ln[len("Dialogue:") :].split(",", 9)
                if len(fields) == 10:
                    t0 = _parse_ts_sec(fields[1])
                    t1 = _parse_ts_sec(fields[2])
                    clean_body = re.sub(r"\{[^}]*\}", "", fields[9]).replace("\\N", "\n").replace("\\n", "\n")
                    cues.append((t0, t1, clean_body))
    else:
        issues.append(f"{sub_path.name}: 不支持的字幕扩展名 {ext}")
        return issues

    if not cues:
        issues.append(f"{sub_path.name}: 未解析到有效字幕条目")
        return issues

    prev_end = -1.0
    for idx, (t0, t1, body) in enumerate(cues, 1):
        dur = t1 - t0
        if dur < (20.0 / 24.0) - 1e-3 or dur > 7.0 + 1e-3:
            issues.append(f"{sub_path.name}#{idx}: 时长 {dur:.3f}s 超出 [0.833s, 7.0s] (8.8)")
        if prev_end >= 0 and (t0 - prev_end) < (2.0 / 24.0) - 1e-3:
            issues.append(f"{sub_path.name}#{idx}: 与前条间隔 {(t0 - prev_end):.3f}s < 2 帧 (8.8)")
        prev_end = t1

        for line in body.splitlines():
            clean = line.strip()
            if not clean:
                continue
            has_cjk_ko = any(
                (0x4E00 <= ord(ch) <= 0x9FFF) or (0xAC00 <= ord(ch) <= 0xD7A3) or (0x3040 <= ord(ch) <= 0x30FF)
                for ch in clean
            )
            limit = 16 if has_cjk_ko else 42
            if len(clean) > limit:
                issues.append(f"{sub_path.name}#{idx}: 行宽 {len(clean)} > {limit} ({clean!r})")
            if font_cps is not None:
                missing_ch = sorted({ch for ch in clean if not ch.isspace() and ord(ch) not in font_cps})
                if missing_ch:
                    issues.append(f"{sub_path.name}#{idx}: missing_glyphs 字体缺字 {missing_ch}")
    return issues


# ---------------------------------------------------------------------------
# Visible AI Label Corner Badge Renderer & Geometry Detector (GB 45438-2025)
# ---------------------------------------------------------------------------


def render_ai_label_png(
    out_png: Path,
    width: int = 1920,
    height: int = 1080,
    text: str = "AI 生成",
) -> dict[str, int]:
    """Render straight-alpha RGBA PNG corner label `'AI 生成'` with glyph height `>= 5%` short edge (`>=54 px`)."""
    short_edge = min(width, height)
    min_h = math.ceil(0.05 * short_edge)
    target_glyph_h = max(min_h + 6, int(round(0.058 * short_edge)))

    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    glyph_bbox_h = 0

    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-not-found]

        font_path = None
        for cand in (
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
        ):
            if os.path.isfile(cand):
                font_path = cand
                break

        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if font_path is not None:
            # Binary/step up font point size until rendered ink height >= target_glyph_h
            pt = target_glyph_h
            font = ImageFont.truetype(font_path, pt)
            for _ in range(16):
                bb = draw.textbbox((0, 0), text, font=font)
                if (bb[3] - bb[1]) >= target_glyph_h:
                    break
                pt += 3
                font = ImageFont.truetype(font_path, pt)
        else:
            font = ImageFont.load_default()

        bb = draw.textbbox((0, 0), text, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        margin_x = max(36, int(round(width * 0.03)))
        margin_y = max(36, int(round(height * 0.04)))
        x0 = width - tw - margin_x
        y0 = height - th - margin_y
        # Subtle dark backing + crisp bright text for unambiguous visibility & geometry check
        pad = 10
        draw.rectangle([x0 - pad, y0 - pad, x0 + tw + pad, y0 + th + pad], fill=(12, 12, 12, 170))
        draw.text((x0 - bb[0], y0 - bb[1]), text, font=font, fill=(250, 250, 250, 248))
        rgba = np.asarray(img, dtype=np.uint8)
        alpha_ys = np.where(np.max(rgba[..., 3], axis=1) > 180)[0]
        glyph_bbox_h = int(alpha_ys[-1] - alpha_ys[0] + 1) if len(alpha_ys) else th
    except Exception:
        # Vector stroke fallback guaranteeing >= target_glyph_h height
        th = target_glyph_h
        tw = int(th * 2.8)
        x0 = width - tw - 48
        y0 = height - th - 48
        rgba[y0 - 8 : y0 + th + 8, x0 - 8 : x0 + tw + 8] = (12, 12, 12, 170)
        canvas = np.zeros((th + 16, tw + 16), dtype=np.uint8)
        cv2.putText(canvas, "AI", (8, th + 2), cv2.FONT_HERSHEY_SIMPLEX, th / 28.0, 255, 3, cv2.LINE_AA)
        ys = np.where(np.max(canvas, axis=1) > 128)[0]
        if len(ys) == 0 or (ys[-1] - ys[0] + 1) < min_h:
            canvas[4 : 4 + target_glyph_h, 8 : 8 + tw - 16] = 255
        sub = rgba[y0 - 8 : y0 + th + 8, x0 - 8 : x0 + tw + 8]
        sub[canvas > 64] = (250, 250, 250, 248)
        glyph_bbox_h = target_glyph_h

    safe_out_png = _assert_safe_lmv_path(out_png, is_dir=False, label="out_png")
    _assert_not_immutable_delivered_master(safe_out_png, None)
    safe_out_png.parent.mkdir(parents=True, exist_ok=True)
    bgra = np.stack([rgba[..., 2], rgba[..., 1], rgba[..., 0], rgba[..., 3]], axis=-1)
    ok, png = cv2.imencode(".png", bgra)  # imwrite cannot open a path with Chinese in it, and says nothing
    if not ok:
        raise RuntimeError(f"PNG encode failed: {safe_out_png}")
    safe_out_png.write_bytes(png.tobytes())
    return {"min_required_px": min_h, "rendered_height_px": glyph_bbox_h}


def _measure_corner_ai_label_geometry(
    mp4_path: Path,
    width: int,
    height: int,
    total_frames: int,
    clean_ref_path: Path | None = None,
) -> dict[str, Any]:
    """Verify visible corner AI disclosure label (`height >= 5% short edge`, `>= 48 frames` head & tail)."""
    min_h_px = math.ceil(0.05 * min(width, height))
    min_frames = 48
    if total_frames < min_frames:
        return {
            "ok": False,
            "min_height_px_required": min_h_px,
            "min_frames_required": min_frames,
            "head_frames": 0,
            "tail_frames": 0,
            "measured_height_px": 0,
            "reason": f"视频总帧数 {total_frames} < {min_frames}（不足 GB 45438-2025 规定的 2 秒 48 帧）",
        }

    # Inspect corner ROIs (top-left, top-right, bottom-left, bottom-right: 32% W x 22% H)
    cw = max(128, int(round(width * 0.32)))
    ch = max(96, int(round(height * 0.22)))
    corners = [
        ("bottom_right", width - cw, height - ch),
        ("top_right", width - cw, 0),
        ("bottom_left", 0, height - ch),
        ("top_left", 0, 0),
    ]

    def _read_luma_span(media: Path, start_f: int, count_f: int) -> np.ndarray:
        env = job_proc.temp_env(ROOT)
        vf = f"select='between(n\\,{start_f}\\,{start_f + count_f - 1})',setpts=N/(24*TB),scale={width}:{height}:flags=lanczos"
        r = sp.run(
            [
                str(FFMPEG_BIN),
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(media),
                "-map",
                "0:v:0",
                "-vf",
                vf,
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-",
            ],
            capture_output=True,
            env=env,
        )
        if r.returncode != 0:
            raise RuntimeError(f"Failed decoding corner frames from {media}")
        arr = np.frombuffer(r.stdout, dtype=np.uint8)
        n = len(arr) // (width * height)
        return arr[: n * width * height].reshape((n, height, width))

    check_len = min(total_frames, 52)
    head_y = _read_luma_span(mp4_path, 0, check_len)
    tail_start = max(0, total_frames - check_len)
    tail_y = _read_luma_span(mp4_path, tail_start, total_frames - tail_start)

    head_ref = _read_luma_span(clean_ref_path, 0, check_len) if (clean_ref_path and clean_ref_path.is_file()) else None
    tail_ref = (
        _read_luma_span(clean_ref_path, tail_start, total_frames - tail_start)
        if (clean_ref_path and clean_ref_path.is_file())
        else None
    )

    def _eval_window(win_y: np.ndarray, ref_y: np.ndarray | None) -> tuple[int, int, str]:
        best_frames = 0
        best_h = 0
        best_corner = ""
        for cname, x0, y0 in corners:
            roi = win_y[:, y0 : y0 + ch, x0 : x0 + cw].astype(np.int16)
            if ref_y is not None and len(ref_y) == len(win_y):
                r_roi = ref_y[:, y0 : y0 + ch, x0 : x0 + cw].astype(np.int16)
                fg_mask = np.abs(roi - r_roi) >= 18
                # Extract bright glyph strokes inside changed region when backing plate is semi-transparent
                bright_stroke = (roi - r_roi) >= 28
                heights = []
                for fi in range(len(roi)):
                    m_f = bright_stroke[fi] if np.count_nonzero(bright_stroke[fi]) >= 40 else fg_mask[fi]
                    ys = np.where(np.count_nonzero(m_f, axis=1) >= 2)[0]
                    heights.append(int(ys[-1] - ys[0] + 1) if len(ys) else 0)
            else:
                # Static high-contrast glyph strokes persistent across frames in corner ROI
                med_roi = np.median(roi, axis=0)
                gx = cv2.Sobel(med_roi.astype(np.float32), cv2.CV_32F, 1, 0, ksize=3)
                gy = cv2.Sobel(med_roi.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3)
                grad_persistent = np.hypot(gx, gy) >= 75.0
                heights = []
                if np.count_nonzero(grad_persistent) >= 45:
                    for fi in range(len(roi)):
                        f_roi = roi[fi].astype(np.float32)
                        fg = np.hypot(
                            cv2.Sobel(f_roi, cv2.CV_32F, 1, 0, ksize=3),
                            cv2.Sobel(f_roi, cv2.CV_32F, 0, 1, ksize=3),
                        ) >= 70.0
                        overlap = fg & grad_persistent
                        ys = np.where(np.count_nonzero(overlap, axis=1) >= 2)[0]
                        heights.append(int(ys[-1] - ys[0] + 1) if len(ys) else 0)
                else:
                    heights = [0] * len(roi)

            qualifying = [h for h in heights if h >= min_h_px]
            if len(qualifying) > best_frames or (len(qualifying) == best_frames and max(heights, default=0) > best_h):
                best_frames = len(qualifying)
                best_h = int(np.median(qualifying)) if qualifying else max(heights, default=0)
                best_corner = cname
        return best_frames, best_h, best_corner

    h_frames, h_px, h_corner = _eval_window(head_y, head_ref)
    t_frames, t_px, t_corner = _eval_window(tail_y, tail_ref)
    meas_h = min(h_px, t_px) if (h_px and t_px) else max(h_px, t_px)
    ok = (h_frames >= min_frames) and (t_frames >= min_frames) and (h_px >= min_h_px) and (t_px >= min_h_px)
    reason = (
        "OK"
        if ok
        else (
            f"片头/片尾可见 AI 标识不足标准: head={h_frames}f/{h_px}px, tail={t_frames}f/{t_px}px "
            f"(要求 >= {min_frames}f 且字高 >= {min_h_px}px; GB 45438-2025 5.4)"
        )
    )
    return {
        "ok": ok,
        "min_height_px_required": min_h_px,
        "min_frames_required": min_frames,
        "head_frames": h_frames,
        "head_height_px": h_px,
        "head_corner": h_corner,
        "tail_frames": t_frames,
        "tail_height_px": t_px,
        "tail_corner": t_corner,
        "measured_height_px": meas_h,
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# License & Attribution Lineage Audit (Section 12.4 & 11.10)
# ---------------------------------------------------------------------------


def _load_license_catalogs() -> tuple[dict[str, Any], dict[str, Any]]:
    reg_assets: dict[str, Any] = {}
    if REGISTRY_PATH.is_file():
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        reg_assets = dict(reg.get("assets", {}))
    lic_data: dict[str, Any] = {}
    if LICENSES_DATA_PATH.is_file():
        lic_data = json.loads(LICENSES_DATA_PATH.read_text(encoding="utf-8"))
    return reg_assets, lic_data


def verify_credits_completeness(
    credits_path: Path | None,
    *,
    require_release_ok: bool = True,
    only: Collection[str] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """`only`: the fingerprints of what the film is made of. A row about something else says nothing about this film."""
    if credits_path is None or not credits_path.is_file():
        return True, [], {"count": 0}  # nothing borrowed; a borrowed thing that is written nowhere is stopped by its unknown origin
    try:
        data = json.loads(credits_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return False, [f"credits.json JSON 解析失败: {exc}"], {"count": 0}

    assets = data.get("assets") if isinstance(data, Mapping) else None
    if not isinstance(assets, list):
        return False, ["credits.json 缺少 'assets' 数组"], {"count": 0}

    errors: list[str] = []
    for idx, item in enumerate(assets):
        if not isinstance(item, Mapping):
            errors.append(f"credits.json assets[{idx}] 不是对象")
            continue
        if only is not None and item.get("sha256") and str(item["sha256"]).lower() not in only:
            continue
        label = str(item.get("id") or item.get("title") or f"assets[{idx}]")
        for req_k in ("title", "author", "license", "release_ok"):
            if not str(item.get(req_k, "")).strip():
                errors.append(f"credits.json {label} 缺少必填字段 {req_k!r}")
        if not any(str(item.get(k) or "").strip() for k in ("source_url", "source")):
            errors.append(f"credits.json {label} 没写从哪来：source_url 写网址；没有网址的写 source，谁做的（云端做的写明哪家、传了什么、凭他哪句话）")
        rel_ok = str(item.get("release_ok", "")).strip()
        if require_release_ok and rel_ok != "可":
            errors.append(f"credits.json {label} release_ok={rel_ok!r} != '可' (12.4)")
        lic_str = str(item.get("license", "")).upper()
        needs_attr = bool(item.get("attribution_required")) or ("CC-BY" in lic_str or "CC BY" in lic_str)
        if needs_attr:
            attr_txt = str(item.get("attribution_text") or item.get("attribution") or "").strip()
            if not attr_txt:
                errors.append(f"credits.json {label} ({item.get('license')}) 缺少必填署名文本 attribution_text")
    return len(errors) == 0, errors, {"count": len(assets)}


def audit_release_lineage_and_compliance(
    *,
    project_dir: Path | None,
    master_sha256: str | None,
    model_keys: Sequence[str] | None,
    credits_path: Path | None,
    compliance_path: Path | None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Enforce Section 12.4 (`release_ok == '可'` across all models/assets) & Section 11.10 (`region_ok`, etc.)."""
    errors: list[str] = []
    reg_assets, lic_data = _load_license_catalogs()
    lic_reg = lic_data.get("registry_assets", {}) if isinstance(lic_data, Mapping) else {}
    sha_to_reg_key = {str(v.get("sha256", "")).lower(): k for k, v in reg_assets.items() if isinstance(v, Mapping)}

    checked_models: dict[str, str] = {}

    def _check_model_key(mkey: str) -> None:
        mk = str(mkey).strip()
        if not mk:
            return
        r_entry = reg_assets.get(mk)
        l_entry = lic_reg.get(mk) if isinstance(lic_reg, Mapping) else None
        if r_entry is None and l_entry is None:
            errors.append(f"release_lineage: 模型/资产键 {mk!r} 未在 registry.json / licenses.json 登记")
            checked_models[mk] = "未登记"
            return
        rel_r = str((r_entry or {}).get("release_ok", "可"))
        rel_l = str((l_entry or {}).get("release_ok", rel_r))
        role_r = str((r_entry or {}).get("role", "production"))
        eff_rel = rel_r if rel_r != "可" else rel_l
        checked_models[mk] = eff_rel
        if eff_rel != "可":
            errors.append(f"release_lineage: 模型/资产 {mk!r} release_ok={eff_rel!r} != '可' (Section 12.4)")
        if role_r != "production":
            errors.append(f"release_lineage: 模型/资产 {mk!r} role={role_r!r} != 'production'")

    for mk in model_keys or ():
        _check_model_key(mk)

    # Walk state.db artifact lineage if available
    if project_dir is not None and master_sha256 is not None and (project_dir / "state.db").is_file():
        rights.look_again(project_dir, [master_sha256], "release")
        lineage = state_db.inspect_lineage(project_dir, master_sha256)
        all_shas = [master_sha256] + list(lineage.get("ancestors", []))
        conn = state_db.connect(project_dir, init_schema=False)
        try:
            for s_sha in all_shas:
                if s_sha in sha_to_reg_key:
                    _check_model_key(sha_to_reg_key[s_sha])
                row = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (s_sha,)).fetchone()
                if row is None:
                    errors.append(f"release_lineage: 未登记祖先哈希 {s_sha[:16]}")
                    continue
                if str(row["license_tier"]) != "release":
                    errors.append(f"release_lineage: {reel.name(row)} 是片子只给他自己看的时候登记的，不能放进公开版。照原来的命令重新出一次")
                try:
                    meta = json.loads(row["metadata_json"] or "{}")
                except ValueError:
                    meta = {}
                if isinstance(meta, Mapping):
                    for mk in meta.get("model_keys", ()) or ():
                        _check_model_key(str(mk))
                    models_field = meta.get("models")
                    if isinstance(models_field, Mapping):
                        for mk, mv in models_field.items():
                            if mk in reg_assets:
                                _check_model_key(mk)
                            else:
                                rel_v = mv.get("release_ok") if isinstance(mv, Mapping) else mv
                                checked_models[str(mk)] = str(rel_v)
                                if rel_v != "可":
                                    errors.append(f"release_lineage: 模型 {mk!r} release_ok={rel_v!r} != '可'")
                    elif isinstance(models_field, list):
                        for mk in models_field:
                            if isinstance(mk, str):
                                _check_model_key(mk)
        finally:
            conn.close()

    made_of = rights.in_film(project_dir, master_sha256) if project_dir is not None and master_sha256 is not None and (project_dir / "state.db").is_file() else None
    c_ok, c_errs, c_det = verify_credits_completeness(credits_path, require_release_ok=True, only=made_of)
    if not c_ok:
        errors.extend(c_errs)
    if project_dir is not None:
        errors += [f"{g.him}（{g.you}）" for g in rights.gaps(project_dir, None, compliance_path, 'release') if g.you not in "；".join(c_errs)]
    else:
        errors += [f"{g.him}（{g.you}）" for g in rights.maker(None, compliance_path)] if compliance_path is not None else []
    comp_det = fm.recall(compliance_path) if compliance_path is not None else {}

    return len(errors) == 0, errors, {"checked_models": checked_models, "credits": c_det, "compliance": comp_det}


# ---------------------------------------------------------------------------
# All 10 Section 11.8 Read-Only Delivery Checks
# ---------------------------------------------------------------------------


def _verify_easyocr_release_weights(easyocr_dir: Path) -> tuple[bool, str]:
    """Verify local EasyOCR weights in `<LMV>\\var\\cache\\easyocr` are registered for `release` tier."""
    if not easyocr_dir.is_dir():
        return False, f"本机 {easyocr_dir} 目录不存在（如实报 '未检查'）"
    weight_files = sorted(
        p
        for p in easyocr_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in (".pth", ".pt", ".onnx", ".safetensors", ".bin")
    )
    if not weight_files:
        return (
            False,
            f"本机 {easyocr_dir} 无离线 EasyOCR 权重文件（已禁用联网下载 download_enabled=False，如实报 '未检查'）",
        )

    reg_assets, lic_data = _load_license_catalogs()
    lic_reg = lic_data.get("registry_assets", {}) if isinstance(lic_data, Mapping) else {}
    sha_to_key_entry: dict[str, tuple[str, Mapping[str, Any]]] = {
        str(v.get("sha256", "")).strip().lower(): (str(k), v)
        for k, v in reg_assets.items()
        if isinstance(v, Mapping) and str(v.get("sha256", "")).strip()
    }
    for wf in weight_files:
        wf_sha = state_db.sha256_file(wf)
        hit = sha_to_key_entry.get(wf_sha)
        if hit is None:
            return (
                False,
                f"EasyOCR 本地权重 {wf.name} ({wf_sha[:16]}) 未在 registry.json 登记（release 模式拒载未登记权重，如实报 '未检查'）",
            )
        r_key, r_entry = hit
        l_entry = lic_reg.get(r_key) if isinstance(lic_reg, Mapping) else None
        rel_r = str(r_entry.get("release_ok", "不可")).strip()
        rel_l = str((l_entry or {}).get("release_ok", rel_r)).strip()
        role_r = str(r_entry.get("role", "")).strip()
        if rel_r != "可" or rel_l != "可":
            return (
                False,
                f"EasyOCR 权重 {r_key} ({wf.name}) release_ok!='可'（release 模式拒载非商用权重，如实报 '未检查'）",
            )
        if role_r != "production":
            return (
                False,
                f"EasyOCR 权重 {r_key} ({wf.name}) role={role_r!r}!='production'（release 模式拒载，如实报 '未检查'）",
            )
    return True, "OK"


def run_checks_11_8(
    mp4_path: str | os.PathLike[str],
    *,
    master_wav: str | os.PathLike[str],
    project_dir: str | os.PathLike[str] | None = None,
    edit_json: str | os.PathLike[str] | None = None,
    archive_master: str | os.PathLike[str] | None = None,
    clean_master: str | os.PathLike[str] | None = None,
    subtitle_files: Sequence[str | os.PathLike[str]] | None = None,
    subtitle_font: str | os.PathLike[str] | None = None,
    credits_json: str | os.PathLike[str] | None = None,
    license_tier: str | None = None,
    tail_frames: int | None = None,
) -> dict[str, Any]:
    """Run all 10 Section 11.8 read-only checks on `<mp4_path>`. Never modifies any file or DB."""
    os.environ.update(job_proc.temp_env(ROOT))
    p_dir = _assert_safe_lmv_path(project_dir, is_dir=True, label="--project") if project_dir is not None else None
    for raw_in, in_lbl in ((mp4_path, "--check"), (master_wav, "--master-wav")):
        in_s = str(raw_in).strip()
        in_drv = os.path.splitdrive(os.path.abspath(in_s))[0].upper()
        if in_s[:2].upper() in site_policy.NO_READ_DRIVES or in_drv in site_policy.NO_READ_DRIVES:
            raise ValueError(f"严禁访问受保护盘符 {in_drv or in_s[:2].upper()} ({in_lbl}): {raw_in} (Hard Rule 19)")
    target = Path(mp4_path).resolve()
    wav = Path(master_wav).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Missing target video file: {target}")
    if not wav.is_file():
        raise FileNotFoundError(f"Missing master WAV file: {wav}")
    if license_tier is not None and license_tier not in state_db.LICENSE_TIERS:
        raise ValueError(f"Invalid license_tier={license_tier!r}")
    db_tier: str | None = None
    if p_dir is not None and (p_dir / "state.db").is_file():
        pm = state_db.get_project_meta(p_dir)
        if pm is not None:
            db_tier = str(pm["license_tier"])
    # Always take the stricter tier: 'release' in state.db overrides caller 'internal'
    if "release" in (license_tier, db_tier):
        eff_tier = "release"
    else:
        eff_tier = license_tier or db_tier or "internal"
    if eff_tier not in state_db.LICENSE_TIERS:
        raise ValueError(f"Invalid license_tier={eff_tier!r}")

    edit_data: dict[str, Any] | None = None
    ej_p: Path | None = None
    if edit_json is not None:
        ej_p = Path(edit_json).resolve()
        if ej_p.is_file():
            edit_data = json.loads(ej_p.read_text(encoding="utf-8-sig"))
    elif p_dir is not None and (made_edit := edit_of(p_dir, state_db.sha256_file(target))):
        ej_p = made_edit
        edit_data = json.loads(made_edit.read_text(encoding="utf-8-sig"))

    eff_tail = int(tail_frames) if tail_frames is not None else int((edit_data or {}).get("tail_frames", 0))

    # Probe master WAV
    wav_info = _ffprobe(["-show_streams", "-show_format"], wav)
    wav_a = [s for s in wav_info.get("streams", []) if s.get("codec_type") == "audio"]
    if len(wav_a) != 1:
        raise ValueError(f"Master WAV {wav} must have 1 audio stream")
    wav_sr = int(wav_a[0].get("sample_rate", 0))
    wav_samples = int(wav_a[0].get("duration_ts") or round(float(wav_a[0].get("duration", 0.0)) * max(wav_sr, 1)))
    expected_frames = fm.song_frames(wav_samples) + eff_tail

    # Probe target MP4 streams, format tags & per-frame timestamps/pict_types
    probe_main = _ffprobe(["-count_frames", "-show_streams", "-show_format"], target)
    v_streams = [s for s in probe_main.get("streams", []) if s.get("codec_type") == "video"]
    a_streams = [s for s in probe_main.get("streams", []) if s.get("codec_type") == "audio"]
    if len(v_streams) != 1:
        raise ValueError(f"Target {target} must have exactly 1 video stream, found {len(v_streams)}")
    vs = v_streams[0]
    W = int(vs["width"])
    H = int(vs["height"])

    frame_probe = _ffprobe(
        ["-select_streams", "v:0", "-show_entries", "frame=best_effort_timestamp_time,pict_type,key_frame"],
        target,
    )
    frame_rows = frame_probe.get("frames", [])
    actual_frames = int(vs.get("nb_read_frames") or len(frame_rows))

    checks: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Check 1: encode_spec
    # ------------------------------------------------------------------
    c1_issues: list[str] = []
    codec_name = str(vs.get("codec_name", ""))
    profile = str(vs.get("profile", ""))
    level = int(vs.get("level", -1))
    pix_fmt = str(vs.get("pix_fmt", ""))
    r_fps = Fraction(str(vs.get("r_frame_rate", "0/1")))
    avg_fps = Fraction(str(vs.get("avg_frame_rate", "0/1")))

    if codec_name != "h264":
        c1_issues.append(f"codec_name={codec_name!r} != 'h264'")
    if profile.lower() != "high":
        c1_issues.append(f"profile={profile!r} != 'High'")
    if level != 41:
        c1_issues.append(f"level={level} != 41 (4.1)")
    if pix_fmt != "yuv420p":
        c1_issues.append(f"pix_fmt={pix_fmt!r} != 'yuv420p'")
    if r_fps != Fraction(24, 1) or avg_fps != Fraction(24, 1):
        c1_issues.append(f"非恒定 24 fps (r={r_fps}, avg={avg_fps})")
    if actual_frames != expected_frames:
        c1_issues.append(
            f"total_frames={actual_frames} != ceil({wav_samples}/2000)+{eff_tail}={expected_frames}"
        )
    if edit_data is not None and int(edit_data.get("total_frames", expected_frames)) != actual_frames:
        c1_issues.append(f"total_frames={actual_frames} 与 edit.json ({edit_data.get('total_frames')}) 不一致")

    # CFR per-frame PTS, GOP <= 12 & consecutive B-frames <= 2
    max_pts_jitter_ms = 0.0
    max_gop = 0
    cur_gop = 0
    max_b_run = 0
    cur_b_run = 0
    for idx, fr in enumerate(frame_rows):
        ts_raw = fr.get("best_effort_timestamp_time")
        if ts_raw is not None:
            jitter_ms = abs(float(ts_raw) - (idx / 24.0)) * 1000.0
            max_pts_jitter_ms = max(max_pts_jitter_ms, jitter_ms)
        kf = int(fr.get("key_frame", 0))
        pt = str(fr.get("pict_type", "")).rstrip("?")
        if kf == 1 or pt == "I":
            max_gop = max(max_gop, cur_gop)
            cur_gop = 1
        else:
            cur_gop += 1
            max_gop = max(max_gop, cur_gop)
        if pt == "B":
            cur_b_run += 1
            max_b_run = max(max_b_run, cur_b_run)
        else:
            cur_b_run = 0

    if max_pts_jitter_ms > 2.5:
        c1_issues.append(f"PTS 抖动 {max_pts_jitter_ms:.2f} ms > 2.5 ms（非严格 CFR 24fps）")
    if max_gop > 12:
        c1_issues.append(f"最大 GOP 长度 {max_gop} > 12")
    if max_b_run > 2:
        c1_issues.append(f"最大连续 B 帧数 {max_b_run} > 2")

    atoms = parse_mp4_top_level_atoms(target)
    moov_off = next((a["offset"] for a in atoms if a["type"] == "moov"), None)
    mdat_off = next((a["offset"] for a in atoms if a["type"] == "mdat"), None)
    faststart_ok = (moov_off is not None) and (mdat_off is not None) and (moov_off < mdat_off)
    if not faststart_ok:
        c1_issues.append(f"faststart 检查失败: moov_offset={moov_off}, mdat_offset={mdat_off}")

    if eff_tier == "internal":
        low_stem = target.stem.lower()
        if not low_stem.endswith("_internal"):
            c1_issues.append(f"internal 项目交付文件名必须以 '_internal.mp4' 结尾 ({target.name})")
        for bad_tok in FORBIDDEN_INTERNAL_PLATFORM_TOKENS:
            if bad_tok in low_stem:
                c1_issues.append(f"internal 项目文件名禁止包含公开平台标识 {bad_tok!r} ({target.name})")

    checks["encode_spec"] = {
        "index": 1,
        "status": "通过" if not c1_issues else "拦截",
        "codec": codec_name,
        "profile": profile,
        "level": level,
        "pix_fmt": pix_fmt,
        "fps": str(avg_fps),
        "total_frames": actual_frames,
        "expected_frames": expected_frames,
        "max_gop": max_gop,
        "max_b_frames": max_b_run,
        "max_pts_jitter_ms": round(max_pts_jitter_ms, 4),
        "faststart_moov_before_mdat": faststart_ok,
        "moov_offset": moov_off,
        "mdat_offset": mdat_off,
        "issues": c1_issues,
    }

    # ------------------------------------------------------------------
    # Decode native YUV420P planes once for Check 2 (dark clip) & Check 5 (black/freeze/flash/jump)
    # ------------------------------------------------------------------
    env = job_proc.temp_env(ROOT)
    y_plane_bytes = W * H
    uv_plane_bytes = (W // 2) * (H // 2)
    yuv_frame_bytes = y_plane_bytes + 2 * uv_plane_bytes

    sub_black_ratio_max = 0.0
    frame_mean_y: list[float] = []
    frame_p99_y: list[float] = []
    frame_p05_y: list[float] = []
    frame_diff_mean: list[float] = []
    local_flash_flags: list[int] = []  # +1 bright jump >=25% area, -1 dark drop >=25% area, 0 none
    red_flash_flags: list[int] = []

    prev_y_small: np.ndarray | None = None
    prev_red_sat_small: np.ndarray | None = None

    proc_v = sp.Popen(
        [
            str(FFMPEG_BIN),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(target),
            "-map",
            "0:v:0",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-",
        ],
        stdout=sp.PIPE,
        stderr=sp.PIPE,
        env=env,
    )
    assert proc_v.stdout is not None and proc_v.stderr is not None
    try:
        while True:
            buf = proc_v.stdout.read(yuv_frame_bytes)
            if not buf or len(buf) < yuv_frame_bytes:
                break
            y_full = np.frombuffer(buf, dtype=np.uint8, count=y_plane_bytes).reshape((H, W))
            u_half = np.frombuffer(buf, dtype=np.uint8, offset=y_plane_bytes, count=uv_plane_bytes).reshape(
                (H // 2, W // 2)
            )
            v_half = np.frombuffer(
                buf, dtype=np.uint8, offset=y_plane_bytes + uv_plane_bytes, count=uv_plane_bytes
            ).reshape((H // 2, W // 2))

            sub_black_ratio = float(np.count_nonzero(y_full < 16)) / float(y_plane_bytes)
            sub_black_ratio_max = max(sub_black_ratio_max, sub_black_ratio)

            # Subsample 4x4 for fast percentile & flash geometry stats
            y_sub = y_full[::4, ::4].astype(np.float32)
            u_sub = u_half[::2, ::2].astype(np.float32)
            v_sub = v_half[::2, ::2].astype(np.float32)

            frame_mean_y.append(float(np.mean(y_sub)))
            frame_p99_y.append(float(np.percentile(y_sub, 99)))
            frame_p05_y.append(float(np.percentile(y_sub, 5)))

            # Approximate BT.709 RGB on subsampled grid for saturated red flash check (R/(R+G+B) >= 0.8)
            yn = np.maximum((y_sub - 16.0) / 219.0, 0.0)
            cbn = (u_sub - 128.0) / 224.0
            crn = (v_sub - 128.0) / 224.0
            rn = np.clip(yn + 1.5748 * crn, 0.0, 1.0)
            gn = np.clip(yn - 0.187324 * cbn - 0.468124 * crn, 0.0, 1.0)
            bn = np.clip(yn + 1.8556 * cbn, 0.0, 1.0)
            rgb_sum = rn + gn + bn + 1e-6
            red_sat = np.where((rn / rgb_sum) >= 0.8, rn * 255.0, 0.0)

            if prev_y_small is not None and prev_red_sat_small is not None:
                dy = y_sub - prev_y_small
                frame_diff_mean.append(float(np.mean(np.abs(dy))))
                up_frac = float(np.mean(dy >= 35.0))
                dn_frac = float(np.mean(dy <= -35.0))
                if up_frac >= 0.25:
                    local_flash_flags.append(1)
                elif dn_frac >= 0.25:
                    local_flash_flags.append(-1)
                else:
                    local_flash_flags.append(0)

                dr = red_sat - prev_red_sat_small
                if float(np.mean(dr >= 30.0)) >= 0.20:
                    red_flash_flags.append(1)
                elif float(np.mean(dr <= -30.0)) >= 0.20:
                    red_flash_flags.append(-1)
                else:
                    red_flash_flags.append(0)

            prev_y_small = y_sub
            prev_red_sat_small = red_sat
        proc_v.stderr.read()
    finally:
        proc_v.stdout.close()
        proc_v.stderr.close()
        proc_v.wait()

    # ------------------------------------------------------------------
    # Check 2: color_tags
    # ------------------------------------------------------------------
    c2_issues: list[str] = []
    cp = str(vs.get("color_primaries", "unknown"))
    ct = str(vs.get("color_transfer", "unknown"))
    cs = str(vs.get("color_space", "unknown"))
    cr = str(vs.get("color_range", "unknown"))
    if cp != "bt709" or ct != "bt709" or cs != "bt709" or cr != "tv":
        c2_issues.append(f"BT.709 标签不全: primaries={cp}, trc={ct}, space={cs}, range={cr} (需全为 bt709 + tv)")
    if sub_black_ratio_max > 0.002:
        c2_issues.append(f"暗部越界 (<16 TV 码值像素占比 {sub_black_ratio_max * 100:.2f}% > 0.2%)")

    checks["color_tags"] = {
        "index": 2,
        "status": "通过" if not c2_issues else "拦截",
        "color_primaries": cp,
        "color_transfer": ct,
        "color_space": cs,
        "color_range": cr,
        "max_sub_black_ratio": round(sub_black_ratio_max, 6),
        "min_p05_luma_tv8": round(min(frame_p05_y) if frame_p05_y else 0.0, 2),
        "issues": c2_issues,
    }

    # ------------------------------------------------------------------
    # Check 3: audio_master_sync
    # ------------------------------------------------------------------
    c3_issues: list[str] = []
    if len(a_streams) != 1:
        c3_issues.append(f"音频流数量异常: {len(a_streams)} != 1")
        xcorr_full = {"lag_samples": 0.0, "lag_ms": 999.0, "peak_correlation": 0.0}
        drift_ms = 999.0
        a_sr, a_ch, a_codec = 0, 0, ""
    else:
        as0 = a_streams[0]
        a_sr = int(as0.get("sample_rate", 0))
        a_ch = int(as0.get("channels", 0))
        a_codec = str(as0.get("codec_name", ""))
        if a_sr != 48000 or a_ch != 2:
            c3_issues.append(f"音频规格非 48 kHz 立体声: {a_sr} Hz, {a_ch} ch")
        ref_pcm = _decode_mono_f32(wav, 48000)
        tgt_pcm = _decode_mono_f32(target, 48000)
        xcorr_full = _fft_xcorr_window(ref_pcm, tgt_pcm, 48000, max_lag_s=0.5)
        if abs(xcorr_full["lag_ms"]) > 1.0:
            c3_issues.append(f"波形互相关偏移 {xcorr_full['lag_ms']:.4f} ms > 1.0 ms (Section 11.8 #3)")
        if xcorr_full["peak_correlation"] < 0.85:
            c3_issues.append(f"波形互相关峰值 {xcorr_full['peak_correlation']:.4f} < 0.85（成片音轨与母带不匹配）")

        # Check head vs tail drift when duration >= 4 seconds
        m_len = min(len(ref_pcm), len(tgt_pcm))
        if m_len >= 4 * 48000:
            win = 2 * 48000
            xc_head = _fft_xcorr_window(ref_pcm[:win], tgt_pcm[:win], 48000, max_lag_s=0.25)
            xc_tail = _fft_xcorr_window(ref_pcm[m_len - win : m_len], tgt_pcm[m_len - win : m_len], 48000, max_lag_s=0.25)
            drift_ms = abs(xc_tail["lag_ms"] - xc_head["lag_ms"])
            if drift_ms > 1.0:
                c3_issues.append(f"首尾音频漂移 {drift_ms:.4f} ms > 1.0 ms")
        else:
            drift_ms = 0.0

    checks["audio_master_sync"] = {
        "index": 3,
        "status": "通过" if not c3_issues else "拦截",
        "codec": a_codec,
        "sample_rate": a_sr,
        "channels": a_ch,
        "lag_samples": xcorr_full["lag_samples"],
        "lag_ms": xcorr_full["lag_ms"],
        "peak_correlation": xcorr_full["peak_correlation"],
        "drift_ms": round(drift_ms, 4),
        "issues": c3_issues,
    }

    # ------------------------------------------------------------------
    # Check 4: loudness_true_peak (decoded AAC ebur128)
    # ------------------------------------------------------------------
    c4_issues: list[str] = []
    advisories_c4: list[str] = []
    try:
        mp4_loud = measure_ebur128(target)
        wav_loud = measure_ebur128(wav)
        if math.isfinite(mp4_loud["integrated_lufs"]) and math.isfinite(wav_loud["integrated_lufs"]):
            lufs_diff = abs(mp4_loud["integrated_lufs"] - wav_loud["integrated_lufs"])
            if lufs_diff > 1.0:
                c4_issues.append(
                    f"成片响度 ({mp4_loud['integrated_lufs']:.2f} LUFS) 与母带 ({wav_loud['integrated_lufs']:.2f} LUFS) "
                    f"偏差 {lufs_diff:.2f} LU > 1.0 LU（母带被改动）"
                )
        else:
            lufs_diff = 0.0
        if math.isfinite(mp4_loud["true_peak_dbtp"]) and mp4_loud["true_peak_dbtp"] > -1.0:
            advisories_c4.append(
                f"AAC 解码真峰值 {mp4_loud['true_peak_dbtp']:.2f} dBTP > -1.0 dBTP（按硬规则 15 只测不改，报用户知悉）"
            )
    except RuntimeError as exc:
        c4_issues.append(str(exc))
        mp4_loud = {"integrated_lufs": float("nan"), "true_peak_dbtp": float("nan")}
        wav_loud = {"integrated_lufs": float("nan"), "true_peak_dbtp": float("nan")}
        lufs_diff = float("nan")

    checks["loudness_true_peak"] = {
        "index": 4,
        "status": "通过" if not c4_issues else "拦截",
        "integrated_lufs": mp4_loud["integrated_lufs"],
        "true_peak_dbtp": mp4_loud["true_peak_dbtp"],
        "master_integrated_lufs": wav_loud["integrated_lufs"],
        "master_true_peak_dbtp": wav_loud["true_peak_dbtp"],
        "delta_lufs": round(lufs_diff, 3) if math.isfinite(lufs_diff) else None,
        "advisories": advisories_c4,
        "issues": c4_issues,
    }

    # ------------------------------------------------------------------
    # Check 5: black_freeze_flash_jump
    # ------------------------------------------------------------------
    c5_issues: list[str] = []
    # Black the edit list asks for is no fault, and neither is that it stands still
    meant_black = fm.black_on_purpose(edit_data or {}) | set(range(max(0, len(frame_p99_y) - eff_tail), len(frame_p99_y)))
    black_frames = [i for i in range(len(frame_p99_y)) if frame_p99_y[i] <= 20.0 and i not in meant_black]

    # Frozen spans: >= 6 consecutive frames with mean |dY| < 0.05
    frozen_spans: list[tuple[int, int]] = []
    run_start: int | None = None
    for idx, df in enumerate(frame_diff_mean):
        if df < 0.05 and idx not in meant_black:
            if run_start is None:
                run_start = idx
        else:
            if run_start is not None and (idx - run_start) >= 5:
                frozen_spans.append((run_start, idx))
            run_start = None
    if run_start is not None and (len(frame_diff_mean) - run_start) >= 5:
        frozen_spans.append((run_start, len(frame_diff_mean)))

    # Cut boundaries from edit.json (if provided) so legitimate hard cuts aren't miscounted as intra-shot jumps
    cut_transitions: set[int] = set()
    if edit_data is not None:
        for c in edit_data.get("clips", []):
            cf = int(c.get("out_frame", 0))
            if cf > 0:
                cut_transitions.add(cf - 1)  # diff index between frame cf-1 and cf

    luma_jumps = [
        idx + 1
        for idx in range(len(frame_mean_y) - 1)
        if idx not in cut_transitions and abs(frame_mean_y[idx + 1] - frame_mean_y[idx]) > 28.0
    ]

    # Flash safety: opposing transitions within rolling 24-frame (1s) window <= 2 flashes/s
    flash_events: list[int] = []
    last_pol = 0
    for idx in range(len(frame_mean_y) - 1):
        dm = frame_mean_y[idx + 1] - frame_mean_y[idx]
        pol = 0
        if dm >= 25.0 or (idx < len(local_flash_flags) and local_flash_flags[idx] == 1):
            pol = 1
        elif dm <= -25.0 or (idx < len(local_flash_flags) and local_flash_flags[idx] == -1):
            pol = -1
        elif idx < len(red_flash_flags) and red_flash_flags[idx] != 0:
            pol = red_flash_flags[idx]
        if pol != 0:
            if last_pol != 0 and pol != last_pol:
                flash_events.append(idx + 1)
            last_pol = pol

    max_flashes_1s = 0
    for f_ev in flash_events:
        in_win = sum(1 for other in flash_events if f_ev <= other < f_ev + 24)
        max_flashes_1s = max(max_flashes_1s, in_win)

    if black_frames:
        c5_issues.append(f"检测到意外全黑帧 ({len(black_frames)} 帧): {black_frames[:10]}")
    if frozen_spans:
        c5_issues.append(f"检测到连续冻结死帧区间: {frozen_spans[:5]}")
    if max_flashes_1s > 2:
        c5_issues.append(f"1 秒窗口内闪光次数 {max_flashes_1s} > 2 次安全上限 (11.6 #6)")

    checks["black_freeze_flash_jump"] = {
        "index": 5,
        "status": "通过" if not c5_issues else "拦截",
        "black_frames": black_frames,
        "frozen_spans": frozen_spans,
        "max_flashes_per_sec": max_flashes_1s,
        "single_frame_luma_jumps_advisory": luma_jumps,
        "flash_note": "逐帧闪光预筛（未送检正式机构，不称 '通过 Harding 测试'）",
        "issues": c5_issues,
    }

    # ------------------------------------------------------------------
    # Check 6: clean_master_ocr (NEVER lies '通过' when EasyOCR missing!)
    # ------------------------------------------------------------------
    clean_p = Path(clean_master).resolve() if clean_master is not None else None
    if clean_p is None or not clean_p.is_file():
        checks["clean_master_ocr"] = {
            "index": 6,
            "status": "未检查",
            "engine": "easyocr",
            "reason": "未提供 clean_master 干净母版文件（如实报 '未检查'）",
            "detected_texts": [],
        }
    else:
        easyocr_dir = _assert_safe_lmv_path(EASYOCR_CACHE_DIR, is_dir=True, label="easyocr_cache")
        easyocr_user_net_dir = _assert_safe_lmv_path(
            EASYOCR_USER_NETWORK_DIR, is_dir=True, label="easyocr_user_network"
        )
        os.environ["EASYOCR_MODULE_PATH"] = str(easyocr_dir)

        try:
            import easyocr  # type: ignore[import-not-found]
        except ImportError:
            easyocr = None

        if easyocr is None:
            checks["clean_master_ocr"] = {
                "index": 6,
                "status": "未检查",
                "engine": "easyocr",
                "model_storage_directory": str(easyocr_dir),
                "user_network_directory": str(easyocr_user_net_dir),
                "download_enabled": False,
                "reason": "本机未安装 EasyOCR（按硬规则 22 如实报 '未检查'，绝不伪报 '通过'）",
                "detected_texts": [],
            }
        else:
            easyocr_dir.mkdir(parents=True, exist_ok=True)
            easyocr_user_net_dir.mkdir(parents=True, exist_ok=True)
            ocr_allowed = True
            ocr_skip_reason = ""
            if eff_tier == "release":
                ocr_allowed, ocr_skip_reason = _verify_easyocr_release_weights(easyocr_dir)

            if not ocr_allowed:
                checks["clean_master_ocr"] = {
                    "index": 6,
                    "status": "未检查",
                    "engine": "easyocr",
                    "model_storage_directory": str(easyocr_dir),
                    "user_network_directory": str(easyocr_user_net_dir),
                    "download_enabled": False,
                    "reason": ocr_skip_reason,
                    "detected_texts": [],
                }
            else:
                reader = None
                try:
                    reader = easyocr.Reader(
                        ["ch_sim", "en", "ko"],
                        gpu=False,
                        model_storage_directory=str(easyocr_dir),
                        user_network_directory=str(easyocr_user_net_dir),
                        download_enabled=False,
                        verbose=False,
                    )
                except Exception as exc:
                    reader = None
                    ocr_skip_reason = (
                        f"本机 {easyocr_dir} 缺少离线 EasyOCR 权重且已禁用联网下载 "
                        f"(download_enabled=False，按硬规则 22 如实报 '未检查'): {type(exc).__name__}: {exc}"
                    )

                if reader is None:
                    checks["clean_master_ocr"] = {
                        "index": 6,
                        "status": "未检查",
                        "engine": "easyocr",
                        "model_storage_directory": str(easyocr_dir),
                        "user_network_directory": str(easyocr_user_net_dir),
                        "download_enabled": False,
                        "reason": ocr_skip_reason,
                        "detected_texts": [],
                    }
                else:
                    sample_step = max(1, actual_frames // 8)
                    sample_idxs = sorted(set(list(range(0, actual_frames, sample_step)) + [max(0, actual_frames - 1)]))
                    sel_expr = "+".join(f"eq(n\\,{i})" for i in sample_idxs)
                    r_ocr = sp.run(
                        [
                            str(FFMPEG_BIN),
                            "-nostdin",
                            "-v",
                            "error",
                            "-i",
                            str(clean_p),
                            "-vf",
                            f"select='{sel_expr}',scale=960:540",
                            "-fps_mode",
                            "passthrough",
                            "-f",
                            "rawvideo",
                            "-pix_fmt",
                            "bgr24",
                            "-",
                        ],
                        capture_output=True,
                        env=env,
                    )
                    fb_ocr = 960 * 540 * 3
                    n_got = (len(r_ocr.stdout) // fb_ocr) if r_ocr.returncode == 0 else 0
                    if r_ocr.returncode != 0 or n_got <= 0:
                        err_ocr = r_ocr.stderr.decode("utf-8", errors="replace").strip()[:300]
                        checks["clean_master_ocr"] = {
                            "index": 6,
                            "status": "拦截",
                            "engine": "easyocr",
                            "model_storage_directory": str(easyocr_dir),
                            "user_network_directory": str(easyocr_user_net_dir),
                            "download_enabled": False,
                            "decoded_frames": n_got,
                            "reason": f"clean_master 抽帧解码失败或解出 0 帧 (rc={r_ocr.returncode}, frames={n_got}): {err_ocr}",
                            "issues": [f"clean_master 抽帧解码失败或帧数为 0 (rc={r_ocr.returncode}, decoded_frames={n_got})"],
                            "detected_texts": [],
                        }
                    else:
                        hits: list[dict[str, Any]] = []
                        for k_i in range(n_got):
                            img_bgr = np.frombuffer(
                                r_ocr.stdout, dtype=np.uint8, offset=k_i * fb_ocr, count=fb_ocr
                            ).reshape((540, 960, 3))
                            for bbox, text_s, conf in reader.readtext(img_bgr):
                                if str(text_s).strip() and float(conf) >= 0.35:
                                    hits.append(
                                        {
                                            "frame": sample_idxs[min(k_i, len(sample_idxs) - 1)],
                                            "text": text_s,
                                            "conf": float(conf),
                                        }
                                    )
                        checks["clean_master_ocr"] = {
                            "index": 6,
                            "status": "拦截" if hits else "通过",
                            "engine": "easyocr",
                            "model_storage_directory": str(easyocr_dir),
                            "user_network_directory": str(easyocr_user_net_dir),
                            "download_enabled": False,
                            "decoded_frames": n_got,
                            "detected_texts": hits,
                        }

    # ------------------------------------------------------------------
    # Check 7: platform_vmaf (accident detector vs archive master)
    # ------------------------------------------------------------------
    arch_p = Path(archive_master).resolve() if archive_master is not None else None
    if arch_p is None or not arch_p.is_file():
        checks["platform_vmaf"] = {
            "index": 7,
            "status": "未检查",
            "metric": None,
            "reason": "未提供存档母版 (--archive-master)，无法做编码事故比对",
        }
    else:
        r_vmaf = sp.run(
            [
                str(FFMPEG_BIN),
                "-nostdin",
                "-hide_banner",
                "-i",
                str(target),
                "-i",
                str(arch_p),
                "-lavfi",
                f"[0:v]setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,format=yuv420p[dist];"
                f"[1:v]setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,format=yuv420p[ref];"
                "[dist][ref]libvmaf=n_threads=4",
                "-f",
                "null",
                "NUL",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        m_vmaf = re.search(r"VMAF score:\s*([\d\.]+)", r_vmaf.stderr)
        if r_vmaf.returncode == 0 and m_vmaf:
            vmaf_val = float(m_vmaf.group(1))
            ok_v = vmaf_val >= 85.0
            checks["platform_vmaf"] = {
                "index": 7,
                "status": "通过" if ok_v else "拦截",
                "metric": "VMAF",
                "vmaf": round(vmaf_val, 4),
                "issues": [] if ok_v else [f"VMAF={vmaf_val:.2f} < 85.0（疑似编码事故）"],
            }
        else:
            # Honest PSNR + SSIM fallback if libvmaf unavailable
            r_ps = sp.run(
                [
                    str(FFMPEG_BIN),
                    "-nostdin",
                    "-hide_banner",
                    "-i",
                    str(target),
                    "-i",
                    str(arch_p),
                    "-lavfi",
                    f"[0:v]setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,format=yuv420p[d1];"
                    f"[1:v]setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,format=yuv420p[r1];"
                    "[d1]split[d_p][d_s];[r1]split[r_p][r_s];"
                    "[d_p][r_p]psnr;[d_s][r_s]ssim",
                    "-f",
                    "null",
                    "NUL",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            m_psnr = re.search(r"average:([\d\.]+|inf)", r_ps.stderr)
            m_ssim = re.search(r"All:([\d\.]+)", r_ps.stderr)
            psnr_v = float(m_psnr.group(1)) if m_psnr else 0.0
            ssim_v = float(m_ssim.group(1)) if m_ssim else 0.0
            ok_ps = psnr_v >= 32.0 and ssim_v >= 0.92
            checks["platform_vmaf"] = {
                "index": 7,
                "status": "通过" if ok_ps else "拦截",
                "metric": "PSNR_SSIM_FALLBACK (libvmaf unavailable)",
                "psnr_db": psnr_v,
                "ssim": ssim_v,
                "issues": [] if ok_ps else [f"PSNR={psnr_v:.2f} dB / SSIM={ssim_v:.4f} 异常偏低"],
            }

    # ------------------------------------------------------------------
    # Check 8: subtitles_check (delegates to subs.py hook + Section 8.8)
    # ------------------------------------------------------------------
    sub_list = [Path(s).resolve() for s in (subtitle_files or ())]
    if not sub_list:
        checks["subtitles_check"] = {
            "index": 8,
            "status": "未检查",
            "reason": "未提供字幕文件 (--subs)",
            "issues": [],
        }
    else:
        c8_issues: list[str] = []
        font_cps: set[int] | None = None
        if subtitle_font is not None:
            fp_font = Path(subtitle_font).resolve()
            if not fp_font.is_file():
                c8_issues.append(f"字幕字体文件不存在: {fp_font}")
            else:
                font_cps = parse_ttf_cmap_codepoints(fp_font)

        subs_mod = None
        if (TOOLS_DIR / "subs.py").is_file():
            try:
                import subs as subs_mod  # type: ignore[import-not-found]
            except Exception:
                subs_mod = None

        used_subs_hook = False
        for sp_item in sub_list:
            if not sp_item.is_file():
                c8_issues.append(f"字幕文件不存在: {sp_item}")
                continue
            hook_handled = False
            if subs_mod is not None:
                for fn_name in ("validate_subtitle_file", "validate_file", "check_subtitle_file"):
                    fn = getattr(subs_mod, fn_name, None)
                    if callable(fn):
                        try:
                            res_h = fn(sp_item, font_path=subtitle_font) if subtitle_font else fn(sp_item)
                            used_subs_hook = True
                            hook_handled = True
                            if isinstance(res_h, Mapping) and not res_h.get("ok", True):
                                if "violations" in res_h and isinstance(res_h["violations"], list):
                                    c8_issues.extend(
                                        f"{sp_item.name}: {v.get('code')} (cue {v.get('cue_index')}): {v.get('detail')}"
                                        if isinstance(v, Mapping)
                                        else str(v)
                                        for v in res_h["violations"]
                                    )
                                else:
                                    c8_issues.extend(str(e) for e in res_h.get("errors", res_h.get("issues", [res_h])))
                            elif res_h is False:
                                c8_issues.append(f"subs.{fn_name} 判定不通过: {sp_item.name}")
                            break
                        except TypeError:
                            continue
            if not hook_handled:
                c8_issues.extend(_validate_single_subtitle_fallback(sp_item, font_cps))

        checks["subtitles_check"] = {
            "index": 8,
            "status": "通过" if not c8_issues else "拦截",
            "files": [str(p) for p in sub_list],
            "via_subs_py": used_subs_hook,
            "issues": c8_issues,
        }

    # ------------------------------------------------------------------
    # Check 9: ai_label_credits ('不适用' on internal; full GB 45438-2025 + credits on release)
    # ------------------------------------------------------------------
    aigc_ok, aigc_obj, aigc_msg = _extract_aigc_tag(probe_main.get("format", {}).get("tags"))
    if eff_tier == "internal":
        checks["ai_label_credits"] = {
            "index": 9,
            "status": "不适用",
            "license_tier": "internal",
            "aigc_tag_present": aigc_ok,
            "aigc": aigc_obj,
            "reason": "internal 自看项目不出公开平台版（Section 11.8：第 9 条记 '不适用'）",
        }
    else:
        c9_issues: list[str] = []
        if not aigc_ok:
            c9_issues.append(aigc_msg)
        geom_res = _measure_corner_ai_label_geometry(target, W, H, actual_frames, clean_ref_path=clean_p or arch_p)
        if not geom_res["ok"]:
            c9_issues.append(geom_res["reason"])

        cred_p = (
            Path(credits_json).resolve()
            if credits_json is not None
            else ((p_dir / "credits.json") if p_dir is not None else None)
        )
        source_p = clean_p or arch_p
        made_of = rights.in_film(p_dir, state_db.sha256_file(source_p)) if p_dir is not None and source_p is not None and source_p.is_file() and (p_dir / "state.db").is_file() else None
        cr_ok, cr_errs, cr_det = verify_credits_completeness(cred_p, require_release_ok=True, only=made_of)
        if not cr_ok:
            c9_issues.extend(cr_errs)

        checks["ai_label_credits"] = {
            "index": 9,
            "status": "通过" if not c9_issues else "拦截",
            "license_tier": "release",
            "aigc_tag_ok": aigc_ok,
            "aigc": aigc_obj,
            "ai_label_geometry": geom_res,
            "credits": cr_det,
            "issues": c9_issues,
        }

    # ------------------------------------------------------------------
    # Check 10: human_full_speed_watch (reads state.db; reports '未看' unless explicitly recorded!)
    # ------------------------------------------------------------------
    watched = False
    watched_source: str | None = None
    if p_dir is not None and (p_dir / "state.db").is_file():
        target_sha = state_db.sha256_file(target)
        arch_sha = state_db.sha256_file(arch_p) if (arch_p is not None and arch_p.is_file()) else None
        conn = state_db.connect(p_dir, init_schema=False)
        try:
            for cand_sha, label in ((target_sha, "mp4"), (arch_sha, "archive_master")):
                if not cand_sha:
                    continue
                row = conn.execute(
                    "SELECT full_speed_watched, recorded_by FROM version_states "
                    "WHERE file_sha256 = ? ORDER BY id DESC LIMIT 1;",
                    (cand_sha,),
                ).fetchone()
                if (
                    row is not None
                    and int(row["full_speed_watched"]) == 1
                    and str(row["recorded_by"]).strip().lower() not in ("auto", "machine", "l0", "qc_auto")
                ):
                    watched = True
                    watched_source = label
                    break
        finally:
            conn.close()

    checks["human_full_speed_watch"] = {
        "index": 10,
        "status": "通过" if watched else "未看",
        "full_speed_watched": watched,
        "recorded_on": watched_source,
    }

    hard_blocked = [k for k, v in checks.items() if v["status"] == "拦截"]
    all_ten_passed = all(
        (v["status"] == "通过") or (eff_tier == "internal" and k == "ai_label_credits" and v["status"] == "不适用")
        for k, v in checks.items()
    )

    return {
        "target": str(target),
        "master_wav": str(wav),
        "license_tier": eff_tier,
        "edit_json": str(ej_p) if edit_data is not None else None,
        "all_ten_passed": all_ten_passed,
        "hard_blocked": hard_blocked,
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# Appendix A16 Encoder & Start/End Dual-Gated Delivery Pipeline
# ---------------------------------------------------------------------------


def _atomic_publish_no_overwrite(tmp_path: Path, dst_path: Path) -> None:
    """Atomically publish `tmp_path -> dst_path` WITHOUT `MOVEFILE_REPLACE_EXISTING` (exFAT & NTFS safe, zero TOCTOU)."""
    _MOVEFILE_WRITE_THROUGH = 0x00000008
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.MoveFileExW.argtypes = [_wintypes.LPCWSTR, _wintypes.LPCWSTR, _wintypes.DWORD]
    k32.MoveFileExW.restype = _wintypes.BOOL
    ok = bool(k32.MoveFileExW(str(tmp_path), str(dst_path), _MOVEFILE_WRITE_THROUGH))
    if not ok:
        err_code = ctypes.get_last_error()
        # WinError 80 (ERROR_FILE_EXISTS) or 183 (ERROR_ALREADY_EXISTS) or 5 (ERROR_ACCESS_DENIED)
        if err_code in (80, 183, 5) or dst_path.exists():
            raise PermissionError(
                f"交付母版与成片只读，原子发布拒绝覆盖已存在目标文件 (WinError={err_code}): {dst_path} (Hard Rule 19)"
            )
        raise ctypes.WinError(err_code, f"MoveFileExW failed publishing {tmp_path} -> {dst_path}")


def _reject_if_preview_watermarked(project_dir: Path | None, master_path: Path, master_sha: str) -> None:
    """Unconditionally refuse any preview-watermarked rough cut (`is_preview_watermark`)."""
    if project_dir is not None and (project_dir / "state.db").is_file():
        art = state_db.get_artifact(project_dir, master_sha)
        if art is not None:
            if str(art.get("kind", "")).lower() in ("preview", "preview_master", "rough_cut"):
                raise PermissionError(
                    f"E_PREVIEW_WATERMARK_REJECTED: 严禁交付粗剪预览文件 {master_path.name} (kind={art['kind']!r})"
                )
            try:
                meta = json.loads(art.get("metadata_json") or "{}")
            except ValueError:
                meta = {}
            if isinstance(meta, Mapping) and (
                bool(meta.get("is_preview_watermark")) or str(meta.get("mode", "")).lower() == "preview"
            ):
                raise PermissionError(
                    f"E_PREVIEW_WATERMARK_REJECTED: 严禁交付带 '粗剪，未验收' 水印的预览片 ({master_path.name})"
                )


def _encode(cmd: Sequence[str], env: Mapping[str, str], listen: Callable[[], bool | str]) -> None:
    """Run the encoder and listen to him all the while: it takes minutes, and a word of his must not wait until the file is out."""
    with tempfile.TemporaryFile(dir=env["TEMP"]) as told:
        run = sp.Popen(cmd, stdin=sp.DEVNULL, stdout=told, stderr=told, env=env)
        try:
            while run.poll() is None:
                time.sleep(0.2)
                if (why := listen()) is not True:
                    raise RuntimeError(f"没有压完，也没有留下文件：{why}")
        finally:
            if run.poll() is None:
                run.kill()
            run.wait()
        told.seek(0)
        if run.returncode:
            raise RuntimeError(f"压缩出错：{told.read().decode('utf-8', 'replace').strip()[:500]}")


def encode_platform_mp4(
    master_mov: Path,
    out_mp4: Path,
    *,
    aigc_json: str,
    max_gb: float | None = None,
    burn_ai_label: bool = False,
    listen: Callable[[], bool | str] = lambda: True,
) -> dict[str, Any]:
    """Encode Appendix A16 H.264 High L4.1 MP4 (`setparams` BT.709, AAC 384k, `faststart`, `AIGC` tag)."""
    info = _ffprobe(["-count_frames", "-show_streams", "-show_format"], master_mov)
    v_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    a_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if len(v_streams) != 1 or len(a_streams) != 1:
        raise ValueError(f"Master MOV {master_mov} must contain 1 video and 1 audio stream")
    vs = v_streams[0]
    W, H = int(vs["width"]), int(vs["height"])
    total_frames = int(vs.get("nb_read_frames") or vs.get("nb_frames") or 0)
    if total_frames <= 0:
        dur_s = float(vs.get("duration") or info.get("format", {}).get("duration") or 1.0)
        total_frames = max(1, int(round(dur_s * 24.0)))
    duration_sec = total_frames / 24.0

    safe_out_mp4 = _assert_safe_lmv_path(out_mp4, is_dir=False, label="out_mp4")
    _assert_not_immutable_delivered_master(safe_out_mp4, None)
    out_mp4 = safe_out_mp4
    env = job_proc.temp_env(ROOT)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    label_png: Path | None = None
    label_info: dict[str, int] | None = None
    pass_dir: Path | None = None

    try:
        setparams_tail = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,format=yuv420p"
        input_args: list[str] = ["-i", str(master_mov)]
        filter_args: list[str]

        if burn_ai_label:
            tmp_dir = Path(env["TEMP"])
            label_png = tmp_dir / f"ai_label_{os.getpid()}_{int(time.time() * 1000)}.png"
            label_info = render_ai_label_png(label_png, width=W, height=H, text="AI 生成")
            tail_start = max(0, total_frames - 48)
            enable_expr = f"lt(n\\,48)+gte(n\\,{tail_start})"
            input_args.extend(["-loop", "1", "-r", "24", "-i", str(label_png)])
            fc = (
                f"[0:v]format=yuv444p10le[b];"
                f"[1:v]scale=out_color_matrix=bt709:out_range=tv,format=yuva444p10le[lbl];"
                f"[b][lbl]overlay=format=yuv444p10:alpha=straight:shortest=1:enable='{enable_expr}',"
                f"{setparams_tail}[v]"
            )
            filter_args = ["-filter_complex", fc, "-map", "[v]", "-map", "0:a:0"]
        else:
            filter_args = ["-map", "0:v:0", "-map", "0:a:0", "-vf", setparams_tail]

        common_v_args = [
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-level",
            "4.1",
            "-preset",
            "slow",
            "-maxrate",
            "35M",
            "-bufsize",
            "70M",
            "-bf",
            "2",
            "-g",
            "12",
            "-flags",
            "+cgop",
        ]
        audio_and_mux_args = [
            "-c:a",
            "aac",
            "-b:a",
            "384k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart+use_metadata_tags",
            "-metadata",
            f"AIGC={aigc_json}",
        ]

        bitrate_mbps: float | None = None
        if max_gb is not None:
            if max_gb <= 0:
                raise ValueError(f"--max-gb must be > 0, got {max_gb}")
            bitrate_mbps = min(30.0, (7760.0 * float(max_gb)) / max(duration_sec, 1.0 / 24.0) - 0.384)
            if bitrate_mbps <= 0.5:
                raise ValueError(
                    f"--max-gb={max_gb} 过小，时长 {duration_sec:.1f}s 无法分配合理视频码率 ({bitrate_mbps:.2f} Mbps)"
                )
            JOBS_DIR.mkdir(parents=True, exist_ok=True)
            pass_dir = JOBS_DIR / f"_deliver_pass_{os.getpid()}_{int(time.time() * 1000)}"
            pass_dir.mkdir(parents=True, exist_ok=True)
            passlog_prefix = str(pass_dir / "x264_2pass")
            bv_str = f"{bitrate_mbps:.3f}M"

            cmd_p1 = [
                str(FFMPEG_BIN),
                "-nostdin",
                "-v",
                "error",
                "-y",
                *input_args,
                *(
                    ["-filter_complex", filter_args[1], "-map", "[v]"]
                    if filter_args[0] == "-filter_complex"
                    else ["-map", "0:v:0", "-vf", setparams_tail]
                ),
                *common_v_args,
                "-b:v",
                bv_str,
                "-pass",
                "1",
                "-passlogfile",
                passlog_prefix,
                "-an",
                "-f",
                "null",
                "NUL",
            ]
            _encode(cmd_p1, env, listen)

            cmd_p2 = [
                str(FFMPEG_BIN),
                "-nostdin",
                "-v",
                "error",
                "-y",
                *input_args,
                *filter_args,
                *common_v_args,
                "-b:v",
                bv_str,
                "-pass",
                "2",
                "-passlogfile",
                passlog_prefix,
                *audio_and_mux_args,
                str(out_mp4),
            ]
            _encode(cmd_p2, env, listen)
        else:
            cmd_1p = [
                str(FFMPEG_BIN),
                "-nostdin",
                "-v",
                "error",
                "-y",
                *input_args,
                *filter_args,
                *common_v_args,
                "-crf",
                "14",
                *audio_and_mux_args,
                str(out_mp4),
            ]
            _encode(cmd_1p, env, listen)

        return {
            "mode": "2pass" if max_gb is not None else "crf14",
            "target_bitrate_mbps": round(bitrate_mbps, 3) if bitrate_mbps is not None else None,
            "burned_ai_label": burn_ai_label,
            "ai_label_render": label_info,
            "total_frames": total_frames,
            "size": [W, H],
        }
    finally:
        if label_png is not None and label_png.exists():
            try:
                label_png.unlink()
            except OSError:
                pass
        if pass_dir is not None and pass_dir.exists():
            shutil.rmtree(pass_dir, ignore_errors=True)


def _checks_map_for_state_gate(report_11_8: Mapping[str, Any], eff_tier: str) -> dict[str, Any]:
    """Build `checks_11_8` dict for `state_db.gate('master_to_deliver', ...)` without ever faking `'未检查'`/`'未看'`."""
    out: dict[str, Any] = {}
    for k, entry in report_11_8["checks"].items():
        st = entry["status"]
        # Spec 11.8: on internal projects check #9 ('ai_label_credits') is '不适用' and counts as passed!
        if eff_tier == "internal" and k == "ai_label_credits" and st == "不适用":
            out[k] = "通过"
        else:
            out[k] = st
    return out


def preflight(
    master_p: Path,
    wav_p: Path,
    p_dir: Path,
    *,
    eff_tier: str,
    ej_p: Path | None = None,
    clean_master: Any = None,
    subtitle_files: Any = None,
    subtitle_font: Any = None,
    cred_p: Path | None = None,
) -> dict[str, str]:
    """The checks that can already be known from the master itself. The master card shows them before the user watches; the encoder repeats them."""
    probe = run_checks_11_8(
        master_p,
        master_wav=wav_p,
        project_dir=p_dir,
        edit_json=ej_p,
        archive_master=None,
        clean_master=clean_master,
        subtitle_files=subtitle_files,
        subtitle_font=subtitle_font,
        credits_json=cred_p,
        license_tier=eff_tier,
    )
    return {k: probe["checks"][k]["status"] for k in (
        "audio_master_sync", "loudness_true_peak", "black_freeze_flash_jump", "clean_master_ocr", "subtitles_check", "human_full_speed_watch")}


CHECK_NAMES: dict[str, str] = {
    "encode_spec": "编码", "color_tags": "颜色标签", "audio_master_sync": "声音和母带对得上", "loudness_true_peak": "响度", "black_freeze_flash_jump": "黑场、定格、闪烁",
    "clean_master_ocr": "没有字的干净版里有没有残留的字", "platform_vmaf": "压缩后的画质", "subtitles_check": "字幕文件", "ai_label_credits": "“AI 生成”标识和署名表",
    "timeline": "时间线", "flash": "闪得太快", "graphics": "字和图形", "composite": "贴上去的东西的边缘",
}
PART_CODES = ("missing_layer_or_edit_file", "layer_or_edit_hash_mismatch", "missing_sequence_frame_file", "sequence_frame_hash_mismatch", "missing_edit_json")
HIS_YES: tuple[str, ...] = ("art_not_passed", "not_full_speed_watched", "missing_or_revoked_approval: 当前成片", "check_11_8_failed:human_full_speed_watch")


def made_from(p_dir: Path, master_sha: str) -> tuple[Path | None, Path | None]:
    """The edit list and the clean copy this master was rendered with. Masters from older tools: edit.json as it is now, no clean copy."""
    made = reel.meta(state_db.get_artifact(p_dir, master_sha))
    rows = [state_db.get_artifact(p_dir, made[k]) if made.get(k) else None for k in ("edit_sha256", "clean_master_sha256")]
    edit, clean = (reel.place(p_dir, r) if r else None for r in rows)
    edit = edit or p_dir / "edit.json"
    return edit if edit.is_file() else None, clean if clean is not None and clean.is_file() else None


def edit_of(p_dir: Path, sha: str) -> Path | None:
    """The edit list behind a master or behind a file delivered from one. edit.json itself may already hold the next version."""
    art = state_db.get_artifact(p_dir, sha)
    parents = json.loads(art["parent_sha256s_json"]) if art and art["kind"] == "delivery_mp4" else []
    return made_from(p_dir, parents[0] if parents else sha)[0]


def lost_parts(p_dir: Path, master_sha: str) -> list[str]:
    art = state_db.get_artifact(p_dir, master_sha)
    return [f"parts_lost: {text}" for text in (reel.parts_lost(p_dir, art) if art else [])]


NAMES_FILE = "片名_署名.txt"


def card_lines(project: Path, file: Path, tier: str) -> list[str]:
    """What the card of the master must tell him about the delivery: what it adds to the picture, and every permission it rests on.
    Nothing here is taken from a file alone: words of his are shown only when he really said them."""
    if tier != "release":
        return []
    out = ["给别人看的版本，交付时开头和结尾各 2 秒，右下角会加上“AI 生成”四个字。现在这条里没有"]
    out.append(f"歌，照你在①说的：{rights.song_text(project)}。记得不对就直接说")
    if named := rights.authors(project, state_db.sha256_file(file)) if file.is_file() else []:
        out.append(f"要署名的有 {len(named)} 条，交付时写进“{NAMES_FILE}”，发片子的时候贴进简介：{'；'.join(named)}")
    told = fm.recall(project / "compliance.json")
    if reply := str(told.get("license_reply_ref") or "").strip():
        out.append(f"视频模型能不能公开用，靠的是官方的书面回信：{reply}")
    elif said := rights.said(project, str(told.get("owner_quote") or "").strip()):
        when = words.utc(said["said_utc"]).astimezone()
        out.append(f"视频模型能不能公开用，靠的是你 {when:%m-%d %H:%M} 说的“{words.clean(said['text'])[:60]}”。官方的答复在 {told.get('official_reply_url')}，"
                   f"{told.get('official_reply_verified_date')} 核过；写着人和电脑都在准许的地区")
    return out


def start_gate(
    p_dir: Path,
    master_p: Path,
    wav_p: Path,
    *,
    eff_tier: str,
    edit_json: Path | None = None,
    clean_master: Path | None = None,
    subtitle_files: Any = None,
    subtitle_font: Any = None,
    cred_p: Path | None = None,
    comp_p: Path | None = None,
    model_keys: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Everything that can refuse a delivery before the encoder starts. The card of the master asks it too, with the same inputs,
    so that nothing is refused after the user watched the whole film. What only his yes can answer is in `reasons` like the rest."""
    master_sha = state_db.sha256_file(master_p)
    made_edit, made_clean = made_from(p_dir, master_sha)
    ej_p, clean = edit_json or made_edit, clean_master or made_clean
    cred_p = cred_p or (p_dir / "credits.json" if (p_dir / "credits.json").is_file() else None)
    comp_p = comp_p or (p_dir / "compliance.json" if (p_dir / "compliance.json").is_file() else None)
    reasons: list[str] = []
    if eff_tier == "release":
        reasons += [f"release: {e}" for e in audit_release_lineage_and_compliance(
            project_dir=p_dir, master_sha256=master_sha, model_keys=model_keys, credits_path=cred_p, compliance_path=comp_p)[1]]
    extra: dict[str, Any] = {}
    if ej_p is not None and ej_p.is_file():
        extra |= {"edit_json_path": str(ej_p), "edit_json_sha256": state_db.sha256_file(ej_p)}
    if model_keys:
        reg_assets, _ = _load_license_catalogs()
        extra["models"] = {mk: {"release_ok": str((reg_assets.get(mk) or {}).get("release_ok", "不可"))} for mk in model_keys}
    # The encoder's own results are not known yet; the rest is measured on the master, and what was not looked at is never called passed.
    checks: dict[str, Any] = {"encode_spec": "通过", "color_tags": "通过", "platform_vmaf": "通过"}
    checks |= preflight(master_p, wav_p, p_dir, eff_tier=eff_tier, ej_p=ej_p, clean_master=clean, subtitle_files=subtitle_files, subtitle_font=subtitle_font, cred_p=cred_p)
    checks["ai_label_credits"] = "通过" if eff_tier == "internal" or verify_credits_completeness(cred_p, require_release_ok=True, only=rights.in_film(p_dir, master_sha))[0] else "拦截"
    # An exception opens the gate for a check nobody made, not for one that failed: the encoder's own check at the end would stop there anyway.
    reasons += [f"check_11_8_failed:{k}={v!r}" for k, v in checks.items() if v == "拦截"]
    reasons += lost_parts(p_dir, master_sha)
    _, more, details = state_db.gate(
        "master_to_deliver", p_dir, file_path=master_p, file_sha256=master_sha, project_license_tier=eff_tier, extra_checks={**extra, "checks_11_8": checks})
    return {"reasons": list(dict.fromkeys([*reasons, *more])), "details": details, "checks": checks, "extra": extra, "edit": ej_p, "clean": clean, "credits": cred_p}


def plain(p_dir: Path, master_sha: str, reasons: Sequence[str], details: Mapping[str, Any]) -> str:
    """What the gate said, in sentences that name the file and the way out."""
    out: list[str] = []
    lost = any(r.startswith("parts_lost") for r in reasons)  # names the same files in better words
    for what, key in (("视频", "clip_results"), ("定妆", "still_or_cover_results")):
        for got in (details.get(key) or {}).values():
            if not got["ok"] and not (lost and any(r.startswith(("missing_file", "hash_mismatch")) for r in got["reasons"])):
                out.append(f"{got['shot']} 的{what}过不了交付前的检查，先跑 LMV.cmd next 看它停在哪（程序记的是：{'；'.join(got['reasons'])}）")
    failed, blank, licence, other = [], [], [], []
    for reason in reasons:
        code, _, rest = reason.partition(": ")
        check, _, value = code.partition(":")[2].partition("=")
        if code.startswith("referenced_"):
            continue
        if reason.startswith(HIS_YES):
            out.append("这条成片他还没有按正常速度看完、点头")
        elif code == "parts_lost":
            out.append(rest)
        elif code in PART_CODES and lost:
            continue
        elif code == "missing_version_state":
            out.append("这条成片出到一半断过，账本里没记全。用 LMV.cmd post --mode final 照原来的命令再出一次，名字不用换")
        elif code == "unknown_lineage":
            out.append(reel.unknown(p_dir, [master_sha]))
        elif code == "is_trial":
            out.append("片子里有试拍的东西。换掉再出一版")
        elif code in ("release", "license_tier"):
            licence.append(rest.removeprefix("release_lineage: "))
        elif check:
            (failed if any(bad in value for bad in ("拦截", "失败")) else blank).append(CHECK_NAMES.get(check, check))
        else:
            other.append(reason)
    if "字幕文件" in failed:
        failed.remove("字幕文件")
        out.append("字幕文件没过检查。改好字幕再交付一次，成片不用重看")
    out += [f"成片自己的检查没过：{'、'.join(dict.fromkeys(failed))}。改好再出一版"] if failed else []
    out += [f"这几项还没查，先查：{'、'.join(dict.fromkeys(blank))}"] if blank else []
    out += ["公开版的许可还没齐：" + "；".join(licence)] if licence else []
    out += ["过不了交付前的检查，程序记的是：" + "；".join(other)] if other else []
    return "。".join(dict.fromkeys(s for s in out if s))


def _book(p_dir: Path, told: Mapping[str, Any]) -> None:
    """The published file and the word “已交付” come into the ledger together or not at all."""
    out = Path(told["out"])
    if told["tier"] == "release" and (named := rights.authors(p_dir, told["master"])):  # who must be named goes with the film, or nobody will remember
        out.with_name(f"{out.stem}_署名.txt").write_text("\n".join(named) + "\n", "utf-8")
    with state_db.transaction(p_dir):
        state_db.register_artifact(
            p_dir, path=told["out"], kind="delivery_mp4", sha256=told["sha256"], is_trial=False, license_tier=told["tier"], parent_sha256s=[told["master"]],
            metadata={"license_tier": told["tier"], "encode": told["encode"], "checks_11_8": told["checks"]}, recorded_by="deliver.py")
        master = Path(told["master_file"])
        before = state_db.get_latest_version_state(p_dir, shot="MASTER", version=master.stem, file_sha256=told["master"])
        state_db.record_version_state(
            p_dir, shot="MASTER", version=before["version"] if before else master.stem, file_sha256=told["master"], file_path=master, delivery="已交付",
            hard_checks=told["checks"], recorded_by="deliver.py")


def _still(his: Callable[[], None]) -> None:
    try:
        his()
    except ValueError as exc:
        raise PermissionError(f"压好了，可是没有交付，也没有留下文件：{exc}") from exc


def unbooked(p_dir: Path) -> list[dict[str, Any]]:
    """Files that were published when the power went: the ledger was told what was about to be published, and not yet that it was."""
    if not state_db.has_table(p_dir, "policy"):
        return []
    told = {n["sha256"]: n for n in (json.loads(r["value"]) for r in fm.rows(p_dir, "SELECT value FROM policy WHERE key = 'delivery' ORDER BY id"))}
    return [n for sha, n in told.items() if state_db.get_artifact(p_dir, sha) is None and Path(n["out"]).is_file() and state_db.sha256_file(n["out"]) == sha]


def deliver_master(
    *,
    master_mov: str | os.PathLike[str],
    out_mp4: str | os.PathLike[str],
    master_wav: str | os.PathLike[str],
    project_dir: str | os.PathLike[str] | None = None,
    edit_json: str | os.PathLike[str] | None = None,
    clean_master: str | os.PathLike[str] | None = None,
    subtitle_files: Sequence[str | os.PathLike[str]] | None = None,
    subtitle_font: str | os.PathLike[str] | None = None,
    credits_json: str | os.PathLike[str] | None = None,
    compliance_json: str | os.PathLike[str] | None = None,
    model_keys: Sequence[str] | None = None,
    license_tier: str | None = None,
    producer: str = "LMV",
    produce_id: str | None = None,
    max_gb: float | None = None,
    post_encode_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Full dual-gated (`START` + `END`) delivery pipeline + post-encode 10-item Section 11.8 verification."""
    os.environ.update(job_proc.temp_env(ROOT))
    job_proc.system_resources(ROOT, enforce=True)

    p_dir = _assert_safe_lmv_path(project_dir, is_dir=True, label="--project") if project_dir is not None else None
    waiting = unbooked(p_dir) if p_dir is not None and (p_dir / "state.db").is_file() else []
    if not any(Path(n["out"]) == Path(out_mp4).resolve() and Path(master_mov).is_file() and state_db.sha256_file(master_mov) == n["master"] for n in waiting):
        _assert_not_immutable_delivered_master(Path(out_mp4).resolve(), p_dir, forbid_any_existing_delivery=True)
    out_p = _assert_safe_lmv_path(out_mp4, is_dir=False, label="--out")
    tmp_out = _assert_safe_lmv_path(
        out_p.parent / f"{out_p.stem}.tmp.{os.getpid()}{out_p.suffix}",
        is_dir=False,
        label="tmp_out",
    )

    for raw_in, in_lbl in ((master_mov, "--master"), (master_wav, "--master-wav")):
        in_s = str(raw_in).strip()
        in_drv = os.path.splitdrive(os.path.abspath(in_s))[0].upper()
        if in_s[:2].upper() in site_policy.NO_READ_DRIVES or in_drv in site_policy.NO_READ_DRIVES:
            raise ValueError(f"严禁访问受保护盘符 {in_drv or in_s[:2].upper()} ({in_lbl}): {raw_in} (Hard Rule 19)")

    master_p = Path(master_mov).resolve()
    wav_p = Path(master_wav).resolve()
    clean_opt_p = Path(clean_master).resolve() if clean_master is not None else None
    edit_opt_p = Path(edit_json).resolve() if edit_json is not None else None
    _assert_not_immutable_delivered_master(tmp_out, p_dir, forbid_any_existing_delivery=False)

    if not master_p.is_file():
        raise FileNotFoundError(f"Missing master MOV: {master_p}")
    if not wav_p.is_file():
        raise FileNotFoundError(f"Missing master WAV: {wav_p}")
    if out_p in {master_p, wav_p} or (clean_opt_p is not None and out_p == clean_opt_p):
        raise PermissionError("交付输出路径严禁覆盖输入母版或母带 (Hard Rule 19)")

    if p_dir is None or not (p_dir / "state.db").is_file():
        raise FileNotFoundError("正式交付必须指定包含 state.db 的 --project 目录以执行首尾放行门禁")

    master_sha = state_db.sha256_file(master_p)
    # 1. Unconditionally refuse watermarked preview files BEFORE anything else!
    _reject_if_preview_watermarked(p_dir, master_p, master_sha)

    listen: Callable[[], bool | str] = lambda: True

    def still_his() -> None:
        """Asked at the start and once more right before the file is published: he may have spoken in the minutes between."""

    if p_dir is not None and state_db.is_strict(p_dir):
        import book
        import flow
        begun = words.utc(fm.now())

        def still_his() -> None:
            flow.stop_unless(master_sha in flow.need(p_dir, "master").last("master").card.bind()["files"].values(), f"{master_p.name} 不是他点过头的那条成片")
            flow.stop_unless(not (said := book.unread_since(p_dir, begun)), f"压制的时候他说了“{said}”，这个对话里程序读不懂他的话。先回答他；他没有改主意，再交付一次")

        still_his()
        listen = flow.stop_heard(p_dir)
        # The card was made with the song's master and with what this film was rendered from; other inputs would be judged for the first time now.
        made, song = reel.meta(state_db.get_artifact(p_dir, master_sha)), json.loads((p_dir / "song.json").read_text(encoding="utf-8-sig"))
        for given, sha, option, what in (
            (wav_p, song["inputs"]["master"]["sha256"], "--master-wav", "歌曲表 song.json 里的母带"),
            (edit_opt_p, made.get("edit_sha256"), "--edit", "出这条成片用的剪辑表"),
            (clean_opt_p, made.get("clean_master_sha256"), "--clean-master", "和这条成片一起出的干净版"),
        ):
            flow.stop_unless(given is None or not sha or given.is_file() and state_db.sha256_file(given) == sha,
                             f"{option} 给的 {given} 不是{what}" + ("" if given is wav_p else f"。去掉 {option}，程序自己会找对的那份"))
    elif p_dir is not None:
        import flow
        made_of = [master_sha, *state_db.inspect_lineage(p_dir, master_sha)["ancestors"]]
        flow.stop_unless(not (jobs := flow.real_work(made_of)), f"测试区不能交付正式的视频：{'、'.join(jobs)}")

    for told in (n for n in waiting if n["master"] == master_sha):
        _book(p_dir, told)
        if Path(told["out"]) == out_p:  # published before the power went, and now written down: nothing is left to do
            return {"ok": True, "out": told["out"], "out_sha256": told["sha256"], "master": str(master_p), "master_sha256": master_sha, "license_tier": told["tier"],
                    "encode": told["encode"], "report_11_8": {"target": told["out"], "checks": {k: {"status": v} for k, v in told["checks"].items()}}}

    # 2. Resolve & enforce license_tier (Section 12.4)
    eff_tier = license_tier
    proj_id = p_dir.name if p_dir is not None else "LMV-SYNTH"
    if p_dir is not None:
        pm = state_db.get_project_meta(p_dir)
        if pm is not None:
            proj_id = str(pm["project_id"])
            db_tier = str(pm["license_tier"])
            if eff_tier is not None and eff_tier != db_tier:
                raise PermissionError(
                    f"请求的许可档 {eff_tier!r} 与项目 state.db 许可档 {db_tier!r} 不符 (Section 12.4)"
                )
            eff_tier = db_tier
    eff_tier = eff_tier or "internal"
    if eff_tier not in state_db.LICENSE_TIERS:
        raise ValueError(f"Invalid license_tier={eff_tier!r}")

    if eff_tier == "internal":
        low_stem = out_p.stem.lower()
        if not low_stem.endswith("_internal"):
            raise PermissionError(
                f"E_INTERNAL_NAMING: internal 项目只能导出 '*_internal.mp4' 自看文件，拒绝 {out_p.name} (12.4 #4)"
            )
        for bad_tok in FORBIDDEN_INTERNAL_PLATFORM_TOKENS:
            if bad_tok in low_stem:
                raise PermissionError(
                    f"E_INTERNAL_PLATFORM_TAG: internal 项目文件名严禁含公开平台标识 {bad_tok!r} ({out_p.name})"
                )

    # 3. START gate BEFORE encoding: the same questions the card of the master already asked
    start = start_gate(
        p_dir, master_p, wav_p, eff_tier=eff_tier, edit_json=edit_opt_p, clean_master=clean_opt_p, subtitle_files=subtitle_files, subtitle_font=subtitle_font,
        cred_p=Path(credits_json).resolve() if credits_json is not None else None,
        comp_p=Path(compliance_json).resolve() if compliance_json is not None else None,
        model_keys=model_keys,
    )
    if start["reasons"]:
        raise PermissionError("还不能交付：" + plain(p_dir, master_sha, start["reasons"], start["details"]))

    # 4. Encode Appendix A16 H.264 MP4 into temporary output file
    aigc_str = build_aigc_metadata_json(
        producer=producer,
        produce_id=produce_id or proj_id,
    )
    tmp_out = out_p.parent / f"{out_p.stem}.tmp.{os.getpid()}{out_p.suffix}"
    if tmp_out.exists():
        tmp_out.unlink()
    if p_dir is not None and state_db.has_table(p_dir, "policy"):
        fm.note(p_dir, "delivering", {"half": str(tmp_out)})  # so that `next` can name it, should the power go now

    try:
        enc_summary = encode_platform_mp4(
            master_p,
            tmp_out,
            aigc_json=aigc_str,
            max_gb=max_gb,
            burn_ai_label=eff_tier == "release",
            listen=listen,
        )

        # Optional deterministic hook for mid-encode revocation unit tests (Section 15.6 #2)
        if post_encode_hook is not None:
            post_encode_hook()

        # 5. Run ALL 10 real Section 11.8 read-only checks on the newly encoded MP4!
        # Temporarily copy stem check for internal naming onto tmp_out evaluation by checking final target name
        post_report = run_checks_11_8(
            tmp_out,
            master_wav=wav_p,
            project_dir=p_dir,
            edit_json=start["edit"],
            archive_master=master_p,
            clean_master=start["clean"],
            subtitle_files=subtitle_files,
            subtitle_font=subtitle_font,
            credits_json=start["credits"],
            license_tier="release" if eff_tier == "release" else "internal",
        )
        # Note: tmp_out has `.tmp.<pid>` suffix during temp check; re-evaluate internal naming against final `out_p`
        if eff_tier == "internal":
            c1 = post_report["checks"]["encode_spec"]
            c1["issues"] = [
                msg for msg in c1["issues"] if "必须以 '_internal.mp4' 结尾" not in msg
            ]
            c1["status"] = "通过" if not c1["issues"] else "拦截"
            post_report["hard_blocked"] = [k for k, v in post_report["checks"].items() if v["status"] == "拦截"]

        if post_report["hard_blocked"]:
            blocked_summary = "; ".join(
                f"{k}: {post_report['checks'][k].get('issues')}" for k in post_report["hard_blocked"]
            )
            raise RuntimeError(f"编码后 11.8 自检未通过 ({blocked_summary})")

        # 6. What he said in the meantime comes into the ledger first, so that the END gate reads it as it is now.
        _still(still_his)
        if p_dir is not None:
            _reject_if_preview_watermarked(p_dir, master_p, master_sha)
            end_checks_map = _checks_map_for_state_gate(post_report, eff_tier)
            ok_end, reasons_end, details_end = state_db.gate(
                "master_to_deliver",
                p_dir,
                file_path=master_p,
                file_sha256=master_sha,
                project_license_tier=eff_tier,
                extra_checks={**start["extra"], "checks_11_8": end_checks_map},
            )
            if lost := lost_parts(p_dir, master_sha):
                ok_end, reasons_end = False, [*reasons_end, *lost]
            if not ok_end:
                raise PermissionError("压好以后又查了一遍，过不了，文件没有留下：" + plain(p_dir, master_sha, reasons_end, details_end))

        _assert_not_immutable_delivered_master(out_p, p_dir, forbid_any_existing_delivery=True)
        out_sha = state_db.sha256_file(tmp_out)
        told = {
            "out": str(out_p), "sha256": out_sha, "master": master_sha, "master_file": str(master_p), "tier": eff_tier, "encode": enc_summary,
            "checks": {k: v["status"] for k, v in post_report["checks"].items()},
        }
        fm.note(p_dir, "delivery", told)  # what is about to be published, for the next run in case this one does not get to book it
        _still(still_his)  # the checks above took a minute as well; this is the last moment
        _atomic_publish_no_overwrite(tmp_out, out_p)
    except BaseException:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass
        raise

    try:
        _book(p_dir, told)
    except Exception as exc:
        raise RuntimeError(f"文件已经交付在 {out_p}，只差记进账本（{exc}）。照原来的命令再跑一次，会接着记完") from exc
    post_report["target"] = str(out_p)
    return {
        "ok": True,
        "out": str(out_p),
        "out_sha256": out_sha,
        "master": str(master_p),
        "master_sha256": master_sha,
        "license_tier": eff_tier,
        "encode": enc_summary,
        "report_11_8": post_report,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="deliver.py",
        description="LMV Appendix A16 Delivery Encoder & Section 11.8 10-Item Read-Only Checker",
    )
    ap.add_argument("--check", default=None, help="Read-only 10-item Section 11.8 check on an existing MP4")
    ap.add_argument("--master", default=None, help="Input ProRes 4444 archive master MOV to encode for delivery")
    ap.add_argument("--out", default=None, help="Output H.264 MP4 path (*_internal.mp4 for internal tier)")
    ap.add_argument("--master-wav", required=True, help="48 kHz stereo master WAV for exact frame & sync xcorr check")
    ap.add_argument("--project", default=None, help="Project directory containing state.db / edit.json")
    ap.add_argument("--edit", default=None, help="Optional edit.json path")
    ap.add_argument("--archive-master", default=None, help="Archive master MOV for Check #7 VMAF comparison")
    ap.add_argument("--clean-master", default=None, help="Clean master MOV for Check #6 EasyOCR & Check #9 label diff")
    ap.add_argument("--subs", nargs="*", default=None, help="Optional subtitle files (.srt/.vtt/.ass) for Check #8")
    ap.add_argument("--subs-font", default=None, help="Optional TTF/OTF/TTC font file for Check #8 glyph cmap audit")
    ap.add_argument("--credits", default=None, help="Optional credits.json path for Check #9 attribution check")
    ap.add_argument("--compliance", default=None, help="Optional 11.10 compliance.json path for release delivery")
    ap.add_argument("--model-keys", default=None, help="Comma-separated registry model keys to audit in release tier")
    ap.add_argument("--license-tier", choices=("internal", "release"), default=None, help="License tier")
    ap.add_argument("--tail-frames", type=int, default=None, help="Override tail_frames if edit.json not supplied")
    ap.add_argument("--producer", default="LMV", help="GB 45438-2025 AIGC ContentProducer name")
    ap.add_argument("--produce-id", default=None, help="GB 45438-2025 AIGC ProduceID")
    ap.add_argument("--max-gb", type=float, default=None, help="Optional file-size cap in GB using 2-pass libx264")
    ap.add_argument("--json", action="store_true", help="Emit structured JSON report to stdout")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.check is not None:
            rep = run_checks_11_8(
                args.check,
                master_wav=args.master_wav,
                project_dir=args.project,
                edit_json=args.edit,
                archive_master=args.archive_master,
                clean_master=args.clean_master,
                subtitle_files=args.subs,
                subtitle_font=args.subs_font,
                credits_json=args.credits,
                license_tier=args.license_tier,
                tail_frames=args.tail_frames,
            )
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                summary_parts = [f"{v['index']}.{k}={v['status']}" for k, v in rep["checks"].items()]
                print(f"deliver --check ({rep['license_tier']}) | " + " | ".join(summary_parts))
                print(f"对着这份剪辑表查的：{rep['edit_json'] or '没有'}")
            return 2 if rep["hard_blocked"] else 0

        if not args.master or not args.out:
            parser.error("Delivery encode mode requires both --master <master.mov> and --out <output.mp4>")

        m_keys = [s.strip() for s in args.model_keys.split(",") if s.strip()] if args.model_keys else None
        res = deliver_master(
            master_mov=args.master,
            out_mp4=args.out,
            master_wav=args.master_wav,
            project_dir=args.project,
            edit_json=args.edit,
            clean_master=args.clean_master,
            subtitle_files=args.subs,
            subtitle_font=args.subs_font,
            credits_json=args.credits,
            compliance_json=args.compliance,
            model_keys=m_keys,
            license_tier=args.license_tier,
            producer=args.producer,
            produce_id=args.produce_id,
            max_gb=args.max_gb,
        )
    except (ValueError, PermissionError, FileNotFoundError, RuntimeError, OSError) as exc:
        print(f"LMV deliver stopped | {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"deliver ({res['license_tier']}) | out={res['out']} ({res['out_sha256'][:16]}…) "
            f"| mode={res['encode']['mode']}"
        )
        names = Path(res["out"]).with_name(f"{Path(res['out']).stem}_署名.txt")
        if names.is_file():
            print(f"用了别人的东西，要写上名字：{names}。告诉用户，发片子的时候把里面的字贴进简介")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
