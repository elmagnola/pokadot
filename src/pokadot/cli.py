"""pokadot command line: init, run, url, pair, status, validate, themes, doctor, haptics."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import webbrowser
from dataclasses import replace
from pathlib import Path

from . import __version__
from .auth import AUTH_COOKIE, TOKEN_NAME, TokenError, load_token, login_url, read_token
from .config import (
    THEME_FILE_SUFFIX,
    THEME_NAME,
    default_config_dir,
    load_config,
    sounds_dir,
    theme_names,
    theme_path,
    themes_dir,
)
from .frontend_sync import stale_frontend_files
from .haptics import haptics_enabled, vibrate, vibrate_args
from .model import MAX_HAPTICS_DURATION_MS

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SOURCE = REPO_ROOT / "frontend"
FLAVOR_SOURCE = REPO_ROOT / "flavor"
SOUNDS_SOURCE = REPO_ROOT / "sounds"
EXAMPLES_SOURCE = REPO_ROOT / "examples"
THEMES_SOURCE = EXAMPLES_SOURCE / "themes"
JUST_SCRIPTS_SOURCE = EXAMPLES_SOURCE / "scripts"
DEFAULT_THEME_NAME = "ep133"
SYSTEMD_SOURCE = REPO_ROOT / "systemd"
SYSTEM_UNIT_DIR = Path("/usr/lib/systemd/user")
SCRIPTS_SOURCE = REPO_ROOT / "scripts"
DEFAULT_PORT = 8765
CLI_TIMEOUT_SECONDS = 5.0
TOKEN_QUERY_RE = re.compile(r"token=[^\s&'\"<>}]+")
FIREFOX_PACKAGES = (
    "org.mozilla.fenix",
    "org.mozilla.fennec_fdroid",
    "org.mozilla.fenix.beta",
    "org.mozilla.fenix.nightly",
    "org.mozilla.firefox",
    "org.mozilla.fennec",
)
BROWSER_PACKAGES = {
    "auto": FIREFOX_PACKAGES + ("com.android.chrome",),
    "firefox": FIREFOX_PACKAGES,
    "chrome": ("com.android.chrome",),
}
UNIT_NAMES = ("pokadot.service", "pokadot-tunnel.service", "pokadot-tray.service")


def _config_dir(args: argparse.Namespace) -> Path:
    return (Path(args.config_dir).expanduser() if args.config_dir else default_config_dir())


def _port(config_dir: Path) -> int:
    result = load_config(config_dir)
    if result.ok and result.config is not None:
        return result.config.port
    try:
        with open(config_dir / "config.toml", "rb") as handle:
            return int(tomllib.load(handle).get("server", {}).get("port", DEFAULT_PORT))
    except (OSError, tomllib.TOMLDecodeError, ValueError, TypeError, AttributeError):
        return DEFAULT_PORT


def _missing_tree_files(source: Path, target: Path) -> list[Path]:
    """Relative paths of files in source that target does not have yet."""
    if not source.exists():
        return []
    return [
        path.relative_to(source)
        for path in sorted(source.rglob("*"))
        if path.is_file() and not (target / path.relative_to(source)).exists()
    ]


def _copy_tree_missing(source: Path, target: Path) -> list[Path]:
    """Copy files from source into target, never overwriting. Returns copied paths."""
    copied = _missing_tree_files(source, target)
    for relative in copied:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, destination)
    return copied


def _render_unit(template: Path, destination: Path) -> bool:
    if destination.exists() or (SYSTEM_UNIT_DIR / template.name).exists():
        return False
    text = template.read_text().replace("@REPO_ROOT@", str(REPO_ROOT))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text)
    return True


ADB_PHONE_STEPS = """\
  The phone must have USB debugging turned on, or the tunnel cannot connect:
    1. Settings -> About phone -> tap "Build number" 7 times to unlock
       Developer options.
    2. Settings -> System -> Developer options -> turn on "USB debugging".
    3. Plug the phone in over USB and accept the "Allow USB debugging" prompt
       (tick "Always allow from this computer").
    4. Check it:  adb devices    # the phone must say "device", not "unauthorized"
"""


def _check_adb() -> bool:
    return shutil.which("adb") is not None


def _adb_device_state() -> str | None:
    """"device" when an authorized phone is attached, "unauthorized" when it is
    attached but USB debugging is not authorized, None when no phone is seen."""
    adb = shutil.which("adb")
    if adb is None:
        return None
    try:
        completed = subprocess.run(
            [adb, "devices"], capture_output=True, text=True, timeout=CLI_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = completed.stdout.splitlines()[1:]
    states = [parts[1] for parts in (line.split() for line in lines) if len(parts) >= 2]
    if "device" in states:
        return "device"
    if "unauthorized" in states:
        return "unauthorized"
    return None


def _prompt_install_adb() -> bool:
    answer = input("ADB not found. Install via pacman? [Y/n] ").strip().lower()
    if answer in ("", "y", "yes"):
        try:
            subprocess.run(["sudo", "pacman", "-S", "android-tools"], check=False)
            return True
        except OSError:
            print("Failed to run pacman. Please install android-tools manually.", file=sys.stderr)
    return False


def _report_adb() -> None:
    """Print ADB and phone USB-debugging setup: required, and easy to miss."""
    if not _check_adb():
        print("ADB (android-tools) is required to reach the phone.")
        _prompt_install_adb()
        print()
    if not _check_adb():
        print("warning: ADB is still missing; the tunnel service cannot work until it is installed.")
        print("         fix: sudo pacman -S android-tools")
        print()
        print(ADB_PHONE_STEPS)
        return
    print("ADB detected.")
    state = _adb_device_state()
    if state == "device":
        print("  phone connected and authorized")
    elif state == "unauthorized":
        print("  phone connected, but USB debugging is not authorized yet")
        print("  unlock the phone and accept the 'Allow USB debugging' prompt")
    else:
        print("  no phone connected yet; plug it in over USB to use the deck")
    print()
    print(ADB_PHONE_STEPS)


def cmd_init(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "assets" / "icons").mkdir(parents=True, exist_ok=True)

    _report_adb()
    print()

    copied: list[str] = []
    example_config = config_dir / "config.toml"
    if not example_config.exists():
        shutil.copy2(EXAMPLES_SOURCE / "config.toml", example_config)
        copied.append("config.toml")

    example_secrets = config_dir / "secrets.toml"
    if not example_secrets.exists():
        shutil.copy2(EXAMPLES_SOURCE / "secrets.toml.example", example_secrets)
        example_secrets.chmod(0o600)
        copied.append("secrets.toml")

    justfile = config_dir / "justfile"
    if not justfile.exists():
        shutil.copy2(EXAMPLES_SOURCE / "justfile", justfile)
        copied.append("justfile")

    for relative in _copy_tree_missing(JUST_SCRIPTS_SOURCE, config_dir / "scripts"):
        copied.append(f"scripts/{relative}")

    if args.reset_frontend:
        target = config_dir / "frontend"
        if target.exists():
            for path in target.rglob("*"):
                if path.is_file():
                    path.unlink()
            shutil.rmtree(target, ignore_errors=True)
    for relative in _copy_tree_missing(FRONTEND_SOURCE, config_dir / "frontend"):
        copied.append(f"frontend/{relative}")

    for relative in _copy_tree_missing(FLAVOR_SOURCE, config_dir / "flavor"):
        copied.append(f"flavor/{relative}")

    for relative in _copy_tree_missing(SOUNDS_SOURCE, sounds_dir(config_dir)):
        copied.append(f"sounds/{relative}")

    for relative in _copy_tree_missing(THEMES_SOURCE, themes_dir(config_dir)):
        copied.append(f"themes/{relative}")
    _ensure_referenced_theme(config_dir, copied)

    unit_dir = Path.home() / ".config" / "systemd" / "user"
    rendered: list[str] = []
    for unit in UNIT_NAMES:
        template = SYSTEMD_SOURCE / unit
        if template.exists() and _render_unit(template, unit_dir / unit):
            rendered.append(unit)
    packaged_units = [unit for unit in UNIT_NAMES if (SYSTEM_UNIT_DIR / unit).exists()]

    print(f"config directory: {config_dir}")
    if copied:
        print(f"copied {len(copied)} file(s); existing files were left untouched")
    else:
        print("nothing to copy; all files already exist")
    if rendered:
        print(f"installed unit(s) in {unit_dir}: {', '.join(rendered)}")
    if packaged_units and not rendered:
        print(f"using the packaged unit(s) in {SYSTEM_UNIT_DIR}: {', '.join(packaged_units)}")
    if args.reset_frontend:
        print("frontend restored from defaults")

    from .desktop import install_icon, write_entries

    try:
        launchers = write_entries()
        install_icon()
        if launchers:
            print(f"launcher entries: {len(launchers)} in {launchers[0].parent}")
        else:
            print("launcher entries: using the packaged ones in /usr/share/applications")
    except OSError as error:
        print(f"warning: could not write launcher entries: {error}", file=sys.stderr)

    print()
    print("next steps:")
    print(f"  1. edit {config_dir / 'config.toml'} and add secrets to {config_dir / 'secrets.toml'}")
    print(f"     restyle the deck in {themes_dir(config_dir)}/ (pick one with [theme] name)")
    print("  2. pokadot validate")
    print(f"  3. {REPO_ROOT / 'bin' / 'pokadot'} start   # enable and start the services")
    print("  4. pokadot pair   # pair the phone's Chrome over adb (needs USB debugging on)")
    print("     pokadot url    # or open the printed URL in a desktop browser")
    return 0


def _configured_theme_name(config_dir: Path) -> str | None:
    try:
        with open(config_dir / "config.toml", "rb") as handle:
            theme = tomllib.load(handle).get("theme") or {}
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return None
    name = theme.get("name") if isinstance(theme, dict) else None
    return name if isinstance(name, str) and THEME_NAME.match(name) else None


def _ensure_referenced_theme(config_dir: Path, copied: list[str]) -> None:
    """Make sure the theme config.toml names exists, so a fresh install renders."""
    name = _configured_theme_name(config_dir)
    if name is None or theme_path(config_dir, name).exists():
        return
    source = THEMES_SOURCE / f"{name}{THEME_FILE_SUFFIX}"
    if not source.exists():
        source = THEMES_SOURCE / f"{DEFAULT_THEME_NAME}{THEME_FILE_SUFFIX}"
    destination = theme_path(config_dir, name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    copied.append(f"themes/{destination.name} (from {source.stem})")


def cmd_themes(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    active = _configured_theme_name(config_dir)
    installed = theme_names(config_dir)
    if not installed:
        print(f"no themes in {themes_dir(config_dir)} (run: pokadot init)")
        return 1
    for name in installed:
        marker = "*" if name == active else " "
        print(f"{marker} {name}  {theme_path(config_dir, name)}")
    if active is None:
        print("no theme selected; config.toml has no [theme] name, so theme.css defaults apply")
    elif active not in installed:
        print(f"config.toml selects '{active}', which is missing", file=sys.stderr)
        return 1
    return 0


def _frontend_backup_dir(config_dir: Path) -> Path:
    stem = f"frontend.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    candidate = config_dir / stem
    suffix = 1
    while candidate.exists():
        candidate = config_dir / f"{stem}-{suffix}"
        suffix += 1
    return candidate


def cmd_update_frontend(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    target = config_dir / "frontend"
    if not target.is_dir():
        print(f"no frontend at {target} (run: pokadot init)")
        return 1

    missing = stale_frontend_files(config_dir, FRONTEND_SOURCE)
    missing_icons = _missing_tree_files(FRONTEND_SOURCE / "icons", target / "icons")
    if not missing and not missing_icons:
        print("frontend already matches the shipped defaults; nothing to do")
        return 0

    backup = _frontend_backup_dir(config_dir)
    shutil.copytree(target, backup)
    print(f"backed up your frontend to {backup}")
    for name in missing:
        shutil.copy2(FRONTEND_SOURCE / name, target / name)
        print(f"  updated {name}")
    for relative in missing_icons:
        destination = target / "icons" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FRONTEND_SOURCE / "icons" / relative, destination)
        print(f"  added icons/{relative}")
    print()
    print("on the phone: fully close the installed PWA and reopen it (a plain refresh can keep the old page).")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .__main__ import main as server_main

    argv = []
    if args.config_dir:
        argv += ["--config-dir", str(args.config_dir)]
    if args.log_level:
        argv += ["--log-level", args.log_level]
    return server_main(argv)


def cmd_validate(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    result = load_config(config_dir)
    for warning in result.warnings:
        print(f"warning: {warning}")
    if result.ok:
        config = result.config
        buttons = sum(len(page.buttons) for page in config.pages)
        print(f"ok: {config_dir / 'config.toml'} ({len(config.pages)} page(s), {buttons} button(s))")
        return 0
    for error in result.errors:
        print(f"error: {error}", file=sys.stderr)
    print(f"invalid config: {len(result.errors)} error(s)", file=sys.stderr)
    return 1


def cmd_haptics(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    result = load_config(config_dir)
    if not result.ok:
        for error in result.errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    config = result.config
    settings = config.haptics
    if args.duration is not None:
        if not 1 <= args.duration <= MAX_HAPTICS_DURATION_MS:
            print(f"error: duration must be 1..{MAX_HAPTICS_DURATION_MS}", file=sys.stderr)
            return 1
        settings = replace(settings, duration_ms=args.duration)
    gate = haptics_enabled(config)
    print(f"haptics: {'enabled' if settings.enabled else 'disabled'}")
    print(f"keypress-sound: {'enabled' if config.keypress_sound.enabled else 'disabled'}")
    print(f"gate: {'on' if gate else 'off'}")
    print(f"duration_ms: {settings.duration_ms}")
    print(f"serial: {settings.serial or '(auto)'}")
    print(f"bypass_settings: {settings.bypass_settings}")
    print(f"adb: {' '.join(vibrate_args(settings))}")
    ok, detail = asyncio.run(vibrate(settings))
    print(detail if ok else f"error: {detail}", file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def cmd_url(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    port = _port(config_dir)
    try:
        token = load_token(config_dir)
    except TokenError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(login_url(port, token))
    print()
    print("Open that URL in the browser you use for the deck: it pairs that browser.")
    print("For the phone, run 'pokadot pair' to send it to Chrome over adb instead.")
    print()
    print("On the phone:")
    print("  1. connect the phone by USB and authorize USB debugging")
    print("  2. keep the tunnel running: systemctl --user start pokadot-tunnel.service")
    print("  3. open the URL above in that browser")
    print("  4. menu -> 'Add to Home screen' to install it as an app")
    return 0


def _redact_token(text: str, token: str) -> str:
    return TOKEN_QUERY_RE.sub("token=<token>", text.replace(token, "<token>"))


def _run_adb_shell(adb: str, serial: str | None, command: str) -> tuple[int, str]:
    argv = [adb]
    if serial:
        argv += ["-s", serial]
    argv.append("shell")
    completed = subprocess.run(
        argv,
        input=command,
        text=True,
        capture_output=True,
        timeout=CLI_TIMEOUT_SECONDS,
        check=False,
    )
    return completed.returncode, completed.stdout + completed.stderr


def cmd_pair(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    port = _port(config_dir)
    try:
        token = load_token(config_dir)
    except TokenError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    adb = shutil.which("adb")
    if adb is None:
        print("error: adb not found; install it with: pacman -S android-tools", file=sys.stderr)
        return 1
    serial = args.serial or os.environ.get("ANDROID_SERIAL")
    packages = (args.package,) if args.package else BROWSER_PACKAGES[args.browser]
    url = shlex.quote(login_url(port, token))
    exit_code = 0
    failures: list[str] = []
    chosen = None
    for package in packages:
        command = f"am start -a android.intent.action.VIEW -d {url} -p {shlex.quote(package)}\n"
        try:
            exit_code, output = _run_adb_shell(adb, serial, command)
        except (OSError, subprocess.SubprocessError) as error:
            print(f"error: could not reach adb: {error}", file=sys.stderr)
            return 1
        if exit_code == 0 and "Error:" not in output:
            chosen = package
            break
        failures.append(f"{package}: {_redact_token(output.strip(), token)}")
    if chosen is None:
        print(f"error: the phone did not open the deck URL (adb exit {exit_code})", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        print("  find browsers: adb shell pm list packages | grep -iE 'firefox|fenix|fennec|chrome|browser'", file=sys.stderr)
        print("  or pass --package with that exact package name", file=sys.stderr)
        print("  check 'adb devices' and USB debugging; ANDROID_SERIAL if several phones", file=sys.stderr)
        return 1
    print(f"paired: {chosen} opened http://localhost:{port} on the phone")
    return 0


def _adb_reverse_list(port: int) -> bool:
    adb = shutil.which("adb")
    if adb is None:
        return False
    try:
        completed = subprocess.run(
            [adb, "reverse", "--list"],
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return f"tcp:{port}" in completed.stdout


async def _fetch_status(port: int, token: str | None) -> tuple[int, dict | None]:
    from aiohttp import ClientSession, ClientTimeout

    cookies = {AUTH_COOKIE: token} if token else {}
    try:
        async with ClientSession(timeout=ClientTimeout(total=CLI_TIMEOUT_SECONDS)) as session:
            async with session.get(
                f"http://127.0.0.1:{port}/api/status",
                headers={"Host": f"127.0.0.1:{port}"},
                cookies=cookies,
            ) as response:
                if response.status != 200:
                    return response.status, None
                return response.status, await response.json()
    except Exception:  # noqa: BLE001
        return 0, None


def cmd_status(args: argparse.Namespace) -> int:
    config_dir = _config_dir(args)
    port = _port(config_dir)
    try:
        token = read_token(config_dir)
    except TokenError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    status, payload = asyncio.run(_fetch_status(port, token))
    if status == 401:
        print(f"server: up on http://127.0.0.1:{port}, but not paired")
        print("  pair the browser with: pokadot pair  (or open the URL from: pokadot url)")
    elif payload is None:
        print(f"server: down (no response on http://127.0.0.1:{port})")
        print("  start it with: systemctl --user start pokadot.service")
    else:
        print(f"server: up on http://127.0.0.1:{port}")
        print(f"  layout version: {payload.get('version')}")
        print(f"  connected clients: {payload.get('clients')}")
        print(f"  obs: {payload.get('obs')}")
    tunnel = _adb_reverse_list(port)
    if shutil.which("adb") is None:
        print("tunnel: unknown (adb not installed)")
    else:
        print(f"tunnel: {'mapping present' if tunnel else 'no mapping'} (adb reverse tcp:{port} tcp:{port})")
        if not tunnel:
            print("  start it with: systemctl --user start pokadot-tunnel.service")
    _print_frontend_status(config_dir)
    return 0 if payload is not None else 1


def _print_frontend_status(config_dir: Path) -> None:
    if not (config_dir / "frontend").is_dir():
        print("frontend: missing (run: pokadot init)")
        return
    stale = stale_frontend_files(config_dir, FRONTEND_SOURCE)
    if not stale:
        print("frontend: up to date")
        return
    print(f"frontend: stale ({', '.join(stale)})")
    print("  fix: ./bin/pokadot update-frontend   then fully close and reopen the PWA")
    print("  (the server serves ~/.config/pokadot/frontend/, which init never overwrites)")


def _default_backup_name() -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return f"pokadot-backup-{socket.gethostname()}-{stamp}.tar.gz"


def cmd_backup_config(args: argparse.Namespace) -> int:
    from .backup import create_snapshot

    config_dir = _config_dir(args)
    if not config_dir.is_dir():
        print(f"error: no config directory at {config_dir} (run: pokadot init)", file=sys.stderr)
        return 1
    destination = Path(args.output).expanduser() if args.output else Path.cwd() / _default_backup_name()
    try:
        snapshot = create_snapshot(config_dir, destination)
    except OSError as error:
        print(f"error: cannot write {destination}: {error}", file=sys.stderr)
        return 1
    print(f"saved {snapshot.destination} ({len(snapshot.files)} file(s), {snapshot.size // 1024} KiB)")
    if snapshot.includes_secrets:
        print("  note: it contains secrets.toml in plain text; keep the archive private (mode 0600)")
    print("  the pairing token is left out; after restoring into a fresh config, run: pokadot pair")
    return 0


def _confirm_overwrite(config_dir: Path, count: int) -> bool:
    print(f"{config_dir} already holds {count} file(s).")
    try:
        answer = input("Overwrite with the backup? [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


def cmd_restore_config(args: argparse.Namespace) -> int:
    from .backup import restore_snapshot, verify_snapshot

    archive = Path(args.archive).expanduser()
    if not archive.is_file():
        print(f"error: no such archive: {archive}", file=sys.stderr)
        return 1
    verification = verify_snapshot(archive)
    if not verification.ok:
        for error in verification.errors:
            print(f"error: {error}", file=sys.stderr)
        print(f"refusing to restore: {archive} is not a valid pokadot backup", file=sys.stderr)
        return 1
    config_dir = _config_dir(args)
    existing = [path for path in config_dir.rglob("*") if path.is_file()] if config_dir.is_dir() else []
    if existing and not args.yes and not _confirm_overwrite(config_dir, len(existing)):
        print("nothing restored")
        return 1
    try:
        restored = restore_snapshot(archive, config_dir, verification.files)
    except OSError as error:
        print(f"error: cannot restore into {config_dir}: {error}", file=sys.stderr)
        return 1
    source = f" from {verification.host}" if verification.host else ""
    stamp = f" (created {verification.created})" if verification.created else ""
    print(f"restored {len(restored)} file(s) into {config_dir}{source}{stamp}")
    if verification.includes_secrets:
        print("  secrets.toml was restored with mode 0600")
    if TOKEN_NAME in verification.files:
        print(f"  an old token file was restored with mode 0600; delete {config_dir / TOKEN_NAME} to rotate it")
    print("next: pokadot validate")
    return 0


def cmd_desktop(args: argparse.Namespace) -> int:
    from .desktop import ENTRIES, install_icon, remove_entries, write_entries

    if args.remove:
        removed = remove_entries()
        print(f"removed {len(removed)} launcher entry file(s)")
        return 0
    try:
        written = write_entries()
    except OSError as error:
        print(f"error: cannot write launcher entries: {error}", file=sys.stderr)
        return 1
    install_icon()
    for path in written:
        print(f"installed {path}")
    names = ", ".join(entry["name"] for entry in ENTRIES)
    if not written:
        print("packaged launchers already present in /usr/share/applications; nothing written")
        return 0
    print(f"KDE/XDG launchers: {names}")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    url = f"http://localhost:{_port(_config_dir(args))}"
    if webbrowser.open(url):
        return 0
    print(f"could not open a browser; open {url} manually", file=sys.stderr)
    return 1


def cmd_logs(args: argparse.Namespace) -> int:
    if args.lines < 0:
        print("error: --lines must be non-negative", file=sys.stderr)
        return 2
    command = ["journalctl", "--user", "--no-pager", "-n", str(args.lines)]
    for unit in UNIT_NAMES:
        command.extend(["-u", unit])
    if args.follow:
        command.append("--follow")
    try:
        return subprocess.run(command, check=False).returncode
    except OSError as error:
        print(f"error: cannot read journal: {error}", file=sys.stderr)
        return 1


def cmd_doctor(args: argparse.Namespace) -> int:
    script = SCRIPTS_SOURCE / "doctor.sh"
    if not script.exists():
        print(f"error: {script} is missing", file=sys.stderr)
        return 1
    environment = dict(os.environ, pokadot_CONFIG_DIR=str(_config_dir(args)))
    return subprocess.run(["bash", str(script)], env=environment, check=False).returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pokadot", description="pokadot control tool")
    parser.add_argument("--version", action="version", version=f"pokadot {__version__}")
    parser.add_argument("--config-dir", default=os.environ.get("pokadot_CONFIG_DIR"), help="config directory (default: ~/.config/pokadot)")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config-dir", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", parents=[common], help="create the config dir, copy defaults, install unit files")
    init.add_argument("--reset-frontend", action="store_true", help="restore the default frontend files")
    init.set_defaults(func=cmd_init)

    update = subparsers.add_parser(
        "update-frontend",
        parents=[common],
        help="copy newer default frontend files into the config dir (backs up first)",
    )
    update.set_defaults(func=cmd_update_frontend)

    run = subparsers.add_parser("run", parents=[common], help="run the server in the foreground")
    run.add_argument("--log-level", default="INFO")
    run.set_defaults(func=cmd_run)

    haptics = subparsers.add_parser(
        "haptics", parents=[common], help="buzz the phone once to test and calibrate haptics"
    )
    haptics.add_argument("--duration", type=int, help="override duration_ms for this test (1..1000)")
    haptics.set_defaults(func=cmd_haptics)

    url = subparsers.add_parser(
        "url", parents=[common], help="print the pairing URL to open in the deck browser"
    )
    url.set_defaults(func=cmd_url)

    pair = subparsers.add_parser(
        "pair", parents=[common], help="pair the phone's browser by sending it the login URL over adb"
    )
    pair.add_argument(
        "--browser",
        choices=tuple(BROWSER_PACKAGES),
        default="auto",
        help="browser to pair: auto tries Firefox then Chrome (default: auto)",
    )
    pair.add_argument("--package", help="exact browser package (overrides --browser)")
    pair.add_argument("--serial", help="adb device serial (default: ANDROID_SERIAL)")
    pair.set_defaults(func=cmd_pair)

    open_deck = subparsers.add_parser("open", parents=[common], help="open the deck in the desktop browser")
    open_deck.set_defaults(func=cmd_open)

    logs = subparsers.add_parser("logs", parents=[common], help="show logs for all three user services")
    logs.add_argument("--follow", "-f", action="store_true", help="follow new messages")
    logs.add_argument("--lines", "-n", type=int, default=80, help="recent journal entries (default: 80)")
    logs.set_defaults(func=cmd_logs)

    status = subparsers.add_parser("status", parents=[common], help="report server, tunnel and OBS state")
    status.set_defaults(func=cmd_status)

    validate = subparsers.add_parser("validate", parents=[common], help="load and validate the config")
    validate.set_defaults(func=cmd_validate)

    themes = subparsers.add_parser("themes", parents=[common], help="list installed themes, marking the active one")
    themes.set_defaults(func=cmd_themes)

    doctor = subparsers.add_parser("doctor", parents=[common], help="run environment checks")
    doctor.set_defaults(func=cmd_doctor)

    desktop = subparsers.add_parser(
        "desktop", parents=[common], help="install (or --remove) the KDE/XDG launcher entries"
    )
    desktop.add_argument("--remove", action="store_true", help="delete the launcher entries")
    desktop.set_defaults(func=cmd_desktop)

    backup_config = subparsers.add_parser(
        "backup-config", parents=[common], help="save the config directory to a .tar.gz in the current directory"
    )
    backup_config.add_argument("output", nargs="?", help="archive path (default: pokadot-backup-<host>-<timestamp>.tar.gz here)")
    backup_config.set_defaults(func=cmd_backup_config)

    restore_config = subparsers.add_parser(
        "restore-config", parents=[common], help="restore a backup archive into the config directory"
    )
    restore_config.add_argument("archive", help="the .tar.gz made by backup-config")
    restore_config.add_argument("--yes", action="store_true", help="overwrite an existing config without asking")
    restore_config.set_defaults(func=cmd_restore_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
