"""Hal's ears: Whisper via MLX on the Mac GPU. Runs on its own worker thread."""
import gc
import re
import logging

import numpy as np

from . import config

RATE = 16000
MIN_SECONDS = 0.4      # shorter clips are taps, not speech
MIN_RMS = 0.0015       # near-silence makes Whisper invent text; the phone's echo-cancelled voice is quiet
log = logging.getLogger("hal.ears")


class Ears:
    def __init__(self) -> None:
        self.loaded = False

    def load(self) -> None:
        if self.loaded:
            return
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder
        ModelHolder.get_model(config.settings()["HAL_STT_MODEL"], mx.float16)
        self.loaded = True
        log.info("Whisper loaded")

    def unload(self) -> None:
        if not self.loaded:
            return
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder
        ModelHolder.model = ModelHolder.model_path = None
        gc.collect()
        mx.clear_cache()
        self.loaded = False
        log.info("Whisper unloaded")

    def transcribe(self, pcm16: bytes) -> str:
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768
        if audio.size < RATE * MIN_SECONDS or float(np.sqrt(np.mean(audio ** 2))) < MIN_RMS:
            return ""
        self.load()
        import mlx_whisper
        s = config.settings()
        lang = None if s["HAL_STT_LANG"] == "auto" else s["HAL_STT_LANG"]
        result = mlx_whisper.transcribe(audio, path_or_hf_repo=s["HAL_STT_MODEL"], language=lang,
                                        temperature=0.0, condition_on_previous_text=False)
        text = " ".join(seg["text"].strip() for seg in result.get("segments", [])
                        if seg.get("no_speech_prob", 0) < 0.6).strip()
        return text if re.search(r"\w", text) else ""   # "." or "..." is not a message
