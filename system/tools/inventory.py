"""Component inventories: compare what is installed with the two hash lists, or rebuild them.

    system\\python312\\python.exe -I -B -X utf8 system\\tools\\inventory.py            # compare only
    system\\python312\\python.exe -I -B -X utf8 system\\tools\\inventory.py --write    # rebuild

`system\\config\\bin-inventory.json` lists engine and media binaries (path -> SHA-256);
`system\\config\\qc-runtime.json` lists every file of the offline QC library.
`LMV.cmd` refuses to run a job when a listed file is missing or differs.

install.cmd calls `--write` once, right after it has checked every downloaded archive against
its pinned SHA-256. Run `--write` yourself only after you changed a component on purpose.

Python 3.12+, standard library only, UTF-8 without BOM, LF.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN_INVENTORY = ROOT / "system" / "config" / "bin-inventory.json"
QC_RUNTIME = ROOT / "system" / "config" / "qc-runtime.json"
QC_LIB = ROOT / "system" / "qc" / "lib312"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    tmp.replace(path)


def scan_qc() -> dict[str, str]:
    out: dict[str, str] = {}
    if not QC_LIB.is_dir():
        return out
    for p in sorted(QC_LIB.rglob("*")):
        if not p.is_file() or p.is_symlink() or "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        out[p.relative_to(QC_LIB).as_posix()] = sha256_file(p)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="核对或重建组件哈希清单")
    ap.add_argument("--write", action="store_true", help="用现在装着的文件重写两份清单")
    args = ap.parse_args(argv)

    listed: dict[str, str] = json.loads(BIN_INVENTORY.read_text(encoding="utf-8"))
    same = differ = missing = 0
    new_bin: dict[str, str] = {}
    for rel, want in listed.items():
        p = ROOT / rel
        if not p.is_file():
            missing += 1
            new_bin[rel] = want
            continue
        got = sha256_file(p)
        new_bin[rel] = got
        if got == want:
            same += 1
        else:
            differ += 1
            print(f"  [不同] {rel}")
    print(f"引擎与媒体组件: 一致 {same}，不同 {differ}，未安装 {missing}（共 {len(listed)}）")

    qc_listed = json.loads(QC_RUNTIME.read_text(encoding="utf-8"))
    qc_now = scan_qc()
    qc_same = sum(1 for k, v in qc_now.items() if qc_listed["paths"].get(k) == v)
    qc_gone = sum(1 for k in qc_listed["paths"] if k not in qc_now)
    print(f"质检库: 现有 {len(qc_now)} 个文件，与清单一致 {qc_same}，清单里有而现在没有 {qc_gone}")

    if args.write:
        write_json(BIN_INVENTORY, new_bin)
        if qc_now:
            qc_listed["paths"] = qc_now
            write_json(QC_RUNTIME, qc_listed)
        print("已重写清单。")
        return 0
    qc_differs = bool(qc_now) and (qc_same != len(qc_now) or qc_gone > 0)
    return 1 if differ or qc_differs else 0


if __name__ == "__main__":
    sys.exit(main())
