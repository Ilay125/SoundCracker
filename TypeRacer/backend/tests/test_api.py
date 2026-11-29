"""Upload API: auth, validation, atomic storage, idempotent retries."""

from __future__ import annotations

import copy
import json
import struct
import uuid

from helpers import INVITE, as_files, chunk, click_samples, make_round, make_wav, with_audio


def stored_round_dirs(client):
    return sorted(p for p in client.storage.rounds_dir.glob("*/*/*") if p.is_dir())


def staging_leftovers(client):
    return [p for p in client.storage.incoming_dir.iterdir() if p.name != "_spool"]


def put(client, round_id, metadata, events, wav, headers=None):
    return client.put(f"/api/rounds/{round_id}", files=as_files(metadata, events, wav),
                      headers=client.invite_headers if headers is None else headers)


# ------------------------------------------------------------ basic endpoints --

def test_health_and_public_config_do_not_leak_secrets(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok" and health.json()["storage_writable"] is True
    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert INVITE not in cfg.text
    assert cfg.json()["consent_has_placeholders"] is True
    assert cfg.headers["cache-control"] == "no-store"


def test_invite_verify_and_short_pause_after_a_burst_of_wrong_codes(client):
    assert client.post("/api/invite/verify", headers=client.invite_headers).status_code == 200
    assert client.post("/api/invite/verify").status_code == 401
    # a few mistakes cost nothing
    for _ in range(5):
        assert client.post("/api/invite/verify", headers={"X-Invite-Code": "wrong"}).status_code == 401
    assert client.post("/api/invite/verify", headers=client.invite_headers).status_code == 200
    # ten wrong codes in a row: a 30-second pause, and the message says so
    for _ in range(4):
        assert client.post("/api/invite/verify", headers={"X-Invite-Code": "wrong"}).status_code == 401
    paused = client.post("/api/invite/verify", headers=client.invite_headers)
    assert paused.status_code == 429 and "30 seconds" in paused.json()["message"]


def test_pause_is_30_seconds_and_ends_by_itself():
    import time

    from typeracer_backend.auth import LOCKOUT_SECONDS, MAX_FAILURES, FailureLimiter

    assert (MAX_FAILURES, LOCKOUT_SECONDS) == (10, 30.0)
    limiter = FailureLimiter(max_failures=3, window_s=0.3)   # same rule, shrunk so the test is quick
    for _ in range(3):
        limiter.record_failure("someone")
    assert limiter.blocked("someone") and not limiter.blocked("someone-else")
    time.sleep(0.4)
    assert not limiter.blocked("someone")


def test_unknown_api_path_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.json()["error"] == "not_found"


# -------------------------------------------------------------------- uploads --

def test_upload_stores_all_three_files_and_manifest(client):
    metadata, events, wav = make_round()
    rid = metadata["round_id"]
    r = put(client, rid, metadata, events, wav)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "stored"

    dirs = stored_round_dirs(client)
    assert len(dirs) == 1
    d = dirs[0]
    assert d.name == rid and d.parent.name == metadata["session_id"]
    assert d.parent.parent.name == metadata["participant_id"]
    assert sorted(p.name for p in d.iterdir()) == ["COMPLETE.json", "audio.wav", "events.json", "metadata.json"]
    assert (d / "audio.wav").read_bytes() == wav
    assert json.loads((d / "events.json").read_text()) == events
    manifest = json.loads((d / "COMPLETE.json").read_text())
    assert manifest["invite_label"] == "tests"
    assert manifest["files"]["audio.wav"]["bytes"] == len(wav)
    assert manifest["audio"]["container_format_tag"] == 3
    assert INVITE not in (d / "COMPLETE.json").read_text()
    assert staging_leftovers(client) == []


def test_retry_with_same_content_is_idempotent(client):
    metadata, events, wav = make_round()
    rid = metadata["round_id"]
    assert put(client, rid, metadata, events, wav).status_code == 201
    again = put(client, rid, metadata, events, wav)
    assert again.status_code == 200 and again.json()["status"] == "already_stored"
    assert len(stored_round_dirs(client)) == 1
    assert staging_leftovers(client) == []


def test_same_id_with_different_content_is_a_conflict_and_keeps_the_original(client):
    metadata, events, wav = make_round()
    rid = metadata["round_id"]
    assert put(client, rid, metadata, events, wav).status_code == 201
    other = make_wav([0.25] * 4800)
    r = put(client, rid, with_audio(metadata, other), events, other)
    assert r.status_code == 409
    d = stored_round_dirs(client)[0]
    assert (d / "audio.wav").read_bytes() == wav


def test_failed_second_upload_leaves_the_first_intact(client):
    session = str(uuid.uuid4())
    m1, e1, w1 = make_round(session_id=session)
    m2, e2, w2 = make_round(session_id=session)
    assert put(client, m1["round_id"], m1, e1, w1).status_code == 201

    broken = w2[: len(w2) // 2]   # connection cut mid-file
    r = put(client, m2["round_id"], m2, e2, broken)
    assert r.status_code == 422
    assert [d.name for d in stored_round_dirs(client)] == [m1["round_id"]]
    assert staging_leftovers(client) == []
    assert client.storage.verify() == []

    retry = put(client, m2["round_id"], m2, e2, w2)
    assert retry.status_code == 201
    assert sorted(d.name for d in stored_round_dirs(client)) == sorted([m1["round_id"], m2["round_id"]])


def test_upload_requires_a_valid_invite(client):
    metadata, events, wav = make_round()
    assert put(client, metadata["round_id"], metadata, events, wav, headers={}).status_code == 401
    assert put(client, metadata["round_id"], metadata, events, wav,
               headers={"X-Invite-Code": "not-the-code"}).status_code == 401
    assert stored_round_dirs(client) == []


def test_round_id_must_be_a_uuid_and_match_the_metadata(client):
    metadata, events, wav = make_round()
    assert put(client, "not-a-uuid", metadata, events, wav).status_code == 400
    r = put(client, str(uuid.uuid4()), metadata, events, wav)
    assert r.status_code == 422 and "round id" in r.text
    assert client.put("/api/rounds/..%2F..%2Fevil", files=as_files(metadata, events, wav),
                      headers=client.invite_headers).status_code in (400, 404)
    assert stored_round_dirs(client) == []


def test_missing_part_is_rejected(client):
    metadata, events, wav = make_round()
    files = as_files(metadata, events, wav)
    del files["audio"]
    r = client.put(f"/api/rounds/{metadata['round_id']}", files=files, headers=client.invite_headers)
    assert r.status_code == 400 and r.json()["error"] == "missing_parts"


def test_schema_violations_are_rejected(client):
    metadata, events, wav = make_round()
    rid = metadata["round_id"]

    bad = copy.deepcopy(metadata)
    bad["participant_id"] = "../../etc"
    assert put(client, rid, bad, events, wav).status_code == 422

    bad = copy.deepcopy(metadata)
    bad["participant_name"] = "Someone"     # unknown fields are not accepted
    assert put(client, rid, bad, events, wav).status_code == 422

    bad_events = copy.deepcopy(events)
    bad_events["key_events"][1]["classification"] = "rejected"   # no reason given
    assert put(client, rid, metadata, bad_events, wav).status_code == 422

    bad_events = copy.deepcopy(events)
    bad_events["key_events"][2]["seq"] = 1    # not increasing
    assert put(client, rid, metadata, bad_events, wav).status_code == 422

    r = client.put(f"/api/rounds/{rid}", headers=client.invite_headers, files={
        "metadata": ("metadata.json", b"{not json", "application/json"),
        "events": ("events.json", json.dumps(events).encode(), "application/json"),
        "audio": ("audio.wav", wav, "audio/wav")})
    assert r.status_code == 422
    assert stored_round_dirs(client) == [] and staging_leftovers(client) == []


def test_audio_must_match_the_metadata(client):
    metadata, events, wav = make_round()
    rid = metadata["round_id"]

    longer = make_wav(click_samples(9600))
    r = put(client, rid, with_audio(metadata, longer), events, longer)
    assert r.status_code == 422 and "samples" in r.text

    other_rate = make_wav(click_samples(4800), rate=44100)
    assert put(client, rid, with_audio(metadata, other_rate), events, other_rate).status_code == 422

    r = put(client, rid, metadata, events, make_wav([0.1] * 4800))   # checksum mismatch
    assert r.status_code == 422 and "checksum" in r.text
    assert stored_round_dirs(client) == [] and staging_leftovers(client) == []


def test_unacceptable_audio_is_rejected(client):
    metadata, events, _ = make_round()
    rid = metadata["round_id"]
    pcm16 = (b"RIFF" + struct.pack("<I", 4 + 24 + 8 + 9600) + b"WAVE"
             + chunk(b"fmt ", struct.pack("<HHIIHH", 1, 1, 48000, 96000, 2, 16))
             + chunk(b"data", b"\x00" * 9600))
    stereo = make_wav([0.1] * 9600, channels=2)
    nan = make_wav([0.0] * 4799 + [float("nan")])
    for label, audio in (("pcm16", pcm16), ("stereo", stereo), ("nan", nan), ("garbage", b"hello")):
        r = put(client, rid, with_audio(metadata, audio), events, audio)
        assert r.status_code == 422, label
        assert "audio" in r.text, label
    assert stored_round_dirs(client) == [] and staging_leftovers(client) == []


def test_extensible_float_wav_is_accepted(client):
    metadata, events, _ = make_round()
    wav = make_wav(click_samples(4800), extensible=True)
    r = put(client, metadata["round_id"], with_audio(metadata, wav), events, wav)
    assert r.status_code == 201, r.text
    manifest = json.loads((stored_round_dirs(client)[0] / "COMPLETE.json").read_text())
    assert manifest["audio"]["container_format_tag"] == 0xFFFE


def test_gap_map_must_tile_the_file(client):
    metadata, events, wav = make_round()
    rid = metadata["round_id"]
    start = metadata["audio"]["recording_start_frame"]

    good = copy.deepcopy(metadata)
    good["audio"]["segments"] = [
        {"file_start": 0, "context_frame_start": start, "length": 1000},
        {"file_start": 1128, "context_frame_start": start + 1128, "length": 4800 - 1128}]
    good["audio"]["gaps"] = [{"file_start": 1000, "context_frame_start": start + 1000,
                              "length": 128, "reason": "missing_frames"}]

    hole = copy.deepcopy(good)
    hole["audio"]["gaps"] = []
    assert put(client, rid, hole, events, wav).status_code == 422

    shifted = copy.deepcopy(good)
    shifted["audio"]["segments"][1]["context_frame_start"] += 128   # not frame-linear
    assert put(client, rid, shifted, events, wav).status_code == 422

    assert put(client, rid, good, events, wav).status_code == 201


def test_interrupted_round_is_accepted_but_incomplete_completed_round_is_not(client):
    metadata, events, wav = make_round(status="interrupted")
    assert put(client, metadata["round_id"], metadata, events, wav).status_code == 201

    m2, e2, w2 = make_round()
    m2["stats"]["chars_completed"] = 1
    assert put(client, m2["round_id"], m2, e2, w2).status_code == 422


def test_oversized_upload_is_refused(client, settings):
    settings.max_upload_bytes = 10_000
    metadata, events, wav = make_round()
    r = put(client, metadata["round_id"], metadata, events, wav)
    assert r.status_code == 413
    assert stored_round_dirs(client) == []


# --------------------------------------------------------------------- static --

def test_frontend_is_served_with_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "Keyboard Sound Typing Study" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "microphone=(self)" in r.headers["permissions-policy"]
    js = client.get("/js/main.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    worklet = client.get("/js/audio/recorder-worklet.js")
    assert worklet.status_code == 200 and worklet.headers["content-type"].startswith("text/javascript")


def test_recordings_are_not_reachable_over_http(client):
    metadata, events, wav = make_round()
    assert put(client, metadata["round_id"], metadata, events, wav).status_code == 201
    rel = f"{metadata['participant_id']}/{metadata['session_id']}/{metadata['round_id']}/audio.wav"
    for path in (f"/data/rounds/{rel}", f"/rounds/{rel}", f"/../data/rounds/{rel}",
                 f"/%2e%2e/data/rounds/{rel}", f"/api/rounds/{metadata['round_id']}"):
        r = client.get(path)
        assert r.status_code in (404, 405), path
        assert r.content != wav


def test_logs_have_no_invite_code_or_ip(client):
    metadata, events, wav = make_round()
    put(client, metadata["round_id"], metadata, events, wav)
    put(client, metadata["round_id"], metadata, events, wav, headers={"X-Invite-Code": "wrong-code-xyz"})
    for name in ("audit.log", "backend.log"):
        text = (client.storage.logs_dir / name).read_text(encoding="utf-8")
        assert INVITE not in text and "wrong-code-xyz" not in text and "testclient" not in text
    audit = [json.loads(line) for line in
             (client.storage.logs_dir / "audit.log").read_text(encoding="utf-8").splitlines()]
    assert [a["event"] for a in audit] == ["round_stored", "upload_refused"]
