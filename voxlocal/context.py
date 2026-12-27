"""Describe the app the user is in, and save a picture of the screen for the AI."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from .config import APP_DIR
from .windowinfo import (
    SHELL_PROCESSES,
    AppWindow,
    current_window,
    list_open_windows,
)

logger = logging.getLogger(__name__)

SHOT_DIR = APP_DIR / "screenshots"
MAX_SHOTS = 100
MAX_SIDE = 1600

DWMWA_EXTENDED_FRAME_BOUNDS = 9
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wt.BOOL

CURSOR_SHOWING = 0x0001


class _CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hCursor", wt.HANDLE),
        ("ptScreenPos", _POINT),
    ]


user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CURSORINFO)]
user32.GetCursorInfo.restype = wt.BOOL


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wt.LONG),
        ("top", wt.LONG),
        ("right", wt.LONG),
        ("bottom", wt.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wt.DWORD),
    ]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HANDLE, wt.HANDLE, ctypes.POINTER(_RECT), wt.LPARAM
)
user32.EnumDisplayMonitors.argtypes = [
    wt.HANDLE, ctypes.POINTER(_RECT), _MONITORENUMPROC, wt.LPARAM
]
user32.EnumDisplayMonitors.restype = wt.BOOL
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(_MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.GetClipCursor.argtypes = [ctypes.POINTER(_RECT)]
user32.GetClipCursor.restype = wt.BOOL

try:
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
except AttributeError:
    user32.SetThreadDpiAwarenessContext = None
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = None

try:
    dwmapi = ctypes.WinDLL("dwmapi")
    dwmapi.DwmGetWindowAttribute.argtypes = [
        wt.HWND,
        wt.DWORD,
        ctypes.c_void_p,
        wt.DWORD,
    ]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
except OSError:
    dwmapi = None


@dataclass(frozen=True)
class ScreenShot:
    """One picture, plus the app that was in front when it was taken."""

    app: AppWindow | None
    path: Path
    when: datetime
    cursor_marked: bool = True


@dataclass(frozen=True)
class ScreenContext:
    """What the user was doing while they talked."""

    app: AppWindow | None
    other_apps: tuple[str, ...]
    shots: tuple[ScreenShot, ...]
    when: datetime


def _virtual_rect() -> tuple[int, int, int, int]:
    """Left, top, right, bottom of all monitors together, in real pixels."""
    left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    if width <= 0 or height <= 0:
        return 0, 0, 1920, 1080
    return left, top, left + width, top + height


def _cursor_position() -> tuple[int, int] | None:
    """Where the mouse is now, in real screen pixels."""
    point = _POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return None
    return int(point.x), int(point.y)


def _cursor_clipped_tiny() -> bool:
    """True when a game holds the cursor inside a tiny box."""
    rect = _RECT()
    if not user32.GetClipCursor(ctypes.byref(rect)):
        return False
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    return width <= 8 or height <= 8


def _cursor_state() -> tuple[tuple[int, int] | None, bool]:
    """Mouse position in real pixels, and True when the cursor is visible.

    Games that lock the mouse hide the system cursor or hold it in a tiny
    box. Then the pointer is not on screen, so it must not be marked.
    """
    info = _CURSORINFO()
    info.cbSize = ctypes.sizeof(_CURSORINFO)
    if user32.GetCursorInfo(ctypes.byref(info)):
        point: tuple[int, int] | None = (
            int(info.ptScreenPos.x),
            int(info.ptScreenPos.y),
        )
        showing = bool(info.flags & CURSOR_SHOWING) and bool(info.hCursor)
        if showing and _cursor_clipped_tiny():
            showing = False
        return point, showing
    return _cursor_position(), True


def _monitor_rect_at(x: int, y: int) -> tuple[int, int, int, int] | None:
    """Left, top, right, bottom of the monitor that holds this point."""
    found: list[tuple[int, int, int, int]] = []

    def collect(handle, _hdc, _lprect, _data):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            rect = info.rcMonitor
            if rect.left <= x < rect.right and rect.top <= y < rect.bottom:
                found.append(
                    (
                        int(rect.left),
                        int(rect.top),
                        int(rect.right),
                        int(rect.bottom),
                    )
                )
                return False
        return True

    try:
        user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(collect), 0)
    except Exception:
        return None
    return found[0] if found else None


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rect = wt.RECT()
    found = False
    if dwmapi is not None:
        found = (
            dwmapi.DwmGetWindowAttribute(
                hwnd,
                DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            == 0
        )
    if not found and not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None

    v_left, v_top, v_right, v_bottom = _virtual_rect()
    left = max(int(rect.left), v_left)
    top = max(int(rect.top), v_top)
    right = min(int(rect.right), v_right)
    bottom = min(int(rect.bottom), v_bottom)
    if right - left < 240 or bottom - top < 160:
        return None
    return left, top, right, bottom


def _prune_shots() -> None:
    try:
        shots = sorted(
            SHOT_DIR.glob("screen-*.jpg"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for old in shots[MAX_SHOTS:]:
        try:
            old.unlink()
        except OSError:
            pass


def _physical_pixels() -> ctypes.c_void_p | None:
    """Ask Windows for real pixels, not the scaled ones an unaware app sees."""
    if user32.SetThreadDpiAwarenessContext is None:
        return None
    try:
        return user32.SetThreadDpiAwarenessContext(
            DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        )
    except Exception:
        return None


def _restore_pixels(token) -> None:
    if token and user32.SetThreadDpiAwarenessContext is not None:
        try:
            user32.SetThreadDpiAwarenessContext(token)
        except Exception:
            pass


def _mark_cursor(image, x: int, y: int) -> None:
    """Draw a white pointer and an orange ring at the mouse position."""
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    radius = 24
    box = (x - radius, y - radius, x + radius, y + radius)
    draw.ellipse(box, outline=(255, 255, 255), width=6)
    draw.ellipse(box, outline=(255, 96, 32), width=3)
    arrow = [(0, 0), (0, 19), (5, 14), (8, 22), (11, 20), (8, 13), (15, 13)]
    points = [(x + dx, y + dy) for dx, dy in arrow]
    draw.polygon(points, fill=(255, 255, 255))
    draw.line(points + [points[0]], fill=(20, 20, 20), width=2)


def _save_screenshot(when: datetime) -> tuple[Path, bool] | None:
    """Save a small JPEG of the monitor with the mouse.

    Returns the file path and True when the mouse was marked on it.
    """
    try:
        from PIL import Image, ImageGrab
    except ImportError:
        return None

    # A 125% display makes this app see smaller bounds than the screen.
    # Switch this thread to real pixels just for the picture.
    token = _physical_pixels()
    try:
        cursor, cursor_visible = _cursor_state()
        bounds = None
        if cursor is not None:
            bounds = _monitor_rect_at(*cursor)
        if bounds is None:
            bounds = _virtual_rect()
        try:
            image = ImageGrab.grab(bbox=bounds, all_screens=True)
        except Exception as exc:
            logger.info("Could not take a screenshot: %s", exc)
            return None
    finally:
        _restore_pixels(token)

    if image.width < 10 or image.height < 10:
        return None

    grabbed_width, grabbed_height = image.size
    largest = max(image.width, image.height)
    if largest > MAX_SIDE:
        ratio = MAX_SIDE / largest
        image = image.resize(
            (max(1, int(image.width * ratio)), max(1, int(image.height * ratio))),
            Image.LANCZOS,
        )
    if image.mode != "RGB":
        image = image.convert("RGB")

    marked = False
    if cursor is not None and cursor_visible:
        # Draw after the resize so the marker stays easy to see.
        cx = cursor[0] - bounds[0]
        cy = cursor[1] - bounds[1]
        if 0 <= cx < grabbed_width and 0 <= cy < grabbed_height:
            scale_x = image.width / grabbed_width
            scale_y = image.height / grabbed_height
            _mark_cursor(image, round(cx * scale_x), round(cy * scale_y))
            marked = True

    try:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SHOT_DIR / (
            f"screen-{when:%Y%m%d-%H%M%S}-{when.microsecond // 1000:03d}.jpg"
        )
        image.save(path, "JPEG", quality=82, optimize=True)
    except OSError as exc:
        logger.info("Could not save the screenshot: %s", exc)
        return None
    _prune_shots()
    return path, marked


def capture_shot(
    app: AppWindow | None = None, when: datetime | None = None
) -> ScreenShot | None:
    """Take one picture of the monitor with the mouse, plus the front app."""
    when = when or datetime.now()
    if app is not None and not app.still_open:
        app = None
    saved = _save_screenshot(when)
    if saved is None:
        return None
    path, cursor_marked = saved
    return ScreenShot(app=app, path=path, when=when, cursor_marked=cursor_marked)


def add_shot(context: ScreenContext | None, shot: ScreenShot) -> ScreenContext:
    """Add a mid-recording picture to the context."""
    if context is None:
        return ScreenContext(
            app=shot.app, other_apps=(), shots=(shot,), when=shot.when
        )
    shots = (context.shots + (shot,))[-MAX_SHOTS:]
    return replace(context, shots=shots)


def capture_context(app: AppWindow | None, with_screenshot: bool = True) -> ScreenContext:
    """Collect the app in front, the other open apps and a screenshot."""
    when = datetime.now()
    shots: tuple[ScreenShot, ...] = ()
    if with_screenshot:
        shot = capture_shot(app, when)
        if shot is not None:
            shots = (shot,)

    others: list[str] = []
    seen: set[str] = set()
    try:
        windows = list_open_windows()
    except Exception as exc:
        logger.info("Could not list windows: %s", exc)
        windows = []
    for window in windows:
        process = window.process.lower()
        if process.endswith(".exe"):
            process = process[:-4]
        if process in SHELL_PROCESSES:
            continue
        if app is not None and window.pid == app.pid:
            continue
        label = window.label.strip()
        if not label or label.lower() in seen:
            continue
        seen.add(label.lower())
        others.append(label)
        if len(others) >= 5:
            break

    return ScreenContext(
        app=app,
        other_apps=tuple(others),
        shots=shots,
        when=when,
    )


def _shorten(value: str, limit: int) -> str:
    value = " ".join(value.split())
    if len(value) > limit:
        return value[: limit - 3] + "..."
    return value


def _shot_description(shot: ScreenShot, index: int, total: int) -> str:
    parts = ["the screen with the mouse"]
    app = shot.app
    if app is not None:
        name = app.label or "an app"
        if app.process:
            name = f"{name} ({app.process})"
        parts.append(f"{name} in front")
        title = _shorten(app.title, 60)
        if title:
            parts.append(f'window title "{title}"')
    name = ", ".join(parts)
    note = ", mouse cursor marked" if shot.cursor_marked else ""
    if total == 1:
        return f"screenshot of {name} at {shot.when:%H:%M:%S}{note}: {shot.path}"
    return f"{index}) {shot.when:%H:%M:%S}, {name}{note}: {shot.path}"


def build_context_prefix(context: ScreenContext | None) -> str:
    """One short bracket line that tells the AI what the user was doing."""
    if context is None:
        return ""
    parts: list[str] = []
    app = context.app
    if app is not None:
        name = app.label or "an app"
        if app.process:
            name = f"{name} ({app.process})"
        parts.append(f"I am using {name}")
        title = _shorten(app.title, 90)
        if title:
            parts.append(f'window title "{title}"')
    if context.other_apps:
        parts.append("also open: " + ", ".join(context.other_apps))
    if len(context.shots) == 1:
        shot = context.shots[0]
        same_app = (
            context.app is not None
            and shot.app is not None
            and context.app.pid == shot.app.pid
            and context.app.title == shot.app.title
        )
        if same_app:
            note = ", mouse cursor marked" if shot.cursor_marked else ""
            parts.append(
                f"screenshot of the screen with the mouse at "
                f"{shot.when:%H:%M:%S}{note}: {shot.path}"
            )
        else:
            parts.append(_shot_description(shot, 1, 1))
    elif len(context.shots) > 1:
        shots = "; ".join(
            _shot_description(shot, index, len(context.shots))
            for index, shot in enumerate(context.shots, start=1)
        )
        parts.append(
            f"{len(context.shots)} screenshots I took while talking, "
            f"oldest first: {shots}"
        )
    if not parts:
        return ""
    parts.append("time " + context.when.strftime("%Y-%m-%d %H:%M"))
    return "[VoxLocal context: " + "; ".join(parts) + "]"
