"""Operator-only pooled dataset export.

Layout of an export folder:

    EXPORT_INFO.json            when, what filter, counts, bank versions
    index.csv                   one row per round, including hardware metadata
    coverage.json / .txt        pooled coverage, then by reported hardware
    rounds/<round_id>/          audio.wav, events.json, metadata.json, COMPLETE.json
    banks/                      snapshot of charset, product bank and passages
    schema/                     JSON Schema of metadata.json and events.json
"""

from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import SCHEMA_VERSION, __version__, bank
from .coverage import dataset_coverage, format_dataset_coverage, hardware_group
from .models import json_schemas
from .storage import MANIFEST_NAME, ROUND_FILES, Storage, StoredRound

INDEX_COLUMNS = [
    "round_id", "participant_id", "session_id", "round_index", "status", "interruption_reason",
    "received_at_utc", "passage_id", "passage_kind", "passage_length", "chars_completed",
    "hardware_form_skipped", "keyboard_type",
    "brand_id", "brand_label", "line_id", "line_label", "variant_id", "variant_label",
    "product_free_text", "layout_id", "layout_label", "microphone_type",
    "hardware_group_id", "hardware_group_label",
    "sample_rate", "num_samples", "duration_s", "audio_gap_count", "audio_silent_run_count",
    "clock_method", "latency_correction_s",
    "n_keydown", "n_match", "n_typo", "n_edit", "n_rejected", "n_flagged_intervals",
    "wpm", "accuracy", "quality_warnings", "user_agent", "relative_path",
]


def _choice(hw: Dict[str, Any], level: str, part: str) -> str:
    c = hw.get(level)
    return "" if not c else str(c.get(part, ""))


def index_row(r: StoredRound, meta: Dict[str, Any]) -> Dict[str, Any]:
    hw = meta.get("hardware") or {}
    audio = meta.get("audio") or {}
    stats = meta.get("stats") or {}
    clock = meta.get("clock") or {}
    passage = meta.get("passage") or {}
    gid, glabel = hardware_group(hw)
    return {
        "round_id": r.round_id,
        "participant_id": r.participant_id,
        "session_id": r.session_id,
        "round_index": meta.get("round_index"),
        "status": meta.get("status"),
        "interruption_reason": meta.get("interruption_reason") or "",
        "received_at_utc": r.manifest.get("received_at_utc", ""),
        "passage_id": passage.get("id"),
        "passage_kind": passage.get("kind") or "",
        "passage_length": stats.get("passage_length"),
        "chars_completed": stats.get("chars_completed"),
        "hardware_form_skipped": hw.get("form_skipped"),
        "keyboard_type": hw.get("keyboard_type") or "",
        "brand_id": _choice(hw, "brand", "id"), "brand_label": _choice(hw, "brand", "label"),
        "line_id": _choice(hw, "line", "id"), "line_label": _choice(hw, "line", "label"),
        "variant_id": _choice(hw, "variant", "id"), "variant_label": _choice(hw, "variant", "label"),
        "product_free_text": hw.get("product_free_text") or "",
        "layout_id": _choice(hw, "layout", "id"), "layout_label": _choice(hw, "layout", "label"),
        "microphone_type": hw.get("microphone_type") or "",
        "hardware_group_id": gid, "hardware_group_label": glabel,
        "sample_rate": audio.get("sample_rate"),
        "num_samples": audio.get("num_samples"),
        "duration_s": audio.get("duration_s"),
        "audio_gap_count": len(audio.get("gaps") or []),
        "audio_silent_run_count": len(audio.get("silent_runs") or []),
        "clock_method": clock.get("method"),
        "latency_correction_s": clock.get("latency_correction_s"),
        "n_keydown": stats.get("n_keydown"), "n_match": stats.get("n_match"),
        "n_typo": stats.get("n_typo"), "n_edit": stats.get("n_edit"),
        "n_rejected": stats.get("n_rejected"),
        "n_flagged_intervals": stats.get("n_flagged_intervals"),
        "wpm": stats.get("wpm"), "accuracy": stats.get("accuracy"),
        "quality_warnings": " ".join(w.get("code", "") for w in
                                     (meta.get("quality") or {}).get("warnings", [])),
        "user_agent": (meta.get("client") or {}).get("user_agent", ""),
        "relative_path": f"rounds/{r.round_id}",
    }


def export_dataset(storage: Storage, out_dir: Path, *, participant_id: Optional[str] = None,
                   session_id: Optional[str] = None, make_zip: bool = False,
                   bank_data_dir: Path = bank.DEFAULT_DATA_DIR) -> Dict[str, Any]:
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} already exists and is not empty")
    (out_dir / "rounds").mkdir(parents=True, exist_ok=True)

    rounds = list(storage.iter_rounds(participant_id=participant_id, session_id=session_id))
    rows: List[Dict[str, Any]] = []
    for r in rounds:
        dest = out_dir / "rounds" / r.round_id
        dest.mkdir()
        for name in ROUND_FILES + (MANIFEST_NAME,):
            shutil.copy2(r.path / name, dest / name)
        rows.append(index_row(r, r.load_metadata()))

    with open(out_dir / "index.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=INDEX_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    charset = bank.load_charset(bank_data_dir)
    cov = dataset_coverage(rounds, charset)
    (out_dir / "coverage.json").write_text(json.dumps(cov, indent=2, ensure_ascii=False),
                                           encoding="utf-8")
    (out_dir / "coverage.txt").write_text(format_dataset_coverage(cov, by_hardware=True) + "\n",
                                          encoding="utf-8")

    banks_out = out_dir / "banks"
    banks_out.mkdir()
    for name in ("charset.json", "product_bank.json"):
        src = Path(bank_data_dir) / name
        if src.is_file():
            shutil.copy2(src, banks_out / name)
    if (Path(bank_data_dir) / "passages").is_dir():
        shutil.copytree(Path(bank_data_dir) / "passages", banks_out / "passages")

    schema_out = out_dir / "schema"
    schema_out.mkdir()
    for name, schema in json_schemas().items():
        (schema_out / name).write_text(json.dumps(schema, indent=2), encoding="utf-8")
    doc = bank.REPO_ROOT / "docs" / "DATA_SCHEMA.md"
    if doc.is_file():
        shutil.copy2(doc, schema_out / doc.name)

    try:
        passages_version = bank.bank_version(bank.load_bank(bank_data_dir))
    except (OSError, ValueError):
        passages_version = None
    info = {
        "exported_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "server_version": __version__,
        "schema_version": SCHEMA_VERSION,
        "filter": {"participant_id": participant_id, "session_id": session_id},
        "rounds": len(rounds),
        "participants": len({r.participant_id for r in rounds}),
        "sessions": len({r.session_id for r in rounds}),
        "passage_bank_version": passages_version,
        "note": "Pooled export. Hardware fields are optional self-reports. "
                "est_sample_offset values are estimates; see schema/DATA_SCHEMA.md.",
    }
    (out_dir / "EXPORT_INFO.json").write_text(json.dumps(info, indent=2), encoding="utf-8")

    if make_zip:
        archive = shutil.make_archive(str(out_dir), "zip", root_dir=str(out_dir))
        info["zip"] = archive
    info["path"] = str(out_dir)
    return info
