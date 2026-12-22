"""LMV 7.0 GPU lock, system resource checks, workspace-only temp env, and Win32 Job Object runner.

Stdlib only, Windows Python 3.12+, UTF-8 LF. Never writes outside <LMV> and never kills
processes not spawned inside its own Win32 Job Object.
"""
from __future__ import annotations

import sys as _site_sys  # site policy: drives and folders that stay read-only (system\config\site.json)
from pathlib import Path as _site_Path

if str(_site_Path(__file__).resolve().parent) not in _site_sys.path:
    _site_sys.path.insert(0, str(_site_Path(__file__).resolve().parent))
import site_policy  # noqa: E402


import ctypes
from ctypes import wintypes as w
import datetime
import json
import msvcrt
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import time
from typing import Any, Callable, Mapping, Sequence

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
MIN_SYSTEM_DRIVE_MIB = 4096  # Hard Rule 18: C: free space floor (4 GiB)
UNOWNED_VRAM_THRESHOLD_MIB = 2048  # Hard Rule 17: warn when >2 GiB VRAM used without gpu.lock

# Win32 constants
HANDLE_FLAG_INHERIT = 0x00000001
STARTF_USESTDHANDLES = 0x00000100
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectBasicAccountingInformation = 1
JobObjectBasicProcessIdList = 3
JobObjectExtendedLimitInformation = 9

WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
STILL_ACTIVE = 259

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_APPEND_DATA = 0x00000004
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
FILE_ATTRIBUTE_NORMAL = 0x00000080
FILE_END = 2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
DUPLICATE_SAME_ACCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x00001000
SYNCHRONIZE = 0x00100000
PDH_FMT_LARGE = 0x00000400


class GpuLockBusyError(RuntimeError):
    """Raised when var/gpu.lock is actively held by another OS handle."""


class JobResult(dict):
    """Dict-compatible result from run_in_job supporting attribute access as well."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


# Win32 Structures
class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", w.DWORD),
        ("lpSecurityDescriptor", w.LPVOID),
        ("bInheritHandle", w.BOOL),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("lpReserved", w.LPWSTR),
        ("lpDesktop", w.LPWSTR),
        ("lpTitle", w.LPWSTR),
        ("dwX", w.DWORD),
        ("dwY", w.DWORD),
        ("dwXSize", w.DWORD),
        ("dwYSize", w.DWORD),
        ("dwXCountChars", w.DWORD),
        ("dwYCountChars", w.DWORD),
        ("dwFillAttribute", w.DWORD),
        ("dwFlags", w.DWORD),
        ("wShowWindow", w.WORD),
        ("cbReserved2", w.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", w.HANDLE),
        ("hStdOutput", w.HANDLE),
        ("hStdError", w.HANDLE),
    ]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ("StartupInfo", STARTUPINFOW),
        ("lpAttributeList", w.LPVOID),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", w.HANDLE),
        ("hThread", w.HANDLE),
        ("dwProcessId", w.DWORD),
        ("dwThreadId", w.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", w.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", w.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", w.DWORD),
        ("SchedulingClass", w.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", w.DWORD),
        ("TotalProcesses", w.DWORD),
        ("ActiveProcesses", w.DWORD),
        ("TotalTerminatedProcesses", w.DWORD),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", w.DWORD),
        ("dwMemoryLoad", w.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _PDH_VALUE_UNION(ctypes.Union):
    _fields_ = [
        ("longValue", w.LONG),
        ("doubleValue", ctypes.c_double),
        ("largeValue", ctypes.c_int64),
        ("AnsiStringValue", ctypes.c_char_p),
        ("WideStringValue", w.LPCWSTR),
    ]


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [
        ("CStatus", w.DWORD),
        ("u", _PDH_VALUE_UNION),
    ]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [
        ("szName", w.LPWSTR),
        ("FmtValue", _PDH_FMT_COUNTERVALUE),
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

_k32.CreateJobObjectW.argtypes = [ ctypes.POINTER(SECURITY_ATTRIBUTES), w.LPCWSTR ]
_k32.CreateJobObjectW.restype = w.HANDLE

_k32.SetInformationJobObject.argtypes = [ w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD ]
_k32.SetInformationJobObject.restype = w.BOOL

_k32.QueryInformationJobObject.argtypes = [ w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD) ]
_k32.QueryInformationJobObject.restype = w.BOOL

_k32.AssignProcessToJobObject.argtypes = [ w.HANDLE, w.HANDLE ]
_k32.AssignProcessToJobObject.restype = w.BOOL

_k32.TerminateJobObject.argtypes = [ w.HANDLE, w.UINT ]
_k32.TerminateJobObject.restype = w.BOOL

_k32.InitializeProcThreadAttributeList.argtypes = [ w.LPVOID, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t) ]
_k32.InitializeProcThreadAttributeList.restype = w.BOOL

_k32.UpdateProcThreadAttribute.argtypes = [
    w.LPVOID,
    w.DWORD,
    ctypes.c_size_t,
    w.LPVOID,
    ctypes.c_size_t,
    w.LPVOID,
    ctypes.POINTER(ctypes.c_size_t),
]
_k32.UpdateProcThreadAttribute.restype = w.BOOL

_k32.DeleteProcThreadAttributeList.argtypes = [ w.LPVOID ]
_k32.DeleteProcThreadAttributeList.restype = None

_k32.CreateProcessW.argtypes = [
    w.LPCWSTR,
    w.LPWSTR,
    ctypes.POINTER(SECURITY_ATTRIBUTES),
    ctypes.POINTER(SECURITY_ATTRIBUTES),
    w.BOOL,
    w.DWORD,
    w.LPVOID,
    w.LPCWSTR,
    w.LPVOID,
    ctypes.POINTER(PROCESS_INFORMATION),
]
_k32.CreateProcessW.restype = w.BOOL

_k32.ResumeThread.argtypes = [ w.HANDLE ]
_k32.ResumeThread.restype = w.DWORD

_k32.TerminateProcess.argtypes = [ w.HANDLE, w.UINT ]
_k32.TerminateProcess.restype = w.BOOL

_k32.WaitForSingleObject.argtypes = [ w.HANDLE, w.DWORD ]
_k32.WaitForSingleObject.restype = w.DWORD

_k32.GetExitCodeProcess.argtypes = [ w.HANDLE, ctypes.POINTER(w.DWORD) ]
_k32.GetExitCodeProcess.restype = w.BOOL

_k32.CreateFileW.argtypes = [
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    ctypes.POINTER(SECURITY_ATTRIBUTES),
    w.DWORD,
    w.DWORD,
    w.HANDLE,
]
_k32.CreateFileW.restype = w.HANDLE

_k32.SetFilePointerEx.argtypes = [ w.HANDLE, ctypes.c_int64, ctypes.POINTER(ctypes.c_int64), w.DWORD ]
_k32.SetFilePointerEx.restype = w.BOOL

_k32.DuplicateHandle.argtypes = [
    w.HANDLE,
    w.HANDLE,
    w.HANDLE,
    ctypes.POINTER(w.HANDLE),
    w.DWORD,
    w.BOOL,
    w.DWORD,
]
_k32.DuplicateHandle.restype = w.BOOL

_k32.GetCurrentProcess.argtypes = []
_k32.GetCurrentProcess.restype = w.HANDLE

_k32.SetHandleInformation.argtypes = [ w.HANDLE, w.DWORD, w.DWORD ]
_k32.SetHandleInformation.restype = w.BOOL

_k32.OpenProcess.argtypes = [ w.DWORD, w.BOOL, w.DWORD ]
_k32.OpenProcess.restype = w.HANDLE

_k32.QueryFullProcessImageNameW.argtypes = [ w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD) ]
_k32.QueryFullProcessImageNameW.restype = w.BOOL

_k32.CloseHandle.argtypes = [ w.HANDLE ]
_k32.CloseHandle.restype = w.BOOL

_k32.GlobalMemoryStatusEx.argtypes = [ ctypes.POINTER(MEMORYSTATUSEX) ]
_k32.GlobalMemoryStatusEx.restype = w.BOOL


def _win_err(context: str) -> OSError:
    code = ctypes.get_last_error()
    return ctypes.WinError(code, f"{context} (WinError {code})")


def is_pid_alive(pid: int) -> bool:
    """Return True if a Windows process with `pid` currently exists and has not exited."""
    if pid <= 0:
        return False
    h = _k32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if not h:
        return False
    try:
        return _k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
    finally:
        _k32.CloseHandle(h)


_REDIRECTED_CACHE_ENV_KEYS: frozenset[str] = frozenset(
    {
        "TEMP",
        "TMP",
        "TMPDIR",
        "MPLCONFIGDIR",
        "XDG_CACHE_HOME",
        "PIP_CACHE_DIR",
        "CUDA_CACHE_PATH",
        "HF_HOME",
        "TORCH_HOME",
    }
)


def temp_env(
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Ensure <LMV>\\var\\cache\\{tmp,mpl,xdg,pip,cuda,hf,torch} exist and route temp/cache env vars there."""
    raw_root = str(root).strip()
    raw_drive = os.path.splitdrive(os.path.abspath(raw_root))[0].upper()
    if raw_drive in site_policy.DRIVES:
        raise ValueError(f"严禁在受保护盘符 {raw_drive} 上创建缓存/临时目录: {raw_root} (Hard Rule 19)")
    root_path = Path(raw_root).resolve()
    if root_path.drive.upper() in site_policy.DRIVES:
        raise ValueError(f"缓存根目录解析后落在禁止盘符 {root_path.drive}: {root_path} (Hard Rule 19)")
    cache_dir = root_path / "var" / "cache"
    tmp_dir = cache_dir / "tmp"
    mpl_dir = cache_dir / "mpl"
    xdg_dir = cache_dir / "xdg"
    cuda_dir = cache_dir / "cuda"
    hf_dir = cache_dir / "hf"
    torch_dir = cache_dir / "torch"
    pip_dir = cache_dir / "pip"
    for d in (tmp_dir, mpl_dir, xdg_dir, cuda_dir, hf_dir, torch_dir, pip_dir):
        d.mkdir(parents=True, exist_ok=True)
    source_env = os.environ if base_env is None else base_env
    env = {
        str(k): str(v)
        for k, v in source_env.items()
        if str(k).upper() not in _REDIRECTED_CACHE_ENV_KEYS
    }
    tmp_str = str(tmp_dir)
    env["TEMP"] = tmp_str
    env["TMP"] = tmp_str
    env["TMPDIR"] = tmp_str
    env["MPLCONFIGDIR"] = str(mpl_dir)
    env["XDG_CACHE_HOME"] = str(xdg_dir)
    env["PIP_CACHE_DIR"] = str(pip_dir)
    env["CUDA_CACHE_PATH"] = str(cuda_dir)
    env["HF_HOME"] = str(hf_dir)
    env["TORCH_HOME"] = str(torch_dir)
    return env


def system_resources(
    root: str | os.PathLike[str] = DEFAULT_ROOT,
    *,
    enforce: bool = True,
    min_system_mib: int = MIN_SYSTEM_DRIVE_MIB,
    system_drive: str | os.PathLike[str] | None = None,
) -> dict[str, int]:
    """Return free MiB for `ram`, `commit`, `workspace` (D:), and `system` (C:).

    Enforces `system >= 4096` MiB (4 GiB C: floor, Hard Rule 18) when `enforce=True`.
    """
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(mem)
    if not _k32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        raise _win_err("GlobalMemoryStatusEx")

    root_path = Path(root).resolve()
    probe_workspace = root_path if root_path.exists() else Path(root_path.anchor)
    sys_drive_path = (
        Path(system_drive)
        if system_drive is not None
        else Path(os.environ.get("SystemDrive", "C:") + "\\")
    )

    info = {
        "ram": int(mem.ullAvailPhys // (1024 * 1024)),
        "commit": int(mem.ullAvailPageFile // (1024 * 1024)),
        "workspace": int(shutil.disk_usage(probe_workspace).free // (1024 * 1024)),
        "system": int(shutil.disk_usage(sys_drive_path).free // (1024 * 1024)),
    }
    if enforce and info["system"] < min_system_mib:
        raise RuntimeError(
            f"系统盘剩余空间低于硬规则 18 下限: {info['system']} MiB < {min_system_mib} MiB"
        )
    return info


def _process_image_name(pid: int) -> str:
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        sz = w.DWORD(len(buf))
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return buf.value
        return ""
    finally:
        _k32.CloseHandle(h)


def list_gpu_processes(min_mib: float = 1.0) -> list[dict[str, Any]]:
    """Query Windows PDH `\\GPU Process Memory(*)\\Dedicated Usage` without killing anything."""
    by_pid: dict[int, int] = {}
    try:
        pdh = ctypes.WinDLL("pdh")
        pdh.PdhOpenQueryW.argtypes = [ w.LPCWSTR, w.LPVOID, ctypes.POINTER(w.HANDLE) ]
        pdh.PdhOpenQueryW.restype = w.LONG
        pdh.PdhAddEnglishCounterW.argtypes = [ w.HANDLE, w.LPCWSTR, w.LPVOID, ctypes.POINTER(w.HANDLE) ]
        pdh.PdhAddEnglishCounterW.restype = w.LONG
        pdh.PdhCollectQueryData.argtypes = [ w.HANDLE ]
        pdh.PdhCollectQueryData.restype = w.LONG
        pdh.PdhGetFormattedCounterArrayW.argtypes = [
            w.HANDLE,
            w.DWORD,
            ctypes.POINTER(w.DWORD),
            ctypes.POINTER(w.DWORD),
            w.LPVOID,
        ]
        pdh.PdhGetFormattedCounterArrayW.restype = w.LONG
        pdh.PdhCloseQuery.argtypes = [ w.HANDLE ]
        pdh.PdhCloseQuery.restype = w.LONG

        hq = w.HANDLE()
        hc = w.HANDLE()
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(hq)) == 0:
            try:
                if (
                    pdh.PdhAddEnglishCounterW(
                        hq,
                        r"\GPU Process Memory(*)\Dedicated Usage",
                        None,
                        ctypes.byref(hc),
                    )
                    == 0
                    and pdh.PdhCollectQueryData(hq) == 0
                ):
                    buf_size = w.DWORD(0)
                    item_count = w.DWORD(0)
                    pdh.PdhGetFormattedCounterArrayW(
                        hc,
                        PDH_FMT_LARGE,
                        ctypes.byref(buf_size),
                        ctypes.byref(item_count),
                        None,
                    )
                    if buf_size.value > 0:
                        raw_buf = (ctypes.c_byte * buf_size.value)()
                        if (
                            pdh.PdhGetFormattedCounterArrayW(
                                hc,
                                PDH_FMT_LARGE,
                                ctypes.byref(buf_size),
                                ctypes.byref(item_count),
                                raw_buf,
                            )
                            == 0
                        ):
                            items = ctypes.cast(
                                raw_buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W)
                            )
                            for idx in range(item_count.value):
                                inst = items[idx].szName or ""
                                m = re.match(r"pid_(\d+)_", inst)
                                val = int(items[idx].FmtValue.u.largeValue)
                                if m and val > 0:
                                    pid = int(m.group(1))
                                    by_pid[pid] = by_pid.get(pid, 0) + val
            finally:
                pdh.PdhCloseQuery(hq)
    except OSError:
        pass

    results: list[dict[str, Any]] = []
    for pid, used_bytes in sorted(by_pid.items(), key=lambda kv: -kv[1]):
        mib = round(used_bytes / (1024.0 * 1024.0), 1)
        if mib < min_mib:
            continue
        exe = _process_image_name(pid)
        results.append(
            {
                "pid": pid,
                "name": os.path.basename(exe) if exe else f"pid_{pid}",
                "exe": exe,
                "vram_mib": mib,
            }
        )

    if results:
        return results

    # Fallback: nvidia-smi compute apps list (note WDDM may report [N/A] for used_gpu_memory)
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            proc = sp.run(
                [
                    smi,
                    "--query-compute-apps=pid,process_name,used_gpu_memory",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=CREATE_NO_WINDOW,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 2 and parts[0].isdigit():
                        pid = int(parts[0])
                        exe = parts[1]
                        mem_raw = parts[2] if len(parts) > 2 else ""
                        try:
                            mib_val: float | None = round(float(mem_raw), 1)
                        except ValueError:
                            mib_val = None
                        results.append(
                            {
                                "pid": pid,
                                "name": os.path.basename(exe) if exe else f"pid_{pid}",
                                "exe": exe,
                                "vram_mib": mib_val,
                            }
                        )
        except (OSError, sp.SubprocessError):
            pass
    return results


_UNSET = object()


class GpuLock:
    """System file lock on `var\\gpu.lock` via `msvcrt.locking(LK_NBLCK)`.

    Byte 0 is reserved for the mandatory OS byte-range lock (`0x20` space).
    Bytes 1..N store a single UTF-8 JSON metadata line (`host`, `pid`, `start_utc`, `job`)
    for `status` display only. Lock ownership is NEVER determined from metadata.
    """

    def __init__(
        self,
        lock_path: str | os.PathLike[str] | None = None,
        host: str = "lmv",
        job: str = "unknown",
        *,
        wait: bool = False,
        poll_s: float = 0.5,
        wait_timeout: float | None = None,
        teardown_grace_s: float = 0.5,
    ) -> None:
        self.lock_path = (
            Path(lock_path)
            if lock_path is not None
            else (DEFAULT_ROOT / "var" / "gpu.lock")
        )
        self.host = str(host)
        self.job = str(job)
        self.wait = bool(wait)
        self.poll_s = float(poll_s)
        self.wait_timeout = wait_timeout
        self.teardown_grace_s = float(teardown_grace_s)
        self._fd: int | None = None
        self.metadata: dict[str, Any] | None = None

    def acquire(
        self,
        *,
        wait: bool | None = None,
        poll_s: float | None = None,
        wait_timeout: float | None | object = _UNSET,
    ) -> "GpuLock":
        if self._fd is not None:
            raise RuntimeError("GpuLock already acquired on this instance")
        raw_lp = str(self.lock_path).strip()
        lp_drive = os.path.splitdrive(os.path.abspath(raw_lp))[0].upper()
        if lp_drive in site_policy.DRIVES:
            raise ValueError(f"严禁在受保护盘符 {lp_drive} 创建显卡锁: {self.lock_path} (Hard Rule 19)")

        eff_wait = self.wait if wait is None else bool(wait)
        eff_poll = max(0.02, float(self.poll_s if poll_s is None else poll_s))
        eff_timeout: float | None = (
            self.wait_timeout if wait_timeout is _UNSET else wait_timeout  # type: ignore[assignment]
        )

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
        fd = os.open(str(self.lock_path), flags, 0o666)
        try:
            prior_meta = self._read_unlocked_metadata_fd(fd)
            wait_start = time.monotonic()
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    holder = self._read_unlocked_metadata_fd(fd)
                    detail = f" (当前占用展示信息: {holder})" if holder else ""
                    if not eff_wait:
                        raise GpuLockBusyError(
                            f"另一个作业正在占用显卡锁 {self.lock_path}{detail}"
                        ) from exc
                    if eff_timeout is not None and (time.monotonic() - wait_start) >= float(eff_timeout):
                        raise GpuLockBusyError(
                            f"排队等待显卡锁超时 ({eff_timeout}s) {self.lock_path}{detail}"
                        ) from exc
                    time.sleep(eff_poll)

            # Byte 0 is now locked by us; check prior lock metadata PID for lingering OS/GPU teardown
            latest_prior = self._read_unlocked_metadata_fd(fd) or prior_meta
            if isinstance(latest_prior, dict):
                prior_pid = latest_prior.get("pid")
                if (
                    isinstance(prior_pid, int)
                    and not isinstance(prior_pid, bool)
                    and prior_pid > 0
                    and prior_pid != os.getpid()
                    and is_pid_alive(prior_pid)
                ):
                    grace_deadline = time.monotonic() + max(0.0, self.teardown_grace_s)
                    while is_pid_alive(prior_pid) and time.monotonic() < grace_deadline:
                        time.sleep(0.05)

            meta = {
                "host": self.host,
                "pid": os.getpid(),
                "start_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "job": self.job,
            }
            payload = b" " + (json.dumps(meta, ensure_ascii=False) + "\n").encode("utf-8")
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, payload)
            os.ftruncate(fd, len(payload))
            self._fd = fd
            self.metadata = meta
            return self
        except BaseException:
            os.close(fd)
            raise

    def release(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)

    def __enter__(self) -> "GpuLock":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()

    @staticmethod
    def _read_unlocked_metadata_fd(fd: int) -> dict[str, Any] | None:
        try:
            os.lseek(fd, 1, os.SEEK_SET)
            raw = os.read(fd, 4096)
            if not raw:
                return None
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                return None
            parsed = json.loads(line.splitlines()[0])
            return parsed if isinstance(parsed, dict) else {"raw": line}
        except (OSError, ValueError):
            return None

    @classmethod
    def inspect(cls, lock_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        """Probe OS lock status via `msvcrt.locking(LK_NBLCK)` without trusting metadata."""
        p = Path(lock_path) if lock_path is not None else (DEFAULT_ROOT / "var" / "gpu.lock")
        if not p.is_file():
            return {"locked": False, "metadata": None, "lock_path": str(p)}
        flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
        try:
            fd = os.open(str(p), flags)
        except OSError:
            return {"locked": True, "metadata": None, "lock_path": str(p)}
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                meta = cls._read_unlocked_metadata_fd(fd)
                return {"locked": True, "metadata": meta, "lock_path": str(p)}
            else:
                meta = cls._read_unlocked_metadata_fd(fd)
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                return {"locked": False, "metadata": meta, "lock_path": str(p)}
        finally:
            os.close(fd)


def is_gpu_locked(lock_path: str | os.PathLike[str] | None = None) -> bool:
    """Return True iff `gpu.lock` byte 0 is currently locked by an active OS handle."""
    return bool(GpuLock.inspect(lock_path)["locked"])


def query_gpu_vram_mib(
    lock_path: str | os.PathLike[str] | None = None,
    *,
    threshold_mib: int = UNOWNED_VRAM_THRESHOLD_MIB,
    force_unlocked_check: bool = False,
) -> dict[str, Any]:
    """Query GPU VRAM & temperature via `nvidia-smi` (graceful if absent).

    When VRAM used > `threshold_mib` (default 2048 MiB) while `gpu.lock` is unlocked
    (or `force_unlocked_check=True`), identifies offending GPU processes via Windows
    GPU Process Memory counters WITHOUT killing any process.
    """
    locked = False if force_unlocked_check else is_gpu_locked(lock_path)
    smi = shutil.which("nvidia-smi")
    if not smi:
        for candidate in (
            r"C:\Windows\System32\nvidia-smi.exe",
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ):
            if os.path.isfile(candidate):
                smi = candidate
                break

    if not smi:
        return {
            "available": False,
            "reason": "nvidia-smi not found",
            "used_mib": 0,
            "total_mib": 0,
            "free_mib": 0,
            "temperature_c": None,
            "gpu_locked": locked,
            "threshold_mib": threshold_mib,
            "unowned_vram_alert": False,
            "offending_processes": [],
        }

    try:
        proc = sp.run(
            [
                smi,
                "--query-gpu=memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, sp.SubprocessError) as exc:
        return {
            "available": False,
            "reason": str(exc),
            "used_mib": 0,
            "total_mib": 0,
            "free_mib": 0,
            "temperature_c": None,
            "gpu_locked": locked,
            "threshold_mib": threshold_mib,
            "unowned_vram_alert": False,
            "offending_processes": [],
        }

    if proc.returncode != 0 or not proc.stdout.strip():
        return {
            "available": False,
            "reason": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
            "used_mib": 0,
            "total_mib": 0,
            "free_mib": 0,
            "temperature_c": None,
            "gpu_locked": locked,
            "threshold_mib": threshold_mib,
            "unowned_vram_alert": False,
            "offending_processes": [],
        }

    gpus: list[dict[str, Any]] = []
    for line in proc.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            used_f = float(parts[0])
            total_f = float(parts[1])
        except ValueError:
            continue
        try:
            temp_f: float | None = round(float(parts[2]), 2)
        except ValueError:
            temp_f = None
        gpus.append(
            {
                "used_mib": int(round(used_f)),
                "total_mib": int(round(total_f)),
                "free_mib": max(0, int(round(total_f - used_f))),
                "temperature_c": temp_f,
            }
        )

    if not gpus:
        return {
            "available": False,
            "reason": f"unparseable nvidia-smi output: {proc.stdout!r}",
            "used_mib": 0,
            "total_mib": 0,
            "free_mib": 0,
            "temperature_c": None,
            "gpu_locked": locked,
            "threshold_mib": threshold_mib,
            "unowned_vram_alert": False,
            "offending_processes": [],
        }

    primary = max(gpus, key=lambda g: g["used_mib"])
    used_mib = primary["used_mib"]
    unowned_alert = bool(used_mib > threshold_mib and not locked)
    offenders = list_gpu_processes(min_mib=1.0) if unowned_alert else []

    warning = ""
    if unowned_alert:
        top_desc = ", ".join(
            f"{p['name']}(PID={p['pid']}, {p['vram_mib']} MiB)" for p in offenders[:5]
        ) or "未识别到具体进程"
        warning = (
            f"未持有 gpu.lock 但显存已占用 {used_mib} MiB (> {threshold_mib} MiB): {top_desc}。"
            "按硬规则 17 不自动终止外部进程，请用户决定。"
        )

    return {
        "available": True,
        "used_mib": used_mib,
        "total_mib": primary["total_mib"],
        "free_mib": primary["free_mib"],
        "temperature_c": primary["temperature_c"],
        "gpus": gpus,
        "gpu_locked": locked,
        "threshold_mib": threshold_mib,
        "unowned_vram_alert": unowned_alert,
        "offending_processes": offenders,
        "warning": warning,
    }


def _build_env_block(env: Mapping[str, str]) -> ctypes.Array[ctypes.c_wchar]:
    dedup: dict[str, tuple[str, str]] = {}
    for k, v in env.items():
        ks = str(k)
        if ks:
            dedup[ks.upper()] = (ks, str(v))
    items = [dedup[uk] for uk in sorted(dedup)]
    block = "".join(f"{k}={v}\0" for k, v in items) + "\0"
    return ctypes.create_unicode_buffer(block)


def _open_inheritable_nul(for_write: bool) -> w.HANDLE:
    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(sa)
    sa.lpSecurityDescriptor = None
    sa.bInheritHandle = True
    access = GENERIC_WRITE if for_write else GENERIC_READ
    h = _k32.CreateFileW(
        "NUL",
        access,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        ctypes.byref(sa),
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if not h or h == INVALID_HANDLE_VALUE:
        raise _win_err("CreateFileW(NUL)")
    return h


def _prepare_output_handle(log_file: str | os.PathLike[str] | Any | None) -> w.HANDLE:
    if log_file is None:
        return _open_inheritable_nul(for_write=True)

    if hasattr(log_file, "fileno"):
        try:
            log_file.flush()
        except Exception:
            pass
        raw_h = msvcrt.get_osfhandle(log_file.fileno())
        cur = _k32.GetCurrentProcess()
        dup_h = w.HANDLE()
        if not _k32.DuplicateHandle(
            cur,
            w.HANDLE(raw_h),
            cur,
            ctypes.byref(dup_h),
            0,
            True,
            DUPLICATE_SAME_ACCESS,
        ):
            raise _win_err("DuplicateHandle(log_file)")
        return dup_h

    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(sa)
    sa.lpSecurityDescriptor = None
    sa.bInheritHandle = True
    h = _k32.CreateFileW(
        str(log_path),
        GENERIC_WRITE | FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        ctypes.byref(sa),
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if not h or h == INVALID_HANDLE_VALUE:
        raise _win_err(f"CreateFileW({log_path})")
    new_pos = ctypes.c_int64(0)
    _k32.SetFilePointerEx(h, 0, ctypes.byref(new_pos), FILE_END)
    return h


def _query_job_accounting(h_job: w.HANDLE) -> JOBOBJECT_BASIC_ACCOUNTING_INFORMATION:
    acct = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    ret_len = w.DWORD(0)
    if not _k32.QueryInformationJobObject(
        h_job,
        JobObjectBasicAccountingInformation,
        ctypes.byref(acct),
        ctypes.sizeof(acct),
        ctypes.byref(ret_len),
    ):
        raise _win_err("QueryInformationJobObject(BasicAccounting)")
    return acct


def _query_job_pids(h_job: w.HANDLE, max_pids: int = 512) -> list[int]:
    class _PID_LIST(ctypes.Structure):
        _fields_ = [
            ("NumberOfAssignedProcesses", w.DWORD),
            ("NumberOfProcessIdsInList", w.DWORD),
            ("ProcessIdList", ctypes.c_size_t * max_pids),
        ]

    pl = _PID_LIST()
    ret_len = w.DWORD(0)
    ok = _k32.QueryInformationJobObject(
        h_job,
        JobObjectBasicProcessIdList,
        ctypes.byref(pl),
        ctypes.sizeof(pl),
        ctypes.byref(ret_len),
    )
    if not ok and ctypes.get_last_error() != 234:  # 234 = ERROR_MORE_DATA
        return []
    count = min(int(pl.NumberOfProcessIdsInList), max_pids)
    return [int(pl.ProcessIdList[i]) for i in range(count) if int(pl.ProcessIdList[i]) > 0]


def run_in_job(
    cmd: Sequence[str | os.PathLike[str]] | str,
    *,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    log_file: str | os.PathLike[str] | Any | None = None,
    timeout: float = 3600,
    poll_fn: Callable[[], Any] | None = None,
    poll_interval_s: float = 0.2,
    teardown_timeout_s: float = 15.0,
) -> JobResult:
    """Run `cmd` inside a non-inheritable Win32 Job Object with `KILL_ON_JOB_CLOSE`.

    1. Creates a non-inheritable Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000`).
    2. Spawns the child via `CreateProcessW` with `CREATE_SUSPENDED | CREATE_NO_WINDOW` and
       `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` whitelisting ONLY stdin/stdout/stderr handles so
       neither the Job handle nor `gpu.lock` nor SQLite handles can leak into descendants.
    3. Assigns the suspended child to the Job Object BEFORE `ResumeThread`, closing the
       child-spawn race gap completely.
    4. Polls until completion (`poll_fn` / `timeout`), then terminates the job and waits until
       `JobObjectBasicAccountingInformation.ActiveProcesses == 0` before returning.
    """
    if isinstance(cmd, str):
        cmdline_str = cmd
    else:
        argv = [str(part) for part in cmd]
        if not argv:
            raise ValueError("cmd must not be empty")
        cmdline_str = sp.list2cmdline(argv)

    # Always overlay safe <LMV>\var\cache\* keys onto caller env so C: temp/cache cannot leak.
    effective_env = temp_env(DEFAULT_ROOT, env)
    env_buf = _build_env_block(effective_env)
    cmd_buf = ctypes.create_unicode_buffer(cmdline_str)
    cwd_str = str(Path(cwd)) if cwd is not None else None

    h_job = _k32.CreateJobObjectW(None, None)
    if not h_job:
        raise _win_err("CreateJobObjectW")

    h_in: w.HANDLE | None = None
    h_out: w.HANDLE | None = None
    attr_buf: ctypes.Array[ctypes.c_byte] | None = None
    attr_initialized = False
    pi = PROCESS_INFORMATION()
    proc_created = False

    start_mono = time.monotonic()
    timed_out = False
    stop_reason = ""
    poll_exc: BaseException | None = None
    returncode: int = -1
    final_acct = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    lingering_active_processes = False

    try:
        # Explicitly guarantee Job Object handle cannot be inherited.
        if not _k32.SetHandleInformation(h_job, HANDLE_FLAG_INHERIT, 0):
            raise _win_err("SetHandleInformation(h_job)")

        ext = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        ext.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _k32.SetInformationJobObject(
            h_job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(ext),
            ctypes.sizeof(ext),
        ):
            raise _win_err("SetInformationJobObject(KILL_ON_JOB_CLOSE)")

        h_in = _open_inheritable_nul(for_write=False)
        h_out = _prepare_output_handle(log_file)

        attr_size = ctypes.c_size_t(0)
        _k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
        if attr_size.value == 0:
            raise _win_err("InitializeProcThreadAttributeList(size)")
        attr_buf = (ctypes.c_byte * attr_size.value)()
        if not _k32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(attr_size)):
            raise _win_err("InitializeProcThreadAttributeList(init)")
        attr_initialized = True

        inherit_handles = (w.HANDLE * 2)(h_in, h_out)
        if not _k32.UpdateProcThreadAttribute(
            attr_buf,
            0,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
            ctypes.byref(inherit_handles),
            ctypes.sizeof(inherit_handles),
            None,
            None,
        ):
            raise _win_err("UpdateProcThreadAttribute(HANDLE_LIST)")

        si_ex = STARTUPINFOEXW()
        si_ex.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si_ex.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        si_ex.StartupInfo.hStdInput = h_in
        si_ex.StartupInfo.hStdOutput = h_out
        si_ex.StartupInfo.hStdError = h_out
        si_ex.lpAttributeList = ctypes.cast(attr_buf, w.LPVOID)

        creation_flags = (
            CREATE_SUSPENDED
            | CREATE_NO_WINDOW
            | CREATE_UNICODE_ENVIRONMENT
            | EXTENDED_STARTUPINFO_PRESENT
        )

        if not _k32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            True,  # bInheritHandles=True, strictly restricted by PROC_THREAD_ATTRIBUTE_HANDLE_LIST
            creation_flags,
            ctypes.cast(env_buf, w.LPVOID),
            cwd_str,
            ctypes.byref(si_ex),
            ctypes.byref(pi),
        ):
            raise _win_err(f"CreateProcessW({cmdline_str})")
        proc_created = True

        # Parent no longer needs child stdio copies once CreateProcessW duplicated them.
        _k32.CloseHandle(h_in)
        h_in = None
        _k32.CloseHandle(h_out)
        h_out = None

        if not _k32.AssignProcessToJobObject(h_job, pi.hProcess):
            err = _win_err("AssignProcessToJobObject")
            _k32.TerminateProcess(pi.hProcess, 1)
            _k32.WaitForSingleObject(pi.hProcess, 2000)
            if pi.hThread:
                _k32.CloseHandle(pi.hThread)
                pi.hThread = None
            if pi.hProcess:
                _k32.CloseHandle(pi.hProcess)
                pi.hProcess = None
            proc_created = False
            raise err

        if _k32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            err = _win_err("ResumeThread")
            _k32.TerminateJobObject(h_job, 1)
            raise err

        _k32.CloseHandle(pi.hThread)
        pi.hThread = None

        wait_ms = max(10, int(poll_interval_s * 1000))
        while True:
            wait_rc = _k32.WaitForSingleObject(pi.hProcess, wait_ms)
            if wait_rc == WAIT_OBJECT_0:
                break
            if wait_rc != WAIT_TIMEOUT:
                raise _win_err("WaitForSingleObject(child)")

            if timeout is not None and (time.monotonic() - start_mono) > float(timeout):
                timed_out = True
                stop_reason = f"timeout after {timeout}s"
                break

            if poll_fn is not None:
                try:
                    verdict = poll_fn()
                except BaseException as exc:
                    poll_exc = exc
                    stop_reason = f"poll_fn exception: {exc}"
                    break
                if verdict is False:
                    stop_reason = "stopped by poll_fn"
                    break
                if isinstance(verdict, str) and verdict:
                    stop_reason = verdict
                    break

    finally:
        if attr_initialized and attr_buf is not None:
            _k32.DeleteProcThreadAttributeList(attr_buf)
        if h_in is not None:
            _k32.CloseHandle(h_in)
        if h_out is not None:
            _k32.CloseHandle(h_out)
        if proc_created and pi.hThread:
            _k32.CloseHandle(pi.hThread)
            pi.hThread = None

        if proc_created and pi.hProcess:
            code = w.DWORD(STILL_ACTIVE)
            if _k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code)) and code.value != STILL_ACTIVE:
                returncode = int(code.value)

        if h_job:
            # Snapshot live member process handles BEFORE TerminateJobObject so we also wait
            # for full Windows kernel EPROCESS rundown (VRAM/file handle release), not just
            # ActiveProcesses == 0!
            member_handles: list[w.HANDLE] = []
            for mpid in _query_job_pids(h_job):
                mh = _k32.OpenProcess(SYNCHRONIZE, False, mpid)
                if mh:
                    member_handles.append(mh)

            _k32.TerminateJobObject(h_job, 1)
            deadline = time.monotonic() + max(0.0, float(teardown_timeout_s))
            acct_query_failed = False
            while True:
                try:
                    final_acct = _query_job_accounting(h_job)
                    acct_query_failed = False
                except OSError:
                    acct_query_failed = True
                    break
                if final_acct.ActiveProcesses == 0:
                    break
                if time.monotonic() > deadline:
                    break
                time.sleep(0.005)

            for mh in member_handles:
                rem_ms = max(0, int((deadline - time.monotonic()) * 1000))
                w_rc = _k32.WaitForSingleObject(mh, min(rem_ms, 5000))
                if w_rc != WAIT_OBJECT_0:
                    lingering_active_processes = True
                _k32.CloseHandle(mh)

            if proc_created:
                try:
                    final_acct = _query_job_accounting(h_job)
                except OSError:
                    acct_query_failed = True
                if acct_query_failed or int(final_acct.ActiveProcesses) > 0:
                    lingering_active_processes = True

        if proc_created and pi.hProcess:
            if returncode == -1:
                w_child = _k32.WaitForSingleObject(pi.hProcess, 2000)
                if w_child != WAIT_OBJECT_0:
                    lingering_active_processes = True
                code = w.DWORD(STILL_ACTIVE)
                if _k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code)):
                    if code.value == STILL_ACTIVE:
                        lingering_active_processes = True
                    else:
                        returncode = int(code.value)
            elif _k32.WaitForSingleObject(pi.hProcess, 0) == WAIT_TIMEOUT:
                lingering_active_processes = True
            _k32.CloseHandle(pi.hProcess)
            pi.hProcess = None

        if h_job:
            _k32.CloseHandle(h_job)

    if lingering_active_processes:
        raise RuntimeError("GPU 子进程树未能完全退出，拒绝提前释放显卡锁")

    if poll_exc is not None:
        raise poll_exc

    elapsed_s = round(time.monotonic() - start_mono, 3)
    return JobResult(
        returncode=returncode,
        pid=int(pi.dwProcessId),
        elapsed_s=elapsed_s,
        timed_out=timed_out,
        stop_reason=stop_reason,
        total_processes=int(final_acct.TotalProcesses),
        active_processes=int(final_acct.ActiveProcesses),
        terminated_processes=int(final_acct.TotalTerminatedProcesses),
    )
