"""A small always-on-top pill that shows what VoicePaste is doing."""
from __future__ import annotations

import ctypes
import math
import tkinter as tk
import tkinter.font as tkfont

TRANSPARENT = "#010203"
CARD = "#11151E"
BORDER = "#2A3142"
TEXT = "#F3F5F9"
MUTED = "#8B93A7"
ACCENT = "#7C5CFF"
REC = "#FF4D6D"
AMBER = "#FFB020"
GREEN = "#3DDC97"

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


def _blend(color_a: str, color_b: str, amount: float) -> str:
    amount = max(0.0, min(1.0, amount))
    a = tuple(int(color_a[i : i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(color_b[i : i + 2], 16) for i in (1, 3, 5))
    mixed = tuple(round(x + (y - x) * amount) for x, y in zip(a, b))
    return "#%02x%02x%02x" % mixed


def _round_rect(canvas: tk.Canvas, x1, y1, x2, y2, radius, **kwargs):
    points = [
        x1 + radius,
        y1,
        x2 - radius,
        y1,
        x2,
        y1,
        x2,
        y1 + radius,
        x2,
        y2 - radius,
        x2,
        y2,
        x2 - radius,
        y2,
        x1 + radius,
        y2,
        x1,
        y2,
        x1,
        y2 - radius,
        x1,
        y1 + radius,
        x1,
        y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class RecordingOverlay:
    WIDTH = 430
    HEIGHT = 86

    def __init__(
        self,
        master: tk.Misc,
        hotkey_text: str,
        on_stop,
        on_shot=None,
        shot_hotkey_text: str = "Ctrl + Alt + S",
    ) -> None:
        self.hotkey_text = hotkey_text.replace(" ", "")
        self.shot_hotkey_text = shot_hotkey_text.replace(" ", "")
        self.shot_hotkey_ok = True
        self.stop_hotkey_ok = True
        self.on_stop = on_stop
        self.on_shot = on_shot
        self.shots = 0
        self.mode = "idle"
        self.visible = False
        self._shot_hidden = False
        self._level = 0.0
        self._smooth_level = 0.0
        self._pulse = 0.0
        self._job: str | None = None
        self._notice_job: str | None = None
        self.hint_text = ""
        self.listening_target: str | None = None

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
            width=self.WIDTH,
            height=self.HEIGHT,
            bg=TRANSPARENT,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._clicked)

        self.font_title = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        self.font_hint = tkfont.Font(family="Segoe UI", size=9)
        self.font_timer = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.font_badge = tkfont.Font(family="Segoe UI", size=8, weight="bold")

        self._build()
        self.top.update_idletasks()
        self._set_no_activate()

    def _build(self) -> None:
        c = self.canvas
        _round_rect(
            c, 1, 1, self.WIDTH - 1, self.HEIGHT - 1, 20, fill=CARD, outline=BORDER
        )
        self.glow = c.create_oval(13, 13, 33, 33, fill="", outline="", width=2)
        self.dot = c.create_oval(18, 18, 28, 28, fill=REC, outline="")
        self.title = c.create_text(
            40, 23, anchor="w", text="Listening", fill=TEXT, font=self.font_title
        )
        self.timer = c.create_text(
            self.WIDTH - 98,
            23,
            anchor="e",
            text="0:00",
            fill=REC,
            font=self.font_timer,
        )
        self.hint = c.create_text(
            40,
            57,
            anchor="w",
            text="",
            fill=MUTED,
            font=self.font_hint,
            width=self.WIDTH - 200,
        )
        self.bars = []
        for index in range(11):
            x = self.WIDTH - 150 + index * 8
            bar = c.create_rectangle(
                x, 54, x + 4, 56, fill=REC, outline="", width=0
            )
            self.bars.append(bar)
        self._draw_camera()

    def _draw_camera(self) -> None:
        """A round camera button on the right. Click it for a picture."""
        c = self.canvas
        cx = self.WIDTH - 54
        cy = 24
        radius = 19
        self._shot_bounds = (
            cx - radius,
            cy - radius,
            cx + radius,
            cy + radius,
        )
        self._camera_items = [
            c.create_oval(
                cx - radius,
                cy - radius,
                cx + radius,
                cy + radius,
                fill=ACCENT,
                outline="",
            ),
            c.create_rectangle(
                cx - 5, cy - 9, cx + 3, cy - 4, fill="#FFFFFF", outline=""
            ),
            _round_rect(
                c,
                cx - 11,
                cy - 5,
                cx + 11,
                cy + 9,
                3,
                fill="#FFFFFF",
                outline="",
            ),
            c.create_oval(cx - 4, cy - 1, cx + 5, cy + 8, fill=ACCENT, outline=""),
        ]
        badge_x = cx + 12
        badge_y = cy - 12
        self._badge_items = [
            c.create_oval(
                badge_x - 8,
                badge_y - 8,
                badge_x + 8,
                badge_y + 8,
                fill=GREEN,
                outline=CARD,
                width=2,
            ),
            c.create_text(
                badge_x,
                badge_y,
                text="0",
                fill="#0B0F16",
                font=self.font_badge,
            ),
        ]
        self._apply_badge()

    def _set_no_activate(self) -> None:
        try:
            self.top.update_idletasks()
            hwnd = user32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            )
        except Exception:
            pass

    def _place(self) -> None:
        screen_width = self.top.winfo_screenwidth()
        x = max(0, (screen_width - self.WIDTH) // 2)
        self.top.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+24")

    def _show(self, mode: str, title: str, hint: str, color: str) -> None:
        self.mode = mode
        if self._notice_job is not None:
            try:
                self.top.after_cancel(self._notice_job)
            except Exception:
                pass
            self._notice_job = None
        self.hint_text = hint
        self._place()
        self.canvas.itemconfigure(self.dot, fill=color)
        self.canvas.itemconfigure(self.glow, outline=_blend(color, CARD, 0.55))
        self.canvas.itemconfigure(self.title, text=title)
        self.canvas.itemconfigure(self.hint, text=hint)
        self.canvas.itemconfigure(self.timer, text="0:00", fill=color)
        self.canvas.itemconfigure(self.bars[0], fill=color)
        for bar in self.bars:
            self.canvas.itemconfigure(bar, fill=color)
            self.canvas.coords(bar, *self._bar_coords(bar, 0.0))
        listening = mode == "listening"
        for item in self._camera_items:
            self.canvas.itemconfigure(
                item, state="normal" if listening else "hidden"
            )
        self._apply_badge()
        if not self.visible:
            self.top.deiconify()
            self.visible = True
        self.top.lift()
        self._start_animation()

    def show_listening(self, target_label: str | None) -> None:
        self.listening_target = target_label
        self._show("listening", "Listening", self._listening_hint(target_label), REC)

    def _listening_hint(self, target_label: str | None = None) -> str:
        where = target_label or self.listening_target or "No app"
        if self.shot_hotkey_ok and self.shot_hotkey_text:
            action = f"camera or {self.shot_hotkey_text} adds a shot"
        else:
            action = "camera adds a shot"
        if self.stop_hotkey_ok and self.hotkey_text:
            stop = f"{self.hotkey_text} stops"
        else:
            stop = "click the bar to stop"
        return f"{where}  ·  {action}  ·  {stop}"

    def set_hotkeys(self, talk_text: str, shot_text: str) -> None:
        """Use the shortcuts the user picked in the main window."""
        self.hotkey_text = talk_text.replace(" ", "")
        self.shot_hotkey_text = shot_text.replace(" ", "")
        self._refresh_listening_hint()

    def set_talk_hotkey(self, ok: bool) -> None:
        """Say that the shortcut is unavailable, but keep the stop button."""
        self.stop_hotkey_ok = bool(ok)
        self._refresh_listening_hint()

    def set_shot_hotkey(self, ok: bool) -> None:
        """Hide the shortcut from the hint when Windows refuses it."""
        self.shot_hotkey_ok = bool(ok)
        self._refresh_listening_hint()

    def _refresh_listening_hint(self) -> None:
        if self.mode != "listening":
            return
        self.hint_text = self._listening_hint()
        if self._notice_job is None:
            self.canvas.itemconfigure(self.hint, text=self.hint_text)

    def show_working(self) -> None:
        self._show("working", "Transcribing", "Running on your PC", AMBER)

    def show_notice(self, title: str) -> None:
        self._show("working", title, "Then I'll paste your words", AMBER)

    def show_done(self, title: str, hint: str) -> None:
        self._show("done", title, hint, GREEN)

    def show_error(self, title: str, hint: str) -> None:
        self._show("error", title, hint, REC)

    def set_elapsed(self, seconds: float) -> None:
        minutes = int(seconds) // 60
        secs = int(seconds) % 60
        self.canvas.itemconfigure(self.timer, text=f"{minutes}:{secs:02d}")

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, level))

    def set_shot_count(self, count: int) -> None:
        self.shots = max(0, int(count))
        self._apply_badge()

    def show_shot_notice(self, text: str) -> None:
        """Say what happened to a picture without leaving Listening."""
        if self.mode != "listening":
            return
        if self._notice_job is not None:
            try:
                self.top.after_cancel(self._notice_job)
            except Exception:
                pass
        self.canvas.itemconfigure(self.hint, text=text)
        self._notice_job = self.top.after(1500, self._end_shot_notice)

    def _end_shot_notice(self) -> None:
        self._notice_job = None
        if self.mode == "listening":
            self.canvas.itemconfigure(self.hint, text=self.hint_text)

    def _apply_badge(self) -> None:
        show = self.shots > 0 and self.mode == "listening"
        for item in self._badge_items:
            self.canvas.itemconfigure(item, state="normal" if show else "hidden")
        if show:
            self.canvas.itemconfigure(self._badge_items[1], text=str(self.shots))

    def prepare_shot(self) -> None:
        """Hide the pill so the camera does not see it."""
        if self.visible:
            self._shot_hidden = True
            self.top.withdraw()

    def after_shot(self) -> None:
        if self._shot_hidden:
            self._shot_hidden = False
            if self.visible:
                self.top.deiconify()
                self.top.attributes("-topmost", True)
                self.top.lift()

    def _bar_coords(self, bar, level: float):
        x1, _y1, x2, _y2 = self.canvas.coords(bar)
        center = 55
        height = 3 + level * 16
        return (x1, center - height / 2, x2, center + height / 2)

    def _start_animation(self) -> None:
        if self._job is None:
            self._animate()

    def _animate(self) -> None:
        if not self.visible:
            self._job = None
            return
        self._pulse = (self._pulse + 0.12) % (math.pi * 2)
        self._smooth_level = self._smooth_level * 0.6 + self._level * 0.4
        wave = 0.55 + 0.45 * (math.sin(self._pulse) * 0.5 + 0.5)
        if self.mode == "listening":
            for index, bar in enumerate(self.bars):
                local = 0.35 + 0.65 * abs(
                    math.sin(self._pulse * 1.7 + index * 0.55)
                )
                level = max(0.06, self._smooth_level * local)
                self.canvas.coords(bar, *self._bar_coords(bar, level))
            ring = 9 + wave * 3
            self.canvas.coords(
                self.glow, 23 - ring, 23 - ring, 23 + ring, 23 + ring
            )
        else:
            for index, bar in enumerate(self.bars):
                level = 0.18 if self.mode == "working" else 0.08
                level *= 0.6 + 0.4 * abs(math.sin(self._pulse + index * 0.5))
                self.canvas.coords(bar, *self._bar_coords(bar, level))
            self.canvas.coords(self.glow, 14, 14, 32, 32)
        self._job = self.top.after(70, self._animate)

    def hide(self) -> None:
        self.visible = False
        if self._job is not None:
            try:
                self.top.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        self.top.withdraw()

    def destroy(self) -> None:
        try:
            self.top.destroy()
        except Exception:
            pass

    def _clicked(self, event) -> None:
        if self.mode != "listening":
            return
        x1, y1, x2, y2 = self._shot_bounds
        if (
            self.on_shot is not None
            and x1 <= event.x <= x2
            and y1 <= event.y <= y2
        ):
            self.on_shot()
            return
        self.on_stop()
