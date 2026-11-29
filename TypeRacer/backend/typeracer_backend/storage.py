"""Filesystem storage for rounds.

    <data_dir>/
      rounds/<participant_id>/<session_id>/<round_id>/
          audio.wav  events.json  metadata.json  COMPLETE.json
      incoming/      staging area for uploads in progress
      logs/

A round directory under rounds/ is created by a single atomic rename of a
fully written, validated and fsynced staging directory. So a round directory
that exists is complete, and a failed or abandoned upload leaves nothing under
rounds/.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Dict, Iterator, List, Optional

from . import SCHEMA_VERSION, __version__
from .models import (PARTICIPANT_ID_PATTERN, UUID_PATTERN, Events, Metadata,
                     cross_validate)
from .wavcheck import WavError, inspect_wav

AUDIO_NAME = "audio.wav"
EVENTS_NAME = "events.json"
METADATA_NAME = "metadata.json"
MANIFEST_NAME = "COMPLETE.json"
ROUND_FILES = (AUDIO_NAME, EVENTS_NAME, METADATA_NAME)

_PARTICIPANT_RE = re.compile(PARTICIPANT_ID_PATTERN)
_UUID_RE = re.compile(UUID_PATTERN)
_COPY_CHUNK = 1 << 20


class RoundRejected(Exception):
    """The upload failed validation; nothing was stored."""

    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class RoundConflict(Exception):
    """A round with this id is already stored with different content."""


@dataclass
class StoreResult:
    status: str          # "stored" or "already_stored"
    path: Path
    manifest: Dict[str, Any]


@dataclass
class StoredRound:
    path: Path
    manifest: Dict[str, Any]

    @property
    def round_id(self) -> str:
        return self.manifest["round_id"]

    @property
    def participant_id(self) -> str:
        return self.manifest["participant_id"]

    @property
    def session_id(self) -> str:
        return self.manifest["session_id"]

    def load_metadata(self) -> Dict[str, Any]:
        return _read_json(self.path / METADATA_NAME)

    def load_events(self) -> Dict[str, Any]:
        return _read_json(self.path / EVENTS_NAME)


def _read_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_stream(fh: BinaryIO) -> str:
    h = hashlib.sha256()
    while True:
        chunk = fh.read(_COPY_CHUNK)
        if not chunk:
            break
        h.update(chunk)
    return h.hexdigest()


def sha256_file(path: Path) -> str:
    with open(path, "rb") as fh:
        return sha256_stream(fh)


def _write_synced(path: Path, data: bytes) -> None:
    with open(path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def _fsync_dir(path: Path) -> None:
    try:  # not supported on Windows; harmless to skip there
        fd = os.open(str(path), os.O_RDONLY)
    except (PermissionError, OSError):
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _rename_with_retry(src: Path, dst: Path, attempts: int = 6) -> None:
    """os.rename, retrying briefly on Windows sharing violations (antivirus, indexer)."""
    for i in range(attempts):
        try:
            os.rename(src, dst)   # fails if dst exists, on every platform we care about
            return
        except PermissionError:
            if i == attempts - 1 or dst.exists():
                raise
            time.sleep(0.15 * (i + 1))


class Storage:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.rounds_dir = self.data_dir / "rounds"
        self.incoming_dir = self.data_dir / "incoming"
        self.spool_dir = self.incoming_dir / "_spool"
        self.logs_dir = self.data_dir / "logs"
        for d in (self.rounds_dir, self.incoming_dir, self.spool_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ------------------------------------------------------------ lookups --

    def find_round(self, round_id: str) -> Optional[Path]:
        if not _UUID_RE.match(round_id):
            return None
        for p in self.rounds_dir.glob(f"*/*/{round_id}"):
            if (p / MANIFEST_NAME).is_file():
                return p
        return None

    def round_path(self, participant_id: str, session_id: str, round_id: str) -> Path:
        if not (_PARTICIPANT_RE.match(participant_id) and _UUID_RE.match(session_id)
                and _UUID_RE.match(round_id)):
            raise ValueError("invalid identifier")
        return self.rounds_dir / participant_id / session_id / round_id

    def iter_rounds(self, *, participant_id: Optional[str] = None,
                    session_id: Optional[str] = None,
                    round_id: Optional[str] = None) -> Iterator[StoredRound]:
        """Complete rounds, ordered by participant, session, then receipt time."""
        found: List[StoredRound] = []
        for manifest_path in self.rounds_dir.glob(f"*/*/*/{MANIFEST_NAME}"):
            try:
                manifest = _read_json(manifest_path)
            except (OSError, ValueError):
                continue
            if participant_id and manifest.get("participant_id") != participant_id:
                continue
            if session_id and manifest.get("session_id") != session_id:
                continue
            if round_id and manifest.get("round_id") != round_id:
                continue
            found.append(StoredRound(path=manifest_path.parent, manifest=manifest))
        found.sort(key=lambda r: (r.participant_id, r.session_id,
                                  r.manifest.get("received_at_utc", ""), r.round_id))
        return iter(found)

    def writable(self) -> bool:
        probe = self.incoming_dir / f".probe-{secrets.token_hex(4)}"
        try:
            probe.write_bytes(b"ok")
            probe.unlink()
            return True
        except OSError:
            return False

    # -------------------------------------------------------------- store --

    def store_round(self, *, round_id: str, metadata: Metadata, events: Events,
                    metadata_bytes: bytes, events_bytes: bytes, audio: BinaryIO,
                    invite_label: str, max_round_seconds: float = 600.0) -> StoreResult:
        """Validate and store one round. Idempotent on round_id.

        Raises RoundRejected (nothing stored) or RoundConflict (same id,
        different content already stored).
        """
        if metadata.round_id != round_id:
            raise RoundRejected(["round id in the URL differs from metadata.round_id"])

        hashes = {
            METADATA_NAME: sha256_bytes(metadata_bytes),
            EVENTS_NAME: sha256_bytes(events_bytes),
        }
        audio.seek(0)
        hashes[AUDIO_NAME] = sha256_stream(audio)
        if metadata.audio.sha256 and metadata.audio.sha256 != hashes[AUDIO_NAME]:
            raise RoundRejected(["audio checksum differs from metadata.audio.sha256 "
                                 "(the upload was corrupted in transit)"])

        with self._lock:
            existing = self.find_round(round_id)
            if existing is not None:
                return self._resolve_existing(existing, hashes)

            final = self.round_path(metadata.participant_id, metadata.session_id, round_id)
            staging = self.incoming_dir / f"{round_id}.{secrets.token_hex(6)}"
            staging.mkdir(parents=True)
            try:
                audio.seek(0)
                with open(staging / AUDIO_NAME, "wb") as out:
                    shutil.copyfileobj(audio, out, _COPY_CHUNK)
                    out.flush()
                    os.fsync(out.fileno())
                try:
                    wav = inspect_wav(staging / AUDIO_NAME, require_mono=True, scan=True)
                except WavError as exc:
                    raise RoundRejected([f"audio: {exc}"]) from exc
                problems = cross_validate(
                    metadata, events, wav_sample_rate=wav.sample_rate,
                    wav_num_frames=wav.num_frames, wav_channels=wav.channels,
                    max_round_seconds=max_round_seconds)
                if problems:
                    raise RoundRejected(problems)

                _write_synced(staging / EVENTS_NAME, events_bytes)
                _write_synced(staging / METADATA_NAME, metadata_bytes)
                manifest = {
                    "manifest_version": 1,
                    "schema_version": SCHEMA_VERSION,
                    "server_version": __version__,
                    "round_id": round_id,
                    "participant_id": metadata.participant_id,
                    "session_id": metadata.session_id,
                    "status": metadata.status,
                    "passage_id": metadata.passage.id,
                    "received_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "invite_label": invite_label,
                    "files": {
                        name: {"bytes": (staging / name).stat().st_size, "sha256": hashes[name]}
                        for name in ROUND_FILES
                    },
                    "audio": {
                        "sample_rate": wav.sample_rate,
                        "num_frames": wav.num_frames,
                        "container_format_tag": wav.container_format_tag,
                        "peak": wav.peak,
                    },
                }
                _write_synced(staging / MANIFEST_NAME,
                              json.dumps(manifest, indent=2).encode("utf-8"))
                _fsync_dir(staging)

                final.parent.mkdir(parents=True, exist_ok=True)
                _rename_with_retry(staging, final)
                _fsync_dir(final.parent)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            return StoreResult(status="stored", path=final, manifest=manifest)

    def _resolve_existing(self, existing: Path, hashes: Dict[str, str]) -> StoreResult:
        manifest = _read_json(existing / MANIFEST_NAME)
        stored = {name: manifest["files"][name]["sha256"] for name in ROUND_FILES}
        if stored == hashes:
            return StoreResult(status="already_stored", path=existing, manifest=manifest)
        raise RoundConflict(
            f"round {manifest.get('round_id')} is already stored with different content")

    # ------------------------------------------------------------- delete --

    def delete(self, *, participant_id: Optional[str] = None, session_id: Optional[str] = None,
               round_id: Optional[str] = None, dry_run: bool = False) -> List[StoredRound]:
        """Delete complete rounds matching the filter. Returns what matched."""
        if not (participant_id or session_id or round_id):
            raise ValueError("refusing to delete without a participant, session or round id")
        with self._lock:
            targets = list(self.iter_rounds(participant_id=participant_id,
                                            session_id=session_id, round_id=round_id))
            if dry_run:
                return targets
            for r in targets:
                shutil.rmtree(r.path)
                # prune now-empty session and participant folders
                for parent in (r.path.parent, r.path.parent.parent):
                    try:
                        parent.rmdir()
                    except OSError:
                        break
            return targets

    # ------------------------------------------------------------ hygiene --

    def cleanup_incoming(self, max_age_s: float = 3600.0) -> int:
        """Remove staging leftovers from uploads that never finished."""
        removed = 0
        now = time.time()
        for p in self.incoming_dir.iterdir():
            if p == self.spool_dir:
                for f in p.iterdir():
                    try:
                        if now - f.stat().st_mtime > max_age_s:
                            f.unlink()
                            removed += 1
                    except OSError:
                        pass
                continue
            try:
                if now - p.stat().st_mtime > max_age_s:
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink()
                    removed += 1
            except OSError:
                pass
        return removed

    def verify(self) -> List[str]:
        """Re-hash every stored file against its manifest. Returns problems."""
        problems: List[str] = []
        for r in self.iter_rounds():
            for name in ROUND_FILES:
                path = r.path / name
                if not path.is_file():
                    problems.append(f"{r.round_id}: {name} is missing")
                    continue
                if sha256_file(path) != r.manifest["files"][name]["sha256"]:
                    problems.append(f"{r.round_id}: {name} does not match its checksum")
        for p in self.rounds_dir.glob("*/*/*"):
            if p.is_dir() and not (p / MANIFEST_NAME).is_file():
                problems.append(f"{p}: folder without {MANIFEST_NAME} (incomplete)")
        return problems
