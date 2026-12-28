"""LMV 8.0 Storyboard & Design Sheet Validator (`shot.json`, `looks.json`, `SET-xx`, `light-cues.json`).

Includes a pure-Python JSON Schema Draft 2020-12 subset validator (zero external `jsonschema`
dependency) covering all schemas in `system\\skills\\live-action-mv\\templates\\*.schema.json`,
plus domain invariants from Chapter 6 (10 mandatory shot sections, 6 non-ditto continuity fields,
1-hard-thing-per-shot decomposition, `17k+5` dual-clock sample arithmetic, pinhole IPD geometry,
and `SET-xx` / `light-cues.json` light-ID parity).

The optional `shoot` group (8.0) holds the numbers and choices every prompt is compiled from. Its geometry and
rules live here; `sheet.py` imports them and turns a checked sheet into prompts.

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
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence
import unicodedata

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import job_proc

_TMP_ENV = job_proc.temp_env(ROOT)
os.environ.update(_TMP_ENV)

TEMPLATES_DIR = ROOT / "system" / "skills" / "live-action-mv" / "templates"

CONTINUITY_FIELDS: tuple[str, ...] = (
    "time_and_key",
    "order",
    "axis",
    "props",
    "action_from_previous",
    "hands",
)

DITTO_PATTERNS: tuple[str, ...] = (
    "同上",
    "同前",
    "同上一镜",
    "同前镜",
    "如上",
    "same as above",
    "same as previous",
    "ditto",
    "idem",
)

SHOT_TEN_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("1.镜号与时间时钟", ("id", "version", "time")),
    ("2.存在原因句", ("why",)),
    ("3.摄影与机位景别", ("camera",)),
    ("4.动作三段链", ("action",)),
    ("5.对口型与闭唇点", ("singing",)),
    ("6.灯光/造型/场景/道具/配饰", ("light", "look", "set", "props", "jewelry_expected")),
    ("7.六项连续性", ("continuity",)),
    ("8.入镜与出镜运动方向", ("motion_in", "motion_out")),
    ("9.后期合成需求", ("post",)),
    ("10.配方档位与风险退路", ("recipe", "reseed_max", "risk", "fallback")),
)

BIG_MOTION_TERMS: tuple[str, ...] = (
    "转圈",
    "旋转",
    "甩头",
    "跳跃",
    "起跳",
    "翻滚",
    "奔跑",
    "冲刺",
    "蹲下再起",
    "下腰",
    "劈叉",
    "群舞",
    "快舞",
    "大动作",
    "spin",
    "twirl",
    "whip",
    "jump",
    "leap",
    "sprint",
    "run",
    "choreography",
    "fast dance",
)

SMALL_FACE_SIZES: tuple[str, ...] = (
    "全身",
    "远景",
    "大全景",
    "大远景",
    "full-body",
    "full body",
    "wide",
    "extreme wide",
    "long shot",
)

SINGLE_PERSON_TERMS: tuple[str, ...] = (
    "单人",
    "1人",
    "一人",
    "独唱",
    "独舞",
    "solo",
    "single",
    "only her",
)

MULTI_PERSON_TERMS: tuple[str, ...] = (
    "多人",
    "伴舞",
    "双人",
    "2人",
    "3人",
    "4人",
    "群舞",
    "队形",
    "dancers",
    "group",
    "duo",
    "ensemble",
)


# One way to write a shot id, and so one name for its folder and every command.
SHOT_ID = re.compile(r"S\d{2,3}[A-Z]?", re.ASCII)
SHOT_ID_ZH = "镜号写成 S01：S 加两到三位数字，后面最多一个大写字母"
JSON_DEPTH = 40


def _json_int(text: str) -> int:
    if len(text) > 16:
        raise ValueError(f"数字太长：{text[:16]}…")
    return int(text)


def _json_float(text: str) -> int | float:
    """85 and 85.0 are one number, so a save by another editor does not look like a change."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"数字太大：{text[:16]}")
    return int(value) if value.is_integer() and abs(value) < 1e15 else value


def _json_constant(text: str) -> None:
    raise ValueError(f"{text} 不是数字")


def parse_json(raw: bytes) -> Any:
    """Raises ValueError with one plain sentence, whatever is wrong with the bytes."""
    try:
        data = json.loads(raw.decode("utf-8-sig"), parse_int=_json_int, parse_float=_json_float, parse_constant=_json_constant)
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"不是 UTF-8 编码，第 {exc.start + 1} 个字节开始读不懂") from None
    except UnicodeEncodeError:
        raise ValueError("里面有写坏的字（只有半个的 \\ud800 一类编码）") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"第 {exc.lineno} 行第 {exc.colno} 个字附近写坏了，或者没写完") from None
    except RecursionError:
        raise ValueError("括号套得太深") from None
    level, depth = [data], 0
    while level := [v for item in level if isinstance(item, (dict, list)) for v in (item.values() if isinstance(item, dict) else item)]:
        depth += 1
        if depth > JSON_DEPTH:
            raise ValueError("括号套得太深")
    return data


def read_json(path: str | os.PathLike[str]) -> Any:
    raw = Path(path).read_bytes()
    try:
        return parse_json(raw)
    except ValueError as exc:
        raise ValueError(f"{path}：{exc}") from None


def load_schema(name: str, templates_dir: Path = TEMPLATES_DIR) -> dict[str, Any]:
    fname = name if name.endswith(".json") else f"{name}.schema.json"
    p = Path(name) if Path(name).is_file() else (templates_dir / fname)
    if not p.is_file():
        raise FileNotFoundError(f"找不到 Schema 文件: {p}")
    schema = read_json(p)
    if not isinstance(schema, dict):
        raise ValueError(f"Schema 根节点必须是 object: {p}")
    return schema


def _check_json_type(val: Any, expected: str) -> bool:
    if expected == "null":
        return val is None
    if expected == "boolean":
        return isinstance(val, bool)
    if expected == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if expected == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
    if expected == "string":
        return isinstance(val, str)
    if expected == "array":
        return isinstance(val, list)
    if expected == "object":
        return isinstance(val, dict)
    return True


def _resolve_ref(ref: str, root_schema: Mapping[str, Any]) -> Mapping[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"不支持外部 $ref: {ref}")
    node: Any = root_schema
    for part in ref[2:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, Mapping) or key not in node:
            raise ValueError(f"无法解析 Schema $ref={ref!r} (缺失 {key!r})")
        node = node[key]
    if not isinstance(node, Mapping):
        raise ValueError(f"Schema $ref={ref!r} 目标不是 object")
    return node


def validate_against_schema(
    instance: Any,
    schema: Mapping[str, Any],
    root_schema: Mapping[str, Any] | None = None,
    path: str = "$",
) -> list[str]:
    """Pure-Python JSON Schema Draft 2020-12 validator returning human-readable error strings."""
    root = root_schema if root_schema is not None else schema
    errors: list[str] = []

    if "$ref" in schema:
        target = _resolve_ref(str(schema["$ref"]), root)
        errors.extend(validate_against_schema(instance, target, root, path))

    if "allOf" in schema:
        for sub in schema["allOf"]:
            errors.extend(validate_against_schema(instance, sub, root, path))

    if "anyOf" in schema:
        if not any(len(validate_against_schema(instance, sub, root, path)) == 0 for sub in schema["anyOf"]):
            errors.append(f"{path}: 不满足 anyOf 中的任一模式")

    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if len(validate_against_schema(instance, sub, root, path)) == 0)
        if matches != 1:
            errors.append(f"{path}: oneOf 要求恰好匹配 1 个模式，实际匹配 {matches} 个")

    if "not" in schema:
        if len(validate_against_schema(instance, schema["not"], root, path)) == 0:
            errors.append(f"{path}: 命中了被禁止的 Schema 'not' 条件 ({instance!r})")

    if "type" in schema:
        t_spec = schema["type"]
        allowed_types = [t_spec] if isinstance(t_spec, str) else list(t_spec)
        if not any(_check_json_type(instance, t) for t in allowed_types):
            errors.append(f"{path}: 类型错误，期望 {allowed_types}，实际为 {type(instance).__name__} ({instance!r})")
            return errors

    if "const" in schema:
        expected_const = schema["const"]
        if instance != expected_const or type(instance) is not type(expected_const):
            errors.append(f"{path}: 必须等于常量 {expected_const!r}，实际为 {instance!r}")

    if "enum" in schema:
        enum_vals = schema["enum"]
        if not any(instance == ev and (type(instance) is type(ev) or isinstance(instance, (int, float)) and isinstance(ev, (int, float)) and not isinstance(instance, bool) and not isinstance(ev, bool)) for ev in enum_vals):
            errors.append(f"{path}: 值 {instance!r} 不在允许枚举 {enum_vals} 内")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < int(schema["minLength"]):
            errors.append(f"{path}: 字符串长度 {len(instance)} < minLength {schema['minLength']}")
        if "maxLength" in schema and len(instance) > int(schema["maxLength"]):
            errors.append(f"{path}: 字符串长度 {len(instance)} > maxLength {schema['maxLength']}")
        if "pattern" in schema:
            pat = str(schema["pattern"])
            # Python's `$` also matches before a final newline, and its `\\d` takes digits of every script.
            whole = pat[:-1] + r"\Z" if pat.endswith("$") and not pat.endswith("\\$") else pat
            if re.search(whole, instance, re.ASCII) is None:
                errors.append(f"{path}: 字符串 {instance!r} 不匹配正则 {pat!r}" + (f"。{schema['description']}" if "description" in schema else ""))

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        val_f = float(instance)
        if "minimum" in schema and val_f < float(schema["minimum"]):
            errors.append(f"{path}: 数值 {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and val_f > float(schema["maximum"]):
            errors.append(f"{path}: 数值 {instance} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and not (val_f > float(schema["exclusiveMinimum"])):
            errors.append(f"{path}: 数值 {instance} 必须 > {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and not (val_f < float(schema["exclusiveMaximum"])):
            errors.append(f"{path}: 数值 {instance} 必须 < {schema['exclusiveMaximum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < int(schema["minItems"]):
            errors.append(f"{path}: 数组长度 {len(instance)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > int(schema["maxItems"]):
            errors.append(f"{path}: 数组长度 {len(instance)} > maxItems {schema['maxItems']}")
        if "items" in schema and isinstance(schema["items"], Mapping):
            item_schema = schema["items"]
            for idx, elem in enumerate(instance):
                errors.extend(validate_against_schema(elem, item_schema, root, f"{path}[{idx}]"))

    if isinstance(instance, dict):
        if "minProperties" in schema and len(instance) < int(schema["minProperties"]):
            errors.append(f"{path}: 属性数量 {len(instance)} < minProperties {schema['minProperties']}")
        if "maxProperties" in schema and len(instance) > int(schema["maxProperties"]):
            errors.append(f"{path}: 属性数量 {len(instance)} > maxProperties {schema['maxProperties']}")
        props = schema.get("properties", {})
        for req_key in schema.get("required", ()):
            if req_key not in instance:
                why = props.get(req_key, {}).get("description")
                errors.append(f"{path}: 缺少必填字段 {req_key!r}" + (f"。{why}" if why else ""))
        add_props = schema.get("additionalProperties", True)
        for k, v in instance.items():
            sub_path = f"{path}.{k}"
            if k in props:
                errors.extend(validate_against_schema(v, props[k], root, sub_path))
            elif add_props is False:
                errors.append(f"{path}: 存在未定义的额外字段 {k!r}")
            elif isinstance(add_props, Mapping):
                errors.extend(validate_against_schema(v, add_props, root, sub_path))

    return errors


def next_valid_17k_plus_5(frames: int) -> int:
    """Compute required rounded-up `17k+5` frame count in `[39, 226]` (or >226 if exceeded)."""
    if frames <= 39:
        return 39
    k = math.ceil((frames - 5) / 17.0)
    return 17 * k + 5


def is_valid_17k_plus_5(frames: int, *, min_frames: int = 39, max_frames: int = 226) -> bool:
    return min_frames <= frames <= max_frames and (frames - 5) % 17 == 0


CLOCK = ("edit_in_frame", "edit_frames", "head", "gen_frames")


def clock(time: Mapping[str, Any]) -> dict[str, int]:
    """What follows from the four numbers a person gives. The song is cut by these, so nobody works them out by hand."""
    first, frames, head, gen = (time[k] for k in CLOCK)
    return {
        "tail": gen - head - frames,
        "edit_in_sample": first * 2000,
        "edit_out_sample": (first + frames) * 2000,
        "drive_start_sample": (first - head) * 2000,
    }


def clock_errors(time: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(code, sentence): lengths the engine cannot make, frames before the song begins, and written numbers that do not follow from the frames."""
    if any(type(time.get(k)) is not int for k in CLOCK):
        return []  # the schema has named it
    first, frames, head, gen = (time[k] for k in CLOCK)
    errors: list[tuple[str, str]] = []
    if head > first:
        has = f"前面的歌只有 {first} 帧，多拍不了 {head} 帧" if first else "前面没有歌可以多拍"
        errors.append(("E_CLOCK_MISMATCH", f"这一镜从成片第 {first} 帧开始，{has}：head 写 {first}"))
    if not is_valid_17k_plus_5(gen):
        near = next_valid_17k_plus_5(gen)
        errors.append(("E_FRAME_INVALID", f"一共拍 {gen} 帧，引擎出不了。" + ("一镜最多 226 帧，拆成两镜" if near > 226 else f"gen_frames 写 {near}")))
    elif gen < head + frames:
        near = next_valid_17k_plus_5(head + frames)
        errors.append(("E_FRAME_INVALID", f"前面多拍 {head} 帧，成片用 {frames} 帧，合起来 {head + frames} 帧，可是一共拍才 {gen} 帧。" + ("一镜最多 226 帧，拆成两镜" if near > 226 else f"gen_frames 写 {near}")))
    if not errors:
        errors = [("E_CLOCK_MISMATCH", f"time.{key} 写的是 {time[key]}，照帧数算是 {true}。这一格可以不写，程序自己算") for key, true in clock(time).items() if time.get(key, true) != true]
    return errors


def pinhole_eye_px(
    *,
    distance_m: float,
    lens_mm: float,
    sensor_mm: float,
    frame_width_px: int = 1920,
    ipd_m: float = 0.063,
) -> float:
    """Pinhole projection of 63 mm human IPD onto `frame_width_px` (default 1920 px)."""
    if distance_m <= 0 or lens_mm <= 0 or sensor_mm <= 0:
        raise ValueError("distance_m, lens_mm, sensor_mm must be > 0")
    field_width_m = distance_m * (sensor_mm / lens_mm)
    return frame_width_px * (ipd_m / field_width_m)


# ---------- `shoot`: the numbers every prompt is compiled from ----------

EYE_HEIGHT_M = 1.56  # standing without heels; the DEMO white model measured 1.62 in 6 cm heels
HEAD_M = 0.23  # chin to top of tied-back hair
HAIR_TOP_M = 0.125  # above the eyes

# Heights on a standing woman, in metres from her eyes.
LANDMARKS: tuple[tuple[float, str, str], ...] = (
    (HAIR_TOP_M, "头顶", "the top of her hair"),
    (0.085, "发际线", "her hairline"),
    (0.055, "额头中间", "the middle of her forehead"),
    (0.025, "眉毛", "her eyebrows"),
    (0.0, "眼睛", "her eyes"),
    (-0.045, "鼻底", "the base of her nose"),
    (-0.07, "嘴", "her lips"),
    (-0.115, "下巴", "her chin"),
    (-0.18, "脖子根", "the base of her neck"),
    (-0.24, "肩膀", "her shoulders"),
    (-0.35, "胸口中间", "the middle of her chest"),
    (-0.46, "肋骨下沿", "her lower ribs"),
    (-0.54, "腰", "her waist"),
    (-0.68, "胯", "her hips"),
    (-0.93, "大腿中间", "the middle of her thighs"),
    (-1.10, "膝盖", "her knees"),
    (-1.32, "小腿中间", "the middle of her shins"),
)
MOUTH_M = -0.07

# Which side of her face the lens sees: camera angle around her face, and how far off that still counts.
SIDE_DEG: dict[str, tuple[int, int]] = {
    "正脸": (0, 20),
    "左三分": (45, 25),
    "右三分": (-45, 25),
    "左侧脸": (90, 25),
    "右侧脸": (-90, 25),
    "背面": (180, 65),
}
HIDDEN = "不入画"
FACELESS = ("背面", HIDDEN)
HEAD_TURN_MAX_DEG = 80

IDENTITY_MIN_PX = 40
IDENTITY_GOOD_PX = 64

CANVASES: tuple[tuple[int, int], ...] = ((2048, 1152), (1152, 2048), (2752, 1536), (1536, 2752))
CANVAS_STEP, CANVAS_PIXELS = 32, 2752 * 1536  # what the picture engine takes, and the largest it has ever finished on this card
WHOLE_FIGURE = ("全身", "全景")
CLOSE = ("脸部", "胸上")

# Bottom edge of the frame, metres below her eyes, that each label allows.
FRAME_BOTTOM_M: dict[str, tuple[float, float]] = {
    "脸部": (-0.05, 0.26),
    "胸上": (0.22, 0.52),
    "腰上": (0.44, 0.82),
    "膝上": (0.78, 1.28),
}
FRAME_WORDS: dict[str, str] = {
    "脸部": "脸|面部|眼",
    "胸上": "胸",
    "腰上": "腰",
    "膝上": "膝",
    "全身": "全身",
    "全景": "全景|远景",
    "局部": "局部|手|脚|靴",
}

CAMERA_MOVES: dict[str, str] = {
    "锁定": "The camera holds a static shot while she moves.",
    "慢推": "The camera pushes in with small amplitude at slow speed.",
    "快推": "The camera pushes in at fast speed, then holds a static shot.",
    "慢拉": "The camera pulls out with small amplitude at slow speed.",
    "快拉": "The camera pulls out with large amplitude at fast speed.",
    "左移": "The camera trucks left at slow speed.",
    "右移": "The camera trucks right at slow speed.",
    "跟拍": "In a tracking shot, the camera follows her at her walking pace.",
    "左环绕": "The camera moves left in an arc shot with small amplitude around her.",
    "右环绕": "The camera moves right in an arc shot with small amplitude around her.",
    "上升": "The camera pedestals up with small amplitude at slow speed.",
    "下降": "The camera pedestals down with small amplitude at slow speed.",
    "手持": "In a handheld shot, the camera shakes slightly.",
}

# Camera, lens, angle, framing, gaze and eye-state words belong to the numbers; free English text may not hold them.
FREE_TEXT_BANNED = re.compile(
    r"\b(?:"
    r"cameras?|lens(?:es)?|focal|telephoto|wide[- ]angle|fish[- ]?eye|macro|aperture|depth of field|bokeh|zoom(?:s|ed|ing)?|"
    r"\d{2,3}(?:\.\d+)?[- ]?mm|millimet(?:er|re)s?|"
    r"angl(?:e|es|ed)|(?<!few )degrees?|overhead shot|birds?['’]?s?[- ]eye|top[- ]down|"
    r"view(?:s|ed|er|ers|point|points)?|(?:seen|shot|filmed|photographed|captured) from|"
    r"shots?|portraits?|over[- ]the[- ]shoulder|close[- ]?ups?|full[- ]length|full[- ]body|half[- ]body|(?:chest|waist|knee|thigh|hip)s?[- ]up|"
    r"head[- ]and[- ]shoulders|headshots?|fram(?:ed|ing|es)|(?<!window )(?<!door )(?<!metal )(?<!steel )frame|"
    r"crop(?:ped|ping)?|dolly|pann?(?:s|ed|ing)|tracking|push(?:es)?[- ]in|pull-(?:out|back)|(?:a|slow|fast|gentle) pull (?:out|back)|"
    r"straight[- ]on|head[- ]on|square to|three[- ]quarters?|in profile|profile|frontal(?! (?:fill|light|soft))|facing|to face|"
    r"gaz(?:e|es|ed|ing)|glanc(?:e|es|ed|ing)|star(?:e|es|ed|ing)|peer(?:s|ed|ing)?|"
    r"look(?:s|ed|ing)?(?: (?:\w+ly|straight|right|back|out))* (?:at|to|towards?|into|up|down|away|back|past|over|off|out|left|right|ahead|forwards?)|"
    r"eyes|eye[- ](?:level|height|line|contact)|eyelids?|lids?|blink(?:s|ed|ing)?|wink(?:s|ed|ing)?|squint(?:s|ed|ing)?"
    r")\b|\d\s*°",
    re.IGNORECASE,
)
_EYES_OPEN_LATE = re.compile("睁眼|睁开|闭上眼再")
_EYES_LIFT = re.compile("抬眼|抬起眼")
# From lowered or closed eyes these words would bring up eyes that the first frame does not have.
_LOOKS_UP = re.compile("(?<!不)(?:抬起?(?:眼|眸|头|目光)|(?:看|望|对|迎)[向着上]{0,2}镜头)")
_LOOKS_UP_EN = re.compile(
    r"\b(?:(?:eye)?lash(?:es)?|head|face)(?: \w+){0,2} (?:lifts?|ris(?:es?|ing)|rais(?:es?|ing)|comes? up)\b"
    r"|\b(?:lift|rais)(?:e?s|ing) (?:her )?(?:own )?(?:(?:eye)?lash(?:es)?|head|face)\b", re.IGNORECASE,
)
_CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_HAN = re.compile("[\u3400-\u9fff]")


def wrap_deg(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def eye_height(look: Mapping[str, Any] | None, stage: Mapping[str, Any] | None) -> float:
    """Her eyes above the floor: the stage sheet says it when she sits, otherwise standing plus her heels."""
    seated = {person.get("eye_height_m") for person in (stage or {}).get("people", ())}
    if len(seated) == 1 and None not in seated:
        return float(seated.pop())
    shoes = str(((look or {}).get("legs_and_shoes") or {}).get("shoes", ""))
    heel = re.search(r"跟[^，。；\d]{0,4}(\d+(?:\.\d+)?)\s*厘米", shoes)
    return round(EYE_HEIGHT_M + (float(heel[1]) / 100 if heel else 0.0), 3)


def face_yaw(shoot: Mapping[str, Any]) -> float | None:
    """Camera angle around her face at the first frame; None when no face can be measured."""
    side = shoot["face_start"]
    if side in FACELESS:
        return None
    centre, spread = SIDE_DEG[side]
    a = wrap_deg(shoot["azimuth_deg"])
    # Head straight on the shoulders: the body angle is the exact face angle. Otherwise she turned it herself.
    return a if abs(wrap_deg(a - centre)) <= spread else float(centre)


def shoot_eye_px(shot: Mapping[str, Any], width: int) -> float:
    yaw = face_yaw(shot["shoot"])
    if yaw is None:
        return 0.0
    cam = shot["camera"]
    straight = pinhole_eye_px(
        distance_m=cam["distance_m"], lens_mm=cam["lens_mm"], sensor_mm=cam["sensor_mm"], frame_width_px=width
    )
    return straight * max(0.0, math.cos(math.radians(yaw)))


def side_eye_px(shot: Mapping[str, Any], side: str, width: int) -> float:
    """Eye distance with that side to the lens: measured at the first frame, the middle of the side later on."""
    if side == shot["shoot"]["face_start"]:
        return shoot_eye_px(shot, width)
    if side in FACELESS:
        return 0.0
    cam = shot["camera"]
    straight = pinhole_eye_px(distance_m=cam["distance_m"], lens_mm=cam["lens_mm"], sensor_mm=cam["sensor_mm"], frame_width_px=width)
    return straight * max(0.0, math.cos(math.radians(SIDE_DEG[side][0])))


def best_side(shot: Mapping[str, Any]) -> str:
    """The side of all that are shown in which her face is easiest to know."""
    return max(dict.fromkeys([shot["shoot"]["face_start"], *shot["shoot"]["shows"]]), key=lambda s: side_eye_px(shot, s, 1000))


def best_eye_px(shot: Mapping[str, Any], width: int) -> float:
    return side_eye_px(shot, best_side(shot), width)


def base_width(shot: Mapping[str, Any]) -> int:
    """Width of the video's first grid: 960x544, or 544x960 for a vertical film. A cover never goes through it, so only the scale is the same."""
    w, h = shot["shoot"]["canvas"]
    return w * 960 // 2048 if is_cover(shot) else 960 if w >= h else 544


def frame_geometry(shot: Mapping[str, Any], eye_height_m: float) -> dict[str, float]:
    """What the lens takes in at her distance. `top`, `bottom` and `floor` are metres from her eyes."""
    cam, shoot = shot["camera"], shot["shoot"]
    w, h = shoot["canvas"]
    dist = float(cam["distance_m"])
    width = dist * cam["sensor_mm"] / cam["lens_mm"]
    height = width * h / w
    pitch, half = math.radians(shoot["pitch_deg"]), math.atan(height / 2 / dist)

    def edge(angle: float) -> float:
        return shoot["camera_height_m"] - dist * math.cos(pitch) * math.tan(max(-1.5, min(1.5, angle))) - eye_height_m

    return {
        "width": width,
        "height": height,
        "top": edge(pitch - half),
        "bottom": edge(pitch + half),
        "floor": -eye_height_m,
        "camera": shoot["camera_height_m"] - eye_height_m,
        "head": HEAD_M / height,
    }


def landmark(offset_m: float, floor_m: float) -> tuple[float, str, str]:
    marks = LANDMARKS + ((floor_m, "脚底", "the soles of her shoes"),)
    return min(marks, key=lambda m: abs(m[0] - offset_m))


def free_texts(shoot: Mapping[str, Any]) -> dict[str, str]:
    return {
        f"{group}.{key}": text
        for group in ("still_en", "clip_en")
        for key, text in shoot.get(group, {}).items()
        if key != "sung" and text
    }


# ---------- what a shot is for ----------

COVER = "封面"
# Only a clip reads these. A cover is one picture, at no moment of the song.
CLIP_GROUPS = ("time", "action", "singing", "motion_in", "motion_out", "recipe")
CLIP_ZH = ("action", "end", "mouth")


def is_cover(shot: Any) -> bool:
    return isinstance(shot, Mapping) and shot.get("use") == COVER


def as_used(shot: Any) -> Any:
    """The sheet as its use reads it: a cover without everything only a clip needs, so that nobody trips over it."""
    if not is_cover(shot):
        return shot
    out = {k: v for k, v in shot.items() if k not in CLIP_GROUPS}
    if isinstance(shoot := out.get("shoot"), Mapping):
        out["shoot"] = {k: v for k, v in shoot.items() if k != "clip_en"}
        if isinstance(zh := shoot.get("zh"), Mapping):
            out["shoot"]["zh"] = {k: v for k, v in zh.items() if k not in CLIP_ZH}
    return out


def shot_schema(shot: Any, templates_dir: Path = TEMPLATES_DIR) -> dict[str, Any]:
    """The rules for this sheet. For a cover the groups that `as_used` takes out are not asked for."""
    schema = load_schema("shot", templates_dir)
    if is_cover(shot):
        shoot = schema["properties"]["shoot"]
        for part, spare in ((schema, CLIP_GROUPS), (shoot, ("clip_en",)), (shoot["properties"]["zh"], CLIP_ZH)):
            part["required"] = [k for k in part["required"] if k not in spare]
    return schema


# A note to the writer, not a description of the shot.
_TODO_EN = re.compile(r"\b(?:todo|tbd|placeholder|lorem|ipsum|xx+|to be (?:written|filled|decided)|(?:write|insert|describe) (?:here|your|the))\b|\.\.\.|…|_{2,}", re.IGNORECASE)
_TODO_ZH = re.compile("(?<![等期])待[补定填写译]|同上|同前|占位|(?:这里|此处)[写填]|写中文|中文意思|中文说明|未写|todo|tbd|\\.\\.\\.|…|_{2,}|x{3,}", re.IGNORECASE)
_MARKUP = re.compile(r"[\x00-\x1f\x7f\u2028\u2029<>\[\]{}]")
GLOSS_MAX, GLOSS_MIN = 3.0, 0.1  # length of the Chinese against the English, in characters


def _digits(text: str) -> set[float]:
    plain = re.sub(r"(?<=\d),(?=\d{3})", "", unicodedata.normalize("NFKC", text))
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", plain)}


def gloss_extra(label: str, english: str, chinese: Any) -> list[str]:
    """Small numbers may be words in the English ("four metres"); a colour temperature may not."""
    extra = sorted(n for n in _digits(str(chinese or "")) - _digits(english) if n >= 100)
    return [f"{label} 有英文里没有的数字：{'、'.join(f'{n:g}' for n in extra)}，模型不会照它拍"] if extra else []


def gloss_errors(label: str, english: str, chinese: Any) -> list[str]:
    """`chinese` is what a person approves in place of `english`: it must be Chinese, of a like size, and hold the same numbers and sides."""
    text = chinese.strip() if isinstance(chinese, str) else ""
    if not english.strip() and not text:
        return []
    han, latin = len(_HAN.findall(text)), len(re.findall(r"[A-Za-z]{2,}", text))
    if han < 2 or han < 2 * latin:
        return [f"{label} 要写中文，把旁边那段英文的意思说给不看英文的人听"]
    if _TODO_ZH.search(text) or _MARKUP.search(text):
        return [f"{label} 还是占位的话，没有写英文的意思"]
    out = []
    if len(text) > GLOSS_MAX * len(english) + 10:
        out.append(f"{label} 太长：{len(text)} 个字，英文才 {len(english)} 个字母。只写英文里有的")
    elif len(text) < GLOSS_MIN * len(english):
        out.append(f"{label} 太短：{len(text)} 个字，英文有 {len(english)} 个字母，意思没说全")
    if lost := _digits(english) - _digits(text):
        out.append(f"{label} 少了英文里的数字：{'、'.join(f'{n:g}' for n in sorted(lost))}")
    sides = [(bool(re.search(r"\bleft\b", english, re.I)), bool(re.search(r"\bright\b", english, re.I))), ("左" in text, "右" in text)]
    if sorted(sides) == [(False, True), (True, False)]:
        out.append(f"{label} 的左右和英文相反")
    return out


# Which letters a line in that language is written with.
_SCRIPTS = {"latin": "A-Za-z\u00c0-\u024f\u1e00-\u1eff", "hangul": "\uac00-\ud7af", "han": "\u3400-\u9fff", "kana": "\u3040-\u30ff\u3400-\u9fff", "cyrillic": "\u0400-\u04ff", "thai": "\u0e00-\u0e7f"}
LANGUAGES = {
    "Korean": "hangul", "Japanese": "kana", "Chinese": "han", "Mandarin": "han", "Cantonese": "han", "Russian": "cyrillic", "Thai": "thai",
    **dict.fromkeys(("English", "Spanish", "French", "German", "Italian", "Portuguese", "Indonesian", "Vietnamese"), "latin"),
}
_TODO_SUNG = re.compile(
    "待[补定填]|占位|_{2,}|"
    r"\b(?:todo|tbd|placeholder|lorem|ipsum|xxx+)\b|"
    "가사.{0,8}(?:원문|적|쓰|써|넣|입력)|(?:적|쓰|써|넣|입력).{0,4}가사|(?:歌词|原词|唱词|歌詞).{0,4}(?:写|填|放|抄|待|没|書|入)|(?:写|填|放|抄).{0,3}(?:歌词|原词|唱词|歌詞)|"
    r"\b(?:lyrics?|words?|line) (?:goes|go|here|tbd)\b|\b(?:your|the exact|actual|original) (?:lyrics?|words?|line)\b", re.IGNORECASE,
)


def sung_errors(text: Any) -> list[str]:
    said = re.fullmatch(r"\[([A-Z][a-z]+)\] (\S.*)", text) if isinstance(text, str) else None
    if not said:
        return ["唱的镜，clip_en.sung 要写语言加原词，例如 [English] M.X. Two"]
    language, words = said.groups()
    if language not in LANGUAGES:
        return [f"clip_en.sung 写的语言 {language} 程序不认识，只能写：{'、'.join(LANGUAGES)}"]
    if _TODO_SUNG.search(words) or _MARKUP.search(words):
        return ["clip_en.sung 还是占位的话，换成她真唱的那一句原词"]
    own = _SCRIPTS[LANGUAGES[language]]
    if not re.search(f"[{own}]", words) or (LANGUAGES[language] == "latin" and _CJK.search(words)):
        return [f"clip_en.sung 写着 {language}，后面的词却不是这种文字"]
    return []


# ---------- does she turn, and is her front lit: the words must agree with the numbers ----------

# These can turn while the same side of her face stays in the frame.
_OTHERS_TURN = re.compile(
    r"\b(?:hands?|palms?|wrists?|fing(?:ers?|ertips?)|fingertips?|thumbs?|forearms?|arms?|elbows?|feet|foot|heels?|toes?|ankles?|boots?|shoes?|knees?|legs?|hips?|"
    r"hair|ponytail|braids?|strands?|curls?|locks?|lips?|mouth|smile|corners?|breath|skirt|coat|jacket|dress|hem|sleeves?|collar|scarf|ribbon|belt|straps?|bag|"
    r"lights?|lamps?|beams?|glow|cars?|wheels?|fan|records?|disc|pages?|keys?|knob|doors?|rings?|bracelets?|chain|coin|umbrella|glass|smoke|dust|leaves|water|rain|stage|sky|wall)\b", re.I)
_HERS_TURN = re.compile(r"\b(?:head|face|chin|cheeks?|neck|body|torso|shoulders?|waist|chest|back|way|circle|spin|side|whole|self)\b", re.I)
_TURN_EN = re.compile(
    r"\b(?:turn(?:s|ed|ing)?|twist(?:s|ed|ing)?|rotat(?:es?|ed|ing|ion)|pivot(?:s|ed|ing)?|swivel(?:s|l?ed|l?ing)?|spin(?:s|ning)?|spun|twirl(?:s|ed|ing)?|"
    r"whirl(?:s|ed|ing)?|pirouett(?:es?|ed|ing)|revolv(?:es?|ed|ing)|wheel(?:s|ed|ing)? (?:a?round|about))\b", re.I)
_TURN_PART = re.compile(
    r"\b(?:swing(?:s|ing)?|swung|whip(?:s|ped|ping)?|snap(?:s|ped|ping)?|toss(?:es|ed|ing)?|fling(?:s|ing)?|flung|flick(?:s|ed|ing)?|jerk(?:s|ed|ing)?|shak(?:es?|ing)|shook|roll(?:s|ed|ing)?) "
    r"(?:her )?(?:own |whole )?(?:head|face|chin|body|torso)\b"
    r"|\b(?:her|the) (?:head|face|chin|body|torso) (?:\w+ly )?(?:swings?|swung|whips?|snaps?|jerks?|shakes?|rolls?)\b"
    r"|\b(?:her|the) (?:head|face|chin)(?: (?!and\b|as\b|while\b)\w+){0,2} (?:away|around|aside|sideways)\b"
    r"|\bfac(?:es|ed) (?:away|sideways|the other way)\b", re.I)
_OVER_SHOULDER = re.compile(r"\bover her (?:own )?(?:left |right |bare )?shoulder\b", re.I)
_TURN_ZH = re.compile(
    "[回转扭甩摇掉][过开回动]?(?:头(?!发)|脸|身|肩)|(?:别|侧|偏|撇|背)(?:过|开|过去)(?:头|脸|身)|"
    "(?:(?<![肩镜])头(?![发顶纱上后])|脸(?!上)|身体|身子|上身|肩膀)[^，。；、]{0,4}(?:转|扭|别开|别过|偏开|偏过|侧过|撇开|背过)|"
    "回眸|回望|背过去|"
    # A bare 转 is hers, unless it is another word or something else is named.
    "(?<![婉流辗好周运翻逆])转(?![音角瞬折为成暗亮红白冷暖场调弱强盘椅门台轮眼而]|动?[着了]?(?:手|腕|掌|指|脚|戒|钥|方向盘|话筒|酒|杯|伞|笔|硬币))")
_OTHERS_TURN_ZH = re.compile("(?:手|掌|腕|指|脚尖|灯|光|车|轮|镜头|机位|伞|裙|发|马尾|唱片|戒指|目光|眼神|眼睛|眼珠|视线|风扇)[^，。；她]{0,6}$")
_HOLDS_ZH = re.compile("[搭扶握拿按撑推拉靠挨][着住][^，。；]{0,8}$")


def _turn_word(text: str) -> str:
    """The words in an English line that turn her head or body, or ''."""
    for sentence in re.split(r"[.;:!?]", text):
        parts = re.split(r"(?:,| and | while | as | then | before | until | when )", sentence)
        spot = 0
        for n, part in enumerate(parts):
            start = sentence.index(part, spot)
            spot = start + len(part)
            if whole := _TURN_PART.search(part):
                return whole[0]
            if (over := _OVER_SHOULDER.search(part)) and not re.search(r"\b(?:hair|ponytail|braid|strands?|straps?|bag|coat|jacket|scarf)\b", part, re.I):
                return over[0]
            for m in _TURN_EN.finditer(part):
                if not _harmless_turn(parts[:n], part, m):
                    return " ".join(part[m.start():].split()[:5])
    return ""


def _harmless_turn(earlier: Sequence[str], part: str, m: re.Match) -> bool:
    before, after = part[:m.start()], part[m.end():]
    if re.search(r"\b(?:without|not|never|no|in|takes? turns)(?: \w+)?\s*$", before + (m[0] if m[0] == "turns" and before.endswith(("take ", "takes ")) else ""), re.I) or re.search(r"^[^,]*\ba few degrees\b", after):
        return True
    if re.match(r"\s+(?:it|them|into|red|pink|pale|gold\w*|warm\w*|cold\w*|cool\w*|dark\w*|bright\w*|soft\w*|blue|white|black|serious|solemn|calm|still)\b", after, re.I):
        return True
    thing = re.match(r"\s+(?:\w+ly )?(?:(?:of|up|over) )?(?:her|his|the|an?|one|both|its|each)\b((?: (?!to\b|toward|from\b|in\b|on\b|at\b|with\b|around\b|away\b|by\b)\w+){1,4})", after, re.I)
    if thing and not re.match(r" (?:little|bit|touch|quarter|half|full|moment)\b", thing[1], re.I):
        return _names_other(thing[1]) is not False
    # No object: whoever the sentence is about turns. Look back for the nearest part that names someone.
    for words in (before, *reversed(earlier)):
        if re.search(r"\bshe\b", words, re.I):
            return False
        if (other := _names_other(words)) is not None:
            return other
    return False


def _names_other(words: str) -> bool | None:
    """True when the first thing named can turn without her, False when it is part of her, None when nothing is named."""
    hers, other = _HERS_TURN.search(words), _OTHERS_TURN.search(words)
    if not hers and not other:
        return None
    return not hers or bool(other) and other.start() < hers.start()


def _turn_word_zh(text: str) -> str:
    for m in _TURN_ZH.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        if re.search("(?:不|没有?|别|不要|不用|无需|未)(?:再|能|许|会)?$", before) or re.search("不|没", m[0]) or re.match("[^，。；]{0,4}几度", after):
            continue
        if m[0] == "转" and _OTHERS_TURN_ZH.search(before) and not _HOLDS_ZH.search(before):
            continue
        return m[0]
    return ""


def _turn_errors(shot: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    shoot = shot["shoot"]
    first, sides = shoot["face_start"], set(shoot["shows"])
    if shoot["frame"] == "局部" and sides == {HIDDEN}:
        return [], []
    texts = {
        "action.verb": _turn_word_zh(shot["action"]["verb"]), "clip_en.action": _turn_word(shoot["clip_en"]["action"]), "clip_en.end": _turn_word(shoot["clip_en"]["end"]),
        "zh.action": _turn_word_zh(shoot["zh"]["action"]), "zh.end": _turn_word_zh(shoot["zh"]["end"]),
    }
    said = [f"{where} 写了“{word}”" for where, word in texts.items() if word]
    if said and sides <= {first}:
        return [
            f"{'，'.join(said)}，头或身体要转，shows 里只有{first}。转过去会露出的每一面都写进 shows，配上参考图；"
            "不想露就换个动作，只转一点点就写 a few degrees（几度）"
        ], []
    if not said and sides - {first} and "环绕" not in shot["camera"]["move"]:
        return [], [f"shows 写着会露出{'、'.join(s for s in dict.fromkeys(shoot['shows']) if s != first)}，动作里没写头或者身体怎么转"]
    return [], []


_FRONT = re.compile(r"\b(?:face|forehead|brows?|nose|lips|features|eye sockets?|skin|complexion|front of her|her front|chest)\b", re.I)
_EDGE = re.compile(r"\b(?:cheeks?|cheekbones?|jaw|chin|collarbones?|neck)\b", re.I)  # a rim may run along these
_RIM = re.compile(r"\b(?:rims?|edges?|outlines?|contours?)\b", re.I)
_LIGHTS = re.compile(
    r"\b(?:\w*lights?(?! (?:breath|sway|step|touch|wind|breeze|smile))|light(?:ed|ing|ning|box\w*)|lit|glow\w*|illuminat\w*|bright\w*|shin(?:es?|ing)|gleam\w*|lamps?|lanterns?|beams?|strips?|sun|moon|neon|candles?|fire|flames?|"
    r"readable|visible|clear(?:ly)?)\b", re.I)
_LIT_FRONT = re.compile(
    r"\bfill(?:s|ed|ing)?(?: light)?\b|\bkey light\b|\bfront(?:al)? (?:\w+ ){0,2}lights?\b|\blights? (?:\w+ ){0,3}from (?:\w+ ){0,3}front\b|\bring light\b|\beye ?lights?\b|\bcatch ?lights?\b|\bbeauty dish\b|\bflattering\b", re.I)
_STAYS_DARK = re.compile(
    r"\b(?:sinks?|falls?|stays?|remains?|keeps?|lies?|melts?|dissolves?|disappears?|vanish(?:es)?|is|are|hold(?:s|ing)?|drops?|sits?)\b[^,;.]{0,30}\b(?:shadows?|dark\w*|black\w*|unlit)\b"
    r"|\bunlit\b|\bno (?:\w+ )?light\b|\bwithout (?:any )?light\b|\bnever\b|\bhidden\b|\blost in\b", re.I)


def _silhouette_errors(shoot: Mapping[str, Any]) -> list[str]:
    """Without key and fill her front is black; one lit word in the English and the picture comes back lit."""
    out = []
    for label, text in free_texts(shoot).items():
        if label == "clip_en.mouth":
            continue
        for clause in re.split(r"[.;,]| while | and (?=a |the |her |one |two )", text):
            part = _LIT_FRONT.search(clause)
            if not part and _LIGHTS.search(clause) and not _STAYS_DARK.search(clause):
                plain = re.sub(r"\b(?:rim|edge|outline|contour|shape)s? of (?:her )?face\b", "outline", clause)
                part = _FRONT.search(plain) or (None if _RIM.search(plain) else _EDGE.search(plain))
            if part:
                out.append(f"主光和补光都没有，这一镜是剪影，{label} 却写了照亮她正面的话：“{clause.strip()}”。删掉这句，或者把主光、补光填上")
                break
    return out


def english_errors(label: str, text: str) -> list[str]:
    out = []
    if _MARKUP.search(text) or _TODO_EN.search(text):
        out.append(f"{label} 里有占位的话、换行或者括号标记，只写画面里看得见的")
    elif len(re.findall(r"[A-Za-z]{2,}", text)) < 2:
        out.append(f"{label} 太短，要写成一句英文")
    hits = sorted({m[0].lower() for m in FREE_TEXT_BANNED.finditer(text)})
    if hits:
        out.append(f"{label} 里写了 {'、'.join(hits)}。镜头、机位、角度、景别、视线、睁闭眼由程序从数字写，这里删掉")
    if _CJK.search(text):
        out.append(f"{label} 要写英文")
    return out


def _framing_errors(shot: Mapping[str, Any], geo: Mapping[str, float]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    frame = shot["shoot"]["frame"]
    size = shot["camera"]["size"]
    if not re.search(FRAME_WORDS[frame], size) and any(re.search(w, size) for w in FRAME_WORDS.values()):
        errors.append(f"景别两处写得不一样：camera.size 是“{size}”，shoot.frame 是“{frame}”")
    if frame == "局部":
        return errors, warnings

    room = geo["top"] - HAIR_TOP_M
    centre_fix = f"机高现在 {shot['shoot']['camera_height_m']:g} 米"
    if frame in WHOLE_FIGURE:
        share = (HAIR_TOP_M - geo["floor"]) / geo["height"]
        under = geo["floor"] - geo["bottom"]
        if room < 0 or under < 0:
            errors.append(f"景别写的是{frame}，按数字算{'头顶' if room < 0 else '脚'}会被切掉。人站远一点，或者改机高（{centre_fix}）")
        elif room < 0.04 * geo["height"] or under < 0.03 * geo["height"]:
            warnings.append("头顶或脚下留得很少，容易裁到")
        if (frame == "全身" and share < 0.5) or (frame == "全景" and share > 0.65):
            errors.append(f"景别写的是{frame}，按数字算她占画面高的 {share:.0%}，和{frame}对不上")
        return errors, warnings

    low, high = FRAME_BOTTOM_M[frame]
    if not low <= -geo["bottom"] <= high:
        errors.append(f"景别写的是{frame}，按焦段、距离和机高算，画面下边到她的{landmark(geo['bottom'], geo['floor'])[1]}")
    if frame == "脸部":
        if shot["shoot"]["eyes_start"] != HIDDEN and geo["top"] < 0.03:
            warnings.append(f"按数字算，眉毛会被画面上边切掉（{centre_fix}）")
    elif room < 0:
        text = f"按数字算，头顶会被切掉 {-room * 100:.0f} 厘米（{centre_fix}）"
        (errors if room < -0.03 else warnings).append(text)
    elif room < 0.03 * geo["height"]:
        warnings.append(f"按数字算，头顶只留 {room * 100:.0f} 厘米，容易裁到头发（{centre_fix}）")
    return errors, warnings


def _position_errors(shot: Mapping[str, Any], geo: Mapping[str, float]) -> list[str]:
    """The Chinese camera note is what people read; it may not contradict the numbers the prompt uses."""
    note, shoot = shot["camera"]["position"], shot["shoot"]
    side, tilt = wrap_deg(shoot["azimuth_deg"]), shoot["pitch_deg"]
    out = []
    spot = re.search(r"\[\s*-?[\d.]+\s*,\s*-?[\d.]+\s*,\s*(-?\d+(?:\.\d+)?)\s*\]", note)
    if spot and abs(float(spot[1]) - shoot["camera_height_m"]) > 0.02:
        out.append(f"机高两处不一样：机位说明写 {spot[1]} 米，shoot 写 {shoot['camera_height_m']:g} 米")
    turn = re.search(r"(\d+(?:\.\d+)?)\s*度", note)
    if turn and min(abs(float(turn[1]) - abs(shoot[k])) for k in ("azimuth_deg", "pitch_deg")) > 3:
        out.append(f"角度两处不一样：机位说明写 {turn[1]} 度，shoot 里方位 {shoot['azimuth_deg']:g} 度、俯仰 {shoot['pitch_deg']:g} 度")
    claims = (
        ("她的?左|偏画右", side < 0, f"方位是 {side:g} 度，在她右手边"),
        ("她的?右|偏画左", side > 0, f"方位是 {side:g} 度，在她左手边"),
        ("正面", abs(side) > 25, f"方位是 {side:g} 度，不在正面"),
        ("从她?(?:背后|身后)拍", abs(side) < 115, f"方位是 {side:g} 度，不在背后"),
        ("齐眼", abs(geo["camera"]) > 0.2, f"机高离她的眼睛差 {abs(geo['camera']) * 100:.0f} 厘米"),
        ("俯", tilt < 0, f"俯仰是 {tilt:g} 度，是从下往上"),
        ("仰", tilt > 0, f"俯仰是 {tilt:g} 度，是从上往下"),
        ("嘴不入画", shoot["mouth_start"] != HIDDEN, f"mouth_start 是“{shoot['mouth_start']}”"),
    )
    for words, wrong, fact in claims:
        said = re.search(words, note)
        if said and wrong:
            out.append(f"机位说明写“{said[0]}”，可是 {fact}")
    return out


def _face_errors(shot: Mapping[str, Any], geo: Mapping[str, float]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    shoot = shot["shoot"]
    face, eyes, mouth = shoot["face_start"], shoot["eyes_start"], shoot["mouth_start"]
    if face not in shoot["shows"]:
        errors.append(f"首帧的脸是{face}，shows 里却没有它")
    if face != HIDDEN:
        for side in dict.fromkeys([face, *shoot["shows"]]):
            if side == HIDDEN:
                continue
            centre, spread = SIDE_DEG[side]
            turn = abs(wrap_deg(shoot["azimuth_deg"] - centre)) - spread
            if turn > HEAD_TURN_MAX_DEG:
                text = f"机位在她身体的 {shoot['azimuth_deg']:g} 度，要露出{side}，头得拧 {turn:.0f} 度以上，人做不到"
                (errors if side == face else warnings).append(text + ("" if side == face else "，除非身体跟着转"))
    if face in FACELESS:
        if (eyes, mouth) != (HIDDEN, HIDDEN):
            errors.append(f"首帧的脸是{face}，眼睛和嘴都要写不入画")
        return errors, warnings
    yaw = face_yaw(shoot)
    if eyes == "看镜头" and abs(yaw) > 55:
        errors.append(f"首帧的脸是{face}（脸偏开 {abs(yaw):.0f} 度），眼珠转不到镜头上，eyes_start 不能写看镜头")
    for name, value, at in (("眼睛", eyes, 0.0), ("嘴", mouth, MOUTH_M)):
        inside = min(at - geo["bottom"], geo["top"] - at)
        if shoot["frame"] == "局部":
            continue
        if value == HIDDEN and inside > 0.015:
            errors.append(f"单子写{name}不入画，按数字算{name}在画面里")
        elif value != HIDDEN and inside < -0.015:
            errors.append(f"单子写{name}“{value}”，按数字算{name}不在画面里")
    return errors, warnings


def _jewelry_errors(shot: Mapping[str, Any]) -> list[str]:
    yaw = face_yaw(shot["shoot"])
    if yaw is None:
        return []
    hidden = "右" if yaw > 25 else "左" if yaw < -25 else ""
    return [
        f"{item}写的是看得见，可是首帧露的是她的{'左' if hidden == '右' else '右'}边，{hidden}耳被挡住了"
        for item, state in shot["jewelry_expected"].items()
        if hidden and item.startswith(hidden + "耳") and state == "看得见"
    ]


def shoot_rules(shot: Mapping[str, Any], eye_height_m: float) -> tuple[list[str], list[str]]:
    """Every rule on `shoot` that one shot sheet can answer alone. Call it only on a schema-valid sheet that went through `as_used`."""
    shoot, light, cover = shot["shoot"], shot["light"], is_cover(shot)
    geo = frame_geometry(shot, eye_height_m)
    errors: list[str] = []
    warnings: list[str] = []
    for errs, warns in (_framing_errors(shot, geo), _face_errors(shot, geo)):
        errors += errs
        warnings += warns
    errors += _position_errors(shot, geo) + _jewelry_errors(shot)

    wide, high = shoot["canvas"]
    if cover and (wide % CANVAS_STEP or high % CANVAS_STEP or wide * high > CANVAS_PIXELS):
        errors.append(f"封面的画布 {wide}x{high} 出不了：宽和高都要是 {CANVAS_STEP} 的倍数，最大到 2752x1536 或 1536x2752。更大的现在还不能做，放大也不能，跟他直说")
    elif not cover and (wide, high) not in CANVASES:
        errors.append("画布只能是 " + "、".join(f"{w}x{h}" for w, h in CANVASES))
    elif shoot["frame"] in WHOLE_FIGURE and min(shoot["canvas"]) < 1536:
        errors.append(f"{shoot['frame']}要用 2752x1536 或 1536x2752 的画布，小画布装不下她的脸")
    if shot["camera"]["move"] not in CAMERA_MOVES:
        errors.append(f"运镜“{shot['camera']['move']}”程序不认识，只能写：{'、'.join(CAMERA_MOVES)}")
    if len(set(shoot["refs"])) != len(shoot["refs"]):
        errors.append("refs 里同一张参考图写了两次")
    if cover and set(shoot["shows"]) != {shoot["face_start"]}:
        errors.append("封面只有一张图，shows 里只写这张图露出的那一面")

    px, base = shoot_eye_px(shot, base_width(shot)), base_width(shot)
    best, side = best_eye_px(shot, base), best_side(shot)
    if shoot["identity"]:
        when = "首帧" if side == shoot["face_start"] else f"转到{side}时"
        if best < IDENTITY_MIN_PX:
            errors.append(f"脸最大的时候（{when}）两眼相距只有 {best:.0f} 像素（{base} 宽），不到 {IDENTITY_MIN_PX}，不能标“要认得出是她”。拍近一点、脸转正一点，或者把 identity 改成 false")
        elif best < IDENTITY_GOOD_PX:
            warnings.append(f"脸最大的时候（{when}）两眼相距 {best:.0f} 像素（{base} 宽），够认，但不宽裕，像不像要放大看")
        if shoot["mouth_start"] == HIDDEN and shoot["face_start"] not in FACELESS:
            warnings.append("嘴不在画面里，只有半张脸，更难认出是她")
        if not (light["key"] or light["fill"]):
            errors.append("主光和补光都没有，是剪影，脸看不清，不能标“要认得出是她”")
    if not (light["key"] or light["fill"]):
        errors += _silhouette_errors(shoot)
    if not cover:
        for errs, warns in (_turn_errors(shot), _clip_errors(shot, px)):
            errors += errs
            warnings += warns
    for label, text in free_texts(shoot).items():
        errors += english_errors(label, text)
        key = label.partition(".")[2]
        errors += gloss_errors(f"zh.{key}", text, shoot["zh"].get(key))
        warnings += gloss_extra(f"zh.{key}", text, shoot["zh"].get(key))
    return errors, warnings


def _clip_errors(shot: Mapping[str, Any], px: float) -> tuple[list[str], list[str]]:
    """What only a clip has to keep: her singing, and eyes that do not open late. `px` is her eye distance at the first frame."""
    shoot, singing, clip = shot["shoot"], shot["singing"], shot["shoot"]["clip_en"]
    errors: list[str] = []
    warnings: list[str] = []
    if singing["on"]:
        errors += sung_errors(clip.get("sung"))
        if not clip.get("mouth"):
            errors.append("唱的镜，clip_en.mouth 要写嘴型怎么动")
        if shoot["face_start"] in FACELESS or shoot["mouth_start"] == HIDDEN:
            errors.append("唱的镜，首帧要看得见嘴")
        if shoot["eyes_start"] == "闭":
            errors.append("唱的镜，首帧就要睁着眼，不许从闭眼睁开")
        if px < IDENTITY_MIN_PX and not shoot["identity"]:
            errors.append(f"唱的镜，两眼相距只有 {px:.0f} 像素（{base_width(shot)} 宽），看不清嘴型")
    elif clip.get("sung") or clip.get("mouth"):
        errors.append("这一镜不唱，clip_en 的 sung 和 mouth 要写 null")
    verb = shot["action"]["verb"]
    if _EYES_OPEN_LATE.search(verb):
        errors.append(f"动作写了“{verb}”。首帧就要睁着眼，不许从闭眼睁开")
    if _EYES_LIFT.search(verb) and (singing["on"] or shoot["eyes_start"] == "看镜头"):
        errors.append(f"动作写了“{verb}”，首帧的眼睛却是“{shoot['eyes_start']}”。要看镜头唱，首帧就看着镜头，动作里别再抬眼")
    elif shoot["eyes_start"] in ("看下", "闭"):
        lift = _LOOKS_UP.search(verb) or _LOOKS_UP_EN.search(clip["action"]) or _LOOKS_UP_EN.search(clip["end"])
        if lift:
            text = f"动作写了“{lift[0]}”，首帧的眼睛却是“{shoot['eyes_start']}”。首帧没有的眼睛，后面是模型编的：首帧就看着镜头，或者一直不抬"
            (errors if singing["on"] or shoot["identity"] and shoot["frame"] in CLOSE else warnings).append(text)
    if shoot["zh"].get("mouth") and not clip.get("mouth"):
        errors.append("clip_en.mouth 没写，zh.mouth 也要写 null")
    return errors, warnings


def face_px(shot: Mapping[str, Any]) -> float | None:
    """Between her pupils when her face is largest, in a film 1920 wide; None when lens and distance are not there to say it."""
    cam = shot.get("camera")
    numbers = [cam.get(k) for k in ("distance_m", "lens_mm", "sensor_mm")] if isinstance(cam, Mapping) else [None]
    if any(type(x) not in (int, float) or x <= 0 for x in numbers):
        return None
    straight = pinhole_eye_px(distance_m=numbers[0], lens_mm=numbers[1], sensor_mm=numbers[2])
    if not isinstance(shoot := shot.get("shoot"), Mapping) or shoot.get("face_start") not in (*FACELESS, *SIDE_DEG):
        return straight
    return best_eye_px(shot, 1920)


def detect_hard_things(shot: Mapping[str, Any]) -> list[str]:
    """Identify coinciding hard factors (Section 6.3: 1 hard thing per shot)."""
    hard: list[str] = []

    action = shot.get("action") if isinstance(shot.get("action"), Mapping) else {}
    camera = shot.get("camera") if isinstance(shot.get("camera"), Mapping) else {}
    singing = shot.get("singing") if isinstance(shot.get("singing"), Mapping) else {}
    continuity = shot.get("continuity") if isinstance(shot.get("continuity"), Mapping) else {}
    props = shot.get("props") if isinstance(shot.get("props"), list) else []

    verb_text = f"{action.get('verb', '')} {camera.get('move', '')}".lower()
    cam_move = str(camera.get("move", "")).strip().lower()
    is_big_cam = cam_move not in ("", "锁定", "固定", "静止", "static", "locked", "locked off") and any(
        t in cam_move for t in ("快", "大", "环绕", "摇臂", "fast", "large", "arc", "crane", "whip")
    )
    if any(term in verb_text for term in BIG_MOTION_TERMS) or is_big_cam:
        hard.append("big_motion")

    if bool(singing.get("on")):
        hard.append("singing")

    size_str = str(camera.get("size", "")).strip().lower()
    px = face_px(shot) or 0.0
    if 0 < px < 80 or px < 100 and any(s in size_str for s in SMALL_FACE_SIZES):
        hard.append("small_face")

    order_str = str(continuity.get("order", "")).strip().lower()
    if order_str and not any(s in order_str for s in SINGLE_PERSON_TERMS):
        if any(m in order_str for m in MULTI_PERSON_TERMS) or re.search(r"[2-9]\s*人", order_str):
            hard.append("multi_person")

    active_props = [p for p in props if p not in (None, "", "无", "none")]
    if active_props:
        hard.append("prop_interaction")

    return hard


def _contains_ditto(text: str) -> str | None:
    cleaned = text.strip().lower()
    for pat in DITTO_PATTERNS:
        if pat in cleaned:
            return pat
    return None


def validate_shot_data(
    shot: Any,
    *,
    source_label: str = "shot.json",
    set_map: Mapping[str, Mapping[str, Any]] | None = None,
    look_ids: set[str] | None = None,
    templates_dir: Path = TEMPLATES_DIR,
    eye_height_m: float = EYE_HEIGHT_M,
) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def add_err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": f"[{source_label}] {msg}"})

    def add_warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": f"[{source_label}] {msg}"})

    if not isinstance(shot, dict):
        add_err("E_SCHEMA", "根节点必须是 JSON object")
        return {"ok": False, "source": source_label, "errors": errors, "warnings": warnings, "hard_things": []}
    shot = as_used(shot)

    # 1. Explicit check of all 10 required Section 6.3 groups
    for group_label, fields in SHOT_TEN_GROUPS:
        fields = [f for f in fields if not (is_cover(shot) and f in CLIP_GROUPS)]
        missing = [f for f in fields if f not in shot or shot[f] is None or (isinstance(shot[f], str) and not shot[f].strip())]
        if missing:
            add_err("E_SHOT_REQUIRED", f"分镜十项必填缺失（{group_label}）: {missing}")

    # 2. Pure-Python JSON Schema check
    for err in validate_against_schema(shot, shot_schema(shot, templates_dir)):
        add_err("E_SCHEMA", err)
    has_shoot = isinstance(shot.get("shoot"), dict) and not any(e["code"] == "E_SCHEMA" for e in errors)
    if has_shoot:
        shoot_errs, shoot_warns = shoot_rules(shot, eye_height_m)
        for msg in shoot_errs:
            add_err("E_SHOOT", msg)
        for msg in shoot_warns:
            add_warn("W_SHOOT", msg)

    # 3. Continuity 6 subfields: non-empty and NEVER "同上"
    cont = shot.get("continuity")
    if isinstance(cont, Mapping):
        for cf in CONTINUITY_FIELDS:
            raw_val = cont.get(cf)
            if not isinstance(raw_val, str) or not raw_val.strip():
                add_err("E_CONTINUITY", f"continuity.{cf} 不能为空")
                continue
            hit = _contains_ditto(raw_val)
            if hit is not None:
                add_err(
                    "E_CONTINUITY",
                    f"continuity.{cf}={raw_val!r} 严禁写 '{hit}'（F26：单镜推理无跨镜记忆，必须每镜写全）",
                )

    # 4. The clock
    t = shot.get("time")
    if isinstance(t, Mapping):
        for code, msg in clock_errors(t):
            add_err(code, msg)
        if t.get("gen_frames") == 39:
            add_warn("W_SMOKE_FRAMES", "gen_frames=39 仅用于冒烟预检，正式镜头建议 90 或 107 帧")
        elif t.get("gen_frames") in (124, 141, 192) and shot.get("recipe") in ("T1", "T2", "T2'", "T4"):
            add_warn("W_UNTESTED_SPLIT", f"gen_frames={t['gen_frames']} 在双采档位尚未经 V16 实测，可能触发自动分窗报错")

    # 5. 1-hard-thing-per-shot check. It is about what can go wrong while things move, so not about a cover.
    hard_things = detect_hard_things(shot)
    if len(hard_things) >= 2 and not is_cover(shot):
        add_err(
            "E_SHOT_OVERLOAD",
            f"违反'一镜只做一件难事'原则（6.3 / F3 / F14）：同时叠加 {len(hard_things)} 项高难因素 {hard_things}，请拆镜",
        )

    # 6. Singing & camera geometry check
    cam = shot.get("camera")
    singing = shot.get("singing")
    is_singing = isinstance(singing, Mapping) and bool(singing.get("on"))
    if is_singing and isinstance(singing, Mapping):
        if not singing.get("lyric_id"):
            add_err("E_SINGING", "singing.on=true 时必须填写 singing.lyric_id")

    px = face_px(shot)
    if px is not None and cam["lens_mm"] < 35 and (is_singing or px >= 80):
        add_warn("W_WIDE_LENS_FACE", f"近景/口型身份镜使用广角 lens_mm={cam['lens_mm']}mm 易导致鼻尖透视畸变（F23 建议 50–85mm）")

    # 7. Light ID parity with SET-xx & look ID parity
    set_id = shot.get("set")
    light_obj = shot.get("light")
    used_light_ids: list[str] = []
    if isinstance(light_obj, Mapping):
        for slot in ("key", "fill", "rim"):
            slot_val = light_obj.get(slot)
            if isinstance(slot_val, Mapping) and isinstance(slot_val.get("id"), str):
                used_light_ids.append(slot_val["id"])
        for prac in light_obj.get("practicals", ()) or ():
            if isinstance(prac, str):
                used_light_ids.append(prac)

    if set_map:
        target_set = None
        if isinstance(set_id, str) and set_id in set_map:
            target_set = set_map[set_id]
        elif len(set_map) == 1 and isinstance(set_id, str):
            only_id, only_set = next(iter(set_map.items()))
            if set_id != only_id:
                add_err("E_SET_ID_MISMATCH", f"shot.set={set_id!r} 与提供的舞台单 {only_id!r} 不一致")
            else:
                target_set = only_set
        elif isinstance(set_id, str):
            add_err("E_SET_NOT_FOUND", f"shot.set={set_id!r} 在舞台单集合 {sorted(set_map)} 中不存在")

        if target_set is not None:
            defined_lights = {
                str(l["id"])
                for l in target_set.get("lights", ())
                if isinstance(l, Mapping) and isinstance(l.get("id"), str)
            }
            unknown_lights = sorted({lid for lid in used_light_ids if lid not in defined_lights})
            if unknown_lights:
                add_err(
                    "E_LIGHT_ID_PARITY",
                    f"镜头引用了舞台单 {target_set.get('id')} 未定义的灯位编号: {unknown_lights}（已定义: {sorted(defined_lights)}）",
                )

    if look_ids is not None and isinstance(shot.get("look"), str):
        if shot["look"] not in look_ids:
            add_err("E_LOOK_NOT_FOUND", f"shot.look={shot['look']!r} 不在造型单集合 {sorted(look_ids)} 中")

    return {
        "ok": len(errors) == 0,
        "source": source_label,
        "shot_id": shot.get("id"),
        "hard_things": hard_things,
        "used_light_ids": used_light_ids,
        "errors": errors,
        "warnings": warnings,
    }


def validate_set_data(
    set_obj: Any,
    *,
    source_label: str = "set.json",
    templates_dir: Path = TEMPLATES_DIR,
) -> dict[str, Any]:
    schema = load_schema("set", templates_dir)
    errs = [{"code": "E_SCHEMA", "message": f"[{source_label}] {e}"} for e in validate_against_schema(set_obj, schema)]
    light_ids: list[str] = []
    if isinstance(set_obj, Mapping) and isinstance(set_obj.get("lights"), list):
        seen: set[str] = set()
        for l in set_obj["lights"]:
            if isinstance(l, Mapping) and isinstance(l.get("id"), str):
                lid = l["id"]
                if lid in seen:
                    errs.append({"code": "E_DUP_LIGHT_ID", "message": f"[{source_label}] 重复的灯具 ID: {lid!r}"})
                seen.add(lid)
                light_ids.append(lid)
    return {
        "ok": len(errs) == 0,
        "source": source_label,
        "set_id": set_obj.get("id") if isinstance(set_obj, Mapping) else None,
        "light_ids": light_ids,
        "errors": errs,
        "warnings": [],
    }


_V7_LOOK_STRUCTURAL_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "used_in",
        "garment",
        "fabric",
        "structure",
        "color",
        "legs_and_shoes",
        "hair",
        "makeup",
        "nails",
        "fixed_jewelry",
        "forbidden",
        "reference_roles",
        "approved",
    }
)

_LEGACY_ENGINE_LOOK_KEYS: frozenset[str] = frozenset(
    {
        "prompt",
        "reference",
        "additional_references",
        "atlas",
        "weight",
        "steps",
        "width",
        "height",
        "seed",
        "vae",
        "cfg",
        "cfg_scale",
        "negative_prompt",
        "sampler",
    }
)


def _is_legacy_engine_looks_map(look_obj: Any) -> bool:
    """Detect pre-v7.0 `sd-cli` engine-parameter `looks.json` maps (e.g. DEMO-R1, DEMO-R2, Look-R3-07)."""
    if not isinstance(look_obj, dict) or not look_obj:
        return False
    if any(k in _V7_LOOK_STRUCTURAL_KEYS or str(k).startswith("LOOK-") for k in look_obj):
        return False
    for entry in look_obj.values():
        if not isinstance(entry, dict) or not entry:
            return False
        ekeys = set(entry.keys())
        if ekeys & _V7_LOOK_STRUCTURAL_KEYS:
            return False
        if not ({"prompt", "reference"} <= ekeys and {"width", "height"} <= ekeys):
            return False
        if not (ekeys <= _LEGACY_ENGINE_LOOK_KEYS):
            return False
    return True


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


LAYOUT = {"sheets": "shots", "looks": "looks", "stage": "stage", "refs": "refs.json"}


def layout(project_dir: str | os.PathLike[str]) -> dict[str, Path]:
    """Where this project keeps its sheets; `flow.json` may move them with its `layout` key."""
    root = Path(project_dir).resolve()
    flow = root / "flow.json"
    said = read_json(flow) if flow.is_file() else {}
    moved = (said.get("layout") or {}) if isinstance(said, dict) else None
    if not isinstance(moved, dict):
        raise ValueError(f"flow.json 写错了，layout 要写成一组名字和位置：{flow}")
    out: dict[str, Path] = {}
    for key, value in {**LAYOUT, **moved}.items():
        if key not in LAYOUT or not isinstance(value, str) or not (path := (root / value).resolve()).is_relative_to(root):
            raise ValueError(f"flow.json 的 layout.{key} 写错了：{value}")
        out[key] = path
    return out


def locate(text: str | os.PathLike[str], project_dir: str | os.PathLike[str]) -> Path:
    """The file, or the row of pictures (####), that one of the film's lists names: looked for in the film's folder, then in <LMV>.

    Every list goes through here. When each tool had its own idea, a path that one had written was not there for the next."""
    path = Path(str(text).strip())
    if path == Path():
        raise ValueError("文件的路径是空的")
    for spot in (Path(project_dir) / path, ROOT / path):  # a whole path stays as it is
        if spot.is_file() or re.search(r"##|%\d*d", spot.name) and spot.parent.is_dir():
            return spot
    raise FileNotFoundError(f"找不到 {path.as_posix()}。项目文件夹 {project_dir} 里没有，{ROOT} 里也没有。路径从这两处的一处写起，或者写全")


def shot_folders(sheets_dir: Path) -> tuple[list[str], list[str]]:
    """(good ids, every other folder that holds a shot.json). A copy kept inside a good folder is that shot's own business."""
    good, stray = set(), set()
    for file in sheets_dir.rglob("shot.json"):
        parts = file.parent.relative_to(sheets_dir).parts
        if parts and SHOT_ID.fullmatch(parts[0]):
            good |= {parts[0]} if len(parts) == 1 else set()
        else:
            stray.add("/".join(parts) or ".")
    return sorted(good), sorted(stray)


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
    try:
        import lmv  # type: ignore[import-not-found]

        if hasattr(lmv, "resolve_project_dir"):
            resolved = Path(lmv.resolve_project_dir(norm_raw)).resolve()
            return _validate_resolved_project_dir(raw, resolved)
    except ValueError:
        raise
    except Exception:
        pass

    cand = Path(norm_raw)
    if cand.is_absolute():
        resolved = cand.resolve()
    elif (ROOT / cand).is_dir() or "/" in norm_raw or "\\" in norm_raw:
        resolved = (ROOT / cand).resolve()
    else:
        resolved = (ROOT / "projects" / norm_raw).resolve()
    return _validate_resolved_project_dir(raw, resolved)


def validate_look_data(
    look_obj: Any,
    *,
    source_label: str = "look.json",
    templates_dir: Path = TEMPLATES_DIR,
) -> dict[str, Any]:
    """Validate either a single `LOOK-xx` dict or a `looks.json` collection (list or dict of LOOKs)."""
    if _is_legacy_engine_looks_map(look_obj):
        legacy_ids = [str(k) for k in look_obj.keys()]
        return {
            "ok": True,
            "source": source_label,
            "look_ids": legacy_ids,
            "legacy_looks_format": True,
            "errors": [],
            "warnings": [
                {
                    "code": "legacy_looks_format",
                    "message": (
                        f"[{source_label}] legacy_looks_format: 检测到旧版生图引擎参数表格式 ({legacy_ids})，"
                        "缺少 v7.0 LOOK-xx 造型单结构字段 (garment/fabric/structure)；"
                        "保留历史任务兼容，新分镜造型请按 templates/look.json 补齐 v7.0 造型单"
                    ),
                }
            ],
        }

    schema = load_schema("look", templates_dir)
    errors: list[dict[str, str]] = []
    look_ids: list[str] = []

    items: list[tuple[str, Any]] = []
    if isinstance(look_obj, list):
        items = [(f"{source_label}[{i}]", x) for i, x in enumerate(look_obj)]
    elif isinstance(look_obj, dict) and ("id" in look_obj or "garment" in look_obj or "fabric" in look_obj or "structure" in look_obj):
        items = [(source_label, look_obj)]
    elif isinstance(look_obj, dict) and look_obj and all(isinstance(v, dict) for v in look_obj.values()):
        for k, v in look_obj.items():
            items.append((f"{source_label}:{k}", v))
    else:
        items = [(source_label, look_obj)]

    for label, entry in items:
        wrong = validate_against_schema(entry, schema)
        errors += [{"code": "E_SCHEMA", "message": f"[{label}] {e}"} for e in wrong]
        if not wrong and "en" in entry:
            zh = entry.get("zh")
            found = [e for key, text in entry["en"].items() for e in gloss_errors(f"zh.{key}", text, zh[key])] if zh else ["有 en 就要有 zh 组：garment hair makeup jewelry 各一段中文，说同一件事"]
            errors += [{"code": "E_GLOSS", "message": f"[{label}] {e}"} for e in found]
        if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
            look_ids.append(entry["id"])

    return {
        "ok": len(errors) == 0,
        "source": source_label,
        "look_ids": look_ids,
        "errors": errors,
        "warnings": [],
    }


def validate_light_cues_data(
    cues_obj: Any,
    *,
    source_label: str = "light-cues.json",
    set_map: Mapping[str, Mapping[str, Any]] | None = None,
    templates_dir: Path = TEMPLATES_DIR,
) -> dict[str, Any]:
    schema = load_schema("light-cues", templates_dir)
    errors = [{"code": "E_SCHEMA", "message": f"[{source_label}] {e}"} for e in validate_against_schema(cues_obj, schema)]
    warnings: list[dict[str, str]] = []

    defined_lights: set[str] = set()
    if set_map:
        for s in set_map.values():
            for l in s.get("lights", ()) or ():
                if isinstance(l, Mapping) and isinstance(l.get("id"), str):
                    defined_lights.add(l["id"])

    if isinstance(cues_obj, list):
        prev_frame = -1
        flash_frames: list[int] = []
        for idx, cue in enumerate(cues_obj):
            if not isinstance(cue, Mapping):
                continue
            fr = cue.get("frame")
            if isinstance(fr, int):
                if fr < prev_frame:
                    errors.append(
                        {
                            "code": "E_CUE_ORDER",
                            "message": f"[{source_label}][{idx}] cue frame={fr} 非单调递增 (< {prev_frame})",
                        }
                    )
                prev_frame = fr
                if cue.get("flash") is True:
                    flash_frames.append(fr)
            cues_dict = cue.get("cues")
            if defined_lights and isinstance(cues_dict, Mapping):
                unknown = sorted(k for k in cues_dict if k not in defined_lights)
                if unknown:
                    errors.append(
                        {
                            "code": "E_LIGHT_ID_PARITY",
                            "message": f"[{source_label}][{idx}] cue 引用了舞台单未定义的灯位编号: {unknown}",
                        }
                    )
        # Rolling 24-frame (1s) flash count check on light-cues!
        for f0 in flash_frames:
            in_1s = [f for f in flash_frames if f0 <= f < f0 + 24]
            if len(in_1s) > 2:
                errors.append(
                    {
                        "code": "E_FLASH",
                        "message": f"[{source_label}] 1 秒（24 帧）窗口 [{f0}, {f0 + 24}) 内包含 {len(in_1s)} 次闪光 (> 2 次硬门禁)",
                    }
                )
                break

    return {
        "ok": len(errors) == 0,
        "source": source_label,
        "errors": errors,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="shots.py",
        description="分镜、造型单、舞台单与灯光 Cue 纯 Python Schema 与一致性校验器",
    )
    ap.add_argument("--shot", action="append", default=[], help="shot.json 文件或包含 shot.json 的目录（可多次传入）")
    ap.add_argument("--look", "--looks", dest="looks", action="append", default=[], help="look.json 或 looks.json 路径")
    ap.add_argument("--set", dest="sets", action="append", default=[], help="SET-xx / set.json 舞台单路径")
    ap.add_argument("--light-cues", action="append", default=[], help="light-cues.json 路径")
    ap.add_argument("--project", default="", help="扫描并联合校验整个项目（位置按 flow.json 的 layout，没有就是 shots/、looks/、stage/）")
    ap.add_argument("--schema", default="", help="通用模式：指定任意 *.schema.json")
    ap.add_argument("--data", default="", help="通用模式：配合 --schema 校验的 JSON 数据文件")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON 报告")
    ap.add_argument("paths", nargs="*", help="自动按文件名/结构识别的 JSON 文件路径")
    return ap


def _classify_path(p: Path, obj: Any) -> str:
    name = p.name.lower()
    if "light-cue" in name or isinstance(obj, list):
        return "light_cues"
    if name.startswith("set") or (isinstance(obj, dict) and str(obj.get("id", "")).startswith("SET-")):
        return "set"
    if name.startswith("look") or (isinstance(obj, dict) and (str(obj.get("id", "")).startswith("LOOK-") or "garment" in obj)):
        return "look"
    return "shot"


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(ROOT))
    ap = build_parser()
    args = ap.parse_args(list(argv) if argv is not None else None)

    shot_files: list[Path] = []
    look_files: list[Path] = []
    set_files: list[Path] = []
    cue_files: list[Path] = []
    misnamed: list[dict[str, str]] = []

    try:
        if args.schema or args.data:
            if not (args.schema and args.data):
                raise ValueError("--schema 与 --data 必须成对提供")
            schema = load_schema(args.schema)
            data = read_json(args.data)
            errs = validate_against_schema(data, schema)
            rep = {"ok": len(errs) == 0, "schema": args.schema, "data": args.data, "errors": errs}
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                if rep["ok"]:
                    print(f"[shots PASS] {args.data} 通过 {Path(args.schema).name} 校验")
                else:
                    for e in errs:
                        print(f"[shots FAIL] {e}", file=sys.stderr)
            return 0 if rep["ok"] else 2

        if args.project:
            pdir = _resolve_project_dir(args.project)
            if not pdir.is_dir():
                raise FileNotFoundError(f"项目目录不存在: {pdir}")
            places = layout(pdir)
            good, stray = shot_folders(places["sheets"])
            shot_files.extend(places["sheets"] / name / "shot.json" for name in good)
            misnamed = [{"code": "E_SHOT_ID", "message": f"[{places['sheets'] / name}] 文件夹的名字不是镜号，里面的单子不会用到。{SHOT_ID_ZH}"} for name in stray]
            if (pdir / "looks.json").is_file():
                look_files.append(pdir / "looks.json")
            if places["looks"].is_dir():
                look_files.extend(sorted(places["looks"].glob("*.json")))
            if places["stage"].is_dir():
                for sp in sorted(places["stage"].glob("*.json")):
                    if "light-cue" in sp.name.lower():
                        cue_files.append(sp)
                    else:
                        set_files.append(sp)

        for raw_s in args.shot:
            sp = Path(raw_s)
            if sp.is_dir():
                found = sorted(sp.rglob("shot.json"))
                if not found:
                    found = sorted(sp.glob("*.json"))
                shot_files.extend(found)
            else:
                shot_files.append(sp)

        look_files.extend(Path(x) for x in args.looks)
        set_files.extend(Path(x) for x in args.sets)
        cue_files.extend(Path(x) for x in args.light_cues)

        for raw_p in args.paths:
            pp = Path(raw_p)
            obj = read_json(pp)
            kind = _classify_path(pp, obj)
            if kind == "set":
                set_files.append(pp)
            elif kind == "look":
                look_files.append(pp)
            elif kind == "light_cues":
                cue_files.append(pp)
            else:
                shot_files.append(pp)

        if not (shot_files or look_files or set_files or cue_files):
            raise ValueError("未提供任何待校验文件（请传入 --shot / --look / --set / --light-cues / --project）")

        results: list[dict[str, Any]] = [{"ok": False, "source": args.project, "errors": misnamed, "warnings": []}] if misnamed else []
        set_map: dict[str, Mapping[str, Any]] = {}
        look_ids: set[str] = set()
        looks: dict[str, Mapping[str, Any]] = {}

        for sf in set_files:
            sobj = read_json(sf)
            r = validate_set_data(sobj, source_label=str(sf))
            results.append(r)
            if isinstance(sobj, Mapping) and isinstance(sobj.get("id"), str):
                set_map[sobj["id"]] = sobj

        for lf in look_files:
            lobj = read_json(lf)
            r = validate_look_data(lobj, source_label=str(lf))
            results.append(r)
            look_ids.update(r["look_ids"])
            if isinstance(lobj, Mapping) and isinstance(lobj.get("id"), str):
                looks[lobj["id"]] = lobj

        for cf in cue_files:
            cobj = read_json(cf)
            r = validate_light_cues_data(cobj, source_label=str(cf), set_map=set_map or None)
            results.append(r)

        for shf in shot_files:
            shobj = read_json(shf)
            wears, stands = (shobj.get(k) if isinstance(shobj, Mapping) else None for k in ("look", "set"))
            r = validate_shot_data(
                shobj,
                source_label=str(shf),
                set_map=set_map or None,
                look_ids=look_ids if look_files else None,
                eye_height_m=eye_height(looks.get(str(wears)), set_map.get(str(stands))),
            )
            if args.project and shf.parent.name != r.get("shot_id"):
                r["errors"].append({"code": "E_SHOT_ID", "message": f"[{shf}] 文件夹叫 {shf.parent.name}，单子里写的是 {r.get('shot_id')}"})
            results.append(r)

        all_errors = [e for r in results for e in r["errors"]]
        all_warnings = [w for r in results for w in r["warnings"]]
        ok = len(all_errors) == 0

        summary = {
            "ok": ok,
            "checked_count": len(results),
            "error_count": len(all_errors),
            "warning_count": len(all_warnings),
            "errors": all_errors,
            "warnings": all_warnings,
            "results": results,
        }
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            status_word = "PASS" if ok else "FAIL"
            print(
                f"[shots {status_word}] 校验 {len(results)} 份设计单，"
                f"错误 {len(all_errors)} 项，警告 {len(all_warnings)} 项"
            )
            for w in all_warnings:
                print(f"  [WARN {w['code']}] {w['message']}")
            for e in all_errors:
                print(f"  [ERR  {e['code']}] {e['message']}", file=sys.stderr)
        return 0 if ok else 2

    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[shots 错误] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
