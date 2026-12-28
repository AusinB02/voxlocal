"""Local text-to-speech: Kokoro voices, speech queue and live playback.

The AI voice of VoxLocal. A message is cleaned, split into sentence chunks and
spoken one chunk at a time through the sound card. The volume slider is read
for every audio block, so moving it changes loudness while the voice speaks.
Speed and voice are read when a chunk starts, so they change from the next
sentence.
"""
from __future__ import annotations

import io
import logging
import queue
import re
import shutil
import threading
import time
import urllib.request
import wave
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np

from . import audio
from .config import (
    KOKORO_MODEL_FILE,
    KOKORO_VOICES_FILE,
    clamp_scale,
    clamp_speed,
    clamp_volume,
)

logger = logging.getLogger(__name__)

DEFAULT_VOICE = "af_heart"
MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
)
CHUNK_LIMIT = 180
HISTORY_LIMIT = 80

OPENAI_VOICES = {
    "alloy": "af_heart",
    "echo": "am_echo",
    "fable": "bf_emma",
    "onyx": "am_onyx",
    "nova": "af_nova",
    "shimmer": "af_sky",
}

# First letter of a voice name -> eSpeak language code.
LANG_BY_PREFIX = {
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-br",
    "z": "cmn",
}


def clean_for_speech(text: str) -> str:
    """Remove code, links and markdown so the voice reads normal words only."""
    lines: list[str] = []
    in_code = False
    for line in str(text).splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        lines.append(line)
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+", " link ", cleaned)
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s*", "", cleaned, flags=re.M)
    cleaned = re.sub(r"^\s*[-*+]\s+", "", cleaned, flags=re.M)
    cleaned = re.sub(r"[*_~>|#]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _split_sentences(line: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    for ch in line:
        current.append(ch)
        if ch in ".!?;:,":
            parts.append("".join(current))
            current = []
    if "".join(current).strip():
        parts.append("".join(current))
    return parts


def _hard_split(text: str, limit: int) -> list[str]:
    return [text[index : index + limit] for index in range(0, len(text), limit)]


def split_chunks(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    """Split speech into short sentence chunks so live settings apply soon."""
    out: list[str] = []
    current = ""
    for part in (p for line in text.splitlines() for p in _split_sentences(line)):
        piece = part.strip()
        if not piece:
            continue
        if len(piece) > limit:
            if current:
                out.append(current)
                current = ""
            out.extend(_hard_split(piece, limit))
            continue
        if current and len(current) + len(piece) + 1 > limit:
            out.append(current)
            current = ""
        current = f"{current} {piece}".strip()
    if current:
        out.append(current)
    return out


def encode_wav(samples: np.ndarray, sample_rate: int) -> bytes:
    """Turn float samples into 16-bit mono WAV bytes."""
    pcm = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    pcm = (pcm * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm.tobytes())
    return buf.getvalue()


def _worker_text(worker: dict) -> str:
    label = str(worker.get("label", "")).strip()
    app = str(worker.get("app", "")).strip()
    if not label:
        return f"{app} is working" if app else "Agent is working"
    if not app:
        return label
    return f"{app}: {label}"


def _workers_label(workers: list[dict]) -> str:
    if not workers:
        return ""
    first = _worker_text(workers[0])
    if len(workers) == 1:
        return first
    return f"{first} +{len(workers) - 1}"


class TTSService:
    """Loads Kokoro, keeps the agent state and speaks queued messages."""

    def __init__(
        self,
        settings,
        models_dir: Path,
        save_settings: Callable | None = None,
    ) -> None:
        self.settings = settings
        self.models_dir = Path(models_dir)
        self._save_settings = save_settings
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._synth_lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._engine = None
        self._engine_state = "loading"
        self._engine_detail = "Starting speech engine..."
        self._providers: list[str] = []
        self._voices: list[str] = []
        self._history: deque[dict] = deque(maxlen=HISTORY_LIMIT)
        self._workers: list[dict] = []
        self._now_playing: int | None = None
        self._next_id = 1
        self._gen = 0
        self._stop_evt = threading.Event()
        self._queue: "queue.Queue[dict | None]" = queue.Queue()
        self._stream = None
        self._closed = False
        self._history_version = 0
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        for target, name in (
            (self._load_engine, "VoxLocal-TTS-Load"),
            (self._worker_loop, "VoxLocal-TTS"),
        ):
            thread = threading.Thread(target=target, daemon=True, name=name)
            thread.start()
            self._threads.append(thread)

    def shutdown(self) -> None:
        self._closed = True
        try:
            self.stop()
        except Exception:
            pass
        self._queue.put(None)

    # ---------------------------------------------------------------- engine
    def _set_engine(self, state: str, detail: str = "") -> None:
        with self._cond:
            self._engine_state = state
            self._engine_detail = detail
            self._cond.notify_all()

    def _download(self, url: str, dest: Path) -> None:
        part = dest.with_name(dest.name + ".part")
        logger.info("Downloading %s", url)
        request = urllib.request.Request(url, headers={"User-Agent": "VoxLocal/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            with open(part, "wb") as handle:
                shutil.copyfileobj(response, handle, length=1024 * 256)
        part.replace(dest)

    def _load_engine(self) -> None:
        try:
            self.models_dir.mkdir(parents=True, exist_ok=True)
            model_path = self.models_dir / KOKORO_MODEL_FILE
            voices_path = self.models_dir / KOKORO_VOICES_FILE
            missing = [
                name
                for name, path in (
                    (KOKORO_MODEL_FILE, model_path),
                    (KOKORO_VOICES_FILE, voices_path),
                )
                if not path.exists()
            ]
            if missing:
                self._set_engine(
                    "loading", "Downloading the voice model (first run)..."
                )
                for name in missing:
                    self._download(f"{MODEL_URL}/{name}", self.models_dir / name)
            self._set_engine("loading", "Loading the voice model...")
            from kokoro_onnx import Kokoro
            import onnxruntime as ort

            providers = list(ort.get_available_providers())
            voice_names = sorted(str(key) for key in np.load(str(voices_path)).keys())
            engine = Kokoro(str(model_path), str(voices_path))
            with self._cond:
                self._engine = engine
                self._providers = providers
                self._voices = voice_names
                self._engine_state = "ready"
                self._engine_detail = ""
                self._cond.notify_all()
            logger.info(
                "Speech engine ready: %d voices, %s", len(voice_names), providers
            )
        except Exception as exc:
            logger.exception("Speech engine failed")
            self._set_engine("error", str(exc))

    def wait_ready(self, timeout: float = 300.0):
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._engine_state in ("loading", "starting"):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("The speech engine is still loading.")
                self._cond.wait(min(remaining, 0.5))
            if self._engine_state != "ready" or self._engine is None:
                raise RuntimeError(
                    f"The speech engine failed: {self._engine_detail}"
                )
            return self._engine

    def is_ready(self) -> bool:
        with self._lock:
            return self._engine_state == "ready"

    def playback_active(self) -> bool:
        """True while a speech output stream is open."""
        with self._stream_lock:
            return self._stream is not None

    def brief(self) -> dict:
        with self._lock:
            return {
                "ok": self._engine_state == "ready",
                "providers": list(self._providers),
                "voices": list(self._voices),
            }

    def _resolve_voice(self, requested: str | None) -> str:
        with self._lock:
            voices = list(self._voices)
            preferred = self.settings.tts_voice
        if isinstance(requested, str) and requested in voices:
            return requested
        if preferred in voices:
            return preferred
        if DEFAULT_VOICE in voices:
            return DEFAULT_VOICE
        if voices:
            return voices[0]
        return preferred or DEFAULT_VOICE

    def _create(self, text: str, voice: str, speed: float) -> tuple[np.ndarray, int]:
        engine = self.wait_ready()
        resolved = self._resolve_voice(voice)
        lang = LANG_BY_PREFIX.get(resolved[:1], "en-us")
        with self._synth_lock:
            samples, sample_rate = engine.create(
                text, voice=resolved, speed=float(speed), lang=lang
            )
        return np.asarray(samples, dtype=np.float32), int(sample_rate)

    def synthesize_wav(
        self, text: str, voice: str | None = None, speed: float | None = None
    ) -> bytes:
        """Make WAV bytes for the HTTP speech API (no playback)."""
        cleaned = clean_for_speech(text)
        if not cleaned:
            raise ValueError("text is empty")
        with self._lock:
            current_speed = self.settings.tts_speed
        chosen_speed = clamp_speed(speed if speed is not None else current_speed)
        samples, sample_rate = self._create(cleaned, voice or "", chosen_speed)
        return encode_wav(samples, sample_rate)

    # ----------------------------------------------------------- agent state
    def set_working(self, app: str, working: bool, label: str | None = None) -> None:
        name = (app or "").strip() or "Agent"
        with self._lock:
            self._workers = [w for w in self._workers if w["app"] != name]
            if working:
                self._workers.insert(
                    0, {"app": name, "label": (label or "").strip()}
                )

    def clear_working(self) -> None:
        with self._lock:
            self._workers.clear()

    def _end_worker_locked(self, app: str) -> None:
        if not app:
            self._workers.clear()
        else:
            self._workers = [w for w in self._workers if w["app"] != app]

    # ----------------------------------------------------------------- speech
    def speak(
        self,
        text: str,
        voice: str | None = None,
        speed: float | None = None,
        volume: float | None = None,
        source: str = "agent",
        final: bool = False,
        app: str = "",
    ) -> int:
        text = str(text).strip()
        if not text:
            raise ValueError("text is empty")
        app_name = "" if source in ("you", "test") else (app or "").strip()
        with self._lock:
            message_id = self._next_id
            self._next_id += 1
            entry = {
                "id": message_id,
                "text": text if len(text) <= 1200 else text[:1200] + "...",
                "voice": voice if isinstance(voice, str) and voice else self.settings.tts_voice,
                "speed": clamp_speed(
                    speed if speed is not None else self.settings.tts_speed
                ),
                "volume": clamp_volume(
                    volume if volume is not None else self.settings.tts_volume
                ),
                "source": source,
                "app": app_name,
                "status": "queued",
                "final_msg": bool(final),
            }
            self._history.appendleft(entry)
            self._history_version += 1
            job = {
                "id": message_id,
                "text": text,
                "voice": voice if isinstance(voice, str) else None,
                "speed": speed,
                "volume": volume,
                "gen": self._gen,
                "final": bool(final),
                "app": app_name,
            }
        self._queue.put(job)
        return message_id

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            event = self._stop_evt
            self._stop_evt = threading.Event()
            self._now_playing = None
            final_apps: list[str] = []
            for entry in self._history:
                if entry["status"] in ("queued", "speaking"):
                    if entry["final_msg"]:
                        final_apps.append(entry["app"])
                    entry["status"] = "stopped"
            self._history_version += 1
            for app in final_apps:
                self._end_worker_locked(app)
        event.set()
        with self._stream_lock:
            stream = self._stream
        if stream is not None:
            # The playback thread owns the stream and aborts it itself as soon
            # as the current block returns. Calling abort() from here, on
            # another thread, raced with its write() and crashed PortAudio.
            logger.debug(
                "Speech stop requested; the playback thread will stop stream %s.",
                audio.stream_id(stream),
            )

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()
            self._history_version += 1

    def _find_entry(self, message_id: int) -> dict | None:
        for entry in self._history:
            if entry["id"] == message_id:
                return entry
        return None

    def _mark_speaking(self, message_id: int) -> None:
        with self._lock:
            self._now_playing = message_id
            entry = self._find_entry(message_id)
            if entry is not None and entry["status"] == "queued":
                entry["status"] = "speaking"
                self._history_version += 1

    def _mark_finished(self, job: dict, result: str) -> None:
        status = {"done": "done", "stopped": "stopped", "error": "error"}.get(
            result, "done"
        )
        with self._lock:
            entry = self._find_entry(job["id"])
            if entry is not None and entry["status"] in ("queued", "speaking"):
                entry["status"] = status
                self._history_version += 1
            if self._now_playing == job["id"]:
                self._now_playing = None
            if job["final"]:
                self._end_worker_locked(job["app"])

    # --------------------------------------------------------------- playback
    def _play(
        self, samples: np.ndarray, sample_rate: int, job_volume: float, job: dict
    ) -> str:
        import sounddevice as sd

        with self._lock:
            if job["gen"] != self._gen:
                return "stopped"
            stop_evt = self._stop_evt
        block = 1024
        stream = None
        result = "error"
        try:
            with audio.PORTAUDIO_LOCK:
                stream = sd.OutputStream(
                    samplerate=sample_rate,
                    channels=1,
                    dtype="float32",
                    latency="low",
                )
                with self._stream_lock:
                    self._stream = stream
                stream.start()
                audio.note_open("speech output", stream)
            logger.debug(
                "Speech output open: stream %s, %d samples at %d Hz, job %s.",
                audio.stream_id(stream),
                len(samples),
                sample_rate,
                job.get("id"),
            )
            for start in range(0, len(samples), block):
                if stop_evt.is_set() or job["gen"] != self._gen:
                    result = "stopped"
                    break
                # Live volume: read for every block while the voice speaks.
                volume = clamp_volume(self.settings.tts_volume) * job_volume
                chunk = (
                    samples[start : start + block] * volume
                ).astype(np.float32, copy=False)
                stream.write(chunk.reshape(-1, 1))
            else:
                result = "done"
                stream.stop()
            return result
        except Exception as exc:
            if stop_evt.is_set() or job["gen"] != self._gen:
                return "stopped"
            logger.warning("Playback failed: %s", exc)
            return "error"
        finally:
            with self._stream_lock:
                if self._stream is stream:
                    self._stream = None
            if stream is not None:
                # Only the playback thread touches the stream: abort, close and
                # cleanup all happen here, never from stop() on another thread.
                with audio.PORTAUDIO_LOCK:
                    if result != "done":
                        try:
                            stream.abort()
                        except Exception as exc:
                            logger.debug("Could not abort speech stream: %s", exc)
                audio.close_stream("speech output", stream)
                logger.debug(
                    "Speech output closed: stream %s (%s).",
                    audio.stream_id(stream),
                    result,
                )

    def _worker_loop(self) -> None:
        while not self._closed:
            try:
                job = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if job is None:
                break
            try:
                self._run_job(job)
            except Exception:
                logger.exception("Speech job failed")
                self._mark_finished(job, "error")

    def _run_job(self, job: dict) -> None:
        with self._lock:
            if job["gen"] != self._gen:
                self._mark_finished(job, "stopped")
                return
        cleaned = clean_for_speech(job["text"])
        if job["final"] and job["app"]:
            spoken = f"{job['app']} finished." + (
                f" {cleaned}" if cleaned else ""
            )
        else:
            spoken = cleaned
        chunks = split_chunks(spoken)
        if not chunks:
            self._mark_finished(job, "done")
            return
        try:
            self.wait_ready()
        except Exception as exc:
            logger.warning("Speech engine not ready: %s", exc)
            self._mark_finished(job, "error")
            return

        first = True
        outcome = "done"
        for chunk in chunks:
            with self._lock:
                if job["gen"] != self._gen:
                    outcome = "stopped"
                    break
                live_voice = self.settings.tts_voice
                live_speed = self.settings.tts_speed
            voice = (
                job["voice"]
                if isinstance(job["voice"], str) and job["voice"] in self._voices
                else live_voice
            )
            speed = (
                clamp_speed(job["speed"])
                if job["speed"] is not None
                else clamp_speed(live_speed)
            )
            job_volume = (
                clamp_volume(job["volume"]) if job["volume"] is not None else 1.0
            )
            logger.debug(
                "Speaking chunk (%d chars, voice %s, speed %.2f, job %s).",
                len(chunk),
                voice,
                speed,
                job.get("id"),
            )
            try:
                samples, sample_rate = self._create(chunk, voice, speed)
            except Exception as exc:
                logger.warning("Could not make audio: %s", exc)
                outcome = "error"
                break
            if first:
                self._mark_speaking(job["id"])
                first = False
            outcome = self._play(samples, sample_rate, job_volume, job)
            if outcome != "done":
                break
        self._mark_finished(job, outcome)

    # --------------------------------------------------------------- settings
    def settings_dict(self) -> dict:
        with self._lock:
            settings = self.settings
            return {
                "voice": settings.tts_voice,
                "speed": settings.tts_speed,
                "volume": settings.tts_volume,
                "overlay_scale": settings.overlay_scale,
                "overlay_show": settings.overlay_show,
                "work_status_show": settings.work_status_show,
            }

    def update_settings(
        self,
        *,
        voice: str | None = None,
        speed: float | None = None,
        volume: float | None = None,
        overlay_scale: float | None = None,
        overlay_show: bool | None = None,
        work_status_show: bool | None = None,
    ) -> dict:
        """Change live voice settings. Volume applies at once; speed next."""
        with self._lock:
            if isinstance(voice, str) and voice.strip():
                candidate = voice.strip()
                if not self._voices or candidate in self._voices:
                    self.settings.tts_voice = candidate
            if speed is not None:
                self.settings.tts_speed = clamp_speed(speed)
            if volume is not None:
                self.settings.tts_volume = clamp_volume(volume)
            if overlay_scale is not None:
                self.settings.overlay_scale = clamp_scale(overlay_scale)
            if overlay_show is not None:
                self.settings.overlay_show = bool(overlay_show)
            if work_status_show is not None:
                self.settings.work_status_show = bool(work_status_show)
        if self._save_settings is not None:
            try:
                self._save_settings(self.settings)
            except Exception:
                logger.exception("Could not save voice settings")
        return self.settings_dict()

    # ---------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        with self._lock:
            workers = [dict(worker) for worker in self._workers]
            history = [dict(entry) for entry in self._history]
            return {
                "bridge": "http://127.0.0.1:8767",
                "engine_http": "http://127.0.0.1:8768",
                "ready": self._engine_state == "ready",
                "engine_state": self._engine_state,
                "engine_detail": self._engine_detail,
                "providers": list(self._providers),
                "voices": list(self._voices),
                "working": bool(workers),
                "work_label": _workers_label(workers),
                "workers": workers,
                "now_playing": self._now_playing,
                "history": history,
                "history_version": self._history_version,
                "settings": self.settings_dict(),
            }
