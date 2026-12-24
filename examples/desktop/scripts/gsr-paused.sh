#!/usr/bin/env bash
set -uo pipefail
umask 077

# Pause detection for gsr-ui recordings.
#
# Authoritative path: gpu-screen-recorder logs "gsr info: Paused"/"Unpaused" to
# the user journal the moment it handles SIGUSR2. gsr-ui sends that signal for
# gsr-ui-cli toggle-pause and for its own pause hotkey/UI, so the journal is the
# real state regardless of output flush cadence or file size. That matters
# because the muxer flushes only every ~2 s, and a recording paused within the
# first second can sit at an 80-byte header forever.
#
# Fallback when the journal has no entries for the recorder (no systemd user
# journal, or a recorder launched outside it): output-growth hysteresis. 3 s
# without growth is paused (the flush gap is ~2 s); 64 KiB of sustained growth
# resumes. No post-resume hold-off, so a quick pause after a resume still
# registers. Idle, ambiguous and inspection failures exit nonzero.
readonly PAUSE_AFTER_SECONDS=3
readonly RESUME_GROWTH_BYTES=65536

state_dir="${XDG_RUNTIME_DIR:-/tmp}/pokadot-gsr"
state_file="$state_dir/paused.state"
mkdir -p -m 700 "$state_dir" || exit 1
exec 9>"$state_dir/paused.lock" || exit 1
flock -x 9 || exit 1

pids=()
starts=()
outputs=()
while read -r pid; do
  [[ $pid =~ ^[0-9]+$ && -r /proc/$pid/cmdline && -r /proc/$pid/stat ]] || continue
  argv=()
  mapfile -d '' -t argv < "/proc/$pid/cmdline"
  ((${#argv[@]})) || continue
  [[ ${argv[0]##*/} == gpu-screen-recorder ]] || continue

  # Field 22 is the process start time. Strip pid+comm first because comm may
  # contain spaces; after that, field 22 is array index 19 (field 3 is index 0).
  proc_stat=$(<"/proc/$pid/stat") || continue
  proc_stat=${proc_stat##*) }
  read -r -a proc_fields <<< "$proc_stat"
  ((${#proc_fields[@]} >= 20)) || continue
  start_time=${proc_fields[19]}
  [[ $start_time =~ ^[0-9]+$ ]] || continue

  output=""
  for ((i = 1; i + 1 < ${#argv[@]}; i++)); do
    if [[ ${argv[i]} == -o ]]; then
      output=${argv[i + 1]}
      break
    fi
  done
  [[ -n $output && ${output##*/} == Video_* ]] || continue
  if [[ $output != /* ]]; then
    cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null) || continue
    output=$cwd/$output
  fi
  if [[ -f $output ]]; then
    pids+=("$pid")
    starts+=("$start_time")
    outputs+=("$output")
  fi
done < <(pgrep -f 'gpu-screen-record[e]r' 2>/dev/null)

if ((${#outputs[@]} == 0)); then
  rm -f "$state_file"
  exit 1
fi
((${#outputs[@]} == 1)) || exit 1

pid=${pids[0]}
start_time=${starts[0]}
output=${outputs[0]}
metadata=$(stat -c '%s %i %Y' -- "$output" 2>/dev/null) || exit 1
read -r size inode modified <<< "$metadata"
[[ $size =~ ^[0-9]+$ && $inode =~ ^[0-9]+$ && $modified =~ ^[0-9]+$ ]] || exit 1
now=$(date +%s) || exit 1
((modified <= now)) || modified=$now
identity="$pid:$start_time:$inode:$output"

# The recorder's journal carries every pause/unpause. A process with no pause
# lines since it started is active. Empty output means the journal is not
# available for this process; fall through to the growth heuristic.
journal_state=""
if command -v journalctl >/dev/null 2>&1; then
  uptime=$(cut -d' ' -f1 /proc/uptime 2>/dev/null)
  clk_tck=$(getconf CLK_TCK 2>/dev/null || echo 100)
  if [[ $uptime =~ ^[0-9]+\.?[0-9]*$ && $clk_tck =~ ^[0-9]+$ && $clk_tck -gt 0 ]]; then
    uptime=${uptime%.*}
    start_epoch=$((now - (uptime - start_time / clk_tck) - 2))
    journal=$(journalctl --user _PID="$pid" -b --since "@$start_epoch" \
      --no-pager -o cat 2>/dev/null)
  else
    journal=$(journalctl --user _PID="$pid" -b --no-pager -o cat 2>/dev/null)
  fi
  if [[ -n $journal ]]; then
    last_pause=$(grep -E 'gsr info: (Unpaused|Paused)$' <<<"$journal" | tail -n 1)
    if [[ $last_pause == 'gsr info: Paused' ]]; then
      journal_state=paused
    else
      journal_state=active
    fi
  fi
fi

paused=0
last_size=$size
last_growth=$modified
paused_growth=0
if [[ $journal_state == paused ]]; then
  paused=1
elif [[ $journal_state != active ]]; then
  # Fallback: output-growth hysteresis.
  if [[ -f $state_file ]]; then
    saved=()
    mapfile -t saved < "$state_file"
    if ((${#saved[@]} >= 5)) && [[ ${saved[0]} == "$identity" ]] &&
       [[ ${saved[1]} =~ ^[01]$ && ${saved[2]} =~ ^[0-9]+$ &&
          ${saved[3]} =~ ^[0-9]+$ && ${saved[4]} =~ ^[0-9]+$ ]]; then
      paused=${saved[1]}
      last_size=${saved[2]}
      last_growth=${saved[3]}
      paused_growth=${saved[4]}
    fi
  fi

  if ((size > last_size)); then
    growth=$((size - last_size))
    if ((paused)); then
      # Growth separated by a long quiet gap is not sustained recorder output.
      ((now - last_growth <= PAUSE_AFTER_SECONDS)) || paused_growth=0
      paused_growth=$((paused_growth + growth))
      last_growth=$modified
      if ((paused_growth >= RESUME_GROWTH_BYTES)); then
        paused=0
        paused_growth=0
      fi
    else
      last_growth=$modified
    fi
  elif ((size < last_size)); then
    paused=0
    last_growth=$modified
    paused_growth=0
  elif ((!paused)); then
    # While active, even a metadata write proves the output is not paused. Use
    # the actual mtime so a poll arriving just after a write adds no extra delay.
    last_growth=$modified
  fi
  last_size=$size

  if ((!paused && now >= last_growth && now - last_growth >= PAUSE_AFTER_SECONDS)); then
    paused=1
    paused_growth=0
  fi
fi

temporary="$state_file.$$"
trap 'rm -f "$temporary"' EXIT
printf '%s\n' "$identity" "$paused" "$size" "$last_growth" "$paused_growth" > "$temporary"
mv -f "$temporary" "$state_file"
trap - EXIT
((paused))
