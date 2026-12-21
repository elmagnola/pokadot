#!/usr/bin/env bash
set -uo pipefail

# "on" means muted: pactl answers "yes" while the default source is muted
# (needs the PulseAudio-compatible server: PipeWire's pipewire-pulse or
# PulseAudio).
pactl get-source-mute @DEFAULT_SOURCE@ | grep -q yes
