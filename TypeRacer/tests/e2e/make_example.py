#!/usr/bin/env python3
"""Regenerate docs/example_export/ : one round, exported exactly as the operator export does.

    .venv\\Scripts\\python tests/e2e/make_example.py

The round is produced by the automated browser (Chrome with a synthetic
microphone), so the audio is generated clicks and NOT a real keyboard; the
key markers and the clicks are unrelated. It shows the file formats only.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (ROOT / "backend", ROOT / "tools", HERE):
    sys.path.insert(0, str(p))

from playwright.sync_api import sync_playwright  # noqa: E402

import conftest as live  # noqa: E402
import e2e_helpers as h  # noqa: E402
from make_test_audio import generate  # noqa: E402
from typeracer_backend.export import export_dataset  # noqa: E402
from typeracer_backend.logging_setup import shutdown_logging  # noqa: E402

OUT = ROOT / "docs" / "example_export"
PASSAGE = 'Is it 7:45? "Yes," said Quinn (twice); well-done!'

README = """# Example export

One round, in exactly the layout `python -m typeracer_backend export` produces
(see the root README, "Exporting the dataset").

**This is not real keyboard audio.** The round was typed by the automated test
browser with a synthetic microphone signal, so the clicks in `audio.wav` have
nothing to do with the key markers in `events.json`. Use it to see the file
formats and field values, not to judge alignment.

To keep the repository small, two folders a real export contains were left out
here because they only copy files that already live in this repository:
`banks/` (frontend/data) and `schema/` (docs/schema and docs/DATA_SCHEMA.md).

Regenerate with `tests/e2e/make_example.py`.
"""


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="typeracer-example-"))
    old_tempdir = tempfile.tempdir
    files = generate(HERE / "_artifacts")
    server = live.LiveServer(work / "data")
    server.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True, args=[
                "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-audio-capture={files['clicks']}"])
            page = browser.new_page()
            h.use_test_bank(page, [PASSAGE])
            h.to_hardware(page, server.url)
            page.check('input[name="kbtype"][value="external"]')
            page.fill("#hw-level-1 input", "keychron")
            page.click("#hw-level-1 li >> text=Keychron")
            page.fill("#hw-level-2 input", "K series")
            page.click("#hw-level-2 li >> text=K series")
            page.fill("#hw-level-3 input", "K2")
            page.click("#hw-level-3 li >> text=K2")
            page.select_option("#hw-layout", "us-qwerty")
            page.check('input[name="mictype"][value="builtin"]')
            page.click("#hw-continue")
            h.wait_screen(page, "ready")
            # one typo and one overlap so the example shows those entries too
            text = h.start_round(page)
            h.type_text(page, text[:6])
            h.press_char(page, "x")
            page.keyboard.press("Backspace")
            page.keyboard.down("Digit7")
            page.keyboard.down("KeyK")
            page.keyboard.up("Digit7")
            page.keyboard.up("KeyK")
            h.type_text(page, text[7:])
            h.wait_screen(page, "review")
            h.submit_round(page)
            h.wait_uploaded(page, 1)
            browser.close()

        if OUT.exists():
            shutil.rmtree(OUT)
        info = export_dataset(server.storage, OUT)
        for extra in ("banks", "schema"):
            shutil.rmtree(OUT / extra, ignore_errors=True)
        (OUT / "README.md").write_text(README, encoding="utf-8")
        print(f"wrote {OUT} ({info['rounds']} round)")
    finally:
        server.stop()
        tempfile.tempdir = old_tempdir
        shutdown_logging()
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
