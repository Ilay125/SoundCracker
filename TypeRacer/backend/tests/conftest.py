from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
for p in (str(BACKEND), str(Path(__file__).resolve().parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient  # noqa: E402

from helpers import INVITE  # noqa: E402
from typeracer_backend.app import create_app  # noqa: E402
from typeracer_backend.config import Invite, Settings  # noqa: E402
from typeracer_backend.logging_setup import shutdown_logging  # noqa: E402


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", invites=[Invite(code=INVITE, label="tests")])


@pytest.fixture
def client(settings: Settings):
    old_tempdir = tempfile.tempdir
    app = create_app(settings)
    with TestClient(app) as c:
        c.storage = app.state.storage          # type: ignore[attr-defined]
        c.invite_headers = {"X-Invite-Code": INVITE}     # type: ignore[attr-defined]
        yield c
    tempfile.tempdir = old_tempdir
    shutdown_logging()
