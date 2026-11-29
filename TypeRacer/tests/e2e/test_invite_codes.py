"""Invite codes in the browser: links with symbols, typing the code, and codes that cannot be valid."""

from __future__ import annotations

import tempfile
from urllib.parse import quote

import pytest

from conftest import LiveServer
from e2e_helpers import wait_screen
from typeracer_backend.logging_setup import shutdown_logging

SYMBOL_CODE = "a#b&c+d%e"


@pytest.fixture
def symbol_server(tmp_path):
    old_tempdir = tempfile.tempdir
    live = LiveServer(tmp_path / "data", invite=SYMBOL_CODE)
    live.start()
    yield live
    live.stop()
    tempfile.tempdir = old_tempdir
    shutdown_logging()


def test_link_with_an_encoded_symbol_code_opens_the_study(new_page, symbol_server):
    page = new_page()
    page.goto(f"{symbol_server.url}/?invite={quote(SYMBOL_CODE, safe='')}")
    page.wait_for_selector("#consent-dialog[open]")
    assert "invite=" not in page.url


def test_typing_the_code_works_and_impossible_codes_get_a_clear_message(new_page, symbol_server):
    page = new_page()
    page.goto(f"{symbol_server.url}/")
    wait_screen(page, "invite")

    page.fill("#invite-input", "קוד")          # not ASCII: can never be a code
    page.click("#invite-form button[type=submit]")
    page.wait_for_function("() => document.getElementById('invite-error').textContent.length > 0")
    assert "not valid" in page.inner_text("#invite-error")

    page.fill("#invite-input", "wrong-code")
    page.click("#invite-form button[type=submit]")
    page.wait_for_function("() => document.getElementById('invite-error').textContent.includes('not valid')")

    page.fill("#invite-input", f"  {SYMBOL_CODE}  ")           # spaces around it are forgiven
    page.click("#invite-form button[type=submit]")
    page.wait_for_selector("#consent-dialog[open]")
