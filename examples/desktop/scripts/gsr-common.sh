#!/usr/bin/env bash
set -uo pipefail

# Shared helpers for the gsr-ui recipes. Source this from the other scripts.
#
# gsr-ui (gpu-screen-recorder-ui) owns the recording state; `gsr-ui-cli` talks
# to the running gsr-ui instance over its socket, so these work with the gsr-ui
# window hidden. Keep gsr-ui running as a user service / autostart entry.
#
# `gpu-screen-recorder` is spawned by gsr-ui and writes a `Video_<date>.<ext>`
# file while recording. Replay and stream runs have no `Video_` output, so the
# check stays off for them. The bracket in the pattern keeps pgrep from matching
# this script's own command line.

gsr_require_cli() {
  if command -v gsr-ui-cli >/dev/null 2>&1; then
    return 0
  fi
  printf 'gsr-ui-cli not found; install gpu-screen-recorder-ui\n' >&2
  exit 1
}

gsr_recording() {
  pgrep -af 'gpu-screen-record[e]r' 2>/dev/null | grep -qE -- '-o .*Video_'
}
