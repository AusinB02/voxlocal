"""VoxLocal main window: dictation and AI voice in one place."""
from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path

import customtkinter as ctk
import numpy as np

from . import audio, diagnostics
from .bridge import start_servers
from .close_dialog import CloseDialog
from .config import (
    HISTORY_LIMIT,
    MODELS_DIR,
    REPLIES_LIMIT,
    HistoryEntry,
    ReplyEntry,
    load_history,
    load_replies,
    load_settings,
    save_history,
    save_replies,
    save_settings,
)
from .context import (
    ScreenContext,
    add_shot,
    build_context_prefix,
    capture_context,
    capture_shot,
)
from .dock import MicDock
from .emotion import annotate, describe, speech_level_db
from .engine import Transcriber, TranscriptionError
from .hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    MODIFIER_KEYS,
    HotkeyListener,
    format_hotkey,
    tk_event_to_vk,
    tk_modifiers,
)
from .input_win import choose_auto_send, deliver_text, set_clipboard_text
from .overlay import RecordingOverlay, _blend, _round_rect
from .recorder import Recorder, Recording, read_wav
from .remote import PhoneRemote, new_token
from .status_pill import StatusPill
from .tray import TrayIcon
from .tts import TTSService
from .windowinfo import (
    AppWindow,
    ForegroundWatcher,
    available_ai_app,
    best_ai_window,
    current_window,
    resolve_target,
)

logger = logging.getLogger(__name__)

BG = "#090B10"
CARD = "#12161F"
CARD_2 = "#1A2030"
BORDER = "#232A3A"
TEXT = "#F3F5F9"
MUTED = "#8B93A7"
MUTED_2 = "#666E82"
ACCENT = "#7C5CFF"
ACCENT_HOVER = "#8F73FF"
REC = "#FF4D6D"
GREEN = "#3DDC97"
PILL_DONE_SECONDS = 1.1
AMBER = "#FFB020"


def asset_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name


def current_mic_name() -> str:
    try:
        import sounddevice as sd

        with audio.PORTAUDIO_LOCK:
            return str(sd.query_devices(kind="input")["name"])
    except Exception:
        return "No microphone"


def _fmt_mult(value: float) -> str:
    text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return f"{text}×"

class TalkButton(tk.Canvas):
    """A round mic button drawn by hand to keep it crisp at every size."""

    def __init__(self, master, size: int = 138, bg: str = CARD, on_click=None):
        super().__init__(
            master,
            width=size,
            height=size,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.size = size
        self.mode = "idle"
        self.hover = False
        self._pulse = 0.0
        self._job: str | None = None
        self.on_click = on_click
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)
        self._draw()

    def _scale(self, value: float) -> float:
        return value * self.size / 138.0

    def set_mode(self, mode: str) -> None:
        if mode == self.mode:
            return
        self.mode = mode
        self.configure(cursor="hand2" if mode == "idle" else "arrow")
        if mode in ("recording", "busy"):
            self._start_animation()
        else:
            self._stop_animation()
        self._draw()

    def _start_animation(self) -> None:
        if self._job is None:
            self._animate()

    def _stop_animation(self) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _animate(self) -> None:
        self._pulse = (self._pulse + 0.09) % 1.0
        self._draw()
        self._job = self.after(60, self._animate)

    def _enter(self, _event) -> None:
        self.hover = True
        self._draw()

    def _leave(self, _event) -> None:
        self.hover = False
        self._draw()

    def _click(self, _event) -> None:
        if self.on_click and self.mode != "busy":
            self.on_click()

    def _draw(self) -> None:
        c = self
        c.delete("all")
        center = self.size / 2
        radius = self._scale(50)
        recording = self.mode == "recording"
        busy = self.mode == "busy"

        if recording:
            for index in range(3):
                phase = (self._pulse + index / 3.0) % 1.0
                ring_radius = radius + self._scale(6 + phase * 16)
                color = _blend(REC, CARD, 0.65 + phase * 0.3)
                c.create_oval(
                    center - ring_radius,
                    center - ring_radius,
                    center + ring_radius,
                    center + ring_radius,
                    outline=color,
                    width=self._scale(2),
                )

        if not recording:
            halo = self._scale(58)
            c.create_oval(
                center - halo,
                center - halo,
                center + halo,
                center + halo,
                fill=CARD_2,
                outline="",
            )

        if recording:
            fill, outline = REC, _blend(REC, "#000000", 0.25)
        elif busy:
            fill, outline = "#2C3247", "#3A425C"
        else:
            fill = ACCENT_HOVER if self.hover else ACCENT
            outline = _blend(ACCENT, "#000000", 0.15)

        c.create_oval(
            center - radius,
            center - radius,
            center + radius,
            center + radius,
            fill=fill,
            outline=outline,
            width=self._scale(1),
        )

        if busy:
            spinner = radius + self._scale(8)
            start = (self._pulse * 360.0) % 360.0
            c.create_arc(
                center - spinner,
                center - spinner,
                center + spinner,
                center + spinner,
                start=start,
                extent=100,
                style=tk.ARC,
                outline=_blend(ACCENT, CARD, 0.15),
                width=self._scale(2.4),
            )

        icon = "#FFFFFF" if not busy else "#AAB1C5"
        self._draw_mic(center, icon)

    def _draw_mic(self, cx: float, color: str) -> None:
        c = self
        top = cx - self._scale(32)
        capsule_w = self._scale(9)
        c.create_oval(
            cx - capsule_w,
            top,
            cx + capsule_w,
            top + self._scale(20),
            fill=color,
            outline="",
        )
        c.create_rectangle(
            cx - capsule_w,
            top + self._scale(10),
            cx + capsule_w,
            top + self._scale(26),
            fill=color,
            outline="",
        )
        c.create_oval(
            cx - capsule_w,
            top + self._scale(16),
            cx + capsule_w,
            top + self._scale(36),
            fill=color,
            outline="",
        )
        c.create_arc(
            cx - self._scale(18),
            cx - self._scale(14),
            cx + self._scale(18),
            cx + self._scale(22),
            start=200,
            extent=140,
            style=tk.ARC,
            outline=color,
            width=self._scale(3.2),
        )
        c.create_line(
            cx,
            cx + self._scale(20),
            cx,
            cx + self._scale(28),
            fill=color,
            width=self._scale(3.2),
            capstyle=tk.ROUND,
        )
        c.create_line(
            cx - self._scale(7),
            cx + self._scale(29),
            cx + self._scale(7),
            cx + self._scale(29),
            fill=color,
            width=self._scale(3.2),
            capstyle=tk.ROUND,
        )


class VoxLocalApp(ctk.CTk):
    def __init__(self) -> None:
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)

        self.settings = load_settings()
        self._history = load_history()
        self._replies = load_replies()
        self._shot_count = 0
        self._taking_shot = False
        self.recorder = Recorder()
        self.watcher = ForegroundWatcher()
        self.watcher.start()
        self.engine = Transcriber(self.settings.model, str(asset_model_dir()))
        self.engine.start()
        self.tts = TTSService(
            self.settings, MODELS_DIR, save_settings=save_settings
        )
        self.tts.start()
        self.events: queue.Queue = queue.Queue()
        self._servers = start_servers(
            self.tts, on_show=lambda: self.events.put(("tray_open", None))
        )
        self.pill: StatusPill | None = None
        self._pill_done: dict[str, float] = {}
        self._pill_worker_text: dict[str, str] = {}
        self._voice_sig = ""
        self._voices_shown = 0
        self._tts_syncing = False
        self._clip_play_id: int | None = None
        self._clip_play_text = ""
        self._clip_play_kind = ""
        self._history_play_buttons: list[tuple[str, ctk.CTkButton]] = []
        self._reply_play_buttons: list[tuple[str, ctk.CTkButton]] = []
        self._last_reply_id = 0
        self.mode = "idle"
        self._target: AppWindow | None = None
        self._target_at_start: AppWindow | None = None
        self._last_text = ""
        self._record_job: str | None = None
        self._hide_job: str | None = None
        self._saved_job: str | None = None
        self._center_job: str | None = None
        self._status_job: str | None = None
        self._record_status_job: str | None = None
        self._engine_state = ""
        self._hotkey: HotkeyListener | None = None
        self._closing = False
        self._hidden_to_tray = False
        self._was_maximized = False
        self._close_dialog: CloseDialog | None = None
        self._screen_context: ScreenContext | None = None
        self.dock: MicDock | None = None
        self._phone: PhoneRemote | None = None
        self._phone_url = ""
        self._capture_target: str | None = None
        self._capture_keys_down: set[str] = set()
        self._capture_press_bind: str | None = None
        self._capture_release_bind: str | None = None
        self._hotkey_note_job: str | None = None
        self._apply_window()
        self._build_ui()
        self._init_overlay()
        self.talk.set_mode("idle")
        self.tray = TrayIcon(
            asset_path("voxlocal.ico"),
            on_open=lambda: self.events.put(("tray_open", None)),
            on_quit=lambda: self.events.put(("tray_quit", None)),
        )
        self.tray.start()
        self.after(180, self._poll_tts)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._poll_events)
        self.after(120, self._start_hotkey)
        self.after(400, self._poll_state)
        self.after(250, self._refresh_target_display)
        if self.settings.phone_remote:
            self.after(420, self._restore_phone_remote)
        if self.settings.start_in_tray:
            # Open in the system tray: no main window until the user asks.
            self._hidden_to_tray = True
            self.withdraw()
            logger.info("Started in the system tray")

    # ------------------------------------------------------------------ window
    def _apply_window(self) -> None:
        self.title("VoxLocal")
        self.resizable(True, True)
        try:
            ctk.ScalingTracker.get_window_dpi_scaling(self)
        except Exception:
            pass
        # CustomTkinter multiplies width and height by the display scaling.
        # Convert the wanted Tk pixel size first so the window fits the screen.
        try:
            dpi = float(ctk.ScalingTracker.get_window_dpi_scaling(self))
        except Exception:
            dpi = 1.0
        if dpi <= 0.01:
            dpi = 1.0
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(1560, max(960, screen_w - 120))
        height = min(1080, max(640, screen_h - 80))
        x = max(0, (screen_w - width) // 2)
        y = max(20, (screen_h - height) // 2 - 6)
        self.geometry(
            f"{round(width / dpi)}x{round(height / dpi)}+{x}+{y}"
        )
        self.minsize(
            round(min(1120, width) / dpi), round(min(680, height) / dpi)
        )
        try:
            self.iconbitmap(str(asset_path("voxlocal.ico")))
        except Exception:
            pass
        self.update_idletasks()
        try:
            ctypes_dark_titlebar(ctypes_window_handle(self))
        except Exception:
            pass

    # --------------------------------------------------------------------- ui
    def _build_ui(self) -> None:
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=24, pady=(12, 8))

        header = ctk.CTkFrame(outer, fg_color="transparent")
        header.pack(fill="x", pady=(0, 10))

        mark = tk.Canvas(
            header, width=38, height=38, bg=BG, highlightthickness=0, bd=0
        )
        mark.pack(side="left")
        _round_rect(mark, 1, 1, 37, 37, 11, fill=ACCENT, outline="")
        mark.create_oval(15, 8, 23, 15, fill="#FFFFFF", outline="")
        mark.create_rectangle(15, 11, 23, 21, fill="#FFFFFF", outline="")
        mark.create_oval(15, 18, 23, 25, fill="#FFFFFF", outline="")
        mark.create_arc(
            11,
            13,
            27,
            27,
            start=200,
            extent=140,
            style=tk.ARC,
            outline="#FFFFFF",
            width=2,
        )
        mark.create_line(
            19, 27, 19, 30, fill="#FFFFFF", width=2, capstyle=tk.ROUND
        )
        mark.create_line(
            15, 31, 23, 31, fill="#FFFFFF", width=2, capstyle=tk.ROUND
        )

        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.pack(side="left", padx=(10, 0), fill="x", expand=True)
        ctk.CTkLabel(
            titles,
            text="VoxLocal",
            font=ctk.CTkFont(family="Segoe UI", size=19, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            titles,
            text="Talk to your AI. Hear it answer.",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=MUTED,
            anchor="w",
        ).pack(anchor="w")

        self.status = ctk.CTkLabel(
            header,
            text="  ● Starting  ",
            height=24,
            corner_radius=12,
            fg_color="#2A2414",
            text_color=AMBER,
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
        )
        self.status.pack(side="right")

        footer = ctk.CTkFrame(outer, fg_color="transparent")
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        self.engine_label = ctk.CTkLabel(
            footer,
            text="● Getting speech model ready...",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=AMBER,
            anchor="w",
        )
        self.engine_label.pack(side="left")
        self.mic_label = ctk.CTkLabel(
            footer,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED_2,
            anchor="e",
        )
        self.mic_label.pack(side="right")
        self.after(300, self._set_mic_label)

        # three columns: talk and clips, AI voice and transcript, options
        gap = 16
        self.content = ctk.CTkFrame(outer, fg_color="transparent")
        self.content.pack(fill="both", expand=True)
        self.body = self.content
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(
            0, weight=3, uniform="columns", minsize=300
        )
        self.content.grid_columnconfigure(
            1, weight=4, uniform="columns", minsize=390
        )
        self.content.grid_columnconfigure(
            2, weight=3, uniform="columns", minsize=300
        )

        def make_column(index: int) -> ctk.CTkScrollableFrame:
            column = ctk.CTkScrollableFrame(
                self.content,
                fg_color="transparent",
                corner_radius=0,
                scrollbar_button_color="#2A3142",
                scrollbar_button_hover_color="#3A425C",
            )
            if index == 0:
                padx = (2, gap // 2)
            elif index == 1:
                padx = (gap // 2, gap // 2)
            else:
                padx = (gap // 2, 2)
            column.grid(row=0, column=index, sticky="nsew", padx=padx)
            return column

        left_col = make_column(0)
        mid_col = make_column(1)
        right_col = make_column(2)

        # hero
        self.hero = ctk.CTkFrame(
            left_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.hero.pack(fill="x", padx=2, pady=(2, 10))

        target_row = ctk.CTkFrame(self.hero, fg_color="transparent")
        target_row.pack(fill="x", padx=17, pady=(10, 0))
        ctk.CTkLabel(
            target_row,
            text="SENDING TO",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.target_chip = ctk.CTkLabel(
            target_row,
            text="  WAITING  ",
            height=20,
            corner_radius=10,
            fg_color="#20263A",
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=8, weight="bold"),
        )
        self.target_chip.pack(side="right")
        self.target_label = ctk.CTkLabel(
            target_row,
            text="No app found",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT,
        )
        self.target_label.pack(side="right", padx=(0, 8))

        self.talk = TalkButton(self.hero, size=104, bg=CARD, on_click=self._toggle)
        self.talk.pack(pady=(5, 2))

        self.hero_title = ctk.CTkLabel(
            self.hero,
            text="Press to talk",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            text_color=TEXT,
        )
        self.hero_title.pack()
        self.hero_sub = ctk.CTkLabel(
            self.hero,
            text="Press again to send",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=MUTED,
        )
        self.hero_sub.pack(pady=(1, 4))

        self.hotkey_chip = ctk.CTkLabel(
            self.hero,
            text=f"  {format_hotkey(self.settings.talk_modifiers, self.settings.talk_vk)}  ",
            height=22,
            corner_radius=8,
            fg_color=CARD_2,
            text_color="#A9B0C4",
            font=ctk.CTkFont(family="Consolas", size=10),
        )
        self.hotkey_chip.pack(pady=(0, 10))

        # ai voice (local text to speech)
        self.voice_card = ctk.CTkFrame(
            mid_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.voice_card.pack(fill="x", padx=2, pady=(2, 12))
        voice_head = ctk.CTkFrame(self.voice_card, fg_color="transparent")
        voice_head.pack(fill="x", padx=16, pady=(11, 0))
        ctk.CTkLabel(
            voice_head,
            text="AI VOICE",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.voice_chip = ctk.CTkLabel(
            voice_head,
            text="  STARTING  ",
            height=20,
            corner_radius=10,
            fg_color="#2A2414",
            text_color=AMBER,
            font=ctk.CTkFont(family="Segoe UI", size=8, weight="bold"),
        )
        self.voice_chip.pack(side="right")
        ctk.CTkLabel(
            self.voice_card,
            text="Your AI speaks through VoxLocal. Tune it while it talks.",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(fill="x", padx=16, pady=(1, 4))

        voice_row = ctk.CTkFrame(self.voice_card, fg_color="transparent")
        voice_row.pack(fill="x", padx=16, pady=(3, 2))
        ctk.CTkLabel(
            voice_row,
            text="Voice",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT,
        ).pack(side="left")
        self.voice_menu = ctk.CTkOptionMenu(
            voice_row,
            values=[self.settings.tts_voice],
            width=170,
            height=26,
            corner_radius=8,
            fg_color=CARD_2,
            button_color=BORDER,
            button_hover_color="#3A425C",
            text_color=TEXT,
            dropdown_fg_color=CARD_2,
            dropdown_hover_color=BORDER,
            dropdown_text_color=TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=self._on_voice_select,
        )
        self.voice_menu.set(self.settings.tts_voice)
        self.voice_menu.pack(side="right")

        sliders_row = ctk.CTkFrame(self.voice_card, fg_color="transparent")
        sliders_row.pack(fill="x", padx=16, pady=(10, 2))
        sliders_row.grid_columnconfigure(0, weight=1, uniform="sliders")
        sliders_row.grid_columnconfigure(1, weight=1, uniform="sliders")

        speed_wrap = ctk.CTkFrame(sliders_row, fg_color="transparent")
        speed_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        speed_top = ctk.CTkFrame(speed_wrap, fg_color="transparent")
        speed_top.pack(fill="x")
        ctk.CTkLabel(
            speed_top,
            text="Speed",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(side="left")
        self.speed_value = ctk.CTkLabel(
            speed_top,
            text=_fmt_mult(self.settings.tts_speed),
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=TEXT,
        )
        self.speed_value.pack(side="right")
        ctk.CTkLabel(
            speed_wrap,
            text="From the next sentence",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(fill="x")
        self.speed_slider = ctk.CTkSlider(
            speed_wrap,
            from_=0.5,
            to=2.0,
            number_of_steps=30,
            height=16,
            fg_color="#2A3040",
            progress_color=ACCENT,
            button_color="#FFFFFF",
            button_hover_color="#FFFFFF",
            command=self._on_speed_change,
        )
        self.speed_slider.set(self.settings.tts_speed)
        self.speed_slider.pack(fill="x", pady=(5, 0))

        volume_wrap = ctk.CTkFrame(sliders_row, fg_color="transparent")
        volume_wrap.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
        volume_top = ctk.CTkFrame(volume_wrap, fg_color="transparent")
        volume_top.pack(fill="x")
        ctk.CTkLabel(
            volume_top,
            text="Volume",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(side="left")
        self.volume_value = ctk.CTkLabel(
            volume_top,
            text=f"{int(round(self.settings.tts_volume * 100))}%",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=TEXT,
        )
        self.volume_value.pack(side="right")
        ctk.CTkLabel(
            volume_wrap,
            text="Live while it speaks",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(fill="x")
        self.volume_slider = ctk.CTkSlider(
            volume_wrap,
            from_=0.0,
            to=1.0,
            number_of_steps=20,
            height=16,
            fg_color="#2A3040",
            progress_color=ACCENT,
            button_color="#FFFFFF",
            button_hover_color="#FFFFFF",
            command=self._on_volume_change,
        )
        self.volume_slider.set(self.settings.tts_volume)
        self.volume_slider.pack(fill="x", pady=(5, 0))

        ctk.CTkFrame(self.voice_card, height=1, fg_color=BORDER).pack(
            fill="x", padx=16, pady=(6, 0)
        )
        self.var_overlay = tk.BooleanVar(value=self.settings.overlay_show)
        self._toggle_row(
            "Voice overlay pill",
            "Show the floating pill on screen",
            self.var_overlay,
            parent=self.voice_card,
            command=self._on_overlay_toggle,
        )
        self.var_work_status = tk.BooleanVar(value=self.settings.work_status_show)
        self._toggle_row(
            "Agent work status",
            "Show which AI is working in the pill",
            self.var_work_status,
            parent=self.voice_card,
            command=self._on_work_status_toggle,
        )
        scale_wrap = ctk.CTkFrame(self.voice_card, fg_color="transparent")
        scale_wrap.pack(fill="x", padx=16, pady=(2, 0))
        scale_top = ctk.CTkFrame(scale_wrap, fg_color="transparent")
        scale_top.pack(fill="x")
        scale_labels = ctk.CTkFrame(scale_top, fg_color="transparent")
        scale_labels.pack(side="left")
        ctk.CTkLabel(
            scale_labels,
            text="Overlay size",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            scale_labels,
            text="Drag the pill anywhere on your screen",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(anchor="w")
        self.scale_value = ctk.CTkLabel(
            scale_top,
            text=_fmt_mult(self.settings.overlay_scale),
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=TEXT,
        )
        self.scale_value.pack(side="right")
        self.overlay_scale_slider = ctk.CTkSlider(
            scale_wrap,
            from_=0.5,
            to=2.0,
            number_of_steps=15,
            height=16,
            fg_color="#2A3040",
            progress_color=ACCENT,
            button_color="#FFFFFF",
            button_hover_color="#FFFFFF",
            command=self._on_overlay_scale_change,
        )
        self.overlay_scale_slider.set(self.settings.overlay_scale)
        self.overlay_scale_slider.pack(fill="x", pady=(5, 2))

        voice_actions = ctk.CTkFrame(self.voice_card, fg_color="transparent")
        voice_actions.pack(fill="x", padx=16, pady=(8, 2))
        self.test_voice_button = ctk.CTkButton(
            voice_actions,
            text="Test voice",
            width=92,
            height=28,
            corner_radius=8,
            fg_color=CARD_2,
            hover_color=BORDER,
            text_color=TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=self._test_voice,
        )
        self.test_voice_button.pack(side="left")
        self.stop_voice_button = ctk.CTkButton(
            voice_actions,
            text="Stop speech",
            width=92,
            height=28,
            corner_radius=8,
            fg_color=CARD_2,
            hover_color=BORDER,
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=self._stop_voice,
        )
        self.stop_voice_button.pack(side="left", padx=(8, 0))
        self.voice_note = ctk.CTkLabel(
            voice_actions,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="e",
        )
        self.voice_note.pack(side="right")
        self.voice_feed = ctk.CTkFrame(self.voice_card, fg_color="transparent")
        self.voice_feed.pack(fill="x", padx=12, pady=(4, 9))
        self._render_voice_feed([])

        # options
        self.options = ctk.CTkFrame(
            right_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.options.pack(fill="x", padx=2, pady=(2, 12))

        opt_head = ctk.CTkFrame(self.options, fg_color="transparent")
        opt_head.pack(fill="x", padx=16, pady=(8, 2))
        ctk.CTkLabel(
            opt_head,
            text="OPTIONS",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.saved_label = ctk.CTkLabel(
            opt_head,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=GREEN,
        )
        self.saved_label.pack(side="right")

        self.var_auto_send = tk.BooleanVar(value=self.settings.auto_send)
        self.var_ctrl_enter = tk.BooleanVar(value=self.settings.chat_send_ctrl_enter)
        self.var_auto_detect = tk.BooleanVar(value=self.settings.auto_detect)
        self.var_keep = tk.BooleanVar(value=self.settings.keep_clipboard)
        self.var_dock = tk.BooleanVar(value=self.settings.show_dock)
        self.var_context = tk.BooleanVar(value=self.settings.add_context)
        self.var_emotion = tk.BooleanVar(value=self.settings.emotion_tags)
        self.var_auto_shot = tk.BooleanVar(value=self.settings.auto_start_shot)
        self.var_phone = tk.BooleanVar(value=self.settings.phone_remote)
        self.var_start_tray = tk.BooleanVar(value=self.settings.start_in_tray)

        self._toggle_row(
            "Auto-send message",
            "Press Enter after the text is pasted",
            self.var_auto_send,
        )
        self._toggle_row(
            "Send with Ctrl+Enter",
            "Press Ctrl+Enter instead of Enter",
            self.var_ctrl_enter,
        )
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self._toggle_row(
            "Detect my AI app",
            "Find my AI app, even in the background",
            self.var_auto_detect,
        )
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self._toggle_row(
            "Keep a copy",
            "Leave the text on your clipboard",
            self.var_keep,
        )
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self._toggle_row(
            "Floating mic button",
            "Drag it anywhere. Click to talk",
            self.var_dock,
        )
        center_row = ctk.CTkFrame(self.options, fg_color="transparent", height=44)
        center_row.pack(fill="x", padx=16, pady=(0, 4))
        center_labels = ctk.CTkFrame(center_row, fg_color="transparent")
        center_labels.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            center_labels,
            text="Center floating overlay",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            center_labels,
            text="Put both back on your main screen",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(anchor="w")
        self.center_button = ctk.CTkButton(
            center_row,
            text="Center now",
            width=86,
            height=28,
            corner_radius=8,
            fg_color=CARD_2,
            hover_color=BORDER,
            text_color=TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=self._center_floating,
        )
        self.center_button.pack(side="right", padx=(8, 0))
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self.start_tray_switch = self._toggle_row(
            "Open in the taskbar",
            "Each time VoxLocal opens, hide in the system tray",
            self.var_start_tray,
        )
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self.context_switch = self._toggle_row(
            "Send screen context",
            "App and window title. Camera shots still send",
            self.var_context,
            command=self._on_context_toggle,
        )
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self.emotion_switch = self._toggle_row(
            "Emotion tags",
            "Add [angry], [calm], [sad] and more to each line",
            self.var_emotion,
        )
        ctk.CTkFrame(self.options, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self.auto_shot_switch = self._toggle_row(
            "First screenshot",
            "One picture when you start talking",
            self.var_auto_shot,
            indent=14,
        )
        self._update_auto_shot_state()

        # hotkeys
        self.hotkeys_card = ctk.CTkFrame(
            right_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.hotkeys_card.pack(fill="x", padx=2, pady=(0, 2))
        hotkey_head = ctk.CTkFrame(self.hotkeys_card, fg_color="transparent")
        hotkey_head.pack(fill="x", padx=16, pady=(8, 0))
        ctk.CTkLabel(
            hotkey_head,
            text="HOTKEYS",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        ctk.CTkLabel(
            self.hotkeys_card,
            text="Press Change, then press your keys. Esc cancels.",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(fill="x", padx=16, pady=(1, 3))
        self._hotkey_value_labels: dict[str, ctk.CTkLabel] = {}
        self._hotkey_buttons: dict[str, ctk.CTkButton] = {}
        self._hotkey_row("talk", "Talk and stop", "Start and finish a recording")
        ctk.CTkFrame(self.hotkeys_card, height=1, fg_color=BORDER).pack(
            fill="x", padx=16
        )
        self._hotkey_row("shot", "Screenshot", "Only works while recording")
        self.hotkey_note = ctk.CTkLabel(
            self.hotkeys_card,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        )
        self.hotkey_note.pack(fill="x", padx=16, pady=(1, 6))

        # phone remote
        self.phone_card = ctk.CTkFrame(
            mid_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.phone_card.pack(fill="x", padx=2, pady=(0, 12))
        phone_head = ctk.CTkFrame(self.phone_card, fg_color="transparent")
        phone_head.pack(fill="x", padx=16, pady=(10, 0))
        ctk.CTkLabel(
            phone_head,
            text="PHONE REMOTE",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.phone_status = ctk.CTkLabel(
            phone_head,
            text="  OFF  ",
            height=20,
            corner_radius=10,
            fg_color="#20263A",
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=8, weight="bold"),
        )
        self.phone_status.pack(side="right")
        self.phone_switch = self._toggle_row(
            "Phone controls",
            "Talk and take pictures from your phone",
            self.var_phone,
            parent=self.phone_card,
            command=self._on_phone_toggle,
        )
        self.phone_hint = ctk.CTkLabel(
            self.phone_card,
            text=(
                "Starting the phone link..."
                if self.settings.phone_remote
                else                 "Turn on. The phone app finds this PC on the same Wi-Fi."
            ),
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
            wraplength=410,
        )
        self.phone_hint.pack(fill="x", padx=16, pady=(2, 3))
        phone_link_row = ctk.CTkFrame(self.phone_card, fg_color="transparent")
        phone_link_row.pack(fill="x", padx=16, pady=(0, 3))
        self.phone_url = ctk.CTkEntry(
            phone_link_row,
            height=26,
            corner_radius=8,
            fg_color="#0C1018",
            border_width=0,
            text_color=MUTED,
            font=ctk.CTkFont(family="Consolas", size=9),
            state="readonly",
        )
        self.phone_url.pack(side="left", fill="x", expand=True)
        self.phone_copy = ctk.CTkButton(
            phone_link_row,
            text="Copy",
            width=48,
            height=26,
            corner_radius=8,
            fg_color=CARD_2,
            hover_color=BORDER,
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=9),
            command=self._copy_phone_url,
            state="disabled",
        )
        self.phone_copy.pack(side="right", padx=(8, 0))
        ctk.CTkLabel(
            self.phone_card,
            text=(
                "Use the same Wi-Fi. Allow VoxLocal on private networks. "
                "The phone finds this PC by itself."
            ),
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED_2,
            anchor="w",
            wraplength=410,
            justify="left",
        ).pack(fill="x", padx=16, pady=(0, 9))
        self._set_phone_url("Off")

        # transcript
        self.transcript_card = ctk.CTkFrame(
            mid_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.transcript_card.pack(fill="x", padx=2, pady=(0, 12))
        tx_head = ctk.CTkFrame(self.transcript_card, fg_color="transparent")
        tx_head.pack(fill="x", padx=16, pady=(10, 4))
        ctk.CTkLabel(
            tx_head,
            text="LAST TRANSCRIPT",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.copy_button = ctk.CTkButton(
            tx_head,
            text="Copy",
            width=48,
            height=21,
            corner_radius=7,
            fg_color=CARD_2,
            hover_color=BORDER,
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=9),
            command=self._copy_last,
        )
        self.copy_button.pack(side="right")
        self.transcript = ctk.CTkTextbox(
            self.transcript_card,
            height=52,
            corner_radius=10,
            fg_color="#0C1018",
            border_width=0,
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            wrap="word",
            activate_scrollbars=False,
        )
        self.transcript.pack(fill="x", padx=14, pady=(0, 13))
        self._set_transcript("", placeholder=True)

        # last ten clips
        self.history_card = ctk.CTkFrame(
            left_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.history_card.pack(fill="x", padx=2, pady=(0, 2))
        history_head = ctk.CTkFrame(self.history_card, fg_color="transparent")
        history_head.pack(fill="x", padx=16, pady=(8, 1))
        ctk.CTkLabel(
            history_head,
            text="MY RECENT CLIPS",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.history_chip = ctk.CTkLabel(
            history_head,
            text=f"  0/{HISTORY_LIMIT}  ",
            height=20,
            corner_radius=10,
            fg_color="#20263A",
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=8, weight="bold"),
        )
        self.history_chip.pack(side="right")
        ctk.CTkLabel(
            self.history_card,
            text="▶ plays the clip in the AI voice. Click the text to copy it.",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(fill="x", padx=16, pady=(0, 2))
        self.history_list = ctk.CTkFrame(
            self.history_card, fg_color="transparent"
        )
        self.history_list.pack(fill="x", padx=12, pady=(1, 8))
        self._render_history()

        # last ten AI replies (what the AI said out loud)
        self.replies_card = ctk.CTkFrame(
            left_col,
            fg_color=CARD,
            corner_radius=20,
            border_width=1,
            border_color=BORDER,
        )
        self.replies_card.pack(fill="x", padx=2, pady=(0, 2))
        replies_head = ctk.CTkFrame(self.replies_card, fg_color="transparent")
        replies_head.pack(fill="x", padx=16, pady=(8, 1))
        ctk.CTkLabel(
            replies_head,
            text="AI REPLIES",
            font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
            text_color=MUTED_2,
        ).pack(side="left")
        self.replies_chip = ctk.CTkLabel(
            replies_head,
            text=f"  0/{REPLIES_LIMIT}  ",
            height=20,
            corner_radius=10,
            fg_color="#20263A",
            text_color=MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=8, weight="bold"),
        )
        self.replies_chip.pack(side="right")
        ctk.CTkLabel(
            self.replies_card,
            text="▶ plays the reply again. Click the text to copy it.",
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(fill="x", padx=16, pady=(0, 2))
        self.replies_list = ctk.CTkFrame(
            self.replies_card, fg_color="transparent"
        )
        self.replies_list.pack(fill="x", padx=12, pady=(1, 8))
        self._render_replies()

    def _toggle_row(
        self,
        title: str,
        subtitle: str,
        variable: tk.BooleanVar,
        parent=None,
        command=None,
        indent: int = 0,
    ) -> ctk.CTkSwitch:
        parent = parent or self.options
        row = ctk.CTkFrame(parent, fg_color="transparent", height=44)
        row.pack(fill="x", padx=(16 + indent, 16), pady=2)
        labels = ctk.CTkFrame(row, fg_color="transparent")
        labels.pack(side="left", fill="x", expand=True)
        title_label = ctk.CTkLabel(
            labels,
            text=title,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT,
            anchor="w",
        )
        title_label.pack(anchor="w")
        sub_label = ctk.CTkLabel(
            labels,
            text=subtitle,
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        )
        sub_label.pack(anchor="w")
        switch = ctk.CTkSwitch(
            row,
            text="",
            width=46,
            switch_width=40,
            switch_height=22,
            corner_radius=11,
            fg_color="#2A3040",
            progress_color=ACCENT,
            button_color="#FFFFFF",
            button_hover_color="#FFFFFF",
            variable=variable,
            onvalue=True,
            offvalue=False,
            command=command or self._save_toggles,
        )
        switch.pack(side="right", padx=(8, 0))

        def toggle_switch(_event) -> None:
            try:
                if str(switch.cget("state")) == "disabled":
                    return
            except Exception:
                pass
            switch.toggle()

        for widget in (row, labels, title_label, sub_label):
            widget.bind("<Button-1>", toggle_switch)
            try:
                widget.configure(cursor="hand2")
            except Exception:
                pass
        return switch

    def _hotkey_row(self, key: str, title: str, subtitle: str) -> None:
        row = ctk.CTkFrame(self.hotkeys_card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=2)
        labels = ctk.CTkFrame(row, fg_color="transparent")
        labels.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            labels,
            text=title,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            labels,
            text=subtitle,
            font=ctk.CTkFont(family="Segoe UI", size=9),
            text_color=MUTED,
            anchor="w",
        ).pack(anchor="w")
        button = ctk.CTkButton(
            row,
            text="Change",
            width=62,
            height=24,
            corner_radius=8,
            fg_color=CARD_2,
            hover_color=BORDER,
            text_color=TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=9),
            command=lambda value=key: self._begin_hotkey_capture(value),
        )
        button.pack(side="right", padx=(8, 0))
        value = ctk.CTkLabel(
            row,
            text=f"  {format_hotkey(*self._hotkey_values(key))}  ",
            height=24,
            corner_radius=8,
            fg_color="#0C1018",
            text_color=MUTED,
            font=ctk.CTkFont(family="Consolas", size=9),
        )
        value.pack(side="right")
        self._hotkey_buttons[key] = button
        self._hotkey_value_labels[key] = value

    def _hotkey_values(self, key: str) -> tuple[int, int]:
        return (
            int(getattr(self.settings, f"{key}_modifiers")),
            int(getattr(self.settings, f"{key}_vk")),
        )

    def _init_overlay(self) -> None:
        self.overlay = RecordingOverlay(
            self,
            format_hotkey(*self._hotkey_values("talk")),
            self._stop_recording,
            self._take_shot,
            format_hotkey(*self._hotkey_values("shot")),
        )
        self.dock = MicDock(
            self,
            self._toggle,
            self._save_dock_position,
            x=self.settings.dock_x,
            y=self.settings.dock_y,
            shown=self.settings.show_dock,
        )
        self.pill = StatusPill(
            self,
            x=self.settings.overlay_x,
            y=self.settings.overlay_y,
            scale=self.settings.overlay_scale,
            shown=self.settings.overlay_show,
            on_moved=self._save_pill_position,
        )

    # ------------------------------------------------------------------ state
    def _set_status(self, text: str, tone: str = "ready") -> None:
        colors = {
            "ready": ("#15251E", GREEN),
            "recording": ("#2A1620", "#FF7B93"),
            "busy": ("#2A2414", "#FFCC66"),
            "error": ("#2A161A", "#FF7B93"),
        }
        background, color = colors.get(tone, colors["ready"])
        self.status.configure(
            text=f"  ● {text}  ", fg_color=background, text_color=color
        )

    def _flash_status(self, text: str, tone: str = "ready", ms: int = 2200) -> None:
        self._set_status(text, tone)
        if self._status_job is not None:
            try:
                self.after_cancel(self._status_job)
            except Exception:
                pass
        self._status_job = self.after(ms, self._ready_status)

    def _ready_status(self) -> None:
        self._status_job = None
        if self.mode == "idle":
            self._set_status("Ready", "ready")

    def _set_transcript(self, text: str, placeholder: bool = False) -> None:
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.insert(
            "1.0", text if text else "Your next message will show here."
        )
        self.transcript.configure(
            state="disabled", text_color=MUTED if (placeholder or not text) else TEXT
        )

    def _set_mic_label(self) -> None:
        name = current_mic_name()
        if len(name) > 34:
            name = name[:31] + "..."
        self.mic_label.configure(text=f"Mic: {name}")

    def _refresh_target_display(self) -> None:
        if self._closing:
            return
        if self.mode == "idle":
            self._target = self._pick_display_target()
            self._render_target(self._target)
        self.after(700, self._refresh_target_display)

    def _pick_display_target(self) -> AppWindow | None:
        latest = self.watcher.latest()
        if not self.settings.auto_detect:
            return latest
        if latest is not None and latest.is_ai and latest.still_open:
            return latest
        return self.watcher.ai_window()

    def _render_target(self, target: AppWindow | None) -> None:
        if not self.settings.auto_detect:
            if target is None:
                self.target_label.configure(text="No app found", text_color=MUTED)
                self.target_chip.configure(
                    text="  WAITING  ", fg_color="#20263A", text_color=MUTED
                )
            else:
                self.target_label.configure(text=target.label, text_color=TEXT)
                self.target_chip.configure(
                    text="  ANY APP  ", fg_color="#242144", text_color="#B7A8FF"
                )
            return

        if target is None:
            saved = available_ai_app()
            if saved is None:
                self.target_label.configure(text="No AI app found", text_color=MUTED)
                self.target_chip.configure(
                    text="  WAITING  ", fg_color="#20263A", text_color=MUTED
                )
            else:
                self.target_label.configure(
                    text=f"{saved.label} (opens on send)", text_color=TEXT
                )
                self.target_chip.configure(
                    text="  ON SEND  ", fg_color="#20263A", text_color="#A9B0C4"
                )
            return

        if target.is_ai:
            suffix = " (minimized)" if target.minimized else ""
            self.target_label.configure(
                text=f"{target.label}{suffix}", text_color=TEXT
            )
            self.target_chip.configure(
                text="  AI APP  ", fg_color="#15251E", text_color=GREEN
            )
        else:
            self.target_label.configure(text=target.label, text_color=TEXT)
            self.target_chip.configure(
                text="  NOT AI  ", fg_color="#2A2414", text_color=AMBER
            )

    def _poll_state(self) -> None:
        if self._closing:
            return
        state = self.engine.state
        detail = self.engine.detail
        if state != self._engine_state:
            self._engine_state = state
            if state == "ready":
                self.engine_label.configure(
                    text=f"● Speech ready  ·  Whisper {detail}",
                    text_color=GREEN,
                )
                if self.mode == "idle":
                    self._set_status("Ready", "ready")
            elif state == "loading":
                self.engine_label.configure(
                    text=f"● {detail}" if detail else "● Getting speech model ready...",
                    text_color=AMBER,
                )
            elif state == "error":
                short = "● Speech model failed"
                self.engine_label.configure(text=short, text_color=REC)
                self._set_status("Model error", "error")
                self._set_transcript(
                    "The speech model did not load. Check your internet, then restart VoxLocal.",
                    placeholder=True,
                )
                logger.error("Engine error: %s", detail)
        self.after(450, self._poll_state)

    def _start_hotkey(self) -> None:
        if self._closing:
            return
        talk_text = format_hotkey(*self._hotkey_values("talk"))
        shot_text = format_hotkey(*self._hotkey_values("shot"))
        self.overlay.set_hotkeys(talk_text, shot_text)
        self._hotkey = HotkeyListener(
            lambda: self.events.put(("hotkey", None)),
            lambda: self.events.put(("shot", None)),
            talk_modifiers=self.settings.talk_modifiers,
            talk_vk=self.settings.talk_vk,
            shot_modifiers=self.settings.shot_modifiers,
            shot_vk=self.settings.shot_vk,
        )
        registered = self._hotkey.start_and_wait()
        self.overlay.set_talk_hotkey(registered)
        if registered:
            logger.info(
                "Global hotkey registered: %s", talk_text.replace(" + ", "+")
            )
            self.hotkey_chip.configure(
                text=f"  {talk_text}  ", text_color="#A9B0C4"
            )
        else:
            logger.warning("Global hotkey could not be registered: %s", talk_text)
            self.hotkey_chip.configure(
                text="  Hotkey busy — use the button  ", text_color=AMBER
            )
            self.hotkey_note.configure(
                text="Windows refused this hotkey. Pick another.", text_color=AMBER
            )
        if self.mode == "recording":
            shot_ok = self._hotkey.set_shot_enabled(True)
            self.overlay.set_shot_hotkey(shot_ok)
            logger.info(
                "Picture hotkey %s: %s",
                "registered" if shot_ok else "unavailable",
                shot_text.replace(" + ", "+"),
            )
        else:
            self.overlay.set_shot_hotkey(False)

    def _poll_events(self) -> None:
        if self._closing:
            return
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "hotkey":
                    self._toggle()
                elif kind == "shot":
                    if self.mode == "recording":
                        self._take_shot()
                elif kind == "phone_talk":
                    self._toggle()
                elif kind == "phone_shot":
                    if self.mode == "recording":
                        self._take_shot()
                elif kind == "phone_audio":
                    self._phone_audio(str(payload))
                elif kind == "done":
                    self._finish(payload)
                elif kind == "too_short":
                    self._too_short()
                elif kind == "tray_open":
                    self._restore_from_window()
                elif kind == "tray_quit":
                    self._quit_app()
                elif kind == "notice":
                    if self.mode == "working":
                        self.overlay.show_notice(str(payload))
        except queue.Empty:
            pass
        self.after(70, self._poll_events)

    # ------------------------------------------------------------------ hotkeys
    def _begin_hotkey_capture(self, target: str) -> None:
        if self._capture_target is not None:
            self._end_hotkey_capture()
        self._capture_target = target
        self._capture_keys_down.clear()
        button = self._hotkey_buttons.get(target)
        if button is not None:
            button.configure(text="Press keys...", state="disabled")
        self.hotkey_note.configure(
            text="Press the new keys now. Esc cancels.", text_color=AMBER
        )
        if self._hotkey_note_job is not None:
            try:
                self.after_cancel(self._hotkey_note_job)
            except Exception:
                pass
            self._hotkey_note_job = None
        self.focus_set()
        self._capture_press_bind = self.bind(
            "<KeyPress>", self._capture_key, add="+"
        )
        self._capture_release_bind = self.bind(
            "<KeyRelease>", self._capture_key_release, add="+"
        )

    def _capture_key(self, event) -> str | None:
        target = self._capture_target
        if target is None:
            return None
        keysym = event.keysym
        if keysym in MODIFIER_KEYS:
            self._capture_keys_down.add(keysym)
            return "break"
        if keysym == "Escape":
            self._end_hotkey_capture("Cancelled. The old hotkey stays.")
            return "break"

        modifiers = tk_modifiers(event.state)
        if any(key.startswith("Control") for key in self._capture_keys_down):
            modifiers |= MOD_CONTROL
        if any(key.startswith("Alt") for key in self._capture_keys_down):
            modifiers |= MOD_ALT
        if any(key.startswith("Shift") for key in self._capture_keys_down):
            modifiers |= MOD_SHIFT
        if any(
            key.startswith(("Super", "Meta", "Win"))
            for key in self._capture_keys_down
        ):
            modifiers |= MOD_WIN

        vk = tk_event_to_vk(int(event.keycode or 0), keysym)
        if vk is None or vk in (0x10, 0x11, 0x12, 0x5B, 0x5C):
            self.hotkey_note.configure(
                text="That key is not supported. Try a letter, number or F key.",
                text_color=AMBER,
            )
            return "break"
        if modifiers == 0 and not 0x70 <= vk <= 0x87:
            self.hotkey_note.configure(
                text="Hold Ctrl, Alt, Shift or Win with the key.",
                text_color=AMBER,
            )
            return "break"

        other = "shot" if target == "talk" else "talk"
        if modifiers == getattr(self.settings, f"{other}_modifiers") and vk == getattr(
            self.settings, f"{other}_vk"
        ):
            self.hotkey_note.configure(
                text="That key is used by the other action. Pick another.",
                text_color=AMBER,
            )
            return "break"
        self._apply_hotkey(target, modifiers, vk)
        return "break"

    def _capture_key_release(self, event) -> None:
        if self._capture_target is None:
            return
        if event.keysym in MODIFIER_KEYS:
            self._capture_keys_down.discard(event.keysym)

    def _end_hotkey_capture(self, message: str = "") -> None:
        target = self._capture_target
        if target is None:
            return
        self._capture_target = None
        self._capture_keys_down.clear()
        for sequence, binding in (
            ("<KeyPress>", getattr(self, "_capture_press_bind", None)),
            ("<KeyRelease>", getattr(self, "_capture_release_bind", None)),
        ):
            if binding:
                try:
                    self.unbind(sequence, binding)
                except Exception:
                    pass
        self._capture_press_bind = None
        self._capture_release_bind = None
        button = self._hotkey_buttons.get(target)
        if button is not None:
            button.configure(text="Change", state="normal")

        good = message.startswith("Saved") or "active" in message
        self.hotkey_note.configure(
            text=message,
            text_color=GREEN if good else (AMBER if message else MUTED),
        )
        if self._hotkey_note_job is not None:
            try:
                self.after_cancel(self._hotkey_note_job)
            except Exception:
                pass
            self._hotkey_note_job = None
        if message:
            self._hotkey_note_job = self.after(5000, self._clear_hotkey_note)

    def _clear_hotkey_note(self) -> None:
        self._hotkey_note_job = None
        self.hotkey_note.configure(text="", text_color=MUTED)

    def _apply_hotkey(self, target: str, modifiers: int, vk: int) -> None:
        setattr(self.settings, f"{target}_modifiers", modifiers)
        setattr(self.settings, f"{target}_vk", vk)
        self._update_hotkey_labels()
        message = "Saved. The new hotkey is active."
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.error("Could not save the hotkey: %s", exc)
            message = "Changed for now, but could not save."
        self._end_hotkey_capture(message)
        self._restart_hotkey()

    def _update_hotkey_labels(self) -> None:
        for key in ("talk", "shot"):
            label = self._hotkey_value_labels.get(key)
            if label is not None:
                label.configure(
                    text=f"  {format_hotkey(*self._hotkey_values(key))}  "
                )
        self.hotkey_chip.configure(
            text=f"  {format_hotkey(*self._hotkey_values('talk'))}  "
        )
        if self.overlay is not None:
            self.overlay.set_hotkeys(
                format_hotkey(*self._hotkey_values("talk")),
                format_hotkey(*self._hotkey_values("shot")),
            )

    def _restart_hotkey(self) -> None:
        if self._closing:
            return
        old = self._hotkey
        self._hotkey = None
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
        self.after(150, self._start_hotkey)

    # --------------------------------------------------------------- recording
    def _toggle(self) -> None:
        if self._capture_target is not None:
            return
        if self.mode == "idle":
            self._start_recording()
        elif self.mode == "recording":
            self._stop_recording()

    def _start_recording(self) -> None:
        if self.mode != "idle":
            return
        # Show that the key press worked while the mic gets ready. A Bluetooth
        # headset takes a moment to start sending sound.
        self.talk.set_mode("busy")
        if self.dock is not None:
            self.dock.set_mode("busy")
        self.update_idletasks()
        try:
            self.recorder.start()
        except Exception as exc:
            logger.warning("Recording did not start: %s", exc)
            self.talk.set_mode("idle")
            if self.dock is not None:
                self.dock.set_mode("idle")
            self._set_status("Mic error", "error")
            self.overlay.show_error("Microphone problem", str(exc))
            self._hide_overlay_later(2600)
            return

        logger.info(
            "Recording started (mic: %s)", self.recorder.device_name or "unknown"
        )
        self.mode = "recording"
        if self._status_job is not None:
            try:
                self.after_cancel(self._status_job)
            except Exception:
                pass
            self._status_job = None
        if self._record_status_job is not None:
            try:
                self.after_cancel(self._record_status_job)
            except Exception:
                pass
            self._record_status_job = None
        self._target_at_start = self._pick_start_target()
        self._target = self._target_at_start
        target = self._target_at_start
        self._screen_context = self._grab_screen_context()
        self._shot_count = (
            len(self._screen_context.shots) if self._screen_context else 0
        )
        self.overlay.set_shot_count(self._shot_count)
        shot_ok = False
        if self._hotkey is not None:
            shot_ok = self._hotkey.set_shot_enabled(True)
        self.overlay.set_shot_hotkey(shot_ok)
        if shot_ok:
            logger.info(
                "Picture hotkey active: %s",
                format_hotkey(*self._hotkey_values("shot")).replace(" + ", "+"),
            )
        else:
            logger.warning(
                "Picture hotkey could not be registered: %s",
                format_hotkey(*self._hotkey_values("shot")),
            )
        if self.dock is not None:
            self.dock.set_mode("recording")
        is_ai = bool(target is not None and target.is_ai)
        if target is not None:
            label = f"{target.label} (minimized)" if target.minimized else target.label
        else:
            saved = available_ai_app() if self.settings.auto_detect else None
            label = f"{saved.label} (closed)" if saved is not None else None
            is_ai = saved is not None
        logger.info("Recording target: %s", label or "clipboard")
        self.overlay.show_listening(label)
        self.talk.set_mode("recording")
        self.hero_title.configure(text="I'm listening")
        self.hero_sub.configure(text="Camera adds a shot · press again to send")
        self._set_status("Recording", "recording")
        self._target_display_locked(label, is_ai)
        self._tick_recording()

    def _grab_screen_context(self) -> ScreenContext | None:
        """Remember the app in front. Take a first picture when enabled."""
        if not self.settings.add_context:
            return None
        app = current_window()
        own_window_in_front = app is None
        if app is None:
            app = self.watcher.latest()
        if app is not None and not app.still_open:
            app = None
        with_shot = bool(self.settings.auto_start_shot)
        if app is None and not with_shot:
            return None
        hidden_self = False
        hidden_dock = False
        hidden_overlay = False
        if with_shot:
            # Hide VoxLocal only when it covers the screen. Re-showing it from
            # behind an app could take the focus away from the AI chat.
            if own_window_in_front and self.winfo_viewable():
                self.withdraw()
                hidden_self = True
            if self.dock is not None:
                self.dock.prepare_shot()
                hidden_dock = True
            if self.overlay is not None:
                self.overlay.prepare_shot()
                hidden_overlay = True
            self.update_idletasks()
            time.sleep(0.08)
        try:
            return capture_context(app, with_screenshot=with_shot)
        except Exception as exc:
            logger.warning("Could not capture screen context: %s", exc)
            return None
        finally:
            if hidden_self:
                self.deiconify()
            if hidden_dock and self.dock is not None:
                self.dock.after_shot()
            if hidden_overlay and self.overlay is not None:
                self.overlay.after_shot()

    def _take_shot(self) -> None:
        """Take one picture of the monitor with the mouse, without stopping the mic."""
        if self.mode != "recording" or self._taking_shot:
            return

        app = current_window()
        own_window_in_front = app is None
        if app is None:
            app = self.watcher.latest()
        if app is not None and not app.still_open:
            app = None

        self._taking_shot = True
        hidden_self = False
        shot = None
        try:
            if self.overlay is not None:
                self.overlay.prepare_shot()
            if self.dock is not None:
                self.dock.prepare_shot()
            if own_window_in_front and self.winfo_viewable():
                self.withdraw()
                hidden_self = True
            self.update_idletasks()
            time.sleep(0.09)
            shot = capture_shot(app)
        except Exception as exc:
            logger.warning("Could not take a picture: %s", exc)
        finally:
            if hidden_self:
                self.deiconify()
            if self.dock is not None:
                self.dock.after_shot()
            if self.overlay is not None:
                self.overlay.after_shot()
            self._taking_shot = False

        if shot is None:
            self.overlay.show_shot_notice("Picture failed")
            self._show_recording_status("Picture failed")
            return
        self._screen_context = add_shot(self._screen_context, shot)
        self._shot_count = len(self._screen_context.shots)
        self.overlay.set_shot_count(self._shot_count)
        self.overlay.show_shot_notice(f"Picture {self._shot_count} saved")
        self._show_recording_status(f"Picture {self._shot_count} saved")
        front = app.label if app is not None else "no app in front"
        logger.info("Saved mouse monitor picture (%s): %s", front, shot.path)

    def _show_recording_status(self, text: str) -> None:
        self._set_status(text, "recording")
        if self._record_status_job is not None:
            try:
                self.after_cancel(self._record_status_job)
            except Exception:
                pass
        self._record_status_job = self.after(1600, self._reset_recording_status)

    def _reset_recording_status(self) -> None:
        self._record_status_job = None
        if self.mode == "recording":
            self._set_status("Recording", "recording")

    def _pick_start_target(self) -> AppWindow | None:
        foreground = current_window()
        if not self.settings.auto_detect:
            return foreground or self.watcher.latest()
        if foreground is not None and foreground.is_ai:
            return foreground
        recent = self.watcher.last_ai()
        if recent is not None:
            return recent
        found = best_ai_window()
        if found is not None:
            return found
        latest = self.watcher.latest()
        if latest is not None and latest.is_ai and latest.still_open:
            return latest
        return None

    def _target_display_locked(self, label: str | None, is_ai: bool) -> None:
        if label:
            self.target_label.configure(text=label, text_color=TEXT)
            if is_ai:
                self.target_chip.configure(
                    text="  AI APP  ", fg_color="#15251E", text_color=GREEN
                )
            else:
                self.target_chip.configure(
                    text="  NOT AI  ", fg_color="#2A2414", text_color=AMBER
                )
        else:
            empty = "No AI app found" if self.settings.auto_detect else "Clipboard only"
            self.target_label.configure(text=empty, text_color=MUTED)
            self.target_chip.configure(
                text="  NO APP  ", fg_color="#20263A", text_color=MUTED
            )

    def _tick_recording(self) -> None:
        if self.mode != "recording":
            return
        elapsed = self.recorder.elapsed
        self.overlay.set_elapsed(elapsed)
        self.overlay.set_level(self.recorder.level)
        if elapsed >= 60:
            clock = f"{int(elapsed) // 60}:{int(elapsed) % 60:02d}"
        else:
            clock = f"{int(elapsed)}s"
        self.hero_sub.configure(
            text=f"{clock} · camera adds a shot · press again to send"
        )
        self._record_job = self.after(80, self._tick_recording)

    def _stop_recording(self) -> None:
        if self.mode != "recording":
            return
        logger.info(
            "Stop requested after %.1fs of recording", self.recorder.elapsed
        )
        # The picture key belongs to VoicePaste only while the mic is on.
        if self._hotkey is not None:
            self._hotkey.set_shot_enabled(False)
        self.overlay.set_shot_hotkey(False)
        if self._record_job is not None:
            try:
                self.after_cancel(self._record_job)
            except Exception:
                pass
            self._record_job = None
        target = self._target_at_start
        screen_context = self._screen_context
        self._screen_context = None
        self._begin_transcribing()
        # Closing the microphone can hang for many seconds on Bluetooth
        # headsets. Do it on a worker thread so the app does not freeze.
        threading.Thread(
            target=self._finish_capture,
            args=(target, screen_context),
            daemon=True,
            name="VoicePaste-Stop",
        ).start()

    def _begin_transcribing(self) -> None:
        self.mode = "working"
        self.talk.set_mode("busy")
        if self.dock is not None:
            self.dock.set_mode("busy")
        self.hero_title.configure(text="Transcribing...")
        self.hero_sub.configure(text="This runs on your PC")
        self._set_status("Transcribing", "busy")
        self.overlay.show_working()

    def _too_short(self) -> None:
        self.mode = "idle"
        self.talk.set_mode("idle")
        if self.dock is not None:
            self.dock.set_mode("idle")
        self.hero_title.configure(text="Too short")
        self.hero_sub.configure(text="Press, talk, then press again")
        self._set_status("Ready", "ready")
        self.overlay.show_error("Too short", "Press and talk, then press again.")
        self._hide_overlay_later(1800)
        self._reset_hero_after(1800)

    def _finish_capture(
        self,
        target: AppWindow | None,
        screen_context: ScreenContext | None,
    ) -> None:
        """Runs on a worker thread: close the mic, then transcribe."""
        logger.debug("Capture worker: stopping the recorder")
        try:
            recording = self.recorder.stop()
        except Exception as exc:
            logger.warning("Recording did not finish: %s", exc)
            self.events.put(("done", ("", None, str(exc))))
            return
        logger.debug(
            "Capture worker: recorder stopped (%.1fs); starting transcription",
            recording.duration,
        )
        self._process_recording(recording, target, screen_context)

    def _process_recording(
        self,
        recording: Recording,
        target: AppWindow | None,
        screen_context: ScreenContext | None,
    ) -> None:
        """Runs on a worker thread: transcribe the clip, then deliver it."""
        if recording.duration < 0.3:
            self.events.put(("too_short", None))
            return
        logger.info(
            "Recorded %.1fs from %s", recording.duration, recording.device
        )

        auto_send_setting = self.settings.auto_send
        auto_detect = self.settings.auto_detect
        keep_copy = self.settings.keep_clipboard
        ctrl_enter = self.settings.chat_send_ctrl_enter
        emotion_tags = self.settings.emotion_tags
        level = speech_level_db(recording.audio)
        if level is not None:
            logger.info(
                "Speech level %.1f dBFS", level + recording.level_offset_db
            )

        def announce(label: str) -> None:
            logger.info("Opening %s for delivery", label)
            self.events.put(("notice", f"Opening {label}"))

        def worker() -> None:
            try:
                transcript = self.engine.transcribe(recording.audio)
                text = transcript.text
                if not text.strip():
                    raise TranscriptionError("I did not catch any words.")
                message = text
                if emotion_tags and transcript.sentences:
                    tagged, moods = annotate(
                        transcript.sentences,
                        recording.audio,
                        recording.level_offset_db,
                    )
                    if tagged:
                        text = tagged
                        message = tagged
                    if moods:
                        logger.info(
                            "Voice mood: %s",
                            ", ".join(
                                f"{mood.label} ({mood.score:.2f})" for mood in moods
                            ),
                        )
                        for mood in moods:
                            logger.info("Mood: %s", describe(mood))
                prefix = build_context_prefix(screen_context)
                if prefix:
                    message = f"{prefix}\n\n{text}"
                delivery_target = resolve_target(
                    target, auto_detect, on_launch=announce
                )
                auto_send = choose_auto_send(
                    auto_send_setting, auto_detect, delivery_target
                )
                result = deliver_text(
                    delivery_target,
                    message,
                    auto_send,
                    keep_copy,
                    ctrl_enter=ctrl_enter,
                )
                self.events.put(("done", (text, result, None)))
            except TranscriptionError as exc:
                logger.warning("Nothing to paste: %s", exc)
                self.events.put(("done", ("", None, str(exc))))
            except Exception as exc:
                logger.exception("Voice paste failed")
                self.events.put(("done", ("", None, str(exc))))

        threading.Thread(target=worker, daemon=True, name="VoicePaste-Work").start()

    def _phone_audio(self, path: str) -> None:
        if self.mode != "idle":
            self._set_status("Busy", "busy")
            try:
                os.unlink(path)
            except OSError:
                pass
            return
        try:
            audio, duration = read_wav(path)
        except Exception as exc:
            logger.warning("Phone audio failed: %s", exc)
            try:
                os.unlink(path)
            except OSError:
                pass
            self.overlay.show_error("Phone audio", "Could not read the phone audio.")
            self._hide_overlay_later(2200)
            return
        try:
            os.unlink(path)
        except OSError:
            pass
        if duration < 0.3:
            self._set_status("Too short", "ready")
            self.overlay.show_error("Too short", "Hold the phone button and talk.")
            self._hide_overlay_later(1800)
            return
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        recording = Recording(
            audio=audio,
            duration=duration,
            device="iPhone microphone",
            peak=peak,
        )
        target = self._pick_start_target()
        self._target = target
        logger.info("Phone recording %.1fs", duration)
        self._begin_transcribing()
        self._process_recording(recording, target, None)

    def _finish(self, payload) -> None:
        text, result, error = payload
        self.mode = "idle"
        self.talk.set_mode("idle")
        if self.dock is not None:
            self.dock.set_mode("idle")
        self._reset_hero_now()

        if error:
            message = error
            if len(message) > 70:
                message = message[:67] + "..."
            if "did not catch" in error.lower():
                self._set_status("Ready", "ready")
                self.overlay.show_error("I didn't catch that", "Press, talk, then press again.")
                self._reset_hero_now()
            else:
                self._set_status("Error", "error")
                self.overlay.show_error("Could not finish", message)
                self.hero_title.configure(text="Something went wrong")
                self.hero_sub.configure(text="Check the log or try again")
            self._hide_overlay_later(2800)
            return
        if not text:
            self._set_status("Ready", "ready")
            return

        self._last_text = text
        self._set_transcript(text, placeholder=False)
        if result is None:
            self._set_status("Error", "error")
            self.overlay.show_error("Could not finish", "The text was not delivered.")
            self._hide_overlay_later(2800)
            return
        if result.ok:
            self._remember_clip(text, result.label)
        if result.sent:
            title = f"Sent to {result.label}"
            hint = (
                "Press "
                f"{format_hotkey(*self._hotkey_values('talk'))}"
                " to talk again"
            )
            self._flash_status("Sent", "ready")
        elif result.pasted:
            title = "Pasted — review, then Enter"
            hint = result.message
            self._flash_status("Pasted", "busy")
        elif result.copied:
            title = "Copied to clipboard"
            hint = result.message if result.ok else "Copy failed"
            self._flash_status("Copied" if result.ok else "Error", "busy" if result.ok else "error")
        else:
            title = "Could not paste"
            hint = result.message
            self._set_status("Error", "error")

        self.overlay.show_done(title, hint)
        self._hide_overlay_later(1800 if result.ok else 3200)
        logger.info("Delivery result: %s", result.message)

    def _reset_hero_now(self) -> None:
        if self.mode != "idle":
            return
        self.hero_title.configure(text="Press to talk")
        self.hero_sub.configure(text="Press again to send")

    def _reset_hero_after(self, ms: int) -> None:
        self.after(ms, self._reset_hero_now)

    def _hide_overlay_later(self, ms: int) -> None:
        if self._hide_job is not None:
            try:
                self.after_cancel(self._hide_job)
            except Exception:
                pass
        self._hide_job = self.after(ms, self._hide_now)

    def _hide_now(self) -> None:
        self._hide_job = None
        if self.mode == "idle":
            self.overlay.hide()

    # ----------------------------------------------------------------- options
    def _save_toggles(self) -> None:
        self.settings.auto_send = bool(self.var_auto_send.get())
        self.settings.chat_send_ctrl_enter = bool(self.var_ctrl_enter.get())
        self.settings.auto_detect = bool(self.var_auto_detect.get())
        self.settings.keep_clipboard = bool(self.var_keep.get())
        self.settings.show_dock = bool(self.var_dock.get())
        self.settings.start_in_tray = bool(self.var_start_tray.get())
        self.settings.add_context = bool(self.var_context.get())
        self.settings.emotion_tags = bool(self.var_emotion.get())
        self.settings.auto_start_shot = bool(self.var_auto_shot.get())
        if self.dock is not None:
            self.dock.set_shown(self.settings.show_dock)
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.error("Could not save settings: %s", exc)
            self.saved_label.configure(text="Not saved", text_color=REC)
            return
        self.saved_label.configure(text="Saved", text_color=GREEN)
        if self._saved_job is not None:
            try:
                self.after_cancel(self._saved_job)
            except Exception:
                pass
        self._saved_job = self.after(1400, lambda: self.saved_label.configure(text=""))
        self._refresh_target_display_once()

    def _on_context_toggle(self) -> None:
        self._save_toggles()
        self._update_auto_shot_state()

    def _update_auto_shot_state(self) -> None:
        switch = getattr(self, "auto_shot_switch", None)
        if switch is not None:
            switch.configure(
                state="normal" if self.var_context.get() else "disabled"
            )

    # ------------------------------------------------------------ phone remote
    def _restore_phone_remote(self) -> None:
        if self._closing:
            return
        if not self.settings.phone_remote:
            self.var_phone.set(False)
            return
        if self._start_phone_remote():
            try:
                save_settings(self.settings)
            except OSError:
                pass
        else:
            self.settings.phone_remote = False
            self.var_phone.set(False)
            try:
                save_settings(self.settings)
            except OSError:
                pass

    def _on_phone_toggle(self) -> None:
        if self.var_phone.get():
            if self._start_phone_remote():
                self.settings.phone_remote = True
            else:
                self.var_phone.set(False)
                self.settings.phone_remote = False
        else:
            self._stop_phone_remote()
            self.settings.phone_remote = False
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.error("Could not save the phone setting: %s", exc)

    def _start_phone_remote(self) -> bool:
        if self._closing:
            return False
        if self._phone is not None and self._phone.running:
            self._show_phone_url(self._phone.url())
            return True
        token = self.settings.phone_token or new_token()
        self.settings.phone_token = token
        phone = PhoneRemote(
            self.events,
            token,
            self._phone_state,
            port=self.settings.phone_port,
        )
        if not phone.start():
            logger.warning("Phone remote failed: %s", phone.error)
            self.phone_hint.configure(
                text=f"Could not start. {phone.error or 'Try another port.'}",
                text_color=REC,
            )
            self.phone_status.configure(
                text="  OFF  ", fg_color="#2A161A", text_color=REC
            )
            self._set_phone_url("Off")
            self.phone_copy.configure(state="disabled")
            return False
        self._phone = phone
        self.settings.phone_port = phone.port
        self.var_phone.set(True)
        self._show_phone_url(phone.url())
        self.phone_hint.configure(
            text="Open the VoicePaste app on your phone. It finds this PC automatically.",
            text_color=MUTED,
        )
        self.phone_status.configure(
            text="  ON  ", fg_color="#15251E", text_color=GREEN
        )
        self.phone_copy.configure(state="normal")
        logger.info("Phone remote ready on port %s", phone.port)
        return True

    def _stop_phone_remote(self) -> None:
        phone, self._phone = self._phone, None
        if phone is not None:
            try:
                phone.stop()
            except Exception:
                pass
        self._phone_url = ""
        self._set_phone_url("Off")
        self.phone_hint.configure(
            text=                "Turn on. The phone app finds this PC on the same Wi-Fi.",
            text_color=MUTED,
        )
        self.phone_status.configure(
            text="  OFF  ", fg_color="#20263A", text_color=MUTED
        )
        self.phone_copy.configure(state="disabled")
        logger.info("Phone remote stopped")

    def _show_phone_url(self, url: str) -> None:
        self._phone_url = url
        self._set_phone_url(url)
        if url.startswith(("http://127.", "http://169.254.")):
            self.phone_hint.configure(
                text="No Wi-Fi address found. Check the PC network.",
                text_color=AMBER,
            )

    def _set_phone_url(self, text: str) -> None:
        self.phone_url.configure(state="normal")
        self.phone_url.delete(0, "end")
        self.phone_url.insert(0, text)
        self.phone_url.configure(state="readonly")

    def _copy_phone_url(self) -> None:
        if not self._phone_url:
            return
        if set_clipboard_text(self._phone_url):
            self.phone_hint.configure(
                text="Link copied. Use it only if the phone cannot find the PC.", text_color=GREEN
            )
        else:
            self.phone_hint.configure(
                text="Could not copy the link.", text_color=REC
            )

    def _phone_state(self) -> dict:
        return {"mode": self.mode, "shots": self._shot_count}

    def _save_dock_position(self, x: int, y: int) -> None:
        self.settings.dock_x = int(x)
        self.settings.dock_y = int(y)
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.warning("Could not save the button position: %s", exc)

    def _refresh_target_display_once(self) -> None:
        self._target = self._pick_display_target()
        self._render_target(self._target)

    def _copy_last(self) -> None:
        if not self._last_text:
            self._flash_status("Nothing yet", "busy", 1200)
            return
        if set_clipboard_text(self._last_text):
            self._flash_status("Copied", "ready", 1200)
        else:
            self._flash_status("Copy failed", "error", 1600)

    # ----------------------------------------------------------------- history
    def _remember_clip(self, text: str, label: str = "") -> None:
        clean = text.strip()
        if not clean:
            return
        self._history = [entry for entry in self._history if entry.text != clean]
        self._history.insert(
            0,
            HistoryEntry(
                text=clean,
                label=label or "clipboard",
                when=datetime.now(),
            ),
        )
        self._history = self._history[:HISTORY_LIMIT]
        try:
            save_history(self._history)
        except OSError as exc:
            logger.warning("Could not save the clip history: %s", exc)
        self._render_history()

    def _render_history(self) -> None:
        for child in self.history_list.winfo_children():
            child.destroy()
        self._history_play_buttons = []
        self.history_chip.configure(
            text=f"  {len(self._history)}/{HISTORY_LIMIT}  "
        )
        if not self._history:
            ctk.CTkLabel(
                self.history_list,
                text=(
                    f"No clips yet. Your last {HISTORY_LIMIT} messages show here."
                ),
                font=ctk.CTkFont(family="Segoe UI", size=9),
                text_color=MUTED_2,
                anchor="w",
            ).pack(fill="x", padx=4, pady=5)
            return

        now = datetime.now()
        for entry in self._history:
            stamp = (
                entry.when.strftime("%H:%M")
                if entry.when.date() == now.date()
                else entry.when.strftime("%b %d")
            )
            preview = " ".join(entry.text.split())
            if len(preview) > 52:
                preview = preview[:49] + "..."
            playing = (
                self._clip_play_id is not None
                and self._clip_play_kind == "clips"
                and self._clip_play_text == entry.text
            )
            row = ctk.CTkFrame(
                self.history_list, fg_color=CARD_2, corner_radius=8
            )
            row.pack(fill="x", pady=1)
            play_button = ctk.CTkButton(
                row,
                text="■" if playing else "▶",
                width=26,
                height=20,
                corner_radius=6,
                fg_color=ACCENT if playing else "transparent",
                hover_color=ACCENT_HOVER if playing else BORDER,
                text_color="#FFFFFF" if playing else TEXT,
                font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
                command=lambda value=entry.text: self._play_history(
                    value, "clips"
                ),
            )
            play_button.pack(side="left", padx=(3, 0), pady=1)
            ctk.CTkButton(
                row,
                text=f"{stamp}   {preview}",
                anchor="w",
                height=20,
                corner_radius=6,
                fg_color="transparent",
                hover_color=BORDER,
                text_color=TEXT,
                font=ctk.CTkFont(family="Segoe UI", size=9),
                command=lambda value=entry.text: self._copy_history(value),
            ).pack(side="left", fill="x", expand=True, padx=(2, 3), pady=1)
            self._history_play_buttons.append((entry.text, play_button))

    def _render_replies(self) -> None:
        for child in self.replies_list.winfo_children():
            child.destroy()
        self._reply_play_buttons = []
        self.replies_chip.configure(
            text=f"  {len(self._replies)}/{REPLIES_LIMIT}  "
        )
        if not self._replies:
            ctk.CTkLabel(
                self.replies_list,
                text="No AI replies yet. What your AI says out loud shows here.",
                font=ctk.CTkFont(family="Segoe UI", size=9),
                text_color=MUTED_2,
                anchor="w",
            ).pack(fill="x", padx=4, pady=5)
            return

        now = datetime.now()
        for entry in self._replies:
            stamp = (
                entry.when.strftime("%H:%M")
                if entry.when.date() == now.date()
                else entry.when.strftime("%b %d")
            )
            body = f"{entry.app}: {entry.text}" if entry.app else entry.text
            preview = " ".join(body.split())
            if len(preview) > 52:
                preview = preview[:49] + "..."
            playing = (
                self._clip_play_id is not None
                and self._clip_play_kind == "replies"
                and self._clip_play_text == entry.text
            )
            row = ctk.CTkFrame(
                self.replies_list, fg_color=CARD_2, corner_radius=8
            )
            row.pack(fill="x", pady=1)
            play_button = ctk.CTkButton(
                row,
                text="■" if playing else "▶",
                width=26,
                height=20,
                corner_radius=6,
                fg_color=ACCENT if playing else "transparent",
                hover_color=ACCENT_HOVER if playing else BORDER,
                text_color="#FFFFFF" if playing else TEXT,
                font=ctk.CTkFont(family="Segoe UI", size=9, weight="bold"),
                command=lambda value=entry.text: self._play_history(
                    value, "replies"
                ),
            )
            play_button.pack(side="left", padx=(3, 0), pady=1)
            ctk.CTkButton(
                row,
                text=f"{stamp}   {preview}",
                anchor="w",
                height=20,
                corner_radius=6,
                fg_color="transparent",
                hover_color=BORDER,
                text_color=TEXT,
                font=ctk.CTkFont(family="Segoe UI", size=9),
                command=lambda value=entry.text: self._copy_history(value),
            ).pack(side="left", fill="x", expand=True, padx=(2, 3), pady=1)
            self._reply_play_buttons.append((entry.text, play_button))

    def _remember_reply(self, text: str, app: str = "") -> bool:
        clean = text.strip()
        if not clean:
            return False
        app = app.strip()
        if self._replies and self._replies[0].text == clean and self._replies[0].app == app:
            return False
        self._replies = [entry for entry in self._replies if entry.text != clean]
        self._replies.insert(
            0,
            ReplyEntry(
                text=clean,
                app=app,
                when=datetime.now(),
            ),
        )
        self._replies = self._replies[:REPLIES_LIMIT]
        try:
            save_replies(self._replies)
        except OSError as exc:
            logger.warning("Could not save the AI replies: %s", exc)
        self._render_replies()
        return True

    def _clip_play_active(self) -> bool:
        playing_id = self._clip_play_id
        if playing_id is None:
            return False
        try:
            history = self.tts.snapshot().get("history", [])
        except Exception:
            return False
        for entry in history:
            if entry.get("id") == playing_id:
                return entry.get("status") in ("queued", "speaking")
        return False

    def _play_history(self, text: str, kind: str = "clips") -> None:
        """Hear a clip or reply in the current AI voice. Press again to stop."""
        active = self._clip_play_active()
        same = (
            active
            and self._clip_play_kind == kind
            and self._clip_play_text == text
        )
        had_current = self._clip_play_id is not None
        self._clip_play_id = None
        self._clip_play_text = ""
        self._clip_play_kind = ""
        if had_current:
            try:
                self.tts.stop()
            except Exception:
                pass
        if same:
            self._render_history()
            self._render_replies()
            return
        try:
            self._clip_play_id = self.tts.speak(text, source="you")
            self._clip_play_text = text
            self._clip_play_kind = kind
        except Exception as exc:
            logger.warning("Could not play the clip: %s", exc)
            self._clip_play_id = None
            self._clip_play_text = ""
            self._clip_play_kind = ""
            self._flash_status("Play failed", "error", 1600)
        self._render_history()
        self._render_replies()

    def _copy_history(self, text: str) -> None:
        if set_clipboard_text(text):
            self._flash_status("Copied", "ready", 1200)
        else:
            self._flash_status("Copy failed", "error", 1600)

    # --------------------------------------------------------------- ai voice
    def _flash_saved(self) -> None:
        self.saved_label.configure(text="Saved", text_color=GREEN)
        if self._saved_job is not None:
            try:
                self.after_cancel(self._saved_job)
            except Exception:
                pass
        self._saved_job = self.after(1400, lambda: self.saved_label.configure(text=""))

    def _on_voice_select(self, choice: str) -> None:
        self.tts.update_settings(voice=choice)
        self._flash_saved()

    def _on_speed_change(self, value) -> None:
        if self._tts_syncing:
            return
        settings = self.tts.update_settings(speed=float(value))
        self.speed_value.configure(text=_fmt_mult(settings["speed"]))
        self._flash_saved()

    def _on_volume_change(self, value) -> None:
        if self._tts_syncing:
            return
        settings = self.tts.update_settings(volume=float(value))
        self.volume_value.configure(
            text=f"{int(round(settings['volume'] * 100))}%"
        )
        self._flash_saved()

    def _on_overlay_toggle(self) -> None:
        show = bool(self.var_overlay.get())
        self.settings.overlay_show = show
        if self.pill is not None:
            self.pill.set_shown(show)
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.error("Could not save overlay setting: %s", exc)

    def _on_work_status_toggle(self) -> None:
        self.settings.work_status_show = bool(self.var_work_status.get())
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.error("Could not save work status setting: %s", exc)

    def _on_overlay_scale_change(self, value) -> None:
        if self._tts_syncing:
            return
        settings = self.tts.update_settings(overlay_scale=float(value))
        if self.scale_value is not None:
            self.scale_value.configure(text=_fmt_mult(settings["overlay_scale"]))
        if self.pill is not None:
            self.pill.set_scale(settings["overlay_scale"])
        self._flash_saved()

    def _save_pill_position(self, x: int, y: int) -> None:
        self.settings.overlay_x = int(x)
        self.settings.overlay_y = int(y)
        try:
            save_settings(self.settings)
        except OSError as exc:
            logger.warning("Could not save overlay position: %s", exc)

    def _center_floating(self) -> None:
        """Move the voice pill and the mic button back to the main screen."""
        if self.pill is not None:
            self.pill.reset_position()
        if self.dock is not None:
            self.dock.reset_position()
        if self._center_job is not None:
            try:
                self.after_cancel(self._center_job)
            except Exception:
                pass
        self.center_button.configure(
            text="Centered", fg_color="#15251E", text_color=GREEN
        )
        self._center_job = self.after(1500, self._reset_center_button)

    def _reset_center_button(self) -> None:
        self._center_job = None
        self.center_button.configure(
            text="Center now", fg_color=CARD_2, text_color=TEXT
        )

    def _test_voice(self) -> None:
        try:
            self.tts.speak(
                "VoxLocal is ready. I can listen and talk.",
                source="test",
                app="",
            )
        except Exception as exc:
            logger.warning("Test voice failed: %s", exc)

    def _stop_voice(self) -> None:
        try:
            self.tts.stop()
        except Exception:
            pass

    def _render_voice_feed(self, history: list[dict]) -> None:
        for child in self.voice_feed.winfo_children():
            child.destroy()
        if not history:
            ctk.CTkLabel(
                self.voice_feed,
                text="Messages from your AI agents show here.",
                font=ctk.CTkFont(family="Segoe UI", size=9),
                text_color=MUTED_2,
                anchor="w",
            ).pack(fill="x", padx=4, pady=3)
            return
        colors = {
            "queued": MUTED,
            "speaking": ACCENT_HOVER,
            "done": GREEN,
            "stopped": MUTED_2,
            "error": REC,
        }
        for entry in history[:5]:
            preview = " ".join(str(entry.get("text", "")).split())
            if len(preview) > 58:
                preview = preview[:55] + "..."
            if entry.get("status") == "stopped":
                preview = f"{preview} (stopped)"
            who = entry.get("app") or entry.get("source") or ""
            if entry.get("final_msg"):
                who = f"{who} (final)" if who else "final"
            line = f"{who}: {preview}" if who else preview
            ctk.CTkLabel(
                self.voice_feed,
                text=f"●  {line}",
                font=ctk.CTkFont(family="Segoe UI", size=9),
                text_color=colors.get(str(entry.get("status")), MUTED),
                anchor="w",
            ).pack(fill="x", padx=4, pady=1)

    def _pill_reset_workers(self) -> None:
        self._pill_done.clear()
        self._pill_worker_text.clear()

    def _pill_rows(self, snap: dict) -> list[dict]:
        """One row per working AI; a short green row when one finishes."""
        now = time.monotonic()
        current: dict[str, str] = {}
        for worker in snap.get("workers") or []:
            app_name = str(worker.get("app", "")).strip() or "Agent"
            label = str(worker.get("label", "")).strip()
            current[app_name] = (
                f"{app_name}: {label}" if label else f"{app_name} is working"
            )
        for app_name in self._pill_worker_text:
            if app_name not in current and app_name not in self._pill_done:
                self._pill_done[app_name] = now + PILL_DONE_SECONDS
        for app_name in list(self._pill_done):
            if app_name in current or self._pill_done[app_name] <= now:
                del self._pill_done[app_name]
        self._pill_worker_text = current
        rows = [{"text": text, "done": False} for text in current.values()]
        rows.extend(
            {"text": f"{app_name}: Done", "done": True}
            for app_name in self._pill_done
        )
        return rows

    def _poll_tts(self) -> None:
        if self._closing:
            return
        try:
            snap = self.tts.snapshot()
        except Exception:
            logger.exception("Could not read voice state")
            self.after(300, self._poll_tts)
            return
        if self._clip_play_id is not None:
            clip_entry = next(
                (
                    item
                    for item in snap["history"]
                    if item.get("id") == self._clip_play_id
                ),
                None,
            )
            if clip_entry is None or clip_entry.get("status") not in (
                "queued",
                "speaking",
            ):
                self._clip_play_id = None
                self._clip_play_text = ""
                self._clip_play_kind = ""
                self._render_history()
                self._render_replies()
        history_entries = snap["history"]
        new_replies = [
            item
            for item in history_entries
            if int(item.get("id", 0)) > self._last_reply_id
        ]
        if new_replies:
            self._last_reply_id = max(
                int(item.get("id", 0)) for item in new_replies
            )
            for item in reversed(new_replies):
                if str(item.get("source", "")) in ("you", "test"):
                    continue
                reply_text = str(item.get("text", "")).strip()
                if not reply_text:
                    continue
                self._remember_reply(reply_text, str(item.get("app") or ""))
        state = snap["engine_state"]
        if state == "error":
            self.voice_chip.configure(
                text="  ERROR  ", fg_color="#2A161A", text_color=REC
            )
        elif state != "ready":
            self.voice_chip.configure(
                text="  STARTING  ", fg_color="#2A2414", text_color=AMBER
            )
        elif snap["working"]:
            self.voice_chip.configure(
                text="  WORKING  ", fg_color="#242144", text_color="#B7A8FF"
            )
        elif snap["now_playing"] is not None:
            self.voice_chip.configure(
                text="  SPEAKING  ", fg_color="#242144", text_color="#B7A8FF"
            )
        else:
            self.voice_chip.configure(
                text="  READY  ", fg_color="#15251E", text_color=GREEN
            )

        voices = snap["voices"]
        if voices and len(voices) != self._voices_shown:
            self._voices_shown = len(voices)
            self.voice_menu.configure(values=voices)
            if self.settings.tts_voice in voices:
                self.voice_menu.set(self.settings.tts_voice)
            elif "af_heart" in voices:
                self.voice_menu.set("af_heart")

        if state == "error":
            note = "Voice engine error"
        elif state != "ready":
            note = "Starting..."
        elif snap["working"]:
            note = snap["work_label"] or "Agent is working"
        elif snap["now_playing"] is not None:
            note = "Speaking..."
        else:
            note = ""
        self.voice_note.configure(text=note)

        # sliders can also move from another window or through the HTTP bridge
        live = snap["settings"]
        self._tts_syncing = True
        try:
            if abs(float(self.speed_slider.get()) - float(live["speed"])) > 0.004:
                self.speed_slider.set(live["speed"])
                self.speed_value.configure(text=_fmt_mult(live["speed"]))
            if abs(float(self.volume_slider.get()) - float(live["volume"])) > 0.004:
                self.volume_slider.set(live["volume"])
                self.volume_value.configure(
                    text=f"{int(round(live['volume'] * 100))}%"
                )
            if (
                abs(float(self.overlay_scale_slider.get()) - float(live["overlay_scale"]))
                > 0.004
            ):
                self.overlay_scale_slider.set(live["overlay_scale"])
                self.scale_value.configure(text=_fmt_mult(live["overlay_scale"]))
            if self.voice_menu.get() != live["voice"] and (
                not voices or live["voice"] in voices
            ):
                self.voice_menu.set(live["voice"])
            if bool(self.var_overlay.get()) != bool(live["overlay_show"]):
                self.var_overlay.set(bool(live["overlay_show"]))
                if self.pill is not None:
                    self.pill.set_shown(bool(live["overlay_show"]))
            if bool(self.var_work_status.get()) != bool(live["work_status_show"]):
                self.var_work_status.set(bool(live["work_status_show"]))
        finally:
            self._tts_syncing = False

        signature = str(snap["history_version"])
        if signature != self._voice_sig:
            self._voice_sig = signature
            self._render_voice_feed(snap["history"])

        if self.pill is not None:
            if state == "error":
                self._pill_reset_workers()
                self.pill.update("Voice engine error", "error")
            elif state != "ready":
                self._pill_reset_workers()
                self.pill.update(
                    snap["engine_detail"] or "Starting speech engine...",
                    "starting",
                )
            else:
                rows = self._pill_rows(snap)
                if not self.settings.work_status_show:
                    rows = []
                if snap["working"] and rows:
                    text, mode = (
                        snap["work_label"] or "Agent is working...",
                        "working",
                    )
                elif snap["now_playing"] is not None:
                    text, mode = "Speaking...", "speaking"
                else:
                    text, mode = "Voice ready", "ready"
                self.pill.update(text, mode, rows=rows)

        self.after(180, self._poll_tts)

    def health_summary(self) -> str:
        """One line about the app state for the minute heartbeat in the log."""
        mode = getattr(self, "mode", "?")
        try:
            elapsed = self.recorder.elapsed
        except Exception:
            elapsed = 0.0
        try:
            snap = self.tts.snapshot()
            return (
                f"mode={mode} mic={elapsed:.1f}s tts_engine={snap.get('engine_state')} "
                f"speaking={snap.get('now_playing') is not None} "
                f"speech_stream_open={self.tts.playback_active()}"
            )
        except Exception as exc:
            return f"mode={mode} mic={elapsed:.1f}s tts=unreadable ({exc})"

    # -------------------------------------------------------------------- quit
    def report_callback_exception(self, exc, value, tb) -> None:
        logger.error("UI callback failed", exc_info=(exc, value, tb))
        diagnostics.note(f"Tk callback error: {exc.__name__}: {value}")

    def _on_close(self) -> None:
        """The X button and Alt+F4 ask first: close fully or go to the tray."""
        if self._closing:
            return
        self._show_close_dialog()

    def _show_close_dialog(self) -> None:
        if self._closing:
            return
        if self._hidden_to_tray:
            self._restore_from_window()
        if self._close_dialog is not None:
            try:
                self._close_dialog.lift()
                self._close_dialog.focus_force()
            except Exception:
                pass
            return
        self._close_dialog = CloseDialog(
            self,
            on_close=self._close_fully,
            on_taskbar=self._hide_to_tray,
            on_cancel=self._dialog_closed,
        )

    def _dialog_closed(self) -> None:
        self._close_dialog = None

    def _close_fully(self) -> None:
        self._close_dialog = None
        self._quit_app()

    def _hide_to_tray(self) -> None:
        self._close_dialog = None
        if self._closing:
            return
        self._hidden_to_tray = True
        try:
            self._was_maximized = self.state() == "zoomed"
            self.withdraw()
        except Exception:
            logger.exception("Could not hide the window")
            return
        logger.info("Minimized to the system tray")

    def _restore_from_window(self) -> None:
        if self._closing:
            return
        self._hidden_to_tray = False
        try:
            self.deiconify()
            if self._was_maximized:
                self._was_maximized = False
                self.state("zoomed")
            elif self.state() == "iconic":
                self.state("normal")
            self.lift()
            if self._close_dialog is not None:
                self._close_dialog.lift()
                self._close_dialog.focus_force()
            else:
                self.focus_force()
        except Exception:
            logger.exception("Could not restore the window")
            return
        logger.info("Restored from the system tray")

    def _quit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        logger.info("Shutting down")
        try:
            save_settings(self.settings)
        except OSError:
            pass
        if self._close_dialog is not None:
            dialog, self._close_dialog = self._close_dialog, None
            try:
                dialog.force_close()
            except Exception:
                pass
        try:
            self.recorder.cancel()
        except Exception:
            pass
        if self._capture_target is not None:
            self._end_hotkey_capture()
        if self._hotkey_note_job is not None:
            try:
                self.after_cancel(self._hotkey_note_job)
            except Exception:
                pass
            self._hotkey_note_job = None
        if self._phone is not None:
            try:
                self._phone.stop()
            except Exception:
                pass
            self._phone = None
        self.watcher.stop()
        if self._hotkey is not None:
            self._hotkey.stop()
        try:
            self.tts.shutdown()
        except Exception:
            pass
        if self.pill is not None:
            try:
                self.pill.destroy()
            except Exception:
                pass
        try:
            self.overlay.destroy()
        except Exception:
            pass
        if self.dock is not None:
            try:
                self.dock.destroy()
            except Exception:
                pass
        for server in getattr(self, "_servers", []):
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        try:
            self.tray.stop()
        except Exception:
            pass
        logger.info("Shutdown steps are done; closing the window")
        diagnostics.note("Shutdown steps are done; closing the window")
        self.destroy()


def asset_model_dir() -> Path:
    from .config import MODELS_DIR

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    return MODELS_DIR


def ctypes_window_handle(window: tk.Misc) -> int:
    import ctypes

    hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
    return hwnd or window.winfo_id()


def ctypes_dark_titlebar(hwnd: int) -> bool:
    import ctypes

    value = ctypes.c_int(1)
    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
        hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
    )
    return result == 0
