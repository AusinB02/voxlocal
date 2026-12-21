"""Voice mood from sound: loudness, pitch, pitch shape and speed.

VoxLocal reads the recording itself with numpy only. No model is downloaded,
and nothing leaves the PC. Each spoken line gets one tag: [neutral], [calm],
[happy], [sad], [angry] or [questioning].
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

SAMPLE_RATE = 16000
EMOTIONS = ("neutral", "calm", "happy", "sad", "angry", "questioning")

_FRAME = 0.040
_HOP = 0.010
_MIN_HZ = 65.0
_MAX_HZ = 420.0
_VOICING = 0.45


@dataclass(frozen=True)
class VoiceMood:
    """One emotion label for one spoken line."""

    label: str
    score: float
    features: dict[str, float] = field(default_factory=dict, compare=False)
    scores: dict[str, float] = field(default_factory=dict, compare=False)


def _mono(audio: Any) -> np.ndarray:
    x = np.asarray(audio, dtype=np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    return x.reshape(-1)


def _frames(x: np.ndarray, size: int, hop: int) -> np.ndarray:
    if x.size == 0:
        return np.zeros((0, size), dtype=np.float32)
    if x.size < size:
        x = np.pad(x, (0, size - x.size))
    return np.lib.stride_tricks.sliding_window_view(x, size)[::hop]


def _ramp(value: float, low: float, high: float) -> float:
    if not math.isfinite(value):
        return 0.0
    if high <= low:
        return 1.0 if value >= high else 0.0
    return float(min(1.0, max(0.0, (value - low) / (high - low))))


def speech_level_db(audio: Any, rate: int = SAMPLE_RATE) -> float | None:
    """Loudness of the speech parts in dBFS (full scale = 0 dB).

    Call this on the raw microphone audio, before any gain change, so a loud
    voice keeps a high value.
    """
    x = _mono(audio)
    if x.size == 0:
        return None
    size = max(1, int(rate * 0.025))
    hop = max(1, int(rate * 0.010))
    frames = _frames(x, size, hop)
    energy = np.mean(np.square(frames, dtype=np.float64), axis=1)
    db = 10.0 * np.log10(energy + 1e-12)
    top = float(np.percentile(db, 95))
    active = db[db > max(top - 35.0, -85.0)]
    if active.size == 0:
        return round(top, 1)
    mean_power = float(np.mean(np.power(10.0, active / 10.0)))
    return round(10.0 * math.log10(mean_power + 1e-12), 1)


def _features(
    x: np.ndarray, words: int, duration: float, loudness_db: float | None
) -> dict[str, float]:
    rate = SAMPLE_RATE
    size = int(rate * _FRAME)
    hop = int(rate * _HOP)
    frames = _frames(x, size, hop).astype(np.float32)
    if frames.shape[0] == 0:
        return {}

    nfft = 1 << int(math.ceil(math.log2(max(size * 2, 2))))
    window = np.hanning(size).astype(np.float32)
    spec = np.fft.rfft(frames * window, n=nfft, axis=1)
    power = spec * np.conj(spec)
    ac = np.fft.irfft(power, n=nfft, axis=1)[:, :size]
    ac = ac / (ac[:, :1] + 1e-9)

    energy = np.mean(np.square(frames, dtype=np.float64), axis=1)
    db = 10.0 * np.log10(energy + 1e-12)
    top = float(np.percentile(db, 98))
    floor = max(top - 32.0, -60.0)
    active = db > floor
    if not np.any(active):
        active = np.ones(db.shape, dtype=bool)

    rows = np.arange(ac.shape[0])
    lag_min = max(1, int(rate / _MAX_HZ))
    lag_max = min(size - 2, int(rate / _MIN_HZ))
    region = ac[:, lag_min : lag_max + 1]
    pmax = np.max(region, axis=1)
    # Pick the first strong peak, not a later one: this avoids half-pitch errors.
    strong = region >= (0.88 * pmax)[:, None]
    best = np.argmax(strong, axis=1)
    peak = region[rows, best]
    lag = best + lag_min
    left = ac[rows, np.clip(lag - 1, 0, size - 1)]
    mid = ac[rows, lag]
    right = ac[rows, np.clip(lag + 1, 0, size - 1)]
    denom = left - 2.0 * mid + right
    safe = np.abs(denom) > 1e-9
    shift = np.zeros_like(denom)
    shift[safe] = 0.5 * (left[safe] - right[safe]) / denom[safe]
    shift = np.clip(shift, -0.5, 0.5)
    voiced = active & (peak >= _VOICING)
    pitch = np.zeros(db.shape, dtype=np.float64)
    pitch[voiced] = rate / (lag[voiced] + shift[voiced])

    active_db = db[active]
    mean_power = float(np.mean(np.power(10.0, active_db / 10.0)))
    level = 10.0 * math.log10(mean_power + 1e-12)
    level_std = float(np.std(active_db))
    level_span = float(
        np.percentile(active_db, 95) - np.percentile(active_db, 15)
    )

    freqs = np.fft.rfftfreq(nfft, d=1.0 / rate)
    band = freqs <= 4000.0
    mag = np.abs(spec[active][:, band])
    mag_sum = float(np.sum(mag))
    bright = float(np.sum(mag * freqs[band])) / mag_sum if mag_sum > 0 else 0.0

    pitch_hz = 0.0
    pitch_std = 0.0
    pitch_range = 0.0
    voiced_ratio = float(np.mean(voiced[active]))
    end_slope = 0.0
    end_rise = 0.0

    idx = np.flatnonzero(voiced)
    if idx.size >= 3:
        semis = 12.0 * np.log2(pitch[idx])
        center = float(np.median(semis))
        pitch_hz = float(2.0 ** (center / 12.0))
        pitch_std = float(np.std(semis))
        pitch_range = float(
            np.percentile(semis, 90) - np.percentile(semis, 10)
        )
        times = (idx * hop + size / 2.0) / float(rate)
        last = float(times[-1])
        rel = semis - center
        # The end of a question goes up in the last 0.3 s. Use medians and
        # enough frames, so one noisy frame does not look like a question.
        late = rel[times >= last - 0.30]
        early = rel[(times >= last - 1.2) & (times <= last - 0.45)]
        if late.size >= 3 and early.size >= 3:
            end_rise = float(np.median(late) - np.median(early))
        tail = times >= last - 0.8
        tt = times[tail]
        ss = rel[tail]
        if tt.size >= 4 and (tt[-1] - tt[0]) >= 0.3:
            tt0 = tt - tt.mean()
            ss0 = ss - ss.mean()
            end_slope = float(
                np.sum(tt0 * ss0) / max(float(np.sum(tt0 * tt0)), 1e-9)
            )

    wps = float(words) / max(duration, 0.25) if words else 0.0
    return {
        "loudness_db": float(loudness_db)
        if loudness_db is not None
        else float("nan"),
        "level_db": level,
        "level_std_db": level_std,
        "level_span_db": level_span,
        "pitch_hz": pitch_hz,
        "pitch_std_st": pitch_std,
        "pitch_range_st": pitch_range,
        "voiced_ratio": voiced_ratio,
        "bright_hz": bright,
        "end_slope_st": end_slope,
        "end_rise_st": end_rise,
        "wps": wps,
        "duration": duration,
    }


def classify(
    features: dict[str, float],
    question: bool = False,
    clip_level_db: float | None = None,
    clip_pitch_hz: float | None = None,
) -> VoiceMood:
    """Pick one emotion label from the measured voice features.

    clip_level_db and clip_pitch_hz are the middle values of the whole
    recording, so one line can be compared with the speaker's own voice.
    """

    def get(key: str, default: float = 0.0) -> float:
        value = float(features.get(key, default))
        return value if math.isfinite(value) else default

    level = float(features.get("loudness_db", float("nan")))
    known = math.isfinite(level) and level > -60.0
    if known:
        loud = _ramp(level, -21.0, -9.0)
        very_loud = _ramp(level, -11.0, -5.0)
        soft = 1.0 - _ramp(level, -35.0, -25.0)
    else:
        loud = 0.0
        very_loud = 0.0
        soft = 0.0

    hot = 0.0
    if known and clip_level_db is not None and math.isfinite(clip_level_db):
        hot = _ramp(level - clip_level_db, 2.5, 7.0)

    pitch_hz = get("pitch_hz")
    pitch_shift = 0.0
    if pitch_hz > 0 and clip_pitch_hz and clip_pitch_hz > 0:
        pitch_shift = 12.0 * math.log2(pitch_hz / clip_pitch_hz)
    pitched_up = _ramp(pitch_shift, 0.8, 3.0)
    pitched_down = _ramp(-pitch_shift, 0.8, 3.0)

    energy_var = _ramp(get("level_std_db"), 6.2, 10.5)
    pitch_var = _ramp(get("pitch_std_st"), 3.6, 6.0)
    pitch_flat = 1.0 - _ramp(get("pitch_std_st"), 1.4, 3.2)
    pitch_wide = _ramp(get("pitch_range_st"), 7.5, 12.0)
    wps = get("wps")
    fast = _ramp(wps, 3.4, 4.8) if wps > 0 else 0.0
    slow = 1.0 - _ramp(wps, 1.4, 2.4) if wps > 0 else 0.0
    bright = _ramp(get("bright_hz"), 1000.0, 2000.0)
    rise = 0.55 * _ramp(get("end_rise_st"), 2.0, 4.0) + 0.45 * _ramp(
        get("end_slope_st"), 4.0, 9.0
    )
    falling = 1.0 - _ramp(get("end_rise_st"), -1.8, -0.2)

    scores = {
        "angry": (
            1.05 * loud
            + 0.50 * hot
            + 0.65 * energy_var
            + 0.40 * pitch_var
            + 0.20 * fast
            + 0.30 * very_loud
            - 0.55 * soft
        ),
        "happy": (
            0.40 * pitch_var
            + 0.40 * pitch_wide
            + 0.30 * bright
            + 0.50 * fast
            + 0.45 * pitched_up
            + 0.15 * loud
            - 0.65 * very_loud
            - 0.80 * soft
        ),
        "sad": (
            0.35 * soft
            + 0.65 * slow
            + 0.30 * pitch_flat
            + 0.25 * falling
            + 0.15 * pitched_down
            + 0.10 * (1.0 - bright)
            - 0.60 * loud
            - 0.35 * fast
        ),
        "calm": (
            0.55 * soft
            + 0.25 * (1.0 - energy_var)
            + 0.25 * (1.0 - pitch_var)
            + 0.10 * (1.0 - fast)
            - 0.30 * rise
            - 0.55 * loud
            - 0.30 * hot
        ),
        "questioning": 1.0 * rise + (0.95 if question else 0.0),
        "neutral": 0.70,
    }
    label = max(EMOTIONS, key=lambda name: (scores[name], name == "neutral"))
    return VoiceMood(
        label,
        round(float(scores[label]), 3),
        features,
        {name: round(float(value), 3) for name, value in scores.items()},
    )


def _measure(
    audio: Any,
    start: float,
    end: float,
    *,
    text: str = "",
    words: int = 0,
    level_offset_db: float = 0.0,
) -> tuple[dict[str, float], bool]:
    x = _mono(audio)
    rate = SAMPLE_RATE
    total = x.size / float(rate)
    a = min(max(0.0, float(start)), total)
    b = min(max(a + 0.04, float(end)), total)
    if b - a < 0.12:
        mid = (a + b) / 2.0
        a = max(0.0, mid - 0.15)
        b = min(total, mid + 0.15)
    i0 = max(0, int(round(a * rate)))
    i1 = min(x.size, int(round(b * rate)))
    chunk = x[i0:i1]
    question = "?" in text.rstrip()[-2:]
    if chunk.size < int(rate * 0.04):
        return {}, question
    if float(np.max(np.abs(chunk))) < 1e-4:
        return {}, question
    level = speech_level_db(chunk)
    loudness_db = None if level is None else level + level_offset_db
    if loudness_db is not None and loudness_db < -60.0:
        return {}, question
    return _features(chunk, int(words), max(b - a, 0.05), loudness_db), question


def analyze_sentence(
    audio: Any,
    start: float,
    end: float,
    *,
    text: str = "",
    words: int = 0,
    level_offset_db: float = 0.0,
    clip_level_db: float | None = None,
    clip_pitch_hz: float | None = None,
) -> VoiceMood:
    """Measure one spoken line of the recording.

    level_offset_db turns the level of this audio back into the raw
    microphone level. Use 0 when the audio has no gain change.
    """
    features, question = _measure(
        audio,
        start,
        end,
        text=text,
        words=words,
        level_offset_db=level_offset_db,
    )
    if not features:
        return VoiceMood("neutral", 0.70)
    return classify(features, question, clip_level_db, clip_pitch_hz)


def _median(values: list[float]) -> float | None:
    good = [value for value in values if math.isfinite(value)]
    if not good:
        return None
    return float(np.median(good))


def annotate(
    sentences: Sequence[Any], audio: Any, level_offset_db: float = 0.0
) -> tuple[str, list[VoiceMood]]:
    """Tag each sentence and return the tagged text plus one mood per line.

    Each sentence needs .text, .start, .end and .words (word count).
    """
    lines: list[tuple[str, dict[str, float], bool]] = []
    for sentence in sentences:
        text = str(getattr(sentence, "text", "")).strip()
        if not text:
            continue
        features, question = _measure(
            audio,
            float(getattr(sentence, "start", 0.0) or 0.0),
            float(getattr(sentence, "end", 0.0) or 0.0),
            text=text,
            words=int(getattr(sentence, "words", 0) or 0),
            level_offset_db=level_offset_db,
        )
        lines.append((text, features, question))
    clip_level = _median(
        [features.get("loudness_db", float("nan")) for _, features, _ in lines]
    )
    clip_pitch = _median(
        [
            features.get("pitch_hz", 0.0)
            for _, features, _ in lines
            if features.get("pitch_hz", 0.0) > 0
        ]
    )
    moods: list[VoiceMood] = []
    tagged: list[str] = []
    for text, features, question in lines:
        if features:
            mood = classify(features, question, clip_level, clip_pitch)
        else:
            mood = VoiceMood("neutral", 0.70)
        tagged.append(f"[{mood.label}] {text}")
        moods.append(mood)
    return "\n".join(tagged), moods


def describe(mood: VoiceMood) -> str:
    """One log line with the label, the measurements and all scores."""
    f = mood.features

    def show(key: str, fmt: str) -> str:
        return format(f.get(key, float("nan")), fmt)

    scores = " ".join(
        f"{name} {mood.scores.get(name, 0.0):.2f}" for name in EMOTIONS
    )
    return (
        f"{mood.label} {mood.score:.2f} | "
        f"level {show('loudness_db', '.1f')} std {show('level_std_db', '.1f')} "
        f"span {show('level_span_db', '.1f')} f0 {show('pitch_hz', '.0f')} "
        f"pstd {show('pitch_std_st', '.1f')} prange {show('pitch_range_st', '.1f')} "
        f"rise {show('end_rise_st', '+.2f')} slope {show('end_slope_st', '+.1f')} "
        f"bright {show('bright_hz', '.0f')} wps {show('wps', '.1f')} "
        f"voiced {show('voiced_ratio', '.2f')} | {scores}"
    )
