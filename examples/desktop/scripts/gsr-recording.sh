#!/usr/bin/env bash
set -uo pipefail

# "on" while gsr-ui's recorder child is writing a Video_* file (recording),
# off for replay and stream runs. See gsr-common.sh for the detection details.
source "$(dirname -- "$0")/gsr-common.sh"
gsr_recording
