"""Write-guard check under two site policies. Creates nothing; exit code 0 when every case holds.

    system\\python312\\python.exe -I -B -X utf8 system\\skills\\live-action-mv\\evals\\test_site_policy.py

1. default policy (an empty site.json): only the workspace boundary and the built-in folders protect.
2. test policy (site.test.json): the listed drives, folders, name fragments and prefixes are refused too.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
FILE_GUARDS = (
    ("beats", "_assert_writable_output"),
    ("subs", "_assert_writable_output"),
    ("matte", "_assert_safe_write_path"),
    ("mg", "_assert_safe_write_path"),
    ("render_shot", "_assert_safe_write_path"),
    ("track", "_assert_safe_write_path"),
)


def child(mode: str) -> int:
    sys.path.insert(0, str(ROOT / "system" / "tools"))
    sys.path.insert(0, str(ROOT / "system" / "qc" / "lib312"))
    import importlib

    import site_policy

    inside = ROOT / "var" / "jobs" / "PolicyProbe" / "out.wav"
    by_dir = ROOT / "DEMO" / "take" / "out.wav"
    by_prefix = ROOT / "var" / "jobs" / "SONG-probe" / "out.wav"
    by_fragment = ROOT / "var" / "jobs" / "a_lora_runs_b" / "out.wav"
    outside = ROOT.parent / "outside_policy_probe" / "out.wav"
    builtin = ROOT / "system" / "probe" / "out.wav"
    other_drive = next((f"{d}\\policy_probe\\out.wav" for d in ("C:", "E:", "F:") if d[0] != site_policy.WORKSPACE_LETTER), None)

    strict = mode == "test"
    cases = [
        ("工作区内的作业目录", inside, True),
        ("工作区以外", outside, False),
        ("内置只读目录 system", builtin, False),
        ("策略列出的目录 DEMO", by_dir, not strict),
        ("策略列出的前缀 SONG-", by_prefix, not strict),
        ("策略列出的片段 lora_runs", by_fragment, not strict),
    ]
    if other_drive:
        cases.append(("别的盘", Path(other_drive), False))

    bad: list[str] = []
    total = 0
    for mod_name, fn_name in FILE_GUARDS:
        guard = getattr(importlib.import_module(mod_name), fn_name)
        for label, target, want_ok in cases:
            total += 1
            try:
                guard(target)
                got_ok = True
            except (ValueError, PermissionError):
                got_ok = False
            if got_ok != want_ok:
                bad.append(f"{mod_name}.{fn_name} · {label}: 期望{'放行' if want_ok else '拦下'}，实际{'放行' if got_ok else '拦下'}")
    want_drives = ("C:", "E:", "F:") if strict else ()
    want_drives = tuple(d for d in want_drives if d[0] != site_policy.WORKSPACE_LETTER)
    total += 1
    if site_policy.DRIVES != want_drives:
        bad.append(f"保护盘应为 {want_drives}，实际 {site_policy.DRIVES}")
    print(json.dumps({"mode": mode, "cases": total, "failed": bad}, ensure_ascii=False))
    return 1 if bad else 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        return child(sys.argv[2])
    probes = [ROOT / "var" / "jobs" / "PolicyProbe", ROOT / "DEMO", ROOT.parent / "outside_policy_probe", ROOT / "system" / "probe"]
    existed = [p.exists() for p in probes]
    rc = 0
    for mode, policy in (("default", HERE / "site.default.json"), ("test", HERE / "site.test.json")):
        env = dict(os.environ)
        env["LMV_SITE_POLICY"] = str(policy)
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--child", mode],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(ROOT),
        )
        line = (proc.stdout or "").strip().splitlines()[-1:] or [""]
        try:
            rep = json.loads(line[0])
        except json.JSONDecodeError:
            print(f"[{mode}] 没跑起来: {(proc.stderr or proc.stdout).strip()[-600:]}")
            rc = 1
            continue
        state = "PASS" if not rep["failed"] and proc.returncode == 0 else "FAIL"
        print(f"[{mode:7s}] {state}  {rep['cases'] - len(rep['failed'])}/{rep['cases']}")
        for item in rep["failed"]:
            print("    !", item)
        rc = rc or (0 if state == "PASS" else 1)
    created = [str(p) for p, was in zip(probes, existed) if p.exists() and not was]
    if created:
        print("! 检查不该建目录，却多出:", created)
        rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
