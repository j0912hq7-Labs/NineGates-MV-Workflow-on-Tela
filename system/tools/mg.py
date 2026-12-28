"""LMV OpenFilm 0.2.7/0.5.x motion-graphics runner, overrides guard, AE signature gate, and 8.10 layer QC.

Strictly workspace isolated (`<LMV>\\var\\openfilm\\*`), UTF-8 no BOM, LF, Python 3.12+.
Exposes `def main(argv=None) -> int:`.
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import argparse
import ctypes
from ctypes import wintypes as w
from html.parser import HTMLParser
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import sys
from typing import Any, Mapping, Sequence
from urllib.parse import unquote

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

BANNED_MG_ENGINES: tuple[str, ...] = ("remotion", "motion-canvas", "motion_canvas", "motioncanvas")
BT709_SETPARAMS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"


class QCResult(dict):
    """Dict-compatible QC / verification result whose truthiness reflects `ok` (or `eligible`)."""

    def __bool__(self) -> bool:
        if "eligible" in self:
            return bool(self["eligible"])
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


def _project_db_tier(proj_dir: Path) -> str:
    if state_db is not None and hasattr(state_db, "get_project_meta"):
        meta = state_db.get_project_meta(proj_dir)
        if isinstance(meta, Mapping):
            tier = str(meta.get("license_tier") or "").strip().lower()
            if tier in ("internal", "release"):
                return tier
    return "internal"


# ---------------------------------------------------------------------------
# 1. D:-Drive Isolated OpenFilm Environment & Discovery (Section 8.1–8.2)
# ---------------------------------------------------------------------------

OPENFILM_ISOLATED_KEYS: tuple[str, ...] = (
    "OPENFILM_HOME",
    "OPENFILM_LIBRARY",
    "OPENFILM_EXPORTS",
    "OPENFILM_SAVED",
    "OPENFILM_SKILLS",
    "OPENFILM_TRASH",
    "TEMP",
    "TMP",
    "PLAYWRIGHT_BROWSERS_PATH",
    "APPDATA",
    "LOCALAPPDATA",
    "USERPROFILE",
)


def build_openfilm_env(
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    base_env: Mapping[str, str] | None = None,
    *,
    use_bundled_browser: bool = False,
    bundled_browsers_dir: str | os.PathLike[str] | None = None,
) -> dict[str, str]:
    """Build strict D:-drive isolated environment for OpenFilm (`<LMV>\\var\\openfilm\\*`)."""
    root_path = Path(root).resolve()
    env = job_proc.temp_env(root_path, base_env)
    env["PIP_CACHE_DIR"] = str(root_path / "var" / "cache" / "pip")

    var_of = root_path / "var" / "openfilm"
    appdata_root = var_of / "appdata"
    subdirs = {
        "OPENFILM_HOME": var_of / "home",
        "OPENFILM_LIBRARY": var_of / "library",
        "OPENFILM_EXPORTS": var_of / "exports",
        "OPENFILM_SAVED": var_of / "saved",
        "OPENFILM_SKILLS": var_of / "skills",
        "OPENFILM_TRASH": var_of / "trash",
        "TEMP": var_of / "tmp",
        "TMP": var_of / "tmp",
        "PLAYWRIGHT_BROWSERS_PATH": var_of / "browsers",
        "APPDATA": appdata_root / "roaming",
        "LOCALAPPDATA": appdata_root / "local",
        "USERPROFILE": appdata_root / "profile",
    }
    for d in set(subdirs.values()):
        d.mkdir(parents=True, exist_ok=True)

    for k, d in subdirs.items():
        env[k] = str(d)
    env["TMPDIR"] = str(subdirs["TEMP"])
    env["OPENFILM_SHARED_HOME"] = str(subdirs["OPENFILM_HOME"])
    env["OPENFILM_NO_BROWSER"] = "1"
    env["OPENFILM_NO_UPDATE_CHECK"] = "1"
    # Hard Rule 5: never silently download 100 MB Chromium behind user's back
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"

    if use_bundled_browser and bundled_browsers_dir is not None:
        bp = Path(bundled_browsers_dir)
        if bp.is_dir():
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(bp)

    media_bin = root_path / "system" / "media" / "bin"
    if media_bin.is_dir():
        cur_path = env.get("PATH", "")
        env["PATH"] = f"{media_bin}{os.pathsep}{cur_path}" if cur_path else str(media_bin)

    return env


def _parse_version_tuple(ver_str: str) -> tuple[int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", ver_str or "")[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def _read_asar_openfilm_version(asar_path: Path) -> str | None:
    try:
        with asar_path.open("rb") as f:
            hdr = f.read(16)
            if len(hdr) < 16:
                return None
            _, _, _, json_len = struct.unpack("<IIII", hdr)
            tree_raw = f.read(json_len).decode("utf-8", errors="replace").rstrip("\0")
            tree = json.loads(tree_raw)
            base_off = 16 + ((json_len + 3) // 4) * 4
            for parts in (("node_modules", "openfilm", "package.json"), ("package.json",)):
                cur: Any = tree
                ok = True
                for p in parts:
                    files = cur.get("files") if isinstance(cur, dict) else None
                    if not isinstance(files, dict) or p not in files:
                        ok = False
                        break
                    cur = files[p]
                if ok and isinstance(cur, dict) and "offset" in cur and "size" in cur:
                    f.seek(base_off + int(cur["offset"]))
                    pkg = json.loads(f.read(int(cur["size"])).decode("utf-8", errors="replace"))
                    if isinstance(pkg, dict) and pkg.get("version"):
                        return str(pkg["version"])
    except (OSError, ValueError, struct.error):
        return None
    return None


def detect_openfilm(root: str | os.PathLike[str] = DEFAULT_ROOT) -> dict[str, Any]:
    """Locate OpenFilm CLI or Electron-as-Node bundle and identify 0.2.7 vs 0.5.x version."""
    root_path = Path(root).resolve()
    explicit = os.environ.get("LMV_OPENFILM_EXE", "").strip()

    electron_candidates: list[Path] = []
    if explicit:
        electron_candidates.append(Path(explicit))
    electron_candidates.extend(
        [
            root_path / "system" / "tools" / "openfilm-app" / "OpenFilm.exe",
            root_path / "var" / "bench" / "openfilm" / "OpenFilm.exe",
            Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            / "Programs"
            / "OpenFilm"
            / "OpenFilm.exe",
        ]
    )

    for exe in electron_candidates:
        if exe.is_file():
            res_dir = exe.parent / "resources"
            asar = res_dir / "app.asar"
            unpacked_cli = res_dir / "app.asar.unpacked" / "node_modules" / "openfilm" / "bin" / "openfilm.mjs"
            asar_cli = asar / "node_modules" / "openfilm" / "bin" / "openfilm.mjs"
            cli_script = unpacked_cli if unpacked_cli.is_file() else asar_cli
            ver = _read_asar_openfilm_version(asar) if asar.is_file() else None
            ver = ver or "0.2.7"
            bundled_pw = res_dir / "runtime" / "ms-playwright"
            return {
                "found": True,
                "kind": "electron_as_node",
                "exe": str(exe),
                "cli_script": str(cli_script),
                "argv_prefix": [str(exe), str(cli_script)],
                "extra_env": {"ELECTRON_RUN_AS_NODE": "1"},
                "version": ver,
                "version_tuple": _parse_version_tuple(ver),
                "bundled_browsers_dir": str(bundled_pw) if bundled_pw.is_dir() else None,
            }

    which_of = shutil.which("openfilm")
    if which_of:
        ver = "0.2.7"
        try:
            proc = sp.run(
                [which_of, "--version"],
                capture_output=True,
                text=True,
                timeout=8,
                env=build_openfilm_env(root_path),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                ver = proc.stdout.strip().splitlines()[-1].strip()
        except (OSError, sp.SubprocessError):
            pass
        return {
            "found": True,
            "kind": "cli",
            "exe": which_of,
            "cli_script": None,
            "argv_prefix": [which_of],
            "extra_env": {},
            "version": ver,
            "version_tuple": _parse_version_tuple(ver),
            "bundled_browsers_dir": None,
        }

    return {
        "found": False,
        "kind": "missing",
        "exe": None,
        "cli_script": None,
        "argv_prefix": ["openfilm"],
        "extra_env": {},
        "version": "0.2.7",
        "version_tuple": (0, 2, 7),
        "bundled_browsers_dir": None,
    }


# ---------------------------------------------------------------------------
# 2. Appendix A17 192->24 fps Half-Shutter & Render Orchestration (Section 8.3)
# ---------------------------------------------------------------------------

def build_a17_half_shutter_vf(fps: int = 24) -> str:
    """Return exact Appendix A17 premultiplied Start-on-Frame half-shutter FFmpeg filterchain."""
    return (
        "scale=in_color_matrix=bt709:in_range=tv,"
        "format=gbrap16le,"
        "premultiply=inplace=1,"
        "tmix=frames=4,"
        "select='eq(mod(n\\,8)\\,3)',"
        "unpremultiply=inplace=1,"
        f"setpts=N/({int(fps)}*TB),"
        "scale=out_color_matrix=bt709:out_range=tv,"
        "format=yuva444p10le,"
        f"{BT709_SETPARAMS}"
    )


def downsample_192_to_24_half_shutter(
    mov_192: str | os.PathLike[str],
    out_mov: str | os.PathLike[str],
    *,
    fps: int = 24,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    timeout: float = 1800.0,
) -> Path:
    """Downsample 8x oversampled (192 fps) straight-alpha ProRes 4444 to 24 fps with forward 0.5 shutter."""
    root_path = Path(root).resolve()
    src = Path(mov_192).resolve()
    dst = _assert_safe_write_path(out_mov, root=root_path, is_dir=False, context="downsample_192_to_24(--out)")
    if not src.is_file():
        raise FileNotFoundError(f"缺少 192 fps 源透明层: {src}")
    if dst == src:
        raise ValueError(f"严禁覆盖 192 fps 源透明层文件: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_exe = _resolve_media_tool("ffmpeg", root_path)
    vf = build_a17_half_shutter_vf(fps=fps)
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
        "-r",
        str(int(fps)),
        "-c:v",
        "prores_ks",
        "-profile:v",
        "4444",
        "-alpha_bits",
        "16",
        str(dst),
    ]
    safe_stem = re.sub(r"[^A-Za-z0-9_.\-]+", "_", dst.stem).strip("._") or "layer"
    log_path = _assert_safe_write_path(
        root_path / "var" / "openfilm" / "tmp" / f"a17_{safe_stem}.log",
        root=root_path,
        is_dir=False,
        context="a17_log",
    )
    env = build_openfilm_env(root_path)
    res = job_proc.run_in_job(cmd, cwd=dst.parent, env=env, log_file=log_path, timeout=timeout)
    if res.returncode != 0 or not dst.is_file():
        detail = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
        raise RuntimeError(f"A17 192->24 半帧快门合成失败 (rc={res.returncode}): {detail.strip()}")
    return dst


def build_render_plan(
    project_dir: str | os.PathLike[str],
    out_mov: str | os.PathLike[str],
    *,
    fps: int = 24,
    motion_blur: bool = False,
    openfilm_info: Mapping[str, Any] | None = None,
    use_bundled_browser: bool = False,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> dict[str, Any]:
    """Build deterministic OpenFilm CLI render plan enforcing `--fps 24 --alpha --workers 1`."""
    root_path = Path(root).resolve()
    proj = _assert_safe_write_path(project_dir, root=root_path, is_dir=True, context="openfilm_project_dir")
    out_path = _assert_safe_write_path(out_mov, root=root_path, is_dir=False, context="openfilm_out_mov")
    if fps <= 0:
        raise ValueError(f"无效帧率 fps={fps}")
    if out_path.suffix.lower() not in (".mov", ".webm"):
        raise ValueError(f"透明图形层输出必须为 .mov (ProRes 4444) 或 .webm: {out_path}")

    # Check for banned engines in package.json if present
    pkg_json = proj / "package.json"
    if pkg_json.is_file():
        raw_pkg = pkg_json.read_text(encoding="utf-8", errors="replace").lower()
        for banned in BANNED_MG_ENGINES:
            if f'"{banned}"' in raw_pkg:
                raise ValueError(f"检测到禁用动效引擎 {banned}（Section 8.1 硬门禁）")

    info = dict(openfilm_info) if openfilm_info is not None else detect_openfilm(root_path)
    ver_tuple = tuple(info.get("version_tuple") or _parse_version_tuple(str(info.get("version", "0.2.7"))))
    env = build_openfilm_env(
        root_path,
        use_bundled_browser=use_bundled_browser,
        bundled_browsers_dir=info.get("bundled_browsers_dir"),
    )
    for k, v in (info.get("extra_env") or {}).items():
        env[str(k)] = str(v)

    prefix = list(info.get("argv_prefix") or ["openfilm"])
    is_v05_plus = ver_tuple >= (0, 5, 0)

    steps: list[dict[str, Any]] = []
    if is_v05_plus:
        cmd = [*prefix, "film", "render", str(proj), "--fps", str(int(fps)), "--alpha", "--workers", "1"]
        if motion_blur:
            cmd.extend(["--blur", "--samples", "8", "--shutter", "0.5"])
        cmd.extend(["--out", str(out_path)])
        steps.append({"stage": "openfilm_render", "argv": cmd, "cwd": str(proj)})
    else:
        if motion_blur:
            oversample_fps = int(fps) * 8  # 192 fps for 24 fps
            tmp_192 = Path(env["TEMP"]) / f"{out_path.stem}_{oversample_fps}fps.mov"
            # CRITICAL: NEVER pass --blur on OpenFilm 0.2.7 transparent layers!
            cmd_192 = [
                *prefix,
                "render",
                "--fps",
                str(oversample_fps),
                "--alpha",
                "--workers",
                "1",
                "--out",
                str(tmp_192),
            ]
            steps.append({"stage": "openfilm_render_192", "argv": cmd_192, "cwd": str(proj), "temp_mov": str(tmp_192)})
            ffmpeg_exe = _resolve_media_tool("ffmpeg", root_path)
            vf = build_a17_half_shutter_vf(fps=fps)
            cmd_ff = [
                str(ffmpeg_exe),
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(tmp_192),
                "-vf",
                vf,
                "-r",
                str(int(fps)),
                "-c:v",
                "prores_ks",
                "-profile:v",
                "4444",
                "-alpha_bits",
                "16",
                str(out_path),
            ]
            steps.append({"stage": "a17_half_shutter", "argv": cmd_ff, "cwd": str(out_path.parent)})
        else:
            cmd = [
                *prefix,
                "render",
                "--fps",
                str(int(fps)),
                "--alpha",
                "--workers",
                "1",
                "--out",
                str(out_path),
            ]
            steps.append({"stage": "openfilm_render", "argv": cmd, "cwd": str(proj)})

    return {
        "project_dir": str(proj),
        "out_mov": str(out_path),
        "fps": int(fps),
        "motion_blur": bool(motion_blur),
        "openfilm_version": str(info.get("version", "0.2.7")),
        "openfilm_found": bool(info.get("found", False)),
        "env": {k: env[k] for k in (*OPENFILM_ISOLATED_KEYS, "OPENFILM_NO_BROWSER", "OPENFILM_NO_UPDATE_CHECK")},
        "full_env": env,
        "steps": steps,
    }


_NAMED = re.compile(r"""["'(=\s]([^"'()<>\s]+\.(?:png|jpe?g|webp|gif|bmp|avif|tiff?|mp4|mov|webm|mkv|svg|ttf|otf|ttc|woff2?|glb|gltf|lottie|json))(?=["')?#\s])""", re.IGNORECASE)


def pictures_of(page: Path, out: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """{fingerprint: file} of the pictures, videos, fonts, drawings and models a page of graphics shows, and of those that only lie in its folder. Shown is what its
    texts name, wherever it lies, and everything in a subfolder they name: a script may put the file names together."""
    import film as fm
    import reel
    inside = [p.resolve() for p in page.rglob("*") if p.is_file() and not any(part.startswith(".") for part in p.relative_to(page).parts)]
    texts = {p: p.read_text("utf-8", "replace") for p in inside if p.suffix.lower() in (".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg") and p.stat().st_size < 4 << 20}
    def part(p: Path) -> bool:
        if p.suffix.lower() != ".json":
            return p.suffix.lower() in (*reel.MEDIA, *reel.LICENSED)
        try:  # words and times are ours; a drawn animation (Lottie) is somebody's work
            drawn = json.loads(texts.get(p) or p.read_text("utf-8-sig"))
        except ValueError:
            return False
        return isinstance(drawn, dict) and "layers" in drawn and "fr" in drawn
    said, lying = "\n".join(texts.values()), {p for p in inside if part(p)}
    shown = {p for p in lying if p.name in said or p.parent != page and f"{p.parent.name}/" in said}
    for text, body in texts.items():
        for name in _NAMED.findall(body):
            named = Path(unquote(name.removeprefix("file:///")))
            shown |= {p.resolve() for p in (named if named.is_absolute() else text.parent / named, page / named) if p.is_file() and part(p)}
    prints = lambda files: {fm.sha(p): p for p in sorted(files - {out.resolve()})}
    return prints(shown), prints(lying - shown)


def render_project(
    project_dir: str | os.PathLike[str],
    out_mov: str | os.PathLike[str],
    *,
    fps: int = 24,
    motion_blur: bool = False,
    use_bundled_browser: bool = False,
    lmv_project: str | os.PathLike[str] | None = None,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    timeout: float = 3600.0,
) -> dict[str, Any]:
    """Execute OpenFilm transparent render (+ optional A17 192->24 fps motion blur) inside Job Object."""
    root_path = Path(root).resolve()
    import flow
    import reel
    from film import Film
    film = reel.film_of(lmv_project, Path(out_mov), Path(project_dir))
    listen = lambda: True
    if state_db.is_strict(film):
        flow.house_rules(film)
        listen = flow.stop_heard(film)
    job_proc.system_resources(root_path, enforce=True)
    proj = _assert_safe_write_path(project_dir, root=root_path, is_dir=True, context="openfilm_project_dir")
    out_path = _assert_safe_write_path(out_mov, root=root_path, is_dir=False, context="openfilm_out_mov")
    if not proj.is_dir():
        raise FileNotFoundError(f"OpenFilm 项目目录不存在: {proj}")

    plan = build_render_plan(
        proj,
        out_path,
        fps=fps,
        motion_blur=motion_blur,
        use_bundled_browser=use_bundled_browser,
        root=root_path,
    )
    if not plan["openfilm_found"]:
        raise RuntimeError("未在本机找到 OpenFilm 可执行程序")

    reel.keep_off([out_path], film)
    shown, lying = pictures_of(proj, out_path)
    made_of = reel.taken_in(film, shown)
    if state_db.is_strict(film):
        reel.strangers(Film(film), list(lying), lying)

    # Prevent OpenFilm 0.2.7 CLI from attempting to launch Studio GUI on first render
    if (proj / "film.html").is_file():
        opened_marker = _assert_safe_write_path(
            proj / ".film" / "opened",
            root=root_path,
            is_dir=False,
            context="openfilm_opened_marker",
        )
        if not opened_marker.exists():
            opened_marker.parent.mkdir(parents=True, exist_ok=True)
            opened_marker.write_text("headless\n", encoding="utf-8", newline="\n")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    env = plan["full_env"]
    log_dir = Path(env["TEMP"])

    step_results: list[dict[str, Any]] = []
    temp_to_clean: Path | None = None
    try:
        for idx, step in enumerate(plan["steps"]):
            log_file = log_dir / f"mg_step{idx}_{out_path.stem}.log"
            res = job_proc.run_in_job(
                step["argv"],
                cwd=step["cwd"],
                env=env,
                log_file=log_file,
                timeout=timeout,
                poll_fn=listen,
            )
            if res.stop_reason:
                raise RuntimeError(f"图形没渲完：{res.stop_reason}")
            step_results.append({"stage": step["stage"], "returncode": res.returncode, "elapsed_s": res.elapsed_s})
            if res.returncode != 0:
                log_txt = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
                raise RuntimeError(f"OpenFilm 步骤 {step['stage']} 失败 (rc={res.returncode}): {log_txt.strip()}")
            if "temp_mov" in step:
                temp_to_clean = Path(step["temp_mov"])
    finally:
        if temp_to_clean is not None and temp_to_clean.is_file():
            try:
                temp_to_clean.unlink()
            except OSError:
                pass

    if not out_path.is_file():
        raise RuntimeError(f"OpenFilm 说渲完了，可是没有这个文件：{out_path}")
    out_sha = reel.book(film, out_path, "graphics_mov", "mg.py", parents=made_of, tool="mg.py", openfilm_version=str(plan["openfilm_version"]), fps=int(fps), motion_blur=bool(motion_blur))

    return {
        "ok": True,
        "out_mov": str(out_path),
        "sha256": out_sha,
        "registered_in_state_db": True,
        "project": film.name,
        "fps": int(fps),
        "motion_blur": bool(motion_blur),
        "openfilm_version": plan["openfilm_version"],
        "steps": step_results,
    }


# ---------------------------------------------------------------------------
# 3. Studio `overrides`, Locked Tracks & DOM Element `id` Guard (Section 8.2)
# ---------------------------------------------------------------------------

class _FilmAndDomParser(HTMLParser):
    CLIP_TAGS = frozenset({"iframe", "video", "img", "audio"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.dom_ids: list[str] = []
        self.tracks: list[dict[str, Any]] = []
        self.all_clips: list[dict[str, Any]] = []
        self._cur_track: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): ("" if v is None else v) for k, v in attrs}
        elem_id = attr_map.get("id", "").strip()
        if elem_id:
            self.dom_ids.append(elem_id)

        if t == "section":
            self._cur_track = {
                "locked": any(k.lower() == "locked" for k, _ in attrs),
                "hidden": any(k.lower() == "hidden" for k, _ in attrs),
                "muted": any(k.lower() == "muted" for k, _ in attrs),
                "attrs": attr_map,
                "clips": [],
            }
        elif t in self.CLIP_TAGS:
            raw_ov = attr_map.get("overrides")
            parsed_ov: Any = None
            ov_err: str | None = None
            if raw_ov is not None and raw_ov.strip() != "":
                try:
                    parsed_ov = json.loads(raw_ov)
                except ValueError as exc:
                    parsed_ov = raw_ov
                    ov_err = str(exc)
            clip = {
                "tag": t,
                "id": elem_id or None,
                "src": attr_map.get("src", ""),
                "at": attr_map.get("at", ""),
                "overrides_raw": raw_ov,
                "overrides": parsed_ov,
                "overrides_error": ov_err,
                "attrs": attr_map,
                "track_index": len(self.tracks) if self._cur_track is not None else -1,
            }
            if self._cur_track is not None:
                self._cur_track["clips"].append(clip)
            self.all_clips.append(clip)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "section" and self._cur_track is not None:
            self.tracks.append(self._cur_track)
            self._cur_track = None


def _read_html_input(html_or_path: str | os.PathLike[str]) -> str:
    if isinstance(html_or_path, os.PathLike):
        return Path(html_or_path).read_text(encoding="utf-8")
    s = str(html_or_path)
    if "\n" not in s and "<" not in s and len(s) < 512:
        p = Path(s)
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return s


def _extract_override_selector_ids(overrides_val: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(overrides_val, list):
        for item in overrides_val:
            if isinstance(item, dict):
                sel = str(item.get("at") or "")
                for m in re.finditer(r"#([A-Za-z_][A-Za-z0-9_-]*)", sel):
                    out.add(m.group(1))
    return out


def verify_overrides_preserved(
    before_html: str | os.PathLike[str],
    after_html: str | os.PathLike[str],
    *,
    before_pages: Mapping[str, str | os.PathLike[str]] | None = None,
    after_pages: Mapping[str, str | os.PathLike[str]] | None = None,
    strict: bool = False,
) -> QCResult:
    """Verify Studio `overrides`, locked `<section locked>` tracks, and DOM element `id`s are intact."""
    before_txt = _read_html_input(before_html)
    after_txt = _read_html_input(after_html)

    p_before = _FilmAndDomParser()
    p_before.feed(before_txt)
    p_after = _FilmAndDomParser()
    p_after.feed(after_txt)

    errors: list[str] = []

    # 1. DOM element ID preservation on main document (covers both film.html clip IDs and page element IDs)
    after_id_set = set(p_after.dom_ids)
    missing_dom_ids = [eid for eid in p_before.dom_ids if eid not in after_id_set]
    if missing_dom_ids:
        errors.append(f"删除或改名了已有 DOM 元素 id: {missing_dom_ids}")

    # 2. Locked <section locked> tracks must remain unchanged
    locked_before = [t for t in p_before.tracks if t["locked"]]
    locked_after = [t for t in p_after.tracks if t["locked"]]
    if len(locked_after) < len(locked_before):
        errors.append(f"锁定轨道数量减少: before={len(locked_before)}, after={len(locked_after)}")
    else:
        for idx, lb in enumerate(locked_before):
            tb_id = lb["attrs"].get("id")
            if tb_id:
                matches = [t for t in locked_after if t["attrs"].get("id") == tb_id]
                la = matches[0] if matches else None
            else:
                la = locked_after[idx] if idx < len(locked_after) else None
            if la is None:
                errors.append(f"锁定轨道丢失: id={tb_id or idx}")
                continue
            sig_b = [(c["tag"], c["id"], c["src"], c["at"], c["overrides"]) for c in lb["clips"]]
            sig_a = [(c["tag"], c["id"], c["src"], c["at"], c["overrides"]) for c in la["clips"]]
            if sig_b != sig_a:
                errors.append(f"锁定轨道内容被修改: track={tb_id or idx}")

    # 3. Every clip's `overrides` in before must be preserved identically in after
    after_by_id = {c["id"]: c for c in p_after.all_clips if c["id"]}
    preserved_overrides = 0
    referenced_page_ids: dict[str, set[str]] = {}

    for idx, cb in enumerate(p_before.all_clips):
        if cb["overrides_raw"] is None:
            continue
        ca: dict[str, Any] | None = None
        if cb["id"]:
            ca = after_by_id.get(cb["id"])
        else:
            same_src = [c for c in p_after.all_clips if c["src"] == cb["src"] and c["tag"] == cb["tag"]]
            ca = same_src[0] if len(same_src) == 1 else (p_after.all_clips[idx] if idx < len(p_after.all_clips) else None)
        if ca is None:
            errors.append(f"带有 Studio overrides 的片段被移除: id={cb['id']}, src={cb['src']}")
            continue
        if ca["overrides"] != cb["overrides"]:
            errors.append(
                f"片段 Studio overrides 被篡改: id={cb['id'] or cb['src']} "
                f"(before={cb['overrides']!r}, after={ca['overrides']!r})"
            )
        else:
            preserved_overrides += 1
        src_clean = cb["src"].split("#", 1)[0]
        if src_clean:
            referenced_page_ids.setdefault(src_clean, set()).update(_extract_override_selector_ids(cb["overrides"]))

    # 4. Verify child clip HTML pages preserve existing DOM IDs and selector targets
    if before_pages or after_pages:
        b_map = dict(before_pages or {})
        a_map = dict(after_pages or {})
        for page_name in sorted(set(b_map) | set(a_map) | set(referenced_page_ids)):
            if page_name in b_map and page_name in a_map:
                pb = _FilmAndDomParser()
                pb.feed(_read_html_input(b_map[page_name]))
                pa = _FilmAndDomParser()
                pa.feed(_read_html_input(a_map[page_name]))
                pa_ids = set(pa.dom_ids)
                lost = [eid for eid in pb.dom_ids if eid not in pa_ids]
                if lost:
                    errors.append(f"页面 {page_name} 丢失已有 DOM id: {lost}")
                need = referenced_page_ids.get(page_name, set())
                missing_sel = sorted(need - pa_ids)
                if missing_sel:
                    errors.append(f"页面 {page_name} 丢失 overrides 引用的选择器 id: {missing_sel}")
            elif page_name in a_map and page_name in referenced_page_ids:
                pa = _FilmAndDomParser()
                pa.feed(_read_html_input(a_map[page_name]))
                missing_sel = sorted(referenced_page_ids[page_name] - set(pa.dom_ids))
                if missing_sel:
                    errors.append(f"页面 {page_name} 丢失 overrides 引用的选择器 id: {missing_sel}")

    ok = len(errors) == 0
    if strict and not ok:
        raise ValueError("; ".join(errors))
    return QCResult(
        ok=ok,
        errors=errors,
        preserved_dom_ids=len(p_before.dom_ids) - len(missing_dom_ids),
        locked_tracks_count=len(locked_before),
        preserved_overrides_count=preserved_overrides,
    )


# ---------------------------------------------------------------------------
# 4. Section 8.10 Transparent Layer QC & Premult Halo Detector
# ---------------------------------------------------------------------------

def _probe_video(mov_path: Path, root: Path = DEFAULT_ROOT) -> dict[str, Any]:
    ffprobe_exe = _resolve_media_tool("ffprobe", root)
    out = sp.check_output(
        [
            str(ffprobe_exe),
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(mov_path),
        ],
        env=build_openfilm_env(root),
        creationflags=job_proc.CREATE_NO_WINDOW,
    )
    return json.loads(out.decode("utf-8", errors="replace"))


def _decode_rgba16_frames(mov_path: Path, width: int, height: int, root: Path = DEFAULT_ROOT) -> np.ndarray:
    """Decode transparent layer to float32 RGBA in [0, 1] (`shape = (N, H, W, 4)`)."""
    ffmpeg_exe = _resolve_media_tool("ffmpeg", root)
    cmd = [
        str(ffmpeg_exe),
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(mov_path),
        "-vf",
        "scale=in_color_matrix=bt709:in_range=tv,format=gbrap16le",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gbrap16le",
        "pipe:1",
    ]
    raw = sp.check_output(cmd, env=build_openfilm_env(root), creationflags=job_proc.CREATE_NO_WINDOW)
    # FFmpeg gbrap16le planar order is G, B, R, A
    planes = np.frombuffer(raw, dtype="<u2").reshape(-1, 4, height, width).astype(np.float32) / 65535.0
    rgba = np.stack([planes[:, 2], planes[:, 0], planes[:, 1], planes[:, 3]], axis=-1)
    return rgba


def detect_premult_halo(
    rgba_frames: np.ndarray,
    *,
    base_rgb: np.ndarray | None = None,
    composite_rgb: np.ndarray | None = None,
) -> dict[str, Any]:
    """Detect dark edge halo caused by premultiplied alpha overlaid/tagged as straight alpha.

    Checks both:
    1) Direct composite error when `(base_rgb, composite_rgb)` are provided (`max_halo_dip_10bit`);
    2) Intrinsic layer edge test: around bright opaque cores (`alpha >= 0.90`, `luma >= 0.35`), inspects
       semi-transparent anti-aliased/blurred border pixels (`0.18 <= alpha <= 0.78`). When a premultiplied
       layer (or OpenFilm 0.2.7 `--blur` bug) is stored as straight, `RGB_edge ≈ alpha * RGB_core`:
       overlaying as straight on a matching bright background produces a dark halo dip `alpha*(1-alpha)*RGB_core`
       (up to 64/255), while dividing `RGB_edge / alpha` recovers `RGB_core` (distinguishing accidental
       premultiply halo from intentional black outlines/drop-shadows where `RGB_edge / alpha ≈ 0`).
    """
    frames = rgba_frames[None, ...] if rgba_frames.ndim == 3 else rgba_frames
    worst_dip_255 = 0.0
    halo_frames: list[int] = []

    if base_rgb is not None and composite_rgb is not None:
        b = base_rgb.astype(np.float32)
        c = composite_rgb.astype(np.float32)
        if b.max() > 1.5 or c.max() > 1.5:
            b = b / 255.0
            c = c / 255.0
        fg = frames[0, ..., :3]
        al = frames[0, ..., 3:4]
        # True unpremultiplied foreground if fg was premultiplied
        fg_unpre = np.where(al > 1e-3, np.clip(fg / np.maximum(al, 1e-3), 0.0, 1.0), 0.0)
        truth_if_premult = fg + (1.0 - al) * b
        truth_if_straight = al * fg + (1.0 - al) * b
        edge_mask = (al[..., 0] >= 0.15) & (al[..., 0] <= 0.85) & (fg_unpre.max(axis=-1) >= 0.35)
        if np.any(edge_mask):
            # Case A: layer was premultiplied, composite overlaid it as straight -> c ≈ al*fg + (1-al)*b < fg + (1-al)*b
            dip_vs_premult_truth = float(np.percentile((truth_if_premult - c)[edge_mask], 95)) * 255.0
            # Case B: composite overlaid straight layer with double-alpha or darker than both base and core
            min_ref = np.minimum(fg, b)
            dip_below_both = float(np.percentile(np.maximum(0.0, min_ref - c)[edge_mask], 95)) * 255.0
            comp_dip = max(0.0, dip_below_both)
            if comp_dip > 8.0 or (
                dip_vs_premult_truth > 12.0
                and float(np.mean(np.abs(c - truth_if_straight)[edge_mask])) < 0.02
                and float(np.max(fg[..., :3] - al)) <= 2.5 / 255.0
            ):
                return {
                    "halo_detected": True,
                    "mode": "composite_check",
                    "worst_halo_dip_255": round(max(comp_dip, dip_vs_premult_truth), 2),
                    "halo_frames": [0],
                }

    # Rectangular dilation uses OpenCV O(1)-per-pixel van Herk algorithm; 91x91 spans 45 px motion-blur / glow ramps
    kernel = np.ones((91, 91), dtype=np.uint8)
    for idx in range(len(frames)):
        fr = frames[idx]
        rgb = fr[..., :3]
        al = fr[..., 3]
        if float(al.max()) <= 0.25:
            continue
        peak_c = rgb.max(axis=-1)
        core = (al >= 0.85) & (peak_c >= 0.35)
        if int(core.sum()) < 4:
            continue

        # Propagate nearby bright core peak channel across adjacent anti-aliased / motion-blurred / glow ramp
        dilated_core_peak = cv2.dilate((peak_c * core.astype(np.float32)), kernel)
        edge = (al >= 0.18) & (al <= 0.78) & (~core) & (dilated_core_peak >= 0.35)
        if int(edge.sum()) < 16:
            continue

        al_e = al[edge]
        c_e = peak_c[edge]
        ref_e = dilated_core_peak[edge]

        # Straight composite of edge over background of color `ref_e`:
        # straight truth = ref_e; actual straight overlay = al_e * c_e + (1 - al_e) * ref_e
        # Dark dip = ref_e - actual = al_e * (ref_e - c_e)
        dip_255 = al_e * (ref_e - c_e) * 255.0
        # Check whether unpremultiplying `c_e / al_e` recovers `ref_e` (true for premult-as-straight & 0.2.7 --blur,
        # false for intentional black stroke/shadow where `c_e / al_e` remains ~0)
        unpre_ratio = (c_e / np.maximum(al_e, 1e-3)) / np.maximum(ref_e, 1e-3)
        premult_like = (dip_255 >= 10.0) & (unpre_ratio >= 0.68) & (unpre_ratio <= 1.25)

        frac = float(premult_like.mean())
        p90_dip = float(np.percentile(dip_255[premult_like], 90)) if np.any(premult_like) else 0.0
        if frac >= 0.30 and p90_dip >= 12.0:
            worst_dip_255 = max(worst_dip_255, p90_dip)
            halo_frames.append(idx)

    return {
        "halo_detected": len(halo_frames) > 0,
        "mode": "intrinsic_edge_check",
        "worst_halo_dip_255": round(worst_dip_255, 2),
        "halo_frames": halo_frames,
    }


def _check_ttf_missing_glyphs(font_path: Path, text: str) -> list[str]:
    """Pure-Python TrueType/OpenType cmap Format 4 & 12 glyph coverage scanner."""
    data = font_path.read_bytes()
    if len(data) < 12:
        raise ValueError(f"无效字体文件: {font_path}")
    _, num_tables = struct.unpack_from(">IH", data, 0)
    cmap_off = None
    for i in range(num_tables):
        tag, _, off, _ = struct.unpack_from(">4sIII", data, 12 + i * 16)
        if tag == b"cmap":
            cmap_off = off
            break
    if cmap_off is None:
        raise ValueError(f"字体缺少 cmap 表: {font_path}")

    _, num_sub = struct.unpack_from(">HH", data, cmap_off)
    covered: set[int] = set()
    needed = {ord(ch) for ch in text if not ch.isspace()}
    if not needed:
        return []

    for i in range(num_sub):
        _, _, rel_off = struct.unpack_from(">HHI", data, cmap_off + 4 + i * 8)
        sub_off = cmap_off + rel_off
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt == 4:
            seg_count_x2 = struct.unpack_from(">H", data, sub_off + 6)[0]
            seg_count = seg_count_x2 // 2
            end_off = sub_off + 14
            start_off = end_off + seg_count_x2 + 2
            delta_off = start_off + seg_count_x2
            range_off = delta_off + seg_count_x2
            for s in range(seg_count):
                end_c = struct.unpack_from(">H", data, end_off + 2 * s)[0]
                start_c = struct.unpack_from(">H", data, start_off + 2 * s)[0]
                id_delta = struct.unpack_from(">h", data, delta_off + 2 * s)[0]
                id_range_off = struct.unpack_from(">H", data, range_off + 2 * s)[0]
                for cp in list(needed):
                    if cp <= 0xFFFF and start_c <= cp <= end_c:
                        if id_range_off == 0:
                            gid = (cp + id_delta) & 0xFFFF
                        else:
                            g_addr = range_off + 2 * s + id_range_off + 2 * (cp - start_c)
                            gid = struct.unpack_from(">H", data, g_addr)[0]
                            if gid != 0:
                                gid = (gid + id_delta) & 0xFFFF
                        if gid != 0:
                            covered.add(cp)
        elif fmt == 12:
            num_groups = struct.unpack_from(">I", data, sub_off + 12)[0]
            grp_off = sub_off + 16
            for g in range(num_groups):
                start_c, end_c, start_gid = struct.unpack_from(">III", data, grp_off + 12 * g)
                for cp in list(needed):
                    if start_c <= cp <= end_c and (start_gid + (cp - start_c)) != 0:
                        covered.add(cp)

    return sorted(chr(cp) for cp in (needed - covered))


def _extract_face_boxes_per_frame(
    face_track_data: Any,
    total_frames: int,
    width: int,
    height: int,
    fps: float = 24.0,
) -> dict[int, list[tuple[int, int, int, int]]]:
    """Parse face boxes from F.6 `track.json` (`planes` `face_*`) or direct frame-box lists."""
    per_frame: dict[int, list[tuple[int, int, int, int]]] = {}
    if isinstance(face_track_data, dict) and "track" in face_track_data and isinstance(face_track_data["track"], dict):
        face_track_data = face_track_data["track"]

    def _norm_or_px_box(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        if max(abs(x0), abs(y0), abs(x1), abs(y1)) <= 1.5:
            px0, py0 = int(round(x0 * width)), int(round(y0 * height))
            px1, py1 = int(round(x1 * width)), int(round(y1 * height))
        else:
            px0, py0, px1, py1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        return (
            max(0, min(width, min(px0, px1))),
            max(0, min(height, min(py0, py1))),
            max(0, min(width, max(px0, px1))),
            max(0, min(height, max(py0, py1))),
        )

    if isinstance(face_track_data, dict):
        # 1. Appendix F.6 `planes` (`face_bbox`, `face_envelope`, etc.)
        planes = face_track_data.get("planes")
        if isinstance(planes, list):
            for pl in planes:
                pid = str(pl.get("id", "")).lower()
                if "face" not in pid and len(planes) > 1:
                    continue
                keys = pl.get("keys") or []
                if pid == "face_envelope" and len(keys) == 1 and isinstance(keys[0].get("xy"), list):
                    xs = [pt[0] for pt in keys[0]["xy"]]
                    ys = [pt[1] for pt in keys[0]["xy"]]
                    box = _norm_or_px_box(min(xs), min(ys), max(xs), max(ys))
                    for f in range(total_frames):
                        per_frame.setdefault(f, []).append(box)
                else:
                    for k in keys:
                        if float(k.get("conf", 1.0)) < 0.25:
                            continue
                        xy = k.get("xy")
                        if isinstance(xy, list) and len(xy) == 4:
                            xs = [pt[0] for pt in xy]
                            ys = [pt[1] for pt in xy]
                            fr = int(round(float(k.get("t", 0.0)) * fps))
                            if 0 <= fr < total_frames:
                                per_frame.setdefault(fr, []).append(_norm_or_px_box(min(xs), min(ys), max(xs), max(ys)))

        # 2. Explicit `boxes` or `frames` list/dict
        boxes = face_track_data.get("boxes") or face_track_data.get("face_boxes") or face_track_data.get("frames")
        if isinstance(boxes, list):
            for idx, entry in enumerate(boxes):
                if isinstance(entry, (list, tuple)) and len(entry) == 4:
                    if idx < total_frames:
                        per_frame.setdefault(idx, []).append(_norm_or_px_box(*[float(v) for v in entry]))
                elif isinstance(entry, dict):
                    fr = int(entry.get("frame", round(float(entry.get("t", idx / fps)) * fps)))
                    b = entry.get("bbox") or entry.get("box")
                    if isinstance(b, (list, tuple)) and len(b) == 4 and 0 <= fr < total_frames:
                        per_frame.setdefault(fr, []).append(_norm_or_px_box(*[float(v) for v in b]))
    elif isinstance(face_track_data, list):
        for idx, entry in enumerate(face_track_data):
            if isinstance(entry, (list, tuple)) and len(entry) == 4 and idx < total_frames:
                per_frame.setdefault(idx, []).append(_norm_or_px_box(*[float(v) for v in entry]))

    return per_frame


def check_render_determinism(
    mov_a: str | os.PathLike[str],
    mov_b: str | os.PathLike[str],
    *,
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> QCResult:
    """Verify Section 8.10 #1: rendering the same page twice produces pixel-identical RGBA frames."""
    root_path = Path(root).resolve()
    pa, pb = Path(mov_a).resolve(), Path(mov_b).resolve()
    ia = _probe_video(pa, root_path)["streams"][0]
    ib = _probe_video(pb, root_path)["streams"][0]
    wa, ha = int(ia["width"]), int(ia["height"])
    wb, hb = int(ib["width"]), int(ib["height"])
    if (wa, ha) != (wb, hb):
        return QCResult(ok=False, errors=[f"画幅不一致: {(wa, ha)} vs {(wb, hb)}"], max_diff_255=255.0)
    fa = _decode_rgba16_frames(pa, wa, ha, root_path)
    fb = _decode_rgba16_frames(pb, wb, hb, root_path)
    if fa.shape != fb.shape:
        return QCResult(ok=False, errors=[f"帧数不一致: {len(fa)} vs {len(fb)}"], max_diff_255=255.0)
    max_diff_255 = float(np.abs(fa - fb).max() * 255.0) if fa.size else 0.0
    ok = max_diff_255 == 0.0
    return QCResult(
        ok=ok,
        frames=int(len(fa)),
        max_diff_255=round(max_diff_255, 6),
        errors=[] if ok else [f"两次渲染存在像素差异: max_diff={max_diff_255:.4f}/255"],
    )


LANGS = ("ko", "zh", "en")


def words_of(lyrics: Path, out_frame: int, frames: int, langs: Sequence[str]) -> str:
    """A fingerprint of the words, with their times, that belong into a layer at this place of the song; '' when the file is gone."""
    try:
        cues, errors = _layer_cues(json.loads(lyrics.read_text("utf-8-sig")), out_frame, frames, 24.0, langs)
    except (OSError, ValueError):
        return ""
    return hashlib.sha256(json.dumps([[c["start"], c["until"], c["words"]] for c in cues] + errors, ensure_ascii=False).encode("utf-8")).hexdigest()


def _layer_cues(lyrics: Any, out_frame: int, frames: int, fps: float, langs: Sequence[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """The lyric lines this layer has to show, with `from`, `until` (frames of the layer) and `words`, and what is wrong.

    There is one lyric file, the one the subtitles are made from: times count in the song, words stand in ko/zh/en or in
    `text`. A check that found nothing to check has not passed, so a file without a line for this layer is an error."""
    rows = lyrics if isinstance(lyrics, list) else lyrics.get("cues") if isinstance(lyrics, dict) else None
    if not isinstance(rows, list) or not rows:
        return [], ["歌词文件里没有 cues 这一栏，或者一句也没有，等于没查"]
    cues, errors = [], []
    for n, row in enumerate(rows, 1):
        start, until = (
            row[f"{key}_frame"] / fps if f"{key}_frame" in row else row.get(key, row.get(f"{key}_s")) for key in ("start", "end")
        )
        if start is None or until is None:
            errors.append(f"歌词第 {n} 句没写从几秒到几秒")
            continue
        first = round(float(start) * fps) - out_frame
        last = max(first + 1, round(float(until) * fps) - out_frame)
        # A line at the edge belongs to the layer that holds most of it: neighbours meet within a frame or two.
        if 2 * (min(last, frames) - max(first, 0)) < last - first:
            continue
        said = " ".join(str(row[k]).strip() for k in ("text", *langs) if str(row.get(k) or "").strip())
        if not said and not row.get("decorative"):
            errors.append(f"歌词第 {n} 句在这一层里，可是没写词")
        cues.append({**row, "start": float(start), "from": first, "until": last, "words": said})
    if not cues:
        errors.append(f"这一层从歌的第 {out_frame} 帧起，共 {frames} 帧，歌词文件里没有一句落在里面。看看 --out-frame 写对没有")
    return cues, errors


ONSET_FRAMES = 2  # the word may land this far off the voice, and the first frame of a fade is still empty
UNREAD = "未检查：brand.json 的 fonts 里没有一种字体写了 font_file，缺字没法查，这一层不算查过"


def qc_layer(
    mov_path: str | os.PathLike[str],
    expected_frames: int,
    *,
    out_frame: int = 0,
    langs: Sequence[str] = LANGS,
    lyrics_json: str | os.PathLike[str] | Mapping[str, Any] | None = None,
    words: str | None = None,
    face_track_json: str | os.PathLike[str] | Mapping[str, Any] | Sequence[Any] | None = None,
    brand_json: str | os.PathLike[str] | Mapping[str, Any] | None = None,
    base_frame: np.ndarray | None = None,
    composite_frame: np.ndarray | None = None,
    project: str | os.PathLike[str] | None = None,
    shot: str = "GRAPHICS",
    root: str | os.PathLike[str] = DEFAULT_ROOT,
) -> QCResult:
    """Run Section 8.10 transparent graphics layer acceptance checks."""
    root_path = Path(root).resolve()
    lmv_proj_dir = (
        _resolve_safe_project_dir(project, root=root_path)
        if (project is not None and str(project).strip())
        else None
    )
    p = Path(mov_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"图形层文件不存在: {p}")

    probe = _probe_video(p, root_path)
    streams = probe.get("streams") or []
    errors: list[str] = []
    if len(streams) != 1:
        errors.append(f"透明图形层必须有且仅有 1 条视频流，实测 {len(streams)} 条")
        return QCResult(ok=False, errors=errors)

    st = streams[0]
    width, height = int(st["width"]), int(st["height"])
    fps_parts = str(st.get("avg_frame_rate", "24/1")).split("/")
    fps = float(fps_parts[0]) / float(fps_parts[1]) if len(fps_parts) == 2 and float(fps_parts[1]) != 0 else 24.0

    # 1. Mandatory BT.709 color tags check (Section 10.2 #2: refuse untagged layers!)
    c_prim = str(st.get("color_primaries") or "").lower()
    c_trc = str(st.get("color_transfer") or "").lower()
    c_space = str(st.get("color_space") or "").lower()
    c_range = str(st.get("color_range") or "").lower()
    bt709_ok = (
        c_prim == "bt709"
        and c_trc == "bt709"
        and c_space == "bt709"
        and c_range in ("tv", "limited", "pc", "full")
    )
    if not bt709_ok:
        errors.append(
            f"E_UNTAGGED_LAYER: 透明图形层缺少完整 BT.709 色彩标签 "
            f"(primaries={c_prim!r}, trc={c_trc!r}, space={c_space!r}, range={c_range!r})"
        )

    rgba = _decode_rgba16_frames(p, width, height, root_path)
    actual_frames = int(len(rgba))

    # 2. Exact frame count check
    frame_count_ok = actual_frames == int(expected_frames)
    if not frame_count_ok:
        errors.append(f"帧数不等于预期: expected={expected_frames}, actual={actual_frames}")

    # Load optional JSON configs
    def _load_opt(val: Any) -> Any:
        if val is None:
            return None
        if isinstance(val, (str, os.PathLike)):
            return json.loads(Path(val).read_text(encoding="utf-8-sig"))
        return val

    lyrics_data = _load_opt(lyrics_json)
    brand_data = _load_opt(brand_json)
    face_data = _load_opt(face_track_json)

    alpha_per_frame = rgba[..., 3].max(axis=(1, 2)) if actual_frames > 0 else np.zeros((0,), dtype=np.float32)
    visible_thresh = 2.0 / 255.0 + 1e-4

    # 3. Tail frame max alpha <= 2/255 check
    tail_max_alpha = float(alpha_per_frame[-1]) if actual_frames > 0 else 0.0
    tail_max_alpha_255 = round(tail_max_alpha * 255.0, 4)
    tail_alpha_ok = tail_max_alpha <= visible_thresh
    if not tail_alpha_ok:
        errors.append(f"结尾帧 alpha 未归零 (需 <= 2/255): 实测 {tail_max_alpha_255:.2f}/255")

    # 4. Unexpected blank frames & cue cutoff / onset checks
    unexpected_blank_frames: list[int] = []
    lingering_frames_after_exit: list[int] = []
    word_onset_offsets_frames: list[dict[str, Any]] = []
    missing_glyphs: list[str] = []

    decorative_frames: set[int] = set()
    glyphs_checked = False
    if lyrics_data is not None:
        cues, lyric_errors = _layer_cues(lyrics_data, out_frame, int(expected_frames), fps, langs)
        errors.extend(lyric_errors)
        expected_active: set[int] = set()
        expected_hide_check: set[int] = set()
        # `end` in the lyric file is where the singing ends. The words may stand a moment longer and then take their time to go (manual 09, rule 5.3).
        rules = (brand_data.get("typography") or {}) if isinstance(brand_data, dict) else {}
        leave = math.ceil((float(rules.get("post_syllable_hold_max_s", 0.25)) + max(rules.get("exit_duration_s") or [0.3])) * fps)
        all_starts = sorted({c["from"] for c in cues})

        for c in cues:
            f0, f1 = c["from"], c["until"]
            for f in range(max(0, min(f0 + ONSET_FRAMES, f1 - 1)), min(actual_frames, f1)):
                expected_active.add(f)
            if c.get("decorative"):
                decorative_frames.update(range(max(0, f0), min(actual_frames, f1)))
            gone = min([f1 + leave, *(s for s in all_starts if s > f0)])
            if gone in all_starts and gone - f1 >= math.ceil(0.4 * fps):  # with that much room between two lines the first is gone before the next comes
                gone -= 1
            if 0 <= gone < actual_frames:
                expected_hide_check.add(gone)

            if "vocal_onset_s" in c:
                diff_f = abs(c["start"] - float(c["vocal_onset_s"])) * fps
                word_onset_offsets_frames.append({"id": c.get("id"), "offset_frames": round(diff_f, 3)})
                if diff_f > 2.0 + 1e-6:
                    errors.append(f"词落位与人声起点偏差超过 2 帧: cue={c.get('id')}, diff={diff_f:.2f}f")

        for f in sorted(expected_active):
            if alpha_per_frame[f] <= visible_thresh:
                unexpected_blank_frames.append(f)
        for f in sorted(expected_hide_check):
            if f not in expected_active and f not in all_starts and alpha_per_frame[f] > visible_thresh:
                lingering_frames_after_exit.append(f)

        wanted = "".join(c["words"] for c in cues)
    else:
        wanted = words or ""
    if wanted.strip():
        fonts = (brand_data.get("fonts") or {}).values() if isinstance(brand_data, dict) else ()
        named = [root_path / f["font_file"] for f in fonts if f.get("font_file")]  # joining keeps an absolute path as it is
        if isinstance(lyrics_data, dict) and lyrics_data.get("font_path"):
            named = [root_path / lyrics_data["font_path"]]
        absent = [str(p) for p in named if not p.is_file()]
        if absent:
            errors.append(f"字体文件不在，缺字没法查：{absent}")
        elif named:
            glyphs_checked = True
            missing_glyphs = sorted(set(wanted))
            for font in named:  # a character is missing when none of the fonts has it
                missing_glyphs = _check_ttf_missing_glyphs(font, "".join(missing_glyphs))
            if missing_glyphs:
                errors.append(f"字体缺字 ({len(missing_glyphs)} 个): {missing_glyphs}")
    if lyrics_data is None:
        # Without a lyric file: detect empty layer or multi-worker frame dropouts (<6 blank frames between active spans)
        vis_indices = [i for i in range(actual_frames) if alpha_per_frame[i] > visible_thresh]
        if actual_frames > 1 and not vis_indices:
            unexpected_blank_frames = list(range(max(1, actual_frames - 1)))
        elif len(vis_indices) >= 2:
            for a_idx, b_idx in zip(vis_indices, vis_indices[1:]):
                gap = b_idx - a_idx - 1
                if 1 <= gap < 6:
                    unexpected_blank_frames.extend(range(a_idx + 1, b_idx))

    if unexpected_blank_frames:
        errors.append(f"发现异常空白漏帧 ({len(unexpected_blank_frames)} 帧): {unexpected_blank_frames[:12]}")
    if lingering_frames_after_exit:
        errors.append(f"唱完该退场了，字还残留在画面上: {lingering_frames_after_exit[:12]}（尾音后最多留 0.25 秒，再用 0.3 秒退完，下一句出来以前要走干净）")

    # 5. Safe-zone & face-box avoidance checks
    is_vertical = height > width
    safe_cfg = (
        ((brand_data or {}).get("safe_zones") or {}).get("vertical_9x16" if is_vertical else "horizontal_16x9")
        if isinstance(brand_data, dict)
        else None
    )
    if not isinstance(safe_cfg, dict):
        safe_cfg = (
            {"top": 0.10, "bottom": 0.20, "left": 0.06, "right": 0.12}
            if is_vertical
            else {"top": 0.06, "bottom": 0.08, "left": 0.06, "right": 0.06}
        )
    sx0 = int(math.floor(float(safe_cfg["left"]) * width))
    sx1 = int(math.ceil((1.0 - float(safe_cfg["right"])) * width))
    sy0 = int(math.floor(float(safe_cfg["top"]) * height))
    sy1 = int(math.ceil((1.0 - float(safe_cfg["bottom"])) * height))

    face_boxes = (
        _extract_face_boxes_per_frame(face_data, actual_frames, width, height, fps=fps)
        if face_data is not None
        else {}
    )

    safe_zone_violation_frames: list[int] = []
    face_overlap_frames: list[int] = []
    for f in range(actual_frames):
        if alpha_per_frame[f] <= visible_thresh:
            continue
        vis_mask = rgba[f, ..., 3] > visible_thresh
        if f not in decorative_frames:
            ys, xs = np.nonzero(vis_mask)
            if ys.size > 0:
                if int(xs.min()) < sx0 or int(xs.max()) >= sx1 or int(ys.min()) < sy0 or int(ys.max()) >= sy1:
                    safe_zone_violation_frames.append(f)
        if f in face_boxes:
            for (fx0, fy0, fx1, fy1) in face_boxes[f]:
                if fx1 > fx0 and fy1 > fy0 and bool(np.any(vis_mask[fy0:fy1, fx0:fx1])):
                    face_overlap_frames.append(f)
                    break

    if safe_zone_violation_frames:
        errors.append(f"可读歌词超出安全区 ({len(safe_zone_violation_frames)} 帧): {safe_zone_violation_frames[:12]}")
    if face_overlap_frames:
        errors.append(f"歌词图形压脸 ({len(face_overlap_frames)} 帧): {face_overlap_frames[:12]}")

    # 6. Straight vs premultiplied halo detector
    halo_report = detect_premult_halo(rgba, base_rgb=base_frame, composite_rgb=composite_frame)
    if halo_report["halo_detected"]:
        errors.append(
            f"E_PREMULT_HALO: 检测到预乘透明当直通叠加导致的黑边暗晕 "
            f"(worst_dip={halo_report['worst_halo_dip_255']}/255, frames={halo_report['halo_frames'][:10]})"
        )

    ok = len(errors) == 0
    glyphs = "查过" if glyphs_checked else UNREAD if wanted.strip() else "未检查：没告诉我层上写了什么字。有字就加 --lyrics 或者 --words"
    verdict = "失败" if not ok else "未检查" if wanted.strip() and not glyphs_checked else "通过"
    recorded_vs = False
    mov_sha: str | None = None
    if lmv_proj_dir is not None and state_db is not None and state_db._db_exists(lmv_proj_dir):
        mov_sha = state_db.sha256_file(p)
        proj_tier = _project_db_tier(lmv_proj_dir)
        if state_db.get_artifact(lmv_proj_dir, mov_sha) is None:
            state_db.register_artifact(
                lmv_proj_dir,
                path=p,
                kind="graphics_mov",
                sha256=mov_sha,
                is_trial=False,
                license_tier=proj_tier,
                # Only what --render made is known to be clean; a file merely brought here to be checked keeps an unknown origin.
                metadata={"tool": "mg.py --qc", "bt709_tags_ok": bt709_ok, "release_ok": "待核", "role": "production", "unknown_lineage": True},
                recorded_by="mg.py",
            )
        shot_id = str(shot or "GRAPHICS").strip() or "GRAPHICS"
        ver_id = p.stem or "v1"
        state_db.record_version_state(
            lmv_proj_dir,
            shot=shot_id,
            version=ver_id,
            file_sha256=mov_sha,
            file_path=p,
            execution="成功" if ok else "失败",
            hard_checks={"graphics": verdict},
            recorded_by="mg.py",
        )
        if state_db.has_table(lmv_proj_dir, "policy"):  # what the verdict was given for: other words, or another place, and it counts for nothing
            named = Path(lyrics_json).resolve() if isinstance(lyrics_json, (str, os.PathLike)) else None
            import film as fm
            fm.note(lmv_proj_dir, "lettering", {"sha256": mov_sha, "lyrics": str(named or ""), "out_frame": out_frame, "frames": int(expected_frames), "langs": list(langs),
                                                "words": words_of(named, out_frame, int(expected_frames), langs) if named else "", "verdict": verdict, "glyphs": glyphs})
        recorded_vs = True

    return QCResult(
        ok=ok,
        mov_path=str(p),
        **({"sha256": mov_sha} if mov_sha else {}),
        recorded_in_state_db=recorded_vs,
        width=width,
        height=height,
        fps=round(fps, 4),
        expected_frames=int(expected_frames),
        actual_frames=actual_frames,
        frame_count_ok=frame_count_ok,
        bt709_tags_ok=bt709_ok,
        color_tags={"primaries": c_prim, "trc": c_trc, "space": c_space, "range": c_range},
        unexpected_blank_frames=unexpected_blank_frames,
        lingering_frames_after_exit=lingering_frames_after_exit,
        tail_max_alpha_255=tail_max_alpha_255,
        tail_alpha_ok=tail_alpha_ok,
        safe_zone_ok=len(safe_zone_violation_frames) == 0,
        safe_zone_violation_frames=safe_zone_violation_frames,
        face_avoidance_ok=len(face_overlap_frames) == 0,
        face_overlap_frames=face_overlap_frames,
        missing_glyphs=missing_glyphs,
        missing_glyphs_check=glyphs,
        word_onset_offsets=word_onset_offsets_frames,
        halo_check=halo_report,
        human_art_watched="未看",
        errors=errors,
    )


# ---------------------------------------------------------------------------
# 5. After Effects Authenticode Signature Gate (Section 8.4)
# ---------------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", w.DWORD),
        ("Data2", w.WORD),
        ("Data3", w.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WINTRUST_FILE_INFO(ctypes.Structure):
    _fields_ = [
        ("cbStruct", w.DWORD),
        ("pcwszFilePath", w.LPCWSTR),
        ("hFile", w.HANDLE),
        ("pgKnownSubject", ctypes.POINTER(_GUID)),
    ]


class _WINTRUST_DATA(ctypes.Structure):
    _fields_ = [
        ("cbStruct", w.DWORD),
        ("pPolicyCallbackData", w.LPVOID),
        ("pSIPClientData", w.LPVOID),
        ("dwUIChoice", w.DWORD),
        ("fdwRevocationChecks", w.DWORD),
        ("dwUnionChoice", w.DWORD),
        ("pFile", ctypes.POINTER(_WINTRUST_FILE_INFO)),
        ("dwStateAction", w.DWORD),
        ("hWVTStateData", w.HANDLE),
        ("pwszURLReference", w.LPCWSTR),
        ("dwProvFlags", w.DWORD),
        ("dwUIContext", w.DWORD),
        ("pSignatureSettings", w.LPVOID),
    ]


_WINTRUST_ACTION_GENERIC_VERIFY_V2 = _GUID(
    0x00AAC56B,
    0xCD44,
    0x11D0,
    (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
)


def _verify_authenticode_file(file_path: Path) -> int:
    """Return unsigned 32-bit WinVerifyTrust status (`0` == valid Authenticode signature)."""
    wintrust = ctypes.WinDLL("wintrust")
    wintrust.WinVerifyTrust.argtypes = [w.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(_WINTRUST_DATA)]
    wintrust.WinVerifyTrust.restype = w.LONG

    fi = _WINTRUST_FILE_INFO(ctypes.sizeof(_WINTRUST_FILE_INFO), str(file_path), None, None)
    wd = _WINTRUST_DATA()
    wd.cbStruct = ctypes.sizeof(_WINTRUST_DATA)
    wd.dwUIChoice = 2  # WTD_UI_NONE
    wd.fdwRevocationChecks = 0  # WTD_REVOKE_NONE
    wd.dwUnionChoice = 1  # WTD_CHOICE_FILE
    wd.pFile = ctypes.pointer(fi)
    wd.dwStateAction = 1  # WTD_STATEACTION_VERIFY
    wd.dwProvFlags = 0x00001000  # WTD_CACHE_ONLY_URL_RETRIEVAL (100% offline!)

    rc = wintrust.WinVerifyTrust(None, ctypes.byref(_WINTRUST_ACTION_GENERIC_VERIFY_V2), ctypes.byref(wd))
    try:
        wd.dwStateAction = 2  # WTD_STATEACTION_CLOSE
        wintrust.WinVerifyTrust(None, ctypes.byref(_WINTRUST_ACTION_GENERIC_VERIFY_V2), ctypes.byref(wd))
    except OSError:
        pass
    return int(rc) & 0xFFFFFFFF


def check_ae_signature(
    ae_dir: str | os.PathLike[str] = r"C:\Program Files\Adobe\Adobe After Effects 2027",
) -> QCResult:
    """Verify Authenticode digital signature of local After Effects `AfterFXLib.dll`.

    Returns `eligible=False` when missing or modified (such as local tampered AE 2027).
    """
    p = Path(ae_dir)
    candidates: list[Path] = []
    if p.is_file() and p.name.lower() == "afterfxlib.dll":
        support_dir = p.parent
    elif (p / "AfterFXLib.dll").is_file():
        support_dir = p
    elif (p / "Support Files" / "AfterFXLib.dll").is_file():
        support_dir = p / "Support Files"
    else:
        if p.is_dir():
            for child in sorted(p.iterdir(), reverse=True):
                if child.is_dir() and "after effects" in child.name.lower():
                    if (child / "Support Files" / "AfterFXLib.dll").is_file():
                        candidates.append(child / "Support Files")
        support_dir = candidates[0] if candidates else (p / "Support Files")

    dll_path = support_dir / "AfterFXLib.dll"
    if not dll_path.is_file():
        return QCResult(
            eligible=False,
            ok=False,
            ae_dir=str(p),
            support_dir=str(support_dir),
            reason=f"未找到 AfterFXLib.dll: {dll_path}",
        )

    file_statuses: dict[str, str] = {}
    all_valid = True
    for fname in ("AfterFXLib.dll", "AfterFX.exe", "aerender.exe"):
        fpath = support_dir / fname
        if fpath.is_file():
            code = _verify_authenticode_file(fpath)
            file_statuses[fname] = f"0x{code:08x}"
            if code != 0:
                all_valid = False
        elif fname == "AfterFXLib.dll":
            all_valid = False

    bak_present = (support_dir / "AfterFXLib.dll.bak").is_file()
    eligible = bool(all_valid)
    reason = (
        "所有主程序与 AfterFXLib.dll 原厂数字签名校验通过"
        if eligible
        else f"AfterFXLib.dll 数字签名校验未通过 ({file_statuses.get('AfterFXLib.dll')})"
        + ("，且旁存 .bak 备份，判定为被改版程序，按 8.4 硬规则严禁接入流程" if bak_present else "")
    )
    return QCResult(
        eligible=eligible,
        ok=eligible,
        ae_dir=str(p),
        support_dir=str(support_dir),
        afterfxlib_path=str(dll_path),
        statuses=file_statuses,
        tampered_backup_present=bak_present,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# 6. CLI Entry Point
# ---------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(DEFAULT_ROOT))
    os.environ["PIP_CACHE_DIR"] = str(DEFAULT_ROOT / "var" / "cache" / "pip")
    ap = argparse.ArgumentParser(description="LMV OpenFilm 动态图形包装器与 8.10 透明层验收")
    ap.add_argument("--render", type=Path, help="渲染指定的 OpenFilm 项目目录")
    ap.add_argument("--downsample-192", type=Path, help="将 192 fps 直通透明层按 A17 预乘半帧快门合成为 24 fps")
    ap.add_argument("--out", type=Path, help="输出 ProRes 4444 .mov 路径")
    ap.add_argument("--fps", type=int, default=24, help="目标帧率（默认 24）")
    ap.add_argument("--motion-blur", action="store_true", help="开启从整帧往后开半帧 (0.5) 的运动模糊")
    ap.add_argument("--use-bundled-browser", action="store_true", help="只读借用 OpenFilm 自带 Playwright 浏览器")
    ap.add_argument("--dry-run", action="store_true", help="仅打印隔离环境变量与渲染命令计划，不启动渲染")
    ap.add_argument("--qc", type=Path, help="对透明图形层 .mov 执行 8.10 验收检查")
    ap.add_argument("--expected-frames", type=int, help="--qc 预期精确总帧数")
    ap.add_argument("--lyrics", type=Path, help="歌词文件，和出字幕用同一份：projects\\片子\\plan\\song.json，时间按整首歌算")
    ap.add_argument("--words", help="不是歌词的字（歌名、标题）：层上写的是什么，查缺字用，要和 --brand 一起写")
    ap.add_argument("--out-frame", type=int, help="这一层从歌的第几帧开始，和 edit.json 里写的一样；给了 --lyrics 就必须写")
    ap.add_argument("--langs", default=",".join(LANGS), help="这一层上写了哪几种文字，用逗号隔开，查缺字用（默认 ko,zh,en）")
    ap.add_argument("--face-track", type=Path, help="可选 track.json 人脸避让路径")
    ap.add_argument("--brand", type=Path, help="可选 brand.json 安全区与字体配置路径")
    ap.add_argument("--project", type=str, default=None, help="片子的文件夹名；东西放在片子的文件夹里可以不写。渲出来的和查过的都登记在它名下")
    ap.add_argument("--shot", type=str, default="GRAPHICS", help="可选图层镜头/槽位编号（默认 GRAPHICS）")
    ap.add_argument("--determinism", nargs=2, type=Path, metavar=("MOV_A", "MOV_B"), help="比对两次渲染逐像素一致性")
    ap.add_argument("--verify-overrides", nargs=2, type=Path, metavar=("BEFORE_HTML", "AFTER_HTML"), help="校验 Studio overrides 与 DOM id 未被破坏")
    ap.add_argument("--check-ae", nargs="?", const=r"C:\Program Files\Adobe\Adobe After Effects 2027", help="检查本机 After Effects 数字签名合规性")
    ap.add_argument("--print-env", action="store_true", help="打印工作区隔离的 OpenFilm 环境变量 JSON")

    args = ap.parse_args(list(argv) if argv is not None else None)

    try:
        if args.project is not None and str(args.project).strip():
            _resolve_safe_project_dir(args.project, root=DEFAULT_ROOT)

        if args.print_env:
            env = build_openfilm_env(DEFAULT_ROOT)
            subset = {k: env[k] for k in (*OPENFILM_ISOLATED_KEYS, "OPENFILM_NO_BROWSER", "OPENFILM_NO_UPDATE_CHECK")}
            print(json.dumps(subset, ensure_ascii=False, indent=2))
            return 0

        if args.check_ae is not None:
            res = check_ae_signature(args.check_ae)
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.eligible else 2

        if args.verify_overrides:
            res = verify_overrides_preserved(args.verify_overrides[0], args.verify_overrides[1])
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        if args.determinism:
            res = check_render_determinism(args.determinism[0], args.determinism[1])
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            return 0 if res.ok else 2

        if args.downsample_192:
            if not args.out:
                raise ValueError("--downsample-192 需要同时指定 --out <mov>")
            import film as fm
            import reel
            film, source = reel.film_of(args.project, args.out), args.downsample_192.resolve()
            reel.keep_off([args.out], film)
            strict = state_db.is_strict(film)
            if strict:
                import flow
                flow.house_rules(film)
            made_of = reel.taken_in(film, {fm.sha(source): source})
            dst = downsample_192_to_24_half_shutter(source, args.out, fps=args.fps)
            if strict:
                flow.house_rules(film)  # he may have called a stop while it ran: then the layer is not filed
            reel.book(film, dst, "graphics_mov", "mg.py", parents=made_of, tool="mg.py --downsample-192")
            print(json.dumps({"ok": True, "out_mov": str(dst)}, ensure_ascii=False))
            return 0

        if args.render:
            if not args.out:
                raise ValueError("--render 需要同时指定 --out <mov>")
            if args.dry_run:
                plan = build_render_plan(
                    args.render,
                    args.out,
                    fps=args.fps,
                    motion_blur=args.motion_blur,
                    use_bundled_browser=args.use_bundled_browser,
                )
                printable = {k: v for k, v in plan.items() if k != "full_env"}
                print(json.dumps(printable, ensure_ascii=False, indent=2))
                return 0
            res = render_project(
                args.render,
                args.out,
                fps=args.fps,
                motion_blur=args.motion_blur,
                use_bundled_browser=args.use_bundled_browser,
                lmv_project=args.project,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.qc:
            if args.expected_frames is None:
                raise ValueError("--qc 需要指定 --expected-frames <N>")
            if args.lyrics and args.out_frame is None:
                raise ValueError("给了歌词就要写 --out-frame：这一层从歌的第几帧开始，从头开始就写 0")
            import reel
            named = args.project or reel.home_of(args.qc)
            if not named:
                print('这个文件不在哪部片子的文件夹里，只查不记账。要记就写 --project 片子的文件夹名', file=sys.stderr)
            res = qc_layer(
                args.qc,
                args.expected_frames,
                out_frame=args.out_frame or 0,
                langs=[part.strip().lower() for part in args.langs.split(",") if part.strip()],
                lyrics_json=args.lyrics,
                words=args.words,
                face_track_json=args.face_track,
                brand_json=args.brand,
                project=reel.film_of(args.project, args.qc) if named else None,  # a check nobody wrote down counts for nothing later
                shot=args.shot,
            )
            print(json.dumps(dict(res), ensure_ascii=False, indent=2))
            if res.ok and res.missing_glyphs_check == UNREAD:
                print(f"mg | {UNREAD}。从 <LMV> 数起写，或者写完整路径", file=sys.stderr)
                return 2
            return 0 if res.ok else 2

        ap.print_help()
        return 2
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"mg error | {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
