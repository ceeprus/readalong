"""Gives Readalong's sound its name and icon in the Windows volume mixer.

The sound comes from WebView2's helper process, which Windows would list as a nameless
msedgewebview2.exe. Plain ctypes calls to the Core Audio API, so it needs no extra package.
"""
import ctypes
import os
from ctypes import POINTER, byref, c_int, c_ulong, c_void_p, c_wchar_p, wintypes
from uuid import UUID

ole32 = ctypes.WinDLL("ole32")
k32 = ctypes.WinDLL("kernel32")
k32.CreateToolhelp32Snapshot.restype = c_void_p


def guid(text):
    return (ctypes.c_byte * 16).from_buffer_copy(UUID(text).bytes_le)


class Com:
    """A COM pointer: call(slot, ...) runs the method at that place in its table; released at the end."""

    def __init__(self, ptr):
        self.ptr = ptr

    def call(self, slot, *args):
        table = ctypes.cast(self.ptr, POINTER(POINTER(c_void_p))).contents
        types = [type(a) if isinstance(a, ctypes._SimpleCData) else c_void_p for a in args]
        hr = ctypes.WINFUNCTYPE(c_int, c_void_p, *types)(table[slot])(self.ptr, *args)
        if hr < 0:
            raise OSError(f"audio call {slot} failed: {hr & 0xFFFFFFFF:#x}")

    def get(self, slot, *args):
        """Call a method whose last argument returns another COM pointer."""
        out = c_void_p()
        self.call(slot, *args, byref(out))
        return Com(out)

    def __del__(self):
        if self.ptr:
            table = ctypes.cast(self.ptr, POINTER(POINTER(c_void_p))).contents
            ctypes.WINFUNCTYPE(c_ulong, c_void_p)(table[2])(self.ptr)


class Entry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", c_void_p), ("module", wintypes.DWORD),
                ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("pri", wintypes.LONG), ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]


def own_processes():
    """This process and everything it started."""
    parents, e = {}, Entry()
    e.size = ctypes.sizeof(e)
    snap = c_void_p(k32.CreateToolhelp32Snapshot(2, 0))
    more = k32.Process32FirstW(snap, byref(e))
    while more:
        parents[e.pid] = e.parent
        more = k32.Process32NextW(snap, byref(e))
    k32.CloseHandle(snap)
    mine = {os.getpid()}
    while True:
        found = {p for p, parent in parents.items() if parent in mine} - mine
        if not found:
            return mine
        mine |= found


def label(name, icon):
    """Name every sound session of this app, on every output device. Returns how many there were."""
    ole32.CoInitializeEx(None, 0)
    mine, done = own_processes(), 0
    ptr = c_void_p()
    ole32.CoCreateInstance(guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23, guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), byref(ptr))
    if not ptr:
        return 0
    devices, n = Com(ptr).get(3, c_int(0), c_int(1)), c_int()  # EnumAudioEndpoints: outputs that are active
    devices.call(3, byref(n))
    for i in range(n.value):
        manager = devices.get(4, c_int(i)).get(3, guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), c_int(23), c_void_p())
        sessions, m = manager.get(5), c_int()
        sessions.call(3, byref(m))
        for j in range(m.value):
            session, pid = sessions.get(4, c_int(j)), c_ulong()
            try:
                session.get(0, guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")).call(14, byref(pid))
            except OSError:
                continue
            if pid.value in mine:
                session.call(5, c_wchar_p(name), c_void_p())  # SetDisplayName
                session.call(7, c_wchar_p(icon), c_void_p())  # SetIconPath
                done += 1
    return done
