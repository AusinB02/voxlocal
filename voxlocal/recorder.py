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
# A Bluetooth headset switches to hands-free mode when the microphone opens.
# On Windows that switch can be slow, and a stream opened before the link is
# ready can deliver only a third of the audio. Check that audio really flows
# at a normal speed; if not, open the stream again now that the link is up.
CHECK_AUDIO_SECONDS = 0.4
CHECK_MAX_SECONDS = 0.65
FIRST_AUDIO_TIMEOUT = 4.0
OPEN_ATTEMPTS = 3
# While recording, reopen the stream if audio falls this far behind.
MONITOR_WINDOW_SECONDS = 2.5
MONITOR_MIN_RATE = 0.7
MONITOR_MAX_REOPENS = 4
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


def _device_key(name: str) -> str:
    return " ".join(str(name).lower().split())


@dataclass
class Recording:
    audio: np.ndarray
    duration: float
    device: str
    peak: float


class Recorder:
    def __init__(self) -> None:
        self._stream: sd.InputStream | None = None
        self._sink: list[np.ndarray] | None = None
        self._state: dict | None = None
        self._channels = 1
        self._rate = TARGET_RATE
        self._device_index: int | None = None
        self._lock = threading.Lock()
        self._session = 0
        self._wall_start = 0.0
        self.level = 0.0
        self.started_at = 0.0
        self.device_name = ""

    @property
    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        return max(0.0, time.monotonic() - self.started_at)

    def _make_callback(self, sink: list[np.ndarray], state: dict):
        """Each stream writes to its own state, so late audio never mixes in."""
        warned: set[str] = set()
        check_frames = state["check_frames"]

        def callback(indata, frames, time_info, status) -> None:
            if status and str(status) not in warned:
                warned.add(str(status))
                logger.warning("Microphone reported: %s", status)
            if indata.size == 0:
                return
            samples = indata.mean(axis=1) if indata.ndim > 1 else indata[:, 0]
            now = time.monotonic()
            with self._lock:
                sink.append(samples.copy())
                state["frames"] += frames
                if state["first"] is None:
                    state["first"] = now
                ready = state["ready"]
                if ready is not None and state["frames"] >= check_frames:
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

    def _device_label(self, device) -> str:
        try:
            info = (
                sd.query_devices(device)
                if device is not None
                else sd.query_devices(kind="input")
            )
            api = sd.query_hostapis(info["hostapi"])["name"]
            return f"{api}: {info['name']}"
        except Exception:
            return "microphone"

    def _resolve_input(self) -> list[tuple[int | None, int, str]]:
        """Return the input devices to try, best first.

        Prefer the Windows WASAPI copy of the default microphone. That is the
        path browsers and AI apps use. MME streams on AirPods can start fine
        and then stop sending audio after a few seconds.
        """
        try:
            default = sd.query_devices(kind="input")
        except Exception as exc:
            raise RecorderError(f"No microphone found. {exc}") from exc
        default_rate = int(round(float(default["default_samplerate"]))) or 48000
        default_name = str(default["name"])
        candidates: list[tuple[int | None, int, str]] = []
        key = _device_key(default_name)
        try:
            hostapis = list(sd.query_hostapis())
        except Exception:
            hostapis = []
        for api in hostapis:
            if "WASAPI" not in str(api.get("name", "")):
                continue
            indices = list(api.get("devices") or [])
            preferred = api.get("default_input_device", -1)
            ordered = ([preferred] if preferred in indices else []) + [
                index for index in indices if index != preferred
            ]
            for index in ordered:
                try:
                    info = sd.query_devices(index)
                except Exception:
                    continue
                if info.get("max_input_channels", 0) <= 0:
                    continue
                if _device_key(str(info["name"])) != key:
                    continue
                rate = int(round(float(info["default_samplerate"]))) or default_rate
                candidates.append((int(index), rate, str(info["name"])))
                break
            break
        candidates.append((None, default_rate, default_name))
        return candidates

    def _open_verified(
        self,
        device: int | None,
        rate: int,
        channels: int,
        before: list[np.ndarray] | None = None,
    ) -> tuple[sd.InputStream, dict, list[np.ndarray]]:
        """Open the mic and make sure audio arrives at a normal pace.

        If the first stream is slow (a Bluetooth headset that has not finished
        switching to its microphone yet), close it and open a new one. Each
        try has its own buffer, so audio from a rejected stream is dropped.
        """
        check_frames = max(1, int(rate * CHECK_AUDIO_SECONDS))
        label = self._device_label(device)
        for attempt in range(1, OPEN_ATTEMPTS + 1):
            sink = list(before) if before else []
            state = {
                "frames": 0,
                "first": None,
                "ready": threading.Event(),
                "check_frames": check_frames,
            }
            stream = None
            try:
                stream = sd.InputStream(
                    device=device,
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    callback=self._make_callback(sink, state),
                    blocksize=0,
                )
                stream.start()
            except Exception as exc:
                if stream is not None:
                    self._close_in_background(stream)
                raise RecorderError(str(exc)) from exc
            started = time.monotonic()
            ready = state["ready"].wait(FIRST_AUDIO_TIMEOUT + CHECK_MAX_SECONDS)
            if not ready:
                self._close_in_background(stream)
                raise RecorderError("The microphone did not start.")
            flow = time.monotonic() - state["first"]
            first_delay = state["first"] - started
            share = int(round(100.0 * CHECK_AUDIO_SECONDS / max(flow, 0.001)))
            if flow <= CHECK_MAX_SECONDS or attempt == OPEN_ATTEMPTS:
                logger.info(
                    "Microphone open %d [%s, %d Hz]: first audio %.2fs after start, %d%% real time.",
                    attempt,
                    label,
                    rate,
                    first_delay,
                    min(share, 100),
                )
                return stream, state, sink
            self._close_in_background(stream)
            logger.warning(
                "Microphone open %d [%s, %d Hz]: first audio %.2fs after start, only %d%% real time. Reopening.",
                attempt,
                label,
                rate,
                first_delay,
                share,
            )
        raise RecorderError("The microphone did not start.")

    def start(self) -> None:
        self.cancel()
        errors: list[str] = []

        for device, rate, name in self._resolve_input():
            for channels in (1, 2):
                try:
                    sd.check_input_settings(
                        device=device,
                        samplerate=rate,
                        channels=channels,
                        dtype="float32",
                    )
                except Exception as exc:
                    errors.append(str(exc))
                    continue
                try:
                    stream, state, sink = self._open_verified(device, rate, channels)
                except RecorderError as exc:
                    errors.append(str(exc))
                    continue
                with self._lock:
                    buffered = sum(chunk.size for chunk in sink)
                    self._sink = sink
                    self._state = state
                    self._stream = stream
                    self._channels = channels
                    self._rate = rate
                    self._device_index = device
                    self.level = 0.0
                    self._session += 1
                    session = self._session
                self.device_name = name
                now = time.monotonic()
                # The audio already in the buffer counts as recording time.
                self.started_at = now - buffered / float(rate)
                self._wall_start = now
                threading.Thread(
                    target=self._monitor,
                    args=(session,),
                    daemon=True,
                    name="VoxLocal-MicMonitor",
                ).start()
                return

        raise RecorderError(
            "Could not open the microphone. Check Windows sound settings."
            + (f" ({errors[0]})" if errors else "")
        )

    def _monitor(self, session: int) -> None:
        """Reopen the microphone if audio stops flowing at the normal pace."""
        with self._lock:
            state = self._state
            frames_base = state["frames"] if state else 0
        t_base = time.monotonic()
        reopens = 0
        while True:
            time.sleep(0.4)
            now = time.monotonic()
            with self._lock:
                if session != self._session or self._stream is None:
                    return
                state = self._state
                rate = self._rate
                frames = state["frames"] if state else 0
            elapsed = now - t_base
            if elapsed < MONITOR_WINDOW_SECONDS:
                continue
            got = (frames - frames_base) / float(rate)
            if got >= elapsed * MONITOR_MIN_RATE:
                t_base, frames_base = now, frames
                continue
            if reopens >= MONITOR_MAX_REOPENS:
                logger.warning("Microphone audio stays slow. Stopping recovery.")
                return
            reopens += 1
            logger.warning(
                "Microphone audio stalled: %.1fs in %.1fs. Reopening.",
                got,
                elapsed,
            )
            self._reopen(session)
            with self._lock:
                state = self._state
                frames_base = state["frames"] if state else 0
            t_base = time.monotonic()

    def _reopen(self, session: int) -> None:
        with self._lock:
            if session != self._session or self._sink is None:
                return
            before = list(self._sink)
            rate = self._rate
            channels = self._channels
            device = self._device_index
        try:
            stream, state, sink = self._open_verified(device, rate, channels, before)
        except Exception as exc:
            logger.warning("Could not reopen the microphone: %s", exc)
            return
        with self._lock:
            if session != self._session or self._stream is None:
                old = None
                stale = stream
            else:
                old = self._stream
                stale = None
                self._stream = stream
                self._state = state
                self._sink = sink
        if old is not None:
            self._close_in_background(old)
        if stale is not None:
            self._close_in_background(stale)

    def stop(self) -> Recording:
        with self._lock:
            stream, self._stream = self._stream, None
            sink, self._sink = self._sink, None
            self._state = None
            self._session += 1
        if stream is None or sink is None:
            raise RecorderError("The microphone is not recording.")
        wall = time.monotonic() - self._wall_start if self._wall_start else 0.0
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
        if wall >= 3.0 and duration < wall * 0.85:
            logger.warning(
                "Only %.1fs of audio in %.1fs of recording.", duration, wall
            )
        return Recording(audio=audio, duration=duration, device=self.device_name, peak=peak)

    def cancel(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            self._sink = None
            self._state = None
            self._session += 1
        self.started_at = 0.0
        self.level = 0.0
        if stream is not None:
            self._close_in_background(stream).wait(STOP_DRAIN_SECONDS)
