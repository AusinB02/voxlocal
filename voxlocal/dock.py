"""A round microphone button that floats above every app."""
from __future__ import annotations

import ctypes
import tkinter as tk

from . import screens
from .overlay import ACCENT, BORDER, CARD, REC, _blend

TRANSPARENT = "#010203"
HOVER_FILL = "#8F73FF"
BUSY_FILL = "#2C3247"
BUSY_ICON = "#AAB1C5"
ALPHA_IDLE = 0.55
ALPHA_HOVER = 0.92

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetParent.argtypes = [ctypes.c_void_p]
user32.GetParent.restype = ctypes.c_void_p
user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int


class MicDock:
    """Small always-on-top button. Click it to talk, drag it to move."""

    def __init__(
        self,
        master: tk.Misc,
        on_toggle,
        on_saved,
        x: int = -1,
        y: int = -1,
        shown: bool = True,
    ) -> None:
        self.on_toggle = on_toggle
        self.on_saved = on_saved
        self.mode = "idle"
        self._shown = False
        self._shot_hidden = False
        self._drag: dict | None = None
        self._hover = False
        self._pulse = 0.0
        self._job: str | None = None
        self._scale = self._dpi_scale(master)
        self.size = int(round(60 * self._scale))

        self.top = tk.Toplevel(master)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        try:
            self.top.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        self.top.attributes("-alpha", ALPHA_IDLE)

        self.canvas = tk.Canvas(
            self.top,
            width=self.size,
            height=self.size,
            bg=TRANSPARENT,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Enter>", self._enter)
        self.canvas.bind("<Leave>", self._leave)

        self.top.update_idletasks()
        self._set_no_activate()
        self._place(x, y)
        self._draw()
        if shown:
            self.show()

    # ---------------------------------------------------------------- window
    @staticmethod
    def _dpi_scale(master: tk.Misc) -> float:
        try:
            from customtkinter import ScalingTracker

            scale = float(ScalingTracker.get_window_dpi_scaling(master))
        except Exception:
            scale = master.winfo_fpixels("1i") / 96.0
        return max(1.0, min(3.0, scale))

    def _set_no_activate(self) -> None:
        """A click must not take focus away from the game or the browser."""
        try:
            hwnd = user32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            )
        except Exception:
            pass

    def _default_position(self) -> tuple[int, int]:
        """Right side, halfway down the main screen."""
        left, top, right, bottom = screens.primary_work_area(self.top)
        margin = int(round(24 * self._scale))
        x = right - self.size - margin
        y = top + max(0, (bottom - top - self.size) // 2)
        return int(x), int(y)

    def _place(self, x: int, y: int) -> tuple[int, int]:
        if x < 0 or y < 0 or not screens.rect_is_visible(
            self.top, int(x), int(y), self.size, self.size
        ):
            x, y = self._default_position()
        return self._apply_position(x, y)

    def _apply_position(self, x: int, y: int) -> tuple[int, int]:
        x, y = screens.clamp_to_virtual(
            self.top, int(x), int(y), self.size, self.size
        )
        self.top.geometry(f"{self.size}x{self.size}+{x}+{y}")
        return x, y

    def reset_position(self) -> None:
        """Bring the mic button back to the main screen."""
        x, y = self._default_position()
        x, y = self._apply_position(x, y)
        self.top.lift()
        if self.on_saved is not None:
            try:
                self.on_saved(x, y)
            except Exception:
                pass

    def _apply_alpha(self) -> None:
        if self._shown:
            self.top.attributes("-alpha", ALPHA_HOVER if self._hover else ALPHA_IDLE)

    def show(self) -> None:
        self._shown = True
        self.top.deiconify()
        self.top.attributes("-topmost", True)
        self.top.lift()
        self._apply_alpha()
        self._draw()
        if self.mode in ("recording", "busy"):
            self._start_animation()

    def hide(self) -> None:
        self._shown = False
        self._stop_animation()
        self.top.withdraw()

    def set_shown(self, shown: bool) -> None:
        if shown:
            self.show()
        else:
            self.hide()

    def prepare_shot(self) -> None:
        """Move the button out of the way for the screenshot."""
        if self._shown:
            self._shot_hidden = True
            self.top.withdraw()

    def after_shot(self) -> None:
        if self._shot_hidden:
            self._shot_hidden = False
            if self._shown:
                self.top.deiconify()
                self.top.attributes("-topmost", True)
                self._apply_alpha()

    # ----------------------------------------------------------------- state
    def set_mode(self, mode: str) -> None:
        if mode == self.mode:
            return
        self.mode = mode
        if mode in ("recording", "busy"):
            self._start_animation()
        else:
            self._stop_animation()
        self._draw()

    # ----------------------------------------------------------------- input
    def _press(self, event) -> None:
        if self._shot_hidden:
            return
        self._drag = {
            "x": event.x_root,
            "y": event.y_root,
            "left": self.top.winfo_x(),
            "top": self.top.winfo_y(),
            "moved": False,
            "now": None,
        }

    def _motion(self, event) -> None:
        drag = self._drag
        if drag is None:
            return
        dx = event.x_root - drag["x"]
        dy = event.y_root - drag["y"]
        if not drag["moved"] and abs(dx) < 4 and abs(dy) < 4:
            return
        drag["moved"] = True
        drag["now"] = self._apply_position(drag["left"] + dx, drag["top"] + dy)

    def _release(self, _event) -> None:
        drag = self._drag
        self._drag = None
        if drag is None:
            return
        if drag["moved"]:
            x, y = drag["now"] or self._apply_position(
                self.top.winfo_x(), self.top.winfo_y()
            )
            if not screens.rect_is_visible(self.top, x, y, self.size, self.size):
                x, y = self._default_position()
                x, y = self._apply_position(x, y)
            try:
                self.on_saved(x, y)
            except Exception:
                pass
        elif self.mode != "busy":
            self.on_toggle()

    def _enter(self, _event) -> None:
        self._hover = True
        self._apply_alpha()
        self._draw()

    def _leave(self, _event) -> None:
        self._hover = False
        self._apply_alpha()
        self._draw()

    # ------------------------------------------------------------------ draw
    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        size = self.size
        center = size / 2
        s = self._scale
        radius = center - 3 * s
        recording = self.mode == "recording"
        busy = self.mode == "busy"

        if recording:
            ring = radius - 1.5 * s + self._pulse * 2.5 * s
            c.create_oval(
                center - ring,
                center - ring,
                center + ring,
                center + ring,
                outline=_blend(REC, "#000000", 0.15),
                width=max(1, int(round(s))),
            )

        c.create_oval(
            center - radius,
            center - radius,
            center + radius,
            center + radius,
            fill=CARD,
            outline=BORDER,
            width=max(1, int(round(s))),
        )
        inner = radius - 3.2 * s
        if recording:
            fill = REC
        elif busy:
            fill = BUSY_FILL
        else:
            fill = HOVER_FILL if self._hover else ACCENT
        c.create_oval(
            center - inner,
            center - inner,
            center + inner,
            center + inner,
            fill=fill,
            outline="",
        )

        if busy:
            spinner = inner - 2 * s
            c.create_arc(
                center - spinner,
                center - spinner,
                center + spinner,
                center + spinner,
                start=(self._pulse * 360.0) % 360.0,
                extent=100,
                style=tk.ARC,
                outline="#FFFFFF",
                width=max(1, int(round(1.6 * s))),
            )

        self._draw_mic(center, "#FFFFFF" if not busy else BUSY_ICON)

    def _draw_mic(self, cx: float, color: str) -> None:
        c = self.canvas
        s = self._scale
        half = 3.6 * s
        top = cx - 13 * s
        line = max(1, int(round(2.4 * s)))
        c.create_oval(cx - half, top, cx + half, top + 8 * s, fill=color, outline="")
        c.create_rectangle(
            cx - half, top + 4 * s, cx + half, top + 11 * s, fill=color, outline=""
        )
        c.create_oval(
            cx - half, top + 7 * s, cx + half, top + 15 * s, fill=color, outline=""
        )
        c.create_arc(
            cx - 7.5 * s,
            top + 3 * s,
            cx + 7.5 * s,
            top + 17 * s,
            start=200,
            extent=140,
            style=tk.ARC,
            outline=color,
            width=line,
        )
        c.create_line(
            cx,
            top + 17 * s,
            cx,
            top + 22 * s,
            fill=color,
            width=line,
            capstyle=tk.ROUND,
        )
        c.create_line(
            cx - 4 * s,
            top + 22 * s,
            cx + 4 * s,
            top + 22 * s,
            fill=color,
            width=line,
            capstyle=tk.ROUND,
        )

    # ------------------------------------------------------------- animation
    def _start_animation(self) -> None:
        if self._job is None and self._shown:
            self._animate()

    def _stop_animation(self) -> None:
        if self._job is not None:
            try:
                self.top.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _animate(self) -> None:
        self._job = None
        if not self._shown or self.mode not in ("recording", "busy"):
            return
        self._pulse = (self._pulse + 0.1) % 1.0
        self._draw()
        self._job = self.top.after(70, self._animate)

    def destroy(self) -> None:
        self._stop_animation()
        try:
            self.top.destroy()
        except Exception:
            pass
