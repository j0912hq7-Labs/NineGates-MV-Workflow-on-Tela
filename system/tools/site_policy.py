"""Site policy: the drives and folders these tools treat as read-only.

Every tool already refuses to write outside the workspace. This module adds what only
you know about your own machine: other drives to keep hands off, and folders inside
the workspace that hold finished work.

Lookup order:
1. the JSON file named by the LMV_SITE_POLICY environment variable (the self-tests use it);
2. system\\config\\site.json;
3. nothing extra is protected.

Keys (all optional, all lists of strings):
    protected_drives      drives the tools never write to or scan, e.g. ["E:"]
    no_read_drives        drives the tools never read source media from
    protected_dirs        folder names that are read-only, at the workspace root or deeper
    protected_substrings  a folder whose name contains one of these is read-only
    protected_prefixes    a folder whose name starts with one of these is read-only

The drive the workspace lives on is never treated as protected.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "system" / "config" / "site.json"
_KEYS = ("protected_drives", "no_read_drives", "protected_dirs", "protected_substrings", "protected_prefixes")


def _load() -> dict[str, list[str]]:
    override = os.environ.get("LMV_SITE_POLICY", "").strip()
    path = Path(override) if override else CONFIG_PATH
    data: dict = {}
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError(f"站点策略必须是 JSON 对象: {path}")
        data = raw
    elif override:
        raise FileNotFoundError(f"LMV_SITE_POLICY 指向的文件不存在: {path}")
    out: dict[str, list[str]] = {}
    for key in _KEYS:
        val = data.get(key, [])
        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
            raise ValueError(f"站点策略的 {key} 必须是字符串列表: {path}")
        out[key] = [x.strip() for x in val]
    return out


def _drives(items: list[str], workspace_letter: str) -> tuple[str, ...]:
    seen: list[str] = []
    for item in items:
        m = re.fullmatch(r"([A-Za-z]):?[\\/]?", item)
        if not m:
            raise ValueError(f"站点策略里的盘符写法不对: {item!r}（应为 E: 这样）")
        letter = m.group(1).upper()
        if letter != workspace_letter and f"{letter}:" not in seen:
            seen.append(f"{letter}:")
    return tuple(seen)


_POLICY = _load()
_ROOT_DRIVE = ROOT.resolve().drive

#: Drive letter of the workspace ("D"), empty for a UNC root.
WORKSPACE_LETTER: str = _ROOT_DRIVE[0].upper() if len(_ROOT_DRIVE) == 2 and _ROOT_DRIVE[1] == ":" else ""
#: Drives never written to or scanned, as "E:".
DRIVES: tuple[str, ...] = _drives(_POLICY["protected_drives"], WORKSPACE_LETTER)
#: The same drives as bare letters, "E".
DRIVE_LETTERS: tuple[str, ...] = tuple(d[0] for d in DRIVES)
#: Drives source media is never read from.
NO_READ_DRIVES: tuple[str, ...] = _drives(_POLICY["no_read_drives"], WORKSPACE_LETTER)
#: Read-only folder names, as written and lower-cased.
ROOT_DIRS: tuple[str, ...] = tuple(_POLICY["protected_dirs"])
ROOT_DIRS_LOW: tuple[str, ...] = tuple(x.lower() for x in ROOT_DIRS)
#: Lower-case fragments that make a folder name read-only, and the same as glob patterns.
PART_SUBSTRINGS_LOW: tuple[str, ...] = tuple(x.lower() for x in _POLICY["protected_substrings"])
SUBSTRING_GLOBS: tuple[str, ...] = tuple(f"*{x}*" for x in _POLICY["protected_substrings"])
#: Name prefixes that make a folder read-only, and the same as glob patterns.
PREFIXES: tuple[str, ...] = tuple(_POLICY["protected_prefixes"])
PREFIX_GLOBS: tuple[str, ...] = tuple(f"{x}*" for x in PREFIXES)
PREFIX_CHILD_GLOBS: tuple[str, ...] = tuple(f"{x}*/*" for x in PREFIXES)


def has_protected_prefix(name: str) -> bool:
    """True when a folder name starts with one of the protected prefixes."""
    return any(name.startswith(prefix) for prefix in PREFIXES)
