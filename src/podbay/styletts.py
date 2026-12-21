"""StyleTTS 2 inference for tizerk/hal9000. See THIRD_PARTY_NOTICES.md."""
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

import numpy as np

REPO = "tizerk/hal9000"
REVISION = "af632e4f083e1434cc7ff145799547fe12ad3d63"
PROFILE = Path(__file__).with_name("hal9000.npy")


def model_files(*, local_files_only: bool) -> tuple[Path, Path]:
    """Setup populates the Hub cache. Voice loading only reads it."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    def fetch(name: str) -> Path:
        return Path(hf_hub_download(REPO, name, revision=REVISION, local_files_only=local_files_only))

    try:
        return fetch("config.yml"), fetch("hal9000.pth")
    except LocalEntryNotFoundError as e:
        if not local_files_only:
            raise
        raise FileNotFoundError(f"{REPO} missing from the Hugging Face cache: run `hal setup`") from e


def load(device: str, steps: int) -> Callable[[str], np.ndarray]:
    """Build the inference layers once and keep them alive only while the voice is loaded."""
    config, checkpoint = model_files(local_files_only=True)

    import torch
    import yaml
    from munch import Munch
    from nltk.tokenize import word_tokenize
    from phonemizer.backend import EspeakBackend
    from styletts2.models import build_model
    from styletts2.Modules.diffusion.sampler import ADPM2Sampler, DiffusionSampler, KarrasSchedule
    from styletts2.Utils.PLBERT.util import CustomAlbert
    from styletts2.text_utils import symbols
    from transformers import AlbertConfig

    params = Munch.fromDict(yaml.safe_load(config.read_text())["model_params"])
    # The wheel supplies the PL-BERT architecture. Its trained weights are
    # already in the Hal checkpoint, along with all the other inference layers.
    bert_config = files("styletts2.Utils.PLBERT").joinpath("config.yml")
    bert = CustomAlbert(AlbertConfig(**yaml.safe_load(bert_config.read_text())["model_params"]))
    layers = build_model(params, None, None, bert)
    weights = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)["net"]
    model = Munch()
    for name in ("bert", "bert_encoder", "text_encoder", "predictor", "decoder", "diffusion"):
        layer = layers[name]
        layer.load_state_dict({k.removeprefix("module."): v for k, v in weights[name].items()})
        model[name] = layer.eval().to(device)

    sampler = DiffusionSampler(
        model.diffusion.diffusion, sampler=ADPM2Sampler(),
        sigma_schedule=KarrasSchedule(sigma_min=0.0001, sigma_max=3.0, rho=9.0),
        clamp=False, num_steps=steps,
    )
    profile = torch.from_numpy(np.load(PROFILE, allow_pickle=False)).to(device)
    phonemizer = EspeakBackend(language="en-us", preserve_punctuation=True, with_stress=True)
    vocab = {symbol: i for i, symbol in enumerate(symbols)}

    @torch.no_grad()
    def infer(text: str) -> np.ndarray:
        phones = phonemizer.phonemize([text.strip()])[0]
        phones = " ".join(word_tokenize(phones))
        ids = [0] + [vocab[c] for c in phones if c in vocab]
        tokens = torch.tensor([ids], device=device)
        lengths = torch.tensor([len(ids)], device=device)
        mask = torch.zeros_like(tokens, dtype=torch.bool)  # one unpadded sentence

        encoded = model.text_encoder(tokens, lengths, mask)
        context = model.bert(tokens, attention_mask=(~mask).int())
        features = model.bert_encoder(context).transpose(-1, -2)
        sampled = sampler(noise=torch.randn(1, 1, 256).to(device), embedding=context,
                          embedding_scale=1, features=profile).squeeze(1)
        # Keep Hal's original blend of predicted and reference timbre and prosody.
        timbre = 0.3 * sampled[:, :128] + 0.7 * profile[:, :128]
        prosody = 0.7 * sampled[:, 128:] + 0.3 * profile[:, 128:]

        predictor = model.predictor
        hidden = predictor.text_encoder(features, prosody, lengths, mask)
        durations, _ = predictor.lstm(hidden)
        durations = predictor.duration_proj(durations).sigmoid().sum(-1)
        # Repeat each token for its predicted duration. This HiFi-GAN decoder
        # expects both the prosody and text streams delayed by one frame.
        frames = torch.repeat_interleave(durations[0].round().clamp(min=1).cpu().long())
        frames = torch.cat((frames[:1], frames[:-1])).to(device)
        aligned = hidden.transpose(-1, -2).index_select(-1, frames)
        pitch, noise = predictor.F0Ntrain(aligned, prosody)
        wav = model.decoder(encoded.index_select(-1, frames), pitch, noise, timbre)
        return wav.squeeze().cpu().numpy()[:-50]  # remove the decoder's trailing click

    return infer
