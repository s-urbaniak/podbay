"""Ship ambience for the phone's 24 kHz mono stream."""

from functools import lru_cache
from pathlib import Path

import numpy as np

from . import config
from .voice import RATE

HUM_SECONDS = 24
FADE = RATE // 5


def _console(x, rng):
    """Short voltage sweeps, heard across the cabin through a small transducer."""
    # A few early reflections and a diffuse, dark tail shared by all the pulses.
    t = np.arange(int(0.55 * RATE)) / RATE
    room = rng.standard_normal(t.size) * np.exp(-13 * t)
    room[t < 0.023] = 0
    room = np.convolve(room, np.ones(6) / 6, mode="same") * 0.023
    for delay, gain in ((0, 1), (0.011, -0.22), (0.019, 0.16), (0.047, 0.1)):
        room[int(delay * RATE)] += gain

    # Start, carrier Hz, gate in ms, initial pitch offset in Hz, level.
    for start, hz, ms, bend, gain in (
        (0.62, 537, 73, 56, 0.26),
        (5.18, 728, 26, -58, 0.14),
        (5.284, 696, 42, 44, 0.17),
        (10.73, 468, 89, 42, 0.21),
        (17.08, 627, 45, -53, 0.18),
        (20.91, 564, 58, 76, 0.20),
    ):
        u = np.arange(int((ms / 1000 + 0.08) * RATE)) / RATE
        release = np.maximum(u - ms / 1000, 0)
        freq = hz + bend * np.exp(-u / 0.017) - 1400 * release
        phase = np.cumsum(freq) * (2 * np.pi / RATE)
        env = (1 - np.exp(-u / 0.004)) * np.exp(-release / 0.012)
        pulse = np.sin(phase) + 0.08 * np.sin(2.03 * phase)
        pulse *= 1 + 0.24 * np.sin(2 * np.pi * 68 * u)
        pulse += 0.16 * rng.standard_normal(u.size) * np.exp(-u / 0.006)
        wet = np.convolve(pulse * env, room)
        i = round(start * RATE)
        x[i:i + wet.size] += 0.6 * gain * wet


@lru_cache(maxsize=1)
def _synth() -> np.ndarray:
    """A steady engine drone. Integer turns per loop keep every partial periodic."""
    n = RATE * HUM_SECONDS
    angle = np.arange(n) * (2 * np.pi / n)
    rng = np.random.default_rng(2001)

    # A slow drive shaft and a faster rotor just off a 3:2 gear ratio. The
    # harmonics above 200 Hz imply the low fundamentals on a phone speaker.
    x = np.zeros(n)
    for turns, partials in (
        (996, (0.74, 0.53, 0.18, 0.36, 0.31, 0.14, 0.18, 0.10, 0.053, 0.04)),
        (1499, (0.36, 0.20, 0.24, 0.22, 0.13, 0.053, 0.031)),
    ):
        # Vary shaft speed slightly up to 12 Hz while keeping the level steady.
        jitter = np.zeros(n // 2 + 1, complex)
        jitter[1:12 * HUM_SECONDS] = np.exp(2j * np.pi * rng.random(12 * HUM_SECONDS - 1))
        wobble = np.fft.irfft(jitter, n)
        phase = turns * angle + 0.21 * np.sin(4 * angle + rng.uniform(0, 2 * np.pi))
        phase += 0.085 * wobble / wobble.std()
        phase += 0.061 * np.sin(154 * angle) + 0.024 * np.sin(279 * angle)
        for k, amp in enumerate(partials, 1):
            x += amp * np.sin(k * phase + rng.uniform(0, 2 * np.pi))

    # A distant turbine whose pitch drifts independently of the drive.
    turbine = 5971 * angle + 1.4 * np.sin(3 * angle) + 0.34 * np.sin(17 * angle)
    x += 0.12 * np.sin(turbine) + 0.06 * np.sin(2 * turbine) + 0.025 * np.sin(3 * turbine)
    x = np.tanh(0.39 * x) / 0.39  # gentle tape compression
    _console(x, rng)
    return (x * (0.068 / x.std()) * 32767).astype(np.int16)


def fade_in(pcm: np.ndarray) -> np.ndarray:
    """Ease in once when receipt is acknowledged, never at the loop point."""
    out = pcm.copy()
    n = min(FADE, out.size)
    out[:n] = out[:n] * np.linspace(0, 1, n)
    return out


def preview() -> np.ndarray:
    """A finite audition at the actual thinking volume."""
    pcm = fade_in(np.resize(render(), 12 * RATE))
    pcm[-RATE:] = pcm[-RATE:] * np.linspace(1, 0, RATE)
    return pcm


def _from_file(path: Path) -> np.ndarray:
    import soundfile as sf
    from scipy.signal import resample_poly
    data, rate = sf.read(str(path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if rate != RATE:
        data = resample_poly(data, RATE, rate)
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if peak > 0:
        data = data / peak * 0.55
    return (np.clip(data, -1, 1) * 32767).astype(np.int16)


def render() -> np.ndarray:
    """The hum as int16 PCM at 24 kHz (synthesized once, then cached)."""
    custom = config.settings().get("HAL_HUM_FILE", "")
    if custom and Path(custom).exists():
        return _from_file(Path(custom))
    return _synth()
