"""Ties helper programs to this one, so that they also end if this program is killed or crashes.

Without this, Ollama or ComfyUI would keep holding the graphics memory. Standard library only.
"""
import ctypes
import sys

_job = None


def _create_job():
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                    ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                               wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(info),
                                                     ctypes.sizeof(info)):
        return None
    return kernel, job


def tie(process):
    """process: a subprocess.Popen. Windows closes the job when this program ends, however it ends."""
    global _job
    if sys.platform != "win32":
        return False
    _job = _job or _create_job()
    return bool(_job and _job[0].AssignProcessToJobObject(_job[1], int(process._handle)))
