# Example export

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
