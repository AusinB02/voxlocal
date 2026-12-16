"""VoxLocal entry point: local dictation and AI voice in one Windows app."""
from __future__ import annotations

import ctypes
import logging
import sys


def _single_instance() -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, "Local\\VoxLocal.SingleInstance")
    if not handle:
        return True
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def main() -> int:
    from voxlocal.config import LOG_PATH, ensure_app_dir

    ensure_app_dir()
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )

    if not _single_instance():
        ctypes.windll.user32.MessageBoxW(
            None, "VoxLocal is already open.", "VoxLocal", 0x40
        )
        return 0

    from voxlocal.ui import VoxLocalApp

    app = VoxLocalApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
