"""Shared pytest fixtures."""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

_WORKSPACE_TMP = Path(__file__).resolve().parents[1] / ".tmp-test"
_WORKSPACE_TMP.mkdir(parents=True, exist_ok=True)
os.environ["TMP"] = str(_WORKSPACE_TMP)
os.environ["TEMP"] = str(_WORKSPACE_TMP)
tempfile.tempdir = str(_WORKSPACE_TMP)

from app.apps.admin import create_admin_app  # noqa: E402
from app.apps.ingest import create_ingest_app  # noqa: E402
from app.apps.metrics import create_metrics_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.engine.state.state import AppState  # noqa: E402

ADMIN_TOKEN = "test-admin-token"
ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
def data_dir():
    path = _WORKSPACE_TMP / f"hub-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest_asyncio.fixture
async def hub(data_dir):
    settings = Settings(
        data_dir=data_dir,
        admin_token=ADMIN_TOKEN,
        host="127.0.0.1",
        hub_port=0,
        ingest_port=0,
        metrics_port=0,
    )
    state = AppState(settings)
    await state.start()
    try:
        yield state
    finally:
        await state.stop()


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


@pytest_asyncio.fixture
async def admin(hub):
    async with _client(create_admin_app(hub)) as client:
        yield client


@pytest_asyncio.fixture
async def ingest(hub):
    async with _client(create_ingest_app(hub)) as client:
        yield client


@pytest_asyncio.fixture
async def metrics(hub):
    async with _client(create_metrics_app(hub)) as client:
        yield client
