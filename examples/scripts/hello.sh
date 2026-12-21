#!/usr/bin/env bash
set -uo pipefail

# Example recipe script. `just` runs this with <config dir> as the working
# directory, so `sounds/`, `scripts/` and the justfile are all next to it.
# Whatever it prints shows up in a dialog on the phone, because the button
# sets `notice = true`.
printf 'Hello from pokadot!\n'
printf 'Recipe scripts live in <config dir>/scripts/.\n'
