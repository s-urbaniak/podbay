#!/bin/sh
# Records docs/hal-demo.mp4 and the screenshot docs/hal.png: the phone's screen and sound
# while Hal speaks docs/hal-demo.txt. Needs a phone connected over USB with Android 13+
# (audio capture) and scrcpy (brew install scrcpy); runs inside `mise exec` for adb.
# GitHub plays only videos uploaded through its web editor, so the README embeds an
# uploaded copy: drag a new hal-demo.mp4 into the README editor to replace it.
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

hal=.venv/bin/hal
"$hal" render docs/hal-demo.txt "$tmp/line.wav" >/dev/null   # warm the cache: no "thinking" pause
adb shell input keyevent KEYCODE_WAKEUP
sleep 1

scrcpy --no-window --no-playback --no-control --record="$tmp/raw.mp4" \
  --audio-source=playback --audio-dup --video-bit-rate=12M >"$tmp/scrcpy.log" 2>&1 &
rec=$!
sleep 3
"$hal" say --session podbay - <docs/hal-demo.txt
sleep 2.5
kill -TERM "$rec"   # background jobs ignore SIGINT in sh; scrcpy finalises the file on TERM too
wait "$rec" || true

# speech bounds, from the recorded audio
bounds=$(ffmpeg -hide_banner -nostats -i "$tmp/raw.mp4" -vn -af silencedetect=noise=-45dB:d=1.5 -f null - 2>&1 |
  awk '/silence_end/ && !s {s=$5} /silence_start/ {e=$5} END {print s, e}')
start=$(echo "$bounds" | awk '{v=$1-1.2; print (v<0?0:v)}')
dur=$(echo "$bounds" | awk -v s="$start" '{print $2-s+3}')
fade=$(echo "$dur" | awk '{print $1-1.2}')

# the phone tags its video as YCgCo, which ffmpeg can't convert: retag it as BT.709
fix="setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
# keep the eye and the caption: the band from 15.6% to 88.5% of the screen height
crop="crop=iw:trunc(ih*0.729/2)*2:0:trunc(ih*0.156)"
ffmpeg -hide_banner -loglevel error -y -ss "$start" -t "$dur" -i "$tmp/raw.mp4" \
  -vf "$fix,$crop,scale=720:-2,fps=30,fade=t=in:st=0:d=0.6,fade=t=out:st=$fade:d=1.2,format=yuv420p" \
  -af "afade=t=in:st=0:d=0.3,afade=t=out:st=$fade:d=1.2" \
  -c:v libx264 -preset slow -crf 24 -profile:v high -colorspace bt709 -color_primaries bt709 -color_trc bt709 \
  -c:a aac -b:a 128k -ar 48000 -movflags +faststart docs/hal-demo.mp4
ffmpeg -hide_banner -loglevel error -y -ss "$(echo "$start" | awk '{print $1+18}')" -i "$tmp/raw.mp4" \
  -vf "$fix,$crop" -frames:v 1 docs/hal.png
ls -la docs/hal-demo.mp4 docs/hal.png
