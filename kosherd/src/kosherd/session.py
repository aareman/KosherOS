"""Admin and guardian sessions: authenticate once, then work.

Per-change polkit prompts make the admin app unusable, so the app calls
Unlock() once and kosherd keeps a sliding session for that uid. While it is
alive, that uid's calls skip the polkit check. For an administrator's own
signed-in session polkit answers yes without a prompt (49-kosher-admin.rules);
on any other account Unlock is the one prompt, for an administrator's
password, and this session is what turns it into a sliding window.

A guardian's approval works the same way: it is given once and covers the
protected changes of the next 15 minutes. Only a protected change extends it.
KosherOS Admin reads the activity feed every minute while it is open, and when
any call extended the approval it never ran out on an open window (#80).

Sessions are per-uid, in-memory only (a daemon restart or reboot clears
them), and the admin session slides on each authorized call.
"""

from __future__ import annotations

import time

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
        self._sessions: dict[int, float] = {}   # uid -> last activity
        # uid -> {who approved: when}; see guardian.approvers.
        self._guardian: dict[int, dict[int, float]] = {}
        # The same, for approvals just typed that no change has used yet.
        self._unused: dict[int, dict[int, float]] = {}

    # -- admin session -----------------------------------------------------

    def unlock(self, uid: int) -> None:
        self._sessions[uid] = self._clock()

    def is_unlocked(self, uid: int) -> bool:
        """True if uid has a live session; refreshes it (sliding window)."""
        last = self._sessions.get(uid)
        if last is None:
            return False
        if self._clock() - last > self.ttl:
            self.lock(uid)  # guardian never outlives the session
            return False
        self._sessions[uid] = self._clock()
        return True

    def lock(self, uid: int) -> None:
        self._sessions.pop(uid, None)
        self._guardian.pop(uid, None)
        self._unused.pop(uid, None)

    # -- guardian proof ----------------------------------------------------

    def grant_guardian(self, uid: int, approver: int = SHARED) -> None:
        self._guardian.setdefault(uid, {})[approver] = self._clock()
        self._unused.setdefault(uid, {})[approver] = self._clock()

    def outstanding(self, uid: int, approvers=(SHARED,), *, fresh: bool = False) -> list[int]:
        """Which of `approvers` have not approved, or not recently enough.
        `fresh` is for changing the guardian itself: an approval typed in
        the last FRESH_SECONDS and not yet spent on another change."""
        given = (self._unused if fresh else self._guardian).get(uid, {})
        now = self._clock()
        within = min(self.ttl, FRESH_SECONDS) if fresh else self.ttl
        return [a for a in approvers if a not in given or now - given[a] > within]

    def has_guardian(self, uid: int, approvers=(SHARED,), *, fresh: bool = False) -> bool:
        return not self.outstanding(uid, approvers, fresh=fresh)

    def extend_guardian(self, uid: int, approvers=(SHARED,)) -> None:
        """A protected change goes ahead on this approval: the window slides."""
        for approver in approvers:
            self._guardian.setdefault(uid, {})[approver] = self._clock()
        self._unused.pop(uid, None)

    def forget_guardians(self) -> None:
        """The guardian was changed: nothing approved before counts now."""
        self._guardian.clear()
        self._unused.clear()

    def seconds_remaining(self, uid: int) -> float:
        last = self._sessions.get(uid)
        return 0.0 if last is None else max(0.0, self.ttl - (self._clock() - last))
