#!/usr/bin/env bash
set -uo pipefail

if [ "$#" -ne 1 ]; then
  printf 'usage: play-sound.sh <clip>\n' >&2
  exit 2
fi

clip=$1
case "$clip" in
  /*|..|../*|*/..|*/../*)
    printf 'clip must be a relative path inside the config dir: %s\n' "$clip" >&2
    exit 2
    ;;
esac

case "${clip,,}" in
  *.ogg|*.mp3|*.m4a|*.wav|*.flac) ;;
  *)
    printf 'unsupported audio format: %s\n' "$clip" >&2
    exit 2
    ;;
esac

if [ ! -f "$clip" ] || [ ! -r "$clip" ]; then
  printf 'clip not found or unreadable: %s\n' "$clip" >&2
  exit 1
fi

if command -v pw-play >/dev/null 2>&1; then
  exec pw-play "$clip"
fi
if command -v paplay >/dev/null 2>&1; then
  exec paplay "$clip"
fi
printf 'neither pw-play nor paplay found\n' >&2
exit 1
