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
| `tools/viewer/viewer.html`, `viewer.cmd` | Offline round viewer: click a letter to hear its key press, or replay a whole round. |
| `deploy/` | Caddy configuration and Windows startup scripts for the always-on computer. See `deploy/README.md`. |
| `docs/` | `DATA_SCHEMA.md`, JSON Schemas, `MANUAL_SYNC_CHECK.md`, and `example_export/`. |
| `config/` | `server.example.toml`. Your real `server.toml` goes here and is git-ignored. |
| `data/` | Created at run time: recordings, logs, upload staging. Git-ignored. Never served over HTTP. |
| `typeracer.cmd`, `setup.cmd` | Launcher for the operator commands, and one-time setup. |

Stack: Python 3.14 with FastAPI and uvicorn; files on disk, no database. One process serves
both the site and the API, so they share an origin.

## Quick installation

You need **Python 3.14** on PATH and nothing else: no Node, no database, no build step.
Everything is installed into a virtual environment inside this folder (`.venv`), so nothing
is added to your system Python.

Every command in this README is for the Windows **Command Prompt (cmd)**. Open one in the
`TypeRacer` folder and run:

```bat
python --version
python -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r backend\requirements.txt
```

The first line should print `Python 3.14.x`. The second creates the environment. The last
installs the three runtime packages the server needs: `fastapi`, `uvicorn` and
`python-multipart`.

To also run the tests and the analysis tools (`tools\verify_sync.py`), install the
development set instead. It includes the runtime packages:

```bat
.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
```

That adds `pytest`, `httpx`, `playwright`, `numpy` and `scipy`. The browser tests drive the
Chrome that is already installed on the machine, so there is no `playwright install` step.

Check the result:

```bat
.venv\Scripts\python -m pip list
.venv\Scripts\python -c "import fastapi, uvicorn; print('ok')"
```

Notes:

- `setup` runs the same commands in one go (`setup dev` for the development set).
- `setup` and `typeracer` are the files `setup.cmd` and `typeracer.cmd` in this folder. Run
  them from this folder, or type their full path from anywhere else.
- You do not need to activate the environment. The commands in this README call
  `.venv\Scripts\python` directly, and `typeracer` does that for you.
- On Linux or macOS the interpreter is `.venv/bin/python` instead of `.venv\Scripts\python`.
- To update later, run the same `pip install -r ...` line again.

## Start it locally

After the installation above:

```bat
typeracer init-config
typeracer serve
```

`init-config` is needed once: it creates `config\server.toml` and prints a random invite code.
`serve` starts the site and the API on `http://127.0.0.1:8000` and keeps running in that
window until you press Ctrl+C.

`serve` prints the exact link to open, with the invite code in it. `typeracer invite` prints
it again at any time. The invite code is the password for the site; it lives in
`config\server.toml` under `[[invite]]`.

**Changing the code.** Edit the `code = "..."` line in `config\server.toml` and save the file.
A running server picks the change up by itself; no restart is needed. A code needs at least
4 characters, English letters, digits or symbols, no spaces. A longer code is harder to guess.

If the site says the invite code is not valid:

- **Run `typeracer invite`.** It shows the code that is actually saved in the file, and the
  link to use. If it still shows the old code, your edit was not saved, or it was made in a
  different file (for example `server.example.toml`, which the server never reads).
- **If `typeracer invite` prints "Configuration problem"**, the file has a mistake, and it
  says which. Until that is fixed a running server keeps using the previous code.
- **Each computer has its own code.** `config\server.toml` is not copied by git, so a second
  computer has a different one. Run `typeracer invite` on the computer that runs the server.
- The code is case-sensitive.
- If your code contains symbols such as `#`, `&`, `+` or `%`, do not paste it into a link by
  hand: use the link `typeracer invite` prints, or type the code into the box on the site.
- After ten wrong codes within 30 seconds the site says "Too many wrong invite codes" and
  refuses every code for 30 seconds. Wait, then use the right link.

Open `http://localhost:8000/?invite=<the code>` in Chrome or Edge. `localhost` counts as a
secure page, so the microphone works without HTTPS on your own machine. Everyone else needs
the HTTPS deployment in `deploy/README.md`.

A yellow banner about placeholder wording stays until you fill in the `[consent]` section of
`config\server.toml` (who runs the study, how to reach you).

## Run the frontend and the backend separately

Normally the backend serves `frontend/` itself. To debug them apart:

- **Backend only.** `typeracer serve`, then talk to the API directly:
  `curl http://127.0.0.1:8000/api/health`. Set `serve_frontend = false` in the config if
  you want it to serve no pages at all.
- **Frontend only.** In `config\server.toml` set `dev_cors_origins = ["http://localhost:5500"]`
  and restart the backend. Then:

  ```bat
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
3. From a Command Prompt: `curl https://YOUR-ADDRESS/api/health` should answer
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
| `data/nicknames.json` | Optional nicknames, mapped to participant IDs. A lookup aid for deletion requests only; it is not part of the dataset and is never exported. |

Neither log contains IP addresses, invite codes or nicknames. The file formats are described in
`docs/DATA_SCHEMA.md`; `docs/example_export/` holds one example round.

## Operator commands

Run on the server itself. None of this is reachable over the network.

| Command | What it does |
|---|---|
| `typeracer status` | One screen: is the server running, how much was collected, recent activity, problems. |
| `typeracer invite` | Shows the invite code and the link to open. |
| `restart` | Stops the running backend and starts it again. Needed after updating the code, not after changing an invite code. |
| `typeracer list` | Lists the stored rounds. |
| `typeracer coverage` | Characters and physical keys collected so far, pooled. |
| `typeracer coverage --by-hardware` | The same, plus a table per reported keyboard. |
| `typeracer coverage --bank` | What the passage bank itself covers. |
| `typeracer export --zip` | Pooled export into `exports\dataset-TIME\`, plus a zip. |
| `typeracer delete --participant P-XXXXXXXXXX` | Deletes every round of one participant. |
| `typeracer delete --session SESSION-ID` | Deletes one session. |
| `typeracer delete --nickname NICKNAME` | Finds the participant ID or IDs behind a nickname and deletes their rounds. |
| `typeracer nicknames` | Lists the stored nicknames with their IDs, dates and keyboards. Add a nickname to look up just that one. |
| `typeracer verify-storage` | Re-hashes every stored file against its checksum. |
| `typeracer schema` | Regenerates `docs\schema\*.json`. |
| `typeracer --help` | Lists every command and option. |

**Export.** One folder with `rounds/<round id>/`, `index.csv` (one row per round, including
the hardware answers and a hardware group), `coverage.json` and `coverage.txt` (pooled first,
then per hardware group), a snapshot of the banks, and the schema.

**Deletion.** A participant sends you their participant ID (shown in the consent dialog, the
page footer and the final screen) or the nickname they gave. `delete` lists what matches, asks
you to type `delete`, removes the folders and writes an audit line. Exports made earlier still
contain the data; remove or re-create them too.

**Nicknames.** A participant can give an optional nickname so they do not have to remember an
ID. It is not their identifier: rounds are still stored under the random participant ID, and
the nickname is kept only in `data\nicknames.json`.

- Capitals and extra spaces are ignored, so `Dan`, `dan` and ` DAN ` are the same nickname.
- One person on two browsers has two IDs; giving the same nickname on both lists them together.
- Two people who pick the same nickname are never merged. `typeracer delete --nickname dan`
  then shows each ID with its dates and keyboard and asks which to delete. If someone does not
  remember a nickname either, `typeracer list` shows when each round arrived.
- A nickname is saved with the first round that person uploads, and removed when their last
  round is deleted.

## Editing the banks

- **Passages**: `frontend/data/passages/passages-01.json` to `-15.json`, 100 each. Every entry
  has `id`, `kind` (`story`, `dialogue`, `quote`) and `text`. Never reuse an ID.
- **Product bank**: `frontend/data/product_bank.json`. Never change an existing ID.
- **Supported characters**: `frontend/data/charset.json` (`characters`, plus the US key for each).

After any edit:

```bat
.venv\Scripts\python tools\validate_banks.py --write-index
```

It checks IDs, the character set, lengths (140 to 230), duplicates and near-duplicates, prints
character and physical-key coverage of the bank, and rewrites `passages/index.json`, which the
browser needs.

## What a participant goes through

1. Invite code (from the link `/?invite=CODE`, which is then removed from the address bar).
2. Consent dialog. Nothing touches the microphone before "I agree".
3. One microphone permission for the session. The stream is reused for every round and
   released on "End session" or when the page closes.
4. Optional details: a nickname (for deletion requests only) and the hardware form (keyboard,
   layout, microphone). Both can be skipped, and neither changes which passages are shown.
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

## Round viewer: listen to the recordings

An offline page for checking recordings by ear and by eye. It needs no server and no internet,
and nothing leaves the computer. Start it from a Command Prompt in the `TypeRacer` folder:

```bat
viewer
```

(or double-click `viewer.cmd`, or open `tools\viewer\viewer.html` in Chrome or Edge.)

1. Press **Choose data folder** and pick a folder with rounds in it: `data\rounds`, an export
   folder, or one round's folder. The browser asks whether to "upload" the files; that is only
   its wording for letting the page read them.
2. If the folder holds several rounds, pick one from the list on the left.
3. **Click any letter** of the passage to hear the recording around that key press. The panel
   below shows the waveform there, with the stored key-down marker, the marker shifted by the
   click delay, the key-up marker, and a shaded band for what was played.
4. **Play** replays the whole round: the audio runs and the text fills in as it was typed,
   typos and Backspace included. Click the strip above the text to start from that point.
   Space pauses and resumes. Slower speeds lower the pitch.

Settings:

- **Click delay.** A key's click starts some tens of milliseconds after its stored marker (see
  `docs/MANUAL_SYNC_CHECK.md`). By default the viewer measures that delay from the recording
  itself and shows the number. Choose "None" to hear exactly what the stored markers point at,
  or "Custom" to try your own value.
- **Clip.** How much is played before and after the click, 15 ms and 120 ms by default.
  "Stop before the next key" keeps a clip to one key press when typing was fast.

"Every key press, in order" at the bottom also lists the presses that are not letters of the
passage: typos, Backspace, Shift, and presses that broke a rule.

## Tests

```bat
.venv\Scripts\python -m pytest backend\tests
.venv\Scripts\python -m pytest tests\e2e
```

The first covers the API, storage, the WAV validator, the operator commands, the banks and
the sync tool. The second needs Chrome installed and takes about 80 seconds.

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
- The optional nickname is personal information. It is stored only in `data\nicknames.json`,
  never in a round, a log or an export. Treat that file as private and do not share it with
  the dataset.
- IP addresses are not written to the dataset, the logs, or (with the supplied Caddyfile) a
  proxy log. The 30-second pause after wrong invite codes keeps them in memory only.
- The recording contains whatever the microphone heard during a round. The on-device voice
  check only warns; it never discards anything and no audio goes to any other service.
