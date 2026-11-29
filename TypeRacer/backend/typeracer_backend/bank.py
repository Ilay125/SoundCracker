"""Passage bank, charset and product bank: loading, validation, coverage.

Stdlib only. Used by the operator CLI, the export, the tests and
tools/validate_banks.py.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT / "frontend" / "data"

PASSAGE_ID_RE = re.compile(r"^p\d{4}$")
PASSAGE_KINDS = ("story", "dialogue", "quote")
MIN_LEN = 140
MAX_LEN = 230
SHINGLE_WORDS = 5
# Two passages sharing this many 5-word shingles (about a 10-word run) are
# reported as near-duplicates.
NEAR_DUP_SHARED_SHINGLES = 6

CHAR_NAMES = {" ": "Space"}


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def load_json(path: Path) -> Any:
    # utf-8-sig: tolerate the BOM some Windows editors add to hand-edited files.
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def load_charset(data_dir: Path = DEFAULT_DATA_DIR) -> Dict[str, Any]:
    return load_json(Path(data_dir) / "charset.json")


def load_passage_file(path: Path) -> List[Dict[str, Any]]:
    doc = load_json(path)
    if not isinstance(doc, dict) or not isinstance(doc.get("passages"), list):
        raise ValueError(f"{path}: expected an object with a 'passages' list")
    return doc["passages"]


def passage_files(data_dir: Path = DEFAULT_DATA_DIR) -> List[Path]:
    """All passage files on disk, in name order (index.json is not needed)."""
    pdir = Path(data_dir) / "passages"
    return sorted(p for p in pdir.glob("passages-*.json"))


def load_bank(data_dir: Path = DEFAULT_DATA_DIR) -> List[Dict[str, Any]]:
    passages: List[Dict[str, Any]] = []
    for path in passage_files(data_dir):
        for p in load_passage_file(path):
            q = dict(p)
            q["_file"] = path.name
            passages.append(q)
    return passages


def bank_version(passages: Iterable[Dict[str, Any]]) -> str:
    """Short content hash; changes whenever any id/kind/text changes."""
    h = hashlib.sha256()
    for p in passages:
        h.update(json.dumps([p.get("id"), p.get("kind"), p.get("text")],
                            ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------

def validate_charset(charset: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    chars = charset.get("characters")
    kmap = charset.get("us_key_map")
    if not isinstance(chars, str) or not chars:
        return ["charset: 'characters' must be a non-empty string"]
    if not isinstance(kmap, dict):
        return ["charset: 'us_key_map' must be an object"]
    if len(set(chars)) != len(chars):
        errors.append("charset: 'characters' contains duplicates")
    for ch in chars:
        entry = kmap.get(ch)
        if (not isinstance(entry, dict) or not isinstance(entry.get("code"), str)
                or not isinstance(entry.get("shift"), bool)):
            errors.append(f"charset: no valid us_key_map entry for {ch!r}")
    for ch in kmap:
        if ch not in chars:
            errors.append(f"charset: us_key_map has {ch!r} which is not in 'characters'")
    return errors


def _words(text: str) -> List[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _shingles(text: str) -> set:
    w = _words(text)
    return {" ".join(w[i:i + SHINGLE_WORDS]) for i in range(len(w) - SHINGLE_WORDS + 1)}


def find_near_duplicates(passages: List[Dict[str, Any]]) -> List[Tuple[str, str, int]]:
    """Pairs (id_a, id_b, shared_shingles) that look like near-duplicates."""
    index: Dict[str, List[int]] = defaultdict(list)
    for i, p in enumerate(passages):
        for sh in _shingles(str(p.get("text", ""))):
            index[sh].append(i)
    shared: Counter = Counter()
    for members in index.values():
        if len(members) < 2:
            continue
        uniq = sorted(set(members))
        for a_pos, a in enumerate(uniq):
            for b in uniq[a_pos + 1:]:
                shared[(a, b)] += 1
    out = []
    for (a, b), n in sorted(shared.items()):
        if n >= NEAR_DUP_SHARED_SHINGLES:
            out.append((str(passages[a].get("id")), str(passages[b].get("id")), n))
    return out


def validate_passages(
    passages: List[Dict[str, Any]],
    charset: Dict[str, Any],
    *,
    expect_total: Optional[int] = None,
    min_passages_per_char: int = 0,
) -> List[str]:
    """Return a list of human-readable problems (empty list = valid)."""
    errors: List[str] = []
    allowed = set(charset["characters"])
    seen_ids: Dict[str, int] = {}
    seen_text: Dict[str, str] = {}

    for n, p in enumerate(passages):
        where = f"{p.get('_file', '?')} entry {n}"
        pid = p.get("id")
        if not isinstance(pid, str) or not PASSAGE_ID_RE.match(pid):
            errors.append(f"{where}: bad id {pid!r} (expected p0001 style)")
            pid = f"<entry {n}>"
        elif pid in seen_ids:
            errors.append(f"{where}: duplicate id {pid}")
        seen_ids[pid] = n
        extra = set(p) - {"id", "kind", "text", "_file"}
        if extra:
            errors.append(f"{pid}: unexpected fields {sorted(extra)}")
        if p.get("kind") not in PASSAGE_KINDS:
            errors.append(f"{pid}: kind must be one of {PASSAGE_KINDS}, got {p.get('kind')!r}")
        text = p.get("text")
        if not isinstance(text, str):
            errors.append(f"{pid}: text must be a string")
            continue
        bad = sorted({c for c in text if c not in allowed})
        if bad:
            errors.append(f"{pid}: characters outside the charset: "
                          + " ".join(f"{c!r}(U+{ord(c):04X})" for c in bad))
        if not (MIN_LEN <= len(text) <= MAX_LEN):
            errors.append(f"{pid}: length {len(text)} outside {MIN_LEN}-{MAX_LEN}")
        if text != text.strip():
            errors.append(f"{pid}: leading or trailing whitespace")
        if "  " in text:
            errors.append(f"{pid}: double space")
        if text.count('"') % 2:
            errors.append(f"{pid}: unbalanced double quotes")
        if text.count("(") != text.count(")"):
            errors.append(f"{pid}: unbalanced parentheses")
        key = " ".join(_words(text))
        if key in seen_text:
            errors.append(f"{pid}: same text as {seen_text[key]}")
        seen_text[key] = pid

    for a, b, n in find_near_duplicates(passages):
        errors.append(f"{a} and {b}: near-duplicate ({n} shared {SHINGLE_WORDS}-word runs)")

    if expect_total is not None and len(passages) != expect_total:
        errors.append(f"expected exactly {expect_total} passages, found {len(passages)}")

    if min_passages_per_char > 0:
        per_char: Counter = Counter()
        for p in passages:
            for c in set(str(p.get("text", ""))):
                per_char[c] += 1
        for c in charset["characters"]:
            if per_char[c] < min_passages_per_char:
                errors.append(
                    f"coverage: {CHAR_NAMES.get(c, c)!r} appears in only {per_char[c]} "
                    f"passages (minimum {min_passages_per_char})")
    return errors


# --------------------------------------------------------------------------
# Coverage of the bank itself (what the passages ask people to type)
# --------------------------------------------------------------------------

def bank_coverage(passages: List[Dict[str, Any]], charset: Dict[str, Any]) -> Dict[str, Any]:
    kmap = charset["us_key_map"]
    char_count: Counter = Counter()
    char_passages: Counter = Counter()
    key_count: Counter = Counter()
    key_passages: Counter = Counter()
    key_shifted: Counter = Counter()
    kinds: Counter = Counter()
    lengths: List[int] = []
    with_digit = with_upper = 0
    for p in passages:
        text = str(p.get("text", ""))
        kinds[p.get("kind")] += 1
        lengths.append(len(text))
        char_count.update(text)
        with_digit += any(c.isdigit() for c in text)
        with_upper += any(c.isupper() for c in text)
        codes_here = set()
        for c in set(text):
            char_passages[c] += 1
        for c in text:
            entry = kmap.get(c)
            if not entry:
                continue
            key_count[entry["code"]] += 1
            codes_here.add(entry["code"])
            if entry["shift"]:
                key_shifted[entry["code"]] += 1
                key_count["Shift (either)"] += 1
                codes_here.add("Shift (either)")
        for code in codes_here:
            key_passages[code] += 1
    n = len(passages)
    total_chars = sum(lengths)
    return {
        "passages": n,
        "total_characters": total_chars,
        "length": {
            "min": min(lengths) if lengths else 0,
            "max": max(lengths) if lengths else 0,
            "mean": round(total_chars / n, 1) if n else 0,
        },
        "kinds": dict(kinds),
        "share_with_digit": round(with_digit / n, 3) if n else 0,
        "share_with_uppercase": round(with_upper / n, 3) if n else 0,
        "characters": {
            c: {"count": char_count[c], "passages": char_passages[c]}
            for c in charset["characters"]
        },
        "physical_keys": {
            code: {"count": key_count[code], "passages": key_passages[code],
                   "shifted_count": key_shifted[code]}
            for code in sorted(key_count)
        },
    }


def format_bank_coverage(cov: Dict[str, Any]) -> str:
    lines = []
    n = cov["passages"]
    lines.append(f"Passages: {n}   characters: {cov['total_characters']}   "
                 f"length min/mean/max: {cov['length']['min']}/{cov['length']['mean']}/{cov['length']['max']}")
    lines.append("Kinds: " + ", ".join(f"{k}={v}" for k, v in sorted(cov["kinds"].items(), key=str)))
    lines.append(f"Passages with a digit: {cov['share_with_digit']:.1%}   "
                 f"with an uppercase letter: {cov['share_with_uppercase']:.1%}")
    lines.append("")
    lines.append("Produced characters (count / passages containing it):")
    row = []
    for c, d in cov["characters"].items():
        row.append(f"{CHAR_NAMES.get(c, c):>5} {d['count']:>6} /{d['passages']:>5}")
        if len(row) == 4:
            lines.append("  " + "   ".join(row))
            row = []
    if row:
        lines.append("  " + "   ".join(row))
    lines.append("")
    lines.append("Physical keys, US layout (presses / passages / of which shifted):")
    row = []
    for code, d in cov["physical_keys"].items():
        row.append(f"{code:>14} {d['count']:>6} /{d['passages']:>5} /{d['shifted_count']:>5}")
        if len(row) == 3:
            lines.append("  " + "   ".join(row))
            row = []
    if row:
        lines.append("  " + "   ".join(row))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# index.json (what the browser reads to pick a passage)
# --------------------------------------------------------------------------

def build_index(data_dir: Path = DEFAULT_DATA_DIR) -> Dict[str, Any]:
    charset = load_charset(data_dir)
    files = []
    all_passages: List[Dict[str, Any]] = []
    for path in passage_files(data_dir):
        ps = load_passage_file(path)
        all_passages.extend(ps)
        files.append({
            "file": path.name,
            "count": len(ps),
            "first_id": ps[0]["id"] if ps else None,
            "last_id": ps[-1]["id"] if ps else None,
        })
    return {
        "schema_version": 1,
        "bank_id": "en-short-v1",
        "bank_version": bank_version(all_passages),
        "charset_id": charset.get("id"),
        "total": len(all_passages),
        "files": files,
        "note": "Generated by tools/validate_banks.py --write-index. Do not edit by hand; "
                "edit the passages-*.json files and regenerate.",
    }


def write_index(data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    path = Path(data_dir) / "passages" / "index.json"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(build_index(data_dir), fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    return path


# --------------------------------------------------------------------------
# Product bank
# --------------------------------------------------------------------------

PRODUCT_ID_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
RESERVED_IDS = {"other", "unknown"}


def load_product_bank(data_dir: Path = DEFAULT_DATA_DIR) -> Dict[str, Any]:
    return load_json(Path(data_dir) / "product_bank.json")


def validate_product_bank(bank: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    seen: Dict[str, str] = {}

    def walk(items: Any, parent: str, depth: int, where: str) -> None:
        if not isinstance(items, list):
            errors.append(f"{where}: expected a list")
            return
        for it in items:
            iid, label = it.get("id"), it.get("label")
            if not isinstance(iid, str) or not PRODUCT_ID_RE.match(iid):
                errors.append(f"{where}: bad id {iid!r}")
                continue
            if iid in RESERVED_IDS:
                errors.append(f"{where}: id {iid!r} is reserved")
            if not isinstance(label, str) or not label.strip():
                errors.append(f"{iid}: missing label")
            if iid in seen:
                errors.append(f"{iid}: duplicate id (also under {seen[iid]})")
            seen[iid] = where
            if parent and not iid.startswith(parent + "."):
                errors.append(f"{iid}: id should start with its parent id '{parent}.'")
            if "children" in it:
                if depth >= 3:
                    errors.append(f"{iid}: too many levels (max 3)")
                else:
                    walk(it["children"], iid, depth + 1, iid)

    for section in ("external", "builtin"):
        sec = bank.get(section)
        if not isinstance(sec, dict):
            errors.append(f"product bank: missing section {section!r}")
            continue
        labels = sec.get("level_labels")
        if not (isinstance(labels, list) and len(labels) == 3):
            errors.append(f"{section}: level_labels must list 3 labels")
        walk(sec.get("items"), "", 1, section)
    for listname in ("layouts", "microphone_types"):
        ids = set()
        for it in bank.get(listname, []) or []:
            if not isinstance(it.get("id"), str) or not isinstance(it.get("label"), str):
                errors.append(f"{listname}: every entry needs id and label")
            elif it["id"] in ids:
                errors.append(f"{listname}: duplicate id {it['id']}")
            else:
                ids.add(it["id"])
        if not ids:
            errors.append(f"product bank: {listname} is empty")
    return errors
