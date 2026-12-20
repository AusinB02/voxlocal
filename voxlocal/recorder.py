"""Microphone recording. Keeps audio in memory and resamples for Whisper."""
from __future__ import annotations

import logging
import threading
import time
import wave
from dataclasses import dataclass

import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)

TARGET_RATE = 16000
# A Bluetooth headset can take a second or more to start sending sound after
# the stream opens. Wait until this much audio is safely in before listening
# starts, so the first words are not lost.
START_PRIME_SECONDS = 0.4
START_TIMEOUT_SECONDS = 3.0
# PortAudio can take a long time to stop a Bluetooth headset. Give the last
# buffered words this long to arrive, then let the device close in the
# background so the app stays responsive.
STOP_DRAIN_SECONDS = 0.6


def _close_stream(stream) -> None:
    try:
        stream.stop()
        stream.close()
    except Exception:
        pass


def read_wav(path: str) -> tuple[np.ndarray, float]:
    """Read a 16-bit PCM WAV file as mono float audio for Whisper."""
    with wave.open(path, "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    if width != 2:
        raise ValueError("Expected 16-bit audio.")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != TARGET_RATE and samples.size:
        seconds = samples.size / float(rate)
        target_count = max(1, int(round(seconds * TARGET_RATE)))
        source_positions = np.arange(samples.size) / float(rate)
        target_positions = np.arange(target_count) / float(TARGET_RATE)
        samples = np.interp(target_positions, source_positions, samples).astype(np.float32)
    return samples, samples.size / float(TARGET_RATE)


class RecorderError(RuntimeError):
    pass


@dataclass
class Recording:
    audio: np.ndarray
    duration: float
    device: str
    peak: float


class Recorder:
    def __init__(self) -> None:
        self._stream: sd.InputStream | None = None
        self._sink: list[np.ndarray] = []
        self._rate = TARGET_RATE
        self._lock = threading.Lock()
        self.level = 0.0
        self.started_at = 0.0
        self.device_name = ""

    @property
    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        return max(0.0, time.monotonic() - self.started_at)

    def _make_callback(
        self,
        sink: list[np.ndarray],
        ready: threading.Event | None = None,
        prime_frames: int = 0,
    ):
        """Each stream writes to its own list, so late audio never mixes in."""
        warned: set[str] = set()
        received = 0

        def callback(indata, frames, time_info, status) -> None:
            nonlocal received
            if status and str(status) not in warned:
                warned.add(str(status))
                logger.warning("Microphone reported: %s", status)
            if indata.size == 0:
                return
            samples = indata.mean(axis=1) if indata.ndim > 1 else indata[:, 0]
            with self._lock:
                sink.append(samples.copy())
            received += frames
            if ready is not None and received >= prime_frames:
                ready.set()
            rms = float(np.sqrt(np.mean(np.square(samples))))
            target = min(1.0, rms * 14.0)
            self.level = self.level * 0.65 + target * 0.35

        return callback

    def _close_in_background(self, stream) -> threading.Event:
        """Close a stream on a worker thread and return its done event."""
        closed = threading.Event()

        def close_stream() -> None:
            _close_stream(stream)
            closed.set()

        threading.Thread(
            target=close_stream, daemon=True, name="VoxLocal-MicClose"
        ).start()
        return closed

    def start(self) -> None:
        self.cancel()
        try:
            device = sd.query_devices(kind="input")
        except Exception as exc:
            raise RecorderError(f"No microphone found. {exc}") from exc
        rate = int(round(float(device["default_samplerate"]))) or 48000
        self.device_name = str(device["name"])
        errors: list[str] = []

        for channels in (1, 2):
            try:
                sd.check_input_settings(
                    device=None, samplerate=rate, channels=channels, dtype="float32"
                )
            except Exception as exc:
                errors.append(str(exc))
                continue
            sink: list[np.ndarray] = []
            ready = threading.Event()
            prime_frames = max(1, int(rate * START_PRIME_SECONDS))
            stream = None
            try:
                stream = sd.InputStream(
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    callback=self._make_callback(sink, ready, prime_frames),
                    blocksize=0,
                )
                stream.start()
                if not ready.wait(START_TIMEOUT_SECONDS):
                    raise RecorderError("The microphone did not start.")
            except Exception as exc:
                if stream is not None:
                    self._close_in_background(stream)
                errors.append(str(exc))
                continue
            with self._lock:
                self._sink = sink
                buffered = sum(chunk.size for chunk in sink)
            self._stream = stream
            self._rate = rate
            self.level = 0.0
            # The audio already in the buffer counts as recording time.
            self.started_at = time.monotonic() - buffered / float(rate)
            return

        raise RecorderError(
            "Could not open the microphone. Check Windows sound settings."
            + (f" ({errors[-1]})" if errors else "")
        )

    def stop(self) -> Recording:
        stream, self._stream = self._stream, None
        if stream is None:
            raise RecorderError("The microphone is not recording.")
        with self._lock:
            sink, self._sink = self._sink, []
        self.started_at = 0.0
        self.level = 0.0

        closed = self._close_in_background(stream)
        wait_started = time.monotonic()
        if not closed.wait(STOP_DRAIN_SECONDS):
            logger.warning(
                "The microphone is slow to close. Using the audio I have."
            )
        elif time.monotonic() - wait_started > 0.3:
            logger.info(
                "Microphone took %.1fs to close", time.monotonic() - wait_started
            )

        with self._lock:
            chunks = list(sink)
        if not chunks:
            raise RecorderError("I did not get any audio.")
        audio = np.concatenate(chunks).astype(np.float32, copy=False)
        if audio.size == 0:
            raise RecorderError("I did not get any audio.")

        peak = float(np.max(np.abs(audio)))
        if 0.0 < peak < 0.5:
            audio = audio * (0.7 / peak)
            peak = 0.7

        if self._rate != TARGET_RATE and audio.size:
            seconds = audio.size / float(self._rate)
            target_count = max(1, int(round(seconds * TARGET_RATE)))
            source_positions = np.arange(audio.size) / float(self._rate)
            target_positions = np.arange(target_count) / float(TARGET_RATE)
            audio = np.interp(target_positions, source_positions, audio).astype(np.float32)

        duration = audio.size / float(TARGET_RATE)
        return Recording(audio=audio, duration=duration, device=self.device_name, peak=peak)

    def cancel(self) -> None:
        stream, self._stream = self._stream, None
        with self._lock:
            self._sink = []
        self.started_at = 0.0
        self.level = 0.0
        if stream is not None:
            self._close_in_background(stream).wait(STOP_DRAIN_SECONDS)
