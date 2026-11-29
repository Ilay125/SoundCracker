"""Advisory capture-quality warnings, driven by different fake-microphone signals."""

from __future__ import annotations

import pytest

from e2e_helpers import last_result, play_round, submit_round, to_ready, use_test_bank, wait_uploaded

PASSAGE = "Seven quiet keys, then 3 more: done."


def warning_codes(page):
    return page.locator("#review-warnings li").evaluate_all("els => els.map(e => e.dataset.code)")


@pytest.mark.parametrize("audio,expected,absent", [
    # dropout and capture_underrun are not listed as "absent": they report real hiccups of
    # the test machine's audio pipeline, which can happen under load.
    ("clicks", [], ["silence", "clipping", "speech_suspected"]),
    ("silence", ["silence"], ["clipping", "speech_suspected"]),
    ("clipped", ["clipping"], ["silence"]),
    ("voiced", ["speech_suspected"], ["silence", "clipping"]),
])
def test_quality_warning(new_page, server, audio, expected, absent):
    page = new_page(audio)
    use_test_bank(page, [PASSAGE])
    to_ready(page, server.url)
    play_round(page)

    shown = warning_codes(page)
    for code in expected:
        assert code in shown, f"{audio}: expected warning {code}, saw {shown}"
    for code in absent:
        assert code not in shown, f"{audio}: unexpected warning {code}"

    quality = last_result(page)["metadata"]["quality"]
    assert [w["code"] for w in quality["warnings"]] == shown
    assert set(quality["detector_versions"]) >= {"level", "speech", "keystroke_snr"}

    # Warnings are advisory: the participant may still submit, and the
    # warnings travel with the round.
    assert page.is_enabled("#review-submit") and page.is_enabled("#review-redo")
    submit_round(page)
    wait_uploaded(page, 1)
    stored = server.stored()[0]
    assert [w["code"] for w in stored["metadata"]["quality"]["warnings"]] == shown
    timeline_codes = [t["detail"]["code"] for t in stored["events"]["timeline"]
                      if t["type"] == "quality_warning"]
    assert timeline_codes == shown
