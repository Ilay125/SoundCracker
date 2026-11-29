"""Shared steps for the browser tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from playwright.sync_api import Page, Route

ROOT = Path(__file__).resolve().parents[2]
CHARSET = json.loads((ROOT / "frontend" / "data" / "charset.json").read_text(encoding="utf-8"))
KEYMAP: Dict[str, Dict[str, Any]] = CHARSET["us_key_map"]
INVITE = "e2e-invite-code"

# A short passage that needs Shift, digits, and several punctuation keys.
TEST_PASSAGE = 'Is it 7:45? "Yes," said Quinn (twice); well-done!'


def screen(page: Page) -> str:
    return page.evaluate("document.body.dataset.screen")


def wait_screen(page: Page, name: str, timeout: float = 20000) -> None:
    page.wait_for_function("name => document.body.dataset.screen === name", arg=name, timeout=timeout)


def use_test_bank(page: Page, passages: Optional[List[str]] = None) -> None:
    """Serve a tiny passage bank instead of the real one, so the text is known."""
    texts = passages or [TEST_PASSAGE]
    entries = [{"id": f"t{n:04d}", "kind": "story", "text": t} for n, t in enumerate(texts, 1)]
    index = {"schema_version": 1, "bank_id": "e2e", "bank_version": "e2e-bank", "charset_id": "us-en-v1",
             "total": len(entries), "files": [{"file": "passages-01.json", "count": len(entries)}]}

    def fulfill(body: Any):
        return lambda route: route.fulfill(status=200, content_type="application/json",
                                           body=json.dumps(body))

    page.route("**/data/passages/index.json", fulfill(index))
    page.route("**/data/passages/passages-01.json", fulfill({"schema_version": 1, "passages": entries}))


def open_site(page: Page, base: str, invite: Optional[str] = INVITE) -> None:
    page.goto(f"{base}/" + (f"?invite={invite}" if invite else ""))


def agree_to_consent(page: Page) -> None:
    page.wait_for_selector("#consent-dialog[open]")
    page.check("#consent-check")
    page.click("#consent-agree")
    wait_screen(page, "mic")


def to_hardware(page: Page, base: str) -> None:
    open_site(page, base)
    agree_to_consent(page)
    page.click("#mic-allow")
    wait_screen(page, "hardware")


def to_ready(page: Page, base: str) -> None:
    """Invite -> consent -> microphone -> skip the hardware form."""
    to_hardware(page, base)
    page.click("#hw-skip")
    wait_screen(page, "ready")


def start_round(page: Page) -> str:
    """Start a round, wait until typing is enabled, return the passage text."""
    page.click("#start-round")
    wait_screen(page, "round")
    page.wait_for_selector('#phase-banner[data-phase="typing"]')
    return page.evaluate("window.__typeracer.state.controller.passage.text")


def press_char(page: Page, ch: str, shift_code: str = "ShiftLeft") -> None:
    """Press and release one character the way a US keyboard produces it."""
    key = KEYMAP[ch]
    if key["shift"]:
        page.keyboard.down(shift_code)
        page.keyboard.press(key["code"])
        page.keyboard.up(shift_code)
    else:
        page.keyboard.press(key["code"])


def type_text(page: Page, text: str) -> None:
    for ch in text:
        press_char(page, ch)


def position(page: Page) -> int:
    return int(page.evaluate("document.getElementById('typing').dataset.pos"))


def error_count(page: Page) -> int:
    return int(page.evaluate("document.getElementById('typing').dataset.errors"))


def feedback(page: Page) -> str:
    return page.inner_text('#typing [data-role="feedback"]')


def play_round(page: Page) -> str:
    """Type a whole passage and wait for the review screen. Returns the text."""
    text = start_round(page)
    type_text(page, text)
    wait_screen(page, "review")
    return text


def submit_round(page: Page) -> None:
    page.click("#review-submit")
    wait_screen(page, "ready")


def wait_uploaded(page: Page, count: int) -> None:
    page.wait_for_function(
        "n => document.querySelectorAll('#rounds-list li[data-status=\"uploaded\"]').length === n",
        arg=count)


def last_result(page: Page) -> Dict[str, Any]:
    return page.evaluate("""() => {
        const r = window.__typeracer.lastResult;
        return { status: r.status, reason: r.reason, roundId: r.roundId, metadata: r.metadata, events: r.events };
    }""")


def upload_requests(page: Page) -> List[str]:
    """Attach before acting; returns the live list of round-upload request URLs."""
    seen: List[str] = []
    page.on("request", lambda req: seen.append(req.url)
            if "/api/rounds/" in req.url and req.method == "PUT" else None)
    return seen


def keydowns(events: Dict[str, Any], **match: Any) -> List[Dict[str, Any]]:
    out = []
    for ev in events["key_events"]:
        if ev["type"] == "keydown" and all(ev.get(k) == v for k, v in match.items()):
            out.append(ev)
    return out


def abort_route(route: Route) -> None:
    route.abort("connectionfailed")
