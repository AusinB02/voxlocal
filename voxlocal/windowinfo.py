"""Find open app windows and say which ones are AI chat apps."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import APP_DIR

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.EnumWindows.argtypes = [
    ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM),
    wt.LPARAM,
]
user32.EnumWindows.restype = wt.BOOL

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE,
    wt.DWORD,
    wt.LPWSTR,
    ctypes.POINTER(wt.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL

dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
GW_OWNER = 4
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
LAST_AI_PATH = APP_DIR / "last_ai_app.json"

SHELL_PROCESSES = {
    "explorer",
    "searchapp",
    "shellexperiencehost",
    "startmenuexperiencehost",
    "textinputhost",
    "applicationframehost",
    "lockapp",
    "dwm",
}

# process -> (name to show, is it an AI chat app?)
# Browsers and editors are deliberately not AI targets: a news tab about
# Claude must never make Enter land in a browser address bar.
KNOWN_PROCESSES: dict[str, tuple[str, bool]] = {
    "freebuff": ("FreeBuff", True),
    "antigravity": ("Antigravity", True),
    "cursor": ("Cursor", True),
    "windsurf": ("Windsurf", True),
    "claude": ("Claude", True),
    "chatgpt": ("ChatGPT", True),
    "grokbot": ("Grok", True),
    "deepseek": ("DeepSeek", True),
    "ollama": ("Ollama", True),
    "lmstudio": ("LM Studio", True),
    "lm-studio": ("LM Studio", True),
    "code": ("VS Code", False),
    "devenv": ("Visual Studio", False),
    "opera": ("Opera GX", False),
    "chrome": ("Chrome", False),
    "msedge": ("Edge", False),
    "brave": ("Brave", False),
    "firefox": ("Firefox", False),
    "arc": ("Arc", False),
    "zen": ("Zen", False),
}

# Apps VoicePaste can start again when no AI window is open.
LAUNCHABLE_APPS = {
    "freebuff": "FreeBuff",
    "antigravity": "Antigravity",
}


@dataclass(frozen=True)
class AppWindow:
    hwnd: int
    pid: int
    process: str
    title: str
    label: str
    is_ai: bool
    path: str = ""

    @property
    def still_open(self) -> bool:
        return bool(self.hwnd and user32.IsWindow(self.hwnd))

    @property
    def minimized(self) -> bool:
        return bool(self.hwnd and user32.IsIconic(self.hwnd))


@dataclass(frozen=True)
class AiApp:
    """An AI app VoicePaste saw before and can open again."""

    label: str
    process: str
    path: str


_last_ai_lock = threading.Lock()
_last_ai: AiApp | None = None
_last_ai_loaded = False
_installed_lock = threading.Lock()
_installed_ai: list[AiApp] | None = None


def _process_path(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        ):
            return ""
        return buffer.value
    finally:
        kernel32.CloseHandle(handle)


def _prettify(process: str) -> str:
    stem = process.rsplit(".", 1)[0] if "." in process else process
    stem = stem.replace("_", " ").replace("-", " ").strip()
    return stem.title() if stem else "App"


def classify(process: str, _title: str = "") -> tuple[str, bool]:
    """Return (display name, is AI app) for a process.

    Only dedicated AI apps count. This keeps auto-send away from browsers
    and editors, where Enter has a different meaning.
    """
    key = process.lower()
    if key.endswith(".exe"):
        key = key[:-4]

    known = KNOWN_PROCESSES.get(key)
    if known is None:
        return _prettify(process), False
    return known


def describe_window(hwnd: int) -> AppWindow | None:
    if not hwnd or not user32.IsWindow(hwnd):
        return None

    length = user32.GetWindowTextLengthW(hwnd)
    title_buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, title_buffer, length + 1)
    title = title_buffer.value.strip()

    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None

    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if ex_style & WS_EX_TOOLWINDOW:
        return None

    cloaked = ctypes.c_int(0)
    if (
        dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        == 0
        and cloaked.value
    ):
        return None

    path = _process_path(pid.value)
    process = os.path.basename(path)
    if not process and not title:
        return None
    if not title and process.lower() in SHELL_PROCESSES:
        return None

    label, is_ai = classify(process, title)
    return AppWindow(
        hwnd=int(hwnd),
        pid=int(pid.value),
        process=process,
        title=title,
        label=label,
        is_ai=is_ai,
        path=path,
    )


def list_open_windows() -> list[AppWindow]:
    """Every visible top-level app window, front windows first."""
    windows: list[AppWindow] = []
    own_pid = os.getpid()
    callback_type = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def collect(hwnd: int, _lparam: int) -> bool:
        handle = int(hwnd)
        if not user32.IsWindowVisible(handle):
            return True
        if user32.GetWindow(handle, GW_OWNER):
            return True
        window = describe_window(handle)
        if window is None or window.pid == own_pid or not window.title:
            return True
        windows.append(window)
        return True

    user32.EnumWindows(callback_type(collect), 0)
    return windows


def ai_windows() -> list[AppWindow]:
    """All open AI app windows, one window per app process."""
    found: list[AppWindow] = []
    seen: set[int] = set()
    for window in list_open_windows():
        if not window.is_ai or window.pid in seen:
            continue
        seen.add(window.pid)
        found.append(window)
    return found


def _remember_ai_app(window: AppWindow) -> None:
    global _last_ai, _last_ai_loaded
    if not window.is_ai or not window.path:
        return
    record = AiApp(label=window.label, process=window.process, path=window.path)
    with _last_ai_lock:
        if _last_ai == record:
            return
        _last_ai = record
        _last_ai_loaded = True
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        tmp = LAST_AI_PATH.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "label": record.label,
                    "process": record.process,
                    "path": record.path,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        tmp.replace(LAST_AI_PATH)
    except OSError:
        pass


def _saved_ai_app() -> AiApp | None:
    global _last_ai, _last_ai_loaded
    with _last_ai_lock:
        if _last_ai_loaded:
            return _last_ai
        _last_ai_loaded = True
        try:
            raw = json.loads(LAST_AI_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _last_ai = None
            return None
    if not isinstance(raw, dict):
        _last_ai = None
        return None
    label = str(raw.get("label", "")).strip()
    process = str(raw.get("process", "")).strip()
    path = str(raw.get("path", "")).strip()
    _last_ai = AiApp(label, process, path) if label and path else None
    return _last_ai


def _installed_ai_apps() -> list[AiApp]:
    """Find FreeBuff and Antigravity in the per-user Programs folder."""
    global _installed_ai
    with _installed_lock:
        if _installed_ai is not None:
            return list(_installed_ai)

        found: list[AiApp] = []
        seen: set[str] = set()
        local = os.environ.get("LOCALAPPDATA")
        root = Path(local) / "Programs" if local else None
        if root is not None and root.is_dir():
            for dirpath, dirnames, filenames in os.walk(
                root, onerror=lambda _error: None
            ):
                depth = len(Path(dirpath).relative_to(root).parts)
                if depth >= 3:
                    dirnames[:] = []
                for filename in filenames:
                    key = filename.lower()
                    if key.endswith(".exe"):
                        key = key[:-4]
                    label = LAUNCHABLE_APPS.get(key)
                    if label is None:
                        continue
                    full = str(Path(dirpath) / filename)
                    if full.lower() in seen:
                        continue
                    seen.add(full.lower())
                    found.append(AiApp(label=label, process=filename, path=full))

        found.sort(key=lambda app: (0 if app.label == "FreeBuff" else 1, app.path.lower()))
        _installed_ai = found
        return list(found)


def available_ai_app() -> AiApp | None:
    """The AI app to open when none is on screen."""
    saved = _saved_ai_app()
    if saved is not None and Path(saved.path).is_file():
        return saved
    installed = _installed_ai_apps()
    return installed[0] if installed else None


def best_ai_window() -> AppWindow | None:
    """The AI window to use: the front one, else a minimized one."""
    found = ai_windows()
    if not found:
        return None
    window = next((item for item in found if not item.minimized), found[0])
    _remember_ai_app(window)
    return window


def ensure_ai_window(timeout: float = 18.0, on_launch=None) -> AppWindow | None:
    """Return an open AI window, or start the last AI app and wait for it."""
    window = best_ai_window()
    if window is not None:
        return window

    app = available_ai_app()
    if app is None or not Path(app.path).is_file():
        return None

    if on_launch is not None:
        try:
            on_launch(app.label)
        except Exception:
            pass

    try:
        subprocess.Popen(
            [app.path],
            cwd=str(Path(app.path).parent),
            close_fds=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None

    deadline = time.monotonic() + max(5.0, timeout)
    found: AppWindow | None = None
    while time.monotonic() < deadline:
        time.sleep(0.35)
        found = best_ai_window()
        if found is not None:
            break
    if found is None:
        return None

    # Let a freshly started app draw its chat box before the click.
    time.sleep(2.5)
    return best_ai_window() or found


def resolve_target(
    preferred: AppWindow | None,
    auto_detect: bool,
    on_launch=None,
) -> AppWindow | None:
    """Pick the window to paste into, or open the AI app when it is closed."""
    if preferred is not None and preferred.still_open:
        if not auto_detect or preferred.is_ai:
            return preferred

    if auto_detect:
        window = best_ai_window()
        if window is not None:
            return window
        return ensure_ai_window(on_launch=on_launch)

    return preferred if preferred is not None and preferred.still_open else None


def current_window() -> AppWindow | None:
    """The app in front right now, or None when VoicePaste itself is in front."""
    window = describe_window(user32.GetForegroundWindow())
    if window is None or window.pid == os.getpid():
        return None
    return window


class ForegroundWatcher(threading.Thread):
    """Keeps the last real app and the best AI window, even in the background."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="VoicePaste-Foreground")
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._latest: AppWindow | None = None
        self._ai: AppWindow | None = None
        self._last_ai: AppWindow | None = None
        self._ai_checked = 0.0
        self._own_pid = os.getpid()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                window = describe_window(user32.GetForegroundWindow())
                if window is not None and window.pid != self._own_pid:
                    process = window.process.lower()
                    if process.endswith(".exe"):
                        process = process[:-4]
                    if process not in SHELL_PROCESSES:
                        with self._lock:
                            self._latest = window
                            if window.is_ai:
                                self._last_ai = window

                now = time.monotonic()
                if now - self._ai_checked >= 1.0:
                    self._ai_checked = now
                    found = best_ai_window()
                    with self._lock:
                        self._ai = found
            except Exception:
                pass
            time.sleep(0.18)

    def latest(self) -> AppWindow | None:
        with self._lock:
            return self._latest

    def last_ai(self) -> AppWindow | None:
        """The AI window the user used last, even if it is minimized now."""
        with self._lock:
            window = self._last_ai
        if window is not None and window.still_open:
            return window
        return None

    def ai_window(self) -> AppWindow | None:
        """The last AI window, else the front AI window found in the background."""
        with self._lock:
            last = self._last_ai
            found = self._ai
        if last is not None and last.still_open:
            return last
        if found is not None and found.still_open:
            return found
        return None

    def stop(self) -> None:
        self._stop_event.set()
