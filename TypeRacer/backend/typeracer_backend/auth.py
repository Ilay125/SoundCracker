"""Invite-code check and a short pause after a burst of wrong codes."""

from __future__ import annotations

import hmac
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, List, Optional

from .config import Invite

# After MAX_FAILURES wrong codes within LOCKOUT_SECONDS, every code from that
# client is refused until the wrong tries are LOCKOUT_SECONDS old. This only
# slows down automated guessing; a person who mistypes waits half a minute at most.
MAX_FAILURES = 10
LOCKOUT_SECONDS = 30.0


class InviteAuth:
    def __init__(self, invites: List[Invite]):
        self._invites = list(invites)

    def check(self, code: Optional[str]) -> Optional[str]:
        """Return the invite label when the code is valid, else None.

        Every configured code is compared, each in constant time, so the
        response time does not reveal which code (if any) was close.
        """
        if not code:
            return None
        presented = code.strip().encode("utf-8")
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
