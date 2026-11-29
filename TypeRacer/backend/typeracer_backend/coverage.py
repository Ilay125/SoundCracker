"""Coverage of the collected dataset: produced characters and physical keys.

Pooled over all rounds first; optionally broken down by reported hardware.

A "clean" press is a keydown that was a real, rule-abiding press: classified
match, typo, edit or modifier, and not inside a flagged overlap interval.
"Flagged" presses broke a rule (their audio is still in the recording).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .bank import CHAR_NAMES
from .storage import StoredRound

CLEAN_CLASSES = ("match", "typo", "edit", "modifier")
EXTRA_KEYS = ("ShiftLeft", "ShiftRight", "Backspace")


def hardware_group(hardware: Dict[str, Any]) -> Tuple[str, str]:
    """(group id, label) at the most specific level the participant reported."""
    def real(choice: Optional[Dict[str, Any]]) -> bool:
        return bool(choice) and choice.get("id") not in (None, "other", "unknown")

    if not hardware or hardware.get("form_skipped"):
        return "unreported", "Not reported (form skipped)"
    for level in ("variant", "line", "brand"):
        choice = hardware.get(level)
        if real(choice):
            parts = [hardware[lv]["label"] for lv in ("brand", "line", "variant")
                     if real(hardware.get(lv))]
            return choice["id"], " / ".join(parts)
    free = (hardware.get("product_free_text") or "").strip()
    ktype = hardware.get("keyboard_type") or "unknown"
    if free:
        return f"freetext:{free.lower()}", f"{free} (free text, {ktype})"
    return f"type:{ktype}", {"external": "External keyboard, model not given",
                             "builtin": "Built-in laptop keyboard, model not given"}.get(
                                 ktype, "Keyboard type unknown")


class _Tally:
    def __init__(self) -> None:
        self.rounds = 0
        self.participants: set = set()
        self.seconds = 0.0
        self.char_clean: Counter = Counter()
        self.char_flagged: Counter = Counter()
        self.key_clean: Counter = Counter()
        self.key_flagged: Counter = Counter()

    def add_round(self, meta: Dict[str, Any], events: Dict[str, Any]) -> None:
        self.rounds += 1
        self.participants.add(meta.get("participant_id"))
        self.seconds += float(meta.get("audio", {}).get("duration_s") or 0)
        for ev in events.get("key_events", []):
            if ev.get("type") != "keydown" or ev.get("repeat"):
                continue
            code = ev.get("code") or "?"
            key = ev.get("key") or ""
            clean = (ev.get("classification") in CLEAN_CLASSES
                     and "overlap" not in (ev.get("flags") or []))
            (self.key_clean if clean else self.key_flagged)[code] += 1
            if len(key) == 1 and ev.get("classification") != "modifier":
                (self.char_clean if clean else self.char_flagged)[key] += 1

    def report(self, charset: Dict[str, Any]) -> Dict[str, Any]:
        chars = list(charset["characters"])
        expected_keys = sorted({v["code"] for v in charset["us_key_map"].values()} | set(EXTRA_KEYS))
        other_chars = sorted((set(self.char_clean) | set(self.char_flagged)) - set(chars))
        other_keys = sorted((set(self.key_clean) | set(self.key_flagged)) - set(expected_keys))
        return {
            "rounds": self.rounds,
            "participants": len(self.participants),
            "audio_minutes": round(self.seconds / 60.0, 2),
            "characters": {c: {"clean": self.char_clean[c], "flagged": self.char_flagged[c]}
                           for c in chars + other_chars},
            "physical_keys": {k: {"clean": self.key_clean[k], "flagged": self.key_flagged[k]}
                              for k in expected_keys + other_keys},
            "characters_never_seen": [c for c in chars if not self.char_clean[c]],
            "physical_keys_never_seen": [k for k in expected_keys if not self.key_clean[k]],
        }


def dataset_coverage(rounds: Iterable[StoredRound], charset: Dict[str, Any]) -> Dict[str, Any]:
    pooled = _Tally()
    groups: Dict[str, _Tally] = defaultdict(_Tally)
    labels: Dict[str, str] = {}
    for r in rounds:
        try:
            meta, events = r.load_metadata(), r.load_events()
        except (OSError, ValueError):
            continue
        pooled.add_round(meta, events)
        gid, label = hardware_group(meta.get("hardware") or {})
        labels[gid] = label
        groups[gid].add_round(meta, events)
    return {
        "charset_id": charset.get("id"),
        "definition": "clean = keydown classified match/typo/edit/modifier outside flagged "
                      "overlap intervals; flagged = any other non-repeat keydown",
        "pooled": pooled.report(charset),
        "by_hardware": {gid: dict(label=labels[gid], **t.report(charset))
                        for gid, t in sorted(groups.items())},
    }


def _table(entries: Dict[str, Dict[str, int]], per_row: int, width: int) -> List[str]:
    lines, row = [], []
    for name, d in entries.items():
        shown = CHAR_NAMES.get(name, name)
        flag = f" (+{d['flagged']} flagged)" if d["flagged"] else ""
        row.append(f"{shown:>{width}} {d['clean']:>6}{flag}")
        if len(row) == per_row:
            lines.append("  " + "   ".join(row))
            row = []
    if row:
        lines.append("  " + "   ".join(row))
    return lines


def _format_block(rep: Dict[str, Any]) -> List[str]:
    lines = [f"rounds: {rep['rounds']}   participants: {rep['participants']}   "
             f"audio: {rep['audio_minutes']} min"]
    lines.append("Produced characters (clean presses):")
    lines += _table(rep["characters"], 5, 5)
    lines.append("Physical keys (clean presses):")
    lines += _table(rep["physical_keys"], 4, 12)
    never_c = [CHAR_NAMES.get(c, c) for c in rep["characters_never_seen"]]
    lines.append("Characters with no clean press: " + (" ".join(never_c) if never_c else "none"))
    lines.append("Physical keys with no clean press: "
                 + (" ".join(rep["physical_keys_never_seen"]) or "none"))
    return lines


def format_dataset_coverage(cov: Dict[str, Any], *, by_hardware: bool = False) -> str:
    lines = ["POOLED DATASET COVERAGE", "======================="]
    lines += _format_block(cov["pooled"])
    lines += ["", "By reported hardware (summary):"]
    for gid, rep in cov["by_hardware"].items():
        lines.append(f"  {rep['label']}  [{gid}]: {rep['rounds']} rounds, "
                     f"{rep['participants']} participant(s), "
                     f"{len(rep['characters_never_seen'])} characters and "
                     f"{len(rep['physical_keys_never_seen'])} keys not yet covered")
    if by_hardware:
        for gid, rep in cov["by_hardware"].items():
            title = f"{rep['label']}  [{gid}]"
            lines += ["", title, "-" * len(title)]
            lines += _format_block(rep)
    else:
        lines.append("  (add --by-hardware for the full table per hardware group)")
    return "\n".join(lines)
