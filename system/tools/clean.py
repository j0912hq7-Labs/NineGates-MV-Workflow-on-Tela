"""LMV Strictly Non-Destructive Cleanup Planner (`clean.py`).

ONLY supports `--plan` (zero file deletions, zero renames, zero mutations).
Explicitly refuses any `--execute` / `--delete` / `--purge` flag and directs to owner approval
per Hard Rule 5 and Section 14.4.

Scans `var\\jobs`, `var\\openfilm`, `var\\blender`, and `var\\spill`, enforcing the Hard Protection
Denylist across all P-class assets, active background service directories, registered production &
candidate weights, regression/replay/calibration fixtures (`Duty100`, `Glass`, `SongHook`,
`LookR2P020`, `LookR3Light07`, `LookR4RedFan`, `LookR5StageA06`, `owner_six`, `owner_picks*`,
`owner_body`), `state.db` / `selection.json` / `failures.jsonl` referenced artifacts, and active
`gpu.lock` jobs.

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
import sqlite3
import sys
import time
from typing import Any, Sequence

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import job_proc
import state_db

_TMP_ENV = job_proc.temp_env(ROOT)
os.environ.update(_TMP_ENV)

EXFAT_CLUSTER_BYTES = 512 * 1024  # 512 KiB clusters: the exFAT volume this was measured on; adjust for yours (Section 2.1 & 14.3)
DEFAULT_STALE_DAYS = 14.0

SCANNED_VAR_SUBDIRS: tuple[str, ...] = (
    "var/jobs",
    "var/openfilm",
    "var/blender",
    "var/spill",
)

# Hard Protection Denylist (P-class, active services, regression/eval/calibration fixtures)
PROTECTED_PATH_PATTERNS: tuple[str, ...] = (
    *site_policy.ROOT_DIRS,
    "DEMO/*",
    *site_policy.PREFIX_GLOBS,
    *site_policy.PREFIX_CHILD_GLOBS,
    *site_policy.SUBSTRING_GLOBS,
    ".planning",
    ".planning/*",
    "archive/audit",
    "archive/audit/*",
    "archive/accepted",
    "archive/accepted/*",
    "assets/music",
    "assets/music/*",
    "assets/previz",
    "assets/previz/*",
    "*/deliver",
    "*/deliver/*",
    "*07_cache/perf*",
    "*09_driver_5080*",
    "*tools_py312*",
    "var/bench",
    "var/bench/*",
    "var/openfilm/browsers",
    "var/openfilm/skills",
    "var/openfilm/home",
)

PROTECTED_FIXTURE_NAMES: tuple[str, ...] = (
    "Duty100",
    "Glass",
    "SongHook",
    "LookR2P020",
    "LookR3Light07",
    "LookR4RedFan",
    "LookR5StageA06",
    "owner_six",
    "owner_picks*",
    "owner_body",
)

FORBIDDEN_EXEC_FLAGS: frozenset[str] = frozenset(
    {
        "--execute",
        "--delete",
        "--rm",
        "--remove",
        "--purge",
        "--apply",
        "--force",
        "--yes",
        "-f",
        "-y",
    }
)


def _exfat_alloc_bytes(logical_bytes: int) -> int:
    if logical_bytes <= 0:
        return 0
    return ((logical_bytes + EXFAT_CLUSTER_BYTES - 1) // EXFAT_CLUSTER_BYTES) * EXFAT_CLUSTER_BYTES


def _measure_tree(path: Path) -> tuple[int, int, int, float]:
    """Return `(file_count, logical_bytes, exfat_512k_bytes, newest_mtime)`."""
    if path.is_file():
        st = path.stat()
        return 1, st.st_size, _exfat_alloc_bytes(st.st_size), st.st_mtime

    file_count = 0
    logical_bytes = 0
    alloc_bytes = 0
    newest_mtime = path.stat().st_mtime if path.exists() else 0.0
    for dirpath, _, filenames in os.walk(path):
        for fn in filenames:
            fp = Path(dirpath) / fn
            try:
                st = fp.stat()
            except OSError:
                continue
            file_count += 1
            logical_bytes += st.st_size
            alloc_bytes += _exfat_alloc_bytes(st.st_size)
            if st.st_mtime > newest_mtime:
                newest_mtime = st.st_mtime
    return file_count, logical_bytes, alloc_bytes, newest_mtime


def _load_registered_paths(root: Path) -> set[Path]:
    protected: set[Path] = set()
    for rel in ("system/config/registry.json", "system/config/challenger.json"):
        cfg_p = root / rel
        if not cfg_p.is_file():
            continue
        try:
            data = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        assets = data.get("assets", {}) if "assets" in data else {"challenger": data}
        for row in assets.values():
            if isinstance(row, dict) and isinstance(row.get("path"), str):
                raw_p = Path(row["path"])
                resolved = (raw_p if raw_p.is_absolute() else (root / raw_p)).resolve()
                protected.add(resolved)
    return protected


def _load_failure_referenced_jobs(root: Path) -> set[str]:
    f_path = root / "system" / "skills" / "live-action-mv" / "data" / "failures.jsonl"
    jobs: set[str] = set()
    if not f_path.is_file():
        return jobs
    for line in f_path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        job = str(rec.get("job", "")).strip()
        if job:
            jobs.add(job)
        ev = str(rec.get("evidence_path", ""))
        for part in ev.replace("\\", "/").split(";"):
            part = part.strip()
            if part.startswith("var/jobs/"):
                seg = part.split("/")
                if len(seg) >= 3 and seg[2]:
                    jobs.add(seg[2])
    return jobs


def _sha256_file_fast(path: Path) -> str | None:
    try:
        import hashlib

        with path.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest().lower()
    except OSError:
        return None


def _extract_refs_from_approval_obj(
    obj: Any,
    *,
    known_jobs: set[str],
    selected_jobs: set[str],
    selected_shas: set[str],
) -> None:
    """Recursively collect 64-hex SHA-256s and var/jobs/<name> references from approval metadata."""
    import re

    if isinstance(obj, str):
        s = obj.strip()
        if not s:
            return
        if re.fullmatch(r"[0-9a-fA-F]{64}", s):
            selected_shas.add(s.lower())
        norm = s.replace("\\", "/")
        if "var/jobs/" in norm:
            after = norm.split("var/jobs/", 1)[1].split("/", 1)[0].strip()
            if after:
                selected_jobs.add(after)
        if s in known_jobs:
            selected_jobs.add(s)
        for prefix in ("job:", "job=", "clip:", "still:"):
            if s.lower().startswith(prefix):
                cand = s[len(prefix) :].strip().split("/", 1)[0].split(":", 1)[0]
                if cand in known_jobs:
                    selected_jobs.add(cand)
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{0,47}", norm):
            if tok in known_jobs:
                selected_jobs.add(tok)
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in ("job", "job_id", "job_name") and isinstance(v, str) and v.strip():
                selected_jobs.add(v.strip())
            _extract_refs_from_approval_obj(
                v,
                known_jobs=known_jobs,
                selected_jobs=selected_jobs,
                selected_shas=selected_shas,
            )
        return
    if isinstance(obj, (list, tuple, set)):
        for item in obj:
            _extract_refs_from_approval_obj(
                item,
                known_jobs=known_jobs,
                selected_jobs=selected_jobs,
                selected_shas=selected_shas,
            )


FILMS = ("preview_master", "master", "clean_master", "delivery_mp4")


def _homes(row: sqlite3.Row, project: Path) -> list[Path]:
    """Where the files behind a row of the ledger lie. The row of a sequence names only its list; the frames lie somewhere else."""
    raw = Path(str(row["path"] or ""))
    try:
        told = json.loads(row["metadata_json"] or "{}")
    except ValueError:
        told = {}
    found = [raw if raw.is_absolute() else project / raw]
    found += [Path(str(told[k])) for k in ("sequence_dir", "out_dir") if told.get(k)] + [Path(str(told[k])).parent for k in ("sequence_pattern", "pattern") if told.get(k)]
    return [p.resolve() for p in found]


def _load_project_selected_refs(root: Path) -> tuple[set[str], set[str], set[Path], list[str]]:
    """(names of selected jobs, fingerprints, files and folders that a film or a choice of his stands on, ledgers that could not be read)."""
    selected_jobs: set[str] = set()
    selected_shas: set[str] = set()
    kept: set[Path] = set()
    unreadable: list[str] = []
    projects_dir = root / "projects"
    if not projects_dir.is_dir():
        return selected_jobs, selected_shas, kept, unreadable

    jobs_dir = root / "var" / "jobs"
    known_jobs = (
        {p.name for p in jobs_dir.iterdir() if p.is_dir()}
        if jobs_dir.is_dir()
        else set()
    )

    for db_file in projects_dir.rglob("state.db"):
        if not db_file.is_file():
            continue
        has_full_schema = False
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            try:
                tables = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table';"
                    ).fetchall()
                }
                has_full_schema = {
                    "project_meta",
                    "artifacts",
                    "version_states",
                    "approvals",
                    "stage_gates",
                    "experiments",
                    "events",
                }.issubset(tables)

                if "version_states" in tables:
                    for (sha,) in conn.execute(
                        "SELECT DISTINCT file_sha256 FROM version_states WHERE selection = '入选';"
                    ).fetchall():
                        if sha:
                            selected_shas.add(str(sha).strip().lower())

                # Evaluate active approvals/exceptions via state_db without mutating disk
                if "approvals" in tables:
                    if has_full_schema:
                        ev = state_db.evaluate_approvals(db_file.parent)
                    else:
                        ev = state_db._evaluate_approvals_conn(conn)
                    for app in ev.get("active", ()):
                        if app.get("kind") not in ("approval", "exception"):
                            continue
                        out_sha = str(app.get("output_sha256") or "").strip().lower()
                        if out_sha and len(out_sha) == 64:
                            selected_shas.add(out_sha)
                        for fld in ("scope", "shot", "version"):
                            if app.get(fld):
                                _extract_refs_from_approval_obj(
                                    app[fld],
                                    known_jobs=known_jobs,
                                    selected_jobs=selected_jobs,
                                    selected_shas=selected_shas,
                                )
                        raw_inputs = app.get("inputs_json")
                        if raw_inputs:
                            try:
                                parsed_in = json.loads(str(raw_inputs))
                            except (ValueError, TypeError):
                                parsed_in = raw_inputs
                            _extract_refs_from_approval_obj(
                                parsed_in,
                                known_jobs=known_jobs,
                                selected_jobs=selected_jobs,
                                selected_shas=selected_shas,
                            )

                if "artifacts" in tables:
                    art_rows = conn.execute("SELECT * FROM artifacts;").fetchall()
                    # A film that still exists keeps everything it was made of, whether or not he has said yes to it yet.
                    selected_shas |= {str(r["sha256"]).lower() for r in art_rows if r["kind"] in FILMS and any(p.exists() for p in _homes(r, db_file.parent))}
                    parent_map: dict[str, list[str]] = {}
                    row_by_sha: dict[str, list[sqlite3.Row]] = {}
                    for r in art_rows:
                        s_val = str(r["sha256"] or "").strip().lower()
                        if not s_val:
                            continue
                        row_by_sha.setdefault(s_val, []).append(r)
                        try:
                            plist = json.loads(r["parent_sha256s_json"] or "[]")
                        except ValueError:
                            plist = []
                        parent_map[s_val] = [
                            str(x).strip().lower()
                            for x in plist
                            if isinstance(x, str) and len(str(x).strip()) == 64
                        ]
                    # Propagate protection transitively to ancestor artifacts of selected/approved outputs
                    queue = list(selected_shas)
                    while queue:
                        cur = queue.pop()
                        for par in parent_map.get(cur, ()):
                            if par not in selected_shas:
                                selected_shas.add(par)
                                queue.append(par)

                    for s_val in selected_shas:
                        for r in row_by_sha.get(s_val, ()):
                            kept.update(_homes(r, db_file.parent))
            finally:
                conn.close()
        except (sqlite3.Error, RuntimeError, ValueError):
            unreadable.append(db_file.parent.relative_to(projects_dir).as_posix())

    return selected_jobs, selected_shas, kept, unreadable


def _named(project: Path) -> set[Path]:
    """The files that the tables of a film name: its references, its edit list, its sheets with their control pictures, its credits. They are in use whether or not anything was made with them yet."""
    import sheet
    tables, found = [project / n for n in ("refs.json", "edit.json", "credits.json")], set()
    try:
        tables += [p for shot in sheet.shot_ids(project) for p in (sheet.layout(project)["sheets"] / shot).glob("*.json")]
    except (OSError, ValueError):
        pass
    todo: list[Any] = []
    for table in tables:
        try:
            todo.append(json.loads(table.read_text("utf-8-sig")))
        except (OSError, ValueError):
            continue
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            todo += value.values()
        elif isinstance(value, list):
            todo += value
        elif isinstance(value, str) and 3 < len(value) < 400 and ("/" in value or "\\" in value or "." in value):
            for home in (project, ROOT):
                try:
                    at = (home / value).resolve()
                    at = at.parent / "*" if "#" in at.name or "%" in at.name else at
                    if (at.parent if at.name == "*" else at).exists() and at.is_relative_to(ROOT / "var"):
                        found.add(at)
                except (OSError, ValueError):
                    continue
    return found


def _open_work(root: Path) -> tuple[dict[str, str], dict[str, str], set[Path], dict[Path, str]]:
    """({job: why it has to stay}, {job: the card on which he saw it and took another}, files a film at work stands on, {what a power cut left: why it is of no use}). A job is in use as long as a question about it is
    open, a wish of his about it is owed, or a later one starts from it; whether it was chosen says nothing about that."""
    import film as fm
    import flow
    stays: dict[str, str] = {}
    seen: dict[str, str] = {}
    used: set[Path] = set()
    left: dict[Path, str] = {}
    for db in sorted((root / "projects").glob("*/state.db")):
        if not state_db.is_strict(db.parent) or not state_db.has_table(db.parent, "shoots"):
            continue
        film = fm.Film(db.parent)
        left |= flow.leftovers(film)[1]
        if not film.delivered:
            used |= _named(db.parent)
            for row in fm.rows(db.parent, "SELECT * FROM artifacts WHERE kind IN ('layer', 'graphics_mov', 'matte')"):
                used.update(_homes(row, db.parent))
        for card in film.cards:
            for job in (i["job"] for i in card.items if i.get("job")):
                if film.open(card):
                    stays[job] = f"{card.code} 还在等他回"
                else:
                    seen[job] = card.code
        for what, kind in fm.PICKED.items():
            for shot in film.shots:
                stays |= {s.job: "还没给他看过" for s in film.unseen(what, shot)}
                last = film.last(kind, shot)
                if last and not last.yes and last.note:
                    stays |= {i["job"]: f"他看了 {last.card.code} 说“{last.note}”，还要照着改" for i in last.card.items if i.get("job") and i.get("shot", shot) == shot}
        first = {s.job: s.recipe["init"]["job"] for s in film.shoots if s.recipe.get("init")}
        todo = list(stays)
        while todo:
            if (base := first.get(todo.pop())) and base not in stays:
                stays[base] = "后面那张是从它改的"
                todo.append(base)
    return stays, seen, used, left


def match_hard_denylist(item_path: Path, root: Path, registered_paths: set[Path]) -> str | None:
    """Return non-empty protection reason if `item_path` hits any Hard Protection Denylist rule."""
    resolved = item_path.resolve()
    for reg_p in registered_paths:
        if resolved == reg_p or reg_p.is_relative_to(resolved) or resolved.is_relative_to(reg_p):
            return f"已登记权重/生产或候选资产 ({reg_p.name})"

    try:
        rel_posix = resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        rel_posix = resolved.as_posix()

    name = item_path.name
    for pat in PROTECTED_FIXTURE_NAMES:
        if fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(name.lower(), pat.lower()):
            return f"回归/回放/标定保护样本 ({pat})"

    for pat in PROTECTED_PATH_PATTERNS:
        if fnmatch.fnmatchcase(rel_posix, pat) or fnmatch.fnmatchcase(rel_posix.lower(), pat.lower()):
            return f"P级/运行中服务硬保护路径 ({pat})"
        if fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(name.lower(), pat.lower()):
            return f"P级/运行中服务硬保护名称 ({pat})"

    return None


def build_cleanup_plan(
    root: Path = ROOT,
    *,
    min_age_days: float = DEFAULT_STALE_DAYS,
) -> dict[str, Any]:
    root = root.resolve()
    now_ts = time.time()
    lock_info = job_proc.GpuLock.inspect(root / "var" / "gpu.lock")
    active_job_name = ""
    if lock_info.get("locked") and isinstance(lock_info.get("metadata"), dict):
        active_job_name = str(lock_info["metadata"].get("job") or "").strip()

    registered_paths = _load_registered_paths(root)
    failure_jobs = _load_failure_referenced_jobs(root)
    selected_jobs, selected_shas, kept, unreadable = _load_project_selected_refs(root)
    stays, seen, used, left = _open_work(root) if root == ROOT.resolve() and not unreadable else ({}, {}, set(), {})
    kept |= used

    candidates: list[dict[str, Any]] = []
    protected_skipped: list[dict[str, Any]] = []
    scanned_roots: list[str] = []

    for sub_rel in SCANNED_VAR_SUBDIRS:
        sub_dir = root / sub_rel
        scanned_roots.append(str(sub_dir))
        if not sub_dir.is_dir():
            continue

        for entry in sorted(sub_dir.iterdir(), key=lambda p: p.name.lower()):
            deny_reason = match_hard_denylist(entry, root, registered_paths)
            if deny_reason:
                protected_skipped.append(
                    {"path": str(entry), "category": sub_rel, "reason": deny_reason}
                )
                continue

            if entry.resolve().parent in kept or any(p.is_relative_to(entry.resolve()) for p in kept):
                protected_skipped.append(
                    {"path": str(entry), "category": sub_rel, "reason": "里面有片子用到的、或者他选过的文件"}
                )
                continue

            if unreadable:
                protected_skipped.append(
                    {"path": str(entry), "category": sub_rel, "reason": f"{'、'.join(unreadable)} 的账本打不开，不知道它用了哪些，先都不列"}
                )
                continue

            if active_job_name and entry.name == active_job_name:
                protected_skipped.append(
                    {"path": str(entry), "category": sub_rel, "reason": "当前持有 gpu.lock 正在运行的作业"}
                )
                continue

            if sub_rel == "var/jobs" and (entry.name in stays or entry.name.startswith(".")):
                protected_skipped.append({"path": str(entry), "category": sub_rel, "reason": stays.get(entry.name, "程序自己记事用的")})
                continue

            if sub_rel == "var/jobs":
                if (entry / "selection.json").is_file() or entry.name in selected_jobs:
                    protected_skipped.append(
                        {"path": str(entry), "category": sub_rel, "reason": "已入选定妆/镜头作业 (selection)"}
                    )
                    continue

                if entry.name in failure_jobs:
                    protected_skipped.append(
                        {
                            "path": str(entry),
                            "category": sub_rel,
                            "reason": "失败库 (failures.jsonl) 证据引用样本",
                        }
                    )
                    continue

                # Check if result.json or direct job output sha matches any selected/approved artifact in state.db
                res_file = entry / "result.json"
                if res_file.is_file():
                    try:
                        rdata = json.loads(res_file.read_text(encoding="utf-8-sig"))
                        shas = {
                            str(rdata.get(k, "")).lower()
                            for k in ("sha256", "raw_sha256", "final_sha256")
                            if rdata.get(k)
                        }
                        if shas & selected_shas:
                            protected_skipped.append(
                                {"path": str(entry), "category": sub_rel, "reason": "产物哈希已在项目 state.db 入选或获有效批准"}
                            )
                            continue
                    except (OSError, json.JSONDecodeError):
                        pass

                if selected_shas and entry.is_dir():
                    matched_direct_media = False
                    for media_name in ("portrait.png", "candidate.mp4", "master.mp4"):
                        mf = entry / media_name
                        if mf.is_file():
                            m_sha = _sha256_file_fast(mf)
                            if m_sha and m_sha in selected_shas:
                                matched_direct_media = True
                                break
                    if matched_direct_media:
                        protected_skipped.append(
                            {"path": str(entry), "category": sub_rel, "reason": "媒体产物哈希已在项目 state.db 获有效批准/破例保护"}
                        )
                        continue

            f_count, l_bytes, a_bytes, newest_mtime = _measure_tree(entry)
            age_days = max(0.0, (now_ts - newest_mtime) / 86400.0)

            # Never touch recently modified potentially-running job folders (< 2 hours without run.json)
            if sub_rel == "var/jobs" and entry.is_dir() and not (entry / "run.json").is_file() and not (entry / "song.json").is_file() and age_days < (2.0 / 24.0):
                protected_skipped.append(
                    {"path": str(entry), "category": sub_rel, "reason": "近期活动且尚无 run.json 的未结作业 (< 2h)"}
                )
                continue

            if sub_rel == "var/jobs" and age_days < min_age_days:
                protected_skipped.append(
                    {
                        "path": str(entry),
                        "category": sub_rel,
                        "reason": f"未满保留期 ({age_days:.1f} 天 < {min_age_days:g} 天，14.4 #2)",
                    }
                )
                continue

            if sub_rel in ("var/openfilm", "var/blender", "var/spill"):
                if f_count == 0:
                    protected_skipped.append(
                        {"path": str(entry), "category": sub_rel, "reason": "空运行时子目录骨架 (0 files)"}
                    )
                    continue
                if min_age_days > 0 and age_days < (1.0 / 24.0):
                    protected_skipped.append(
                        {"path": str(entry), "category": sub_rel, "reason": "近期活跃临时目录 (< 1h，防跨端误清 14.4 #4)"}
                    )
                    continue

            if lock_info.get("locked") and sub_rel in ("var/spill", "var/openfilm", "var/blender"):
                protected_skipped.append(
                    {"path": str(entry), "category": sub_rel, "reason": "gpu.lock 占用期间跳过共享临时目录项"}
                )
                continue

            candidates.append(
                {
                    "path": str(entry),
                    "name": entry.name,
                    "category": sub_rel,
                    "age_days": round(age_days, 2),
                    "file_count": f_count,
                    "logical_bytes": l_bytes,
                    "exfat_512k_bytes": a_bytes,
                    "reason": (
                        f"他看过，没选（{seen[entry.name]}）"
                        if sub_rel == "var/jobs" and entry.name in seen
                        else f"没给他看过，哪部片子都没用到，放了 {age_days:.0f} 天"
                        if sub_rel == "var/jobs"
                        else f"{sub_rel} 历史临时渲染产物"
                    ),
                }
            )

    for half, why in sorted(left.items()):
        n, logical, allocated, newest = _measure_tree(half)
        candidates.append({"path": str(half), "name": half.name, "category": "断电留下的", "age_days": round(max(0.0, (now_ts - newest) / 86400.0), 2),
                           "file_count": n, "logical_bytes": logical, "exfat_512k_bytes": allocated, "reason": why})

    total_logical = sum(c["logical_bytes"] for c in candidates)
    total_exfat = sum(c["exfat_512k_bytes"] for c in candidates)
    total_files = sum(c["file_count"] for c in candidates)

    return {
        "ok": True,
        "mode": "plan_only",
        "mutated_files": 0,
        "root": str(root),
        "min_age_days": min_age_days,
        "gpu_locked": bool(lock_info.get("locked")),
        "gpu_lock_metadata": lock_info.get("metadata"),
        "scanned_roots": scanned_roots,
        "denylist_enforced": {
            "protected_path_patterns": list(PROTECTED_PATH_PATTERNS),
            "protected_fixtures": list(PROTECTED_FIXTURE_NAMES),
            "registered_assets_count": len(registered_paths),
        },
        "candidate_count": len(candidates),
        "protected_skipped_count": len(protected_skipped),
        "totals": {
            "file_count": total_files,
            "logical_bytes": total_logical,
            "logical_mib": round(total_logical / (1024.0 * 1024.0), 2),
            "exfat_512k_bytes": total_exfat,
            "exfat_512k_mib": round(total_exfat / (1024.0 * 1024.0), 2),
        },
        "candidates": candidates,
        "protected_skipped": protected_skipped,
        "notice": "只读清理计划（0 删除 / 0 搬移）。按硬规则第 5 条与 14.4，须用户逐项确认后方可隔离或删除。",
    }


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(ROOT))
    raw_args = list(argv) if argv is not None else sys.argv[1:]

    # Strictly intercept and refuse any destructive execution flag BEFORE argparse
    for tok in raw_args:
        head = tok.split("=", 1)[0].strip().lower()
        if head in FORBIDDEN_EXEC_FLAGS:
            msg = (
                f"拒绝参数 {tok!r}：clean.py 严格只支持只读 '--plan' 模式，禁止自动执行删除或搬移！"
                "请先将 '--plan' 输出的清单交用户逐项书面确认（硬规则第 5 条 / 手册 17）。"
            )
            if "--json" in raw_args:
                print(json.dumps({"ok": False, "error": msg, "mutated_files": 0}, ensure_ascii=False, indent=2))
            else:
                print(f"[clean 拒绝执行] {msg}", file=sys.stderr)
            return 2

    ap = argparse.ArgumentParser(
        prog="clean.py",
        description="LMV 非破坏性只读清理计划生成器（仅支持 --plan，永不删除任何文件）",
    )
    ap.add_argument("--plan", action="store_true", help="生成只读清理候选清单（必填）")
    ap.add_argument("--root", default=str(ROOT), help="LMV 工作区根目录（默认 <LMV>）")
    ap.add_argument(
        "--age-days",
        type=float,
        default=DEFAULT_STALE_DAYS,
        help="var\\jobs 未入选作业最小保留天数（默认 14 天，14.4 #2）",
    )
    ap.add_argument("--json", action="store_true", help="输出完整 JSON 计划")
    args, unknown = ap.parse_known_args(raw_args)

    if unknown:
        msg = f"不支持的参数 {unknown}：clean.py 仅支持 '--plan [--age-days N] [--json]'"
        if args.json:
            print(json.dumps({"ok": False, "error": msg, "mutated_files": 0}, ensure_ascii=False, indent=2))
        else:
            print(f"[clean 错误] {msg}", file=sys.stderr)
        return 2

    if not args.plan:
        msg = "必须显式传入 '--plan'（clean.py 仅生成只读清理清单，不执行任何删除；待用户确认后手工处理）"
        if args.json:
            print(json.dumps({"ok": False, "error": msg, "mutated_files": 0}, ensure_ascii=False, indent=2))
        else:
            print(f"[clean 提示] {msg}", file=sys.stderr)
        return 2

    plan = build_cleanup_plan(Path(args.root), min_age_days=max(0.0, args.age_days))
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(
            f"[clean --plan] 工作区 {plan['root']} | gpu.lock={'占用' if plan['gpu_locked'] else '空闲'} | "
            f"保留阈值 {plan['min_age_days']:g} 天"
        )
        print(
            f"扫描目录: {', '.join(SCANNED_VAR_SUBDIRS)} | "
            f"保护跳过: {plan['protected_skipped_count']} 项 | "
            f"可清理候选: {plan['candidate_count']} 项 "
            f"(逻辑 {plan['totals']['logical_mib']} MiB / exFAT 512K 簇占用 {plan['totals']['exfat_512k_mib']} MiB)"
        )
        for c in plan["candidates"]:
            print(
                f"  [候选] {c['category']}/{c['name']} | {c['age_days']}d | "
                f"{c['file_count']} files | {round(c['exfat_512k_bytes'] / (1024 * 1024), 2)} MiB | {c['reason']}"
            )
        print(plan["notice"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
