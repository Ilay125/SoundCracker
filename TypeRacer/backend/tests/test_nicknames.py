"""Optional nicknames: a lookup aid for deletion, kept out of rounds, logs and exports."""

from __future__ import annotations

import io
import json
import uuid

import pytest

from helpers import PARTICIPANT, as_files, make_round
from typeracer_backend import cli
from typeracer_backend.models import Events, Metadata
from typeracer_backend.nicknames import NicknameError, NicknameStore, normalize
from typeracer_backend.storage import Storage

OTHER = "P-ZZZZZZZZ99"
THIRD = "P-YYYYYYYY88"


# -------------------------------------------------------------- normalising --

def test_same_nickname_despite_case_and_spacing():
    assert normalize("  Dan   the  Man ") == ("Dan the Man", "dan the man")
    assert normalize("DAN THE MAN")[1] == normalize("dan the man")[1]
    assert normalize("odd spaces\tand\ntabs")[0] == "odd spaces and tabs"   # any whitespace becomes one space
    assert normalize("דני")[0] == "דני"        # non-Latin names are fine


@pytest.mark.parametrize("bad", ["", "   ", "x" * 41, "a\x00b", "zero​width"])
def test_unusable_nicknames_are_refused(bad):
    with pytest.raises(NicknameError):
        normalize(bad)


def test_store_keeps_people_apart_and_one_nickname_per_id(tmp_path):
    store = NicknameStore(tmp_path)
    store.record(PARTICIPANT, "Dan")
    store.record(OTHER, "dan")            # someone else picked the same nickname
    store.record(THIRD, "Noa")
    assert [e["participant_id"] for e in store.lookup("DAN")] == [PARTICIPANT, OTHER]
    assert store.for_participant(THIRD) == "Noa"

    store.record(THIRD, "Noa K")          # the same ID changes its nickname
    assert store.lookup("noa") == [] and store.for_participant(THIRD) == "Noa K"
    assert len(store.entries()) == 3

    assert store.remove_participants([PARTICIPANT, "P-NOTTHERE22"]) == 1
    assert [e["participant_id"] for e in store.lookup("dan")] == [OTHER]


# ---------------------------------------------------------------------- API --

def put(client, metadata, events, wav, nickname=None):
    data = {} if nickname is None else {"nickname": nickname}
    return client.put(f"/api/rounds/{metadata['round_id']}", files=as_files(metadata, events, wav),
                      data=data, headers=client.invite_headers)


def nickname_file(client):
    path = client.storage.data_dir / "nicknames.json"
    return json.loads(path.read_text(encoding="utf-8"))["entries"] if path.exists() else None


def test_nickname_is_stored_beside_the_round_never_inside_it(client):
    metadata, events, wav = make_round()
    r = put(client, metadata, events, wav, nickname="  Quentin  Tester ")
    assert r.status_code == 201, r.text

    entries = nickname_file(client)
    assert [(e["nickname"], e["key"], e["participant_id"]) for e in entries] == \
        [("Quentin Tester", "quentin tester", PARTICIPANT)]

    round_dir = next(client.storage.rounds_dir.glob("*/*/*"))
    for path in list(round_dir.iterdir()) + list(client.storage.logs_dir.iterdir()):
        text = path.read_bytes().decode("utf-8", errors="ignore")
        assert "Quentin" not in text and "quentin" not in text, path.name
    audit = [json.loads(line) for line in
             (client.storage.logs_dir / "audit.log").read_text(encoding="utf-8").splitlines()]
    assert {"event": "nickname_recorded", "participant_id": PARTICIPANT}.items() <= audit[0].items()


def test_no_nickname_means_no_file_and_a_bad_one_never_costs_the_round(client):
    m1, e1, w1 = make_round()
    assert put(client, m1, e1, w1).status_code == 201
    assert nickname_file(client) is None

    m2, e2, w2 = make_round(participant_id=OTHER)
    assert put(client, m2, e2, w2, nickname="x" * 60).status_code == 201     # too long: ignored
    assert nickname_file(client) is None
    assert len(list(client.storage.rounds_dir.glob("*/*/*"))) == 2


def test_retry_keeps_one_entry_and_the_file_is_not_served(client):
    metadata, events, wav = make_round()
    assert put(client, metadata, events, wav, nickname="Dan").status_code == 201
    assert put(client, metadata, events, wav, nickname="Dan").status_code == 200   # already stored
    assert len(nickname_file(client)) == 1
    for path in ("/nicknames.json", "/data/nicknames.json", "/../data/nicknames.json", "/api/nicknames"):
        r = client.get(path)
        assert r.status_code in (404, 405) and "Dan" not in r.text, path


# ---------------------------------------------------------------------- CLI --

def store_round(storage: Storage, **kwargs):
    metadata, events, wav = make_round(**kwargs)
    storage.store_round(
        round_id=metadata["round_id"], metadata=Metadata.model_validate(metadata),
        events=Events.model_validate(events), metadata_bytes=json.dumps(metadata).encode(),
        events_bytes=json.dumps(events).encode(), audio=io.BytesIO(wav), invite_label="tests")
    return metadata


@pytest.fixture
def filled(tmp_path):
    """Dan on two browsers (two IDs), a different Dan, and Noa with two sessions."""
    storage = Storage(tmp_path / "data")
    store = NicknameStore(storage.data_dir)
    noa_sessions = (str(uuid.uuid4()), str(uuid.uuid4()))
    store_round(storage, participant_id=PARTICIPANT)
    store_round(storage, participant_id=PARTICIPANT)
    store_round(storage, participant_id=OTHER)
    store_round(storage, participant_id=THIRD, session_id=noa_sessions[0])
    store_round(storage, participant_id=THIRD, session_id=noa_sessions[1])
    store.record(PARTICIPANT, "Dan")
    store.record(OTHER, "dan")
    store.record(THIRD, "Noa")
    return storage, store, noa_sessions


def run(storage, *args):
    return cli.main(["--data-dir", str(storage.data_dir), *args])


def participants(storage):
    return sorted({r.participant_id for r in storage.iter_rounds()})


def test_nicknames_command_lists_and_looks_up(filled, capsys):
    storage, _, _ = filled
    assert run(storage, "nicknames") == 0
    out = capsys.readouterr().out
    assert "3 entries" in out and PARTICIPANT in out and '"Noa"' in out and "2 round(s)" in out

    assert run(storage, "nicknames", "DAN") == 0
    out = capsys.readouterr().out
    assert "2 entries" in out and PARTICIPANT in out and OTHER in out and THIRD not in out
    assert run(storage, "nicknames", "nobody") == 1

    assert run(storage, "list") == 0
    assert "nickname" in capsys.readouterr().out


def test_delete_by_nickname_single_match(filled, capsys):
    storage, store, _ = filled
    assert run(storage, "delete", "--nickname", "noa", "--dry-run") == 0
    assert THIRD in participants(storage)

    assert run(storage, "delete", "--nickname", " NOA ", "--yes") == 0
    assert participants(storage) == sorted([PARTICIPANT, OTHER])
    assert store.lookup("noa") == []
    assert "Removed 1 stored nickname" in capsys.readouterr().out
    audit = [json.loads(line) for line in
             (storage.logs_dir / "audit.log").read_text(encoding="utf-8").splitlines()]
    assert audit[-1]["filter"] == {"by": "nickname", "participant_ids": [THIRD]}
    assert "noa" not in json.dumps(audit).lower()


def test_delete_by_shared_nickname_asks_which(filled, monkeypatch, capsys):
    storage, store, _ = filled
    # several IDs: --yes alone must not guess
    assert run(storage, "delete", "--nickname", "dan", "--yes") == 2
    assert len(participants(storage)) == 3

    answers = iter(["2", "delete"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    assert run(storage, "delete", "--nickname", "dan") == 0
    assert participants(storage) == sorted([PARTICIPANT, THIRD])     # only the second Dan is gone
    assert [e["participant_id"] for e in store.lookup("dan")] == [PARTICIPANT]
    assert "Several IDs under one nickname" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda _prompt: "")         # Enter cancels
    store.record(OTHER, "dan")
    assert run(storage, "delete", "--nickname", "dan") == 1
    assert PARTICIPANT in participants(storage)

    answers = iter(["all", "delete"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    assert run(storage, "delete", "--nickname", "dan") == 0
    assert participants(storage) == [THIRD] and store.lookup("dan") == []


def test_other_deletes_forget_the_nickname_only_when_nothing_is_left(filled):
    storage, store, (first_session, _) = filled
    assert run(storage, "delete", "--session", first_session, "--yes") == 0
    assert store.for_participant(THIRD) == "Noa"                      # one session remains
    assert run(storage, "delete", "--participant", THIRD, "--yes") == 0
    assert store.for_participant(THIRD) is None
    assert run(storage, "delete", "--nickname", "dan", "--participant", PARTICIPANT) == 2
    assert run(storage, "delete", "--nickname", "nobody", "--yes") == 1


def test_export_contains_no_nickname(filled, tmp_path):
    storage, _, _ = filled
    out = tmp_path / "export"
    assert run(storage, "export", "--out", str(out)) == 0
    assert not list(out.rglob("nicknames.json"))
    for path in out.rglob("*"):
        if "banks" in path.parts:
            continue          # the passage bank is fiction and has its own Dans and Noas
        if path.is_file() and path.suffix in (".json", ".csv", ".txt", ".md"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert '"Dan"' not in text and "Noa" not in text, path
