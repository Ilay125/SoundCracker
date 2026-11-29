"""Consent, one microphone permission for many rounds, per-round upload, retry."""

from __future__ import annotations

from e2e_helpers import (INVITE, abort_route, agree_to_consent, open_site, play_round, screen,
                         start_round, submit_round, to_hardware, to_ready, type_text,
                         upload_requests, use_test_bank, wait_screen, wait_uploaded)
from typeracer_backend.wavcheck import inspect_wav


def test_frontend_unit_tests_pass(page, server):
    page.goto(f"{server.url}/tests/unit.html")
    page.wait_for_function("() => window.__unit !== undefined")
    unit = page.evaluate("window.__unit")
    failures = [r for r in unit["results"] if not r["ok"]]
    assert failures == [] and unit["total"] >= 25


def test_invite_is_required_and_removed_from_the_address_bar(page, server):
    open_site(page, server.url, invite="wrong-code")
    wait_screen(page, "invite")
    assert "not valid" in page.inner_text("#invite-error")
    assert "invite=" not in page.url
    page.fill("#invite-input", INVITE)
    page.click("#invite-form button[type=submit]")
    page.wait_for_selector("#consent-dialog[open]")
    assert page.evaluate("window.__gumCalls") == 0


def test_consent_comes_before_any_microphone_request(page, server):
    open_site(page, server.url)
    page.wait_for_selector("#consent-dialog[open]")
    assert "invite=" not in page.url
    text = page.inner_text("#consent-dialog")
    for needle in ("Audio", "Every key you press and release", "When capture is active",
                   "What gets uploaded", "Who can access it", "How to request deletion",
                   "E2E test operator", "e2e@example.invalid",
                   "Use a physical keyboard and a built-in or external computer microphone.",
                   "Press one character-producing key at a time",
                   "Use the top row for numbers. Avoid the numpad and keyboard shortcuts.",
                   "Keep the room quiet. Avoid talking, music, and other nearby sounds.",
                   "Keep the typing tab focused."):
        assert needle in text, needle
    assert page.inner_text("#consent-pid") == page.evaluate("window.__typeracer.state.participantId")

    assert page.is_disabled("#consent-agree")
    page.keyboard.press("Escape")                      # must not dismiss or agree
    assert page.evaluate("document.getElementById('consent-dialog').open")
    assert page.evaluate("window.__gumCalls") == 0

    page.click("#consent-decline")
    wait_screen(page, "declined")
    assert page.evaluate("window.__gumCalls") == 0
    assert page.evaluate("window.__typeracer.recorder.isOpen") is False

    page.click("#declined-review")
    agree_to_consent(page)
    assert page.evaluate("window.__gumCalls") == 0     # still nothing until the button is pressed
    page.click("#mic-allow")
    wait_screen(page, "hardware")
    assert page.evaluate("window.__gumCalls") == 1


def test_two_rounds_under_one_permission_with_hardware_form_skipped(page, server):
    to_ready(page, server.url)
    assert page.evaluate("window.__typeracer.state.hardware.form_skipped") is True
    assert page.is_hidden("#rec-indicator")

    text1 = play_round(page)
    submit_round(page)
    wait_uploaded(page, 1)
    # Round 1 is on the server while the session is still running.
    assert screen(page) == "ready"
    assert page.evaluate("window.__typeracer.recorder.isOpen") is True
    assert len(server.round_dirs()) == 1

    text2 = play_round(page)
    submit_round(page)
    wait_uploaded(page, 2)

    assert page.evaluate("window.__gumCalls") == 1, "microphone permission requested more than once"
    assert page.evaluate("window.__typeracer.recorder.openCount") == 1

    stored = server.stored()
    assert len(stored) == 2
    m1, m2 = stored[0]["metadata"], stored[1]["metadata"]
    assert m1["session_id"] == m2["session_id"] and m1["participant_id"] == m2["participant_id"]
    assert m1["round_id"] != m2["round_id"]
    assert (m1["round_index"], m2["round_index"]) == (0, 1)
    assert m1["passage"]["text"] == text1 and m2["passage"]["text"] == text2
    assert m1["passage"]["id"] != m2["passage"]["id"], "passage repeated within a session"
    assert m1["passage"]["id"].startswith("p") and m1["passage"]["bank_version"]
    for r in stored:
        m = r["metadata"]
        assert m["status"] == "completed" and m["hardware"]["form_skipped"] is True
        assert m["hardware"]["brand"] is None
        assert m["stats"]["n_match"] == len(m["passage"]["text"])
        info = inspect_wav(r["dir"] / "audio.wav")
        assert info.format_tag == 3 and info.channels == 1
        assert info.num_frames == m["audio"]["num_samples"]
        assert info.sample_rate == m["audio"]["sample_rate"]
        assert info.peak and info.peak > 0.01, "the fake microphone signal should be in the recording"
        assert m["audio"]["gaps"] == [] and len(m["audio"]["segments"]) == 1
        # silent_runs is not asserted empty: on a busy machine Chrome's fake microphone can
        # really run dry for a moment, and the app is right to record that when it happens.
        assert isinstance(m["audio"]["silent_runs"], list)
    assert server.storage.verify() == []

    page.click("#end-session")
    wait_screen(page, "finished")
    assert page.evaluate("window.__typeracer.recorder.isOpen") is False   # microphone released
    assert "2 rounds were uploaded" in page.inner_text("#finished-summary")
    assert page.inner_text("#finished-pid") == m1["participant_id"]
    assert page.inner_text("#finished-sid") == m1["session_id"]
    assert page.console_errors == []


def test_recording_indicator_and_capture_only_during_rounds(page, server):
    use_test_bank(page)
    to_ready(page, server.url)
    recording = "window.__typeracer.recorder.isRecording"
    assert page.evaluate(recording) is False and page.is_hidden("#rec-indicator")

    page.click("#start-round")
    page.wait_for_selector('#phase-banner[data-phase="lead_in"]')
    assert page.is_visible("#rec-indicator") and page.evaluate(recording) is True
    page.wait_for_selector('#phase-banner[data-phase="typing"]')
    type_text(page, page.evaluate("window.__typeracer.state.controller.passage.text"))
    wait_screen(page, "review")
    assert page.is_hidden("#rec-indicator") and page.evaluate(recording) is False

    # keys pressed outside a round are not logged anywhere
    before = page.evaluate("window.__typeracer.lastResult.events.key_events.length")
    page.keyboard.press("KeyA")
    page.keyboard.press("KeyB")
    assert page.evaluate("window.__typeracer.lastResult.events.key_events.length") == before
    assert page.evaluate("window.__typeracer.state.controller") is None


def test_failed_second_upload_keeps_the_first_and_retry_does_not_duplicate(page, server):
    use_test_bank(page, ["First round, quick one.", "Second round: 2 tries!"])
    to_ready(page, server.url)
    play_round(page)
    submit_round(page)
    wait_uploaded(page, 1)
    first_dir = server.round_dirs()[0]
    first_bytes = (first_dir / "audio.wav").read_bytes()

    # 1) the upload never reaches the server
    page.route("**/api/rounds/**", abort_route)
    play_round(page)
    submit_round(page)
    page.wait_for_selector('#rounds-list li[data-status="failed"]')
    assert page.is_visible("#rounds-list li[data-status=\"failed\"] button.retry-upload")
    assert page.locator('#rounds-list li[data-status="uploaded"]').count() == 1
    assert server.round_dirs() == [first_dir], "the failed upload must leave nothing behind"
    assert (first_dir / "audio.wav").read_bytes() == first_bytes
    assert server.storage.verify() == []
    page.unroute("**/api/rounds/**")

    # 2) the server stores it but the answer is lost on the way back
    def store_then_drop(route):
        route.fetch()
        route.abort("connectionfailed")
    page.route("**/api/rounds/**", store_then_drop)
    page.click("#rounds-list button.retry-upload")
    # (arrow-function form: the page's CSP forbids evaluating bare expression strings)
    page.wait_for_function("() => window.__typeracer.queue.items[1].attempts === 2 && "
                           "window.__typeracer.queue.items[1].status === 'failed'")
    assert len(server.round_dirs()) == 2
    page.unroute("**/api/rounds/**")

    # 3) a normal retry: the server recognises the round and stores nothing new
    page.click("#rounds-list button.retry-upload")
    wait_uploaded(page, 2)
    assert len(server.round_dirs()) == 2, "retry created a duplicate"
    assert page.evaluate("window.__typeracer.queue.items[1].response.status") == "already_stored"
    events = [a["event"] for a in server.audit()]
    assert events.count("round_stored") == 2 and events.count("round_already_stored") == 1
    ids = [r["metadata"]["round_id"] for r in server.stored()]
    assert len(set(ids)) == 2
    assert server.storage.verify() == []


def test_discarded_and_redone_rounds_are_never_uploaded(page, server):
    use_test_bank(page)
    requests = upload_requests(page)
    to_ready(page, server.url)

    # stop and discard in the middle of a round
    text = start_round(page)
    type_text(page, text[:10])
    page.click("#discard-round")
    wait_screen(page, "ready")
    assert "discarded" in page.inner_text("#ready-note")
    assert page.evaluate("window.__typeracer.recorder.isRecording") is False

    # finish a round, then discard it on the review screen
    play_round(page)
    page.click("#review-discard")
    wait_screen(page, "ready")

    # finish a round, redo it, then discard the redo
    play_round(page)
    first_id = page.evaluate("window.__typeracer.lastResult.roundId")
    page.click("#review-redo")
    wait_screen(page, "round")
    page.wait_for_selector('#phase-banner[data-phase="typing"]')
    assert page.evaluate("window.__typeracer.state.controller.session.retryOf") == first_id
    page.click("#discard-round")
    wait_screen(page, "ready")

    page.wait_for_timeout(500)
    assert requests == [], "a discarded round was uploaded"
    assert server.round_dirs() == []
    assert page.locator("#rounds-list li").count() == 0
    assert not any(a["event"].startswith("round_") for a in server.audit())


def test_hardware_form_dependent_dropdowns_and_stored_ids(page, server):
    use_test_bank(page)
    to_hardware(page, server.url)
    assert page.is_hidden("#hw-levels")
    page.check('input[name="kbtype"][value="builtin"]')
    assert page.inner_text("#hw-level-1 label") == "Laptop manufacturer"

    def options(level):
        return page.locator(f"#hw-level-{level} li").all_inner_texts()

    # searching filters the list; "Other" and "I don't know" always stay
    page.fill("#hw-level-1 input", "len")
    assert options(1) == ["Lenovo", "Other (not in this list)", "I don't know"]
    page.click("#hw-level-1 li >> text=Lenovo")

    # the second list depends on the first choice
    page.click("#hw-level-2 input")
    families = options(2)
    assert "ThinkPad" in families and "Legion" in families and "Zenbook" not in families
    page.fill("#hw-level-2 input", "think")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    assert page.input_value("#hw-level-2 input") == "ThinkPad"

    page.fill("#hw-level-3 input", "T14s")
    page.click("#hw-level-3 li >> text=ThinkPad T14s")

    # changing the first choice clears what depended on it
    page.fill("#hw-level-1 input", "dell")
    page.click("#hw-level-1 li >> text=Dell")
    assert page.input_value("#hw-level-2 input") == ""
    assert page.is_hidden("#hw-level-3")
    page.click("#hw-level-2 input")
    assert "XPS" in options(2) and "ThinkPad" not in options(2)
    page.click("#hw-level-2 li >> text=Latitude")
    page.click("#hw-level-3 input")
    page.click("#hw-level-3 li >> text=I don't know")

    page.fill("#hw-freetext", "Latitude 7420, bought 2021")
    page.select_option("#hw-layout", "us-qwerty")
    page.check('input[name="mictype"][value="external"]')
    page.click("#hw-continue")
    wait_screen(page, "ready")

    play_round(page)
    submit_round(page)
    wait_uploaded(page, 1)
    hw = server.stored()[0]["metadata"]["hardware"]
    assert hw["form_skipped"] is False and hw["keyboard_type"] == "builtin"
    assert hw["brand"] == {"id": "laptop.dell", "label": "Dell"}
    assert hw["line"] == {"id": "laptop.dell.latitude", "label": "Latitude"}
    assert hw["variant"] == {"id": "unknown", "label": "I don't know"}
    assert hw["product_free_text"] == "Latitude 7420, bought 2021"
    assert hw["layout"] == {"id": "us-qwerty", "label": "English (US), QWERTY"}
    assert hw["microphone_type"] == "external"
    assert hw["product_bank_version"]
    # the passage shown did not depend on the hardware answers
    assert server.stored()[0]["metadata"]["passage"]["id"] == "t0001"


def test_optional_nickname_is_kept_apart_from_the_recording(page, server):
    import json

    use_test_bank(page)
    to_hardware(page, server.url)
    consent = page.content()      # the consent dialog is closed by now; read its text from the page
    assert "optional nickname" in consent and "not part of the dataset" in consent

    # given, then the hardware questions are skipped: the nickname is still saved
    page.fill("#nickname-input", "  Quentin   Tester ")
    page.click("#hw-skip")
    wait_screen(page, "ready")
    assert page.evaluate("window.__typeracer.state.nickname") == "Quentin Tester"
    assert page.evaluate("window.__typeracer.state.hardware.form_skipped") is True

    play_round(page)
    submit_round(page)
    wait_uploaded(page, 1)

    stored = server.stored()[0]
    entries = json.loads((server.storage.data_dir / "nicknames.json").read_text(encoding="utf-8"))["entries"]
    assert [(e["nickname"], e["participant_id"]) for e in entries] == \
        [("Quentin Tester", stored["metadata"]["participant_id"])]
    for name in ("metadata.json", "events.json", "COMPLETE.json"):
        assert "Quentin" not in (stored["dir"] / name).read_text(encoding="utf-8"), name
    assert "Quentin" not in (server.storage.logs_dir / "audit.log").read_text(encoding="utf-8")

    page.click("#end-session")
    wait_screen(page, "finished")
    assert page.inner_text("#finished-nick") == "Quentin Tester"
    assert "nickname or your participant ID" in page.inner_text("#finished-keep")

    # next visit in the same browser: prefilled, and it can be cleared
    page.reload()
    agree_to_consent(page)
    page.click("#mic-allow")
    wait_screen(page, "hardware")
    assert page.input_value("#nickname-input") == "Quentin Tester"
    page.fill("#nickname-input", "")
    page.click("#hw-skip")
    wait_screen(page, "ready")
    assert page.evaluate("window.__typeracer.state.nickname") == ""
    page.click("#end-session")
    wait_screen(page, "finished")
    assert page.is_hidden("#finished-nick")


def test_no_nickname_field_is_sent_when_none_was_given(page, server):
    use_test_bank(page)
    to_ready(page, server.url)
    play_round(page)
    submit_round(page)
    wait_uploaded(page, 1)
    assert not (server.storage.data_dir / "nicknames.json").exists()
