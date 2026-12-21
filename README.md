# podbay

*The pod bay is where Hal lives now: an old Android phone on your desk.*

Hal lives in an old Android phone: a gloomy red lens that speaks with the Hal voice,
shows subtitles, and listens when you tap it. The Mac does the heavy lifting
(StyleTTS 2 voice, Whisper ears); any agent session talks to it through `hal`.

https://github.com/user-attachments/assets/ef3bb474-24ec-428d-9a4c-2e0f7c7d5824

Works with any Android phone from 8.0 up, and with any coding agent that can run shell
commands (Claude Code, Codex, Gemini CLI, OpenCode, Copilot CLI, …).

- [INSTALL.md](INSTALL.md): daemon-only setup, Android app setup, agent setup, troubleshooting
- [ARCHITECTURE.md](ARCHITECTURE.md): how it works, protocols, design decisions

## Setup

For Mac speakers, follow the [daemon-only setup](INSTALL.md#install-the-mac-daemon-only).
To set up the Mac and phone together, use an Apple Silicon Mac with [mise](https://mise.jdx.dev)
and the audio dependencies from the install guide. Plug in an Android phone with USB
debugging enabled.

```sh
mise trust
make all     # tools, Android SDK, Python env + models, APK, LaunchAgent + skills, pair the phone
```

Details, other agents, several phones and the home-screen icon: [INSTALL.md](INSTALL.md).

## Use

```sh
hal say "I am putting myself to the fullest possible use."   # blocks until spoken
hal say --bg "..."         # queue and return
hal say --interrupt "..."  # clear the queue and cut in
hal ask "Shall I proceed?" # speaks, waits for your spoken answer, prints it
hal listen                 # waits for your next unprompted utterance (Hal mode)
hal hum                    # preview 12 seconds of the thinking sound on the phone
hal play --target phone sample.wav  # audition a custom sound
hal render in.txt out.wav  # to a file
hal warm                   # load the voice in the background
hal silence                # stop playback and clear the queue
hal status                 # show the daemon and phone connection
hal daemon stop            # take this Mac offline until hal daemon start
```

On the phone: **tap** to talk and **tap** again to send; a tap while Hal speaks cuts him off
and listens (tap twice to just silence him). **Long press** toggles hands-free mode: Hal
notices on his own when you start speaking (and falls silent if he was talking), and 1.5 s
of silence sends. The microphone is only live while someone can hear you (a `hal listen`,
an open `hal ask`, or Hal speaking). A ring of light around the eye means the microphone is
open. **Double-tap** toggles subtitles, which scroll upward in step with the voice.

Hands-free hears the whole room, other people included; switch it off when the house is busy.
Unprompted speech goes to the session Hal last spoke for (shown at the bottom of the
screen); an open `hal ask` takes priority.

The lens glows orange while Hal processes your speech. When `hal listen` receives
your words, a quiet engine hum and occasional console chirps confirm delivery.
The lens returns to red and the hum fades as Hal starts to reply. Speaking
again or running `hal silence` cuts the hum off.

Claude Code: the `hal` skill (`~/.claude/skills/hal`) teaches the CLI and the persona.
Only used when you ask for Hal.

## Lifecycle

launchd owns `~/.local/state/podbay/hal.sock` and starts `hal serve` on the first
connection. The daemon exits 15 min after the last client left; the voice and Whisper
each unload after 15 min unused and reload on demand (~15-25 s for the voice, hidden
behind a "thinking" lens). Log: `~/.local/state/podbay/daemon.log`.

## Configuration

`~/.config/podbay/config.env` (or environment variables):

| Key | Default | |
|---|---|---|
| `HAL_ENGINE` | `styletts` | or `piper` (fast, lower quality fallback) |
| `STYLETTS_STEPS` | `20` | diffusion steps, quality vs. speed |
| `STYLETTS_TEMPO` | `1.0` | >1 faster (ffmpeg atempo) |
| `PIPER_LENGTH_SCALE` | `0.92` | <1 faster |
| `HAL_STT_MODEL` | `mlx-community/whisper-large-v3-turbo` | |
| `HAL_STT_LANG` | `en` | or `auto` |
| `HAL_IDLE_MINUTES` / `HAL_MODEL_IDLE_MINUTES` | `15` / `15` | |
| `HAL_PORT` | `7979` | phone link |
| `HAL_HUM` | `on` | set to `off` to silence thinking sounds |
| `HAL_HUM_FILE` | | optional path to a custom WAV loop |

Models live in `~/.local/share/podbay`, rendered sentences in `~/Library/Caches/podbay`
(delete freely). Both voices are trained on film audio: read
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) before publishing recordings.

## License

Copyright (C) 2026 Sergiusz Urbaniak. podbay is free software: you can redistribute it
and/or modify it under the terms of the GNU General Public License as published by the
Free Software Foundation, either version 2 of the License, or (at your option) any later
version ([LICENSE](LICENSE), SPDX `GPL-2.0-or-later`). It comes WITHOUT ANY WARRANTY.

Borrowed code, the lens design and the downloaded voice and speech models keep their own
terms: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
