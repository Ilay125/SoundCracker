#!/usr/bin/env python3
"""Validate the editable data banks and print passage-bank coverage.

    python tools/validate_banks.py                 # whole bank + product bank
    python tools/validate_banks.py --file frontend/data/passages/passages-03.json
    python tools/validate_banks.py --write-index   # regenerate passages/index.json
    python tools/validate_banks.py --expect-total 1500

Stdlib only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from typeracer_backend import bank  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", type=Path, default=bank.DEFAULT_DATA_DIR)
    ap.add_argument("--file", type=Path, help="validate a single passage file only")
    ap.add_argument("--expect-total", type=int, default=None,
                    help="fail unless the bank has exactly this many passages")
    ap.add_argument("--min-passages-per-char", type=int, default=None,
                    help="fail if any supported character appears in fewer passages "
                         "(default: 2 for --file, 30 for the whole bank)")
    ap.add_argument("--write-index", action="store_true", help="rewrite passages/index.json")
    ap.add_argument("--quiet", action="store_true", help="do not print the coverage table")
    args = ap.parse_args()

    charset = bank.load_charset(args.data_dir)
    errors = bank.validate_charset(charset)

    if args.file:
        passages = bank.load_passage_file(args.file)
        for p in passages:
            p["_file"] = args.file.name
        min_per_char = 2 if args.min_passages_per_char is None else args.min_passages_per_char
    else:
        passages = bank.load_bank(args.data_dir)
        min_per_char = 30 if args.min_passages_per_char is None else args.min_passages_per_char
        try:
            errors += ["product bank: " + e
                       for e in bank.validate_product_bank(bank.load_product_bank(args.data_dir))]
        except FileNotFoundError:
            errors.append("product bank: frontend/data/product_bank.json is missing")

    errors += bank.validate_passages(passages, charset, expect_total=args.expect_total,
                                     min_passages_per_char=min_per_char)

    if not args.quiet:
        print(bank.format_bank_coverage(bank.bank_coverage(passages, charset)))
        print()

    if errors:
        print(f"FAILED: {len(errors)} problem(s)")
        for e in errors:
            print("  - " + e)
        return 1

    if args.write_index and not args.file:
        path = bank.write_index(args.data_dir)
        print(f"wrote {path}")
    print(f"OK: {len(passages)} passages valid"
          + ("" if args.file else f", bank version {bank.bank_version(passages)}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
