"""LMV Dual-Mode Headless Blender 5.3.1 Runner (CLI launcher + internal `-P` script).

- Outside Blender (`bpy` absent): validates `job.json` & `assets\\sets\\credits.json` (9-field CC0 / CC-BY 4.0
  gate rejecting NC/ND/SA/unknown), acquires `var\\gpu.lock` via `job_proc.GpuLock` (unless `--cpu-test`),
  and spawns `blender.exe -b ... --factory-startup --python-exit-code 1 -P render_shot.py -- ...` inside a
  Win32 Job Object (`job_proc.run_in_job`) with D:-only temp/cache dirs.
- Inside Blender (`bpy` importable): asserts Blender `5.3.x`, forces `Standard` view (`Look='None'`,
  `exposure=0.0`, `gamma=1.0`), `START` `0.5` half-frame shutter, 5.x `scene.compositing_node_group` API,
  `media_type='IMAGE'` -> `OPEN_EXR` 32-bit float `ZIP`, mandatory `OPTIX` GPU activation (never silently
  falling back to CPU!), ramped `audio.json` / `light-cues.json` keyframing, and `--null-composite-test`
  verifying `<= 0.02 / 1023` pass-through fidelity.

UTF-8 no BOM, LF, Python 3.12+ / Blender 5.3.1 embedded Python. Exposes `def main(argv=None) -> int:`.
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Mapping, Sequence

try:
    import bpy  # type: ignore[import-not-found]

    _IN_BLENDER = getattr(bpy, "app", None) is not None and hasattr(bpy.app, "version")
except ImportError:
    bpy = None  # type: ignore[assignment]
    _IN_BLENDER = False

TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = TOOLS_DIR.parent.parent
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
import job_proc  # noqa: E402

os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")

try:
    import state_db  # noqa: E402
except Exception:
    state_db = None  # type: ignore[assignment]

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


def _assert_safe_write_path(
    target: str | os.PathLike[str],
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    is_dir: bool = False,
    context: str = "output",
) -> Path:
    """Enforce Hard Rule 19 (site-protected drives forbidden), strict `<LMV>` containment, and P-class write blocks."""
    raw_s = str(target).strip()
    if not raw_s or "\x00" in raw_s:
        raise ValueError(f"{context}: 输出路径不能为空")
    s_clean = raw_s[4:] if raw_s.startswith("\\\\?\\") else raw_s
    if raw_s.startswith("\\\\") and not raw_s.startswith("\\\\?\\"):
        raise ValueError(f"硬规则 19 拦截 ({context}): 禁止写入 UNC 路径 ({raw_s!r})")
    m_drv = re.match(r"^([A-Za-z]):", s_clean)
    raw_drv = (m_drv.group(1).upper() + ":") if m_drv else os.path.splitdrive(os.path.abspath(s_clean))[0].upper()
    if raw_drv in site_policy.DRIVES:
        raise ValueError(f"硬规则 19 拦截 ({context}): 严禁写入受保护盘符 {raw_drv} ({raw_s!r})")

    ws_root = DEFAULT_ROOT.resolve()
    ws_drv = ws_root.drive.upper()
    if ws_drv and raw_drv != ws_drv:
        raise ValueError(f"硬规则 19 拦截 ({context}): 仅允许写入 {ws_drv} 工作区，拒绝 {raw_drv} ({raw_s!r})")

    resolved = Path(raw_s).resolve()
    res_drv = resolved.drive.upper()
    if res_drv in site_policy.DRIVES or (ws_drv and res_drv != ws_drv):
        raise ValueError(f"硬规则 19 拦截 ({context}): 解析后落在禁止写入盘符 {res_drv} ({resolved})")

    root_res = Path(root).resolve()
    if not resolved.is_relative_to(ws_root):
        raise ValueError(f"写保护拦截 ({context}): 输出路径必须位于工作区 {ws_root} 内 ({resolved})")
    if not resolved.is_relative_to(root_res):
        raise ValueError(f"写保护拦截 ({context}): 输出路径必须位于工作区 {root_res} 内 ({resolved})")
    if resolved == ws_root or resolved == root_res or (not is_dir and resolved.parent == ws_root):
        raise ValueError(f"写保护拦截 ({context}): 严禁直接覆盖或写入工作区根目录 ({resolved})")

    rel_parts = resolved.relative_to(ws_root).parts
    top = rel_parts[0]
    if top.lower() in _PROTECTED_ROOT_TOPDIRS or site_policy.has_protected_prefix(top):
        raise ValueError(f"P 级/系统只读保护拦截 ({context}): 禁止写入受保护目录 {top!r} ({resolved})")
    parts_low = tuple(p.lower() for p in rel_parts)
    for part, part_low in zip(rel_parts, parts_low):
        if part_low in _PROTECTED_PART_EXACT or site_policy.has_protected_prefix(part):
            raise ValueError(f"P 级只读保护拦截 ({context}): 禁止写入受保护目录 {part!r} ({resolved})")
        if any(tok in part_low for tok in _PROTECTED_SEGMENT_SUBSTRINGS):
            raise ValueError(f"P 级资产只读保护拦截 ({context}): 禁止写入受保护目录 {part!r} ({resolved})")
    for idx in range(len(parts_low) - 1):
        if parts_low[idx : idx + 2] in (("assets", "music"), ("archive", "audit")):
            raise ValueError(f"P 级只读保护拦截 ({context}): 禁止写入受保护归档/音乐目录 ({resolved})")
    if "deliver" in parts_low and (is_dir or resolved.exists()):
        raise ValueError(f"交付母版保护拦截 ({context}): 禁止指向或覆盖受保护 */deliver/* 目录 ({resolved})")

    if state_db is not None and hasattr(state_db, "_assert_safe_write_dir"):
        if is_dir:
            state_db._assert_safe_write_dir(resolved, forbid_deliver_dir=True)
        else:
            state_db._assert_safe_write_dir(resolved.parent, target_file=resolved)
    return resolved


def _resolve_safe_project_dir(
    project_arg: str | os.PathLike[str],
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> Path:
    raw = str(project_arg).strip()
    if not raw or "\x00" in raw:
        raise ValueError("--project 不能为空")
    norm_raw = raw[4:] if raw.startswith("\\\\?\\") else raw
    if norm_raw[:2].upper() in site_policy.DRIVES:
        raise ValueError(f"硬规则 19 拦截: --project 禁止指向 受保护的盘 ({raw!r})")
    if any(seg == ".." for seg in re.split(r"[\\/]+", norm_raw)):
        raise ValueError(f"路径穿越拦截: --project 禁止包含 '..' ({raw!r})")
    root_res = Path(root).resolve()
    cand = Path(norm_raw)
    if cand.is_absolute():
        target = cand
    elif (root_res / cand).is_dir() or "/" in norm_raw or "\\" in norm_raw:
        target = root_res / cand
    else:
        target = root_res / "projects" / norm_raw
    return _assert_safe_write_path(target, root=root_res, is_dir=True, context="--project")


def job_outputs(job: Mapping[str, Any], root: Path = DEFAULT_ROOT) -> tuple[list[Path], str]:
    """(the files a Blender job writes, the name of the whole sequence or '' for a single picture)."""
    fmt = str(job.get("file_format") or ("PNG" if str(job.get("mode") or "render3d").lower() == "previz" else "OPEN_EXR")).upper()
    ext = ".png" if fmt == "PNG" else ".exr"
    first = int(job.get("frame_start", 1))
    last = int(job.get("frame_end", first))
    out = (Path(root) / str(job.get("output_path") or job.get("output_dir") or "").strip()).resolve()
    if job.get("output_path"):
        folder, stem = out.parent, re.sub(r"#{2,}|%(?:0?\d+)?d", "", out.stem)
        if last <= first and not job.get("animation") and stem == out.stem:
            return [out], ""
    else:
        folder, stem = out, str(job.get("filename_prefix") or "frame_")
    return [folder / f"{stem}{n:04d}{ext}" for n in range(first, last + 1)], str(folder / f"{stem}####{ext}")


def job_inputs(job: Mapping[str, Any], report: Mapping[str, Any], root: Path = DEFAULT_ROOT) -> dict[str, Path]:
    """{fingerprint: file} of the pictures, videos, fonts and models a 3D layer is made from: those the job names, and those Blender found in the scene."""
    import reel
    own, names, todo = {str(p).lower() for p in job_outputs(job, root)[0]}, [], [job]
    while todo:
        value = todo.pop()
        todo += list(value.values()) if isinstance(value, Mapping) else value if isinstance(value, (list, tuple)) else []
        names += [value] if isinstance(value, str) and value.lower().endswith((*reel.MEDIA, *reel.LICENSED)) else []
    files = [p for p in ((Path(root) / n).resolve() for n in names) if p.is_file() and str(p).lower() not in own]
    return {_sha256_file(p): p for p in files} | {str(got["sha256"]): Path(got["path"]) for got in report.get("pictures") or []}


def register_render_output_in_state_db(
    project: str | os.PathLike[str] | None,
    job_obj: Mapping[str, Any],
    *,
    is_trial: bool = False,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    report: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Write what Blender rendered into the ledger of the film, with the pictures it was made from. One that he did not choose stays named
    there, and the cards and the delivery stop at it."""
    import reel
    if project is None or not str(project).strip() or state_db is None:
        return None
    root_path = Path(root).resolve()
    proj_dir = _resolve_safe_project_dir(project, root=root_path)
    if not state_db._db_exists(proj_dir):
        return None
    files, pattern = job_outputs(job_obj, root_path)
    lost = [str(p) for p in files if not p.is_file()]
    if lost:
        raise RuntimeError(f"3D 没渲全，少了 {len(lost)} 张：{lost[0]}。再跑一次同一条命令")
    mode = str(job_obj.get("mode") or "render3d").lower()
    about = dict(trial=is_trial, parents=reel.taken_in(proj_dir, job_inputs(job_obj, report or {}, root_path), ask=False), tool="render_shot.py", mode=mode)
    if not pattern:
        return {"registered": True, "is_sequence": False, "sha256": reel.book(proj_dir, files[0], "layer", "render_shot.py", **about), "path": str(files[0])}

    body = "".join(f"{fp.name} {_sha256_file(fp)}\n" for fp in files).encode("utf-8")
    seq_sha = hashlib.sha256(body).hexdigest()
    mf_dir = _assert_safe_write_path(proj_dir / ".manifests", root=root_path, is_dir=True, context="seq_manifest_dir")
    mf_dir.mkdir(parents=True, exist_ok=True)
    mf_path = _assert_safe_write_path(mf_dir / f"{seq_sha}.seq.manifest", root=root_path, is_dir=False, context="seq_manifest_file")
    if not (mf_path.is_file() and _sha256_file(mf_path) == seq_sha):
        tmp_mf = mf_dir / f"{seq_sha}.tmp.{os.getpid()}.seq.manifest"
        tmp_mf.write_bytes(body)
        os.replace(tmp_mf, mf_path)
    reel.book(proj_dir, mf_path, "layer", "render_shot.py", is_sequence=True, sequence_pattern=pattern, sequence_dir=str(files[0].parent),
              source_in=int(job_obj.get("frame_start", 1)), frame_count=len(files), **about)
    if len(files) == 1:
        reel.book(proj_dir, files[0], "layer", "render_shot.py", **about)
    return {"registered": True, "is_sequence": True, "sha256": seq_sha, "manifest_path": str(mf_path), "frame_count": len(files)}


class ValidationResult(dict):
    """Dict-compatible validation result whose truthiness equals `bool(self['ok'])`."""

    def __bool__(self) -> bool:
        return bool(self.get("ok", False))

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


# ---------------------------------------------------------------------------
# 1. Blender Binary Resolution & Isolated Environment
# ---------------------------------------------------------------------------

def resolve_blender_exe(root: str | os.PathLike[str] = DEFAULT_ROOT) -> Path:
    """Resolve Blender 5.3.1 executable in-place without moving legacy directories."""
    root_path = Path(root).resolve()
    env_override = os.environ.get("LMV_BLENDER_EXE", "").strip()
    candidates: list[Path] = []
    if env_override:
        candidates.append(Path(env_override))
    candidates.extend(
        [
            root_path / "system" / "tools" / "blender" / "blender.exe",
            root_path / "system" / "tools" / "blender" / "blender-5.3.1-windows-x64" / "blender.exe",
        ]
    )
    for c in candidates:
        if c.is_file():
            return c.resolve()
    raise FileNotFoundError(
        f"未找到 Blender 5.3.1 可执行文件 (已查找 {[str(c) for c in candidates]})"
    )


def build_blender_env(
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Route all Blender, Cycles, OptiX, and CUDA temp/cache writes to `<LMV>\\var\\cache\\blender\\`."""
    root_path = Path(root).resolve()
    env = job_proc.temp_env(root_path, base_env)
    env["PIP_CACHE_DIR"] = str(root_path / "var" / "cache" / "pip")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    bl_root = root_path / "var" / "cache" / "blender"
    dirs = {
        "cache": bl_root / "cache",
        "config": bl_root / "config",
        "scripts": bl_root / "scripts",
        "datafiles": bl_root / "datafiles",
        "optix": bl_root / "optix",
        "cuda": root_path / "var" / "cache" / "cuda",
        "tmp": bl_root / "tmp",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    env["TEMP"] = str(dirs["tmp"])
    env["TMP"] = str(dirs["tmp"])
    env["TMPDIR"] = str(dirs["tmp"])
    env["BLENDER_USER_CACHE"] = str(dirs["cache"])
    env["BLENDER_USER_CONFIG"] = str(dirs["config"])
    env["BLENDER_USER_SCRIPTS"] = str(dirs["scripts"])
    env["BLENDER_USER_DATAFILES"] = str(dirs["datafiles"])
    env["OPTIX_CACHE_PATH"] = str(dirs["optix"])
    env["CUDA_CACHE_PATH"] = str(dirs["cuda"])
    return env


if _IN_BLENDER:
    os.environ.update(build_blender_env(DEFAULT_ROOT))


# ---------------------------------------------------------------------------
# 2. `credits.json` 9-Field CC0 / CC-BY 4.0 Validator & `job.json` Gate (Section 9.9)
# ---------------------------------------------------------------------------

REQUIRED_CREDITS_9_FIELDS: tuple[str, ...] = (
    "title",
    "author",
    "source_url",
    "license",
    "license_url",
    "attribution",
    "modifications",
    "download_date",
    "sha256",
)

_FORBIDDEN_LICENSE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|[\s\-_/])NC(?:$|[\s\-_/0-9])", re.IGNORECASE),
    re.compile(r"NON[\s\-_]?COMMERCIAL", re.IGNORECASE),
    re.compile(r"(?:^|[\s\-_/])ND(?:$|[\s\-_/0-9])", re.IGNORECASE),
    re.compile(r"NO[\s\-_]?DERIV", re.IGNORECASE),
    re.compile(r"(?:^|[\s\-_/])SA(?:$|[\s\-_/0-9])", re.IGNORECASE),
    re.compile(r"SHARE[\s\-_]?ALIKE", re.IGNORECASE),
    re.compile(r"NO[\s\-_]?AI|禁止.*AI|FORBID.*AI", re.IGNORECASE),
    re.compile(r"UNKNOWN|UNVERIFIED|待核|不可|禁用|未核|PROPRIETARY|ALL\s+RIGHTS\s+RESERVED", re.IGNORECASE),
    re.compile(r"BLENDERKIT|MIXAMO|TRELLIS|GPL", re.IGNORECASE),
)

_ALLOWED_CC0_RE = re.compile(r"^CC0(?:[\s\-_]*(?:1\.0|PUBLIC\s+DOMAIN))?$", re.IGNORECASE)
_ALLOWED_CCBY_RE = re.compile(r"^CC[\s\-_]+BY(?:[\s\-_]+(?:4\.0|3\.0))?$", re.IGNORECASE)
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _classify_3d_license(lic_raw: str) -> tuple[bool, str, str]:
    s = (lic_raw or "").strip()
    if not s:
        return False, "empty", "许可字段为空"
    for pat in _FORBIDDEN_LICENSE_PATTERNS:
        if pat.search(s):
            return False, "rejected", f"拒绝含 NC/ND/SA/未核/非商用限制的许可: {s!r}"
    if _ALLOWED_CC0_RE.match(s):
        return True, "CC0", ""
    if _ALLOWED_CCBY_RE.match(s):
        return True, "CC-BY", ""
    return False, "rejected", f"3D 资产只准使用 CC0 或 CC BY 许可，拒绝: {s!r}"


def validate_credits(
    credits_input: str | os.PathLike[str] | Mapping[str, Any] | Sequence[Any],
    *,
    asset_ids: Sequence[str] | None = None,
    verify_files: bool = False,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> ValidationResult:
    """Validate `assets\\sets\\credits.json` enforcing all 9 required CC0 / CC-BY 4.0 fields."""
    root_path = Path(root).resolve()
    if isinstance(credits_input, (str, os.PathLike)):
        p = Path(credits_input)
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        else:
            data = json.loads(str(credits_input))
    else:
        data = credits_input

    if isinstance(data, Mapping):
        entries = list(data.get("assets") or [])
    elif isinstance(data, Sequence):
        entries = list(data)
    else:
        return ValidationResult(ok=False, errors=["credits.json 顶层结构必须为包含 assets 列表的对象或数组"])

    errors: list[str] = []
    by_id: dict[str, Mapping[str, Any]] = {}
    validated_count = 0

    wanted_ids = set(asset_ids) if asset_ids is not None else None

    for idx, item in enumerate(entries):
        if not isinstance(item, Mapping):
            errors.append(f"credits[{idx}] 不是对象")
            continue
        aid = str(item.get("id") or item.get("title") or f"item_{idx}").strip()
        by_id[aid] = item
        if wanted_ids is not None and aid not in wanted_ids and str(item.get("path") or "") not in wanted_ids:
            continue

        validated_count += 1
        # Field 6 accepts either `attribution` or `attribution_text` (from templates/credits.json)
        has_attr_key = ("attribution" in item) or ("attribution_text" in item)
        attr_val = str(item.get("attribution") if "attribution" in item else (item.get("attribution_text") or "")).strip()

        for key in ("title", "author", "source_url", "license", "license_url", "modifications", "download_date", "sha256"):
            val = item.get(key)
            if val is None or str(val).strip() == "":
                errors.append(f"资产 {aid}: 缺少必填字段 {key}")

        if not has_attr_key:
            errors.append(f"资产 {aid}: 缺少必填字段 attribution (或 attribution_text)")

        lic_ok, lic_kind, lic_err = _classify_3d_license(str(item.get("license") or ""))
        if not lic_ok:
            errors.append(f"资产 {aid}: {lic_err}")
        elif lic_kind == "CC-BY" and not attr_val:
            errors.append(f"资产 {aid}: CC BY 资产必须填写非空署名写法 (attribution)")

        rel_ok = str(item.get("release_ok") or "可").strip()
        if rel_ok in ("不可", "待核", "禁用"):
            errors.append(f"资产 {aid}: release_ok={rel_ok!r} 不可用于渲染")

        for url_key in ("source_url", "license_url"):
            u = str(item.get(url_key) or "").strip()
            if u and not u.lower().startswith(("http://", "https://")):
                errors.append(f"资产 {aid}: {url_key} 必须为有效 http(s) 链接: {u!r}")

        dd = str(item.get("download_date") or "").strip()
        if dd and not _DATE_RE.match(dd):
            errors.append(f"资产 {aid}: download_date 必须为 YYYY-MM-DD 格式: {dd!r}")

        sha_val = str(item.get("sha256") or "").strip()
        if sha_val and not _HEX64_RE.match(sha_val):
            errors.append(f"资产 {aid}: sha256 必须为 64 位十六进制哈希: {sha_val!r}")
        elif verify_files:
            if sha_val == "0" * 64:
                errors.append(f"资产 {aid}: sha256 仍为全 0 占位符，未填入真实文件哈希")
            rel_path = str(item.get("path") or "").strip()
            if rel_path:
                fp = Path(rel_path) if Path(rel_path).is_absolute() else (root_path / rel_path)
                if not fp.is_file():
                    errors.append(f"资产 {aid}: 文件不存在 {fp}")
                elif _sha256_file(fp).lower() != sha_val.lower():
                    errors.append(f"资产 {aid}: 文件实际 sha256 与 credits.json 不一致 ({fp})")

    if wanted_ids is not None:
        known_keys = set(by_id.keys()) | {str(it.get("path") or "") for it in entries if isinstance(it, Mapping)}
        missing_ids = sorted(wanted_ids - known_keys)
        if missing_ids:
            errors.append(f"未在 credits.json 登记的外部 3D 资产: {missing_ids}")

    return ValidationResult(
        ok=len(errors) == 0,
        validated_count=validated_count,
        errors=errors,
    )


def check_previz_geometry(
    previz_data: Mapping[str, Any],
    *,
    width: int = 1920,
    height: int = 1080,
) -> ValidationResult:
    """Run Section 9.4 #6 four geometric previz checks (hand border <2%, L/R asymmetric markers, depth, hidden joints)."""
    errors: list[str] = []
    warnings: list[str] = []
    short_edge = min(width, height)
    border_margin_px = 0.02 * short_edge  # 21.6 px at 1080p

    markers = set(previz_data.get("asymmetric_markers") or [])
    if not ({"left_shoulder", "right_ear"} <= markers or {"左肩", "右耳"} <= markers):
        errors.append("缺少左右不对称核对标记（需包含 left_shoulder/左肩 与 right_ear/右耳）")

    if previz_data.get("guessed_hidden_joints"):
        errors.append(f"存在被遮挡关节硬猜记录（9.4 #6 严禁硬猜不可见关节）: {previz_data['guessed_hidden_joints']}")

    if previz_data.get("has_occlusion") and not previz_data.get("dual_depth_verified", False):
        errors.append("存在前后遮挡但未提交人物与布景两份深度对比核验 (dual_depth_verified)")

    for hand_key in ("left_hand_px", "right_hand_px"):
        pt = previz_data.get(hand_key)
        if isinstance(pt, (list, tuple)) and len(pt) == 2:
            hx, hy = float(pt[0]), float(pt[1])
            dist = min(hx, width - hx, hy, height - hy)
            if dist < border_margin_px:
                warnings.append(f"{hand_key} 距画边仅 {dist:.1f} px (< 2% 短边 {border_margin_px:.1f} px)，生图易切手或畸变")

    return ValidationResult(
        ok=len(errors) == 0,
        border_margin_px=round(border_margin_px, 2),
        warnings=warnings,
        errors=errors,
    )


JOB_KEYS = {
    "mode", "blend", "engine", "samples", "use_denoising", "use_motion_blur", "motion_blur_position", "view_transform", "resolution", "fps", "frame_start", "frame_end", "animation",
    "output_path", "output_dir", "filename_prefix", "file_format", "color_depth", "camera", "light_cues", "audio_json", "addons", "assets", "asset_ids", "visible_assets", "credits", "screens",
    "render_human_character", "character_mesh_in_final", "note",
}


def job_gaps(job: Mapping[str, Any], blend: Path | None) -> list[str]:
    """What Blender would not say: a word it does not know is passed over, and without a scene it renders its own cube."""
    out = [f"这几格不认识：{'、'.join(odd)}。照 templates\\blender.json 写"] if (odd := sorted(set(job) - JOB_KEYS)) else []
    if blend is None:
        return [*out, "没写 blend（场景文件 .blend），渲出来的会是 Blender 自带的方块"]
    return out if blend.is_file() else [*out, f"找不到场景文件 {blend}"]


def validate_job(
    job_input: str | os.PathLike[str] | Mapping[str, Any],
    *,
    mode_override: str | None = None,
    credits_path: str | os.PathLike[str] | None = None,
    verify_asset_files: bool = False,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> ValidationResult:
    """Validate Blender `job.json` configuration and linked `credits.json`."""
    root_path = Path(root).resolve()
    if isinstance(job_input, (str, os.PathLike)):
        job = json.loads(Path(job_input).read_text(encoding="utf-8-sig"))
    else:
        job = dict(job_input)

    errors: list[str] = []
    mode = str(mode_override or job.get("mode") or "render3d").lower()
    if mode not in ("previz", "render3d", "composite", "null-test"):
        errors.append(f"未知渲染模式 mode={mode!r}")

    if job.get("render_human_character") or job.get("character_mesh_in_final"):
        if mode != "previz":
            errors.append("Section 9.1 硬规则：严禁用 Blender 渲染成片人物（3D 人偶仅准用于 previz 白模替身）")

    fps = int(job.get("fps", 24))
    if fps != 24:
        errors.append(f"帧率必须锁定为 24 fps，收到 {fps}")

    engine = str(job.get("engine") or ("BLENDER_EEVEE" if mode == "previz" else "CYCLES")).upper()
    if engine not in ("CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH"):
        errors.append(f"不支持的 Blender 5.3.1 引擎名 {engine!r}（5.x EEVEE 名称为 BLENDER_EEVEE）")

    view = str(job.get("view_transform") or "Standard")
    if view != "Standard":
        errors.append(f"Section 9.2 硬规则：视图变换必须为 Standard，拒绝 {view!r}")

    shutter_pos = str(job.get("motion_blur_position") or "START").upper()
    if shutter_pos != "START":
        errors.append(f"Section 9.3 #6 硬规则：运动模糊快门起点必须为 START，拒绝 {shutter_pos!r}")

    fmt = str(job.get("file_format") or ("PNG" if mode == "previz" else "OPEN_EXR")).upper()
    depth = str(job.get("color_depth") or ("8" if fmt == "PNG" else "32"))
    if fmt == "OPEN_EXR" and depth != "32":
        errors.append(f"E_HALF_FLOAT_EXR_BANNED: OpenEXR 必须使用 32 位全浮点 (color_depth='32')，严禁用 {depth!r} 位半精度")
    if mode in ("render3d", "composite") and fmt != "OPEN_EXR":
        errors.append(f"成片 3D/合成层必须输出 32 位浮点 OPEN_EXR，拒绝 {fmt!r}")

    out_path_raw = str(job.get("output_path") or "").strip()
    out_dir_raw = str(job.get("output_dir") or "").strip()
    if not out_path_raw and not out_dir_raw:
        errors.append("job.json 缺少 output_path 或 output_dir")
    else:
        if out_path_raw:
            out_p = Path(out_path_raw) if Path(out_path_raw).is_absolute() else (root_path / out_path_raw)
            try:
                _assert_safe_write_path(out_p, root=root_path, is_dir=False, context="job.output_path")
            except ValueError as exc:
                errors.append(str(exc))
        if out_dir_raw:
            out_d = Path(out_dir_raw) if Path(out_dir_raw).is_absolute() else (root_path / out_dir_raw)
            try:
                _assert_safe_write_path(out_d, root=root_path, is_dir=True, context="job.output_dir")
            except ValueError as exc:
                errors.append(str(exc))

    asset_ids = list(job.get("assets") or job.get("asset_ids") or job.get("visible_assets") or [])
    cred_file = (
        Path(credits_path)
        if credits_path is not None
        else (
            Path(job["credits"])
            if job.get("credits")
            else (root_path / "assets" / "sets" / "credits.json")
        )
    )
    if cred_file and not cred_file.is_absolute():
        cred_file = root_path / cred_file

    if asset_ids:
        if not cred_file.is_file():
            errors.append(f"job 引用了外部 3D 资产 {asset_ids}，但未找到 credits.json: {cred_file}")
        else:
            cres = validate_credits(cred_file, asset_ids=asset_ids, verify_files=verify_asset_files, root=root_path)
            if not cres.ok:
                errors.extend(cres.errors)
    elif credits_path is not None and cred_file.is_file():
        cres = validate_credits(cred_file, verify_files=verify_asset_files, root=root_path)
        if not cres.ok:
            errors.extend(cres.errors)

    return ValidationResult(ok=len(errors) == 0, mode=mode, engine=engine, errors=errors, job=job)


# ---------------------------------------------------------------------------
# 3. Internal Blender 5.3.1 Execution (`_IN_BLENDER == True`)
# ---------------------------------------------------------------------------

def _blender_assert_version() -> str:
    ver = tuple(bpy.app.version[:2])
    ver_str = str(bpy.app.version_string)
    if ver != (5, 3):
        raise RuntimeError(f"Blender 版本必须锁定为 5.3.x，当前为 {ver_str}")
    return ver_str


def _blender_force_standard_color_and_shutter(scene: Any, *, file_format: str = "OPEN_EXR") -> None:
    """Enforce Section 9.2 Standard view + 9.3 START 0.5 shutter + 5.x media_type/OPEN_EXR 32-bit ZIP."""
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    scene.render.dither_intensity = 0.0

    scene.render.fps = 24
    scene.render.fps_base = 1.0
    scene.render.film_transparent = True
    scene.render.motion_blur_position = "START"
    scene.render.motion_blur_shutter = 0.5

    if hasattr(scene.render, "compositor_precision"):
        scene.render.compositor_precision = "FULL"

    # Disable Vector pass when native motion blur is active to prevent double blur (9.3 #6)
    for vl in scene.view_layers:
        if hasattr(vl, "use_pass_vector") and scene.render.use_motion_blur:
            vl.use_pass_vector = False

    ims = scene.render.image_settings
    if hasattr(ims, "media_type"):
        ims.media_type = "IMAGE"  # MUST precede file_format in Blender 5.x!
    if file_format.upper() == "PNG":
        ims.file_format = "PNG"
        ims.color_mode = "RGBA"
        ims.color_depth = "16"
    else:
        ims.file_format = "OPEN_EXR"
        ims.color_mode = "RGBA"
        ims.color_depth = "32"
        if hasattr(ims, "exr_codec"):
            ims.exr_codec = "ZIP"


def _blender_configure_cycles_device(scene: Any, requested_device: str, *, cpu_test: bool = False) -> list[str]:
    """Enable Cycles OPTIX GPU and raise RuntimeError if unavailable (0 silent CPU fallback!)."""
    req = (requested_device or "OPTIX").strip().upper()
    if req == "CPU" or cpu_test:
        if not cpu_test:
            raise RuntimeError("未显式传入 --cpu-test，严禁将 Cycles 切换到 CPU 渲染")
        if "cycles" in bpy.context.preferences.addons:
            bpy.context.preferences.addons["cycles"].preferences.compute_device_type = "NONE"
        scene.cycles.device = "CPU"
        return ["CPU (--cpu-test)"]

    if "cycles" not in bpy.context.preferences.addons:
        raise RuntimeError("Cycles 插件未启用，无法打开 OPTIX GPU")

    cprefs = bpy.context.preferences.addons["cycles"].preferences
    cprefs.compute_device_type = req
    if hasattr(cprefs, "refresh_devices"):
        cprefs.refresh_devices()
    elif hasattr(cprefs, "get_devices"):
        cprefs.get_devices()

    active_gpus: list[str] = []
    for dev in cprefs.devices:
        if dev.type == req:
            dev.use = True
            active_gpus.append(f"{dev.name} ({dev.type})")
        else:
            dev.use = False

    if not active_gpus:
        raise RuntimeError(
            f"请求了 Cycles {req} 显卡渲染，但未找到任何可用 {req} GPU 设备；按 9.3 硬规则严禁静默退回 CPU！"
        )

    scene.cycles.device = "GPU"
    return active_gpus


def _blender_apply_light_cues(scene: Any, cues_data: Sequence[Mapping[str, Any]], audio_data: Mapping[str, Any] | None) -> None:
    """Apply ramped light cues from `stage\\light-cues.json` + `audio.json` (no square-wave flashes, <=2/s)."""
    flash_frames = sorted(int(c["frame"]) for c in cues_data if c.get("flash"))
    for i in range(len(flash_frames)):
        in_1s = [f for f in flash_frames if flash_frames[i] <= f < flash_frames[i] + 24]
        if len(in_1s) > 2:
            raise ValueError(f"stage\\light-cues.json 在帧 {flash_frames[i]} 起 1 秒内闪光 {len(in_1s)} 次 (> 2 次安全红线)")

    for cue in cues_data:
        f_at = int(cue.get("frame", 1))
        ramp_in = max(1, int(cue.get("ramp_in_frames", 4)))
        ramp_out = max(1, int(cue.get("ramp_out_frames", 10)))
        targets = cue.get("cues") or {}
        if not isinstance(targets, Mapping):
            continue
        for light_name, action in targets.items():
            obj = bpy.data.objects.get(str(light_name))
            if obj is None or getattr(obj, "type", None) != "LIGHT" or obj.data is None:
                continue
            base_e = float(obj.data.energy)
            act_str = str(action)
            peak_e = base_e * 1.5 if ("提亮" in act_str or "全开" in act_str) else (0.0 if "停" in act_str else base_e)
            obj.data.energy = base_e
            obj.data.keyframe_insert(data_path="energy", frame=max(1, f_at - ramp_in))
            obj.data.energy = peak_e
            obj.data.keyframe_insert(data_path="energy", frame=f_at)
            if cue.get("flash"):
                obj.data.energy = base_e
                obj.data.keyframe_insert(data_path="energy", frame=f_at + ramp_out)


def _blender_run_null_composite_test(in_path_str: str, out_path_str: str, *, device: str, cpu_test: bool) -> int:
    """Run Blender 5.3.1 Standard-view null compositor pass-through and assert `<= 0.02 / 1023` delta."""
    import numpy as np  # Bundled inside Blender 5.3.1 Python

    ver_str = _blender_assert_version()
    out_path = _assert_safe_write_path(
        out_path_str,
        root=DEFAULT_ROOT,
        is_dir=False,
        context="null_composite_out",
    )
    report_path = _assert_safe_write_path(
        out_path.with_suffix(out_path.suffix + ".null_report.json"),
        root=DEFAULT_ROOT,
        is_dir=False,
        context="null_composite_report",
    )
    in_path = Path(in_path_str).resolve()
    if not in_path.is_file():
        raise FileNotFoundError(f"空合成输入图像不存在: {in_path}")
    if out_path == in_path:
        raise ValueError(f"空合成输出路径严禁覆盖输入源图像: {in_path}")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    is_png = in_path.suffix.lower() == ".png" and out_path.suffix.lower() == ".png"
    fmt = "PNG" if is_png else "OPEN_EXR"

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    gpus = _blender_configure_cycles_device(scene, device, cpu_test=cpu_test)
    _blender_force_standard_color_and_shutter(scene, file_format=fmt)
    if hasattr(scene.render, "compositor_device"):
        scene.render.compositor_device = "CPU"

    src_img = bpy.data.images.load(str(in_path), check_existing=False)
    if is_png:
        src_img.colorspace_settings.name = "sRGB"
    else:
        src_img.colorspace_settings.name = "Linear Rec.709"

    w_px, h_px = int(src_img.size[0]), int(src_img.size[1])
    scene.render.resolution_x = w_px
    scene.render.resolution_y = h_px
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = True

    # Blender 5.x Compositor Node Group API (`scene.node_tree` removed in 5.x!)
    ng = bpy.data.node_groups.new("LMVNullComposite", "CompositorNodeTree")
    scene.compositing_node_group = ng
    ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    inp_node = ng.nodes.new("CompositorNodeImage")
    inp_node.image = src_img
    out_node = ng.nodes.new("NodeGroupOutput")
    ng.links.new(inp_node.outputs[0], out_node.inputs[0])

    scene.render.use_file_extension = True
    scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)

    if not out_path.is_file():
        raise RuntimeError(f"Blender 空合成未生成输出文件: {out_path}")

    # Reload both input and output as Non-Color raw buffers to measure exact stored code-value round-trip delta
    # (for EXR: exact 32-bit linear floats; for 16-bit PNG: exact 16-bit sRGB display codes without 2.27x EOTF slope)
    ref_img = bpy.data.images.load(str(in_path), check_existing=False)
    chk_img = bpy.data.images.load(str(out_path), check_existing=False)
    ref_img.colorspace_settings.name = "Non-Color"
    chk_img.colorspace_settings.name = "Non-Color"

    arr_in = np.asarray(ref_img.pixels[:], dtype=np.float32).reshape(h_px, w_px, 4)
    arr_out = np.asarray(chk_img.pixels[:], dtype=np.float32).reshape(h_px, w_px, 4)
    abs_diff = np.abs(arr_in - arr_out)
    max_abs_diff = float(abs_diff.max())
    mean_abs_diff = float(abs_diff.mean())
    max_diff_10bit = max_abs_diff * 1023.0
    mean_diff_10bit = mean_abs_diff * 1023.0

    report = {
        "ok": max_diff_10bit <= 0.02,
        "blender_version": ver_str,
        "view_transform": scene.view_settings.view_transform,
        "look": scene.view_settings.look,
        "devices": gpus,
        "format": fmt,
        "size": [w_px, h_px],
        "in_path": str(in_path),
        "out_path": str(out_path),
        "max_abs_diff": max_abs_diff,
        "max_diff_10bit": round(max_diff_10bit, 6),
        "mean_diff_10bit": round(mean_diff_10bit, 6),
        "threshold_10bit": 0.02,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("LMV_NULL_COMPOSITE_RESULT " + json.dumps(report, ensure_ascii=False), flush=True)

    if max_diff_10bit > 0.02:
        raise RuntimeError(
            f"Standard 视图空合成进出误差超标: {max_diff_10bit:.6f} / 1023 > 0.02 / 1023"
        )
    return 0


def _blender_pictures() -> list[dict[str, str]]:
    """Every picture, video, font and linked file the scene uses, with its fingerprint, so that the layer can say what is inside it. A row of pictures
    counts as one, like a rendered sequence: its fingerprint is that of the list of its files."""
    out = []
    for used in [*(f for f in bpy.data.fonts if f.filepath not in ("", "<builtin>")), *bpy.data.libraries]:
        path = Path(bpy.path.abspath(used.filepath)).resolve()
        if packed := getattr(used, "packed_file", None):
            out.append({"path": str(path), "sha256": hashlib.sha256(packed.data).hexdigest()})
        elif path.is_file():
            out.append({"path": str(path), "sha256": _sha256_file(path)})
    for used in [i for i in bpy.data.images if i.source in ("FILE", "SEQUENCE", "MOVIE", "TILED")] + list(bpy.data.movieclips):
        if not used.users:
            continue
        if packed := getattr(used, "packed_file", None):
            out.append({"path": str(Path(bpy.data.filepath) / used.name), "sha256": hashlib.sha256(packed.data).hexdigest()})
            continue
        path = Path(bpy.path.abspath(used.filepath)).resolve()
        many = re.sub(r"<UDIM>|\d+(?=\.\w+$)", "*", path.name) if used.source in ("SEQUENCE", "TILED") else path.name
        files = sorted(path.parent.glob(many))
        shas = [_sha256_file(p) for p in files]
        if len(files) == 1:
            out.append({"path": str(files[0]), "sha256": shas[0]})
        elif files:
            body = "".join(f"{p.name} {sha}\n" for p, sha in zip(files, shas))
            out.append({"path": str(path.parent / many.replace("*", "####")), "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()})
    return out


def _blender_run_job(job_json_path: str, *, device: str, cpu_test: bool) -> int:
    import addon_utils  # type: ignore[import-not-found]

    ver_str = _blender_assert_version()
    jpath = Path(job_json_path).resolve()
    rep_out = _assert_safe_write_path(
        jpath.with_suffix(".result.json"),
        root=DEFAULT_ROOT,
        is_dir=False,
        context="blender_job_result_json",
    )
    job = json.loads(jpath.read_text(encoding="utf-8-sig"))

    mode = str(job.get("mode") or "render3d").lower()
    engine = str(job.get("engine") or ("BLENDER_EEVEE" if mode == "previz" else "CYCLES")).upper()
    fmt = str(job.get("file_format") or ("PNG" if mode == "previz" else "OPEN_EXR")).upper()

    scene = bpy.context.scene
    scene.render.engine = engine

    for addon_entry in job.get("addons") or []:
        if isinstance(addon_entry, str):
            mod_name, req = addon_entry, True
        else:
            mod_name = str(addon_entry.get("module"))
            req = bool(addon_entry.get("required", True))
        loaded = addon_utils.enable(mod_name, default_set=True)
        if loaded is None and req:
            raise RuntimeError(f"无法启用必需的 Blender 插件: {mod_name}")

    active_devices: list[str] = []
    if engine == "CYCLES":
        active_devices = _blender_configure_cycles_device(scene, device, cpu_test=cpu_test)
        scene.cycles.samples = int(job.get("samples", 64))
        use_denoise = bool(job.get("use_denoising", not cpu_test))
        scene.cycles.use_denoising = use_denoise
        if use_denoise and hasattr(scene.cycles, "denoiser"):
            try:
                scene.cycles.denoiser = "OPTIX" if not cpu_test else "OPENIMAGEDENOISE"
            except TypeError:
                pass
            if hasattr(scene.cycles, "denoising_input_passes"):
                try:
                    scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
                except TypeError:
                    pass
    else:
        active_devices = [engine]

    scene.render.use_motion_blur = bool(job.get("use_motion_blur", mode != "previz"))
    _blender_force_standard_color_and_shutter(scene, file_format=fmt)

    res = job.get("resolution") or [1920, 1080]
    scene.render.resolution_x = int(res[0])
    scene.render.resolution_y = int(res[1])
    scene.render.resolution_percentage = 100

    # Optional camera sync from shot.json parameters
    cam_cfg = job.get("camera")
    if isinstance(cam_cfg, Mapping) and scene.camera is not None and scene.camera.data is not None:
        if "lens_mm" in cam_cfg:
            scene.camera.data.lens = float(cam_cfg["lens_mm"])
        if "sensor_mm" in cam_cfg:
            scene.camera.data.sensor_width = float(cam_cfg["sensor_mm"])
        if "location" in cam_cfg:
            scene.camera.location = tuple(float(v) for v in cam_cfg["location"])
        if "euler_deg" in cam_cfg:
            scene.camera.rotation_euler = tuple(math.radians(float(v)) for v in cam_cfg["euler_deg"])

    # Ensure a camera exists if factory-startup scene had its camera removed or missing
    if scene.camera is None:
        cam_data = bpy.data.cameras.new("LMVCamera")
        cam_obj = bpy.data.objects.new("LMVCamera", cam_data)
        cam_obj.location = (0.0, -4.0, 1.6)
        cam_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
        scene.collection.objects.link(cam_obj)
        scene.camera = cam_obj

    if job.get("light_cues"):
        cues_p = Path(job["light_cues"])
        cues_list = json.loads(cues_p.read_text(encoding="utf-8-sig")) if cues_p.is_file() else job["light_cues"]
        aud_data = None
        if job.get("audio_json") and Path(job["audio_json"]).is_file():
            aud_data = json.loads(Path(job["audio_json"]).read_text(encoding="utf-8-sig"))
        _blender_apply_light_cues(scene, cues_list, aud_data)

    is_out_dir = bool(job.get("output_dir") and not job.get("output_path"))
    raw_out = str(job.get("output_path") or job.get("output_dir") or "").strip()
    out_cand = Path(raw_out) if Path(raw_out).is_absolute() else (DEFAULT_ROOT / raw_out)
    out_target = _assert_safe_write_path(
        out_cand,
        root=DEFAULT_ROOT,
        is_dir=is_out_dir,
        context="blender_job_output",
    )
    if is_out_dir:
        out_target.mkdir(parents=True, exist_ok=True)
        prefix = str(job.get("filename_prefix") or "frame_")
        if "/" in prefix or "\\" in prefix or ".." in prefix:
            raise ValueError(f"filename_prefix 禁止包含路径穿越字符: {prefix!r}")
        scene.render.filepath = str(out_target / prefix)
    else:
        out_target.parent.mkdir(parents=True, exist_ok=True)
        scene.render.filepath = str(out_target)

    f_start = int(job.get("frame_start", 1))
    f_end = int(job.get("frame_end", f_start))
    scene.frame_start = f_start
    scene.frame_end = f_end

    t0 = time.monotonic()
    if f_end > f_start or bool(job.get("animation", False)):
        bpy.ops.render.render(animation=True)
    else:
        scene.frame_set(f_start)
        bpy.ops.render.render(write_still=True)
    elapsed_s = round(time.monotonic() - t0, 3)

    report = {
        "ok": True,
        "blender_version": ver_str,
        "mode": mode,
        "engine": engine,
        "devices": active_devices,
        "view_transform": scene.view_settings.view_transform,
        "look": scene.view_settings.look,
        "motion_blur_position": scene.render.motion_blur_position,
        "motion_blur_shutter": scene.render.motion_blur_shutter,
        "file_format": scene.render.image_settings.file_format,
        "color_depth": scene.render.image_settings.color_depth,
        "frame_range": [f_start, f_end],
        "filepath": scene.render.filepath,
        "elapsed_s": elapsed_s,
    }
    report["pictures"] = _blender_pictures()
    rep_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("LMV_BLENDER_JOB_DONE " + json.dumps(report, ensure_ascii=False), flush=True)
    return 0


def _blender_internal_main() -> int:
    raw_argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--job", type=str)
    ap.add_argument("--null-composite-test", nargs=2, metavar=("IN_EXR", "OUT_EXR"))
    ap.add_argument("--cycles-device", type=str, default="OPTIX")
    ap.add_argument("--cpu-test", action="store_true")
    # CRITICAL Section 9.3 #2: parse_known_args lets Blender's trailing engine flags pass cleanly
    args, _unknown = ap.parse_known_args(raw_argv)

    if args.null_composite_test:
        return _blender_run_null_composite_test(
            args.null_composite_test[0],
            args.null_composite_test[1],
            device=args.cycles_device,
            cpu_test=args.cpu_test,
        )
    if args.job:
        return _blender_run_job(args.job, device=args.cycles_device, cpu_test=args.cpu_test)
    raise ValueError("Blender 内部模式需要传入 --job <json> 或 --null-composite-test <in> <out>")


# ---------------------------------------------------------------------------
# 4. External CLI Launcher (`_IN_BLENDER == False`)
# ---------------------------------------------------------------------------

def launch_blender_process(
    script_args: Sequence[str],
    *,
    blend_file: str | os.PathLike[str] | None = None,
    job_name: str = "blender",
    cpu_test: bool = False,
    log_file: str | os.PathLike[str] | None = None,
    timeout: float = 3600.0,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    project: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Run headless Blender 5.3.1 in a Win32 Job Object. `cpu_test` needs no lock on the GPU; the user's stop and the
    tools lock hold for it all the same."""
    import flow
    import line
    film = line.project_of(project or None)
    root_path = Path(root).resolve()
    job_proc.system_resources(root_path, enforce=True)
    blender_exe = resolve_blender_exe(root_path)
    env = build_blender_env(root_path)

    device_arg = "CPU" if cpu_test else "OPTIX"
    cmd: list[str] = [str(blender_exe), "-b"]
    if blend_file is not None:
        bf = Path(blend_file).resolve()
        if not bf.is_file():
            raise FileNotFoundError(f"Blender 工程文件不存在: {bf}")
        cmd.append(str(bf))

    cmd.extend(
        [
            "--factory-startup",
            "--python-exit-code",
            "1",
            "-P",
            str(Path(__file__).resolve()),
            "--",
            *[str(a) for a in script_args],
            "--cycles-device",
            device_arg,
        ]
    )
    if cpu_test and "--cpu-test" not in script_args:
        cmd.append("--cpu-test")

    safe_job = re.sub(r"[^A-Za-z0-9_.\-]+", "_", str(job_name)).strip("._") or "blender"
    raw_log = (
        Path(log_file)
        if log_file is not None
        else (root_path / "var" / "cache" / "blender" / f"{safe_job}.log")
    )
    log_p = _assert_safe_write_path(raw_log, root=root_path, is_dir=False, context="blender_log_file")
    log_p.parent.mkdir(parents=True, exist_ok=True)
    if log_p.is_file():
        log_p.unlink()

    def _exec() -> Any:
        return job_proc.run_in_job(cmd, cwd=log_p.parent, env=env, log_file=log_p, timeout=timeout, poll_fn=flow.stop_heard(film))

    if cpu_test:
        flow.house_rules(film)
        res = _exec()
    else:
        lock_file = root_path / "var" / "gpu.lock"
        with job_proc.GpuLock(lock_file, host="lmv", job=job_name, wait=True):
            flow.house_rules(film)
            job_proc.system_resources(root_path, enforce=True)
            vram = job_proc.query_gpu_vram_mib(lock_file, force_unlocked_check=True)
            if vram.get("unowned_vram_alert"):
                raise RuntimeError(str(vram.get("warning") or "显存已被外部未持锁进程占用 > 2 GiB，停机等待用户决定"))
            res = _exec()

    log_txt = log_p.read_text(encoding="utf-8", errors="replace") if log_p.is_file() else ""
    if res.stop_reason:
        raise RuntimeError(f"3D 没渲完：{res.stop_reason}。经过在 {log_p}")
    if res.returncode != 0:
        raise RuntimeError(f"Blender 5.3.1 无界面执行失败 (rc={res.returncode}):\n{log_txt[-1800:]}")

    return {
        "ok": True,
        "returncode": res.returncode,
        "elapsed_s": res.elapsed_s,
        "argv": cmd,
        "log_file": str(log_p),
        "log_tail": log_txt[-1200:],
    }


def run_null_composite_cli(
    in_exr: str | os.PathLike[str],
    out_exr: str | os.PathLike[str],
    *,
    cpu_test: bool = False,
    project: str | os.PathLike[str] | None = None,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> dict[str, Any]:
    """Launch headless Blender 5.3.1 Standard-view null-composite test from external Python CLI."""
    root_path = Path(root).resolve()
    out_p = _assert_safe_write_path(out_exr, root=root_path, is_dir=False, context="null_composite_out")
    log_p = _assert_safe_write_path(
        out_p.with_suffix(out_p.suffix + ".blender.log"),
        root=root_path,
        is_dir=False,
        context="null_composite_log",
    )
    rep_file = _assert_safe_write_path(
        out_p.with_suffix(out_p.suffix + ".null_report.json"),
        root=root_path,
        is_dir=False,
        context="null_composite_report",
    )
    in_raw = str(in_exr).strip()
    in_clean = in_raw[4:] if in_raw.startswith("\\\\?\\") else in_raw
    if re.match(r"^[eEfF]:", in_clean):
        raise ValueError(f"硬规则 19 拦截: 禁止访问受保护盘符输入路径 ({in_raw!r})")
    in_p = Path(in_raw).resolve()
    if not in_p.is_file():
        raise FileNotFoundError(f"空合成输入图像不存在: {in_p}")
    if out_p == in_p:
        raise ValueError(f"空合成输出路径严禁覆盖输入源图像: {in_p}")
    run_info = launch_blender_process(
        ["--null-composite-test", str(in_p), str(out_p)],
        job_name=f"null_comp_{out_p.stem}",
        cpu_test=cpu_test,
        log_file=log_p,
        root=root_path,
        project=project,
    )
    if not rep_file.is_file():
        raise RuntimeError(f"未找到空合成检验报告: {rep_file}")
    report = json.loads(rep_file.read_text(encoding="utf-8"))
    report["job_elapsed_s"] = run_info["elapsed_s"]
    return report


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
    os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")
    if _IN_BLENDER:
        try:
            os.environ.update(build_blender_env(DEFAULT_ROOT))
            return _blender_internal_main()
        except BaseException as exc:
            print(f"render_shot blender error | {exc}", file=sys.stderr, flush=True)
            return 1

    ap = argparse.ArgumentParser(description="LMV Blender 5.3.1 无界面渲染器与资产合规门禁")
    ap.add_argument("--mode", choices=["previz", "render3d", "composite", "null-test", "validate-credits"], default="render3d")
    ap.add_argument("--job", type=Path, help="Blender 渲染任务 JSON 路径")
    ap.add_argument("--blend", type=Path, help="可选 .blend 工程文件路径（不传则覆盖 job.json 中的 blend）")
    ap.add_argument("--credits", type=Path, help="可选 assets\\sets\\credits.json 路径")
    ap.add_argument("--verify-asset-files", action="store_true", help="对 credits.json 中登记的本地文件逐个核验真实 SHA-256")
    ap.add_argument("--null-composite-test", nargs=2, type=Path, metavar=("IN_EXR", "OUT_EXR"), help="运行 5.3.1 Standard 视图空合成 <= 0.02/1023 验证")
    ap.add_argument("--cpu-test", action="store_true", help="不用显卡试渲一次；渲出来的登记成试拍，进不了片子")
    ap.add_argument("--project", type=str, default=None, help="片子的文件夹名；东西放在片子的文件夹里可以不写。渲出来的东西登记在它名下")
    ap.add_argument("--plan", action="store_true", help="仅校验 job.json 与 credits.json 并打印命令计划，不启动 Blender")

    args = ap.parse_args(list(argv) if argv is not None else None)

    try:
        if args.project is not None and str(args.project).strip():
            _resolve_safe_project_dir(args.project, root=DEFAULT_ROOT)

        if args.mode == "validate-credits" or (args.credits and not args.job and not args.null_composite_test):
            cpath = args.credits or (DEFAULT_ROOT / "assets" / "sets" / "credits.json")
            cres = validate_credits(cpath, verify_files=args.verify_asset_files, root=DEFAULT_ROOT)
            print(json.dumps(dict(cres), ensure_ascii=False, indent=2))
            return 0 if cres.ok else 2

        if args.null_composite_test:
            rep = run_null_composite_cli(
                args.null_composite_test[0],
                args.null_composite_test[1],
                cpu_test=args.cpu_test,
                project=args.project,
                root=DEFAULT_ROOT,
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 2

        if args.job:
            j_raw = str(args.job).strip()
            j_clean = j_raw[4:] if j_raw.startswith("\\\\?\\") else j_raw
            if re.match(r"^[eEfF]:", j_clean):
                raise ValueError(f"硬规则 19 拦截: 禁止访问受保护盘符任务路径 ({j_raw!r})")
            jpath = Path(j_raw).resolve()
            vres = validate_job(
                jpath,
                mode_override=args.mode,
                credits_path=args.credits,
                verify_asset_files=args.verify_asset_files,
                root=DEFAULT_ROOT,
            )
            if not vres.ok:
                print(json.dumps({"ok": False, "errors": vres.errors}, ensure_ascii=False, indent=2), file=sys.stderr)
                return 2

            job_obj = dict(vres.job)
            job_obj["mode"] = vres.mode
            blend_p = args.blend or (Path(job_obj["blend"]) if job_obj.get("blend") else None)
            if blend_p is not None and not blend_p.is_absolute():
                blend_p = (DEFAULT_ROOT / blend_p).resolve()
            if gaps := job_gaps(vres.job, blend_p):
                print(json.dumps({"ok": False, "errors": gaps}, ensure_ascii=False, indent=2), file=sys.stderr)
                return 2

            if args.plan:
                blender_exe = resolve_blender_exe(DEFAULT_ROOT)
                dev = "CPU" if args.cpu_test else "OPTIX"
                cmd_preview = [str(blender_exe), "-b"]
                if blend_p:
                    cmd_preview.append(str(blend_p))
                cmd_preview.extend(
                    [
                        "--factory-startup",
                        "--python-exit-code",
                        "1",
                        "-P",
                        str(Path(__file__).resolve()),
                        "--",
                        "--job",
                        str(jpath),
                        "--cycles-device",
                        dev,
                    ]
                )
                print(json.dumps({"ok": True, "argv": cmd_preview}, ensure_ascii=False, indent=2))
                return 0

            import reel
            outputs = job_outputs(job_obj)[0]
            if blend_p is not None:
                job_obj["blend"] = str(blend_p)  # named on the command line, it is part of the layer all the same
            film = reel.film_of(args.project, *outputs[:1])  # the film that is asked is also the one the picture is filed under
            reel.keep_off(outputs, film)
            if vres.mode == "render3d" and not args.cpu_test:  # a trial and a white model never get into the film
                reel.taken_in(film, job_inputs(job_obj, {}))
            # Persist normalized mode if overridden by CLI (`LMV.cmd previz ...` / `render3d ...`)
            effective_job_path = jpath
            if job_obj.get("mode") != json.loads(jpath.read_text(encoding="utf-8-sig")).get("mode"):
                tmp_dir = DEFAULT_ROOT / "var" / "cache" / "blender" / "tmp"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                safe_jname = re.sub(r"[^A-Za-z0-9_.\-]+", "_", jpath.name).strip("._") or "job.json"
                effective_job_path = _assert_safe_write_path(
                    tmp_dir / f"{vres.mode}_{safe_jname}",
                    root=DEFAULT_ROOT,
                    is_dir=False,
                    context="effective_job_json",
                )
                effective_job_path.write_text(
                    json.dumps(job_obj, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )

            result_json = _assert_safe_write_path(
                effective_job_path.with_suffix(".result.json"),
                root=DEFAULT_ROOT,
                is_dir=False,
                context="job_result_json",
            )
            res = launch_blender_process(
                ["--job", str(effective_job_path)],
                blend_file=blend_p,
                job_name=f"{vres.mode}_{jpath.stem}",
                cpu_test=args.cpu_test,
                root=DEFAULT_ROOT,
                project=film,
            )
            payload = (
                json.loads(result_json.read_text(encoding="utf-8"))
                if result_json.is_file()
                else {"ok": True, "elapsed_s": res["elapsed_s"]}
            )
            reg_info = register_render_output_in_state_db(film, job_obj, is_trial=args.cpu_test, root=DEFAULT_ROOT, report=payload)
            if reg_info is not None:
                payload["state_db_registration"] = reg_info
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        ap.print_help()
        return 2
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"render_shot error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
