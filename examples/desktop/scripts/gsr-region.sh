#!/usr/bin/env bash
set -uo pipefail

# Same toggle as gsr-toggle.sh, but starts a region recording instead of a
# fullscreen one. Both share the gsr-recording state check.
source "$(dirname -- "$0")/gsr-common.sh"
gsr_require_cli

if gsr_recording; then
  gsr-ui-cli stop-record
else
  gsr-ui-cli toggle-record-region
fi
