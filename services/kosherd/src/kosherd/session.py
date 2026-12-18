"""Administrator and Guardian approvals belong to a single D-Bus connection.

Each caller is identified by its unique system bus name and Unix uid. A
second process under that uid must obtain its own approvals. Only protected
changes extend Guardian approval. Activity refreshes slide the administrator
session alone. The separate protected-change polkit check is never cached.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar

from .guardian import SHARED

DEFAULT_TTL_SECONDS = 15 * 60
# An approval that changes the guardian itself has to be given for that:
# approving one website must not let the guarded person switch the guardian
# off for the rest of the window.
FRESH_SECONDS = 60


class SessionStore:
    def __init__(self, ttl: float = DEFAULT_TTL_SECONDS, clock=time.monotonic):
        self.ttl = ttl
        self._clock = clock
        self._sender = ContextVar("sender", default="")
        self._sessions: dict[tuple[str, int], float] = {}
        # (sender, uid) -> {who approved: when}; see guardian.approvers.
        self._guardian: dict[tuple[str, int], dict[int, float]] = {}
        # The same, for approvals just typed that no change has used yet.
        self._unused: dict[tuple[str, int], dict[int, float]] = {}

    @contextmanager
    def caller(self, sender: str):
        """Bind all session operations during dispatch, including nested helpers."""
        token = self._sender.set(sender)
        try:
            yield
        finally:
            self._sender.reset(token)

    def _key(self, uid: int) -> tuple[str, int]:
        return self._sender.get(), uid

    def disconnect(self, sender: str) -> None:
        for table in (self._sessions, self._guardian, self._unused):
            for key in [key for key in table if key[0] == sender]:
                del table[key]

    # -- admin session -----------------------------------------------------

    def unlock(self, uid: int) -> None:
        self._sessions[self._key(uid)] = self._clock()

    def is_unlocked(self, uid: int) -> bool:
        """True if uid has a live session; refreshes it (sliding window)."""
        last = self._sessions.get(self._key(uid))
        if last is None:
            return False
        if self._clock() - last > self.ttl:
            self.lock(uid)  # guardian never outlives the session
            return False
        self._sessions[self._key(uid)] = self._clock()
        return True

    def lock(self, uid: int) -> None:
        self._sessions.pop(self._key(uid), None)
        self._guardian.pop(self._key(uid), None)
        self._unused.pop(self._key(uid), None)

    # -- guardian proof ----------------------------------------------------

    def grant_guardian(self, uid: int, approver: int = SHARED) -> None:
        self._guardian.setdefault(self._key(uid), {})[approver] = self._clock()
        self._unused.setdefault(self._key(uid), {})[approver] = self._clock()

    def outstanding(self, uid: int, approvers=(SHARED,), *, fresh: bool = False) -> list[int]:
        """Which of `approvers` have not approved, or not recently enough.
        `fresh` is for changing the guardian itself: an approval typed in
        the last FRESH_SECONDS and not yet spent on another change."""
        given = (self._unused if fresh else self._guardian).get(self._key(uid), {})
        now = self._clock()
        within = min(self.ttl, FRESH_SECONDS) if fresh else self.ttl
        return [a for a in approvers if a not in given or now - given[a] > within]

    def has_guardian(self, uid: int, approvers=(SHARED,), *, fresh: bool = False) -> bool:
        return not self.outstanding(uid, approvers, fresh=fresh)

    def extend_guardian(self, uid: int, approvers=(SHARED,)) -> None:
        """A protected change goes ahead on this approval: the window slides."""
        for approver in approvers:
            self._guardian.setdefault(self._key(uid), {})[approver] = self._clock()
        self._unused.pop(self._key(uid), None)

    def forget_guardians(self) -> None:
        """The guardian was changed: nothing approved before counts now."""
        self._guardian.clear()
        self._unused.clear()

    def seconds_remaining(self, uid: int) -> float:
        last = self._sessions.get(self._key(uid))
        return 0.0 if last is None else max(0.0, self.ttl - (self._clock() - last))
