"""LMV Comprehensive Workspace Health & Compliance Audit (`doctor.py`).

Audits all mandatory pillars + Static Gates S1-S5:
1. `system\\python312\\python.exe` existence + stdlib & `system\\qc\\lib312` (`numpy`, `cv2`, `onnxruntime`, `mediapipe`) imports + D:-only temp routing.
2. `system\\config\\registry.json` sizes (and full SHA-256 with `--sha`), `source`/`license`/`release_ok` fields, `licenses.json` parity, and `assets\\models\\` unregistered orphan weight scan.
3. Pure-Python + NumPy `.safetensors` LoRA all-zero `lora_B` / `lora_up` tensor scanner across all registered LoRAs + arbitrary `--check-lora <path>` inspection.
4. `SKILL.md` (`<= 12288` B, soft warn `11776` B, `<= 500` lines, strict LF, no BOM) + `sync_skills.verify_sync()` 3-client parity + `.claude\\settings.json` & `.codex\\config.toml` legacy-skill suppression.
5. All 17 manuals (`01`..`17`) exist, strict LF, no BOM, `<= 24000` B (soft warn `22500` B), have `什么时候读`, rule tags (`【硬门禁】`/`【经验规则】`/`【事实】`), 0 broken links / `#heading` anchors / backtick paths, and all 17 reachable from `SKILL.md` routing table.
6. 46-row Coverage Matrix audit (`#1`..`#46` all map to existing manuals and existing tools or documented checklists).
7. Live system & GPU resources via `job_proc.system_resources()` (C: `>= 4096 MiB` floor, D:, RAM) & `job_proc.query_gpu_vram_mib()`.
8. Static Gates S1-S5 (size margins, cross-file version sync & zero `-draft`, link/anchor/backtick paths, anti-pattern & single-client/model linter, template JSON-vs-schema self-check).
9. Optional `--check-backup <manifest>` cold-backup SHA-256 verifier; never touches or scans site-protected drives.

Outputs concise human summary + `--json` option; exits `0` when healthy, `2` on any hard failure.
Windows Python 3.12+, UTF-8 no BOM, strict LF (`\\n`).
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
import struct
import subprocess as sp
import sys
from typing import Any, Mapping, Sequence
import urllib.parse

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[1]
QC_LIB = BASE_DIR.parent / "qc" / "lib312"
for _p in (str(BASE_DIR), *( [str(QC_LIB)] if QC_LIB.is_dir() else [] )):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import job_proc
import lint
import sync_skills

_TMP_ENV = job_proc.temp_env(ROOT)
os.environ.update(_TMP_ENV)

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:
    np = None  # type: ignore[assignment]

WEIGHT_EXTENSIONS: frozenset[str] = frozenset(
    {".safetensors", ".onnx", ".pt", ".gguf", ".ckpt", ".bin", ".task"}
)

EXPECTED_MANUALS: tuple[str, ...] = (
    "01-song-timeline.md",
    "02-direction.md",
    "03-light-camera.md",
    "04-stage-wardrobe.md",
    "05-performance.md",
    "06-stills-identity.md",
    "07-tela-h3.md",
    "08-edit.md",
    "09-motion-graphics.md",
    "10-blender-stage.md",
    "11-vfx-composite.md",
    "12-finish-delivery.md",
    "13-spectacle.md",
    "14-review-gates.md",
    "15-repair.md",
    "16-prompting.md",
    "17-maintenance.md",
)
EXPECTED_STAGES: tuple[str, ...] = (
    "1-song.md", "2-idea.md", "3-animatic.md", "4-sheets.md", "5-stills.md", "6-clips.md", "7-cut.md", "8-fx.md", "9-deliver.md",
)
STAGE_MAX_BYTES = 6000

# Canonical Section 15.4 46-row Coverage Matrix:
# (row_num, title, manual_nums_or_core, primary_tools_or_checklists)
COVERAGE_MATRIX_46: tuple[tuple[int, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (1, "歌曲拆解、拍点、段落", ("01",), ("beats.py", "lmv.py")),
    (2, "歌词时间、翻译、断句", ("01",), ("subs.py", "checklist:templates/cues.schema.json")),
    (3, "命题、意象、情绪线", ("02",), ("checklist:templates/intent.json",)),
    (4, "动态分镜", ("02",), ("external:OpenFilm", "checklist:manuals/02-direction.md")),
    (5, "分镜与镜头语言", ("02", "03"), ("lint.py", "shots.py")),
    (6, "表演、表情、眼神、呼吸", ("05",), ("checklist:manuals/05-performance.md",)),
    (7, "编舞、走位、队形", ("05",), ("external:Blender", "render_shot.py", "checklist:manuals/05-performance.md")),
    (8, "伴舞、多人", ("05", "11"), ("checklist:manuals/05-performance.md",)),
    (9, "灯光", ("03", "10"), ("gates.py", "shots.py")),
    (10, "舞美、场景、道具", ("04", "10"), ("checklist:templates/set.schema.json",)),
    (11, "服装、妆发、配饰、美甲", ("04",), ("checklist:templates/look.schema.json",)),
    (12, "人物身份", ("06",), ("review.py",)),
    (13, "姿态、骨架、深度控制", ("06",), ("asset:sd.q21fun",)),
    (14, "生图美学", ("06", "16"), ("lmv.py", "gates.py")),
    (15, "视频生成", ("07",), ("lmv.py", "asset:tela")),
    (16, "口型", ("07",), ("align.py", "gates.py")),
    (17, "长镜头、招牌瞬间", ("13",), ("checklist:manuals/13-spectacle.md",)),
    (18, "剪辑、节奏、照参考片做", ("08",), ("cuts.py", "post.py")),
    (19, "转场", ("08",), ("post.py", "lint.py")),
    (20, "变速、倒放、慢门", ("08",), ("post.py", "cuts.py")),
    (21, "歌词动效、标题、片尾", ("09",), ("overlay.html", "mg.py", "checklist:manuals/09-motion-graphics.md")),
    (22, "AE 类图形、Lottie、频谱", ("09",), ("external:OpenFilm", "mg.py", "checklist:manuals/09-motion-graphics.md")),
    (23, "3D 道具、立体字、粒子", ("10",), ("render_shot.py", "external:Blender")),
    (24, "演唱会灯光、光束、雾", ("10",), ("external:Blender", "checklist:templates/light-cues.schema.json")),
    (25, "LED 屏内容与替换", ("10", "11"), ("external:Blender", "post.py", "checklist:manuals/10-blender-stage.md")),
    (26, "抠人、字在人后", ("11",), ("matte.py", "checklist:manuals/11-vfx-composite.md")),
    (27, "跟踪、贴图、清理", ("11",), ("track.py", "checklist:templates/track.schema.json")),
    (28, "调色、胶片感、颗粒", ("12",), ("post.py", "checklist:manuals/12-finish-delivery.md")),
    (29, "声音、音效、响度", ("12",), ("deliver.py", "checklist:templates/cues.schema.json")),
    (30, "横竖版、封面、海报、预告", ("12",), ("deliver.py", "checklist:manuals/12-finish-delivery.md")),
    (31, "字幕文件、多语言", ("09",), ("subs.py", "checklist:manuals/09-motion-graphics.md")),
    (32, "闪光安全、AI 标识、版权", ("12",), ("gates.py", "lint.py")),
    (33, "质检、返修", ("14", "15"), ("gates.py", "review.py")),
    (34, "资产许可账", ("10",), ("lint.py",)),
    (35, "版本、交接、显卡锁", ("核心",), ("lmv.py", "state_db.py", "job_proc.py")),
    (36, "归档、清理、经验入库", ("17", "核心"), ("clean.py", "learn.py")),
    (37, "素材和权重入库：来源、哈希、许可", ("10", "17", "核心"), ("lint.py", "doctor.py")),
    (38, "控制图：骨架、深度、白模截图", ("06", "10"), ("render_shot.py", "external:Blender", "checklist:manuals/06-stills-identity.md")),
    (39, "干声分离、逐镜切音频", ("01", "07"), ("cuts.py", "align.py")),
    (40, "角色 LoRA 训练和检查", ("06",), ("doctor.py",)),
    (41, "阈值标定", ("14",), ("review.py", "gates.py")),
    (42, "相邻镜头接不接得上：衣服、配饰、湿发、道具、灯位", ("04", "14"), ("checklist:templates/review-table.md",)),
    (43, "升级回归：Tela、sd-cli、OpenFilm、Blender", ("17", "核心"), ("doctor.py",)),
    (44, "冷备和恢复演练", ("17", "核心"), ("doctor.py",)),
    (45, "试拍隔离、系统盘和临时目录", ("核心",), ("lint.py", "doctor.py", "state_db.py")),
    (46, "上线放行、转码回检、下架预案", ("12",), ("deliver.py", "checklist:manuals/12-finish-delivery.md")),
)


def _extract_drive_letter(path: Path | str) -> str:
    s = str(path).strip()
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


def _assert_not_f_drive(
    path: Path | str,
    context: str = "path",
    *,
    for_root: bool = False,
    allow_cold_backup_drive: bool = False,
) -> None:
    """Enforce Hard Rule 19 drive & root boundaries (forbidding site-protected drives, and unauthorized roots)."""
    raw_s = str(path).strip()
    drv = _extract_drive_letter(path)
    if drv in site_policy.DRIVE_LETTERS:
        raise ValueError(f"硬规则 19 拦截：{context} 禁止扫描、读取或写入 {drv} 盘路径 ({raw_s!r})")
    if for_root:
        if drv != site_policy.WORKSPACE_LETTER:
            raise ValueError(f"硬规则 19 拦截：{context} 仅允许位于工作区所在盘，拒绝非授权根目录 ({raw_s!r})")
        resolved = Path(path).resolve()
        root_res = ROOT.resolve()
        var_res = (ROOT / "var").resolve()
        if not (resolved == root_res or resolved.is_relative_to(var_res)):
            raise ValueError(
                f"硬规则 19 拦截：{context} 仅允许 <LMV> 工作区（或 <LMV>\\var 测试沙盒），拒绝非授权根目录 ({raw_s!r})"
            )
    elif not allow_cold_backup_drive and drv and drv != site_policy.WORKSPACE_LETTER:
        raise ValueError(f"硬规则 19 拦截：{context} 禁止访问工作区所在盘以外的路径 ({raw_s!r})")


def _sha256_file(path: Path, *, allow_cold_backup_drive: bool = False) -> str:
    _assert_not_f_drive(path, "sha256", allow_cold_backup_drive=allow_cold_backup_drive)
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _is_buffer_all_zero(buf: bytes, dtype_name: str) -> bool:
    """Return True iff every element in `buf` is `+0` or `-0` under safetensors `dtype_name`."""
    if not buf:
        return False
    # Fast C-level path for pure +0x00 bytes
    if buf.count(0) == len(buf):
        return True
    dt = dtype_name.strip().upper()
    if np is not None:
        if dt in ("BF16", "F16"):
            if len(buf) % 2 != 0:
                return False
            arr16 = np.frombuffer(buf, dtype="<u2")
            return bool(np.all((arr16 & 0x7FFF) == 0))
        if dt == "F32":
            if len(buf) % 4 != 0:
                return False
            arr32 = np.frombuffer(buf, dtype="<u4")
            return bool(np.all((arr32 & 0x7FFFFFFF) == 0))
        if dt == "F64":
            if len(buf) % 8 != 0:
                return False
            arr64 = np.frombuffer(buf, dtype="<u8")
            return bool(np.all((arr64 & 0x7FFFFFFFFFFFFFFF) == 0))
        if dt.startswith("F8"):
            arr8 = np.frombuffer(buf, dtype=np.uint8)
            return bool(np.all((arr8 & 0x7F) == 0))
        return False
    # Pure-Python fallback when qc/lib312 numpy is unavailable (e.g. sandbox)
    if dt in ("BF16", "F16"):
        if len(buf) % 2 != 0:
            return False
        return all(buf[i] == 0 and (buf[i + 1] & 0x7F) == 0 for i in range(0, len(buf), 2))
    if dt == "F32":
        if len(buf) % 4 != 0:
            return False
        return all(
            buf[i] == 0 and buf[i + 1] == 0 and buf[i + 2] == 0 and (buf[i + 3] & 0x7F) == 0
            for i in range(0, len(buf), 4)
        )
    if dt == "F64":
        if len(buf) % 8 != 0:
            return False
        return all(buf[i : i + 7] == b"\x00\x00\x00\x00\x00\x00\x00" and (buf[i + 7] & 0x7F) == 0 for i in range(0, len(buf), 8))
    if dt.startswith("F8"):
        return all((b & 0x7F) == 0 for b in buf)
    return False


def scan_lora_safetensors(lora_path: str | os.PathLike[str]) -> dict[str, Any]:
    """Inspect `.safetensors` header & tensor slices in pure Python + NumPy for all-zero `lora_B`."""
    p = Path(lora_path)
    _assert_not_f_drive(p, "--check-lora")
    if not p.is_file():
        raise FileNotFoundError(f"找不到 LoRA 文件: {p}")

    file_size = p.stat().st_size
    if file_size < 16:
        raise ValueError(f"非法的 safetensors 文件（过小: {file_size} B）: {p}")

    with p.open("rb") as fh:
        header_len = struct.unpack("<Q", fh.read(8))[0]
        if header_len <= 0 or 8 + header_len > file_size:
            raise ValueError(f"safetensors header 长度越界 ({header_len}) in {p}")
        header_obj = json.loads(fh.read(header_len).decode("utf-8"))
        if not isinstance(header_obj, dict):
            raise ValueError(f"safetensors header 不是 JSON object: {p}")

        data_base = 8 + header_len
        tensor_keys = [k for k in header_obj if k != "__metadata__"]
        lora_b_keys = [
            k
            for k in tensor_keys
            if any(tok in k.lower() for tok in ("lora_b", "lora_up", ".up.weight"))
        ]

        zero_b_keys: list[str] = []
        dtypes_seen: set[str] = set()

        for key in lora_b_keys:
            meta = header_obj[key]
            if not isinstance(meta, Mapping):
                continue
            dt = str(meta.get("dtype", ""))
            dtypes_seen.add(dt)
            offsets = meta.get("data_offsets")
            if not (isinstance(offsets, list) and len(offsets) == 2):
                continue
            start_off, end_off = int(offsets[0]), int(offsets[1])
            if end_off <= start_off or data_base + end_off > file_size:
                continue
            fh.seek(data_base + start_off)
            raw_slice = fh.read(end_off - start_off)
            if _is_buffer_all_zero(raw_slice, dt):
                zero_b_keys.append(key)

    return {
        "path": str(p),
        "name": p.name,
        "bytes": file_size,
        "total_tensors": len(tensor_keys),
        "lora_b_count": len(lora_b_keys),
        "all_zero_lora_b_count": len(zero_b_keys),
        "dtypes": sorted(dtypes_seen),
        "all_zero_keys": zero_b_keys,
    }


# 可以没有的两样：自己训练的角色 LoRA，自己编译的带结构控制的出图引擎
OPTIONAL_ASSETS = {"image.id3250": "角色 LoRA", "sd.q21fun": "带结构控制的出图引擎，要自己编译"}


def check_1_python_runtime(root: Path) -> dict[str, Any]:
    errors: list[str] = []
    py_exe = root / "system" / "python312" / "python.exe"
    if not py_exe.is_file():
        errors.append(f"缺少项目内置 Python: {py_exe}")
        return {"ok": False, "python_exe": str(py_exe), "errors": errors}

    probe_code = (
        "import sys, sqlite3, hashlib, ctypes, msvcrt;"
        f"sys.path.insert(0, {str(root / 'system' / 'qc' / 'lib312')!r});"
        "import numpy, cv2, onnxruntime, mediapipe;"
        "print(sys.version.split()[0], numpy.__version__, cv2.__version__, onnxruntime.__version__, mediapipe.__version__)"
    )
    try:
        proc = sp.run(
            [str(py_exe), "-I", "-B", "-X", "utf8", "-c", probe_code],
            capture_output=True,
            text=True,
            timeout=60,
            env=_TMP_ENV,
            creationflags=getattr(sp, "CREATE_NO_WINDOW", 0),
        )
    except sp.TimeoutExpired:
        errors.append("python312 探测 60 秒没有返回（刚装完第一次导入偏慢，再跑一次；还是这样就查 qc\\lib312）")
        return {"ok": False, "python_exe": str(py_exe), "versions": None, "temp_dir": _TMP_ENV.get("TEMP"), "errors": errors}
    if proc.returncode != 0:
        errors.append(f"python312 运行时或 qc\\lib312 导入失败: {(proc.stderr or proc.stdout).strip()}")

    for env_key in ("TEMP", "TMP"):
        val = _TMP_ENV.get(env_key, "")
        if not val.upper().startswith(site_policy.WORKSPACE_LETTER + ":\\"):
            errors.append(f"{env_key}={val!r} 未指向工作区缓存目录")

    return {
        "ok": len(errors) == 0,
        "python_exe": str(py_exe),
        "versions": proc.stdout.strip() if proc.returncode == 0 else None,
        "temp_dir": _TMP_ENV.get("TEMP"),
        "errors": errors,
    }


def check_2_registry_and_orphans(root: Path, *, check_sha: bool = False) -> tuple[dict[str, Any], list[tuple[str, Path]]]:
    errors: list[str] = []
    warnings: list[str] = []
    reg_path = root / "system" / "config" / "registry.json"
    lic_path = root / "system" / "skills" / "live-action-mv" / "data" / "licenses.json"

    if not reg_path.is_file():
        return ({"ok": False, "errors": [f"缺少登记表: {reg_path}"], "warnings": []}, [])

    reg = json.loads(reg_path.read_text(encoding="utf-8-sig"))
    lic_reg = {}
    if lic_path.is_file():
        lic_reg = json.loads(lic_path.read_text(encoding="utf-8-sig")).get("registry_assets", {})

    assets = reg.get("assets", {})
    registered_resolved: set[Path] = set()
    registered_loras: list[tuple[str, Path]] = []
    optional_missing: list[str] = []
    sha_seen = sha_ok = 0

    for key, row in assets.items():
        if not isinstance(row, Mapping):
            errors.append(f"registry.json[{key}] 不是 object")
            continue
        for req_field in ("path", "sha256", "bytes", "source", "license", "release_ok"):
            if not row.get(req_field) and row.get(req_field) != 0:
                errors.append(f"registry.json[{key}] 缺少必填字段 {req_field!r}")
        rel_ok = row.get("release_ok")
        if rel_ok not in ("可", "不可", "待核", "禁用"):
            errors.append(f"registry.json[{key}] release_ok={rel_ok!r} 非法")

        if lic_reg and key not in lic_reg:
            warnings.append(f"registry.json[{key}] 未同步出现在 data/licenses.json registry_assets 中")

        raw_p = Path(str(row.get("path", "")))
        _assert_not_f_drive(raw_p, f"registry.json[{key}]")
        fp = raw_p if raw_p.is_absolute() else (root / raw_p)
        if not fp.is_file():
            placeholder = int(row.get("bytes") or 0) == 0
            if key in OPTIONAL_ASSETS or (placeholder and str(key).startswith("anchor.") and key != "anchor.head-flat"):
                optional_missing.append(str(key))
            elif placeholder:
                errors.append(f"还没登记 [{key}]（登记表里是占位行）: 照 INSTALL.md 第 5 节登记角色")
            else:
                errors.append(f"登记资产缺失 [{key}]: {fp}")
            continue
        if fp.is_symlink():
            errors.append(f"exFAT 禁止符号链接 [{key}]: {fp}")
            continue

        actual_size = fp.stat().st_size
        expected_size = int(row.get("bytes", -1))
        if actual_size != expected_size:
            errors.append(f"登记资产字节不符 [{key}]: 实际 {actual_size} != 登记 {expected_size} ({fp})")
        elif check_sha:
            sha_seen += 1
            actual_sha = _sha256_file(fp)
            if actual_sha != str(row.get("sha256", "")).lower():
                errors.append(f"登记资产 SHA-256 校验失败 [{key}]: 实际 {actual_sha} != 登记 {row.get('sha256')}")
            else:
                sha_ok += 1

        registered_resolved.add(fp.resolve())
        if fp.suffix.lower() == ".safetensors" and (
            "lora" in str(row.get("path", "")).lower() or key.startswith(("speed.", "image.id"))
        ):
            registered_loras.append((str(key), fp))

    # Also allow explicitly pinned challenger in challenger.json if present on disk
    chal_path = root / "system" / "config" / "challenger.json"
    if chal_path.is_file():
        try:
            chal = json.loads(chal_path.read_text(encoding="utf-8-sig"))
            if isinstance(chal, Mapping) and chal.get("path"):
                cp = root / str(chal["path"])
                if cp.is_file():
                    registered_resolved.add(cp.resolve())
        except (OSError, json.JSONDecodeError):
            pass

    # Scan assets\models\, system\qc\models\, and system\qc\mediapipe\ for unregistered orphan weights
    scan_dirs = (
        root / "assets" / "models",
        root / "system" / "qc" / "models",
        root / "system" / "qc" / "mediapipe",
    )
    orphans: list[str] = []
    for models_root in scan_dirs:
        if not models_root.is_dir():
            continue
        for dirpath, _, filenames in os.walk(models_root):
            for fn in filenames:
                fp = Path(dirpath) / fn
                if fp.suffix.lower() in WEIGHT_EXTENSIONS:
                    if fp.resolve() not in registered_resolved:
                        orphans.append(str(fp.relative_to(root)))

    if optional_missing:
        warnings.append("可选项没登记或没装（不算错）: " + ", ".join(f"{k}（{OPTIONAL_ASSETS[k]}）" if k in OPTIONAL_ASSETS else k for k in optional_missing))

    if orphans:
        errors.append(f"模型目录 (assets\\models\\ / system\\qc\\models\\) 发现 {len(orphans)} 个未登记孤儿权重文件: {orphans}")

    return (
        {
            "ok": len(errors) == 0,
            "asset_count": len(assets),
            "optional_missing": optional_missing,
            "sha_requested": check_sha,
            "sha_verified": bool(check_sha and sha_ok > 0 and sha_ok == sha_seen),
            "sha_verified_count": sha_ok,
            "orphan_weights": orphans,
            "warnings": warnings,
            "errors": errors,
        },
        registered_loras,
    )


def check_3_loras(
    registered_loras: Sequence[tuple[str, Path]],
    extra_lora_paths: Sequence[str],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    reports: list[dict[str, Any]] = []

    for key, fp in registered_loras:
        try:
            rep = scan_lora_safetensors(fp)
            rep["asset_key"] = key
            reports.append(rep)
            if rep["lora_b_count"] == 0:
                warnings.append(f"已登记 LoRA [{key}] 未检出 lora_B/lora_up 张量")
            elif rep["all_zero_lora_b_count"] == rep["lora_b_count"]:
                errors.append(f"已登记生产 LoRA [{key}] 全部 {rep['lora_b_count']} 个 lora_B 张量全为 0（无效死权重）")
            elif rep["all_zero_lora_b_count"] > 0:
                warnings.append(
                    f"已登记 LoRA [{key}] 有 {rep['all_zero_lora_b_count']}/{rep['lora_b_count']} 个 lora_B 全为 0"
                )
        except (OSError, ValueError) as exc:
            errors.append(f"扫描已登记 LoRA [{key}] 失败: {exc}")

    for raw_p in extra_lora_paths:
        try:
            rep = scan_lora_safetensors(raw_p)
            rep["asset_key"] = "cli:--check-lora"
            reports.append(rep)
            if rep["lora_b_count"] > 0 and rep["all_zero_lora_b_count"] == rep["lora_b_count"]:
                errors.append(f"--check-lora {rep['name']} 全部 {rep['lora_b_count']} 个 lora_B 全为 0")
            elif rep["all_zero_lora_b_count"] > 0:
                warnings.append(
                    f"--check-lora {rep['name']} 检出 {rep['all_zero_lora_b_count']}/{rep['lora_b_count']} 个全 0 lora_B 张量"
                )
        except (OSError, ValueError) as exc:
            errors.append(f"--check-lora {raw_p!r} 失败: {exc}")

    return {
        "ok": len(errors) == 0,
        "scanned_count": len(reports),
        "loras": reports,
        "warnings": warnings,
        "errors": errors,
    }


def check_4_skill_and_clients(root: Path) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    sync_rep = sync_skills.verify_sync(root, strict=False)
    if not sync_rep["ok"]:
        errors.extend(sync_rep["errors"])
    for sw in sync_rep.get("warnings", ()):
        warnings.append(f"[Gate S1] {sw}")

    claude_cfg = root / ".claude" / "settings.json"
    if not claude_cfg.is_file():
        errors.append(f"缺少 Claude 项目级旧技能屏蔽配置: {claude_cfg}")
    else:
        raw_c = claude_cfg.read_bytes()
        if raw_c.startswith(b"\xef\xbb\xbf"):
            errors.append(f"{claude_cfg} 含有 UTF-8 BOM")
        if b"\r" in raw_c:
            errors.append(f"{claude_cfg} 含 CR (\\r)，必须严格 LF")
        try:
            c_obj = json.loads(raw_c.decode("utf-8"))
            override = (c_obj.get("skillOverrides") or {}).get("live-action-mv")
            if override != "off":
                errors.append(f"{claude_cfg} 未将 skillOverrides['live-action-mv'] 设为 'off' (当前: {override!r})")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"{claude_cfg} JSON 解析失败: {exc}")

    codex_cfg = root / ".codex" / "config.toml"
    if not codex_cfg.is_file():
        errors.append(f"缺少 Codex 项目级旧技能屏蔽配置: {codex_cfg}")
    else:
        raw_t = codex_cfg.read_bytes()
        if raw_t.startswith(b"\xef\xbb\xbf"):
            errors.append(f"{codex_cfg} 含有 UTF-8 BOM")
        if b"\r" in raw_t:
            errors.append(f"{codex_cfg} 含 CR (\\r)，必须严格 LF")
        toml_txt = raw_t.decode("utf-8", errors="replace")
        if 'name = "live-action-mv"' not in toml_txt or "enabled = false" not in toml_txt:
            errors.append(f"{codex_cfg} 未包含禁用全局 live-action-mv 的 [[skills.config]] 规则")

    for entry_doc in ("AGENTS.md", "CLAUDE.md", "LMV.md"):
        ep = root / entry_doc
        if not ep.is_file():
            errors.append(f"缺少根目录启动入口文档: {ep}")
        else:
            raw = ep.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf"):
                errors.append(f"{entry_doc} 含有 UTF-8 BOM")
            if b"\r" in raw:
                errors.append(f"{entry_doc} 含 CR (\\r)，必须严格 LF")
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                errors.append(f"{entry_doc} 非法 UTF-8: {exc}")
            if len(raw) > 24000:
                errors.append(f"{entry_doc} 超过 24,000 字节上限 ({len(raw)} B)")

    return {
        "ok": len(errors) == 0,
        "skill_bytes": sync_rep.get("bytes"),
        "skill_lines": sync_rep.get("lines"),
        "skill_prefix16": sync_rep.get("prefix16"),
        "warnings": warnings,
        "errors": errors,
    }


def _strip_fenced_code(md_text: str) -> str:
    return re.sub(r"```.*?```", "", md_text, flags=re.DOTALL)


def _extract_heading_anchors(md_text: str) -> set[str]:
    """Compute GitHub-style and normalized heading anchors from markdown text."""
    anchors: set[str] = set()
    clean = _strip_fenced_code(md_text)
    for line in clean.splitlines():
        m = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if not m:
            continue
        heading = m.group(1).strip()
        heading = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", heading)
        heading = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading)
        heading = heading.replace("`", "").replace("**", "").replace("__", "").strip()
        low = heading.lower()
        gfm = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", low)).strip("-")
        gfm_collapsed = re.sub(r"-+", "-", gfm).strip("-")
        exact_dash = re.sub(r"\s+", "-", low).strip("-")
        for cand in (gfm, gfm_collapsed, exact_dash, low):
            if cand:
                anchors.add(cand)
    return anchors


def _live_workspace_fallback(root: Path) -> Path | None:
    """Return live <LMV> root ONLY when auditing a var\\cache sandbox."""
    res = root.resolve()
    parts_low = [p.lower() for p in res.parts]
    for i in range(len(parts_low) - 1):
        if parts_low[i : i + 2] == ["var", "cache"]:
            cand = Path(*res.parts[:i])
            if (cand / "system" / "tools").is_dir():
                return cand
    return None


def check_5_manuals(root: Path, *, sandbox: bool = False) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    skill_dir = root / "system" / "skills" / "live-action-mv"
    manuals_dir = skill_dir / "manuals"
    skill_md_path = skill_dir / "SKILL.md"
    live_fallback = _live_workspace_fallback(root) if sandbox else None

    if not manuals_dir.is_dir():
        return {"ok": False, "errors": [f"缺少手册目录: {manuals_dir}"], "warnings": []}

    broken_links: list[str] = []
    not_installed: set[str] = set()
    manual_sizes: dict[str, int] = {}
    anchor_cache: dict[Path, set[str]] = {}
    backtick_prefixes = ("manuals/", "templates/", "data/", "system/")

    def _get_anchors(md_file: Path) -> set[str]:
        res_f = md_file.resolve()
        if res_f not in anchor_cache:
            anchor_cache[res_f] = _extract_heading_anchors(
                md_file.read_text(encoding="utf-8", errors="replace")
            )
        return anchor_cache[res_f]

    pages = [(manuals_dir / n, True) for n in EXPECTED_MANUALS] + [(skill_dir / "stages" / n, False) for n in EXPECTED_STAGES]
    for mp, is_manual in pages:
        m_name = mp.name
        if not mp.is_file():
            errors.append(f"缺少规定手册: {mp}")
            continue
        raw = mp.read_bytes()
        if is_manual:
            manual_sizes[m_name] = len(raw)
        elif len(raw) > STAGE_MAX_BYTES:
            errors.append(f"{m_name} 大小 {len(raw)} B > {STAGE_MAX_BYTES} B：每一步只有一页")
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append(f"{m_name} 含 UTF-8 BOM")
        if b"\r" in raw:
            errors.append(f"{m_name} 含 CR (\\r)，必须严格 LF")
        if len(raw) > sync_skills.MANUAL_MAX_BYTES:
            errors.append(f"{m_name} 大小 {len(raw)} B > {sync_skills.MANUAL_MAX_BYTES} B 上限")
        elif len(raw) > sync_skills.MANUAL_WARN_BYTES:
            warnings.append(
                f"[Gate S1] {m_name} 大小 {len(raw)} B > {sync_skills.MANUAL_WARN_BYTES} B 软告警线（硬上限 {sync_skills.MANUAL_MAX_BYTES} B）"
            )
        try:
            txt = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"{m_name} 非法 UTF-8: {exc}")
            continue

        if is_manual and "什么时候读" not in txt:
            errors.append(f"{m_name} 开头缺少 '什么时候读' 说明")
        if is_manual and not any(tag in txt for tag in ("【硬门禁】", "【经验规则】", "【事实】")):
            errors.append(f"{m_name} 缺少三级规则标签（【硬门禁】/【经验规则】/【事实】）")

        clean_txt = _strip_fenced_code(txt)
        # Gate S3a: Markdown links [text](target#anchor)
        for m_lnk in re.finditer(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", clean_txt):
            raw_target = m_lnk.group(1).strip()
            if not raw_target or raw_target.startswith(("http://", "https://", "mailto:", "conversation://", "file://")):
                continue
            if raw_target.startswith("#"):
                anchor = urllib.parse.unquote(raw_target[1:]).strip().lower()
                if anchor:
                    own_anchors = _get_anchors(mp)
                    anc_gfm = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", anchor)).strip("-")
                    if anchor not in own_anchors and anc_gfm not in own_anchors:
                        broken_links.append(f"{m_name} -> {raw_target}")
                continue
            if "#" in raw_target:
                rel_raw, anchor_raw = raw_target.split("#", 1)
                anchor = urllib.parse.unquote(anchor_raw).strip().lower()
            else:
                rel_raw, anchor = raw_target, ""
            rel_part = rel_raw.strip().strip("<>")
            if not rel_part:
                continue
            candidates = (
                mp.parent / rel_part,
                skill_dir / rel_part,
                root / rel_part,
            )
            hit = next((c for c in candidates if c.exists()), None)
            if hit is None:
                broken_links.append(f"{m_name} -> {raw_target}")
            elif anchor and hit.is_file() and hit.suffix.lower() == ".md":
                target_anchors = _get_anchors(hit)
                anc_gfm = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", anchor)).strip("-")
                if anchor not in target_anchors and anc_gfm not in target_anchors:
                    broken_links.append(f"{m_name} -> {raw_target} (缺失标题锚点 #{anchor_raw})")

        # Gate S3b: Backtick local relative paths (exempting dirs ending with / or \, and <...>/glob placeholders)
        for m_bt in re.finditer(r"`([^`\n]+)`", clean_txt):
            tok = m_bt.group(1).strip()
            if not tok or tok.endswith(("/", "\\")) or any(ch in tok for ch in ("<", ">", "*", "{", "}", "?")):
                continue
            tok_slash = tok.replace("\\", "/")
            if not tok_slash.lower().startswith(backtick_prefixes):
                continue
            if " " in tok_slash:
                first_tok = tok_slash.split(None, 1)[0]
                if not first_tok.lower().endswith((".py", ".exe", ".cmd", ".ps1", ".json", ".jsonl", ".md", ".html")):
                    continue
                tok_slash = first_tok
            candidates_bt = [
                mp.parent / tok_slash,
                skill_dir / tok_slash,
                root / tok_slash,
            ]
            is_engine_path = tok_slash.lower().startswith(("system/still/", "system/tela/", "system/media/"))
            if live_fallback is not None and is_engine_path:
                candidates_bt.append(live_fallback / tok_slash)
            if not any(c.exists() for c in candidates_bt):
                engine_home = root.joinpath(*tok_slash.split("/")[:2])
                if is_engine_path and not engine_home.is_dir():
                    # Engines arrive with install.cmd; a clone without them is not a broken manual.
                    not_installed.add(tok_slash)
                else:
                    broken_links.append(f"{m_name} -> `{tok}`")

    if broken_links:
        errors.append(f"手册存在 {len(broken_links)} 处断链/坏锚点/无效路径: {broken_links}")
    if not_installed:
        warnings.append(f"手册提到的引擎还没装（先跑 install.cmd）: {sorted(not_installed)}")

    # Verify all 17 manuals (01..17) are reachable from the routing table of SKILL.md. The section is found by its name: its number changed in 9.0
    unreachable: list[str] = []
    if skill_md_path.is_file():
        skill_txt = skill_md_path.read_text(encoding="utf-8", errors="replace")
        table = re.search(r"^##[^\n]*读哪一页.*?(?=^## |\Z)", skill_txt, flags=re.DOTALL | re.MULTILINE)
        routing_text = table.group(0) if table else ""
        nums_in_table = set(re.findall(r"\b(0[1-9]|1[0-7])\b", routing_text))
        for idx in range(1, 18):
            code = f"{idx:02d}"
            if code not in nums_in_table:
                unreachable.append(code)
        errors.extend(f"SKILL.md “读哪一页”没有指到 stages/{n}" for n in EXPECTED_STAGES if f"stages/{n}" not in routing_text)
        if unreachable:
            errors.append(f"SKILL.md “读哪一页”没有这几本手册的编号: {unreachable}")
    else:
        errors.append(f"缺少核心文件: {skill_md_path}")

    return {
        "ok": len(errors) == 0,
        "manual_count": len(manual_sizes),
        "max_manual_bytes": max(manual_sizes.values()) if manual_sizes else 0,
        "broken_links": broken_links,
        "unreachable_from_routing": unreachable,
        "warnings": warnings,
        "errors": errors,
    }


def _resolve_matrix_target(
    root: Path,
    spec: str,
    reg_assets: Mapping[str, Any],
    *,
    live_fallback: Path | None = None,
    declared_ok: bool = False,
) -> tuple[bool, str]:
    skill_dir = root / "system" / "skills" / "live-action-mv"
    tools_dir = root / "system" / "tools"

    if spec.startswith("checklist:"):
        rel = spec.split(":", 1)[1]
        p = skill_dir / rel
        return p.is_file(), f"checklist:{rel}"
    if spec.startswith("asset:"):
        akey = spec.split(":", 1)[1]
        row = reg_assets.get(akey)
        if isinstance(row, Mapping) and row.get("path"):
            rp = Path(str(row["path"]))
            fp = rp if rp.is_absolute() else (root / rp)
            if fp.is_file():
                return True, f"asset:{akey}"
            if live_fallback is not None and not rp.is_absolute() and (live_fallback / rp).is_file():
                return True, f"asset:{akey}"
            if declared_ok:
                # Structure check only (self-test on a clone): registered, not installed yet.
                return True, f"asset:{akey}(未安装)"
            if akey in OPTIONAL_ASSETS:
                # Reported as an optional item in section 2; the capability is off, the workspace is not broken.
                return True, f"asset:{akey}(可选，没装)"
        return False, f"asset:{akey}"
    if spec == "external:Blender":
        candidates = [
            root / "system" / "tools" / "blender" / "blender.exe",
            root / "system" / "tools" / "blender" / "blender-5.3.1-windows-x64" / "blender.exe",
        ]
        if live_fallback is not None:
            candidates.extend(
                [
                    live_fallback / "system" / "tools" / "blender" / "blender.exe",
                    live_fallback / "system" / "tools" / "blender" / "blender-5.3.1-windows-x64" / "blender.exe",
                ]
            )
        hit = next((c for c in candidates if c.is_file()), None)
        return (hit is not None), (str(hit) if hit else "Blender(missing)")
    if spec == "external:OpenFilm":
        # OpenFilm may be installed globally or wrapped by overlay.html/mg.py
        if (tools_dir / "overlay.html").is_file() or (tools_dir / "mg.py").is_file():
            return True, "OpenFilm/overlay"
        return False, "OpenFilm"

    tp = tools_dir / spec
    return tp.is_file(), f"tool:{spec}"


def check_6_coverage_matrix(root: Path, *, sandbox: bool = False) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    skill_dir = root / "system" / "skills" / "live-action-mv"
    manuals_dir = skill_dir / "manuals"
    manual_by_prefix = {m[:2]: (manuals_dir / m) for m in EXPECTED_MANUALS}
    live_fallback = _live_workspace_fallback(root) if sandbox else None

    reg_path = root / "system" / "config" / "registry.json"
    reg_assets = (
        json.loads(reg_path.read_text(encoding="utf-8-sig")).get("assets", {})
        if reg_path.is_file()
        else {}
    )

    rows_checked = 0
    pending_stage5_tools: list[str] = []

    for row_num, title, manual_refs, tool_specs in COVERAGE_MATRIX_46:
        rows_checked += 1
        # 1. Verify every assigned manual or SKILL.md core exists
        for mref in manual_refs:
            if mref == "核心":
                if not (skill_dir / "SKILL.md").is_file():
                    errors.append(f"覆盖矩阵 #{row_num} ({title}) 指向的核心 SKILL.md 缺失")
            else:
                mp = manual_by_prefix.get(mref)
                if mp is None or not mp.is_file():
                    errors.append(f"覆盖矩阵 #{row_num} ({title}) 指向的手册 {mref} 缺失")

        # 2. Verify at least one assigned tool or documented checklist exists
        resolved_any = False
        labels_tried: list[str] = []
        for tspec in tool_specs:
            ok_t, lbl = _resolve_matrix_target(root, tspec, reg_assets, live_fallback=live_fallback, declared_ok=sandbox)
            labels_tried.append(lbl)
            if ok_t:
                resolved_any = True
            elif tspec.endswith((".py", ".html")):
                pending_stage5_tools.append(f"#{row_num}:{tspec}")

        if not resolved_any:
            errors.append(
                f"覆盖矩阵 #{row_num} ({title}) 无可用程序或人工清单: {labels_tried}"
            )

    if rows_checked != 46:
        errors.append(f"覆盖矩阵行数不等于 46 (实际 {rows_checked})")
    if pending_stage5_tools:
        warnings.append(
            f"部分后期扩展工具尚未落盘（已有对应手册/Schema 清单兜底）: {sorted(set(pending_stage5_tools))}"
        )

    return {
        "ok": len(errors) == 0,
        "rows_checked": rows_checked,
        "pending_optional_tools": sorted(set(pending_stage5_tools)),
        "warnings": warnings,
        "errors": errors,
    }


def check_7_resources(root: Path) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    res = job_proc.system_resources(root, enforce=False)
    if res["system"] < job_proc.MIN_SYSTEM_DRIVE_MIB:
        errors.append(
            f"硬规则 18 拦截：系统盘剩余空间 {res['system']} MiB < {job_proc.MIN_SYSTEM_DRIVE_MIB} MiB (4 GiB 下限)"
        )

    gpu = job_proc.query_gpu_vram_mib(root / "var" / "gpu.lock")
    if gpu.get("unowned_vram_alert") and gpu.get("warning"):
        warnings.append(str(gpu["warning"]))

    return {
        "ok": len(errors) == 0,
        "system_mib": res,
        "gpu": gpu,
        "warnings": warnings,
        "errors": errors,
    }


def check_8_cold_backup(manifest_path: str | os.PathLike[str], backup_dir: str | None = None) -> dict[str, Any]:
    """Verify cold-backup manifest SHA-256 checksums without ever touching site-protected drives."""
    mp = Path(manifest_path)
    _assert_not_f_drive(mp, "--check-backup", allow_cold_backup_drive=True)
    if backup_dir:
        _assert_not_f_drive(backup_dir, "--backup-dir", allow_cold_backup_drive=True)
    if not mp.is_file():
        return {"ok": False, "checked": 0, "errors": [f"找不到冷备清单文件: {mp}"]}

    base_dir = Path(backup_dir) if backup_dir else mp.resolve().parent
    _assert_not_f_drive(base_dir, "backup_base_dir", allow_cold_backup_drive=True)

    raw_txt = mp.read_text(encoding="utf-8-sig").strip()
    entries: list[tuple[Path, str, int | None]] = []
    errors: list[str] = []

    if raw_txt.startswith(("{", "[")):
        obj = json.loads(raw_txt)
        items = obj.get("files", []) if isinstance(obj, Mapping) else obj
        if isinstance(obj, Mapping) and not isinstance(items, list):
            # Support { "rel/path": "sha256", ... } dict format as well
            for rel_k, val in obj.items():
                if isinstance(val, str) and re.fullmatch(r"[0-9a-fA-F]{64}", val.strip()):
                    p = Path(rel_k)
                    entries.append((p if p.is_absolute() else (base_dir / p), val.strip().lower(), None))
        else:
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                target_str = str(item.get("backup_path") or item.get("path") or "")
                sha_str = str(item.get("sha256") or "").strip().lower()
                sz = int(item["bytes"]) if "bytes" in item and item["bytes"] is not None else None
                if target_str and sha_str:
                    p = Path(target_str)
                    entries.append((p if p.is_absolute() else (base_dir / p), sha_str, sz))
    else:
        # sha256sum text format: `<64hex>  <path>` or `<64hex> *<path>`
        for lineno, line in enumerate(raw_txt.splitlines(), 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", s)
            if not m:
                errors.append(f"清单第 {lineno} 行格式无效: {s!r}")
                continue
            p = Path(m.group(2).strip())
            entries.append((p if p.is_absolute() else (base_dir / p), m.group(1).lower(), None))

    if not entries and not errors:
        errors.append(f"冷备清单为空: {mp}")

    verified = 0
    for fp, expected_sha, expected_bytes in entries:
        try:
            _assert_not_f_drive(fp, "backup_entry", allow_cold_backup_drive=True)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if not fp.is_file():
            errors.append(f"冷备文件缺失: {fp}")
            continue
        if expected_bytes is not None and fp.stat().st_size != expected_bytes:
            errors.append(f"冷备文件大小不符: {fp} (实际 {fp.stat().st_size} != {expected_bytes})")
            continue
        actual_sha = _sha256_file(fp, allow_cold_backup_drive=True)
        if actual_sha != expected_sha:
            errors.append(f"冷备 SHA-256 不符: {fp} (实际 {actual_sha} != {expected_sha})")
            continue
        verified += 1

    return {
        "ok": len(errors) == 0,
        "manifest": str(mp),
        "checked": len(entries),
        "verified": verified,
        "errors": errors,
    }


def check_static_gates(root: Path, *, allow_draft: bool = False) -> dict[str, Any]:
    """Run Static Gates S2 (version sync & zero -draft), S4 (anti-pattern/single-client), S5 (template schemas), and LF/BOM hygiene."""
    errors: list[str] = []
    warnings: list[str] = []

    for gate_fn in (
        lambda: lint.check_gate_s2_version_sync(root, allow_draft=allow_draft),
        lambda: lint.check_gate_s4_antipatterns(root),
        lambda: lint.check_gate_s5_template_schemas(root),
    ):
        ge, gw = gate_fn()
        errors.extend(e["message"] for e in ge)
        warnings.extend(w["message"] for w in gw)

    skill_dir = root / "system" / "skills" / "live-action-mv"
    hygiene_targets: list[Path] = []
    for sub in ("templates", "agents", "data"):
        dp = skill_dir / sub
        if dp.is_dir():
            hygiene_targets.extend(
                sorted(p for p in dp.iterdir() if p.is_file() and p.suffix.lower() in (".json", ".jsonl", ".yaml", ".yml", ".md"))
            )
    for fp in hygiene_targets:
        raw = fp.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append(f"{fp.relative_to(root)} 含有 UTF-8 BOM")
        if b"\r" in raw:
            errors.append(f"{fp.relative_to(root)} 含 CR (\\r)，必须严格 LF")
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"{fp.relative_to(root)} 非法 UTF-8: {exc}")

    return {
        "ok": len(errors) == 0,
        "allow_draft": allow_draft,
        "warnings": warnings,
        "errors": errors,
    }


def run_doctor(
    root: Path = ROOT,
    *,
    check_sha: bool = False,
    extra_loras: Sequence[str] = (),
    backup_manifest: str = "",
    backup_dir: str = "",
    allow_draft: bool = False,
    sandbox: bool = False,
) -> dict[str, Any]:
    _assert_not_f_drive(root, "--root", for_root=True)
    for lp in extra_loras:
        _assert_not_f_drive(lp, "--check-lora")
    if backup_manifest:
        _assert_not_f_drive(backup_manifest, "--check-backup", allow_cold_backup_drive=True)
    if backup_dir:
        _assert_not_f_drive(backup_dir, "--backup-dir", allow_cold_backup_drive=True)
    root = root.resolve()

    if sandbox:
        c1 = {"ok": True, "skipped": "sandbox", "python_exe": None, "versions": None, "temp_dir": _TMP_ENV.get("TEMP"), "warnings": [], "errors": []}
        c2 = {"ok": True, "skipped": "sandbox", "asset_count": 0, "optional_missing": [], "sha_requested": check_sha, "sha_verified": False, "sha_verified_count": 0, "orphan_weights": [], "warnings": [], "errors": []}
        reg_loras: list[tuple[str, Path]] = []
    else:
        c1 = check_1_python_runtime(root)
        c2, reg_loras = check_2_registry_and_orphans(root, check_sha=check_sha)
    c3 = check_3_loras(reg_loras, extra_loras)
    c4 = check_4_skill_and_clients(root)
    c5 = check_5_manuals(root, sandbox=sandbox)
    c6 = check_6_coverage_matrix(root, sandbox=sandbox)
    c7 = check_7_resources(root)
    c_static = check_static_gates(root, allow_draft=allow_draft)
    c8 = check_8_cold_backup(backup_manifest, backup_dir or None) if backup_manifest else None

    sections: dict[str, dict[str, Any]] = {
        "python_runtime": c1,
        "registry_and_models": c2,
        "lora_zero_tensor_scan": c3,
        "skill_and_clients": c4,
        "manuals_17": c5,
        "coverage_matrix_46": c6,
        "live_resources": c7,
        "static_gates": c_static,
    }
    if c8 is not None:
        sections["cold_backup"] = c8

    all_errors: list[str] = []
    all_warnings: list[str] = []
    for sec_name, sec_data in sections.items():
        for e in sec_data.get("errors", ()):
            all_errors.append(f"[{sec_name}] {e}")
        for w in sec_data.get("warnings", ()):
            all_warnings.append(f"[{sec_name}] {w}")

    return {
        "ok": len(all_errors) == 0,
        "root": str(root),
        "scanned_f_drive": False,
        "error_count": len(all_errors),
        "warning_count": len(all_warnings),
        "errors": all_errors,
        "warnings": all_warnings,
        "sections": sections,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="doctor.py",
        description="LMV 全工作区健康与合规体检（Python312、登记表与孤儿权重、LoRA 全0 lora_B 扫描、三端入口同步、17本手册、46行覆盖矩阵、C/D/RAM/VRAM 资源、静态门禁 S1-S5、冷备哈希）",
    )
    ap.add_argument("--root", default=str(ROOT), help="LMV 工作区根目录（默认本工作区）")
    ap.add_argument("--sha", action="store_true", help="对登记表全部资产执行完整 SHA-256 哈希核验（默认快速核对字节大小）")
    ap.add_argument("--check-lora", action="append", default=[], help="额外检查指定 .safetensors 的全 0 lora_B 张量数（可多次传入）")
    ap.add_argument("--check-backup", default="", help="核验冷备份 SHA-256 清单文件（JSON 或 sha256sum 文本）")
    ap.add_argument("--backup-dir", default="", help="配合 --check-backup 解析相对路径的备份根目录")
    ap.add_argument("--allow-draft", action="store_true", help="允许沙盒阶段的 -draft 版本号（正式定版验收禁止传入）")
    ap.add_argument("--sandbox", action="store_true", help="沙盒模式：跳过未拷贝的 python312/qc/assets 实机资产检查，聚焦文档、工具与静态门禁 S1-S5")
    ap.add_argument("--json", action="store_true", help="输出完整 JSON 报告")
    ap.add_argument("--project", default=None, help="体检查的是整台电脑，和项目无关；写了也不影响")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    os.environ.update(job_proc.temp_env(ROOT))
    ap = build_parser()
    args = ap.parse_args(list(argv) if argv is not None else None)

    try:
        report = run_doctor(
            Path(args.root),
            check_sha=args.sha,
            extra_loras=args.check_lora,
            backup_manifest=args.check_backup,
            backup_dir=args.backup_dir,
            allow_draft=args.allow_draft,
            sandbox=args.sandbox,
        )
    except ValueError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[doctor 拦截] {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        secs = report["sections"]
        res_mib = secs["live_resources"]["system_mib"]
        gpu = secs["live_resources"]["gpu"]
        verdict = "HEALTHY (PASS)" if report["ok"] else "UNHEALTHY (FAIL)"
        print(f"[doctor] {verdict} | 工作区: {report['root']} | 错误: {report['error_count']} | 警告: {report['warning_count']}")
        print(
            f"  1) Python312 & qc/lib312: {'OK' if secs['python_runtime']['ok'] else 'FAIL'} "
            f"({secs['python_runtime'].get('versions')})"
        )
        print(
            f"  2) 登记表与模型库: {'OK' if secs['registry_and_models']['ok'] else 'FAIL'} "
            f"({secs['registry_and_models'].get('asset_count')} 项, "
            f"{'SHA-256 核过 ' + str(secs['registry_and_models'].get('sha_verified_count', 0)) + ' 项' if args.sha else '只比了大小'}, "
            f"孤儿权重={len(secs['registry_and_models'].get('orphan_weights', ()))})"
        )
        lora_summaries = ", ".join(
            f"{item['name']}(zero_B={item['all_zero_lora_b_count']}/{item['lora_b_count']})"
            for item in secs["lora_zero_tensor_scan"]["loras"]
        )
        print(f"  3) LoRA 全0 lora_B 扫描: {'OK' if secs['lora_zero_tensor_scan']['ok'] else 'FAIL'} [{lora_summaries}]")
        print(
            f"  4) SKILL.md 三端同步与屏蔽配置: {'OK' if secs['skill_and_clients']['ok'] else 'FAIL'} "
            f"({secs['skill_and_clients'].get('skill_bytes')} B, {secs['skill_and_clients'].get('skill_lines')} 行, "
            f"stamp={secs['skill_and_clients'].get('skill_prefix16')})"
        )
        print(
            f"  5) 17 本手册与路由可达性: {'OK' if secs['manuals_17']['ok'] else 'FAIL'} "
            f"({secs['manuals_17'].get('manual_count')}/17 本, 最大 {secs['manuals_17'].get('max_manual_bytes')} B, "
            f"断链 {len(secs['manuals_17'].get('broken_links', ()))} 处)"
        )
        print(
            f"  6) 46 行覆盖矩阵审计: {'OK' if secs['coverage_matrix_46']['ok'] else 'FAIL'} "
            f"({secs['coverage_matrix_46'].get('rows_checked')}/46 行)"
        )
        gpu_desc = (
            f"VRAM {gpu['used_mib']}/{gpu['total_mib']} MiB, temp={gpu['temperature_c']}C, lock={gpu['gpu_locked']}"
            if gpu.get("available")
            else f"GPU 不可读 ({gpu.get('reason')})"
        )
        print(
            f"  7) 实时资源: {'OK' if secs['live_resources']['ok'] else 'FAIL'} "
            f"(系统盘 {res_mib['system']} MiB, 工作区这块盘 {res_mib['workspace']} MiB, RAM: {res_mib['ram']} MiB; {gpu_desc})"
        )
        sg = secs["static_gates"]
        print(
            f"  8) 静态门禁 S1-S5: {'OK' if sg['ok'] else 'FAIL'} "
            f"(allow_draft={sg.get('allow_draft')}, err={len(sg.get('errors', ()))}, warn={len(sg.get('warnings', ()))})"
        )
        if "cold_backup" in secs:
            cb = secs["cold_backup"]
            print(f"  9) 冷备哈希核验: {'OK' if cb['ok'] else 'FAIL'} ({cb['verified']}/{cb['checked']} 通过)")
        for w in report["warnings"]:
            print(f"  [WARN] {w}")
        for e in report["errors"]:
            print(f"  [ERR ] {e}", file=sys.stderr)

    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
