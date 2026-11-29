"""The operator's one-screen status report."""

from __future__ import annotations

import io
import json
from pathlib import Path

from helpers import PARTICIPANT, make_round
from typeracer_backend import cli
from typeracer_backend.logging_setup import audit, setup_logging, shutdown_logging
from typeracer_backend.models import Events, Metadata
from typeracer_backend.nicknames import NicknameStore
from typeracer_backend.storage import Storage

CONFIG = """
[server]
port = 59999
data_dir = "{data}"

[[invite]]
code = "status-test-code"
label = "friends"

[consent]
operator = "{operator}"
contact = "{contact}"
"""


def make_config(tmp_path: Path, operator="Three students", contact="the group chat") -> Path:
    path = tmp_path / "server.toml"
    path.write_text(CONFIG.format(data=(tmp_path / "data").as_posix(), operator=operator,
                                  contact=contact), encoding="utf-8")
    return path


def store(storage: Storage, **kwargs):
    metadata, events, wav = make_round(**kwargs)
    storage.store_round(
        round_id=metadata["round_id"], metadata=Metadata.model_validate(metadata),
        events=Events.model_validate(events), metadata_bytes=json.dumps(metadata).encode(),
        events_bytes=json.dumps(events).encode(), audio=io.BytesIO(wav), invite_label="t")
    return metadata


def test_status_of_a_healthy_server_with_data(tmp_path, capsys, monkeypatch):
    config = make_config(tmp_path)
    storage = Storage(tmp_path / "data")
    m1 = store(storage)
    store(storage, status="interrupted")
    store(storage, participant_id="P-ZZZZZZZZ99")
    NicknameStore(storage.data_dir).record(PARTICIPANT, "Dan")
    setup_logging(storage.logs_dir, console=False)
    audit("round_stored", round_id=m1["round_id"], participant_id=PARTICIPANT, passage_id="p0001")
    audit("nickname_recorded", participant_id=PARTICIPANT)
    shutdown_logging()
    monkeypatch.setattr(cli, "_local_health",
                        lambda host, port: ({"version": "0.1.0", "storage_writable": True}, ""))

    assert cli.main(["--config", str(config), "status"]) == 0
    out = capsys.readouterr().out
    assert "RUNNING on http://127.0.0.1:59999" in out
    assert "3 (2 completed, 1 partial) from 2 participant(s) in 3 session(s)" in out
    assert "nicknames:      1" in out and "received today: 3" in out
    assert "round_stored" in out and "p0001" in out
    assert "nickname_recorded" not in out and "Dan" not in out        # no nickname text on screen
    assert "status-test-code" not in out                               # nor the invite code
    assert "none found" in out


def test_status_reports_problems_and_exits_nonzero(tmp_path, capsys):
    config = make_config(tmp_path, operator="REPLACE: who runs this", contact="")
    storage = Storage(tmp_path / "data")
    setup_logging(storage.logs_dir, console=False)
    audit("upload_rejected", round_id="x", problems=["audio: not a RIFF/WAVE file"])
    shutdown_logging()

    assert cli.main(["--config", str(config), "status"]) == 1          # nothing listens on 59999
    out = capsys.readouterr().out
    assert "NOT RUNNING" in out and "typeracer serve" in out
    assert "REPLACE placeholders" in out
    assert "empty contact" in out
    assert "1 upload(s) were rejected or failed in the last 24 hours" in out
    assert "0 (0 completed, 0 partial)" in out
