"""Optional nicknames: a lookup aid for deletion requests, kept apart from the dataset.

A participant may give a nickname in the browser. It is NOT their identifier
(that stays the random participant ID) and it is never written into a round,
a manifest, a log or an export. It lives only in

    <data_dir>/nicknames.json

which maps each nickname to the participant IDs that used it. Two people who
pick the same nickname simply appear as two entries under it; their data is
never merged. One person who gives the same nickname in two browsers gets both
of their participant IDs listed under it.

Stdlib only.
"""

from __future__ import annotations

import json
import os
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FILE_NAME = "nicknames.json"
MAX_LENGTH = 40


class NicknameError(ValueError):
    pass


def normalize(raw: str) -> Tuple[str, str]:
    """Return (text to show, key to compare). Raises NicknameError if unusable.

    Comparison ignores case, surrounding and repeated spaces, and Unicode
    look-alike forms, so "Dan", " dan " and "DAN" are the same nickname.
    """
    if not isinstance(raw, str):
        raise NicknameError("nickname must be text")
    shown = " ".join(unicodedata.normalize("NFKC", raw).split())
    if not shown:
        raise NicknameError("nickname is empty")
    if len(shown) > MAX_LENGTH:
        raise NicknameError(f"nickname is longer than {MAX_LENGTH} characters")
    if any(unicodedata.category(ch).startswith("C") for ch in shown):
        raise NicknameError("nickname contains control characters")
    return shown, shown.casefold()


class NicknameStore:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / FILE_NAME
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- file --

    def _load(self) -> List[Dict[str, Any]]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except FileNotFoundError:
            return []
        entries = doc.get("entries") if isinstance(doc, dict) else None
        return entries if isinstance(entries, list) else []

    def _save(self, entries: List[Dict[str, Any]]) -> None:
        doc = {
            "version": 1,
            "note": "Operator-only lookup for deletion requests. Not part of the dataset; never export it.",
            "entries": entries,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    # ----------------------------------------------------------------- use --

    def record(self, participant_id: str, raw: str) -> str:
        """Remember that this participant ID gave this nickname. Returns the text stored.

        A participant ID has at most one nickname; giving a new one replaces it.
        """
        shown, key = normalize(raw)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            entries = self._load()
            for e in entries:
                if e.get("participant_id") == participant_id:
                    if e.get("key") != key or e.get("nickname") != shown:
                        e["nickname"], e["key"] = shown, key
                    e["last_seen_utc"] = now
                    break
            else:
                entries.append({"nickname": shown, "key": key, "participant_id": participant_id,
                                "first_seen_utc": now, "last_seen_utc": now})
            self._save(entries)
        return shown

    def entries(self) -> List[Dict[str, Any]]:
        with self._lock:
            return sorted(self._load(), key=lambda e: (e.get("key", ""), e.get("first_seen_utc", "")))

    def lookup(self, raw: str) -> List[Dict[str, Any]]:
        """Every entry whose nickname matches (see normalize)."""
        _shown, key = normalize(raw)
        return [e for e in self.entries() if e.get("key") == key]

    def for_participant(self, participant_id: str) -> Optional[str]:
        for e in self.entries():
            if e.get("participant_id") == participant_id:
                return e.get("nickname")
        return None

    def remove_participants(self, participant_ids: List[str]) -> int:
        """Forget the nicknames of these participant IDs. Returns how many were removed."""
        drop = set(participant_ids)
        with self._lock:
            entries = self._load()
            kept = [e for e in entries if e.get("participant_id") not in drop]
            if len(kept) != len(entries):
                self._save(kept)
            return len(entries) - len(kept)
