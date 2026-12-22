"""LMV 7.0 Person Matte Runner, `signalstats` Alpha Validator, and 3-Background Contact-Sheet QC.

Supports:
- FFmpeg 4:4:4 `chromakey` (`yuva444p` pure-background mode, preserving full 4:4:4 chroma resolution);
- ONNX `BiRefNet` segmentation + optional `DIS` optical-flow temporal smoothing (when registered);
- Honest `"未检查"` reporting when optional `SAM 2`, `BiRefNet`, `ViTMatte`, or `pymatting` weights/packages
  are not installed (Hard Rule 22 — NEVER fakes `"通过"`);
- Hard compliance block on banned non-commercial/GPL/cloud matte tools (`MatAnyone`, `SAM2Long`, `RVM`, `Sammie-Roto-2`);
- FFmpeg `signalstats` alpha range & coverage validation + 0.5 s (12-frame) instability fuse for text-behind-person;
- 3-background (pure black `(0,0,0)`, pure white `(255,255,255)`, pure magenta `(255,0,255)`) every-10-frame
  contact-sheet generator (Section 10.3).

UTF-8 no BOM, LF, Python 3.12+. Exposes `def main(argv=None) -> int:`.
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
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
from typing import Any, Mapping, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = TOOLS_DIR.parent.parent
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

LIB312_DIR = DEFAULT_ROOT / "system" / "qc" / "lib312"
for _p in (str(TOOLS_DIR), str(LIB312_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import job_proc  # noqa: E402

os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")

try:
    import state_db  # noqa: E402
except ImportError:
    state_db = None  # type: ignore[assignment]

import numpy as np  # noqa: E402
import cv2  # noqa: E402

LICENSE_TIERS: tuple[str, ...] = ("internal", "release")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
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

BANNED_MATTE_TOOLS: dict[str, str] = {
    "matanyone": "非商用许可 (Section 10.3 #7 禁用)",
    "matanyone1": "非商用许可 (Section 10.3 #7 禁用)",
    "matanyone2": "非商用许可 (Section 10.3 #7 禁用)",
    "sam2long": "非商用许可 (Section 10.3 #7 禁用)",
    "rvm": "GPL 许可且 2021 年后停更 (Section 10.3 #7 禁用)",
    "robustvideomatting": "GPL 许可 (Section 10.3 #7 禁用)",
    "sammie-roto-2": "GPL 许可 (手册 11 禁用)",
    "sammie_roto": "GPL 许可 (手册 11 禁用)",
    "cloud": "硬规则 6 严禁上传人物画面至云端抠像服务",
}


class MatteResult(dict):
    """Dict-compatible result whose boolean truthiness reflects `bool(self.get('ok'))`."""

    def __bool__(self) -> bool:
        return bool(self.get("ok", False))

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def _resolve_media_tool(name: str, root: Path = DEFAULT_ROOT) -> Path:
    reg_path = root / "system" / "config" / "registry.json"
    if reg_path.is_file():
        try:
            reg = json.loads(reg_path.read_text(encoding="utf-8-sig"))
            rel = reg.get("assets", {}).get(name, {}).get("path")
            if rel:
                cand = (root / rel).resolve()
                if cand.is_file():
                    return cand
        except (OSError, ValueError):
            pass
    fallback = root / "system" / "media" / "bin" / f"{name}.exe"
    if fallback.is_file():
        return fallback.resolve()
    found = shutil.which(name)
    if found:
        return Path(found).resolve()
    raise FileNotFoundError(f"未找到媒体工具 {name}")


def _imread_unicode(path: Path, flags: int = cv2.IMREAD_UNCHANGED) -> np.ndarray:
    arr = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(arr, flags)
    if img is None:
        raise ValueError(f"无法解码图像: {path}")
    return img


def _sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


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
        raise ValueError(f"{context}: 路径不能为空")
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
        raise ValueError(f"写保护拦截 ({context}): 路径必须位于工作区 {ws_root} 内 ({resolved})")
    if not resolved.is_relative_to(root_res):
        raise ValueError(f"写保护拦截 ({context}): 路径必须位于工作区 {root_res} 内 ({resolved})")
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
        raise ValueError(f"交付母版保护拦截 ({context}): 禁止在受保护 */deliver/* 目录写入或删除遮罩文件 ({resolved})")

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
    if re.match(r"^[cCeEfF]:", norm_raw):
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


def _normalize_license_tier(license_tier: str | None) -> str:
    tier = str(license_tier or "internal").strip().lower()
    if tier not in LICENSE_TIERS:
        raise ValueError(f"无效 --license-tier={license_tier!r}（仅允许 'internal' 或 'release'）")
    return tier


def _resolve_effective_license_tier(
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> str:
    db_tier = ""
    proj_name = ""
    if project is not None and str(project).strip():
        proj_dir = _resolve_safe_project_dir(project, root=root)
        proj_name = proj_dir.name
        if state_db is not None and hasattr(state_db, "get_project_meta"):
            meta = state_db.get_project_meta(proj_dir)
            if isinstance(meta, Mapping):
                db_tier = str(meta.get("license_tier") or "").strip().lower()
    if license_tier is None:
        return db_tier if db_tier in LICENSE_TIERS else "internal"
    norm_lt = _normalize_license_tier(license_tier)
    if db_tier == "release" and norm_lt != "release":
        raise ValueError(
            f"E_LICENSE: 项目 {proj_name!r} 在 state.db 中为 release 档，严禁降级为 --license-tier {norm_lt!r} (Hard Rule 20)"
        )
    return norm_lt


def _load_registry_assets(root_path: Path) -> dict[str, Any]:
    reg_path = root_path / "system" / "config" / "registry.json"
    if not reg_path.is_file():
        return {}
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8-sig"))
        assets = data.get("assets")
        return dict(assets) if isinstance(assets, Mapping) else {}
    except (OSError, ValueError):
        return {}


def _verify_registered_weight(
    model_path: Path,
    reg_assets: Mapping[str, Any],
    *,
    root_path: Path,
    preferred_keys: Sequence[str] = (),
    license_tier: str = "internal",
) -> tuple[str, Mapping[str, Any], str]:
    """Verify `model_path` against `registry.json` (`sha256`, and under `release`: `release_ok=='可'`, `role=='production'`)."""
    resolved = model_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"抠像模型权重文件不存在: {resolved}")

    matched_key: str | None = None
    matched_row: Mapping[str, Any] | None = None

    ordered_keys = list(preferred_keys) + [k for k in reg_assets if k not in preferred_keys]
    for rk in ordered_keys:
        row = reg_assets.get(rk)
        if not isinstance(row, Mapping) or not row.get("path"):
            continue
        raw_p = Path(str(row["path"]))
        cand = (raw_p if raw_p.is_absolute() else (root_path / raw_p)).resolve()
        if cand == resolved:
            matched_key = str(rk)
            matched_row = row
            break

    actual_sha = _sha256_file(resolved).lower()

    if matched_row is None:
        if license_tier == "release":
            raise ValueError(
                f"E_LICENSE: release 档拒绝加载未在 registry.json 登记的抠像模型权重: {resolved} (Hard Rule 20)"
            )
        return ("unregistered", {}, actual_sha)

    reg_sha = str(matched_row.get("sha256") or "").strip().lower()
    if not _HEX64_RE.match(reg_sha) or reg_sha == "0" * 64 or actual_sha != reg_sha:
        raise ValueError(
            f"E_LICENSE: 抠像模型 {matched_key!r} 实际 SHA-256 ({actual_sha}) 与 registry.json ({reg_sha!r}) 不匹配 ({resolved})"
        )

    if license_tier == "release":
        rel_ok = str(matched_row.get("release_ok") or "").strip()
        role = str(matched_row.get("role") or "").strip()
        if rel_ok != "可":
            raise ValueError(
                f"E_LICENSE: release 档拒绝加载抠像模型 {matched_key!r} (release_ok={rel_ok!r} != '可') (Hard Rule 20)"
            )
        if role != "production":
            raise ValueError(
                f"E_LICENSE: release 档拒绝加载非生产级抠像模型 {matched_key!r} (role={role!r} != 'production') (Hard Rule 20)"
            )

    return (matched_key or "", matched_row, actual_sha)


def _register_matte_sequence_in_state_db(
    project: str | os.PathLike[str] | None,
    frames: Sequence[Path],
    *,
    out_dir: Path,
    prefix: str,
    method: str,
    license_tier: str,
    extra_meta: Mapping[str, Any] | None = None,
    root: Path = DEFAULT_ROOT,
) -> dict[str, Any] | None:
    """Persist deterministic `.seq.manifest` and register `kind='matte'` in `state.db` when `state.db` exists."""
    if project is None or not str(project).strip() or state_db is None or not frames:
        return None
    proj_dir = _resolve_safe_project_dir(project, root=root)
    if not state_db._db_exists(proj_dir):
        return None

    meta = state_db.get_project_meta(proj_dir)
    db_tier = str(meta.get("license_tier") or "internal").strip().lower() if isinstance(meta, Mapping) else "internal"
    eff_tier = "release" if (db_tier == "release" and license_tier == "release") else "internal"

    seq_files = sorted((Path(f).resolve() for f in frames), key=lambda p: p.name)
    manifest_lines = [f"{fp.name} {_sha256_file(fp)}\n" for fp in seq_files]
    manifest_bytes = "".join(manifest_lines).encode("utf-8")
    seq_sha = hashlib.sha256(manifest_bytes).hexdigest()

    mf_dir = _assert_safe_write_path(proj_dir / ".manifests", root=root, is_dir=True, context="seq_manifest_dir")
    mf_dir.mkdir(parents=True, exist_ok=True)
    mf_path = _assert_safe_write_path(
        mf_dir / f"{seq_sha}.seq.manifest",
        root=root,
        is_dir=False,
        context="seq_manifest_file",
    )
    if not (mf_path.is_file() and _sha256_file(mf_path) == seq_sha):
        tmp_mf = mf_dir / f"{seq_sha}.tmp.{os.getpid()}.seq.manifest"
        tmp_mf.write_bytes(manifest_bytes)
        os.replace(tmp_mf, mf_path)

    seq_pattern = str(out_dir / f"{prefix}####.png")
    state_db.register_artifact(
        proj_dir,
        path=mf_path,
        kind="matte",
        sha256=seq_sha,
        is_trial=False,
        license_tier=eff_tier,
        metadata={
            "tool": "matte.py",
            "method": method,
            "is_sequence": True,
            "sequence_pattern": seq_pattern,
            "sequence_dir": str(out_dir),
            "frame_count": len(seq_files),
            "release_ok": "可" if eff_tier == "release" else "待核",
            "role": "production",
            **(dict(extra_meta) if extra_meta else {}),
        },
        recorded_by="matte.py",
    )
    if len(seq_files) == 1:
        f0_sha = _sha256_file(seq_files[0])
        if f0_sha != seq_sha:
            state_db.register_artifact(
                proj_dir,
                path=seq_files[0],
                kind="matte",
                sha256=f0_sha,
                is_trial=False,
                license_tier=eff_tier,
                metadata={
                    "tool": "matte.py",
                    "method": method,
                    "release_ok": "可" if eff_tier == "release" else "待核",
                    "role": "production",
                    **(dict(extra_meta) if extra_meta else {}),
                },
                recorded_by="matte.py",
            )
    return {
        "registered": True,
        "manifest_sha256": seq_sha,
        "manifest_path": str(mf_path),
        "frame_count": len(seq_files),
    }


def _imwrite_png_unicode(path: Path, img: np.ndarray) -> None:
    safe_p = _assert_safe_write_path(path, is_dir=False, context="imwrite_png")
    safe_p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError(f"PNG 编码失败: {safe_p}")
    safe_p.write_bytes(buf.tobytes())


def check_matte_tool_compliance(method_or_tool: str) -> None:
    norm = re.sub(r"[\s\-_]+", "", (method_or_tool or "").strip().lower())
    for key, reason in BANNED_MATTE_TOOLS.items():
        if norm == re.sub(r"[\s\-_]+", "", key) or key in (method_or_tool or "").strip().lower():
            raise ValueError(f"禁用抠像工具 {method_or_tool!r}: {reason}")


def probe_optional_matte_components(
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    *,
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Probe registered/installed optional matting weights & packages; report `'未检查'` honestly when absent."""
    root_path = Path(root).resolve()
    tier = _resolve_effective_license_tier(license_tier, project, root=root_path)
    reg_assets = _load_registry_assets(root_path)

    def _find_weight(reg_keys: Sequence[str], fallback_rel: Sequence[str]) -> tuple[Path | None, str | None]:
        for rk in reg_keys:
            row = reg_assets.get(rk)
            if isinstance(row, Mapping) and row.get("path"):
                raw_p = Path(str(row["path"]))
                p = (raw_p if raw_p.is_absolute() else (root_path / raw_p)).resolve()
                if p.is_file():
                    try:
                        _verify_registered_weight(
                            p,
                            reg_assets,
                            root_path=root_path,
                            preferred_keys=(rk,),
                            license_tier=tier,
                        )
                        return p, None
                    except ValueError as exc:
                        return None, str(exc)
        # CRITICAL: On `release`, NEVER fall back to unregistered disk weights in `assets/models/matte/*`!
        if tier == "release":
            for rel in fallback_rel:
                p = (root_path / rel).resolve()
                if p.is_file():
                    return None, f"E_LICENSE: release 档禁止回退加载未登记磁盘权重 {p}"
            return None, None
        for rel in fallback_rel:
            p = (root_path / rel).resolve()
            if p.is_file():
                return p, None
        return None, None

    sam2_p, sam2_blocked = _find_weight(
        ("matte.sam2", "sam2"),
        ("assets/models/matte/sam2.onnx", "assets/models/matte/sam2_hiera_small.pt"),
    )
    biref_p, biref_blocked = _find_weight(("matte.birefnet", "birefnet"), ("assets/models/matte/birefnet.onnx",))
    vit_p, vit_blocked = _find_weight(("matte.vitmatte", "vitmatte"), ("assets/models/matte/vitmatte.onnx",))

    try:
        import pymatting  # type: ignore[import-not-found]  # noqa: F401

        has_pymatting = True
    except ImportError:
        has_pymatting = False

    return {
        "chromakey_444": {
            "installed": True,
            "status": "可用",
            "backend": "ffmpeg yuva444p chromakey",
            "license_tier": tier,
        },
        "sam2": {
            "installed": sam2_p is not None,
            "path": str(sam2_p) if sam2_p else None,
            "status": "可用" if sam2_p else "未检查",
            "license_tier": tier,
            **({"blocked_reason": sam2_blocked} if sam2_blocked else {}),
        },
        "birefnet": {
            "installed": biref_p is not None,
            "path": str(biref_p) if biref_p else None,
            "status": "可用" if biref_p else "未检查",
            "license_tier": tier,
            **({"blocked_reason": biref_blocked} if biref_blocked else {}),
        },
        "vitmatte": {
            "installed": vit_p is not None,
            "path": str(vit_p) if vit_p else None,
            "status": "可用" if vit_p else "未检查",
            "license_tier": tier,
            **({"blocked_reason": vit_blocked} if vit_blocked else {}),
        },
        "pymatting_despill": {
            "installed": has_pymatting,
            "status": "可用" if has_pymatting else "未检查",
            "license_tier": tier,
        },
    }


# ---------------------------------------------------------------------------
# 1. FFmpeg 4:4:4 Pure-Background Chromakey & ONNX BiRefNet Runner
# ---------------------------------------------------------------------------

def _normalize_hex_color(color_str: str) -> str:
    s = (color_str or "0x00FF00").strip()
    if s.startswith("#") and len(s) == 7:
        return "0x" + s[1:].upper()
    if re.fullmatch(r"0x[0-9a-fA-F]{6}", s):
        return "0x" + s[2:].upper()
    named = {"green": "0x00FF00", "blue": "0x0000FF", "magenta": "0xFF00FF"}
    if s.lower() in named:
        return named[s.lower()]
    raise ValueError(f"无效键控纯色值 {color_str!r}（示例: 0x00FF00 或 #00FF00）")


def extract_chromakey_matte(
    video_or_img: str | os.PathLike[str],
    out_dir: str | os.PathLike[str],
    *,
    key_color: str = "0x00FF00",
    similarity: float = 0.12,
    blend: float = 0.04,
    prefix: str = "person_",
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    timeout: float = 1800.0,
) -> MatteResult:
    """Extract 8-bit grayscale person matte sequence via FFmpeg `yuva444p` 4:4:4 `chromakey`."""
    root_path = Path(root).resolve()
    tier = _resolve_effective_license_tier(license_tier, project, root=root_path)
    job_proc.system_resources(root_path, enforce=True)
    dst_dir = _assert_safe_write_path(out_dir, root=root_path, is_dir=True, context="chromakey_out_dir")
    if "/" in prefix or "\\" in prefix or ".." in prefix:
        raise ValueError(f"遮罩文件前缀禁止包含路径分隔符或 '..': {prefix!r}")
    src = Path(video_or_img).resolve()
    if not src.exists():
        raise FileNotFoundError(f"输入素材不存在: {src}")
    if not (0.001 <= float(similarity) <= 1.0) or not (0.0 <= float(blend) <= 1.0):
        raise ValueError(f"chromakey 参数超出范围: similarity={similarity}, blend={blend}")

    hex_c = _normalize_hex_color(key_color)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for old_png in dst_dir.glob(f"{prefix}*.png"):
        old_png.unlink()

    ffmpeg_exe = _resolve_media_tool("ffmpeg", root_path)
    out_pattern = dst_dir / f"{prefix}%04d.png"
    vf = (
        f"format=yuva444p,"
        f"chromakey=color={hex_c}:similarity={float(similarity):.4f}:blend={float(blend):.4f},"
        f"alphaextract,format=gray"
    )
    cmd = [
        str(ffmpeg_exe),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(src),
        "-vf",
        vf,
        "-start_number",
        "0",
        str(out_pattern),
    ]
    env = job_proc.temp_env(root_path)
    safe_dname = re.sub(r"[^A-Za-z0-9_.\-]+", "_", dst_dir.name).strip("._") or "matte"
    log_p = _assert_safe_write_path(
        root_path / "var" / "cache" / "tmp" / f"matte_chromakey_{safe_dname}.log",
        root=root_path,
        is_dir=False,
        context="chromakey_log",
    )
    res = job_proc.run_in_job(cmd, cwd=dst_dir, env=env, log_file=log_p, timeout=timeout)
    frames = sorted(dst_dir.glob(f"{prefix}*.png"))
    if res.returncode != 0 or not frames:
        err_txt = log_p.read_text(encoding="utf-8", errors="replace") if log_p.is_file() else ""
        raise RuntimeError(f"FFmpeg 4:4:4 chromakey 抠像失败 (rc={res.returncode}): {err_txt.strip()}")

    reg_info = _register_matte_sequence_in_state_db(
        project,
        frames,
        out_dir=dst_dir,
        prefix=prefix,
        method="chromakey",
        license_tier=tier,
        extra_meta={"key_color": hex_c},
        root=root_path,
    )
    opt = probe_optional_matte_components(root_path, license_tier=tier)
    return MatteResult(
        ok=True,
        status="完成",
        method="chromakey",
        license_tier=tier,
        key_color=hex_c,
        similarity=float(similarity),
        blend=float(blend),
        out_dir=str(dst_dir),
        frame_count=len(frames),
        files=[f.name for f in frames],
        **({"manifest_sha256": reg_info["manifest_sha256"], "state_db_registration": reg_info} if reg_info else {}),
        optional_checks={
            "sam2": opt["sam2"]["status"],
            "vitmatte": opt["vitmatte"]["status"],
            "pymatting_despill": opt["pymatting_despill"]["status"],
        },
    )


def _iter_bgr_frames(source: Path) -> list[np.ndarray]:
    if source.is_dir():
        files = sorted(
            p for p in source.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp")
        )
        return [_imread_unicode(p, cv2.IMREAD_COLOR) for p in files]
    if source.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
        return [_imread_unicode(source, cv2.IMREAD_COLOR)]
    cap = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG)
    frames: list[np.ndarray] = []
    try:
        while True:
            ok, bgr = cap.read()
            if not ok or bgr is None:
                break
            frames.append(bgr)
    finally:
        cap.release()
    if not frames:
        raise ValueError(f"未能从 {source} 解码到任何视频帧")
    return frames


def extract_birefnet_matte(
    video_or_dir: str | os.PathLike[str],
    out_dir: str | os.PathLike[str],
    *,
    onnx_model: str | os.PathLike[str] | None = None,
    smooth_flow: bool = True,
    use_gpu: bool = False,
    prefix: str = "person_",
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> MatteResult:
    """Run ONNX BiRefNet person segmentation when registered; report `'未检查'` honestly if absent."""
    import onnxruntime as ort  # noqa: E402

    root_path = Path(root).resolve()
    tier = _resolve_effective_license_tier(license_tier, project, root=root_path)
    dst_dir = _assert_safe_write_path(out_dir, root=root_path, is_dir=True, context="birefnet_out_dir")
    if "/" in prefix or "\\" in prefix or ".." in prefix:
        raise ValueError(f"遮罩文件前缀禁止包含路径分隔符或 '..': {prefix!r}")
    job_proc.system_resources(root_path, enforce=True)

    reg_assets = _load_registry_assets(root_path)
    opt = probe_optional_matte_components(root_path, license_tier=tier)

    if onnx_model is not None:
        raw_m = str(onnx_model).strip()
        m_clean = raw_m[4:] if raw_m.startswith("\\\\?\\") else raw_m
        if re.match(r"^[eEfF]:", m_clean):
            raise ValueError(f"硬规则 19 拦截: 禁止从受保护盘符读取模型权重 ({raw_m!r})")
        cand_m = Path(raw_m).resolve()
        if tier == "release" and not cand_m.is_file():
            raise ValueError(
                f"E_LICENSE: release 档指定的 --onnx-model 不存在且未在 registry.json 验证通过: {cand_m} (Hard Rule 20)"
            )
        if cand_m.is_file():
            _verify_registered_weight(
                cand_m,
                reg_assets,
                root_path=root_path,
                preferred_keys=("matte.birefnet", "birefnet"),
                license_tier=tier,
            )
            model_p: Path | None = cand_m
        else:
            model_p = None
    else:
        if tier == "release" and opt["birefnet"].get("blocked_reason"):
            raise ValueError(str(opt["birefnet"]["blocked_reason"]))
        model_p = Path(opt["birefnet"]["path"]).resolve() if opt["birefnet"]["path"] else None
        if model_p is not None and model_p.is_file():
            _verify_registered_weight(
                model_p,
                reg_assets,
                root_path=root_path,
                preferred_keys=("matte.birefnet", "birefnet"),
                license_tier=tier,
            )

    if model_p is None or not model_p.is_file():
        return MatteResult(
            ok=False,
            status="未检查",
            method="birefnet",
            license_tier=tier,
            reason="BiRefNet ONNX 权重未安装或未在 registry.json 登记（按硬规则 22 如实报‘未检查’）",
            optional_checks={k: v["status"] for k, v in opt.items()},
        )

    src = Path(video_or_dir).resolve()
    bgr_frames = _iter_bgr_frames(src)
    dst_dir.mkdir(parents=True, exist_ok=True)

    def _infer_all() -> list[Path]:
        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.inter_op_num_threads = 1
        so.log_severity_level = 3
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if use_gpu else ["CPUExecutionProvider"]
        sess = ort.InferenceSession(str(model_p), so, providers=providers)
        inp_meta = sess.get_inputs()[0]
        ishape = inp_meta.shape
        in_h = int(ishape[2]) if len(ishape) >= 4 and isinstance(ishape[2], int) and ishape[2] > 0 else 1024
        in_w = int(ishape[3]) if len(ishape) >= 4 and isinstance(ishape[3], int) and ishape[3] > 0 else 1024

        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 1, 3)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 1, 3)
        dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM) if smooth_flow and len(bgr_frames) > 1 else None

        prev_gray: np.ndarray | None = None
        prev_alpha: np.ndarray | None = None
        written: list[Path] = []

        for idx, bgr in enumerate(bgr_frames):
            h, w = bgr.shape[:2]
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            resized = cv2.resize(rgb, (in_w, in_h), interpolation=cv2.INTER_LINEAR)
            norm = ((resized - mean) / std).transpose(2, 0, 1)[None, ...].astype(np.float32)
            pred = sess.run(None, {inp_meta.name: norm})[-1]
            pred_2d = np.squeeze(np.asarray(pred, dtype=np.float32))
            if pred_2d.ndim == 3:
                pred_2d = pred_2d[0]
            if float(pred_2d.min()) < -1e-3 or float(pred_2d.max()) > 1.0 + 1e-3:
                pred_2d = 1.0 / (1.0 + np.exp(-np.clip(pred_2d, -30.0, 30.0)))
            alpha = cv2.resize(np.clip(pred_2d, 0.0, 1.0), (w, h), interpolation=cv2.INTER_CUBIC)
            alpha = np.clip(alpha, 0.0, 1.0)

            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            if dis is not None and prev_gray is not None and prev_alpha is not None:
                flow = dis.calc(gray, prev_gray, None)  # backward flow curr -> prev
                grid_y, grid_x = np.mgrid[0:h, 0:w].astype(np.float32)
                map_x = grid_x + flow[..., 0]
                map_y = grid_y + flow[..., 1]
                warped_prev = cv2.remap(prev_alpha, map_x, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                alpha = np.clip(0.80 * alpha + 0.20 * warped_prev, 0.0, 1.0)

            prev_gray = gray
            prev_alpha = alpha
            out_f = dst_dir / f"{prefix}{idx:04d}.png"
            _imwrite_png_unicode(out_f, np.round(alpha * 255.0).astype(np.uint8))
            written.append(out_f)
        return written

    if use_gpu:
        lock_file = root_path / "var" / "gpu.lock"
        with job_proc.GpuLock(lock_file, host="lmv", job=f"birefnet_{dst_dir.name}", wait=True):
            job_proc.system_resources(root_path, enforce=True)
            vram = job_proc.query_gpu_vram_mib(lock_file, force_unlocked_check=True)
            if vram.get("unowned_vram_alert"):
                raise RuntimeError(
                    str(vram.get("warning") or "显存已被外部未持锁进程占用 > 2 GiB，停机等待用户决定 (Hard Rule 17)")
                )
            written_files = _infer_all()
    else:
        written_files = _infer_all()

    model_sha = _sha256_file(model_p)
    reg_info = _register_matte_sequence_in_state_db(
        project,
        written_files,
        out_dir=dst_dir,
        prefix=prefix,
        method="birefnet",
        license_tier=tier,
        extra_meta={"model_sha256": model_sha},
        root=root_path,
    )
    return MatteResult(
        ok=True,
        status="完成",
        method="birefnet",
        license_tier=tier,
        model_sha256=model_sha,
        smooth_flow=smooth_flow,
        out_dir=str(dst_dir),
        frame_count=len(written_files),
        files=[f.name for f in written_files],
        **({"manifest_sha256": reg_info["manifest_sha256"], "state_db_registration": reg_info} if reg_info else {}),
        optional_checks={
            "sam2": opt["sam2"]["status"],
            "vitmatte": opt["vitmatte"]["status"],
            "pymatting_despill": opt["pymatting_despill"]["status"],
        },
    )


# ---------------------------------------------------------------------------
# 2. Alpha Range Validation (`signalstats`) & 3-Background Every-10-Frame QC
# ---------------------------------------------------------------------------

def _load_matte_frames(matte_input: str | os.PathLike[str]) -> tuple[list[np.ndarray], Path | None]:
    p = Path(str(matte_input))
    if "####" in p.name:
        pat = p.name.replace("####", "[0-9][0-9][0-9][0-9]")
        files = sorted(p.parent.glob(pat))
        return [_imread_unicode(f, cv2.IMREAD_UNCHANGED) for f in files], files[0] if files else None
    if p.is_dir():
        files = sorted(f for f in p.iterdir() if f.suffix.lower() == ".png" and not f.name.endswith("_3bg_qc.png"))
        return [_imread_unicode(f, cv2.IMREAD_UNCHANGED) for f in files], files[0] if files else None
    if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"):
        return [_imread_unicode(p, cv2.IMREAD_UNCHANGED)], p
    if p.is_file():
        cap = cv2.VideoCapture(str(p), cv2.CAP_FFMPEG)
        out: list[np.ndarray] = []
        try:
            while True:
                ok, fr = cap.read()
                if not ok or fr is None:
                    break
                out.append(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY))
        finally:
            cap.release()
        return out, p
    raise FileNotFoundError(f"未找到遮罩输入: {matte_input}")


def _to_gray8_alpha(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3 and img.shape[2] == 4:
        ch = img[..., 3]
    elif img.ndim == 3:
        ch = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    else:
        ch = img
    if ch.dtype == np.uint16:
        return np.round(ch.astype(np.float32) / 257.0).astype(np.uint8)
    if np.issubdtype(ch.dtype, np.floating):
        scale = 255.0 if float(ch.max()) <= 1.05 else 1.0
        return np.clip(np.round(ch * scale), 0, 255).astype(np.uint8)
    return ch.astype(np.uint8)


def _ffmpeg_signalstats_probe(first_path: Path, is_dir_seq: bool, root: Path = DEFAULT_ROOT) -> dict[str, Any]:
    """Run FFmpeg `signalstats` filter to measure `YMIN`, `YMAX`, `YAVG`."""
    ffprobe_exe = _resolve_media_tool("ffprobe", root)
    target_str = str(first_path).replace("\\", "/")
    if is_dir_seq:
        m = re.match(r"^(.*?)(\d{4})(\.png)$", first_path.name, re.IGNORECASE)
        if m:
            seq_pat = (first_path.parent / f"{m.group(1)}%04d{m.group(3)}").as_posix()
            lavfi = f"movie='{seq_pat.replace(':', '\\:')}',format=gray,signalstats"
        else:
            lavfi = f"movie='{target_str.replace(':', '\\:')}',format=gray,signalstats"
    else:
        lavfi = f"movie='{target_str.replace(':', '\\:')}',format=gray,signalstats"

    try:
        out = sp.check_output(
            [
                str(ffprobe_exe),
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                lavfi,
                "-show_entries",
                "frame_tags=lavfi.signalstats.YMIN,lavfi.signalstats.YMAX,lavfi.signalstats.YAVG",
                "-of",
                "json",
            ],
            timeout=60,
            env=job_proc.temp_env(root),
            creationflags=job_proc.CREATE_NO_WINDOW,
        )
        frames = json.loads(out.decode("utf-8", errors="replace")).get("frames") or []
        ymins = [int(f["tags"]["lavfi.signalstats.YMIN"]) for f in frames if "lavfi.signalstats.YMIN" in f.get("tags", {})]
        ymaxs = [int(f["tags"]["lavfi.signalstats.YMAX"]) for f in frames if "lavfi.signalstats.YMAX" in f.get("tags", {})]
        yavgs = [float(f["tags"]["lavfi.signalstats.YAVG"]) for f in frames if "lavfi.signalstats.YAVG" in f.get("tags", {})]
        if ymins and ymaxs:
            return {
                "measured_by": "ffprobe_lavfi_signalstats",
                "frames_probed": len(ymins),
                "ymin": min(ymins),
                "ymax": max(ymaxs),
                "yavg_mean": round(float(np.mean(yavgs)), 3) if yavgs else 0.0,
            }
    except (OSError, ValueError, sp.SubprocessError):
        pass
    return {"measured_by": "numpy_fallback", "frames_probed": 0}


def validate_matte(
    matte_input: str | os.PathLike[str],
    *,
    min_coverage: float = 0.005,
    max_coverage: float = 0.985,
    license_tier: str | None = None,
    project: str | os.PathLike[str] | None = None,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> MatteResult:
    """Validate person matte range (`signalstats` min/max/coverage) & 12-frame (0.5 s) stability fuse."""
    root_path = Path(root).resolve()
    tier = _resolve_effective_license_tier(license_tier, project, root=root_path)
    raw_frames, first_p = _load_matte_frames(matte_input)
    if not raw_frames:
        return MatteResult(ok=False, errors=[f"遮罩序列为空: {matte_input}"])

    alphas = [_to_gray8_alpha(f) for f in raw_frames]
    is_seq = Path(str(matte_input)).is_dir() or ("####" in str(matte_input))
    sig = _ffmpeg_signalstats_probe(first_p, is_seq, root_path) if first_p is not None else {"measured_by": "numpy"}

    mins = [int(a.min()) for a in alphas]
    maxs = [int(a.max()) for a in alphas]
    covs = [float((a >= 128).mean()) for a in alphas]
    soft_edges = [float(((a > 8) & (a < 247)).mean()) for a in alphas]

    # Measure frame-to-frame IoU instability for Section 10.3 text-behind-person >= 12-frame (0.5 s) abort rule
    unstable_run = 0
    worst_unstable_run = 0
    ious: list[float] = []
    for a0, a1 in zip(alphas, alphas[1:]):
        m0 = a0 >= 128
        m1 = a1 >= 128
        union = int(np.logical_or(m0, m1).sum())
        iou = float(np.logical_and(m0, m1).sum()) / float(union) if union > 0 else 1.0
        ious.append(iou)
        if iou < 0.72:
            unstable_run += 1
            worst_unstable_run = max(worst_unstable_run, unstable_run)
        else:
            unstable_run = 0

    errors: list[str] = []
    global_min = int(sig.get("ymin", min(mins)))
    global_max = int(sig.get("ymax", max(maxs)))
    med_cov = float(np.median(covs))

    if global_max < 200:
        errors.append(f"遮罩主体峰值过低 (YMAX={global_max} < 200)，前景不实")
    if global_min > 32:
        errors.append(f"遮罩背景底噪过高 (YMIN={global_min} > 32)，透明区未归零")
    if not (min_coverage <= med_cov <= max_coverage):
        errors.append(f"遮罩前景占比异常: median_coverage={med_cov:.4f} (合理区间 {min_coverage}..{max_coverage})")

    text_behind_person_ok = worst_unstable_run < 12
    if not text_behind_person_ok:
        errors.append(
            f"遮罩连续 {worst_unstable_run} 帧 (>= 0.5 秒 / 12 帧) 抖动不稳，按 10.3 硬规则严禁硬做‘字在人后’，请换镜头或改排字在人旁"
        )

    opt = probe_optional_matte_components(root_path, license_tier=tier)
    return MatteResult(
        ok=len(errors) == 0,
        frame_count=len(alphas),
        signalstats={
            **sig,
            "ymin": global_min,
            "ymax": global_max,
            "coverage_min": round(min(covs), 5),
            "coverage_median": round(med_cov, 5),
            "coverage_max": round(max(covs), 5),
            "soft_edge_ratio_median": round(float(np.median(soft_edges)), 5),
        },
        temporal_stability={
            "min_adjacent_iou": round(min(ious), 4) if ious else 1.0,
            "worst_unstable_consecutive_frames": worst_unstable_run,
            "text_behind_person_ok": text_behind_person_ok,
        },
        optional_checks={
            "sam2": opt["sam2"]["status"],
            "birefnet": opt["birefnet"]["status"],
            "vitmatte": opt["vitmatte"]["status"],
            "pymatting_despill": opt["pymatting_despill"]["status"],
        },
        errors=errors,
    )


def generate_three_bg_contact_sheet(
    fg_input: str | os.PathLike[str],
    matte_input: str | os.PathLike[str],
    out_png: str | os.PathLike[str],
    *,
    step: int = 10,
    tile_width: int = 480,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> MatteResult:
    """Composite person matte over Pure Black, Pure White, and Magenta `(255,0,255)` every 10 frames (Section 10.3)."""
    root_path = Path(root).resolve()
    out_path = _assert_safe_write_path(out_png, root=root_path, is_dir=False, context="contact_sheet_out")
    if step <= 0:
        raise ValueError(f"抽帧步长必须 >= 1，收到 {step}")

    fg_frames = _iter_bgr_frames(Path(fg_input).resolve())
    raw_mattes, _ = _load_matte_frames(matte_input)
    alphas = [_to_gray8_alpha(m) for m in raw_mattes]

    n = min(len(fg_frames), len(alphas))
    if n == 0:
        raise ValueError("前景或遮罩帧数为 0，无法生成三底色检视板")

    sample_indices = list(range(0, n, int(step)))
    if (n - 1) not in sample_indices:
        sample_indices.append(n - 1)

    # Pure Black (0,0,0), Pure White (255,255,255), Pure Magenta RGB(255,0,255) == BGR(255,0,255)
    bgs_bgr: list[tuple[str, tuple[int, int, int]]] = [
        ("BLACK (0,0,0)", (0, 0, 0)),
        ("WHITE (255,255,255)", (255, 255, 255)),
        ("MAGENTA (255,0,255)", (255, 0, 255)),
    ]

    rows_imgs: list[np.ndarray] = []
    for f_idx in sample_indices:
        fg = fg_frames[f_idx]
        al = alphas[f_idx]
        fh, fw = fg.shape[:2]
        if al.shape[:2] != (fh, fw):
            al = cv2.resize(al, (fw, fh), interpolation=cv2.INTER_LINEAR)

        tile_h = max(64, int(round(tile_width * fh / max(1, fw))))
        fg_s = cv2.resize(fg, (tile_width, tile_h), interpolation=cv2.INTER_AREA).astype(np.float32)
        a_s = (cv2.resize(al, (tile_width, tile_h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0)[..., None]

        tiles: list[np.ndarray] = []
        for label, bgr_val in bgs_bgr:
            bg_arr = np.full_like(fg_s, bgr_val, dtype=np.float32)
            comp = np.clip(np.round(a_s * fg_s + (1.0 - a_s) * bg_arr), 0, 255).astype(np.uint8)
            header = np.full((28, tile_width, 3), (24, 24, 28), dtype=np.uint8)
            cv2.putText(
                header,
                f"f{f_idx:04d} | {label}",
                (10, 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.52,
                (235, 235, 240),
                1,
                cv2.LINE_AA,
            )
            tiles.append(np.vstack([header, comp]))
        rows_imgs.append(np.hstack(tiles))

    sheet = np.vstack(rows_imgs)
    _imwrite_png_unicode(out_path, sheet)

    return MatteResult(
        ok=True,
        contact_sheet=str(out_path),
        total_frames=n,
        step=int(step),
        sampled_frames=sample_indices,
        backgrounds=["black", "white", "magenta"],
        sheet_size=[int(sheet.shape[1]), int(sheet.shape[0])],
        human_hair_hand_earring_review="未看",
    )


# ---------------------------------------------------------------------------
# 3. CLI Entry Point
# ---------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
    os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")
    ap = argparse.ArgumentParser(description="LMV 7.0 人物抠像运行器、signalstats 遮罩核验与三底色检视板")
    ap.add_argument("--input", type=Path, help="输入视频 (yuv444p candidate.mp4) 或帧目录")
    ap.add_argument("--out-dir", type=Path, help="输出灰度遮罩 PNG 序列目录")
    ap.add_argument("--method", default="chromakey", help="抠像方法: chromakey | birefnet | sam2 | vitmatte")
    ap.add_argument("--color", default="0x00FF00", help="chromakey 纯色背景颜色 (默认 0x00FF00)")
    ap.add_argument("--similarity", type=float, default=0.12, help="chromakey 相似度阈值 (默认 0.12)")
    ap.add_argument("--blend", type=float, default=0.04, help="chromakey 边缘柔和过渡 (默认 0.04)")
    ap.add_argument("--onnx-model", type=Path, help="可选已登记的 BiRefNet ONNX 权重路径")
    ap.add_argument("--gpu", action="store_true", help="使用 GPU 推理并获取 var\\gpu.lock")
    ap.add_argument("--project", type=str, default=None, help="可选项目名或目录（自动从 state.db 推断 license_tier）")
    ap.add_argument(
        "--license-tier",
        choices=["internal", "release"],
        default=None,
        help="许可档位: internal | release（release 档要求模型权重在 registry.json 登记且 release_ok=='可' & role=='production'）",
    )
    ap.add_argument("--validate", type=Path, help="对遮罩目录或视频运行 signalstats 范围与稳定性核验")
    ap.add_argument("--contact-sheet", type=Path, help="输出纯黑/纯白/品红三底色每 10 帧检视板 PNG")
    ap.add_argument("--fg", type=Path, help="--contact-sheet 对应的前景视频或帧目录")
    ap.add_argument("--matte", type=Path, help="--contact-sheet 对应的遮罩序列目录或文件")
    ap.add_argument("--step", type=int, default=10, help="三底色检视板抽帧间隔 (默认每 10 帧)")
    ap.add_argument("--probe", action="store_true", help="检查本机可选抠像组件安装状态（缺失项如实报‘未检查’）")

    args = ap.parse_args(list(argv) if argv is not None else None)

    try:
        effective_tier = _resolve_effective_license_tier(args.license_tier, args.project, root=DEFAULT_ROOT)

        if args.probe:
            print(
                json.dumps(
                    probe_optional_matte_components(DEFAULT_ROOT, license_tier=effective_tier),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.method:
            check_matte_tool_compliance(args.method)

        if args.out_dir is not None:
            _assert_safe_write_path(args.out_dir, root=DEFAULT_ROOT, is_dir=True, context="matte_out_dir")
        if args.contact_sheet is not None:
            _assert_safe_write_path(args.contact_sheet, root=DEFAULT_ROOT, is_dir=False, context="contact_sheet_out")

        if args.input and args.out_dir:
            m = args.method.strip().lower()
            if m == "chromakey":
                res = extract_chromakey_matte(
                    args.input,
                    args.out_dir,
                    key_color=args.color,
                    similarity=args.similarity,
                    blend=args.blend,
                    license_tier=effective_tier,
                    project=args.project,
                )
            elif m == "birefnet":
                res = extract_birefnet_matte(
                    args.input,
                    args.out_dir,
                    onnx_model=args.onnx_model,
                    use_gpu=args.gpu,
                    license_tier=effective_tier,
                    project=args.project,
                )
            elif m in ("sam2", "vitmatte"):
                opt = probe_optional_matte_components(DEFAULT_ROOT, license_tier=effective_tier)
                if effective_tier == "release":
                    if args.onnx_model is not None:
                        _verify_registered_weight(
                            Path(args.onnx_model),
                            _load_registry_assets(DEFAULT_ROOT),
                            root_path=DEFAULT_ROOT.resolve(),
                            preferred_keys=(f"matte.{m}", m),
                            license_tier="release",
                        )
                    if opt.get(m, {}).get("blocked_reason"):
                        raise ValueError(str(opt[m]["blocked_reason"]))
                res = MatteResult(
                    ok=False,
                    status="未检查",
                    method=m,
                    license_tier=effective_tier,
                    reason=f"{m} 权重未在本机安装或登记（按硬规则 22 如实报‘未检查’）",
                    optional_checks={k: v["status"] for k, v in opt.items()},
                )
            else:
                raise ValueError(f"不支持的抠像模式: {args.method}")

            if res.ok and args.contact_sheet:
                qc_sheet = generate_three_bg_contact_sheet(
                    args.input,
                    args.out_dir,
                    args.contact_sheet,
                    step=args.step,
                )
                res["three_bg_qc"] = dict(qc_sheet)
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        if args.contact_sheet:
            if not args.fg or not args.matte:
                raise ValueError("--contact-sheet 需要同时传入 --fg <前景> 与 --matte <遮罩>")
            res = generate_three_bg_contact_sheet(args.fg, args.matte, args.contact_sheet, step=args.step)
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        if args.validate:
            res = validate_matte(args.validate, license_tier=effective_tier)
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        ap.print_help()
        return 2
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"matte error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
