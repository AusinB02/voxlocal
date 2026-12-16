"""Global hotkeys for VoicePaste. No admin rights needed."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import threading

logger = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
MOD_MASK = 0x000F

DEFAULT_TALK_MODIFIERS = MOD_CONTROL | MOD_ALT
DEFAULT_TALK_VK = 0x20  # Space
DEFAULT_SHOT_MODIFIERS = MOD_CONTROL | MOD_ALT
DEFAULT_SHOT_VK = 0x53  # S

VK_SPACE = 0x20
VK_S = 0x53
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_SHOT_CONTROL = 0x8001
HOTKEY_ID = 0x5650
HOTKEY_SHOT_ID = 0x5651

# Tk reports these as the pressed key, but they are modifiers. A hotkey needs
# a normal key after them.
MODIFIER_KEYS = frozenset(
    {
        "Control_L",
        "Control_R",
        "Alt_L",
        "Alt_R",
        "Shift_L",
        "Shift_R",
        "Super_L",
        "Super_R",
        "Meta_L",
        "Meta_R",
        "Win_L",
        "Win_R",
        "Caps_Lock",
    }
)

user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
kernel32.GetCurrentThreadId.restype = wt.DWORD

_KEY_NAMES = {
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x1B: "Esc",
    0x20: "Space",
    0x21: "Page Up",
    0x22: "Page Down",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2D: "Insert",
    0x2E: "Delete",
    0x6A: "Num *",
    0x6B: "Num +",
    0x6D: "Num -",
    0x6E: "Num .",
    0x6F: "Num /",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}

_KEYSYM_TO_VK = {
    "space": VK_SPACE,
    "return": 0x0D,
    "enter": 0x0D,
    "tab": 0x09,
    "backspace": 0x08,
    "escape": 0x1B,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "prior": 0x21,
    "next": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "semicolon": 0xBA,
    "equal": 0xBB,
    "comma": 0xBC,
    "minus": 0xBD,
    "period": 0xBE,
    "slash": 0xBF,
    "grave": 0xC0,
    "bracketleft": 0xDB,
    "backslash": 0xDC,
    "bracketright": 0xDD,
    "apostrophe": 0xDE,
}


def vk_name(vk: int) -> str:
    """A short name for a Windows virtual-key code."""
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    if 0x60 <= vk <= 0x69:
        return f"Num {vk - 0x60}"
    return _KEY_NAMES.get(vk, f"Key {vk}")


def format_hotkey(modifiers: int, vk: int) -> str:
    """Turn a modifier mask and a key code into text for the screen."""
    parts: list[str] = []
    if modifiers & MOD_CONTROL:
        parts.append("Ctrl")
    if modifiers & MOD_ALT:
        parts.append("Alt")
    if modifiers & MOD_SHIFT:
        parts.append("Shift")
    if modifiers & MOD_WIN:
        parts.append("Win")
    parts.append(vk_name(vk))
    return " + ".join(parts)


def keysym_to_vk(keysym: str) -> int | None:
    """Find a key code when Tk does not give one."""
    if keysym in _KEYSYM_TO_VK:
        return _KEYSYM_TO_VK[keysym]
    if len(keysym) == 1:
        upper = keysym.upper()
        if "A" <= upper <= "Z" or "0" <= upper <= "9":
            return ord(upper)
    if keysym.startswith("F") and keysym[1:].isdigit():
        number = int(keysym[1:])
        if 1 <= number <= 24:
            return 0x6F + number
    return None


def tk_event_to_vk(keycode: int, keysym: str) -> int | None:
    """Tk on Windows gives the Windows key code in ``event.keycode``."""
    if 1 <= keycode <= 254:
        return keycode
    return keysym_to_vk(keysym)


def tk_modifiers(state: int) -> int:
    """Read the modifier mask from a Tk key event state."""
    modifiers = 0
    if state & 0x0004:
        modifiers |= MOD_CONTROL
    if state & 0x0001:
        modifiers |= MOD_SHIFT
    if state & 0x0008 or state & 0x20000:
        modifiers |= MOD_ALT
    if state & 0x0040:
        modifiers |= MOD_WIN
    return modifiers


class HotkeyListener(threading.Thread):
    """Own a message loop and register the talk and picture hotkeys there.

    The picture hotkey is registered only while a recording is active. Windows
    then sends it to VoicePaste and no other app can see it.
    """

    def __init__(
        self,
        callback,
        shot_callback=None,
        talk_modifiers: int = DEFAULT_TALK_MODIFIERS,
        talk_vk: int = DEFAULT_TALK_VK,
        shot_modifiers: int = DEFAULT_SHOT_MODIFIERS,
        shot_vk: int = DEFAULT_SHOT_VK,
    ) -> None:
        super().__init__(daemon=True, name="VoicePaste-Hotkey")
        self.callback = callback
        self.shot_callback = shot_callback
        self.talk_modifiers = int(talk_modifiers) & MOD_MASK
        self.talk_vk = int(talk_vk)
        self.shot_modifiers = int(shot_modifiers) & MOD_MASK
        self.shot_vk = int(shot_vk)
        self.ready = threading.Event()
        self.registered = False
        self.shot_registered = False
        self._thread_id: int | None = None
        self._shot_result = threading.Event()
        self._want_shot = False

    def run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        self.registered = bool(
            user32.RegisterHotKey(
                None,
                HOTKEY_ID,
                self.talk_modifiers | MOD_NOREPEAT,
                self.talk_vk,
            )
        )
        if self._want_shot:
            self._register_shot()
        self.ready.set()

        message = wt.MSG()
        while True:
            result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
            if result <= 0:
                break
            if message.message == WM_SHOT_CONTROL:
                if message.wParam:
                    self._register_shot()
                else:
                    self._unregister_shot()
                self._shot_result.set()
                continue
            if message.message != WM_HOTKEY:
                continue
            try:
                if message.wParam == HOTKEY_ID:
                    self.callback()
                elif (
                    message.wParam == HOTKEY_SHOT_ID
                    and self.shot_callback is not None
                    and self.shot_registered
                ):
                    self.shot_callback()
            except Exception:
                logger.exception("Hotkey callback failed")

        self._unregister_shot()
        if self.registered:
            user32.UnregisterHotKey(None, HOTKEY_ID)
            self.registered = False

    def _register_shot(self) -> bool:
        if self.shot_callback is None:
            return False
        if self.shot_registered:
            return True
        self.shot_registered = bool(
            user32.RegisterHotKey(
                None,
                HOTKEY_SHOT_ID,
                self.shot_modifiers | MOD_NOREPEAT,
                self.shot_vk,
            )
        )
        return self.shot_registered

    def _unregister_shot(self) -> None:
        if self.shot_registered:
            user32.UnregisterHotKey(None, HOTKEY_SHOT_ID)
            self.shot_registered = False

    def start_and_wait(self, timeout: float = 2.0) -> bool:
        self.start()
        self.ready.wait(timeout)
        return self.registered

    def set_shot_enabled(self, enabled: bool, timeout: float = 0.35) -> bool:
        """Register or release the picture key. Returns its current state."""
        self._want_shot = bool(enabled)
        if not self.is_alive() or not self._thread_id:
            return False
        self._shot_result.clear()
        user32.PostThreadMessageW(
            self._thread_id, WM_SHOT_CONTROL, 1 if enabled else 0, 0
        )
        if enabled:
            self._shot_result.wait(timeout)
        return self.shot_registered

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self.is_alive() and self is not threading.current_thread():
            self.join(timeout=1.0)
