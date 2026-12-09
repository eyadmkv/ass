#!/usr/bin/env bash
# Rebuild the demo .ass files and the mp3 listening copies from the source clips.
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p demo/listen
for track in goldberg_aria cuddle_up_blues; do
  for profile in mild heavy; do
    python3 ass.py encode "demo/${track}_10s.mp3" "demo/${track}_${profile}.ass" --profile "$profile"
    python3 ass.py decode "demo/${track}_${profile}.ass" "demo/listen/${track}_${profile}.mp3" > /dev/null
  done
done
echo "done"
