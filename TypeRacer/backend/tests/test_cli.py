"""Operator tools: list, coverage, export, delete, verify-storage, schema, banks."""

from __future__ import annotations

import copy
import csv
import io
import json
import uuid

import pytest

from helpers import PARTICIPANT, make_round
from typeracer_backend import bank, cli
from typeracer_backend.models import Events, Metadata, json_schemas
from typeracer_backend.storage import Storage

OTHER = "P-ZZZZZZZZ99"
HARDWARE = {
    "form_skipped": False, "keyboard_type": "builtin",
    "brand": {"id": "laptop.lenovo", "label": "Lenovo"},
    "line": {"id": "laptop.lenovo.thinkpad", "label": "ThinkPad"},
    "variant": {"id": "laptop.lenovo.thinkpad.t14", "label": "ThinkPad T14"},
    "product_free_text": None, "layout": {"id": "us-qwerty", "label": "English (US), QWERTY"},
    "microphone_type": "builtin", "product_bank_version": "test", "browser_layout_probe": None,
}


def store(storage: Storage, **kwargs):
    metadata, events, wav = make_round(**kwargs)
    storage.store_round(
        round_id=metadata["round_id"], metadata=Metadata.model_validate(metadata),
        events=Events.model_validate(events), metadata_bytes=json.dumps(metadata).encode(),
        events_bytes=json.dumps(events).encode(), audio=io.BytesIO(wav), invite_label="tests")
    return metadata


@pytest.fixture
def filled(tmp_path):
    """Two participants: one with two sessions and reported hardware, one who skipped the form."""
    storage = Storage(tmp_path / "data")
    s1, s2 = str(uuid.uuid4()), str(uuid.uuid4())
    rounds = [
        store(storage, session_id=s1, hardware=HARDWARE),
        store(storage, session_id=s1, hardware=HARDWARE),
        store(storage, session_id=s2, hardware=HARDWARE),
        store(storage, participant_id=OTHER),
    ]
    return storage, rounds, (s1, s2)


def run(storage, *args):
    return cli.main(["--data-dir", str(storage.data_dir), *args])


def test_list_and_verify(filled, capsys):
    storage, rounds, _ = filled
    assert run(storage, "list") == 0
    out = capsys.readouterr().out
    assert "4 round(s), 2 participant(s), 3 session(s)" in out
    assert run(storage, "verify-storage") == 0

    victim = next(storage.iter_rounds()).path / "audio.wav"
    victim.write_bytes(victim.read_bytes()[:-4] + b"\x01\x02\x03\x04")
    assert run(storage, "verify-storage") == 1
    assert "does not match its checksum" in capsys.readouterr().out


def test_export_is_pooled_and_carries_hardware_metadata(filled, tmp_path, capsys):
    storage, rounds, _ = filled
    out = tmp_path / "export"
    assert run(storage, "export", "--out", str(out), "--zip") == 0
    assert (tmp_path / "export.zip").is_file()

    with open(out / "index.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4
    by_id = {r["round_id"]: r for r in rows}
    reported = by_id[rounds[0]["round_id"]]
    assert reported["brand_id"] == "laptop.lenovo" and reported["brand_label"] == "Lenovo"
    assert reported["variant_id"] == "laptop.lenovo.thinkpad.t14"
    assert reported["hardware_group_label"] == "Lenovo / ThinkPad / ThinkPad T14"
    assert reported["layout_id"] == "us-qwerty" and reported["microphone_type"] == "builtin"
    skipped = by_id[rounds[3]["round_id"]]
    assert skipped["hardware_form_skipped"] == "True" and skipped["hardware_group_id"] == "unreported"

    for r in rounds:
        d = out / "rounds" / r["round_id"]
        assert sorted(p.name for p in d.iterdir()) == ["COMPLETE.json", "audio.wav", "events.json", "metadata.json"]
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert cov["pooled"]["rounds"] == 4 and cov["pooled"]["participants"] == 2
    assert set(cov["by_hardware"]) == {"laptop.lenovo.thinkpad.t14", "unreported"}
    assert (out / "schema" / "metadata.schema.json").is_file()
    assert (out / "banks" / "charset.json").is_file()
    info = json.loads((out / "EXPORT_INFO.json").read_text())
    assert info["rounds"] == 4 and info["sessions"] == 3

    # refuses to overwrite an existing export
    assert run(storage, "export", "--out", str(out)) == 2
    audit = (storage.logs_dir / "audit.log").read_text(encoding="utf-8")
    assert '"event": "export"' in audit


def test_coverage_counts_characters_and_physical_keys(filled, capsys):
    storage, _, _ = filled
    assert run(storage, "coverage", "--json") == 0
    cov = json.loads(capsys.readouterr().out)
    pooled = cov["pooled"]
    # every synthetic round types "Hi" with ShiftLeft
    assert pooled["characters"]["H"] == {"clean": 4, "flagged": 0}
    assert pooled["characters"]["i"]["clean"] == 4
    assert pooled["physical_keys"]["KeyH"]["clean"] == 4
    assert pooled["physical_keys"]["ShiftLeft"]["clean"] == 4
    assert "ShiftRight" in pooled["physical_keys_never_seen"]
    assert "z" in pooled["characters_never_seen"]
    assert cov["by_hardware"]["laptop.lenovo.thinkpad.t14"]["rounds"] == 3

    assert run(storage, "coverage", "--by-hardware") == 0
    text = capsys.readouterr().out
    assert text.index("POOLED DATASET COVERAGE") < text.index("Lenovo / ThinkPad / ThinkPad T14")


def test_flagged_presses_are_counted_separately(tmp_path):
    from typeracer_backend.coverage import dataset_coverage
    storage = Storage(tmp_path / "data")
    metadata, events, wav = make_round()
    events = copy.deepcopy(events)
    events["key_events"][4]["flags"] = ["overlap"]     # the "i" press
    storage.store_round(
        round_id=metadata["round_id"], metadata=Metadata.model_validate(metadata),
        events=Events.model_validate(events), metadata_bytes=json.dumps(metadata).encode(),
        events_bytes=json.dumps(events).encode(), audio=io.BytesIO(wav), invite_label="t")
    cov = dataset_coverage(storage.iter_rounds(), bank.load_charset())
    assert cov["pooled"]["characters"]["i"] == {"clean": 0, "flagged": 1}
    assert cov["pooled"]["characters"]["H"] == {"clean": 1, "flagged": 0}


def test_delete_by_session_then_by_participant(filled, capsys):
    storage, rounds, (s1, s2) = filled
    assert run(storage, "delete", "--session", s1, "--dry-run") == 0
    assert sum(1 for _ in storage.iter_rounds()) == 4

    assert run(storage, "delete", "--session", s1, "--yes") == 0
    left = list(storage.iter_rounds())
    assert len(left) == 2 and all(r.session_id != s1 for r in left)
    assert not (storage.rounds_dir / PARTICIPANT / s1).exists()

    assert run(storage, "delete", "--participant", PARTICIPANT, "--yes") == 0
    left = list(storage.iter_rounds())
    assert [r.participant_id for r in left] == [OTHER]
    assert not (storage.rounds_dir / PARTICIPANT).exists()

    assert run(storage, "delete", "--participant", PARTICIPANT, "--yes") == 1   # nothing left
    assert run(storage, "delete") == 2                                           # no filter
    audit = [json.loads(line) for line in
             (storage.logs_dir / "audit.log").read_text(encoding="utf-8").splitlines()]
    deletes = [a for a in audit if a["event"] == "delete"]
    assert len(deletes) == 2 and len(deletes[0]["rounds"]) == 2
    assert "exports made earlier" in capsys.readouterr().out


def test_delete_asks_for_confirmation(filled, monkeypatch):
    storage, _, _ = filled
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert run(storage, "delete", "--participant", OTHER) == 1
    assert sum(1 for _ in storage.iter_rounds()) == 4
    monkeypatch.setattr("builtins.input", lambda _prompt: "delete")
    assert run(storage, "delete", "--participant", OTHER) == 0
    assert sum(1 for _ in storage.iter_rounds()) == 3


def test_schema_command_matches_the_committed_schema_files(tmp_path):
    assert cli.main(["schema", "--out", str(tmp_path)]) == 0
    for name, schema in json_schemas().items():
        assert json.loads((tmp_path / name).read_text()) == schema
        committed = bank.REPO_ROOT / "docs" / "schema" / name
        assert committed.is_file(), f"run: python -m typeracer_backend schema  ({name} missing)"
        assert json.loads(committed.read_text()) == schema, f"docs/schema/{name} is out of date"


# ---------------------------------------------------------------- data banks --

def test_passage_bank_is_valid_and_complete():
    charset = bank.load_charset()
    assert bank.validate_charset(charset) == []
    passages = bank.load_bank()
    assert bank.validate_passages(passages, charset, expect_total=1500, min_passages_per_char=30) == []
    assert [p["id"] for p in passages] == [f"p{n:04d}" for n in range(1, 1501)]


def test_passage_index_is_in_sync_with_the_files():
    committed = bank.load_json(bank.DEFAULT_DATA_DIR / "passages" / "index.json")
    assert committed == bank.build_index(), "run: python tools/validate_banks.py --write-index"


def test_product_bank_is_valid():
    pb = bank.load_product_bank()
    assert bank.validate_product_bank(pb) == []
    brands = {i["label"] for i in pb["external"]["items"]}
    assert {"Logitech", "Razer", "Keychron", "Corsair", "SteelSeries", "HyperX", "Microsoft"} <= brands
    makers = {i["label"]: {c["label"] for c in i["children"]} for i in pb["builtin"]["items"]}
    assert {"Zenbook", "Vivobook", "ROG"} <= makers["ASUS"]
    assert {"ThinkPad", "IdeaPad", "Yoga", "Legion"} <= makers["Lenovo"]
    assert {"XPS", "Inspiron", "Latitude", "Alienware"} <= makers["Dell"]
    assert {"HP", "Apple", "Acer", "MSI"} <= set(makers)


def test_validator_catches_bad_passages():
    charset = bank.load_charset()
    good = "Quinn found 3 keys under the mat at 7:45 and tried each one twice; none fit the old blue door. \"Odd,\" she said (mostly to the cat). Then it opened!"
    cases = {
        "charset": good.replace("Odd", "Od’d"),
        "length": "Too short.",
        "duplicate": good,
    }
    passages = [{"id": "p0001", "kind": "story", "text": good}]
    passages.append({"id": "p0002", "kind": "story", "text": cases["charset"]})
    passages.append({"id": "p0003", "kind": "quote", "text": cases["length"]})
    passages.append({"id": "p0004", "kind": "story", "text": cases["duplicate"]})
    passages.append({"id": "p0004", "kind": "poem", "text": good + " More words here."})
    problems = "\n".join(bank.validate_passages(passages, charset))
    for needle in ("outside the charset", "length 10", "same text as p0001", "duplicate id p0004",
                   "kind must be", "near-duplicate"):
        assert needle in problems, needle
