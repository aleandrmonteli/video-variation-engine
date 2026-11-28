#!/usr/bin/env bash
# Generate synthetic, freely usable test media (FFmpeg test pattern + sine tone).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p media
ffmpeg -v error -y -f lavfi -i testsrc2=size=1280x720:rate=30:duration=6 \
  -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=6" -ac 2 \
  -c:v libx264 -pix_fmt yuv420p -c:a aac \
  -metadata title="Sample" -metadata artist="Example Author" -metadata copyright="CC0" \
  media/sample.mp4
echo "Wrote examples/media/sample.mp4"
