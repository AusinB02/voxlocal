"""A small always-on-top pill that shows the AI voice and agent state."""
from __future__ import annotations

import ctypes
import tkinter as tk
import tkinter.font as tkfont

from . import screens
from .overlay import ACCENT, BORDER, CARD, REC, TEXT, TRANSPARENT, _round_rect

MINT = "#3DDC97"
AMBER = "#FFB020"
SOFT_ACCENT = "#9D85FF"
DONE_BG = "#15251E"

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetParent.argtypes = [ctypes.c_void_p]
user32.GetParent.restype = ctypes.c_void_p
user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long

COLORS = {
    "starting": AMBER,
    "working": ACCENT,
    "speaking": SOFT_ACCENT,
    "ready": MINT,
    "error": REC,
}


class StatusPill:
    """Shows agent work and speech state. Drag the pill to move it."""

    BASE_WIDTH = 236
    BASE_HEIGHT = 46

    def __init__(
        self,
        master: tk.Misc,
        x: int = -1,
        y: int = -1,
        scale: float = 1.0,
        shown: bool = True,
        on_moved=None,
    ) -> None:
        self.on_moved = on_moved
        self.scale = max(0.5, min(2.0, float(scale)))
        self._shown = bool(shown)
        self.visible = False
        self.mode = "starting"
        self.text = "Starting speech engine..."
        self._pulse = 0.0
        self._job: str | None = None
        self._drag: dict | None = None
        self._scale = 1.0
        self._rows: list[dict] = []
        self.width = self.BASE_WIDTH
        self.row_height = self.BASE_HEIGHT
        self.height = self.BASE_HEIGHT
        self._pos = (max(-1, int(x)), max(-1, int(y)))

        self.top = tk.Toplevel(master)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        try:
            self.top.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(
            self.top,
            bg=TRANSPARENT,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)

        self.font = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        self._apply_scale()
        self._redraw()
        self.top.update_idletasks()
        self._set_no_activate()
        if self._shown:
            self.show()

    # ------------------------------------------------------------------ window
    def _set_no_activate(self) -> None:
        try:
            hwnd = user32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            )
        except Exception:
            pass

    def _default_position(self) -> tuple[int, int]:
        """Top center of the main screen. Never in a gap between monitors."""
        left, top, right, _bottom = screens.primary_work_area(self.top)
        x = left + max(0, (right - left - self.width) // 2)
        y = top + 22
        return int(x), int(y)

    def _clamp_position(self, x: int, y: int) -> tuple[int, int]:
        return screens.clamp_to_virtual(self.top, x, y, self.width, self.height)

    def _place(self) -> None:
        x, y = self._pos
        if x < 0 or y < 0 or not screens.rect_is_visible(
            self.top, x, y, self.width, self.height
        ):
            x, y = self._default_position()
        x, y = self._clamp_position(x, y)
        self._pos = (x, y)
        self.top.geometry(f"{self.width}x{self.height}+{x}+{y}")

    def reset_position(self) -> None:
        """Bring the pill back to the top center of the main screen."""
        x, y = self._default_position()
        x, y = self._clamp_position(x, y)
        self._pos = (x, y)
        self.top.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self.top.lift()
        self._redraw()
        if self.on_moved is not None:
            try:
                self.on_moved(x, y)
            except Exception:
                pass

    def _apply_scale(self) -> None:
        self._scale = self.scale
        self.width = max(150, int(round(self.BASE_WIDTH * self.scale)))
        self.row_height = max(30, int(round(self.BASE_HEIGHT * self.scale)))
        self.height = self.row_height * max(1, len(self._rows))
        self.font.configure(size=max(8, int(round(10 * self.scale))))
        self.canvas.configure(width=self.width, height=self.height)
        self._place()

    def set_scale(self, scale: float) -> None:
        self.scale = max(0.5, min(2.0, float(scale)))
        self._apply_scale()
        self._redraw()

    def show(self) -> None:
        self._shown = True
        self._place()
        if not self.visible:
            self.top.deiconify()
            self.visible = True
        self.top.attributes("-topmost", True)
        self.top.lift()
        self._redraw()
        self._start_animation()

    def hide(self) -> None:
        self._shown = False
        self.visible = False
        self._stop_animation()
        self.top.withdraw()

    def set_shown(self, shown: bool) -> None:
        if shown:
            self.show()
        else:
            self.hide()

    def destroy(self) -> None:
        self._stop_animation()
        try:
            self.top.destroy()
        except Exception:
            pass

    # ------------------------------------------------------------------- state
    def update(self, text: str, mode: str, rows: list[dict] | None = None) -> None:
        """Set the single state, or a list of rows: {"text", "done"}.

        Rows stack downward, one per working AI. A done row flashes green and
        then retracts when the caller removes it.
        """
        new_rows = [
            {"text": str(row.get("text", "")), "done": bool(row.get("done"))}
            for row in (rows or [])
        ]
        changed = text != self.text or mode != self.mode or new_rows != self._rows
        self.text = text
        self.mode = mode
        if changed:
            self._rows = new_rows
            self._apply_scale()
            self._redraw()
            if self._should_animate():
                self._start_animation()
            else:
                self._stop_animation()
        if self._shown and not self.visible:
            self.show()

    # -------------------------------------------------------------------- draw
    def _display_text(self, text: str | None = None) -> str:
        text = " ".join(str(self.text if text is None else text).split())
        max_chars = max(8, int((self.width - 44 * self._scale) / (6.6 * self._scale)))
        if len(text) > max_chars:
            text = text[: max_chars - 1].rstrip() + "..."
        return text

    def _redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        s = self._scale
        w, h = self.width, self.height
        rows = self._rows
        radius = max(6, int(round(16 * s)))
        single_done = len(rows) == 1 and rows[0]["done"]
        _round_rect(
            c,
            0.5,
            0.5,
            w - 0.5,
            h - 0.5,
            radius,
            fill=DONE_BG if single_done else CARD,
            outline=MINT if single_done else BORDER,
            width=1,
        )
        if rows:
            row_h = self.row_height
            pad = max(8, int(round(14 * s)))
            for index, row in enumerate(rows):
                top = index * row_h
                cy = top + row_h / 2
                if index > 0:
                    c.create_line(pad, top, w - pad, top, fill=BORDER)
                if row["done"]:
                    if len(rows) > 1:
                        inset = max(2, int(round(4 * s)))
                        _round_rect(
                            c,
                            inset,
                            top + inset,
                            w - inset,
                            top + row_h - inset,
                            max(4, int(round(10 * s))),
                            fill=DONE_BG,
                            outline="",
                            width=0,
                        )
                    self._draw_done_icon(c, int(round(21 * s)), cy, s)
                    color = MINT
                else:
                    self._draw_work_icon(c, int(round(21 * s)), cy, s, ACCENT)
                    color = TEXT
                c.create_text(
                    int(round(40 * s)),
                    cy,
                    anchor="w",
                    text=self._display_text(row["text"]),
                    fill=color,
                    font=self.font,
                )
            return
        color = COLORS.get(self.mode, ACCENT)
        cx = int(round(21 * s))
        cy = h / 2
        if self.mode == "ready":
            r = 5 * s
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline="")
        elif self.mode == "speaking":
            for index, factor in enumerate((0.45, 1.0, 0.65)):
                bar_w = max(2, int(round(3 * s)))
                bx = cx + (index - 1) * int(round(6 * s))
                height = (6 + 10 * factor) * s
                c.create_rectangle(
                    bx - bar_w / 2,
                    cy - height / 2,
                    bx + bar_w / 2,
                    cy + height / 2,
                    fill=color,
                    outline="",
                )
        elif self.mode == "error":
            r = 5 * s
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=2)
            c.create_line(cx - r * 0.6, cy - r * 0.6, cx + r * 0.6, cy + r * 0.6, fill=color, width=max(1, int(round(1.6 * s))))
            c.create_line(cx + r * 0.6, cy - r * 0.6, cx - r * 0.6, cy + r * 0.6, fill=color, width=max(1, int(round(1.6 * s))))
        else:
            self._draw_work_icon(c, cx, cy, s, color)
        c.create_text(
            int(round(40 * s)),
            cy,
            anchor="w",
            text=self._display_text(),
            fill=TEXT,
            font=self.font,
        )

    def _draw_work_icon(self, c, cx: float, cy: float, s: float, color: str) -> None:
        r = 7 * s
        start = (self._pulse * 360.0) % 360.0
        c.create_oval(
            cx - r * 0.42,
            cy - r * 0.42,
            cx + r * 0.42,
            cy + r * 0.42,
            fill=color,
            outline="",
        )
        c.create_arc(
            cx - r,
            cy - r,
            cx + r,
            cy + r,
            start=start,
            extent=110,
            style=tk.ARC,
            outline=color,
            width=max(1, int(round(2 * s))),
        )

    def _draw_done_icon(self, c, cx: float, cy: float, s: float) -> None:
        r = 7 * s
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=MINT, outline="")
        c.create_line(
            cx - r * 0.45,
            cy + r * 0.02,
            cx - r * 0.1,
            cy + r * 0.36,
            cx + r * 0.5,
            cy - r * 0.34,
            fill=CARD,
            width=max(2, int(round(1.8 * s))),
            capstyle=tk.ROUND,
            joinstyle=tk.ROUND,
        )

    # --------------------------------------------------------------- animation
    def _should_animate(self) -> bool:
        if self._rows:
            return any(not row["done"] for row in self._rows)
        return self.mode in ("starting", "working", "speaking")

    def _start_animation(self) -> None:
        if self._job is None and self._shown and self._should_animate():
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
        if not self._shown or not self._should_animate():
            return
        self._pulse = (self._pulse + 0.14) % 1.0
        self._redraw()
        self._job = self.top.after(80, self._animate)

    # ------------------------------------------------------------------- drag
    def _press(self, event) -> None:
        self._drag = {
            "x": event.x_root,
            "y": event.y_root,
            "left": self._pos[0],
            "top": self._pos[1],
            "moved": False,
        }

    def _motion(self, event) -> None:
        drag = self._drag
        if drag is None:
            return
        dx = event.x_root - drag["x"]
        dy = event.y_root - drag["y"]
        if not drag["moved"] and abs(dx) < 3 and abs(dy) < 3:
            return
        drag["moved"] = True
        self._pos = self._clamp_position(drag["left"] + dx, drag["top"] + dy)
        self.top.geometry(f"{self.width}x{self.height}+{self._pos[0]}+{self._pos[1]}")

    def _release(self, _event) -> None:
        drag = self._drag
        self._drag = None
        if drag is None or not drag["moved"]:
            return
        if not screens.rect_is_visible(
            self.top, self._pos[0], self._pos[1], self.width, self.height
        ):
            self.reset_position()
            return
        if self.on_moved is not None:
            try:
                self.on_moved(self._pos[0], self._pos[1])
            except Exception:
                pass
