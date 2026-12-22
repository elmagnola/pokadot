"""Create and restore .tar.gz snapshots of a pokadot config directory.

A snapshot is a plain tar.gz with a `pokadot-backup.toml` manifest at its root
listing every file with its size and sha256. Restore refuses an archive whose
manifest is missing, malformed, or does not match the files inside, and never
extracts a path that would escape the config directory.
"""

from __future__ import annotations

import hashlib
import io
import socket
import tarfile
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .auth import TOKEN_NAME

MANIFEST_NAME = "pokadot-backup.toml"
BACKUP_FORMAT = "pokadot-backup"
BACKUP_VERSION = 1
SECRETS_NAME = "secrets.toml"
SKIPPED_PREFIXES = ("frontend.bak-",)
SKIPPED_NAMES = ("__pycache__", TOKEN_NAME)
SKIPPED_SUFFIXES = (".pyc",)
HASH_CHUNK_BYTES = 1 << 20


@dataclass
class Snapshot:
    destination: Path
    files: list[str] = field(default_factory=list)
    size: int = 0
    includes_secrets: bool = False


@dataclass
class Verification:
    ok: bool
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    created: str = ""
    host: str = ""
    includes_secrets: bool = False


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _included(relative: Path) -> bool:
    if relative.name in SKIPPED_NAMES or relative.suffix in SKIPPED_SUFFIXES:
        return False
    return not any(part.startswith(SKIPPED_PREFIXES) for part in relative.parts)


def _config_files(config_dir: Path) -> list[Path]:
    return sorted(
        path.relative_to(config_dir)
        for path in config_dir.rglob("*")
        if path.is_file() and not path.is_symlink() and _included(path.relative_to(config_dir))
    )


def _manifest_text(config_dir: Path, entries: dict[str, tuple[str, int]]) -> str:
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        f'format = "{BACKUP_FORMAT}"',
        f"version = {BACKUP_VERSION}",
        f'created = "{created}"',
        f'host = "{socket.gethostname()}"',
        f'config_dir = "{config_dir}"',
        f"includes_secrets = {'true' if SECRETS_NAME in entries else 'false'}",
        "",
        "[files]",
    ]
    for name in sorted(entries):
        digest, size = entries[name]
        lines.append(f'"{name}" = {{ sha256 = "{digest}", size = {size} }}')
    return "\n".join(lines) + "\n"


def _add_bytes(archive: tarfile.TarFile, name: str, payload: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(payload)
    info.mode = 0o644
    info.mtime = int(datetime.now(timezone.utc).timestamp())
    archive.addfile(info, fileobj=io.BytesIO(payload))


def create_snapshot(config_dir: Path, destination: Path) -> Snapshot:
    relatives = _config_files(config_dir)
    entries = {relative.as_posix(): (_sha256(config_dir / relative), (config_dir / relative).stat().st_size) for relative in relatives}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(destination, "w:gz") as archive:
        _add_bytes(archive, MANIFEST_NAME, _manifest_text(config_dir.resolve(), entries).encode())
        for relative in relatives:
            archive.add(config_dir / relative, arcname=relative.as_posix(), recursive=False)
    destination.chmod(0o600)
    return Snapshot(
        destination=destination,
        files=sorted(entries),
        size=destination.stat().st_size,
        includes_secrets=SECRETS_NAME in entries,
    )


def _safe_relative(name: str) -> Path | None:
    """A relative path inside the config dir, or None when it would escape it."""
    trimmed = name
    while trimmed.startswith("./"):
        trimmed = trimmed[2:]
    if not trimmed or trimmed.startswith("/") or trimmed.endswith("/"):
        return None
    relative = Path(trimmed)
    if relative.is_absolute() or ".." in relative.parts or "." in relative.parts:
        return None
    return relative


def _members(archive: tarfile.TarFile) -> dict[str, tarfile.TarInfo]:
    """Regular-file members keyed by their normalized in-archive path."""
    members: dict[str, tarfile.TarInfo] = {}
    for member in archive.getmembers():
        relative = _safe_relative(member.name)
        if relative is not None and member.isfile():
            members[relative.as_posix()] = member
    return members


def _parse_manifest(payload: bytes) -> tuple[dict[str, tuple[str, int]] | None, dict[str, object], list[str]]:
    errors: list[str] = []
    try:
        manifest = tomllib.loads(payload.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        return None, {}, [f"{MANIFEST_NAME}: cannot parse: {error}"]
    if manifest.get("format") != BACKUP_FORMAT:
        errors.append(f"{MANIFEST_NAME}: format is not {BACKUP_FORMAT}")
    if manifest.get("version") != BACKUP_VERSION:
        errors.append(f"{MANIFEST_NAME}: unsupported version {manifest.get('version')!r}")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        errors.append(f"{MANIFEST_NAME}: no files listed")
        return None, manifest, errors
    entries: dict[str, tuple[str, int]] = {}
    for name, entry in files.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str) or not isinstance(entry.get("size"), int):
            errors.append(f"{MANIFEST_NAME}: bad entry for {name!r}")
            continue
        if _safe_relative(name) is None:
            errors.append(f"{MANIFEST_NAME}: unsafe path {name!r}")
            continue
        entries[name] = (entry["sha256"], entry["size"])
    return entries, manifest, errors


def verify_snapshot(archive_path: Path) -> Verification:
    result = Verification(ok=False)
    try:
        archive = tarfile.open(archive_path, "r:gz")
    except (OSError, tarfile.TarError) as error:
        result.errors.append(f"{archive_path}: cannot open: {error}")
        return result
    with archive:
        members = _members(archive)
        manifest_member = members.get(MANIFEST_NAME)
        if manifest_member is None:
            result.errors.append(f"{archive_path}: no {MANIFEST_NAME}; not a pokadot backup")
            return result
        try:
            payload = archive.extractfile(manifest_member).read()  # type: ignore[union-attr]
        except (OSError, tarfile.TarError, AttributeError) as error:
            result.errors.append(f"{archive_path}: cannot read {MANIFEST_NAME}: {error}")
            return result
        entries, manifest, errors = _parse_manifest(payload)
        result.created = str(manifest.get("created", ""))
        result.host = str(manifest.get("host", ""))
        result.includes_secrets = bool(manifest.get("includes_secrets", False))
        result.errors.extend(errors)
        if entries is None:
            return result
        present = {name: member for name, member in members.items() if name != MANIFEST_NAME}
        for name, (digest, size) in entries.items():
            member = present.get(name)
            if member is None:
                result.errors.append(f"{name}: missing from the archive")
                continue
            handle = archive.extractfile(member)
            if handle is None:
                result.errors.append(f"{name}: cannot read")
                continue
            data = handle.read()
            if len(data) != size:
                result.errors.append(f"{name}: size {len(data)} does not match manifest {size}")
            elif hashlib.sha256(data).hexdigest() != digest:
                result.errors.append(f"{name}: checksum does not match the manifest")
        for name in sorted(set(present) - set(entries)):
            result.errors.append(f"{name}: not listed in {MANIFEST_NAME}")
    result.files = sorted(entries)
    result.ok = not result.errors
    return result


def restore_snapshot(archive_path: Path, config_dir: Path, files: list[str]) -> list[str]:
    """Write the verified files of a snapshot into config_dir, overwriting."""
    restored: list[str] = []
    with tarfile.open(archive_path, "r:gz") as archive:
        members = _members(archive)
        for name in files:
            relative = _safe_relative(name)
            member = members.get(relative.as_posix()) if relative is not None else None
            handle = archive.extractfile(member) if member is not None else None
            if handle is None:
                continue
            destination = config_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(handle.read())
            if relative.as_posix() in (SECRETS_NAME, TOKEN_NAME):
                destination.chmod(0o600)
            restored.append(name)
    return restored
