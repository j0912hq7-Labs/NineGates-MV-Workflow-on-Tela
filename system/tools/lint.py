"""LMV Pre-GPU & Prompt/Schema/Compatibility Linter (`lint.py`).

Enforces:
- `17k+5` (`39..226`) frame legality without silent rounding (prints exact rounded-up target)
- `32`-pixel dimension multiples & full-body minimum canvas rules
- Tela 0.5.25 & `sd-cli` compatibility from `data/compat.json` (all 9 hard mutexes + silent disables)
- `<Picture K>` / `-r` reference count parity (`E_REF_COUNT`)
- H3 6-section reference-mode prompt structure, retention terms, monotonic `[Shot N]` & timestamps,
  audio styles `a|b|c|legacy`, verbatim `<d>` lyric match, forbidden slop/render/freeze/skin words,
  negative phrasing in positive prompts, explicit age numbers, `E_POSE_TWIST` turn-back + front-torso
  same-sentence mutex, and crossed/stacked hands in close-up/look prompts
- `--project-tier release` license gate (`release_ok == "可"` across `registry.json` & `licenses.json`)
- `shot.json` camera pinhole 63mm IPD geometry & `edit.json` timeline/transition validation
- `--check-sync` 3-client `SKILL.md` parity & manual 24,000-byte / LF hygiene
- Top-3 relevant historical failure lessons from `data/failures.jsonl`

Stdlib only, Windows Python 3.12+, UTF-8 no BOM, strict LF (`\\n`).
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import fnmatch
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Mapping, Sequence

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import film as fm
import job_proc
import learn
import shots
import state_db
import sync_skills

_TMP_ENV = job_proc.temp_env(ROOT)
os.environ.update(_TMP_ENV)

DATA_DIR = ROOT / "system" / "skills" / "live-action-mv" / "data"
MANUALS_DIR = ROOT / "system" / "skills" / "live-action-mv" / "manuals"
TEMPLATES_DIR = ROOT / "system" / "skills" / "live-action-mv" / "templates"
REGISTRY_PATH = ROOT / "system" / "config" / "registry.json"
COMPAT_PATH = DATA_DIR / "compat.json"
LICENSES_PATH = DATA_DIR / "licenses.json"
RECIPES_PATH = DATA_DIR / "recipes.json"

H3_SECTIONS: tuple[str, ...] = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)

VALID_RETENTION_TERMS: tuple[str, ...] = (
    "fully_preserved",
    "partially_preserved",
    "attribute_transfer",
    "weak_reference",
    "fully_copy",
    "partially_copy",
    "reference",
)

SPEED_LORA_HINTS: tuple[str, ...] = (
    "speed.pika6",
    "speed.any4",
    "speed.light8",
    "speed.hd8",
    "speed.r4",
    "pika6",
    "any4",
    "light8",
    "turbo8",
    "lite4",
    "pika_h3_flex",
    "anyflow2_h3",
    "ref2v_turbo_8step",
    "4step_ref2va",
    "8step_hd_ref2va",
)

FOUR_STEP_LORA_HINTS: tuple[str, ...] = (
    "speed.any4",
    "speed.r4",
    "any4",
    "lite4",
    "anyflow2_h3",
    "4step_ref2va",
)

TURN_BACK_TERMS: tuple[str, ...] = (
    "回头",
    "回眸",
    "从背后看",
    "背影回看",
    "回看镜头",
    "turn back",
    "turns back",
    "turning back",
    "turns her head back",
    "turn her head back",
    "looking back",
    "looks back",
    "look back",
    "over her shoulder",
    "over shoulder",
    "from behind looking",
)

FRONT_TORSO_TERMS: tuple[str, ...] = (
    "前胸",
    "前排扣",
    "前排四粒扣",
    "前襟",
    "锁骨正面",
    "胸前",
    "正面胸口",
    "front buttons",
    "front button",
    "four buttons on the front",
    "front placket",
    "frontal chest",
    "front chest",
    "front torso",
    "collarbones facing camera",
    "frontal collarbones",
    "chest facing camera",
    "front of her chest",
    "front cleavage",
)

CROSSED_HANDS_TERMS: tuple[str, ...] = (
    "交叉手臂",
    "手臂交叉",
    "双臂交叉",
    "双手交叉",
    "叠手",
    "双手交叠",
    "抱臂",
    "抱胸",
    "crossed arms",
    "arms crossed",
    "crossed hands",
    "hands crossed",
    "folded arms",
    "arms folded",
    "stacked hands",
    "hands stacked",
)

CLOSEUP_OR_LOOK_HINTS: tuple[str, ...] = (
    "特写",
    "近景",
    "胸上",
    "定妆",
    "半身",
    "close-up",
    "closeup",
    "close up",
    "chest-up",
    "chest up",
    "bust shot",
    "headshot",
    "portrait",
    "medium close-up",
)

_SECTION_HEADER_RE = re.compile(
    r"^\s*(subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music)\s*:(.*)$"
)
_ANY_H3_HEADER_MULTILINE_RE = re.compile(
    r"^\s*(?:subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music)\s*:",
    re.MULTILINE,
)
_PICTURE_TAG_RE = re.compile(r"<\s*Picture\s+(\d+)\s*>", re.IGNORECASE)
_VIDEO_TAG_RE = re.compile(r"<\s*Video\s+(\d+)\s*>", re.IGNORECASE)
_AUDIO_NUM_TAG_RE = re.compile(r"<\s*Audio\s+(\d+)\s*>", re.IGNORECASE)
_D_TAG_TOKEN_RE = re.compile(r"<\s*(/?)\s*d\s*>", re.IGNORECASE)
_IMAGE_NUM_RE = re.compile(r"(?:\bimage\s+(\d+)\b|图\s*(\d+))", re.IGNORECASE)
_SHOT_TAG_RE = re.compile(r"\[\s*Shot\s+(\d+)(?:\s+([^\]]+))?\]", re.IGNORECASE)
_TIME_RANGE_RE = re.compile(
    r"(?:(\d+):)?(\d+(?:\.\d+)?)\s*s?\s*(?:-|–|—|to|~)\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*s?",
    re.IGNORECASE,
)
_DIALOGUE_TAG_RE = re.compile(r"<d>(.*?)</d>", re.DOTALL | re.IGNORECASE)
_EXPLICIT_AGE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b\d{1,2}\s*-\s*year\s*-\s*old\b", re.IGNORECASE),
    re.compile(r"\b\d{1,2}\s+years?\s+old\b", re.IGNORECASE),
    re.compile(
        r"\b(?:eighteen|nineteen|twenty|thirty|forty)(?:-[a-z]+)?-year-old\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bage(?:d)?\s+\d{1,2}\b", re.IGNORECASE),
    re.compile(r"(?<!\d)\d{1,2}\s*岁"),
)
_NEG_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bno\s+(?:cuts?|text|typography|subtitles?|watermarks?|logos?|blur|extra\b|distortion|artifacts?|ui\b|borders?|captions?|people|crowd|glasses|earrings?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwithout\s+(?:any\s+)?(?:text|type|typography|subtitles?|watermarks?|logos?|cuts?|ui\b|captions?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:don['’]t|do\s+not)\s+[a-z]+\b", re.IGNORECASE),
    re.compile(r"(?:不要|不许|禁止|不得|切勿)[^\s，。,.!！;；:：]{1,14}"),
)


def _read_json(path: Path) -> Any:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return json.loads(raw.decode("utf-8"))


def _read_text_or_literal(val: str) -> str:
    if not val:
        return ""
    p = Path(val)
    if p.is_file():
        raw = p.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        return raw.decode("utf-8")
    return val


def _parse_size_str(raw: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*", str(raw))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def check_frame_legality(frames: int, *, label: str = "frames") -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if not shots.is_valid_17k_plus_5(frames):
        target = shots.next_valid_17k_plus_5(frames)
        if target > 226:
            hint = f"超出单镜上限 226（向上取整 17k+5 为 {target}），必须拆镜或走 T6 长镜方案"
        else:
            hint = f"禁止静默改数，请显式改为向上取整合法帧数 {target}"
        errors.append(
            {
                "code": "E_FRAME_INVALID",
                "message": f"{label}={frames} 非法（须满足 17k+5 且在 39..226 内）；{hint}",
            }
        )
    elif frames == 39:
        warnings.append(
            {
                "code": "W_SMOKE_FRAMES",
                "message": f"{label}=39 仅限冒烟测试，正式生产镜头建议 90 或 107 帧",
            }
        )
    return errors, warnings


def check_size_multiple(
    width: int,
    height: int,
    *,
    label: str = "size",
    multiple: int = 32,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if width <= 0 or height <= 0:
        errors.append({"code": "E_SIZE_INVALID", "message": f"{label}={width}x{height} 宽高必须为正整数"})
    elif width % multiple != 0 or height % multiple != 0:
        w_up = ((width + multiple - 1) // multiple) * multiple
        h_up = ((height + multiple - 1) // multiple) * multiple
        errors.append(
            {
                "code": "E_SIZE_INVALID",
                "message": f"{label}={width}x{height} 不是 {multiple} 的倍数（最近向上对齐尺寸为 {w_up}x{h_up}）",
            }
        )
    return errors


def _split_sentences(text: str) -> list[str]:
    # Strip <lora:...> suffix before splitting sentences; preserve decimal numbers like 1.5s or 2.0m
    cleaned = re.sub(r"<lora:[^>]+>", " ", text)
    return [
        s.strip()
        for s in re.split(r"(?:(?<!\d)\.|(?<=\d)\.(?!\d)|[!?;。！？；\n])+", cleaned)
        if s.strip()
    ]


def _split_tela_path_and_modifiers(spec: str) -> tuple[str, list[str]]:
    """Split a Tela CLI spec into `(base_path_or_name, lowercase_modifiers)`, preserving Windows `D:\\` drive colons."""
    s = str(spec).strip()
    if len(s) >= 3 and s[1] == ":" and s[0].isalpha() and s[2] in ("\\", "/"):
        parts = s[2:].split(":")
        return s[:2] + parts[0], [p.strip().lower() for p in parts[1:] if p.strip()]
    parts = s.split(":")
    return parts[0], [p.strip().lower() for p in parts[1:] if p.strip()]


def _word_hit(text: str, term: str) -> bool:
    # CJK terms use substring; ASCII terms use case-insensitive boundary match
    if any("\u4e00" <= ch <= "\u9fff" for ch in term):
        return term in text
    pat = r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])"
    return re.search(pat, text, flags=re.IGNORECASE) is not None


def _identity_trigger_token() -> str:
    """Trigger word of the registered identity LoRA (`trigger_token` in system\\config\\recipes.json), lower-cased."""
    try:
        data = json.loads((Path(__file__).resolve().parents[1] / "config" / "recipes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            tok = node.get("trigger_token")
            if isinstance(tok, str) and tok.strip():
                return tok.strip().lower()
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return ""


def detect_prompt_engine(prompt_text: str, audio_style: str | None = None) -> str:
    """Detect target engine ('qwen21' vs 'h3') when `--engine auto` is selected."""
    low = prompt_text.lower()
    has_h3_headers = bool(_ANY_H3_HEADER_MULTILINE_RE.search(prompt_text))
    if audio_style in ("a", "b", "c", "legacy"):
        return "h3"
    trigger = _identity_trigger_token()
    if trigger and trigger in low and not has_h3_headers:
        return "qwen21"
    if has_h3_headers:
        return "h3"
    return "qwen21"


def lint_prompt_text(
    prompt_text: str,
    *,
    source_label: str = "prompt",
    engine: str = "h3",
    refs: int | None = None,
    video_refs: int | None = None,
    audio_style: str | None = None,
    lyrics_text: str = "",
    cfg: float | None = None,
    neg_prompt: str = "",
    is_closeup_or_look: bool = False,
    compat: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def add_err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": f"[{source_label}] {msg}"})

    def add_warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": f"[{source_label}] {msg}"})

    compat_data = compat if compat is not None else (_read_json(COMPAT_PATH) if COMPAT_PATH.is_file() else {})
    pmutex = compat_data.get("prompt_mutex", {})

    # Remove trailing <lora:...> tag when checking prose
    prose_text = re.sub(r"<lora:[^>]+>", "", prompt_text).strip()
    if not prose_text:
        add_err("E_PROMPT", "提示词内容为空")
        return {"ok": False, "errors": errors, "warnings": warnings, "highest_picture_ref": 0}

    # 1. Reference count check (<Picture K> or image K / 图K)
    pic_nums = [int(m.group(1)) for m in _PICTURE_TAG_RE.finditer(prose_text)]
    highest_pic = max(pic_nums) if pic_nums else 0
    if pic_nums:
        unique_pics = sorted(set(pic_nums))
        expected_seq = list(range(1, highest_pic + 1))
        if unique_pics != expected_seq:
            add_err(
                "E_REF_COUNT",
                f"提示词 <Picture K> 编号不连续: 出现 {unique_pics}，应连续覆盖 {expected_seq}",
            )

    if refs is not None:
        if engine == "h3" or pic_nums:
            if highest_pic != refs:
                add_err(
                    "E_REF_COUNT",
                    f"参考图数量不匹配：提示词最高 <Picture K> 为 {highest_pic}，但实际传入 --refs 为 {refs}",
                )
        else:
            img_nums = [
                int(m.group(1) or m.group(2))
                for m in _IMAGE_NUM_RE.finditer(prose_text)
            ]
            highest_img = max(img_nums) if img_nums else 0
            if highest_img > 0 and highest_img != refs:
                add_err(
                    "E_REF_COUNT",
                    f"静图参考图数量不匹配：提示词最高引用 image/图 {highest_img}，但实际传入参考图数为 {refs}",
                )
            elif highest_img == 0 and refs > 1:
                add_err(
                    "E_REF_COUNT",
                    f"传入了 {refs} 张参考图，但提示词未标明对应的 image 1..{refs}",
                )

    # 1b. Video reference tag check (<Video K>)
    vid_nums = [int(m.group(1)) for m in _VIDEO_TAG_RE.finditer(prose_text)]
    highest_vid = max(vid_nums) if vid_nums else 0
    if vid_nums:
        unique_vids = sorted(set(vid_nums))
        expected_vseq = list(range(1, highest_vid + 1))
        if unique_vids != expected_vseq:
            add_err(
                "E_REF_COUNT",
                f"提示词 <Video K> 编号不连续: 出现 {unique_vids}，应连续覆盖 {expected_vseq}",
            )
    if video_refs is not None:
        if vid_nums and highest_vid != video_refs:
            add_err(
                "E_REF_COUNT",
                f"参考视频数量不匹配：提示词最高 <Video K> 为 {highest_vid}，但实际传入视频 --ref 数为 {video_refs}",
            )
        elif not vid_nums and video_refs > 0:
            add_warn(
                "W_VIDEO_REF_UNTAGGED",
                f"传入了 {video_refs} 条视频 --ref，但提示词未引用 <Video 1..{video_refs}>",
            )

    # 2. H3 6-section prompt structure check (for H3 video prompts)
    sections_found: list[tuple[str, str]] = []
    if engine == "h3":
        current_name: str | None = None
        current_lines: list[str] = []
        pre_header_lines: list[str] = []

        for line in prose_text.splitlines():
            m = _SECTION_HEADER_RE.match(line)
            if m:
                if current_name is not None:
                    sections_found.append((current_name, "\n".join(current_lines).strip()))
                current_name = m.group(1)
                inline = m.group(2).strip()
                current_lines = [inline] if inline else []
            else:
                if current_name is None:
                    if line.strip():
                        pre_header_lines.append(line.strip())
                else:
                    current_lines.append(line)
        if current_name is not None:
            sections_found.append((current_name, "\n".join(current_lines).strip()))

        found_names = [name for name, _ in sections_found]
        if pre_header_lines:
            add_err("E_PROMPT", f"H3 六段式开头之前存在游离文本: {pre_header_lines[0][:60]!r}")
        if tuple(found_names) != H3_SECTIONS:
            add_err(
                "E_PROMPT",
                f"H3 六段标题顺序或出现次数不合规：实际 {found_names}，必须严格依次各出现一次 {list(H3_SECTIONS)}",
            )
        section_map: dict[str, str] = {}
        for name, body in sections_found:
            section_map[name] = body
            if not body:
                add_err("E_PROMPT", f"H3 段落 '{name}:' 内容为空")

        # Validate retention_analysis terms
        ret_body = section_map.get("retention_analysis", "")
        if ret_body:
            for rline in ret_body.splitlines():
                rs = rline.strip()
                if not rs:
                    continue
                matched_terms = [t for t in VALID_RETENTION_TERMS if re.search(rf"\b{re.escape(t)}\b", rs)]
                if not matched_terms:
                    add_err(
                        "E_PROMPT",
                        f"retention_analysis 行缺少合法保留等级词 {list(VALID_RETENTION_TERMS)}: {rs!r}",
                    )
                # Detect bogus *_preserved / *_copy tokens
                for tok in re.findall(r"\b[a-z_]+(?:_preserved|_copy|_transfer|_reference)\b", rs):
                    if tok not in VALID_RETENTION_TERMS:
                        add_err("E_PROMPT", f"retention_analysis 含非法保留等级词 {tok!r}")

        # Validate monotonic [Shot N] numbering & timestamps in detailed_description
        det_body = section_map.get("detailed_description", "")
        if det_body:
            shot_matches = list(_SHOT_TAG_RE.finditer(det_body))
            if not shot_matches:
                add_err("E_PROMPT", "detailed_description 缺少 [Shot 1] 镜头标记")
            prev_shot_num = 0
            prev_end_sec = -1.0
            for sm in shot_matches:
                snum = int(sm.group(1))
                if snum != prev_shot_num + 1:
                    add_err(
                        "E_PROMPT",
                        f"[Shot {snum}] 编号不连续或非单调递增（上一镜为 [Shot {prev_shot_num}]）",
                    )
                prev_shot_num = snum
                extra = (sm.group(2) or "").strip()
                if extra:
                    tm = _TIME_RANGE_RE.search(extra)
                    if tm:
                        s_min = float(tm.group(1) or 0.0)
                        s_sec = s_min * 60.0 + float(tm.group(2))
                        e_min = float(tm.group(3) or 0.0)
                        e_sec = e_min * 60.0 + float(tm.group(4))
                        if e_sec <= s_sec:
                            add_err("E_PROMPT", f"[Shot {snum}] 时间戳区间非法 ({extra!r}: 结束 <= 开始)")
                        if prev_end_sec >= 0 and s_sec < prev_end_sec - 1e-6:
                            add_err(
                                "E_PROMPT",
                                f"[Shot {snum}] 时间戳起点 {s_sec:.2f}s 早于上一镜终点 {prev_end_sec:.2f}s",
                            )
                        prev_end_sec = max(prev_end_sec, e_sec)

    # 3. Audio style, <d>...</d> balance, & verbatim <d> lyric verification
    audio_nums = [int(m.group(1)) for m in _AUDIO_NUM_TAG_RE.finditer(prose_text)]
    for anum in sorted(set(audio_nums)):
        if anum != 1:
            add_err("E_PROMPT", f"H3 单镜最多支持 1 条音频 <Audio 1>，禁止出现 <Audio {anum}>")
    has_audio_tag = 1 in audio_nums
    has_s1_tag = bool(re.search(r"\(\s*S1\s*\)", prose_text))

    d_tag_tokens = _D_TAG_TOKEN_RE.findall(prose_text)
    open_d_count = sum(1 for slash in d_tag_tokens if slash == "")
    close_d_count = sum(1 for slash in d_tag_tokens if slash == "/")
    d_balanced = open_d_count == close_d_count
    if d_balanced and d_tag_tokens:
        depth = 0
        for slash in d_tag_tokens:
            depth += -1 if slash == "/" else 1
            if depth not in (0, 1):
                d_balanced = False
                break
        if depth != 0:
            d_balanced = False
    if not d_balanced:
        add_err(
            "E_PROMPT",
            f"<d>...</d> 歌词标签未闭合或不配对 (<d>={open_d_count}, </d>={close_d_count})",
        )

    d_matches = [m.group(1).strip() for m in _DIALOGUE_TAG_RE.finditer(prose_text)]
    has_d_tag = len(d_matches) > 0 or open_d_count > 0 or close_d_count > 0

    style_norm = (audio_style or "").strip().lower()
    if style_norm == "a":
        if has_audio_tag or has_s1_tag or has_d_tag:
            add_err("E_PROMPT", "口型写法甲 (--audio-style a) 严禁出现 <Audio 1>、(S1) 或 <d> 标签")
    elif style_norm == "b":
        if not has_audio_tag:
            add_err("E_PROMPT", "口型写法乙 (--audio-style b) 必须包含 <Audio 1>")
        if has_s1_tag or has_d_tag:
            add_err("E_PROMPT", "口型写法乙 (--audio-style b) 严禁出现 (S1) 或 <d> 标签")
    elif style_norm == "c":
        if not (has_audio_tag and has_s1_tag and has_d_tag):
            add_err(
                "E_PROMPT",
                f"口型官方写法丙 (--audio-style c) 必须同时包含 <Audio 1>、(S1) 与 <d> 歌词原文 "
                f"(当前: Audio1={has_audio_tag}, S1={has_s1_tag}, <d>={has_d_tag})",
            )
    elif style_norm == "legacy":
        if has_s1_tag or has_d_tag:
            add_err("E_PROMPT", "旧版 legacy (--audio <path>) 提示词不支持 (S1) 或 <d> 标签（须改用写法丙 --ref drive.wav --audio forced）")
        if has_audio_tag:
            add_warn("W_LEGACY_AUDIO_TAG", "旧版提示词含 <Audio 1>；若用 --audio <path> 传歌将不生成该标签（3.6）")
    else:
        # style_norm in ("", "auto"): ALWAYS enforce <Audio 1> / (S1) / <d> structural consistency
        if has_d_tag and not (has_s1_tag and has_audio_tag):
            add_err(
                "E_PROMPT",
                f"提示词含 <d> 歌词标签时必须同时包含 (S1) 与 <Audio 1> "
                f"(当前: Audio1={has_audio_tag}, S1={has_s1_tag}, <d>={has_d_tag})",
            )
        elif has_s1_tag and not has_audio_tag:
            add_err("E_PROMPT", "提示词含 (S1) 说话人标记时必须包含 <Audio 1>")

    if lyrics_text.strip():
        locked_raw = lyrics_text.strip()
        locked_lines: list[str] = []
        # Support JSON lyrics file or plain text lines
        if locked_raw.startswith("{") or locked_raw.startswith("["):
            try:
                lobj = json.loads(locked_raw)
                if isinstance(lobj, dict):
                    for v in lobj.values():
                        if isinstance(v, str):
                            locked_lines.append(v.strip())
                        elif isinstance(v, list):
                            for item in v:
                                if isinstance(item, dict) and isinstance(item.get("text"), str):
                                    locked_lines.append(item["text"].strip())
                                elif isinstance(item, str):
                                    locked_lines.append(item.strip())
                elif isinstance(lobj, list):
                    for item in lobj:
                        if isinstance(item, dict) and isinstance(item.get("text"), str):
                            locked_lines.append(item["text"].strip())
                        elif isinstance(item, str):
                            locked_lines.append(item.strip())
            except json.JSONDecodeError:
                pass
        if not locked_lines:
            locked_lines = [ln.strip() for ln in locked_raw.splitlines() if ln.strip()]

        if style_norm not in ("a", "b"):
            if not d_matches:
                add_err("E_PROMPT", "已提供锁定歌词 --lyrics，但提示词缺少 <d>...</d> 原词标签")
            else:
                for d_raw in d_matches:
                    # Strip optional [<Language>] prefix ONLY
                    d_lyric = re.sub(r"^\[\s*[A-Za-z_-]+\s*\]\s*", "", d_raw).strip()
                    matched = any(
                        d_lyric == cand or d_lyric.rstrip(".。!！") == cand.rstrip(".。!！") and d_lyric.rstrip(".。!！") == cand
                        for cand in locked_lines
                    )
                    if not matched and d_lyric not in locked_lines:
                        add_err(
                            "E_PROMPT",
                            f"<d> 内歌词与锁定原词逐字不一致: <d>={d_lyric!r}，锁定原词={locked_lines}",
                        )

    # 4. Forbidden words (slop, render artifacts, human freeze, Qwen2.1 skin, neg phrasing, explicit age)
    slop_words = list(
        pmutex.get(
            "forbidden_slop_words",
            ["8K", "masterpiece", "ultra-detailed", "hyperrealistic", "photorealistic", "Unreal Engine", "award-winning", "flawless skin"],
        )
    )
    artifact_words = list(
        pmutex.get(
            "forbidden_render_artifact_words",
            ["UI margin", "softbox", "subtitle", "watermark", "logo"],
        )
    )
    freeze_words = list(
        pmutex.get(
            "forbidden_human_freeze_words",
            ["holds still", "holds perfectly still", "motionless", "dead stop", "keep exact shape"],
        )
    )

    for w in slop_words:
        if _word_hit(prose_text, w):
            add_err("E_OIL" if "skin" in w.lower() else "E_PROMPT", f"命中禁写空话/磨皮词: {w!r}（附录 D.6）")

    for w in artifact_words:
        if _word_hit(prose_text, w):
            code = "E_TEXT" if w.lower() in ("ui margin", "subtitle", "watermark", "logo") else "E_PROMPT"
            add_err(code, f"命中会被画进画面的版式/器材禁词: {w!r}（F8 / 附录 D.6）")

    for w in freeze_words:
        if _word_hit(prose_text, w):
            add_err("E_STATIC", f"命中人物静止禁词: {w!r}（F1 / F2 / 附录 D.6；写机位请用 'holds a static shot'）")

    if engine == "qwen21":
        qwen_skin_words = list(
            pmutex.get(
                "qwen21_forbidden_skin_words",
                ["V-line", "cool-toned", "semi-matte", "dewy", "porcelain", "perfect face"],
            )
        ) + ["半哑光", "冷调", "V脸", "V 脸"]
        for w in qwen_skin_words:
            if _word_hit(prose_text, w):
                add_err("E_OIL", f"Qwen 2.1 提示词命中跨引擎禁用皮肤/脸型词 {w!r}（F48 / 4.6）")

    # Strip section headers before scanning for negative phrasing so 'non_diegetic_music: N/A' never trips
    body_without_headers = _SECTION_HEADER_RE.sub(r"\2", prose_text)
    for pat in _NEG_PHRASE_PATTERNS:
        m_neg = pat.search(body_without_headers)
        if m_neg:
            add_err(
                "E_PROMPT",
                f"正向提示词中禁止使用否定句式 {m_neg.group(0)!r}（6.4 #5 / D.6 #5：请改写为画面中应该有什么）",
            )
            break

    for age_pat in _EXPLICIT_AGE_PATTERNS:
        m_age = age_pat.search(prose_text)
        if m_age:
            add_err(
                "E_PROMPT",
                f"提示词禁止写入具体年龄数字 {m_age.group(0)!r}（4.6 / 5.1 #7：请统一写 'adult woman'）",
            )
            break

    # 5. E_POSE_TWIST: turn-back cue + front-torso descriptor in the SAME sentence
    turn_terms = list(pmutex.get("turn_back_vs_front_torso", {}).get("turn_back_terms", ()))
    for t in TURN_BACK_TERMS:
        if t not in turn_terms:
            turn_terms.append(t)
    front_terms = list(pmutex.get("turn_back_vs_front_torso", {}).get("front_torso_terms", ()))
    for t in FRONT_TORSO_TERMS:
        if t not in front_terms:
            front_terms.append(t)

    for sent in _split_sentences(prose_text):
        low_sent = sent.lower()
        hit_turn = next((t for t in turn_terms if t.lower() in low_sent), None)
        hit_front = next((t for t in front_terms if t.lower() in low_sent), None)
        if hit_turn and hit_front:
            add_err(
                "E_POSE_TWIST",
                f"同一句内同时出现回头词 {hit_turn!r} 与前胸/前襟描述 {hit_front!r}，会导致躯干 180° 翻转（F16）: {sent[:90]!r}",
            )

    # 6. Crossed / stacked hands in close-up / look prompts
    inferred_closeup = is_closeup_or_look or any(h in prose_text.lower() for h in CLOSEUP_OR_LOOK_HINTS)
    for term in CROSSED_HANDS_TERMS:
        if term.lower() in prose_text.lower():
            if inferred_closeup or engine in ("qwen21", "h3img"):
                add_err(
                    "E_LIMB",
                    f"定妆/近景提示词禁止写交叉叠手 ({term!r})，会导致拇指消失或戒指跑位（F17 / 6.4 #2）",
                )
            else:
                add_warn(
                    "W_CROSSED_HANDS",
                    f"提示词含交叉叠手 ({term!r})；非特写编舞若必须使用需单独试拍并逐帧数指（6.4 #2）",
                )
            break

    # 7. Negative prompt ignored when cfg == 1.0
    if cfg is not None and abs(cfg - 1.0) < 1e-6 and neg_prompt.strip():
        add_warn(
            "W_SILENT_NEG_PROMPT",
            "CFG=1.0 时负面提示词完全不生效（4.6 / D.6 #5），请勿依赖负面词拦截缺陷",
        )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "highest_picture_ref": highest_pic,
    }


def _extract_flag_values(argv: Sequence[str], *flags: str) -> list[str]:
    vals: list[str] = []
    flag_set = set(flags)
    i = 0
    n = len(argv)
    while i < n:
        tok = str(argv[i])
        if tok in flag_set:
            if i + 1 < n and not str(argv[i + 1]).startswith("--"):
                vals.append(str(argv[i + 1]))
                i += 2
                continue
            vals.append("true")
        else:
            for fl in flag_set:
                if tok.startswith(fl + "="):
                    vals.append(tok.split("=", 1)[1])
                    break
        i += 1
    return vals


def _has_flag(argv: Sequence[str], *flags: str) -> bool:
    flag_set = set(flags)
    for tok in argv:
        s = str(tok)
        if s in flag_set or any(s.startswith(fl + "=") for fl in flag_set):
            return True
    return False


def _is_audio_range_spec(audio_arg: str) -> bool:
    """Detect Tela `--audio START-END` or `path.wav:START-END` local audio range syntax."""
    s = audio_arg.strip()
    if not s or s.lower() in ("forced", "off", "none"):
        return False
    # Strip Windows drive letter prefix like D:\...
    tail = s[2:] if re.match(r"^[A-Za-z]:[\\/]", s) else s
    if re.fullmatch(r"(?:\d+:)?\d+(?:\.\d+)?s?-(?:\d+:)?\d+(?:\.\d+)?s?", s, re.IGNORECASE):
        return True
    if s.upper() == "START-END":
        return True
    if ":" in tail:
        after_colon = tail.rsplit(":", 1)[1]
        if "-" in after_colon and re.search(r"\d", after_colon):
            return True
        if after_colon.upper() == "START-END":
            return True
    return False


def _identify_asset_keys_from_strings(
    strings: Iterable[str],
    registry: Mapping[str, Any],
) -> list[str]:
    assets = registry.get("assets", {})
    by_relpath: list[tuple[str, str, str]] = []
    by_filename: dict[str, list[str]] = {}
    for k, row in assets.items():
        if not isinstance(row, Mapping):
            continue
        raw_rp = str(row.get("path", "")).replace("\\", "/").strip().lower()
        if not raw_rp:
            continue
        parts = [pt for pt in raw_rp.split("/") if pt]
        fname = parts[-1]
        parent_name = "/".join(parts[-2:]) if len(parts) >= 2 else fname
        by_relpath.append((str(k), raw_rp, parent_name))
        by_filename.setdefault(fname, []).append(str(k))

    found: list[str] = []
    for raw in strings:
        s = str(raw).strip()
        if not s:
            continue
        if s in assets:
            if s not in found:
                found.append(s)
            continue
        clean_path_str, _ = _split_tela_path_and_modifiers(s)
        clean_norm = clean_path_str.replace("\\", "/").strip().lower()
        if not clean_norm:
            continue

        matched_keys: list[str] = [
            k
            for k, relp, _ in by_relpath
            if clean_norm == relp or clean_norm.endswith("/" + relp)
        ]
        if not matched_keys:
            matched_keys = [
                k
                for k, _, par_name in by_relpath
                if "/" in par_name and (clean_norm == par_name or clean_norm.endswith("/" + par_name))
            ]
        if not matched_keys:
            fname = Path(clean_path_str).name.lower()
            cands = by_filename.get(fname, [])
            if len(cands) == 1:
                matched_keys = cands
            elif len(cands) > 1 and "/" not in clean_norm:
                matched_keys = ["sd"] if "sd" in cands else [cands[0]]

        for k in matched_keys:
            if k not in found:
                found.append(k)
    return found


def lint_video_plan(
    plan: Mapping[str, Any],
    *,
    source_label: str = "video-plan",
    compat: Mapping[str, Any],
    registry: Mapping[str, Any],
    audio_style: str | None = None,
    lyrics_text: str = "",
) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    referenced_keys: list[str] = []

    def add_err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": f"[{source_label}] {msg}"})

    def add_warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": f"[{source_label}] {msg}"})

    for k in (plan.get("asset_pins") or {}):
        if k not in referenced_keys:
            referenced_keys.append(str(k))

    argv = [str(x) for x in plan.get("argv", ())]
    for k in _identify_asset_keys_from_strings(argv, registry):
        if k not in referenced_keys:
            referenced_keys.append(k)
    for field in ("checkpoint", "lora", "loras", "controlnet", "latent_upscaler", "text_encoder", "video_vae", "audio_vae"):
        val = plan.get(field)
        if isinstance(val, str):
            for k in _identify_asset_keys_from_strings([val], registry):
                if k not in referenced_keys:
                    referenced_keys.append(k)
        elif isinstance(val, list):
            for k in _identify_asset_keys_from_strings([str(x) for x in val], registry):
                if k not in referenced_keys:
                    referenced_keys.append(k)

    # Extract parameters from either argv or structured dict fields
    frames_vals = _extract_flag_values(argv, "--frames")
    frames = int(frames_vals[-1]) if frames_vals else (int(plan["frames"]) if "frames" in plan else None)
    if frames is not None:
        f_errs, f_warns = check_frame_legality(frames, label="frames")
        for e in f_errs:
            add_err(e["code"], e["message"])
        for w in f_warns:
            add_warn(w["code"], w["message"])

    size_vals = _extract_flag_values(argv, "--size")
    size_str = size_vals[-1] if size_vals else str(plan.get("size", ""))
    base_wh: tuple[int, int] | None = None
    if size_str:
        if isinstance(plan.get("size"), list) and len(plan["size"]) == 2:
            base_wh = (int(plan["size"][0]), int(plan["size"][1]))
        else:
            base_wh = _parse_size_str(size_str)
        if base_wh is None:
            add_err("E_SIZE_INVALID", f"无法解析画面尺寸 size={size_str!r}")
        else:
            for e in check_size_multiple(base_wh[0], base_wh[1], label="size"):
                add_err(e["code"], e["message"])

    steps_vals = _extract_flag_values(argv, "--steps")
    steps = int(steps_vals[-1]) if steps_vals else (int(plan["steps"]) if "steps" in plan else None)

    cfg_vals = _extract_flag_values(argv, "--cfg")
    cfg = float(cfg_vals[-1]) if cfg_vals else float(plan.get("cfg", 1.0))

    sampler_vals = _extract_flag_values(argv, "--sampler")
    sampler = (sampler_vals[-1] if sampler_vals else str(plan.get("sampler", "euler"))).strip().lower()

    denoise_vals = _extract_flag_values(argv, "--denoise")
    denoise = float(denoise_vals[-1]) if denoise_vals else float(plan.get("denoise", 1.0))

    win_vals = _extract_flag_values(argv, "--window-frames")
    window_frames = int(win_vals[-1]) if win_vals else int(plan.get("window_frames", 0))
    window_active = window_frames > 0 or bool(plan.get("windowing"))

    win_blend_vals = _extract_flag_values(argv, "--window-blend")
    window_blend = (win_blend_vals[-1] if win_blend_vals else str(plan.get("window_blend", "average"))).strip().lower()

    kf_until_vals = _extract_flag_values(argv, "--keyframe-until")
    keyframe_until = float(kf_until_vals[-1]) if kf_until_vals else float(plan.get("keyframe_until", 0.0))

    lu_vals = _extract_flag_values(argv, "--latent-upscaler")
    lu_spec = lu_vals[-1] if lu_vals else str(plan.get("latent_upscaler", "") or "")
    lu_active = bool(lu_spec and lu_spec.lower() not in ("off", "none"))

    dual_split_s1_s2: tuple[int, int] | None = None
    refine_active = False
    taomate_active = False
    if lu_active:
        m_split = re.search(r"(?:^|:)(\d+)\+(\d+)(?:$|:)", lu_spec)
        if m_split:
            dual_split_s1_s2 = (int(m_split.group(1)), int(m_split.group(2)))
        if "denoise=" in lu_spec.lower() or str(plan.get("mode", "")).lower() == "refine":
            refine_active = True
        if "taomate" in lu_spec.lower() or str(plan.get("mode", "")).lower() == "taomate":
            taomate_active = True
        m_lusize = re.search(r"size=(\d+[xX×]\d+)", lu_spec)
        if m_lusize:
            lu_wh = _parse_size_str(m_lusize.group(1))
            if lu_wh:
                for e in check_size_multiple(lu_wh[0], lu_wh[1], label="latent_upscaler.size"):
                    add_err(e["code"], e["message"])
    if dual_split_s1_s2 is None and isinstance(plan.get("split"), list) and len(plan["split"]) == 2:
        s1, s2 = int(plan["split"][0]), int(plan["split"][1])
        if s1 > 0 or s2 > 0:
            dual_split_s1_s2 = (s1, s2)
            lu_active = True

    dual_split_active = dual_split_s1_s2 is not None or str(plan.get("mode", "")).lower() in ("split", "super", "dual_split")

    cn_vals = _extract_flag_values(argv, "--controlnet")
    controlnet_active = bool(
        (cn_vals and cn_vals[-1].lower() not in ("off", "none"))
        or (plan.get("controlnet") and str(plan.get("controlnet")).lower() not in ("off", "none", "false"))
    )

    spec_vals = _extract_flag_values(argv, "--spectral")
    spectral_active = bool(
        (spec_vals and spec_vals[-1].lower() not in ("off", "none", "false", "0"))
        or (plan.get("spectral") and str(plan.get("spectral")).lower() not in ("off", "none", "false", "0"))
    )

    facefix_active = _has_flag(argv, "--facefix") or bool(plan.get("facefix"))
    canvas_active = _has_flag(argv, "--canvas") or bool(plan.get("canvas"))
    mask_active = _has_flag(argv, "--mask") or bool(plan.get("mask"))
    first_frame_active = _has_flag(argv, "--first-frame") or bool(plan.get("first_frame"))
    last_frame_active = _has_flag(argv, "--last-frame") or bool(plan.get("last_frame"))
    pins_active = _has_flag(argv, "--pins") or bool(plan.get("pins"))
    remake_active = _has_flag(argv, "--remake") or bool(plan.get("remake"))
    dub_active = _has_flag(argv, "--dub") or bool(plan.get("dub"))
    extend_vals = _extract_flag_values(argv, "--extend")
    extend_spec = extend_vals[-1] if extend_vals else str(plan.get("extend", "") or "")
    extend_active = bool(extend_spec and extend_spec.lower() not in ("off", "none"))
    pixel_upscaler_vals = _extract_flag_values(argv, "--upscaler")
    pixel_upscaler_active = bool(
        (pixel_upscaler_vals and pixel_upscaler_vals[-1].lower() not in ("off", "none"))
        or plan.get("upscaler")
    )
    stop_after_active = _has_flag(argv, "--stop-after-step") or bool(plan.get("stop_after_step"))
    resume_step_active = _has_flag(argv, "--resume-step") or bool(plan.get("resume_step"))
    guidance_vals = _extract_flag_values(argv, "--guidance")
    guidance_active = bool(
        (guidance_vals and guidance_vals[-1].lower() not in ("off", "none"))
        or plan.get("guidance")
    )
    slg_vals = _extract_flag_values(argv, "--slg")
    slg_active = bool((slg_vals and slg_vals[-1].lower() not in ("off", "none")) or plan.get("slg"))
    ref_mask_active = _has_flag(argv, "--ref-mask") or bool(plan.get("ref_mask"))
    dwd_active = _has_flag(argv, "--dwd-adapter") or bool(plan.get("dwd_adapter"))
    reuse_active = _has_flag(argv, "--reuse") or bool(plan.get("reuse"))
    capture_hessians_active = _has_flag(argv, "--capture-hessians") or bool(plan.get("capture_hessians"))
    diff_diff_vals = _extract_flag_values(argv, "--diff-diffusion")
    diff_diff_active = bool(diff_diff_vals and diff_diff_vals[-1].lower() == "on")

    ref_cache_vals = _extract_flag_values(argv, "--ref-cache")
    ref_cache_mode = (ref_cache_vals[-1] if ref_cache_vals else str(plan.get("ref_cache", "off"))).strip().lower()
    ref_cache_active = ref_cache_mode not in ("", "off", "none", "false")

    step_cache_vals = _extract_flag_values(argv, "--step-cache")
    step_cache_mode = (step_cache_vals[-1] if step_cache_vals else str(plan.get("step_cache", "off"))).strip().lower()
    step_cache_active = step_cache_mode not in ("", "off", "none", "false")
    liteca_active = "liteca" in step_cache_mode or bool(plan.get("liteca"))

    spark_vals = _extract_flag_values(argv, "--spark")
    spark_mode = (spark_vals[-1] if spark_vals else str(plan.get("spark", "off"))).strip().lower()
    spark_active = spark_mode not in ("", "off", "none", "false")
    spark_reblock_vals = _extract_flag_values(argv, "--spark-reblock-reuse")
    spark_reblock_off = bool(spark_reblock_vals and spark_reblock_vals[-1].lower() == "off") or (
        str(plan.get("spark_reblock_reuse", "")).lower() == "off"
    )

    ref_tokens_vals = _extract_flag_values(argv, "--ref-tokens")
    pcrg_active = any("pcrg" in v.lower() for v in ref_tokens_vals) or str(plan.get("ref_tokens", "")).lower() == "pcrg"

    audio_vals = _extract_flag_values(argv, "--audio")
    if not audio_vals and plan.get("audio"):
        audio_vals = [str(plan["audio"])]
    audio_range_active = any(_is_audio_range_spec(a) for a in audio_vals) or bool(plan.get("audio_range"))

    # LoRA & Quant inspection
    lora_vals = [v for v in _extract_flag_values(argv, "--lora") if v.lower() not in ("none", "off", "")]
    if isinstance(plan.get("loras"), list):
        lora_vals.extend(str(x) for x in plan["loras"] if str(x).lower() not in ("none", "off", ""))
    elif isinstance(plan.get("lora"), str) and plan["lora"].lower() not in ("none", "off", ""):
        lora_vals.append(plan["lora"])

    speed_loras = [
        lv for lv in lora_vals if any(h in lv.lower() for h in SPEED_LORA_HINTS)
    ]
    has_4step_lora = any(any(h in lv.lower() for h in FOUR_STEP_LORA_HINTS) for lv in speed_loras)
    non_speed_loras = [lv for lv in lora_vals if lv not in speed_loras]

    ckpt_vals = _extract_flag_values(argv, "--checkpoint")
    ckpt_str = (ckpt_vals[-1] if ckpt_vals else str(plan.get("checkpoint", ""))).lower()
    quant_vals = [q.lower() for q in _extract_flag_values(argv, "--quant")]
    if isinstance(plan.get("quant"), Mapping):
        quant_vals.extend(f"{k}={v}".lower() for k, v in plan["quant"].items())
    elif isinstance(plan.get("quant"), str):
        quant_vals.append(plan["quant"].lower())

    nvfp4_active = (
        any(tag in ckpt_str for tag in ("nvfp4", "int4"))
        or any(q.startswith("dit=") and any(tag in q for tag in ("nvfp4", "int4")) for q in quant_vals)
    )

    # --- HARD MUTEXES HM-1 .. HM-9 ---
    # HM-1: latent upscaler
    if lu_active:
        if pixel_upscaler_active:
            add_err("E_COMPAT", "HM-1 硬互斥：--latent-upscaler 不能与像素 --upscaler 同用")
        if stop_after_active or resume_step_active:
            add_err("E_COMPAT", "HM-1 硬互斥：--latent-upscaler 不能与 --stop-after-step / --resume-step 同用")
        if remake_active:
            add_err("E_COMPAT", "HM-1 硬互斥：--latent-upscaler 不能与 --remake 同用")
        if audio_range_active:
            add_err("E_COMPAT", "HM-1 硬互斥：Tela 0.5.25 中 --latent-upscaler 与局部音频窗 --audio START-END 直接冲突报错")
        if facefix_active:
            add_err("E_COMPAT", "HM-1/HM-6 硬互斥：--latent-upscaler 不能与 --facefix 同用")
        if extend_active and ":soft" not in extend_spec.lower():
            add_err("E_COMPAT", "HM-1 硬互斥：--latent-upscaler 配 --extend 仅支持 :soft 模式")

    # HM-2: dual-split (:S1+S2)
    if dual_split_active:
        if dual_split_s1_s2 and steps is not None and (dual_split_s1_s2[0] + dual_split_s1_s2[1]) != steps:
            add_err(
                "E_COMPAT",
                f"HM-2 硬互斥：双采步数 S1+S2 ({dual_split_s1_s2[0]}+{dual_split_s1_s2[1]}={sum(dual_split_s1_s2)}) 必须等于 --steps ({steps})",
            )
        if (steps is not None and steps <= 4) or has_4step_lora:
            add_err("E_COMPAT", "HM-2/HM-8 硬互斥：4 步档（steps<=4 或 4 步加速 LoRA）禁止双采 split")
        if denoise < 1.0 - 1e-6:
            add_err("E_COMPAT", f"HM-2 硬互斥：双采禁止 --denoise < 1.0（当前 {denoise}）")
        if window_active:
            add_err("E_COMPAT", "HM-2/HM-4 硬互斥：双采禁止与分窗 (--window-frames > 0) 同用")
        if taomate_active:
            add_err("E_COMPAT", "HM-2 硬互斥：TaoMate 不能配双采")
        if controlnet_active:
            add_err("E_COMPAT", "HM-2/HM-3 硬互斥：双采 (dual-split) 与 --controlnet 互斥报错")
        if spectral_active:
            add_err("E_COMPAT", "HM-2/HM-5 硬互斥：双采与 --spectral 互斥报错")
        if frames in (124, 141, 192):
            add_warn("W_UNTESTED_SPLIT", f"双采帧长 {frames} 尚未经 V16 实测，显存不足时可能触发自动分窗报错")

    # HM-3: ControlNet
    if controlnet_active:
        if refine_active:
            add_err("E_COMPAT", "HM-3 硬互斥：--controlnet 不能与 Refine (:denoise) 同用（仅允许直出或纯 :x2）")
        if window_active:
            add_err("E_COMPAT", "HM-3 硬互斥：--controlnet 不能与分窗同用")
        if step_cache_active or reuse_active or ref_cache_active:
            add_err("E_COMPAT", "HM-3 硬互斥：--controlnet 必须关闭所有缓存 (--step-cache / --reuse / --ref-cache)")
        if pcrg_active or any(":ref" in lv.lower() for lv in lora_vals):
            add_err("E_COMPAT", "HM-3 硬互斥：--controlnet 不能与 --ref-tokens pcrg 或 :ref LoRA 同用")
        if canvas_active or mask_active or facefix_active or capture_hessians_active or spectral_active:
            add_err("E_COMPAT", "HM-3 硬互斥：--controlnet 不能与 --canvas/--mask/--facefix/--capture-hessians/--spectral 同用")
        if nvfp4_active:
            add_err("E_COMPAT", "HM-3/HM-9 硬互斥：--controlnet 仅接受 INT8/BF16 底模，禁止与 NVFP4/INT4 同用")

    # HM-4: Windowing
    if window_active:
        if cfg > 1.0 + 1e-6:
            add_err("E_COMPAT", f"HM-4 硬互斥：分窗拒绝 --cfg > 1（当前 cfg={cfg}）")
        if keyframe_until > 0 and (first_frame_active or last_frame_active or pins_active):
            add_err("E_COMPAT", "HM-4 硬互斥：分窗带关键帧/首尾帧时禁止 --keyframe-until > 0")
        if ref_mask_active or dwd_active or pcrg_active or guidance_active or slg_active:
            add_err("E_COMPAT", "HM-4 硬互斥：分窗禁止与 --guidance / --slg / --ref-mask / --dwd-adapter / pcrg 同用")
        if spectral_active:
            add_err("E_COMPAT", "HM-4/HM-5 硬互斥：分窗禁止与 --spectral 同用")
        multistep_samplers = {"res_multistep", "er_sde", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_3m_sde"}
        if sampler in multistep_samplers and window_blend != "pin":
            add_err(
                "E_COMPAT",
                f"HM-4 硬互斥：分窗使用多步采样器 {sampler!r} 时 --window-blend 必须为 'pin'（禁止 {window_blend!r}）",
            )
        if ((steps is not None and steps <= 4) or has_4step_lora) and not spark_reblock_off:
            add_err("E_COMPAT", "HM-4 硬互斥：≤4 步分窗必须显式传入 --spark-reblock-reuse off")

    # HM-5: Spectral
    if spectral_active:
        allowed_spec_samplers = {"lcm", "euler", "piflow", "res_multistep", "dpmpp_2m"}
        if sampler not in allowed_spec_samplers:
            add_err("E_COMPAT", f"HM-5 硬互斥：--spectral 仅支持 {sorted(allowed_spec_samplers)}，不支持 {sampler!r}")
        if any((
            lu_active, window_active, remake_active, dub_active, extend_active,
            guidance_active, slg_active, diff_diff_active, canvas_active, mask_active,
            facefix_active, controlnet_active, keyframe_until > 0, denoise < 1.0 - 1e-6,
            stop_after_active, resume_step_active,
        )):
            add_err("E_COMPAT", "HM-5 硬互斥：--spectral 与放大器/分窗/引导/重绘/遮罩/ControlNet 等功能冲突")

    # HM-6: Facefix
    if facefix_active:
        if not (canvas_active and mask_active):
            add_err("E_COMPAT", "HM-6 硬互斥：--facefix 必须同时提供 --canvas 与 --mask")
        if any((first_frame_active, last_frame_active, pins_active, remake_active, lu_active, spectral_active, controlnet_active, dub_active)):
            add_err(
                "E_COMPAT",
                "HM-6 硬互斥：--facefix 禁止与 --first-frame/--last-frame/--pins/--latent-upscaler/--remake/--controlnet/--spectral/--dub 同用",
            )

    # HM-7: Forced audio & dub + classify image_refs (<Picture K>), video_refs (<Video K>), audio_refs (<Audio K>)
    ref_vals = _extract_flag_values(argv, "--ref")
    if isinstance(plan.get("refs"), list):
        ref_vals.extend(str(x) for x in plan["refs"])
    audio_exts = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus")
    video_exts = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
    audio_refs: list[str] = [str(x) for x in plan.get("audio_refs", ())] if isinstance(plan.get("audio_refs"), list) else []
    video_refs: list[str] = [str(x) for x in plan.get("video_refs", ())] if isinstance(plan.get("video_refs"), list) else []
    image_refs: list[str] = []
    for r in ref_vals:
        base_r = _split_tela_path_and_modifiers(r)[0].lower()
        if base_r.endswith(audio_exts):
            audio_refs.append(r)
        elif base_r.endswith(video_exts):
            video_refs.append(r)
        else:
            image_refs.append(r)

    forced_audio_active = any(a.strip().lower() == "forced" for a in audio_vals) or bool(plan.get("audio_forced"))
    direct_audio_files = [a for a in audio_vals if a.strip().lower() not in ("forced", "off", "none", "")]
    total_audio_inputs = len(audio_refs) + len(direct_audio_files)
    if forced_audio_active and total_audio_inputs == 0:
        add_err("E_COMPAT", "HM-7 硬互斥：--audio forced 强制音频模式至少需要 1 条音频输入（当前为 0 条音频参考）")
    if total_audio_inputs > 1:
        add_err("E_COMPAT", "HM-7 硬互斥：强制音频模式禁止传入两条以上独立音频参考")
    if dub_active and any((canvas_active, mask_active, facefix_active, controlnet_active, lu_active, pixel_upscaler_active, extend_active, spectral_active)):
        add_err("E_COMPAT", "HM-7 硬互斥：--dub 与画布/遮罩/facefix/ControlNet/放大器/extend/spectral 冲突")

    # HM-8: Speed LoRAs
    if len(speed_loras) > 1:
        add_err("E_COMPAT", f"HM-8 硬互斥：严禁同时挂载超过 1 颗加速 LoRA: {speed_loras}")
    if speed_loras and abs(cfg - 1.0) > 1e-6:
        add_err("E_COMPAT", f"HM-8 硬互斥：加速 LoRA ({speed_loras[0]}) 必须配 --cfg 1（当前 cfg={cfg}）")
    if speed_loras and non_speed_loras and (has_4step_lora or (steps is not None and steps <= 6)):
        add_err("E_COMPAT", "HM-8 硬互斥：4–6 步蒸馏加速 LoRA 禁止与角色 LoRA 叠挂（3.5.4 身份漂移）")

    # HM-9: NVFP4 / INT4 LoRA mode (Tela defaults to :fold whenever :branch is omitted)
    if nvfp4_active:
        for lv in lora_vals:
            _, l_mods = _split_tela_path_and_modifiers(lv)
            if "branch" not in l_mods or "fold" in l_mods:
                add_err(
                    "E_COMPAT",
                    f"HM-9 硬互斥：NVFP4/INT4 底模挂 LoRA 必须显式指定 :branch 模式（拒绝默认/显式 :fold: {lv!r}）",
                )

    # DnA ref-cache character shot policy
    if ref_cache_active:
        add_err("E_COMPAT", "人物镜头禁用 --ref-cache（DnA 参考缓存实测使身份跌至 0.605）")

    # --- SILENT-DISABLE WARNINGS SD-1 .. SD-5 ---
    if liteca_active:
        if dual_split_active:
            add_warn("W_SILENT_LITECA", "SD-1 静默失效：双采 (dual-split) 两段均会自动关闭 LiteCa（首段 stop_after_step，次段 <10 步）")
        elif window_active or (steps is not None and steps < 10) or spectral_active or slg_active or keyframe_until > 0 or sampler == "res_2s" or dwd_active or stop_after_active or controlnet_active or audio_range_active or extend_active:
            add_warn("W_SILENT_LITECA", "SD-1 静默失效：当前采样/步数/分窗/引导设置下 LiteCa 会被 Tela 自动关闭")

    if window_active and (ref_cache_active or step_cache_active):
        add_warn("W_SILENT_WINDOW_CACHE", "SD-2 静默失效：分窗模式会自动关闭 --ref-cache 与 --step-cache")

    if spark_active and base_wh is not None and frames is not None:
        latent_rows = (base_wh[0] // 16) * (base_wh[1] // 16) * ((frames - 1) // 4 + 1)
        if latent_rows < 12288:
            add_warn(
                "W_SILENT_SPARK_SMALL",
                f"SD-4 静默退化：当前潜空间行数 {latent_rows} < 12288，Spark 会自动退回稠密注意力计算",
            )
    if spark_active and taomate_active:
        add_warn("W_SILENT_SPARK_TAOMATE", "SD-4 静默改参：TaoMate 配 Spark 时自动强制 --spark-warmup 0")

    if sampler == "res_2s" and any(t in step_cache_mode for t in ("tea", "taylor")):
        add_warn("W_SILENT_RES2S_CACHE", "SD-5 静默失效：res_2s 采样器会自动关闭 tea/taylor step-cache")

    neg_vals = _extract_flag_values(argv, "--prompt-neg")
    neg_prompt = neg_vals[-1] if neg_vals else str(plan.get("prompt_neg", ""))
    if abs(cfg - 1.0) < 1e-6 and neg_prompt.strip():
        add_warn("W_SILENT_NEG_PROMPT", "CFG=1.0 时 --prompt-neg 负面词被静默忽略，不起任何作用")

    # Prompt inspection if prompt is referenced in plan
    prompt_vals = _extract_flag_values(argv, "--prompt")
    raw_prompt_spec = prompt_vals[-1] if prompt_vals else str(plan.get("prompt", ""))
    if raw_prompt_spec:
        if raw_prompt_spec.startswith("@"):
            pfile = Path(raw_prompt_spec[1:])
            if pfile.is_file():
                ptxt = _read_text_or_literal(str(pfile))
            else:
                add_err("E_PROMPT", f"找不到 @提示词文件: {pfile}")
                ptxt = ""
        else:
            ptxt = _read_text_or_literal(raw_prompt_spec)

        if ptxt:
            inferred_style = audio_style
            if not inferred_style:
                if audio_refs:
                    inferred_style = "c" if (_D_TAG_TOKEN_RE.search(ptxt) or "(S1)" in ptxt) else "b"
                elif direct_audio_files:
                    inferred_style = "legacy" if "<audio 1>" in ptxt.lower() else "a"
                else:
                    inferred_style = "auto"
            pres = lint_prompt_text(
                ptxt,
                source_label=f"{source_label}:prompt",
                engine="h3",
                refs=len(image_refs),
                video_refs=len(video_refs),
                audio_style=inferred_style,
                lyrics_text=lyrics_text,
                cfg=cfg,
                neg_prompt=neg_prompt,
                compat=compat,
            )
            errors.extend(pres["errors"])
            warnings.extend(pres["warnings"])

    is_trial = bool(plan.get("is_trial") or plan.get("trial") or _has_flag(argv, "--trial"))
    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "referenced_keys": referenced_keys,
        "is_trial": is_trial,
    }


def lint_still_plan(
    plan: Mapping[str, Any],
    *,
    source_label: str = "still-plan",
    compat: Mapping[str, Any],
    registry: Mapping[str, Any],
) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    referenced_keys: list[str] = []

    def add_err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": f"[{source_label}] {msg}"})

    def add_warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": f"[{source_label}] {msg}"})

    for k in (plan.get("asset_pins") or {}):
        if k not in referenced_keys:
            referenced_keys.append(str(k))

    argv = [str(x) for x in plan.get("argv", ())]
    for k in _identify_asset_keys_from_strings(argv, registry):
        if k not in referenced_keys:
            referenced_keys.append(k)
    for field in ("binary", "diffusion_model", "controlnet", "vae", "llm", "lora", "face_reference", "reference"):
        val = plan.get(field)
        if isinstance(val, str):
            for k in _identify_asset_keys_from_strings([val], registry):
                if k not in referenced_keys:
                    referenced_keys.append(k)

    w_vals = _extract_flag_values(argv, "-W", "--width")
    h_vals = _extract_flag_values(argv, "-H", "--height")
    width = int(w_vals[-1]) if w_vals else (int(plan["width"]) if "width" in plan else None)
    height = int(h_vals[-1]) if h_vals else (int(plan["height"]) if "height" in plan else None)
    if width is not None and height is not None:
        for e in check_size_multiple(width, height, label="still_size"):
            add_err(e["code"], e["message"])

    cfg_vals = _extract_flag_values(argv, "--cfg-scale", "--cfg")
    cfg = float(cfg_vals[-1]) if cfg_vals else float(plan.get("cfg_scale", plan.get("cfg", 1.0)))

    neg_vals = _extract_flag_values(argv, "-n", "--negative-prompt")
    neg_prompt = neg_vals[-1] if neg_vals else str(plan.get("negative_prompt", ""))
    if abs(cfg - 1.0) < 1e-6 and neg_prompt.strip():
        add_warn("W_SILENT_NEG_PROMPT", "sd-cli 在 CFG=1.0 时负面词 (-n) 不起作用（4.6）")

    # 3-reference mix hard block (F36 / F39)
    refs = _extract_flag_values(argv, "-r", "--ref")
    if isinstance(plan.get("refs"), list):
        refs.extend(str(x) for x in plan["refs"])
    if len(refs) >= 3:
        add_err(
            "E_REF_COUNT",
            f"严禁三张及以上参考图混喂（检测到 {len(refs)} 张 -r 参考；F36/F39：一张参考图只管一件事，静图最多两张）",
        )

    # Stock VAE check (Defect #5)
    is_trial = bool(plan.get("is_trial") or plan.get("trial") or _has_flag(argv, "--trial"))
    if "image.stock" in referenced_keys and not is_trial:
        add_err("E_COMPAT", "生产出图禁用旧版官方分块 VAE (image.stock)，须使用 texture-fix VAE (image.texture)")

    # 512 VAE tiling warning/check (F46)
    if _has_flag(argv, "--vae-tiling") or plan.get("vae_tiling"):
        tile_vals = _extract_flag_values(argv, "--vae-tile-size")
        tile_str = tile_vals[-1] if tile_vals else str(plan.get("vae_tile_size", ""))
        if "512" in tile_str or not tile_str:
            add_warn(
                "W_VAE_TILE_512",
                "启用了 512 分块 VAE 解码 (--vae-tiling)，接缝穿过面部会留下紫色竖缝（F46：默认应整张一次解码）",
            )

    # Qwen 2.1 Fun-ControlNet environment checks (F40)
    env = plan.get("env") if isinstance(plan.get("env"), Mapping) else {}
    is_q21fun = (
        "sd.q21fun" in referenced_keys
        or "image.control.qwen21fun" in referenced_keys
        or (argv and ("q21fun" in argv[0].lower() or "redfanrig" in argv[0].lower()))
        or any(str(k).startswith("LMV_Q21_") for k in env)
    )
    if is_q21fun:
        pose_ppm = env.get("LMV_Q21_POSE") or plan.get("pose_ppm")
        depth_ppm = env.get("LMV_Q21_DEPTH") or plan.get("depth_ppm")
        if pose_ppm and depth_ppm:
            add_err(
                "E_COMPAT",
                "Qwen 2.1 Fun-ControlNet 严禁骨架与深度双路同开（F40：官方基线要求单路控制、强度 1.0、全程不衰减）",
            )
        if "LMV_Q21_FULL_UNTIL" in env and "LMV_Q21_FADE_UNTIL" in env:
            full_u = float(env["LMV_Q21_FULL_UNTIL"])
            fade_u = float(env["LMV_Q21_FADE_UNTIL"])
            if not (full_u > fade_u):
                add_err(
                    "E_COMPAT",
                    f"LMV_Q21_FULL_UNTIL ({full_u}) 必须严格大于 LMV_Q21_FADE_UNTIL ({fade_u})",
                )
        model_args = _extract_flag_values(argv, "--model-args")
        if argv and not any("qwen_image_2_1_prefix_cache=false" in ma for ma in model_args):
            add_err("E_COMPAT", "改版 sd.q21fun 必须传入 --model-args qwen_image_2_1_prefix_cache=false")
        init_imgs = _extract_flag_values(argv, "-i", "--init-img")
        if argv and not refs and not init_imgs:
            add_err("E_COMPAT", "改版 sd.q21fun 必须传入 -r (HEAD-FLAT) 或 -i 以激活 VAE 条件链")
        if argv and not refs and init_imgs:
            add_warn("W_NO_FACE_REF", "出图未传入正脸母图 -r CANON-HEAD-FLAT.png（F40/I12：易丢脸或扭曲）")

    # Prompt check
    p_vals = _extract_flag_values(argv, "-p", "--prompt")
    ptxt = p_vals[-1] if p_vals else str(plan.get("prompt", ""))
    if ptxt:
        ptxt_loaded = _read_text_or_literal(ptxt)
        # Full-body canvas check (forbid 2048x1152 full-body, short side >= 1536)
        low_p = ptxt_loaded.lower()
        is_full_body = any(
            kw in low_p
            for kw in ("full-body", "full body", "full-length", "crown to soles", "全身", "两只靴尖")
        )
        if is_full_body and width is not None and height is not None:
            if min(width, height) < 1536 and {width, height} == {2048, 1152}:
                add_err(
                    "E_SIZE_INVALID",
                    f"全身定妆图严禁使用 {width}x{height}（短边仅 1152，实测眼距仅 39 px；4.5 要求 2752x1536 或 1536x2752）",
                )
            elif min(width, height) < 1536:
                add_warn(
                    "W_FULL_BODY_SMALL_SHORT_SIDE",
                    f"全身图尺寸 {width}x{height} 短边 < 1536（建议 2752x1536 或 1536x2752）",
                )

        engine_family = "h3img" if any("h3_image" in k.lower() for k in referenced_keys) else "qwen21"
        pres = lint_prompt_text(
            ptxt_loaded,
            source_label=f"{source_label}:prompt",
            engine=engine_family,
            refs=len(refs) if refs else None,
            cfg=cfg,
            neg_prompt=neg_prompt,
            is_closeup_or_look=True,
            compat=compat,
        )
        errors.extend(pres["errors"])
        warnings.extend(pres["warnings"])

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "referenced_keys": referenced_keys,
        "is_trial": is_trial,
    }


def lint_edit_data(edit_obj: Any, project_dir: Path, *, source_label: str = "edit.json") -> dict[str, Any]:
    """A timeline with nothing missing and nothing twice, made of files that are there. The films in it may still be placeholders."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def add_err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": f"[{source_label}] {msg}"})

    def add_warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": f"[{source_label}] {msg}"})

    schema = shots.load_schema("edit", TEMPLATES_DIR)
    for e in shots.validate_against_schema(edit_obj, schema):
        add_err("E_SCHEMA", e)

    if not isinstance(edit_obj, Mapping):
        return {"ok": False, "errors": errors, "warnings": warnings}

    song = edit_obj.get("song")
    total_frames = edit_obj.get("total_frames")
    tail_frames = edit_obj.get("tail_frames", 0)
    if isinstance(song, Mapping) and isinstance(song.get("samples"), int) and isinstance(total_frames, int) and isinstance(tail_frames, int):
        expected_total = fm.song_frames(song["samples"]) + tail_frames
        if total_frames != expected_total:
            add_err(
                "E_EDIT_SEAM",
                f"total_frames={total_frames} != ceil(samples({song['samples']})/2000) + tail_frames({tail_frames}) = {expected_total}",
            )

    clips = edit_obj.get("clips")
    if isinstance(clips, list) and clips:
        prev_end = 0
        designed_transitions: set[str] = set()
        for idx, clip in enumerate(clips):
            if not isinstance(clip, Mapping):
                continue
            out_f = clip.get("out_frame")
            n_f = clip.get("frames")
            if isinstance(out_f, int) and isinstance(n_f, int):
                if out_f < prev_end:
                    add_err("E_EDIT_SEAM", f"clips[{idx}] ({clip.get('shot')}) out_frame={out_f} 与上一镜结束帧 {prev_end} 重叠")
                elif out_f > prev_end:
                    add_err("E_EDIT_SEAM", f"第 {prev_end} 到 {out_f - 1} 帧空着：clips[{idx}] ({clip.get('shot')}) 从第 {out_f} 帧才开始")
                prev_end = out_f + n_f
                if isinstance(total_frames, int) and prev_end > total_frames:
                    add_err("E_EDIT_SEAM", f"clips[{idx}] 结束帧 {prev_end} 超出 total_frames={total_frames}")

            cmap = clip.get("map")
            if isinstance(cmap, list) and any(isinstance(a, list) and isinstance(b, list) and len(a) == len(b) == 2 and b[1] - a[1] != b[0] - a[0] for a, b in zip(cmap, cmap[1:])):
                add_warn("W_RETIMED", f"clips[{idx}] ({clip.get('shot')}) 变速了。这一段要是开口唱，嘴就和歌对不上，改回一帧对一帧")

            # Transition budget & handle checks
            tr = clip.get("transition_out")
            if isinstance(tr, Mapping):
                ttype = str(tr.get("type", "cut"))
                if ttype != "cut":
                    designed_transitions.add(ttype)
                    tframes = int(tr.get("frames", 0))
                    if tframes < 2:
                        add_err("E_EDIT_SEAM", f"clips[{idx}] 非硬切转场 {ttype!r} 必须指定 frames >= 2")
                    elif isinstance(cmap, list) and len(cmap) >= 2 and idx + 1 < len(clips):
                        half = tframes // 2
                        next_clip = clips[idx + 1]
                        next_map = next_clip.get("map") if isinstance(next_clip, Mapping) else None
                        if isinstance(next_map, list) and len(next_map) >= 1 and isinstance(next_map[0], list) and len(next_map[0]) == 2:
                            next_src_in = int(next_map[0][1])
                            if next_src_in < half:
                                add_err(
                                    "E_EDIT_SEAM",
                                    f"clips[{idx + 1}] ({next_clip.get('shot')}) 源片头把手仅 {next_src_in} 帧，不足以覆盖 {ttype} 转场前半段 {half} 帧",
                                )

        if isinstance(total_frames, int) and prev_end > total_frames - tail_frames:
            add_err("E_EDIT_SEAM", f"最后一段到第 {prev_end} 帧，比歌长：歌到第 {total_frames - tail_frames} 帧完。片尾的黑场不用镜头铺")
        if isinstance(total_frames, int) and prev_end < total_frames - tail_frames:
            add_err("E_EDIT_SEAM", f"第 {prev_end} 到 {total_frames - tail_frames - 1} 帧空着：最后一段没有铺到底")

        if len(designed_transitions) > 3:
            add_warn(
                "W_TRANSITION_BUDGET",
                f"全片设计转场达 {len(designed_transitions)} 种 {sorted(designed_transitions)}（经验规则上限为 3 种）",
            )

    layers = edit_obj.get("layers")
    if isinstance(layers, list):
        for idx, layer in enumerate(layers):
            if not isinstance(layer, Mapping):
                continue
            stage = layer.get("stage")
            domain = layer.get("domain")
            alpha = layer.get("alpha")
            fname = str(layer.get("file", "")).lower()
            if fname.endswith(".exr") and alpha == "straight" and domain == "display":
                add_err("E_COMP_EDGE", f"layers[{idx}] EXR 图层误标为 straight+display，会产生预乘黑边（F45）")
            if stage == "composite" and domain != "linear":
                add_warn("W_LAYER_DOMAIN", f"layers[{idx}] composite 阶段图层建议使用 domain='linear'")
            if stage == "graphics" and domain != "display":
                add_warn("W_LAYER_DOMAIN", f"layers[{idx}] graphics 阶段图层建议使用 domain='display'")

    files = [("歌", song, "file")]
    for group, rows, key in (("clips", clips, "source"), ("layers", layers, "file")):
        files += [(f"{group}[{n}]", row, key) for n, row in enumerate(rows if isinstance(rows, list) else ())]
    for name, row, key in files:
        if not isinstance(row, Mapping) or not isinstance(row.get(key), str):
            continue
        try:
            path = shots.locate(row[key], project_dir)
            if path.is_file() and state_db.sha256_file(path) != row.get("sha256"):
                add_err("E_EDIT_FILE", f"{name}：{row[key]} 和写的指纹对不上，文件换过。确认是要用的那一份，再把新指纹写进去")
        except (OSError, ValueError) as exc:
            add_err("E_EDIT_FILE", f"{name}：{exc}")

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}


def film_folder(edit_path: Path, project: Path | None) -> Path:
    """The film an edit list belongs to: the one that is named, or the one whose ledger lies above it."""
    home = project or next((p for p in edit_path.resolve().parents if (p / "state.db").is_file()), None)
    if home is None:
        raise ValueError("看不出这份剪辑表是哪部片子的，加上 --project 项目名")
    return home


def check_license_tier(
    *,
    project_tier: str,
    model_keys: Sequence[str],
    registry: Mapping[str, Any],
    licenses_db: Mapping[str, Any],
    is_trial: bool = False,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    tier = project_tier.strip().lower()
    if tier not in ("internal", "release"):
        errors.append({"code": "E_LICENSE", "message": f"未知许可档 --project-tier={project_tier!r}（仅允许 internal 或 release）"})
        return errors, warnings

    reg_assets = registry.get("assets", {})
    lic_reg = licenses_db.get("registry_assets", {})

    # Build catalog index for non-registry ids (e.g. banned tools)
    catalog_by_id: dict[str, Mapping[str, Any]] = {}
    for section in (licenses_db.get("catalog") or {}).values():
        if isinstance(section, list):
            for entry in section:
                if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
                    catalog_by_id[entry["id"].lower()] = entry
    for section_key in ("banned_tools", "prohibited", "excluded"):
        sec = licenses_db.get(section_key)
        if isinstance(sec, list):
            for entry in sec:
                if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
                    catalog_by_id[entry["id"].lower()] = entry

    for key in model_keys:
        k = key.strip()
        if not k:
            continue
        reg_row = reg_assets.get(k) if isinstance(reg_assets, Mapping) else None
        lic_row = lic_reg.get(k) if isinstance(lic_reg, Mapping) else None
        cat_row = catalog_by_id.get(k.lower())
        if reg_row is None and lic_row is None and cat_row is None:
            errors.append(
                {
                    "code": "E_LICENSE",
                    "message": f"资产/模型键 {k!r} 未在 registry.json 或 licenses.json 登记（硬规则 20：无来源与许可记录不得使用）",
                }
            )
            continue

        merged: dict[str, Any] = {}
        for src_row in (cat_row, lic_row, reg_row):
            if isinstance(src_row, Mapping):
                merged.update(src_row)

        rel_ok = str(merged.get("release_ok", "待核")).strip()
        lic_name = str(merged.get("license", "未知")).strip()
        role = str(merged.get("role", "production")).strip()

        if rel_ok == "禁用":
            errors.append(
                {
                    "code": "E_LICENSE",
                    "message": f"资产/工具 {k!r} 属于禁用项 (release_ok='禁用', license={lic_name!r})，任何项目档位均拒绝运行",
                }
            )
            continue

        if tier == "release":
            if rel_ok != "可":
                errors.append(
                    {
                        "code": "E_LICENSE",
                        "message": f"release 公开项目门禁拦截：{k!r} 的 release_ok={rel_ok!r} (!= '可', license={lic_name!r})，禁止送显卡或公开导出（硬规则 20）",
                    }
                )
            if role != "production":
                errors.append(
                    {
                        "code": "E_LICENSE",
                        "message": (
                            f"release 公开项目门禁拦截：{k!r} 的 role={role!r} (!= 'production')，"
                            "候选/隔离资产严禁在 release 项目运行（即使加 --trial 亦禁止；SKILL.md §六.2 仅限 internal + --trial）"
                        ),
                    }
                )
        elif role != "production":
            if not is_trial:
                errors.append(
                    {
                        "code": "E_LICENSE",
                        "message": (
                            f"非生产资产门禁拦截：{k!r} 的 role={role!r} (!= 'production')，"
                            "internal 项目使用候选/隔离资产必须显式传入 --trial 试拍隔离（SKILL.md §六.2）"
                        ),
                    }
                )
            else:
                warnings.append(
                    {
                        "code": "W_TRIAL_ROLE",
                        "message": f"internal 项目以 --trial 试拍隔离模式使用非生产资产 {k!r} (role={role!r})；产物永久标 is_trial=1，不得转正入成片",
                    }
                )

    return errors, warnings


_PROTECTED_PROJECT_TOPDIRS: tuple[str, ...] = (
    "system",
    *site_policy.ROOT_DIRS,
    *site_policy.PREFIX_GLOBS,
    ".planning",
    ".agents",
    ".claude",
    ".codex",
    "assets",
    "archive",
    *site_policy.SUBSTRING_GLOBS,
)

_PROTECTED_PROJECT_SEGMENTS: tuple[str, ...] = (
    *site_policy.SUBSTRING_GLOBS,
    *site_policy.ROOT_DIRS,
)


def _validate_resolved_project_dir(raw: str, resolved: Path) -> Path:
    drv = resolved.drive[:1].upper()
    if drv in site_policy.DRIVE_LETTERS:
        raise ValueError(f"硬规则 19 拦截：--project 禁止指向 {drv} 盘 ({raw!r})")
    if drv != site_policy.WORKSPACE_LETTER:
        raise ValueError(f"硬规则 19 拦截：--project 仅允许位于 <LMV> 工作区内，拒绝 {drv or '?'} 盘 ({raw!r})")
    root_res = ROOT.resolve()
    if not resolved.is_relative_to(root_res) or resolved == root_res:
        raise ValueError(f"路径越界拦截：--project 必须位于 <LMV> 工作区子目录内 ({str(resolved)!r})")
    rel_parts = resolved.relative_to(root_res).parts
    top = rel_parts[0]
    for pat in _PROTECTED_PROJECT_TOPDIRS:
        if fnmatch.fnmatchcase(top, pat) or fnmatch.fnmatchcase(top.lower(), pat.lower()):
            raise ValueError(f"P 级/系统目录保护拦截：--project 禁止指向受保护目录 {top!r} ({str(resolved)!r})")
    for part in rel_parts:
        for pat in _PROTECTED_PROJECT_SEGMENTS:
            if fnmatch.fnmatchcase(part, pat) or fnmatch.fnmatchcase(part.lower(), pat.lower()):
                raise ValueError(f"P 级只读资产保护拦截：--project 禁止指向受保护路径 ({str(resolved)!r})")
    return resolved


def _resolve_project_dir(project_arg: str) -> Path:
    raw = str(project_arg).strip()
    if not raw:
        raise ValueError("--project 不能为空")
    norm_raw = raw[4:] if raw.startswith("\\\\?\\") else raw
    if norm_raw[:2].upper() in site_policy.DRIVES:
        raise ValueError(f"硬规则 19 拦截：--project 禁止指向 受保护的盘 ({raw!r})")
    if any(seg == ".." for seg in re.split(r"[\\/]+", norm_raw)):
        raise ValueError(f"路径穿越拦截：--project 禁止包含 '..' ({raw!r})")
    cand = Path(norm_raw)
    if cand.is_absolute():
        resolved = cand.resolve()
    elif (ROOT / cand).is_dir() or "/" in norm_raw or "\\" in norm_raw:
        resolved = (ROOT / cand).resolve()
    else:
        resolved = (ROOT / "projects" / norm_raw).resolve()
    return _validate_resolved_project_dir(raw, resolved)


def check_project_gate_approval(
    project_dir: Path,
    required_gate: str,
) -> list[dict[str, str]]:
    """Enforce Hard Rule 3 separate approvals (`方案` vs `出图` vs `出视频`) via `state_db.evaluate_approvals`."""
    req = str(required_gate or "").strip()
    if not req:
        return []
    if not project_dir.is_dir():
        return [
            {
                "code": "E_PROCESS",
                "message": f"授权门禁拦截：项目目录不存在 ({project_dir})",
            }
        ]
    db_file = project_dir / "state.db"
    if not db_file.is_file():
        return [
            {
                "code": "E_PROCESS",
                "message": f"授权门禁拦截：项目 {project_dir.name} 缺少 state.db 授权账本，未找到用户原话批准 {req!r}",
            }
        ]

    ev = state_db.evaluate_approvals(project_dir)
    active_rows = ev.get("active", ())
    req_low = req.lower()

    if req_low in ("出图", "出视频") and state_db.is_strict(project_dir):
        import film
        what = "still" if req_low == "出图" else "video"
        state = film.Film(project_dir)
        if any(state.usable(g.what, g.shot, g.card if g.origin == "repair" else None) for g in state.grants if g.what in (what, f"trial-{what}")):
            return []
        return [{"code": "E_PROCESS", "message": f"没有还能用的“{req}”额度：LMV.cmd show gpu {what} 镜号"}]

    # Strict disjoint gate buckets per Hard Rule 3 & Section 15.6
    if req_low in ("出图", "生图", "still_gen", "portrait"):
        allowed_gates = {"出图", "生图", "still_gen", "portrait"}
        allowed_kinds = {"approval"}
    elif req_low in ("出视频", "生成视频", "video_gen", "clip_gen"):
        allowed_gates = {"出视频", "生成视频", "video_gen", "clip_gen"}
        allowed_kinds = {"approval"}
    elif req_low in ("方案", "plan"):
        allowed_gates = {"方案", "plan"}
        allowed_kinds = {"approval"}
    elif req in state_db._STILL_SELECTION_GATES or req_low in state_db._STILL_SELECTION_GATES:
        allowed_gates = {g.lower() for g in state_db._STILL_SELECTION_GATES}
        allowed_kinds = {"approval"}
    elif req in state_db._CLIP_SELECTION_GATES or req_low in state_db._CLIP_SELECTION_GATES:
        allowed_gates = {g.lower() for g in state_db._CLIP_SELECTION_GATES}
        allowed_kinds = {"approval"}
    elif req in state_db._MASTER_DELIVER_GATES or req_low in state_db._MASTER_DELIVER_GATES:
        allowed_gates = {g.lower() for g in state_db._MASTER_DELIVER_GATES}
        allowed_kinds = {"approval"}
    else:
        gnum, req_subitems = state_db.normalize_gate_4_subitems(req)
        if gnum == 4 and req_subitems:
            covered_subitems: set[str] = set()
            for app in active_rows:
                if app.get("kind") not in ("approval", "delegate"):
                    continue
                app_gnum, app_subs = state_db.normalize_gate_4_subitems(str(app.get("gate", "")).strip())
                if app_gnum == 4 and app_subs:
                    covered_subitems |= app_subs
            if req_subitems.issubset(covered_subitems):
                return []
            missing_subs = sorted(req_subitems - covered_subitems)
            return [
                {
                    "code": "E_PROCESS",
                    "message": (
                        f"授权门禁拦截：项目 {project_dir.name} 在 state.db 中缺少闸门 4 子项 "
                        f"{missing_subs} 的有效批准/代办记录（已覆盖={sorted(covered_subitems)}；"
                        "硬规则第 3 条：方案、出图、出视频及闸门 4 四项必须分计，撤销后须重新授权）"
                    ),
                }
            ]
        if gnum in state_db.DELEGABLE_STAGE_GATES:
            target_grp = f"gate:{gnum}"
            for app in active_rows:
                if (
                    app.get("kind") in ("approval", "delegate")
                    and state_db._gate_group(str(app.get("gate", "")).strip()) == target_grp
                ):
                    return []
            allowed_gates = {req_low}
            allowed_kinds = {"approval", "delegate"}
        else:
            allowed_gates = {req_low}
            allowed_kinds = {"approval"}

    for app in active_rows:
        if app.get("kind") not in allowed_kinds:
            continue
        g_val = str(app.get("gate", "")).strip()
        if g_val.lower() in allowed_gates or g_val in allowed_gates:
            return []

    return [
        {
            "code": "E_PROCESS",
            "message": (
                f"授权门禁拦截：项目 {project_dir.name} 在 state.db 中无有效的 {req!r} 批准记录"
                "（硬规则第 3 条：方案、出图、出视频必须分开独立授权，撤销后须重新授权）"
            ),
        }
    ]


def _recipe_asset_keys(recipe_tier: str, recipes_db: Mapping[str, Any]) -> list[str]:
    v = recipes_db.get("video", {})
    common = v.get("common", {})
    keys: list[str] = ["tela", "ffmpeg", "ffprobe"]
    for field in ("checkpoint", "text_encoder", "plato_key", "video_vae", "audio_vae"):
        if isinstance(common.get(field), str):
            keys.append(common[field])

    tier_key = "T2_prime" if recipe_tier == "T2'" else recipe_tier
    tier_info = (v.get("tiers") or {}).get(tier_key, {})
    prof_name = tier_info.get("profile") or ((tier_info.get("default_combo") or {}).get("profile"))
    mode_name = tier_info.get("mode") or ((tier_info.get("default_combo") or {}).get("mode"))
    if mode_name in ("split", "super", "x2") and isinstance(common.get("latent_upscaler"), str):
        keys.append(common["latent_upscaler"])
    prof = (v.get("profiles") or {}).get(str(prof_name), {})
    if isinstance(prof.get("lora"), str) and prof["lora"]:
        keys.append(prof["lora"])
    return list(dict.fromkeys(keys))


_DRAFT_TOKEN_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?-draft\b|-draft\b", re.IGNORECASE)
_CODE_DRAFT_VER_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?-draft\b")
_S4_ANTI_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("三选一多选抛给用户", re.compile(r"用户三选一")),
    ("1-2个替代方案多选", re.compile(r"(?:提供|给)\s*1\s*[–\-—~～]\s*2\s*个?替代")),
    ("一两个替代多选", re.compile(r"一两个替代")),
    ("折中默认多选", re.compile(r"折中（默认）")),
    ("非定妆/非盲评并排交用户定", re.compile(r"并排.{0,12}(?:给|交)用户.{0,4}定")),
)
_S4_CLIENT_MODEL_RE = re.compile(r"\b(?:AGY|Carbon|GPT-6|Sonnet|Grok)\b")


def _strip_code_preserve_lines(md_text: str) -> list[str]:
    out: list[str] = []
    in_fence = False
    for line in md_text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            out.append("")
            continue
        out.append("" if in_fence else line)
    return out


def check_gate_s2_version_sync(
    root: Path = ROOT,
    *,
    allow_draft: bool = False,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Gate S2: cross-file version sync & zero-`-draft` check (excluding `upstream/`)."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    skill_dir = root / "system" / "skills" / "live-action-mv"
    versions: dict[str, str | None] = {}

    # 1. SKILL.md:5
    skill_path = skill_dir / "SKILL.md"
    if skill_path.is_file():
        s_txt = skill_path.read_text(encoding="utf-8", errors="replace")
        versions["SKILL.md:5"] = sync_skills.parse_stamp(s_txt).get("version")
        if not versions["SKILL.md:5"]:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {skill_path} 第 5 行缺少版本号戳"})
    else:
        errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] 缺少文件: {skill_path}"})

    # 2. LMV.md:5
    lmv_md_path = root / "LMV.md"
    if lmv_md_path.is_file():
        lmv_lines = lmv_md_path.read_text(encoding="utf-8", errors="replace").splitlines()
        line5 = lmv_lines[4] if len(lmv_lines) >= 5 else ""
        m_lmv = re.search(r"当前版本\s*`(\d+\.\d+\.\d+(?:-draft)?)`", line5) or re.search(
            r"\b(\d+\.\d+\.\d+(?:-draft)?)\b", line5
        )
        versions["LMV.md:5"] = m_lmv.group(1) if m_lmv else None
        if not versions["LMV.md:5"]:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {lmv_md_path} 第 5 行缺少版本号"})
    else:
        errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] 缺少文件: {lmv_md_path}"})

    # 3. state_db.py: RULES_VERSION & DDL default
    state_db_path = root / "system" / "tools" / "state_db.py"
    if state_db_path.is_file():
        sdb_txt = state_db_path.read_text(encoding="utf-8", errors="replace")
        m_rv = re.search(r'^RULES_VERSION\s*=\s*["\']([^"\']+)["\']', sdb_txt, flags=re.M)
        m_ddl = re.search(r"rules_version\s+TEXT\s+NOT\s+NULL\s+DEFAULT\s+'([^']+)'", sdb_txt)
        rv = m_rv.group(1) if m_rv else None
        ddl_v = m_ddl.group(1) if m_ddl else None
        versions["state_db.RULES_VERSION"] = rv
        versions["state_db.DDL"] = ddl_v
        if not rv:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {state_db_path} 缺少 RULES_VERSION"})
        if not ddl_v:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {state_db_path} 缺少 stage/approvals DDL rules_version DEFAULT"})
        if rv and ddl_v and rv != ddl_v:
            errors.append(
                {"code": "E_VERSION_SYNC", "message": f"[Gate S2] state_db.py RULES_VERSION ({rv}) != DDL DEFAULT ({ddl_v})"}
            )
    else:
        errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] 缺少文件: {state_db_path}"})

    # 4. templates/approval.json:rules_version
    app_json_path = skill_dir / "templates" / "approval.json"
    if app_json_path.is_file():
        try:
            app_obj = json.loads(app_json_path.read_text(encoding="utf-8-sig"))
            versions["templates/approval.json:rules_version"] = (
                str(app_obj.get("rules_version")) if app_obj.get("rules_version") else None
            )
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {app_json_path} 解析失败: {exc}"})
            versions["templates/approval.json:rules_version"] = None
        if versions.get("templates/approval.json:rules_version") is None:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {app_json_path} 缺少 rules_version"})
    else:
        errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] 缺少文件: {app_json_path}"})

    # 5. agents/openai.yaml:2
    yaml_path = skill_dir / "agents" / "openai.yaml"
    if yaml_path.is_file():
        y_lines = yaml_path.read_text(encoding="utf-8", errors="replace").splitlines()
        line2 = y_lines[1] if len(y_lines) >= 2 else ""
        m_y = re.search(r"\((\d+\.\d+(?:\.\d+)?(?:-draft)?)\)", line2) or re.search(
            r"\b(\d+\.\d+(?:\.\d+)?(?:-draft)?)\b", line2
        )
        versions["agents/openai.yaml:2"] = m_y.group(1) if m_y else None
        if not versions["agents/openai.yaml:2"]:
            errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] {yaml_path} 第 2 行缺少版本号"})
    else:
        errors.append({"code": "E_VERSION_SYNC", "message": f"[Gate S2] 缺少文件: {yaml_path}"})

    # Compare full semver across SKILL.md, LMV.md, state_db, approval.json, and minor match with openai.yaml
    semver_keys = (
        "SKILL.md:5",
        "LMV.md:5",
        "state_db.RULES_VERSION",
        "state_db.DDL",
        "templates/approval.json:rules_version",
    )
    present_semvers = {k: versions[k] for k in semver_keys if versions.get(k)}
    if len(set(present_semvers.values())) > 1:
        errors.append(
            {
                "code": "E_VERSION_SYNC",
                "message": f"[Gate S2] 跨文件版本号不一致: {present_semvers}",
            }
        )
    ref_ver = next(iter(present_semvers.values()), None)
    if ref_ver:
        ref_base = ref_ver.split("-", 1)[0]
        ref_minor = ".".join(ref_base.split(".")[:2])
        y_ver = versions.get("agents/openai.yaml:2")
        if y_ver:
            y_base = y_ver.split("-", 1)[0]
            y_minor = ".".join(y_base.split(".")[:2])
            if y_minor != ref_minor or (len(y_base.split(".")) >= 3 and y_base != ref_base):
                errors.append(
                    {
                        "code": "E_VERSION_SYNC",
                        "message": f"[Gate S2] agents/openai.yaml:2 版本 ({y_ver}) 与核心版本 ({ref_ver}) 不一致",
                    }
                )
        if not allow_draft:
            for k, v in versions.items():
                if v and "-draft" in v.lower():
                    errors.append(
                        {
                            "code": "E_DRAFT_RESIDUAL",
                            "message": f"[Gate S2] 活体版本 {k}={v!r} 仍含 -draft 残留（正式定版必须清零）",
                        }
                    )

    # Active-file -draft residual scan (explicitly excluding upstream/)
    if not allow_draft:
        doc_targets: list[Path] = [
            skill_dir / "SKILL.md",
            root / ".agents" / "skills" / "lmv-tela" / "SKILL.md",
            root / ".claude" / "skills" / "lmv-tela" / "SKILL.md",
            root / "LMV.md",
        ]
        for sub_dir in ("manuals", "templates", "agents"):
            dp = skill_dir / sub_dir
            if dp.is_dir():
                doc_targets.extend(sorted(p for p in dp.iterdir() if p.is_file()))
        for fp in doc_targets:
            if not fp.is_file():
                continue
            txt = fp.read_text(encoding="utf-8", errors="replace")
            for idx, ln in enumerate(txt.splitlines(), 1):
                if _DRAFT_TOKEN_RE.search(ln):
                    errors.append(
                        {
                            "code": "E_DRAFT_RESIDUAL",
                            "message": f"[Gate S2] {fp.relative_to(root)}:{idx} 存在 -draft 残留: {ln.strip()[:80]}",
                        }
                    )
                    break

        py_targets: list[Path] = []
        tools_dir = root / "system" / "tools"
        if tools_dir.is_dir():
            py_targets.extend(sorted(tools_dir.glob("*.py")))
        evals_dir = skill_dir / "evals"
        if evals_dir.is_dir():
            py_targets.extend(sorted(evals_dir.glob("*.py")))
        for fp in py_targets:
            txt = fp.read_text(encoding="utf-8", errors="replace")
            for idx, ln in enumerate(txt.splitlines(), 1):
                if _CODE_DRAFT_VER_RE.search(ln):
                    errors.append(
                        {
                            "code": "E_DRAFT_RESIDUAL",
                            "message": f"[Gate S2] {fp.relative_to(root)}:{idx} 存在版本 -draft 残留: {ln.strip()[:80]}",
                        }
                    )
                    break

    return errors, warnings


def check_gate_s4_antipatterns(root: Path = ROOT) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Gate S4: contradiction anti-pattern & single-client/model name linter."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    skill_dir = root / "system" / "skills" / "live-action-mv"
    scan_files: list[Path] = []
    if (skill_dir / "SKILL.md").is_file():
        scan_files.append(skill_dir / "SKILL.md")
    manuals_dir = skill_dir / "manuals"
    if manuals_dir.is_dir():
        scan_files.extend(sorted(manuals_dir.glob("*.md")))

    exempt_markers = ("禁止示例", "反例示例", "历史判例", "F35 原引", "F35原引")
    blind_ctx_tokens = ("E6", "V-BO", "盲评", "盲测")

    for fp in scan_files:
        txt = fp.read_text(encoding="utf-8", errors="replace")
        lines = _strip_code_preserve_lines(txt)
        current_top_bullet = ""
        for idx, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped:
                current_top_bullet = ""
                continue
            if not line.startswith((" ", "\t")):
                current_top_bullet = line
            elif stripped.startswith(("- ", "* ")) and not line.startswith("  "):
                current_top_bullet = line
            if any(tok in line for tok in exempt_markers):
                continue

            for label, pat in _S4_ANTI_PATTERNS:
                if pat.search(line):
                    if label == "非定妆/非盲评并排交用户定":
                        if fp.name == "06-stills-identity.md" and ("960×544" in line or "小图并排交用户选定" in line):
                            continue
                        if fp.name == "05-performance.md" and ("笑容掉分" in line or "并排交用户肉眼定" in line):
                            continue
                        if any(tok in line for tok in blind_ctx_tokens) or any(
                            tok in current_top_bullet for tok in blind_ctx_tokens
                        ):
                            continue
                    errors.append(
                        {
                            "code": "E_ANTIPATTERN",
                            "message": f"[Gate S4] {fp.name}:{idx} 命中禁用反模式 ({label}): {stripped[:100]}",
                        }
                    )

            if _S4_CLIENT_MODEL_RE.search(line):
                if fp.name == "SKILL.md" and ("Claude、Codex、agy" in line or "三家客户端" in line):
                    continue
                errors.append(
                    {
                        "code": "E_SINGLE_CLIENT",
                        "message": f"[Gate S4] {fp.name}:{idx} 禁止硬编码单端/单模型专名: {stripped[:100]}",
                    }
                )

    return errors, warnings


def check_gate_s5_template_schemas(root: Path = ROOT) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Gate S5: validate all `templates/*.json` against `templates/*.schema.json` & `handoff.schema.json`."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    templates_dir = root / "system" / "skills" / "live-action-mv" / "templates"
    if not templates_dir.is_dir():
        errors.append({"code": "E_SCHEMA", "message": f"[Gate S5] 缺少模板目录: {templates_dir}"})
        return errors, warnings

    for schema_path in sorted(templates_dir.glob("*.schema.json")):
        try:
            schema_obj = json.loads(schema_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"code": "E_SCHEMA", "message": f"[Gate S5] Schema 解析失败 {schema_path.name}: {exc}"})
            continue
        stem = schema_path.name[: -len(".schema.json")]
        sample_path = templates_dir / f"{stem}.json"
        if sample_path.is_file():
            try:
                data_obj = json.loads(sample_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append({"code": "E_SCHEMA", "message": f"[Gate S5] 模板 JSON 解析失败 {sample_path.name}: {exc}"})
                continue
            for serr in shots.validate_against_schema(data_obj, schema_obj):
                errors.append(
                    {"code": "E_SCHEMA", "message": f"[Gate S5] {sample_path.name} 未通过 {schema_path.name}: {serr}"}
                )

    handoff_schema_path = templates_dir / "handoff.schema.json"
    if handoff_schema_path.is_file():
        try:
            h_schema = json.loads(handoff_schema_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"code": "E_SCHEMA", "message": f"[Gate S5] handoff.schema.json 解析失败: {exc}"})
            h_schema = None
        if h_schema is not None:
            for h_sample in sorted(root.glob("projects/*/handoff/*.json")):
                name = h_sample.relative_to(root).as_posix()
                try:
                    h_obj = json.loads(h_sample.read_text(encoding="utf-8-sig"))
                    problems = [f"未通过 handoff.schema.json: {serr}" for serr in shots.validate_against_schema(h_obj, h_schema)]
                except (OSError, json.JSONDecodeError) as exc:
                    problems = [f"读不出来: {exc}"]
                errors.extend({"code": "E_SCHEMA", "message": f"[Gate S5] {name} {problem}"} for problem in problems)

    return errors, warnings


def run_check_sync(
    root: Path = ROOT,
    *,
    allow_draft: bool = False,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    rep = sync_skills.verify_sync(root, strict=False)
    if not rep["ok"]:
        for e in rep["errors"]:
            errors.append({"code": "E_TOOL", "message": f"[sync-skills] {e}"})
    for w in rep.get("warnings", ()):
        warnings.append({"code": "W_SYNC", "message": f"[Gate S1] {w}"})

    for doc_rel in ("AGENTS.md", "CLAUDE.md", "LMV.md"):
        dp = root / doc_rel
        if not dp.is_file():
            errors.append({"code": "E_TOOL", "message": f"缺少入口文件: {dp}"})
        else:
            raw = dp.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf"):
                errors.append({"code": "E_TOOL", "message": f"{dp} 含有 UTF-8 BOM"})
            if b"\r" in raw:
                errors.append({"code": "E_TOOL", "message": f"{dp} 含 CR (\\r)，必须严格 LF"})
            if len(raw) > 24000:
                errors.append({"code": "E_TOOL", "message": f"{dp} 超过 24,000 字节上限 ({len(raw)} B)"})

    manuals_dir = root / "system" / "skills" / "live-action-mv" / "manuals"
    manuals = sorted(manuals_dir.glob("*.md"))
    if len(manuals) != 17:
        errors.append({"code": "E_TOOL", "message": f"手册数量异常：期望 17 本，实际 {len(manuals)} 本"})
    for mp in manuals:
        raw = mp.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append({"code": "E_TOOL", "message": f"{mp.name} 含 UTF-8 BOM"})
        if b"\r" in raw:
            errors.append({"code": "E_TOOL", "message": f"{mp.name} 含 CR (\\r)，必须严格 LF"})
        if len(raw) > sync_skills.MANUAL_MAX_BYTES:
            errors.append({"code": "E_TOOL", "message": f"{mp.name} 大小 {len(raw)} B > {sync_skills.MANUAL_MAX_BYTES} B 上限"})
        elif len(raw) > sync_skills.MANUAL_WARN_BYTES:
            warnings.append(
                {
                    "code": "W_MANUAL_BYTES",
                    "message": f"[Gate S1] {mp.name} 大小 {len(raw)} B > {sync_skills.MANUAL_WARN_BYTES} B 软告警线",
                }
            )

    for gate_fn in (
        lambda: check_gate_s2_version_sync(root, allow_draft=allow_draft),
        lambda: check_gate_s4_antipatterns(root),
        lambda: check_gate_s5_template_schemas(root),
    ):
        ge, gw = gate_fn()
        errors.extend(ge)
        warnings.extend(gw)

    return errors, warnings


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="lint.py",
        description="LMV 送显卡前硬门禁检查器（帧数 17k+5、尺寸 32 倍数、Tela/sd-cli 互斥、参考图计数、提示词六段与禁词、许可档、摄影几何、历史失败教训）",
    )
    ap.add_argument("--prompt", default="", help="待检查提示词文件路径")
    ap.add_argument("--refs", type=int, default=None, help="实际传入的图片参考数量（核对最高 <Picture K>）")
    ap.add_argument("--audio-style", choices=["a", "b", "c", "legacy", "auto"], default=None, help="口型提示词写法 a|b|c|legacy")
    ap.add_argument("--lyrics", default="", help="锁定的歌词原文或文件路径（核对 <d> 逐字一致）")
    ap.add_argument("--cfg", type=float, default=None, help="CFG 值")
    ap.add_argument("--neg-prompt", default="", help="负面提示词文本或文件路径")
    ap.add_argument("--engine", choices=["auto", "h3", "qwen21", "h3img"], default="auto", help="提示词目标引擎（默认 h3）")
    ap.add_argument("--frames", type=int, default=None, help="直接校验帧数 17k+5 (39..226)")
    ap.add_argument("--size", default="", help="直接校验画面宽高 WxH (32 的倍数)")
    ap.add_argument("--video-plan", default="", help="视频作业 plan.json 或配置 JSON")
    ap.add_argument("--still-plan", default="", help="静图作业 plan.json 或配置 JSON")
    ap.add_argument("--shot", default="", help="分镜单 shot.json")
    ap.add_argument("--set", dest="set_path", default="", help="可选配套舞台单 SET-xx.json")
    ap.add_argument("--edit", default="", help="剪辑表 edit.json")
    ap.add_argument("--project-tier", choices=["internal", "release"], default=None, help="项目许可档位 internal|release")
    ap.add_argument("--model-keys", default="", help="逗号分隔的登记资产/模型键（如 video.h3,image.qwen21）")
    ap.add_argument("--trial", action="store_true", help="试拍隔离模式（允许试拍非 production 角色候选权重，产物标 is_trial=1）")
    ap.add_argument("--project", default="", help="关联项目目录或短名（配合 --require-gate 核验 state.db 用户批准）")
    ap.add_argument("--require-gate", default="", help="送显卡前强制核验的授权闸门（如 出图 / 出视频 / 方案）")
    ap.add_argument("--is-closeup", action="store_true", help="标记当前提示词为特写/定妆")
    ap.add_argument("--check-sync", action="store_true", help="校验三端 SKILL.md 同步、17 本手册与 S1/S2/S4/S5 静态门禁")
    ap.add_argument("--allow-draft", action="store_true", help="允许沙盒阶段的 -draft 版本号（正式定版验收禁止传入）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出报告")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(ROOT))
    ap = build_parser()
    args = ap.parse_args(list(argv) if argv is not None else None)

    has_any_task = any(
        (
            args.prompt,
            args.frames is not None,
            args.size,
            args.video_plan,
            args.still_plan,
            args.shot,
            args.edit,
            args.model_keys,
            args.project_tier is not None,
            args.project,
            args.require_gate,
            args.check_sync,
        )
    )
    if not has_any_task:
        ap.print_help(sys.stderr)
        return 2

    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    collected_model_keys: list[str] = [k.strip() for k in args.model_keys.split(",") if k.strip()]
    context_categories: list[str] = []

    try:
        compat = _read_json(COMPAT_PATH) if COMPAT_PATH.is_file() else {}
        registry = _read_json(REGISTRY_PATH) if REGISTRY_PATH.is_file() else {"assets": {}}
        licenses_db = _read_json(LICENSES_PATH) if LICENSES_PATH.is_file() else {}
        recipes_db = _read_json(RECIPES_PATH) if RECIPES_PATH.is_file() else {}

        cli_tier = args.project_tier or "internal"
        db_tier = "internal"
        effective_trial = bool(args.trial)
        resolved_project_dir: Path | None = None
        if args.project:
            resolved_project_dir = _resolve_project_dir(args.project)
            if (resolved_project_dir / "state.db").is_file():
                meta = state_db.get_project_meta(resolved_project_dir)
                if meta and meta.get("license_tier") in ("internal", "release"):
                    db_tier = str(meta["license_tier"])
        effective_tier = "release" if ("release" in (cli_tier, db_tier)) else "internal"

        if args.require_gate:
            if resolved_project_dir is None:
                errors.append({"code": "E_PROJECT", "message": "没写是哪部片子，加上 --project 名字"})
            else:
                errors.extend(check_project_gate_approval(resolved_project_dir, args.require_gate))
            context_categories.append("流程")

        lyrics_loaded = _read_text_or_literal(args.lyrics) if args.lyrics else ""
        neg_loaded = _read_text_or_literal(args.neg_prompt) if args.neg_prompt else ""

        if args.frames is not None:
            fe, fw = check_frame_legality(args.frames, label="frames")
            errors.extend(fe)
            warnings.extend(fw)

        if args.size:
            wh = _parse_size_str(args.size)
            if wh is None:
                errors.append({"code": "E_SIZE_INVALID", "message": f"无法解析 --size={args.size!r}（格式应为 WxH）"})
            else:
                errors.extend(check_size_multiple(wh[0], wh[1], label="size"))

        if args.prompt:
            pfile = Path(args.prompt)
            if not pfile.is_file():
                raise FileNotFoundError(f"找不到提示词文件: {pfile}")
            ptxt = _read_text_or_literal(str(pfile))
            eng = args.engine
            if eng == "auto":
                eng = detect_prompt_engine(ptxt, args.audio_style)
            pres = lint_prompt_text(
                ptxt,
                source_label=str(pfile),
                engine=eng,
                refs=args.refs,
                audio_style=args.audio_style or "auto",
                lyrics_text=lyrics_loaded,
                cfg=args.cfg,
                neg_prompt=neg_loaded,
                is_closeup_or_look=args.is_closeup,
                compat=compat,
            )
            errors.extend(pres["errors"])
            warnings.extend(pres["warnings"])
            context_categories.append("动作和画面")

        if args.video_plan:
            vp_path = Path(args.video_plan)
            vplan = _read_json(vp_path)
            vres = lint_video_plan(
                vplan,
                source_label=str(vp_path),
                compat=compat,
                registry=registry,
                audio_style=None if args.audio_style == "auto" else args.audio_style,
                lyrics_text=lyrics_loaded,
            )
            errors.extend(vres["errors"])
            warnings.extend(vres["warnings"])
            if vres.get("is_trial"):
                effective_trial = True
            for k in vres["referenced_keys"]:
                if k not in collected_model_keys:
                    collected_model_keys.append(k)
            context_categories.append("口型、音频、测量")

        if args.still_plan:
            sp_path = Path(args.still_plan)
            splan = _read_json(sp_path)
            sres = lint_still_plan(
                splan,
                source_label=str(sp_path),
                compat=compat,
                registry=registry,
            )
            errors.extend(sres["errors"])
            warnings.extend(sres["warnings"])
            if sres.get("is_trial"):
                effective_trial = True
            for k in sres["referenced_keys"]:
                if k not in collected_model_keys:
                    collected_model_keys.append(k)
            context_categories.append("身份、姿态、手、配饰")

        if args.shot:
            sh_path = Path(args.shot)
            sh_obj = _read_json(sh_path)
            set_map = None
            if args.set_path:
                sobj = _read_json(Path(args.set_path))
                if isinstance(sobj, Mapping) and isinstance(sobj.get("id"), str):
                    set_map = {sobj["id"]: sobj}
            sh_res = shots.validate_shot_data(sh_obj, source_label=str(sh_path), set_map=set_map)
            errors.extend(sh_res["errors"])
            warnings.extend(sh_res["warnings"])
            if isinstance(sh_obj, Mapping) and sh_obj.get("license_tier") == "release":
                effective_tier = "release"
            if isinstance(sh_obj, Mapping) and isinstance(sh_obj.get("recipe"), str):
                for rk in _recipe_asset_keys(sh_obj["recipe"], recipes_db):
                    if rk not in collected_model_keys:
                        collected_model_keys.append(rk)
            context_categories.append("流程")

        if args.edit:
            ed_path = Path(args.edit)
            ed_obj = _read_json(ed_path)
            ed_res = lint_edit_data(ed_obj, film_folder(ed_path, resolved_project_dir), source_label=str(ed_path))
            errors.extend(ed_res["errors"])
            warnings.extend(ed_res["warnings"])
            context_categories.append("剪辑和思路")

        if collected_model_keys or effective_tier == "release":
            keys_to_check = collected_model_keys
            if effective_tier == "release" and not keys_to_check:
                # Default check core production pipeline assets if release tier active without explicit model keys
                keys_to_check = ["video.h3", "image.qwen21"]
                if int((registry.get("assets", {}).get("image.id3250") or {}).get("bytes") or 0) > 0:
                    keys_to_check.append("image.id3250")  # 角色 LoRA：登记了才查
            le, lw = check_license_tier(
                project_tier=effective_tier,
                model_keys=keys_to_check,
                registry=registry,
                licenses_db=licenses_db,
                is_trial=effective_trial,
            )
            errors.extend(le)
            warnings.extend(lw)

        if args.check_sync:
            se, sw = run_check_sync(ROOT, allow_draft=args.allow_draft)
            errors.extend(se)
            warnings.extend(sw)

        # Always retrieve top-3 relevant historical failures before returning!
        hit_codes = [e["code"] for e in errors] + [w["code"] for w in warnings]
        top_lessons = learn.query_failures(
            codes=hit_codes or None,
            categories=context_categories or None,
            top=3,
        )

        ok = len(errors) == 0
        report = {
            "ok": ok,
            "project_tier": effective_tier,
            "checked_model_keys": collected_model_keys,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "errors": errors,
            "warnings": warnings,
            "relevant_failures": top_lessons,
        }

        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            verdict = "PASS" if ok else "FAIL"
            print(
                f"[lint {verdict}] tier={effective_tier} | 错误 {len(errors)} 项 | 警告 {len(warnings)} 项"
            )
            for w in warnings:
                print(f"  [WARN {w['code']}] {w['message']}")
            for e in errors:
                print(f"  [ERR  {e['code']}] {e['message']}")
            if top_lessons:
                print("相关历史失败教训（动手前必看 Top-3）：")
                for rec in top_lessons:
                    print(f"  - {learn.format_failure_brief(rec)}")

        return 0 if ok else 2

    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[lint 错误] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
