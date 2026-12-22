"""Shared aiohttp AppKey definitions."""

from __future__ import annotations

from aiohttp import web

APP_PORT = web.AppKey("pokadot_port", int)
AUTH_TOKEN = web.AppKey("pokadot_auth_token", str)
