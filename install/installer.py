"""NineGates installer, second stage. install.ps1 puts Python in place, then hands over to this file.

    system\\python312\\python.exe -I -B -X utf8 install\\installer.py               # wheels, engines, checks
    system\\python312\\python.exe -I -B -X utf8 install\\installer.py --dry-run     # list only, touch nothing
    system\\python312\\python.exe -I -B -X utf8 install\\installer.py --models      # model step, licence by licence
    system\\python312\\python.exe -I -B -X utf8 install\\installer.py --check-urls  # are the sources still there?

Everything fetched is named in install\\manifest.json with its size and hash. A file whose hash differs
is deleted and the run stops. `--mirror <folder>` takes the same files from a local folder instead of the
network (still hash-checked). Standard library only.

What a second run trusts: nothing by its mere presence. Every unpacked file was hashed when it was
written (var\\install\\<key>.json) and is hashed again before the component is skipped; a model that is
already there is hashed once and remembered together with its size and modification time.

Exit codes: 0 done; 1 stopped (a hash, a download or a file is wrong); 2 wrong arguments, or a manifest
that does not hold up; 3 the model step left at least one licence group undownloaded.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import NoReturn

HERE = Path(__file__).resolve().parent
CHUNK = 1024 * 1024
UA = {"User-Agent": "ninegates-installer"}
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,199}\Z")
KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
QC_PREFIX = "system/qc/lib312/"
ALGO_NAME = {"sha256": "SHA-256", "sha512": "SHA-512"}


def say(msg: str = "") -> None:
    print(msg, flush=True)


def usage(msg: str) -> NoReturn:
    print("停: " + msg, file=sys.stderr, flush=True)
    raise SystemExit(2)


def split_list(text: str) -> set[str]:
    """'a,b' and 'a b' both mean two entries (PowerShell turns an unquoted a,b into 'a b')."""
    return {k for k in re.split(r"[,\s]+", text or "") if k}


def gib(n: int) -> str:
    return f"{n / 2**30:.2f} GiB" if n >= 2**30 else f"{n / 2**20:.1f} MiB"


def file_hash(path: Path, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def expected_hash(item: dict) -> tuple[str, str]:
    if item.get("sha256"):
        return "sha256", str(item["sha256"]).lower()
    return "sha512", base64.b64decode(item["sha512_base64"]).hex()


def host_of(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or "?"


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when it stays on https. The pinned hash is checked either way."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not str(newurl).lower().startswith("https://"):
            raise urllib.error.URLError(f"被转到了不是 https 的地址，没有跟过去: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(HttpsOnly())


def rel_inside(root: Path, value: object, what: str) -> str:
    """A path from the manifest has to stay inside the workspace: relative, no drive letter, no '..'."""
    text = str(value or "")
    parts = text.replace("\\", "/").split("/")
    if not text or text[0] in "/\\" or ":" in text or any(p in ("", ".", "..") for p in parts):
        usage(f"安装清单里的 {what} 不是工作区内的相对路径: {text!r}")
    rel = "/".join(parts)
    if root not in (root / rel).resolve().parents:
        usage(f"安装清单里的 {what} 落在工作区外面: {text!r}")
    return rel


def validate_manifest(m: dict, root: Path) -> None:
    """Refuse a manifest whose names, keys or paths could write outside the workspace, before anything is fetched."""

    def common(it: dict, what: str) -> None:
        if not str(it.get("url") or "").lower().startswith("https://"):
            usage(f"{what} 的下载地址不是 https: {it.get('url')!r}")
        if not isinstance(it.get("bytes"), int) or isinstance(it.get("bytes"), bool) or it["bytes"] <= 0:
            usage(f"{what} 的 bytes 不是正整数")
        try:
            algo, want = expected_hash(it)
        except (KeyError, ValueError, TypeError):
            usage(f"{what} 没有能用的哈希")
        if len(want) != (64 if algo == "sha256" else 128) or any(c not in "0123456789abcdef" for c in want):
            usage(f"{what} 的 {algo} 长度或字符不对")

    def name_ok(it: dict, what: str) -> None:
        if not NAME_RE.match(str(it.get("name") or "")):
            usage(f"{what} 的 name 只能是文件名（字母、数字和 . _ + -）: {it.get('name')!r}")

    def key_ok(it: dict, what: str) -> None:
        if not KEY_RE.match(str(it.get("key") or "")):
            usage(f"{what} 的 key 只能用字母、数字和 . _ -: {it.get('key')!r}")

    try:
        groups = [g["id"] for g in m["license_groups"]]
        py = m["python"]
        common(py, "python"), name_ok(py, "python"), rel_inside(root, py["dest"], "python.dest")
        stamps: list[str] = []
        for w in m["wheels"]:
            what = f"wheel {w.get('name')!r}"
            common(w, what), name_ok(w, what), rel_inside(root, w["dest"], what + " 的 dest")
            stamps.append("wheel-" + w["name"].split("-")[0])
        for e in m["engines"]:
            what = f"engine {e.get('key')!r}"
            common(e, what), name_ok(e, what), key_ok(e, what), rel_inside(root, e["dest"], what + " 的 dest")
            if e.get("include") is not None and not all(isinstance(n, str) and n for n in e["include"]):
                usage(f"{what} 的 include 要是文件名列表")
            stamps.append(e["key"])
        for x in m["models"]:
            what = f"model {x.get('key')!r}"
            common(x, what), key_ok(x, what), rel_inside(root, x["path"], what + " 的 path")
            if x["group"] not in groups:
                usage(f"{what} 的许可组 {x['group']!r} 不在 license_groups 里")
            stamps.append("model-" + x["key"])
    except (KeyError, TypeError, AttributeError) as exc:
        usage(f"安装清单缺字段或格式不对: {exc!r}")
    twice = sorted({s for s in stamps if stamps.count(s) > 1} | {g for g in groups if groups.count(g) > 1})
    if twice:
        usage(f"安装清单里有重复的键: {', '.join(twice)}")
    # a mirror folder is flat: every file in it is found by its bare name
    flat = [m["python"]["name"], *(w["name"] for w in m["wheels"]), *(e["name"] for e in m["engines"]),
            *(PurePosixPath(x["path"].replace("\\", "/")).name for x in m["models"])]
    twice = sorted({n.lower() for n in flat if [f.lower() for f in flat].count(n.lower()) > 1})
    if twice:
        usage(f"安装清单里有重名的文件，镜像目录里会互相覆盖: {', '.join(twice)}")


class Installer:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.root = Path(args.root).resolve()
        try:
            self.manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            usage(f"读不了安装清单 {args.manifest}: {exc}")
        validate_manifest(self.manifest, self.root)
        self.cache = Path(args.cache).resolve() if args.cache else self.root / "var" / "cache" / "install"
        self.mirror = Path(args.mirror).resolve() if args.mirror else None
        self.dry = args.dry_run
        self.keep = args.keep_cache

    # ---------- fetch ----------
    def fetch(self, item: dict, dest: Path) -> Path:
        """Return a verified local file for `item`. It only appears under its final name after its hash matched."""
        algo, want = expected_hash(item)
        name = item.get("name") or Path(item["path"]).name
        if dest.is_file() and dest.stat().st_size == item["bytes"] and file_hash(dest, algo) == want:
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        if self.mirror:
            src = self.mirror / name
            if not src.is_file():
                raise SystemExit(f"镜像目录里没有 {name}（{self.mirror}）")
            h = hashlib.new(algo)
            with src.open("rb") as fin, part.open("wb") as out:
                while chunk := fin.read(CHUNK):
                    h.update(chunk)
                    out.write(chunk)
            if h.hexdigest() != want:
                part.unlink()
                raise SystemExit(f"镜像里的 {name} 哈希不符，没有使用。")
            part.replace(dest)
            return dest
        have = part.stat().st_size if part.is_file() else 0
        if have > item["bytes"]:
            part.unlink()
            have = 0
        if have < item["bytes"]:
            req = urllib.request.Request(item["url"], headers={**UA, **({"Range": f"bytes={have}-"} if have else {})})
            try:
                resp = OPENER.open(req, timeout=60)
            except urllib.error.HTTPError as exc:
                raise SystemExit(f"下载失败 {name}: HTTP {exc.code}（{item['url']}）") from exc
            except urllib.error.URLError as exc:
                raise SystemExit(f"连不上 {item['url']}: {exc.reason}") from exc
            with resp:
                if host_of(resp.url) != host_of(item["url"]):
                    say(f"    {name}: {host_of(item['url'])} 转到了 {host_of(resp.url)}")
                if have and resp.status != 206:
                    have = 0
                with part.open("ab" if have else "wb") as out:
                    done, last = have, time.monotonic()
                    while chunk := resp.read(CHUNK):
                        out.write(chunk)
                        done += len(chunk)
                        if time.monotonic() - last > 5:
                            last = time.monotonic()
                            say(f"    {name}: {gib(done)} / {gib(item['bytes'])}")
        got = file_hash(part, algo)
        if got != want:
            part.unlink()
            raise SystemExit(f"{name} 的 {ALGO_NAME[algo]} 不符，已删除。\n  期望 {want}\n  实际 {got}")
        part.replace(dest)
        return dest

    def check_urls(self) -> int:
        """Ask every source for the total size of its file and compare with the manifest.

        One request per address, for the first byte only, so that the server answers with the total.
        No file is downloaded and nothing is written.
        """
        m = self.manifest
        rows = [m["python"], *m["wheels"], *m["engines"], *m["models"]]
        bad = 0
        say(f"核对 {len(rows)} 个下载地址（每个只取 1 个字节来问总大小，不下载文件，不写入）：")
        for it in rows:
            name = it.get("name") or it["key"]
            host = host_of(it["url"])
            req = urllib.request.Request(it["url"], headers={**UA, "Range": "bytes=0-0"})
            try:
                with OPENER.open(req, timeout=60) as resp:
                    tail = resp.headers.get("Content-Range", "").rpartition("/")[2]
                    total = int(tail) if tail.isdigit() else int(resp.headers.get("Content-Length") or -1)
                    final = host_of(resp.url)
            except urllib.error.HTTPError as exc:
                total, note = -1, f"HTTP {exc.code}"
            except (urllib.error.URLError, OSError, ValueError) as exc:
                total, note = -1, str(getattr(exc, "reason", exc))
            else:
                note = "" if total == it["bytes"] else f"对方报 {total} 字节，清单是 {it['bytes']}"
                if final != host:
                    note = (note + " " if note else "") + f"(转到 {final})"
            if total != it["bytes"]:
                bad += 1
            say(f"  {'一致' if total == it['bytes'] else '不符'}  {name[:54]:54s} {gib(it['bytes']):>10}  {host}  {note}")
        say(f"{len(rows) - bad} 个一致，{bad} 个不符。" + ("" if not bad else " 不符的那几个先别装，来 Issues 说一声。"))
        return bad

    # ---------- extract ----------
    @staticmethod
    def safe_target(base: Path, rel: str) -> Path:
        target = (base / rel).resolve()
        if base.resolve() not in target.parents and target != base.resolve():
            raise SystemExit(f"压缩包里有越界路径，已停: {rel}")
        return target

    def unzip(self, archive: Path, dest: Path, strip: str = "", include: list[str] | None = None, wheel: bool = False) -> dict[str, str]:
        """Unpack and return {name: sha256} of what was written, hashed from the bytes as they are written."""
        written: dict[str, str] = {}
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = info.filename
                if info.is_dir():
                    continue
                if wheel and ".data/" in name.split("/", 1)[0] + "/":
                    head, _, rest = name.partition("/")
                    kind, _, rest = rest.partition("/")
                    if kind not in ("purelib", "platlib"):
                        continue
                    name = rest
                if strip:
                    if not name.startswith(strip):
                        continue
                    name = name[len(strip):]
                if include is not None and name not in include:
                    continue
                target = self.safe_target(dest, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                with zf.open(info) as src, target.open("wb") as out:
                    while chunk := src.read(CHUNK):
                        h.update(chunk)
                        out.write(chunk)
                written[name] = h.hexdigest()
        return written

    # ---------- stamps ----------
    def stamp_path(self, key: str) -> Path:
        return self.root / "var" / "install" / f"{key}.json"

    def read_stamp(self, key: str) -> dict:
        try:
            data = json.loads(self.stamp_path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def write_stamp(self, key: str, data: dict) -> None:
        p = self.stamp_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)

    def installed(self, key: str, sha: str, dest: Path) -> str:
        """'' when this exact archive was unpacked here and every file still has the hash it was written with.

        Otherwise the reason, for the log. A stamp from before per-file hashes were recorded counts as absent.
        """
        stamp = self.read_stamp(key)
        files = stamp.get("files")
        if stamp.get("sha256") != sha or not isinstance(files, dict) or not files:
            return "没有这一版的安装记录"
        for name, want in files.items():
            p = dest / name
            if not p.is_file():
                return f"少了 {name}"
            if file_hash(p) != want:
                return f"{name} 和安装时记下的哈希不一样"
        return ""

    def model_verified(self, x: dict, p: Path) -> bool:
        """True when this file was hashed before and its size and modification time have not moved since."""
        stamp = self.read_stamp("model-" + x["key"])
        try:
            st = p.stat()
        except OSError:
            return False
        return stamp.get("sha256") == x["sha256"] and stamp.get("bytes") == st.st_size == x["bytes"] and stamp.get("mtime_ns") == st.st_mtime_ns

    def stamp_model(self, x: dict, p: Path) -> None:
        st = p.stat()
        self.write_stamp("model-" + x["key"], {"sha256": x["sha256"], "bytes": st.st_size, "mtime_ns": st.st_mtime_ns})

    def verified_files(self) -> dict[str, str]:
        """Workspace-relative path -> SHA-256, for the files this installer wrote or hashed itself."""
        m, out = self.manifest, {}
        parts = [("wheel-" + w["name"].split("-")[0], w["dest"]) for w in m["wheels"]] + [(e["key"], e["dest"]) for e in m["engines"]]
        for key, dest in parts:
            files = self.read_stamp(key).get("files")
            if isinstance(files, dict):
                base = PurePosixPath(dest.replace("\\", "/"))
                out.update({(base / name).as_posix(): sha for name, sha in files.items()})
        for x in m["models"]:
            if self.model_verified(x, self.root / x["path"]):
                out[x["path"].replace("\\", "/")] = x["sha256"]
        return out

    # ---------- steps ----------
    def plan(self) -> None:
        m = self.manifest
        say("运行环境和引擎（都核对哈希）：")
        rows = [m["python"], *m["wheels"], *m["engines"]]
        for it in rows:
            say(f"  {it['name']:58s} {gib(it['bytes']):>10}  {host_of(it['url']):28s} {it.get('license', '')}")
        say(f"  合计 {gib(sum(r['bytes'] for r in rows))}，装到 {self.root}")
        say("")
        say("模型（另一步，按许可逐组确认；不确认不下载）：")
        for g in m["license_groups"]:
            ms = [x for x in m["models"] if x["group"] == g["id"]]
            say(f"  [{g['id']}] {g['title']}：{len(ms)} 个，{gib(sum(x['bytes'] for x in ms))}")
            say(f"      {g['note']}")
            for x in ms:
                say(f"      {x['key']:24s} {gib(x['bytes']):>10}  {x['use']}  <- {x['repo']}")
        say("")
        say("离线安装：把下面的文件下到同一个目录，存成左边的文件名，再用 -Mirror 指过去。")
        for it in rows:
            say(f"  {it['name']}  <-  {it['url']}")
        for x in m["models"]:
            say(f"  {Path(x['path']).name}  <-  {x['url']}")

    def step_wheels(self) -> None:
        say(f"== 质检库（{len(self.manifest['wheels'])} 个 wheel，逐个核 SHA-256 后解开）")
        for w in self.manifest["wheels"]:
            dest = self.root / w["dest"]
            key = "wheel-" + w["name"].split("-")[0]
            why = self.installed(key, w["sha256"], dest)
            if not why:
                continue
            if self.read_stamp(key):
                say(f"  {w['name']}: {why}，重装")
            src = self.fetch(w, self.cache / w["name"])
            files = self.unzip(src, dest, wheel=True)
            self.write_stamp(key, {"sha256": w["sha256"], "files": files})
            say(f"  {w['name']}: {len(files)} 个文件")
            if not self.keep:
                src.unlink()

    def step_engines(self) -> None:
        say("== 引擎和媒体工具")
        for e in self.manifest["engines"]:
            dest = self.root / e["dest"]
            why = self.installed(e["key"], e["sha256"], dest)
            if not why:
                say(f"  {e['key']}: 已在位，文件逐个核过哈希，跳过")
                continue
            if self.read_stamp(e["key"]):
                say(f"  {e['key']}: {why}，重装")
            src = self.fetch(e, self.cache / e["name"])
            files = self.unzip(src, dest, strip=e.get("strip", ""), include=e.get("include"))
            self.write_stamp(e["key"], {"sha256": e["sha256"], "files": files})
            say(f"  {e['key']}: {len(files)} 个文件 -> {e['dest']}")
            if not self.keep:
                src.unlink()

    def run_tool(self, *argv: str, check: bool = True) -> int:
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", *argv], cwd=str(self.root))
        if check and proc.returncode != 0:
            raise SystemExit(f"{argv[0]} 退出码 {proc.returncode}")
        return proc.returncode

    def step_inventory(self) -> None:
        """Bring the two hash lists in line with this install, using only files this installer verified itself."""
        say("== 核对组件清单")
        tool = str(self.root / "system" / "tools" / "inventory.py")
        if self.run_tool(tool, check=False) == 0:
            return
        known = self.verified_files()
        cfg = self.root / "system" / "config"
        inv_path, qc_path = cfg / "bin-inventory.json", cfg / "qc-runtime.json"
        inv = json.loads(inv_path.read_text(encoding="utf-8"))
        qc = json.loads(qc_path.read_text(encoding="utf-8"))
        fixed = [rel for rel in inv if rel in known and inv[rel] != known[rel]]
        for rel in fixed:
            inv[rel] = known[rel]
        qc_now = {rel[len(QC_PREFIX):]: sha for rel, sha in known.items() if rel.startswith(QC_PREFIX)}
        qc_changed = bool(qc_now) and qc_now != qc.get("paths")
        if qc_changed:
            qc["paths"] = dict(sorted(qc_now.items()))
        for path, data, changed in ((inv_path, inv, bool(fixed)), (qc_path, qc, qc_changed)):
            if changed:
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                tmp.replace(path)
        if fixed or qc_changed:
            say(f"  和随仓库的参考清单不一样；已按这次逐个核过哈希的安装文件改写（引擎和媒体 {len(fixed)} 项"
                f"{'，质检库整份' if qc_changed else ''}）。")
        if self.run_tool(tool, check=False) != 0:
            raise SystemExit(
                "还有文件和清单对不上（上面标了“不同”），而它们不是这个安装器装的，所以没有替你认下来。\n"
                "  是你自己换的组件：跑 system\\python312\\python.exe -I -B -X utf8 system\\tools\\inventory.py --write\n"
                "  不是你换的：删掉那个目录，再跑一次 install.cmd。")

    def step_sync(self) -> None:
        say("== 生成三家客户端入口")
        self.run_tool(str(self.root / "system" / "tools" / "sync_skills.py"))

    def summary(self) -> None:
        reg = json.loads((self.root / "system" / "config" / "registry.json").read_text(encoding="utf-8"))["assets"]

        def present(row: dict) -> bool:
            p = self.root / row["path"]
            return p.is_file() and row["bytes"] > 0 and p.stat().st_size == row["bytes"]

        anchors = {k: v for k, v in reg.items() if k.startswith("anchor.")}
        engines = {k: reg[k] for k in ("tela", "sd", "ffmpeg", "ffprobe") if k in reg}
        models = [x for x in self.manifest["models"] if x["key"] in reg]
        have = [x for x in models if present(reg[x["key"]])]
        checked = [x for x in have if self.model_verified(x, self.root / x["path"])]
        lack_engines = [k for k, v in engines.items() if not present(v)]
        say("== 现在的状态")
        say(f"  引擎和媒体工具 {len(engines) - len(lack_engines)}/{len(engines)}（缺: {', '.join(lack_engines) or '无'}）")
        say(f"  模型 大小吻合 {len(have)}/{len(models)}，其中 SHA-256 核过 {len(checked)} 个")
        say(f"  角色母图 已登记 {sum(present(v) for v in anchors.values())}/{len(anchors)}")
        todo = []
        if lack_engines:
            todo.append("install.cmd 装运行环境和引擎")
        if len(checked) < len(models):
            todo.append("install.cmd -Models 装模型")
        if "anchor.head-flat" in anchors and not present(anchors["anchor.head-flat"]):
            todo.append("登记你自己的角色（INSTALL.md 第 5 节）")
        todo.append("第一次用显卡以前做工具卡（INSTALL.md 第 8 节）")
        todo.append(".\\LMV.cmd next 开工")
        say("  下一步：" + "  ".join(f"{'①②③④⑤'[i]} {t}" for i, t in enumerate(todo)))
        if "sd.q21fun" in reg and not present(reg["sd.q21fun"]):
            say("  sd.q21fun 是带结构控制补丁的 sd-cli，要自己编译（见 patches\\README.md）；没有它不能用骨架、深度控制。")

    def step_models(self) -> int:
        m = self.manifest
        reg = json.loads((self.root / "system" / "config" / "registry.json").read_text(encoding="utf-8"))["assets"]
        only = split_list(self.args.only) if self.args.only else None
        accept = split_list(self.args.accept_license)
        left: list[str] = []
        for g in m["license_groups"]:
            items = [x for x in m["models"] if x["group"] == g["id"] and (only is None or x["key"] in only)]
            todo = []
            for x in items:
                row = reg.get(x["key"]) or {}
                if (row.get("bytes"), row.get("sha256"), row.get("path")) != (x["bytes"], x["sha256"], x["path"]):
                    raise SystemExit(f"{x['key']}: 安装清单和登记表不一致，停。")
                p = self.root / x["path"]
                if p.is_file() and p.stat().st_size == x["bytes"]:
                    if self.model_verified(x, p):
                        continue
                    if self.dry:
                        say(f"  {x['key']}: 文件在、大小对，SHA-256 还没核过（正式运行时会核）")
                        continue
                    say(f"  核对已有文件 {x['key']}（{gib(x['bytes'])}）…")
                    if file_hash(p) != x["sha256"]:
                        raise SystemExit(f"{p}\n  大小对，SHA-256 不对，没有动它。删掉它再跑一次，安装器会重新下载。")
                    self.stamp_model(x, p)
                    say(f"  {x['key']}: SHA-256 一致")
                    continue
                todo.append(x)
            if not todo:
                continue
            need = sum(x["bytes"] for x in todo)
            say("")
            say(f"[{g['id']}] {g['title']}：{len(todo)} 个，{gib(need)}")
            say(f"  {g['note']}")
            for x in todo:
                say(f"  {x['key']:24s} {gib(x['bytes']):>10}  {x['use']}  <- {x['repo']}")
            if self.dry:
                continue
            if "all" not in accept and g["id"] not in accept:
                if not sys.stdin or not sys.stdin.isatty():
                    say(f"  没有确认，跳过。确认方式：-AcceptLicense {g['id']}")
                    left.append(g["id"])
                    continue
                try:
                    answer = input("  我读过这份许可并接受它的条件，下载这一组？[y/N] ")
                except EOFError:
                    answer = ""
                if answer.strip().lower() != "y":
                    say("  跳过。")
                    left.append(g["id"])
                    continue
            free = shutil.disk_usage(self.root).free
            if free < need + 5 * 2**30:
                raise SystemExit(f"磁盘剩余 {gib(free)}，这一组要 {gib(need)} 外加 5 GiB 余量，停。")
            for x in todo:
                say(f"  下载 {x['key']} …")
                p = self.fetch(x, self.root / x["path"])
                self.stamp_model(x, p)
                say(f"  {x['key']}: SHA-256 一致")
        if left:
            say("")
            say(f"还有 {len(left)} 组没下载（{', '.join(left)}）：没有确认许可。退出码 3。")
        return 3 if left else 0

    def step_character(self) -> None:
        a = self.args
        argv = [str(self.root / "system" / "tools" / "character.py"), "--dir", a.character, "--source", a.character_source, "--license", a.character_license]
        if a.confirm_rights:
            argv.append("--confirm-rights")
        if self.dry:
            argv.append("--dry-run")
        self.run_tool(*argv)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="九闸 NineGates 安装器（第二段）")
    ap.add_argument("--root", default=str(HERE.parent))
    ap.add_argument("--manifest", default=str(HERE / "manifest.json"))
    ap.add_argument("--cache", default="")
    ap.add_argument("--mirror", default="", help="从本地目录取安装包，不联网")
    ap.add_argument("--dry-run", action="store_true", help="只列清单，不联网、不下载、不写入")
    ap.add_argument("--check-urls", action="store_true", help="逐个问下载地址的文件总大小，和清单比；不下载文件")
    ap.add_argument("--keep-cache", action="store_true", help="装完保留安装包")
    ap.add_argument("--models", action="store_true", help="装模型（逐组确认许可）")
    ap.add_argument("--only", default="", help="只装这些模型键，逗号分隔（和 --models 一起用）")
    ap.add_argument("--accept-license", default="", help="已读并接受的许可组，逗号分隔；all 表示全部（和 --models 一起用）")
    ap.add_argument("--character", default="", help="登记角色母图的目录")
    ap.add_argument("--character-source", default="")
    ap.add_argument("--character-license", default="")
    ap.add_argument("--confirm-rights", action="store_true")
    args = ap.parse_args(argv)

    if args.dry_run and args.check_urls:
        usage("-DryRun 不联网，-CheckUrls 要联网问大小，两个不能一起用。")
    if (args.only or args.accept_license) and not args.models:
        usage("-Only 和 -AcceptLicense 要和 -Models 一起用。")
    ins = Installer(args)
    if args.models:
        keys = {x["key"] for x in ins.manifest["models"]}
        groups = {g["id"] for g in ins.manifest["license_groups"]}
        bad = sorted(split_list(args.only) - keys)
        if bad:
            usage(f"-Only 里有清单没有的模型键: {', '.join(bad)}。能用的: {', '.join(sorted(keys))}")
        bad = sorted(split_list(args.accept_license) - groups - {"all"})
        if bad:
            usage(f"-AcceptLicense 里有清单没有的许可组: {', '.join(bad)}。能用的: {', '.join(sorted(groups))}, all")
    if args.check_urls:
        return 1 if ins.check_urls() else 0
    if args.character:
        if not (args.character_source and args.character_license):
            usage("登记角色要同时给 -CharacterSource 和 -CharacterLicense")
        ins.step_character()
        return 0
    if args.models:
        rc = ins.step_models()
        if not ins.dry:
            ins.summary()
        return rc
    if ins.dry:
        ins.plan()
        return 0
    ins.step_wheels()
    ins.step_engines()
    ins.step_inventory()
    ins.step_sync()
    ins.summary()
    return 0


if __name__ == "__main__":
    sys.exit(main())
