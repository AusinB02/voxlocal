"""Settings, paths and saved preferences for VoxLocal."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .hotkey import (
    DEFAULT_SHOT_MODIFIERS,
    DEFAULT_SHOT_VK,
    DEFAULT_TALK_MODIFIERS,
    DEFAULT_TALK_VK,
    MOD_MASK,
    MOD_SHIFT,
    format_hotkey,
)

logger = logging.getLogger(__name__)

LEGACY_DIR = Path(os.environ.get("APPDATA", Path.home())) / "VoicePaste2"
APP_DIR = Path(os.environ.get("APPDATA", Path.home())) / "VoxLocal"
SETTINGS_PATH = APP_DIR / "settings.json"
LOG_PATH = APP_DIR / "voxlocal.log"
MODELS_DIR = APP_DIR / "models"
HISTORY_PATH = APP_DIR / "history.json"
HISTORY_LIMIT = 10
REPLIES_PATH = APP_DIR / "replies.json"
REPLIES_LIMIT = 10

KOKORO_MODEL_FILE = "kokoro-v1.0.onnx"
KOKORO_VOICES_FILE = "voices-v1.0.bin"
WHISPER_CACHE_NAME = "models--Systran--faster-whisper-base.en"

HOTKEY_TEXT = format_hotkey(DEFAULT_TALK_MODIFIERS, DEFAULT_TALK_VK)
SHOT_HOTKEY_TEXT = format_hotkey(DEFAULT_SHOT_MODIFIERS, DEFAULT_SHOT_VK)


def clamp_speed(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    if number != number:  # NaN
        return 1.0
    return max(0.5, min(2.0, number))


def clamp_volume(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    if number != number:  # NaN
        return 1.0
    return max(0.0, min(1.0, number))


def clamp_scale(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    if number != number:  # NaN
        return 1.0
    return max(0.5, min(2.0, number))


@dataclass
class Settings:
    """Everything the user can change. Saved after every change."""

    auto_send: bool = True
    chat_send_ctrl_enter: bool = False
    auto_detect: bool = True
    keep_clipboard: bool = True
    show_dock: bool = True
    start_in_tray: bool = False
    add_context: bool = True
    emotion_tags: bool = True
    auto_start_shot: bool = False
    talk_modifiers: int = DEFAULT_TALK_MODIFIERS
    talk_vk: int = DEFAULT_TALK_VK
    shot_modifiers: int = DEFAULT_SHOT_MODIFIERS
    shot_vk: int = DEFAULT_SHOT_VK
    phone_remote: bool = True
    phone_port: int = 8765
    phone_token: str = ""
    dock_x: int = -1
    dock_y: int = -1
    model: str = "base.en"
    # AI voice (local text to speech)
    tts_voice: str = "af_heart"
    tts_speed: float = 1.0
    tts_volume: float = 1.0
    overlay_show: bool = True
    work_status_show: bool = True
    overlay_scale: float = 1.0
    overlay_x: int = -1
    overlay_y: int = -1


def _migrate_legacy() -> None:
    """Copy VoicePaste 2.0 settings, history and the Whisper model over once."""
    try:
        if not SETTINGS_PATH.exists():
            for name in ("settings.json", "history.json", "last_ai_app.json"):
                source = LEGACY_DIR / name
                if source.exists():
                    shutil.copy2(source, APP_DIR / name)
        source_model = LEGACY_DIR / "models" / WHISPER_CACHE_NAME
        target_model = MODELS_DIR / WHISPER_CACHE_NAME
        if source_model.exists() and not target_model.exists():
            shutil.copytree(source_model, target_model)
    except Exception as exc:  # migration must never stop the app
        logger.warning("Could not migrate VoicePaste data: %s", exc)


def ensure_app_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    _migrate_legacy()


def load_settings() -> Settings:
    ensure_app_dir()
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if not isinstance(raw, dict):
        return Settings()

    defaults = Settings()
    settings = Settings()
    for field_name, default in asdict(defaults).items():
        if field_name not in raw:
            continue
        value = raw[field_name]
        if isinstance(default, bool):
            if isinstance(value, bool):
                setattr(settings, field_name, value)
        elif isinstance(default, int):
            if isinstance(value, int) and not isinstance(value, bool):
                setattr(settings, field_name, value)
        elif isinstance(default, float):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                setattr(settings, field_name, float(value))
        elif isinstance(default, str):
            if isinstance(value, str):
                setattr(settings, field_name, value)

    settings.dock_x = max(-1, int(settings.dock_x))
    settings.dock_y = max(-1, int(settings.dock_y))
    settings.overlay_x = max(-1, int(settings.overlay_x))
    settings.overlay_y = max(-1, int(settings.overlay_y))

    # Keys saved by an older version, or edited by hand, must still work.
    settings.talk_modifiers = int(settings.talk_modifiers) & MOD_MASK
    settings.shot_modifiers = int(settings.shot_modifiers) & MOD_MASK

    def good_combo(modifiers: int, vk: int) -> bool:
        # A plain letter would take over typing across the whole desktop.
        # A function key on its own is safe enough.
        return (
            1 <= vk <= 254
            and vk not in (0x10, 0x11, 0x12, 0x5B, 0x5C)
            and (modifiers != 0 or 0x70 <= vk <= 0x87)
        )

    if not good_combo(settings.talk_modifiers, settings.talk_vk):
        settings.talk_modifiers = DEFAULT_TALK_MODIFIERS
        settings.talk_vk = DEFAULT_TALK_VK
    if not good_combo(settings.shot_modifiers, settings.shot_vk):
        settings.shot_modifiers = DEFAULT_SHOT_MODIFIERS
        settings.shot_vk = DEFAULT_SHOT_VK
    if (
        settings.talk_modifiers == settings.shot_modifiers
        and settings.talk_vk == settings.shot_vk
    ):
        settings.shot_modifiers = DEFAULT_SHOT_MODIFIERS
        settings.shot_vk = DEFAULT_SHOT_VK
        if (
            settings.talk_modifiers == settings.shot_modifiers
            and settings.talk_vk == settings.shot_vk
        ):
            settings.shot_modifiers = DEFAULT_SHOT_MODIFIERS | MOD_SHIFT
            settings.shot_vk = DEFAULT_SHOT_VK

    settings.phone_port = max(1024, min(65535, int(settings.phone_port)))
    token = settings.phone_token.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", token):
        token = ""
    settings.phone_token = token

    settings.tts_speed = clamp_speed(settings.tts_speed)
    settings.tts_volume = clamp_volume(settings.tts_volume)
    settings.overlay_scale = clamp_scale(settings.overlay_scale)
    voice = settings.tts_voice.strip()
    if not re.fullmatch(r"[a-z0-9_]{2,32}", voice):
        voice = "af_heart"
    settings.tts_voice = voice
    return settings


def save_settings(settings: Settings) -> None:
    ensure_app_dir()
    tmp = SETTINGS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_PATH)


@dataclass(frozen=True)
class HistoryEntry:
    """One clip that VoxLocal sent or copied."""

    text: str
    label: str
    when: datetime


def load_history() -> list[HistoryEntry]:
    """Read the last clips. A broken file just starts a new list."""
    try:
        raw = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []

    entries: list[HistoryEntry] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        label = item.get("label")
        try:
            when = datetime.fromisoformat(str(item.get("when")))
        except ValueError:
            when = datetime.now()
        entries.append(
            HistoryEntry(
                text=text,
                label=label if isinstance(label, str) else "",
                when=when,
            )
        )
        if len(entries) >= HISTORY_LIMIT:
            break
    return entries


def save_history(entries: list[HistoryEntry]) -> None:
    """Keep the newest clips, at most ten."""
    ensure_app_dir()
    payload = [
        {
            "text": entry.text,
            "label": entry.label,
            "when": entry.when.isoformat(timespec="seconds"),
        }
        for entry in entries[:HISTORY_LIMIT]
    ]
    tmp = HISTORY_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(HISTORY_PATH)


@dataclass(frozen=True)
class ReplyEntry:
    """One reply that the AI voice spoke out loud."""

    text: str
    app: str
    when: datetime


def load_replies() -> list[ReplyEntry]:
    """Read the last AI replies. A broken file just starts a new list."""
    try:
        raw = json.loads(REPLIES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []

    entries: list[ReplyEntry] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        app = item.get("app")
        try:
            when = datetime.fromisoformat(str(item.get("when")))
        except ValueError:
            when = datetime.now()
        entries.append(
            ReplyEntry(
                text=text,
                app=app if isinstance(app, str) else "",
                when=when,
            )
        )
        if len(entries) >= REPLIES_LIMIT:
            break
    return entries


def save_replies(entries: list[ReplyEntry]) -> None:
    """Keep the newest AI replies, at most ten."""
    ensure_app_dir()
    payload = [
        {
            "text": entry.text,
            "app": entry.app,
            "when": entry.when.isoformat(timespec="seconds"),
        }
        for entry in entries[:REPLIES_LIMIT]
    ]
    tmp = REPLIES_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(REPLIES_PATH)
