"""Local speech-to-text with faster-whisper."""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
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

END_MARKS = ".!?…"
CLOSERS = "\"')]}”’"


class TranscriptionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Sentence:
    """One spoken line with its time range in the recording."""

    text: str
    start: float
    end: float
    words: int = 0


@dataclass(frozen=True)
class Transcript:
    """The full text and its spoken lines, one per sentence."""

    text: str
    sentences: tuple[Sentence, ...] = ()


def normalize_transcript(text: str) -> str:
    """Make chat-ready text: one line, clean spacing, right app names."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = re.sub(r"\s+([,.!?;:])", r"\1", cleaned)
    for pattern, replacement in FIX_NAMES:
        cleaned = pattern.sub(replacement, cleaned)
    if cleaned and cleaned[0].isalpha():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _ends_sentence(word: str) -> bool:
    stripped = word.rstrip().rstrip(CLOSERS)
    return bool(stripped) and stripped[-1] in END_MARKS


def _sentences_from_segments(segments) -> list[Sentence]:
    """Group Whisper words into sentences and keep their time ranges."""
    sentences: list[Sentence] = []
    pending: list = []

    def flush() -> None:
        nonlocal pending
        if not pending:
            return
        text = normalize_transcript(" ".join(str(w.word) for w in pending))
        if text and any(ch.isalnum() for ch in text):
            start = float(pending[0].start or 0.0)
            end = float(pending[-1].end or start)
            sentences.append(
                Sentence(text, max(0.0, start), max(start, end), len(pending))
            )
        pending = []

    for segment in segments:
        words = list(getattr(segment, "words", None) or [])
        if not words:
            flush()
            text = normalize_transcript(getattr(segment, "text", "") or "")
            if text and any(ch.isalnum() for ch in text):
                start = float(getattr(segment, "start", 0.0) or 0.0)
                end = float(getattr(segment, "end", start) or start)
                sentences.append(
                    Sentence(
                        text,
                        max(0.0, start),
                        max(start, end),
                        max(1, len(text.split())),
                    )
                )
            continue
        for word in words:
            token = str(getattr(word, "word", "") or "")
            if not token.strip():
                continue
            # A long pause is also a line break, even without punctuation.
            if pending:
                gap = float(getattr(word, "start", 0.0) or 0.0) - float(
                    getattr(pending[-1], "end", 0.0) or 0.0
                )
                if gap >= 0.7:
                    flush()
            pending.append(word)
            if _ends_sentence(token):
                flush()
    flush()
    return sentences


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

    def transcribe(self, audio: np.ndarray) -> Transcript:
        model = self.wait_ready()
        try:
            segments, _info = model.transcribe(
                audio,
                language="en",
                beam_size=1,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 350},
                condition_on_previous_text=False,
                word_timestamps=True,
                initial_prompt=INITIAL_PROMPT,
            )
            sentences = _sentences_from_segments(list(segments))
        except Exception as exc:
            logger.exception("Transcription failed")
            raise TranscriptionError(f"Transcription failed: {exc}") from exc
        if not sentences:
            return Transcript("", ())
        text = " ".join(sentence.text for sentence in sentences)
        return Transcript(text, tuple(sentences))
