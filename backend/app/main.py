"""Process entry point: run the three listeners in one asyncio loop."""

from __future__ import annotations

import asyncio
import logging
import signal

import uvicorn

from app.apps.admin import create_admin_app
from app.apps.ingest import create_ingest_app
from app.apps.metrics import create_metrics_app
from app.config import Settings
from app.engine.state.state import AppState

LOG = logging.getLogger("merlin.metrics")


async def serve(state: AppState) -> None:
    settings = state.settings
    configs = [
        uvicorn.Config(
            create_admin_app(state),
            host=settings.host,
            port=settings.hub_port,
            log_level=settings.log_level,
            access_log=False,
        ),
        uvicorn.Config(
            create_ingest_app(state),
            host=settings.host,
            port=settings.ingest_port,
            log_level=settings.log_level,
            access_log=False,
        ),
        uvicorn.Config(
            create_metrics_app(state),
            host=settings.host,
            port=settings.metrics_port,
            log_level=settings.log_level,
            access_log=False,
        ),
    ]
    servers = [uvicorn.Server(config) for config in configs]
    for server in servers:
        # One process-wide signal handler manages all three servers.
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    def stop(*_: object) -> None:
        for server in servers:
            server.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, stop)
        except (ValueError, OSError):
            pass

    await state.start()
    LOG.info(
        "listening admin=%s:%s ingest=%s:%s metrics=%s:%s",
        settings.host,
        settings.hub_port,
        settings.host,
        settings.ingest_port,
        settings.host,
        settings.metrics_port,
    )
    try:
        await asyncio.gather(*(server.serve() for server in servers))
    finally:
        await state.stop()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings = Settings()
    state = AppState(settings)
    try:
        asyncio.run(serve(state))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
