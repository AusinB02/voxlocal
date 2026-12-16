"""Local speech-to-text with faster-whisper."""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

INITIAL_PROMPT = (
    "FreeBuff, Antigravity, VoxLocal, VoicePaste, Codebuff, Cursor, Claude, ChatGPT."
)

FIX_NAMES = (
    (re.compile(r"\bfree\s?buff\b", re.IGNORECASE), "FreeBuff"),
    (re.compile(r"\banti\s?gravity\b", re.IGNORECASE), "Antigravity"),
    (re.compile(r"\bvox\s?local\b", re.IGNORECASE), "VoxLocal"),
    (re.compile(r"\bvoice\s?paste\b", re.IGNORECASE), "VoicePaste"),
    (re.compile(r"\bcode\s?buff\b", re.IGNORECASE), "Codebuff"),
)


class TranscriptionError(RuntimeError):
    pass


def normalize_transcript(text: str) -> str:
    """Make chat-ready text: one line, clean spacing, right app names."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = re.sub(r"\s+([,.!?;:])", r"\1", cleaned)
    for pattern, replacement in FIX_NAMES:
        cleaned = pattern.sub(replacement, cleaned)
    if cleaned and cleaned[0].isalpha():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


class Transcriber:
    """Loads Whisper once, in the background, and transcribes on demand."""

    def __init__(self, model_name: str, download_root: str) -> None:
        self.model_name = model_name
        self.download_root = download_root
        self._model = None
        self._error: str | None = None
        self._state = "idle"
        self._detail = ""
        self._condition = threading.Condition()
        self._started = False

    @property
    def state(self) -> str:
        with self._condition:
            return self._state

    @property
    def detail(self) -> str:
        with self._condition:
            return self._detail

    def _set_state(self, state: str, detail: str = "") -> None:
        with self._condition:
            self._state = state
            self._detail = detail
            self._condition.notify_all()

    def start(self) -> None:
        with self._condition:
            if self._started:
                return
            self._started = True
        threading.Thread(target=self._load, daemon=True, name="VoxLocal-Whisper").start()

    def _load(self) -> None:
        cached = any(Path(self.download_root).glob("models--*faster-whisper*"))
        self._set_state(
            "loading",
            "Getting the speech model ready..."
            if cached
            else "Downloading the speech model (first run)...",
        )
        try:
            from faster_whisper import WhisperModel

            logger.info("Loading Whisper model %s", self.model_name)
            model = WhisperModel(
                self.model_name,
                device="cpu",
                compute_type="int8",
                download_root=self.download_root,
            )
            with self._condition:
                self._model = model
                self._state = "ready"
                self._detail = self.model_name
                self._condition.notify_all()
            logger.info("Whisper model ready")
        except Exception as exc:
            logger.exception("Whisper model failed")
            with self._condition:
                self._error = str(exc)
                self._state = "error"
                self._detail = str(exc)
                self._condition.notify_all()

    def wait_ready(self, timeout: float = 600.0):
        with self._condition:
            if not self._condition.wait_for(
                lambda: self._model is not None or self._error is not None, timeout
            ):
                raise TranscriptionError("The speech model is still loading. Try again.")
            if self._model is None:
                raise TranscriptionError(
                    "The speech model did not load. Check your internet and restart."
                )
            return self._model

    def transcribe(self, audio: np.ndarray) -> str:
        model = self.wait_ready()
        try:
            segments, _info = model.transcribe(
                audio,
                language="en",
                beam_size=1,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 350},
                condition_on_previous_text=False,
                without_timestamps=True,
                initial_prompt=INITIAL_PROMPT,
            )
            text = " ".join(segment.text.strip() for segment in segments)
        except Exception as exc:
            logger.exception("Transcription failed")
            raise TranscriptionError(f"Transcription failed: {exc}") from exc
        return normalize_transcript(text)
