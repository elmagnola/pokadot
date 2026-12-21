#!/usr/bin/env bash
set -uo pipefail

# Example recipe that stays alive for five seconds, so a `tracked` state check
# has something to watch. Touches nothing.
sleep 5
