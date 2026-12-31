"""Read GPU, RAM and disk facts. Everything here is read-only."""
import ctypes
import os
import shutil
import subprocess
import threading

from .clients import Stage0Error


def parse_gpu(text):
    """Parse the first line of nvidia-smi CSV output (first GPU only)."""
    try:
        name, total, used, driver = [p.strip() for p in text.strip().splitlines()[0].split(",")]
        return {"name": name, "total_mb": int(total), "used_mb": int(used), "driver": driver}
    except (IndexError, ValueError) as e:
        raise Stage0Error(f"Unexpected nvidia-smi output: {text!r}") from e


def read_gpu():
    cmd = ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
           "--format=csv,noheader,nounits"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise Stage0Error(f"nvidia-smi failed: {e}") from e
    return parse_gpu(out)


def used_mb():
    return read_gpu()["used_mb"]


def ram_mb():
    """Total and free physical memory in MB, or None if it cannot be read."""
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in
                ("total", "free", "page_total", "page_free", "virt_total", "virt_free", "ext")]
        s = Status()
        s.length = ctypes.sizeof(s)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return None
        return {"total_mb": s.total // 2**20, "free_mb": s.free // 2**20}
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        return {"total_mb": os.sysconf("SC_PHYS_PAGES") * page // 2**20,
                "free_mb": os.sysconf("SC_AVPHYS_PAGES") * page // 2**20}
    except (ValueError, OSError):
        return None


def ram_used_mb():
    """Used physical memory in MB, or raise Stage0Error if unavailable."""
    info = ram_mb()
    if not info:
        raise Stage0Error("Could not read system RAM")
    return info["total_mb"] - info["free_mb"]


def disk_free_gb(path):
    return round(shutil.disk_usage(path).free / 1e9, 1)


class PeakSampler:
    """Context manager that records peak VRAM while other work runs."""

    def __init__(self, read=used_mb, interval=0.5):
        self.read, self.interval = read, interval
        self.peak, self.samples, self.errors = None, 0, 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _sample(self):
        try:
            value = self.read()
        except Stage0Error:
            self.errors += 1
            return
        if value is None:
            return
        self.samples += 1
        self.peak = value if self.peak is None else max(self.peak, value)

    def _loop(self):
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self.interval)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        self._sample()  # one last reading, so very short work is still covered
