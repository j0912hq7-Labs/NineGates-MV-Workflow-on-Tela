"""LMV Failure Library Manager (`failures.jsonl`).

Appends validated failure records with auto-incremented `F<N>` IDs, marks stale records
as `'待复核'` on engine/model upgrades, and queries top-K relevant historical lessons
by fault code, category, and keywords for `lint.py`.

Stdlib only, Windows Python 3.12+, UTF-8 no BOM, strict LF (`\\n`).
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import datetime
import fnmatch
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Sequence

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import job_proc
import state_db
import words

_TMP_ENV = job_proc.temp_env(ROOT)
os.environ.update(_TMP_ENV)

DEFAULT_FAILURES_PATH = ROOT / "system" / "skills" / "live-action-mv" / "data" / "failures.jsonl"

# Canonical Section 16.5 & pre-GPU linter fault codes
KNOWN_FAULT_CODES: tuple[str, ...] = (
    "E_FACE_COUNT",
    "E_SMALL_FACE",
    "E_ID_DRIFT",
    "E_LIMB",
    "E_POSE_TWIST",
    "E_WARDROBE",
    "E_JEWELRY",
    "E_OIL",
    "E_GRID",
    "E_REF_COUNT",
    "E_TONE",
    "E_STATIC",
    "E_LIP_WRONG_LINE",
    "E_LIP_FROZEN",
    "E_LIP_NO_SEAL",
    "E_CONTINUITY",
    "E_SCALE",
    "E_TEXT",
    "E_COMP_EDGE",
    "E_EDIT_SEAM",
    "E_PROCESS",
    "E_TOOL",
    "E_FRAME_INVALID",
    "E_SIZE_INVALID",
    "E_COMPAT",
    "E_PROMPT",
    "E_LICENSE",
    "E_CAMERA_GEOM",
    "E_FLASH",
    "E_SHOT_OVERLOAD",
    "新",
    "NEW",
)

CODE_TO_CATEGORY: dict[str, str] = {
    "E_STATIC": "动作和画面",
    "E_TONE": "动作和画面",
    "E_TEXT": "动作和画面",
    "E_SCALE": "动作和画面",
    "E_FLASH": "动作和画面",
    "E_LIP_WRONG_LINE": "口型、音频、测量",
    "E_LIP_FROZEN": "口型、音频、测量",
    "E_LIP_NO_SEAL": "口型、音频、测量",
    "E_FACE_COUNT": "身份、姿态、手、配饰",
    "E_SMALL_FACE": "身份、姿态、手、配饰",
    "E_ID_DRIFT": "身份、姿态、手、配饰",
    "E_LIMB": "身份、姿态、手、配饰",
    "E_POSE_TWIST": "身份、姿态、手、配饰",
    "E_WARDROBE": "身份、姿态、手、配饰",
    "E_JEWELRY": "身份、姿态、手、配饰",
    "E_CAMERA_GEOM": "身份、姿态、手、配饰",
    "E_OIL": "上一轮出图和工具",
    "E_GRID": "上一轮出图和工具",
    "E_REF_COUNT": "上一轮出图和工具",
    "E_COMP_EDGE": "上一轮出图和工具",
    "E_TOOL": "上一轮出图和工具",
    "E_FRAME_INVALID": "上一轮出图和工具",
    "E_SIZE_INVALID": "上一轮出图和工具",
    "E_COMPAT": "上一轮出图和工具",
    "E_PROMPT": "流程",
    "E_LICENSE": "流程",
    "E_PROCESS": "流程",
    "E_CONTINUITY": "身份、姿态、手、配饰",
    "E_SHOT_OVERLOAD": "动作和画面",
    "E_EDIT_SEAM": "剪辑和思路",
    "新": "上一轮出图和工具",
    "NEW": "上一轮出图和工具",
}

# Maps extended linter/gate sub-codes to related canonical failure codes & iconic F-IDs
RELATED_CODES: dict[str, tuple[str, ...]] = {
    "E_FRAME_INVALID": ("E_TOOL", "E_PROCESS"),
    "E_SIZE_INVALID": ("E_TOOL", "E_GRID"),
    "E_COMPAT": ("E_TOOL", "E_PROCESS"),
    "E_PROMPT": ("E_TEXT", "E_STATIC", "E_POSE_TWIST", "E_PROCESS"),
    "E_LICENSE": ("E_PROCESS",),
    "E_CAMERA_GEOM": ("E_ID_DRIFT", "E_SMALL_FACE"),
    "E_SHOT_OVERLOAD": ("E_STATIC", "E_SMALL_FACE"),
    "E_REF_COUNT": ("E_LIMB", "E_FACE_COUNT", "E_PROCESS"),
    "E_THREE_REF_MIX": ("E_LIMB", "E_ID_DRIFT"),
    "E_FLASH": ("E_TONE", "E_PROCESS"),
}

PREFERRED_FIDS_BY_CODE: dict[str, tuple[str, ...]] = {
    "E_POSE_TWIST": ("F16",),
    "E_REF_COUNT": ("F36", "F39", "F47"),
    "E_THREE_REF_MIX": ("F36", "F39", "F15"),
    "E_CAMERA_GEOM": ("F23", "F14"),
    "E_SHOT_OVERLOAD": ("F3", "F14"),
    "E_CONTINUITY": ("F26", "F22", "F4"),
    "E_LIP_WRONG_LINE": ("F9", "F10"),
    "E_LIP_FROZEN": ("F9", "F11"),
    "E_TONE": ("F44", "F7"),
    "E_GRID": ("F46",),
    "E_OIL": ("F48",),
    "E_TEXT": ("F8", "F31"),
    "E_STATIC": ("F1", "F2", "F6"),
    "E_LIMB": ("F17", "F38", "F21"),
    "E_JEWELRY": ("F18",),
    "E_COMP_EDGE": ("F45",),
    "E_EDIT_SEAM": ("F29", "F30"),
    "E_COMPAT": ("F40", "F46"),
}

NOT_SAID = "没看过"


def spoken(rec: dict[str, Any]) -> str:
    """The user's own words behind a record, or ''. The oldest records hold a remark of ours in that place."""
    quote = str(rec.get("owner_quote") or "").strip()
    return "" if quote == NOT_SAID or quote.startswith("历史复盘记录") else quote


def labelled(rec: dict[str, Any]) -> dict[str, Any]:
    """A record as others may read it: with who said it. How to work with the user is proven by his words and by nothing else."""
    said = spoken(rec)
    return {
        **rec,
        "cause_verified": bool(rec.get("cause_verified") and (said or rec.get("category") != "流程")),
        "origin": f"用户原话：“{said}”" if said else "AI 自己记的，没有用户原话",
    }


REQUIRED_RECORD_FIELDS: tuple[str, ...] = (
    "id",
    "date",
    "shot",
    "job",
    "engine_version",
    "model_sha256",
    "code",
    "symptom",
    "cause",
    "cause_verified",
    "action",
    "outcome",
    "evidence_path",
    "owner_quote",
    "status",
    "category",
)

_FID_RE = re.compile(r"^F(\d+)$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

PROTECTED_WRITE_TOPDIRS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    *site_policy.PREFIX_GLOBS,
    ".planning",
    "archive",
    "assets",
    *site_policy.SUBSTRING_GLOBS,
)


def _extract_drive_letter(raw_path: str | os.PathLike[str]) -> str:
    s = str(raw_path).strip()
    if s.startswith("\\\\?\\"):
        s = s[4:]
    m = re.match(r"^([A-Za-z]):", s)
    if m:
        return m.group(1).upper()
    try:
        drv = Path(s).resolve().drive
        if drv and drv[0].isalpha():
            return drv[0].upper()
    except OSError:
        pass
    return ""


def _assert_safe_read_file(target: Path) -> None:
    drv = _extract_drive_letter(target)
    if drv in ("E", "F"):
        raise ValueError(f"硬规则 19 拦截：禁止访问 {drv} 盘路径 ({str(target)!r})")


def _assert_safe_write_file(target: Path) -> Path:
    """Enforce Hard Rule 19 & P-class read-only protection on `--file` writes."""
    raw_s = str(target).strip()
    if not raw_s:
        raise ValueError("--file 路径不能为空")
    drv_raw = _extract_drive_letter(raw_s)
    if drv_raw in site_policy.DRIVE_LETTERS:
        raise ValueError(f"硬规则 19 写保护拦截：禁止写入 {drv_raw} 盘路径 ({raw_s!r})")

    resolved = target.resolve()
    drv = _extract_drive_letter(resolved)
    if drv != site_policy.WORKSPACE_LETTER:
        raise ValueError(f"硬规则 19 写保护拦截：失败库仅允许写入 <LMV> 工作区，拒绝 {drv or '?'} 盘 ({raw_s!r})")

    root_res = ROOT.resolve()
    if not resolved.is_relative_to(root_res):
        raise ValueError(f"写保护拦截：禁止在 <LMV> 工作区外写入失败库文件 ({str(resolved)!r})")

    if resolved.suffix.lower() != ".jsonl":
        raise ValueError(f"写保护拦截：失败库写入目标必须为 .jsonl 文件 ({str(resolved)!r})")

    # Explicitly allow the canonical failure library path
    if resolved == DEFAULT_FAILURES_PATH.resolve():
        return resolved

    rel_parts = resolved.relative_to(root_res).parts
    if not rel_parts:
        raise ValueError(f"非法写入路径: {resolved}")

    top = rel_parts[0]
    for pat in PROTECTED_WRITE_TOPDIRS:
        if fnmatch.fnmatchcase(top, pat) or fnmatch.fnmatchcase(top.lower(), pat.lower()):
            raise ValueError(f"P 级只读资产保护拦截：禁止写入受保护目录 {top!r} ({str(resolved)!r})")
    for part in rel_parts:
        for pat in site_policy.SUBSTRING_GLOBS:
            if fnmatch.fnmatchcase(part, pat) or fnmatch.fnmatchcase(part.lower(), pat.lower()):
                raise ValueError(f"P 级只读资产保护拦截：禁止写入受保护路径 ({str(resolved)!r})")

    if top.lower() == "system":
        raise ValueError(
            f"系统目录写保护拦截：system\\ 下仅允许写入默认失败库 {DEFAULT_FAILURES_PATH}，拒绝 {str(resolved)!r}"
        )

    return resolved


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("1", "true", "yes", "y", "on", "证实", "已证实", "verified"):
        return True
    if s in ("0", "false", "no", "n", "off", "猜测", "猜的", "unverified", ""):
        return False
    raise ValueError(f"无法解析布尔值 --verified={raw!r}（请用 true/false 或 证实/猜测）")


def _atomic_write_jsonl(target: Path, records: Sequence[dict[str, Any]]) -> None:
    target = _assert_safe_write_file(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(rec, ensure_ascii=False) for rec in records]
    payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    if b"\r" in payload:
        raise ValueError("JSONL payload contains CR (\\r); strict LF required")
    tmp = target.with_name(f"{target.name}.tmp.{os.getpid()}")
    try:
        with tmp.open("wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def load_failures(path: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else DEFAULT_FAILURES_PATH
    _assert_safe_read_file(target)
    if not target.is_file():
        return []
    raw = target.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    text = raw.decode("utf-8")
    records: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{target}:{lineno} JSON 解析失败: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"{target}:{lineno} 记录必须是 JSON object")
        records.append(obj)
    return records


def next_failure_id(records: Sequence[dict[str, Any]]) -> str:
    max_num = 0
    for rec in records:
        fid = str(rec.get("id", "")).strip()
        m = _FID_RE.match(fid)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"F{max_num + 1}"


def normalize_fault_code(code: str) -> str:
    cleaned = str(code or "").strip()
    if not cleaned:
        raise ValueError("故障码 --code 不能为空")
    if cleaned == "新":
        return "新"
    up = cleaned.upper()
    if up == "NEW":
        return "新"
    if up in KNOWN_FAULT_CODES:
        return up
    if up.startswith("E_") and re.fullmatch(r"E_[A-Z0-9_]+", up):
        return up
    raise ValueError(
        f"无效故障码 {code!r}；须为手册 15 / 16.5 标准故障码（如 E_LIMB, E_POSE_TWIST, E_TONE）或 '新'"
    )


def validate_record_fields(rec: dict[str, Any]) -> dict[str, Any]:
    for field in REQUIRED_RECORD_FIELDS:
        if field not in rec:
            raise ValueError(f"失败库记录缺少字段: {field}")
    for str_field in ("id", "date", "shot", "job", "engine_version", "code", "symptom", "cause", "action", "outcome", "evidence_path", "owner_quote", "status", "category"):
        val = rec[str_field]
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"字段 {str_field} 必须为非空字符串")
    if not isinstance(rec["cause_verified"], bool):
        raise ValueError("cause_verified 必须为布尔值")
    sha = rec["model_sha256"]
    if sha is not None:
        sha_clean = str(sha).strip().lower()
        if not _HEX64_RE.match(sha_clean):
            raise ValueError(f"model_sha256 必须为 64 位小写十六进制哈希或 null: {sha!r}")
        rec["model_sha256"] = sha_clean
    if rec["category"] not in CODE_TO_CATEGORY.values():
        raise ValueError(f"分类只能写这几种：{'、'.join(dict.fromkeys(CODE_TO_CATEGORY.values()))}")
    if rec["cause_verified"] and not labelled(rec)["cause_verified"]:
        raise ValueError("流程类的教训要写成已证实，得用 --quote 带上用户自己的原话。没有就不写 --verified")
    quote = rec["owner_quote"].strip()
    if quote != NOT_SAID:
        state_db.validate_quote(quote, require_human_substance=True)
    rec["owner_quote"] = quote
    return rec


def append_failure(
    *,
    code: str,
    symptom: str,
    cause: str,
    verified: bool,
    action: str,
    outcome: str,
    job: str,
    shot: str,
    evidence: str,
    quote: str = NOT_SAID,
    engine_version: str = "tela 0.5.25",
    model_sha256: str | None = None,
    category: str | None = None,
    date: str | None = None,
    status: str = "active",
    path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    target = Path(path) if path is not None else DEFAULT_FAILURES_PATH
    _assert_safe_write_file(target)
    records = load_failures(target)
    norm_code = normalize_fault_code(code)
    fid = next_failure_id(records)
    rec_date = (date or datetime.date.today().isoformat()).strip()
    cat = (category or CODE_TO_CATEGORY.get(norm_code, "上一轮出图和工具")).strip()
    sha_norm = str(model_sha256).strip().lower() if model_sha256 and str(model_sha256).strip().lower() not in ("none", "null", "") else None

    record: dict[str, Any] = {
        "id": fid,
        "date": rec_date,
        "shot": str(shot).strip(),
        "job": str(job).strip(),
        "engine_version": str(engine_version).strip(),
        "model_sha256": sha_norm,
        "code": norm_code,
        "symptom": str(symptom).strip(),
        "cause": str(cause).strip(),
        "cause_verified": bool(verified),
        "action": str(action).strip(),
        "outcome": str(outcome).strip() if str(outcome).strip() else "已录入失败库，待回归测试验证",
        "evidence_path": str(evidence).strip(),
        "owner_quote": str(quote).strip() or NOT_SAID,
        "status": str(status).strip(),
        "category": cat,
    }
    validate_record_fields(record)
    records.append(record)
    _atomic_write_jsonl(target, records)
    return record


def mark_stale(
    engine_version: str,
    *,
    model_sha256: str | None = None,
    path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Flag records from older engine versions (or different model sha256) as `status='待复核'`."""
    ver = str(engine_version or "").strip()
    if not ver:
        raise ValueError("--engine-version 不能为空")
    sha_norm = (
        str(model_sha256).strip().lower()
        if model_sha256 and str(model_sha256).strip()
        else None
    )
    if sha_norm is not None and not _HEX64_RE.match(sha_norm):
        raise ValueError(f"无效 --model-sha256: {model_sha256!r}")

    target = Path(path) if path is not None else DEFAULT_FAILURES_PATH
    _assert_safe_write_file(target)
    records = load_failures(target)
    marked_ids: list[str] = []

    for rec in records:
        if rec.get("status") == "待复核":
            continue
        rec_ver = str(rec.get("engine_version", "")).strip()
        rec_sha = rec.get("model_sha256")
        stale_by_ver = rec_ver != ver
        stale_by_sha = bool(sha_norm and rec_sha and rec_sha != sha_norm)
        if stale_by_ver or stale_by_sha:
            rec["status"] = "待复核"
            marked_ids.append(str(rec.get("id", "")))

    if marked_ids:
        _atomic_write_jsonl(target, records)

    return {
        "ok": True,
        "engine_version": ver,
        "model_sha256": sha_norm,
        "total_records": len(records),
        "marked_count": len(marked_ids),
        "marked_ids": marked_ids,
    }


def _fid_num(rec: dict[str, Any]) -> int:
    m = _FID_RE.match(str(rec.get("id", "")))
    return int(m.group(1)) if m else 0


def query_failures(
    *,
    codes: Iterable[str] | str | None = None,
    categories: Iterable[str] | str | None = None,
    keywords: Iterable[str] | str | None = None,
    top: int = 3,
    path: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    """Return top-K relevant historical failures scored by fault code, category, and keywords."""
    records = load_failures(path)
    if not records or top <= 0:
        return []

    if isinstance(codes, str):
        code_list = [c.strip().upper() for c in re.split(r"[,，\s]+", codes) if c.strip()]
    elif codes is not None:
        code_list = [str(c).strip().upper() for c in codes if str(c).strip()]
    else:
        code_list = []

    if isinstance(categories, str):
        cat_list = [c.strip() for c in re.split(r"[,，]+", categories) if c.strip()]
    elif categories is not None:
        cat_list = [str(c).strip() for c in categories if str(c).strip()]
    else:
        cat_list = []

    if isinstance(keywords, str):
        kw_list = [k.strip().lower() for k in re.split(r"[,，\s]+", keywords) if k.strip()]
    elif keywords is not None:
        kw_list = [str(k).strip().lower() for k in keywords if str(k).strip()]
    else:
        kw_list = []

    direct_codes = set(code_list)
    related_codes: set[str] = set()
    preferred_fids: list[str] = []
    inferred_cats = set(cat_list)

    for c in code_list:
        for rc in RELATED_CODES.get(c, ()):
            related_codes.add(rc)
        for fid in PREFERRED_FIDS_BY_CODE.get(c, ()):
            if fid not in preferred_fids:
                preferred_fids.append(fid)
        if c in CODE_TO_CATEGORY:
            inferred_cats.add(CODE_TO_CATEGORY[c])
        # Handle sub-codes like E_COMPAT_HM3 -> E_COMPAT
        parts = c.split("_")
        if len(parts) > 2:
            prefix = f"{parts[0]}_{parts[1]}"
            direct_codes.add(prefix)
            for rc in RELATED_CODES.get(prefix, ()):
                related_codes.add(rc)
            for fid in PREFERRED_FIDS_BY_CODE.get(prefix, ()):
                if fid not in preferred_fids:
                    preferred_fids.append(fid)
            if prefix in CODE_TO_CATEGORY:
                inferred_cats.add(CODE_TO_CATEGORY[prefix])

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for rec in records:
        score = 0.0
        fid = str(rec.get("id", ""))
        rcode = str(rec.get("code", "")).upper()
        rcat = str(rec.get("category", ""))
        haystack = " ".join(
            str(rec.get(k, "")) for k in ("symptom", "cause", "action", "outcome", "code", "category")
        ).lower()

        if fid in preferred_fids:
            score += 120.0 - preferred_fids.index(fid) * 5.0
        if rcode in direct_codes:
            score += 80.0
        elif rcode in related_codes:
            score += 40.0

        if rcat in cat_list:
            score += 30.0
        elif rcat in inferred_cats:
            score += 15.0

        for kw in kw_list:
            if kw and kw in haystack:
                score += 18.0

        if rec.get("cause_verified"):
            score += 3.0
        if rec.get("status") == "active":
            score += 2.0

        # If no filters at all were passed, rank recent local lessons first
        if not (code_list or cat_list or kw_list):
            score = float(_fid_num(rec))

        if score > 0:
            scored.append((score, _fid_num(rec), rec))

    if not scored:
        # Fallback to top most recent records so lint always surfaces 3 actionable lessons
        scored = [(1.0, _fid_num(r), r) for r in records]

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [labelled(item[2]) for item in scored[:top]]


def format_failure_brief(rec: dict[str, Any]) -> str:
    rec = labelled(rec)
    verified_tag = "已证实" if rec["cause_verified"] else "猜测"
    stale_tag = " [待复核]" if rec.get("status") == "待复核" else ""
    return (
        f"[{rec.get('id')}{stale_tag}] {rec.get('code')} ({rec.get('category')}, {verified_tag}；{rec['origin']}): "
        f"{rec.get('symptom')} -> 做法: {rec.get('action')}"
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="learn.py",
        description="LMV 失败库管理（追加新教训、升级标待复核、按故障码检索历史教训）",
    )
    ap.add_argument("--file", default=str(DEFAULT_FAILURES_PATH), help="failures.jsonl 路径")
    ap.add_argument("--query", action="store_true", help="查询匹配的历史失败记录")
    ap.add_argument("--mark-stale", action="store_true", help="引擎或模型升级后将旧条目置为 status='待复核'")
    ap.add_argument("--top", type=int, default=3, help="查询返回条数（默认 3）")
    ap.add_argument("--code", default="", help="故障码（如 E_LIMB, E_POSE_TWIST, E_TONE 或 '新'；查询支持逗号分隔）")
    ap.add_argument("--category", default="", help="分类（动作和画面 / 口型、音频、测量 / 身份、姿态、手、配饰 / 流程 / 剪辑和思路 / 上一轮出图和工具）")
    ap.add_argument("--text", default="", help="查询关键词")
    ap.add_argument("--symptom", default="", help="看到的客观现象")
    ap.add_argument("--cause", default="", help="原因分析")
    ap.add_argument(
        "--verified",
        nargs="?",
        const="true",
        default="false",
        help="原因是否已证实（true/false，无参时为 true）",
    )
    ap.add_argument("--action", default="", help="返修或规避做法")
    ap.add_argument("--outcome", default="", help="执行结果")
    ap.add_argument("--job", default="", help="作业编号")
    ap.add_argument("--shot", default="", help="镜头编号")
    ap.add_argument("--evidence", default="", help="证据文件或目录路径")
    ap.add_argument("--quote", default=NOT_SAID, help="用户自己打的原句，程序会去对话记录里核；他没说过就不写")
    ap.add_argument("--engine-version", default="tela 0.5.25", help="引擎版本（如 'tela 0.5.25' 或 'sd-cli da36a8e'）")
    ap.add_argument("--model-sha256", default="", help="模型 SHA-256（可选 64 位 hex）")
    ap.add_argument("--date", default="", help="日期 YYYY-MM-DD（默认今日）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(ROOT))
    ap = build_parser()
    args = ap.parse_args(list(argv) if argv is not None else None)
    target = Path(args.file)

    try:
        if args.mark_stale:
            if "--engine-version" not in (list(argv) if argv is not None else sys.argv[1:]):
                raise ValueError("--mark-stale 必须显式指定新版本 --engine-version <ver>")
            res = mark_stale(
                args.engine_version,
                model_sha256=args.model_sha256 or None,
                path=target,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"已按引擎版本 {res['engine_version']} 扫描 {res['total_records']} 条记录，"
                    f"标记 '待复核' {res['marked_count']} 条。"
                )
            return 0

        if args.query:
            hits = query_failures(
                codes=args.code or None,
                categories=args.category or None,
                keywords=args.text or None,
                top=max(1, args.top),
                path=target,
            )
            if args.json:
                print(json.dumps({"ok": True, "count": len(hits), "results": hits}, ensure_ascii=False, indent=2))
            else:
                for rec in hits:
                    print(format_failure_brief(rec))
            return 0

        # Append mode
        missing = [
            flag
            for flag, val in (
                ("--code", args.code),
                ("--symptom", args.symptom),
                ("--cause", args.cause),
                ("--action", args.action),
                ("--job", args.job),
                ("--shot", args.shot),
                ("--evidence", args.evidence),
            )
            if not str(val).strip()
        ]
        if missing:
            raise ValueError(f"录入失败库缺少必填参数: {', '.join(missing)}")
        if args.quote and args.quote.strip() != NOT_SAID:
            words.find(args.quote)  # the user's own words or nothing: the next agent reads this line as fact

        rec = append_failure(
            code=args.code,
            symptom=args.symptom,
            cause=args.cause,
            verified=_parse_bool(args.verified),
            action=args.action,
            outcome=args.outcome or "已录入失败库，待补充回归测试",
            job=args.job,
            shot=args.shot,
            evidence=args.evidence,
            quote=args.quote,
            engine_version=args.engine_version,
            model_sha256=args.model_sha256 or None,
            category=args.category or None,
            date=args.date or None,
            path=target,
        )
        if args.json:
            print(json.dumps({"ok": True, "record": rec}, ensure_ascii=False, indent=2))
        else:
            print(f"已写入 {rec['id']} -> {target}")
            print(format_failure_brief(rec))
        return 0

    except ValueError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[learn 错误] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
