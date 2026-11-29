"""Operator command line. Runs locally on the server; nothing here is reachable over HTTP.

    python -m typeracer_backend init-config
    python -m typeracer_backend serve
    python -m typeracer_backend status
    python -m typeracer_backend list
    python -m typeracer_backend coverage [--bank] [--by-hardware] [--json]
    python -m typeracer_backend export [--out DIR] [--zip]
    python -m typeracer_backend delete --participant P-XXXXXXXXXX
    python -m typeracer_backend delete --nickname dan
    python -m typeracer_backend nicknames
    python -m typeracer_backend verify-storage
    python -m typeracer_backend schema
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from . import bank
from .config import ROOT, ConfigError, init_config, load_settings


def _storage(args: argparse.Namespace):
    from .storage import Storage
    if getattr(args, "data_dir", None):
        return Storage(Path(args.data_dir))
    return Storage(load_settings(args.config).data_dir)


def cmd_init_config(args: argparse.Namespace) -> int:
    path, code = init_config()
    print(f"Created {path}")
    print(f"Invite code: {code}")
    print("Edit the [consent] section before sharing the site.")
    return 0


def _print_invite_links(settings, port: int) -> None:
    from urllib.parse import quote
    print(f"Invite codes are read from {settings.config_path}")
    for inv in settings.invites:
        # The code is percent-encoded so that symbols such as # & + % survive inside a link.
        print(f"  code: {inv.code}    [{inv.label}]")
        print(f"  link: http://localhost:{port}/?invite={quote(inv.code, safe='')}")
        if len(inv.code) < 8:
            print("        (short code: easy to share, also easier to guess)")


def cmd_invite(args: argparse.Namespace) -> int:
    settings = load_settings(args.config)
    _print_invite_links(settings, settings.port)
    print("For friends, replace http://localhost:PORT with your public https address.")
    print("These are the codes saved in that file right now. A running server picks up a saved")
    print("change by itself; no restart is needed. Another computer has its own file and codes.")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn
    from .app import create_app
    settings = load_settings(args.config)
    host = args.host or settings.host
    port = args.port or settings.port
    app = create_app(settings)
    print(f"TypeRacer backend on http://{host}:{port}  (data: {settings.data_dir})")
    # Shown on this console only (never written to a log), so the operator
    # does not have to look the invite code up in the config file.
    _print_invite_links(settings, port)
    print("Edit and save that file to change a code; this server picks it up without a restart.")
    print("Press Ctrl+C to stop.", flush=True)
    # access_log is off so client IP addresses are not written anywhere.
    uvicorn.run(app, host=host, port=port, access_log=False, log_level="warning",
                proxy_headers=False, server_header=False)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    storage = _storage(args)
    rounds = list(storage.iter_rounds(participant_id=args.participant, session_id=args.session))
    nick = {e["participant_id"]: e["nickname"] for e in _nickname_store(storage).entries()}
    print(f"{'participant':<13} {'session':<9} {'round':<9} {'status':<11} {'passage':<8} "
          f"{'sec':>6} {'keys':>5}  {'received (UTC)':<25}" + ("  nickname" if nick else ""))
    for r in rounds:
        try:
            meta = r.load_metadata()
        except (OSError, ValueError):
            meta = {}
        dur = (meta.get("audio") or {}).get("duration_s") or 0
        keys = (meta.get("stats") or {}).get("n_keydown") or 0
        print(f"{r.participant_id:<13} {r.session_id[:8]:<9} {r.round_id[:8]:<9} "
              f"{r.manifest.get('status', '?'):<11} {r.manifest.get('passage_id', '?'):<8} "
              f"{dur:>6.1f} {keys:>5}  {r.manifest.get('received_at_utc', ''):<25}"
              + (f"  {nick.get(r.participant_id, '')}" if nick else ""))
    print(f"{len(rounds)} round(s), {len({r.participant_id for r in rounds})} participant(s), "
          f"{len({r.session_id for r in rounds})} session(s) in {storage.rounds_dir}")
    return 0


def cmd_coverage(args: argparse.Namespace) -> int:
    charset = bank.load_charset()
    if args.bank:
        cov = bank.bank_coverage(bank.load_bank(), charset)
        print(json.dumps(cov, indent=2, ensure_ascii=False) if args.json
              else bank.format_bank_coverage(cov))
        return 0
    from .coverage import dataset_coverage, format_dataset_coverage
    cov = dataset_coverage(_storage(args).iter_rounds(), charset)
    print(json.dumps(cov, indent=2, ensure_ascii=False) if args.json
          else format_dataset_coverage(cov, by_hardware=args.by_hardware))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from .export import export_dataset
    from .logging_setup import audit, setup_logging
    storage = _storage(args)
    out = Path(args.out) if args.out else ROOT / "exports" / datetime.now().strftime("dataset-%Y%m%d-%H%M%S")
    info = export_dataset(storage, out, participant_id=args.participant,
                          session_id=args.session, make_zip=args.zip)
    setup_logging(storage.logs_dir, console=False)
    audit("export", rounds=info["rounds"], participants=info["participants"], path=str(out),
          filter=info["filter"])
    print(f"Exported {info['rounds']} round(s) from {info['participants']} participant(s) to {out}")
    if info.get("zip"):
        print(f"Zip: {info['zip']}")
    return 0


def _nickname_store(storage):
    from .nicknames import NicknameStore
    return NicknameStore(storage.data_dir)


def _print_nickname_matches(storage, entries) -> None:
    """Numbered list of nickname entries with enough detail to tell people apart."""
    from .coverage import hardware_group
    for n, e in enumerate(entries, 1):
        rounds = list(storage.iter_rounds(participant_id=e["participant_id"]))
        print(f"  {n}. \"{e['nickname']}\"  {e['participant_id']}  "
              f"{len(rounds)} round(s) in {len({r.session_id for r in rounds})} session(s)")
        if rounds:
            times = sorted(r.manifest.get("received_at_utc", "") for r in rounds)
            try:
                keyboard = hardware_group(rounds[-1].load_metadata().get("hardware") or {})[1]
            except (OSError, ValueError):
                keyboard = "unknown"
            print(f"       received {times[0]} to {times[-1]} (UTC); keyboard: {keyboard}")


def cmd_nicknames(args: argparse.Namespace) -> int:
    from .nicknames import NicknameError
    storage = _storage(args)
    store = _nickname_store(storage)
    if args.name:
        try:
            entries = store.lookup(args.name)
        except NicknameError as exc:
            print(f"Not a usable nickname: {exc}", file=sys.stderr)
            return 2
        if not entries:
            print(f"No participant gave the nickname \"{args.name}\".")
            return 1
    else:
        entries = store.entries()
        if not entries:
            print("No nicknames are stored.")
            return 0
    _print_nickname_matches(storage, entries)
    print(f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'} in {store.path}")
    print("Nicknames are a lookup aid for deletion requests only. They are not in the rounds or the export.")
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    from .logging_setup import audit, setup_logging
    from .nicknames import NicknameError
    storage = _storage(args)
    store = _nickname_store(storage)

    if args.nickname:
        if args.participant or args.session or args.round:
            print("Use --nickname on its own.", file=sys.stderr)
            return 2
        try:
            matches = store.lookup(args.nickname)
        except NicknameError as exc:
            print(f"Not a usable nickname: {exc}", file=sys.stderr)
            return 2
        if not matches:
            print(f"No participant gave the nickname \"{args.nickname}\". "
                  "See them all with: typeracer nicknames")
            return 1
        print(f"{len(matches)} participant ID(s) gave the nickname \"{matches[0]['nickname']}\":")
        _print_nickname_matches(storage, matches)
        if len(matches) > 1 and not args.dry_run:
            print("Several IDs under one nickname means either one person on several browsers, "
                  "or different people who picked the same nickname. Check the dates and keyboards.")
            if args.yes:
                print("Several IDs match, so --yes is not enough. Run without --yes to choose, "
                      "or use --participant.", file=sys.stderr)
                return 2
            answer = input("Which to delete? Numbers separated by spaces, 'all', or Enter to cancel: ")
            answer = answer.strip().lower()
            if answer != "all":
                try:
                    picks = sorted({int(x) for x in answer.replace(",", " ").split()})
                except ValueError:
                    picks = []
                if not picks or picks[0] < 1 or picks[-1] > len(matches):
                    print("Cancelled; nothing deleted.")
                    return 1
                matches = [matches[i - 1] for i in picks]
        filters = [dict(participant_id=e["participant_id"], session_id=None, round_id=None)
                   for e in matches]
        audit_filter = {"by": "nickname", "participant_ids": [e["participant_id"] for e in matches]}
    else:
        filt = dict(participant_id=args.participant, session_id=args.session, round_id=args.round)
        if not any(filt.values()):
            print("Give --participant, --session, --round or --nickname.", file=sys.stderr)
            return 2
        filters = [filt]
        audit_filter = {k: v for k, v in filt.items() if v}

    targets = [r for f in filters for r in storage.delete(dry_run=True, **f)]
    if not targets and not args.nickname:
        print("Nothing matches; nothing deleted.")
        return 1
    print(f"{len(targets)} round(s) match:")
    for r in targets:
        print(f"  {r.participant_id}  session {r.session_id}  round {r.round_id}")
    if args.dry_run:
        print("Dry run; nothing deleted.")
        return 0
    if not args.yes:
        answer = input("Delete these rounds permanently? Type 'delete' to confirm: ")
        if answer.strip().lower() != "delete":
            print("Cancelled; nothing deleted.")
            return 1
    deleted = [r for f in filters for r in storage.delete(**f)]

    # Forget the nickname of anyone who has no rounds left.
    touched = {f["participant_id"] for f in filters if f["participant_id"]} | {r.participant_id for r in deleted}
    gone = sorted(pid for pid in touched if next(storage.iter_rounds(participant_id=pid), None) is None)
    forgotten = store.remove_participants(gone)

    setup_logging(storage.logs_dir, console=False)
    audit("delete", filter=audit_filter, rounds=[r.round_id for r in deleted],
          nicknames_removed=forgotten)
    print(f"Deleted {len(deleted)} round(s)."
          + (f" Removed {forgotten} stored nickname(s)." if forgotten else ""))
    print("Reminder: exports made earlier (exports/ folders, zips, copies on other machines) "
          "still contain these rounds. Delete or re-create them too.")
    return 0


def _ago(iso_utc: str) -> str:
    """'3 h ago' for an ISO timestamp in UTC; empty text if it cannot be read."""
    from datetime import timezone
    try:
        then = datetime.fromisoformat(iso_utc)
    except (TypeError, ValueError):
        return ""
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    seconds = max(0, int((datetime.now(timezone.utc) - then).total_seconds()))
    for size, unit in ((86400, "day"), (3600, "h"), (60, "min")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {unit}{'s' if unit == 'day' and n != 1 else ''} ago"
    return "just now"


def _local_health(host: str, port: int):
    """Ask the backend on this computer how it is. Returns (answer or None, problem text)."""
    import urllib.error
    import urllib.request
    target = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    try:
        with urllib.request.urlopen(f"http://{target}:{port}/api/health", timeout=3) as r:
            return json.loads(r.read().decode("utf-8")), ""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = str(getattr(exc, "reason", exc))
        if "refused" in reason.lower() or "10061" in reason:
            reason = "connection refused"
        elif "timed out" in reason.lower():
            reason = "no answer in 3 seconds"
        return None, reason


def _port_open(port: int) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5):
            return True
    except OSError:
        return False


def _task_state(name: str) -> str:
    """State of a Windows scheduled task: 'Running', 'Ready', 'not installed', or '' elsewhere."""
    import subprocess
    if sys.platform != "win32":
        return ""
    try:
        out = subprocess.run(["schtasks", "/Query", "/TN", name, "/FO", "LIST"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    if out.returncode != 0:
        return "not installed"
    for line in out.stdout.splitlines():
        if line.strip().lower().startswith("status:"):
            return line.split(":", 1)[1].strip()
    return "installed"


def cmd_status(args: argparse.Namespace) -> int:
    """One screen: is it running, what has been collected, what happened lately, any problems."""
    import shutil
    from datetime import timezone
    from .storage import Storage

    settings = load_settings(args.config)
    data_dir = Path(args.data_dir) if args.data_dir else settings.data_dir
    storage = Storage(data_dir)
    problems: List[str] = []
    print(f"TypeRacer status, {datetime.now().strftime('%Y-%m-%d %H:%M')} (this computer's clock)")

    # ---- server ----
    print("\nSERVER")
    health, why = _local_health(settings.host, settings.port)
    if health:
        print(f"  backend:        RUNNING on http://127.0.0.1:{settings.port} (version {health.get('version')})")
        if not health.get("storage_writable"):
            problems.append("the backend reports it cannot write to the data folder")
    else:
        print(f"  backend:        NOT RUNNING: nothing answers on port {settings.port} ({why})")
        problems.append("the backend is not running; start it with: typeracer serve")
    https_up = _port_open(443)
    print(f"  https (443):    {'something is listening (Caddy)' if https_up else 'nothing is listening on this computer'}")
    for name in ("TypeRacer Backend", "TypeRacer Caddy"):
        state = _task_state(name)
        if state:
            print(f"  task {name + ':':<19}{state}")
    print(f"  config file:    {settings.config_path}")
    print(f"  invite codes:   {len(settings.invites)} ({', '.join(i.label for i in settings.invites)});"
          " show them with: typeracer invite")
    consent_gaps = [k for k in ("operator", "contact") if not str(settings.consent.get(k, "")).strip()]
    if settings.consent_has_placeholders:
        problems.append("the consent text still contains REPLACE placeholders (config file, [consent])")
    if consent_gaps:
        problems.append(f"the consent text has an empty {' and '.join(consent_gaps)}: participants "
                        "cannot see who to contact for deletion")

    # ---- data ----
    rounds = list(storage.iter_rounds())
    seconds = 0.0
    warnings_count = 0
    today = datetime.now(timezone.utc).date().isoformat()
    for r in rounds:
        try:
            meta = r.load_metadata()
        except (OSError, ValueError):
            problems.append(f"round {r.round_id}: metadata.json cannot be read")
            continue
        seconds += float((meta.get("audio") or {}).get("duration_s") or 0)
        warnings_count += 1 if (meta.get("quality") or {}).get("warnings") else 0
    size = sum(f.stat().st_size for f in storage.rounds_dir.rglob("*") if f.is_file())
    partial = sum(1 for r in rounds if r.manifest.get("status") == "interrupted")
    print(f"\nDATA  ({storage.data_dir})")
    print(f"  rounds:         {len(rounds)} ({len(rounds) - partial} completed, {partial} partial) from "
          f"{len({r.participant_id for r in rounds})} participant(s) in "
          f"{len({r.session_id for r in rounds})} session(s)")
    print(f"  audio:          {seconds / 60:.1f} minutes, {size / 1e6:.0f} MB on disk")
    print(f"  received today: {sum(1 for r in rounds if r.manifest.get('received_at_utc', '')[:10] == today)} "
          "round(s) (UTC day)")
    if rounds:
        last = max(rounds, key=lambda r: r.manifest.get("received_at_utc", ""))
        when = last.manifest.get("received_at_utc", "")
        print(f"  last round:     {when[:16].replace('T', ' ')} UTC ({_ago(when)}), participant {last.participant_id}")
    print(f"  with a quality warning: {warnings_count} round(s)")
    print(f"  nicknames:      {len(_nickname_store(storage).entries())}")
    leftovers = [x for x in storage.incoming_dir.iterdir() if x != storage.spool_dir]
    print(f"  uploads in progress or abandoned: {len(leftovers)}")
    free = shutil.disk_usage(storage.data_dir).free
    print(f"  free disk space: {free / 1e9:.1f} GB (room for about {free / (48000 * 4 * 3600):.0f} hours of audio)")
    if free < 2e9:
        problems.append("less than 2 GB of free disk space")

    # ---- recent activity ----
    print("\nRECENT ACTIVITY (newest last; times in UTC)")
    audit_path = storage.logs_dir / "audit.log"
    events: List[dict] = []
    if audit_path.exists():
        with open(audit_path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 200_000))
            for line in fh.read().decode("utf-8", errors="ignore").splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass
    shown = [e for e in events if e.get("event") != "nickname_recorded"][-args.last:]
    if not shown:
        print("  nothing yet")
    for e in shown:
        who = e.get("participant_id") or ""
        extra = e.get("passage_id") or e.get("reason") or ""
        if e.get("problems"):
            extra = "; ".join(e["problems"][:1])[:70]
        if e.get("event") == "delete":
            extra = f"{len(e.get('rounds', []))} round(s)"
        print(f"  {e.get('time_utc', '')[:16].replace('T', ' ')}  {e.get('event', ''):<18} {who:<13} {extra}")

    day_ago = datetime.now(timezone.utc).timestamp() - 86400
    def recent(e: dict) -> bool:
        try:
            return datetime.fromisoformat(e.get("time_utc", "")).timestamp() >= day_ago
        except ValueError:
            return False
    refused = [e for e in events if recent(e) and e.get("event") in
               ("upload_rejected", "upload_error", "upload_conflict")]
    if refused:
        problems.append(f"{len(refused)} upload(s) were rejected or failed in the last 24 hours "
                        f"(details in {audit_path})")

    print("\nPROBLEMS")
    for line in problems or ["none found"]:
        print(f"  - {line}" if problems else f"  {line}")
    print("\nThis checks the backend on this computer only. To check the public address, open")
    print("https://YOUR-ADDRESS/api/health from a phone on mobile data.")
    return 1 if problems else 0


def cmd_verify_storage(args: argparse.Namespace) -> int:
    storage = _storage(args)
    problems = storage.verify()
    n = sum(1 for _ in storage.iter_rounds())
    if problems:
        print(f"{len(problems)} problem(s) in {n} round(s):")
        for p in problems:
            print("  - " + p)
        return 1
    print(f"OK: {n} round(s), every file matches its checksum.")
    return 0


def cmd_schema(args: argparse.Namespace) -> int:
    from .models import json_schemas
    out = Path(args.out) if args.out else ROOT / "docs" / "schema"
    out.mkdir(parents=True, exist_ok=True)
    for name, schema in json_schemas().items():
        (out / name).write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out / name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m typeracer_backend", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=None,
                    help="path to server.toml (default: config/server.toml or $TYPERACER_CONFIG)")
    ap.add_argument("--data-dir", default=None,
                    help="use this data folder directly instead of reading it from the config")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("init-config", help="create config/server.toml with a random invite code"
                   ).set_defaults(func=cmd_init_config)

    sub.add_parser("invite", help="show this computer's invite code(s) and the link to open"
                   ).set_defaults(func=cmd_invite)

    p = sub.add_parser("serve", help="run the API and serve the frontend")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("list", help="list stored rounds")
    p.add_argument("--participant")
    p.add_argument("--session")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("coverage", help="character and physical-key coverage")
    p.add_argument("--bank", action="store_true", help="coverage of the passage bank instead of collected data")
    p.add_argument("--by-hardware", action="store_true", help="add the full table per hardware group")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser("export", help="write a pooled dataset export")
    p.add_argument("--out", help="output folder (default: exports/dataset-<timestamp>)")
    p.add_argument("--zip", action="store_true", help="also create a .zip next to the folder")
    p.add_argument("--participant")
    p.add_argument("--session")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("delete", help="delete all rounds of a participant, session or round")
    p.add_argument("--participant")
    p.add_argument("--session")
    p.add_argument("--round")
    p.add_argument("--nickname", help="find the participant ID(s) by the nickname they gave")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=cmd_delete)

    p = sub.add_parser("nicknames", help="show stored nicknames (lookup aid for deletion requests)")
    p.add_argument("name", nargs="?", help="show only the IDs that gave this nickname")
    p.set_defaults(func=cmd_nicknames)

    p = sub.add_parser("status", help="one screen: is it running, what was collected, recent activity")
    p.add_argument("--last", type=int, default=10, help="how many recent events to show (default 10)")
    p.set_defaults(func=cmd_status)

    sub.add_parser("verify-storage", help="re-hash stored files against their manifests"
                   ).set_defaults(func=cmd_verify_storage)

    p = sub.add_parser("schema", help="write JSON Schema files")
    p.add_argument("--out")
    p.set_defaults(func=cmd_schema)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ConfigError as exc:
        print(f"Configuration problem: {exc}", file=sys.stderr)
        return 2
    except FileExistsError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
