"""Invite codes: what the config accepts, live reload after an edit, and the printed link."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from typeracer_backend import cli
from typeracer_backend.app import create_app
from typeracer_backend.config import ConfigError, load_settings
from typeracer_backend.logging_setup import shutdown_logging

TEMPLATE = """
[server]
data_dir = "{data}"

[[invite]]
code = "{code}"
label = "friends"
"""


def write_config(path: Path, code: str, data: Path) -> None:
    path.write_text(TEMPLATE.format(code=code, data=data.as_posix()), encoding="utf-8")
    # make sure the change is visible even on a filesystem with coarse timestamps
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))


@pytest.fixture
def live(tmp_path):
    config = tmp_path / "server.toml"
    write_config(config, "first-code", tmp_path / "data")
    old_tempdir = tempfile.tempdir
    with TestClient(create_app(load_settings(config))) as client:
        yield client, config, tmp_path / "data"
    tempfile.tempdir = old_tempdir
    shutdown_logging()


def verify(client, code):
    return client.post("/api/invite/verify", headers={"X-Invite-Code": code}).status_code


def test_changing_the_code_in_the_file_works_without_a_restart(live):
    client, config, data = live
    assert verify(client, "first-code") == 200 and verify(client, "second-code") == 401

    write_config(config, "second-code", data)          # edit and save, server keeps running
    assert verify(client, "second-code") == 200
    assert verify(client, "first-code") == 401          # the old code stops working at once


def test_a_broken_edit_keeps_the_previous_code_and_is_logged(live):
    client, config, data = live
    write_config(config, "abc", data)                   # too short
    assert verify(client, "first-code") == 200 and verify(client, "abc") == 401
    config.write_text("this is [not toml", encoding="utf-8")
    st = config.stat()
    os.utime(config, ns=(st.st_atime_ns, st.st_mtime_ns + 9_000_000))
    assert verify(client, "first-code") == 200
    log = (data / "logs" / "backend.log").read_text(encoding="utf-8")
    assert "keeping the previous invite codes" in log and "at least 4 characters" in log

    write_config(config, "good-again", data)            # fixing the file recovers by itself
    assert verify(client, "good-again") == 200 and verify(client, "first-code") == 401


def test_short_and_symbol_codes_are_accepted(tmp_path):
    config = tmp_path / "server.toml"
    for code in ("abcd", "friends2026", "a#b&c+d%e=f"):
        write_config(config, code, tmp_path / "data")
        assert load_settings(config).invites[0].code == code


@pytest.mark.parametrize("code,fragment", [
    ("abc", "at least 4 characters (it has 3)"),
    ("CHANGE-ME-BEFORE-SHARING", "replace the example invite code"),
    ("two words", "no spaces"),
    ("קוד-סודי", "English letters"),
])
def test_unusable_codes_are_refused_with_a_clear_reason(tmp_path, code, fragment):
    config = tmp_path / "server.toml"
    write_config(config, code, tmp_path / "data")
    with pytest.raises(ConfigError) as exc:
        load_settings(config)
    assert fragment in str(exc.value)


def test_invite_command_prints_a_link_that_survives_symbols(tmp_path, capsys):
    config = tmp_path / "server.toml"
    write_config(config, "a#b&c+d", tmp_path / "data")
    assert cli.main(["--config", str(config), "invite"]) == 0
    out = capsys.readouterr().out
    assert "code: a#b&c+d" in out
    assert "http://localhost:8000/?invite=a%23b%26c%2Bd" in out
    assert "short code" in out
