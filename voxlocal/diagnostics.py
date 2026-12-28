"""Deep logging and crash dumps for VoxLocal.

Call setup_logging() once at the very start of main(). After that the app
writes three files in the app folder (``%APPDATA%\\VoxLocal``):

- ``voxlocal.log``         all log lines at DEBUG level with thread names,
                           rotating: 8 MB per file, 6 old files kept
- ``voxlocal-crash.log``   the stack of every Python thread when the app
                           crashes, including native crashes such as an
                           access violation inside the audio library
- ``voxlocal-stacks.log``  a stack of every thread every few minutes during
                           this run, to see what the app was doing before a
                           crash
"""
from __future__ import annotations

import atexit
import faulthandler
import logging
import logging.handlers
import os
import platform
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

logger = logging.getLogger("voxlocal.diagnostics")

LOG_FORMAT = (
    "%(asctime)s.%(msecs)03d %(levelname)s [%(threadName)s] %(name)s: %(message)s"
)
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
LOG_MAX_BYTES = 8 * 1024 * 1024
LOG_BACKUPS = 6
CRASH_MAX_BYTES = 4 * 1024 * 1024
HEARTBEAT_SECONDS = 60.0
DEFAULT_STACK_SECONDS = 300.0

# Third-party loggers that are far too chatty at DEBUG.
_QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "urllib3",
    "asyncio",
    "PIL",
    "huggingface_hub",
    "filelock",
    "fsspec",
    "multipart",
    "http.server",
)
# Known harmless and very noisy: phonemizer prints this for almost every line.
_ERROR_ONLY_LOGGERS = ("phonemizer",)

_lock = threading.Lock()
_state: dict = {
    "app_dir": None,
    "crash_path": None,
    "crash_file": None,
    "stack_file": None,
    "version": "",
    "started": 0.0,
    "previous_hook": None,
}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _rotate_if_big(path: Path, limit: int) -> None:
    try:
        if path.exists() and path.stat().st_size > limit:
            previous = path.with_name(path.stem + ".prev" + path.suffix)
            os.replace(path, previous)
    except OSError:
        pass


def _write_crash(header: str, text: str = "") -> None:
    """Write a block to the crash log, even if normal logging is broken."""
    handle = _state.get("crash_file")
    if handle is None:
        return
    try:
        handle.write(f"\n===== {_now()} {header} =====\n")
        if text:
            handle.write(text)
            if not text.endswith("\n"):
                handle.write("\n")
        handle.flush()
    except Exception:
        pass


def note(message: str) -> None:
    """Write one line to the crash log (with the current thread name)."""
    _write_crash(f"[{threading.current_thread().name}] {message}")


def _excepthook(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    logger.critical("Unhandled error in the main thread:\n%s", text.rstrip())
    _write_crash("Unhandled error in the main thread", text)
    previous = _state.get("previous_hook")
    if previous is not None and previous is not _excepthook:
        try:
            previous(exc_type, exc, tb)
        except Exception:
            pass


def _thread_excepthook(args) -> None:
    name = args.thread.name if args.thread is not None else "?"
    text = "".join(
        traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
    )
    logger.critical("Thread %s stopped with an error:\n%s", name, text.rstrip())
    _write_crash(f"Unhandled error in thread {name}", text)


def _unraisable_hook(unraisable) -> None:
    where = getattr(unraisable, "err_msg", "") or ""
    text = "".join(
        traceback.format_exception(
            unraisable.exc_type, unraisable.exc_value, unraisable.exc_traceback
        )
    )
    logger.error(
        "Ignored error%s:\n%s", f" ({where})" if where else "", text.rstrip()
    )
    _write_crash("Unraisable error", text)


def _stack_dump_seconds() -> float:
    raw = os.environ.get("VOXLOCAL_STACK_DUMP_SECONDS", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return DEFAULT_STACK_SECONDS


def _environment_lines() -> list[str]:
    windows = platform.platform()
    try:
        info = sys.getwindowsversion()
        windows += f" (build {info.build}, platform {info.platform_version})"
    except Exception:
        pass
    return [
        f"VoxLocal {_state['version']} pid {os.getpid()}",
        f"executable: {sys.executable}",
        f"frozen: {bool(getattr(sys, 'frozen', False))}",
        f"working dir: {os.getcwd()}",
        f"python: {sys.version.split()[0]} ({platform.machine()})",
        f"windows: {windows}",
        f"cpu count: {os.cpu_count()}",
        f"app dir: {_state['app_dir']}",
        f"argv: {sys.argv}",
    ]


def setup_logging(app_dir: Path, version: str) -> None:
    """Start rotating logging, crash dumps and error hooks. Safe to call once."""
    app_dir = Path(app_dir)
    app_dir.mkdir(parents=True, exist_ok=True)
    with _lock:
        if _state["crash_file"] is not None:
            return
        _state["app_dir"] = app_dir
        _state["version"] = version
        _state["started"] = time.monotonic()

        formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
        file_handler = logging.handlers.RotatingFileHandler(
            app_dir / "voxlocal.log",
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUPS,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(logging.DEBUG)
        handlers: list[logging.Handler] = [file_handler]
        if sys.stderr is not None:
            console = logging.StreamHandler()
            console.setFormatter(formatter)
            console.setLevel(logging.INFO)
            handlers.append(console)
        root = logging.getLogger()
        for old in list(root.handlers):
            root.removeHandler(old)
            try:
                old.close()
            except Exception:
                pass
        for handler in handlers:
            root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        for name in _QUIET_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)
        for name in _ERROR_ONLY_LOGGERS:
            logging.getLogger(name).setLevel(logging.ERROR)

        # Native crash dumps: faulthandler writes the stack of every thread.
        crash_path = app_dir / "voxlocal-crash.log"
        _rotate_if_big(crash_path, CRASH_MAX_BYTES)
        crash_file = None
        try:
            crash_file = open(crash_path, "a", encoding="utf-8", buffering=1)
        except OSError:
            pass
        _state["crash_path"] = crash_path
        _state["crash_file"] = crash_file
        if crash_file is not None:
            try:
                faulthandler.enable(file=crash_file, all_threads=True)
            except Exception:
                pass

        # A stack of every thread every few minutes, new file for this run.
        stack_file = None
        stack_path = app_dir / "voxlocal-stacks.log"
        try:
            if stack_path.exists():
                os.replace(
                    stack_path, stack_path.with_name("voxlocal-stacks.prev.log")
                )
            stack_file = open(stack_path, "w", encoding="utf-8", buffering=1)
        except OSError:
            pass
        _state["stack_file"] = stack_file
        seconds = _stack_dump_seconds()
        if stack_file is not None and seconds > 0:
            try:
                faulthandler.dump_traceback_later(
                    seconds, repeat=True, file=stack_file
                )
            except Exception:
                pass

        _state["previous_hook"] = sys.excepthook
        sys.excepthook = _excepthook
        threading.excepthook = _thread_excepthook
        sys.unraisablehook = _unraisable_hook
        atexit.register(_on_exit)

        environment = _environment_lines()
        _write_crash(f"VoxLocal {version} started (pid {os.getpid()})", "\n".join(environment))
        logger.info("Deep logging is on. Log folder: %s", app_dir)
        for line in environment:
            logger.debug("ENV %s", line)


def _memory_mb() -> str:
    """Working set of this process in MB, or '?' when Windows says no."""
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _PMC()
        counters.cb = ctypes.sizeof(_PMC)
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        process = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(
            process, ctypes.byref(counters), counters.cb
        ):
            return f"{counters.WorkingSetSize / (1024 * 1024):.0f}"
    except Exception:
        pass
    return "?"


def start_watchdog(summary: Callable[[], str] | None = None) -> None:
    """Log a health line every minute: uptime, memory, threads, app state."""

    def loop() -> None:
        started = _state.get("started") or time.monotonic()
        while True:
            time.sleep(HEARTBEAT_SECONDS)
            try:
                uptime = time.monotonic() - started
                threads = sorted(t.name for t in threading.enumerate())
                extra = ""
                if summary is not None:
                    try:
                        extra = summary()
                    except Exception as exc:
                        extra = f"summary failed: {exc}"
                logger.info(
                    "Heartbeat: up %.0fs, memory %s MB, %d threads [%s]%s",
                    uptime,
                    _memory_mb(),
                    len(threads),
                    ", ".join(threads),
                    f" | {extra}" if extra else "",
                )
            except Exception:
                logger.exception("Heartbeat failed")

    threading.Thread(
        target=loop, daemon=True, name="VoxLocal-Watchdog"
    ).start()


def _on_exit() -> None:
    try:
        uptime = time.monotonic() - (_state.get("started") or time.monotonic())
        logger.info("VoxLocal process is exiting after %.0fs", uptime)
    except Exception:
        pass
    try:
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass
    handle = _state.get("crash_file")
    if handle is not None:
        _write_crash(f"VoxLocal {_state['version']} exited normally")
        try:
            faulthandler.disable()
        except Exception:
            pass
        try:
            handle.close()
        except Exception:
            pass
        _state["crash_file"] = None
    stack = _state.get("stack_file")
    if stack is not None:
        try:
            stack.close()
        except Exception:
            pass
        _state["stack_file"] = None
    logging.shutdown()
