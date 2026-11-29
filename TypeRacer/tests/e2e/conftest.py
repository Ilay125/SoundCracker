"""Browser end-to-end tests: real backend + installed Chrome with a fake microphone.

Run from the TypeRacer folder:
    .venv\\Scripts\\python -m pytest tests/e2e

Chrome is started with a synthetic microphone (a generated WAV file) and with
the permission prompt auto-accepted, so getUserMedia still runs for real.
Set TYPERACER_E2E_HEADED=1 to watch the browser.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "backend", ROOT / "tools", Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import uvicorn  # noqa: E402
from playwright.sync_api import Browser, Page, sync_playwright  # noqa: E402

from make_test_audio import generate  # noqa: E402
from typeracer_backend.app import create_app  # noqa: E402
from typeracer_backend.config import Invite, Settings  # noqa: E402
from typeracer_backend.logging_setup import shutdown_logging  # noqa: E402

INVITE = "e2e-invite-code"
ARTIFACTS = Path(__file__).resolve().parent / "_artifacts"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    def __init__(self, data_dir: Path, invite: str = INVITE):
        self.settings = Settings(data_dir=data_dir, invites=[Invite(code=invite, label="e2e")])
        self.settings.consent = {
            "operator": "E2E test operator", "contact": "e2e@example.invalid",
            "access_statement": "Only the test can access this.", "use_statement": "Testing only.",
            "deletion_statement": "Send your participant ID to the contact.",
        }
        self.port = _free_port()
        self.app = create_app(self.settings)
        self.storage = self.app.state.storage
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning",
                                access_log=False)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self.thread.start()
        deadline = time.time() + 15
        while not self.server.started:
            if time.time() > deadline:
                raise RuntimeError("backend did not start")
            time.sleep(0.05)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)

    # -- what is on disk --
    def round_dirs(self) -> List[Path]:
        return sorted(p for p in self.storage.rounds_dir.glob("*/*/*") if p.is_dir())

    def stored(self) -> List[Dict[str, Any]]:
        out = []
        for d in self.round_dirs():
            out.append({
                "dir": d,
                "metadata": json.loads((d / "metadata.json").read_text(encoding="utf-8")),
                "events": json.loads((d / "events.json").read_text(encoding="utf-8")),
                "manifest": json.loads((d / "COMPLETE.json").read_text(encoding="utf-8")),
            })
        out.sort(key=lambda r: r["metadata"]["round_index"])
        return out

    def audit(self) -> List[Dict[str, Any]]:
        path = self.storage.logs_dir / "audit.log"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture
def server(tmp_path: Path) -> Iterator[LiveServer]:
    old_tempdir = tempfile.tempdir
    live = LiveServer(tmp_path / "data")
    live.start()
    yield live
    live.stop()
    tempfile.tempdir = old_tempdir
    shutdown_logging()


@pytest.fixture(scope="session")
def audio_files() -> Dict[str, Path]:
    return generate(ARTIFACTS)


@pytest.fixture(scope="session")
def playwright_instance():
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session")
def browsers(playwright_instance, audio_files):
    """One Chrome per fake-microphone file, started on first use."""
    cache: Dict[str, Browser] = {}

    def get(audio: str = "clicks") -> Browser:
        if audio not in cache:
            cache[audio] = playwright_instance.chromium.launch(
                channel="chrome",
                headless=os.environ.get("TYPERACER_E2E_HEADED") != "1",
                args=[
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    f"--use-file-for-fake-audio-capture={audio_files[audio]}",
                    "--autoplay-policy=no-user-gesture-required",
                ],
            )
        return cache[audio]

    yield get
    for b in cache.values():
        b.close()


COUNT_GUM = """
(() => {
  window.__gumCalls = 0;
  const md = navigator.mediaDevices;
  if (!md || !md.getUserMedia) return;
  const original = md.getUserMedia.bind(md);
  md.getUserMedia = (...args) => { window.__gumCalls += 1; return original(...args); };
})();
"""


@pytest.fixture
def new_page(browsers, server):
    """Factory: a fresh browser context (clean storage) with a page."""
    contexts = []

    def make(audio: str = "clicks") -> Page:
        context = browsers(audio).new_context()
        contexts.append(context)
        context.add_init_script(COUNT_GUM)
        page = context.new_page()
        page.set_default_timeout(20000)
        page.console_errors = []   # type: ignore[attr-defined]
        page.on("pageerror", lambda err: page.console_errors.append(str(err)))  # type: ignore[attr-defined]
        return page

    yield make
    for c in contexts:
        c.close()


@pytest.fixture
def page(new_page) -> Page:
    return new_page("clicks")
