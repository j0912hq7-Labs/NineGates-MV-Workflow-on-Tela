#!/usr/bin/env python3
"""核对这个仓库的文件有没有被改动或下坏。只用标准库，Python 3.8 以上都能跑。

    python verify.py            逐个文件核对 SHA256SUMS.txt
    python verify.py --strict   安装器会改的那几个登记文件也必须和清单一致（刚克隆下来时用）
    python verify.py --write    重写 SHA256SUMS.txt（维护者发布前用）

它查什么：
  1. SHA256SUMS.txt 里列的每个文件都在，SHA-256 和清单一致；
  2. 清单里没有重复的路径，没有跑出仓库的路径；
  3. 仓库里该进清单的文件，有没有哪个不在清单里（只提示，不算失败）。

它不查什么：
  模型、引擎、Python 运行库和 wheel。那些由安装器下载，各自的哈希记在
  install/manifest.json 和 system/config/registry.json 里，用 `.\\LMV.cmd check --all --sha` 核对。

安装和登记角色会改下面 MUTABLE 里的文件，这是正常的；不加 --strict 时它们只提示。

退出码：0 全部一致；1 有文件缺失或不一致；2 清单本身有问题或参数不对。
"""
import argparse
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SUMS = "SHA256SUMS.txt"

# 安装器、角色登记、组件清点会改写的文件，以及留给你自己改的站点策略。
MUTABLE = {
    "system/config/registry.json",
    "system/config/models.lock.json",
    "system/config/bin-inventory.json",
    "system/config/qc-runtime.json",
    "system/config/site.json",
    "system/config/character.json",
    "system/config/recipes.json",
    "system/config/readers.json",
    "system/skills/live-action-mv/data/recipes.json",
    "system/skills/live-action-mv/data/licenses.json",
}

# 不进仓库的目录：安装器装的东西和你自己的素材、作业、成片。和 .gitignore 保持一致。
SKIP_DIRS = {
    ".git", "__pycache__",
    "system/python312", "system/qc", "system/media", "system/tela", "system/still",
    "assets", "projects", "var", "archive",
}


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tracked_files():
    """仓库里该进清单的文件，相对路径，正斜杠，按字节序排好。"""
    out = []
    for base, dirs, files in os.walk(ROOT):
        rel_base = os.path.relpath(base, ROOT).replace("\\", "/")
        rel_base = "" if rel_base == "." else rel_base
        keep = []
        for d in dirs:
            rel = (rel_base + "/" + d) if rel_base else d
            if d in (".git", "__pycache__") or rel in SKIP_DIRS:
                continue
            keep.append(d)
        dirs[:] = keep
        for name in files:
            rel = (rel_base + "/" + name) if rel_base else name
            if rel in (SUMS, "system/config/tools-lock.json") or name.endswith(".pyc"):
                continue
            out.append(rel)
    return sorted(out)


def read_sums():
    path = os.path.join(ROOT, SUMS)
    if not os.path.isfile(path):
        print("没有找到 " + SUMS + "，没法核对。")
        sys.exit(2)
    rows, seen = [], set()
    with open(path, "r", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip("\r\n")
            if not line or line.startswith("#"):
                continue
            digest, sep, rel = line.partition("  ")
            ok = (sep and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest))
            if not ok:
                print("{} 第 {} 行看不懂：{!r}".format(SUMS, n, line[:80]))
                sys.exit(2)
            parts = rel.split("/")
            if rel.startswith("/") or "\\" in rel or ":" in rel or ".." in parts or "" in parts:
                print("{} 第 {} 行的路径不在仓库里：{!r}".format(SUMS, n, rel))
                sys.exit(2)
            if rel in seen:
                print("{} 第 {} 行重复：{}".format(SUMS, n, rel))
                sys.exit(2)
            seen.add(rel)
            rows.append((digest, rel))
    if not rows:
        print(SUMS + " 是空的。")
        sys.exit(2)
    return rows


def write_sums():
    files = tracked_files()
    with open(os.path.join(ROOT, SUMS), "w", encoding="utf-8", newline="\n") as f:
        for rel in files:
            f.write("{}  {}\n".format(sha256_of(os.path.join(ROOT, rel)), rel))
    print("写好 {}：{} 个文件。".format(SUMS, len(files)))
    return 0


def check(strict):
    rows = read_sums()
    missing, changed, touched = [], [], []
    for digest, rel in rows:
        path = os.path.join(ROOT, *rel.split("/"))
        if not os.path.isfile(path):
            missing.append(rel)
        elif sha256_of(path) != digest:
            (changed if (strict or rel not in MUTABLE) else touched).append(rel)
    listed = {rel for _, rel in rows}
    extra = [rel for rel in tracked_files() if rel not in listed]

    for rel in missing:
        print("缺失    " + rel)
    for rel in changed:
        print("不一致  " + rel)
    for rel in touched:
        print("已改动  " + rel + "（安装或登记会改它，正常）")
    for rel in extra:
        print("清单外  " + rel + "（不在清单里，只提示）")

    bad = len(missing) + len(changed)
    print("核对了 {} 个文件：一致 {}，缺失 {}，不一致 {}，安装后改动 {}，清单外 {}。".format(
        len(rows), len(rows) - bad - len(touched), len(missing), len(changed), len(touched), len(extra)))
    if bad:
        print("有文件缺失或不一致。重新克隆或重新下载；如果是你自己改的，可以不管。")
        return 1
    if touched or extra:
        print("清单里的文件没有缺失，也没有被改坏；另有 {} 个安装或登记后改动过，{} 个不在清单里（上面列了）。".format(len(touched), len(extra)))
        print("刚克隆下来、还没安装时想要“逐字节一致”的结论，用 --strict。")
    else:
        print("仓库文件和清单一致。")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="核对仓库文件和 SHA256SUMS.txt 是否一致")
    ap.add_argument("--strict", action="store_true", help="安装器会改的登记文件也必须一致")
    ap.add_argument("--write", action="store_true", help="重写 SHA256SUMS.txt（维护者用）")
    args = ap.parse_args(argv)
    if args.write and args.strict:
        ap.error("--write 和 --strict 不能一起用")
    return write_sums() if args.write else check(args.strict)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main())
