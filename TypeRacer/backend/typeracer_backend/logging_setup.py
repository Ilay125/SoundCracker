"""Log files under <data_dir>/logs/.

backend.log   human-readable application log (rotating)
audit.log     one JSON object per line: uploads, rejections, deletions, exports

Neither file records IP addresses, invite codes or audio content.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

APP_LOGGER = "typeracer"
AUDIT_LOGGER = "typeracer.audit"

log = logging.getLogger(APP_LOGGER)


def setup_logging(logs_dir: Path, *, console: bool = True) -> None:
    logs_dir = Path(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)

    app = logging.getLogger(APP_LOGGER)
    app.setLevel(logging.INFO)
    _close_handlers(app)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = RotatingFileHandler(logs_dir / "backend.log", maxBytes=5_000_000, backupCount=5,
                             encoding="utf-8")
    fh.setFormatter(fmt)
    app.addHandler(fh)
    if console:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        app.addHandler(sh)
    app.propagate = False

    audit = logging.getLogger(AUDIT_LOGGER)
    audit.setLevel(logging.INFO)
    _close_handlers(audit)
    ah = logging.FileHandler(logs_dir / "audit.log", encoding="utf-8")
    ah.setFormatter(logging.Formatter("%(message)s"))
    audit.addHandler(ah)
    audit.propagate = False


def _close_handlers(logger: logging.Logger) -> None:
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:  # pragma: no cover - best effort
            pass


def shutdown_logging() -> None:
    """Release the log files (needed on Windows before deleting a data dir)."""
    _close_handlers(logging.getLogger(APP_LOGGER))
    _close_handlers(logging.getLogger(AUDIT_LOGGER))


def audit(event: str, **fields: Any) -> None:
    record = {"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event}
    record.update(fields)
    logging.getLogger(AUDIT_LOGGER).info(json.dumps(record, ensure_ascii=False, sort_keys=False))
