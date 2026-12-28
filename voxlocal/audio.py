"""One gate for every PortAudio (sounddevice) stream.

PortAudio's stream functions are not thread-safe: closing or aborting a
stream while another thread is still writing to or reading from it can
crash the whole process inside the audio library. PortAudio also must not
be shut down while a stream is open. Every module that opens, closes or
refreshes audio streams holds this lock and notes the stream here, so the
log shows exactly which streams were open when something went wrong.
"""
from __future__ import annotations

import logging
import threading
import weakref

logger = logging.getLogger(__name__)

# Re-entrant, so code that holds the gate can call helpers that also take it.
PORTAUDIO_LOCK = threading.RLock()

_open: dict[int, str] = {}
_closing: "weakref.WeakSet" = weakref.WeakSet()


def stream_id(stream) -> str:
    return f"0x{id(stream):x}" if stream is not None else "none"


def describe_open() -> str:
    """Short text of the streams that are open now, for logs."""
    with PORTAUDIO_LOCK:
        if not _open:
            return ""
        counts: dict[str, int] = {}
        for kind in _open.values():
            counts[kind] = counts.get(kind, 0) + 1
        return ", ".join(f"{kind} x{count}" for kind, count in sorted(counts.items()))


def note_open(kind: str, stream) -> None:
    """Remember a started stream so a device refresh can leave it alone."""
    with PORTAUDIO_LOCK:
        _open[id(stream)] = kind
        logger.debug(
            "Audio stream open: %s %s | open now: %s",
            kind,
            stream_id(stream),
            describe_open() or "none",
        )


def note_closed(kind: str, stream) -> None:
    with PORTAUDIO_LOCK:
        _open.pop(id(stream), None)
        logger.debug(
            "Audio stream closed: %s %s | open now: %s",
            kind,
            stream_id(stream),
            describe_open() or "none",
        )


def close_stream(kind: str, stream) -> bool:
    """Stop and close a stream, at most once, under the audio gate.

    Returns True when this call did the closing. A second call for the same
    stream (for example from another thread) does nothing.
    """
    if stream is None:
        return False
    with PORTAUDIO_LOCK:
        try:
            if stream in _closing:
                logger.debug(
                    "Audio stream %s %s is already closed or closing.",
                    kind,
                    stream_id(stream),
                )
                return False
            _closing.add(stream)
        except TypeError:
            pass  # not weak-referenceable; close it anyway
        try:
            stream.stop()
        except Exception as exc:
            logger.debug(
                "Could not stop %s stream %s: %s", kind, stream_id(stream), exc
            )
        try:
            stream.close()
        except Exception as exc:
            logger.debug(
                "Could not close %s stream %s: %s", kind, stream_id(stream), exc
            )
        note_closed(kind, stream)
    return True
