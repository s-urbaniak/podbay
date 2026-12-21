# Third-party notices

podbay is licensed under the GNU General Public License, version 2 or (at your option)
any later version ([LICENSE](LICENSE)). These parts come from others; their licences are
compatible with it:

- the lens design (GPL version 2) fits version 2;
- the Apache-2.0 text chunker, and the GPL-3.0 libraries the Mac side imports (piper-tts,
  phonemizer, and through them espeak-ng), fit version 3, which "or later" allows.

## Code in this repository

### `src/podbay/textsplit.py`

`split_and_recombine_text` was copied from tizerk/hal9000, which took it from
tortoise-tts (`tortoise/utils/text.py`). Changes: string quoting only.

- tortoise-tts, https://github.com/neonbjb/tortoise-tts, Apache License 2.0
  ([LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt))
- tizerk/hal9000, https://github.com/tizerk/hal9000, Copyright (c) 2025 Jay Joo, MIT License
  ([LICENSES/MIT-tizerk-hal9000.txt](LICENSES/MIT-tizerk-hal9000.txt))

### `src/podbay/styletts.py` and `src/podbay/hal9000.npy`

The inference routine is adapted from [tizerk/hal9000 at 189f710](https://github.com/tizerk/hal9000/tree/189f7106754b9a26db08de35b09b98e5cb50f032/src/StyleTTS),
Copyright (c) 2025 Jay Joo, [MIT License](LICENSES/MIT-tizerk-hal9000.txt).
Podbay uses the [StyleTTS 2 Python package](https://pypi.org/project/styletts2/0.1.6/)
for the model layers and sampler.

The profile contains the 256 float32 values produced by that revision's
`msinference.compute_style` on `voices/hal9000.wav`, using the
[pinned checkpoint](https://huggingface.co/tizerk/hal9000/tree/af632e4f083e1434cc7ff145799547fe12ad3d63).
It was computed on MPS and saved with `numpy.save` as a single row.

### The lens design: `android/app/src/main/kotlin/dev/podbay/LensView.kt`

The eye's look follows Simon Lepel's "HAL 9000 in pure CSS/LESS",
https://github.com/simbo/HAL9000: the bezel and lens colour gradients, the proportions
of the reflections, and the "pulse" keyframes are taken from its stylesheet
(`assets/less/hal9000.less`, `assets/less/keyframes.less`) and redrawn with Android's
Canvas. That project declares the GPL (version 2) in its `package.json` and has no
separate licence file.

### The Gradle wrapper: `android/gradlew`, `android/gradle/wrapper/`

Gradle, https://gradle.org, Apache License 2.0.

## Downloaded at setup, not part of this repository

`hal setup` downloads these from their authors; they are used under their own terms.

| What | From | Licence stated by its authors |
|---|---|---|
| StyleTTS 2 Hal voice weights and configuration | https://huggingface.co/tizerk/hal9000 | MIT |
| Piper Hal voice | https://huggingface.co/campwill/HAL-9000-Piper-TTS | Apache 2.0 |
| Whisper large-v3-turbo (MLX conversion) | https://huggingface.co/mlx-community/whisper-large-v3-turbo, after OpenAI's Whisper | MIT (OpenAI Whisper) |

Both voices imitate the character HAL 9000 from *2001: A Space Odyssey* and were trained
on recordings of it; the licences above cover their authors' work, not the rights in
the film or its voice performance. HAL 9000 and *2001: A Space Odyssey* belong to their
respective rights holders; this project is not affiliated with or endorsed by them.
