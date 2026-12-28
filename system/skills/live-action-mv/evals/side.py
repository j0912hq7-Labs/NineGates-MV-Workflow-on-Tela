"""Run test programs side by side without filling the machine.

On 2026-12-23 the computer went down three times while tests ran: twice with some twenty walks at once, and once more
with only three small programs. Nobody knows the cause yet, so one test program works at a time: each takes a turn first,
and there are LIMIT turns for the whole computer, whoever starts the programs and from whichever copy of the tools.
"""
from __future__ import annotations

import msvcrt
import os
from pathlib import Path
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

LIMIT = 1
QUIET = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
_TURNS = next(p for p in reversed(Path(__file__).resolve().parents) if (p / 'LMV.cmd').is_file()) / 'var/cache/turns'
_mine: list = []


def turn() -> None:
    """Wait for a free turn and keep it until this program ends; Windows gives it back even when the program dies.

    Only a program that works itself takes one. One that starts others and waits for them must not, or all of them would wait.
    """
    if _mine:
        return
    _TURNS.mkdir(parents=True, exist_ok=True)
    files = [(_TURNS / str(n)).open('a+b') for n in range(LIMIT)]
    while True:
        for handle in files:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                continue
            _mine.append(handle)
            return
        time.sleep(0.3)


def run(argvs: list[list[str]], limit: int = LIMIT) -> list[tuple[int, str]]:
    """(exit code, output) of each program, in the order asked."""
    def one(argv: list[str]) -> tuple[int, str]:
        done = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', creationflags=QUIET)
        return done.returncode, done.stdout
    with ThreadPoolExecutor(limit) as pool:
        return list(pool.map(one, argvs))
