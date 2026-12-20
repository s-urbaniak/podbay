"""Hal's voice: StyleTTS 2 (tizerk/hal9000) on the Mac GPU, Piper as fallback.

All methods run on one worker thread (StyleTTS on MPS is not thread-safe).
Output is always 24 kHz mono int16.
"""
import gc
import hashlib
import logging
import os
import subprocess
import sys

import numpy as np

from . import config
from .textsplit import split_and_recombine_text

RATE = 24000
log = logging.getLogger("hal.voice")


def chunks(text: str) -> list[str]:
    """Chunks to render one by one. The first sentence goes alone so speech starts early."""
    parts = split_and_recombine_text(text)
    if parts:
        first = split_and_recombine_text(parts[0], desired_length=1, max_length=300)
        if len(first) > 1:
            parts = [first[0], " ".join(first[1:])] + parts[1:]
    return parts


class Voice:
    def __init__(self) -> None:
        self.engine: str | None = None   # loaded engine
        self._infer = None

    @property
    def loaded(self) -> bool:
        return self._infer is not None

    def _key(self, text: str) -> str:
        s = config.settings()
        knobs = (f"{self.engine}|{s['STYLETTS_STEPS']}|{s['STYLETTS_TEMPO']}" if self.engine == "styletts"
                 else f"{self.engine}|{s['PIPER_LENGTH_SCALE']}")
        return hashlib.sha256(f"{knobs}|{text}".encode()).hexdigest()

    def load(self) -> None:
        if self.loaded:
            return
        want = config.settings()["HAL_ENGINE"]
        if want == "styletts":
            try:
                self._load_styletts()
                return
            except Exception:
                log.exception("StyleTTS failed to load, falling back to Piper")
        self._load_piper()

    def _load_styletts(self) -> None:
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        import torch
        import nltk
        if not config.STYLETTS_PTH.exists():
            raise FileNotFoundError(f"{config.STYLETTS_PTH} missing: run `hal setup`")
        for pkg in ("punkt", "punkt_tab"):
            nltk.download(pkg, quiet=True)
        device = os.environ.get("HAL_DEVICE") or ("mps" if torch.backends.mps.is_available() else "cpu")
        sys.path.insert(0, str(config.STYLETTS_SRC))
        from StyleTTS import msinference
        # tizerk only picks cuda/cpu; its functions read this global at call time
        msinference.device = device
        for key in msinference.model:
            msinference.model[key].to(device)
        style = msinference.compute_style(str(config.STYLETTS_SRC / "StyleTTS/voices/hal9000.wav"))
        steps = int(config.settings()["STYLETTS_STEPS"])

        def infer(text: str) -> np.ndarray:
            wav = msinference.inference(text, style, alpha=0.3, beta=0.7,
                                        diffusion_steps=steps, embedding_scale=1)
            return np.asarray(wav, dtype=np.float32)

        self._infer, self.engine = infer, "styletts"
        log.info("StyleTTS loaded on %s", device)

    def _load_piper(self) -> None:
        from piper_tts import PiperVoice, SynthesisConfig
        from scipy.signal import resample_poly
        voice = PiperVoice.load(str(config.PIPER_MODEL))
        syn = SynthesisConfig(length_scale=float(config.settings()["PIPER_LENGTH_SCALE"]))

        def infer(text: str) -> np.ndarray:
            parts = [c.audio_int16_array for c in voice.synthesize(text, syn_config=syn)]
            pcm = np.concatenate(parts).astype(np.float32) / 32768 if parts else np.zeros(0, np.float32)
            rate = voice.config.sample_rate
            return resample_poly(pcm, RATE, rate).astype(np.float32) if rate != RATE else pcm

        self._infer, self.engine = infer, "piper"
        log.info("Piper loaded")

    def unload(self) -> None:
        if not self.loaded:
            return
        self._infer = None
        if self.engine == "styletts":
            for name in [m for m in sys.modules if m == "StyleTTS" or m.startswith("StyleTTS.")]:
                del sys.modules[name]
            if str(config.STYLETTS_SRC) in sys.path:
                sys.path.remove(str(config.STYLETTS_SRC))
            gc.collect()
            import torch
            if torch.backends.mps.is_available():
                torch.mps.empty_cache()
        gc.collect()
        log.info("%s unloaded", self.engine)
        self.engine = None

    def render(self, text: str) -> np.ndarray:
        """One chunk of text -> int16 PCM at 24 kHz (cached by content and settings)."""
        self.load()
        path = config.CACHE / f"{self._key(text)}.pcm"
        if path.exists():
            return np.fromfile(path, dtype=np.int16)
        wav = self._infer(text)
        peak = float(np.max(np.abs(wav))) if wav.size else 0.0
        if peak > 0:
            wav = wav / peak * 0.9
        tempo = config.settings()["STYLETTS_TEMPO"]
        if self.engine == "styletts" and float(tempo) != 1.0:
            wav = np.frombuffer(subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-",
                 "-filter:a", f"atempo={tempo}", "-f", "f32le", "-"],
                input=wav.astype(np.float32).tobytes(), capture_output=True, check=True).stdout, np.float32)
        pcm = (np.clip(wav, -1, 1) * 32767).astype(np.int16)
        config.CACHE.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        pcm.tofile(tmp)
        tmp.rename(path)
        return pcm
