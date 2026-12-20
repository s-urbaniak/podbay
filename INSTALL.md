# Installing podbay

This sets up three things: the Mac side (the `hal` CLI, its daemon and the models), the
phone app, and the agent skill that teaches coding agents to use Hal. How it all works
inside: [ARCHITECTURE.md](ARCHITECTURE.md).

## What you need

**Mac**

- macOS on **Apple Silicon** (the voice runs on the GPU through PyTorch MPS, the ears
  through MLX).
- About **7 GB of free disk**: the Python environment (1.5 GB), the voice models
  (2.5 GB), Whisper (1.6 GB), the Android SDK (0.5 GB) and the JDK.
- [mise](https://mise.jdx.dev) (it provides every other tool: Python, uv, the JDK,
  Gradle and the Android SDK, pinned in `mise.toml` and `mise.lock`).
- [Homebrew](https://brew.sh) for two system libraries: `brew install espeak-ng ffmpeg`.
- git.

You don't need Android Studio. `make` installs its own Android SDK inside mise's
directory and leaves any existing SDK alone.

**Phone**

- Any Android phone or tablet running **Android 8.0 or newer**.
- A USB data cable (for the first pairing; afterwards Wi-Fi works too).
- The phone and the Mac on the **same Wi-Fi** if you want it to work unplugged.

## 1. Prepare the phone

1. **Developer options:** Settings → About phone → tap **Build number** seven times.
   (On some brands it sits under About phone → Software information.)
2. **USB debugging:** Settings → System → Developer options → turn on **USB debugging**.
3. Plug the phone into the Mac and accept **Allow USB debugging?** on the phone (tick
   "Always allow from this computer").
4. **Turn off the screen lock** (Settings → Security → Screen lock → None or Swipe). Hal
   turns the screen on when he speaks; a PIN in the way would hide him. It's an
   appliance now.
5. Optional, while charging on the desk: Developer options → **Stay awake**.

## 2. Install everything

```sh
git clone <this repository> podbay
cd podbay
mise trust          # allow mise to use this directory's mise.toml
make all
```

`make all` runs these steps, each of which you can also run on its own:

| Step | What it does |
|---|---|
| `make tools` | `mise install`: Python 3.12, uv, JDK 21, Gradle, Android command-line tools |
| `make sdk` | installs the Android SDK platform, build tools and platform-tools (with `adb`) at the versions in `android/gradle.properties`. **This accepts the Android SDK licences** on your behalf. |
| `make setup` | `uv sync` (the Python environment in `.venv`, pinned by `uv.lock`), then `hal setup`, which downloads the StyleTTS 2 Hal voice (tizerk/hal9000), the Piper fallback voice and Whisper large-v3-turbo (a few GB in all) |
| `make apk` | builds the phone app |
| `make install` | installs the LaunchAgent (the daemon starts on demand), links `~/bin/hal`, and links the agent skill into `~/.claude/skills/hal` and `~/.agents/skills/hal` |
| `make pair` | installs the app on the phone over USB, grants its permissions, and hands it a fresh pairing token |

`make help` lists the targets. Make sure `~/bin` is on your `PATH`.

The first time the daemon starts, macOS asks whether **Python may accept incoming network
connections**: allow it, or the phone can't reach the Mac over Wi-Fi.

## 3. Check it

```sh
hal status                     # "phone": "<your phone's model> via usb"
hal say "Good afternoon. I am fully operational."
```

The first `hal say` takes 15 to 25 s while the voice loads (the eye pulses "thinking");
later ones start within a second. Unplug the phone: after a few seconds `hal status`
says `via wifi`.

On the phone, **tap** the eye to talk and tap again to send, **long press** for
hands-free, **double tap** for subtitles. Try `hal ask "Shall we begin?"` and answer it.

## 4. Use it from your coding agent

The skill in `skill/hal/SKILL.md` uses the open Agent Skills format (a folder with a
`SKILL.md`). `make install` links it into the two places agents look for user-wide
skills:

| Agent | Where it reads the skill | Notes |
|---|---|---|
| **Claude Code** | `~/.claude/skills/hal` | Ask "talk to me as Hal" or "Hal mode". You may want to allow `Bash(hal:*)` in your permissions. |
| **OpenAI Codex** (CLI, IDE extension, desktop app) | `~/.agents/skills/hal` | Restart Codex if the skill doesn't show up. If Codex runs commands in its sandbox, `hal` must be allowed to reach its Unix socket in `~/.local/state/podbay/`: approve running it outside the sandbox. |
| **Gemini CLI** | `~/.agents/skills/hal` (also reads `~/.gemini/skills`) | `/skills` lists and enables skills. |
| **OpenCode** | `~/.agents/skills/hal` and `~/.claude/skills/hal` (also reads `~/.config/opencode/skills`) | |
| **GitHub Copilot CLI** | `~/.agents/skills/hal` (also reads `~/.copilot/skills`) | `/skills reload` after installing. |

**Any other agent** that can run shell commands works too, even without skill support:
add a line to its instructions file (`AGENTS.md`, `.cursor/rules`, `CONVENTIONS.md`, …)
such as *"To speak to me as Hal, follow /path/to/podbay/skill/hal/SKILL.md"*, or
paste the skill's text there.

**Chat apps without a shell** (ChatGPT, claude.ai in the browser) can't run `hal`, so
they can't use Hal directly; use their coding agents (Codex, Claude Code) instead.

The skill asks Hal mode to run `hal listen` as a background command. Agents that can't
run commands in the background can run it in the foreground: it blocks until you speak.

## Several phones, or another phone

- Only **one phone is connected at a time**; the newest connection wins.
- With several phones on USB, `make pair` asks you to pick one:
  `make pair SERIAL=<serial>` (serials from `adb devices`), or set `ANDROID_SERIAL`.
- To move Hal to another phone, run `make pair` with the new one plugged in. Each run
  of `hal pair` reuses the token in `~/.config/podbay/token`; delete that file first to
  lock out the old phone.

## The home-screen icon

`make pair` installs the app the way the Play Store does (install reason "user"), so
launchers that add new apps to the home screen do so for Hal too. If the app was
installed before that, or your launcher has "Add new apps to Home screen" switched off,
the icon is only in the app drawer: either drag it out by hand, or run

```sh
make home      # uninstall, reinstall (the launcher places the icon), pair again
```

You rarely need the icon: the daemon starts the app by itself whenever the phone is
plugged in, and the app reconnects over Wi-Fi on its own.

## Keeping the app alive (phone makers' battery savers)

`hal pair` exempts the app from Android's battery optimisation. Some brands add their own,
stricter killers on top; if Hal falls asleep on battery after a while, also:

- **Samsung:** Settings → Battery → Background usage limits → **Never sleeping apps** → add Hal.
- **Xiaomi / Redmi / POCO:** Settings → Apps → Hal → Battery saver → **No restrictions**,
  and turn on **Autostart**.
- **OnePlus / OPPO / realme:** Settings → Battery → Hal → **Allow background activity**.
- **Huawei / Honor:** Settings → Battery → App launch → Hal → **Manage manually**, all on.
- Others: see [dontkillmyapp.com](https://dontkillmyapp.com).

Keeping the phone on its charger avoids most of this, and keeps the screen on while
connected.

## Configuration

Optional settings go in `~/.config/podbay/config.env`, one `KEY=value` per line, for
example:

```sh
STYLETTS_STEPS=10        # faster, slightly rougher voice
STYLETTS_TEMPO=1.1       # speak 10% faster
HAL_STT_LANG=auto        # detect the language you speak
HAL_IDLE_MINUTES=60      # keep the daemon around longer
```

All keys: [ARCHITECTURE.md, section 13](ARCHITECTURE.md#13-configuration-and-files).
The daemon reads them when it starts: `hal status` shows its pid; `kill <pid>` and the next
`hal` call starts a fresh one.

## Updating

```sh
git pull
make all       # tools, SDK, Python env, models, APK, LaunchAgent and phone app
```

Steps with nothing new to do finish quickly; the phone app is always reinstalled (its
settings and token survive an update).

## Uninstalling

```sh
make uninstall                                   # LaunchAgent, ~/bin/hal, the skill links
adb uninstall dev.podbay                       # the phone app
rm -rf ~/.local/share/podbay ~/.local/state/podbay ~/.config/podbay ~/Library/Caches/podbay
```

The Whisper model stays in the Hugging Face cache (`~/.cache/huggingface`), and the
tools in mise's directory (`mise prune` removes unused ones).

## Recording a demo

`make demo` records the phone's screen and sound while Hal speaks `docs/hal-demo.txt`,
and writes `docs/hal-demo.mp4` and the screenshot `docs/hal.png`. GitHub only plays videos
uploaded through its web editor, so to update the README's video, drag the new mp4 into
the README editor on github.com. It needs `brew install scrcpy` and a phone with Android 13 or newer on USB (for capturing its
audio); nothing appears on the Mac's screen.

## Troubleshooting

| Symptom | Check |
|---|---|
| `hal status` says `phone: not connected` while plugged in | `adb devices` (inside the repo, or `mise exec -- adb devices`) must list the phone as `device`, not `unauthorized` (accept the prompt on the phone) or missing (try another cable or USB port; charge-only cables don't work). |
| The phone shows "not paired" | run `make pair`. |
| The phone shows "Hal is asleep" | the daemon isn't running: any `hal` command starts it. Over Wi-Fi: same network? Some routers isolate clients ("AP isolation", guest networks) or block multicast, which hides Bonjour; use USB there. |
| Hal speaks from the Mac instead of the phone | the phone wasn't connected; `hal say --target phone` fails instead of falling back. |
| Nothing is heard / transcripts are empty | the ring must light up while you talk. Very quiet speech is dropped on purpose; speak closer. |
| Hands-free triggers on its own or not at all | the detector's thresholds were tuned on one phone; see `Mic.kt` and [ARCHITECTURE.md, section 8](ARCHITECTURE.md#hands-free-voice-detection). |
| `make install` fails at `launchctl bootstrap` | run it again; `launchctl print gui/$(id -u)/local.podbay` shows the job. |
| Anything else | the daemon log: `~/.local/state/podbay/daemon.log`; the phone's log: `mise exec -- adb logcat -s HalLink HalMic`. |
