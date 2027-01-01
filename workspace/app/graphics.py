"""Which graphics card is there, and how full is it? NVIDIA and AMD. Standard library only, so setup
can use it. NVIDIA's own tool is asked first; for other cards Windows knows the same facts."""
import ctypes
import os
import subprocess

# PCI numbers of AMD cards and the name AMD's packages use for the chip (the file amdgpu.ids of
# libdrm, and the table in AMD's TheRock/RELEASES.md). Older cards and chips inside a processor are not
# listed: chat may work on them through Vulkan, pictures do not.
CHIPS = [(0x73A0, 0x73BF, "gfx1030"), (0x73C0, 0x73DF, "gfx1031"), (0x73E0, 0x73FF, "gfx1032"),
         (0x7420, 0x743F, "gfx1034"), (0x7440, 0x745F, "gfx1100"), (0x7460, 0x747F, "gfx1101"),
         (0x7480, 0x749F, "gfx1102"), (0x7550, 0x755F, "gfx1201"), (0x7590, 0x759F, "gfx1200")]
NVIDIA, AMD = 0x10DE, 0x1002


def chip(vendor, device):
    return next((name for low, high, name in CHIPS if vendor == AMD and low <= device <= high), None)


def _nvidia():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=15, check=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, total, used, driver = (p.strip() for p in out.strip().splitlines()[0].split(","))
        return {"maker": "nvidia", "name": name, "total_mb": int(total), "used_mb": int(used),
                "driver": driver, "chip": None}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _windows_cards():
    """All cards Windows knows: (vendor, device, name, bytes of own memory, number in counters)."""
    from ctypes import wintypes as w

    class Guid(ctypes.Structure):
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                    ("d", ctypes.c_ubyte * 8)]

    class Description(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar * 128), ("vendor", w.UINT), ("device", w.UINT),
                    ("sub", w.UINT), ("revision", w.UINT), ("own", ctypes.c_size_t),
                    ("system", ctypes.c_size_t), ("shared", ctypes.c_size_t),
                    ("low", w.DWORD), ("high", w.LONG), ("flags", w.UINT)]

    def call(thing, number, *kinds):  # a method of a COM object, by its place in the table
        table = ctypes.cast(ctypes.cast(thing, ctypes.POINTER(ctypes.c_void_p))[0],
                            ctypes.POINTER(ctypes.c_void_p))
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[number])

    factory1 = Guid(0x770AAE78, 0xF26F, 0x4DBA,
                    (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
    factory, found = ctypes.c_void_p(), []
    if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(factory1), ctypes.byref(factory)):
        return found
    try:
        for number in range(16):
            card, d = ctypes.c_void_p(), Description()
            if call(factory, 12, w.UINT, ctypes.POINTER(ctypes.c_void_p))(factory, number,
                                                                          ctypes.byref(card)):
                break
            bad = call(card, 10, ctypes.POINTER(Description))(card, ctypes.byref(d))
            call(card, 2)(card)
            if not bad and not d.flags & 2:  # 2: drawn by the processor
                found.append((d.vendor, d.device, d.name, d.own,
                              f"luid_0x{d.high & 0xFFFFFFFF:08X}_0x{d.low:08X}_"))
    finally:
        call(factory, 2)(factory)
    return found


def _used(number):
    """Bytes in use on a card by all programs, from the counters the Task Manager shows."""
    from ctypes import wintypes as w

    class Value(ctypes.Structure):
        _fields_ = [("status", w.DWORD), ("value", ctypes.c_longlong)]

    class Item(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar_p), ("value", Value)]

    pdh = ctypes.WinDLL("pdh")
    query, counter = ctypes.c_void_p(), ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        return None
    try:
        if (pdh.PdhAddEnglishCounterW(query, r"\GPU Adapter Memory(*)\Dedicated Usage", None,
                                      ctypes.byref(counter)) or pdh.PdhCollectQueryData(query)):
            return None
        size, count, large = w.DWORD(0), w.DWORD(0), 0x400
        pdh.PdhGetFormattedCounterArrayW(counter, large, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return None
        space = ctypes.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(counter, large, ctypes.byref(size), ctypes.byref(count), space):
            return None
        items = ctypes.cast(space, ctypes.POINTER(Item * count.value)).contents
        return sum(i.value.value for i in items
                   if i.name and i.value.status == 0 and i.name.upper().startswith(number.upper()))
    finally:
        pdh.PdhCloseQuery(query)


def read():
    """The card the models will use, or None. WORKSHOP_GPU=vendor:device:MB:name pretends (tests)."""
    if pretend := os.environ.get("WORKSHOP_GPU"):
        vendor, device, total, name = pretend.split(":", 3)
        vendor, device = int(vendor, 16), int(device, 16)
        return {"maker": "amd" if vendor == AMD else "nvidia", "name": name, "total_mb": int(total),
                "used_mb": 0, "driver": None, "chip": chip(vendor, device)}
    if card := _nvidia():
        return card
    if os.name != "nt":
        return None
    try:
        # 2 GB: a chip inside the processor only borrows memory and is no use here
        cards = [c for c in _windows_cards() if c[0] == AMD and c[3] >= 2 * 2**30]
        if not cards:
            return None
        vendor, device, name, own, number = max(cards, key=lambda c: (bool(chip(c[0], c[1])), c[3]))
        return {"maker": "amd", "name": name, "total_mb": own // 2**20, "chip": chip(vendor, device),
                "used_mb": (_used(number) or 0) // 2**20, "driver": None}
    except (OSError, ValueError, AttributeError):
        return None
