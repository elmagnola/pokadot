"""Security middleware: Host/Origin allowlists, pairing cookie, POST content type, no CORS."""

from __future__ import annotations

import json

from aiohttp import web

from .auth import AUTH_COOKIE, LOGIN_PATH, matches
from .server_keys import APP_PORT, AUTH_TOKEN

JSON_CONTENT_TYPE = "application/json"


def _allowed_hosts(port: int) -> frozenset[str]:
    return frozenset({f"localhost:{port}", f"127.0.0.1:{port}"})


def _allowed_origins(port: int) -> frozenset[str]:
    return frozenset({f"http://localhost:{port}", f"http://127.0.0.1:{port}"})


def _forbidden() -> web.HTTPForbidden:
    return web.HTTPForbidden(text='{"ok": false, "reason": "forbidden"}', content_type="application/json")


def unauthorized() -> web.HTTPUnauthorized:
    response = web.HTTPUnauthorized(
        text='{"ok": false, "reason": "unauthorized"}', content_type="application/json"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@web.middleware
async def security_middleware(request: web.Request, handler):
    port = request.app[APP_PORT]
    try:
        host = request.headers.get("Host", "")
        if host not in _allowed_hosts(port):
            raise _forbidden()

        origin = request.headers.get("Origin")
        if origin is not None and origin not in _allowed_origins(port):
            raise _forbidden()

        if request.path.startswith("/api/") and request.path != LOGIN_PATH:
            if not matches(request.cookies.get(AUTH_COOKIE), request.app[AUTH_TOKEN]):
                raise unauthorized()
        response = await handler(request)
    except web.HTTPException as error:
        response = error

    for header in [name for name in response.headers if name.lower().startswith("access-control-")]:
        response.headers.pop(header, None)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def require_json_content_type(request: web.Request) -> None:
    content_type = request.content_type or ""
    if content_type.lower() != JSON_CONTENT_TYPE:
        raise web.HTTPUnsupportedMediaType(
            text='{"ok": false, "reason": "content_type"}',
            content_type="application/json",
        )


def json_response(payload: dict, status: int = 200) -> web.Response:
    return web.json_response(payload, status=status, dumps=json.dumps)
