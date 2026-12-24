#!/usr/bin/env bash
set -uo pipefail

# Start or stop a fullscreen recording through gsr-ui.
#
# The press asks for the opposite of what is actually recording, so a stale
# button state can never start a second recording or stop the wrong one.
source "$(dirname -- "$0")/gsr-common.sh"
gsr_require_cli

if gsr_recording; then
  gsr-ui-cli stop-record
else
  gsr-ui-cli start-record
fi
