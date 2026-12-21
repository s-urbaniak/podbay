# podbay: architecture

podbay turns a spare Android phone into Hal's body: a gloomy red lens that speaks with
the Hal voice, shows a scrolling caption, and listens when you tap it or simply start
talking. The Mac does the heavy lifting (voice synthesis on the GPU, speech recognition);
the phone only plays audio, animates the eye and records the microphone. Any agent
session on the Mac (Claude Code, Codex, Gemini CLI, OpenCode, Copilot CLI, a shell
script) reaches it through one small CLI, `hal`.

Any Android phone from **Android 8.0 (API 26)** up works, over USB or the same Wi-Fi.
Nothing in the code depends on a particular model: the phone reports `Build.MODEL` as its
name, and USB phones are found by `adb` serial.

How to install it: [INSTALL.md](INSTALL.md).

---

## Contents

1. [The big picture](#1-the-big-picture)
2. [Repository layout](#2-repository-layout)
3. [Mac side: the `hal` CLI](#3-mac-side-the-hal-cli)
4. [Mac side: the daemon](#4-mac-side-the-daemon)
5. [Voice: text to speech](#5-voice-text-to-speech)
6. [Ears: speech to text](#6-ears-speech-to-text)
7. [The phone link](#7-the-phone-link)
8. [Phone side: the Android app](#8-phone-side-the-android-app)
9. [End-to-end flows](#9-end-to-end-flows)
10. [Who hears what: routing and the floor](#10-who-hears-what-routing-and-the-floor)
11. [Lifecycles](#11-lifecycles)
12. [Security model](#12-security-model)
13. [Configuration and files](#13-configuration-and-files)
14. [Toolchain and build](#14-toolchain-and-build)
15. [Design decisions](#15-design-decisions)
16. [Limits and out of scope](#16-limits-and-out-of-scope)

---

## 1. The big picture

```mermaid
flowchart LR
    subgraph agents["Agent sessions (any number)"]
        A1["Claude Code<br/>+ hal skill"]
        A2["Codex / Gemini CLI /<br/>OpenCode / Copilot CLI"]
        A3["scripts, presenter,<br/>a terminal"]
    end

    subgraph mac["Mac (Apple Silicon)"]
        CLI["hal CLI<br/>(stdlib Python, ~30 ms start)"]
        LD["launchd<br/>LaunchAgent local.podbay"]
        subgraph daemon["hal serve (daemon)"]
            Q["speech queue (FIFO)<br/>+ floor + listeners"]
            V["Voice<br/>StyleTTS 2 on MPS, Piper fallback"]
            E["Ears<br/>Whisper large-v3-turbo on MLX"]
            C[("sentence cache<br/>~/Library/Caches/podbay")]
            PL["PhoneLink<br/>TCP :7979"]
            AW["AdbWatcher<br/>adb reverse + am start"]
            BJ["Bonjour<br/>dns-sd _hal._tcp"]
            AF["afplay<br/>(Mac speaker fallback)"]
        end
    end

    subgraph phone["Android phone (API 26+)"]
        SVC["HalService<br/>(foreground service)"]
        LNK["Link"]
        PLY["Player<br/>AudioTrack 24 kHz"]
        MIC["Mic<br/>AudioRecord 16 kHz + VAD"]
        UI["LensActivity + LensView<br/>eye, ring, caption"]
    end

    A1 & A2 & A3 -->|"hal say / ask / listen"| CLI
    CLI -->|"JSON lines<br/>Unix socket"| LD
    LD -->|"socket activation"| daemon
    Q --> V --> C
    Q --> PL
    Q --> AF
    PL --> E
    AW -->|"USB"| phone
    BJ -.->|"mDNS"| LNK
    PL <-->|"framed TCP<br/>USB: adb reverse<br/>Wi-Fi: Bonjour"| LNK
    LNK --> SVC
    SVC --> PLY & MIC
    PLY & MIC --> UI
```

The split is deliberate: the expensive work (a diffusion TTS model and Whisper) runs where
the GPU is, and the phone is a thin, dumb terminal for audio in and out. The phone keeps
no state beyond its pairing token and two preferences (subtitles, hands-free).

Three processes talk to each other, each over its own channel:

| From | To | Channel | Format |
|---|---|---|---|
| `hal` CLI | daemon | Unix socket `~/.local/state/podbay/hal.sock` (0600) | one JSON request line, JSON event lines back |
| daemon | phone app | TCP port 7979: `localhost` through `adb reverse` (USB) or the LAN (Wi-Fi) | binary frames: type, length, payload |
| daemon | phone (housekeeping) | `adb` over USB | `adb reverse`, `am start`, `pm path` |

---

## 2. Repository layout

```
podbay/
├── Makefile                  make all | tools | sdk | setup | apk | install | pair | home | uninstall
├── mise.toml, mise.lock      pinned toolchain: Python, uv, JDK, Gradle, Android command-line tools
├── pyproject.toml, uv.lock   the Python package (podbay) and its pinned dependencies
├── src/podbay/
│   ├── cli.py                `hal`: argument parsing, socket client, spawns a daemon if launchd doesn't
│   ├── config.py             paths, defaults, config.env + environment overrides (stdlib only)
│   ├── daemon.py             `hal serve`: queue, routing, lifecycles, phone events
│   ├── voice.py              StyleTTS 2 / Piper, chunking, the sentence cache
│   ├── styletts.py           pinned Hub files and StyleTTS 2 inference
│   ├── hal9000.npy           precomputed timbre and prosody reference
│   ├── ears.py               Whisper via MLX, the "is this speech at all" filter
│   ├── phone.py              PhoneLink (TCP server, frames), Bonjour advertisement, AdbWatcher
│   ├── textsplit.py          sentence chunker (from tizerk/hal9000, after tortoise-tts)
│   └── admin.py              `hal setup | install | uninstall | pair`
├── android/
│   ├── gradle.properties     SDK package versions (compileSdk, build-tools), read by Gradle and `make sdk`
│   ├── build.gradle.kts, settings.gradle.kts, gradle/wrapper/
│   └── app/src/main/
│       ├── AndroidManifest.xml
│       └── kotlin/dev/podbay/
│           ├── Hal.kt            frame types and shared volatile state (service <-> view)
│           ├── HalService.kt     foreground service: owns Link, Player, Mic; frame dispatch; wake-up
│           ├── Link.kt           TCP client: localhost first, then Bonjour; HELLO, pings, reconnects
│           ├── Player.kt         streaming AudioTrack, loudness ring, caption timing, PLAYED
│           ├── Mic.kt            AudioRecord, tap capture, hands-free voice detection
│           ├── LensActivity.kt   full-screen, over the lock screen, screen-on policy, takes the token
│           └── LensView.kt       the eye, the microphone ring, caption and status lines, gestures
├── skill/hal/SKILL.md        the agent skill (Agent Skills format), linked into ~/.claude/skills and ~/.agents/skills
├── docs/                     the demo: hal-demo.mp4 (the README embeds an uploaded copy), hal.png, hal-demo.txt
├── scripts/record-demo.sh    `make demo`: records the phone with scrcpy, crops and encodes with ffmpeg
├── THIRD_PARTY_NOTICES.md    where borrowed code, design and downloaded models come from, and their licences
└── LICENSES/                 licence texts for the borrowed code
```

---

## 3. Mac side: the `hal` CLI

`cli.py` imports only the standard library and `config.py`, so a `hal say` costs a few
tens of milliseconds before it is talking to the daemon. Heavy imports (torch, MLX) live
only in the daemon.

| Command | What it does | Returns |
|---|---|---|
| `hal say [--bg] [--interrupt] [--target auto\|phone\|mac] [--session S] [TEXT\|-]` | queue speech | after the phone reports it **played** (or `--bg`: once queued) |
| `hal ask [--timeout N] [--session S] TEXT` | speak a question on the phone, open the floor, wait for the spoken answer | the transcript on stdout |
| `hal listen [--timeout N] [--session S]` | wait for one unprompted utterance routed to this session | the transcript on stdout |
| `hal render IN.txt OUT.wav …` | render to WAV files, no playback (shares the cache with `say`) | the output paths |
| `hal warm` | start loading the voice in the background | at once |
| `hal silence` (alias `hal stop`) | clear the queue and cut off current speech | at once |
| `hal daemon start` | resume automatic startup and bring the daemon online | once the daemon responds |
| `hal daemon stop` | shut down the daemon and pause automatic startup | once the daemon exits |
| `hal status` | show daemon, models, phone, queue, floor, and listeners | JSON or a stopped status |
| `hal serve [--launchd]` | run the daemon (launchd does this) | |
| `hal setup / install / uninstall / pair [--fresh] [--serial S]` | administration, see [INSTALL.md](INSTALL.md) | |

**Sessions.** Every request carries a session name: `--session`, else `$HAL_SESSION`,
else the basename of the current directory. It labels who is speaking and decides where
spoken replies go ([section 10](#10-who-hears-what-routing-and-the-floor)).

**Exit codes** make the CLI scriptable from any agent:

| Code | Meaning |
|---|---|
| 0 | done (spoken, answered, heard) |
| 1 | error |
| 2 | interrupted (the user tapped or talked over Hal) or timed out |
| 3 | no phone connected (`--target phone`, `hal ask`) |

**Starting the daemon.** Connecting to the socket is enough when the LaunchAgent is
installed: launchd owns the socket and starts `hal serve` on the first connection. Without
the LaunchAgent (a fresh checkout, a CI box), the CLI spawns `python -m podbay serve`
itself, detached, and retries the connection for up to 30 s.
`hal daemon stop` records the shutdown in `~/.local/state/podbay/daemon.stopped`.
The CLI and daemon honor that file until `hal daemon start` removes it.

**Hanging up cancels.** The daemon watches each client connection for EOF. If the CLI is
killed (Ctrl-C, an agent's tool timeout) while `hal say` is blocking, the daemon drops
that utterance; if it is already playing, the phone is told to stop.

### Control protocol (Unix socket, JSON lines)

One request line per connection:

```json
{"op": "say", "text": "…", "session": "podbay", "bg": false, "interrupt": false, "target": "auto"}
{"op": "ask", "text": "Shall I proceed?", "session": "…", "timeout": 300}
{"op": "listen", "session": "…", "timeout": 0}
{"op": "render", "pairs": [["/abs/in.txt", "/abs/out.wav"]]}
{"op": "warm"} {"op": "stop"} {"op": "status"}
```

The daemon answers with event lines; the last one carries `"final": true`:

| Final event | From | Extra fields |
|---|---|---|
| `done` | say, render, warm, stop | |
| `queued` | say with `bg` | `id` |
| `interrupted` | say, ask | `reason` (e.g. `phone disconnected`) |
| `answer` | ask | `text` |
| `utterance` | listen | `text` |
| `timeout` | ask, listen | |
| `status` | status | pid, uptime, models, phone, queue, floor, listeners |
| `error` | any | `error`, `code: "no_phone"` when the phone is required and absent |

The protocol leaves room for streamed, non-final events (the server's `emit` takes
`final=False`), though no operation sends any today.

---

## 4. Mac side: the daemon

`hal serve` is a single asyncio process. Everything that touches the event loop is
non-blocking; the two models each get a dedicated single-thread executor, because
StyleTTS on MPS is not thread-safe and one worker per model also serialises the GPU work
in a predictable order.

```mermaid
flowchart TB
    subgraph loop["asyncio event loop"]
        CTL["control server<br/>(Unix socket from launchd)"]
        OPS["op_say / op_ask / op_listen /<br/>op_render / op_warm / op_stop / op_status"]
        SPK["speaker task<br/>takes one Utt at a time"]
        JAN["janitor task<br/>every 10 s: idle exit, model unload"]
        ADB["AdbWatcher task<br/>polls adb devices every 3 s"]
        PHS["phone server :7979<br/>PhoneLink.handle"]
        ROUTE["on_phone_frame → route()"]
    end
    VX["voice executor<br/>(1 thread)"]
    EX["ears executor<br/>(1 thread)"]
    DNS["dns-sd -R<br/>child process"]

    CTL --> OPS --> SPK
    SPK -- "render chunk" --> VX
    PHS --> ROUTE
    ROUTE -- "transcribe" --> EX
    JAN -. unload .-> VX & EX
```

### State the daemon keeps

| Field | Purpose |
|---|---|
| `queue`, `current` | FIFO of utterances (`Utt`: id, text, session, target, completion future) and the one playing |
| `floor` | the session Hal last spoke for: unprompted speech goes there |
| `listeners` | session → futures of waiting `hal listen` calls |
| `inbox` | session → transcripts that arrived while that session's `hal listen` was between runs |
| `ask` | the open `hal ask` future, if any (takes priority over listeners) |
| `played` | utterance id → future resolved by the phone's `PLAYED` frame |
| `mic`, `mic_open` | the microphone audio being received |
| `ears_open` | what the phone was last told: is anyone listening? (drives hands-free) |
| `voice_used`, `ears_used`, `last_client` | timestamps for the lifecycles in [section 11](#11-lifecycles) |

### Speaking one utterance

The `speaker` task takes utterances off the queue one at a time and calls `speak()`:

1. **Pick the output.** `--target mac` → Mac speakers. `auto` → the phone if it is
   connected, else the Mac speakers. `phone` → the phone or an error. A daemon that has
   just started, or that sees a phone on USB, waits up to 4 s for the phone to (re)connect
   first, so the first `hal say` after a cold start doesn't fall back to the Mac by accident.
2. **Claim the floor** for the utterance's session and tell the phone (`FLOOR`).
3. **Chunk** the text ([section 5](#5-voice-text-to-speech)) and **submit every chunk to
   the voice thread at once**. The single worker renders them in order, so chunk n+1
   renders while chunk n plays: pipelining without any extra coordination.
4. **Phone path:** `STATE thinking` if the voice still has to load, `WAKE`, `UTT_START`,
   then for each chunk: `SENTENCE` (the caption text) followed by its PCM in 200 ms
   frames. `UTT_END` at the end, then wait for `PLAYED` with that id.
   **Mac path:** each chunk is written to a temporary WAV and played with `afplay`.
5. **Stop at any point** when `_stop_current` is set (by `hal silence`, `--interrupt`, a tap
   or voice on the phone, the client hanging up) or when the phone disconnects.

A blocking `hal say` therefore returns when the phone has *played* the last sample (plus a
300 ms tail), not when the daemon finished sending: an agent can rely on "Hal has said it".

---

## 5. Voice: text to speech

```mermaid
flowchart LR
    T["text"] --> CH["chunks()<br/>first sentence alone,<br/>then ~200-char chunks"]
    CH --> K{"cache hit?<br/>sha256(engine, knobs, text)"}
    K -- yes --> PCM["int16 PCM 24 kHz"]
    K -- no --> ENG{"engine"}
    ENG -- styletts --> ST["StyleTTS 2 (tizerk/hal9000)<br/>MPS, diffusion steps = STYLETTS_STEPS"]
    ENG -- piper --> PI["Piper ONNX<br/>resampled to 24 kHz"]
    ST --> N["peak-normalise to 0.9"]
    PI --> N
    N --> TEMPO{"STYLETTS_TEMPO ≠ 1?"}
    TEMPO -- yes --> FF["ffmpeg atempo"] --> W["write cache file"]
    TEMPO -- no --> W
    W --> PCM
```

- **Engine.** StyleTTS 2 with the tizerk/hal9000 voice on the Mac GPU
  (`mps`, or `$HAL_DEVICE`). If StyleTTS fails to load, the daemon falls back to Piper (a
  HAL-9000 Piper voice) automatically; `HAL_ENGINE=piper` picks it outright.
- **Voice loading.** `hal setup` downloads `config.yml` and `hal9000.pth` from the
  same pinned Hugging Face revision. The daemon reads them from the Hub cache
  with `local_files_only=True`. The checkpoint contains all six inference networks.
  Podbay ships the 256 reference values derived from the original recording.
  It uses the PyPI `styletts2` model classes and diffusion sampler with eSpeak and
  NLTK for pronunciation. The dependency metadata in `pyproject.toml` limits
  the package to the libraries those modules import.
- **Chunking.** `textsplit.split_and_recombine_text` cuts at sentence boundaries into
  chunks of about 200 characters (at most 300), respecting quotes. The first sentence is
  split off on its own so that speech starts as soon as possible.
- **Cache.** Each chunk's PCM is stored under a hash of engine, engine settings and text.
  Repeated phrases, re-runs of a presentation and `hal render` after `hal say` (or the
  reverse) cost nothing. The cache is a plain directory; delete it at will.
- **Format.** Always 24 kHz, mono, signed 16-bit little-endian. The phone, `afplay` and
  `hal render` all consume the same PCM.

---

## 6. Ears: speech to text

- **Model.** Whisper `large-v3-turbo` through `mlx-whisper` on the Mac GPU
  (`HAL_STT_MODEL`). English by default; `HAL_STT_LANG=auto` detects the language.
- **Loaded on demand.** The first `MIC_START` from the phone starts loading Whisper on
  the ears thread *while you are still talking*, and also warms the voice, since an answer
  usually follows.
- **Not every sound is speech.** Whisper invents text on near-silence, so before running
  it the daemon drops clips shorter than 0.4 s or quieter than an RMS of 0.0015, drops
  segments with `no_speech_prob ≥ 0.6`, and drops results that are only punctuation.
  An empty result just returns the phone to its previous state.
- **Format.** 16 kHz, mono, signed 16-bit little-endian, as the phone records it.

---

## 7. The phone link

### Finding each other

```mermaid
flowchart TB
    START(["Link loop"]) --> TOK{"token<br/>stored?"}
    TOK -- no --> WAIT["show 'not paired'<br/>sleep 1 s"] --> TOK
    TOK -- yes --> USB["connect 127.0.0.1:7979<br/>(500 ms timeout)"]
    USB -- "ok (adb reverse<br/>forwards it to the Mac)" --> SESS["session: HELLO → HELLO_OK,<br/>then frames until the socket closes"]
    USB -- refused --> NSD{"Bonjour found<br/>_hal._tcp?"}
    NSD -- yes --> WIFI["connect host:port<br/>(2 s timeout)"]
    WIFI -- ok --> SESS
    NSD -- no --> BACK["back off 0.5 → 4 s"]
    WIFI -- fail --> BACK
    SESS -- closed --> BACK
    BACK --> TOK
```

- **USB.** The daemon's `AdbWatcher` polls `adb devices` every 3 s. For each new serial
  that has the app installed (`pm path dev.podbay`), it runs
  `adb reverse tcp:7979 tcp:7979` and starts the lens activity. On the phone,
  `localhost:7979` then reaches the Mac. USB is always tried first: it is faster, needs no
  network and survives Wi-Fi trouble.
- **Wi-Fi.** While running, the daemon advertises `Hal on <hostname>` as `_hal._tcp` on
  port 7979 through the system mDNSResponder (`dns-sd -R`, a child process whose lifetime
  is the advertisement's). The phone discovers it with `NsdManager`.
- **Same protocol on both.** The daemon tells USB from Wi-Fi only by the peer address
  (loopback means `adb reverse`), for `hal status` and the label under the lens.
- **One phone at a time.** A new authenticated connection replaces the old one.

### Frames

Every frame is `type: u8`, `length: u32 big-endian`, `payload`. Payloads are JSON
objects, raw PCM, or empty. Frames over 4 MiB are rejected.

**Mac → phone**

| Type | Name | Payload | Effect on the phone |
|---|---|---|---|
| 1 | `WAKE` | | wake the screen (5 s wake lock), bring the lens to the front |
| 2 | `UTT_START` | `{id, rate}` | new utterance; if the screen was off, wait 400 ms so the first words aren't lost |
| 3 | `SENTENCE` | `{id, text}` | caption text for the PCM that follows |
| 4 | `PCM` | s16le 24 kHz mono, ≤ 200 ms | queue for playback |
| 5 | `UTT_END` | `{id}` | append a 300 ms silent tail, report `PLAYED` when the head passes it |
| 6 | `FLOOR` | `{session}` | show who receives your words (`→ session`) |
| 7 | `STATE` | `{state: idle\|thinking\|awaiting\|gone}` | eye animation and hint text |
| 8 | `STOP` | | silence now, drop everything queued |
| 9 | `USER_TEXT` | `{text, to}` | show what was heard and where it went (`to: null`: nobody listening) |
| 10 | `HELLO_OK` | `{}` | token accepted: connected |
| 11 | `EARS` | `{open}` | someone wants to hear you: hands-free may keep the microphone live |

**Phone → Mac**

| Type | Name | Payload | Effect on the daemon |
|---|---|---|---|
| 64 | `HELLO` | `{token, device}` | must be the first frame, within 5 s; wrong token closes the socket |
| 65 | `PLAYED` | `{id}` | resolves the blocking `hal say` |
| 66 | `TAP_STOP` | | interrupt (reserved; the current app interrupts through `MIC_START`) |
| 67 | `MIC_START` | | interrupt Hal if he is speaking, start loading Whisper and the voice |
| 68 | `MIC` | s16le 16 kHz mono, 20 ms | append to the recording |
| 69 | `MIC_END` | | transcribe, then route the text |
| 70 | `PING` | | every 5 s; the daemon drops a phone silent for 20 s |

The daemon is silent while idle, so the phone sets no read timeout: a clean daemon exit
sends `STATE gone` and closes the socket, and a Mac that vanished makes the next ping fail.

---

## 8. Phone side: the Android app

One activity, one foreground service, no AndroidX or other libraries: plain `Canvas`,
`AudioTrack` and `AudioRecord`. The APK is under a megabyte.

```mermaid
flowchart TB
    subgraph proc["app process"]
        subgraph main["main thread"]
            ACT["LensActivity<br/>full screen, over the lock screen,<br/>screen-on policy (1 s tick)"]
            VIEW["LensView<br/>draws every frame,<br/>gestures"]
        end
        SVC["HalService (foreground, mediaPlayback)<br/>frame dispatch, wake-up, prefs"]
        HAL[("Hal object<br/>@Volatile shared state")]
        subgraph threads["worker threads"]
            T1["hal-link: connect, read frames"]
            T2["hal-ping: PING every 5 s"]
            T3["sender: writes from the UI thread"]
            T4["hal-player: AudioTrack writes"]
            T5["hal-player-monitor: PLAYED, caption timing"]
            T6["hal-mic: AudioRecord, voice detection"]
        end
    end
    ACT -- starts --> SVC
    SVC --> T1 & T4 & T6
    T1 -- onFrame --> SVC
    SVC --> HAL
    T4 & T6 --> HAL
    HAL --> VIEW
    VIEW -- "tap / long press / double tap" --> SVC
```

### Components

- **`HalService`** keeps everything alive with the screen off: a foreground service of
  type `mediaPlayback` with a quiet notification ("Hal is watching"). It owns `Link`,
  `Player` and `Mic`, dispatches incoming frames, and handles `WAKE`: a screen wake lock
  with `ACQUIRE_CAUSES_WAKEUP` and an activity start (allowed from the background thanks
  to the "display over other apps" permission that `hal pair` grants).
- **`Link`** is the TCP client of [section 7](#7-the-phone-link). Sends from the UI
  thread are handed to a single-thread executor, since Android forbids network I/O there.
- **`Player`** streams PCM into a `MODE_STREAM` `AudioTrack` (usage media, content
  speech, so the hardware volume buttons control it). As it writes, it computes the
  loudness of every 20 ms block into a ring buffer; the lens reads the block under the
  **playback head**, so the glow follows what you hear, not what was received. It also
  records each sentence's frame span, so the caption can scroll in step with the voice,
  and the frame position of each utterance's end, to send `PLAYED` exactly when the
  head passes it. `stop()` bumps a generation counter, flushes and swaps in a new track.
- **`Mic`** records 16 kHz mono through the `VOICE_COMMUNICATION` source with the
  platform echo canceller and noise suppressor on, so Hal's own voice from the speaker
  is (almost) absent from the recording. See below for the voice detector.
- **`LensActivity`** shows the lens full screen and over the lock screen, takes the
  pairing token from the launching intent, and decides once a second whether to keep the
  screen on.
- **`LensView`** draws the eye (a port of the HalLensPainter, itself after simbo/HAL9000:
  layered radial gradients, a bloom, glass reflections, the CSS "breathing" keyframes),
  the microphone ring, the caption and the status lines.

### What the eye shows

```mermaid
stateDiagram-v2
    [*] --> NotPaired: no token
    NotPaired --> Asleep: hal pair
    Asleep --> Idle: connected (HELLO_OK)
    Idle --> Thinking: STATE thinking (voice loading, transcribing)
    Thinking --> Idle: STATE idle
    Idle --> Speaking: PCM playing
    Speaking --> Idle: playback done
    Idle --> Awaiting: STATE awaiting (hal ask open)
    Awaiting --> Listening: tap, or voice in hands-free
    Idle --> Listening: tap, or voice while armed
    Speaking --> Listening: tap or voice (barge-in)
    Listening --> Thinking: tap again, or 1.5 s silence (hands-free)
    Idle --> Asleep: daemon gone / link lost
    Speaking --> Asleep: link lost
```

| State | Eye | Ring | Text |
|---|---|---|---|
| not paired | dead black | | "not paired: run `hal pair` on the Mac" |
| asleep (daemon gone) | fades to a dead black eye | | "Hal is asleep" |
| idle | slow breathing with a nervous flicker | faint trace if hands-free is on | `→ session · usb` |
| thinking | faster pulse | | |
| awaiting (`hal ask`) | slow pulse | | "Hal awaits your answer. Tap to speak." |
| speaking | glow follows the voice's loudness | | scrolling caption |
| hands-free armed | | steady dim glow | |
| listening | glow follows your voice | bright, moves with your voice | "listening… tap when you are done" |
| heard | | | "“what you said” → session" for 8 s |

**Gestures:** tap to talk and tap again to send (a tap while Hal speaks silences him and
listens); long press toggles hands-free; double tap toggles subtitles. Both toggles are
stored on the phone.

**Screen policy:** with the daemon connected, the screen stays on while charging, while
listening, thinking or awaiting, and for 60 s after the last speech or touch; otherwise
Android's normal timeout applies. Speech arriving wakes the screen through `WAKE`.

### Hands-free voice detection

Transcription stays on the Mac; *detecting* that you started talking runs on the phone, so
barge-in needs no round trip.

```mermaid
flowchart TB
    LIVE{"microphone live?<br/>tap capture, or hands-free AND<br/>(EARS open OR Hal speaking)"}
    LIVE -- no --> OFF["release AudioRecord"]
    LIVE -- yes --> FR["read 20 ms frame, compute RMS"]
    FR --> CAP{"capturing?"}
    CAP -- yes --> SEND["send MIC frame"] --> END{"tap again, or<br/>1.5 s below silence level,<br/>or 120 s"}
    END -- yes --> MEND["send MIC_END"]
    CAP -- no --> THR["threshold = max(3.5 × floor, 0.004,<br/>8% of Hal's loudness at the playback head)"]
    THR --> CNT["voiced += 1 if RMS > threshold else −1<br/>keep 300 ms pre-roll"]
    CNT --> HIT{"voiced ≥ 8<br/>(~160 ms)"}
    HIT -- yes --> BARGE["stop Hal locally, send MIC_START<br/>+ the pre-roll"]
```

- The background **floor** adapts slowly to the room whenever the signal is quiet.
- The **echo term** raises the threshold while Hal speaks, so residue of his voice that
  the echo canceller leaves behind cannot trigger a capture.
- The microphone is only live while someone can hear you: a `hal listen` or an open
  `hal ask` (the daemon sends `EARS`), or Hal speaking (so you can interrupt him).
- The constants were tuned on one phone. Phones differ in microphone gain and echo
  cancellation quality; they live at the top of `Mic.kt` (`loop()`) if yours needs others.

### Android permissions

| Permission | Why | Granted by |
|---|---|---|
| `INTERNET`, `ACCESS_NETWORK_STATE` | the link | install |
| `CHANGE_WIFI_MULTICAST_STATE` | Bonjour discovery | install |
| `RECORD_AUDIO` | the microphone | `adb install -g` |
| `POST_NOTIFICATIONS` (13+) | the foreground-service notification | `adb install -g` |
| `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_MEDIA_PLAYBACK` (14+) | stay alive with the screen off | install |
| `WAKE_LOCK` | wake the screen for speech | install |
| `SYSTEM_ALERT_WINDOW` | bring the lens to the front from the background | `appops set … allow` in `hal pair` |

`hal pair` also puts the app on the battery-optimisation allow list
(`dumpsys deviceidle whitelist`) so Doze doesn't cut the link.

### Compatibility

`minSdk` 26 (Android 8.0), `targetSdk` 35. APIs newer than 26 are used behind version
checks with fallbacks: show-over-lock-screen (27, else window flags), typed foreground
service (29), the insets controller for immersive mode (30, else system UI flags), and the
`CONFIRM` haptic (30, else `VIRTUAL_KEY`). Android lint (`cd android && mise exec --
./gradlew lintDebug`) flags any new call above API 26 that lacks such a check.

---

## 9. End-to-end flows

### `hal say` (phone connected)

```mermaid
sequenceDiagram
    autonumber
    participant A as agent
    participant C as hal CLI
    participant D as daemon
    participant V as voice thread
    participant P as phone

    A->>C: hal say "text"
    C->>D: {"op":"say", …}
    D->>D: warm voice, enqueue Utt
    D->>P: FLOOR {session}
    D->>V: render chunk 1..n (all submitted)
    D->>P: STATE thinking (if voice cold)
    D->>P: WAKE, UTT_START {id}
    V-->>D: chunk 1 PCM
    D->>P: SENTENCE {text 1}, PCM × k
    Note over P: playback starts, caption scrolls,<br/>eye follows loudness
    V-->>D: chunk 2 PCM (rendered while 1 plays)
    D->>P: SENTENCE {text 2}, PCM × k
    D->>P: UTT_END {id}
    P-->>D: PLAYED {id} (head passed the tail)
    D-->>C: {"event":"done","final":true}
    C-->>A: exit 0
```

### `hal ask`

```mermaid
sequenceDiagram
    autonumber
    participant A as agent
    participant D as daemon
    participant P as phone
    participant U as user
    participant E as ears thread

    A->>D: ask "Shall I proceed?"
    D->>P: … speaks the question (as hal say, target phone)
    P-->>D: PLAYED
    D->>P: FLOOR {session}, STATE awaiting, EARS open
    U->>P: tap (or just talk, hands-free)
    P->>D: MIC_START, MIC × n
    D->>E: load Whisper (in parallel)
    U->>P: tap (or 1.5 s silence)
    P->>D: MIC_END
    D->>P: STATE thinking
    D->>E: transcribe
    E-->>D: "yes, go ahead"
    D->>P: USER_TEXT {text, to: session}, STATE idle, EARS closed
    D-->>A: {"event":"answer","text":"yes, go ahead"}
```

Tapping to talk while Hal is still asking cuts the question short; the daemon treats that
as the answer starting, not as an interruption.

### Hal mode: `hal listen` in the background

```mermaid
sequenceDiagram
    autonumber
    participant A as agent
    participant D as daemon
    participant P as phone

    A->>D: hal listen (background)
    D->>P: FLOOR {session} (if nobody had it), EARS open
    Note over P: hands-free: ring armed
    P->>D: MIC_START … MIC_END
    D-->>A: utterance "how are the tests?"
    Note over D: EARS stays open 3 s,<br/>so a restarted listen doesn't flap the mic
    A->>D: hal say "…" (answer)
    A->>D: hal listen (background, again)
```

### Barge-in

```mermaid
sequenceDiagram
    autonumber
    participant U as user
    participant P as phone
    participant D as daemon
    participant A as agent (hal say)

    D->>P: PCM … (Hal speaking)
    U->>P: starts talking (hands-free) or taps
    P->>P: Player.stop() at once
    P->>D: MIC_START + 300 ms pre-roll
    D->>D: interrupt(): clear queue, stop current
    D->>P: STOP
    D-->>A: interrupted (exit 2)
    P->>D: MIC … MIC_END
    D->>D: transcribe, route to the floor
```

---

## 10. Who hears what: routing and the floor

The **floor** is the session Hal last spoke for, or the first session that started
listening when nobody held it. Its name shows faintly under the lens. When a transcript
arrives, `route()` decides who gets it:

```mermaid
flowchart TB
    T["transcript"] --> EMPTY{"empty?"}
    EMPTY -- yes --> RESTORE["restore the phone's state"]
    EMPTY -- no --> ASK{"hal ask open?"}
    ASK -- yes --> ANS["answer the ask"]
    ASK -- no --> FL{"has the floor session<br/>ever listened?"}
    FL -- yes --> DEST["dest = floor"]
    FL -- no --> ANY{"any session<br/>listening now?"}
    ANY -- yes --> LAST["dest = the most recent one"]
    ANY -- no --> NOBODY["show '(nobody is listening)'"]
    DEST --> W{"its hal listen<br/>waiting?"}
    LAST --> W
    W -- yes --> DELIVER["resolve that listen"]
    W -- no --> INBOX["keep in the session's inbox<br/>for its next hal listen"]
```

The inbox covers the gap between two `hal listen` runs in Hal mode, so nothing you say
while the agent is busy answering gets lost.

---

## 11. Lifecycles

The process and the models have separate lifecycles: the small daemon stays up while
anyone might need it, while the big models come and go with use.

```mermaid
stateDiagram-v2
    state "Daemon process" as D {
        [*] --> Running: first connection to the socket (launchd)
        Running --> Running: clients connected, or speaking, or queue not empty
        Running --> Exiting: HAL_IDLE_MINUTES (15) after the last client left
        Exiting --> [*]: STATE gone to the phone, Bonjour withdrawn
    }
```

```mermaid
stateDiagram-v2
    state "Each model (voice, ears)" as M {
        [*] --> Unloaded
        Unloaded --> Loading: hal warm / say / render (voice),<br/>MIC_START (both)
        Loading --> Loaded
        Loaded --> Unloaded: HAL_MODEL_IDLE_MINUTES (15) unused
    }
```

- **launchd socket activation.** The LaunchAgent (`~/Library/LaunchAgents/local.podbay.plist`)
  declares the control socket under `Sockets`, has no `KeepAlive`, and runs
  `hal serve --launchd`. launchd creates the socket at login and starts the daemon on the
  first connection; the daemon takes the socket with `launch_activate_socket` (via ctypes).
  It only opens TCP :7979 and advertises Bonjour while running, so the phone shows a dead
  eye exactly when the daemon is gone.
- **One daemon.** A `flock` on `~/.local/state/podbay/daemon.lock` makes a second
  instance exit at once.
- **A long-lived `hal listen` keeps the daemon alive**, since it is a connected client.
- **Loading costs.** StyleTTS takes about 15 to 25 s to load cold; Whisper a few seconds.
  The lens shows "thinking" meanwhile, and `hal warm` (which the skill runs first) hides
  most of it.
- **Exit.** On SIGTERM or idle exit the daemon tells the phone `STATE gone`, stops
  `dns-sd`, and calls `os._exit(0)` rather than waiting for a render thread that may be
  stuck inside the GPU.

---

## 12. Security model

| Surface | Exposure | Protection |
|---|---|---|
| control socket | the Mac user only | Unix socket, mode 0600, in the user's state directory |
| phone port 7979 | all interfaces, while the daemon runs | the pairing token: the first frame must be `HELLO` with the right token (constant-time compare), within 5 s |
| pairing token | Mac: `~/.config/podbay/token` (0600); phone: app-private preferences | 24 random bytes, delivered only over USB (`adb shell am start --es token`) |
| `adb` | USB only | Android's own USB-debugging authorisation |

Known limits, accepted for a desk toy on a home network:

- **The Wi-Fi link is not encrypted.** Speech audio, transcripts and the token travel in
  clear TCP. Someone on the same network could listen in, or replay the token to
  impersonate the phone. Over USB the traffic never leaves the cable. Use USB, or a
  network you trust.
- **Being on the network is the only gate before the token check.** The daemon accepts
  TCP connections from anywhere that can reach the Mac; macOS asks once whether Python
  may accept incoming connections.
- `adb install -g` grants the microphone without a prompt, and the microphone is only
  ever opened when you tap or when hands-free is on *and* someone is listening (the ring
  shows it).

---

## 13. Configuration and files

Settings come from built-in defaults, overridden by `~/.config/podbay/config.env`
(`KEY=value` lines), overridden by the environment.

| Key | Default | Meaning |
|---|---|---|
| `HAL_ENGINE` | `styletts` | `styletts` or `piper` |
| `STYLETTS_STEPS` | `20` | diffusion steps: quality against speed |
| `STYLETTS_TEMPO` | `1.0` | > 1 speaks faster (ffmpeg `atempo`) |
| `PIPER_LENGTH_SCALE` | `0.92` | < 1 speaks faster |
| `HAL_STT_MODEL` | `mlx-community/whisper-large-v3-turbo` | any MLX Whisper repo |
| `HAL_STT_LANG` | `en` | or `auto` |
| `HAL_IDLE_MINUTES` | `15` | daemon exit after the last client |
| `HAL_MODEL_IDLE_MINUTES` | `15` | model unload after last use |
| `HAL_PORT` | `7979` | phone link port (the app has 7979 built in, see `Hal.kt`) |
| `ANDROID_HOME` | from mise | SDK whose `platform-tools/adb` is used; `hal install` records it for launchd |
| `ANDROID_SERIAL` | | which phone `hal pair` uses when several are connected |
| `HAL_SESSION` | directory name | session name for CLI calls (environment only) |
| `HAL_SOCKET` | `~/.local/state/podbay/hal.sock` | control socket (environment only) |
| `HAL_DEVICE` | `mps` if available | torch device for StyleTTS (environment only) |

`adb` is looked up as `$ANDROID_HOME/platform-tools/adb`, then `adb` on `PATH`, then
Android Studio's default SDK in `~/Library/Android/sdk`.

| Path | Contents |
|---|---|
| `~/.local/state/podbay/` | `hal.sock`, `daemon.log`, `daemon.lock` |
| `~/.local/share/podbay/` | `piper/` (fallback voice) |
| `~/.cache/huggingface/` | StyleTTS weights and configuration, Whisper model (default Hub cache) |
| `~/Library/Caches/podbay/` | rendered sentences (`<sha256>.pcm`) |
| `~/.config/podbay/` | `config.env`, `token` |
| `~/Library/LaunchAgents/local.podbay.plist` | the LaunchAgent |
| `~/bin/hal` | symlink to the CLI in the repo's `.venv` |
| `~/.claude/skills/hal`, `~/.agents/skills/hal` | symlinks to `skill/hal` |

---

## 14. Toolchain and build

```mermaid
flowchart LR
    MT["mise.toml + mise.lock"] --> PY["Python 3.12"] & UV["uv"] & JDK["JDK 21"] & GR["Gradle"] & CT["Android cmdline-tools<br/>(sets ANDROID_HOME)"]
    GP["android/gradle.properties<br/>hal.compileSdk, hal.buildTools"] --> SDKM["make sdk:<br/>sdkmanager installs platform,<br/>build-tools, platform-tools"]
    CT --> SDKM
    PY & UV --> VENV["make setup: uv sync → .venv<br/>(uv.lock), hal setup → models"]
    JDK & SDKM --> APK["make apk: ./gradlew assembleDebug<br/>→ app-debug.apk"]
    APK --> PAIR["make pair: adb install,<br/>permissions, token"]
```

- **Everything is pinned.** mise pins Python, uv, the JDK, Gradle and the Android
  command-line tools (exact versions and checksums in `mise.lock`); `uv.lock` pins the
  Python dependencies; `android/gradle.properties` pins the SDK platform and build tools;
  the Gradle wrapper pins Gradle and `build.gradle.kts` pins the Android Gradle Plugin.
  `platform-tools` (`adb`) is the exception: `sdkmanager` only offers its latest release.
- **uv uses mise's Python** (`UV_PYTHON_PREFERENCE=only-system`,
  `UV_PYTHON_DOWNLOADS=never` in `mise.toml`), so there is one Python on the machine for
  this project.
- **The Android SDK lives inside mise's install directory**, separate from any Android
  Studio SDK. The mise plugin adds `platform-tools` to `PATH` after `make sdk` installs it.
- **Model revisions.** `styletts.py` pins the tizerk/hal9000 revision used to generate
  the bundled profile. Piper and Whisper follow their default Hugging Face revisions.

---

## 15. Design decisions

| # | Question | Decision |
|---|---|---|
| 1 | General Mac speaker or Hal only? | **Hal only.** The daemon speaks text; there is no virtual audio device. |
| 2 | Phone app technology | **Native Kotlin**: one activity, a custom view, `AudioTrack`, no libraries. |
| 3 | Which phones | **Any Android phone from 8.0 (API 26).** Nothing model-specific; newer APIs behind version checks. |
| 4 | When the daemon runs | **Started on demand by launchd (socket activation), exits when idle.** `hal warm` preloads. |
| 5 | Client interface | **The `hal` CLI over a local socket, all Python** (a uv package). An agent skill teaches it; no MCP server. A CLI works from every agent that can run shell commands. |
| 6 | Agents | **One skill in the Agent Skills format**, linked into `~/.claude/skills` (Claude Code) and `~/.agents/skills` (Codex, Gemini CLI, OpenCode, Copilot CLI). |
| 7 | Concurrent speech | **FIFO queue.** `hal say` blocks until played; `--bg` returns once queued; `--interrupt` clears the queue and cuts off playback. |
| 8 | Phone absent | **`--target auto` (default) falls back to the Mac speakers**; `--target phone` fails, `--target mac` forces local playback. |
| 9 | Unplugged phone | **Wi-Fi via Bonjour**; USB (`adb reverse`) preferred when plugged in. Same protocol on both. |
| 10 | Network scope | **Same Wi-Fi only.** The phone needs a pairing token pushed once over USB (`hal pair`). The control socket never leaves the Mac. |
| 11 | Phone states | Speaking: full pulsing glow. Connected and silent: dim breathing; screen on while charging, off after 60 s on battery. Daemon gone: dead black eye. Speech arriving: `WAKE`, a short buffer, screen on over the lock screen. The phone's screen lock is turned off. |
| 12 | Voice engine | **StyleTTS 2 (tizerk/hal9000) on the Mac GPU**, Piper fallback. **Sentence-level streaming** (render n+1 while n plays). **Content-hash cache.** One render worker. |
| 13 | File output | **`hal render`** shares engine and cache with `hal say`; the presenter kit and MP3 export are clients of it rather than owning an engine copy. |
| 14 | When Hal speaks | **Only on request.** No hooks or automatic announcements. The skill runs `hal warm` when loaded. |
| 15 | Subtitles | **On by default**, as a caption that scrolls upward in step with the voice (spoken line glows red, past text fades above, upcoming waits below). Double tap toggles. |
| 16 | Talking back | **Tap to talk, tap again to send** (hold-to-talk was tried first and dropped). A tap while Hal speaks silences him and listens. |
| 17 | Hands-free | **Opt-in by long press**, persisted, shown by the ring (the ring always means "microphone open"). **Voice detection on the phone** (energy detector, adaptive floor, 300 ms pre-roll), so barge-in needs no round trip; **transcription on the Mac**. Microphone live only while someone can hear. **1.5 s of silence** ends a turn. Hal's own voice is kept out by the platform echo canceller. Other people in the room do trigger it: switch it off when busy. |
| 18 | Unprompted speech goes to | **The session Hal last spoke for** (shown under the lens). An open `hal ask` takes priority. |
| 19 | Speech recognition | **Whisper `large-v3-turbo` via MLX on the Mac**, loaded on the first push-to-talk. English by default. A minimum clip length and loudness keep Whisper from inventing text. |
| 20 | Idle shutdown vs. listeners | **Separate lifecycles** for the process and the models ([section 11](#11-lifecycles)). |
| 21 | Home screen | `adb install --install-reason 4` (user request) makes launchers place a new install on the home screen, as for Play Store installs; `make home` reinstalls to get there. |
| 22 | Toolchain | **Everything pinned through mise**, including the Android command-line tools and SDK, separate from Android Studio. |

---

## 16. Limits and out of scope

- **macOS on Apple Silicon only** on the Mac side: MLX Whisper, StyleTTS on MPS, launchd,
  `dns-sd`, `afplay`. A Linux port would need a systemd socket unit, Avahi, another
  Whisper backend and CUDA or CPU for StyleTTS.
- **One phone at a time**; the newest connection wins.
- **Same network only** for Wi-Fi; no relay, no Tailscale integration (though a routed
  network where Bonjour doesn't reach would work over USB).
- **Not encrypted over Wi-Fi** ([section 12](#12-security-model)).
- **No MCP server, no hooks, no virtual audio device**, and no persona text generated
  inside the daemon: agents write Hal's words themselves.
- **The voice detector's constants** are tuned for one phone; very quiet or very hot
  microphones may need adjusting.
