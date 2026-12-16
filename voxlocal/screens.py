"""Monitor geometry helpers in Tk's coordinate space.

Tk uses logical pixels, while a DPI-aware process reads physical pixels from
Windows. The helpers below convert monitor rectangles so a Tk window lands on
the right monitor at every display scaling.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
MONITORINFOF_PRIMARY = 0x00000001


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HANDLE,
    wintypes.HANDLE,
    ctypes.POINTER(RECT),
    wintypes.LPARAM,
)
user32.EnumDisplayMonitors.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(RECT),
    MONITORENUMPROC,
    wintypes.LPARAM,
]
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int


def _logical_scale(master=None) -> float:
    """Physical pixels per Tk pixel (for example 1.25 at 125% scaling)."""
    if master is None:
        return 1.0
    try:
        logical = float(master.winfo_screenwidth())
        physical = float(user32.GetSystemMetrics(SM_CXSCREEN))
        if logical > 0 and physical > 0:
            return physical / logical
    except Exception:
        pass
    return 1.0


def _to_tk(rect: tuple[int, int, int, int], master=None) -> tuple[int, int, int, int]:
    scale = _logical_scale(master)
    if scale == 1.0:
        return rect
    return (
        round(rect[0] / scale),
        round(rect[1] / scale),
        round(rect[2] / scale),
        round(rect[3] / scale),
    )


def virtual_bounds(master=None) -> tuple[int, int, int, int]:
    """Left, top, right, bottom of the whole desktop, in Tk pixels."""
    left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    if width <= 0 or height <= 0:
        raw = (0, 0, 1920, 1080)
    else:
        raw = (left, top, left + width, top + height)
    return _to_tk(raw, master)


def monitor_work_areas(master=None) -> list[tuple[int, int, int, int]]:
    """Work areas (without the taskbar) of all monitors, primary first."""
    areas: list[tuple[int, int, int, int]] = []
    primary: tuple[int, int, int, int] | None = None

    def collect(handle, _hdc, _rect, _data):
        nonlocal primary
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            area = (
                int(info.rcWork.left),
                int(info.rcWork.top),
                int(info.rcWork.right),
                int(info.rcWork.bottom),
            )
            areas.append(area)
            if info.dwFlags & MONITORINFOF_PRIMARY and primary is None:
                primary = area
        return True

    try:
        callback = MONITORENUMPROC(collect)
        user32.EnumDisplayMonitors(None, None, callback, 0)
    except Exception:
        areas = []
    if not areas:
        return [virtual_bounds(master)]
    if primary is not None and areas[0] != primary:
        areas.remove(primary)
        areas.insert(0, primary)
    return [_to_tk(area, master) for area in areas]


def primary_work_area(master=None) -> tuple[int, int, int, int]:
    """Work area of the main monitor, in Tk pixels."""
    return monitor_work_areas(master)[0]


def clamp_to_virtual(master, x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """Keep a window inside the whole desktop, so it can cross monitors."""
    left, top, right, bottom = virtual_bounds(master)
    x = min(max(int(x), left), max(left, right - int(width)))
    y = min(max(int(y), top), max(top, bottom - int(height)))
    return x, y


def rect_is_visible(master, x: int, y: int, width: int, height: int) -> bool:
    """True when enough of the window overlaps at least one monitor."""
    need_w = min(int(width), 80)
    need_h = min(int(height), 32)
    for left, top, right, bottom in monitor_work_areas(master):
        overlap_w = min(x + width, right) - max(x, left)
        overlap_h = min(y + height, bottom) - max(y, top)
        if overlap_w >= need_w and overlap_h >= need_h:
            return True
    return False
