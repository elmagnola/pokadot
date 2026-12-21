"""Static file serving for the config-dir frontend and assets, traversal-safe."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from aiohttp import web

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

INDEX_FILE = "index.html"


def safe_resolve(root: Path, relative: str) -> Path | None:
    if not relative or relative.startswith("/") or "\x00" in relative:
        return None
    root_resolved = root.resolve()
    candidate = (root_resolved / relative).resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _file_response(path: Path, *, cache: bool) -> web.FileResponse:
    response = web.FileResponse(path)
    response.headers["Cache-Control"] = "no-cache" if cache else "no-store"
    return response


def serve_bare_file(folder: Path, content_types: dict[str, str], name: str) -> web.FileResponse:
    """Serve `folder/name` for a bare, allowed-suffix file name; 404 otherwise."""
    suffix = Path(name).suffix.lower() if name else ""
    if (
        not name
        or name != Path(name).name
        or name.startswith(".")
        or suffix not in content_types
        or not (folder / name).is_file()
    ):
        raise web.HTTPNotFound(text="not found")
    response = web.FileResponse(folder / name)
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Content-Type"] = content_types[suffix]
    return response


def make_static_routes(frontend_dir: Path, assets_dir: Path) -> list[web.RouteDef]:
    async def index(request: web.Request) -> web.StreamResponse:
        root = frontend_dir.resolve()
        relative = request.match_info.get("path", "")
        if not relative or relative.endswith("/"):
            relative = f"{relative}{INDEX_FILE}"
        path = safe_resolve(root, relative)
        if path is None:
            raise web.HTTPNotFound(text="not found")
        return _file_response(path, cache=False)

    async def asset(request: web.Request) -> web.StreamResponse:
        path = safe_resolve(assets_dir.resolve(), request.match_info["path"])
        if path is None:
            raise web.HTTPNotFound(text="not found")
        return _file_response(path, cache=True)

    return [
        web.get("/", index, name="index"),
        web.get("/assets/{path:.*}", asset, name="asset"),
        web.get("/{path:(?!api/).+}", index, name="static"),
    ]
