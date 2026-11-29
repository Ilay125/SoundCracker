"""Typing rules: on-screen feedback and the exact log entries they produce."""

from __future__ import annotations

from e2e_helpers import (KEYMAP, TEST_PASSAGE, error_count, feedback, keydowns, last_result,
                         position, press_char, start_round, submit_round, to_ready, type_text,
                         upload_requests, use_test_bank, wait_screen, wait_uploaded)


def test_rule_violations_give_feedback_and_log_entries(page, server):
    use_test_bank(page)
    to_ready(page, server.url)

    # A key pressed during the lead-in is logged but does nothing.
    page.click("#start-round")
    page.wait_for_selector('#phase-banner[data-phase="lead_in"]')
    page.keyboard.press("KeyZ")
    page.wait_for_selector('#phase-banner[data-phase="typing"]')
    text = page.evaluate("window.__typeracer.state.controller.passage.text")
    assert text == TEST_PASSAGE and position(page) == 0

    # --- typo, then the right key while the typo is still there, then Backspace x2
    press_char(page, "x")                       # expected "I"
    assert (position(page), error_count(page)) == (0, 1)
    assert "Backspace" in feedback(page)
    assert page.locator("#typing .err-buf").inner_text() == "x"
    press_char(page, "I")
    assert (position(page), error_count(page)) == (0, 2)
    page.keyboard.press("Backspace")
    page.keyboard.press("Backspace")
    assert error_count(page) == 0
    page.keyboard.press("Backspace")            # nothing left to remove
    assert position(page) == 0

    type_text(page, "Is it ")                    # -> position 6, expected "7"
    assert position(page) == 6

    # --- numpad
    page.keyboard.press("Numpad7")
    assert position(page) == 6 and "numpad" in feedback(page)
    press_char(page, "7")
    press_char(page, ":")
    assert position(page) == 8

    # --- auto-repeat: hold "4"
    page.keyboard.down("Digit4")
    assert position(page) == 9
    page.keyboard.down("Digit4")                # the browser marks this one repeat=true
    page.keyboard.down("Digit4")
    assert position(page) == 9 and "hold" in feedback(page)
    page.keyboard.up("Digit4")

    # --- overlap: "5" still down when "?"'s key... use a plain second key
    page.keyboard.down("Digit5")                # accepted
    assert position(page) == 10
    page.keyboard.down("KeyK")                  # pressed before "5" was released
    assert position(page) == 10 and "Release each key" in feedback(page)
    page.keyboard.up("Digit5")
    page.keyboard.up("KeyK")

    # --- shifted punctuation with the right Shift key
    page.keyboard.down("ShiftRight")
    page.keyboard.press("Slash")                # "?"
    page.keyboard.up("ShiftRight")
    assert position(page) == 11

    # --- shortcut
    page.keyboard.down("ControlLeft")
    page.keyboard.press("KeyB")
    page.keyboard.up("ControlLeft")
    assert position(page) == 11 and "shortcut" in feedback(page)

    # --- a key that types nothing
    page.keyboard.press("Enter")
    assert position(page) == 11 and "not used" in feedback(page)

    type_text(page, text[11:])
    wait_screen(page, "review")
    assert "broke a typing rule" in page.inner_text("#review-flags")

    result = last_result(page)
    events, meta = result["events"], result["metadata"]
    kd = lambda **m: keydowns(events, **m)   # noqa: E731

    # lead-in key: logged, rejected as not_active, with its audio position
    (early,) = kd(code="KeyZ")
    assert (early["phase"], early["classification"], early["rejection_reason"]) == ("lead_in", "rejected", "not_active")

    # typo and Backspace are distinct entries
    (typo_x,) = kd(code="KeyX")
    assert (typo_x["classification"], typo_x["effect"], typo_x["expected_char"], typo_x["passage_pos"]) == \
        ("typo", "error_added", "I", 0)
    blocked_i = kd(code="KeyI", key="I")[0]
    assert (blocked_i["classification"], blocked_i["error_buffer_len"]) == ("typo", 1)
    backspaces = kd(code="Backspace")
    assert [b["classification"] for b in backspaces] == ["edit", "edit", "edit"]
    assert [b["effect"] for b in backspaces] == ["error_removed", "error_removed", "none"]

    # numpad
    (numpad,) = kd(code="Numpad7")
    assert (numpad["classification"], numpad["rejection_reason"], numpad["location"]) == ("rejected", "numpad", 3)

    # auto-repeat
    fours = kd(code="Digit4")
    assert [(f["repeat"], f["classification"], f["rejection_reason"]) for f in fours] == \
        [(False, "match", None), (True, "rejected", "repeat"), (True, "rejected", "repeat")]

    # overlap: the first press is flagged too, and the interval spans to the last release
    (five,) = kd(code="Digit5")
    (kay,) = kd(code="KeyK")
    assert five["classification"] == "match" and "overlap" in five["flags"]
    assert (kay["classification"], kay["rejection_reason"]) == ("rejected", "overlap")
    (interval,) = events["flagged_intervals"]
    kay_up = next(e for e in events["key_events"] if e["type"] == "keyup" and e["code"] == "KeyK")
    five_up = next(e for e in events["key_events"] if e["type"] == "keyup" and e["code"] == "Digit5")
    assert interval["type"] == "overlap" and interval["closed_by"] == "release"
    assert (interval["start_seq"], interval["end_seq"]) == (five["seq"], kay_up["seq"])
    assert interval["key_event_seqs"] == [five["seq"], kay["seq"], five_up["seq"], kay_up["seq"]]
    assert sorted(interval["codes"]) == ["Digit5", "KeyK"]
    assert interval["start_sample"] == five["est_sample_offset"]
    assert interval["end_sample"] == kay_up["est_sample_offset"] >= interval["start_sample"]
    assert "overlap" in five_up["flags"] and "overlap" in kay_up["flags"]

    # "?" keeps the character, the physical key, and separate Shift events
    (question,) = kd(key="?")
    assert (question["code"], question["classification"], question["modifiers"]["shift"]) == ("Slash", "match", True)
    shift_down = kd(code="ShiftRight")[0]
    shift_up = next(e for e in events["key_events"] if e["type"] == "keyup" and e["code"] == "ShiftRight")
    slash_up = next(e for e in events["key_events"] if e["type"] == "keyup" and e["code"] == "Slash")
    assert (shift_down["classification"], shift_down["location"], shift_down["key"]) == ("modifier", 2, "Shift")
    assert shift_down["seq"] < question["seq"] < slash_up["seq"] < shift_up["seq"]
    assert (shift_down["paired_seq"], shift_up["paired_seq"]) == (shift_up["seq"], shift_down["seq"])
    assert (question["paired_seq"], slash_up["paired_seq"]) == (slash_up["seq"], question["seq"])
    assert slash_up["classification"] == shift_up["classification"] == "release"
    assert len(kd(code="ShiftLeft")) >= 5                 # the other capitals and marks used left Shift

    # shortcut and unsupported key
    (ctrl,) = kd(code="ControlLeft")
    (ctrl_b,) = kd(code="KeyB")
    assert ctrl["rejection_reason"] == ctrl_b["rejection_reason"] == "modifier_combo"
    assert ctrl_b["modifiers"]["ctrl"] is True
    (enter,) = kd(code="Enter")
    assert enter["rejection_reason"] == "unsupported_key"

    # every event carries the full record
    n = meta["audio"]["num_samples"]
    seqs = [e["seq"] for e in events["key_events"]]
    assert seqs == sorted(set(seqs))
    for e in events["key_events"]:
        assert isinstance(e["est_sample_offset"], int) and 0 <= e["est_sample_offset"] <= n
        assert e["event_time_ms"] > 0 and e["handler_time_ms"] >= e["event_time_ms"] - 5
        assert e["handler_context_time_s"] > 0
        assert set(e["modifiers"]) == {"shift", "ctrl", "alt", "meta", "caps_lock", "num_lock", "alt_graph"}
        assert e["classification"] != "rejected" or e["rejection_reason"]
    offsets = [e["est_sample_offset"] for e in events["key_events"]]
    assert offsets == sorted(offsets), "sample offsets must follow event order"
    matched = "".join(e["key"] for e in events["key_events"] if e["classification"] == "match")
    assert matched == TEST_PASSAGE

    # timeline
    types = [t["type"] for t in events["timeline"]]
    for needed in ("round_start", "recording_start", "typing_enabled", "passage_completed",
                   "round_end", "recording_end"):
        assert needed in types, needed
    by_type = {t["type"]: t for t in events["timeline"]}
    assert by_type["recording_start"]["est_sample_offset"] == 0
    assert by_type["recording_end"]["est_sample_offset"] == n
    lead_in = by_type["typing_enabled"]["time_ms"] - by_type["recording_start"]["time_ms"]
    tail = by_type["recording_end"]["time_ms"] - by_type["passage_completed"]["time_ms"]
    assert 1300 < lead_in < 2500, lead_in
    assert 900 < tail < 2500, tail

    # stats, ids, audio and clock metadata
    stats = meta["stats"]
    assert stats["n_match"] == len(TEST_PASSAGE) and stats["n_typo"] == 2 and stats["n_edit"] == 3
    assert stats["n_rejected"] == 8 and stats["n_flagged_intervals"] == 1
    assert meta["schema_version"] == 1 and meta["passage"]["text"] == TEST_PASSAGE
    audio, clock = meta["audio"], meta["clock"]
    assert audio["channels"] == 1 and audio["encoding"] == "pcm_f32le"
    assert audio["requested_constraints"]["echoCancellation"] is False
    assert audio["requested_constraints"]["noiseSuppression"] is False
    assert audio["requested_constraints"]["autoGainControl"] is False
    assert "deviceId" not in audio["track_settings"] and "groupId" not in audio["track_settings"]
    assert audio["recording_end_frame"] - audio["recording_start_frame"] == n
    assert clock["method"] == "context_clock_envelope_v2" and clock["latency_correction_s"] == 0
    assert len(clock["anchors"]) > 40 and len(clock["anchors"][0]) == len(clock["anchor_columns"])
    assert meta["timing"]["event_time_source"] == "event.timeStamp"

    # and the same log is what reaches the server
    submit_round(page)
    wait_uploaded(page, 1)
    stored = server.stored()[0]
    assert stored["events"] == events
    assert stored["metadata"]["stats"] == stats
    assert page.console_errors == []


def test_caps_lock_and_both_shifts_are_rejected(page, server):
    use_test_bank(page, ["Ab"])
    to_ready(page, server.url)
    start_round(page)

    page.keyboard.down("ShiftLeft")
    page.keyboard.down("ShiftRight")
    page.keyboard.press("KeyA")
    assert position(page) == 0 and "one Shift" in feedback(page)
    page.keyboard.up("ShiftRight")
    page.keyboard.up("ShiftLeft")

    press_char(page, "A")
    press_char(page, "b")
    wait_screen(page, "review")
    events = last_result(page)["events"]
    rejected = [e for e in keydowns(events, code="KeyA") if e["classification"] == "rejected"]
    assert [e["rejection_reason"] for e in rejected] == ["both_shifts"]
    assert "both_shifts" in keydowns(events, code="ShiftRight")[0]["flags"]


def test_focus_loss_interrupts_and_offers_retry(page, server):
    use_test_bank(page)
    requests = upload_requests(page)
    to_ready(page, server.url)
    text = start_round(page)
    type_text(page, text[:14])

    page.evaluate("window.dispatchEvent(new Event('blur'))")
    wait_screen(page, "interrupted")
    assert "lost focus" in page.inner_text("#interrupted-reason")
    assert page.is_hidden("#rec-indicator")
    assert page.evaluate("window.__typeracer.recorder.isRecording") is False
    assert page.is_visible("#interrupted-retry") and page.is_visible("#interrupted-submit")

    first = last_result(page)
    assert (first["status"], first["reason"]) == ("interrupted", "focus_lost")
    timeline = first["events"]["timeline"]
    types = [t["type"] for t in timeline]
    assert types.index("window_blur") < types.index("interruption") < types.index("round_end")
    interruption = next(t for t in timeline if t["type"] == "interruption")
    assert interruption["detail"]["reason"] == "focus_lost"
    assert isinstance(interruption["est_sample_offset"], int)
    assert first["metadata"]["stats"]["chars_completed"] == 14
    assert "passage_completed" not in types

    # Retry: the partial recording is dropped, the same passage starts again
    page.click("#interrupted-retry")
    wait_screen(page, "round")
    page.wait_for_selector('#phase-banner[data-phase="typing"]')
    assert position(page) == 0
    type_text(page, text)
    wait_screen(page, "review")
    second = last_result(page)
    assert second["metadata"]["retry_of"] == first["roundId"]
    assert second["metadata"]["passage"]["id"] == first["metadata"]["passage"]["id"]
    assert second["metadata"]["round_index"] == 1
    assert requests == [] and server.round_dirs() == []    # nothing uploaded so far

    submit_round(page)
    wait_uploaded(page, 1)
    assert [r["metadata"]["status"] for r in server.stored()] == ["completed"]


def test_interrupted_round_can_be_submitted_as_partial(page, server):
    use_test_bank(page)
    to_ready(page, server.url)
    text = start_round(page)
    type_text(page, text[:20])
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    wait_screen(page, "interrupted")
    page.click("#interrupted-submit")
    wait_screen(page, "ready")
    wait_uploaded(page, 1)
    assert "(partial)" in page.inner_text("#rounds-list")

    (stored,) = server.stored()
    meta, events = stored["metadata"], stored["events"]
    assert (meta["status"], meta["interruption_reason"]) == ("interrupted", "focus_lost")
    assert meta["stats"]["chars_completed"] == 20 and meta["timing"]["passage_completed_ms"] is None
    types = [t["type"] for t in events["timeline"]]
    assert "window_blur" in types and "interruption" in types
    assert stored["manifest"]["status"] == "interrupted"


def test_too_little_typed_cannot_be_submitted_as_partial(page, server):
    use_test_bank(page)
    to_ready(page, server.url)
    text = start_round(page)
    type_text(page, text[:3])
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    wait_screen(page, "interrupted")
    assert page.is_hidden("#interrupted-submit") and page.is_visible("#interrupted-retry")


def test_losing_the_microphone_explains_how_to_resume(page, server):
    use_test_bank(page)
    to_ready(page, server.url)
    text = start_round(page)
    type_text(page, text[:12])

    # what the browser does when the device is unplugged or permission is revoked
    page.evaluate("""() => {
        const track = window.__typeracer.recorder.track;
        track.stop();
        track.dispatchEvent(new Event('ended'));
    }""")
    wait_screen(page, "interrupted")
    assert "microphone stopped" in page.inner_text("#interrupted-reason").lower()
    help_text = page.inner_text("#interrupted-help")
    assert "Allow" in help_text and "Retry" in help_text
    result = last_result(page)
    assert result["reason"] == "microphone_ended"
    assert "track_ended" in [t["type"] for t in result["events"]["timeline"]]

    page.click("#interrupted-retry")          # reconnects, then restarts the passage
    wait_screen(page, "round")
    page.wait_for_selector('#phase-banner[data-phase="typing"]')
    assert page.evaluate("window.__typeracer.recorder.isOpen") is True
    assert page.evaluate("window.__gumCalls") == 2
    type_text(page, text)
    wait_screen(page, "review")


def test_microphone_lost_between_rounds_blocks_start_until_reconnected(page, server):
    use_test_bank(page)
    to_ready(page, server.url)
    page.evaluate("""() => {
        const track = window.__typeracer.recorder.track;
        track.stop();
        track.dispatchEvent(new Event('ended'));
    }""")
    page.wait_for_selector("#mic-lost:not([hidden])")
    assert page.is_disabled("#start-round")
    assert "Allow" in page.inner_text("#mic-lost")
    page.click("#mic-reconnect")
    page.wait_for_selector("#mic-lost", state="hidden")
    assert page.is_enabled("#start-round")
