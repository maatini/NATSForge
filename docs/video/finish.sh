#!/bin/sh
set -eu
ffmpeg -v error -y -i build/bild.mp4 -i build/mix.wav -i dist/NATSForge.de.srt \
  -map 0:v -map 1:a -map 2:s -c:v copy -c:a aac -b:a 160k -c:s mov_text \
  -metadata title="NATSForge – Die vierte Pause" \
  -metadata:s:a:0 language=deu -metadata:s:s:0 language=deu \
  -disposition:s:0 0 -movflags +faststart dist/NATSForge.mp4
node check.mjs
