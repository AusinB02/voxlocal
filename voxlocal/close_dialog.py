"""The close pop-up: quit fully, or keep running in the system tray."""
from __future__ import annotations

import logging
import tkinter as tk

import customtkinter as ctk

from . import screens

logger = logging.getLogger(__name__)

DIALOG_W = 480
DIALOG_H = 270
TRANSPARENT = "#010203"
CARD = "#12161F"
BORDER = "#2A3142"
TEXT = "#F3F5F9"
MUTED = "#8B93A7"
RED = "#D6403B"
RED_HOVER = "#E2534D"
LIGHT = "#EEF1F7"
LIGHT_HOVER = "#FFFFFF"
DARK_TEXT = "#141822"


class CloseDialog(ctk.CTkToplevel):
    """Small modal card with two choices: Close app, or Go to taskbar."""

    def __init__(self, master, on_close, on_taskbar, on_cancel=None) -> None:
        super().__init__(master, fg_color=TRANSPARENT)
        self._on_close = on_close
        self._on_taskbar = on_taskbar
        self._on_cancel = on_cancel
        self._done = False
        self.withdraw()
        self.title("Close VoxLocal?")
        self.overrideredirect(True)
        self.resizable(False, False)
        try:
            self.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        try:
            self.transient(master)
        except Exception:
            pass

        card = ctk.CTkFrame(
            self,
            fg_color=CARD,
            corner_radius=18,
            border_width=1,
            border_color=BORDER,
        )
        card.pack(fill="both", expand=True, padx=1, pady=1)

        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=(20, 20))

        ctk.CTkLabel(
            body,
            text="Close VoxLocal?",
            font=ctk.CTkFont(family="Segoe UI", size=19, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            body,
            text=(
                "Close app quits fully: speech stops and the overlay goes away. "
                "Go to taskbar hides VoxLocal in the system tray at the bottom right, "
                "so agents can still speak. Click the VoxLocal tray icon to open it "
                "again."
            ),
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=MUTED,
            justify="left",
            anchor="w",
            wraplength=330,
        ).pack(fill="x", pady=(8, 12))

        buttons = ctk.CTkFrame(body, fg_color="transparent")
        buttons.pack(fill="x", side="bottom")
        buttons.grid_columnconfigure(0, weight=1, uniform="buttons")
        buttons.grid_columnconfigure(1, weight=1, uniform="buttons")

        self.close_button = ctk.CTkButton(
            buttons,
            text="Close app",
            height=42,
            corner_radius=10,
            fg_color=RED,
            hover_color=RED_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=lambda: self._finish(self._on_close),
        )
        self.close_button.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.tray_button = ctk.CTkButton(
            buttons,
            text="Go to taskbar",
            height=42,
            corner_radius=10,
            fg_color=LIGHT,
            hover_color=LIGHT_HOVER,
            text_color=DARK_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=lambda: self._finish(self._on_taskbar),
        )
        self.tray_button.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        self.bind("<Escape>", lambda _event: self._finish(self._on_cancel))
        self.bind("<Return>", lambda _event: self._finish(self._on_taskbar))
        self.protocol(
            "WM_DELETE_WINDOW", lambda: self._finish(self._on_cancel)
        )
        self._place_over_master(master)
        self.deiconify()
        self.after(15, self._activate)

    # ------------------------------------------------------------------ window
    def _place_over_master(self, master) -> None:
        x, y = -1, -1
        try:
            master.update_idletasks()
            mw, mh = master.winfo_width(), master.winfo_height()
            if mw > 50 and mh > 50:
                x = master.winfo_rootx() + (mw - DIALOG_W) // 2
                y = master.winfo_rooty() + (mh - DIALOG_H) // 2
        except Exception:
            x, y = -1, -1
        if x < 0 or y < 0 or not screens.rect_is_visible(
            self, x, y, DIALOG_W, DIALOG_H
        ):
            left, top, right, bottom = screens.primary_work_area(self)
            x = left + max(0, (right - left - DIALOG_W) // 2)
            y = top + max(0, (bottom - top - DIALOG_H) // 2)
        x, y = screens.clamp_to_virtual(self, x, y, DIALOG_W, DIALOG_H)
        try:
            dpi = float(ctk.ScalingTracker.get_window_dpi_scaling(self))
        except Exception:
            dpi = 1.0
        if dpi <= 0.01:
            dpi = 1.0
        self.geometry(
            f"{round(DIALOG_W / dpi)}x{round(DIALOG_H / dpi)}+{x}+{y}"
        )

    def _activate(self) -> None:
        if self._done:
            return
        try:
            self.attributes("-topmost", True)
            self.lift()
            self.focus_force()
            self.grab_set()
        except Exception:
            pass

    # ------------------------------------------------------------------ action
    def _finish(self, callback) -> None:
        if self._done:
            return
        self._done = True
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        if callback is not None:
            try:
                callback()
            except Exception:
                logger.exception("Close pop-up action failed")

    def force_close(self) -> None:
        """Remove the dialog without running a callback (during app quit)."""
        self._done = True
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
