"""hal setup | install | uninstall | pair."""
from contextlib import contextmanager
import fcntl
import os
import plistlib
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config

REPO = Path(__file__).resolve().parents[2]
PLIST = Path.home() / f"Library/LaunchAgents/{config.LAUNCHD_LABEL}.plist"
DOMAIN = f"gui/{os.getuid()}"
JOB = f"{DOMAIN}/{config.LAUNCHD_LABEL}"
BIN_LINK = Path.home() / "bin/hal"
# Claude Code reads ~/.claude/skills; Codex, Gemini CLI, OpenCode and Copilot CLI read ~/.agents/skills
SKILL_LINKS = (Path.home() / ".claude/skills/hal", Path.home() / ".agents/skills/hal")
APK = REPO / "android/app/build/outputs/apk/debug/app-debug.apk"
ESPEAK_LIB = Path("/opt/homebrew/lib/libespeak-ng.dylib")


def _run(*cmd, check=True, secret: str = "", **kw) -> subprocess.CompletedProcess:
    line = " ".join(map(str, cmd))
    print("+", line.replace(secret, "<token>") if secret else line)
    return subprocess.run([str(c) for c in cmd], check=check, **kw)


def _fetch(url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run("curl", "-SfL", "-o", dest.with_suffix(".part"), url)
    dest.with_suffix(".part").rename(dest)


def setup(args) -> None:
    if not shutil.which("espeak-ng"):
        sys.exit("install espeak-ng first: brew install espeak-ng")
    import nltk
    from huggingface_hub import snapshot_download
    from . import styletts

    print("+ fetch", styletts.REPO)
    styletts.model_files(local_files_only=False)
    if not nltk.tokenize.punkt_model_available():
        nltk.download("punkt_tab", raise_on_error=True)
    for name in ("hal.onnx", "hal.onnx.json"):
        _fetch(f"{config.PIPER_URL}/{name}", config.PIPER_MODEL.parent / name)
    print("+ fetch", config.settings()["HAL_STT_MODEL"])
    snapshot_download(config.settings()["HAL_STT_MODEL"])
    print("models ready")


@contextmanager
def daemon_lifecycle():
    config.STATE.mkdir(parents=True, exist_ok=True)
    with (config.STATE / "lifecycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _agent_loaded() -> bool:
    if not shutil.which("launchctl"):
        return False
    result = subprocess.run(["launchctl", "print", JOB], capture_output=True)
    return result.returncode == 0


def load_agent(*, resume: bool = False) -> None:
    if PLIST.exists() and not _agent_loaded():
        if resume:
            _run("launchctl", "enable", JOB)
        _run("launchctl", "bootstrap", DOMAIN, PLIST)


def unload_agent() -> None:
    if not _agent_loaded():
        return
    _run("launchctl", "bootout", JOB)
    # bootout can return before launchd finishes removing the job.
    deadline = time.monotonic() + 5
    while _agent_loaded():
        if time.monotonic() >= deadline:
            sys.exit("hal: the LaunchAgent is still loaded")
        time.sleep(0.1)


def install(args) -> None:
    hal = Path(sys.executable).parent / "hal"
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONUNBUFFERED": "1"}
    if ESPEAK_LIB.exists():
        env["PHONEMIZER_ESPEAK_LIBRARY"] = str(ESPEAK_LIB)
    if config.settings()["ANDROID_HOME"]:  # launchd has no mise: remember which SDK's adb to use
        env["ANDROID_HOME"] = config.settings()["ANDROID_HOME"]
    plist = {
        "Label": config.LAUNCHD_LABEL,
        "ProgramArguments": [str(hal), "serve", "--launchd"],
        # no KeepAlive: launchd starts the daemon on the first connection, and it exits when idle
        "Sockets": {"Control": {"SockPathName": str(config.SOCKET), "SockPathMode": 0o600}},
        "EnvironmentVariables": env,
        "StandardOutPath": str(config.LOG),
        "StandardErrorPath": str(config.LOG),
        "ProcessType": "Interactive",
    }
    with daemon_lifecycle():
        unload_agent()
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps(plist))
        if not config.DAEMON_STOPPED.exists():
            load_agent()
        for link, target in ((BIN_LINK, hal), *((l, REPO / "skill/hal") for l in SKILL_LINKS)):
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(target)
            print(f"{link} -> {target}")
    print("installed; `hal status` to check")


def uninstall(args) -> None:
    with daemon_lifecycle():
        unload_agent()
        for p in (PLIST, BIN_LINK, *SKILL_LINKS):
            if p.is_symlink() or p.exists():
                p.unlink()
                print("removed", p)


def pair(args) -> None:
    adb = config.adb()
    out = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True, check=True).stdout
    phones = {l.split()[0]: l for l in out.splitlines()[1:] if len(l.split()) > 1 and l.split()[1] == "device"}
    want = args.serial or config.settings()["ANDROID_SERIAL"]
    if want and want not in phones:
        sys.exit(f"no phone {want} on USB; connected:\n" + ("\n".join(phones.values()) or "  none"))
    if not want and len(phones) != 1:
        sys.exit("connect one phone with USB debugging allowed; adb sees:\n" + out.strip() if not phones else
                 "several phones connected: pick one with --serial (or ANDROID_SERIAL)\n" + "\n".join(phones.values()))
    s, pkg = want or next(iter(phones)), config.ANDROID_PACKAGE
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not config.TOKEN_FILE.exists():
        config.TOKEN_FILE.write_text(secrets.token_urlsafe(24) + "\n")
    os.chmod(config.TOKEN_FILE, 0o600)
    apk = Path(args.apk) if args.apk else APK
    if not apk.exists():
        sys.exit(f"{apk} missing: build it with `make apk`")
    if args.fresh:  # the launcher only adds icons for new installs; this drops the app's saved state
        _run(adb, "-s", s, "uninstall", pkg, check=False)
    # -g grants the microphone and notifications; install reason 4 ("user") makes the launcher
    # put a new install on the home screen, as it does for Play Store installs
    _run(adb, "-s", s, "install", "-r", "-g", "--install-reason", "4", apk)
    for cmd in (["appops", "set", pkg, "SYSTEM_ALERT_WINDOW", "allow"],     # may wake the screen from the background
                ["dumpsys", "deviceidle", "whitelist", f"+{pkg}"]):        # no battery optimisation
        _run(adb, "-s", s, "shell", *cmd, check=False)
    port = config.settings()["HAL_PORT"]
    tok = config.TOKEN_FILE.read_text().strip()
    _run(adb, "-s", s, "reverse", f"tcp:{port}", f"tcp:{port}")
    _run(adb, "-s", s, "shell", "am", "start", "-n", f"{pkg}/.LensActivity",
         "--es", "token", tok, capture_output=True, secret=tok)
    print("paired; the app connects over USB now and over Wi-Fi when unplugged")
