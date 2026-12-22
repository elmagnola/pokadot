"""The single pairing token: create it once, compare it in constant time."""

from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from urllib.parse import quote

TOKEN_NAME = "token"
AUTH_COOKIE = "pokadot_auth"
LOGIN_PATH = "/api/login"
TOKEN_BYTES = 32
COOKIE_MAX_AGE = 365 * 24 * 60 * 60


class TokenError(Exception):
    pass


def token_path(config_dir: Path) -> Path:
    return config_dir / TOKEN_NAME


def read_token(config_dir: Path) -> str | None:
    """Return the current token without creating one, or None if there is none."""
    path = token_path(config_dir)
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise TokenError(f"cannot read {path}: {error}") from error


def load_token(config_dir: Path) -> str:
    """Create the token with mode 0600, or read the one already in place."""
    path = token_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        token = read_token(config_dir)
    else:
        token = secrets.token_urlsafe(TOKEN_BYTES)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(token + "\n")
    if not token:
        raise TokenError(f"{path} is empty; delete it to rotate the pairing token")
    return token


def matches(value: str | None, token: str) -> bool:
    if not value or not isinstance(value, str):
        return False
    return hmac.compare_digest(value.encode("utf-8"), token.encode("utf-8"))


def login_url(port: int, token: str) -> str:
    return f"http://localhost:{port}{LOGIN_PATH}?token={quote(token, safe='')}"
