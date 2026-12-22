"""LMV 7.0 Storyboard & Design Sheet Validator (`shot.json`, `looks.json`, `SET-xx`, `light-cues.json`).

Includes a pure-Python JSON Schema Draft 2020-12 subset validator (zero external `jsonschema`
dependency) covering all schemas in `system\\skills\\live-action-mv\\templates\\*.schema.json`,
plus domain invariants from Chapter 6 (10 mandatory shot sections, 6 non-ditto continuity fields,
1-hard-thing-per-shot decomposition, `17k+5` dual-clock sample arithmetic, pinhole IPD geometry,
and `SET-xx` / `light-cues.json` light-ID parity).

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


def read_json(path: str | os.PathLike[str]) -> Any:
    p = Path(path)
    raw = p.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return json.loads(raw.decode("utf-8"))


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
            if re.search(pat, instance) is None:
                errors.append(f"{path}: 字符串 {instance!r} 不匹配正则 {pat!r}")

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
        for req_key in schema.get("required", ()):
            if req_key not in instance:
                errors.append(f"{path}: 缺少必填字段 {req_key!r}")
        props = schema.get("properties", {})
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
    eye_exp = camera.get("eye_px_expected")
    is_small_eye = isinstance(eye_exp, (int, float)) and not isinstance(eye_exp, bool) and float(eye_exp) < 80.0
    is_wide_size = any(s in size_str for s in SMALL_FACE_SIZES) and not (
        isinstance(eye_exp, (int, float)) and float(eye_exp) >= 100.0
    )
    if is_small_eye or is_wide_size:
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

    # 1. Explicit check of all 10 required Section 6.3 groups
    for group_label, fields in SHOT_TEN_GROUPS:
        missing = [f for f in fields if f not in shot or shot[f] is None or (isinstance(shot[f], str) and not shot[f].strip())]
        if missing:
            add_err("E_SHOT_REQUIRED", f"分镜十项必填缺失（{group_label}）: {missing}")

    # 2. Pure-Python JSON Schema check
    schema = load_schema("shot", templates_dir)
    for err in validate_against_schema(shot, schema):
        # Check if gen_frames failed schema range so we also emit exact 17k+5 guidance below
        add_err("E_SCHEMA", err)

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

    # 4. Exact 17k+5 frame & dual-clock sample math
    t = shot.get("time")
    if isinstance(t, Mapping):
        gen_frames = t.get("gen_frames")
        head = t.get("head")
        edit_frames = t.get("edit_frames")
        tail = t.get("tail")
        edit_in_sample = t.get("edit_in_sample")
        edit_out_sample = t.get("edit_out_sample")
        drive_start_sample = t.get("drive_start_sample")
        edit_in_frame = t.get("edit_in_frame")

        if isinstance(gen_frames, int) and not isinstance(gen_frames, bool):
            if not is_valid_17k_plus_5(gen_frames):
                rounded = next_valid_17k_plus_5(gen_frames)
                cap_note = f"（超出单镜上限 226，需拆镜或走 T6 长镜）" if rounded > 226 else f"（须显式改为向上取整合法帧数 {rounded}）"
                add_err(
                    "E_FRAME_INVALID",
                    f"time.gen_frames={gen_frames} 不满足 17k+5 (39..226)；禁止静默改数{cap_note}",
                )
            elif gen_frames == 39:
                add_warn("W_SMOKE_FRAMES", "gen_frames=39 仅用于冒烟预检，正式镜头建议 90 或 107 帧")
            elif gen_frames in (124, 141, 192) and shot.get("recipe") in ("T1", "T2", "T2'", "T4"):
                add_warn("W_UNTESTED_SPLIT", f"gen_frames={gen_frames} 在双采档位尚未经 V16 实测，可能触发自动分窗报错")

        if all(isinstance(v, int) and not isinstance(v, bool) for v in (head, edit_frames, tail, gen_frames)):
            if head + edit_frames + tail != gen_frames:
                expected_gen = next_valid_17k_plus_5(head + edit_frames + tail)
                add_err(
                    "E_FRAME_INVALID",
                    f"把手与剪辑帧数不闭合: head({head}) + edit_frames({edit_frames}) + tail({tail}) = "
                    f"{head + edit_frames + tail} != gen_frames({gen_frames})；最近合法 17k+5 为 {expected_gen}",
                )

        if all(isinstance(v, int) and not isinstance(v, bool) for v in (edit_in_sample, head, drive_start_sample)):
            expected_drive = edit_in_sample - head * 2000
            if drive_start_sample != expected_drive:
                add_err(
                    "E_CLOCK_MISMATCH",
                    f"drive_start_sample={drive_start_sample} != edit_in_sample({edit_in_sample}) - head({head})*2000 ({expected_drive})",
                )

        if all(isinstance(v, int) and not isinstance(v, bool) for v in (edit_in_sample, edit_out_sample, edit_frames)):
            if edit_out_sample - edit_in_sample != edit_frames * 2000:
                add_err(
                    "E_CLOCK_MISMATCH",
                    f"edit_out_sample({edit_out_sample}) - edit_in_sample({edit_in_sample}) = "
                    f"{edit_out_sample - edit_in_sample} != edit_frames({edit_frames}) * 2000 ({edit_frames * 2000})",
                )

        if all(isinstance(v, int) and not isinstance(v, bool) for v in (edit_in_frame, edit_in_sample)):
            if edit_in_frame * 2000 != edit_in_sample:
                add_warn(
                    "W_CLOCK_PHASE",
                    f"edit_in_frame({edit_in_frame}) * 2000 != edit_in_sample({edit_in_sample})",
                )

    # 5. 1-hard-thing-per-shot check
    hard_things = detect_hard_things(shot)
    if len(hard_things) >= 2:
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

    pinhole_px: float | None = None
    if isinstance(cam, Mapping):
        dist = cam.get("distance_m")
        lens = cam.get("lens_mm")
        sensor = cam.get("sensor_mm")
        eye_exp = cam.get("eye_px_expected")
        if all(isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) > 0 for x in (dist, lens, sensor)):
            pinhole_px = round(pinhole_eye_px(distance_m=float(dist), lens_mm=float(lens), sensor_mm=float(sensor)), 2)
            if isinstance(eye_exp, (int, float)) and not isinstance(eye_exp, bool) and float(eye_exp) > 0:
                rel_diff = abs(float(eye_exp) - pinhole_px) / max(pinhole_px, 1e-6)
                if rel_diff > 0.25:
                    add_err(
                        "E_CAMERA_GEOM",
                        f"摄影几何不一致：eye_px_expected={eye_exp} 与 63mm 瞳距针孔投影值 {pinhole_px} px 偏差 {rel_diff * 100:.1f}% (> 25%)",
                    )
                elif rel_diff > 0.15:
                    add_warn(
                        "W_CAMERA_GEOM",
                        f"eye_px_expected={eye_exp} 与针孔投影值 {pinhole_px} px 偏差 {rel_diff * 100:.1f}%",
                    )
            if float(lens) < 35.0 and (is_singing or (isinstance(eye_exp, (int, float)) and float(eye_exp) >= 80.0)):
                add_warn(
                    "W_WIDE_LENS_FACE",
                    f"近景/口型身份镜使用广角 lens_mm={lens}mm 易导致鼻尖透视畸变（F23 建议 50–85mm）",
                )
        if is_singing and isinstance(eye_exp, (int, float)) and float(eye_exp) < 80.0:
            add_err(
                "E_SMALL_FACE",
                f"口型镜头 camera.eye_px_expected={eye_exp} < 80 px 硬线（6.6 / F14）",
            )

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
        "pinhole_eye_px": pinhole_px,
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
    if re.match(r"^[cCeEfF]:", norm_raw):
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
        for e in validate_against_schema(entry, schema):
            errors.append({"code": "E_SCHEMA", "message": f"[{label}] {e}"})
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
        description="LMV 7.0 分镜、造型单、舞台单与灯光 Cue 纯 Python Schema 与一致性校验器",
    )
    ap.add_argument("--shot", action="append", default=[], help="shot.json 文件或包含 shot.json 的目录（可多次传入）")
    ap.add_argument("--look", "--looks", dest="looks", action="append", default=[], help="look.json 或 looks.json 路径")
    ap.add_argument("--set", dest="sets", action="append", default=[], help="SET-xx / set.json 舞台单路径")
    ap.add_argument("--light-cues", action="append", default=[], help="light-cues.json 路径")
    ap.add_argument("--project", default="", help="扫描并联合校验整个项目目录（shots/、looks.json、stage/）")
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
            if (pdir / "shots").is_dir():
                shot_files.extend(sorted((pdir / "shots").rglob("shot.json")))
            if (pdir / "looks.json").is_file():
                look_files.append(pdir / "looks.json")
            if (pdir / "looks").is_dir():
                look_files.extend(sorted((pdir / "looks").glob("*.json")))
            if (pdir / "stage").is_dir():
                for sp in sorted((pdir / "stage").glob("*.json")):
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

        results: list[dict[str, Any]] = []
        set_map: dict[str, Mapping[str, Any]] = {}
        look_ids: set[str] = set()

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

        for cf in cue_files:
            cobj = read_json(cf)
            r = validate_light_cues_data(cobj, source_label=str(cf), set_map=set_map or None)
            results.append(r)

        for shf in shot_files:
            shobj = read_json(shf)
            r = validate_shot_data(
                shobj,
                source_label=str(shf),
                set_map=set_map or None,
                look_ids=look_ids if look_files else None,
            )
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
