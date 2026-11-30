"""The offline round viewer (tools/viewer/viewer.html), opened straight from disk."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "tests"))

from test_verify_sync import RATE, planted_round  # noqa: E402

VIEWER = ROOT / "tools" / "viewer" / "viewer.html"
EXAMPLE = next((ROOT / "docs" / "example_export" / "rounds").iterdir())


@pytest.fixture
def viewer_page(browsers):
    context = browsers("clicks").new_context()
    page = context.new_page()
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(VIEWER.as_uri())
    page.errors = errors      # type: ignore[attr-defined]
    yield page
    context.close()


def open_folder(page, folder: Path, rounds: int):
    page.set_input_files("#folder", str(folder))
    page.wait_for_function("n => window.__viewer.rounds.length === n && window.__viewer.samples !== null", arg=rounds)


def test_viewer_makes_no_network_requests_and_is_one_file(viewer_page):
    text = VIEWER.read_text(encoding="utf-8")
    assert "http://" not in text and "https://" not in text        # nothing loaded from anywhere
    assert "<script src" not in text and "<link" not in text
    assert viewer_page.is_visible("#intro") and viewer_page.is_hidden("#viewer")


def test_click_a_letter_plays_only_that_key_press(viewer_page, tmp_path):
    page = viewer_page
    # a recording whose clicks start 23 ms after their markers, with a quieter release 70 ms later
    planted_round(tmp_path, offset_ms=23.0, drift_ppm=0.0, seconds=20.0)
    open_folder(page, tmp_path, 1)
    assert page.is_hidden("#sidebar")                               # a single round needs no list

    # the click delay is measured from the recording itself
    auto = page.evaluate("window.__viewer.autoDelay")
    assert auto["ms"] == pytest.approx(23.0, abs=1.5) and auto["keys"] > 80
    assert "23." in page.inner_text("#delay-note") or "22." in page.inner_text("#delay-note")

    letters = page.locator("#passage .ch")
    typed = page.locator("#passage .ch:not(.untyped)").count()
    assert letters.count() == 150 and 80 < typed < 150              # the 20 s round stops part-way

    letters.nth(5).click()
    played = page.evaluate("window.__viewer.lastPlayed")
    event = page.evaluate("window.__viewer.byPos.get(5)")
    nxt = page.evaluate("window.__viewer.byPos.get(6)")
    marker, delay = event["est_sample_offset"], round(auto["ms"] / 1000 * RATE)
    assert played["seq"] == event["seq"]
    assert played["start"] == marker + delay - round(0.015 * RATE)          # 15 ms before the click
    assert played["end"] <= marker + delay + round(0.120 * RATE)            # at most 120 ms after
    assert played["end"] <= nxt["est_sample_offset"] + delay                 # and never into the next key
    assert played["start"] < marker + round(0.023 * RATE) < played["end"]    # the planted click is inside
    assert "selected" in letters.nth(5).get_attribute("class")
    assert "Playing" in page.inner_text("#detail") and "KeyX" in page.inner_text("#detail")

    # stored markers as they are, wider clip, not stopping at the next key
    page.select_option("#delay-mode", "none")
    page.fill("#post", "300")
    page.uncheck("#stop-next")
    letters.nth(5).click()
    played = page.evaluate("window.__viewer.lastPlayed")
    assert played["start"] == marker - round(0.015 * RATE)
    assert played["end"] == marker + round(0.300 * RATE)

    # letters that were never typed do nothing
    before = page.evaluate("window.__viewer.lastPlayed.seq")
    page.locator("#passage .ch.untyped").first.click()
    assert page.evaluate("window.__viewer.lastPlayed.seq") == before
    assert page.errors == []


def test_play_replays_the_trace_with_the_text_filling_in(viewer_page, tmp_path):
    page = viewer_page
    planted_round(tmp_path, offset_ms=30.0, drift_ppm=0.0, seconds=12.0)
    open_folder(page, tmp_path, 1)
    assert page.locator("#passage .ch.typed").count() == 0

    page.click("#play")
    assert page.inner_text("#play") == "Pause"
    page.wait_for_function("() => document.querySelectorAll('#passage .ch.typed').length >= 5")
    first = page.locator("#passage .ch.typed").count()
    page.wait_for_function("n => document.querySelectorAll('#passage .ch.typed').length > n + 3", arg=first)
    assert page.evaluate("window.__viewer.play !== null")
    assert "KeyX" in page.inner_text("#ticker")

    page.click("#play")                                             # pause keeps the position
    paused = page.evaluate("window.__viewer.pausedAt")
    assert page.inner_text("#play") == "Play" and paused > 1.5
    typed_at_pause = page.locator("#passage .ch.typed").count()
    page.wait_for_timeout(400)
    assert page.locator("#passage .ch.typed").count() == typed_at_pause

    # the picture at a moment is rebuilt from the events: 3 keys are down by the 4th marker
    state = page.evaluate("""() => {
        const v = window.__viewer, d = v.autoDelay.ms / 1000;
        const third = v.keydowns[2].est_sample_offset / v.sr + d + 0.001;
        return applyTrace(third);
    }""")
    assert state["pos"] == 3

    page.click("#stop")
    assert page.evaluate("window.__viewer.pausedAt") == 0
    assert page.locator("#passage .ch.typed").count() == 0

    # clicking the overview starts from that point
    box = page.locator("#overview").bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] / 2)
    page.wait_for_function("() => window.__viewer.play !== null")
    assert page.evaluate("window.__viewer.play.offset") == pytest.approx(6.0, abs=0.3)
    page.select_option("#speed", "0.5")
    page.wait_for_function("() => window.__viewer.play && window.__viewer.play.rate === 0.5")
    page.click("#stop")
    assert page.errors == []


def test_a_folder_of_rounds_lists_them_and_real_rounds_show_typos(viewer_page, tmp_path):
    page = viewer_page
    data = tmp_path / "rounds"
    shutil.copytree(EXAMPLE, data / "P-AAAAAAAA22" / "session" / EXAMPLE.name)     # recorded by the real app
    (data / "P-BBBBBBBB33").mkdir()
    planted_round(data / "P-BBBBBBBB33", offset_ms=40.0, drift_ppm=0.0, seconds=8.0)
    (data / "notes.txt").write_text("not a round", encoding="utf-8")
    open_folder(page, data, 2)

    assert page.is_visible("#sidebar") and page.locator("#rounds li").count() == 2
    # rounds are listed oldest first; find which is which
    ids = page.evaluate("window.__viewer.rounds.map(r => r.meta.passage.id)")
    example_index, planted_index = ids.index("t0001"), ids.index("p0001")
    page.locator("#rounds li").nth(example_index).click()
    page.wait_for_function("i => window.__viewer.current === i && window.__viewer.meta.passage.id === 't0001'",
                           arg=example_index)
    # the example round: every character of its passage was typed, and one press is a typo
    text = page.evaluate("window.__viewer.meta.passage.text")
    page.wait_for_function("t => document.getElementById('passage').textContent === t", arg=text)
    assert page.locator("#passage .ch.untyped").count() == 0
    assert page.locator("#chips .chip.typo").count() == 1
    assert page.locator("#chips .chip.rejected").count() >= 1
    assert "Keychron" in page.inner_text("#info")

    # "?" was typed with Shift: the letter plays the Slash press, Shift has its own chip
    index = text.index("?")
    page.locator("#passage .ch").nth(index).click()
    assert "(Slash)" in page.inner_text("#detail")
    assert page.locator("#chips .chip.modifier").count() >= 5
    page.locator("#chips .chip.typo").click()
    assert "typo" in page.inner_text("#detail")

    page.locator("#rounds li").nth(planted_index).click()
    page.wait_for_function("i => window.__viewer.current === i && window.__viewer.meta.passage.text.startsWith('xxx')",
                           arg=planted_index)
    assert page.evaluate("window.__viewer.autoDelay.ms") == pytest.approx(40.0, abs=1.5)
    assert page.errors == []
