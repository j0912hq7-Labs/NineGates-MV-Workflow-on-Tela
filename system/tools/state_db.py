"""LMV per-project append-only SQLite state database, approval ledger, and 15.6 release gates.

For projects under `projects\\` a decision counts only when it is linked to a message the user typed (`user_words`).
Projects under `var\\cache\\` are test areas: quotes are not traced there, and they never get the GPU.

Stdlib only, Windows Python 3.12+, UTF-8 LF, exFAT-safe (`PRAGMA journal_mode=DELETE`,
`PRAGMA synchronous=FULL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=30000`,
explicit `BEGIN IMMEDIATE` transactions with retry-on-locked, and atomic `STATE.md` export).
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


from contextlib import contextmanager
import datetime
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import sys
import threading
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
try:
    _TOOLS_DIR = str(Path(__file__).resolve().parent)
    if _TOOLS_DIR not in sys.path:
        sys.path.insert(0, _TOOLS_DIR)
    import job_proc as _job_proc

    os.environ.update(_job_proc.temp_env(DEFAULT_ROOT))
except Exception:
    _job_proc = None  # type: ignore[assignment]

RULES_VERSION = "9.0.0"

EIGHT_PARTS: tuple[str, ...] = (
    "双眼",
    "嘴",
    "左右耳",
    "左右手",
    "腰和衣服接缝",
    "膝盖",
    "脚和鞋",
    "脚与地面接触处",
)

EXECUTION_VALUES: tuple[str, ...] = ("未跑", "成功", "失败")
AI_REVIEWER = "AI 代办"  # a step the user handed over on a card; never written as his own answer
CHECK_VALUES: tuple[str, ...] = ("未检查", "拦截", "待你看", "你确认", "不适用")
ART_VALUES: tuple[str, ...] = ("未看", "不通过", "通过")
SELECTION_VALUES: tuple[str, ...] = ("未选", "入选")
DELIVERY_VALUES: tuple[str, ...] = ("未交付", "已交付")
LICENSE_TIERS: tuple[str, ...] = ("internal", "release")
APPROVAL_KINDS: tuple[str, ...] = ("approval", "delegate", "exception", "revoke")

DELEGABLE_STAGE_GATES: tuple[int, ...] = (1, 2, 3, 4, 7, 8)
NON_DELEGABLE_STAGE_GATES: tuple[int, ...] = (5, 6, 9)
GATE_4_SUBITEMS_CANONICAL: tuple[str, ...] = ("分镜", "灯光", "舞台", "造型单")
GATE_4_SUBITEM_ALIASES: dict[str, str] = {
    "分镜": "分镜",
    "灯光": "灯光",
    "舞台": "舞台",
    "舞台图": "舞台",
    "造型": "造型单",
    "造型单": "造型单",
}
GATE_4_SUBITEMS: tuple[str, ...] = ("分镜", "灯光", "舞台", "舞台图", "造型", "造型单")

STILL_HARD_CHECKS_16_4: tuple[str, ...] = (
    "still_identity",
    "still_geometry",
    "accessories",
)
CLIP_HARD_CHECKS_16_4: tuple[str, ...] = (
    "face_size",
    "tone",
    "multi_person",
    "audio_xcorr",
    "mouth_motion",
    "flash",
)
POST_HARD_CHECKS_16_4: tuple[str, ...] = (
    "timeline",
    "flash",
    "graphics",
    "composite",
)
HARD_CHECK_CODES_16_4: tuple[str, ...] = (
    "still_identity",
    "still_geometry",
    "accessories",
    "video_identity",
    "face_size",
    "tone",
    "multi_person",
    "audio_xcorr",
    "mouth_motion",
    "timeline",
    "flash",
    "graphics",
    "composite",
)

DELIVER_CHECKS_11_8: tuple[str, ...] = (
    "encode_spec",
    "color_tags",
    "audio_master_sync",
    "loudness_true_peak",
    "black_freeze_flash_jump",
    "clean_master_ocr",
    "platform_vmaf",
    "subtitles_check",
    "ai_label_credits",
    "human_full_speed_watch",
)

_DELIVER_11_8_ALIASES: dict[str, str] = {
    **{f"{idx}": name for idx, name in enumerate(DELIVER_CHECKS_11_8, 1)},
    **{f"11.8.{idx}": name for idx, name in enumerate(DELIVER_CHECKS_11_8, 1)},
    **{f"check_{idx}": name for idx, name in enumerate(DELIVER_CHECKS_11_8, 1)},
}

FORBIDDEN_EXCEPTION_ITEMS: frozenset[str] = frozenset(
    {
        "方案",
        "出图",
        "出视频",
        "art",
        "selection",
        "delivery",
        "execution",
        "license_tier",
        "license",
        "release_ok",
        "is_trial",
        "trial",
        "hash_mismatch",
        "sha256",
        "unknown_lineage",
        "lineage",
        "eight_parts",
        "full_speed_watched",
        "human_full_speed_watch",
        "p0_open_count",
        "3",
        "5",
        "19",
        "20",
        "rule_3",
        "rule_5",
        "rule_19",
        "rule_20",
        "rule3",
        "rule5",
        "rule19",
        "rule20",
        "hard_rule_3",
        "hard_rule_5",
        "hard_rule_19",
        "hard_rule_20",
    }
)

ALLOWED_EXCEPTION_ITEMS: frozenset[str] = frozenset(
    ("identity", "geometry", "sync")
    + HARD_CHECK_CODES_16_4
    + tuple(c for c in DELIVER_CHECKS_11_8 if c != "human_full_speed_watch")
)

STAGE_PASSED: tuple[str, ...] = ("通过", "已批准", "代办通过")
STAGE_STATUS: tuple[str, ...] = STAGE_PASSED + ("未开始", "进行中", "待你看", "退回", "已撤销")

TRANSITIONS: tuple[str, ...] = (
    "still_to_video",
    "clip_to_rough_cut",
    "clip_to_final_edit",
    "master_to_deliver",
)

_FILLER_QUOTES_NORMALIZED: frozenset[str] = frozenset(
    {
        "",
        "收到",
        "知道了",
        "ok",
        "okay",
        "好的收到",
        "收到好的",
        "好的知道了",
        "知道了收到",
        "收到知道了",
        "明白",
        "明白了",
        "了解",
        "了解了",
        "ack",
        "noted",
        "roger",
        "无",
        "none",
        "null",
        "na",
        "n/a",
        "待补",
    }
)

_RENDER_AUTH_GATES: frozenset[str] = frozenset(
    {
        "方案",
        "出图",
        "出视频",
    }
)

_STILL_SELECTION_GATES: frozenset[str] = frozenset(
    {
        "5",
        "⑤",
        "gate5",
        "gate_5",
        "stage5",
        "stage_5",
        "定妆",
        "定妆入选",
        "入选",
        "select",
        "selection",
        "still_select",
        "still_selection",
        "still_to_video",
    }
)

_CLIP_SELECTION_GATES: frozenset[str] = frozenset(
    {
        "6",
        "⑥",
        "gate6",
        "gate_6",
        "stage6",
        "stage_6",
        "视频",
        "视频入选",
        "镜头",
        "clip",
        "clip_select",
        "clip_selection",
        "clip_to_final_edit",
    }
)

_MASTER_DELIVER_GATES: frozenset[str] = frozenset(
    {
        "9",
        "⑨",
        "gate9",
        "gate_9",
        "stage9",
        "stage_9",
        "交付",
        "调色交付",
        "成片交付",
        "deliver",
        "delivery",
        "master_to_deliver",
    }
)

_CIRCLED_GATE_NUMS: dict[str, int] = {
    "①": 1,
    "②": 2,
    "③": 3,
    "④": 4,
    "⑤": 5,
    "⑥": 6,
    "⑦": 7,
    "⑧": 8,
    "⑨": 9,
}

_STAGE_NAME_TO_NUM: dict[str, int] = {
    "听歌": 1,
    "段落": 1,
    "创意": 2,
    "动态分镜": 3,
    "分镜": 4,
    "灯光": 4,
    "舞台": 4,
    "舞台图": 4,
    "造型": 4,
    "造型单": 4,
    "定妆": 5,
    "入选": 5,
    "still_to_video": 5,
    "select": 5,
    "selection": 5,
    "still_select": 5,
    "still_selection": 5,
    "视频": 6,
    "clip_select": 6,
    "clip_selection": 6,
    "clip_to_final_edit": 6,
    "粗剪": 7,
    "clip_to_rough_cut": 7,
    "图形": 8,
    "3d": 8,
    "特效": 8,
    "调色交付": 9,
    "交付": 9,
    "deliver": 9,
    "delivery": 9,
    "master_to_deliver": 9,
}


def _parse_gate_head(head: str) -> int | None:
    h = head.strip()
    if not h:
        return None
    low = h.lower()
    if h in _STILL_SELECTION_GATES or low in _STILL_SELECTION_GATES:
        return 5
    if h in _CLIP_SELECTION_GATES or low in _CLIP_SELECTION_GATES:
        return 6
    if h in _MASTER_DELIVER_GATES or low in _MASTER_DELIVER_GATES:
        return 9
    if h in _CIRCLED_GATE_NUMS:
        return _CIRCLED_GATE_NUMS[h]
    if low.isdigit():
        val = int(low)
        return val if 1 <= val <= 9 else None
    m = re.fullmatch(r"(?:gate|stage)_?(\d+)", low)
    if m:
        val = int(m.group(1))
        return val if 1 <= val <= 9 else None
    if h in _STAGE_NAME_TO_NUM:
        return _STAGE_NAME_TO_NUM[h]
    if low in _STAGE_NAME_TO_NUM:
        return _STAGE_NAME_TO_NUM[low]
    return None


def normalize_gate_4_subitems(raw_gate: str | int) -> tuple[int | None, frozenset[str] | None]:
    """Parse a gate spec into `(gate_num, canonical_gate4_subitems_or_None)`."""
    raw = str(raw_gate).strip()
    if not raw or raw in _RENDER_AUTH_GATES:
        return None, None

    if ":" in raw:
        left, right = raw.split(":", 1)
        gnum = _parse_gate_head(left)
        if gnum is None:
            return None, None
        if gnum != 4:
            return gnum, None
        sub_raw = right.strip()
        if not sub_raw or sub_raw.lower() in ("全部", "all", "*"):
            return 4, frozenset(GATE_4_SUBITEMS_CANONICAL)
        parts = [p.strip() for p in re.split(r"[,，/、+]+", sub_raw) if p.strip()]
        if not parts:
            return 4, frozenset(GATE_4_SUBITEMS_CANONICAL)
        if any(p.lower() in ("全部", "all", "*") for p in parts):
            if all(p.lower() in ("全部", "all", "*") or p in GATE_4_SUBITEM_ALIASES for p in parts):
                return 4, frozenset(GATE_4_SUBITEMS_CANONICAL)
            return None, None
        mapped: set[str] = set()
        for p in parts:
            canon = GATE_4_SUBITEM_ALIASES.get(p)
            if canon is None:
                return None, None
            mapped.add(canon)
        return 4, frozenset(mapped)

    if raw in GATE_4_SUBITEM_ALIASES:
        return 4, frozenset({GATE_4_SUBITEM_ALIASES[raw]})
    parts = [p.strip() for p in re.split(r"[,，/、+]+", raw) if p.strip()]
    if len(parts) > 1 and all(p in GATE_4_SUBITEM_ALIASES for p in parts):
        return 4, frozenset(GATE_4_SUBITEM_ALIASES[p] for p in parts)

    gnum = _parse_gate_head(raw)
    if gnum == 4:
        return 4, frozenset(GATE_4_SUBITEMS_CANONICAL)
    return gnum, None


def _gate_group(gate: str | int) -> str:
    """Canonicalize gate names into equivalence groups without collapsing render auth into Gate 5/6."""
    raw = str(gate).strip()
    low = raw.lower()
    if raw in _RENDER_AUTH_GATES:
        return f"auth:{raw}"
    if raw in _STILL_SELECTION_GATES or low in _STILL_SELECTION_GATES:
        return "gate:5"
    if raw in _CLIP_SELECTION_GATES or low in _CLIP_SELECTION_GATES:
        return "gate:6"
    if raw in _MASTER_DELIVER_GATES or low in _MASTER_DELIVER_GATES:
        return "gate:9"

    gnum, g4_subs = normalize_gate_4_subitems(raw)
    if gnum == 4 and g4_subs is not None:
        if g4_subs == frozenset(GATE_4_SUBITEMS_CANONICAL):
            return "gate:4"
        return f"gate:4:{','.join(sorted(g4_subs))}"
    if gnum is not None:
        return f"gate:{gnum}"
    return f"raw:{low}"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS project_meta (
    project_id TEXT PRIMARY KEY,
    license_tier TEXT NOT NULL CHECK(license_tier IN ('internal','release')),
    rules_version TEXT NOT NULL,
    created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    sha256 TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    kind TEXT NOT NULL,
    is_trial INTEGER NOT NULL DEFAULT 0 CHECK(is_trial IN (0, 1)),
    license_tier TEXT NOT NULL DEFAULT 'internal' CHECK(license_tier IN ('internal','release')),
    parent_sha256s_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS version_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    shot TEXT NOT NULL,
    version TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    execution TEXT NOT NULL DEFAULT '未跑' CHECK(execution IN ('未跑','成功','失败')),
    identity TEXT NOT NULL DEFAULT '未检查' CHECK(identity IN ('未检查','拦截','待你看','你确认','不适用')),
    geometry TEXT NOT NULL DEFAULT '未检查' CHECK(geometry IN ('未检查','拦截','待你看','你确认','不适用')),
    art TEXT NOT NULL DEFAULT '未看' CHECK(art IN ('未看','不通过','通过')),
    sync TEXT NOT NULL DEFAULT '未检查' CHECK(sync IN ('未检查','拦截','待你看','你确认','不适用')),
    selection TEXT NOT NULL DEFAULT '未选' CHECK(selection IN ('未选','入选')),
    delivery TEXT NOT NULL DEFAULT '未交付' CHECK(delivery IN ('未交付','已交付')),
    eight_parts_json TEXT,
    full_speed_watched INTEGER NOT NULL DEFAULT 0 CHECK(full_speed_watched IN (0, 1)),
    p0_open_count INTEGER NOT NULL DEFAULT 0 CHECK(p0_open_count >= 0),
    hard_checks_json TEXT NOT NULL DEFAULT '{}',
    na_reasons_json TEXT NOT NULL DEFAULT '{}',
    recorded_utc TEXT NOT NULL,
    recorded_by TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_version_states_no_update
BEFORE UPDATE ON version_states
BEGIN
    SELECT RAISE(ABORT, 'version_states is strictly append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_version_states_no_delete
BEFORE DELETE ON version_states
BEGIN
    SELECT RAISE(ABORT, 'version_states is strictly append-only');
END;

CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    revokes INTEGER NULL REFERENCES approvals(id),
    kind TEXT NOT NULL CHECK(kind IN ('approval','delegate','exception','revoke')),
    project TEXT NOT NULL,
    shot TEXT,
    version TEXT,
    gate TEXT NOT NULL,
    scope TEXT NOT NULL,
    inputs_json TEXT NOT NULL DEFAULT '[]',
    output_sha256 TEXT,
    exception_item TEXT,
    rules_version TEXT NOT NULL DEFAULT '9.0.0',
    quote TEXT NOT NULL,
    recorded_utc TEXT NOT NULL,
    recorded_by TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_approvals_no_update
BEFORE UPDATE ON approvals
BEGIN
    SELECT RAISE(ABORT, 'approvals is strictly append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_approvals_no_delete
BEFORE DELETE ON approvals
BEGIN
    SELECT RAISE(ABORT, 'approvals is strictly append-only');
END;

CREATE TABLE IF NOT EXISTS stage_gates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    gate_num INTEGER NOT NULL CHECK(gate_num BETWEEN 1 AND 9),
    subitem TEXT DEFAULT NULL,
    status TEXT NOT NULL,
    approval_id INTEGER REFERENCES approvals(id),
    note TEXT,
    recorded_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    exp_id TEXT NOT NULL,
    hypothesis TEXT,
    params_json TEXT,
    result_json TEXT,
    verdict TEXT,
    recorded_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name TEXT NOT NULL,
    row_ref TEXT NOT NULL,
    recorded_utc TEXT NOT NULL,
    recorded_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client TEXT NOT NULL,
    session TEXT NOT NULL,
    uuid TEXT NOT NULL,
    source TEXT NOT NULL,
    said_utc TEXT NOT NULL,
    text TEXT NOT NULL,
    question TEXT,
    recorded_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    shots_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}',
    question TEXT NOT NULL,
    board TEXT NOT NULL,
    made_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS heard (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    word_id INTEGER NOT NULL UNIQUE REFERENCES user_words(id),
    result TEXT NOT NULL CHECK(result IN ('booked','asked','nothing','failed')),
    detail_json TEXT NOT NULL DEFAULT '{}',
    recorded_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER NOT NULL REFERENCES cards(id),
    word_id INTEGER NOT NULL REFERENCES user_words(id),
    shot TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL CHECK(verdict IN ('yes','no','pick','none','fix')),
    pick TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    recorded_utc TEXT NOT NULL,
    UNIQUE(card_id, word_id, shot)
);

CREATE TABLE IF NOT EXISTS grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    what TEXT NOT NULL CHECK(what IN ('still','video','trial-still','trial-video')),
    origin TEXT NOT NULL CHECK(origin IN ('card','order','repair')),
    shot TEXT NOT NULL,
    each_max INTEGER NOT NULL CHECK(each_max BETWEEN 1 AND 12),
    word_id INTEGER NOT NULL REFERENCES user_words(id),
    card_id INTEGER REFERENCES cards(id),
    detail_json TEXT NOT NULL DEFAULT '{}',
    recorded_utc TEXT NOT NULL,
    UNIQUE(word_id, what, shot)
);

CREATE TABLE IF NOT EXISTS shoots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    grant_id INTEGER NOT NULL REFERENCES grants(id),
    what TEXT NOT NULL,
    shot TEXT NOT NULL,
    job TEXT NOT NULL UNIQUE,
    kind_class TEXT NOT NULL,
    sheet_sha256 TEXT NOT NULL,
    recipe_json TEXT NOT NULL,
    started_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shoot_ends (
    shoot_id INTEGER PRIMARY KEY REFERENCES shoots(id),
    ok INTEGER NOT NULL CHECK(ok IN (0, 1)),
    sha256 TEXT,
    note TEXT NOT NULL DEFAULT '',
    ended_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_words (
    approval_id INTEGER PRIMARY KEY REFERENCES approvals(id),
    word_id INTEGER NOT NULL REFERENCES user_words(id),
    card_id INTEGER REFERENCES cards(id)
);

CREATE TABLE IF NOT EXISTS policy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    word_id INTEGER REFERENCES user_words(id),
    recorded_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('同意','这张不行','额度','代办同意','停','先不做','代办请求','收回','吩咐','意见')),
    word_id INTEGER NOT NULL REFERENCES user_words(id),
    first INTEGER NOT NULL,
    last INTEGER NOT NULL,
    quote TEXT NOT NULL,
    card_id INTEGER REFERENCES cards(id),
    card_sha TEXT NOT NULL DEFAULT '',
    shot TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    by TEXT NOT NULL CHECK(by IN ('程序','模型')),
    reader TEXT NOT NULL DEFAULT '',
    row_sha256 TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    recorded_utc TEXT NOT NULL,
    UNIQUE(word_id, first, last, kind, shot)
);

CREATE TABLE IF NOT EXISTS binds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client TEXT NOT NULL,
    session TEXT NOT NULL,
    token TEXT NOT NULL,
    shown_utc TEXT NOT NULL,
    recorded_utc TEXT NOT NULL,
    UNIQUE(client, session)
);

CREATE TABLE IF NOT EXISTS ai_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER NOT NULL REFERENCES cards(id),
    shot TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL CHECK(verdict IN ('yes','no','pick','none')),
    pick TEXT NOT NULL DEFAULT '',
    why TEXT NOT NULL,
    hand_id INTEGER NOT NULL REFERENCES entries(id),
    detail_json TEXT NOT NULL DEFAULT '{}',
    recorded_utc TEXT NOT NULL,
    UNIQUE(card_id, shot)
);

@@GUARDS@@
CREATE INDEX IF NOT EXISTS idx_version_states_lookup
    ON version_states(project, shot, version, file_sha256, id);
CREATE INDEX IF NOT EXISTS idx_approvals_output
    ON approvals(project, output_sha256, id);
CREATE INDEX IF NOT EXISTS idx_approvals_revokes
    ON approvals(revokes);
"""

FLOW_TABLES: tuple[str, ...] = (
    "user_words", "heard", "cards", "answers", "grants", "shoots", "shoot_ends", "approval_words", "policy",
    "entries", "binds", "ai_decisions",
)


def _guards() -> str:
    """Triggers that keep the ledger append-only. The insert guard also stops `INSERT OR REPLACE` from raw connections."""
    out: list[str] = []
    for table in FLOW_TABLES + ("stage_gates", "events"):
        for verb in ("UPDATE", "DELETE"):
            out.append(
                f"CREATE TRIGGER IF NOT EXISTS trg_{table}_no_{verb.lower()}\nBEFORE {verb} ON {table}\n"
                f"BEGIN\n    SELECT RAISE(ABORT, '{table} is strictly append-only');\nEND;\n"
            )
    keys = {"shoot_ends": "shoot_id", "approval_words": "approval_id"}
    for table in FLOW_TABLES + ("stage_gates", "events", "approvals", "version_states"):
        key = keys.get(table, "id")
        out.append(
            f"CREATE TRIGGER IF NOT EXISTS trg_{table}_no_replace\nBEFORE INSERT ON {table}\n"
            f"WHEN EXISTS (SELECT 1 FROM {table} WHERE {key} = NEW.{key})\n"
            f"BEGIN\n    SELECT RAISE(ABORT, '{table} rows cannot be replaced');\nEND;\n"
        )
    out.append(
        "CREATE TRIGGER IF NOT EXISTS trg_artifacts_trial_sticks\nBEFORE UPDATE ON artifacts\n"
        "WHEN OLD.is_trial = 1 AND NEW.is_trial = 0\n"
        "BEGIN\n    SELECT RAISE(ABORT, 'trial artifacts stay trial');\nEND;\n"
        "CREATE TRIGGER IF NOT EXISTS trg_artifacts_no_delete\nBEFORE DELETE ON artifacts\n"
        "BEGIN\n    SELECT RAISE(ABORT, 'artifacts are never deleted from the ledger');\nEND;\n"
    )
    return "\n".join(out)


_SCHEMA_SQL = _SCHEMA_SQL.replace("@@GUARDS@@\n", _guards() + "\n")
_SCHEMA_OBJECTS: frozenset[str] = frozenset(
    re.findall(r"CREATE (?:TABLE|TRIGGER|INDEX) IF NOT EXISTS (\w+)", _SCHEMA_SQL)
)


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def db_path(project_dir: str | os.PathLike[str]) -> Path:
    return Path(project_dir) / "state.db"


def state_md_path(project_dir: str | os.PathLike[str]) -> Path:
    return Path(project_dir) / "STATE.md"


def sha256_file(path: str | os.PathLike[str]) -> str:
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _normalize_sha256(value: str, field_name: str = "sha256") -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a hex string")
    s = value.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", s):
        raise ValueError(f"invalid {field_name} (expected 64 lowercase hex chars): {value!r}")
    return s


def _is_locked_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _retry_locked(fn: Callable[[], Any], *, max_wait_s: float = 45.0) -> Any:
    deadline = time.monotonic() + max_wait_s
    attempt = 0
    while True:
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if not _is_locked_error(exc) or time.monotonic() >= deadline:
                raise
            attempt += 1
            time.sleep(min(0.15, 0.004 * (1 + random.random()) * min(attempt, 20)))


def _begin_immediate(conn: sqlite3.Connection) -> None:
    _retry_locked(lambda: conn.execute("BEGIN IMMEDIATE;"))


def _has_core_schema(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
        "('project_meta','artifacts','version_states','approvals','stage_gates','experiments','events');"
    ).fetchall()
    return len(rows) == 7


def _has_full_schema(conn: sqlite3.Connection) -> bool:
    names = {str(r["name"]) for r in conn.execute("SELECT name FROM sqlite_master;")}
    return _SCHEMA_OBJECTS <= names


def is_strict(project_dir: str | os.PathLike[str]) -> bool:
    """True for real projects (`<root>\\projects\\...`): every decision needs the user's own traced words."""
    if str(project_dir).strip() == ":memory:":
        return False
    return Path(project_dir).resolve().is_relative_to((DEFAULT_ROOT / "projects").resolve())


def _strict(conn: sqlite3.Connection) -> bool:
    row = conn.execute("PRAGMA database_list;").fetchone()
    return bool(row and row[2]) and is_strict(Path(str(row[2])).parent)


_FORBIDDEN_WRITE_DRIVES: frozenset[str] = frozenset(site_policy.DRIVES)
_PROTECTED_ROOT_SUBDIRS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    ".planning",
    "assets",
    "archive",
    ".claude",
    ".agents",
    ".codex",
)
_PROTECTED_EXACT_SEGMENTS_LOW: frozenset[str] = frozenset(
    {
        *site_policy.ROOT_DIRS_LOW,
        ".planning",
    }
)
_PROTECTED_SEGMENT_SUBSTRINGS: tuple[str, ...] = (
    *site_policy.PART_SUBSTRINGS_LOW,
)


def _check_immutable_delivered_file_in_db(target_path: Path, root_res: Path) -> None:
    """Reject overwriting any existing file recorded as delivered (`已交付` / `delivery_mp4` / `clean_master_sha256`)."""
    if not target_path.is_file():
        return
    db_dirs: list[Path] = []
    cur = target_path.parent
    while True:
        if (cur / "state.db").is_file():
            db_dirs.append(cur)
        if cur == root_res or cur.parent == cur:
            break
        cur = cur.parent
    if not db_dirs:
        return

    existing_sha = sha256_file(target_path)
    for db_dir in db_dirs:
        conn: sqlite3.Connection | None = None
        try:
            conn = connect(db_dir, init_schema=False)
            if not _has_core_schema(conn):
                continue
            row_vs = conn.execute(
                "SELECT 1 FROM version_states WHERE file_sha256 = ? AND delivery = '已交付' LIMIT 1;",
                (existing_sha,),
            ).fetchone()
            if row_vs is not None:
                raise ValueError(f"交付母版只读，严禁覆盖已交付文件 (delivery='已交付'): {target_path} (Hard Rule 19)")

            row_art = conn.execute(
                "SELECT kind FROM artifacts WHERE sha256 = ? LIMIT 1;",
                (existing_sha,),
            ).fetchone()
            if row_art is not None and str(row_art["kind"]).strip().lower() in (
                "delivery_mp4",
                "delivered_mp4",
                "deliver_mp4",
            ):
                raise ValueError(f"交付成品只读，严禁覆盖已交付 MP4 ({row_art['kind']}): {target_path} (Hard Rule 19)")

            delivered_masters = conn.execute(
                "SELECT DISTINCT a.metadata_json FROM artifacts a "
                "LEFT JOIN version_states vs ON vs.file_sha256 = a.sha256 AND vs.delivery = '已交付' "
                "WHERE vs.id IS NOT NULL OR lower(a.kind) IN ('master', 'final_master');"
            ).fetchall()
            for dm in delivered_masters:
                try:
                    m_obj = json.loads(dm["metadata_json"] or "{}")
                except ValueError:
                    m_obj = {}
                if isinstance(m_obj, Mapping):
                    cm_sha = str(m_obj.get("clean_master_sha256") or "").strip().lower()
                    if cm_sha and cm_sha == existing_sha:
                        # Check if this master or any child delivery_mp4 is delivered
                        is_deliv = conn.execute(
                            "SELECT 1 FROM version_states vs "
                            "JOIN artifacts a ON a.sha256 = vs.file_sha256 "
                            "WHERE vs.delivery = '已交付' AND a.metadata_json LIKE ? LIMIT 1;",
                            (f"%{existing_sha}%",),
                        ).fetchone()
                        is_parent_of_mp4 = conn.execute(
                            "SELECT 1 FROM artifacts mp4 "
                            "JOIN artifacts mst ON mp4.parent_sha256s_json LIKE '%' || mst.sha256 || '%' "
                            "WHERE lower(mp4.kind) IN ('delivery_mp4', 'delivered_mp4', 'deliver_mp4') "
                            "AND mst.metadata_json LIKE ? LIMIT 1;",
                            (f"%{existing_sha}%",),
                        ).fetchone()
                        if is_deliv is not None or is_parent_of_mp4 is not None:
                            raise ValueError(
                                f"交付母版关联的 clean_master 只读，严禁覆盖: {target_path} (Hard Rule 19)"
                            )
        finally:
            if conn is not None:
                conn.close()


def _assert_safe_write_dir(
    project_dir: str | os.PathLike[str],
    *,
    allow_system: bool = False,
    forbid_deliver_dir: bool = False,
    target_file: str | os.PathLike[str] | None = None,
) -> Path:
    """Reject writes to site-protected drives, paths outside <LMV>, system\\ (unless opted out), and P-class dirs."""
    raw_str = str(project_dir).strip()
    if not raw_str:
        raise ValueError("project_dir must not be empty")
    if raw_str == ":memory:":
        return Path(":memory:")

    root_res = DEFAULT_ROOT.resolve()
    raw_prefix = raw_str[:2].upper()
    abs_drive = os.path.splitdrive(os.path.abspath(raw_str))[0].upper()
    ws_drive = root_res.drive.upper()
    for drv in (raw_prefix if raw_prefix.endswith(":") else "", abs_drive):
        if drv in _FORBIDDEN_WRITE_DRIVES:
            raise ValueError(f"严禁在受保护盘符 {drv} 上创建或写入文件: {raw_str} (Hard Rule 19)")
    if ws_drive and abs_drive != ws_drive:
        raise ValueError(f"严禁在非工作区盘符 ({abs_drive or raw_str!r}) 上写入文件 (Hard Rule 19)")

    rp = Path(raw_str).resolve()
    res_drive = rp.drive.upper()
    if res_drive in _FORBIDDEN_WRITE_DRIVES or (ws_drive and res_drive != ws_drive):
        raise ValueError(f"路径解析后落在禁止写入盘符 {res_drive}: {rp} (Hard Rule 19)")

    if not rp.is_relative_to(root_res):
        raise ValueError(f"严禁写入工作区 {root_res} 以外的外部路径: {rp} (Hard Rule 19)")

    if rp == root_res:
        raise ValueError(f"严禁直接在工作区根目录写入输出或状态库: {rp}")

    if not allow_system and rp.is_relative_to(root_res / "system"):
        raise ValueError(f"严禁写入只读系统目录 system\\: {rp} (Hard Rule 19)")

    parts_low = tuple(p.lower() for p in rp.parts)
    for part, part_low in zip(rp.parts, parts_low):
        if part_low in _PROTECTED_EXACT_SEGMENTS_LOW or site_policy.has_protected_prefix(part):
            raise ValueError(f"严禁在受保护 P 类/历史目录 ({part}) 写入: {rp} (Hard Rule 19)")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"严禁在受保护资产目录 ({part}) 写入: {rp} (Hard Rule 19)")

    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"严禁在受保护只读目录写入: {rp} (Hard Rule 19)")

    for rel_sub in _PROTECTED_ROOT_SUBDIRS:
        if rp.is_relative_to(root_res / rel_sub):
            raise ValueError(f"严禁在受保护目录 {rel_sub} 内写入: {rp} (Hard Rule 19)")
    rel_parts = rp.relative_to(root_res).parts
    if rel_parts and site_policy.has_protected_prefix(rel_parts[0]):
        raise ValueError(f"严禁在受保护目录 {rel_parts[0]} 内写入: {rp} (Hard Rule 19)")

    if forbid_deliver_dir and "deliver" in parts_low:
        raise ValueError(f"严禁在交付母版目录 (*/deliver/*) 内写入目录或状态库: {rp} (Hard Rule 19)")
    if not rp.is_relative_to(root_res / "var" / "cache"):
        if "deliver" in parts_low and rp.is_file():
            raise ValueError(f"交付母版只读，严禁覆盖已存在的交付文件: {rp} (Hard Rule 19)")

    if target_file is not None:
        tf_raw = str(target_file).strip()
        tf_prefix = tf_raw[:2].upper()
        tf_drv = os.path.splitdrive(os.path.abspath(tf_raw))[0].upper()
        for drv in (tf_prefix if tf_prefix.endswith(":") else "", tf_drv):
            if drv in _FORBIDDEN_WRITE_DRIVES:
                raise ValueError(f"严禁写入受保护盘符 {drv}: {target_file} (Hard Rule 19)")
        if ws_drive and tf_drv != ws_drive:
            raise ValueError(f"严禁写入非工作区盘符: {target_file} (Hard Rule 19)")
        tf_res = Path(tf_raw).resolve()
        if not tf_res.is_relative_to(root_res):
            raise ValueError(f"严禁写入工作区以外的外部文件: {tf_res} (Hard Rule 19)")
        if not allow_system and tf_res.is_relative_to(root_res / "system"):
            raise ValueError(f"严禁写入只读系统目录 system\\: {tf_res} (Hard Rule 19)")
        tf_parts_low = tuple(p.lower() for p in tf_res.parts)
        for part, part_low in zip(tf_res.parts, tf_parts_low):
            if part_low in _PROTECTED_EXACT_SEGMENTS_LOW or site_policy.has_protected_prefix(part):
                raise ValueError(f"严禁在受保护目录 ({part}) 写入文件: {tf_res} (Hard Rule 19)")
            if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
                raise ValueError(f"严禁在受保护资产目录 ({part}) 写入文件: {tf_res} (Hard Rule 19)")
        for rel_sub in _PROTECTED_ROOT_SUBDIRS:
            if tf_res.is_relative_to(root_res / rel_sub):
                raise ValueError(f"严禁在受保护目录 {rel_sub} 内写入文件: {tf_res} (Hard Rule 19)")
        if forbid_deliver_dir and "deliver" in tf_parts_low:
            raise ValueError(f"严禁在交付母版目录 (*/deliver/*) 内写入或删除文件: {tf_res} (Hard Rule 19)")
        if "deliver" in tf_parts_low and tf_res.exists():
            raise ValueError(f"交付母版只读，严禁覆盖已存在的交付文件: {tf_res} (Hard Rule 19)")
        _check_immutable_delivered_file_in_db(tf_res, root_res)

    return rp


def _roll_back(db_file: Path) -> None:
    """A power cut in the middle of a commit leaves a journal beside the ledger. Only an opening for writing puts the ledger right;
    one for reading fails for ever, and deleting the journal by hand would destroy the ledger."""
    if db_file.with_name(db_file.name + "-journal").is_file():
        conn = sqlite3.connect(str(db_file), timeout=30.0)
        try:
            _retry_locked(lambda: conn.execute("SELECT count(*) FROM sqlite_master;").fetchone())
        finally:
            conn.close()


def _db_exists(project_dir: str | os.PathLike[str]) -> bool:
    """Safely check whether `<project_dir>\\state.db` exists without creating dirs or touching protected drives."""
    raw_str = str(project_dir).strip()
    if not raw_str or raw_str == ":memory:":
        return False
    raw_prefix = raw_str[:2].upper()
    abs_drive = os.path.splitdrive(os.path.abspath(raw_str))[0].upper()
    if raw_prefix in site_policy.NO_READ_DRIVES or abs_drive in site_policy.NO_READ_DRIVES:
        return False
    try:
        return (Path(raw_str) / "state.db").is_file()
    except OSError:
        return False


def _add_subitem_column(conn: sqlite3.Connection) -> None:
    def missing() -> bool:
        return "subitem" not in {str(r["name"]).lower() for r in conn.execute("PRAGMA table_info(stage_gates);")}

    if not _retry_locked(missing):
        return
    _begin_immediate(conn)
    try:
        if missing():
            conn.execute("ALTER TABLE stage_gates ADD COLUMN subitem TEXT DEFAULT NULL;")
        conn.execute("COMMIT;")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise


class _Borrowed:
    """The connection of the transaction that is already open on this thread; closing it is the owner's job."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def close(self) -> None:
        pass


_TX = threading.local()


def _open_tx(project_dir: str | os.PathLike[str]) -> sqlite3.Connection | None:
    held = getattr(_TX, "held", None)
    return held[1] if held and held[0] == Path(project_dir).resolve() else None


@contextmanager
def transaction(project_dir: str | os.PathLike[str]):
    """Everything recorded inside lands together or not at all; reads inside see it before the commit."""
    if _open_tx(project_dir) is not None:
        yield
        return
    if getattr(_TX, "held", None):
        raise RuntimeError("a transaction on another project is open on this thread")
    p_dir = _assert_safe_write_dir(project_dir, forbid_deliver_dir=True)
    conn = connect(p_dir, init_schema=True)
    try:
        _begin_immediate(conn)
        _TX.held = (Path(project_dir).resolve(), conn)
        try:
            yield
            _retry_locked(lambda: conn.execute("COMMIT;"))
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            _TX.held = None
        _print_state(p_dir, conn)
    finally:
        conn.close()


@contextmanager
def item(project_dir: str | os.PathLike[str]):
    """One part of an open transaction that may fail by itself: what it wrote goes, the rest stays."""
    conn = _open_tx(project_dir)
    if conn is None:
        raise RuntimeError("item() needs an open transaction")
    conn.execute("SAVEPOINT item;")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO item;")
        conn.execute("RELEASE item;")
        raise
    conn.execute("RELEASE item;")


def _print_state(p_dir: Path, conn: sqlite3.Connection) -> None:
    """STATE.md is only a printout. The ledger is committed by now, so a page that cannot be written must not look like a failed booking."""
    try:
        _export_state_md_with_conn(p_dir, conn)
    except (OSError, ValueError) as exc:
        print(f"STATE.md 没写成，账本没事，下次再写：{exc}", file=sys.stderr)


def connect(project_dir: str | os.PathLike[str], *, init_schema: bool = True) -> sqlite3.Connection:
    """Open per-project `<project_dir>\\state.db` with exFAT-safe DELETE journal & FULL sync."""
    raw_str = str(project_dir).strip()
    is_memory = raw_str == ":memory:"
    shared = None if is_memory else _open_tx(project_dir)
    if shared is not None:
        return _Borrowed(shared)  # type: ignore[return-value]
    if is_memory:
        conn = sqlite3.connect(":memory:", timeout=30.0, isolation_level=None)
    elif init_schema:
        p_dir = _assert_safe_write_dir(project_dir, forbid_deliver_dir=True)
        p_dir.mkdir(parents=True, exist_ok=True)
        db_file = p_dir / "state.db"
        conn = sqlite3.connect(str(db_file), timeout=30.0, isolation_level=None)
    else:
        if not _db_exists(project_dir):
            raise FileNotFoundError(f"state.db does not exist in {project_dir}")
        db_file = (Path(raw_str) / "state.db").resolve()
        _roll_back(db_file)
        ro_uri = db_file.as_uri() + "?mode=ro"
        conn = sqlite3.connect(ro_uri, timeout=30.0, isolation_level=None, uri=True)

    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000;")
        if init_schema or is_memory:
            mode_row = _retry_locked(lambda: conn.execute("PRAGMA journal_mode=DELETE;").fetchone())
            mode = str(mode_row[0]).lower() if mode_row else ""
            expected_modes = ("delete", "memory") if is_memory else ("delete",)
            if mode not in expected_modes:
                raise RuntimeError(f"Refusing unsafe journal_mode={mode!r} on exFAT (expected 'delete')")
            conn.execute("PRAGMA synchronous=FULL;")
        else:
            mode_row = _retry_locked(lambda: conn.execute("PRAGMA journal_mode;").fetchone())
            mode = str(mode_row[0]).lower() if mode_row else ""
            if mode == "wal":
                raise RuntimeError(f"Refusing unsafe journal_mode={mode!r} on exFAT")
        conn.execute("PRAGMA foreign_keys=ON;")

        if init_schema:
            conn.execute("PRAGMA recursive_triggers=ON;")
            if not _retry_locked(lambda: _has_full_schema(conn)):
                if _retry_locked(lambda: _has_core_schema(conn)):
                    _add_subitem_column(conn)
                _begin_immediate(conn)
                try:
                    for stmt in _split_sql_statements(_SCHEMA_SQL):
                        conn.execute(stmt)
                    conn.execute("COMMIT;")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
            else:
                _add_subitem_column(conn)
        return conn
    except BaseException:
        conn.close()
        raise


def _split_sql_statements(script: str) -> list[str]:
    """Split schema SQL while keeping `BEGIN ... END;` trigger bodies intact."""
    stmts: list[str] = []
    buf: list[str] = []
    in_trigger = False
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        if stripped.upper().startswith("CREATE TRIGGER"):
            in_trigger = True
        buf.append(line)
        if in_trigger:
            if stripped.upper() == "END;":
                stmts.append("\n".join(buf))
                buf = []
                in_trigger = False
        elif stripped.endswith(";"):
            stmts.append("\n".join(buf))
            buf = []
    if buf:
        stmts.append("\n".join(buf))
    return stmts


def _append_event(
    conn: sqlite3.Connection,
    table_name: str,
    row_ref: str,
    recorded_utc: str,
    recorded_by: str,
) -> int:
    cur = conn.execute(
        "INSERT INTO events(table_name, row_ref, recorded_utc, recorded_by) VALUES (?, ?, ?, ?);",
        (table_name, str(row_ref), recorded_utc, recorded_by),
    )
    return int(cur.lastrowid)


def _resolve_project_id(
    conn: sqlite3.Connection,
    project_dir: str | os.PathLike[str],
    project: str | None = None,
) -> str:
    if project is not None and str(project).strip():
        return str(project).strip()
    row = conn.execute("SELECT project_id FROM project_meta ORDER BY rowid ASC LIMIT 1;").fetchone()
    if row is not None:
        return str(row["project_id"])
    return Path(project_dir).resolve().name


def _write_tx(
    project_dir: str | os.PathLike[str],
    fn: Callable[[sqlite3.Connection], Any],
) -> Any:
    """Execute `fn(conn)` inside `BEGIN IMMEDIATE`, COMMIT first, then atomically export `STATE.md`."""
    held = None if str(project_dir).strip() == ":memory:" else _open_tx(project_dir)
    if held is not None:
        return fn(held)
    p_dir = _assert_safe_write_dir(project_dir, forbid_deliver_dir=True)
    conn = connect(p_dir, init_schema=True)
    try:
        _begin_immediate(conn)
        try:
            result = fn(conn)
            _retry_locked(lambda: conn.execute("COMMIT;"))
        except BaseException:
            if conn.in_transaction:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
            raise
        _print_state(p_dir, conn)
        return result
    finally:
        conn.close()


def validate_quote(quote: str, *, require_human_substance: bool = True) -> str:
    """Validate verbatim user quote; reject empty or filler-only acknowledgments (Hard Rule 3)."""
    if not isinstance(quote, str):
        raise ValueError("quote must be a string")
    cleaned = quote.strip()
    if not cleaned:
        raise ValueError("批准原话不能为空 (Hard Rule 3)")
    if require_human_substance:
        norm = re.sub(r"[\s\.,，。!！\?？;；:：'\"“”‘’~～、\-_/\\()（）\[\]【】]+", "", cleaned).lower()
        if norm in _FILLER_QUOTES_NORMALIZED:
            raise ValueError(f"拒绝无效口头敷衍词作为批准原话: {quote!r} (Hard Rule 3)")
    return cleaned


def validate_eight_parts(eight_parts: Mapping[str, Any]) -> dict[str, str]:
    """Validate all 8 required magnification regions have non-empty observations or `'画外'`."""
    if not isinstance(eight_parts, Mapping):
        raise ValueError("eight_parts must be a mapping covering all 8 required regions")
    normalized: dict[str, str] = {}
    missing: list[str] = []
    invalid: list[str] = []
    forbidden_placeholders = {"", "未检查", "未看", "没看", "没看过", "待查", "todo", "tbd", "none", "null"}
    for part in EIGHT_PARTS:
        if part not in eight_parts:
            missing.append(part)
            continue
        raw_val = eight_parts[part]
        if not isinstance(raw_val, str):
            invalid.append(part)
            continue
        val = raw_val.strip()
        if not val or val.lower() in forbidden_placeholders:
            invalid.append(part)
            continue
        normalized[part] = val
    if missing or invalid:
        raise ValueError(
            f"八处放大检查不完整: 缺失={missing}, 无效/未填={invalid}; 必须覆盖 {list(EIGHT_PARTS)}"
        )
    return normalized


def _parse_delegate_gate(gate: str | int, scope: str) -> tuple[int, str | None]:
    raw = str(gate).strip()
    if not raw:
        raise ValueError("delegate gate must not be empty")
    if raw in _RENDER_AUTH_GATES or raw.lower() in ("still", "video"):
        raise ValueError(f"授权类型或非代办项 {raw!r} 不能作为流程闸门代办 (Hard Rule 1 & Section 二.1)")

    subitem: str | None = None
    if ":" in raw:
        left, right = raw.split(":", 1)
        raw = left.strip()
        subitem = right.strip() or None

    low = raw.lower()
    gate_num: int | None = None
    if raw in _CIRCLED_GATE_NUMS:
        gate_num = _CIRCLED_GATE_NUMS[raw]
    elif low.isdigit():
        gate_num = int(low)
    else:
        m = re.fullmatch(r"(?:gate|stage)_?(\d+)", low)
        if m:
            gate_num = int(m.group(1))
        elif raw in _STAGE_NAME_TO_NUM:
            gate_num = _STAGE_NAME_TO_NUM[raw]
            if raw in GATE_4_SUBITEM_ALIASES and subitem is None:
                subitem = GATE_4_SUBITEM_ALIASES[raw]
        elif low in _STAGE_NAME_TO_NUM:
            gate_num = _STAGE_NAME_TO_NUM[low]

    if gate_num is None or not (1 <= gate_num <= 9):
        raise ValueError(f"无法识别代办闸门编号: {gate!r}")
    if gate_num in NON_DELEGABLE_STAGE_GATES:
        raise ValueError(f"闸门 {gate_num}（5 定妆 / 6 视频 / 9 交付）必须由用户亲眼确认，严禁代办")
    if gate_num not in DELEGABLE_STAGE_GATES:
        raise ValueError(f"闸门 {gate_num} 不允许代办")
    if gate_num == 4 and subitem is not None:
        parts = [p.strip() for p in re.split(r"[,，/、+]+", subitem) if p.strip()]
        if not parts or any(p.lower() not in {"全部", "all", "*"} and p not in GATE_4_SUBITEM_ALIASES for p in parts):
            raise ValueError(f"闸门 4 代办细项无效: {subitem!r}，允许项为 {list(GATE_4_SUBITEMS)}")
        if any(p.lower() in {"全部", "all", "*"} for p in parts):
            subitem = None
        else:
            subitem = ",".join(sorted({GATE_4_SUBITEM_ALIASES[p] for p in parts}))
    if not str(scope).strip():
        raise ValueError("代办范围 scope 不能为空")
    return gate_num, subitem


def _validate_exception_args(
    gate: str,
    exception_item: str | None,
    output_sha256: str | None,
) -> tuple[str, str]:
    if not exception_item or not isinstance(exception_item, str) or not exception_item.strip():
        raise ValueError("破例必须明确指定 exception_item")
    item = exception_item.strip()
    gate_clean = str(gate).strip()
    for render_gate in (gate_clean, gate_clean.lower()):
        if render_gate in _RENDER_AUTH_GATES:
            raise ValueError(
                f"严禁对授权类型 {gate_clean!r} 破例（方案/出图/出视频不可临时破例）"
            )
    for candidate in (item, item.lower()):
        if candidate in FORBIDDEN_EXCEPTION_ITEMS:
            raise ValueError(
                f"严禁对 {candidate!r} 破例（方案/出图/出视频、art、selection、license_tier、"
                "is_trial、hash_mismatch 及硬规则 3/5/19/20 不可临时破例）"
            )
    if item not in ALLOWED_EXCEPTION_ITEMS:
        raise ValueError(
            f"exception_item={item!r} 不在允许破例的白名单内: {sorted(ALLOWED_EXCEPTION_ITEMS)}"
        )
    if not output_sha256 or str(output_sha256).strip() in ("", "无文件", "*"):
        raise ValueError("破例必须绑定单一具体文件的 output_sha256（只放行那一个文件的那一项）")
    sha = _normalize_sha256(output_sha256, "output_sha256")
    return item, sha


def _extract_input_refs(inputs_obj: Any) -> tuple[set[str], set[int]]:
    """Extract referenced input SHA-256s and upstream approval IDs from `inputs_json`."""
    shas: set[str] = set()
    dep_ids: set[int] = set()

    def _walk(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, int) and not isinstance(val, bool):
            dep_ids.add(val)
            return
        if isinstance(val, str):
            s = val.strip()
            low = s.lower()
            if re.fullmatch(r"[0-9a-f]{64}", low):
                shas.add(low)
                return
            m = re.fullmatch(r"(?:#|approval:|depends_on:)(\d+)", low)
            if m:
                dep_ids.add(int(m.group(1)))
            return
        if isinstance(val, Mapping):
            for k, v in val.items():
                kl = str(k).lower()
                if kl in ("approval_id", "depends_on", "depends_on_id", "parent_approval_id"):
                    if isinstance(v, int) and not isinstance(v, bool):
                        dep_ids.add(v)
                    elif isinstance(v, str) and v.strip().lstrip("#").isdigit():
                        dep_ids.add(int(v.strip().lstrip("#")))
                    elif isinstance(v, (list, tuple, set)):
                        for item in v:
                            _walk({"approval_id": item})
                else:
                    _walk(v)
            return
        if isinstance(val, (list, tuple, set)):
            for item in val:
                _walk(item)

    _walk(inputs_obj)
    return shas, dep_ids


def _artifact_ancestors_map(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """Return map `sha256 -> set of all transitive parent sha256s` from `artifacts`."""
    direct: dict[str, list[str]] = {}
    for row in conn.execute("SELECT sha256, kind, parent_sha256s_json FROM artifacts;").fetchall():
        try:
            parents = json.loads(row["parent_sha256s_json"] or "[]")
        except ValueError:
            parents = []
        if row["kind"] == "init_image":  # a repair starts from the old picture, but the user judges the repaired one by itself
            parents = []
        direct[str(row["sha256"]).lower()] = [
            str(p).strip().lower() for p in parents if isinstance(p, str) and str(p).strip()
        ]

    memo: dict[str, set[str]] = {}

    def _anc(sha: str, visiting: set[str]) -> set[str]:
        if sha in memo:
            return memo[sha]
        out: set[str] = set()
        for p in direct.get(sha, []):
            out.add(p)
            if p not in visiting:
                out |= _anc(p, visiting | {p})
        memo[sha] = out
        return out

    for k in list(direct):
        _anc(k, {k})
    return memo


def _approval_matches_target(
    app: Mapping[str, Any],
    shot: str | None = None,
    version: str | None = None,
) -> bool:
    """Match approval/exception target against requested `(shot, version)`.

    When `shot` (`req_shot`) or `version` (`req_ver`) is provided (non-empty), an approval/exception
    row with `rec_shot is None` or `rec_ver is None` does NOT match (except project-wide render-auth
    gates `'方案'`, `'出图'`, `'出视频'`).
    """
    req_shot = str(shot).strip() if (shot is not None and str(shot).strip()) else None
    req_ver = str(version).strip() if (version is not None and str(version).strip()) else None
    rec_shot = str(app.get("shot") or "").strip() or None
    rec_ver = str(app.get("version") or "").strip() or None
    gate_raw = str(app.get("gate") or "").strip()
    is_render_auth = app.get("kind") == "approval" and gate_raw in _RENDER_AUTH_GATES

    if req_shot is not None:
        if rec_shot is None:
            if not is_render_auth:
                return False
        elif rec_shot != req_shot:
            return False
    if req_ver is not None:
        if rec_ver is None:
            if not is_render_auth:
                return False
        elif rec_ver != req_ver:
            return False
    return True


def _replacement_covers_revoked(
    candidate: Mapping[str, Any],
    revoked: Mapping[str, Any],
) -> bool:
    """Return True iff `candidate` covers the entire `(shot, version)` scope of `revoked`."""
    inv_shot = str(revoked.get("shot") or "").strip() or None
    cand_shot = str(candidate.get("shot") or "").strip() or None
    inv_ver = str(revoked.get("version") or "").strip() or None
    cand_ver = str(candidate.get("version") or "").strip() or None

    # A single-shot/single-version approval cannot replace a revoked project-wide (shot=None / version=None) record.
    if inv_shot is None and cand_shot is not None:
        return False
    if inv_ver is None and cand_ver is not None:
        return False
    return _approval_matches_target(candidate, inv_shot, inv_ver)


def _revocation_slot_key(row: Mapping[str, Any]) -> str:
    kind = str(row.get("kind") or "").strip()
    if kind == "exception":
        return f"exception:{str(row.get('exception_item') or '').strip().lower()}"
    return f"{kind}:{_gate_group(str(row.get('gate') or ''))}"


def _empty_eval_approvals() -> dict[str, Any]:
    return {
        "active": [],
        "unverified": [],
        "revoked": [],
        "by_id": {},
        "revoked_ids": set(),
        "directly_revoked_ids": set(),
        "cascade_revoked_ids": set(),
        "revoked_output_shas": set(),
        "revoked_output_gate_groups": set(),
    }


_CARD_FOR_GATE: dict[int, str] = {
    1: "song", 2: "idea", 3: "animatic", 4: "sheets", 5: "still", 6: "clip", 7: "cut", 8: "fx", 9: "master",
}


def _gate_num(gate: str) -> int | None:
    m = re.match(r"gate:(\d)", _gate_group(gate))
    return int(m.group(1)) if m else None


def taken_back(policy: Iterable[Mapping[str, Any]]) -> tuple[set[int], dict[str, set[int]]]:
    """What he said was booked wrongly: (whole messages, single rows by table that another message of his had booked as well). The sentence that
    struck another may have been struck itself, later on: so the newest first."""
    policy = sorted((p for p in policy if p["key"] in ("unsaid", "struck")), key=lambda p: p["id"])
    unsaid: set[int] = set()
    for p in reversed(policy):
        if p["key"] == "unsaid" and p["word_id"] not in unsaid:
            unsaid.add(int(p["value"]))
    struck: dict[str, set[int]] = {}
    for p in reversed(policy):
        if p["key"] == "struck" and p["word_id"] not in unsaid and p["id"] not in struck.get("policy", ()):
            for table, ids in json.loads(p["value"]).items():
                struck.setdefault(table, set()).update(ids)
    return unsaid, struck


def _card_backs(conn: sqlite3.Connection, card_id: int | None, kinds: Sequence[str], sha: str | None, shot: str | None) -> bool:
    """True when the user's last word on this card, for this shot, is a yes or a pick, and the card really carried the file."""
    if card_id is None:
        return False
    card = conn.execute("SELECT kind, payload_json FROM cards WHERE id = ?;", (int(card_id),)).fetchone()
    if card is None or card["kind"] not in kinds:
        return False
    about = "" if shot in (None, "MASTER") else shot
    unsaid, struck = taken_back(conn.execute("SELECT * FROM policy WHERE key IN ('unsaid', 'struck');").fetchall())
    row = next((r for r in conn.execute("SELECT * FROM answers WHERE card_id = ? AND shot = ? ORDER BY id DESC;", (int(card_id), about)).fetchall()
                if r["word_id"] not in unsaid and r["id"] not in struck.get("answers", ())), None)
    if row is None:
        return False
    payload = json.loads(card["payload_json"])
    if row["verdict"] == "yes":
        return not sha or sha in payload.get("shas", [])
    return row["verdict"] == "pick" and any(i["label"] == row["pick"] and (not sha or sha in i["shas"]) for i in payload.get("items", []))


def _why_unbacked(conn: sqlite3.Connection, row: Mapping[str, Any], word_id: int | None, card_id: int | None) -> str | None:
    """Reason why a decision row of a real project has no user behind it; None when it is backed."""
    word = None if word_id is None else conn.execute("SELECT text FROM user_words WHERE id = ?;", (int(word_id),)).fetchone()
    if word is None or re.sub(r"\s+", "", str(row["quote"])) not in re.sub(r"\s+", "", word["text"]):
        return "没有核过的用户原话"
    sha = (row["output_sha256"] or "").strip().lower() or None
    if row.get("recorded_by") == AI_REVIEWER:
        import hand
        return None if hand.linked(conn, row, word_id, card_id) else "AI 定的这一步，和他点过头的代办卡、那张卡或实际文件对不上"
    if row["kind"] == "delegate":
        return None
    if row["kind"] == "exception":
        return None if _card_backs(conn, card_id, ("still", "clip", "master"), sha, row["shot"]) else "破例要连着用户回过的那张卡"
    num = _gate_num(str(row["gate"]))
    if num is None:
        return f"{row['gate']!r} 不是九个关口里的一个；显卡额度走 show gpu"
    if num > 4 or card_id is not None:
        return None if _card_backs(conn, card_id, (_CARD_FOR_GATE[num],), sha, row["shot"]) else f"第 {num} 关要连着用户点过头的卡，而且卡上有这个文件"
    return None


def _unverified_ids(conn: sqlite3.Connection, by_id: Mapping[int, Mapping[str, Any]]) -> set[int]:
    if not _strict(conn):
        return set()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'approval_words';").fetchone() is None:
        return set(by_id)
    links = {int(r["approval_id"]): r for r in conn.execute("SELECT * FROM approval_words;")}
    return {
        aid
        for aid, row in by_id.items()
        if row["kind"] != "revoke"
        and _why_unbacked(conn, row, *((links[aid]["word_id"], links[aid]["card_id"]) if aid in links else (None, None)))
    }


def _evaluate_approvals_conn(
    conn: sqlite3.Connection,
    project: str | None = None,
) -> dict[str, Any]:
    """Evaluate active vs directly-revoked vs cascade-revoked approvals."""
    if project is not None:
        rows = conn.execute(
            "SELECT * FROM approvals WHERE project = ? ORDER BY id ASC;", (project,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM approvals ORDER BY id ASC;").fetchall()

    anc_map = _artifact_ancestors_map(conn)
    by_id: dict[int, dict[str, Any]] = {}
    directly_revoked_by: dict[int, list[int]] = {}

    for r in rows:
        d = dict(r)
        aid = int(d["id"])
        try:
            parsed_inputs = json.loads(d["inputs_json"] or "[]")
        except ValueError:
            parsed_inputs = []
        in_shas, dep_ids = _extract_input_refs(parsed_inputs)
        out_sha = (d["output_sha256"] or "").strip().lower() or None
        if out_sha and out_sha in anc_map:
            in_shas |= anc_map[out_sha]
        for s in list(in_shas):
            if s in anc_map:
                in_shas |= anc_map[s]
        d["_input_shas"] = in_shas
        d["_dep_ids"] = dep_ids
        d["_out_sha"] = out_sha
        by_id[aid] = d
        if d["kind"] == "revoke" and d["revokes"] is not None:
            target = int(d["revokes"])
            if target in by_id and str(by_id[target].get("project") or "") == str(d.get("project") or ""):
                directly_revoked_by.setdefault(target, []).append(aid)

    directly_revoked_ids: set[int] = set(directly_revoked_by.keys()) & set(by_id.keys())
    invalid_ids: set[int] = set(directly_revoked_ids)
    # Map each invalidated approval id -> earliest revoke event id that invalidated it.
    invalid_since_id: dict[int, int] = {
        tid: min(directly_revoked_by[tid]) for tid in directly_revoked_ids
    }
    cascade_parent: dict[int, int] = {}

    changed = True
    while changed:
        changed = False
        for aid, d in by_id.items():
            if d["kind"] == "revoke" or aid in invalid_ids:
                continue
            # 1) Explicit approval-id dependency on an invalidated approval
            for dep in d["_dep_ids"]:
                if dep in invalid_ids:
                    invalid_ids.add(aid)
                    invalid_since_id[aid] = invalid_since_id[dep]
                    cascade_parent[aid] = dep
                    changed = True
                    break
            if aid in invalid_ids:
                continue
            # 2) Input SHA-256 (or artifact ancestor SHA-256) matches an invalidated approval's output_sha256
            for inv_id in list(invalid_ids):
                inv = by_id[inv_id]
                inv_sha = inv["_out_sha"]
                if not inv_sha:
                    continue
                # Cascade to downstream approvals referencing inv_sha that were recorded before the revocation
                # OR whenever inv_sha has no newer active unrevoked approval replacing inv.
                rev_event_id = invalid_since_id[inv_id]
                if inv_sha in d["_input_shas"] and d["_out_sha"] != inv_sha:
                    has_newer_replacement = any(
                        other["kind"] == inv["kind"]
                        and _gate_group(other["gate"]) == _gate_group(inv["gate"])
                        and (
                            inv["kind"] != "exception"
                            or str(other.get("exception_item") or "").strip().lower()
                            == str(inv.get("exception_item") or "").strip().lower()
                        )
                        and other["_out_sha"] == inv_sha
                        and _replacement_covers_revoked(other, inv)
                        and int(other["id"]) > rev_event_id
                        and int(other["id"]) < aid
                        and int(other["id"]) not in invalid_ids
                        for other in by_id.values()
                    )
                    if aid < rev_event_id or not has_newer_replacement:
                        invalid_ids.add(aid)
                        invalid_since_id[aid] = rev_event_id
                        cascade_parent[aid] = inv_id
                        changed = True
                        break

    cascade_revoked_ids = invalid_ids - directly_revoked_ids
    unverified_ids = _unverified_ids(conn, by_id)
    unverified_list: list[dict[str, Any]] = []
    active_list: list[dict[str, Any]] = []
    revoked_list: list[dict[str, Any]] = []
    public_by_id: dict[int, dict[str, Any]] = {}

    for aid, d in by_id.items():
        clean = {k: v for k, v in d.items() if not k.startswith("_")}
        if d["kind"] == "revoke":
            clean["effective_status"] = "revoke_record"
        elif aid in directly_revoked_ids:
            clean["effective_status"] = "revoked"
            clean["revoked_by"] = directly_revoked_by[aid]
            revoked_list.append(clean)
        elif aid in cascade_revoked_ids:
            clean["effective_status"] = "cascade_revoked"
            clean["cascade_from"] = cascade_parent.get(aid)
            revoked_list.append(clean)
        elif aid in unverified_ids:
            clean["effective_status"] = "unverified"
            unverified_list.append(clean)
        else:
            clean["effective_status"] = "active"
            active_list.append(clean)
        public_by_id[aid] = clean

    # Compute revocation per (output_sha256, gate_group / exception_item) so an unrelated active
    # approval (e.g. gate='sync_na' or render auth) NEVER masks a revoked Gate ⑤/⑥/⑨ approval.
    revoked_output_gate_groups: set[tuple[str, str]] = set()
    for r in revoked_list:
        r_raw = by_id[int(r["id"])]
        r_sha = r_raw["_out_sha"]
        if not r_sha:
            continue
        r_slot = _revocation_slot_key(r_raw)
        rev_since = invalid_since_id.get(int(r["id"]), int(r["id"]))
        replaced = any(
            by_id[int(a["id"])]["_out_sha"] == r_sha
            and _revocation_slot_key(by_id[int(a["id"])]) == r_slot
            and _replacement_covers_revoked(a, r_raw)
            and int(a["id"]) > rev_since
            for a in active_list
        )
        if not replaced:
            revoked_output_gate_groups.add((r_sha, r_slot))

    revoked_output_shas = {sha for (sha, _slot) in revoked_output_gate_groups}

    return {
        "active": active_list,
        "unverified": unverified_list,
        "revoked": revoked_list,
        "by_id": public_by_id,
        "revoked_ids": invalid_ids,
        "directly_revoked_ids": directly_revoked_ids,
        "cascade_revoked_ids": cascade_revoked_ids,
        "revoked_output_shas": revoked_output_shas,
        "revoked_output_gate_groups": revoked_output_gate_groups,
    }


def has_table(project_dir: str | os.PathLike[str], name: str) -> bool:
    """Look without touching: opening an old ledger for writing would migrate it."""
    if not _db_exists(project_dir):
        return False
    _roll_back(db_path(Path(project_dir)))
    conn = sqlite3.connect(f'{db_path(Path(project_dir)).resolve().as_uri()}?mode=ro', uri=True)
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None
    finally:
        conn.close()


def evaluate_approvals(
    project_dir: str | os.PathLike[str],
    project: str | None = None,
) -> dict[str, Any]:
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return _empty_eval_approvals()
    conn = connect(project_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return _empty_eval_approvals()
        proj = _resolve_project_id(conn, project_dir, project) if project is not None else None
        return _evaluate_approvals_conn(conn, proj)
    finally:
        conn.close()


def init_project(
    project_dir: str | os.PathLike[str],
    project_id: str | None = None,
    *,
    license_tier: str = "internal",
    rules_version: str = RULES_VERSION,
    recorded_by: str = "system",
) -> dict[str, Any]:
    """Initialize or update `project_meta` (refusing internal->release upgrade if internal artifacts exist)."""
    if license_tier not in LICENSE_TIERS:
        raise ValueError(f"license_tier must be one of {LICENSE_TIERS}, got {license_tier!r}")
    p_dir = Path(project_dir)
    known = None if project_id else get_project_meta(p_dir)  # one ledger, one film: a new name of the folder does not make a second one
    pid = (project_id or (known and known["project_id"]) or p_dir.resolve().name).strip()
    if not pid:
        raise ValueError("project_id must not be empty")

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        existing = conn.execute(
            "SELECT * FROM project_meta WHERE project_id = ?;", (pid,)
        ).fetchone()
        if existing is not None:
            if existing["license_tier"] != license_tier and license_tier == "release":
                # Trials never get into a film, and everything else is looked up again by its licence (rights.py). What cannot be undone is
                # a picture or a clip of her that was made for him alone.
                kinds = sorted(PICTURE_KINDS | CLIP_KINDS)
                bad = conn.execute(
                    f"SELECT sha256, path FROM artifacts WHERE license_tier != 'release' AND is_trial = 0 AND kind IN ({','.join('?' * len(kinds))}) LIMIT 1;", kinds
                ).fetchone()
                if bad is not None:
                    raise ValueError(
                        f"项目含 internal 资产 ({bad['path']} / {bad['sha256'][:12]})，不能直接升级为 release (12.4)"
                    )
            conn.execute(
                "UPDATE project_meta SET license_tier = ?, rules_version = ? WHERE project_id = ?;",
                (license_tier, rules_version, pid),
            )
        else:
            conn.execute(
                "INSERT INTO project_meta(project_id, license_tier, rules_version, created_utc) "
                "VALUES (?, ?, ?, ?);",
                (pid, license_tier, rules_version, now),
            )
        _append_event(conn, "project_meta", pid, now, recorded_by)
        row = conn.execute("SELECT * FROM project_meta WHERE project_id = ?;", (pid,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


def get_project_meta(project_dir: str | os.PathLike[str]) -> dict[str, Any] | None:
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return None
    conn = connect(project_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return None
        row = conn.execute("SELECT * FROM project_meta ORDER BY rowid ASC LIMIT 1;").fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


_CATALOG_CACHE: dict[str, dict[str, Any]] | None = None


def _load_catalog_assets() -> dict[str, dict[str, Any]]:
    global _CATALOG_CACHE
    if _CATALOG_CACHE is not None:
        return _CATALOG_CACHE
    out: dict[str, dict[str, Any]] = {}
    reg_path = DEFAULT_ROOT / "system" / "config" / "registry.json"
    if reg_path.is_file():
        try:
            data = json.loads(reg_path.read_text(encoding="utf-8-sig"))
            for k, v in (data.get("assets") or {}).items():
                if isinstance(v, Mapping):
                    out[str(k)] = dict(v)
        except (OSError, ValueError):
            pass
    chal_path = DEFAULT_ROOT / "system" / "config" / "challenger.json"
    if chal_path.is_file():
        try:
            chal = json.loads(chal_path.read_text(encoding="utf-8-sig"))
            if isinstance(chal, Mapping):
                cd = dict(chal)
                cd.setdefault("role", "candidate")
                cd.setdefault("release_ok", "待核")
                out.setdefault("video.v3", cd)
                out.setdefault("challenger", cd)
        except (OSError, ValueError):
            pass
    _CATALOG_CACHE = out
    return out


def _model_entry_blocks_release(model_key: str | None, info: Any) -> tuple[bool, str]:
    """Return `(blocks_release, reason)` requiring BOTH `release_ok == '可'` AND `role == 'production'`."""
    catalog = _load_catalog_assets()
    cat_row = catalog.get(str(model_key)) if model_key else None

    if isinstance(info, Mapping):
        rel_ok = info.get("release_ok")
        if rel_ok is None and cat_row is not None:
            rel_ok = cat_row.get("release_ok")
        role_val = info.get("role")
        if role_val is None and cat_row is not None:
            role_val = cat_row.get("role")
        if cat_row is not None:
            # Never allow caller metadata to launder a non-release or non-production catalog asset
            if cat_row.get("release_ok") != "可":
                rel_ok = cat_row.get("release_ok")
            if cat_row.get("role") != "production":
                role_val = cat_row.get("role")
        if rel_ok != "可":
            return True, f"release_ok={rel_ok!r} != '可'"
        if role_val != "production":
            return True, f"role={role_val!r} != 'production'"
        return False, ""

    if isinstance(info, str):
        # Could be either a release_ok value ('可'/'待核'/'不可') under model_key, or a model_key in a list
        if model_key is None and info in catalog:
            c = catalog[info]
            if c.get("release_ok") != "可":
                return True, f"release_ok={c.get('release_ok')!r} != '可'"
            if c.get("role") != "production":
                return True, f"role={c.get('role')!r} != 'production'"
            return False, ""
        if info != "可":
            return True, f"release_ok={info!r} != '可'"
        if cat_row is not None:
            if cat_row.get("release_ok") != "可":
                return True, f"release_ok={cat_row.get('release_ok')!r} != '可'"
            if cat_row.get("role") != "production":
                return True, f"role={cat_row.get('role')!r} != 'production'"
            return False, ""
        return True, "role=None != 'production'"

    return True, f"invalid_model_info={info!r}"


def _meta_blocks_release(meta: Mapping[str, Any]) -> bool:
    if (
        bool(meta.get("is_preview_watermark"))
        or bool(meta.get("unknown_lineage"))
        or bool(meta.get("used_noncommercial_models"))
    ):
        return True
    rel_ok = meta.get("release_ok")
    if rel_ok is not None and rel_ok != "可":
        return True
    top_role = meta.get("role")
    if top_role is not None and top_role != "production":
        return True
    model_keys = meta.get("model_keys")
    if isinstance(model_keys, (list, tuple)):
        for mk in model_keys:
            blocked, _ = _model_entry_blocks_release(None, str(mk))
            if blocked:
                return True
    models = meta.get("models")
    if isinstance(models, Mapping):
        for mk, info in models.items():
            blocked, _ = _model_entry_blocks_release(str(mk), info)
            if blocked:
                return True
    elif isinstance(models, (list, tuple)):
        for item in models:
            if isinstance(item, Mapping):
                mk_hint = str(item.get("key") or item.get("name") or "") or None
                blocked, _ = _model_entry_blocks_release(mk_hint, item)
            else:
                blocked, _ = _model_entry_blocks_release(None, item)
            if blocked:
                return True
    return False


_RELEASE_OK_RESTRICTIVENESS: dict[str, int] = {"可": 0, "待核": 1, "不可": 2}
_MONOTONIC_TRUE_FLAGS: tuple[str, ...] = (
    "is_preview_watermark",
    "unknown_lineage",
    "trial",
    "is_trial",
    "used_noncommercial_models",
)


def _more_restrictive_release_ok(a: Any, b: Any) -> Any:
    if a is None:
        return b
    if b is None:
        return a
    ra = _RELEASE_OK_RESTRICTIVENESS.get(str(a), 2)
    rb = _RELEASE_OK_RESTRICTIVENESS.get(str(b), 2)
    return a if ra >= rb else b


def _more_restrictive_role(a: Any, b: Any) -> Any:
    if a is None:
        return b
    if b is None:
        return a
    if str(a) != "production":
        return a
    if str(b) != "production":
        return b
    return "production"


def _merge_model_entry(old_val: Any, new_val: Any) -> Any:
    if isinstance(old_val, Mapping) and isinstance(new_val, Mapping):
        merged = dict(old_val)
        for k, v in new_val.items():
            merged[k] = v
        if "release_ok" in old_val or "release_ok" in new_val:
            merged["release_ok"] = _more_restrictive_release_ok(
                old_val.get("release_ok"), new_val.get("release_ok")
            )
        if "role" in old_val or "role" in new_val:
            merged["role"] = _more_restrictive_role(old_val.get("role"), new_val.get("role"))
        return merged
    if isinstance(old_val, Mapping) and not isinstance(new_val, Mapping):
        merged = dict(old_val)
        if isinstance(new_val, str):
            merged["release_ok"] = _more_restrictive_release_ok(old_val.get("release_ok"), new_val)
        return merged
    if not isinstance(old_val, Mapping) and isinstance(new_val, Mapping):
        merged = dict(new_val)
        if isinstance(old_val, str):
            merged["release_ok"] = _more_restrictive_release_ok(old_val, new_val.get("release_ok"))
        return merged
    return _more_restrictive_release_ok(old_val, new_val)


def _normalize_models_to_dict(models_obj: Any) -> dict[str, Any]:
    """Normalize `models` (whether Mapping or list/tuple) into a dict so records are never dropped on merge."""
    if models_obj is None:
        return {}
    if isinstance(models_obj, Mapping):
        return {str(k): v for k, v in models_obj.items()}
    if isinstance(models_obj, (list, tuple)):
        catalog = _load_catalog_assets()
        out: dict[str, Any] = {}
        for idx, item in enumerate(models_obj):
            if isinstance(item, str):
                mk = item.strip() or f"__model_{idx}"
                cat = catalog.get(mk)
                entry: Any = (
                    {"release_ok": cat.get("release_ok"), "role": cat.get("role")}
                    if cat is not None
                    else {"key": mk, "release_ok": "待核", "role": "unknown"}
                )
            elif isinstance(item, Mapping):
                mk = str(item.get("key") or item.get("name") or item.get("sha256") or f"__model_{idx}")
                entry = dict(item)
            else:
                mk = f"__invalid_model_{idx}"
                entry = item
            if mk in out:
                out[mk] = _merge_model_entry(out[mk], entry)
            else:
                out[mk] = entry
        return out
    return {"__raw_models__": models_obj}


def _merge_artifact_metadata(
    old_meta: Mapping[str, Any],
    new_meta: Mapping[str, Any],
) -> dict[str, Any]:
    """Deep-merge artifact metadata monotonically, preserving `models` and security taint flags."""
    merged: dict[str, Any] = dict(old_meta)
    for k, new_v in new_meta.items():
        if k == "models":
            old_m = old_meta.get("models")
            if old_m is not None or new_v is not None:
                comb_m = _normalize_models_to_dict(old_m)
                for mk, mv in _normalize_models_to_dict(new_v).items():
                    if mk in comb_m:
                        comb_m[mk] = _merge_model_entry(comb_m[mk], mv)
                    else:
                        comb_m[mk] = mv
                merged["models"] = comb_m
        elif k in merged and isinstance(merged[k], Mapping) and isinstance(new_v, Mapping):
            merged[k] = _merge_artifact_metadata(merged[k], new_v)
        elif k == "model_keys":
            old_mk = old_meta.get("model_keys")
            comb_keys: list[Any] = (
                list(old_mk)
                if isinstance(old_mk, (list, tuple))
                else ([old_mk] if old_mk is not None else [])
            )
            if isinstance(new_v, (list, tuple)):
                for item in new_v:
                    if item not in comb_keys:
                        comb_keys.append(item)
                merged["model_keys"] = comb_keys
            elif new_v is not None:
                if new_v not in comb_keys:
                    comb_keys.append(new_v)
                merged["model_keys"] = comb_keys
            elif old_mk is not None:
                merged["model_keys"] = comb_keys
        else:
            merged[k] = new_v

    for flag in _MONOTONIC_TRUE_FLAGS:
        if bool(old_meta.get(flag)):
            merged[flag] = True

    if "release_ok" in old_meta or "release_ok" in new_meta:
        merged["release_ok"] = _more_restrictive_release_ok(
            old_meta.get("release_ok"), new_meta.get("release_ok")
        )
    if "role" in old_meta or "role" in new_meta:
        merged["role"] = _more_restrictive_role(old_meta.get("role"), new_meta.get("role"))
    return merged


def _inspect_lineage_conn(conn: sqlite3.Connection, root_sha256: str) -> dict[str, Any]:
    sha = _normalize_sha256(root_sha256)
    row = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (sha,)).fetchone()
    if row is None:
        return {
            "registered": False,
            "sha256": sha,
            "unknown_ancestors": [sha],
            "is_trial": True,
            "trial_nodes": [],
            "license_tier": "internal",
            "internal_nodes": [],
            "non_release_model_nodes": [],
            "preview_watermark_nodes": [],
            "ancestors": [],
        }

    visited: set[str] = set()
    unknown_ancestors: list[str] = []
    trial_nodes: list[str] = []
    internal_nodes: list[str] = []
    non_release_model_nodes: list[str] = []
    preview_watermark_nodes: list[str] = []
    ancestors: list[str] = []

    def _dfs(cur_sha: str, is_root: bool) -> None:
        if cur_sha in visited:
            return
        visited.add(cur_sha)
        r = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (cur_sha,)).fetchone()
        if r is None:
            unknown_ancestors.append(cur_sha)
            return
        if not is_root:
            ancestors.append(cur_sha)
        if int(r["is_trial"]) != 0:
            trial_nodes.append(cur_sha)
        if r["license_tier"] != "release":
            internal_nodes.append(cur_sha)
        try:
            meta = json.loads(r["metadata_json"] or "{}")
        except ValueError:
            meta = {}
        if isinstance(meta, Mapping):
            if bool(meta.get("unknown_lineage")) and cur_sha not in unknown_ancestors:
                unknown_ancestors.append(cur_sha)
            if bool(meta.get("is_preview_watermark")) and cur_sha not in preview_watermark_nodes:
                preview_watermark_nodes.append(cur_sha)
            if _meta_blocks_release(meta):
                non_release_model_nodes.append(cur_sha)
        try:
            parents = json.loads(r["parent_sha256s_json"] or "[]")
        except ValueError:
            parents = []
        for p in parents:
            p_str = str(p).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", p_str):
                unknown_ancestors.append(str(p))
            else:
                _dfs(p_str, False)

    _dfs(sha, True)
    eff_trial = bool(trial_nodes)
    eff_tier = (
        "internal"
        if (unknown_ancestors or internal_nodes or non_release_model_nodes or preview_watermark_nodes)
        else "release"
    )
    return {
        "registered": True,
        "sha256": sha,
        "artifact": dict(row),
        "unknown_ancestors": unknown_ancestors,
        "is_trial": eff_trial,
        "trial_nodes": trial_nodes,
        "license_tier": eff_tier,
        "internal_nodes": internal_nodes,
        "non_release_model_nodes": non_release_model_nodes,
        "preview_watermark_nodes": preview_watermark_nodes,
        "ancestors": ancestors,
    }


def inspect_lineage(project_dir: str | os.PathLike[str], sha256: str) -> dict[str, Any]:
    sha = _normalize_sha256(sha256)
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return {
            "registered": False,
            "sha256": sha,
            "unknown_ancestors": [sha],
            "is_trial": True,
            "trial_nodes": [],
            "license_tier": "internal",
            "internal_nodes": [],
            "non_release_model_nodes": [],
            "preview_watermark_nodes": [],
            "ancestors": [],
        }
    conn = connect(project_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return {
                "registered": False,
                "sha256": sha,
                "unknown_ancestors": [sha],
                "is_trial": True,
                "trial_nodes": [],
                "license_tier": "internal",
                "internal_nodes": [],
                "non_release_model_nodes": [],
                "preview_watermark_nodes": [],
                "ancestors": [],
            }
        return _inspect_lineage_conn(conn, sha)
    finally:
        conn.close()


def register_artifact(
    project_dir: str | os.PathLike[str],
    *,
    path: str | os.PathLike[str],
    kind: str,
    sha256: str | None = None,
    is_trial: bool | int = False,
    license_tier: str = "internal",
    parent_sha256s: Iterable[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    recorded_by: str = "system",
) -> dict[str, Any]:
    """Register an artifact in `artifacts` with transitive `is_trial` and `license_tier` propagation."""
    if license_tier not in LICENSE_TIERS:
        raise ValueError(f"license_tier must be one of {LICENSE_TIERS}, got {license_tier!r}")
    kind_clean = str(kind).strip()
    if not kind_clean:
        raise ValueError("artifact kind must not be empty")

    p_dir = Path(project_dir)
    raw_path = Path(path)
    resolved_candidate = raw_path if raw_path.is_absolute() else (p_dir / raw_path)
    if sha256 is None:
        if not resolved_candidate.is_file():
            raise FileNotFoundError(f"Artifact file not found on disk: {resolved_candidate}")
        sha = sha256_file(resolved_candidate)
    else:
        sha = _normalize_sha256(sha256, "sha256")
        if resolved_candidate.is_file():
            disk_sha = sha256_file(resolved_candidate)
            if disk_sha != sha:
                raise ValueError(
                    f"register_artifact hash mismatch for {resolved_candidate}: disk={disk_sha} != arg={sha}"
                )

    parents_norm: list[str] = []
    for p in parent_sha256s or ():
        p_norm = _normalize_sha256(p, "parent_sha256")
        if p_norm == sha:
            raise ValueError("artifact cannot list itself as parent_sha256")
        if p_norm not in parents_norm:
            parents_norm.append(p_norm)

    meta_dict = dict(metadata) if metadata is not None else {}
    self_trial = 1 if bool(is_trial) else 0

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        existing = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (sha,)).fetchone()

        merged_parents: list[str] = []
        if existing is not None:
            try:
                old_parents_raw = json.loads(existing["parent_sha256s_json"] or "[]")
            except ValueError:
                old_parents_raw = []
            for p_old in old_parents_raw:
                if isinstance(p_old, str):
                    p_clean = p_old.strip().lower()
                    if p_clean and p_clean != sha and p_clean not in merged_parents:
                        merged_parents.append(p_clean)
        for p_new in parents_norm:
            if p_new not in merged_parents:
                merged_parents.append(p_new)

        if existing is not None:
            try:
                old_meta_raw = json.loads(existing["metadata_json"] or "{}")
            except ValueError:
                old_meta_raw = {}
            old_meta = old_meta_raw if isinstance(old_meta_raw, Mapping) else {}
            merged_meta = _merge_artifact_metadata(old_meta, meta_dict)
        else:
            merged_meta = dict(meta_dict)

        eff_trial = self_trial
        eff_tier = license_tier
        if _meta_blocks_release(merged_meta):
            eff_tier = "internal"

        for p_sha in merged_parents:
            p_info = _inspect_lineage_conn(conn, p_sha)
            if not p_info["registered"] or p_info["unknown_ancestors"]:
                # Missing parent taints license_tier to internal; gates will also reject unknown_lineage!
                eff_tier = "internal"
            if p_info["is_trial"]:
                eff_trial = 1
            if p_info["license_tier"] != "release":
                eff_tier = "internal"

        if existing is not None:
            if int(existing["is_trial"]) == 1 and self_trial == 0:
                raise ValueError("试拍产物不能转正: 已标记 is_trial=1 的文件不可改为 0 (Section 六.2)")
            eff_trial = max(int(existing["is_trial"]), eff_trial)
            if existing["license_tier"] == "internal" or eff_tier == "internal":
                eff_tier = "internal"
            conn.execute(
                "UPDATE artifacts SET path = ?, kind = ?, is_trial = ?, license_tier = ?, "
                "parent_sha256s_json = ?, metadata_json = ? WHERE sha256 = ?;",
                (
                    str(path),
                    kind_clean,
                    eff_trial,
                    eff_tier,
                    json.dumps(merged_parents, ensure_ascii=False),
                    json.dumps(merged_meta, ensure_ascii=False),
                    sha,
                ),
            )
        else:
            conn.execute(
                "INSERT INTO artifacts("
                "sha256, path, kind, is_trial, license_tier, parent_sha256s_json, metadata_json, created_utc"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                (
                    sha,
                    str(path),
                    kind_clean,
                    eff_trial,
                    eff_tier,
                    json.dumps(merged_parents, ensure_ascii=False),
                    json.dumps(merged_meta, ensure_ascii=False),
                    now,
                ),
            )
        _append_event(conn, "artifacts", sha, now, recorded_by)
        row = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (sha,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


def get_artifact(project_dir: str | os.PathLike[str], sha256: str) -> dict[str, Any] | None:
    sha = _normalize_sha256(sha256)
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return None
    conn = connect(project_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return None
        row = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (sha,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _validate_na_entry(
    conn: sqlite3.Connection,
    project: str,
    file_sha256: str,
    field_name: str,
    raw_entry: Any,
    fallback_approval_id: int | None,
    eval_cache: dict[str, Any],
    shot: str | None = None,
    version: str | None = None,
) -> dict[str, Any]:
    reason = ""
    app_id: int | None = fallback_approval_id
    if isinstance(raw_entry, Mapping):
        reason = str(raw_entry.get("reason", "")).strip()
        if raw_entry.get("approval_id") is not None:
            app_id = int(raw_entry["approval_id"])
    elif isinstance(raw_entry, str):
        reason = raw_entry.strip()

    if not reason or reason in ("未检查", "未看", "没看", "不适用"):
        raise ValueError(
            f"{field_name}='不适用' 必须填写具体非空原因（不能用 '不适用' 代替 '未检查'）"
        )
    if app_id is None:
        raise ValueError(f"{field_name}='不适用' 必须附带有效的用户批准 ID (approval_id)")

    app = eval_cache["by_id"].get(int(app_id))
    if app is None:
        raise ValueError(f"{field_name}='不适用' 引用的 approval_id={app_id} 不存在")
    if app["effective_status"] != "active":
        raise ValueError(f"{field_name}='不适用' 引用的 approval_id={app_id} 已被撤销或失效")
    if app["kind"] != "approval":
        raise ValueError(f"{field_name}='不适用' 必须绑定用户直接 approval，不能用 {app['kind']}")
    if app["output_sha256"] and app["output_sha256"].strip().lower() != file_sha256:
        raise ValueError(
            f"{field_name}='不适用' 引用的 approval_id={app_id} 绑定哈希与当前文件不符"
        )
    if not _approval_matches_target(app, shot, version):
        raise ValueError(
            f"{field_name}='不适用' 引用的 approval_id={app_id} 绑定镜头/版本与当前 {shot}/{version} 不符"
        )
    return {"reason": reason, "approval_id": int(app_id)}


def record_version_state(
    project_dir: str | os.PathLike[str],
    *,
    shot: str,
    version: str,
    file_sha256: str | None = None,
    file_path: str | os.PathLike[str] | None = None,
    project: str | None = None,
    execution: str | None = None,
    identity: str | None = None,
    geometry: str | None = None,
    art: str | None = None,
    sync: str | None = None,
    selection: str | None = None,
    delivery: str | None = None,
    eight_parts: Mapping[str, Any] | None = None,
    full_speed_watched: bool | int | None = None,
    p0_open_count: int | None = None,
    hard_checks: Mapping[str, Any] | None = None,
    na_reasons: Mapping[str, Any] | None = None,
    na_approval_ids: Mapping[str, int] | None = None,
    approval_id: int | None = None,
    reset_prior_checks: bool = False,
    recorded_by: str = "system",
) -> dict[str, Any]:
    """Append an immutable event row to `version_states`.

    Unpassed fields carry forward ONLY from the latest row matching the EXACT SAME
    `(project, shot, version, file_sha256)`. Changing `file_sha256` by even 1 byte
    starts from unapproved defaults (`未跑`/`未检查`/`未看`/`未选`/`未交付`).
    """
    shot_clean = str(shot).strip()
    ver_clean = str(version).strip()
    rec_by = str(recorded_by).strip()
    if not shot_clean or not ver_clean or not rec_by:
        raise ValueError("shot, version, and recorded_by must be non-empty")

    p_dir = Path(project_dir)
    if file_sha256 is None:
        if file_path is None:
            raise ValueError("record_version_state requires file_sha256 or file_path")
        fp = Path(file_path)
        resolved = fp if fp.is_absolute() else (p_dir / fp)
        sha = sha256_file(resolved)
    else:
        sha = _normalize_sha256(file_sha256, "file_sha256")
        if file_path is not None:
            fp = Path(file_path)
            resolved = fp if fp.is_absolute() else (p_dir / fp)
            if resolved.is_file() and sha256_file(resolved) != sha:
                raise ValueError(f"file_path on-disk sha256 does not match file_sha256 for {resolved}")

    # Machine screeners may only block or mark review, never auto-approve (16.1: 机器只能拦，不能放行).
    if rec_by.lower() in ("auto", "machine", "l0", "qc_auto"):
        if art == "通过" or selection == "入选" or "你确认" in (identity, geometry, sync):
            raise ValueError("机器质检只能拦截或标待你看，严禁自动写 '你确认' / '通过' / '入选'")

    eight_norm = validate_eight_parts(eight_parts) if eight_parts is not None else None

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        proj = _resolve_project_id(conn, p_dir, project)
        prior = None
        if not reset_prior_checks:
            prior = conn.execute(
                "SELECT * FROM version_states WHERE project = ? AND shot = ? AND version = ? "
                "AND file_sha256 = ? ORDER BY id DESC LIMIT 1;",
                (proj, shot_clean, ver_clean, sha),
            ).fetchone()

        eff_execution = execution if execution is not None else (prior["execution"] if prior else "未跑")
        eff_identity = identity if identity is not None else (prior["identity"] if prior else "未检查")
        eff_geometry = geometry if geometry is not None else (prior["geometry"] if prior else "未检查")
        eff_art = art if art is not None else (prior["art"] if prior else "未看")
        eff_sync = sync if sync is not None else (prior["sync"] if prior else "未检查")
        eff_selection = selection if selection is not None else (prior["selection"] if prior else "未选")
        eff_delivery = delivery if delivery is not None else (prior["delivery"] if prior else "未交付")

        claims = [
            name
            for name, claimed in (
                ("你确认", "你确认" in (identity, geometry, sync)),
                ("通过", art == "通过"),
                ("入选", selection == "入选"),
                ("看过", bool(full_speed_watched)),
                ("已交付", delivery == "已交付"),
            )
            if claimed
        ]
        if claims and _strict(conn) and not any(
            a["kind"] == "approval" and (a["output_sha256"] or "").lower() == sha and _gate_num(str(a["gate"])) in NON_DELEGABLE_STAGE_GATES
            for a in _evaluate_approvals_conn(conn, proj)["active"]
        ):
            raise ValueError(f"不能写“{'、'.join(claims)}”：这个文件没有用户点过头的卡（⑤⑥⑨）")

        if eff_execution not in EXECUTION_VALUES:
            raise ValueError(f"invalid execution={eff_execution!r}, allowed={EXECUTION_VALUES}")
        for fname, fval in (("identity", eff_identity), ("geometry", eff_geometry), ("sync", eff_sync)):
            if fval not in CHECK_VALUES:
                raise ValueError(f"invalid {fname}={fval!r}, allowed={CHECK_VALUES}")
        if eff_art not in ART_VALUES:
            raise ValueError(f"invalid art={eff_art!r}, allowed={ART_VALUES}")
        if eff_selection not in SELECTION_VALUES:
            raise ValueError(f"invalid selection={eff_selection!r}, allowed={SELECTION_VALUES}")
        if eff_delivery not in DELIVERY_VALUES:
            raise ValueError(f"invalid delivery={eff_delivery!r}, allowed={DELIVERY_VALUES}")

        if eight_norm is not None:
            eff_eight_json: str | None = json.dumps(eight_norm, ensure_ascii=False)
        else:
            eff_eight_json = prior["eight_parts_json"] if prior else None

        if full_speed_watched is not None:
            eff_watched = 1 if bool(full_speed_watched) else 0
        else:
            eff_watched = int(prior["full_speed_watched"]) if prior else 0

        if p0_open_count is not None:
            if int(p0_open_count) < 0:
                raise ValueError("p0_open_count must be >= 0")
            eff_p0 = int(p0_open_count)
        else:
            eff_p0 = int(prior["p0_open_count"]) if prior else 0

        prior_hard: dict[str, Any] = {}
        if prior and prior["hard_checks_json"]:
            try:
                prior_hard = json.loads(prior["hard_checks_json"])
            except ValueError:
                prior_hard = {}
        merged_hard = dict(prior_hard)
        if hard_checks is not None:
            merged_hard.update(dict(hard_checks))

        prior_na: dict[str, Any] = {}
        if prior and prior["na_reasons_json"]:
            try:
                prior_na = json.loads(prior["na_reasons_json"])
            except ValueError:
                prior_na = {}
        raw_na = dict(prior_na)
        if na_reasons is not None:
            raw_na.update(dict(na_reasons))

        validated_na: dict[str, Any] = {}
        if "不适用" in (eff_identity, eff_geometry, eff_sync):
            eval_cache = _evaluate_approvals_conn(conn, proj)
            for fname, fval in (("identity", eff_identity), ("geometry", eff_geometry), ("sync", eff_sync)):
                if fval == "不适用":
                    fb_id = (na_approval_ids or {}).get(fname, approval_id)
                    validated_na[fname] = _validate_na_entry(
                        conn,
                        proj,
                        sha,
                        fname,
                        raw_na.get(fname),
                        fb_id,
                        eval_cache,
                        shot=shot_clean,
                        version=ver_clean,
                    )

        cur = conn.execute(
            "INSERT INTO version_states("
            "project, shot, version, file_sha256, execution, identity, geometry, art, sync, "
            "selection, delivery, eight_parts_json, full_speed_watched, p0_open_count, "
            "hard_checks_json, na_reasons_json, recorded_utc, recorded_by"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (
                proj,
                shot_clean,
                ver_clean,
                sha,
                eff_execution,
                eff_identity,
                eff_geometry,
                eff_art,
                eff_sync,
                eff_selection,
                eff_delivery,
                eff_eight_json,
                eff_watched,
                eff_p0,
                json.dumps(merged_hard, ensure_ascii=False),
                json.dumps(validated_na, ensure_ascii=False),
                now,
                rec_by,
            ),
        )
        row_id = int(cur.lastrowid)
        _append_event(conn, "version_states", str(row_id), now, rec_by)
        row = conn.execute("SELECT * FROM version_states WHERE id = ?;", (row_id,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


append_version_state = record_version_state


def get_latest_version_state(
    project_dir: str | os.PathLike[str],
    *,
    shot: str,
    version: str | None = None,
    file_sha256: str | None = None,
    project: str | None = None,
) -> dict[str, Any] | None:
    sha = _normalize_sha256(file_sha256, "file_sha256") if file_sha256 is not None else None
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return None
    conn = connect(project_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return None
        proj = _resolve_project_id(conn, project_dir, project)
        clauses = ["project = ?", "shot = ?"]
        params: list[Any] = [proj, str(shot).strip()]
        if version is not None and str(version).strip():
            clauses.append("version = ?")
            params.append(str(version).strip())
        if sha is not None:
            clauses.append("file_sha256 = ?")
            params.append(sha)
        row = conn.execute(
            f"SELECT * FROM version_states WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT 1;",
            tuple(params),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def record_approval(
    project_dir: str | os.PathLike[str],
    *,
    gate: str | int,
    scope: str,
    quote: str,
    recorded_by: str,
    kind: str = "approval",
    project: str | None = None,
    shot: str | None = None,
    version: str | None = None,
    inputs: Sequence[Any] | Mapping[str, Any] | None = None,
    output_sha256: str | None = None,
    exception_item: str | None = None,
    rules_version: str = RULES_VERSION,
    word_id: int | None = None,
    card_id: int | None = None,
) -> dict[str, Any]:
    """Append an approval, delegation, or exception row to `approvals`.

    In a real project the row is refused unless `word_id` (and `card_id` for gates 5, 6, 9) back it; flow.py supplies them.
    """
    if kind not in ("approval", "delegate", "exception"):
        if kind == "revoke":
            raise ValueError("Use revoke(project_dir, approval_id, quote, recorded_by) for revocations")
        raise ValueError(f"invalid approval kind={kind!r}")

    # Words behind a card were read against that card; "OK" is an answer there. Bare quotes still need substance.
    cleaned_quote = validate_quote(quote, require_human_substance=word_id is None)
    rec_by = str(recorded_by).strip()
    if not rec_by:
        raise ValueError("recorded_by must not be empty")
    if rec_by.lower() in ("auto", "machine", "l0", "qc_auto"):
        raise ValueError("机器程序不能自行写入用户批准/代办/破例")

    gate_str = str(gate).strip()
    scope_str = str(scope).strip()
    if not gate_str or not scope_str:
        raise ValueError("gate and scope must not be empty")

    eff_exc_item: str | None = None
    eff_out_sha: str | None = None

    if kind == "delegate":
        _parse_delegate_gate(gate_str, scope_str)
        if exception_item is not None:
            raise ValueError("delegate row cannot set exception_item")
        if output_sha256 is not None and str(output_sha256).strip() not in ("", "无文件"):
            eff_out_sha = _normalize_sha256(output_sha256, "output_sha256")
        elif output_sha256 is not None:
            eff_out_sha = None
    elif kind == "exception":
        eff_exc_item, eff_out_sha = _validate_exception_args(gate_str, exception_item, output_sha256)
    else:
        # kind == 'approval'
        if exception_item is not None:
            raise ValueError("regular approval cannot set exception_item (use kind='exception')")
        if output_sha256 is not None and str(output_sha256).strip() not in ("", "无文件"):
            eff_out_sha = _normalize_sha256(output_sha256, "output_sha256")
        else:
            # Selection/final/delivery gates require binding to a concrete output_sha256!
            if (
                gate_str in _STILL_SELECTION_GATES
                or gate_str.lower() in _STILL_SELECTION_GATES
                or gate_str in _CLIP_SELECTION_GATES
                or gate_str.lower() in _CLIP_SELECTION_GATES
                or gate_str in _MASTER_DELIVER_GATES
                or gate_str.lower() in _MASTER_DELIVER_GATES
            ):
                raise ValueError(f"闸门 {gate_str!r} 的批准必须绑定具体文件的 output_sha256")
            eff_out_sha = None

    inputs_payload = list(inputs) if isinstance(inputs, (list, tuple, set)) else (
        dict(inputs) if isinstance(inputs, Mapping) else ([] if inputs is None else [inputs])
    )
    inputs_json = json.dumps(inputs_payload, ensure_ascii=False)

    p_dir = Path(project_dir)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        proj = _resolve_project_id(conn, p_dir, project)
        if _strict(conn):
            why = _why_unbacked(
                conn, {"kind": kind, "gate": gate_str, "shot": shot, "output_sha256": eff_out_sha, "quote": cleaned_quote, "recorded_by":rec_by, "exception_item":exception_item}, word_id, card_id
            )
            if not why and kind == "approval" and card_id is None:
                why = "批准要连着用户回过的卡"
            if why:
                raise ValueError(f"不能记这条批准：{why}。先 LMV.cmd show 做卡给用户看；他回话以后程序自己记")
        cur = conn.execute(
            "INSERT INTO approvals("
            "revokes, kind, project, shot, version, gate, scope, inputs_json, "
            "output_sha256, exception_item, rules_version, quote, recorded_utc, recorded_by"
            ") VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (
                kind,
                proj,
                str(shot).strip() if shot is not None else None,
                str(version).strip() if version is not None else None,
                gate_str,
                scope_str,
                inputs_json,
                eff_out_sha,
                eff_exc_item,
                str(rules_version),
                cleaned_quote,
                now,
                rec_by,
            ),
        )
        aid = int(cur.lastrowid)
        if word_id is not None:
            conn.execute("INSERT INTO approval_words(approval_id, word_id, card_id) VALUES (?, ?, ?);", (aid, word_id, card_id))
        _append_event(conn, "approvals", str(aid), now, rec_by)
        row = conn.execute("SELECT * FROM approvals WHERE id = ?;", (aid,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


def approve(project_dir: str | os.PathLike[str], **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("kind", "approval")
    return record_approval(project_dir, **kwargs)


def delegate(project_dir: str | os.PathLike[str], **kwargs: Any) -> dict[str, Any]:
    kwargs["kind"] = "delegate"
    return record_approval(project_dir, **kwargs)


def grant_exception(project_dir: str | os.PathLike[str], **kwargs: Any) -> dict[str, Any]:
    kwargs["kind"] = "exception"
    return record_approval(project_dir, **kwargs)


def revoke(
    project_dir: str | os.PathLike[str],
    approval_id: int,
    quote: str,
    recorded_by: str,
    *,
    project: str | None = None,
    word_id: int | None = None,
) -> dict[str, Any]:
    """Append a `kind='revoke', revokes=approval_id` row; downstream approvals cascade-invalidate."""
    target_id = int(approval_id)
    cleaned_quote = validate_quote(quote, require_human_substance=word_id is None)
    rec_by = str(recorded_by).strip()
    if not rec_by:
        raise ValueError("recorded_by must not be empty")

    p_dir = Path(project_dir)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        target = conn.execute("SELECT * FROM approvals WHERE id = ?;", (target_id,)).fetchone()
        if target is None:
            raise ValueError(f"cannot revoke non-existent approval_id={target_id}")
        if target["kind"] == "revoke":
            raise ValueError(f"approval_id={target_id} is already a revoke record")
        expected_proj = _resolve_project_id(conn, p_dir, project)
        target_proj = str(target["project"] or "").strip()
        if target_proj != expected_proj:
            raise ValueError(
                f"cross_project_revoke_forbidden: approval_id={target_id} 属于项目 {target_proj!r}，不能在项目 {expected_proj!r} 中撤销"
            )
        proj = target_proj
        cur = conn.execute(
            "INSERT INTO approvals("
            "revokes, kind, project, shot, version, gate, scope, inputs_json, "
            "output_sha256, exception_item, rules_version, quote, recorded_utc, recorded_by"
            ") VALUES (?, 'revoke', ?, ?, ?, ?, ?, '[]', ?, NULL, ?, ?, ?, ?);",
            (
                target_id,
                proj,
                target["shot"],
                target["version"],
                target["gate"],
                f"revoke:{target_id}",
                target["output_sha256"],
                target["rules_version"],
                cleaned_quote,
                now,
                rec_by,
            ),
        )
        rid = int(cur.lastrowid)
        if word_id is not None:
            conn.execute("INSERT INTO approval_words(approval_id, word_id) VALUES (?, ?);", (rid, word_id))
        _append_event(conn, "approvals", f"revoke:{rid}->{target_id}", now, rec_by)
        row = conn.execute("SELECT * FROM approvals WHERE id = ?;", (rid,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


def record_stage_gate(
    project_dir: str | os.PathLike[str],
    *,
    gate_num: int,
    status: str,
    approval_id: int | None = None,
    note: str | None = None,
    project: str | None = None,
    recorded_by: str = "system",
    subitem: str | None = None,
) -> dict[str, Any]:
    gnum = int(gate_num)
    if not (1 <= gnum <= 9):
        raise ValueError(f"gate_num must be between 1 and 9, got {gnum}")
    st = str(status).strip()
    if not st:
        raise ValueError("status must not be empty")
    eff_subitem: str | None = None
    if subitem is not None:
        sub_clean = str(subitem).strip()
        if sub_clean:
            if gnum == 4:
                if sub_clean.lower() in ("全部", "all", "*"):
                    eff_subitem = None
                elif sub_clean in GATE_4_SUBITEM_ALIASES:
                    eff_subitem = GATE_4_SUBITEM_ALIASES[sub_clean]
                else:
                    raise ValueError(f"闸门 4 子项无效: {subitem!r}，允许项为 {list(GATE_4_SUBITEMS)}")
            else:
                eff_subitem = sub_clean
    p_dir = Path(project_dir)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        proj = _resolve_project_id(conn, p_dir, project)
        if st not in STAGE_STATUS:
            raise ValueError(f"关口状态只能是 {'、'.join(STAGE_STATUS)}，不能写 {st!r}")
        if st in STAGE_PASSED:
            if approval_id is None:
                raise ValueError(f"闸门 {gnum} 标记为 {st!r} 必须关联有效的 approval_id")
            ev = _evaluate_approvals_conn(conn, proj)
            app = ev["by_id"].get(int(approval_id))
            if app is None or app["effective_status"] != "active":
                raise ValueError(f"闸门 {gnum} 引用的 approval_id={approval_id} 不存在或已撤销")
            if _gate_num(str(app["gate"])) != gnum:
                raise ValueError(f"闸门 {gnum} 不能用 {app['gate']!r} 的批准 #{approval_id} 放行")
            if gnum in NON_DELEGABLE_STAGE_GATES and app["kind"] != "approval":
                raise ValueError(f"闸门 {gnum} 不能使用代办或破例通过，必须为用户直接 approval")
        cur = conn.execute(
            "INSERT INTO stage_gates(project, gate_num, subitem, status, approval_id, note, recorded_utc) "
            "VALUES (?, ?, ?, ?, ?, ?, ?);",
            (proj, gnum, eff_subitem, st, int(approval_id) if approval_id is not None else None, note, now),
        )
        sid = int(cur.lastrowid)
        _append_event(conn, "stage_gates", str(sid), now, recorded_by)
        row = conn.execute("SELECT * FROM stage_gates WHERE id = ?;", (sid,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


def record_experiment(
    project_dir: str | os.PathLike[str],
    *,
    exp_id: str,
    hypothesis: str | None = None,
    params: Mapping[str, Any] | None = None,
    result: Mapping[str, Any] | None = None,
    verdict: str | None = None,
    project: str | None = None,
    recorded_by: str = "system",
) -> dict[str, Any]:
    eid = str(exp_id).strip()
    if not eid:
        raise ValueError("exp_id must not be empty")
    p_dir = Path(project_dir)

    def _op(conn: sqlite3.Connection) -> dict[str, Any]:
        now = utc_now_iso()
        proj = _resolve_project_id(conn, p_dir, project)
        cur = conn.execute(
            "INSERT INTO experiments(project, exp_id, hypothesis, params_json, result_json, verdict, recorded_utc) "
            "VALUES (?, ?, ?, ?, ?, ?, ?);",
            (
                proj,
                eid,
                hypothesis,
                json.dumps(dict(params), ensure_ascii=False) if params is not None else None,
                json.dumps(dict(result), ensure_ascii=False) if result is not None else None,
                verdict,
                now,
            ),
        )
        rid = int(cur.lastrowid)
        _append_event(conn, "experiments", str(rid), now, recorded_by)
        row = conn.execute("SELECT * FROM experiments WHERE id = ?;", (rid,)).fetchone()
        return dict(row)

    return _write_tx(p_dir, _op)


def _get_last_event_id_conn(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events;").fetchone()
    return int(row[0]) if row else 0


def get_last_event_id(project_dir: str | os.PathLike[str]) -> int:
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return 0
    conn = connect(project_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return 0
        return _get_last_event_id_conn(conn)
    finally:
        conn.close()


def parse_state_md_last_event_id(project_dir: str | os.PathLike[str]) -> int | None:
    md_file = state_md_path(project_dir)
    if not md_file.is_file():
        return None
    try:
        text = md_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    m = re.fullmatch(r"<!--\s*last_event_id:\s*(\d+)\s*-->", lines[-1])
    return int(m.group(1)) if m else None


def _render_state_md(project_dir: Path, conn: sqlite3.Connection) -> str:
    last_ev = _get_last_event_id_conn(conn)
    meta = conn.execute("SELECT * FROM project_meta ORDER BY rowid ASC LIMIT 1;").fetchone()
    proj_id = str(meta["project_id"]) if meta else project_dir.resolve().name
    tier = str(meta["license_tier"]) if meta else "internal"
    rver = str(meta["rules_version"]) if meta else RULES_VERSION
    ev_app = _evaluate_approvals_conn(conn)
    anc_map = _artifact_ancestors_map(conn)

    lines: list[str] = [
        f"# LMV 项目状态快照 · {proj_id}",
        "",
        "> 本文件由 `state_db.py` 从 `state.db` 自动导出，只读展示，手改无效。",
        "",
        f"- **项目 ID**: `{proj_id}`",
        f"- **许可档 (license_tier)**: `{tier}`",
        f"- **规则版本 (rules_version)**: `{rver}`",
        f"- **最新事件序号 (last_event_id)**: `{last_ev}`",
        "",
        "## 一、流程九道闸门 (Stage Gates)",
        "",
        "| 闸门 | 状态 | 批准 ID | 备注 | 记录时间 (UTC) |",
        "|---|---|---|---|---|",
    ]

    sg_cols = {
        str(r["name"]).lower()
        for r in conn.execute("PRAGMA table_info(stage_gates);").fetchall()
    }
    has_subitem_col = "subitem" in sg_cols
    if has_subitem_col:
        gate_rows = conn.execute(
            "SELECT sg.* FROM stage_gates sg "
            "JOIN ("
            "  SELECT gate_num, COALESCE(subitem, '') AS sub_key, MAX(id) AS max_id "
            "  FROM stage_gates GROUP BY gate_num, COALESCE(subitem, '')"
            ") latest ON sg.id = latest.max_id "
            "ORDER BY sg.gate_num ASC, COALESCE(sg.subitem, '') ASC;"
        ).fetchall()
    else:
        gate_rows = conn.execute(
            "SELECT sg.* FROM stage_gates sg "
            "JOIN (SELECT gate_num, MAX(id) AS max_id FROM stage_gates GROUP BY gate_num) latest "
            "ON sg.id = latest.max_id ORDER BY sg.gate_num ASC;"
        ).fetchall()
    if gate_rows:
        for gr in gate_rows:
            st_disp = str(gr["status"])
            app_id = gr["approval_id"]
            app_disp = str(app_id) if app_id else "—"
            if app_id is not None and int(app_id) in ev_app["revoked_ids"]:
                if "(已撤销)" not in st_disp:
                    st_disp = f"{st_disp} (已撤销)"
                app_disp = f"{app_id} (已撤销)"
            sub_val = str(gr["subitem"]).strip() if (has_subitem_col and gr["subitem"]) else ""
            gate_disp = f"{gr['gate_num']}:{sub_val}" if sub_val else str(gr["gate_num"])
            lines.append(
                f"| {gate_disp} | {st_disp} | {app_disp} | "
                f"{(gr['note'] or '—').replace('|', '/')} | {gr['recorded_utc']} |"
            )
    else:
        lines.append("| — | 尚无记录 | — | — | — |")

    lines.extend(
        [
            "",
            "## 二、有效批准、代办与破例 (Active Approvals & Verbatim Quotes)",
            "",
            "| ID | 类型 | 闸门 | 镜头/版本 | 范围 | 绑定 SHA-256 | 破例项 | 用户原话 | 记录端 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
    )
    if ev_app["active"]:
        for a in ev_app["active"]:
            sv = "/".join(x for x in (a.get("shot"), a.get("version")) if x) or "—"
            sha_short = (a["output_sha256"][:16] + "…") if a.get("output_sha256") else "无文件"
            q_safe = str(a["quote"]).replace("|", "\\|").replace("\n", " ")
            sc_safe = str(a["scope"]).replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| #{a['id']} | `{a['kind']}` | `{a['gate']}` | {sv} | {sc_safe} | "
                f"`{sha_short}` | {a.get('exception_item') or '—'} | {q_safe} | {a['recorded_by']} |"
            )
    else:
        lines.append("| — | 无有效批准 | — | — | — | — | — | — | — |")

    if ev_app["unverified"]:
        ids = "、".join(f"#{a['id']}（{a['gate']}）" for a in ev_app["unverified"])
        lines += ["", f"- **未核实，不算批准**：{ids}。对话记录里找不到用户为它说过的话，或者是 AI 代签的。"]
    rev_ids_sorted = sorted(ev_app["revoked_ids"])
    lines.extend(
        [
            "",
            "## 三、已撤销/级联失效的批准 ID (Revoked & Cascade-Invalidated IDs)",
            "",
            f"- **失效 ID 列表**: {', '.join(f'#{i}' for i in rev_ids_sorted) if rev_ids_sorted else '无'}",
            "",
            "## 四、镜头版本七维状态矩阵 (Latest Per-(shot, version, sha256) 7-Field Matrix)",
            "",
            "| 镜头 | 版本 | SHA-256 | execution | identity | geometry | art | sync | selection | delivery | 原速已看 | P0未闭环 |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
    )

    vs_rows = conn.execute(
        "SELECT vs.* FROM version_states vs "
        "JOIN ("
        "  SELECT project, shot, version, file_sha256, MAX(id) AS max_id "
        "  FROM version_states GROUP BY project, shot, version, file_sha256"
        ") latest ON vs.id = latest.max_id "
        "ORDER BY vs.shot ASC, vs.version ASC, vs.id ASC;"
    ).fetchall()
    if vs_rows:
        sel_gates_all = _STILL_SELECTION_GATES | _CLIP_SELECTION_GATES | _MASTER_DELIVER_GATES  # whichever step it was that chose this very file
        for vr in vs_rows:
            vr_sha = str(vr["file_sha256"]).strip().lower()
            vr_shot = str(vr["shot"]).strip()
            vr_ver = str(vr["version"]).strip()
            try:
                vr_na = json.loads(vr["na_reasons_json"] or "{}")
            except ValueError:
                vr_na = {}

            def _fmt_domain(fname: str) -> str:
                val = str(vr[fname])
                if val == "不适用":
                    entry = vr_na.get(fname)
                    aid = entry.get("approval_id") if isinstance(entry, Mapping) else None
                    if aid is None or int(aid) in ev_app["revoked_ids"]:
                        return f"{val} (已撤销)"
                return val

            id_disp = _fmt_domain("identity")
            geom_disp = _fmt_domain("geometry")
            sync_disp = _fmt_domain("sync")
            sel_disp = str(vr["selection"])
            deliv_disp = str(vr["delivery"])

            has_revoked_target = any(
                (r.get("output_sha256") or "").strip().lower() == vr_sha
                and _approval_matches_target(r, vr_shot, vr_ver)
                and not any(
                    (a.get("output_sha256") or "").strip().lower() == vr_sha
                    and _revocation_slot_key(a) == _revocation_slot_key(r)
                    and _approval_matches_target(a, vr_shot, vr_ver)
                    for a in ev_app["active"]
                )
                for r in ev_app["revoked"]
            )
            chain_revoked = bool(
                ({vr_sha} | anc_map.get(vr_sha, set())) & ev_app["revoked_output_shas"]
            )

            if sel_disp == "入选":
                active_sel = _active_approvals_for_sha(
                    ev_app, vr_sha, sel_gates_all, shot=vr_shot, version=vr_ver
                )
                if not active_sel or chain_revoked:
                    sel_disp = f"{sel_disp} (已撤销)"

            if deliv_disp == "已交付":
                active_deliv = _active_approvals_for_sha(
                    ev_app, vr_sha, _MASTER_DELIVER_GATES, shot=vr_shot, version=vr_ver
                )
                if not active_deliv or chain_revoked:
                    deliv_disp = f"{deliv_disp} (已撤销)"

            if (has_revoked_target or chain_revoked) and all(
                "(已撤销)" not in cell for cell in (id_disp, geom_disp, sync_disp, sel_disp, deliv_disp)
            ):
                sel_disp = f"{sel_disp} (已撤销)"

            lines.append(
                f"| {vr['shot']} | {vr['version']} | `{vr['file_sha256'][:16]}…` | "
                f"{vr['execution']} | {id_disp} | {geom_disp} | {vr['art']} | "
                f"{sync_disp} | {sel_disp} | {deliv_disp} | "
                f"{'是' if vr['full_speed_watched'] else '否'} | {vr['p0_open_count']} |"
            )
    else:
        lines.append("| — | — | — | — | — | — | — | — | — | — | — | — |")

    body = "\n".join(lines) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return f"{body}<!-- state_digest: {digest} -->\n<!-- last_event_id: {last_ev} -->\n"


def _atomic_write_state_md(project_dir: Path, content: str, *, min_event_id: int | None = None) -> Path:
    if str(project_dir).strip() == ":memory:":
        return Path(":memory:/STATE.md")
    safe_dir = _assert_safe_write_dir(project_dir, forbid_deliver_dir=True)
    target = safe_dir / "STATE.md"
    if min_event_id is not None:
        cur_disk_ev = parse_state_md_last_event_id(safe_dir)
        if cur_disk_ev is not None and cur_disk_ev > min_event_id:
            return target
    pid = os.getpid()
    tid = threading.get_ident()
    # Exact required pattern `<project_dir>\STATE.md.tmp.<pid>` on main thread, disambiguated if multi-threaded
    tmp_name = f"STATE.md.tmp.{pid}" if threading.current_thread() is threading.main_thread() else f"STATE.md.tmp.{pid}.{tid}"
    tmp_path = safe_dir / tmp_name
    data = content.replace("\r\n", "\n").encode("utf-8")
    try:
        with tmp_path.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(30):
            if min_event_id is not None:
                cur_disk_ev = parse_state_md_last_event_id(safe_dir)
                if cur_disk_ev is not None and cur_disk_ev > min_event_id:
                    return target
            try:
                os.replace(tmp_path, target)
                break
            except PermissionError:
                if attempt == 29:
                    raise
                time.sleep(0.008 * (1 + random.random()))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return target


def _export_state_md_with_conn(project_dir: Path, conn: sqlite3.Connection) -> Path:
    if str(project_dir).strip() == ":memory:":
        return Path(":memory:/STATE.md")
    safe_dir = _assert_safe_write_dir(project_dir, forbid_deliver_dir=True)
    last_ev = _get_last_event_id_conn(conn)
    content = _render_state_md(safe_dir, conn)
    return _atomic_write_state_md(safe_dir, content, min_event_id=last_ev)


def export_state_md(
    project_dir: str | os.PathLike[str],
    conn: sqlite3.Connection | None = None,
) -> Path:
    """Atomically render and replace `<project_dir>\\STATE.md` AFTER transaction commit (UTF-8 LF)."""
    p_dir = _assert_safe_write_dir(project_dir, forbid_deliver_dir=True)
    if conn is not None:
        return _export_state_md_with_conn(p_dir, conn)
    c = connect(p_dir, init_schema=True)
    try:
        _retry_locked(lambda: c.execute("BEGIN;"))
        try:
            last_ev = _get_last_event_id_conn(c)
            content = _render_state_md(p_dir, c)
            c.execute("COMMIT;")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK;")
            raise
        return _atomic_write_state_md(p_dir, content, min_event_id=last_ev)
    finally:
        c.close()


def ensure_state_md_fresh(project_dir: str | os.PathLike[str]) -> Path:
    """Verify `STATE.md` matches `state.db`'s `last_event_id` and digest; re-export ONLY when `state.db` exists."""
    p_dir = Path(project_dir)
    md_file = state_md_path(p_dir)
    if str(project_dir).strip() == ":memory:" or not _db_exists(project_dir):
        return md_file

    conn = connect(p_dir, init_schema=False)
    needs_export = False
    try:
        if not _has_core_schema(conn):
            return md_file
        db_last = _get_last_event_id_conn(conn)
        needs_export = not md_file.is_file()
        if not needs_export:
            try:
                txt = md_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                txt = ""
                needs_export = True
            if not needs_export:
                m_ev = re.search(r"<!--\s*last_event_id:\s*(\d+)\s*-->\s*\Z", txt)
                m_dg = re.search(
                    r"\A(.*)^<!--\s*state_digest:\s*([0-9a-f]{64})\s*-->\s*\n<!--\s*last_event_id:\s*\d+\s*-->\s*\Z",
                    txt,
                    flags=re.DOTALL | re.MULTILINE,
                )
                if not m_ev or int(m_ev.group(1)) != db_last or not m_dg:
                    needs_export = True
                else:
                    actual_dg = hashlib.sha256(m_dg.group(1).encode("utf-8")).hexdigest()
                    if actual_dg != m_dg.group(2):
                        needs_export = True
    finally:
        conn.close()

    if needs_export:
        safe_dir = _assert_safe_write_dir(p_dir, forbid_deliver_dir=True)
        return export_state_md(safe_dir)
    return md_file


def _is_check_passed(val: Any, *, allow_na: bool = False) -> bool:
    if val is True:
        return True
    if val is False or val is None:
        return False
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("pass", "passed", "ok", "true", "通过", "合格"):
            return True
        if allow_na and s in ("不适用", "na", "n/a"):
            return True
    return False


def _is_explicit_fail_check(val: Any) -> bool:
    if val is False:
        return True
    if isinstance(val, str):
        return val.strip().lower() in (
            "失败",
            "拦截",
            "不通过",
            "fail",
            "failed",
            "hold",
            "block",
            "blocked",
            "error",
            "false",
        )
    return False


def _active_exceptions_for_sha(
    eval_app: dict[str, Any],
    sha256: str,
    shot: str | None = None,
    version: str | None = None,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for a in eval_app["active"]:
        if a["kind"] != "exception":
            continue
        if (a.get("output_sha256") or "").lower() != sha256:
            continue
        if not _approval_matches_target(a, shot, version):
            continue
        item = a.get("exception_item")
        if item:
            out[str(item)] = a
    return out


def _active_approvals_for_sha(
    eval_app: dict[str, Any],
    sha256: str,
    allowed_gates: frozenset[str],
    shot: str | None = None,
    version: str | None = None,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for a in eval_app["active"]:
        if a["kind"] != "approval":
            continue
        if (a.get("output_sha256") or "").lower() != sha256:
            continue
        if not _approval_matches_target(a, shot, version):
            continue
        g = str(a["gate"]).strip()
        if g in allowed_gates or g.lower() in allowed_gates:
            matches.append(a)
    return matches


def _verify_na_still_valid(
    field_name: str,
    na_map: Mapping[str, Any],
    file_sha256: str,
    eval_app: dict[str, Any],
    shot: str | None = None,
    version: str | None = None,
) -> tuple[bool, str]:
    entry = na_map.get(field_name)
    if not isinstance(entry, Mapping):
        return False, f"na_invalid_{field_name}: 缺少 '不适用' 原因与批准记录"
    reason = str(entry.get("reason", "")).strip()
    app_id = entry.get("approval_id")
    if not reason or reason in ("未检查", "未看", "不适用"):
        return False, f"na_invalid_{field_name}: '不适用' 原因为空或无效"
    if app_id is None:
        return False, f"na_invalid_{field_name}: '不适用' 缺少用户批准 ID"
    app = eval_app["by_id"].get(int(app_id))
    if app is None or app["effective_status"] != "active" or app["kind"] != "approval":
        return False, f"na_invalid_{field_name}: '不适用' 依赖的 approval_id={app_id} 不存在或已撤销"
    if app.get("output_sha256") and app["output_sha256"].lower() != file_sha256:
        return False, f"na_invalid_{field_name}: approval_id={app_id} 哈希与当前文件不匹配"
    if not _approval_matches_target(app, shot, version):
        return False, f"na_invalid_{field_name}: approval_id={app_id} 绑定镜头/版本与当前 {shot}/{version} 不匹配"
    return True, ""


def _resolve_artifact_file_and_state(
    conn: sqlite3.Connection,
    project_dir: Path,
    proj: str,
    sha256: str,
    hint_shot: str | None = None,
    hint_version: str | None = None,
    hint_path: str | os.PathLike[str] | None = None,
) -> tuple[str | None, str | None, Path | None]:
    art = conn.execute("SELECT * FROM artifacts WHERE sha256 = ?;", (sha256,)).fetchone()
    fpath: Path | None = None
    if hint_path is not None:
        p = Path(hint_path)
        fpath = p if p.is_absolute() else (project_dir / p)
    elif art is not None and art["path"]:
        p = Path(art["path"])
        fpath = p if p.is_absolute() else (project_dir / p)

    shot = hint_shot
    ver = hint_version
    if not shot or not ver:
        vs = conn.execute(
            "SELECT shot, version FROM version_states WHERE project = ? AND file_sha256 = ? "
            "ORDER BY id DESC LIMIT 1;",
            (proj, sha256),
        ).fetchone()
        if vs is not None:
            shot = shot or str(vs["shot"])
            ver = ver or str(vs["version"])
    return shot, ver, fpath


PICTURE_KINDS: frozenset[str] = frozenset({"still", "portrait", "look", "first_frame", "keyframe", "cover"})
CLIP_KINDS: frozenset[str] = frozenset({"clip", "video"})


def parts_of(conn: sqlite3.Connection, sha256: str, ends: frozenset[str]) -> dict[str, str]:
    """{sha256: kind} of what a film or a clip was put together from, however deep, ending at the kinds in `ends`.

    What lies below such an end is not in the film: a still that was repaired has a base he never had to choose, and what a clip
    was made from was judged when he chose the clip.
    """
    found: dict[str, str] = {}
    todo = [sha256]
    while todo:
        row = conn.execute("SELECT parent_sha256s_json FROM artifacts WHERE sha256 = ?;", (todo.pop(),)).fetchone()
        for parent in json.loads(row["parent_sha256s_json"] or "[]") if row else []:
            if parent in found or parent == sha256:
                continue
            got = conn.execute("SELECT kind FROM artifacts WHERE sha256 = ?;", (parent,)).fetchone()
            found[parent] = str(got["kind"]).lower() if got else ""
            if found[parent] not in ends:
                todo.append(parent)
    return found


def _first_frames(conn: sqlite3.Connection, clip_sha: str) -> list[str]:
    """The stills a clip was made from."""
    return [s for s, kind in parts_of(conn, clip_sha, PICTURE_KINDS).items() if kind in PICTURE_KINDS]


def _check_lineage_for_gate(
    conn: sqlite3.Connection,
    sha256: str,
    effective_tier: str,
    reasons: list[str],
) -> dict[str, Any]:
    lineage = _inspect_lineage_conn(conn, sha256)
    if not lineage["registered"]:
        reasons.append(f"unknown_lineage: 文件 {sha256[:16]} 未在 artifacts 表登记来源链")
        return lineage
    if lineage["unknown_ancestors"]:
        reasons.append(
            f"unknown_lineage: 来源链存在未登记祖先 {[s[:16] for s in lineage['unknown_ancestors']]}"
        )
    if lineage["is_trial"]:
        reasons.append(
            f"is_trial: 试拍产物或其衍生品严禁放行 (trial_nodes={[s[:16] for s in lineage['trial_nodes']]})"
        )
    if effective_tier == "release":
        if lineage["internal_nodes"]:
            reasons.append(
                f"license_tier: release 项目禁止包含 internal 来源链节点 {[s[:16] for s in lineage['internal_nodes']]}"
            )
        if lineage["non_release_model_nodes"]:
            reasons.append(
                "license_tier: release 项目来源链包含 release_ok!='可' 或非生产模型 "
                f"{[s[:16] for s in lineage['non_release_model_nodes']]}"
            )
    return lineage


def gate(
    transition: str,
    project_dir: str | os.PathLike[str],
    *,
    shot: str | None = None,
    version: str | None = None,
    file_path: str | os.PathLike[str] | None = None,
    file_sha256: str | None = None,
    project_license_tier: str | None = None,
    still_sha256: str | None = None,
    clip_refs: Sequence[str | Mapping[str, Any]] | None = None,
    extra_checks: Mapping[str, Any] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Unified Section 15.6 Release Table gate (`still_to_video`, `clip_to_rough_cut`,
    `clip_to_final_edit`, `master_to_deliver`).

    Returns `(ok: bool, reasons: list[str], details: dict)`.
    """
    if transition not in TRANSITIONS:
        raise ValueError(f"unknown gate transition={transition!r}, expected one of {TRANSITIONS}")
    if project_license_tier is not None and project_license_tier not in LICENSE_TIERS:
        raise ValueError(f"invalid project_license_tier={project_license_tier!r}")

    p_dir = Path(project_dir)
    if str(project_dir).strip() != ":memory:" and not _db_exists(project_dir):
        return (
            False,
            [f"missing_state_db: 项目状态库不存在 {db_path(p_dir)}"],
            {
                "transition": transition,
                "effective_license_tier": project_license_tier or "internal",
            },
        )
    conn = connect(p_dir, init_schema=False)
    try:
        if not _has_core_schema(conn):
            return (
                False,
                [f"missing_state_schema: 项目状态库尚未初始化 {db_path(p_dir)}"],
                {
                    "transition": transition,
                    "effective_license_tier": project_license_tier or "internal",
                },
            )
        return _gate_with_conn(
            conn,
            transition,
            p_dir,
            shot=shot,
            version=version,
            file_path=file_path,
            file_sha256=file_sha256,
            project_license_tier=project_license_tier,
            still_sha256=still_sha256,
            clip_refs=clip_refs,
            extra_checks=extra_checks,
            _visited_gates=set(),
        )
    finally:
        conn.close()


def _gate_with_conn(
    conn: sqlite3.Connection,
    transition: str,
    p_dir: Path,
    *,
    shot: str | None,
    version: str | None,
    file_path: str | os.PathLike[str] | None,
    file_sha256: str | None,
    project_license_tier: str | None,
    still_sha256: str | None,
    clip_refs: Sequence[str | Mapping[str, Any]] | None,
    extra_checks: Mapping[str, Any] | None,
    _visited_gates: set[tuple[str, str]],
) -> tuple[bool, list[str], dict[str, Any]]:
    reasons: list[str] = []
    details: dict[str, Any] = {"transition": transition}

    proj = _resolve_project_id(conn, p_dir, None)
    meta_row = conn.execute("SELECT * FROM project_meta WHERE project_id = ?;", (proj,)).fetchone()
    if meta_row is None:
        meta_row = conn.execute("SELECT * FROM project_meta ORDER BY rowid ASC LIMIT 1;").fetchone()
    db_tier = str(meta_row["license_tier"]) if meta_row else "internal"
    # Monotonic strictest tier: caller 'internal' can NEVER downgrade DB 'release'!
    eff_tier = "release" if (db_tier == "release" or project_license_tier == "release") else "internal"
    details["effective_license_tier"] = eff_tier
    if transition == "clip_to_rough_cut":
        details["requires_watermark"] = "粗剪，未验收"

    # 1. Resolve file on disk and verify SHA-256
    if file_path is None:
        reasons.append("missing_file_path: file_path is required")
        return False, reasons, details

    fp = Path(file_path)
    resolved_fp = fp if fp.is_absolute() else (p_dir / fp)
    if not resolved_fp.is_file():
        reasons.append(f"missing_file: 文件不存在 {resolved_fp}")
        return False, reasons, details

    disk_sha = sha256_file(resolved_fp)
    details["disk_sha256"] = disk_sha
    inside = parts_of(conn, disk_sha, PICTURE_KINDS | CLIP_KINDS)

    if file_sha256 is not None:
        try:
            expected_sha = _normalize_sha256(file_sha256, "file_sha256")
        except ValueError as exc:
            reasons.append(f"invalid_sha256: {exc}")
            return False, reasons, details
        details["expected_sha256"] = expected_sha
        if disk_sha != expected_sha:
            reasons.append(
                f"hash_mismatch: 磁盘文件哈希 {disk_sha[:16]} 与预期/批准哈希 {expected_sha[:16]} 不一致（文件已改动）"
            )
    else:
        details["expected_sha256"] = disk_sha

    visit_key = (transition, disk_sha)
    if visit_key in _visited_gates:
        reasons.append(f"lineage_cycle: 循环引用检测 {visit_key}")
        return False, reasons, details
    next_visited = _visited_gates | {visit_key}

    # 2. Check lineage, trial taint, and license tier
    lineage = _check_lineage_for_gate(conn, disk_sha, eff_tier, reasons)
    details["lineage"] = {
        "registered": lineage["registered"],
        "is_trial": lineage["is_trial"],
        "license_tier": lineage["license_tier"],
        "ancestors": lineage["ancestors"],
    }

    # 3. Load latest version_states for exact `(project, shot, version, disk_sha)`
    # NEVER drop `AND shot = ?` when `shot` is provided and `version` is None!
    shot_clean = str(shot).strip() if (shot is not None and str(shot).strip()) else None
    ver_clean = str(version).strip() if (version is not None and str(version).strip()) else None
    vs_clauses = ["project = ?", "file_sha256 = ?"]
    vs_params: list[Any] = [proj, disk_sha]
    if shot_clean is not None:
        vs_clauses.append("shot = ?")
        vs_params.append(shot_clean)
    if ver_clean is not None:
        vs_clauses.append("version = ?")
        vs_params.append(ver_clean)
    vs_row = conn.execute(
        f"SELECT * FROM version_states WHERE {' AND '.join(vs_clauses)} ORDER BY id DESC LIMIT 1;",
        tuple(vs_params),
    ).fetchone()

    if vs_row is None:
        reasons.append(
            f"missing_version_state: 当前文件哈希 {disk_sha[:16]} (shot={shot}, version={version}) 无状态记录，或文件改动后旧状态已作废"
        )
        return False, reasons, details

    vs = dict(vs_row)
    details["version_state_id"] = vs["id"]
    eff_shot = shot_clean if shot_clean is not None else (str(vs["shot"]).strip() or None)
    eff_ver = ver_clean if ver_clean is not None else (str(vs["version"]).strip() or None)

    try:
        na_map = json.loads(vs["na_reasons_json"] or "{}")
    except ValueError:
        na_map = {}
    try:
        hard_map = json.loads(vs["hard_checks_json"] or "{}")
    except ValueError:
        hard_map = {}

    eval_app = _evaluate_approvals_conn(conn, proj)
    exc_map = _active_exceptions_for_sha(eval_app, disk_sha, shot=eff_shot, version=eff_ver)
    details["exceptions_used"] = sorted(exc_map.keys())

    directed=False
    if vs["recorded_by"] == AI_REVIEWER:
        import hand
        directed = hand.represented(vs, eval_app["active"])
        if not directed:
            reasons.append("AI 代办选的片，要有他点过头的代办卡和逐项记下的依据")
        else:
            details["ai_decided"] = {"by": AI_REVIEWER, "human_full_speed_watch": False}
    # Common execution check
    if vs["execution"] != "成功":
        reasons.append(f"execution_not_succeeded: execution={vs['execution']!r} != '成功'")

    # Helper for identity / geometry / sync check in strict gates
    def _check_domain_strict(field: str, extra_exc_keys: Sequence[str] = ()) -> None:
        val = vs[field]
        if val == "你确认" or (directed and val=="待你看"):
            return
        if val == "不适用":
            ok_na, err_na = _verify_na_still_valid(
                field, na_map, disk_sha, eval_app, shot=eff_shot, version=eff_ver
            )
            if not ok_na:
                reasons.append(err_na)
            return
        if field in exc_map or any(k in exc_map for k in extra_exc_keys):
            return
        reasons.append(f"{field}_not_confirmed: {field}={val!r}（需 '你确认' 或有效破例）")

    # ------------------------------------------------------------------
    # Row 1: still_to_video (定妆 -> 视频)
    # ------------------------------------------------------------------
    if transition == "still_to_video":
        _check_domain_strict("identity", ("still_identity",))
        _check_domain_strict("geometry", ("still_geometry",))

        if vs["art"] != "通过":
            reasons.append(f"art_not_passed: art={vs['art']!r} != '通过'（不可破例）")
        if vs["selection"] != "入选":
            reasons.append(f"selection_not_selected: selection={vs['selection']!r} != '入选'（不可破例）")
        if int(vs["p0_open_count"]) != 0:
            reasons.append(f"p0_open: 存在 {vs['p0_open_count']} 个未闭环 P0 缺陷")

        if not vs["eight_parts_json"]:
            reasons.append("eight_parts_missing: 缺少八处放大检查记录 (Hard Rule 10)")
        else:
            try:
                validate_eight_parts(json.loads(vs["eight_parts_json"]))
            except (ValueError, TypeError) as exc:
                reasons.append(f"eight_parts_invalid: {exc}")

        still_extra = dict(extra_checks) if extra_checks is not None else {}
        still_extra_hard = (
            still_extra.get("hard_checks")
            if isinstance(still_extra.get("hard_checks"), Mapping)
            else {}
        )
        still_checks: dict[str, Any] = dict(hard_map)
        for src_d in (still_extra_hard, {k: v for k, v in still_extra.items() if k in STILL_HARD_CHECKS_16_4}):
            for hk, hv in (src_d or {}).items():
                # Never allow extra_checks to overwrite an explicit failure in stored hard_map
                if hk in still_checks and _is_explicit_fail_check(still_checks[hk]):
                    continue
                still_checks[str(hk)] = hv

        # Required 16.4 still hard checks (none '未检查' unless valid exception; omitting hard_checks={} fails!)
        for code in STILL_HARD_CHECKS_16_4:
            val = still_checks.get(code, "未检查")
            allow_na = (
                code == "accessories"
                or (code == "still_identity" and vs["identity"] == "不适用")
                or (code == "still_geometry" and vs["geometry"] == "不适用")
            )
            if (_is_explicit_fail_check(val) or not _is_check_passed(val, allow_na=allow_na)) and code not in exc_map:
                reasons.append(f"hard_check_16_4_failed:{code}={val!r}")

        for h_key, h_val in still_checks.items():
            if h_key not in STILL_HARD_CHECKS_16_4:
                if (_is_explicit_fail_check(h_val) or not _is_check_passed(h_val)) and h_key not in exc_map:
                    reasons.append(f"hard_check_failed:{h_key}={h_val!r}")

        active_sel = _active_approvals_for_sha(
            eval_app, disk_sha, _STILL_SELECTION_GATES, shot=eff_shot, version=eff_ver
        )
        details["active_approvals"] = [a["id"] for a in active_sel]
        if not active_sel:
            reasons.append(
                f"missing_or_revoked_approval: 当前定妆哈希 {disk_sha[:16]} (shot={eff_shot}) 无有效的用户定妆入选批准"
            )

        return len(reasons) == 0, reasons, details

    # ------------------------------------------------------------------
    # Row 2: clip_to_rough_cut (镜头 -> 粗剪预览)
    # ------------------------------------------------------------------
    if transition == "clip_to_rough_cut":
        allowed_rc = ("待你看", "你确认", "不适用")
        for field in ("identity", "geometry", "sync"):
            val = vs[field]
            if val not in allowed_rc and field not in exc_map:
                reasons.append(
                    f"rough_cut_{field}_blocked: {field}={val!r} 不在允许范围 {allowed_rc}"
                )
            elif val == "不适用":
                ok_na, err_na = _verify_na_still_valid(
                    field, na_map, disk_sha, eval_app, shot=eff_shot, version=eff_ver
                )
                if not ok_na:
                    reasons.append(err_na)

        # Reject if the clip or a still it starts from had its approval revoked without replacement
        chain_shas = {disk_sha, *_first_frames(conn, disk_sha)}
        if still_sha256:
            try:
                s_norm = _normalize_sha256(still_sha256, "still_sha256")
                chain_shas.add(s_norm)
                _check_lineage_for_gate(conn, s_norm, eff_tier, reasons)
            except ValueError as exc:
                reasons.append(f"invalid_still_sha256: {exc}")

        revoked_in_chain = chain_shas & eval_app["revoked_output_shas"]
        if revoked_in_chain:
            reasons.append(
                f"revoked_approval: 镜头或其上游定妆批准已被撤销 {[s[:16] for s in sorted(revoked_in_chain)]}"
            )
        if not _active_approvals_for_sha(eval_app, disk_sha, _CLIP_SELECTION_GATES, shot=eff_shot, version=eff_ver):
            reasons.append(f"missing_or_revoked_approval: 镜头 {disk_sha[:16]} (shot={eff_shot}) 用户还没点头（⑥），不能进粗剪")

        return len(reasons) == 0, reasons, details

    # ------------------------------------------------------------------
    # Row 3: clip_to_final_edit (镜头 -> 正式剪辑)
    # ------------------------------------------------------------------
    if transition == "clip_to_final_edit":
        _check_domain_strict("identity", ("video_identity",))
        _check_domain_strict("geometry")
        _check_domain_strict("sync")

        if vs["art"] != "通过":
            reasons.append(f"art_not_passed: art={vs['art']!r} != '通过'（不可破例）")
        if vs["selection"] != "入选":
            reasons.append(f"selection_not_selected: selection={vs['selection']!r} != '入选'（不可破例）")
        if not directed and int(vs["full_speed_watched"]) != 1:
            reasons.append("not_full_speed_watched: 未经原速完整看片，严禁进入正式剪辑 (16.1)")
        if int(vs["p0_open_count"]) != 0:
            reasons.append(f"p0_open: 存在 {vs['p0_open_count']} 个未闭环 P0 缺陷")

        # Required 16.4 hard checks (none '未检查' unless valid exception)
        sync_is_na = vs["sync"] == "不适用"
        id_is_na = vs["identity"] == "不适用"
        for code in CLIP_HARD_CHECKS_16_4:
            allow_na = (sync_is_na and code in ("audio_xcorr", "mouth_motion")) or (
                id_is_na and code == "face_size"
            )
            val = hard_map.get(code, "未检查")
            if not _is_check_passed(val, allow_na=allow_na) and code not in exc_map:
                reasons.append(f"hard_check_16_4_failed:{code}={val!r}")
        for h_key, h_val in hard_map.items():
            if h_key not in CLIP_HARD_CHECKS_16_4:
                if not _is_check_passed(h_val) and h_key not in exc_map:
                    reasons.append(f"hard_check_failed:{h_key}={h_val!r}")

        # Upstream still(s) must recursively pass still_to_video!
        still_shas: list[str] = []
        if still_sha256 is not None:
            try:
                still_shas.append(_normalize_sha256(still_sha256, "still_sha256"))
            except ValueError as exc:
                reasons.append(f"invalid_still_sha256: {exc}")
        still_shas += [s for s in _first_frames(conn, disk_sha) if s not in still_shas]

        if not still_shas:
            reasons.append("missing_upstream_still: 镜头未关联任何已登记首帧定妆图 (Hard Rule 14)")
        else:
            upstream_results: dict[str, Any] = {}
            for s_sha in still_shas:
                s_shot, s_ver, s_path = _resolve_artifact_file_and_state(conn, p_dir, proj, s_sha)
                s_ok, s_reasons, s_det = _gate_with_conn(
                    conn,
                    "still_to_video",
                    p_dir,
                    shot=s_shot,
                    version=s_ver,
                    file_path=s_path,
                    file_sha256=s_sha,
                    project_license_tier=eff_tier,
                    still_sha256=None,
                    clip_refs=None,
                    extra_checks=None,
                    _visited_gates=next_visited,
                )
                upstream_results[s_sha] = {"ok": s_ok, "reasons": s_reasons}
                if not s_ok:
                    reasons.append(f"upstream_still_failed({s_sha[:16]}): {'; '.join(s_reasons)}")
            details["upstream_stills"] = upstream_results

        active_clip_app = _active_approvals_for_sha(
            eval_app, disk_sha, _CLIP_SELECTION_GATES, shot=eff_shot, version=eff_ver
        )
        details["active_approvals"] = [a["id"] for a in active_clip_app]
        if not active_clip_app:
            reasons.append(
                f"missing_or_revoked_approval: 当前镜头哈希 {disk_sha[:16]} (shot={eff_shot}) 无有效的用户视频入选批准"
            )

        return len(reasons) == 0, reasons, details

    # ------------------------------------------------------------------
    # Row 4: master_to_deliver (成片 -> 交付)
    # ------------------------------------------------------------------
    extra = dict(extra_checks) if extra_checks is not None else {}

    if vs["art"] != "通过":
        reasons.append(f"art_not_passed: art={vs['art']!r} != '通过'（不可破例）")
    if not directed and int(vs["full_speed_watched"]) != 1:
        reasons.append("not_full_speed_watched: 成片未经人工从头到尾原速观看 (11.8.10)")
    if int(vs["p0_open_count"]) != 0:
        reasons.append(f"p0_open: 成片存在 {vs['p0_open_count']} 个未闭环 P0 缺陷")
    if lineage.get("preview_watermark_nodes"):
        reasons.append(
            "preview_watermark: 粗剪预览带水印产物严禁用于正式交付 "
            f"{[s[:16] for s in lineage['preview_watermark_nodes']]}"
        )

    # Check non-'可' or non-'production' models passed in extra_checks when project is release
    if eff_tier == "release":
        extra_models = extra.get("models")
        if isinstance(extra_models, Mapping):
            for m_key, m_info in extra_models.items():
                blocked_m, m_reason = _model_entry_blocks_release(str(m_key), m_info)
                if blocked_m:
                    reasons.append(f"license_tier: 模型/资产 {m_key} {m_reason}")
        elif isinstance(extra_models, (list, tuple)):
            for m_item in extra_models:
                mk_hint = str(m_item.get("key") or m_item.get("name") or "") if isinstance(m_item, Mapping) else None
                blocked_m, m_reason = _model_entry_blocks_release(mk_hint or None, m_item)
                if blocked_m:
                    reasons.append(f"license_tier: 模型/资产 {mk_hint or m_item} {m_reason}")

    # Gather all referenced clips (from clip_refs AND from artifacts parents with kind in ('clip','video'))
    resolved_clips: list[dict[str, Any]] = []
    seen_clip_shas: set[str] = set()
    for cref in clip_refs or ():
        if isinstance(cref, str):
            c_sha = _normalize_sha256(cref, "clip_ref_sha256")
            c_shot, c_ver, c_path = _resolve_artifact_file_and_state(conn, p_dir, proj, c_sha)
            resolved_clips.append(
                {"sha256": c_sha, "shot": c_shot, "version": c_ver, "file_path": c_path, "still_sha256": None}
            )
            seen_clip_shas.add(c_sha)
        elif isinstance(cref, Mapping):
            raw_csha = cref.get("file_sha256") or cref.get("sha256")
            c_fp = cref.get("file_path") or cref.get("path")
            if raw_csha:
                c_sha = _normalize_sha256(str(raw_csha), "clip_ref_sha256")
            elif c_fp:
                p_tmp = Path(c_fp)
                p_res = p_tmp if p_tmp.is_absolute() else (p_dir / p_tmp)
                if not p_res.is_file():
                    reasons.append(f"missing_clip_file: {p_res}")
                    continue
                c_sha = sha256_file(p_res)
            else:
                reasons.append(f"invalid_clip_ref: {cref!r}")
                continue
            c_shot, c_ver, c_path = _resolve_artifact_file_and_state(
                conn, p_dir, proj, c_sha, cref.get("shot"), cref.get("version"), c_fp
            )
            resolved_clips.append(
                {
                    "sha256": c_sha,
                    "shot": c_shot,
                    "version": c_ver,
                    "file_path": c_path,
                    "still_sha256": cref.get("still_sha256"),
                }
            )
            seen_clip_shas.add(c_sha)

    for clip_sha, kind in inside.items():
        if kind in CLIP_KINDS and clip_sha not in seen_clip_shas:
            c_shot, c_ver, c_path = _resolve_artifact_file_and_state(conn, p_dir, proj, clip_sha)
            resolved_clips.append(
                {"sha256": clip_sha, "shot": c_shot, "version": c_ver, "file_path": c_path, "still_sha256": None}
            )
            seen_clip_shas.add(clip_sha)

    if not resolved_clips:
        reasons.append("missing_clip_refs: 成片未引用任何镜头 (clip_refs 为空)")
    else:
        clip_gate_results: dict[str, Any] = {}
        for rc in resolved_clips:
            c_ok, c_reasons, _ = _gate_with_conn(
                conn,
                "clip_to_final_edit",
                p_dir,
                shot=rc["shot"],
                version=rc["version"],
                file_path=rc["file_path"],
                file_sha256=rc["sha256"],
                project_license_tier=eff_tier,
                still_sha256=rc["still_sha256"],
                clip_refs=None,
                extra_checks=None,
                _visited_gates=next_visited,
            )
            clip_gate_results[rc["sha256"]] = {"ok": c_ok, "reasons": c_reasons, "shot": rc["shot"], "path": rc["file_path"]}
            if not c_ok:
                reasons.append(f"referenced_clip_failed({rc['sha256'][:16]}): {'; '.join(c_reasons)}")
        details["clip_results"] = clip_gate_results

    # Every still / cover that is itself in the film passes still_to_video; the first stills of its clips were asked for just above
    still_cover_shas: list[str] = []
    if still_sha256:
        still_cover_shas.append(_normalize_sha256(still_sha256, "still_sha256"))
    for key in ("still_refs", "cover_refs"):
        for item in extra.get(key, ()) or ():
            if isinstance(item, str):
                s_sha = _normalize_sha256(item, key)
            elif isinstance(item, Mapping) and (item.get("sha256") or item.get("file_sha256")):
                s_sha = _normalize_sha256(str(item.get("sha256") or item.get("file_sha256")), key)
            else:
                reasons.append(f"invalid_{key}_entry: {item!r}")
                continue
            if s_sha not in still_cover_shas:
                still_cover_shas.append(s_sha)
    still_cover_shas += [s for s, kind in inside.items() if kind in PICTURE_KINDS and s not in still_cover_shas]

    still_gate_results: dict[str, Any] = {}
    for s_sha in still_cover_shas:
        s_shot, s_ver, s_path = _resolve_artifact_file_and_state(conn, p_dir, proj, s_sha)
        s_ok, s_reasons, _ = _gate_with_conn(
            conn,
            "still_to_video",
            p_dir,
            shot=s_shot,
            version=s_ver,
            file_path=s_path,
            file_sha256=s_sha,
            project_license_tier=eff_tier,
            still_sha256=None,
            clip_refs=None,
            extra_checks=None,
            _visited_gates=next_visited,
        )
        still_gate_results[s_sha] = {"ok": s_ok, "reasons": s_reasons, "shot": s_shot, "path": s_path}
        if not s_ok:
            reasons.append(f"referenced_still_or_cover_failed({s_sha[:16]}): {'; '.join(s_reasons)}")
    details["still_or_cover_results"] = still_gate_results

    def _verify_seq_manifest_frames(
        manifest_file: Path,
        art_meta: Mapping[str, Any],
    ) -> None:
        cand_dirs: list[Path] = []
        for mk in ("sequence_pattern", "pattern", "sequence_dir", "out_dir"):
            raw_v = art_meta.get(mk)
            if isinstance(raw_v, str) and raw_v.strip():
                vp = Path(raw_v.strip())
                vp_res = vp if vp.is_absolute() else (p_dir / vp)
                cand_dirs.append(vp_res if mk.endswith("_dir") else vp_res.parent)
        cand_dirs.extend([manifest_file.parent, p_dir])

        try:
            lines_raw = manifest_file.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            reasons.append(f"invalid_sequence_manifest: {manifest_file} ({exc})")
            return

        frame_entries = [ln.strip() for ln in lines_raw if ln.strip()]
        if not frame_entries:
            reasons.append(f"empty_sequence_manifest: 序列清单为空 {manifest_file}")
            return

        for entry_ln in frame_entries:
            parts = entry_ln.rsplit(None, 1)
            if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[1].lower()):
                reasons.append(f"invalid_sequence_manifest_line: {manifest_file.name}: {entry_ln!r}")
                continue
            fname_raw, exp_fsha = parts[0], parts[1].lower()
            fp_cand = Path(fname_raw)
            resolved_frame: Path | None = None
            if fp_cand.is_absolute():
                resolved_frame = fp_cand
            else:
                for base_d in cand_dirs:
                    probe = base_d / fp_cand
                    if probe.is_file():
                        resolved_frame = probe
                        break
                if resolved_frame is None:
                    resolved_frame = cand_dirs[0] / fp_cand
            if not resolved_frame.is_file():
                reasons.append(f"missing_sequence_frame_file: {resolved_frame}")
            elif sha256_file(resolved_frame) != exp_fsha:
                reasons.append(
                    f"sequence_frame_hash_mismatch: {resolved_frame}"
                )

    # The files the film was rendered from still hold what they held then: edit list, layers, mattes, every frame of a sequence.
    # What those were made from in turn (a white model, the full 3D render behind a trimmed one) may have moved on.
    own = conn.execute("SELECT parent_sha256s_json FROM artifacts WHERE sha256 = ?;", (disk_sha,)).fetchone()
    for anc_sha in json.loads(own["parent_sha256s_json"] or "[]") if own else []:
        anc_row = conn.execute(
            "SELECT kind, path, metadata_json FROM artifacts WHERE sha256 = ?;", (anc_sha,)
        ).fetchone()
        if anc_row and str(anc_row["kind"]).lower() in (
            "edit",
            "edit_json",
            "layer",
            "matte",
            "mg",
            "graphics_mov",
            "sequence_manifest",
            "vfx",
            "render3d",
            "lut",
            "audio_master",
            "subtitles",
            "credits",
        ):
            ap = Path(anc_row["path"])
            ap_res = ap if ap.is_absolute() else (p_dir / ap)
            if not ap_res.is_file():
                reasons.append(f"missing_layer_or_edit_file: {ap_res}")
            elif sha256_file(ap_res) != anc_sha:
                reasons.append(
                    f"layer_or_edit_hash_mismatch: {ap_res}"
                )
            elif ap_res.name.lower().endswith(".seq.manifest") or str(anc_row["kind"]).lower() == "sequence_manifest":
                try:
                    anc_meta = json.loads(anc_row["metadata_json"] or "{}")
                except ValueError:
                    anc_meta = {}
                _verify_seq_manifest_frames(
                    ap_res, anc_meta if isinstance(anc_meta, Mapping) else {}
                )

    if "edit_json_path" in extra or "edit_json_sha256" in extra:
        ej_path_raw = extra.get("edit_json_path")
        ej_sha_raw = extra.get("edit_json_sha256")
        if not ej_path_raw or not ej_sha_raw:
            reasons.append("edit_json_check_incomplete: 需同时提供 edit_json_path 与 edit_json_sha256")
        else:
            ej_p = Path(ej_path_raw)
            ej_res = ej_p if ej_p.is_absolute() else (p_dir / ej_p)
            if not ej_res.is_file():
                reasons.append(f"missing_edit_json: {ej_res}")
            elif sha256_file(ej_res) != _normalize_sha256(str(ej_sha_raw), "edit_json_sha256"):
                reasons.append("edit_json_hash_mismatch: edit.json 磁盘内容与批准哈希不符")

    for layer in extra.get("layers", ()) or ():
        if isinstance(layer, Mapping):
            lp_raw = layer.get("path") or layer.get("file_path")
            ls_raw = layer.get("sha256") or layer.get("file_sha256")
            if not lp_raw or not ls_raw:
                reasons.append(f"layer_hash_incomplete: {layer!r}")
            else:
                lp = Path(lp_raw)
                lp_res = lp if lp.is_absolute() else (p_dir / lp)
                if not lp_res.is_file():
                    reasons.append(f"missing_layer_file: {lp_res}")
                elif sha256_file(lp_res) != _normalize_sha256(str(ls_raw), "layer_sha256"):
                    reasons.append(f"layer_hash_mismatch: 图层 {lp_res.name} 磁盘内容与批准哈希不符")
                elif lp_res.name.lower().endswith(".seq.manifest"):
                    _verify_seq_manifest_frames(lp_res, layer)

    # Enforce ALL required POST_HARD_CHECKS_16_4 (timeline, flash, graphics, composite; omitted -> '未检查')
    # plus ANY extra/unknown hard_checks key set to '失败' or non-passing!
    extra_hard = extra.get("hard_checks") if isinstance(extra.get("hard_checks"), Mapping) else {}
    master_hard_all: dict[str, Any] = {}
    for src_h in (
        hard_map,
        extra_hard,
        {k: v for k, v in extra.items() if k in POST_HARD_CHECKS_16_4},
    ):
        for k, v in (src_h or {}).items():
            canon_k = _DELIVER_11_8_ALIASES.get(str(k).strip(), str(k).strip())
            if canon_k in master_hard_all and _is_explicit_fail_check(master_hard_all[canon_k]):
                continue
            master_hard_all[canon_k] = v

    for post_code in POST_HARD_CHECKS_16_4:
        p_val = master_hard_all.get(post_code, "未检查")
        allow_post_na = post_code in ("graphics", "composite")
        if (_is_explicit_fail_check(p_val) or not _is_check_passed(p_val, allow_na=allow_post_na)) and post_code not in exc_map:
            reasons.append(f"hard_check_16_4_failed:{post_code}={p_val!r}")

    for h_key, h_val in master_hard_all.items():
        if h_key in POST_HARD_CHECKS_16_4:
            continue
        if h_key in DELIVER_CHECKS_11_8 and not _is_explicit_fail_check(h_val):
            # Non-explicit-fail 11.8 items are evaluated in the dedicated DELIVER_CHECKS_11_8 block below
            continue
        if h_key == "human_full_speed_watch":
            if directed and not _is_explicit_fail_check(h_val):
                continue
            if not (_is_check_passed(h_val) and int(vs["full_speed_watched"]) == 1):
                msg = "check_11_8_failed:human_full_speed_watch（人工原速看片未通过，不可破例）"
                if msg not in reasons:
                    reasons.append(msg)
            continue
        if _is_explicit_fail_check(h_val) or not _is_check_passed(h_val):
            if h_key not in exc_map:
                if h_key in DELIVER_CHECKS_11_8:
                    reasons.append(f"check_11_8_failed:{h_key}={h_val!r}")
                else:
                    reasons.append(f"hard_check_failed:{h_key}={h_val!r}")

    # Section 11.8 10 required checks passed (omitted -> '未检查')
    checks_11_8: dict[str, Any] = {}
    for src_map in (hard_map, extra.get("checks_11_8") if isinstance(extra.get("checks_11_8"), Mapping) else {}):
        for k, v in (src_map or {}).items():
            canon_k = _DELIVER_11_8_ALIASES.get(str(k).strip(), str(k).strip())
            if canon_k in checks_11_8 and _is_explicit_fail_check(checks_11_8[canon_k]):
                continue
            checks_11_8[canon_k] = v

    for req_chk in DELIVER_CHECKS_11_8:
        val = checks_11_8.get(req_chk, "未检查")
        if req_chk == "human_full_speed_watch":
            # No personal viewing assertion or exception. The authenticated internal reviewer has its own status.
            if directed and str(val) in ("未看","未检查","不适用","待你看","None"):
                continue
            if not (_is_check_passed(val) and int(vs["full_speed_watched"]) == 1):
                msg = "check_11_8_failed:human_full_speed_watch（人工原速看片未通过，不可破例）"
                if msg not in reasons:
                    reasons.append(msg)
        else:
            allow_11_8_na = req_chk == "ai_label_credits" and eff_tier == "internal"
            if (_is_explicit_fail_check(val) or not _is_check_passed(val, allow_na=allow_11_8_na)) and req_chk not in exc_map:
                msg = f"check_11_8_failed:{req_chk}={val!r}"
                if not any(r.startswith(f"check_11_8_failed:{req_chk}=") for r in reasons):
                    reasons.append(msg)

    active_deliv = _active_approvals_for_sha(
        eval_app, disk_sha, _MASTER_DELIVER_GATES, shot=eff_shot, version=eff_ver
    )
    details["active_approvals"] = [a["id"] for a in active_deliv]
    if not active_deliv:
        reasons.append(
            f"missing_or_revoked_approval: 当前成片哈希 {disk_sha[:16]} 无有效的用户交付批准"
        )

    return len(reasons) == 0, reasons, details
