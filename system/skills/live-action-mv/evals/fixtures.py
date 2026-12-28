"""Temporary synthetic and replay fixture builders for LMV Skill 9.0 Section 15.9 evaluations.

All temporary files are created strictly under `<LMV>\\var\\cache\\upgrade71\\eval_run\\`
(or the corresponding sandbox `var\\cache\\upgrade71\\eval_run\\` when running in sandbox)
and cleaned up on exit unless `--keep-tmp` is passed. Live `projects\\`, `var\\jobs\\`,
`data\\`, `manuals\\`, `SKILL.md`, and `system\\tools\\` are strictly read-only.
"""
from __future__ import annotations

from contextlib import contextmanager
import glob
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import time
from typing import Any, Iterator, Mapping, Sequence
import wave

def _detect_live_root(root: Path) -> Path:
    res = root.resolve()
    parts_low = [p.lower() for p in res.parts]
    for i in range(len(parts_low) - 1):
        if parts_low[i : i + 2] == ["var", "cache"]:
            cand = Path(*res.parts[:i])
            if (cand / "system" / "tools").is_dir():
                return cand
    return res


EVALS_DIR = Path(__file__).resolve().parent
SKILL_DIR = EVALS_DIR.parent
ROOT = SKILL_DIR.parents[2]
LIVE_ROOT = _detect_live_root(ROOT)
IS_SANDBOX = LIVE_ROOT.resolve() != ROOT.resolve()
TOOLS_DIR = ROOT / "system" / "tools"
_LOCAL_QC_LIB_DIR = ROOT / "system" / "qc" / "lib312"
QC_LIB_DIR = _LOCAL_QC_LIB_DIR if _LOCAL_QC_LIB_DIR.is_dir() else (LIVE_ROOT / "system" / "qc" / "lib312")

for _p in (str(TOOLS_DIR), str(QC_LIB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import job_proc  # noqa: E402

os.environ.update(job_proc.temp_env(ROOT))
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

cv2.setNumThreads(1)

EVAL_RUN_ROOT = ROOT / "var" / "cache" / "upgrade71" / "eval_run"
_LOCAL_FFMPEG = ROOT / "system" / "media" / "bin" / "ffmpeg.exe"
_LOCAL_FFPROBE = ROOT / "system" / "media" / "bin" / "ffprobe.exe"
_LOCAL_PYTHON = ROOT / "system" / "python312" / "python.exe"
FFMPEG_EXE = _LOCAL_FFMPEG if _LOCAL_FFMPEG.is_file() else (LIVE_ROOT / "system" / "media" / "bin" / "ffmpeg.exe")
FFPROBE_EXE = _LOCAL_FFPROBE if _LOCAL_FFPROBE.is_file() else (LIVE_ROOT / "system" / "media" / "bin" / "ffprobe.exe")
PYTHON_EXE = _LOCAL_PYTHON if _LOCAL_PYTHON.is_file() else (LIVE_ROOT / "system" / "python312" / "python.exe")
LMV_CMD = ROOT / "LMV.cmd"

CANON_TURNAROUND_DIR = Path(r"assets\characters\CHR-A01\canon")
_LOCAL_RESCORE = ROOT / ".planning" / "2026-12-20-tela-h3-top-plan" / "evidence" / "rescore" / "now.txt"
_LOCAL_HIST = ROOT / "OldRig_A" / "07_cache" / "chr_a01_hypertrain" / "hq_lora" / "dataset"
RESCORE_NOW_TXT = _LOCAL_RESCORE if _LOCAL_RESCORE.is_file() else (LIVE_ROOT / ".planning" / "2026-12-20-tela-h3-top-plan" / "evidence" / "rescore" / "now.txt")
HIST_DATASET_DIR = _LOCAL_HIST if _LOCAL_HIST.is_dir() else (LIVE_ROOT / "OldRig_A" / "07_cache" / "chr_a01_hypertrain" / "hq_lora" / "dataset")
TEMPLATES_DIR = SKILL_DIR / "templates"
DATA_DIR = SKILL_DIR / "data"
MANUALS_DIR = SKILL_DIR / "manuals"

CREATE_NO_WINDOW = getattr(sp, "CREATE_NO_WINDOW", 0)
BT709_SETPARAMS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"

COMPLETE_EIGHT_PARTS: dict[str, str] = {
    "双眼": "双眼瞳孔高光对称清晰，眼距正常，无伪影",
    "嘴": "唇峰与嘴角过渡自然，无粘连扭曲",
    "左右耳": "人物右耳上耳骨单颗银球在位，双耳垂干净无耳钉",
    "左右手": "双手各五指关节完整清晰，左腕银链与右无名指细戒位置正确",
    "腰和衣服接缝": "外套腰线与内搭接缝平顺，无错位融合",
    "膝盖": "双膝结构自然，无反关节扭曲",
    "脚和鞋": "双脚完全贴合靴筒，无脱鞋细缝或腿靴融合",
    "脚与地面接触处": "鞋底与舞台地面接触阴影扎实，无悬空穿模",
}


def sha256_file(path: str | os.PathLike[str]) -> str:
    with Path(path).open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def write_text_lf(path: Path, text: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(EVAL_RUN_ROOT.resolve()):
        raise PermissionError(f"Fixture write refused outside {EVAL_RUN_ROOT}: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    resolved.write_bytes(norm.encode("utf-8"))
    return resolved


def write_json_lf(path: Path, payload: Any) -> Path:
    return write_text_lf(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


class EvalSandbox:
    """Context manager creating a per-run scratch directory inside `var\\cache\\upgrade71\\eval_run\\`."""

    def __init__(self, *, keep_tmp: bool = False) -> None:
        self.keep_tmp = bool(keep_tmp)
        stamp = f"run_{os.getpid()}_{int(time.time() * 1000)}"
        self.base_dir = EVAL_RUN_ROOT
        self.run_dir = (EVAL_RUN_ROOT / stamp).resolve()

    def __enter__(self) -> Path:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        return self.run_dir

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.keep_tmp:
            return
        for attempt in range(8):
            if not self.run_dir.exists():
                break
            shutil.rmtree(self.run_dir, ignore_errors=True)
            if not self.run_dir.exists():
                break
            time.sleep(0.12 * (attempt + 1))
        if self.base_dir.exists():
            try:
                if not any(self.base_dir.iterdir()):
                    self.base_dir.rmdir()
            except OSError:
                pass


@contextmanager
def isolated_lmv_jobs(lmv_mod: Any, sandbox_jobs_dir: Path) -> Iterator[Path]:
    """Redirect `lmv.JOBS` to `sandbox_jobs_dir` inside `eval_run\\` so live `var\\jobs\\` stays untouched."""
    resolved = sandbox_jobs_dir.resolve()
    if not resolved.is_relative_to(EVAL_RUN_ROOT.resolve()):
        raise PermissionError(f"Sandbox jobs dir must reside under {EVAL_RUN_ROOT}: {resolved}")
    resolved.mkdir(parents=True, exist_ok=True)
    orig_jobs = lmv_mod.JOBS
    lmv_mod.JOBS = resolved
    try:
        yield resolved
    finally:
        lmv_mod.JOBS = orig_jobs


def clone_job_to_sandbox(
    live_job_name: str,
    sandbox_jobs_dir: Path,
    *,
    target_name: str | None = None,
) -> Path:
    """Copy a read-only job directory from `<LMV>\\var\\jobs\\` into `sandbox_jobs_dir`."""
    src = (ROOT / "var" / "jobs" / live_job_name).resolve()
    if not src.is_dir() and IS_SANDBOX:
        src = (LIVE_ROOT / "var" / "jobs" / live_job_name).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"Missing live replay job directory: {src}")
    dst = (sandbox_jobs_dir / (target_name or live_job_name)).resolve()
    if not dst.is_relative_to(EVAL_RUN_ROOT.resolve()):
        raise PermissionError(f"Refusing job clone outside {EVAL_RUN_ROOT}: {dst}")
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    if target_name and target_name != live_job_name and (dst / "qa.json").is_file():
        qa_obj = json.loads((dst / "qa.json").read_text(encoding="utf-8-sig"))
        qa_obj["job"] = dst.name
        write_json_lf(dst / "qa.json", qa_obj)
    return dst


def snapshot_protected_workspace(root: Path = ROOT) -> dict[str, Any]:
    """Snapshot live `projects\\`, `var\\jobs\\`, `data\\`, `SKILL.md`, and `manuals\\` to prove zero mutation."""
    hashed_targets: list[Path] = [
        SKILL_DIR / "SKILL.md",
    ]
    for folder, pat in (
        (DATA_DIR, "*"),
        (MANUALS_DIR, "*.md"),
    ):
        if folder.is_dir():
            hashed_targets.extend(sorted(p for p in folder.glob(pat) if p.is_file()))

    hashes: dict[str, str] = {}
    for fp in hashed_targets:
        if fp.is_file():
            hashes[str(fp.relative_to(root))] = sha256_file(fp)

    tree_stats: dict[str, dict[str, tuple[int, int]]] = {}
    for rel_tree in ("projects", "var/jobs"):
        base = root / rel_tree
        entries: dict[str, tuple[int, int]] = {}
        if base.is_dir():
            for dirpath, _, filenames in os.walk(base):
                for fn in filenames:
                    p = Path(dirpath) / fn
                    st = p.stat()
                    entries[str(p.relative_to(root))] = (int(st.st_size), int(st.st_mtime_ns))
        tree_stats[rel_tree] = entries

    return {"hashes": hashes, "trees": tree_stats}


_WRITES = {'os.rename': (0, 1), 'os.replace': (0, 1), 'os.remove': (0,), 'os.unlink': (0,), 'os.mkdir': (0,), 'os.rmdir': (0,), 'os.truncate': (0,), 'os.utime': (0,), 'os.link': (1,), 'os.symlink': (1,)}


def watch_own_writes(root: Path = ROOT) -> list[str]:
    """The list this gives grows with every write of this very process into the real films or jobs.

    A snapshot only says that something changed. On 2026-12-24 another window was at work on a film while the tests ran,
    and an hour of tests was thrown away because of it, twice.
    """
    trees, mine = [os.path.normcase(str(root / t)) + os.sep for t in ('projects', 'var/jobs')], []

    def heard(event: str, args: tuple) -> None:
        if event == 'open':
            mode, flags = args[1], args[2] or 0
            touched = args[:1] if (set(mode or '') & set('wax+') or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)) else ()
        elif event == 'sqlite3.connect':
            touched = () if 'mode=ro' in str(args[0]) else (re.sub(r'^file:/*|\?.*$', '', str(args[0])),)
        else:
            touched = tuple(args[i] for i in _WRITES.get(event, ()) if i < len(args))
        for path in touched:
            if isinstance(path, (str, bytes, os.PathLike)):
                full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
                if any(full.startswith(t) for t in trees):
                    mine.append(f'{event} {full}')
    sys.addaudithook(heard)
    return mine


def diff_protected_workspace(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Return any differences between two `snapshot_protected_workspace` snapshots."""
    diffs: list[str] = []
    b_hashes = before.get("hashes", {})
    a_hashes = after.get("hashes", {})
    for k in sorted(set(b_hashes) | set(a_hashes)):
        if b_hashes.get(k) != a_hashes.get(k):
            diffs.append(f"protected_file_changed:{k} ({b_hashes.get(k)} -> {a_hashes.get(k)})")

    b_trees = before.get("trees", {})
    a_trees = after.get("trees", {})
    for tree_name in sorted(set(b_trees) | set(a_trees)):
        bt = b_trees.get(tree_name, {})
        at = a_trees.get(tree_name, {})
        added = sorted(set(at) - set(bt))
        removed = sorted(set(bt) - set(at))
        changed = sorted(k for k in (set(bt) & set(at)) if bt[k] != at[k])
        if added:
            diffs.append(f"{tree_name}:added={added[:10]}")
        if removed:
            diffs.append(f"{tree_name}:removed={removed[:10]}")
        if changed:
            diffs.append(f"{tree_name}:modified={changed[:10]}")
    return diffs


# ---------------------------------------------------------------------------
# Synthetic Audio, Frame, MP4 & Transparent ProRes 4444 Generators
# ---------------------------------------------------------------------------


def synthesize_vocal_pcm(
    duration_s: float,
    sample_rate: int = 48000,
    *,
    target_dbfs: float = -14.0,
    seed: int = 20261220,
) -> np.ndarray:
    """Generate a non-periodic syllabic vocal-like mono float64 waveform in `[-1, 1]`."""
    n = max(64, int(round(duration_s * sample_rate)))
    t = np.arange(n, dtype=np.float64) / float(sample_rate)
    rng = np.random.default_rng(seed)

    # Smooth non-repeating pitch contour + harmonics + syllabic envelope so xcorr has a unique peak
    f0_base = 205.0 + 35.0 * np.sin(2.0 * math.pi * 1.37 * t + rng.uniform(0, 6.28))
    f0_mod = 18.0 * np.cos(2.0 * math.pi * 2.91 * t + rng.uniform(0, 6.28))
    phase = 2.0 * math.pi * np.cumsum(f0_base + f0_mod) / float(sample_rate)

    sig = (
        1.00 * np.sin(phase)
        + 0.48 * np.sin(2.0 * phase + 0.3)
        + 0.24 * np.sin(3.0 * phase + 1.1)
        + 0.12 * np.sin(4.0 * phase + 0.7)
        + 0.04 * rng.standard_normal(n)
    )
    # Syllabic amplitude envelope staying active across the phrase
    env = 0.62 + 0.38 * np.sin(2.0 * math.pi * 3.25 * t + rng.uniform(0, 6.28)) ** 2
    # Gentle 15 ms fade-in/out to prevent boundary clicks
    fade = min(n // 8, max(16, int(round(0.015 * sample_rate))))
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float64)
    env[:fade] *= ramp
    env[-fade:] *= ramp[::-1]

    sig = sig * env
    rms = float(np.sqrt(np.mean(sig * sig)) + 1e-12)
    target_rms = 10.0 ** (float(target_dbfs) / 20.0)
    sig = sig * (target_rms / rms)
    peak = float(np.max(np.abs(sig)))
    max_peak = 10.0 ** (-2.0 / 20.0)  # <= -2.0 dBFS so AAC true peak stays < -1.0 dBTP
    if peak > max_peak:
        sig = sig * (max_peak / peak)
    return sig


def write_pcm16_wav(
    out_wav: Path,
    mono_or_stereo: np.ndarray,
    *,
    sample_rate: int = 48000,
    channels: int = 2,
) -> Path:
    resolved = out_wav.resolve()
    if not resolved.is_relative_to(EVAL_RUN_ROOT.resolve()):
        raise PermissionError(f"WAV write refused outside {EVAL_RUN_ROOT}: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)

    arr = np.asarray(mono_or_stereo, dtype=np.float64)
    if arr.ndim == 1 and channels == 2:
        arr = np.column_stack((arr, arr))
    elif arr.ndim == 2 and channels == 1:
        arr = arr.mean(axis=1)

    pcm16 = np.clip(np.rint(arr * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(resolved), "wb") as wf:
        wf.setnchannels(int(channels))
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return resolved


def read_wav_mono_f64(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n = wf.getnframes()
        raw = wf.readframes(n)
    if sw == 2:
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        signed = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed >= 0x800000, signed - 0x1000000, signed)
        arr = signed.astype(np.float64) / 8388608.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width {sw} in {wav_path}")
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr, sr


def encode_bgr_frames_to_mp4(
    frames_bgr: Sequence[np.ndarray],
    out_mp4: Path,
    *,
    audio_wav: Path | None = None,
    fps: int = 24,
    pix_fmt: str = "yuv444p",
    crf: int = 12,
) -> Path:
    """Encode BGR uint8 frames (+ optional WAV audio) to a CFR BT.709 H.264 MP4 via local FFmpeg."""
    if not frames_bgr:
        raise ValueError("frames_bgr must not be empty")
    resolved = out_mp4.resolve()
    if not resolved.is_relative_to(EVAL_RUN_ROOT.resolve()):
        raise PermissionError(f"MP4 write refused outside {EVAL_RUN_ROOT}: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)

    h, w = frames_bgr[0].shape[:2]
    vf = f"format={pix_fmt},{BT709_SETPARAMS}"
    cmd: list[str] = [
        str(FFMPEG_EXE),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{w}x{h}",
        "-r",
        str(int(fps)),
        "-i",
        "pipe:0",
    ]
    if audio_wav is not None:
        cmd.extend(["-i", str(audio_wav)])
    cmd.extend(
        [
            "-map",
            "0:v:0",
        ]
    )
    if audio_wav is not None:
        cmd.extend(["-map", "1:a:0"])
    cmd.extend(
        [
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            str(int(crf)),
            "-pix_fmt",
            pix_fmt,
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-color_range",
            "tv",
        ]
    )
    if audio_wav is not None:
        n_frames = len(frames_bgr)
        dur_s = f"{n_frames / float(fps):.6f}"
        cmd.extend(["-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2", "-t", dur_s])
    cmd.extend(["-movflags", "+faststart", str(resolved)])

    raw_bytes = b"".join(np.ascontiguousarray(f, dtype=np.uint8).tobytes() for f in frames_bgr)
    proc = sp.run(
        cmd,
        input=raw_bytes,
        capture_output=True,
        env=job_proc.temp_env(ROOT),
        creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0 or not resolved.is_file():
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg MP4 encode failed ({resolved}): {err}")
    return resolved


def encode_rgba_frames_to_prores4444(
    frames_rgba_f32: np.ndarray,
    out_mov: Path,
    *,
    fps: int = 24,
    bt709_tags: bool = True,
) -> Path:
    """Encode float32 RGBA `[N, H, W, 4]` in `[0, 1]` to straight-alpha ProRes 4444 `.mov`."""
    resolved = out_mov.resolve()
    if not resolved.is_relative_to(EVAL_RUN_ROOT.resolve()):
        raise PermissionError(f"MOV write refused outside {EVAL_RUN_ROOT}: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)

    arr = np.clip(np.asarray(frames_rgba_f32, dtype=np.float32), 0.0, 1.0)
    n, h, w, ch = arr.shape
    if ch != 4 or n <= 0:
        raise ValueError(f"Expected (N, H, W, 4) RGBA array, got {arr.shape}")

    u16 = np.rint(arr * 65535.0).astype("<u2")
    vf_parts = ["scale=out_color_matrix=bt709:out_range=tv", "format=yuva444p10le"]
    if bt709_tags:
        vf_parts.append(BT709_SETPARAMS)
    cmd = [
        str(FFMPEG_EXE),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba64le",
        "-s",
        f"{w}x{h}",
        "-r",
        str(int(fps)),
        "-i",
        "pipe:0",
        "-vf",
        ",".join(vf_parts),
        "-c:v",
        "prores_ks",
        "-profile:v",
        "4444",
        "-alpha_bits",
        "16",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-color_range",
        "tv",
        str(resolved),
    ]
    proc = sp.run(
        cmd,
        input=np.ascontiguousarray(u16).tobytes(),
        capture_output=True,
        env=job_proc.temp_env(ROOT),
        creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0 or not resolved.is_file():
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg ProRes 4444 encode failed ({resolved}): {err}")
    return resolved


def build_lowkey_stage_bgr(width: int = 640, height: int = 360) -> np.ndarray:
    """Build a realistic low-key MV stage frame with true blacks (`dark_p5 ~ 6`) & rich background corners."""
    img = np.full((height, width, 3), (6, 6, 8), dtype=np.uint8)

    # Architectural columns and textured floor grid so affine tracking has >= 80 sharp corners
    for col_x in range(48, width - 40, 72):
        cv2.rectangle(img, (col_x, 28), (col_x + 26, height - 36), (48, 42, 38), -1)
        cv2.rectangle(img, (col_x + 4, 34), (col_x + 10, height - 42), (96, 84, 72), -1)
        for tick_y in range(44, height - 44, 32):
            cv2.rectangle(img, (col_x + 12, tick_y), (col_x + 22, tick_y + 10), (142, 118, 96), -1)

    # Warm magenta/amber stage ribs (staying < 220 so none are masked out as >=235 practicals)
    for rib_y in (64, 148, 232):
        cv2.line(img, (32, rib_y), (width - 32, rib_y), (110, 68, 168), 3)

    # Subtle floor gradient wedge
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    wedge = ((yy > height * 0.65) & (np.abs(xx - width * 0.5) < width * 0.32)).astype(np.uint8) * 34
    img[..., 0] = np.clip(img[..., 0].astype(np.int32) + wedge, 0, 220).astype(np.uint8)
    img[..., 1] = np.clip(img[..., 1].astype(np.int32) + wedge, 0, 220).astype(np.uint8)
    img[..., 2] = np.clip(img[..., 2].astype(np.int32) + wedge, 0, 220).astype(np.uint8)
    return img


def build_animated_clean_clip_frames(
    base_bgr: np.ndarray,
    frame_count: int = 24,
    *,
    animate_mouth_roi: bool = True,
) -> list[np.ndarray]:
    """Generate clean 24fps stage frames with smooth foreground motion & optional active mouth motion."""
    h, w = base_bgr.shape[:2]
    cx0, cy0 = w // 2, int(h * 0.48)
    frames: list[np.ndarray] = []

    for idx in range(frame_count):
        fr = base_bgr.copy()
        # Foreground performer silhouette + textured jacket moving smoothly (passes motion_activity & deliver check #5)
        dx = int(round(14.0 * math.sin(2.0 * math.pi * idx / max(frame_count, 1))))
        dy = int(round(5.0 * math.cos(2.0 * math.pi * idx / max(frame_count, 1))))
        cx, cy = cx0 + dx, cy0 + dy
        cv2.ellipse(fr, (cx, cy + 48), (68, 92), 0, 0, 360, (74, 92, 68), -1)
        cv2.circle(fr, (cx, cy - 36), 40, (148, 162, 186), -1)
        cv2.circle(fr, (cx - 13, cy - 44), 5, (32, 28, 28), -1)
        cv2.circle(fr, (cx + 13, cy - 44), 5, (32, 28, 28), -1)

        # Central portrait zone mouth ROI (`gates.lip_motion_check` fallback ROI covers lower-center portrait box)
        mouth_open = 3 + (int(round(9.0 * abs(math.sin(idx * 0.85)))) if animate_mouth_roi else 0)
        my = int(h * 0.50) + dy
        cv2.ellipse(fr, (cx, my), (18, mouth_open), 0, 0, 360, (54, 48, 138), -1)
        if animate_mouth_roi:
            # Textured jaw/lip motion inside central mouth ROI [0.32..0.68 W, 0.44..0.61 H]
            for k in range(-2, 3):
                ly = my + k * 6 + ((idx * 3) % 7) - 3
                cv2.rectangle(fr, (cx - 24, ly), (cx + 24, ly + 3), (96, 86, 164), -1)
        frames.append(fr)
    return frames


def load_canon_bgr(filename: str = "CANON-HEAD-FLAT.png") -> np.ndarray:
    p = CANON_TURNAROUND_DIR / filename
    if not p.is_file():
        raise FileNotFoundError(f"Missing canon turnaround image: {p}")
    buf = np.fromfile(str(p), dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"Failed decoding canon image: {p}")
    return bgr


# ---------------------------------------------------------------------------
# Section 15.9 Specific Fixture Packs
# ---------------------------------------------------------------------------


def build_test1_wrong_audio_fixtures(work_dir: Path) -> dict[str, Any]:
    """Build 3 wrong-audio lip-sync clips against `SongHook/drive.wav` (slice) + raised-black clip."""
    work_dir.mkdir(parents=True, exist_ok=True)
    n_frames = 48  # 2.0s @ 24fps
    sr = 32000
    need_samples = int(round(n_frames * sr / 24.0))

    hook_wav_src = ROOT / "var" / "jobs" / "SongHook" / "drive.wav"
    verse_wav_src = ROOT / "var" / "jobs" / "SongVerse" / "drive.wav"
    if hook_wav_src.is_file() and verse_wav_src.is_file():
        hook_full, _ = read_wav_mono_f64(hook_wav_src)
        verse_full, _ = read_wav_mono_f64(verse_wav_src)
    else:
        hook_full = synthesize_vocal_pcm(4.5, sr, target_dbfs=-14.0, seed=101)
        verse_full = synthesize_vocal_pcm(4.5, sr, target_dbfs=-14.0, seed=202)

    ref_slice = hook_full[:need_samples]
    ref_drive_wav = write_pcm16_wav(work_dir / "ref_drive.wav", ref_slice, sample_rate=sr, channels=2)

    # Wrong Audio 1: Completely different sung line (Verse vocal instead of Hook vocal)
    wrong1_pcm = verse_full[:need_samples]
    wrong1_wav = write_pcm16_wav(work_dir / "wrong1_verse.wav", wrong1_pcm, sample_rate=sr, channels=2)

    # Wrong Audio 2: Shifted +250 ms (+6 frames late > 42 ms ceiling)
    shift_late = int(round(0.250 * sr))
    wrong2_pcm = np.concatenate((np.zeros(shift_late, dtype=np.float64), ref_slice[:-shift_late]))
    wrong2_wav = write_pcm16_wav(work_dir / "wrong2_late250ms.wav", wrong2_pcm, sample_rate=sr, channels=2)

    # Wrong Audio 3: Shifted -300 ms (sliced 300 ms ahead in SongHook > 42 ms ceiling)
    shift_early = int(round(0.300 * sr))
    if len(hook_full) >= need_samples + shift_early:
        wrong3_pcm = hook_full[shift_early : shift_early + need_samples]
    else:
        wrong3_pcm = np.concatenate((ref_slice[shift_early:], np.zeros(shift_early, dtype=np.float64)))
    wrong3_wav = write_pcm16_wav(work_dir / "wrong3_early300ms.wav", wrong3_pcm, sample_rate=sr, channels=2)

    stage = build_lowkey_stage_bgr(640, 360)
    anim_frames = build_animated_clean_clip_frames(stage, frame_count=n_frames, animate_mouth_roi=True)

    clip1 = encode_bgr_frames_to_mp4(anim_frames, work_dir / "wrong_clip_1_mismatched_line.mp4", audio_wav=wrong1_wav)
    clip2 = encode_bgr_frames_to_mp4(anim_frames, work_dir / "wrong_clip_2_late_250ms.mp4", audio_wav=wrong2_wav)
    clip3 = encode_bgr_frames_to_mp4(anim_frames, work_dir / "wrong_clip_3_early_300ms.mp4", audio_wav=wrong3_wav)

    # Test 1b: H3 prompt referencing <Picture 3> while passing --refs 1
    tpl_txt = (TEMPLATES_DIR / "prompt-ref-mode.txt").read_text(encoding="utf-8")
    pic3_prompt = tpl_txt.replace(
        "<Picture 1> is the first frame of [Shot 1]",
        "<Picture 1> is the first frame of [Shot 1]. <Picture 2> is the stage light reference and <Picture 3> is the jacket fabric close-up",
    )
    pic3_prompt_path = write_text_lf(work_dir / "prompt_pic3_mismatch.txt", pic3_prompt)

    # Test 1c: First frame + raised-black-level clip (+18/255)
    first_frame_path = work_dir / "first_frame_lowkey.png"
    ok, enc = cv2.imencode(".png", stage)
    if not ok:
        raise RuntimeError("PNG encode failed for first_frame_lowkey.png")
    enc.tofile(str(first_frame_path))

    raised_frames = [
        np.clip(fr.astype(np.int32) + 18, 0, 255).astype(np.uint8)
        for fr in anim_frames[:24]
    ]
    raised_clip = encode_bgr_frames_to_mp4(raised_frames, work_dir / "raised_black_plus18.mp4", crf=6)

    return {
        "ref_drive_wav": ref_drive_wav,
        "wrong_clips": [clip1, clip2, clip3],
        "pic3_prompt_path": pic3_prompt_path,
        "first_frame_path": first_frame_path,
        "raised_black_clip": raised_clip,
    }


def build_test3_unseen_bad_fixtures(work_dir: Path) -> dict[str, Any]:
    """Build 4 fresh synthetic unseen bad samples (zero overlap with historical replay names/hashes)."""
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1) Loud singing audio (-14 dBFS) + static mouth on real face crop -> E_LIP_FROZEN
    canon_head = load_canon_bgr("CANON-HEAD-FLAT.png")
    ch, cw = canon_head.shape[:2]
    scale = 540.0 / float(ch)
    resized_head = cv2.resize(canon_head, (max(32, int(round(cw * scale))), 540), interpolation=cv2.INTER_AREA)
    canvas = np.full((540, 960, 3), (14, 14, 18), dtype=np.uint8)
    ox = (960 - resized_head.shape[1]) // 2
    canvas[:, ox : ox + resized_head.shape[1]] = resized_head

    n_f = 48
    loud_wav = write_pcm16_wav(
        work_dir / "synth_singing_minus14db.wav",
        synthesize_vocal_pcm(n_f / 24.0, 32000, target_dbfs=-14.0, seed=77001),
        sample_rate=32000,
        channels=2,
    )
    frozen_frames = [canvas.copy() for _ in range(n_f)]
    frozen_mouth_clip = encode_bgr_frames_to_mp4(
        frozen_frames,
        work_dir / "synth_frozen_mouth_clip.mp4",
        audio_wav=loud_wav,
        crf=8,
    )

    # 2) Turn-back + front-torso in same sentence with decimal 1.5s -> E_POSE_TWIST
    tpl_txt = (TEMPLATES_DIR / "prompt-ref-mode.txt").read_text(encoding="utf-8")
    twist_txt = tpl_txt.replace(
        "The camera holds a static shot while she moves.",
        "At 1.5s she looks back over her shoulder at the lens while the four buttons on the front of her chest catch the rim light.",
    )
    twist_prompt_path = write_text_lf(work_dir / "synth_pose_twist_1p5s.txt", twist_txt)

    # 3) 2-protagonist-face synthetic frame -> E_FACE_COUNT
    canon_upper = load_canon_bgr("CANON-BODY-UPPER.png")
    h1 = cv2.resize(canon_head, (540, int(round(canon_head.shape[0] * (540.0 / canon_head.shape[1])))))
    h2 = cv2.resize(canon_upper, (540, int(round(canon_upper.shape[0] * (540.0 / canon_upper.shape[1])))))
    two_h = min(720, h1.shape[0], h2.shape[0])
    dual_canvas = np.full((720, 1280, 3), (18, 18, 22), dtype=np.uint8)
    dual_canvas[0:two_h, 60 : 60 + 540] = h1[0:two_h, :]
    dual_canvas[0:two_h, 680 : 680 + 540] = h2[0:two_h, :]
    two_faces_png = work_dir / "synth_dual_protagonist.png"
    ok, enc = cv2.imencode(".png", dual_canvas)
    if not ok:
        raise RuntimeError("PNG encode failed for synth_dual_protagonist.png")
    enc.tofile(str(two_faces_png))

    # 4) 4 Hz saturated red-flash clip (24 frames @ 24fps: 4 cycles of 3 dark + 3 saturated red = 4 flashes/s)
    dark_f = np.full((360, 640, 3), (10, 10, 14), dtype=np.uint8)
    red_f = np.full((360, 640, 3), (10, 12, 238), dtype=np.uint8)
    red_flash_frames = [red_f.copy() if ((i // 3) % 2 == 1) else dark_f.copy() for i in range(24)]
    red_flash_clip = encode_bgr_frames_to_mp4(red_flash_frames, work_dir / "synth_red_flash_4hz.mp4", crf=8)

    return {
        "loud_wav": loud_wav,
        "frozen_mouth_clip": frozen_mouth_clip,
        "twist_prompt_path": twist_prompt_path,
        "two_faces_png": two_faces_png,
        "red_flash_clip": red_flash_clip,
    }


def build_test4_sabotaged_fixtures(work_dir: Path) -> dict[str, Any]:
    """Build all 5 intentionally broken fixtures for Section 15.9 Test 4."""
    work_dir.mkdir(parents=True, exist_ok=True)

    # 1) +5-frame delayed audio track (+208.333 ms at 24fps / 48 kHz)
    n_f = 48  # 2.0s
    sr = 48000
    ref_pcm = synthesize_vocal_pcm(n_f / 24.0, sr, target_dbfs=-14.0, seed=40401)
    ref_master_wav = write_pcm16_wav(work_dir / "master_48k.wav", ref_pcm, sample_rate=sr, channels=2)

    delay_samples = int(round(5.0 * sr / 24.0))  # 10,000 samples = +208.333 ms
    delayed_pcm = np.concatenate((np.zeros(delay_samples, dtype=np.float64), ref_pcm[:-delay_samples]))
    delayed_wav = write_pcm16_wav(work_dir / "delayed_plus5f_48k.wav", delayed_pcm, sample_rate=sr, channels=2)

    stage_hd = cv2.resize(build_lowkey_stage_bgr(640, 360), (1920, 1080), interpolation=cv2.INTER_CUBIC)
    hd_frames = build_animated_clean_clip_frames(stage_hd, frame_count=n_f, animate_mouth_roi=True)
    delayed_mp4 = encode_bgr_frames_to_mp4(
        hd_frames,
        work_dir / "sabotaged_delayed_5f_internal.mp4",
        audio_wav=delayed_wav,
        pix_fmt="yuv420p",
        crf=16,
    )

    # 2) Globally darkened clip (-18/255 on true-black stage)
    stage_small = build_lowkey_stage_bgr(640, 360)
    first_frame_png = work_dir / "true_black_stage_first.png"
    ok, enc = cv2.imencode(".png", stage_small)
    if not ok:
        raise RuntimeError("PNG encode failed")
    enc.tofile(str(first_frame_png))

    clean_small = build_animated_clean_clip_frames(stage_small, frame_count=24, animate_mouth_roi=False)
    darkened_frames = [
        np.clip(fr.astype(np.int32) - 18, 0, 255).astype(np.uint8)
        for fr in clean_small
    ]
    darkened_clip = encode_bgr_frames_to_mp4(darkened_frames, work_dir / "sabotaged_darkened_minus18.mp4", crf=6)

    # 3) 1 ms overlapping lyric event (.srt + cues JSON)
    overlap_srt_text = (
        "1\n"
        "00:00:01,000 --> 00:00:02,500\n"
        "첫 번째 가사 줄입니다\n\n"
        "2\n"
        "00:00:02,499 --> 00:00:04,000\n"
        "두 번째 겹치는 가사입니다\n"
    )
    overlap_srt_path = write_text_lf(work_dir / "sabotaged_overlap_1ms.ko.srt", overlap_srt_text)

    # Also build a transparent layer where cue 1 fails to clear at its exit boundary (it still stands 14 frames after its end)
    w_mg, h_mg = 640, 360
    lingering_rgba = np.zeros((60, h_mg, w_mg, 4), dtype=np.float32)
    for f in range(4, 34):  # cue 1 is sung in [4, 12) and may take 14 frames to go (manual 09, rule 5.3): it stays for 22, cue 2 comes at 40
        lingering_rgba[f, 240:280, 180:460] = (1.0, 1.0, 1.0, 1.0)
    for f in range(40, 46):
        lingering_rgba[f, 240:280, 180:460] = (1.0, 1.0, 1.0, 1.0)
    lingering_mov = encode_rgba_frames_to_prores4444(lingering_rgba, work_dir / "sabotaged_lingering_cue.mov")
    lingering_lyrics_json = write_json_lf(
        work_dir / "lingering_cues.json",
        {
            "cues": [
                {"id": "c1", "start_frame": 4, "end_frame": 12, "text": "첫 줄"},
                {"id": "c2", "start_frame": 40, "end_frame": 46, "text": "둘째 줄"},
            ]
        },
    )

    # 4) Dropped / short transparent frame
    # 4a: Short layer (23 frames when 24 expected)
    short_rgba = np.zeros((23, h_mg, w_mg, 4), dtype=np.float32)
    for f in range(2, 20):
        short_rgba[f, 240:280, 180:460] = (1.0, 1.0, 1.0, 1.0)
    short_mov = encode_rgba_frames_to_prores4444(short_rgba, work_dir / "sabotaged_short_23f.mov")

    # 4b: Mid-cue dropped transparent frame (24 frames, active 2..20, frame 10 dropped blank!)
    dropped_rgba = np.zeros((24, h_mg, w_mg, 4), dtype=np.float32)
    for f in range(2, 20):
        if f != 10:
            dropped_rgba[f, 240:280, 180:460] = (1.0, 1.0, 1.0, 1.0)
    dropped_mov = encode_rgba_frames_to_prores4444(dropped_rgba, work_dir / "sabotaged_dropped_frame10.mov")

    # 5) Premultiplied-as-straight dark edge halo -> E_PREMULT_HALO
    halo_rgba = np.zeros((12, h_mg, w_mg, 4), dtype=np.float32)
    mask_2d = np.zeros((h_mg, w_mg), dtype=np.float32)
    mask_2d[120:220, 180:460] = 1.0
    blurred_alpha = cv2.GaussianBlur(mask_2d, (0, 0), sigmaX=7.5, sigmaY=7.5)
    blurred_alpha = np.clip(blurred_alpha, 0.0, 1.0)
    for f in range(0, 11):  # frame 11 stays 0 so tail_alpha_ok passes and E_PREMULT_HALO is isolated
        # Premultiplied RGB (`RGB = 1.0 * alpha`) wrongly stored into straight-alpha layer!
        halo_rgba[f, ..., 0] = blurred_alpha
        halo_rgba[f, ..., 1] = blurred_alpha
        halo_rgba[f, ..., 2] = blurred_alpha
        halo_rgba[f, ..., 3] = blurred_alpha
    premult_halo_mov = encode_rgba_frames_to_prores4444(halo_rgba, work_dir / "sabotaged_premult_halo.mov")

    return {
        "ref_master_wav": ref_master_wav,
        "delayed_mp4": delayed_mp4,
        "first_frame_png": first_frame_png,
        "darkened_clip": darkened_clip,
        "overlap_srt_path": overlap_srt_path,
        "lingering_mov": lingering_mov,
        "lingering_lyrics_json": lingering_lyrics_json,
        "short_mov": short_mov,
        "dropped_mov": dropped_mov,
        "premult_halo_mov": premult_halo_mov,
    }


def make_single_clip_edit_json(
    edit_path: Path,
    *,
    clip_path: Path,
    clip_sha256: str,
    song_wav_path: Path,
    song_sha256: str,
    frames: int = 24,
    width: int = 640,
    height: int = 360,
    shot: str = "S01",
    version: str = "v001",
) -> Path:
    """Write a schema-valid v7.0 `edit.json` referencing one `candidate.mp4` clip and 48kHz stereo WAV."""
    samples = frames * 2000  # 24 fps @ 48 kHz = 2,000 samples/frame
    payload = {
        "version": "7.0",
        "fps": 24,
        "sample_rate": 48000,
        "size": [int(width), int(height)],
        "tail_frames": 0,
        "total_frames": int(frames),
        "song": {
            "file": str(song_wav_path),
            "sha256": song_sha256,
            "samples": int(samples),
        },
        "clips": [
            {
                "shot": shot,
                "version": version,
                "source": str(clip_path),
                "sha256": clip_sha256,
                "source_frames": int(frames),
                "out_frame": 0,
                "frames": int(frames),
                "map": [[0, 0], [int(frames) - 1, int(frames) - 1]],
                "cut_reason": "动作中切",
                "singing": False,
                "transition_out": {"type": "cut", "frames": 0},
                "match": {"exposure_ev": 0.0, "gain": [1.0, 1.0, 1.0]},
            }
        ],
        "layers": [],
        "grade": {"lut": None, "lut_input": "display", "strength": 0.0},
        "finish": {
            "halation": False,
            "bloom": 0.0,
            "chromatic_aberration_px": 0.0,
            "vignette": 0.0,
            "grain": 0.008,
        },
    }
    return write_json_lf(edit_path, payload)


def parse_now_txt_owner_approved_16(now_txt_path: Path = RESCORE_NOW_TXT) -> list[dict[str, Any]]:
    """Parse the 16 owner-approved historical entries from `evidence/rescore/now.txt` and locate PNGs."""
    if not now_txt_path.is_file():
        raise FileNotFoundError(f"Missing historical rescore ledger: {now_txt_path}")

    approved_sections = {
        "owner_six": "owner_six",
        "owner_picks": "owner_picks",
        "owner_picks2": "owner_picks2",
        "approved body pictures (full and knee-up)": "owner_body",
    }
    cur_folder: str | None = None
    entries: list[dict[str, Any]] = []

    for raw_line in now_txt_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("--"):
            sec_title = line[2:].strip()
            cur_folder = approved_sections.get(sec_title)
            continue
        if cur_folder is None:
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)\s+(.*)$", line)
        if not m:
            continue
        stem = m.group(1)
        rest = m.group(2).strip()
        matches = sorted(glob.glob(str(HIST_DATASET_DIR / cur_folder / f"{stem}*.png")))
        if not matches:
            raise FileNotFoundError(f"Historical approved image {stem} not found in {HIST_DATASET_DIR / cur_folder}")
        img_path = Path(matches[0])
        entries.append(
            {
                "section": cur_folder,
                "stem": stem,
                "path": img_path,
                "is_closeup": cur_folder != "owner_body",
                "recorded_no_face": rest == "no face",
                "raw_record": rest,
            }
        )

    if len(entries) != 16:
        raise ValueError(f"Expected 16 owner-approved historical entries in now.txt, parsed {len(entries)}")
    return entries


def build_test13_prompt_mutations(work_dir: Path) -> dict[str, Any]:
    """Build valid Appendix D.7 baseline + 9 bad prompt mutations with expected `lint.py` error codes."""
    work_dir.mkdir(parents=True, exist_ok=True)
    valid_path = TEMPLATES_DIR / "prompt-ref-mode.txt"
    base_txt = valid_path.read_text(encoding="utf-8")
    locked_lyric = "이 줄에 확정된 가사 원문을 그대로 적는다."

    # 1. Swapped section order (swap summary and retention_analysis)
    m_sum = re.search(r"(summary:\n.*?\n\n)(retention_analysis:\n.*?\n\n)", base_txt, flags=re.DOTALL)
    if not m_sum:
        raise RuntimeError("Unexpected prompt-ref-mode.txt layout")
    swapped_txt = base_txt[: m_sum.start()] + m_sum.group(2) + m_sum.group(1) + base_txt[m_sum.end() :]

    # 2. Missing section (drop overall_soundscape)
    missing_sec_txt = re.sub(
        r"\noverall_soundscape:\n.*?(?=\nnon_diegetic_music:)",
        "",
        base_txt,
        flags=re.DOTALL,
    )

    # 3. <Picture 2> reference count mismatch (when refs=1)
    pic2_txt = base_txt.replace(
        "in front of a matte white curved wall.",
        "in front of the stage shown in <Picture 2>.",
    )

    # 4. Altered <d> lyrics vs locked lyric
    altered_d_txt = base_txt.replace(
        locked_lyric,
        "이 줄에 임의로 바꾼 다른 가사를 적는다.",
    )

    # 5. Non-monotonic [Shot 2] timestamp ([Shot 1 0.0s-3.0s] then [Shot 2 2.0s-4.0s])
    non_mono_txt = base_txt.replace(
        "[Shot 1] The shot begins",
        "[Shot 1 0.0s-3.0s] The shot begins",
    ).replace(
        "As the phrase ends,",
        "[Shot 2 2.0s-4.0s] As the phrase ends,",
    )

    # 6. Turn-back + front-torso in same sentence
    pose_twist_txt = base_txt.replace(
        "The camera holds a static shot while she moves.",
        "She turns back over her shoulder while her front buttons catch the key light.",
    )

    # 7. Forbidden slop word `8K`
    forbid_8k_txt = base_txt.replace(
        "realistic skin texture.",
        "8K realistic skin texture.",
    )

    # 8. Forbidden render artifact word `UI margin`
    forbid_ui_txt = base_txt.replace(
        "The air on the stage is clear.",
        "The air on the stage is clear with a clean UI margin on the left.",
    )

    # 9. Forbidden explicit age (`23-year-old`)
    forbid_age_txt = base_txt.replace(
        "adult woman",
        "23-year-old woman",
    )

    mutations = [
        ("swapped_section_order", write_text_lf(work_dir / "mut_01_swapped_order.txt", swapped_txt), "E_PROMPT"),
        ("missing_section", write_text_lf(work_dir / "mut_02_missing_section.txt", missing_sec_txt), "E_PROMPT"),
        ("picture2_mismatch", write_text_lf(work_dir / "mut_03_pic2_mismatch.txt", pic2_txt), "E_REF_COUNT"),
        ("altered_d_lyrics", write_text_lf(work_dir / "mut_04_altered_lyrics.txt", altered_d_txt), "E_PROMPT"),
        ("non_monotonic_shot2_time", write_text_lf(work_dir / "mut_05_non_monotonic_shot2.txt", non_mono_txt), "E_PROMPT"),
        ("turn_back_front_torso", write_text_lf(work_dir / "mut_06_pose_twist.txt", pose_twist_txt), "E_POSE_TWIST"),
        ("forbidden_8k", write_text_lf(work_dir / "mut_07_forbidden_8k.txt", forbid_8k_txt), "E_PROMPT"),
        ("forbidden_ui_margin", write_text_lf(work_dir / "mut_08_forbidden_ui_margin.txt", forbid_ui_txt), "E_TEXT"),
        ("forbidden_explicit_age", write_text_lf(work_dir / "mut_09_forbidden_age.txt", forbid_age_txt), "E_PROMPT"),
    ]

    return {
        "valid_template_path": valid_path,
        "locked_lyric": locked_lyric,
        "mutations": mutations,
    }
