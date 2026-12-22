"""Entry point for `pokadot run` and the systemd unit."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from aiohttp import web

from .auth import TokenError
from .config import default_config_dir, load_config
from .server import create_application

BIND_HOST = "127.0.0.1"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pokadot")
    parser.add_argument("--config-dir", type=Path, default=None)
    parser.add_argument("--log-level", default="INFO")
    return parser


async def _serve(config_dir: Path) -> None:
    result = load_config(config_dir)
    if not result.ok:
        for error in result.errors:
            logging.error("config: %s", error)
        raise SystemExit(2)
    assert result.config is not None
    port = result.config.port
    try:
        application = create_application(config_dir, port)
    except TokenError as error:
        logging.error("auth: %s", error)
        raise SystemExit(2) from None
    runner = web.AppRunner(application, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, BIND_HOST, port)
    try:
        await site.start()
    except OSError as error:
        logging.error(
            "cannot listen on %s:%s: %s (is another pokadot already running?)",
            BIND_HOST,
            port,
            error.strerror or error,
        )
        await runner.cleanup()
        raise SystemExit(2) from None
    logging.info("pokadot listening on http://localhost:%s (config %s)", port, config_dir)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), format=LOG_FORMAT, stream=sys.stderr)
    # basicConfig is a no-op once the CLI has installed a handler, so set the level explicitly.
    logging.getLogger().setLevel(args.log_level.upper())
    config_dir = (args.config_dir or default_config_dir()).expanduser()
    try:
        asyncio.run(_serve(config_dir))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
