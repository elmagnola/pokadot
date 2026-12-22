"""Optional keypress sound: a short clip the phone plays when a key is tapped.

The clips live in a folder inside the config dir (sounds/keypress/ by default)
and are served to the browser, which picks one at random per press and plays it
locally, so the PC's audio output is never involved. Add a format by adding one
entry to SOUND_CONTENT_TYPES.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aiohttp import web

SOUND_CONTENT_TYPES = {
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
}
SoundFolder = Callable[[], Path]


def sound_files(folder: Path) -> list[str]:
    """Sorted bare names of the clips in `folder`."""
    try:
        if not folder.is_dir():
            return []
        return sorted(
            path.name
            for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in SOUND_CONTENT_TYPES
        )
    except OSError:
        return []


def make_sound_routes(sound_folder: SoundFolder) -> list[web.RouteDef]:
    from aiohttp import web

    from .static import serve_bare_file

    async def api_sound(request: web.Request) -> web.StreamResponse:
        return serve_bare_file(sound_folder(), SOUND_CONTENT_TYPES, request.match_info["name"])

    return [web.get("/api/sound/{name}", api_sound)]
