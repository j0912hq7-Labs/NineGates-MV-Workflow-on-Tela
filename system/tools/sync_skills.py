"""Sync and verify the unified LMV Skill core across all three client entrypoints."""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_REL = Path("system/skills/live-action-mv/SKILL.md")
TARGET_RELS = (
    Path("system/skills/live-action-mv/SKILL.md"),
    Path(".agents/skills/lmv-tela/SKILL.md"),
    Path(".claude/skills/lmv-tela/SKILL.md"),
)
WARN_BYTES = 11776
MAX_BYTES = 12288
MANUAL_WARN_BYTES = 22500
MANUAL_MAX_BYTES = 24000
MAX_LINES = 500
PLACEHOLDER = "<16 位>"

_FORBIDDEN_DRIVES: frozenset[str] = frozenset(site_policy.DRIVES)
_PROTECTED_ROOT_SUBDIRS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    ".planning",
    "assets",
    "archive",
)
_PROTECTED_SEGMENT_SUBSTRINGS: tuple[str, ...] = (
    *site_policy.PART_SUBSTRINGS_LOW,
)


def _configure_temp_env() -> None:
    """Route TEMP/TMP under <LMV>\\var\\cache\\tmp (Hard Rule 18 & 19)."""
    try:
        tools_dir = str(Path(__file__).resolve().parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import job_proc  # type: ignore

        os.environ.update(job_proc.temp_env(ROOT))
    except Exception:
        if ROOT.drive.upper() not in _FORBIDDEN_DRIVES:
            tmp_dir = ROOT / "var" / "cache" / "tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_s = str(tmp_dir)
            os.environ["TEMP"] = tmp_s
            os.environ["TMP"] = tmp_s
            os.environ["TMPDIR"] = tmp_s


_configure_temp_env()


def _assert_safe_sync_root(root: Path | str) -> Path:
    """Guard `--root` against site-protected drives, outside-workspace paths, and protected P-class directories."""
    raw_str = str(root).strip()
    if not raw_str:
        raise ValueError("sync_skills root must not be empty")
    raw_prefix = raw_str[:2].upper()
    abs_drive = os.path.splitdrive(os.path.abspath(raw_str))[0].upper()
    workspace_drive = ROOT.drive.upper()
    for drv in (raw_prefix if raw_prefix.endswith(":") else "", abs_drive):
        if drv in _FORBIDDEN_DRIVES:
            raise ValueError(f"严禁访问或写入受保护盘符 {drv}: {raw_str} (Hard Rule 19)")
    if workspace_drive and abs_drive != workspace_drive:
        raise ValueError(
            f"sync_skills --root 必须位于工作区盘符 {workspace_drive} (收到 {abs_drive or raw_str!r})"
        )

    rp = Path(raw_str).resolve()
    res_drive = rp.drive.upper()
    if res_drive in _FORBIDDEN_DRIVES or (workspace_drive and res_drive != workspace_drive):
        raise ValueError(f"路径解析后落在禁止盘符 {res_drive}: {rp} (Hard Rule 19)")

    parts_low = tuple(p.lower() for p in rp.parts)
    for part, part_low in zip(rp.parts, parts_low):
        if part_low in (*site_policy.ROOT_DIRS_LOW, ".planning") or site_policy.has_protected_prefix(part):
            raise ValueError(f"严禁写入受保护 P 类目录 ({part}): {rp} (Hard Rule 19)")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"严禁写入受保护资产目录 ({part}): {rp} (Hard Rule 19)")
    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"严禁写入受保护只读目录: {rp} (Hard Rule 19)")

    if rp == ROOT:
        return rp

    if rp.is_relative_to(ROOT):
        for rel_sub in _PROTECTED_ROOT_SUBDIRS:
            if rp.is_relative_to(ROOT / rel_sub):
                raise ValueError(f"严禁在受保护子目录 {rel_sub} 内同步写入: {rp} (Hard Rule 19)")
        rel_first = rp.relative_to(ROOT).parts[0]
        if site_policy.has_protected_prefix(rel_first):
            raise ValueError(f"严禁在受保护子目录 {rel_first} 内同步写入: {rp} (Hard Rule 19)")
        if rp.is_relative_to(ROOT / "var" / "cache"):
            return rp
        raise ValueError(
            f"sync_skills --root 仅允许 {ROOT} 或 var\\cache\\ 下的临时目录，拒绝: {rp}"
        )

    # Outside <LMV>: allow ONLY an explicit D: scratch path under var\cache\
    has_var_cache = any(
        parts_low[i : i + 2] == ("var", "cache") for i in range(len(parts_low) - 1)
    )
    if has_var_cache:
        return rp

    raise ValueError(
        f"sync_skills --root 必须位于 {ROOT}（或 D: var\\cache\\ 临时目录），拒绝外部路径: {rp}"
    )

_UTF8_BOM = b"\xef\xbb\xbf"
_STAMP_RE = re.compile(
    r"(<!--[^\n]*?sha256 前 16 位 )(?P<stamp><16 位>|<16[^>]*>|[0-9a-fA-F]{16})([^\n]*?-->)"
)
_STAMP_VERSION_RE = re.compile(
    r"<!--[^\n]*?SKILL\.md[，,]\s*(?P<version>\d+\.\d+\.\d+(?:-draft)?)[，,]\s*sha256 前 16 位\s+(?P<stamp><16 位>|<16[^>]*>|[0-9a-fA-F]{16})[^\n]*?-->"
)
_HEX16_RE = re.compile(r"^[0-9a-f]{16}$")


def parse_stamp(text: str) -> dict[str, str | None]:
    """Extract version (e.g. '7.1.0' or draft) and 16-char stamp from SKILL.md header."""
    lf_text = normalize_lf(text)
    m = _STAMP_VERSION_RE.search(lf_text)
    if m:
        return {"version": m.group("version"), "stamp": m.group("stamp")}
    m2 = _STAMP_RE.search(lf_text)
    return {"version": None, "stamp": m2.group("stamp") if m2 else None}


def normalize_lf(text: str) -> str:
    """Normalize CRLF and lone CR line endings to strict LF without BOM."""
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def canonicalize_text(text: str) -> str:
    """Normalize line endings and reset the 16-hex stamp token to PLACEHOLDER."""
    lf_text = normalize_lf(text)
    matches = list(_STAMP_RE.finditer(lf_text))
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly 1 sync-skills sha256 header comment, found {len(matches)}"
        )
    return _STAMP_RE.sub(
        lambda m: f"{m.group(1)}{PLACEHOLDER}{m.group(3)}", lf_text, count=1
    )


def compute_stamped(text: str) -> tuple[bytes, str, str, int]:
    """Return (stamped_utf8_bytes, canonical_sha256, prefix16, line_count)."""
    canonical_text = canonicalize_text(text)
    canonical_sha256 = hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()
    prefix16 = canonical_sha256[:16]
    stamped_text = _STAMP_RE.sub(
        lambda m: f"{m.group(1)}{prefix16}{m.group(3)}", canonical_text, count=1
    )
    stamped_bytes = stamped_text.encode("utf-8")
    line_count = len(stamped_text.splitlines())

    if stamped_bytes.startswith(_UTF8_BOM):
        raise ValueError("Stamped SKILL.md must not start with UTF-8 BOM")
    if b"\r" in stamped_bytes:
        raise ValueError("Stamped SKILL.md contains CR (\\r); strict LF required")
    if len(stamped_bytes) > MAX_BYTES:
        raise ValueError(
            f"Stamped SKILL.md is {len(stamped_bytes)} bytes (exceeds {MAX_BYTES} byte cap)"
        )
    if line_count > MAX_LINES:
        raise ValueError(
            f"Stamped SKILL.md has {line_count} lines (exceeds {MAX_LINES} line cap)"
        )
    return stamped_bytes, canonical_sha256, prefix16, line_count


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        try:
            if target.read_bytes() == payload:
                return
        except OSError:
            pass
    tmp = target.with_name(f"{target.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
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


def sync_all(root: Path | str = ROOT) -> dict:
    """Normalize, stamp deterministic SHA-256 prefix, validate caps, and sync all 3 SKILL.md targets."""
    _configure_temp_env()
    root_path = _assert_safe_sync_root(root)
    source_path = root_path / SOURCE_REL
    if not source_path.is_file():
        raise FileNotFoundError(f"Missing canonical skill source: {source_path}")

    raw = source_path.read_bytes()
    if raw.startswith(_UTF8_BOM):
        raw = raw[len(_UTF8_BOM) :]
    source_text = raw.decode("utf-8")

    stamped_bytes, canonical_sha256, prefix16, line_count = compute_stamped(source_text)
    stamped_sha256 = hashlib.sha256(stamped_bytes).hexdigest()
    stamp_info = parse_stamp(stamped_bytes.decode("utf-8"))
    warnings: list[str] = []
    if len(stamped_bytes) > WARN_BYTES:
        warnings.append(
            f"SKILL.md size {len(stamped_bytes)} bytes exceeds soft warning threshold {WARN_BYTES} bytes (hard cap {MAX_BYTES} bytes)"
        )

    targets = [root_path / rel for rel in TARGET_RELS]
    for target in targets:
        _atomic_write_bytes(target, stamped_bytes)

    return {
        "ok": True,
        "version": stamp_info.get("version"),
        "canonical_sha256": canonical_sha256,
        "prefix16": prefix16,
        "stamped_sha256": stamped_sha256,
        "bytes": len(stamped_bytes),
        "lines": line_count,
        "warnings": warnings,
        "targets": [str(t) for t in targets],
    }


def verify_sync(root: Path | str = ROOT, *, strict: bool = True) -> dict:
    """Verify all 3 SKILL.md files exist, are LF-only, within caps, byte-identical, and hash-valid."""
    root_path = _assert_safe_sync_root(root)
    targets = [root_path / rel for rel in TARGET_RELS]
    errors: list[str] = []
    raw_by_target: dict[str, bytes] = {}

    for target in targets:
        key = str(target)
        if not target.is_file():
            errors.append(f"Missing target file: {target}")
            continue
        raw = target.read_bytes()
        raw_by_target[key] = raw
        if raw.startswith(_UTF8_BOM):
            errors.append(f"UTF-8 BOM forbidden in {target}")
        if b"\r" in raw:
            errors.append(f"CR (\\r) line ending forbidden in {target}")
        if len(raw) > MAX_BYTES:
            errors.append(f"{target} size {len(raw)} exceeds {MAX_BYTES} bytes")
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"{target} is not valid UTF-8: {exc}")
            continue
        lines = len(decoded.splitlines())
        if lines > MAX_LINES:
            errors.append(f"{target} line count {lines} exceeds {MAX_LINES} lines")

    canonical_sha256 = None
    stamped_sha256 = None
    prefix16 = None
    skill_version = None
    byte_count = 0
    line_count = 0
    warnings: list[str] = []

    if len(raw_by_target) == len(targets):
        payloads = list(raw_by_target.values())
        first_raw = payloads[0]
        byte_count = len(first_raw)
        if byte_count > WARN_BYTES:
            warnings.append(
                f"SKILL.md size {byte_count} bytes exceeds soft warning threshold {WARN_BYTES} bytes (hard cap {MAX_BYTES} bytes)"
            )
        stamped_sha256 = hashlib.sha256(first_raw).hexdigest()
        for idx, other_raw in enumerate(payloads[1:], start=1):
            if other_raw != first_raw:
                errors.append(
                    f"Byte mismatch between {targets[0]} and {targets[idx]}"
                )
        try:
            first_text = first_raw.decode("utf-8")
            line_count = len(first_text.splitlines())
            skill_version = parse_stamp(first_text).get("version")
            matches = list(_STAMP_RE.finditer(first_text))
            if len(matches) != 1:
                errors.append(
                    f"Expected 1 sync-skills sha256 comment in {targets[0]}, found {len(matches)}"
                )
            else:
                embedded = matches[0].group("stamp")
                prefix16 = embedded
                if not _HEX16_RE.match(embedded):
                    errors.append(
                        f"Embedded stamp {embedded!r} is not 16 lowercase hex digits"
                    )
                canonical_text = _STAMP_RE.sub(
                    lambda m: f"{m.group(1)}{PLACEHOLDER}{m.group(3)}",
                    first_text,
                    count=1,
                )
                canonical_sha256 = hashlib.sha256(
                    canonical_text.encode("utf-8")
                ).hexdigest()
                if embedded != canonical_sha256[:16]:
                    errors.append(
                        f"Embedded prefix {embedded!r} != canonical sha256[:16] {canonical_sha256[:16]!r}"
                    )
        except UnicodeDecodeError:
            pass

    result = {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "version": skill_version,
        "canonical_sha256": canonical_sha256,
        "prefix16": prefix16,
        "stamped_sha256": stamped_sha256,
        "bytes": byte_count,
        "lines": line_count,
        "targets": [str(t) for t in targets],
    }
    if errors and strict:
        raise ValueError("; ".join(errors))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync or verify unified LMV Skill entrypoints."
    )
    parser.add_argument(
        "--root",
        default=str(ROOT),
        help="LMV workspace root (default: <LMV>).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify existing files without rewriting.",
    )
    args = parser.parse_args(argv)
    _configure_temp_env()
    _assert_safe_sync_root(args.root)

    if args.check:
        report = verify_sync(args.root, strict=False)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        for w in report.get("warnings", ()):
            print(f"[WARN] {w}", file=sys.stderr)
        return 0 if report["ok"] else 1

    sync_all(args.root)
    report = verify_sync(args.root, strict=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    for w in report.get("warnings", ()):
        print(f"[WARN] {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
