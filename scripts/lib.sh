#!/usr/bin/env bash
# Shared helpers for the bash subcommands of bin/pokadot (start, stop,
# uninstall). The Python CLI does not source this file.

# Usage text for the bash subcommands of bin/pokadot.
usage_start() {
  cat <<'EOF'
Install and start pokadot for the current user.

If the config directory or the systemd unit files are missing, this runs
`bin/pokadot init` first. An existing config is never overwritten.

Then it reloads the systemd user manager and enables and starts
pokadot.service, pokadot-tunnel.service and pokadot-tray.service.

Options:
  --config-dir PATH    config directory (default: ~/.config/pokadot)
  --help, -h           show this help
EOF
}

usage_stop() {
  cat <<'EOF'
Stop pokadot for the current user.

Stops and disables pokadot.service, pokadot-tunnel.service and
pokadot-tray.service. The systemd unit files are left in place; use
`bin/pokadot uninstall` to remove them as well.

Options:
  --config-dir PATH    config directory (default: ~/.config/pokadot)
  --help, -h           show this help
EOF
}

usage_toggle() {
  cat <<'EOF'
Toggle pokadot for the current user: start if stopped, stop if running.

If the config directory or the systemd unit files are missing, this runs
`bin/pokadot init` first. An existing config is never overwritten.

Then it checks the current state of the services and either starts or stops them.

Options:
  --config-dir PATH    config directory (default: ~/.config/pokadot)
  --help, -h           show this help
EOF
}

# Install pokadot (init if needed, validate) and enable+start the user services.
# Combined logic: init if needed, validate, then enable and start each unit independently.
pokadot_start() {
  local config_dir=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --config-dir)
        [ "$#" -ge 2 ] || die "--config-dir needs a path"
        config_dir="$2"
        shift 2
        ;;
      --help | -h)
        usage_start
        return 0
        ;;
      *)
        die "unknown argument: $1 (see --help)"
        ;;
    esac
  done
  config_dir="${config_dir:-$(pokadot_default_config_dir)}"

  pokadot_systemd_available || die "systemctl is not available (is there a systemd user session?)"

  pokadot_prepare_install "$config_dir"

  notice "enabling and starting pokadot user services"
  systemctl --user daemon-reload
  start_failed=0
  pokadot_start_units || start_failed=1

  if [ "$start_failed" -ne 0 ]; then
    warn "some pokadot services did not start; inspect them with:"
    say "    journalctl --user -u pokadot.service -u pokadot-tunnel.service -u pokadot-tray.service -n 50"
    say "    ${repo_root}/bin/pokadot validate"
    die "pokadot did not fully start"
  fi

  notice "pokadot is running"
  say "    deck:   ${repo_root}/bin/pokadot url"
  say "    status: ${repo_root}/bin/pokadot status"
  say "    phone:  USB debugging on, cable plugged in, 'Allow USB debugging' accepted"
  return 0
}

# Toggle the pokadot user services: start if stopped, stop if running.
pokadot_toggle() {
  local config_dir=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --config-dir)
        [ "$#" -ge 2 ] || die "--config-dir needs a path"
        config_dir="$2"
        shift 2
        ;;
      --help | -h)
        usage_toggle
        return 0
        ;;
      *)
        die "unknown argument: $1 (see --help)"
        ;;
    esac
  done
  config_dir="${config_dir:-$(pokadot_default_config_dir)}"

  pokadot_systemd_available || die "systemctl is not available (is there a systemd user session?)"

  pokadot_prepare_install "$config_dir"

  # Check if core units are running
  if pokadot_core_units_on; then
    notice "pokadot is running; stopping services"
    pokadot_stop_units
    systemctl --user daemon-reload 2>/dev/null || true
    notice "pokadot stopped"
  else
    notice "pokadot is stopped; starting services"
    systemctl --user daemon-reload
    pokadot_start_units || warn "some pokadot services did not start; inspect with journalctl --user -u pokadot.service -u pokadot-tunnel.service -u pokadot-tray.service"
    notice "pokadot started"
    say "    deck:   ${repo_root}/bin/pokadot url"
    say "    status: ${repo_root}/bin/pokadot status"
  fi
  return 0
}

usage_uninstall() {
  cat <<'EOF'
Remove pokadot for the current user: stop the services, delete the unit files,
delete the launcher entries and optionally delete the config data. Your config
is kept by default so you can reinstall without redoing it.

Asks whether to delete the config data at ~/.config/pokadot/ ([y/N], default
keep), then:
  - stops and disables the pokadot systemd user services (if present)
  - deletes the service unit files from ~/.config/systemd/user/
  - deletes the KDE/XDG launcher entries
  - runs `systemctl --user daemon-reload`

Options:
  --purge, -p          delete the config directory without asking
  --keep-config, -k    keep the config directory without asking
  --config-dir PATH    config directory (default: ~/.config/pokadot)
  --help, -h           show this help

This only affects the current user's session (systemd user units). It does not
remove packages you installed separately (python-aiohttp, android-tools, ...)
and it does not touch the checkout.
EOF
}

# Stop and disable the pokadot user services.
# Combined logic: disable and stop each unit, then reload the systemd user manager.
pokadot_stop() {
  local config_dir=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --config-dir)
        [ "$#" -ge 2 ] || die "--config-dir needs a path"
        config_dir="$2"
        shift 2
        ;;
      --help | -h)
        usage_stop
        return 0
        ;;
      *)
        die "unknown argument: $1 (see --help)"
        ;;
    esac
  done
  config_dir="${config_dir:-$(pokadot_default_config_dir)}"

  if pokadot_systemd_available; then
    notice "stopping and disabling pokadot user services"
    pokadot_stop_units
    systemctl --user daemon-reload 2>/dev/null || true
  else
    warn "systemctl is not available; skipping the service step"
  fi
  return 0
}

# Remove the user services, units, launchers and (on request) the config dir.
pokadot_uninstall() {
  local config_dir
  config_dir="$(pokadot_default_config_dir)"
  local decision=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --purge | -p)
        decision="yes"
        shift
        ;;
      --keep-config | -k)
        decision="no"
        shift
        ;;
      --config-dir)
        [ "$#" -ge 2 ] || die "--config-dir needs a path"
        config_dir="$2"
        shift 2
        ;;
      --help | -h)
        usage_uninstall
        return 0
        ;;
      *)
        die "unknown argument: $1 (see --help)"
        ;;
    esac
  done

  if [ -z "$decision" ]; then
    if pokadot_confirm_remove_config "$config_dir"; then
      decision="yes"
    else
      decision="no"
    fi
  fi

  if pokadot_systemd_available; then
    notice "stopping and disabling pokadot user services"
    pokadot_stop_units
  else
    warn "systemctl is not available; skipping the service step"
  fi

  notice "removing unit files"
  local unit_dir
  unit_dir="$(pokadot_unit_dir)"
  local removed=0
  for unit in "${POKADOT_UNITS[@]}"; do
    if [ -f "$unit_dir/$unit" ]; then
      rm -f -- "$unit_dir/$unit"
      say "    removed  $unit_dir/$unit"
      removed=1
    fi
  done
  if [ "$removed" -eq 0 ]; then
    say "    no unit files to remove"
  fi

  if pokadot_systemd_available; then
    notice "reloading the systemd user manager"
    systemctl --user daemon-reload 2>/dev/null || true
  fi

  notice "removing launcher entries"
  "${repo_root}/bin/pokadot" desktop --remove \
    || warn "could not remove the launcher entries"

  if [ "$decision" = "yes" ]; then
    notice "removing config data"
    pokadot_remove_config_dir "$config_dir"
  else
    notice "kept config at $config_dir (use --purge to remove it too)"
  fi

  notice "uninstall complete"
  if [ "${repo_root}" = "/usr/lib/pokadot" ]; then
    say "pokadot user services, launchers and config are gone. The package is still installed;"
    say "remove it with:  sudo pacman -R pokadot"
  else
    say "pokadot services and units are gone. The cloned repo was NOT touched;"
    say "you may keep or delete it as you wish."
  fi
  return 0
}

POKADOT_CORE_UNITS=(pokadot.service pokadot-tunnel.service)
POKADOT_TRAY_UNIT=pokadot-tray.service
POKADOT_UNITS=("${POKADOT_CORE_UNITS[@]}" "$POKADOT_TRAY_UNIT")
POKADOT_SYSTEM_UNIT_DIR=/usr/lib/systemd/user

say()    { printf '%s\n' "$*"; }
notice() { printf '==> %s\n' "$*"; }
warn()   { printf 'warning: %s\n' "$*" >&2; }
die()    { printf 'error: %s\n' "$*" >&2; exit 1; }

pokadot_default_config_dir() {
  printf '%s\n' "${POKADOT_CONFIG_DIR:-${pokadot_CONFIG_DIR:-$HOME/.config/pokadot}}"
}

pokadot_unit_dir() {
  printf '%s\n' "$HOME/.config/systemd/user"
}

pokadot_systemd_available() {
  command -v systemctl >/dev/null 2>&1 && systemctl --version >/dev/null 2>&1
}

# Init when the config or any unit is missing, then validate the config.
pokadot_prepare_install() {
  local config_dir="$1"
  local needs_init=0 unit
  [ -f "$config_dir/config.toml" ] || needs_init=1
  for unit in "${POKADOT_UNITS[@]}"; do
    pokadot_unit_installed "$unit" || needs_init=1
  done
  if [ "$needs_init" -eq 1 ]; then
    notice "no complete pokadot install found; running pokadot init"
    "${repo_root}/bin/pokadot" --config-dir "$config_dir" init
  else
    notice "existing pokadot config found at $config_dir; skipping init"
  fi
  notice "checking $config_dir/config.toml"
  if ! "${repo_root}/bin/pokadot" --config-dir "$config_dir" validate; then
    warn "the config is invalid, so pokadot.service and pokadot-tray.service cannot start"
    warn "fix the errors above, then run this script again"
  fi
}

pokadot_unit_installed() {
  [ -f "$(pokadot_unit_dir)/$1" ] || [ -f "${POKADOT_SYSTEM_UNIT_DIR}/$1" ]
}

pokadot_unit_enabled() {
  systemctl --user is-enabled --quiet "$1" 2>/dev/null
}

pokadot_unit_active() {
  systemctl --user is-active --quiet "$1" 2>/dev/null
}

# Check if core units (server + tunnel) are active
pokadot_core_units_on() {
  local unit
  for unit in "${POKADOT_CORE_UNITS[@]}"; do
    if ! pokadot_unit_active "$unit"; then
      return 1
    fi
  done
  return 0
}

pokadot_confirm_remove_config() {
  local dir="$1" answer=""
  [ -d "$dir" ] || return 1
  if [ ! -t 0 ]; then
    warn "not running in a terminal; keeping $dir (use --purge to delete it)"
    return 1
  fi
  read -r -p "Delete pokadot config data in $dir? [y/N] " answer || answer=""
  case "$answer" in
    [yY] | [yY][eE][sS]) return 0 ;;
  esac
  return 1
}

pokadot_remove_config_dir() {
  local dir="$1"
  if [ ! -e "$dir" ]; then
    notice "config directory already absent: $dir"
    return 0
  fi
  rm -rf -- "$dir"
  say "    removed  $dir"
}

pokadot_start_units() {
  local unit failed=()
  for unit in "${POKADOT_UNITS[@]}"; do
    # A unit that hit StartLimitBurst stays unstartable until its failed state
    # is cleared, so `pokadot start` must be able to recover on its own.
    systemctl --user reset-failed "$unit" >/dev/null 2>&1 || true
    if systemctl --user enable --now "$unit"; then
      say "    started  $unit"
    else
      warn "could not enable/start $unit (continuing with the rest)"
      failed+=("$unit")
    fi
  done
  if [ "${#failed[@]}" -gt 0 ]; then
    warn "failed unit(s): ${failed[*]}"
    return 1
  fi
  return 0
}

pokadot_stop_units() {
  local unit stopped=0
  for unit in "${POKADOT_UNITS[@]}"; do
    if pokadot_unit_enabled "$unit" || pokadot_unit_active "$unit"; then
      if systemctl --user disable --now "$unit" 2>/dev/null \
        || systemctl --user stop "$unit" 2>/dev/null; then
        say "    stopped  $unit"
      else
        warn "could not stop $unit (continuing)"
      fi
      stopped=1
    fi
  done
  if [ "$stopped" -eq 0 ]; then
    say "    no enabled or running pokadot services"
  fi
}