"""LMV Multi-Language Subtitle Generator & Validator (SRT, VTT, ASS + Pure-Stdlib cmap Gate).

Implements Canonical Spec v2.0 Section 8.8, Manual 01 §5, Manual 09 §6.4, and Section 11.8 #8:
- Generates separate per-language `SRT`, `VTT`, and `ASS` (`PlayResX`, `PlayResY` as large as the picture)
  subtitle files for `KO`, `ZH`, and `EN` from a locked `lyrics.json` or `.lrc` file (with
  repeated chorus cues numbered independently).
- Validates ALL Section 8.8 rules:
  * onset snap within 1–2 frames (`<= 2` frames);
  * post-tail exit `<= 0.25 s` (6 frames); inter-line gap `>= 0.4 s` clears screen;
  * consecutive cues separated by `>= 2` frames;
  * cue duration `>= 20` frames (`0.833 s`) and `<= 7.0 s`;
  * max line length: `KO <= 16`, `ZH <= 16`, `EN <= 42` characters;
  * max reading speed: `KO <= 12` chars/s, `ZH <= 9` chars/s;
  * pure Python stdlib (`struct`) TrueType/OpenType/TTC `cmap` table parser (Formats 4 & 12)
    that hard-fails (`missing_glyphs`) if ANY character in the lyrics is absent from `--font`.
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
from bisect import bisect_left
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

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

import align  # noqa: E402

SUPPORTED_LANGS = ("KO", "ZH", "EN")
SUPPORTED_FORMATS = ("srt", "vtt", "ass")

MAX_LINE_CHARS: dict[str, int] = {
    "KO": 16,
    "ZH": 16,
    "EN": 42,
}
MAX_CPS: dict[str, float] = {
    "KO": 12.0,
    "ZH": 9.0,
}

MIN_CUE_FRAMES = 20          # 0.833 s at 24 fps
MAX_CUE_SECONDS = 7.0        # 7.0 s ceiling
MIN_GAP_FRAMES = 2           # >= 2 frames between consecutive cues
MAX_ONSET_SNAP_FRAMES = 2    # within 1-2 frames of vocal onset
MAX_POST_TAIL_S = 0.25       # <= 0.25 s (6 frames) after vocal tail
CLEAR_SCREEN_GAP_S = 0.40    # inter-line vocal gap >= 0.4 s must clear screen

_LRC_META_RE = re.compile(r"^\s*\[([A-Za-z_][A-Za-z0-9_-]*):(.*)\]\s*$")
_LRC_LINE_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2}(?:\.\d{1,4})?)\]")
_LRC_WORD_TAG_RE = re.compile(r"<(\d{1,3}):(\d{2}(?:\.\d{1,4})?)>")
_SRT_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
_ASS_TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})\.(\d{1,3})$")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_VTT_TAG_RE = re.compile(r"<[^>]+>")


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


def _assert_writable_output(out_path: Path, *, is_dir: bool = False) -> Path:
    raw_s = str(out_path).strip()
    if not raw_s or "\x00" in raw_s:
        raise ValueError("Subtitle output path must not be empty")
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
    drive = resolved.drive.upper()
    if drive in site_policy.DRIVES or (ws_drv and drive != ws_drv):
        raise ValueError(f"Hard Rule 19 violation: refusing to write to drive {drive} ({resolved})")
    if not resolved.is_relative_to(ws_root):
        raise ValueError(f"Hard Rule 19 violation: refusing to write outside <LMV> workspace ({resolved})")
    if resolved == ws_root or (not is_dir and resolved.parent == ws_root):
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
    if "deliver" in parts_low and (is_dir or resolved.exists()):
        raise ValueError(f"Hard Rule 19 violation: refusing to write/overwrite inside protected */deliver/* directory ({resolved})")

    if state_db is not None and hasattr(state_db, "_assert_safe_write_dir"):
        if is_dir:
            state_db._assert_safe_write_dir(resolved, forbid_deliver_dir=True)
        else:
            state_db._assert_safe_write_dir(resolved.parent, target_file=resolved)
    return resolved


def _write_text_lf(path: Path, content: str) -> None:
    _assert_writable_output(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.endswith("\n"):
        normalized += "\n"
    path.write_bytes(normalized.encode("utf-8"))


# ---------------------------------------------------------------------------
# Pure Python stdlib (`struct`) TrueType / OpenType `cmap` Format 4 & 12 Parser
# ---------------------------------------------------------------------------


class FontCmap:
    """Pure-stdlib SFNT/TTC `cmap` Format 4 & Format 12 glyph coverage lookup."""

    def __init__(
        self,
        font_path: Path,
        fmt4_tables: list[tuple[list[int], list[int], list[int], list[int], bytes, int]],
        fmt12_tables: list[tuple[list[int], list[int], list[int]]],
    ) -> None:
        self.font_path = font_path
        self._fmt4 = fmt4_tables
        self._fmt12 = fmt12_tables

    def glyph_id(self, codepoint: int) -> int:
        if codepoint < 0 or codepoint > 0x10FFFF:
            return 0
        # Check Format 12 subtables first (full Unicode BMP + Supplementary)
        for starts, ends, glyph_starts in self._fmt12:
            idx = bisect_left(ends, codepoint)
            if idx < len(ends) and starts[idx] <= codepoint <= ends[idx]:
                gid = glyph_starts[idx] + (codepoint - starts[idx])
                if gid > 0:
                    return gid
        # Check Format 4 subtables (BMP 0x0000 .. 0xFFFE)
        if codepoint < 0xFFFF:
            for starts, ends, deltas, range_offsets, data, range_array_off in self._fmt4:
                idx = bisect_left(ends, codepoint)
                if idx < len(ends) and starts[idx] <= codepoint <= ends[idx]:
                    ro = range_offsets[idx]
                    if ro == 0:
                        gid = (codepoint + deltas[idx]) & 0xFFFF
                    else:
                        glyph_addr = (
                            range_array_off
                            + 2 * idx
                            + ro
                            + 2 * (codepoint - starts[idx])
                        )
                        if glyph_addr + 2 > len(data):
                            gid = 0
                        else:
                            raw_gid = struct.unpack_from(">H", data, glyph_addr)[0]
                            gid = ((raw_gid + deltas[idx]) & 0xFFFF) if raw_gid != 0 else 0
                    if gid > 0:
                        return gid
        return 0

    def has_char(self, ch: str) -> bool:
        if not ch:
            return True
        return self.glyph_id(ord(ch)) != 0

    def missing_glyphs(self, text: str) -> list[str]:
        missing: set[str] = set()
        for ch in text:
            if ch in ("\n", "\r", "\t"):
                continue
            if self.glyph_id(ord(ch)) == 0:
                missing.add(ch)
        return sorted(missing, key=ord)


def parse_font_cmap(font_path: str | os.PathLike[str], *, ttc_index: int = 0) -> FontCmap:
    """Parse TrueType/OpenType/TTC `cmap` table (formats 4 and 12) using pure stdlib `struct`."""
    path = Path(font_path)
    if not path.is_file():
        raise FileNotFoundError(f"Font file not found: {path}")
    data = path.read_bytes()
    if len(data) < 12:
        raise ValueError(f"Font file too small ({len(data)} bytes): {path}")

    sig = data[:4]
    if sig == b"ttcf":
        if len(data) < 16:
            raise ValueError(f"Truncated TTC header in {path}")
        _maj, _min, num_fonts = struct.unpack_from(">HHI", data, 4)
        if num_fonts == 0 or ttc_index < 0 or ttc_index >= num_fonts:
            raise ValueError(f"Invalid TTC font index {ttc_index} (num_fonts={num_fonts})")
        sfnt_off = struct.unpack_from(">I", data, 12 + 4 * ttc_index)[0]
    elif sig in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        sfnt_off = 0
    else:
        raise ValueError(f"Unsupported SFNT/TTC signature {sig!r} in {path}")

    if sfnt_off + 12 > len(data):
        raise ValueError(f"Truncated SFNT offset table in {path}")
    _ver, num_tables, _sr, _es, _rs = struct.unpack_from(">4sHHHH", data, sfnt_off)

    cmap_off: int | None = None
    cmap_len = 0
    rec_base = sfnt_off + 12
    for i in range(num_tables):
        entry_off = rec_base + 16 * i
        if entry_off + 16 > len(data):
            raise ValueError(f"Truncated SFNT table directory in {path}")
        tag, _csum, t_off, t_len = struct.unpack_from(">4sIII", data, entry_off)
        if tag == b"cmap":
            cmap_off = t_off
            cmap_len = t_len
            break

    if cmap_off is None or cmap_off + 4 > len(data):
        raise ValueError(f"No valid 'cmap' table found in {path}")
    if cmap_off + cmap_len > len(data):
        raise ValueError(f"Truncated 'cmap' table in {path}")

    _cmap_ver, num_subtables = struct.unpack_from(">HH", data, cmap_off)
    seen_sub_offsets: set[int] = set()
    unicode_candidates: list[tuple[int, int]] = []
    fallback_candidates: list[int] = []

    for i in range(num_subtables):
        enc_off = cmap_off + 4 + 8 * i
        if enc_off + 8 > len(data):
            break
        plat_id, enc_id, rel_off = struct.unpack_from(">HHI", data, enc_off)
        sub_off = cmap_off + rel_off
        if sub_off + 2 > len(data) or sub_off in seen_sub_offsets:
            continue
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt not in (4, 12):
            continue
        seen_sub_offsets.add(sub_off)
        if plat_id == 0:
            priority = 0 if fmt == 12 else 1
            unicode_candidates.append((priority, sub_off))
        elif plat_id == 3 and enc_id in (1, 10):
            priority = 0 if (fmt == 12 or enc_id == 10) else 1
            unicode_candidates.append((priority, sub_off))
        else:
            fallback_candidates.append(sub_off)

    ordered_offsets = [off for _prio, off in sorted(unicode_candidates)] or fallback_candidates
    if not ordered_offsets:
        raise ValueError(f"Font {path} contains no Unicode cmap Format 4 or Format 12 subtable")

    fmt4_tables: list[tuple[list[int], list[int], list[int], list[int], bytes, int]] = []
    fmt12_tables: list[tuple[list[int], list[int], list[int]]] = []

    for sub_off in ordered_offsets:
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt == 4:
            if sub_off + 14 > len(data):
                continue
            (
                _f,
                sub_len,
                _lang,
                seg_count_x2,
                _s_rng,
                _e_sel,
                _r_shf,
            ) = struct.unpack_from(">HHHHHHH", data, sub_off)
            seg_count = seg_count_x2 // 2
            if seg_count <= 0:
                continue
            end_off = sub_off + 14
            start_off = end_off + 2 * seg_count + 2
            delta_off = start_off + 2 * seg_count
            range_off = delta_off + 2 * seg_count
            if range_off + 2 * seg_count > len(data) or sub_off + sub_len > len(data):
                raise ValueError(f"Truncated cmap Format 4 subtable in {path}")
            ends = list(struct.unpack_from(f">{seg_count}H", data, end_off))
            starts = list(struct.unpack_from(f">{seg_count}H", data, start_off))
            deltas = list(struct.unpack_from(f">{seg_count}h", data, delta_off))
            range_offsets = list(struct.unpack_from(f">{seg_count}H", data, range_off))
            fmt4_tables.append((starts, ends, deltas, range_offsets, data, range_off))
        elif fmt == 12:
            if sub_off + 16 > len(data):
                continue
            _f, _res, sub_len, _lang, num_groups = struct.unpack_from(">HHIII", data, sub_off)
            grp_base = sub_off + 16
            if grp_base + 12 * num_groups > len(data) or sub_off + sub_len > len(data):
                raise ValueError(f"Truncated cmap Format 12 subtable in {path}")
            starts_12: list[int] = []
            ends_12: list[int] = []
            gstarts_12: list[int] = []
            for g in range(num_groups):
                s_cp, e_cp, s_gid = struct.unpack_from(">III", data, grp_base + 12 * g)
                starts_12.append(s_cp)
                ends_12.append(e_cp)
                gstarts_12.append(s_gid)
            fmt12_tables.append((starts_12, ends_12, gstarts_12))

    if not fmt4_tables and not fmt12_tables:
        raise ValueError(f"Failed to parse any usable cmap Format 4/12 subtable in {path}")

    return FontCmap(path, fmt4_tables, fmt12_tables)


def check_font_glyphs(font_path: str | os.PathLike[str], text: str) -> dict[str, Any]:
    """Check that every non-control character in `text` exists in `font_path` `cmap`."""
    cmap = parse_font_cmap(font_path)
    unique_chars = sorted({ch for ch in text if ch not in ("\n", "\r", "\t")}, key=ord)
    missing = cmap.missing_glyphs(text)
    return {
        "ok": len(missing) == 0,
        "font": str(Path(font_path).resolve()),
        "checked_unique_chars": len(unique_chars),
        "missing_glyphs": missing,
        "missing_codepoints": [f"U+{ord(c):04X}" for c in missing],
    }


# ---------------------------------------------------------------------------
# Lyrics / LRC Loading, Line Wrapping & Subtitle Formatting (SRT, VTT, ASS)
# ---------------------------------------------------------------------------


def _mmss_to_sec(mm: str, ss: str) -> float:
    return int(mm) * 60.0 + float(ss)


def _infer_text_lang(text: str, fallback: str = "KO") -> str:
    has_ko = False
    has_zh = False
    has_en = False
    for ch in text:
        cp = ord(ch)
        if (0xAC00 <= cp <= 0xD7A3) or (0x3130 <= cp <= 0x318F):
            has_ko = True
        elif (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF):
            has_zh = True
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            has_en = True
    if has_ko:
        return "KO"
    if has_zh:
        return "ZH"
    if has_en:
        return "EN"
    return fallback.upper()


def _wrap_lyric_text(text: str, lang: str, max_chars: int) -> str:
    """Wrap a single lyric string into natural balanced lines within `max_chars` when needed."""
    existing_lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    wrapped: list[str] = []
    for ln in existing_lines:
        if len(ln) <= max_chars:
            wrapped.append(ln)
            continue
        wrapped.extend(_split_long_line(ln, lang=lang, max_chars=max_chars))
    return "\n".join(wrapped)


def _split_long_line(line: str, *, lang: str, max_chars: int) -> list[str]:
    if len(line) <= max_chars:
        return [line]

    # Prefer natural punctuation or whitespace break closest to midpoint that keeps both <= max_chars
    mid = len(line) / 2.0
    punct_breaks: list[int] = []
    space_breaks: list[int] = []
    for idx, ch in enumerate(line):
        if ch in (",", ";", ":", "，", "、", "；", "：", "!", "?", "！", "？") and idx + 1 < len(line):
            punct_breaks.append(idx + 1)
        elif ch == " " and 0 < idx < len(line) - 1:
            space_breaks.append(idx)

    for candidates, strip_right in ((punct_breaks, True), (space_breaks, True)):
        valid_splits = []
        for pos in candidates:
            left = line[:pos].strip()
            right = line[pos:].strip() if strip_right else line[pos:]
            if left and right and len(left) <= max_chars and len(right) <= max_chars:
                valid_splits.append((abs(pos - mid), left, right))
        if valid_splits:
            valid_splits.sort(key=lambda t: t[0])
            return [valid_splits[0][1], valid_splits[0][2]]

    # Greedy word/character chunking fallback
    if lang == "EN" or " " in line:
        tokens = line.split(" ")
        out_lines: list[str] = []
        cur = ""
        for tok in tokens:
            cand = f"{cur} {tok}".strip() if cur else tok
            if len(cand) <= max_chars:
                cur = cand
            else:
                if cur:
                    out_lines.append(cur)
                if len(tok) <= max_chars:
                    cur = tok
                else:
                    for k in range(0, len(tok), max_chars):
                        chunk = tok[k : k + max_chars]
                        if len(chunk) == max_chars:
                            out_lines.append(chunk)
                        else:
                            cur = chunk
        if cur:
            out_lines.append(cur)
        return out_lines

    return [line[i : i + max_chars] for i in range(0, len(line), max_chars)]


def _no_such_language(lang: str) -> str:
    return f"字幕没有 {lang} 这种语言，只有 {'、'.join(ln.lower() for ln in SUPPORTED_LANGS)}"


def load_lyrics_source(
    source_path: str | os.PathLike[str],
    *,
    default_lang: str = "KO",
) -> dict[str, list[dict[str, Any]]]:
    """Load `lyrics.json` or `.lrc` into per-language cue lists `{'KO': [...], 'ZH': [...], 'EN': [...]}`."""
    path = Path(source_path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到歌词时间表：{path}")
    def_lang = default_lang.upper()
    if def_lang not in SUPPORTED_LANGS:
        raise ValueError(_no_such_language(default_lang))

    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        return _parse_lyrics_json(data, default_lang=def_lang)
    return _parse_lyrics_lrc(raw, default_lang=def_lang)


def _parse_lyrics_json(data: Any, *, default_lang: str) -> dict[str, list[dict[str, Any]]]:
    by_lang: dict[str, list[dict[str, Any]]] = {}

    if isinstance(data, Mapping) and isinstance(data.get("languages"), Mapping):
        for k, raw_list in data["languages"].items():
            lang = str(k).upper()
            if lang in SUPPORTED_LANGS and isinstance(raw_list, list):
                by_lang[lang] = _normalize_raw_cues(raw_list, lang=lang)
        return by_lang

    raw_cues: list[Mapping[str, Any]] = []
    if isinstance(data, list):
        raw_cues = [c for c in data if isinstance(c, Mapping)]
    elif isinstance(data, Mapping) and isinstance(data.get("cues"), list):
        raw_cues = [c for c in data["cues"] if isinstance(c, Mapping)]
    elif isinstance(data, Mapping) and isinstance(data.get("lines"), list):
        raw_cues = [c for c in data["lines"] if isinstance(c, Mapping)]
    else:
        raise ValueError("时间表里没有歌词：要有 lines、cues 或 languages 这一项。看 stages\\1-song.md")

    # Discover which language fields exist across cues
    has_explicit = {
        lang: any(bool(str(c.get(lang.lower(), c.get(lang, ""))).strip()) for c in raw_cues)
        for lang in SUPPORTED_LANGS
    }
    for lang in SUPPORTED_LANGS:
        if has_explicit[lang]:
            cues_for_lang: list[dict[str, Any]] = []
            for idx, c in enumerate(raw_cues):
                txt = str(c.get(lang.lower(), c.get(lang, ""))).strip()
                if not txt and lang == default_lang:
                    txt = str(c.get("text", "")).strip()
                if not txt:
                    continue
                cues_for_lang.append(_extract_cue_timing(c, idx=idx, text=txt))
            if cues_for_lang:
                by_lang[lang] = sorted(cues_for_lang, key=lambda r: float(r["onset_s"]))

    if not by_lang:
        # Single-track `text` field fallback
        primary_cues: list[dict[str, Any]] = []
        for idx, c in enumerate(raw_cues):
            txt = str(c.get("text", "")).strip()
            if not txt:
                continue
            primary_cues.append(_extract_cue_timing(c, idx=idx, text=txt))
        if primary_cues:
            by_lang[default_lang] = sorted(primary_cues, key=lambda r: float(r["onset_s"]))

    return by_lang


def _normalize_raw_cues(raw_list: Sequence[Any], *, lang: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, Mapping):
            continue
        txt = str(item.get("text", item.get(lang.lower(), item.get(lang, "")))).strip()
        if not txt:
            continue
        out.append(_extract_cue_timing(item, idx=idx, text=txt))
    out.sort(key=lambda r: float(r["onset_s"]))
    return out


def _extract_cue_timing(c: Mapping[str, Any], *, idx: int, text: str) -> dict[str, Any]:
    words = c.get("words") if isinstance(c.get("words"), list) else None
    word_starts: list[float] = []
    word_ends: list[float] = []
    if words:
        for w in words:
            if isinstance(w, Mapping):
                w_txt = str(w.get("text") or w.get("w") or w.get("word") or "").strip()
                if not w_txt:
                    continue
                ws = float(w.get("start", w.get("start_s", 0.0)))
                we = float(w.get("end", w.get("end_s", ws)))
                word_starts.append(ws)
                word_ends.append(max(ws, we))

    raw_start = float(c.get("start", c.get("start_s", word_starts[0] if word_starts else 0.0)))
    raw_end = float(
        c.get("end", c.get("end_s", word_ends[-1] if word_ends else raw_start + 1.5))
    )
    onset_s = float(c.get("onset", c.get("onset_s", word_starts[0] if word_starts else raw_start)))
    tail_s = float(c.get("tail", c.get("tail_s", word_ends[-1] if word_ends else raw_end)))

    return {
        "source_index": idx,
        "text": text,
        "start_s": raw_start,
        "end_s": max(raw_start, raw_end),
        "onset_s": onset_s,
        "tail_s": max(onset_s, tail_s),
        "has_exact_tail": bool(word_ends or ("tail" in c) or ("tail_s" in c) or ("end" in c)),
        "allow_hold_reason": c.get("allow_hold_reason"),
    }


def _parse_lyrics_lrc(raw_text: str, *, default_lang: str) -> dict[str, list[dict[str, Any]]]:
    entries: list[tuple[float, str]] = []
    for raw_line in raw_text.splitlines():
        s = raw_line.strip()
        if not s or _LRC_META_RE.match(s):
            continue
        tags = list(_LRC_LINE_TAG_RE.finditer(s))
        if not tags:
            continue
        body = s[tags[-1].end() :]
        # Multi-tag LRC lines (repeated chorus) expand into separate independent cues (Ch 8.8)
        for m in tags:
            entries.append((_mmss_to_sec(m.group(1), m.group(2)), body))

    entries.sort(key=lambda t: t[0])
    cues: list[dict[str, Any]] = []
    for idx, (line_t, body) in enumerate(entries):
        next_t = entries[idx + 1][0] if idx + 1 < len(entries) else None
        w_tags = list(_LRC_WORD_TAG_RE.finditer(body))
        if w_tags:
            clean_text = _LRC_WORD_TAG_RE.sub("", body).strip()
            if not clean_text:
                continue
            onset_s = _mmss_to_sec(w_tags[0].group(1), w_tags[0].group(2))
            last_tag_t = _mmss_to_sec(w_tags[-1].group(1), w_tags[-1].group(2))
            trailing_txt = body[w_tags[-1].end() :].strip()
            if not trailing_txt and len(w_tags) >= 2:
                tail_s = last_tag_t
                has_exact_tail = True
            else:
                tail_s = (
                    min(next_t - 0.1, last_tag_t + 0.35)
                    if (next_t is not None and next_t > last_tag_t + 0.1)
                    else last_tag_t + 0.35
                )
                has_exact_tail = False
        else:
            clean_text = body.strip()
            if not clean_text:
                continue
            onset_s = line_t
            est_dur = min(6.5, max(1.0, len(clean_text) * 0.14))
            if next_t is not None and next_t > onset_s:
                # Avoid hanging across interludes when next line is far away (Manual 01 §5.4)
                if next_t - onset_s <= est_dur + 0.4:
                    tail_s = max(onset_s + 0.85, next_t - 0.12)
                else:
                    tail_s = onset_s + est_dur
            else:
                tail_s = onset_s + est_dur
            has_exact_tail = False

        cues.append(
            {
                "source_index": idx,
                "text": clean_text,
                "start_s": onset_s,
                "end_s": max(onset_s, tail_s),
                "onset_s": onset_s,
                "tail_s": max(onset_s, tail_s),
                "has_exact_tail": has_exact_tail,
                "allow_hold_reason": None,
            }
        )

    return {default_lang: cues} if cues else {}


def schedule_cues(
    raw_cues: Sequence[Mapping[str, Any]],
    *,
    lang: str,
    fps: int = 24,
    auto_wrap: bool = True,
    post_tail_frames: int = 3,
) -> list[dict[str, Any]]:
    """Quantize and schedule subtitle cues onto the 24 fps grid respecting Section 8.8 rules."""
    lang_up = lang.upper()
    max_chars = MAX_LINE_CHARS.get(lang_up, 42)
    max_frames = int(math.floor(MAX_CUE_SECONDS * fps))
    hold_f = max(0, min(int(round(MAX_POST_TAIL_S * fps)), int(post_tail_frames)))

    items = sorted(raw_cues, key=lambda c: float(c.get("onset_s", c.get("start_s", 0.0))))
    scheduled: list[dict[str, Any]] = []

    for idx, item in enumerate(items):
        onset_s = float(item.get("onset_s", item.get("start_s", 0.0)))
        tail_s = max(onset_s, float(item.get("tail_s", item.get("end_s", onset_s + 1.0))))
        raw_text = str(item.get("text", "")).strip()
        if not raw_text:
            continue
        text = _wrap_lyric_text(raw_text, lang_up, max_chars) if auto_wrap else raw_text

        start_f = max(0, int(round(onset_s * fps)))
        if scheduled and start_f < scheduled[-1]["end_frame"] + MIN_GAP_FRAMES:
            # Pull previous cue's end back if room exists, else snap start within +1..2f onset window
            needed_prev_end = start_f - MIN_GAP_FRAMES
            if needed_prev_end - scheduled[-1]["start_frame"] >= MIN_CUE_FRAMES:
                scheduled[-1]["end_frame"] = needed_prev_end
                scheduled[-1]["end"] = round(needed_prev_end / float(fps), 6)
            else:
                start_f = scheduled[-1]["end_frame"] + MIN_GAP_FRAMES

        tail_f = int(round(tail_s * fps))
        target_end_f = max(tail_f + hold_f, start_f + MIN_CUE_FRAMES)
        # Never exceed tail + 0.25s (6 frames) when vocal tail already lasts >= 14 frames
        max_tail_exit_f = tail_f + int(round(MAX_POST_TAIL_S * fps))
        if max_tail_exit_f - start_f >= MIN_CUE_FRAMES:
            target_end_f = min(target_end_f, max_tail_exit_f)

        # Ensure CPS reading speed is respected within allowed tail hold window if possible
        if lang_up in MAX_CPS:
            char_cnt = len(text.replace("\n", ""))
            min_cps_frames = int(math.ceil((char_cnt / MAX_CPS[lang_up]) * fps))
            if min_cps_frames > (target_end_f - start_f):
                capped_expand = start_f + min(max_frames, min_cps_frames)
                if not item.get("has_exact_tail", False):
                    target_end_f = max(target_end_f, capped_expand)
                else:
                    target_end_f = max(target_end_f, min(max_tail_exit_f, capped_expand))

        # Bound to <= 7.0s and leave >= 2 frames before next cue's onset
        target_end_f = min(target_end_f, start_f + max_frames)
        if idx + 1 < len(items):
            next_onset_s = float(items[idx + 1].get("onset_s", items[idx + 1].get("start_s", 0.0)))
            next_start_f = int(round(next_onset_s * fps))
            if next_start_f - start_f >= MIN_CUE_FRAMES + MIN_GAP_FRAMES:
                target_end_f = min(target_end_f, next_start_f - MIN_GAP_FRAMES)

        scheduled.append(
            {
                "index": len(scheduled) + 1,
                "lang": lang_up,
                "start_frame": start_f,
                "end_frame": target_end_f,
                "start": round(start_f / float(fps), 6),
                "end": round(target_end_f / float(fps), 6),
                "onset_s": round(onset_s, 4),
                "tail_s": round(tail_s, 4),
                "has_exact_tail": bool(item.get("has_exact_tail", True)),
                "allow_hold_reason": item.get("allow_hold_reason"),
                "text": text,
            }
        )

    return scheduled


def _fmt_srt_time(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000.0)))
    hh = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    mm = rem // 60_000
    rem %= 60_000
    ss = rem // 1000
    ms = rem % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def _fmt_vtt_time(sec: float) -> str:
    return _fmt_srt_time(sec).replace(",", ".")


def _fmt_ass_time(sec: float) -> str:
    cs_total = max(0, int(round(sec * 100.0)))
    hh = cs_total // 360_000
    rem = cs_total % 360_000
    mm = rem // 6000
    rem %= 6000
    ss = rem // 100
    cs = rem % 100
    return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"


def render_srt(cues: Sequence[Mapping[str, Any]]) -> str:
    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        t0 = _fmt_srt_time(float(cue["start"]))
        t1 = _fmt_srt_time(float(cue["end"]))
        txt = str(cue["text"]).replace("\r\n", "\n").strip()
        blocks.append(f"{idx}\n{t0} --> {t1}\n{txt}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def render_vtt(cues: Sequence[Mapping[str, Any]]) -> str:
    blocks: list[str] = ["WEBVTT"]
    for idx, cue in enumerate(cues, start=1):
        t0 = _fmt_vtt_time(float(cue["start"]))
        t1 = _fmt_vtt_time(float(cue["end"]))
        txt = str(cue["text"]).replace("\r\n", "\n").strip()
        blocks.append(f"{idx}\n{t0} --> {t1}\n{txt}")
    return "\n\n".join(blocks) + "\n"


SHAPES = ((1920, 1080), (1080, 1920))


def shape_of(source: Path) -> tuple[int, int]:
    """Lying or standing, as the edit list of the film says, in whose folder the lyric is; a film without one yet lies."""
    for folder in source.resolve().parents:
        if (folder / "edit.json").is_file():
            size = json.loads((folder / "edit.json").read_text("utf-8-sig")).get("size") or SHAPES[0]
            return SHAPES[int(size[1] > size[0])]
        if folder.name == "projects":
            break
    return SHAPES[0]


def render_ass(
    cues: Sequence[Mapping[str, Any]],
    *,
    lang: str = "KO",
    font_name: str = "Pretendard",
    play_res_x: int = 1920,
    play_res_y: int = 1080,
) -> str:
    widest = MAX_LINE_CHARS[lang.upper()] * (0.55 if lang.upper() == "EN" else 1)  # in letters as wide as the font is high
    size = min(52, int((play_res_x - 160) / widest))  # nothing wraps by itself, so the longest line has to fit a tall picture too
    header = [
        "[Script Info]",
        f"Title: LMV External Subtitles ({lang.upper()})",
        "ScriptType: v4.00+",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        f"PlayResX: {int(play_res_x)}",
        f"PlayResY: {int(play_res_y)}",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{font_name},{size},&H00FFFFFF,&H000000FF,"
            "&H00141414,&H64000000,0,0,0,0,100,100,0,0,1,2.5,0,2,80,80,68,1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        t0 = _fmt_ass_time(float(cue["start"]))
        t1 = _fmt_ass_time(float(cue["end"]))
        txt = (
            str(cue["text"])
            .replace("\r\n", "\n")
            .strip()
            .replace("{", r"\{")
            .replace("}", r"\}")
            .replace("\n", r"\N")
        )
        header.append(f"Dialogue: 0,{t0},{t1},Default,,0,0,0,,{txt}")
    return "\n".join(header) + "\n"


# ---------------------------------------------------------------------------
# Subtitle Parsing & Full Section 8.8 Validation
# ---------------------------------------------------------------------------


def parse_subtitle_file(sub_path: str | os.PathLike[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse an `.srt`, `.vtt`, or `.ass` file into a list of cue dicts + format metadata."""
    path = Path(sub_path)
    if not path.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {path}")
    ext = path.suffix.lower()
    content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    if ext == ".ass":
        return _parse_ass(content)
    if ext in (".srt", ".vtt"):
        return _parse_srt_or_vtt(content, is_vtt=(ext == ".vtt"))
    raise ValueError(f"Unsupported subtitle extension {ext!r} for {path}")


def _parse_srt_or_vtt(content: str, *, is_vtt: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = content.split("\n")
    idx = 0
    meta: dict[str, Any] = {"format": "vtt" if is_vtt else "srt"}
    if is_vtt:
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        meta["has_webvtt_header"] = bool(idx < len(lines) and lines[idx].startswith("WEBVTT"))
        if meta["has_webvtt_header"]:
            idx += 1

    cues: list[dict[str, Any]] = []
    cue_ids: list[str] = []
    while idx < len(lines):
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        if idx >= len(lines):
            break
        if is_vtt and (lines[idx].startswith("NOTE") or lines[idx].startswith("STYLE")):
            while idx < len(lines) and lines[idx].strip():
                idx += 1
            continue

        cue_id = ""
        m_time = _SRT_TIME_RE.match(lines[idx])
        if not m_time and idx + 1 < len(lines):
            m_next = _SRT_TIME_RE.match(lines[idx + 1])
            if m_next:
                cue_id = lines[idx].strip()
                idx += 1
                m_time = m_next
        if not m_time:
            idx += 1
            continue

        t0 = (
            int(m_time.group(1)) * 3600.0
            + int(m_time.group(2)) * 60.0
            + int(m_time.group(3))
            + int(m_time.group(4)) / 1000.0
        )
        t1 = (
            int(m_time.group(5)) * 3600.0
            + int(m_time.group(6)) * 60.0
            + int(m_time.group(7))
            + int(m_time.group(8)) / 1000.0
        )
        idx += 1
        txt_lines: list[str] = []
        while idx < len(lines) and lines[idx].strip() != "":
            clean_ln = _VTT_TAG_RE.sub("", lines[idx])
            txt_lines.append(clean_ln)
            idx += 1
        cue_ids.append(cue_id)
        cues.append(
            {
                "index": len(cues) + 1,
                "cue_id": cue_id,
                "start": round(t0, 6),
                "end": round(t1, 6),
                "text": "\n".join(txt_lines),
            }
        )
    meta["cue_ids"] = cue_ids
    return cues, meta


def _parse_ass_timestamp(ts: str) -> float:
    m = _ASS_TIME_RE.match(ts.strip())
    if not m:
        raise ValueError(f"Invalid ASS timestamp: {ts!r}")
    hh = int(m.group(1))
    mm = int(m.group(2))
    ss = int(m.group(3))
    frac_str = m.group(4)
    scale = 10 ** len(frac_str)
    return hh * 3600.0 + mm * 60.0 + ss + int(frac_str) / float(scale)


def _parse_ass(content: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    play_res_x: int | None = None
    play_res_y: int | None = None
    section = ""
    cues: list[dict[str, Any]] = []
    event_fields = ["Layer", "Start", "End", "Style", "Name", "MarginL", "MarginR", "MarginV", "Effect", "Text"]

    for raw_ln in content.split("\n"):
        ln = raw_ln.strip()
        if not ln or ln.startswith(";"):
            continue
        if ln.startswith("[") and ln.endswith("]"):
            section = ln.lower()
            continue
        if section == "[script info]":
            if ":" in ln:
                k, v = ln.split(":", 1)
                kl = k.strip().lower()
                if kl == "playresx":
                    try:
                        play_res_x = int(v.strip())
                    except ValueError:
                        pass
                elif kl == "playresy":
                    try:
                        play_res_y = int(v.strip())
                    except ValueError:
                        pass
        elif section == "[events]":
            if ln.lower().startswith("format:"):
                cols = [c.strip() for c in ln.split(":", 1)[1].split(",")]
                if cols:
                    event_fields = cols
            elif ln.startswith("Dialogue:"):
                body = ln.split(":", 1)[1].lstrip()
                parts = body.split(",", len(event_fields) - 1)
                if len(parts) < len(event_fields):
                    continue
                row = dict(zip(event_fields, parts))
                t0 = _parse_ass_timestamp(row["Start"])
                t1 = _parse_ass_timestamp(row["End"])
                raw_txt = row["Text"].replace(r"\N", "\n").replace(r"\n", "\n")
                clean_txt = _ASS_TAG_RE.sub("", raw_txt).replace(r"\{", "{").replace(r"\}", "}")
                cues.append(
                    {
                        "index": len(cues) + 1,
                        "cue_id": str(len(cues) + 1),
                        "start": round(t0, 6),
                        "end": round(t1, 6),
                        "text": clean_txt,
                    }
                )

    meta = {"format": "ass", "play_res_x": play_res_x, "play_res_y": play_res_y}
    return cues, meta


def validate_cues(
    cues: Sequence[Mapping[str, Any]],
    *,
    lang: str = "KO",
    fps: int = 24,
    font_path: str | os.PathLike[str] | None = None,
    reference_cues: Sequence[Mapping[str, Any]] | None = None,
    format_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate all Section 8.8 timing, line-length, CPS, and font glyph coverage rules."""
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    lang_up = lang.upper()
    if lang_up not in SUPPORTED_LANGS:
        raise ValueError(_no_such_language(lang))

    violations: list[dict[str, Any]] = []
    max_line_len = MAX_LINE_CHARS[lang_up]
    max_cps = MAX_CPS.get(lang_up)

    if format_meta is not None:
        if format_meta.get("format") == "vtt" and not format_meta.get("has_webvtt_header", True):
            violations.append(
                {"code": "E_SUB_VTT_HEADER", "cue_index": 0, "detail": "Missing WEBVTT header"}
            )
        if format_meta.get("format") == "ass":
            px = format_meta.get("play_res_x")
            py = format_meta.get("play_res_y")
            if (px, py) not in SHAPES:
                violations.append(
                    {
                        "code": "E_SUB_ASS_PLAYRES",
                        "cue_index": 0,
                        "detail": f"ASS 的 PlayRes 只能是 1920x1080 或 1080x1920，这份写的是 {px}x{py}",
                    }
                )
        if format_meta.get("format") == "srt":
            cue_ids = format_meta.get("cue_ids") or []
            for i, cid in enumerate(cue_ids, start=1):
                if cid != str(i):
                    violations.append(
                        {
                            "code": "E_SUB_NUMBERING",
                            "cue_index": i,
                            "detail": f"Cue #{i} must be sequentially numbered '{i}', got {cid!r}",
                        }
                    )

    if reference_cues is not None and len(reference_cues) != len(cues):
        violations.append(
            {
                "code": "E_SUB_CUE_COUNT_MISMATCH",
                "cue_index": 0,
                "detail": f"Cue count {len(cues)} != reference cue count {len(reference_cues)}",
            }
        )

    all_text_parts: list[str] = []
    prev_end_f: int | None = None

    for idx, cue in enumerate(cues):
        cue_no = int(cue.get("index", idx + 1))
        t0 = float(cue["start"])
        t1 = float(cue["end"])
        f0 = int(round(t0 * fps))
        f1 = int(round(t1 * fps))
        dur_f = f1 - f0
        dur_s = max(0.0, t1 - t0)
        txt = str(cue.get("text", ""))
        all_text_parts.append(txt)

        # 1) Consecutive cues separated by >= 2 frames
        if prev_end_f is not None:
            gap_f = f0 - prev_end_f
            if gap_f < MIN_GAP_FRAMES:
                violations.append(
                    {
                        "code": "E_SUB_MIN_GAP",
                        "cue_index": cue_no,
                        "detail": f"Gap from previous cue is {gap_f} frames (< {MIN_GAP_FRAMES} frames)",
                    }
                )
        prev_end_f = f1

        # 2) Duration >= 20 frames (0.833 s) and <= 7.0 s (allow 5ms ASS centisecond rounding)
        if dur_f < MIN_CUE_FRAMES:
            violations.append(
                {
                    "code": "E_SUB_DURATION_SHORT",
                    "cue_index": cue_no,
                    "detail": f"Cue duration {dur_f} frames ({dur_s:.3f}s) < {MIN_CUE_FRAMES} frames (0.833s)",
                }
            )
        if dur_s > MAX_CUE_SECONDS + 0.0055:
            violations.append(
                {
                    "code": "E_SUB_DURATION_LONG",
                    "cue_index": cue_no,
                    "detail": f"Cue duration {dur_s:.3f}s > {MAX_CUE_SECONDS:.1f}s",
                }
            )

        # 3) Max line length: KO <= 16, ZH <= 16, EN <= 42 chars
        lines = txt.replace("\r\n", "\n").split("\n")
        for ln_no, ln in enumerate(lines, start=1):
            if len(ln) > max_line_len:
                violations.append(
                    {
                        "code": "E_SUB_LINE_LENGTH",
                        "cue_index": cue_no,
                        "detail": (
                            f"{lang_up} line {ln_no} length {len(ln)} > {max_line_len}: {ln!r}"
                        ),
                    }
                )

        # 4) Max reading speed: KO <= 12 chars/s, ZH <= 9 chars/s
        if max_cps is not None:
            char_count = len(txt.replace("\r\n", "\n").replace("\n", ""))
            # Use exact quantized frame duration `dur_f / fps` when > 0 to avoid ASS 5ms jitter
            eff_dur_s = (dur_f / float(fps)) if dur_f > 0 else dur_s
            cps = (char_count / eff_dur_s) if eff_dur_s > 1e-6 else float("inf")
            if cps > max_cps + 1e-6:
                violations.append(
                    {
                        "code": "E_SUB_READING_SPEED",
                        "cue_index": cue_no,
                        "detail": (
                            f"{lang_up} reading speed {cps:.2f} chars/s > {max_cps:.1f} chars/s "
                            f"({char_count} chars in {eff_dur_s:.3f}s)"
                        ),
                    }
                )

        # 5) Reference vocal onset snap (<= 2 frames), post-tail exit (<= 0.25s), & >=0.4s gap clear
        ref: Mapping[str, Any] | None = None
        if reference_cues is not None and idx < len(reference_cues):
            ref = reference_cues[idx]
        elif "onset_s" in cue or "tail_s" in cue:
            ref = cue

        if ref is not None:
            if "onset_s" in ref and ref["onset_s"] is not None:
                onset_s = float(ref["onset_s"])
                onset_f = int(round(onset_s * fps))
                snap_err_f = abs(f0 - onset_f)
                if snap_err_f > MAX_ONSET_SNAP_FRAMES:
                    violations.append(
                        {
                            "code": "E_SUB_ONSET_DRIFT",
                            "cue_index": cue_no,
                            "detail": (
                                f"Cue start frame {f0} ({t0:.3f}s) drifts {snap_err_f} frames from "
                                f"vocal onset frame {onset_f} ({onset_s:.3f}s); max allowed is {MAX_ONSET_SNAP_FRAMES}f"
                            ),
                        }
                    )

            has_exact_tail = bool(ref.get("has_exact_tail", True))
            hold_reason = ref.get("allow_hold_reason") or cue.get("allow_hold_reason")
            if has_exact_tail and "tail_s" in ref and ref["tail_s"] is not None and not hold_reason:
                tail_s = float(ref["tail_s"])
                tail_f = int(round(tail_s * fps))
                max_hold_f = int(round(MAX_POST_TAIL_S * fps))  # 6 frames at 24 fps
                # Only allow exceeding tail + 6f when forced by the 20-frame minimum cue floor!
                min_required_end_f = f0 + MIN_CUE_FRAMES
                allowed_end_f = max(tail_f + max_hold_f, min_required_end_f)
                if f1 > allowed_end_f:
                    violations.append(
                        {
                            "code": "E_SUB_TAIL_LINGER",
                            "cue_index": cue_no,
                            "detail": (
                                f"Cue end frame {f1} ({t1:.3f}s) lingers {f1 - tail_f} frames "
                                f"({t1 - tail_s:.3f}s) past vocal tail ({tail_s:.3f}s); max <= 0.25s (6f)"
                            ),
                        }
                    )

                # Inter-line vocal gap >= 0.4 s must clear screen
                next_ref: Mapping[str, Any] | None = None
                if reference_cues is not None and idx + 1 < len(reference_cues):
                    next_ref = reference_cues[idx + 1]
                elif idx + 1 < len(cues) and "onset_s" in cues[idx + 1]:
                    next_ref = cues[idx + 1]

                if next_ref is not None and next_ref.get("onset_s") is not None:
                    next_onset_s = float(next_ref["onset_s"])
                    vocal_gap_s = next_onset_s - tail_s
                    if vocal_gap_s >= CLEAR_SCREEN_GAP_S - 1e-6:
                        next_cue_f0 = int(round(float(cues[idx + 1]["start"]) * fps))
                        clear_frames = next_cue_f0 - f1
                        if f1 > allowed_end_f or clear_frames < MIN_GAP_FRAMES:
                            violations.append(
                                {
                                    "code": "E_SUB_GAP_NOT_CLEARED",
                                    "cue_index": cue_no,
                                    "detail": (
                                        f"Inter-line vocal gap is {vocal_gap_s:.3f}s (>= 0.4s) "
                                        f"but screen is not cleared timely (end_f={f1}, next_start_f={next_cue_f0})"
                                    ),
                                }
                            )

    # 6) Pure-stdlib font glyph coverage gate (`--font <ttf_or_otf>`)
    missing_glyphs: list[str] = []
    font_report: dict[str, Any] | None = None
    if font_path is not None:
        combined_text = "\n".join(all_text_parts)
        font_report = check_font_glyphs(font_path, combined_text)
        missing_glyphs = list(font_report["missing_glyphs"])
        if missing_glyphs:
            violations.append(
                {
                    "code": "E_SUB_MISSING_GLYPHS",
                    "cue_index": 0,
                    "detail": (
                        f"Font {Path(font_path).name} is missing {len(missing_glyphs)} glyph(s): "
                        f"{missing_glyphs} ({font_report['missing_codepoints']})"
                    ),
                }
            )

    return {
        "ok": len(violations) == 0,
        "lang": lang_up,
        "fps": int(fps),
        "cue_count": len(cues),
        "missing_glyphs": missing_glyphs,
        "font_check": font_report,
        "violations": violations,
    }


def _detect_lang_for_file(sub_path: Path, cues: Sequence[Mapping[str, Any]], lang: str | None) -> str:
    if lang is not None:
        return lang.upper()
    stem_tokens = re.split(r"[._\-\s()]+", sub_path.stem.upper())
    for tok in reversed(stem_tokens):
        if tok in SUPPORTED_LANGS:
            return tok
    joined = "\n".join(str(c.get("text", "")) for c in cues)
    return _infer_text_lang(joined, fallback="KO")


def validate_subtitle_file(
    sub_path: str | os.PathLike[str],
    *,
    lang: str | None = None,
    fps: int = 24,
    font_path: str | os.PathLike[str] | None = None,
    reference_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Parse and validate a single `.srt`, `.vtt`, or `.ass` subtitle file against Section 8.8."""
    path = Path(sub_path)
    cues, fmt_meta = parse_subtitle_file(path)
    lang_up = _detect_lang_for_file(path, cues, lang)

    ref_cues: list[dict[str, Any]] | None = None
    if reference_path is not None:
        ref_by_lang = load_lyrics_source(reference_path, default_lang=lang_up)
        ref_cues = ref_by_lang.get(lang_up) or next(iter(ref_by_lang.values()), None)

    report = validate_cues(
        cues,
        lang=lang_up,
        fps=fps,
        font_path=font_path,
        reference_cues=ref_cues,
        format_meta=fmt_meta,
    )
    report["path"] = str(path.resolve())
    report["format"] = fmt_meta.get("format")
    return report


validate_subtitles = validate_subtitle_file


def generate_subtitles(
    source_path: str | os.PathLike[str],
    out_dir: str | os.PathLike[str],
    *,
    stem: str | None = None,
    languages: Sequence[str] | None = None,
    formats: Sequence[str] = SUPPORTED_FORMATS,
    fps: int = 24,
    font_path: str | os.PathLike[str] | None = None,
    ass_font_name: str = "Pretendard",
    auto_wrap: bool = True,
    default_lang: str = "KO",
) -> dict[str, Any]:
    """Generate separate per-language SRT, VTT, and ASS files and run Section 8.8 validation."""
    src = Path(source_path)
    out_root = Path(out_dir)
    _assert_writable_output(out_root, is_dir=True)

    fmt_list = [f.lower() for f in formats]
    for f in fmt_list:
        if f not in SUPPORTED_FORMATS:
            raise ValueError(f"出不了 {f} 格式的字幕，--formats 只能写 {'、'.join(SUPPORTED_FORMATS)}")

    by_lang = load_lyrics_source(src, default_lang=default_lang)
    target_langs = (
        [ln.upper() for ln in languages]
        if languages is not None
        else [ln for ln in SUPPORTED_LANGS if by_lang.get(ln)]
    )
    if not target_langs:
        raise ValueError(f"{src} 里一句歌词也没有，出不了字幕")
    # Asked before the first file is written: half a set of subtitles looks like a whole one.
    for lang_up in target_langs:
        if lang_up not in SUPPORTED_LANGS:
            raise ValueError(_no_such_language(lang_up))
        if not by_lang.get(lang_up):
            there = "、".join(ln.lower() for ln in SUPPORTED_LANGS if by_lang.get(ln)) or "没有一种"
            raise ValueError(f"{src} 里没有 {lang_up.lower()} 的歌词，有的是：{there}。--langs 只写里面有的；不写 --langs，就有哪种出哪种")

    base_stem = stem or src.stem
    across, down = shape_of(src)
    generated_files: list[dict[str, Any]] = []
    all_missing_glyphs: set[str] = set()
    all_ok = True

    for lang_up in target_langs:
        raw_cues = by_lang[lang_up]
        sched = schedule_cues(raw_cues, lang=lang_up, fps=fps, auto_wrap=auto_wrap)

        # Pre-check font glyph coverage BEFORE writing output files if --font given
        if font_path is not None:
            glyph_res = check_font_glyphs(
                font_path, "\n".join(str(c["text"]) for c in sched)
            )
            if not glyph_res["ok"]:
                all_ok = False
                all_missing_glyphs.update(glyph_res["missing_glyphs"])
                generated_files.append(
                    {
                        "lang": lang_up,
                        "format": None,
                        "path": None,
                        "validation": {
                            "ok": False,
                            "lang": lang_up,
                            "missing_glyphs": glyph_res["missing_glyphs"],
                            "violations": [
                                {
                                    "code": "E_SUB_MISSING_GLYPHS",
                                    "cue_index": 0,
                                    "detail": (
                                        f"Missing glyphs in {Path(font_path).name}: "
                                        f"{glyph_res['missing_glyphs']}"
                                    ),
                                }
                            ],
                        },
                    }
                )
                continue

        lang_tag = lang_up.lower()
        for fmt in fmt_list:
            out_file = out_root / f"{base_stem}.{lang_tag}.{fmt}"
            if fmt == "srt":
                text_out = render_srt(sched)
            elif fmt == "vtt":
                text_out = render_vtt(sched)
            else:
                text_out = render_ass(
                    sched,
                    lang=lang_up,
                    font_name=ass_font_name,
                    play_res_x=across,
                    play_res_y=down,
                )
            _write_text_lf(out_file, text_out)

            # Round-trip parse and validate written file against reference cues
            parsed_cues, fmt_meta = parse_subtitle_file(out_file)
            val = validate_cues(
                parsed_cues,
                lang=lang_up,
                fps=fps,
                font_path=font_path,
                reference_cues=raw_cues,
                format_meta=fmt_meta,
            )
            if not val["ok"]:
                all_ok = False
                all_missing_glyphs.update(val["missing_glyphs"])
            generated_files.append(
                {
                    "lang": lang_up,
                    "format": fmt,
                    "path": str(out_file.resolve()),
                    "cue_count": len(parsed_cues),
                    "validation": val,
                }
            )

    return {
        "ok": all_ok,
        "source": str(src.resolve()),
        "out_dir": str(out_root.resolve()),
        "fps": int(fps),
        "missing_glyphs": sorted(all_missing_glyphs, key=ord),
        "files": generated_files,
    }


def main(argv: Sequence[str] | None = None) -> int:
    if job_proc is not None:
        os.environ.update(job_proc.temp_env(ROOT))
    os.environ["PIP_CACHE_DIR"] = str(ROOT / "var" / "cache" / "pip")
    parser = argparse.ArgumentParser(
        prog="subs.py",
        description="LMV multi-language SRT/VTT/ASS subtitle generator, validator & cmap gate.",
    )
    parser.add_argument("--generate", default=None, metavar="LYRICS_OR_LRC", help="Input lyrics.json or .lrc")
    parser.add_argument("--out-dir", default=None, help="Output directory for generated subtitles")
    parser.add_argument("--stem", default=None, help="Base filename stem for generated subtitles")
    parser.add_argument("--langs", default=None, help="Comma-separated languages (ko,zh,en)")
    parser.add_argument("--formats", default="srt,vtt,ass", help="Comma-separated formats (srt,vtt,ass)")
    parser.add_argument("--default-lang", default="KO", help="Fallback language for single-track LRC")
    parser.add_argument("--no-wrap", action="store_true", help="Disable automatic line wrapping")

    parser.add_argument("--validate", default=None, metavar="SUB_FILE", help="Validate an .srt/.vtt/.ass file")
    parser.add_argument("--lang", default=None, help="Language code for --validate (KO, ZH, EN)")
    parser.add_argument("--ref", default=None, help="Optional reference lyrics.json / .lrc for onset/tail checks")

    parser.add_argument("--font", default=None, help="TTF/OTF/TTC font file for pure-stdlib cmap coverage gate")
    parser.add_argument("--check-font-text", default=None, help="Check literal text against --font cmap")
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--json", action="store_true")

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.check_font_text is not None:
            if not args.font:
                raise ValueError("--check-font-text 要和 --font 字体文件一起写")
            res = check_font_glyphs(args.font, args.check_font_text)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"font-cmap | ok={res['ok']} | checked={res['checked_unique_chars']} "
                    f"| missing={res['missing_glyphs']}"
                )
            return 0 if res["ok"] else 2

        if args.generate is not None:
            if not args.out_dir:
                raise ValueError("--generate 要和 --out-dir 文件夹一起写")
            langs = [x.strip() for x in args.langs.split(",") if x.strip()] if args.langs else None
            fmts = [x.strip() for x in args.formats.split(",") if x.strip()]
            res = generate_subtitles(
                args.generate,
                args.out_dir,
                stem=args.stem,
                languages=langs,
                formats=fmts,
                fps=args.fps,
                font_path=args.font,
                auto_wrap=not args.no_wrap,
                default_lang=args.default_lang,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"subs generate | ok={res['ok']} | files={len(res['files'])} "
                    f"| missing_glyphs={res['missing_glyphs']}"
                )
                for f_rec in res["files"]:
                    v = f_rec["validation"]
                    print(f"  [{f_rec['lang']}] {f_rec['format']} -> {f_rec['path']} (ok={v['ok']})")
                    for viol in v.get("violations", []):
                        print(f"    ! {viol['code']} (cue {viol['cue_index']}): {viol['detail']}")
            return 0 if res["ok"] else 2

        if args.validate is not None:
            res = validate_subtitle_file(
                args.validate,
                lang=args.lang,
                fps=args.fps,
                font_path=args.font,
                reference_path=args.ref,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"subs validate | ok={res['ok']} | lang={res['lang']} | cues={res['cue_count']} "
                    f"| missing_glyphs={res['missing_glyphs']}"
                )
                for viol in res["violations"]:
                    print(f"  ! {viol['code']} (cue {viol['cue_index']}): {viol['detail']}")
            return 0 if res["ok"] else 2

        parser.print_help()
        return 2
    except (FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        print(f"LMV subs error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
