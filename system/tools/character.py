"""Register your own character: copy the eight identity stills into the workspace and
write their size, SHA-256, source and licence into the three ledgers.

    system\\python312\\python.exe -I -B -X utf8 system\\tools\\character.py --dir <folder> ^
        --source "<where the stills came from>" --license "<your licence note>" --confirm-rights

The folder holds PNG files named after the slots (CANON-HEAD-FLAT.png is required):

    CANON-HEAD-FLAT.png   CANON-BODY-FRONT.png   CANON-BODY-UPPER.png   CANON-BODY-BACK.png
    CANON-BODY-3Q-LEFT.png   CANON-BODY-3Q-RIGHT.png   CANON-BODY-LEFT90.png   CANON-BODY-RIGHT90.png

--confirm-rights states that the character is an adult virtual person you created, or an adult
who gave written consent. Without it nothing is written.

Optional identity LoRA:  --lora <file.safetensors> --lora-source "..." --lora-license "..." [--trigger <word>]

Optional words for the prompts (short English phrases, kept in system\\config\\character.json):
    --who "adult female singer"  --cheeks "..."  --chin "..."  --eyes "..."  --skin "..."
Left out, the prompts use neutral words and the looks come from the stills alone.

Python 3.12+, standard library only, UTF-8 without BOM, LF.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "system" / "config" / "registry.json"
LOCK = ROOT / "system" / "config" / "models.lock.json"
WORDS = ROOT / "system" / "config" / "character.json"
RECIPES = (ROOT / "system" / "config" / "recipes.json", ROOT / "system" / "skills" / "live-action-mv" / "data" / "recipes.json")
ABOUT = ("who", "cheeks", "chin", "eyes", "skin")
LICENSES = ROOT / "system" / "skills" / "live-action-mv" / "data" / "licenses.json"
LORA_KEY = "image.id3250"
RELEASE_VALUES = ("可", "待核", "不可")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    tmp.replace(path)


def plan(args: argparse.Namespace, registry: dict) -> list[dict]:
    src_dir = Path(args.dir).resolve()
    if not src_dir.is_dir():
        raise SystemExit(f"找不到目录: {src_dir}")
    jobs: list[dict] = []
    for key, row in sorted(registry["assets"].items()):
        if not key.startswith("anchor."):
            continue
        dest = ROOT / row["path"]
        src = src_dir / dest.name
        if not src.is_file():
            if key == "anchor.head-flat":
                raise SystemExit(f"缺少必需的正脸母图: {src}")
            print(f"  [跳过] {key}: 目录里没有 {dest.name}")
            continue
        with src.open("rb") as fh:
            if fh.read(8) != PNG_MAGIC:
                raise SystemExit(f"不是 PNG 文件: {src}")
        jobs.append({"key": key, "src": src, "dest": dest, "source": args.source, "license": args.license, "release_ok": args.release_ok})
    if args.lora:
        src = Path(args.lora).resolve()
        if not src.is_file() or src.suffix.lower() != ".safetensors":
            raise SystemExit(f"--lora 要指向一个 .safetensors 文件: {src}")
        if not (args.lora_source and args.lora_license):
            raise SystemExit("登记 LoRA 要同时给 --lora-source 和 --lora-license")
        jobs.append({"key": LORA_KEY, "src": src, "dest": ROOT / registry["assets"][LORA_KEY]["path"],
                     "source": args.lora_source, "license": args.lora_license, "release_ok": args.lora_release_ok})
    return jobs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="登记你自己的角色母图（和可选的角色 LoRA）")
    ap.add_argument("--dir", required=True, help="放着 CANON-*.png 的目录")
    ap.add_argument("--source", required=True, help="母图来源，例如 “自己拍摄” 或 “某生图平台，2027-01-05 生成”")
    ap.add_argument("--license", required=True, help="许可说明，例如 “本人创作，保留全部权利”")
    ap.add_argument("--release-ok", choices=RELEASE_VALUES, default="待核", help="能否用于给别人看的片子；拿不准就留 待核")
    ap.add_argument("--confirm-rights", action="store_true", help="确认角色是你自创的成年虚拟人物，或本人书面同意的成年人")
    ap.add_argument("--lora", default="", help="可选：角色 LoRA 的 .safetensors")
    ap.add_argument("--lora-source", default="")
    ap.add_argument("--lora-license", default="")
    ap.add_argument("--lora-release-ok", choices=RELEASE_VALUES, default="不可")
    ap.add_argument("--trigger", default="", help="可选：LoRA 的触发词，写进 recipes.json 的 trigger_token")
    for name, what in zip(ABOUT, ("怎么称呼，例如 adult female singer", "脸颊", "下巴", "眼睛", "皮肤")):
        ap.add_argument(f"--{name}", default=None, help=f"可选：提示词里写的{what}，英文短语")
    ap.add_argument("--replace", action="store_true", help="工作区里已有不同内容的同名文件时覆盖")
    ap.add_argument("--dry-run", action="store_true", help="只列出要做的事，不复制也不改登记表")
    args = ap.parse_args(argv)

    if not args.confirm_rights:
        print("没有 --confirm-rights，不登记。角色只能是你自创的成年虚拟人物，或本人书面同意的成年人。")
        return 2

    said = {k: v.strip() for k in ABOUT if (v := getattr(args, k)) is not None}
    if bad := [k for k, v in said.items() if not v.isascii() or any(c in v for c in ".;<>\n")]:
        raise SystemExit(f"--{bad[0]} 要写一个英文短语，不带句号、分号和尖括号")
    if args.trigger and not (args.lora and args.trigger.replace("_", "").isalnum() and args.trigger.isascii()):
        raise SystemExit("--trigger 要和 --lora 一起用，只能有英文字母、数字和下划线")

    registry, lock, licenses = read_json(REGISTRY), read_json(LOCK), read_json(LICENSES)
    jobs = plan(args, registry)
    for job in jobs:
        job["bytes"] = job["src"].stat().st_size
        job["sha256"] = sha256_file(job["src"])
        dest: Path = job["dest"]
        if dest.is_file() and sha256_file(dest) != job["sha256"] and not args.replace:
            raise SystemExit(f"{dest} 已存在且内容不同；确认要换就加 --replace")
        print(f"  [{'预演' if args.dry_run else '登记'}] {job['key']}: {job['bytes']} 字节  sha256 {job['sha256'][:16]}…  -> {dest.relative_to(ROOT)}")
    if args.dry_run:
        print(f"预演结束：{len(jobs)} 项，什么都没写。")
        return 0

    for job in jobs:
        dest = job["dest"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not (dest.is_file() and sha256_file(dest) == job["sha256"]):
            shutil.copyfile(job["src"], dest)
        if sha256_file(dest) != job["sha256"]:
            raise SystemExit(f"复制后校验不一致: {dest}")
        fields = {"bytes": job["bytes"], "sha256": job["sha256"], "source": job["source"], "license": job["license"], "release_ok": job["release_ok"]}
        registry["assets"][job["key"]].update(fields)
        lock["registry_locks"][job["key"]].update(fields)
        lic_row = licenses["registry_assets"][job["key"]]
        lic_row.update(fields)
        lic_row["conditions"] = "登记人自述；用于公开发布前请自己核对许可原文。"
        lic_row["verified_level"] = "B"
    write_json(REGISTRY, registry)
    write_json(LOCK, lock)
    write_json(LICENSES, licenses)
    if said:
        write_json(WORDS, {**read_json(WORDS), **said})
    if args.trigger:
        for path in RECIPES:
            recipes = read_json(path)
            recipes["still"]["trigger_token"] = args.trigger
            write_json(path, recipes)
    print(f"已登记 {len(jobs)} 项。接着跑 .\\LMV.cmd doctor 核对。改过登记表以后，要重新跑 .\\LMV.cmd evals，再让用户在卡上认一次工具。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
