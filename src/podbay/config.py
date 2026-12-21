"""Paths and settings. Stdlib only: the CLI imports this on every call."""
import os
import shutil
from pathlib import Path

HOME = Path.home()
STATE = HOME / ".local/state/podbay"      # control socket, logs
DATA = HOME / ".local/share/podbay"       # models
CACHE = HOME / "Library/Caches/podbay"    # rendered sentences
CONFIG_DIR = HOME / ".config/podbay"

SOCKET = Path(os.environ.get("HAL_SOCKET", STATE / "hal.sock"))
LOG = STATE / "daemon.log"
DAEMON_LOCK = STATE / "daemon.lock"
DAEMON_STOPPED = STATE / "daemon.stopped"
CONFIG_FILE = CONFIG_DIR / "config.env"
TOKEN_FILE = CONFIG_DIR / "token"

STYLETTS_SRC = DATA / "hal9000/src"
STYLETTS_PTH = STYLETTS_SRC / "StyleTTS/Models/hal9000.pth"
STYLETTS_REPO = "https://github.com/tizerk/hal9000"
STYLETTS_PTH_URL = "https://huggingface.co/tizerk/hal9000/resolve/main/hal9000.pth?download=true"
PIPER_MODEL = DATA / "piper/hal.onnx"
PIPER_URL = "https://huggingface.co/campwill/HAL-9000-Piper-TTS/resolve/main"

ANDROID_PACKAGE = "dev.podbay"
LAUNCHD_LABEL = "local.podbay"

DEFAULTS = {
    "HAL_ENGINE": "styletts",          # styletts | piper
    "STYLETTS_STEPS": "20",            # diffusion steps (quality vs. speed)
    "STYLETTS_TEMPO": "1.0",           # >1 faster (ffmpeg atempo)
    "PIPER_LENGTH_SCALE": "0.92",      # <1 faster
    "HAL_STT_MODEL": "mlx-community/whisper-large-v3-turbo",
    "HAL_STT_LANG": "en",              # or "auto"
    "HAL_IDLE_MINUTES": "15",          # daemon exits this long after the last client left
    "HAL_MODEL_IDLE_MINUTES": "15",    # each model unloads this long after its last use
    "HAL_PORT": "7979",                # phone link (USB via adb reverse, Wi-Fi via Bonjour)
    "HAL_HUM": "on",                   # loop the ship's hum on the phone while Hal is "thinking"
    "HAL_HUM_FILE": "",                # optional WAV to use as the hum instead of the synthesized one
    "ANDROID_HOME": "",                # SDK with platform-tools/adb; mise sets it, `hal install` records it
    "ANDROID_SERIAL": "",              # which phone `hal pair` uses when several are plugged in
}


def settings() -> dict[str, str]:
    """Defaults, overridden by config.env, overridden by the environment."""
    s = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        for line in CONFIG_FILE.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                s[k.strip()] = v.strip().strip('"')
    s.update({k: v for k, v in os.environ.items() if k in DEFAULTS})
    return s


def adb() -> str:
    """$ANDROID_HOME's adb, else adb on PATH, else Android Studio's default SDK."""
    home = settings()["ANDROID_HOME"]
    if home and (Path(home) / "platform-tools/adb").exists():
        return str(Path(home) / "platform-tools/adb")
    return shutil.which("adb") or str(HOME / "Library/Android/sdk/platform-tools/adb")
