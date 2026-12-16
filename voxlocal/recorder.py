"""Microphone recording. Keeps audio in memory and resamples for Whisper."""
from __future__ import annotations

import threading
import time
import wave
from dataclasses import dataclass

import numpy as np
import sounddevice as sd

TARGET_RATE = 16000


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
        self._chunks: list[np.ndarray] = []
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

    def _callback(self, indata, frames, time_info, status) -> None:
        if indata.size == 0:
            return
        samples = indata.mean(axis=1) if indata.ndim > 1 else indata[:, 0]
        with self._lock:
            self._chunks.append(samples.copy())
        rms = float(np.sqrt(np.mean(np.square(samples))))
        target = min(1.0, rms * 14.0)
        self.level = self.level * 0.65 + target * 0.35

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
            try:
                stream = sd.InputStream(
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    callback=self._callback,
                    blocksize=0,
                )
                stream.start()
            except Exception as exc:
                errors.append(str(exc))
                continue
            self._stream = stream
            self._rate = rate
            self._chunks = []
            self.level = 0.0
            self.started_at = time.monotonic()
            return

        raise RecorderError(
            "Could not open the microphone. Check Windows sound settings."
            + (f" ({errors[-1]})" if errors else "")
        )

    def stop(self) -> Recording:
        if self._stream is None:
            raise RecorderError("The microphone is not recording.")
        stream = self._stream
        self._stream = None
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass

        duration = self.elapsed
        with self._lock:
            chunks = self._chunks
            self._chunks = []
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

        duration = min(duration, audio.size / float(TARGET_RATE))
        return Recording(audio=audio, duration=duration, device=self.device_name, peak=peak)

    def cancel(self) -> None:
        stream, self._stream = self._stream, None
        self.started_at = 0.0
        self.level = 0.0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        with self._lock:
            self._chunks = []
