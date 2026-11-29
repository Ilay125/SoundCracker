"""Operator command line. Runs locally on the server; nothing here is reachable over HTTP.

    python -m typeracer_backend init-config
    python -m typeracer_backend serve
    python -m typeracer_backend list
    python -m typeracer_backend coverage [--bank] [--by-hardware] [--json]
    python -m typeracer_backend export [--out DIR] [--zip]
    python -m typeracer_backend delete --participant P-XXXXXXXXXX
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


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn
    from .app import create_app
    settings = load_settings(args.config)
    host = args.host or settings.host
    port = args.port or settings.port
    app = create_app(settings)
    print(f"TypeRacer backend on http://{host}:{port}  (data: {settings.data_dir})")
    # access_log is off so client IP addresses are not written anywhere.
    uvicorn.run(app, host=host, port=port, access_log=False, log_level="warning",
                proxy_headers=False, server_header=False)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    storage = _storage(args)
    rounds = list(storage.iter_rounds(participant_id=args.participant, session_id=args.session))
    print(f"{'participant':<13} {'session':<9} {'round':<9} {'status':<11} {'passage':<8} "
          f"{'sec':>6} {'keys':>5}  received (UTC)")
    for r in rounds:
        try:
            meta = r.load_metadata()
        except (OSError, ValueError):
            meta = {}
        dur = (meta.get("audio") or {}).get("duration_s") or 0
        keys = (meta.get("stats") or {}).get("n_keydown") or 0
        print(f"{r.participant_id:<13} {r.session_id[:8]:<9} {r.round_id[:8]:<9} "
              f"{r.manifest.get('status', '?'):<11} {r.manifest.get('passage_id', '?'):<8} "
              f"{dur:>6.1f} {keys:>5}  {r.manifest.get('received_at_utc', '')}")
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


def cmd_delete(args: argparse.Namespace) -> int:
    from .logging_setup import audit, setup_logging
    storage = _storage(args)
    filt = dict(participant_id=args.participant, session_id=args.session, round_id=args.round)
    if not any(filt.values()):
        print("Give --participant, --session or --round.", file=sys.stderr)
        return 2
    targets = storage.delete(dry_run=True, **filt)
    if not targets:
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
    deleted = storage.delete(**filt)
    setup_logging(storage.logs_dir, console=False)
    audit("delete", filter={k: v for k, v in filt.items() if v},
          rounds=[r.round_id for r in deleted])
    print(f"Deleted {len(deleted)} round(s).")
    print("Reminder: exports made earlier (exports/ folders, zips, copies on other machines) "
          "still contain these rounds. Delete or re-create them too.")
    return 0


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
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=cmd_delete)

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
