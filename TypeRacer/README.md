# Keyboard-sound dataset collection (TypeRacer)

A small website for collecting a research dataset: consenting participants type short
passages on a physical keyboard while the browser records the computer's microphone and
logs every key press and release with timestamps. Each finished round is uploaded on its
own and stored on the server.

Scope: **dataset collection only.** There is no model training and no key recognition here.

Everything lives in this folder. Nothing outside it is needed or changed.

## Where each part lives

| Path | What it is |
|---|---|
| `frontend/` | The browser app: plain HTML, CSS and JavaScript modules. No build step. |
| `frontend/js/` | App code. `main.js` (screens), `round.js` (one round), `typing-engine.js` (typing rules), `audio/` (capture, clock mapping, WAV, quality checks). |
| `frontend/data/` | Editable banks: `passages/` (1,500 passages), `product_bank.json`, `charset.json`. |
| `frontend/debug.html` | Diagnostics page: API reachability, microphone report, raw key events. |
| `frontend/tests/unit.html` | Unit tests that run in the browser. |
| `backend/typeracer_backend/` | The API, storage, validation, and the operator command line. |
| `backend/tests/` | Backend tests. |
| `tests/e2e/` | Browser end-to-end tests (real backend + Chrome with a fake microphone). |
| `tools/` | `validate_banks.py`, `verify_sync.py` (marker-to-click alignment), `make_test_audio.py`. |
| `deploy/` | Caddy configuration and Windows startup scripts for the always-on computer. See `deploy/README.md`. |
| `docs/` | `DATA_SCHEMA.md`, JSON Schemas, `MANUAL_SYNC_CHECK.md`, and `example_export/`. |
| `config/` | `server.example.toml`. Your real `server.toml` goes here and is git-ignored. |
| `data/` | Created at run time: recordings, logs, upload staging. Git-ignored. Never served over HTTP. |
| `typeracer.ps1`, `setup.ps1` | Launcher for the operator commands, and one-time setup. |

Stack: Python 3.14 with FastAPI and uvicorn; files on disk, no database. One process serves
both the site and the API, so they share an origin.

## Quick installation

You need **Python 3.14** on PATH and nothing else: no Node, no database, no build step.
Everything is installed into a virtual environment inside this folder (`.venv`), so nothing
is added to your system Python.

Run these in PowerShell from the `TypeRacer` folder:

```powershell
python --version                                                   # should print Python 3.14.x
python -m venv .venv                                               # create the environment
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -r backend\requirements.txt  # what the server needs
```

That installs the three runtime packages: `fastapi`, `uvicorn` and `python-multipart`.

To also run the tests and the analysis tools (`tools\verify_sync.py`), install the
development set instead. It includes the runtime packages:

```powershell
.\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
```

That adds `pytest`, `httpx`, `playwright`, `numpy` and `scipy`. The browser tests drive the
Chrome that is already installed on the machine, so there is no `playwright install` step.

Check the result:

```powershell
.\.venv\Scripts\python -m pip list
.\.venv\Scripts\python -c "import fastapi, uvicorn; print('ok')"
```

Notes:

- `.\setup.ps1` runs the same commands in one go (`.\setup.ps1 -Dev` for the development set).
- You do not need to activate the environment. The commands in this README call
  `.\.venv\Scripts\python` directly, and `.\typeracer.ps1` does that for you.
- On Linux or macOS the interpreter is `.venv/bin/python` instead of `.\.venv\Scripts\python`.
- To update later, run the same `pip install -r ...` line again.

## Start it locally

After the installation above:

```powershell
.\typeracer.ps1 init-config # creates config\server.toml and prints a random invite code (once)
.\typeracer.ps1 serve       # http://127.0.0.1:8000
```

Open `http://localhost:8000/?invite=<the code>` in Chrome or Edge. `localhost` counts as a
secure page, so the microphone works without HTTPS on your own machine. Everyone else needs
the HTTPS deployment in `deploy/README.md`.

A yellow banner about placeholder wording stays until you fill in the `[consent]` section of
`config\server.toml` (who runs the study, how to reach you).

Without PowerShell: `cd backend`, then `..\.venv\Scripts\python -m typeracer_backend serve`.

## Run the frontend and the backend separately

Normally the backend serves `frontend/` itself. To debug them apart:

- **Backend only.** `.\typeracer.ps1 serve`, then talk to the API directly:
  `curl http://127.0.0.1:8000/api/health`. Set `serve_frontend = false` in the config if
  you want it to serve no pages at all.
- **Frontend only.** In `config\server.toml` set `dev_cors_origins = ["http://localhost:5500"]`
  and restart the backend. Then:

  ```powershell
  cd frontend
  ..\.venv\Scripts\python -m http.server 5500
  ```

  Open `http://localhost:5500/?api=http://localhost:8000&invite=<the code>`. The `api=`
  override only works on localhost.

## Check that the frontend can reach the API

1. The footer of every page shows `Server: connected` (green) or `Server: not reachable` (red).
2. Open `/debug.html`. Section 1 calls `/api/health` and `/api/config` and shows the answers,
   the page origin and the API address in use. Section 3 records two seconds locally and
   prints what the browser reports about the microphone.
3. From a terminal: `curl https://<your address>/api/health` should answer
   `{"status":"ok", ... "storage_writable":true}`.

## Logs and recordings

All under the data folder (`data/` here by default; set `data_dir` in the config, ideally to
an absolute path outside the repository on the real server).

| Path | Content |
|---|---|
| `data/rounds/<participant>/<session>/<round>/` | One stored round: `audio.wav`, `events.json`, `metadata.json`, `COMPLETE.json` |
| `data/incoming/` | Uploads in progress. A round only appears under `rounds/` once all three files are stored and checked. Leftovers older than an hour are removed at startup. |
| `data/logs/backend.log` | Application log (rotating). |
| `data/logs/audit.log` | One JSON line per stored, refused or deleted round and per export. |

Neither log contains IP addresses or invite codes. The file formats are described in
`docs/DATA_SCHEMA.md`; `docs/example_export/` holds one example round.

## Operator commands

Run on the server itself. None of this is reachable over the network.

```powershell
.\typeracer.ps1 list                          # stored rounds
.\typeracer.ps1 coverage                      # characters and physical keys collected, pooled
.\typeracer.ps1 coverage --by-hardware        # ... plus a table per reported keyboard
.\typeracer.ps1 coverage --bank               # what the passage bank itself covers
.\typeracer.ps1 export --zip                  # pooled export into exports\dataset-<time>\ (+ .zip)
.\typeracer.ps1 delete --participant P-XXXXXXXXXX
.\typeracer.ps1 delete --session <session id>
.\typeracer.ps1 verify-storage                # re-hash every stored file
.\typeracer.ps1 schema                        # regenerate docs\schema\*.json
```

**Export.** One folder with `rounds/<round id>/`, `index.csv` (one row per round, including
the hardware answers and a hardware group), `coverage.json` and `coverage.txt` (pooled first,
then per hardware group), a snapshot of the banks, and the schema.

**Deletion.** A participant sends you their participant ID (shown in the consent dialog, the
page footer and the final screen). `delete` lists what matches, asks you to type `delete`,
removes the folders and writes an audit line. Exports made earlier still contain the data;
remove or re-create them too.

## Editing the banks

- **Passages**: `frontend/data/passages/passages-01.json` to `-15.json`, 100 each. Every entry
  has `id`, `kind` (`story`, `dialogue`, `quote`) and `text`. Never reuse an ID.
- **Product bank**: `frontend/data/product_bank.json`. Never change an existing ID.
- **Supported characters**: `frontend/data/charset.json` (`characters`, plus the US key for each).

After any edit:

```powershell
.\.venv\Scripts\python tools\validate_banks.py --write-index
```

It checks IDs, the character set, lengths (140 to 230), duplicates and near-duplicates, prints
character and physical-key coverage of the bank, and rewrites `passages/index.json`, which the
browser needs.

## What a participant goes through

1. Invite code (from the link `/?invite=CODE`, which is then removed from the address bar).
2. Consent dialog. Nothing touches the microphone before "I agree".
3. One microphone permission for the session. The stream is reused for every round and
   released on "End session" or when the page closes.
4. Optional hardware form (keyboard, layout, microphone). It can be skipped and never changes
   which passages are shown.
5. Rounds. Recording starts, a 1.5 s lead-in, typing, then about 1 s of tail after the last
   key is released. A red indicator shows the whole time. "Stop and discard" is always there.
6. Review: summary, warnings, playback. **Submit** uploads that round at once. **Redo** and
   **Discard** delete it in the browser.
7. If the tab loses focus the round stops; the participant retries or submits the part typed.

Typing rules are enforced in `frontend/js/typing-engine.js`: one non-Shift key at a time, no
numpad, no key repeat, no shortcuts, no Caps Lock. A key that breaks a rule does not advance
the passage, gets immediate feedback, and stays in the log and the audio. Timings such as the
lead-in are in `frontend/js/config.js`.

## Audio timing in one paragraph

Audio is stored as 32-bit float mono WAV, exactly as the browser delivered it. Every key event
keeps its raw timestamps; `est_sample_offset` is an **estimate** of its position in the WAV,
computed from stored clock anchors with no latency correction. On the test laptop the click
sound starts 27 to 37 ms after its marker, steady within a round (drift of at most about
3 ms per minute), but different from round to round. Read `docs/MANUAL_SYNC_CHECK.md` before
using the markers; `tools/verify_sync.py` measures the offset of any stored round.

## Tests

```powershell
.\.venv\Scripts\python -m pytest backend\tests   # API, storage, WAV validator, CLI, banks, sync tool
.\.venv\Scripts\python -m pytest tests\e2e       # needs Chrome installed; about 80 s
```

The end-to-end tests start a real backend on a free port with a temporary data folder and
drive Chrome with a generated microphone signal. They also run the browser unit tests in
`frontend/tests/unit.html`, which you can open by hand at `/tests/unit.html`.

## Deploying for remote participants

Browsers only allow a remote page to use the microphone over HTTPS. `deploy/README.md` walks
through the Windows always-on computer: Caddy on ports 80 and 443 in front of the backend on
`127.0.0.1:8000`. Only 80 and 443 are exposed.

## Privacy notes for operators

- Stored per round: audio, key log, optional hardware answers, browser user-agent, audio
  settings, a random participant ID, session and round IDs. No names, emails, device IDs or
  microphone labels.
- IP addresses are not written to the dataset, the logs, or (with the supplied Caddyfile) a
  proxy log. The failed-invite limiter keeps them in memory only.
- The recording contains whatever the microphone heard during a round. The on-device voice
  check only warns; it never discards anything and no audio goes to any other service.
