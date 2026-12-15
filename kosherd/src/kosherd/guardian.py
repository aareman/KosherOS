"""The guardian: a second person's approval for changes to accounts and
filtering.

There are two kinds, and a computer has one of them or none:

* a guardian PASSWORD, shared and belonging to no account, for a guardian who
  does not use this computer;
* a guardian ACCOUNT (#80): another administrator, who approves with their own
  login password. One-way, one administrator is guarded by the other; two-way,
  each is guarded by the other.

Who has to approve a given caller's change is decided by approvers() below.

The shared password's hash lives in /etc/kosher/guardian.shadow (root:root 0600), yescrypt via
libxcrypt — the same algorithm and library the system's /etc/shadow uses.
Python's stdlib crypt module was removed in 3.13, so we call libcrypt directly.

The count of wrong guesses is kept under /var/lib/kosher, kosherd's state
directory, so restarting the computer neither clears a lockout nor starts a
fresh round of guesses (F13 in #33). The times in it are wall-clock, since a
monotonic clock starts again at every boot. A clock moved back cannot stretch
a lockout past LOCKOUT_SECONDS, and wrong guesses older than
FAILURE_WINDOW_SECONDS stop counting.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import hmac
import json
import os
import time
from pathlib import Path

SHADOW_PATH = Path("/etc/kosher/guardian.shadow")
STATE_PATH = Path("/var/lib/kosher/guardian_attempts.json")
LOGIN_SHADOW_PATH = Path("/etc/shadow")

# The approver that is the shared guardian password rather than an account.
SHARED = -1

MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
# Wrong guesses further apart than this are not one attempt at guessing.
FAILURE_WINDOW_SECONDS = 24 * 60 * 60


class GuardianError(Exception):
    pass


class GuardianLockedOut(GuardianError):
    pass


def approvers(policy, uid: int) -> tuple[int, ...]:
    """Everyone whose password a protected change by `uid` needs, as uids
    (or SHARED). Empty: the caller needs nobody.

    With guardian accounts, a guarded administrator needs their guardian, and
    a guardian nobody guards needs no one. Any other caller needs EVERY
    guardian. That covers another administrator, root, and above all a family
    member's account where KosherOS Admin was unlocked with an administrator's
    password: polkit does not say whose password it was, so asking for "either
    one" would let an administrator approve their own change from there.
    """
    if not policy.guardian_enabled:
        return ()
    if not policy.guards:
        return (SHARED,)
    mine = {g["guardian"] for g in policy.guards if g["guarded"] == uid}
    if mine:
        return tuple(sorted(mine))
    everyone = {g["guardian"] for g in policy.guards}
    return () if uid in everyone else tuple(sorted(everyone))


def _libcrypt() -> ctypes.CDLL:
    # KOSHERD_LIBCRYPT lets sandboxed dev environments (nix/devenv) point at
    # their own libxcrypt; production Fedora resolves libcrypt.so.2 normally.
    name = (
        os.environ.get("KOSHERD_LIBCRYPT")
        or ctypes.util.find_library("crypt")
        or "libcrypt.so.2"
    )
    lib = ctypes.CDLL(name, use_errno=True)
    lib.crypt.restype = ctypes.c_char_p
    lib.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.crypt_gensalt.restype = ctypes.c_char_p
    lib.crypt_gensalt.argtypes = [ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_int]
    return lib


def hash_password(password: str) -> str:
    lib = _libcrypt()
    setting = lib.crypt_gensalt(b"$y$", 0, None, 0)
    if not setting:
        raise GuardianError("libcrypt cannot generate a yescrypt setting")
    h = lib.crypt(password.encode(), setting)
    if not h or h.startswith(b"*"):
        raise GuardianError("password hashing failed")
    return h.decode()


def _check_hash(password: str, stored: str) -> bool:
    h = _libcrypt().crypt(password.encode(), stored.encode())
    return bool(h) and hmac.compare_digest(h.decode(), stored)


class PasswordCheck:
    """Checks a password against a stored hash, and locks for a while after
    too many wrong guesses."""

    state_path: Path

    @property
    def is_set(self) -> bool:
        raise NotImplementedError

    def _stored(self) -> str:
        raise NotImplementedError

    def _nothing_set(self) -> str:
        raise NotImplementedError

    def verify(self, password: str) -> bool:
        """Check the password; raises GuardianLockedOut during a lockout window."""
        if not self.is_set:
            raise GuardianError(self._nothing_set())
        now = time.time()
        state = self._read_state(now)
        if state["locked_until"] > now:
            # Kept as read, so an end brought forward by a clock set back
            # stays brought forward instead of moving with the clock.
            self._write_state(state)
            raise GuardianLockedOut(
                f"too many failed attempts; locked for {int(state['locked_until'] - now)}s"
            )
        ok = _check_hash(password, self._stored())
        if ok:
            self._write_state(_cleared())
        else:
            if not state["failures"]:
                state["first_failure"] = now
            state["failures"] += 1
            if state["failures"] >= MAX_FAILURES:
                state = {**_cleared(), "locked_until": now + LOCKOUT_SECONDS}
            self._write_state(state)
        return ok

    def _read_state(self, now: float) -> dict:
        """The stored count, with whatever a moved clock or a damaged file
        made of it brought back to sane values."""
        try:
            raw = json.loads(self.state_path.read_text())
            state = {
                "failures": max(0, int(raw.get("failures", 0))),
                "first_failure": float(raw.get("first_failure", 0)),
                "locked_until": float(raw.get("locked_until", 0)),
            }
        except (OSError, ValueError, TypeError, AttributeError):
            return _cleared()
        # Never locked for longer than LOCKOUT_SECONDS from now, so a clock
        # set back cannot keep the guardian out for good.
        state["locked_until"] = min(state["locked_until"], now + LOCKOUT_SECONDS)
        # A first failure in the future means the clock went back; its
        # window starts again from now.
        state["first_failure"] = min(state["first_failure"], now)
        if state["failures"] and now - state["first_failure"] > FAILURE_WINDOW_SECONDS:
            state["failures"] = 0
            state["first_failure"] = 0
        return state

    def _write_state(self, state: dict) -> None:
        # A temporary file renamed into place, so a power cut part-way
        # leaves the previous count rather than an empty file read as none.
        self.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(state))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.state_path)


class Guardian(PasswordCheck):
    """The shared guardian password. Paths injectable for tests."""

    def __init__(self, shadow_path: Path = SHADOW_PATH, state_path: Path = STATE_PATH):
        self.shadow_path = shadow_path
        self.state_path = state_path

    @property
    def is_set(self) -> bool:
        return self.shadow_path.exists()

    def _stored(self) -> str:
        return self.shadow_path.read_text().strip()

    def _nothing_set(self) -> str:
        return "no guardian password is set"

    def clear(self) -> None:
        """Forget the password: the guardian was turned off or is now an
        account. Left behind, it was asked for when setting a new one."""
        self.shadow_path.unlink(missing_ok=True)

    def set_password(self, new_password: str, old_password: str | None = None,
                     *, replace: bool = False) -> None:
        """Set the guardian password. Changing one that is in use requires
        the old one; `replace` is for a caller that has checked it is not."""
        if len(new_password) < 6:
            raise GuardianError("guardian password must be at least 6 characters")
        if self.is_set and not replace and not self.verify(old_password or ""):
            raise GuardianError("current guardian password is incorrect")
        self.shadow_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.shadow_path.with_suffix(".tmp")
        tmp.write_text(hash_password(new_password) + "\n")
        os.chmod(tmp, 0o600)
        os.rename(tmp, self.shadow_path)
        self._write_state(_cleared())


class AccountPassword(PasswordCheck):
    """A guardian account's own login password, with a count of wrong guesses
    of its own: guessing at one guardian does not lock out the other.

    Read from /etc/shadow, which the login screen checks too, so there is no
    second copy of the password to fall out of step when it is changed.
    """

    def __init__(self, username: str, uid: int, shadow_path: Path = LOGIN_SHADOW_PATH,
                 state_dir: Path = STATE_PATH.parent):
        self.shadow_path = shadow_path
        self.state_path = state_dir / f"guardian_attempts-{uid}.json"
        self.username = username

    @property
    def is_set(self) -> bool:
        # Empty until the person chooses one at their first sign-in; "!" or
        # "*" is a locked account.
        return self._stored().startswith("$")

    def _stored(self) -> str:
        for line in self.shadow_path.read_text().splitlines():
            name, _, rest = line.partition(":")
            if name == self.username:
                return rest.split(":", 1)[0]
        return ""

    def _nothing_set(self) -> str:
        return (f"{self.username} has no password yet; they choose one the first "
                "time they sign in")


def _cleared() -> dict:
    return {"failures": 0, "first_failure": 0, "locked_until": 0}
