"""Invite-code check and a short pause after a burst of wrong codes."""

from __future__ import annotations

import hmac
import logging
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple

from .config import Invite, load_settings

log = logging.getLogger("typeracer")

# After MAX_FAILURES wrong codes within LOCKOUT_SECONDS, every code from that
# client is refused until the wrong tries are LOCKOUT_SECONDS old. This only
# slows down automated guessing; a person who mistypes waits half a minute at most.
MAX_FAILURES = 10
LOCKOUT_SECONDS = 30.0


class InviteAuth:
    """Checks invite codes, and follows edits to the config file while running.

    When `config_path` is given, the file is looked at again on every check
    (one cheap `stat`). If it was saved since the last look, the invite codes
    are re-read, so changing a code needs no restart. If the edited file is
    not valid, the previous codes stay in force and the problem is logged.
    """

    def __init__(self, invites: List[Invite], config_path: Optional[Path] = None):
        self._invites = list(invites)
        self._config_path = Path(config_path) if config_path else None
        self._seen: Optional[Tuple[int, int]] = self._stamp()
        self._lock = threading.Lock()
        self.last_problem: Optional[str] = None

    def _stamp(self) -> Optional[Tuple[int, int]]:
        if self._config_path is None:
            return None
        try:
            st = self._config_path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _refresh(self) -> None:
        if self._config_path is None:
            return
        stamp = self._stamp()
        if stamp is None or stamp == self._seen:
            return
        with self._lock:
            if stamp == self._seen:
                return
            self._seen = stamp
            try:
                invites = load_settings(self._config_path).invites
            except Exception as exc:   # ConfigError, TOML syntax error, unreadable file
                self.last_problem = str(exc)
                log.warning("config file changed but could not be used; keeping the previous "
                            "invite codes. Problem: %s", exc)
                return
            self._invites = list(invites)
            self.last_problem = None
            log.info("invite codes re-read from %s (%d code(s))", self._config_path, len(invites))

    def check(self, code: Optional[str]) -> Optional[str]:
        """Return the invite label when the code is valid, else None.

        Every configured code is compared, each in constant time, so the
        response time does not reveal which code (if any) was close.
        """
        self._refresh()
        if not code:
            return None
        try:
            presented = code.strip().encode("utf-8")
        except UnicodeEncodeError:
            return None
        label: Optional[str] = None
        for inv in self._invites:
            if hmac.compare_digest(presented, inv.code.encode("utf-8")):
                label = inv.label
        return label


class FailureLimiter:
    """Pauses a client briefly after a burst of wrong invite codes.

    Client addresses live only in this process's memory.
    """

    def __init__(self, max_failures: int = MAX_FAILURES, window_s: float = LOCKOUT_SECONDS):
        self.max_failures = max_failures
        self.window_s = window_s
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, q: Deque[float], now: float) -> None:
        while q and now - q[0] > self.window_s:
            q.popleft()

    def blocked(self, client: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._failures.get(client)
            if not q:
                return False
            self._prune(q, now)
            if not q:
                del self._failures[client]
                return False
            return len(q) >= self.max_failures

    def record_failure(self, client: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._failures[client]
            self._prune(q, now)
            q.append(now)
