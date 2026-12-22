"""LMV 7.0 Waveform Cross-Correlation, Bilabial Checkpoint Analyzer & Cut-to-Beat Report.

Implements Canonical Spec v2.0 Ch 6.1, Ch 7.3, Ch 11.8 #3, and Appendix C (F10):
- `waveform_xcorr`: decodes mono float32 PCM via local FFmpeg and computes FFT waveform
  cross-correlation with exact local-overlap energy normalization (NEVER onset-envelope
  correlation, per F10).
- `parse_word_lrc` & `find_bilabials`: parses word/syllable LRC timestamps and flags every
  closed-lip consonant checkpoint (`KO` Hangul initial/final `ㅁ ㅂ ㅍ ㅃ` via Unicode Jamo
  decomposition `ord(ch) - 0xAC00`, plus `ZH`/`EN` `b`, `p`, `m`) with exact 24 fps frame
  index and `±42 ms` (`±1` frame) tolerance window.
- `cut_beat_report`: reports cut-to-nearest-beat offset distribution paired with the
  automatic half-beat shifted control group (Section 7.3). Strictly report-only.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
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

import numpy as np  # noqa: E402

FFMPEG = ROOT / "system" / "media" / "bin" / "ffmpeg.exe"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# Unicode Hangul Syllable decomposition tables (U+AC00 .. U+D7A3)
HANGUL_BASE = 0xAC00
HANGUL_LAST = 0xD7A3
CHOSEONG = (
    "ㄱ", "ㄲ", "ㄴ", "ㄷ", "ㄸ", "ㄹ", "ㅁ", "ㅂ", "ㅃ", "ㅅ",
    "ㅆ", "ㅇ", "ㅈ", "ㅉ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ",
)
JUNGSEONG = (
    "ㅏ", "ㅐ", "ㅑ", "ㅒ", "ㅓ", "ㅔ", "ㅕ", "ㅖ", "ㅗ", "ㅘ",
    "ㅙ", "ㅚ", "ㅛ", "ㅜ", "ㅝ", "ㅞ", "ㅟ", "ㅠ", "ㅡ", "ㅢ", "ㅣ",
)
JONGSEONG = (
    "", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ",
    "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ", "ㅅ",
    "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ",
)

KO_BILABIAL_INITIALS: dict[int, str] = {6: "ㅁ", 7: "ㅂ", 8: "ㅃ", 17: "ㅍ"}
KO_BILABIAL_FINALS: dict[int, str] = {
    16: "ㅁ",
    17: "ㅂ",
    26: "ㅍ",
    10: "ㅁ",  # ㄻ -> [ㅁ]
    14: "ㅍ",  # ㄿ -> [ㅂ/ㅍ]
    18: "ㅂ",  # ㅄ -> [ㅂ]
}
KO_COMPAT_BILABIALS: set[str] = {"ㅁ", "ㅂ", "ㅃ", "ㅍ"}

# Common Mandarin Hanzi with bilabial initials (b, p, m) for unannotated ZH lyrics
_ZH_B_CHARS = (
    "八巴拔把爸罢白百柏摆败拜班般颁斑搬板版办半伴扮瓣帮邦榜膀傍包胞宝饱保堡报抱豹暴爆"
    "杯悲碑北贝备背倍被辈奔本笨崩逼鼻比彼笔鄙币必毕闭庇碧蔽壁避臂边编鞭扁便变遍辨辩标"
    "彪表憋别瘪宾滨冰兵丙柄饼并病拨波玻剥播脖伯驳帛泊勃博搏膊薄卜补捕不布步怖部簿"
)
_ZH_P_CHARS = (
    "趴啪爬帕怕拍排牌徘派攀盘判叛盼庞旁耪胖抛咆刨袍跑泡胚陪培赔佩配喷盆砰烹澎朋棚蓬鹏"
    "捧碰批披劈皮枇毗疲啤琵脾匹痞屁僻譬篇偏片骗飘漂瓢票撇瞥拼贫频品聘乒平评凭坪苹屏瓶"
    "萍坡泼颇婆迫破魄剖扑铺仆葡菩蒲朴圃普谱曝"
)
_ZH_M_CHARS = (
    "妈麻马玛码蚂蚁骂吗埋买迈麦卖脉蛮满曼漫慢忙芒盲茫猫毛矛茅锚卯茂冒贸帽貌么没枚玫眉"
    "莓梅媒煤霉每美镁妹昧媚门闷们氓蒙盟朦猛梦眯迷谜醚糜靡米秘密觅泌蜜眠绵棉免勉娩冕缅"
    "面苗描瞄秒渺缈妙庙灭民抿皿敏名明鸣铭瞑命谬摸摹模膜摩磨蘑魔抹末沫陌莫寞漠墨默谋眸"
    "某母亩牡姆拇木目沐牧穆幕慕暮募"
)
ZH_BILABIAL_MAP: dict[str, str] = {}
for _c in _ZH_B_CHARS:
    ZH_BILABIAL_MAP[_c] = "b"
for _c in _ZH_P_CHARS:
    ZH_BILABIAL_MAP[_c] = "p"
for _c in _ZH_M_CHARS:
    ZH_BILABIAL_MAP[_c] = "m"

# English silent-b / silent-p lexical exclusions (Manual 01 §3.4: e.g. 'climb')
EN_SILENT_FINAL_MB = {
    "bomb", "bombs", "climb", "climbed", "climbing", "climbs", "comb", "combed",
    "combs", "crumb", "crumbs", "dumb", "lamb", "lambs", "limb", "limbs", "numb",
    "plumb", "plumber", "succumb", "thumb", "thumbs", "tomb", "tombs", "womb",
}
EN_SILENT_B_WORDS = {"debt", "debts", "doubt", "doubts", "doubted", "subtle", "subtly"}
EN_SILENT_P_WORDS = {"corps", "coup", "coups", "receipt", "receipts"}

_LRC_META_RE = re.compile(r"^\s*\[([A-Za-z_][A-Za-z0-9_-]*):(.*)\]\s*$")
_LRC_LINE_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2}(?:\.\d{1,4})?)\]")
_LRC_WORD_TAG_RE = re.compile(r"<(\d{1,3}):(\d{2}(?:\.\d{1,4})?)>")
_STRIP_PUNCT = " \t\r\n.,!?;:'\"()[]{}<>-—–…·，。！？；：、（）【】《》“”‘’"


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


def decode_mono_f32(media: str | os.PathLike[str] | np.ndarray, rate: int = 48000) -> np.ndarray:
    """Decode an audio/video file via FFmpeg into a 1-D mono float32 PCM NumPy array."""
    if isinstance(media, np.ndarray):
        arr = np.asarray(media, dtype=np.float32)
        if arr.ndim == 2:
            arr = arr.mean(axis=1, dtype=np.float32)
        return arr.reshape(-1)
    path = Path(media)
    if not path.is_file():
        raise FileNotFoundError(f"Media file not found: {path}")
    if not FFMPEG.is_file():
        raise FileNotFoundError(f"FFmpeg binary not found: {FFMPEG}")
    if rate <= 0:
        raise ValueError(f"Invalid sample rate: {rate}")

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
        str(int(rate)),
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
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg PCM decode failed for {path}: {err_msg}")
    if len(proc.stdout) % 4 != 0:
        raw = proc.stdout[: len(proc.stdout) - (len(proc.stdout) % 4)]
    else:
        raw = proc.stdout
    return np.frombuffer(raw, dtype="<f4").copy()


def _next_pow2(n: int) -> int:
    p = 1
    while p < n:
        p <<= 1
    return p


def waveform_xcorr(
    ref_media: str | os.PathLike[str] | np.ndarray,
    target_media: str | os.PathLike[str] | np.ndarray,
    rate: int = 48000,
    max_lag_s: float | None = 0.5,
) -> dict[str, Any]:
    """Compute time-domain waveform cross-correlation via FFT (NEVER onset-envelope, per F10).

    Sign convention:
    - `lag_samples > 0`: `target_media` lags behind `ref_media` by `lag_samples`
      (`target[n] ~= ref[n - lag_samples]`).
    - `lag_samples < 0`: `target_media` leads `ref_media` (e.g. `target` is a slice starting
      at sample `-lag_samples` inside `ref_media`).

    Returns `lag_samples`, `lag_ms`, `lag_frames_24fps`, and `peak_correlation`.
    """
    if rate <= 0:
        raise ValueError(f"rate must be positive, got {rate}")

    x = decode_mono_f32(ref_media, rate=rate)
    y = decode_mono_f32(target_media, rate=rate)
    lx = int(x.shape[0])
    ly = int(y.shape[0])
    if lx == 0 or ly == 0:
        raise ValueError(f"Empty audio waveform: ref={lx} samples, target={ly} samples")

    peak_x = float(np.max(np.abs(x)))
    peak_y = float(np.max(np.abs(y)))
    silence_floor = 1e-5
    if peak_x < 1e-7 or peak_y < 1e-7:
        return {
            "method": "fft_waveform_xcorr",
            "sample_rate": int(rate),
            "ref_samples": lx,
            "target_samples": ly,
            "lag_samples": 0,
            "lag_samples_sub": 0.0,
            "lag_ms": 0.0,
            "lag_frames_24fps": 0.0,
            "peak_correlation": 0.0,
            "warning": "silent_waveform",
        }

    # Trim leading/trailing digital silence on target while tracking exact head offset `h`
    # so silence never dilutes overlap normalization (F10 safeguard) and exact lag is preserved.
    thresh_y = max(silence_floor, peak_y * 1e-3)
    active_idx = np.flatnonzero(np.abs(y) > thresh_y)
    if active_idx.size > 0:
        h = int(active_idx[0])
        tail_end = int(active_idx[-1]) + 1
        y_act = y[h:tail_end]
    else:
        h = 0
        y_act = y
    m = int(y_act.shape[0])

    x64 = x.astype(np.float64, copy=False)
    y64 = y_act.astype(np.float64, copy=False)
    x64 = x64 - float(np.mean(x64))
    y64 = y64 - float(np.mean(y64))

    # Relation between alignment shift `delta` (matching y_act[k] against x[k + delta])
    # and true lag `d` (where y[n] ~= x[n - d]): delta = h - d  <=>  d = h - delta.
    if max_lag_s is not None:
        if max_lag_s < 0:
            raise ValueError(f"max_lag_s must be >= 0 or None, got {max_lag_s}")
        max_lag = int(round(float(max_lag_s) * rate))
        d_min = -max_lag
        d_max = max_lag
    else:
        d_min = -(lx - 1)
        d_max = ly - 1

    delta_min = max(-(m - 1), h - d_max)
    delta_max = min(lx - 1, h - d_min)
    if delta_min > delta_max:
        delta_min = max(-(m - 1), -lx + 1)
        delta_max = min(lx - 1, m - 1)

    n_fft = _next_pow2(lx + m)
    fx = np.fft.rfft(x64, n=n_fft)
    fy = np.fft.rfft(y64, n=n_fft)
    raw_corr = np.fft.irfft(fx * np.conj(fy), n=n_fft)

    deltas = np.arange(delta_min, delta_max + 1, dtype=np.int64)
    fft_indices = np.where(deltas >= 0, deltas, n_fft + deltas)
    numer = raw_corr[fft_indices]

    # Exact local overlap energy denominator via prefix sums
    cs_x2 = np.empty(lx + 1, dtype=np.float64)
    cs_x2[0] = 0.0
    np.cumsum(x64 * x64, out=cs_x2[1:])

    cs_y2 = np.empty(m + 1, dtype=np.float64)
    cs_y2[0] = 0.0
    np.cumsum(y64 * y64, out=cs_y2[1:])

    m0 = np.maximum(0, -deltas)
    m1 = np.minimum(m, lx - deltas)
    overlap = m1 - m0
    x0 = m0 + deltas
    x1 = m1 + deltas

    ex = cs_x2[x1] - cs_x2[x0]
    ey = cs_y2[m1] - cs_y2[m0]
    denom = np.sqrt(np.maximum(ex * ey, 0.0))

    min_overlap = max(16, min(m, lx, int(0.1 * min(m, lx))))
    overlap_f = np.maximum(overlap, 1).astype(np.float64)
    min_energy_x = 1e-10 * overlap_f
    min_energy_y = 1e-10 * overlap_f
    valid = (overlap >= min_overlap) & (ex > min_energy_x) & (ey > min_energy_y) & (denom > 1e-12)

    scores = np.full(deltas.shape, -2.0, dtype=np.float64)
    scores[valid] = np.clip(numer[valid] / denom[valid], -1.0, 1.0)

    if not np.any(valid):
        return {
            "method": "fft_waveform_xcorr",
            "sample_rate": int(rate),
            "ref_samples": lx,
            "target_samples": ly,
            "lag_samples": 0,
            "lag_samples_sub": 0.0,
            "lag_ms": 0.0,
            "lag_frames_24fps": 0.0,
            "peak_correlation": 0.0,
            "warning": "no_active_overlap",
        }

    best_idx = int(np.argmax(scores))
    best_delta = int(deltas[best_idx])
    peak_corr = float(scores[best_idx])

    # Parabolic 3-point sub-sample peak refinement
    sub_offset = 0.0
    if 0 < best_idx < len(scores) - 1 and valid[best_idx - 1] and valid[best_idx + 1]:
        s_prev = float(scores[best_idx - 1])
        s_curr = peak_corr
        s_next = float(scores[best_idx + 1])
        curvature = s_prev - 2.0 * s_curr + s_next
        if curvature < -1e-12:
            frac = 0.5 * (s_prev - s_next) / curvature
            if -0.5 <= frac <= 0.5:
                sub_offset = frac

    delta_sub = float(best_delta) + sub_offset
    lag_samples = int(h - best_delta)
    lag_samples_sub = float(h) - delta_sub
    lag_ms = round(lag_samples_sub * 1000.0 / float(rate), 4)
    lag_frames_24fps = round(lag_samples_sub * 24.0 / float(rate), 4)

    return {
        "method": "fft_waveform_xcorr",
        "sample_rate": int(rate),
        "ref_samples": lx,
        "target_samples": ly,
        "trimmed_head_samples": h,
        "lag_samples": lag_samples,
        "lag_samples_sub": round(lag_samples_sub, 4),
        "lag_ms": lag_ms,
        "lag_frames_24fps": lag_frames_24fps,
        "peak_correlation": round(peak_corr, 6),
    }


def _mmss_to_sec(mm: str, ss: str) -> float:
    return int(mm) * 60.0 + float(ss)


def parse_word_lrc(lrc_path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Parse an inline word/syllable LRC (or line LRC / word JSON) into timed word dicts."""
    path = Path(lrc_path)
    if not path.is_file():
        raise FileNotFoundError(f"LRC file not found: {path}")

    raw_text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        payload = json.loads(raw_text)
        return _normalize_word_json(payload)

    parsed_lines: list[tuple[float, str]] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _LRC_META_RE.match(line):
            continue
        line_tags = list(_LRC_LINE_TAG_RE.finditer(line))
        if not line_tags:
            continue
        body = line[line_tags[-1].end() :]
        for m in line_tags:
            t_line = _mmss_to_sec(m.group(1), m.group(2))
            parsed_lines.append((t_line, body))

    parsed_lines.sort(key=lambda item: item[0])
    words: list[dict[str, Any]] = []

    for line_idx, (line_start, body) in enumerate(parsed_lines):
        next_line_start = (
            parsed_lines[line_idx + 1][0] if line_idx + 1 < len(parsed_lines) else None
        )
        inline_tags = list(_LRC_WORD_TAG_RE.finditer(body))
        if inline_tags:
            # Handle optional leading text before first <mm:ss.xx> tag
            prefix = body[: inline_tags[0].start()]
            if prefix.strip(_STRIP_PUNCT):
                first_t = _mmss_to_sec(inline_tags[0].group(1), inline_tags[0].group(2))
                t0 = min(line_start, first_t)
                words.append(
                    {
                        "index": len(words),
                        "line_index": line_idx,
                        "raw_text": prefix,
                        "text": prefix.strip(_STRIP_PUNCT),
                        "start": round(t0, 4),
                        "end": round(max(t0, first_t), 4),
                    }
                )
            for idx_tag, tag_m in enumerate(inline_tags):
                t_start = _mmss_to_sec(tag_m.group(1), tag_m.group(2))
                seg_start = tag_m.end()
                if idx_tag + 1 < len(inline_tags):
                    next_m = inline_tags[idx_tag + 1]
                    seg_end = next_m.start()
                    t_end = _mmss_to_sec(next_m.group(1), next_m.group(2))
                else:
                    seg_end = len(body)
                    if next_line_start is not None and next_line_start > t_start:
                        t_end = min(next_line_start, t_start + 0.5)
                    else:
                        t_end = t_start + 0.3
                raw_tok = body[seg_start:seg_end]
                clean_tok = raw_tok.strip(_STRIP_PUNCT)
                if not clean_tok:
                    continue
                if t_end < t_start:
                    t_end = t_start
                words.append(
                    {
                        "index": len(words),
                        "line_index": line_idx,
                        "raw_text": raw_tok,
                        "text": clean_tok,
                        "start": round(t_start, 4),
                        "end": round(t_end, 4),
                    }
                )
        else:
            clean_line = body.strip()
            if not clean_line:
                continue
            if next_line_start is not None and next_line_start > line_start:
                t_end = min(next_line_start, line_start + 5.0)
            else:
                t_end = line_start + 2.0
            words.append(
                {
                    "index": len(words),
                    "line_index": line_idx,
                    "raw_text": body,
                    "text": clean_line,
                    "start": round(line_start, 4),
                    "end": round(t_end, 4),
                }
            )
    return words


def _normalize_word_json(payload: Any) -> list[dict[str, Any]]:
    items: list[Mapping[str, Any]] = []
    if isinstance(payload, list):
        for entry in payload:
            if isinstance(entry, Mapping):
                if isinstance(entry.get("words"), list):
                    for w in entry["words"]:
                        if isinstance(w, Mapping):
                            items.append(w)
                else:
                    items.append(entry)
    elif isinstance(payload, Mapping):
        tracks = payload.get("tracks")
        if isinstance(tracks, Mapping) and isinstance(tracks.get("words"), list):
            items = [w for w in tracks["words"] if isinstance(w, Mapping)]
        elif isinstance(payload.get("words"), list):
            items = [w for w in payload["words"] if isinstance(w, Mapping)]
        elif isinstance(payload.get("cues"), list):
            for cue in payload["cues"]:
                if isinstance(cue, Mapping) and isinstance(cue.get("words"), list):
                    for w in cue["words"]:
                        if isinstance(w, Mapping):
                            items.append(w)

    out: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        raw_tok = str(item.get("text") or item.get("w") or item.get("word") or "")
        clean_tok = raw_tok.strip(_STRIP_PUNCT)
        if not clean_tok:
            continue
        t_start = float(item.get("start", item.get("start_s", 0.0)))
        t_end = float(item.get("end", item.get("end_s", t_start)))
        entry: dict[str, Any] = {
            "index": idx,
            "line_index": int(item.get("line_index", 0)),
            "raw_text": raw_tok,
            "text": clean_tok,
            "start": round(t_start, 4),
            "end": round(max(t_start, t_end), 4),
        }
        if "pinyin" in item:
            entry["pinyin"] = str(item["pinyin"])
        if "lang" in item:
            entry["lang"] = str(item["lang"])
        out.append(entry)
    return out


def decompose_hangul(ch: str) -> tuple[int, int, int] | None:
    """Return `(choseong_idx, jungseong_idx, jongseong_idx)` via `ord(ch) - 0xAC00`, or None."""
    if len(ch) != 1:
        return None
    cp = ord(ch)
    if HANGUL_BASE <= cp <= HANGUL_LAST:
        code = cp - HANGUL_BASE
        cho = code // 588
        jung = (code % 588) // 28
        jong = code % 28
        return (cho, jung, jong)
    return None


def _is_cjk_ideograph(ch: str) -> bool:
    cp = ord(ch)
    return (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF)


def _extract_english_bilabials(
    word: str, t_start: float, t_end: float
) -> list[tuple[str, str, float]]:
    """Return `(consonant, position, time_s)` for pronounced bilabials in an ASCII word."""
    low = word.lower()
    alpha_only = re.sub(r"[^a-z]", "", low)
    if not alpha_only:
        return []

    dur = max(0.0, t_end - t_start)
    n = len(alpha_only)
    hits: list[tuple[str, str, float]] = []
    i = 0
    while i < n:
        ch = alpha_only[i]
        # Collapse double bilabials ('mm', 'bb', 'pp') into a single closure
        run_end = i + 1
        while run_end < n and alpha_only[run_end] == ch:
            run_end += 1

        if ch in ("b", "p", "m"):
            skip = False
            if ch == "p":
                # 'ph' is labiodental /f/
                if run_end < n and alpha_only[run_end] == "h":
                    skip = True
                # Word-initial silent 'ps', 'pn', 'pt' (psychology, pneumonia, pterodactyl)
                elif i == 0 and run_end < n and alpha_only[run_end] in ("s", "n", "t"):
                    skip = True
                elif alpha_only in EN_SILENT_P_WORDS:
                    skip = True
            elif ch == "b":
                # Silent final/inflected '-mb' (climb, bomb, thumb, etc.)
                if i > 0 and alpha_only[i - 1] == "m" and alpha_only in EN_SILENT_FINAL_MB:
                    skip = True
                elif i > 0 and alpha_only[i - 1] == "m" and run_end == n:
                    skip = True
                elif alpha_only in EN_SILENT_B_WORDS:
                    skip = True

            if not skip:
                if n == 1:
                    # Single letter token (e.g. 'M' /em/ vs 'B' /bi:/, 'P' /pi:/)
                    pos = "final" if ch == "m" else "initial"
                    t_hit = t_end if ch == "m" and dur > 0 else t_start
                elif i == 0:
                    pos = "initial"
                    t_hit = t_start
                elif run_end == n:
                    pos = "final"
                    t_hit = t_end
                else:
                    pos = "medial"
                    frac = (0.5 * (i + run_end)) / float(n)
                    t_hit = t_start + dur * frac
                hits.append((ch, pos, t_hit))
        i = run_end
    return hits


def find_bilabials(
    words: Sequence[Mapping[str, Any]],
    fps: int = 24,
) -> list[dict[str, Any]]:
    """Extract all closed-lip consonant checkpoints across KO, ZH, and EN lyrics.

    - `KO`: Hangul syllables decomposed via `ord(ch) - 0xAC00` for initial (`ㅁ ㅂ ㅍ ㅃ`)
      and final (`ㅁ ㅂ ㅍ`, including compound `ㄻ ㄿ ㅄ`) bilabial closures, plus
      standalone compatibility Jamo.
    - `ZH`: Mandarin initial `b`, `p`, `m` via explicit `pinyin` field or common Hanzi table.
    - `EN` (and romanized pinyin): `b`, `p`, `m` excluding silent lexical forms (`climb`, etc.).

    Outputs exact frame index at `fps` (default 24) + `±42 ms` (`±1` frame) tolerance window.
    """
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")

    tol_ms = int(round(1000.0 / float(fps)))  # 42 ms at 24 fps
    tol_s = tol_ms / 1000.0
    checkpoints: list[dict[str, Any]] = []

    def _emit(
        *,
        word_idx: int,
        word_str: str,
        syllable: str,
        lang: str,
        position: str,
        consonant: str,
        t_sec: float,
        liaison: bool = False,
    ) -> None:
        frame_idx = int(round(t_sec * fps))
        rec: dict[str, Any] = {
            "word_index": word_idx,
            "word": word_str,
            "syllable": syllable,
            "lang": lang,
            "position": position,
            "consonant": consonant,
            "time_s": round(t_sec, 4),
            "frame": frame_idx,
            "tolerance_ms": tol_ms,
            "tolerance_frames": 1,
            "window_s": [round(max(0.0, t_sec - tol_s), 4), round(t_sec + tol_s, 4)],
            "frame_window": [max(0, frame_idx - 1), frame_idx + 1],
        }
        if liaison:
            rec["liaison_candidate"] = True
        checkpoints.append(rec)

    for w_idx, item in enumerate(words):
        raw_word = str(item.get("text") or item.get("w") or item.get("word") or "")
        word_text = raw_word.strip(_STRIP_PUNCT)
        if not word_text:
            continue
        t_start = float(item.get("start", item.get("start_s", 0.0)))
        t_end = max(t_start, float(item.get("end", item.get("end_s", t_start))))
        dur = t_end - t_start

        explicit_lang = str(item.get("lang", "")).strip().upper()
        pinyin = str(item.get("pinyin", "")).strip().lower()

        # 1) Check Hangul characters / compatibility Jamo
        hangul_positions = [
            i
            for i, ch in enumerate(word_text)
            if (HANGUL_BASE <= ord(ch) <= HANGUL_LAST) or (ch in KO_COMPAT_BILABIALS)
        ]
        if hangul_positions:
            k_count = len(hangul_positions)
            for k_ord, char_pos in enumerate(hangul_positions):
                ch = word_text[char_pos]
                syl_t0 = t_start + dur * (k_ord / float(k_count))
                syl_t1 = t_start + dur * ((k_ord + 1) / float(k_count))
                dec = decompose_hangul(ch)
                if dec is not None:
                    cho, _jung, jong = dec
                    if cho in KO_BILABIAL_INITIALS:
                        _emit(
                            word_idx=w_idx,
                            word_str=word_text,
                            syllable=ch,
                            lang="KO",
                            position="initial",
                            consonant=KO_BILABIAL_INITIALS[cho],
                            t_sec=syl_t0,
                        )
                    if jong in KO_BILABIAL_FINALS:
                        # Check whether next syllable begins with null initial 'ㅇ' (liaison note)
                        next_is_null_init = False
                        if k_ord + 1 < k_count:
                            next_dec = decompose_hangul(word_text[hangul_positions[k_ord + 1]])
                            if next_dec is not None and next_dec[0] == 11:
                                next_is_null_init = True
                        elif w_idx + 1 < len(words):
                            nw = str(
                                words[w_idx + 1].get("text")
                                or words[w_idx + 1].get("w")
                                or ""
                            ).strip(_STRIP_PUNCT)
                            if nw:
                                next_dec = decompose_hangul(nw[0])
                                if next_dec is not None and next_dec[0] == 11:
                                    next_is_null_init = True
                        _emit(
                            word_idx=w_idx,
                            word_str=word_text,
                            syllable=ch,
                            lang="KO",
                            position="final",
                            consonant=KO_BILABIAL_FINALS[jong],
                            t_sec=syl_t1,
                            liaison=next_is_null_init,
                        )
                elif ch in KO_COMPAT_BILABIALS:
                    _emit(
                        word_idx=w_idx,
                        word_str=word_text,
                        syllable=ch,
                        lang="KO",
                        position="initial",
                        consonant=ch,
                        t_sec=syl_t0,
                    )

        # 2) Check Chinese Hanzi (via explicit pinyin or built-in ZH bilabial initial table)
        cjk_positions = [i for i, ch in enumerate(word_text) if _is_cjk_ideograph(ch)]
        if cjk_positions:
            py_tokens = [p for p in re.split(r"[\s\-']+", pinyin) if p] if pinyin else []
            c_count = len(cjk_positions)
            for c_ord, char_pos in enumerate(cjk_positions):
                ch = word_text[char_pos]
                syl_t0 = t_start + dur * (c_ord / float(c_count))
                cons: str | None = None
                if c_ord < len(py_tokens):
                    py_clean = re.sub(r"[^a-z]", "", py_tokens[c_ord])
                    if py_clean and py_clean[0] in ("b", "p", "m"):
                        cons = py_clean[0]
                elif ch in ZH_BILABIAL_MAP:
                    cons = ZH_BILABIAL_MAP[ch]
                if cons is not None:
                    _emit(
                        word_idx=w_idx,
                        word_str=word_text,
                        syllable=ch,
                        lang="ZH",
                        position="initial",
                        consonant=cons,
                        t_sec=syl_t0,
                    )

        # 3) Check Latin / ASCII words (EN or romanized ZH pinyin tokens)
        for m_ascii in re.finditer(r"[A-Za-z]+(?:'[A-Za-z]+)?", word_text):
            sub_word = m_ascii.group(0)
            lang_tag = "ZH" if explicit_lang == "ZH" else "EN"
            if lang_tag == "ZH":
                low_sub = sub_word.lower()
                if low_sub[0] in ("b", "p", "m"):
                    _emit(
                        word_idx=w_idx,
                        word_str=word_text,
                        syllable=sub_word,
                        lang="ZH",
                        position="initial",
                        consonant=low_sub[0],
                        t_sec=t_start,
                    )
            else:
                for cons, pos, t_hit in _extract_english_bilabials(sub_word, t_start, t_end):
                    _emit(
                        word_idx=w_idx,
                        word_str=word_text,
                        syllable=sub_word,
                        lang="EN",
                        position=pos,
                        consonant=cons,
                        t_sec=t_hit,
                    )

    return checkpoints


def _nearest_beat_offsets(
    cuts: Sequence[float], beats: Sequence[float]
) -> tuple[list[float], list[float]]:
    signed: list[float] = []
    absv: list[float] = []
    nb = len(beats)
    for c in cuts:
        pos = bisect_left(beats, c)
        if pos == 0:
            b = beats[0]
        elif pos >= nb:
            b = beats[-1]
        else:
            b_left = beats[pos - 1]
            b_right = beats[pos]
            b = b_left if abs(c - b_left) <= abs(b_right - c) else b_right
        diff = float(c) - float(b)
        signed.append(diff)
        absv.append(abs(diff))
    return signed, absv


def _summarize_offsets(abs_offsets: Sequence[float], fps: int) -> dict[str, Any]:
    if not abs_offsets:
        return {
            "count": 0,
            "mean_abs_frames": 0.0,
            "median_abs_frames": 0.0,
            "p90_abs_frames": 0.0,
            "max_abs_frames": 0.0,
            "mean_abs_ms": 0.0,
            "median_abs_ms": 0.0,
            "within_0f_ratio": 0.0,
            "within_1f_ratio": 0.0,
            "within_2f_ratio": 0.0,
        }
    arr = np.asarray(abs_offsets, dtype=np.float64)
    ms_scale = 1000.0 / float(fps)
    n = float(arr.size)
    return {
        "count": int(arr.size),
        "mean_abs_frames": round(float(np.mean(arr)), 4),
        "median_abs_frames": round(float(np.median(arr)), 4),
        "p90_abs_frames": round(float(np.percentile(arr, 90)), 4),
        "max_abs_frames": round(float(np.max(arr)), 4),
        "mean_abs_ms": round(float(np.mean(arr) * ms_scale), 2),
        "median_abs_ms": round(float(np.median(arr) * ms_scale), 2),
        "within_0f_ratio": round(float(np.sum(arr <= 0.5) / n), 4),
        "within_1f_ratio": round(float(np.sum(arr <= 1.0) / n), 4),
        "within_2f_ratio": round(float(np.sum(arr <= 2.0) / n), 4),
    }


def cut_beat_report(
    cut_frames: Sequence[int | float],
    beat_frames: Sequence[int | float],
    fps: int = 24,
) -> dict[str, Any]:
    """Report cut-to-nearest-beat offset distribution + half-beat shifted control group (Ch 7.3).

    Strictly report-only (`report_only=True`, `auto_recut=False`): warns if real cuts do not
    meaningfully outperform the half-beat shifted control group.
    """
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")

    cuts = [float(c) for c in cut_frames]
    beats = sorted({float(b) for b in beat_frames})

    if not cuts or not beats:
        return {
            "fps": int(fps),
            "report_only": True,
            "auto_recut": False,
            "real_cuts": _summarize_offsets([], fps),
            "half_beat_control": _summarize_offsets([], fps),
            "meaningfully_beats_control": False,
            "per_cut": [],
            "warning": "无有效切点或拍点数据（仅报告，不自动重剪）。",
        }

    if len(beats) >= 2:
        ibis = np.diff(np.asarray(beats, dtype=np.float64))
        half_period = 0.5 * float(np.median(ibis))
        mid_beats = [0.5 * (beats[i] + beats[i + 1]) for i in range(len(beats) - 1)]
        shifted_beats = sorted(
            [beats[0] - half_period, *mid_beats, beats[-1] + half_period]
        )
    else:
        half_period = float(fps) * 0.25  # fallback half-beat at 120 BPM (6 frames at 24 fps)
        shifted_beats = [beats[0] + half_period]

    real_signed, real_abs = _nearest_beat_offsets(cuts, beats)
    _ctrl_signed, ctrl_abs = _nearest_beat_offsets(cuts, shifted_beats)

    real_stats = _summarize_offsets(real_abs, fps)
    ctrl_stats = _summarize_offsets(ctrl_abs, fps)

    mean_gain_frames = round(
        ctrl_stats["mean_abs_frames"] - real_stats["mean_abs_frames"], 4
    )
    within_2f_gain = round(
        real_stats["within_2f_ratio"] - ctrl_stats["within_2f_ratio"], 4
    )
    meaningfully_better = bool(mean_gain_frames >= 0.75 or within_2f_gain >= 0.15)

    warning: str | None = None
    if not meaningfully_better:
        warning = (
            "实测切点离拍分布与整体错开半拍对照组相近（mean_gain="
            f"{mean_gain_frames:+.2f}f, ±2f_gain={within_2f_gain:+.2%}），"
            "卡拍率指标在此片无显著区分意义；请按舞句、呼吸与动作因果审片（仅报告，不自动重剪）。"
        )

    per_cut = [
        {
            "cut_frame": int(round(c)) if float(c).is_integer() else c,
            "offset_frames": round(s_off, 4),
            "abs_offset_frames": round(a_off, 4),
            "abs_offset_ms": round(a_off * 1000.0 / float(fps), 2),
        }
        for c, s_off, a_off in zip(cuts, real_signed, real_abs)
    ]

    return {
        "fps": int(fps),
        "report_only": True,
        "auto_recut": False,
        "half_beat_shift_frames": round(half_period, 4),
        "real_cuts": real_stats,
        "half_beat_control": ctrl_stats,
        "mean_gain_over_control_frames": mean_gain_frames,
        "within_2f_gain_over_control": within_2f_gain,
        "meaningfully_beats_control": meaningfully_better,
        "warning": warning,
        "per_cut": per_cut,
    }


def _load_frame_list(spec: str, kind: str) -> list[float]:
    p = Path(spec)
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if kind == "cuts":
            if isinstance(data, Mapping) and isinstance(data.get("clips"), list):
                clips = data["clips"]
                # Cuts are transitions entering clips[1..N-1] (or all clip out_frames > 0)
                frames = [
                    float(c["out_frame"])
                    for i, c in enumerate(clips)
                    if isinstance(c, Mapping) and "out_frame" in c and i > 0
                ]
                return frames if frames else [
                    float(c["out_frame"])
                    for c in clips
                    if isinstance(c, Mapping) and "out_frame" in c
                ]
            if isinstance(data, list):
                return [float(x) for x in data]
        elif kind == "beats":
            if isinstance(data, Mapping):
                beats_raw = None
                if isinstance(data.get("tracks"), Mapping):
                    beats_raw = data["tracks"].get("beats")
                if beats_raw is None:
                    beats_raw = data.get("beats")
                if isinstance(beats_raw, list):
                    out: list[float] = []
                    for b in beats_raw:
                        if isinstance(b, (int, float)):
                            out.append(float(b))
                        elif isinstance(b, Mapping) and "frame" in b:
                            out.append(float(b["frame"]))
                    return out
            if isinstance(data, list):
                return [
                    float(b["frame"]) if isinstance(b, Mapping) else float(b)
                    for b in data
                ]
    return [float(tok.strip()) for tok in spec.split(",") if tok.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    if job_proc is not None:
        os.environ.update(job_proc.temp_env(ROOT))
    os.environ["PIP_CACHE_DIR"] = str(ROOT / "var" / "cache" / "pip")
    parser = argparse.ArgumentParser(
        prog="align.py",
        description="LMV 7.0 FFT waveform cross-correlation, bilabials, and cut-beat report.",
    )
    sub = parser.add_subparsers(dest="cmd")

    p_xc = sub.add_parser("xcorr", help="FFT waveform cross-correlation between two media files")
    p_xc.add_argument("ref_media", help="Reference WAV/MP4 path")
    p_xc.add_argument("target_media", help="Target WAV/MP4 path")
    p_xc.add_argument("--rate", type=int, default=48000)
    p_xc.add_argument("--max-lag", type=float, default=0.5, help="Max lag seconds (<=0 for full)")
    p_xc.add_argument("--json", action="store_true")

    p_bi = sub.add_parser("bilabials", help="Parse word LRC/JSON and extract bilabial checkpoints")
    p_bi.add_argument("lrc_path", help="Word-level LRC or JSON path")
    p_bi.add_argument("--fps", type=int, default=24)
    p_bi.add_argument("--json", action="store_true")

    p_cb = sub.add_parser("cuts", help="Cut-to-beat offset distribution + half-beat control")
    p_cb.add_argument("--cuts", required=True, help="Comma-separated frames or edit.json path")
    p_cb.add_argument("--beats", required=True, help="Comma-separated frames or song.json path")
    p_cb.add_argument("--fps", type=int, default=24)
    p_cb.add_argument("--json", action="store_true")

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.cmd == "xcorr":
            max_lag = None if args.max_lag is not None and args.max_lag <= 0 else args.max_lag
            res = waveform_xcorr(args.ref_media, args.target_media, rate=args.rate, max_lag_s=max_lag)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"xcorr | lag_samples={res['lag_samples']} | lag_ms={res['lag_ms']} ms | "
                    f"lag_frames_24fps={res['lag_frames_24fps']} | peak_corr={res['peak_correlation']}"
                )
            return 0

        if args.cmd == "bilabials":
            words = parse_word_lrc(args.lrc_path)
            closures = find_bilabials(words, fps=args.fps)
            payload = {
                "source": str(Path(args.lrc_path).resolve()),
                "fps": args.fps,
                "word_count": len(words),
                "bilabial_count": len(closures),
                "closures": closures,
            }
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"bilabials | words={len(words)} | closures={len(closures)} | fps={args.fps}")
                for c in closures[:15]:
                    print(
                        f"  f={c['frame']:4d} [{c['frame_window'][0]}..{c['frame_window'][1]}] "
                        f"({c['time_s']:.3f}s ±{c['tolerance_ms']}ms) "
                        f"{c['lang']} {c['position']} '{c['consonant']}' in '{c['word']}'"
                    )
            return 0

        if args.cmd == "cuts":
            cut_f = _load_frame_list(args.cuts, "cuts")
            beat_f = _load_frame_list(args.beats, "beats")
            rep = cut_beat_report(cut_f, beat_f, fps=args.fps)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                rc = rep["real_cuts"]
                hc = rep["half_beat_control"]
                print(
                    f"cut-beat | cuts={rc['count']} | real_mean={rc['mean_abs_frames']}f "
                    f"(±2f={rc['within_2f_ratio']:.1%}) | half_beat_ctrl_mean={hc['mean_abs_frames']}f "
                    f"(±2f={hc['within_2f_ratio']:.1%}) | beats_ctrl={rep['meaningfully_beats_control']}"
                )
                if rep["warning"]:
                    print(f"WARNING: {rep['warning']}")
            return 0

        parser.print_help()
        return 2
    except (FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        print(f"LMV align error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
