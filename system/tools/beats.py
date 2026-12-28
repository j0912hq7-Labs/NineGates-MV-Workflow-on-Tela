"""LMV Song Master Inspection, Work-Master Conversion, 7-Track song.json & 8-Band audio.json.

Implements Canonical Spec v2.0 Ch 6.1, Ch 8.6, and Ch 11.4:
- `inspect_master(wav_path)`: probes audio stream via `ffprobe` and measures EBU R128
  integrated loudness (LUFS), LRA, and true peak (dBTP) via `ffmpeg` `ebur128=peak=true`,
  computing `total_frames = math.ceil(samples / 2000)` at 24 fps / 48 kHz.
- `make_work_master(src_path, out_wav)`: single-pass `aresample=48000:resampler=soxr:precision=28`
  to 32-bit float (`pcm_f32le`) stereo 48 kHz when source is not 48 kHz, NEVER modifying the
  original file and preventing >0 dBFS inter-sample integer clipping.
- `extract_audio_bands(wav_path, out_json, fps=24)`: computes per-frame (2000 samples/frame at
  48 kHz) 8-frequency-band FFT energies (`sub-bass`, `bass`, `low-mid`, `mid`, `upper-mid`,
  `presence`, `brilliance`, `air`), RMS loudness, and spectral-flux onset strength for OpenFilm
  and Blender (`audio.json`).
- `build_song_json(...)`: builds and validates the 7 event tracks (`beats`, `bars`, `phrases`,
  `drum_events`, `words`, `breaths`, `action_peaks`), `sections`, bilabial `closures`, and
  `confirmed_by_owner: false` default gate.
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess as sp
import sys
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

LIB312 = ROOT / "system" / "qc" / "lib312"
if LIB312.is_dir() and str(LIB312) not in sys.path:
    sys.path.insert(0, str(LIB312))
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

try:
    import job_proc  # noqa: E402

    os.environ.update(job_proc.temp_env(ROOT))
except ImportError:
    job_proc = None  # type: ignore[assignment]
os.environ["PIP_CACHE_DIR"] = str(ROOT / "var" / "cache" / "pip")

try:
    import state_db  # noqa: E402
except ImportError:
    state_db = None  # type: ignore[assignment]

import numpy as np  # noqa: E402

import align  # noqa: E402
from film import song_frames  # noqa: E402

FFMPEG = ROOT / "system" / "media" / "bin" / "ffmpeg.exe"
FFPROBE = ROOT / "system" / "media" / "bin" / "ffprobe.exe"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

EVENT_TRACK_NAMES: tuple[str, ...] = (
    "beats",
    "bars",
    "phrases",
    "drum_events",
    "words",
    "breaths",
    "action_peaks",
)

BAND_SPECS: tuple[tuple[str, float, float], ...] = (
    ("sub-bass", 20.0, 60.0),
    ("bass", 60.0, 250.0),
    ("low-mid", 250.0, 500.0),
    ("mid", 500.0, 2000.0),
    ("upper-mid", 2000.0, 4000.0),
    ("presence", 4000.0, 6000.0),
    ("brilliance", 6000.0, 12000.0),
    ("air", 12000.0, 20000.0),
)

_EBUR_I_RE = re.compile(
    r"Integrated loudness:\s*I:\s*([+-]?\d+(?:\.\d+)?|-inf|inf)\s*LUFS",
    re.MULTILINE,
)
_EBUR_LRA_RE = re.compile(
    r"Loudness range:\s*LRA:\s*([+-]?\d+(?:\.\d+)?|-inf|inf)\s*LU",
    re.MULTILINE,
)
_EBUR_TP_RE = re.compile(
    r"True peak:\s*Peak:\s*([+-]?\d+(?:\.\d+)?|-inf|inf)\s*dBFS",
    re.MULTILINE,
)


def _subproc_env() -> dict[str, str]:
    if job_proc is not None:
        return job_proc.temp_env(ROOT)
    tmp = ROOT / "var" / "cache" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["TEMP"] = str(tmp)
    env["TMP"] = str(tmp)
    env["TMPDIR"] = str(tmp)
    return env


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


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


def _assert_writable_output(out_path: Path, *, src_path: Path | None = None) -> Path:
    raw_s = str(out_path).strip()
    if not raw_s or "\x00" in raw_s:
        raise ValueError("Output path must not be empty")
    s_clean = raw_s[4:] if raw_s.startswith("\\\\?\\") else raw_s
    if raw_s.startswith("\\\\") and not raw_s.startswith("\\\\?\\"):
        raise ValueError(f"Hard Rule 19 violation: UNC write path is forbidden ({raw_s!r})")
    m_drv = re.match(r"^([A-Za-z]):", s_clean)
    raw_drv = (m_drv.group(1).upper() + ":") if m_drv else os.path.splitdrive(os.path.abspath(s_clean))[0].upper()
    if raw_drv in site_policy.DRIVES:
        raise ValueError(f"Hard Rule 19 violation: refusing to write to drive {raw_drv} ({raw_s})")
    ws_root = ROOT.resolve()
    ws_drv = ws_root.drive.upper()
    if ws_drv and raw_drv != ws_drv:
        raise ValueError(f"Hard Rule 19 violation: refusing to write outside workspace drive {ws_drv} ({raw_s})")

    resolved = Path(raw_s).resolve()
    if src_path is not None and resolved == Path(src_path).resolve():
        raise ValueError(f"Refusing to overwrite source audio file: {resolved}")
    drive = resolved.drive.upper()
    if drive in site_policy.DRIVES or (ws_drv and drive != ws_drv):
        raise ValueError(f"Hard Rule 19 violation: refusing to write to drive {drive} ({resolved})")
    if not resolved.is_relative_to(ws_root):
        raise ValueError(f"Hard Rule 19 violation: refusing to write outside <LMV> workspace ({resolved})")
    if resolved == ws_root or resolved.parent == ws_root:
        raise ValueError(f"Hard Rule 19 violation: refusing to write directly into workspace root ({resolved})")

    rel_parts = resolved.relative_to(ws_root).parts
    top = rel_parts[0]
    if top.lower() in _PROTECTED_ROOT_TOPDIRS or site_policy.has_protected_prefix(top):
        raise ValueError(f"Hard Rule 3/19 violation: protected directory '{top}' is read-only ({resolved})")
    parts_low = tuple(p.lower() for p in rel_parts)
    for part, part_low in zip(rel_parts, parts_low):
        if part_low in _PROTECTED_PART_EXACT or site_policy.has_protected_prefix(part):
            raise ValueError(f"Hard Rule 3/19 violation: protected P-class directory '{part}' is read-only ({resolved})")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"Hard Rule 3/19 violation: protected asset directory '{part}' is read-only ({resolved})")
    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"Hard Rule 3/19 violation: protected archive/music directory is read-only ({resolved})")

    if state_db is not None and hasattr(state_db, "_assert_safe_write_dir"):
        state_db._assert_safe_write_dir(resolved.parent, target_file=resolved)
    return resolved


def _write_json_lf(path: Path, data: Mapping[str, Any]) -> None:
    _assert_writable_output(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))


def _safe_db(raw_str: str | None, default: float = -70.0) -> float:
    if raw_str is None:
        return default
    try:
        val = float(raw_str)
    except ValueError:
        return default
    if not math.isfinite(val):
        return default
    return round(val, 2)


def _exact_decoded_samples(path: Path, sample_rate: int) -> int:
    cmd = [
        str(FFMPEG),
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "-",
    ]
    proc = sp.run(
        cmd,
        capture_output=True,
        env=_subproc_env(),
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg sample count decode failed for {path}: {err}")
    return len(proc.stdout) // 4


def inspect_master(wav_path: str | os.PathLike[str], *, fps: int = 24) -> dict[str, Any]:
    """Inspect a song master via `ffprobe` + `ffmpeg` `ebur128=peak=true` (read-only)."""
    path = Path(wav_path)
    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")
    if not FFPROBE.is_file() or not FFMPEG.is_file():
        raise FileNotFoundError(f"FFmpeg/FFprobe missing under {FFMPEG.parent}")
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")

    env = _subproc_env()
    probe_cmd = [
        str(FFPROBE),
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        (
            "stream=codec_name,sample_fmt,sample_rate,channels,time_base,"
            "duration_ts,duration,bits_per_sample,bits_per_raw_sample:"
            "format=format_name,duration,size"
        ),
        "-of",
        "json",
        str(path),
    ]
    p_res = sp.run(
        probe_cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if p_res.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {p_res.stderr.strip()}")

    probe_json = json.loads(p_res.stdout or "{}")
    streams = probe_json.get("streams") or []
    if not streams:
        raise ValueError(f"No audio stream found in {path}")
    st = streams[0]

    sample_rate = int(st["sample_rate"])
    channels = int(st["channels"])
    codec_name = str(st.get("codec_name", ""))
    sample_fmt = str(st.get("sample_fmt", ""))
    time_base = str(st.get("time_base", ""))

    if time_base == f"1/{sample_rate}" and st.get("duration_ts") is not None:
        total_samples = int(st["duration_ts"])
    else:
        total_samples = _exact_decoded_samples(path, sample_rate)

    duration_s = round(total_samples / float(sample_rate), 6) if sample_rate > 0 else 0.0

    # At LMV canonical 48 kHz & 24 fps, samples/frame == 2000 -> math.ceil(samples / 2000).
    # For non-48 kHz files prior to work-master conversion, report exact math.ceil(samples / 2000)
    # when 48 kHz/24fps and exact Fraction(total_samples * fps, sample_rate) ceiling otherwise.
    if sample_rate == 48000 and fps == 24:
        total_frames = int(math.ceil(Fraction(total_samples, 2000)))
        samples_per_frame: int | float = 2000
    else:
        total_frames = int(math.ceil(Fraction(total_samples * fps, sample_rate)))
        samples_per_frame = (
            sample_rate // fps if sample_rate % fps == 0 else round(sample_rate / float(fps), 4)
        )

    ebur_cmd = [
        str(FFMPEG),
        "-nostdin",
        "-hide_banner",
        "-i",
        str(path),
        "-vn",
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    e_res = sp.run(
        ebur_cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if e_res.returncode != 0:
        raise RuntimeError(f"ffmpeg ebur128 failed for {path}: {e_res.stderr[-400:].strip()}")

    stderr_text = e_res.stderr
    summary_idx = stderr_text.rfind("Summary:")
    summary_block = stderr_text[summary_idx:] if summary_idx >= 0 else stderr_text

    m_i = _EBUR_I_RE.search(summary_block)
    m_lra = _EBUR_LRA_RE.search(summary_block)
    m_tp = _EBUR_TP_RE.search(summary_block)

    integrated_lufs = _safe_db(m_i.group(1) if m_i else None, default=-70.0)
    lra_lu = _safe_db(m_lra.group(1) if m_lra else None, default=0.0)
    true_peak_dbtp = _safe_db(m_tp.group(1) if m_tp else None, default=-70.0)

    stat = path.stat()
    return {
        "path": str(path.resolve()),
        "sha256": _sha256_file(path),
        "bytes": int(stat.st_size),
        "codec_name": codec_name,
        "sample_fmt": sample_fmt,
        "sample_rate": sample_rate,
        "channels": channels,
        "total_samples": total_samples,
        "duration_s": duration_s,
        "duration": duration_s,
        "fps": int(fps),
        "samples_per_frame": samples_per_frame,
        "total_frames": total_frames,
        "integrated_lufs": integrated_lufs,
        "lra_lu": lra_lu,
        "true_peak_dbtp": true_peak_dbtp,
        "needs_work_master": sample_rate != 48000 or channels != 2,
    }


def make_work_master(
    src_path: str | os.PathLike[str],
    out_wav: str | os.PathLike[str],
    *,
    copy_if_48k: bool = False,
) -> dict[str, Any]:
    """Convert non-48 kHz source audio to 48 kHz stereo 32-bit float (`pcm_f32le`) via soxr.

    Never alters `src_path`. Uses `aresample=48000:resampler=soxr:precision=28` + `pcm_f32le`
    to preserve >0 dBFS inter-sample peaks without integer clipping (Section 6.1).
    """
    src = Path(src_path)
    out = Path(out_wav)
    if not src.is_file():
        raise FileNotFoundError(f"Source audio not found: {src}")
    _assert_writable_output(out, src_path=src)
    made = out.with_name(out.name + ".from.json")  # which file it was made from: the song and the voice once went into one name, and the later one won
    if out.is_file():
        try:
            same = json.loads(made.read_text("utf-8"))["sha256"] == _sha256_file(src)
        except (OSError, ValueError, KeyError):
            same = False
        if not same:
            free = out.with_name(f"{src.stem}_48k_{_sha256_file(src)[:6]}.wav")  # belongs to this very file: a new mix under the old name gets a new one
            raise FileExistsError(f"{out} 已经有了，不是从现在这份 {src.name} 转出来的，或者查不到。换个名字：--out {free}")

    src_info = inspect_master(src)
    src_sha_before = src_info["sha256"]

    fits = src_info["sample_rate"] == 48000 and src_info["channels"] == 2  # the two things `beats files` asks for
    if fits and not copy_if_48k:
        return {
            "converted": False,
            "reason": "source_already_48000_hz",
            "source_unchanged": True,
            "active_master_path": str(src.resolve()),
            "source": src_info,
            "work_master": src_info,
        }

    out.parent.mkdir(parents=True, exist_ok=True)
    half = out.with_name(f".{out.stem}.half.wav")  # the power may go while it is written: the name he uses only ever holds a whole file
    if src_info["sample_rate"] == 48000:
        cmd = [
            str(FFMPEG),
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-vn",
            *(["-af", "pan=stereo|c0=c0|c1=c0"] if src_info["channels"] == 1 else []),  # the same voice on both sides, not one sample louder or softer
            "-c:a",
            "pcm_f32le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(half),
        ]
    else:
        cmd = [
            str(FFMPEG),
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-vn",
            "-af",
            "aresample=48000:resampler=soxr:precision=28" + (",pan=stereo|c0=c0|c1=c0" if src_info["channels"] == 1 else ""),
            "-c:a",
            "pcm_f32le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(half),
        ]

    proc = sp.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_subproc_env(),
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg work-master conversion failed: {proc.stderr.strip()}")

    src_sha_after = _sha256_file(src)
    if src_sha_after != src_sha_before:
        raise RuntimeError("CRITICAL: source master hash changed during work-master conversion!")

    work_info = inspect_master(half)
    if work_info["sample_rate"] != 48000 or work_info["channels"] != 2:
        raise RuntimeError(f"Unexpected work-master format: {work_info}")
    if work_info["codec_name"] != "pcm_f32le":
        raise RuntimeError(f"Work-master must be pcm_f32le, got {work_info['codec_name']}")
    made.write_text(json.dumps({"source": str(src.resolve()), "sha256": src_sha_before}, ensure_ascii=False), "utf-8", newline="\n")
    os.replace(half, out)  # after its note, so that no file is ever without one
    work_info = inspect_master(out)

    return {
        "converted": not fits,
        "reason": "resampled_soxr_precision28_f32le"
        if src_info["sample_rate"] != 48000
        else "copied_48k_f32le" if fits
        else "two_channels_f32le",
        "source_unchanged": True,
        "active_master_path": str(out.resolve()),
        "source": src_info,
        "work_master": work_info,
    }


def _decode_48k_mono_f32(wav_path: Path, sample_rate: int) -> np.ndarray:
    cmd = [
        str(FFMPEG),
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-i",
        str(wav_path),
        "-vn",
        "-ac",
        "1",
    ]
    if sample_rate != 48000:
        cmd.extend(["-af", "aresample=48000:resampler=soxr:precision=28", "-ar", "48000"])
    cmd.extend(["-f", "f32le", "-"])
    proc = sp.run(
        cmd,
        capture_output=True,
        env=_subproc_env(),
        creationflags=CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg audio decode failed for {wav_path}: {err}")
    raw = proc.stdout[: len(proc.stdout) - (len(proc.stdout) % 4)]
    return np.frombuffer(raw, dtype="<f4").copy()


def extract_audio_bands(
    wav_path: str | os.PathLike[str],
    out_json: str | os.PathLike[str] | None = None,
    fps: int = 24,
) -> dict[str, Any]:
    """Compute per-frame 8-band FFT energies, RMS loudness, and spectral-flux onset (`audio.json`).

    At 48 kHz and `fps=24`, each frame spans exactly 2000 samples (last frame may hold `<2000`
    samples, matching `total_frames = ceil(samples / 2000)` per Section 6.1 & 8.6).
    """
    if fps <= 0 or 48000 % fps != 0:
        raise ValueError(f"fps must divide 48000 evenly (e.g. 24), got {fps}")

    path = Path(wav_path)
    info = inspect_master(path, fps=fps)
    pcm = _decode_48k_mono_f32(path, info["sample_rate"])

    sr = 48000
    hop = sr // fps  # 2000 samples/frame at 24 fps
    total_samples_48k = int(pcm.shape[0])
    total_frames = int(math.ceil(Fraction(total_samples_48k, hop))) if total_samples_48k > 0 else 0
    n_fft = 4096
    half_win = n_fft // 2

    band_names = [b[0] for b in BAND_SPECS]
    band_ranges_hz = {b[0]: [b[1], b[2]] for b in BAND_SPECS}

    if total_frames == 0:
        empty_doc: dict[str, Any] = {
            "schema_version": "7.0",
            "source": {
                "path": info["path"],
                "sha256": info["sha256"],
                "sample_rate": sr,
                "total_samples": 0,
            },
            "fps": int(fps),
            "samples_per_frame": hop,
            "n_fft": n_fft,
            "total_frames": 0,
            "band_names": band_names,
            "band_ranges_hz": band_ranges_hz,
            "bands": {name: [] for name in band_names},
            "rms": [],
            "rms_dbfs": [],
            "loudness": [],
            "onset_strength": [],
            "accents": [],
            "frames": [],
        }
        if out_json is not None:
            _write_json_lf(Path(out_json), empty_doc)
        return empty_doc

    # Per-frame true RMS over exact frame samples [f*hop, min((f+1)*hop, N))
    rms_arr = np.zeros(total_frames, dtype=np.float64)
    for f_idx in range(total_frames):
        s0 = f_idx * hop
        s1 = min(s0 + hop, total_samples_48k)
        seg = pcm[s0:s1].astype(np.float64, copy=False)
        if seg.size > 0:
            rms_arr[f_idx] = math.sqrt(float(np.mean(seg * seg)))

    rms_dbfs = 20.0 * np.log10(np.maximum(rms_arr, 1e-5))
    rms_peak = float(np.percentile(rms_arr, 99)) if np.max(rms_arr) > 1e-9 else 0.0
    if rms_peak <= 1e-9:
        rms_peak = float(np.max(rms_arr))
    loudness = (
        np.clip(rms_arr / rms_peak, 0.0, 1.0)
        if rms_peak > 1e-9
        else np.zeros_like(rms_arr)
    )

    # Frame-centered 4096-sample Hann-windowed FFT for 8 studio frequency bands & spectral flux
    padded = np.pad(pcm.astype(np.float64, copy=False), (half_win, half_win + hop), mode="constant")
    centers = np.arange(total_frames, dtype=np.int64) * hop + half_win + (hop // 2)
    offsets = np.arange(-half_win, half_win, dtype=np.int64)
    windows = padded[centers[:, None] + offsets[None, :]]  # shape: (total_frames, n_fft)

    hann = np.hanning(n_fft).astype(np.float64)
    win_norm = float(np.sum(hann))
    mag = np.abs(np.fft.rfft(windows * hann[None, :], axis=1))  # shape: (total_frames, 2049)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))

    bands_raw: dict[str, np.ndarray] = {}
    bands_norm: dict[str, np.ndarray] = {}
    for b_idx, (b_name, f_lo, f_hi) in enumerate(BAND_SPECS):
        if b_idx == len(BAND_SPECS) - 1:
            mask = (freqs >= f_lo) & (freqs <= f_hi)
        else:
            mask = (freqs >= f_lo) & (freqs < f_hi)
        if np.any(mask):
            # RMS amplitude within band normalized by Hann coherent gain
            band_energy = np.sqrt(np.mean(mag[:, mask] ** 2, axis=1)) / max(win_norm * 0.5, 1.0)
        else:
            band_energy = np.zeros(total_frames, dtype=np.float64)
        bands_raw[b_name] = band_energy
        b_ref = float(np.percentile(band_energy, 99)) if np.max(band_energy) > 1e-12 else 0.0
        if b_ref <= 1e-12:
            b_ref = float(np.max(band_energy))
        bands_norm[b_name] = (
            np.clip(band_energy / b_ref, 0.0, 1.0)
            if b_ref > 1e-12
            else np.zeros_like(band_energy)
        )

    # Half-wave rectified log-magnitude spectral flux onset strength
    log_mag = np.log1p(20.0 * mag / max(win_norm * 0.5, 1.0))
    flux = np.zeros(total_frames, dtype=np.float64)
    if total_frames > 1:
        diff = log_mag[1:, :] - log_mag[:-1, :]
        flux[1:] = np.mean(np.maximum(diff, 0.0), axis=1)
    flux_ref = float(np.percentile(flux, 99)) if np.max(flux) > 1e-12 else 0.0
    if flux_ref <= 1e-12:
        flux_ref = float(np.max(flux))
    onset_strength = (
        np.clip(flux / flux_ref, 0.0, 1.0)
        if flux_ref > 1e-12
        else np.zeros_like(flux)
    )

    # Accent frames respecting Section 8.6 flash safety (<= 2 accents in any 1s / 24-frame window:
    # enforce minimum spacing >= 12 frames = 0.5s between accents)
    min_gap = max(1, fps // 2)
    accents: list[int] = []
    last_acc = -min_gap * 2
    for f_idx in range(1, total_frames - 1):
        val = float(onset_strength[f_idx])
        if (
            val >= 0.45
            and val >= float(onset_strength[f_idx - 1])
            and val >= float(onset_strength[f_idx + 1])
            and (f_idx - last_acc) >= min_gap
        ):
            accents.append(f_idx)
            last_acc = f_idx

    bands_list_dict = {
        name: [round(float(v), 6) for v in bands_norm[name]] for name in band_names
    }
    rms_list = [round(float(v), 6) for v in rms_arr]
    rms_db_list = [round(float(v), 2) for v in rms_dbfs]
    loud_list = [round(float(v), 6) for v in loudness]
    onset_list = [round(float(v), 6) for v in onset_strength]

    frames_payload = [
        {
            "frame": f_idx,
            "t": round(f_idx / float(fps), 6),
            "rms": rms_list[f_idx],
            "loudness": loud_list[f_idx],
            "onset": onset_list[f_idx],
            "bands": {name: bands_list_dict[name][f_idx] for name in band_names},
        }
        for f_idx in range(total_frames)
    ]

    doc: dict[str, Any] = {
        "schema_version": "7.0",
        "source": {
            "path": info["path"],
            "sha256": info["sha256"],
            "sample_rate": sr,
            "total_samples": total_samples_48k,
        },
        "fps": int(fps),
        "samples_per_frame": hop,
        "n_fft": n_fft,
        "total_frames": total_frames,
        "band_names": band_names,
        "band_ranges_hz": band_ranges_hz,
        "bands": bands_list_dict,
        "rms": rms_list,
        "rms_dbfs": rms_db_list,
        "loudness": loud_list,
        "onset_strength": onset_list,
        "accents": accents,
        "frames": frames_payload,
    }
    if out_json is not None:
        _write_json_lf(Path(out_json), doc)
    return doc


def _draft_events_from_bands(
    bands_doc: Mapping[str, Any],
    *,
    fps: int,
    beats_per_bar: int,
    bars_per_phrase: int,
) -> dict[str, Any]:
    """Generate draft beats/bars/phrases/drum_events/action_peaks/sections from 8-band curves."""
    total_frames = int(bands_doc["total_frames"])
    if total_frames == 0:
        return {
            "beats": [],
            "bars": [],
            "phrases": [],
            "drum_events": [],
            "action_peaks": [],
            "sections": [],
        }

    onset = np.asarray(bands_doc["onset_strength"], dtype=np.float64)
    sub = np.asarray(bands_doc["bands"]["sub-bass"], dtype=np.float64)
    bass = np.asarray(bands_doc["bands"]["bass"], dtype=np.float64)
    loud = np.asarray(bands_doc["loudness"], dtype=np.float64)

    low_energy = 0.55 * sub + 0.45 * bass
    low_flux = np.zeros(total_frames, dtype=np.float64)
    if total_frames > 1:
        low_flux[1:] = np.maximum(low_energy[1:] - low_energy[:-1], 0.0)
    drive_curve = 0.6 * onset + 0.4 * low_flux

    # Estimate beat period in frames within [8..22] frames (65..180 BPM at 24 fps)
    lag_lo = max(4, int(round(fps * 60.0 / 180.0)))
    lag_hi = min(max(lag_lo + 1, total_frames // 2), int(round(fps * 60.0 / 65.0)))
    period_frames = float(fps) * 0.5  # default 120 BPM
    if total_frames > lag_hi + 2 and float(np.max(drive_curve)) > 1e-6:
        centered = drive_curve - float(np.mean(drive_curve))
        ac = np.correlate(centered, centered, mode="full")[total_frames - 1 :]
        best_lag = lag_lo
        best_val = -1e18
        for lag in range(lag_lo, lag_hi + 1):
            val = float(ac[lag])
            if 2 * lag < len(ac):
                val += 0.5 * float(ac[2 * lag])
            if val > best_val:
                best_val = val
                best_lag = lag
        period_frames = float(best_lag)

    # Phase search for first beat
    p_int = max(1, int(round(period_frames)))
    best_phase = 0
    best_phase_score = -1.0
    for ph in range(min(p_int, total_frames)):
        score = float(np.sum(drive_curve[ph::p_int]))
        if score > best_phase_score:
            best_phase_score = score
            best_phase = ph

    # Cumulative quantization (Manual 01 §4.1: round(sec * fps) from cumulative float boundary)
    beats: list[dict[str, Any]] = []
    k = 0
    while True:
        f_float = float(best_phase) + k * period_frames
        f_idx = int(round(f_float))
        if f_idx >= total_frames:
            break
        t_sec = round(f_idx / float(fps), 4)
        beats.append(
            {
                "beat_index": k,
                "frame": f_idx,
                "time_s": t_sec,
                "sample": f_idx * (48000 // fps),
                "is_downbeat": (k % beats_per_bar == 0),
                "strength": round(float(drive_curve[f_idx]), 4),
            }
        )
        k += 1

    bars = [
        {
            "bar_index": idx,
            "frame": b["frame"],
            "time_s": b["time_s"],
            "sample": b["sample"],
        }
        for idx, b in enumerate(beats[::beats_per_bar])
    ]
    phrases = [
        {
            "phrase_index": idx,
            "frame": bar["frame"],
            "time_s": bar["time_s"],
            "sample": bar["sample"],
        }
        for idx, bar in enumerate(bars[::bars_per_phrase])
    ]

    # Drum drop/return detection via 1-second rolling low-band energy transitions
    win = max(4, fps // 2)
    drum_events: list[dict[str, Any]] = []
    if total_frames >= 2 * win and float(np.max(low_energy)) > 0.1:
        kernel = np.ones(win, dtype=np.float64) / float(win)
        smooth_low = np.convolve(low_energy, kernel, mode="same")
        active = smooth_low >= 0.22
        prev_state = False
        last_ev_f = -fps
        for f_idx in range(total_frames):
            cur_state = bool(active[f_idx])
            if cur_state != prev_state and (f_idx - last_ev_f) >= win:
                drum_events.append(
                    {
                        "frame": f_idx,
                        "time_s": round(f_idx / float(fps), 4),
                        "sample": f_idx * (48000 // fps),
                        "kind": "drums_in" if cur_state else "drums_out",
                        "low_energy": round(float(smooth_low[f_idx]), 4),
                    }
                )
                prev_state = cur_state
                last_ev_f = f_idx

    action_peaks = [
        {
            "frame": int(acc_f),
            "time_s": round(int(acc_f) / float(fps), 4),
            "sample": int(acc_f) * (48000 // fps),
            "onset_strength": round(float(onset[int(acc_f)]), 4),
            "loudness": round(float(loud[int(acc_f)]), 4),
        }
        for acc_f in bands_doc.get("accents", [])
    ]

    sections = [
        {
            "id": "SEC-01",
            "label": "full_draft",
            "start_frame": 0,
            "end_frame": total_frames,
            "start_s": 0.0,
            "end_s": round(total_frames / float(fps), 4),
            "draft": True,
        }
    ]

    return {
        "beats": beats,
        "bars": bars,
        "phrases": phrases,
        "drum_events": drum_events,
        "action_peaks": action_peaks,
        "sections": sections,
    }


def _detect_breaths_from_words(
    words: Sequence[Mapping[str, Any]], fps: int, min_pause_s: float = 0.30
) -> list[dict[str, Any]]:
    breaths: list[dict[str, Any]] = []
    for i in range(len(words) - 1):
        prev_end = float(words[i].get("end", words[i].get("end_s", 0.0)))
        next_start = float(words[i + 1].get("start", words[i + 1].get("start_s", 0.0)))
        gap = next_start - prev_end
        if gap >= min_pause_s:
            mid_s = prev_end + 0.5 * gap
            f_start = int(round(prev_end * fps))
            f_end = int(round(next_start * fps))
            f_mid = int(round(mid_s * fps))
            breaths.append(
                {
                    "frame": f_mid,
                    "start_frame": f_start,
                    "end_frame": f_end,
                    "start_s": round(prev_end, 4),
                    "end_s": round(next_start, 4),
                    "gap_s": round(gap, 4),
                }
            )
    return breaths


def _normalize_event_list(items: Sequence[Any], fps: int) -> list[dict[str, Any]]:
    norm: list[dict[str, Any]] = []
    spf = 48000 // fps
    for item in items:
        if isinstance(item, (int, float)):
            f_idx = int(round(float(item)))
            norm.append(
                {
                    "frame": f_idx,
                    "time_s": round(f_idx / float(fps), 4),
                    "sample": f_idx * spf,
                }
            )
        elif isinstance(item, Mapping):
            rec = dict(item)
            if "frame" not in rec:
                t_s = float(rec.get("time_s", rec.get("start", rec.get("start_s", 0.0))))
                rec["frame"] = int(round(t_s * fps))
            if "time_s" not in rec:
                rec["time_s"] = round(int(rec["frame"]) / float(fps), 4)
            if "sample" not in rec:
                rec["sample"] = int(rec["frame"]) * spf
            norm.append(rec)
        else:
            raise ValueError(f"Unsupported track event entry: {item!r}")
    norm.sort(key=lambda r: (int(r["frame"]), float(r.get("time_s", 0.0))))
    return norm


def validate_song_json(song_data: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Validate `song.json` schema, 7 event tracks, closures, sections, and owner gate."""
    errors: list[str] = []
    for req_key in (
        "fps",
        "sample_rate",
        "total_samples",
        "total_frames",
        "integrated_lufs",
        "true_peak_dbtp",
        "confirmed_by_owner",
        "sections",
        "closures",
        "tracks",
    ):
        if req_key not in song_data:
            errors.append(f"missing_field:{req_key}")

    if errors:
        return (False, errors)

    fps = song_data["fps"]
    sr = song_data["sample_rate"]
    total_samples = song_data["total_samples"]
    total_frames = song_data["total_frames"]

    if fps != 24:
        errors.append(f"invalid_fps:{fps} (expected 24)")
    if not isinstance(sr, int) or sr <= 0:
        errors.append(f"invalid_sample_rate:{sr}")
    if not isinstance(total_samples, int) or total_samples < 0:
        errors.append(f"invalid_total_samples:{total_samples}")
    elif sr == 48000 and fps == 24:
        expected_frames = int(math.ceil(Fraction(total_samples, 2000)))
        if total_frames != expected_frames:
            errors.append(
                f"total_frames_mismatch:got={total_frames},expected={expected_frames}"
            )

    if not isinstance(song_data["confirmed_by_owner"], bool):
        errors.append("confirmed_by_owner_must_be_bool")
    if song_data["confirmed_by_owner"] is True and not song_data.get("owner_quote"):
        errors.append("confirmed_by_owner_requires_owner_quote")

    if not isinstance(song_data["sections"], list):
        errors.append("sections_must_be_list")
    if not isinstance(song_data["closures"], list):
        errors.append("closures_must_be_list")

    tracks = song_data["tracks"]
    if not isinstance(tracks, Mapping):
        errors.append("tracks_must_be_object")
    else:
        for t_name in EVENT_TRACK_NAMES:
            t_val = tracks.get(t_name)
            if t_val is None and t_name == "drum_events":
                t_val = tracks.get("drums_in_out")
            if not isinstance(t_val, list):
                errors.append(f"missing_or_invalid_track:{t_name}")
                continue
            prev_f = -1
            for idx, ev in enumerate(t_val):
                if not isinstance(ev, Mapping) or "frame" not in ev:
                    errors.append(f"track_{t_name}[{idx}]_missing_frame")
                    continue
                f_val = int(ev["frame"])
                if f_val < 0 or f_val > total_frames:
                    errors.append(
                        f"track_{t_name}[{idx}]_frame_out_of_bounds:{f_val} (max {total_frames})"
                    )
                if f_val < prev_f and t_name != "words":
                    errors.append(f"track_{t_name}[{idx}]_not_monotonic:{f_val}<{prev_f}")
                prev_f = f_val

    return (len(errors) == 0, errors)


def _before(path: Path) -> dict[str, Any]:
    """What a song.json says now. The program writes these files again and again, and a person writes into them in between."""
    if not path.is_file():
        return {}
    try:
        old = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        old = None
    if not isinstance(old, dict):
        raise ValueError(f"{path} 读不懂，先改好它，或者换个名字留着，再跑这条命令")
    return old


def _hand_written(old: Mapping[str, Any]) -> dict[str, Any]:
    """The sections and lyric lines somebody wrote into the time table; the program's own draft is not among them."""
    mine = {"sections": [s for s in old.get("sections") or () if not (isinstance(s, Mapping) and s.get("draft"))], "cues": old.get("cues")}
    return {k: v for k, v in mine.items() if v}


def build_song_json(
    wav_path: str | os.PathLike[str],
    *,
    fps: int = 24,
    lrc_path: str | os.PathLike[str] | None = None,
    bpm: float | None = None,
    first_beat_s: float = 0.0,
    beats_per_bar: int = 4,
    bars_per_phrase: int = 4,
    tracks: Mapping[str, Sequence[Any]] | None = None,
    beats: Sequence[Any] | None = None,
    bars: Sequence[Any] | None = None,
    phrases: Sequence[Any] | None = None,
    drum_events: Sequence[Any] | None = None,
    words: Sequence[Any] | None = None,
    breaths: Sequence[Any] | None = None,
    action_peaks: Sequence[Any] | None = None,
    sections: Sequence[Mapping[str, Any]] | None = None,
    closures: Sequence[Mapping[str, Any]] | None = None,
    confirmed_by_owner: bool = False,
    owner_quote: str | None = None,
    auto_detect: bool = True,
) -> dict[str, Any]:
    """Build and validate a Skill 7.0 7-track `song.json` (`confirmed_by_owner: false` default)."""
    if fps != 24:
        raise ValueError(f"LMV canonical clock requires fps=24, got {fps}")

    master = inspect_master(wav_path, fps=fps)
    total_frames = int(master["total_frames"])
    spf = 2000

    in_tracks = dict(tracks) if tracks is not None else {}
    raw_beats = beats if beats is not None else in_tracks.get("beats")
    raw_bars = bars if bars is not None else in_tracks.get("bars")
    raw_phrases = phrases if phrases is not None else in_tracks.get("phrases")
    raw_drums = (
        drum_events
        if drum_events is not None
        else in_tracks.get("drum_events", in_tracks.get("drums_in_out"))
    )
    raw_words = words if words is not None else in_tracks.get("words")
    raw_breaths = breaths if breaths is not None else in_tracks.get("breaths")
    raw_peaks = action_peaks if action_peaks is not None else in_tracks.get("action_peaks")

    if raw_words is None and lrc_path is not None:
        raw_words = align.parse_word_lrc(lrc_path)

    # Optional cumulative BPM beat synthesis (never accumulating single-beat rounded frames)
    if raw_beats is None and bpm is not None:
        if bpm <= 0:
            raise ValueError(f"bpm must be positive, got {bpm}")
        sec_per_beat = 60.0 / float(bpm)
        synth_beats: list[dict[str, Any]] = []
        k = 0
        while True:
            t_k = float(first_beat_s) + k * sec_per_beat
            f_idx = int(round(t_k * fps))
            if f_idx >= total_frames:
                break
            if f_idx >= 0:
                synth_beats.append(
                    {
                        "beat_index": len(synth_beats),
                        "frame": f_idx,
                        "time_s": round(t_k, 4),
                        "sample": f_idx * spf,
                        "is_downbeat": (len(synth_beats) % beats_per_bar == 0),
                    }
                )
            k += 1
        raw_beats = synth_beats

    draft_info: dict[str, Any] | None = None
    need_audio_draft = auto_detect and (
        raw_beats is None
        or raw_drums is None
        or raw_peaks is None
        or sections is None
    )
    bands_doc: dict[str, Any] | None = None
    if need_audio_draft:
        bands_doc = extract_audio_bands(wav_path, out_json=None, fps=fps)
        draft_info = _draft_events_from_bands(
            bands_doc,
            fps=fps,
            beats_per_bar=beats_per_bar,
            bars_per_phrase=bars_per_phrase,
        )

    norm_beats = [
        b
        for b in _normalize_event_list(
            raw_beats if raw_beats is not None else (draft_info["beats"] if draft_info else []),
            fps,
        )
        if 0 <= int(b["frame"]) <= total_frames
    ]

    if raw_bars is None:
        raw_bars = [
            {"bar_index": idx, "frame": b["frame"], "time_s": b["time_s"], "sample": b["sample"]}
            for idx, b in enumerate(norm_beats[::beats_per_bar])
        ]
    norm_bars = [
        b for b in _normalize_event_list(raw_bars, fps) if 0 <= int(b["frame"]) <= total_frames
    ]

    if raw_phrases is None:
        raw_phrases = [
            {
                "phrase_index": idx,
                "frame": bar["frame"],
                "time_s": bar["time_s"],
                "sample": bar["sample"],
            }
            for idx, bar in enumerate(norm_bars[::bars_per_phrase])
        ]
    norm_phrases = [
        p for p in _normalize_event_list(raw_phrases, fps) if 0 <= int(p["frame"]) <= total_frames
    ]

    norm_drums = [
        d
        for d in _normalize_event_list(
            raw_drums
            if raw_drums is not None
            else (draft_info["drum_events"] if draft_info else []),
            fps,
        )
        if 0 <= int(d["frame"]) <= total_frames
    ]

    norm_words: list[dict[str, Any]] = []
    for idx, w in enumerate(raw_words or []):
        if isinstance(w, Mapping):
            rec = dict(w)
            t0 = float(rec.get("start", rec.get("start_s", rec.get("time_s", 0.0))))
            t1 = max(t0, float(rec.get("end", rec.get("end_s", t0))))
            f0 = min(total_frames, max(0, int(round(t0 * fps))))
            f1 = min(total_frames, max(f0, int(round(t1 * fps))))
            rec.setdefault("index", idx)
            rec["start"] = round(t0, 4)
            rec["end"] = round(t1, 4)
            rec["frame"] = f0
            rec["end_frame"] = f1
            rec["sample"] = f0 * spf
            norm_words.append(rec)

    if raw_breaths is None and norm_words:
        raw_breaths = _detect_breaths_from_words(norm_words, fps=fps)
    norm_breaths = [
        br
        for br in _normalize_event_list(raw_breaths or [], fps)
        if 0 <= int(br["frame"]) <= total_frames
    ]

    norm_peaks = [
        pk
        for pk in _normalize_event_list(
            raw_peaks
            if raw_peaks is not None
            else (draft_info["action_peaks"] if draft_info else []),
            fps,
        )
        if 0 <= int(pk["frame"]) <= total_frames
    ]

    if closures is not None:
        norm_closures = [dict(c) for c in closures]
    elif norm_words:
        norm_closures = [
            c
            for c in align.find_bilabials(norm_words, fps=fps)
            if 0 <= int(c["frame"]) <= total_frames
        ]
    else:
        norm_closures = []

    if sections is not None:
        norm_sections = [dict(s) for s in sections]
    elif draft_info is not None:
        norm_sections = list(draft_info["sections"])
    else:
        norm_sections = []

    tracks_dict: dict[str, list[dict[str, Any]]] = {
        "beats": norm_beats,
        "bars": norm_bars,
        "phrases": norm_phrases,
        "drum_events": norm_drums,
        "words": norm_words,
        "breaths": norm_breaths,
        "action_peaks": norm_peaks,
    }

    song_doc: dict[str, Any] = {
        "schema_version": "7.0",
        "master_path": master["path"],
        "master_sha256": master["sha256"],
        "master_bytes": master["bytes"],
        "sample_rate": master["sample_rate"],
        "channels": master["channels"],
        "total_samples": master["total_samples"],
        "duration_s": master["duration_s"],
        "fps": fps,
        "samples_per_frame": master["samples_per_frame"],
        "total_frames": total_frames,
        "integrated_lufs": master["integrated_lufs"],
        "lra_lu": master["lra_lu"],
        "true_peak_dbtp": master["true_peak_dbtp"],
        "needs_work_master": master["needs_work_master"],
        "confirmed_by_owner": bool(confirmed_by_owner),
        "owner_quote": owner_quote,
        "sections": norm_sections,
        "closures": norm_closures,
        "bilabial_closures": norm_closures,
        "tracks": tracks_dict,
    }
    if lrc_path is not None:
        p_lrc = Path(lrc_path)
        song_doc["lrc_source"] = {
            "path": str(p_lrc.resolve()),
            "sha256": _sha256_file(p_lrc),
        }
    if bands_doc is not None:
        song_doc["energy_summary"] = {
            "mean_loudness": round(float(np.mean(bands_doc["loudness"])), 4)
            if bands_doc["loudness"]
            else 0.0,
            "accent_count": len(bands_doc["accents"]),
        }

    ok, errs = validate_song_json(song_doc)
    if not ok:
        raise ValueError(f"Generated song.json failed validation: {', '.join(errs)}")
    return song_doc


def _sound(path: Path) -> tuple[int, int, int]:
    """(sample rate, channels, samples) of a sound file."""
    out = sp.run([str(FFPROBE), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels,duration_ts", "-of", "json", str(path)],
                 capture_output=True, text=True, encoding="utf-8", errors="replace", env=_subproc_env(), creationflags=CREATE_NO_WINDOW, check=False)
    streams = json.loads(out.stdout or "{}").get("streams") or []
    if not streams:
        raise ValueError(f"{path.name} 里没有声音，或者读不出来")
    return int(streams[0]["sample_rate"]), int(streams[0]["channels"]), int(streams[0]["duration_ts"])


def name_recordings(project_dir: Path, files: Mapping[str, str | os.PathLike[str]]) -> dict[str, Any]:
    """Write the film's own song.json: which recordings it is cut from. Paths, sizes and fingerprints come from the files, nobody copies them by hand.

    What the file said before stays only for the very same recordings: word timing and cuts of another one would put her mouth on the wrong words.
    """
    if missing := {"vocals", "master"} - files.keys():
        raise ValueError(f"还缺 {'、'.join(sorted(missing))}")
    inputs, frames = {}, []
    for key, given in files.items():
        path = Path(given).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"找不到 {path}")
        if key != "timing":
            rate, channels, samples = _sound(path)
            if (rate, channels) != (48000, 2):
                new = Path(project_dir) / "audio" / f"{path.stem}_48k.wav"
                raise ValueError(f'{path.name} 是 {rate} Hz、{channels} 声道，要 48000 Hz、2 声道。先跑 LMV.cmd beats work-master "{path}" --out "{new}"，后面都用转出来的那份')
            frames.append(song_frames(samples))
        inputs[key] = {"path": path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path), "sha256": _sha256_file(path), "bytes": path.stat().st_size}
    target = Path(project_dir) / "song.json"
    old = _before(target)
    had = old.get("inputs") or {}
    same = all((had.get(k) or {}).get("sha256") == inputs[k]["sha256"] for k in ("vocals", "master"))
    left = [] if same else [f"逐字时间 {Path(had['timing']['path']).name}"] if "timing" in had and "timing" not in inputs else []
    left += [] if same else [f"切段 {name}" for name in old.get("segments") or {} if name != "whole"]
    doc = {**(old if same else {}), "fps": 24, "inputs": {**(had if same else {}), **inputs}}
    doc["segments"] = {**((old.get("segments") or {}) if same else {}), "whole": {"start": 0, "frames": min(frames)}}
    _write_json_lf(target, doc)
    return {"file": str(target), "frames": min(frames), "apart": max(frames) - min(frames), "inputs": doc["inputs"], "left": left}


def main(argv: Sequence[str] | None = None) -> int:
    if job_proc is not None:
        os.environ.update(job_proc.temp_env(ROOT))
    os.environ["PIP_CACHE_DIR"] = str(ROOT / "var" / "cache" / "pip")
    parser = argparse.ArgumentParser(
        prog="beats.py",
        description="LMV song master inspection, work-master conversion, song.json & audio.json.",
    )
    sub = parser.add_subparsers(dest="cmd")

    p_ins = sub.add_parser("inspect", help="Inspect master WAV sample rate, frames, LUFS & dBTP")
    p_ins.add_argument("wav_path")
    p_ins.add_argument("--fps", type=int, default=24)
    p_ins.add_argument("--json", action="store_true")

    p_wm = sub.add_parser("work-master", help="Convert non-48kHz audio to 48kHz 32-bit float WAV")
    p_wm.add_argument("src_path")
    p_wm.add_argument("--out", required=True, dest="out_wav")
    p_wm.add_argument("--copy-if-48k", action="store_true")
    p_wm.add_argument("--json", action="store_true")

    p_bd = sub.add_parser("bands", help="Extract per-frame 8-band FFT energies to audio.json")
    p_bd.add_argument("wav_path")
    p_bd.add_argument("--out", required=True, dest="out_json")
    p_bd.add_argument("--fps", type=int, default=24)
    p_bd.add_argument("--json", action="store_true")

    p_sg = sub.add_parser("song", help="Build and validate 7-track song.json")
    p_sg.add_argument("wav_path")
    p_sg.add_argument("--out", required=True, dest="out_json")
    p_sg.add_argument("--lrc", default=None, dest="lrc_path")
    p_sg.add_argument("--bpm", type=float, default=None)
    p_sg.add_argument("--first-beat", type=float, default=0.0)
    p_sg.add_argument("--json", action="store_true")

    p_fl = sub.add_parser("files", help="写下这部片子用哪几个录音：干声、母带、逐字时间")
    p_fl.add_argument("--project", required=True)
    p_fl.add_argument("--vocals", required=True)
    p_fl.add_argument("--master", required=True)
    p_fl.add_argument("--timing")

    p_val = sub.add_parser("validate", help="Validate an existing song.json")
    p_val.add_argument("song_json")
    p_val.add_argument("--json", action="store_true")

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.cmd == "inspect":
            res = inspect_master(args.wav_path, fps=args.fps)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"master | sr={res['sample_rate']}Hz ch={res['channels']} "
                    f"samples={res['total_samples']} frames={res['total_frames']} "
                    f"LUFS={res['integrated_lufs']} dBTP={res['true_peak_dbtp']} "
                    f"needs_work_master={res['needs_work_master']}"
                )
            return 0

        if args.cmd == "work-master":
            res = make_work_master(args.src_path, args.out_wav, copy_if_48k=args.copy_if_48k)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                wm = res["work_master"]
                if res["active_master_path"] != str(Path(args.out_wav).resolve()):
                    print(f"这份已经是 48000 Hz、2 声道，不用转，没有写新文件。后面就用原来这份：{res['active_master_path']}")
                print(
                    f"work-master | converted={res['converted']} | active={res['active_master_path']} "
                    f"| sr={wm['sample_rate']} codec={wm['codec_name']} samples={wm['total_samples']}"
                )
            return 0

        if args.cmd == "bands":
            doc = extract_audio_bands(args.wav_path, args.out_json, fps=args.fps)
            summary = {
                "out_json": str(Path(args.out_json).resolve()),
                "fps": doc["fps"],
                "total_frames": doc["total_frames"],
                "band_names": doc["band_names"],
                "accent_count": len(doc["accents"]),
            }
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            else:
                print(
                    f"audio.json | frames={doc['total_frames']} | bands={len(doc['band_names'])} "
                    f"| accents={len(doc['accents'])} -> {summary['out_json']}"
                )
            return 0

        if args.cmd == "song":
            target = Path(args.out_json)
            old = _before(target)
            doc = build_song_json(
                args.wav_path,
                lrc_path=args.lrc_path,
                bpm=args.bpm,
                first_beat_s=args.first_beat,
            )
            mine, same = _hand_written(old), old.get("master_sha256") == doc["master_sha256"]
            doc |= mine if same else {}
            aside = target.with_name(f"{target.stem}.{_sha256_file(target)[:8]}.json") if old and old != doc else None
            if aside:  # lip closures and words may have been put right by hand too, and nothing says which
                _write_json_lf(aside, old)
            _write_json_lf(target, doc)
            summary = {
                "out_json": str(Path(args.out_json).resolve()),
                "total_frames": doc["total_frames"],
                "confirmed_by_owner": doc["confirmed_by_owner"],
                "track_counts": {k: len(doc["tracks"][k]) for k in EVENT_TRACK_NAMES},
                "closure_count": len(doc["closures"]),
            }
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            else:
                print(
                    f"song.json | frames={doc['total_frames']} | closures={len(doc['closures'])} "
                    f"| confirmed={doc['confirmed_by_owner']} | tracks={summary['track_counts']}"
                )
                if mine:
                    names = "、".join({"sections": "段落", "cues": "歌词行"}[k] for k in mine)
                    print(f"还是同一份录音，写好的{names}留着" if same else f"换了一份录音。写好的{names}是照旧录音写的，没有带过来")
                if aside:
                    print(f"原来那份另存在 {aside}")
            return 0

        if args.cmd == "files":
            import lmv
            done = name_recordings(lmv.resolve_project_dir(args.project), {k: v for k in ("vocals", "master", "timing") if (v := getattr(args, k))})
            print(f"写好了：{done['file']}，整首 {done['frames']} 帧")
            print("；".join(f"{zh}：{Path(done['inputs'][k]['path']).name if k in done['inputs'] else '没有'}" for k, zh in (("vocals", "干声"), ("master", "母带"), ("timing", "逐字时间"))))
            if done["left"]:
                print(f"录音换了。这些是照旧录音写的，没有带过来：{'、'.join(done['left'])}。新录音有逐字时间，就加上 --timing 再跑一次")
            if done["apart"] > 24:
                print(f"干声和母带长度差 {done['apart'] / 24:.1f} 秒，多半不是同一版，先听一遍开头对不对得上")
            return 0

        if args.cmd == "validate":
            data = json.loads(Path(args.song_json).read_text(encoding="utf-8-sig"))
            ok, errs = validate_song_json(data)
            res = {"ok": ok, "errors": errs}
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"validate song.json | ok={ok}" + (f" | errors={errs}" if errs else ""))
            return 0 if ok else 2

        parser.print_help()
        return 2
    except (FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        print(f"LMV beats error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
