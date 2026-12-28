"""Offline end-to-end check of the installer and of the first commands a new workspace runs. No network.

    system\\python312\\python.exe -I -B -X utf8 install\\selfcheck.py

It builds small stand-in archives with the same folder layout as the real ones (the Python package is
a zip of the interpreter running this script), writes a manifest that names them, and runs
install\\install.ps1 against throw-away copies of this repository under var\\cache\\tmp: once per
PowerShell edition found, each time in a plain path and in a path with a space and Chinese characters.

It checks where files land; that a second run changes nothing; that a changed file is put back; that
nothing is trusted because it merely exists; that models need a licence confirmation; that a tampered
archive, an escaping archive path or a manifest that points outside the workspace stops the run; that
wrong arguments exit with 2; and that `LMV.cmd next`, `LMV.cmd status --all` and `LMV.cmd check` say what
is missing instead of failing, and pass once everything is in place.

What it cannot check: the real downloads, the real archives' bytes, and anything that needs a GPU.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = ROOT / "var" / "cache" / "tmp" / f"install_selfcheck_{os.getpid()}_{int(time.time())}"
SKIP_TOP = {"var", "assets", "projects", "archive", ".git"}
SKIP_REL = ("system/python312", "system/qc/lib312", "system/qc/models", "system/qc/mediapipe", "system/media", "system/tela", "system/still")
OPTIONAL = ("image.id3250", "sd.q21fun")
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""), flush=True)


def digest(path: Path, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def make_zip(path: Path, entries: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def tiny_png(shade: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, shade]))) + chunk(b"IEND", b""))


def copy_repo(dest: Path) -> None:
    for src in ROOT.rglob("*"):
        rel = src.relative_to(ROOT).as_posix()
        if rel.split("/")[0] in SKIP_TOP or any(rel == s or rel.startswith(s + "/") for s in SKIP_REL):
            continue
        if "__pycache__" in rel:
            continue
        target = dest / rel
        if src.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)


def build_mirror(mirror: Path, real: dict) -> dict:
    """Stand-in archives plus the manifest that names them."""
    manifest = {"schema": 1, "generated": "selfcheck", "wheels": [], "engines": [], "license_groups": [], "models": []}
    # Python: the running interpreter, packed the way the NuGet package is laid out
    nupkg = mirror / real["python"]["name"]
    nupkg.parent.mkdir(parents=True, exist_ok=True)
    py_home = Path(sys.executable).resolve().parent
    with zipfile.ZipFile(nupkg, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("python.nuspec", "<package/>")
        zf.writestr("tools/Lib/site-packages/self%20check.txt", "percent-encoded entry name")
        for src in py_home.rglob("*"):
            if src.is_file() and "__pycache__" not in src.parts:
                zf.write(src, "tools/" + src.relative_to(py_home).as_posix())
    manifest["python"] = {**real["python"], "bytes": nupkg.stat().st_size,
                          "sha512_base64": base64.b64encode(bytes.fromhex(digest(nupkg, "sha512"))).decode()}
    for w in real["wheels"]:
        dist, ver = w["name"].split("-")[0], w["name"].split("-")[1]
        entries = {f"{dist}/__init__.py": b"", f"{dist}-{ver}.dist-info/METADATA": f"Name: {dist}\nVersion: {ver}\n".encode()}
        if dist == "numpy":
            entries[f"{dist}-{ver}.data/purelib/from_purelib.py"] = b"x = 1\n"
            entries[f"{dist}-{ver}.data/scripts/skipped.txt"] = b"not installed\n"
        p = mirror / w["name"]
        make_zip(p, entries)
        manifest["wheels"].append({**w, "bytes": p.stat().st_size, "sha256": digest(p)})
    layouts = {
        "ffmpeg": {"ffmpeg-9.0.2-full_build/bin/ffmpeg.exe": b"ffmpeg", "ffmpeg-9.0.2-full_build/bin/ffplay.exe": b"ffplay",
                   "ffmpeg-9.0.2-full_build/bin/ffprobe.exe": b"ffprobe", "ffmpeg-9.0.2-full_build/README.txt": b"readme"},
        "tela": {"bin/tela.exe": b"tela-exe", "bin/tela.dll": b"tela-dll", "assets/qwen2-tokenizer/vocab.json": b"{}",
                 "presets/default.txt": b"preset", "LICENSE": b"licence"},
        "sd": {"sd-cli.exe": b"sd-cli", "stable-diffusion.dll": b"sd-dll", "ggml.dll": b"ggml"},
        "cudart": {"cublas64_12.dll": b"a", "cublasLt64_12.dll": b"b", "cudart64_12.dll": b"c"},
    }
    for e in real["engines"]:
        p = mirror / e["name"]
        make_zip(p, layouts[e["key"]])
        manifest["engines"].append({**e, "bytes": p.stat().st_size, "sha256": digest(p)})
    for key, group in (("r100", "apache-2.0"), ("mp", "mediapipe")):
        src = next(m for m in real["models"] if m["key"] == key)
        p = mirror / Path(src["path"]).name
        p.write_bytes(os.urandom(4096))
        manifest["models"].append({**src, "group": group, "bytes": p.stat().st_size, "sha256": digest(p)})
    manifest["license_groups"] = [g for g in real["license_groups"] if g["id"] in ("apache-2.0", "mediapipe")]
    return manifest


def run(shell: str, ws: Path, mirror: Path, manifest: Path, *extra: str) -> tuple[int, str]:
    proc = subprocess.run(
        [shell, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ws / "install" / "install.ps1"),
         "-Yes", "-Mirror", str(mirror), "-Manifest", str(manifest), *extra],
        capture_output=True, stdin=subprocess.DEVNULL, cwd=str(ws),
    )
    return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace")


def lmv(ws: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(["cmd.exe", "/d", "/c", str(ws / "LMV.cmd"), *args], capture_output=True, stdin=subprocess.DEVNULL, cwd=str(ws))
    return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace")


def first_commands(ws: Path, reg_path: Path) -> None:
    """Put stand-in files where the missing models would be, try next, status and check, then take them away again."""
    saved = reg_path.read_bytes()
    reg = json.loads(saved.decode("utf-8"))
    made: list[Path] = []
    try:
        for key, row in reg["assets"].items():
            if key in OPTIONAL or int(row.get("bytes") or 0) == 0:
                continue
            p = ws / row["path"]
            if not p.is_file():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(("stand-in " + key).encode())
                made.append(p)
            row.update({"bytes": p.stat().st_size, "sha256": digest(p)})
        reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rc, out = lmv(ws, "next")
        check("装齐以后 next 能跑，不再说缺什么（没有项目、没有角色 LoRA）", rc == 0 and "开一部" in out and "还没装齐" not in out
              and "Traceback" not in out, f"rc={rc} {out[-500:]}")
        rc, out = lmv(ws, "status", "--all")
        check("装齐以后 status --all 能跑", rc == 0 and "Tela" in out, f"rc={rc} {out[-500:]}")
        rc, out = lmv(ws, "check")
        check("装齐以后 check 能跑，可选项不算缺", rc == 0 and "verified" in out, f"rc={rc} {out[-500:]}")
    finally:
        for p in made:
            p.unlink(missing_ok=True)
        reg_path.write_bytes(saved)


def one_pass(shell: str, real: dict, fancy: bool) -> None:
    stem = Path(shell).stem
    print(f"== {stem}" + ("，路径带空格和中文" if fancy else ""), flush=True)
    base = TMP / (f"{stem} 空格 中文" if fancy else stem)
    ws, mirror = base / "ws", base / "mirror"
    copy_repo(ws)
    manifest = build_mirror(mirror, real)
    reg_path = ws / "system" / "config" / "registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    for m in manifest["models"]:
        reg["assets"][m["key"]].update({"bytes": m["bytes"], "sha256": m["sha256"]})
    reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mf = base / "manifest.json"
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    for entry in (".claude/skills/lmv-tela/SKILL.md", ".agents/skills/lmv-tela/SKILL.md"):
        (ws / entry).unlink(missing_ok=True)

    rc, out = lmv(ws, "next")
    check("还没装运行环境：LMV.cmd 说先跑 install.cmd", rc == 2 and "install.cmd" in out, f"rc={rc} {out[-300:]}")

    # ---- first install
    rc, out = run(shell, ws, mirror, mf)
    check("首次安装退出码 0", rc == 0, out[-900:])
    check("Python 解到 system\\python312", (ws / "system/python312/python.exe").is_file())
    check("包里转义过的文件名被还原", (ws / "system/python312/Lib/site-packages/self check.txt").is_file())
    check("wheel 解到质检库", (ws / "system/qc/lib312/numpy/__init__.py").is_file() and (ws / "system/qc/lib312/mediapipe-1.5.0.dist-info/METADATA").is_file())
    check("wheel 的 .data/purelib 归位、scripts 不装", (ws / "system/qc/lib312/from_purelib.py").is_file() and not list((ws / "system/qc/lib312").rglob("skipped.txt")))
    check("cffi 进 Python 的 site-packages", (ws / "system/python312/Lib/site-packages/cffi/__init__.py").is_file())
    check("FFmpeg 只取 ffmpeg 和 ffprobe", (ws / "system/media/bin/ffmpeg.exe").is_file() and (ws / "system/media/bin/ffprobe.exe").is_file()
          and not (ws / "system/media/bin/ffplay.exe").exists() and not (ws / "system/media/bin/README.txt").exists())
    check("Tela 保持包内目录", (ws / "system/tela/0.5.25/bin/tela.exe").is_file() and (ws / "system/tela/0.5.25/assets/qwen2-tokenizer/vocab.json").is_file())
    check("sd-cli 和 CUDA 运行库同目录", (ws / "system/still/da36a8e/sd-cli.exe").is_file() and (ws / "system/still/da36a8e/cudart64_12.dll").is_file())
    inv_path = ws / "system/config/bin-inventory.json"
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    check("组件清单按核过哈希的安装文件改写", inv.get("system/tela/0.5.25/bin/tela.exe") == hashlib.sha256(b"tela-exe").hexdigest())
    check("三家客户端入口已生成", (ws / ".claude/skills/lmv-tela/SKILL.md").is_file() and (ws / ".agents/skills/lmv-tela/SKILL.md").is_file())
    check("安装包用完即删，没有半截文件", not any((ws / "var/cache/install").glob("*.zip")) and not any((ws / "var/cache/install").glob("*.whl"))
          and not any((ws / "var/cache/install").glob("*.part")))
    try:
        stamp = json.loads((ws / "var/install/tela.json").read_text(encoding="utf-8"))
        pystamp = json.loads((ws / "var/install/python.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        stamp, pystamp = {}, {}
    check("安装记录里逐个文件记了哈希", isinstance(stamp.get("files"), dict)
          and stamp["files"].get("bin/tela.exe") == hashlib.sha256(b"tela-exe").hexdigest()
          and any(b.get("name") == "python.exe" and len(b.get("sha256", "")) == 64 for b in pystamp.get("binaries") or []))

    rc, out = lmv(ws, "next")
    check("模型没装：next 说缺什么、怎么装，不拦不用显卡的活", rc == 0 and "install.cmd -Models" in out and "Traceback" not in out, f"rc={rc} {out[-400:]}")
    rc, out = lmv(ws, "status", "--all")
    check("模型没装：status --all 停下并说缺什么", rc == 2 and "install.cmd -Models" in out and "Traceback" not in out, f"rc={rc} {out[-400:]}")

    # ---- second run, and runs that must repair
    def snapshot() -> dict[str, int]:
        return {p.relative_to(ws).as_posix(): p.stat().st_mtime_ns for p in (ws / "system").rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    before = snapshot()
    rc, out = run(shell, ws, mirror, mf)
    after = snapshot()
    changed = sorted(k for k in after if before.get(k) != after[k])
    check("再跑一次不重装", rc == 0 and not changed, f"rc={rc} 变化 {changed[:6]}")

    dll = ws / "system/tela/0.5.25/bin/tela.dll"
    dll.write_bytes(b"changed")
    rc, out = run(shell, ws, mirror, mf)
    check("装好的文件被改过：那个组件重装", rc == 0 and dll.read_bytes() == b"tela-dll", f"rc={rc} {out[-300:]}")

    (ws / "var/install/python.json").unlink()
    rc, out = run(shell, ws, mirror, mf)
    check("python.exe 在、安装记录不在：重新解一遍", rc == 0 and (ws / "var/install/python.json").is_file(), f"rc={rc} {out[-300:]}")

    # ---- arguments
    wrong = {
        "-Only 给了清单里没有的键": ("-Models", "-Only", "nope"),
        "-Only 没和 -Models 一起用": ("-Only", "r100"),
        "-AcceptLicense 给了清单里没有的组": ("-Models", "-AcceptLicense", "nope"),
        "-DryRun 和 -CheckUrls 一起用": ("-DryRun", "-CheckUrls"),
        "-Character 没给来源和许可": ("-Character", str(base / "chars")),
    }
    got = {name: run(shell, ws, mirror, mf, *extra)[0] for name, extra in wrong.items()}
    check("参数不对：五种都是退出码 2", all(rc == 2 for rc in got.values()), str({k: v for k, v in got.items() if v != 2}))

    # ---- models
    r100 = ws / next(m["path"] for m in manifest["models"] if m["key"] == "r100")
    mp = ws / next(m["path"] for m in manifest["models"] if m["key"] == "mp")
    r100_sha = reg["assets"]["r100"]["sha256"]
    rc, out = run(shell, ws, mirror, mf, "-Models")
    check("模型没确认许可就不下载，退出码 3", rc == 3 and not r100.exists() and not mp.exists(), f"rc={rc} {out[-400:]}")
    rc, out = run(shell, ws, mirror, mf, "-Models", "-AcceptLicense", "apache-2.0")
    check("只下载确认过的那一组，另一组没下：退出码 3", rc == 3 and r100.is_file() and digest(r100) == r100_sha and not mp.exists(), f"rc={rc} {out[-400:]}")
    rc, out = run(shell, ws, mirror, mf, "-Models", "-AcceptLicense", "apache-2.0,mediapipe")
    check("两组都确认：装齐，退出码 0，留了哈希记录", rc == 0 and mp.is_file() and (ws / "var/install/model-r100.json").is_file(), f"rc={rc} {out[-400:]}")
    rc, out = run(shell, ws, mirror, mf)
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    check("装了模型以后组件清单跟着对上", rc == 0 and inv.get(r100.relative_to(ws).as_posix()) == r100_sha, f"rc={rc} {out[-400:]}")

    data = bytearray(r100.read_bytes())
    data[0] ^= 0xFF
    r100.write_bytes(bytes(data))
    inv_before = inv_path.read_bytes()
    rc, out = run(shell, ws, mirror, mf)
    check("清单里的文件被改过、又不是安装器核过的：停下，不替你认", rc == 1 and inv_path.read_bytes() == inv_before, f"rc={rc} {out[-400:]}")
    rc, out = run(shell, ws, mirror, mf, "-Models", "-AcceptLicense", "all")
    check("已有模型大小对、哈希不对：停下，不动它", rc == 1 and r100.read_bytes() == bytes(data), f"rc={rc} {out[-400:]}")
    r100.unlink()
    rc, out = run(shell, ws, mirror, mf, "-Models", "-AcceptLicense", "all")
    check("删掉坏文件再跑：重新取回", rc == 0 and r100.is_file() and digest(r100) == r100_sha, f"rc={rc} {out[-400:]}")

    # ---- character
    chars = base / "chars"
    chars.mkdir()
    anchors = sorted(k for k in reg["assets"] if k.startswith("anchor."))
    for i, key in enumerate(anchors):
        (chars / Path(reg["assets"][key]["path"]).name).write_bytes(tiny_png(i * 20))
    who = ("-Character", str(chars), "-CharacterSource", "selfcheck generated", "-CharacterLicense", "test only")
    rc, out = run(shell, ws, mirror, mf, *who)
    now = json.loads(reg_path.read_text(encoding="utf-8"))["assets"]
    check("没有 -ConfirmRights：不登记", rc != 0 and now["anchor.head-flat"]["bytes"] == 0, f"rc={rc} {out[-300:]}")
    rc, out = run(shell, ws, mirror, mf, *who, "-ConfirmRights")
    now = json.loads(reg_path.read_text(encoding="utf-8"))["assets"]
    check("登记角色：母图进了工作区和登记表", rc == 0 and all(now[k]["bytes"] > 0 and (ws / now[k]["path"]).is_file() for k in anchors), f"rc={rc} {out[-400:]}")

    # ---- the first commands of a workspace that has everything
    first_commands(ws, reg_path)

    # ---- a manifest that points outside the workspace
    codes = []
    for field, value, where in (("dest", "../outside", "engines"), ("name", "..\\evil.whl", "wheels")):
        bad = json.loads(json.dumps(manifest))
        bad[where][0][field] = value
        bad_mf = base / "manifest-bad.json"
        bad_mf.write_text(json.dumps(bad, ensure_ascii=False, indent=2), encoding="utf-8")
        codes.append(run(shell, ws, mirror, bad_mf)[0])
    check("安装清单里的路径想出工作区：退出码 2，什么都不取", codes == [2, 2] and not (base / "outside").exists() and not (ws / "var/cache/evil.whl").exists(), str(codes))

    # ---- a tampered archive must stop the run and leave nothing half-installed from it
    shutil.rmtree(ws / "system/tela", ignore_errors=True)
    tela_zip = mirror / next(e["name"] for e in manifest["engines"] if e["key"] == "tela")
    data = bytearray(tela_zip.read_bytes())
    data[len(data) // 2] ^= 0xFF
    tela_zip.write_bytes(bytes(data))
    rc, out = run(shell, ws, mirror, mf)
    check("被改过的安装包：停下且不安装，缓存里不留它", rc != 0 and not (ws / "system/tela").exists() and not any((ws / "var/cache/install").glob(tela_zip.name + "*")), f"rc={rc}")

    # ---- an archive entry that climbs out of its folder must stop the run
    evil_name = manifest["wheels"][0]["name"]
    make_zip(mirror / evil_name, {"../../escaped.txt": b"x", "numpy/__init__.py": b""})
    manifest["wheels"][0].update({"bytes": (mirror / evil_name).stat().st_size, "sha256": digest(mirror / evil_name)})
    make_zip(tela_zip, {"bin/tela.exe": b"tela-exe"})
    next(e for e in manifest["engines"] if e["key"] == "tela").update({"bytes": tela_zip.stat().st_size, "sha256": digest(tela_zip)})
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    rc, out = run(shell, ws, mirror, mf)
    check("压缩包里的越界路径：停下", rc != 0 and not (ws / "system/escaped.txt").exists() and not (ws / "system/qc/escaped.txt").exists(), f"rc={rc}")


def main() -> int:
    real = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    shells = [s for s in ("powershell.exe", "pwsh.exe") if shutil.which(s)]
    if not shells:
        print("没找到 PowerShell。")
        return 2
    try:
        for shell in shells:
            for fancy in (False, True):
                one_pass(shell, real, fancy)
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(TMP, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    per = len(results) // (len(shells) * 2)
    print(f"安装器自测: {len(results) - len(failed)}/{len(results)} 通过（{', '.join(Path(s).stem for s in shells)}；每个各在普通路径、带空格和中文的路径下跑 {per} 项；真实下载没有跑）")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
