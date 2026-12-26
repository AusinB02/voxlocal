"""Clipboard and keyboard output for Windows."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import threading
import time
from dataclasses import dataclass

from .windowinfo import AppWindow

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
SW_RESTORE = 9
SW_SHOW = 5
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_RETURN = 0x0D
VK_END = 0x23
VK_V = 0x56
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

# These two apps keep their chat box near the bottom. Clicking the middle
# of that box focuses the real input without a manual click.
CHAT_CLICK_POINT = (0.50, 0.89)
CHAT_CLICK_APPS = {"freebuff", "antigravity"}
# Chromium-based apps (Electron) keep keyboard focus on the top-level window
# itself while the page content, such as the chat box, receives your keys.
CHROMIUM_WINDOW_CLASS = "Chrome_WidgetWin"
# The ChatGPT app sends with Enter, not Ctrl+Enter, by default.
ENTER_SEND_APPS = {"chatgpt"}
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.restype = wt.BOOL
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HANDLE
kernel32.GlobalLock.argtypes = [wt.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wt.HANDLE]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalFree.argtypes = [wt.HANDLE]
kernel32.GlobalFree.restype = wt.HANDLE

user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.BringWindowToTop.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.AttachThreadInput.restype = wt.BOOL
user32.SetFocus.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
user32.SetActiveWindow.argtypes = [wt.HWND]
user32.SetActiveWindow.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wt.BOOL
user32.mouse_event.argtypes = [
    wt.DWORD,
    wt.DWORD,
    wt.DWORD,
    wt.DWORD,
    ctypes.c_size_t,
]
user32.mouse_event.restype = None
user32.IsChild.argtypes = [wt.HWND, wt.HWND]
user32.IsChild.restype = wt.BOOL
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.SwitchToThisWindow.argtypes = [wt.HWND, wt.BOOL]
kernel32.GetCurrentThreadId.restype = wt.DWORD


class GUITHREADINFO(ctypes.Structure):
    _fields_ = (
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hwndActive", wt.HWND),
        ("hwndFocus", wt.HWND),
        ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND),
        ("hwndMoveSize", wt.HWND),
        ("hwndCaret", wt.HWND),
        ("rcCaret", wt.RECT),
    )


user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wt.BOOL


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = (("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD))


class _INPUTUNION(ctypes.Union):
    _fields_ = (("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT))


class INPUT(ctypes.Structure):
    _fields_ = (("type", wt.DWORD), ("union", _INPUTUNION))


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT


@dataclass
class DeliveryResult:
    ok: bool
    sent: bool
    pasted: bool
    copied: bool
    message: str
    label: str = ""


def _open_clipboard(retries: int = 10) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def get_clipboard_text() -> str | None:
    if not _open_clipboard():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    if not _open_clipboard():
        return False
    handle = None
    try:
        user32.EmptyClipboard()
        data = text + "\0"
        size = len(data) * ctypes.sizeof(ctypes.c_wchar)
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return False
        ctypes.memmove(pointer, ctypes.create_unicode_buffer(data), size)
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            return False
        handle = None  # clipboard owns the block now
        return True
    finally:
        if handle:
            kernel32.GlobalFree(handle)
        user32.CloseClipboard()


def _key(vk: int, up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    return INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)),
    )


def _send(*inputs: INPUT) -> bool:
    array = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT)) == len(inputs)


def press_ctrl_v() -> bool:
    return _send(
        _key(VK_CONTROL),
        _key(VK_V),
        _key(VK_V, True),
        _key(VK_CONTROL, True),
    )


def press_enter() -> bool:
    return _send(_key(VK_RETURN), _key(VK_RETURN, True))


def press_ctrl_enter() -> bool:
    return _send(
        _key(VK_CONTROL),
        _key(VK_RETURN),
        _key(VK_RETURN, True),
        _key(VK_CONTROL, True),
    )


def press_ctrl_end() -> bool:
    return _send(
        _key(VK_CONTROL),
        _key(VK_END),
        _key(VK_END, True),
        _key(VK_CONTROL, True),
    )


def _process_key(process: str) -> str:
    key = process.lower()
    if key.endswith(".exe"):
        key = key[:-4]
    return key


def _window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    length = user32.GetClassNameW(hwnd, buffer, len(buffer))
    return buffer.value[:length] if length > 0 else ""


def click_chat_box(hwnd: int, process: str) -> bool:
    """Click the chat input of a known app and put the cursor back."""
    if _process_key(process) not in CHAT_CLICK_APPS:
        return False

    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width < 300 or height < 300:
        return False

    x = rect.left + int(width * CHAT_CLICK_POINT[0])
    y = rect.top + int(height * CHAT_CLICK_POINT[1])
    saved = wt.POINT()
    have_saved = bool(user32.GetCursorPos(ctypes.byref(saved)))
    try:
        user32.SetCursorPos(x, y)
        time.sleep(0.06)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.22)
    finally:
        if have_saved:
            user32.SetCursorPos(saved.x, saved.y)
    return user32.GetForegroundWindow() == hwnd


def _focused_child(hwnd: int) -> int:
    thread_id = user32.GetWindowThreadProcessId(hwnd, None)
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.hwndFocus:
        focus = int(info.hwndFocus)
        if focus == hwnd or user32.IsChild(hwnd, focus):
            return focus
    return hwnd


def has_chat_keyboard_focus(hwnd: int) -> bool:
    """True when the target window has real keyboard focus in its chat box."""
    if not hwnd or user32.GetForegroundWindow() != hwnd:
        return False
    thread_id = user32.GetWindowThreadProcessId(hwnd, None)
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    if not user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
        return False
    focus = int(info.hwndFocus or 0)
    if not focus:
        return False
    if focus == hwnd:
        # The ChatGPT app and other Chromium-based apps put focus on the
        # top-level window itself while the chat box gets your keys.
        return _window_class(hwnd).startswith(CHROMIUM_WINDOW_CLASS)
    return bool(user32.IsChild(hwnd, focus))


def focus_window(hwnd: int) -> bool:
    if not hwnd or user32.GetForegroundWindow() == hwnd:
        return bool(hwnd)
    if not user32.IsWindow(hwnd):
        return False

    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    # First try the normal way. The app usually restores its own chat box,
    # which is safer than forcing focus onto a top-level Electron window.
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.18)
    if user32.GetForegroundWindow() == hwnd:
        return True

    # Windows can block a background app from taking the foreground.
    # A quick Alt tap clears that block, then the second try works.
    _send(_key(VK_MENU), _key(VK_MENU, True))
    time.sleep(0.04)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)
    if user32.GetForegroundWindow() == hwnd:
        return True

    focus_target = _focused_child(hwnd)
    current_tid = kernel32.GetCurrentThreadId()
    foreground = user32.GetForegroundWindow()
    foreground_tid = (
        user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    )
    attached = False
    if foreground_tid and foreground_tid != current_tid:
        attached = bool(user32.AttachThreadInput(current_tid, foreground_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetActiveWindow(hwnd)
        user32.SetFocus(focus_target)
    finally:
        if attached:
            user32.AttachThreadInput(current_tid, foreground_tid, False)

    time.sleep(0.12)
    if user32.GetForegroundWindow() == hwnd:
        return True
    user32.SwitchToThisWindow(hwnd, True)
    time.sleep(0.15)
    return user32.GetForegroundWindow() == hwnd


def _restore_later(text: str) -> None:
    def worker() -> None:
        time.sleep(1.0)
        set_clipboard_text(text)

    threading.Thread(target=worker, daemon=True).start()


def choose_auto_send(
    user_auto_send: bool, auto_detect: bool, target: AppWindow | None
) -> bool:
    """Press Enter only when the user allows it and the target is an AI app."""
    if not user_auto_send:
        return False
    if auto_detect:
        return bool(target is not None and target.is_ai)
    return True


def deliver_text(
    target: AppWindow | None,
    text: str,
    auto_send: bool,
    keep_copy: bool,
    ctrl_enter: bool = False,
) -> DeliveryResult:
    """Put text into the target app, then press Enter or Ctrl+Enter."""
    old_clipboard = get_clipboard_text()
    if not set_clipboard_text(text):
        return DeliveryResult(
            False, False, False, False, "Could not use the clipboard."
        )

    if target is None or not target.still_open:
        return DeliveryResult(
            True,
            False,
            False,
            True,
            "Copied to clipboard. No app window to paste into.",
            "clipboard",
        )

    # Remember the app the user was in, so focus can go back after sending.
    return_hwnd = 0
    foreground = user32.GetForegroundWindow()
    if foreground and foreground != target.hwnd:
        owner_pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(foreground, ctypes.byref(owner_pid))
        if owner_pid.value and owner_pid.value != os.getpid():
            return_hwnd = int(foreground)

    label = target.label
    if not focus_window(target.hwnd):
        return DeliveryResult(
            True,
            False,
            False,
            True,
            f"Text is on your clipboard. I could not focus {label}.",
            label,
        )

    time.sleep(0.15)
    chat_clicked = click_chat_box(target.hwnd, target.process)
    if chat_clicked:
        press_ctrl_end()
        time.sleep(0.12)

    if user32.GetForegroundWindow() != target.hwnd:
        return DeliveryResult(
            True,
            False,
            False,
            True,
            f"Text is on your clipboard. Click the chat box in {label}.",
            label,
        )

    chat_ready = chat_clicked or has_chat_keyboard_focus(target.hwnd)
    if not press_ctrl_v():
        return DeliveryResult(
            True, False, False, True, "Text is on your clipboard.", label
        )
    time.sleep(0.25)

    use_ctrl_enter = (
        ctrl_enter and _process_key(target.process) not in ENTER_SEND_APPS
    )
    key_name = "Ctrl+Enter" if use_ctrl_enter else "Enter"
    if auto_send and chat_ready and user32.GetForegroundWindow() == target.hwnd:
        if use_ctrl_enter:
            press_ctrl_enter()
        else:
            press_enter()
        result = DeliveryResult(
            True,
            True,
            False,
            False,
            f"Pasted and pressed {key_name} in {label}.",
            label,
        )
        if return_hwnd:
            time.sleep(0.55)
            if user32.GetForegroundWindow() == target.hwnd:
                focus_window(return_hwnd)
    else:
        result = DeliveryResult(
            True,
            False,
            True,
            False,
            f"Pasted to {label}. Review it, then press {key_name}.",
            label,
        )

    if not keep_copy and old_clipboard is not None:
        _restore_later(old_clipboard)
    return result
