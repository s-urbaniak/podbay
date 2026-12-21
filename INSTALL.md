# Installing podbay

Install the Mac daemon for speech through the Mac speakers. Add the Android app for
phone audio and spoken replies. See [ARCHITECTURE.md](ARCHITECTURE.md) for how the two
connect.

## Install the Mac daemon only

Use an **Apple Silicon Mac** with [mise](https://mise.jdx.dev), Git, and about **6 GB**
of free disk space for Python and the voice and speech models.

Install the `espeak-ng` and `ffmpeg` audio dependencies with [Homebrew](https://brew.sh).

```sh
brew install espeak-ng ffmpeg
```

Clone this repository and run the following from the Podbay checkout. This installs the
Python environment, the StyleTTS 2, Piper, and Whisper models, the LaunchAgent, `~/bin/hal`,
and agent skill links. It skips the Android toolchain and phone app.

```sh
mise trust
mise install python uv
MISE_EXEC_AUTO_INSTALL=0 mise exec -- uv sync
.venv/bin/hal setup
.venv/bin/hal install
```

Use `uv sync` for the Python environment. Podbay uses the model layers from the
`styletts2` package and defines their dependencies in `pyproject.toml`. Its default
wrapper requires an older Hugging Face client.

`hal setup` caches the pinned [Hal voice](https://huggingface.co/tizerk/hal9000)
and Whisper through Hugging Face, installs NLTK's English tokenizer data, and
downloads Piper. The StyleTTS voice loads offline after setup.

With `~/bin` on your `PATH`, check that Hal speaks on the Mac.

```sh
hal daemon start
hal status
hal say --target mac "Good afternoon. I am fully operational."
```

The first `hal say` can take 15 to 25 seconds while the voice loads. `hal ask` and
`hal listen` use the microphone on a paired phone.

`make setup && make install` also sets up the daemon and downloads the Android build
tools. Building or installing the phone app is a separate step.

## Add the Android app

Use an Android phone or tablet running **Android 8.0 or newer** and a USB data cable for
pairing. Put the phone and Mac on the same Wi-Fi network for unplugged use.

### Prepare the phone

1. **Developer options:** Settings → About phone → tap **Build number** seven times.
   (On some brands it sits under About phone → Software information.)
2. **USB debugging:** Settings → System → Developer options → turn on **USB debugging**.
3. Plug the phone into the Mac and accept **Allow USB debugging?** on the phone (tick
   "Always allow from this computer").
4. **Turn off the screen lock** (Settings → Security → Screen lock → None or Swipe). Hal
   turns the screen on when he speaks; a PIN in the way would hide him. It's an
   appliance now.
5. Optional, while charging on the desk: Developer options → **Stay awake**.

### Build an APK

Build the debug APK from the Podbay checkout.

```sh
mise trust
make apk
```

The APK is written to `android/app/build/outputs/apk/debug/app-debug.apk`. `make apk`
installs the build tools through mise and accepts the Android SDK licences. You can run
it with the phone unplugged.

### Install and pair an existing APK

You can use an APK you built earlier or received from another machine. First install the
[Mac daemon](#install-the-mac-daemon-only) and connect the prepared phone over USB. If
you need `adb`, run `brew install --cask android-platform-tools`.
[Android SDK Platform-Tools](https://formulae.brew.sh/cask/android-platform-tools)

```sh
hal daemon start
adb devices
hal pair --apk /path/to/app.apk
hal status
```

`adb devices` should show the phone as `device`. `hal pair` installs the supplied APK,
grants permissions, and sends this Mac's pairing token to the app. Updating an app that's
already on the phone requires an APK signed with the same key. If you built the APK with
`make apk` and use mise's `adb`, run `make install` to record the SDK in the LaunchAgent,
then run `mise exec -- hal pair --apk android/app/build/outputs/apk/debug/app-debug.apk`.

When macOS asks whether Python may accept incoming network connections, allow it so the
phone can reach the Mac over Wi-Fi.

### Install an APK on the phone only

With `adb` available and the prepared phone connected over USB, run
`adb install -r -g /path/to/app.apk`. Pair the app when the Mac daemon is ready.

### Build, install, and pair in one step

With the audio packages installed and the prepared phone plugged in, run `mise trust`
and `make all` from the Podbay checkout to set up the Mac and build, install, and pair
the app. If the Mac is already set up, `make pair` builds, installs, and pairs the app.
Run `make help` for individual targets.

### Check the phone connection

```sh
hal daemon start
hal status                     # "phone": "<your phone's model> via usb"
hal say "Good afternoon. I am fully operational."
```

Unplug the phone to check Wi-Fi. After a few seconds, `hal status` should report `via wifi`.

On the phone, **tap** the eye to talk and tap again to send, **long press** for
hands-free, **double tap** for subtitles. Try `hal ask "Shall we begin?"` and answer it.

## Switch the phone to another Mac

On the old Mac, run `hal daemon stop` and verify that `hal status` reports
`daemon: shut down`. The daemon stays offline until you run `hal daemon start`.
For an older installation, `launchctl bootout "gui/$(id -u)/local.podbay"` stops the
LaunchAgent for the current login.

On the new Mac, [install the daemon](#install-the-mac-daemon-only) if needed. Run
`hal daemon start`, connect the phone via USB, and [pair using an existing APK](#install-and-pair-an-existing-apk).
This gives the app the new Mac's pairing token.

Use `hal silence` to stop playback and clear the queue while Hal stays connected.
`hal stop` is an alias for `hal silence`.

## Use it from your coding agent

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

See [ARCHITECTURE.md, section 13](ARCHITECTURE.md#13-configuration-and-files) for all
settings. Apply your changes with `hal daemon stop && hal daemon start`.

## Updating

```sh
git pull
```

Repeat the [Mac daemon steps](#install-the-mac-daemon-only) to update the Mac. To update
both the Mac and phone in one go, run `make all` with the phone plugged in. The phone
app's settings and token survive an update signed with the same key.

## Uninstalling

```sh
make uninstall                                   # LaunchAgent, ~/bin/hal, the skill links
adb uninstall dev.podbay                       # the phone app
rm -rf ~/.local/share/podbay ~/.local/state/podbay ~/.config/podbay ~/Library/Caches/podbay
```

The StyleTTS and Whisper models stay in the Hugging Face cache (`~/.cache/huggingface`), and the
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
| The phone shows "not paired" | Use `hal pair --apk /path/to/app.apk` for an existing APK or `make pair` to build and install one. |
| The phone shows "Hal is asleep" | Run `hal daemon start` and check `hal status`. Over Wi-Fi, check that the Mac and phone share a network. If the network isolates clients or blocks multicast, use USB. |
| Hal speaks from the Mac instead of the phone | the phone wasn't connected; `hal say --target phone` fails instead of falling back. |
| Nothing is heard / transcripts are empty | the ring must light up while you talk. Very quiet speech is dropped on purpose; speak closer. |
| Hands-free triggers on its own or not at all | the detector's thresholds were tuned on one phone; see `Mic.kt` and [ARCHITECTURE.md, section 8](ARCHITECTURE.md#hands-free-voice-detection). |
| `make install` fails at `launchctl bootstrap` | run it again; `launchctl print gui/$(id -u)/local.podbay` shows the job. |
| Anything else | the daemon log: `~/.local/state/podbay/daemon.log`; the phone's log: `mise exec -- adb logcat -s HalLink HalMic`. |
