"""Optional flavor sprites: scan the flavor folder for images and serve one at random.

Supported sprite formats (static or animated): .png, .gif, .webp.
Add a format by adding one entry to FLAVOR_CONTENT_TYPES.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from pathlib import Path

from aiohttp import web

from .static import serve_bare_file

FlavorFlags = Callable[[], tuple[bool, float]]
FlavorFolder = Callable[[], Path]

FLAVOR_CONTENT_TYPES = {
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def flavor_sprites(flavor_dir: Path) -> list[Path]:
    try:
        if not flavor_dir.is_dir():
            return []
        return sorted(
            path for path in flavor_dir.iterdir()
            if path.is_file() and path.suffix.lower() in FLAVOR_CONTENT_TYPES
        )
    except OSError:
        return []


def make_flavor_routes(flavor_folder: FlavorFolder, flavor_flags: FlavorFlags) -> list[web.RouteDef]:
    async def api_flavor_png(request: web.Request) -> web.Response:
        enabled, cycle_seconds = flavor_flags()
        if not enabled:
            raise web.HTTPNotFound(text="flavor pet disabled")
        sprites = flavor_sprites(flavor_folder())
        if not sprites:
            raise web.HTTPNotFound(text="no flavor sprites")
        exclude = request.query.get("exclude", "")
        candidates = [path for path in sprites if path.name != exclude] or sprites
        chosen = random.choice(candidates)
        return web.json_response(
            {"url": f"/api/flavor/image/{chosen.name}", "cycle_seconds": cycle_seconds}
        )

    async def api_flavor_image(request: web.Request) -> web.StreamResponse:
        return serve_bare_file(flavor_folder(), FLAVOR_CONTENT_TYPES, request.match_info["name"])

    return [
        web.get("/api/flavor/png", api_flavor_png),
        web.get("/api/flavor/image/{name}", api_flavor_image),
    ]
