# Every tool comes from mise.toml (pinned in mise.lock); see INSTALL.md.
MISE := mise exec --
HAL  := $(MISE) .venv/bin/hal
GRADLE_PROPS := android/gradle.properties
COMPILE_SDK  := $(shell sed -n 's/^hal.compileSdk=//p' $(GRADLE_PROPS))
BUILD_TOOLS  := $(shell sed -n 's/^hal.buildTools=//p' $(GRADLE_PROPS))

.PHONY: all tools sdk setup apk install pair home uninstall demo help
all: setup apk install pair   ## everything, for a first install

help:             ## list the targets
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

tools:            ## Python, uv, JDK, Gradle and Android command-line tools, from mise.toml
	mise install

sdk: tools        ## Android SDK packages (versions in android/gradle.properties); accepts the SDK licences
	yes | $(MISE) sdkmanager --licenses >/dev/null 2>&1 || true
	$(MISE) sdkmanager --install platform-tools "platforms;android-$(COMPILE_SDK)" "build-tools;$(BUILD_TOOLS)"

setup: tools      ## Python env + models (StyleTTS hal9000, Piper, Whisper)
	$(MISE) uv sync
	$(HAL) setup

apk: sdk          ## build the phone app
	cd android && $(MISE) ./gradlew assembleDebug -q

install:          ## LaunchAgent, ~/bin/hal, the hal skill for Claude Code and ~/.agents/skills
	$(HAL) install

pair: apk         ## install the app on the USB phone and hand it the token (SERIAL=... picks one)
	$(HAL) pair $(if $(SERIAL),--serial $(SERIAL))

home: apk         ## reinstall the app from scratch so its icon lands on the home screen, then pair
	$(HAL) pair --fresh $(if $(SERIAL),--serial $(SERIAL))

uninstall:        ## remove what install added (the phone app stays)
	$(HAL) uninstall

demo:             ## record docs/hal-demo.mp4 + docs/hal.png from the phone (needs scrcpy, Android 13+)
	$(MISE) scripts/record-demo.sh
