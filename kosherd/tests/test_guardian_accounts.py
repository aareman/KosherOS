"""Guardian accounts (#80): an administrator whose changes another one
approves with their own login password, one way or each for the other.

The calls go through the daemon's real dispatcher, so what is tested is who
gets past it. The bus, polkit and the account tools are stood in for.
"""

from __future__ import annotations

import json

import pytest

from kosherd import access, guardian
from kosherd import daemon as daemon_mod
from kosherd import policy as policy_mod
from kosherd.daemon import Daemon
from kosherd.guardian import SHARED, AccountPassword, Guardian, approvers
from kosherd.policy import Policy, UserPolicy
from kosherd.session import SessionStore

AVI, DINA, MOSHE, CHILD = 1000, 1001, 1002, 1003
PASSWORDS = {AVI: "avi-login-1", DINA: "dina-login-1", MOSHE: "moshe-login-1"}
NAMES = {AVI: "avi", DINA: "dina", MOSHE: "moshe", CHILD: "yosef"}


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Params:
    def __init__(self, *args):
        self.args = args

    def unpack(self):
        return self.args


class Invocation:
    error = None
    value = None

    def return_value(self, value):
        self.value = value

    def return_dbus_error(self, _name, message):
        self.error = message


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A computer with three administrators and a child, and a `call` that
    makes a D-Bus call as one of them. Passwords are compared in the clear:
    test_guardian.py covers the hashing."""
    monkeypatch.setattr(guardian, "_check_hash", lambda pw, stored: stored == "$" + pw)
    monkeypatch.setattr(guardian, "hash_password", lambda pw: "$" + pw)
    shadow = tmp_path / "shadow"
    shadow.write_text("root:!:1::::::\n" + "".join(
        f"{NAMES[u]}:${PASSWORDS[u]}:1::::::\n" for u in PASSWORDS) + "yosef::0::::::\n")
    monkeypatch.setattr(daemon_mod, "AccountPassword",
                        lambda name, uid: AccountPassword(name, uid, shadow, tmp_path))
    monkeypatch.setattr(policy_mod, "save", lambda *a, **k: None)
    monkeypatch.setattr(daemon_mod.subprocess, "run",
                        lambda *a, **k: type("R", (), {"returncode": 0, "stderr": ""})())
    d = Daemon.__new__(Daemon)
    d.policy = Policy(revision=1, users=[
        UserPolicy(uid=u, username=NAMES[u], mode="filtered", admin=u != CHILD) for u in NAMES])
    d.clock = Clock()
    d.sessions = SessionStore(clock=d.clock)
    d.guardian = Guardian(tmp_path / "guardian.shadow", tmp_path / "attempts.json")
    d.connection = None
    d.created = []
    d.setup_complete = lambda: True
    d._save_and_apply = lambda: None
    d._note_change = lambda *a, **k: None
    d._accounts_create_user = lambda name, full: d.created.append(name) or 1010
    d._accounts_delete_user = lambda uid: d.created.append(-uid)
    d.shadow = shadow

    d.authorize = lambda *_a: None

    def call(uid, method, *args, sender=":1.1"):
        monkeypatch.setattr(daemon_mod.auth, "caller_uid", lambda *_a: uid)
        monkeypatch.setattr(daemon_mod.auth, "require", d.authorize)
        invocation = Invocation()
        d._handle_call(None, sender, "/", "", method, Params(*args), invocation)
        return invocation.error

    d.call = call
    d.mode = lambda uid, mode, pw="": call(uid, "SetFilterMode", CHILD, mode, pw)
    return d


def one_way(d):
    assert d.call(AVI, "SetGuardianAccounts", AVI, DINA, False,
                  json.dumps({DINA: PASSWORDS[DINA]})) is None


def two_way(d):
    assert d.call(AVI, "SetGuardianAccounts", AVI, DINA, True,
                  json.dumps({DINA: PASSWORDS[DINA]})) is None


# -- who approves whom ----------------------------------------------------------------

def test_no_guardian_and_the_shared_password():
    assert approvers(Policy(), AVI) == ()
    assert approvers(Policy(guardian_enabled=True), AVI) == (SHARED,)


def test_one_way_the_guardian_needs_nobody_and_everybody_else_needs_the_guardian():
    p = Policy(guardian_enabled=True, guards=[{"guarded": AVI, "guardian": DINA}])
    assert approvers(p, AVI) == (DINA,)
    assert approvers(p, DINA) == ()
    for other in (MOSHE, CHILD, 0):
        assert approvers(p, other) == (DINA,)


def test_two_way_each_needs_the_other_and_from_anywhere_else_both():
    p = Policy(guardian_enabled=True, guards=[{"guarded": AVI, "guardian": DINA},
                                              {"guarded": DINA, "guardian": AVI}])
    assert approvers(p, AVI) == (DINA,)
    assert approvers(p, DINA) == (AVI,)
    # On a child's account polkit took SOME administrator's password, and
    # does not say whose. "Either one" would let one person approve twice.
    for other in (MOSHE, CHILD, 0):
        assert approvers(p, other) == (AVI, DINA)


def test_the_arrangement_survives_the_policy_file():
    p = Policy(guardian_enabled=True, guards=[{"guarded": AVI, "guardian": DINA}])
    again = Policy.from_dict(p.to_dict())
    assert again.guards == p.guards and again.guardian_mode == "account"
    # A file from before guardian accounts means the shared password.
    doc = {**Policy().to_dict(), "guardian": {"enabled": True}}
    assert Policy.from_dict(doc).guardian_mode == "password"


# -- one-way --------------------------------------------------------------------------

def test_one_way_the_guarded_administrator_needs_the_guardians_login(home):
    one_way(home)
    assert "approval of dina" in home.mode(AVI, "dnsfilter")
    assert "not dina's password" in home.mode(AVI, "dnsfilter", PASSWORDS[AVI])
    assert home.mode(AVI, "dnsfilter", PASSWORDS[DINA]) is None
    assert home.policy.user(CHILD).mode == "dnsfilter"


def test_one_way_the_guardian_changes_things_alone(home):
    one_way(home)
    assert home.mode(DINA, "dnsfilter") is None


def test_an_approval_lasts_a_quarter_of_an_hour_from_the_last_change(home):
    one_way(home)
    assert home.call(AVI, "VerifyGuardian", PASSWORDS[DINA]) is None
    home.clock.t += 14 * 60
    assert home.mode(AVI, "dnsfilter") is None       # slides
    home.clock.t += 14 * 60
    assert home.mode(AVI, "whitelist") is None
    home.clock.t += 16 * 60
    assert home.mode(AVI, "dnsfilter") is not None


def test_reading_does_not_keep_an_approval_alive(home):
    # POM OS Admin reads the activity feed every minute it is open.
    one_way(home)
    home.call(AVI, "VerifyGuardian", PASSWORDS[DINA])
    for _ in range(16):
        home.clock.t += 60
        home.call(AVI, "IsEnabled")
    assert home.mode(AVI, "dnsfilter") is not None


# -- getting around it ----------------------------------------------------------------

@pytest.mark.parametrize("method, args", [
    ("CreateUser", ("other", "Other", "unfiltered")),
    ("AdoptUser", ("other", "unfiltered")),
    ("RemoveUser", (CHILD,)),
    ("ResetPassword", (CHILD,)),
    ("SetUserAdmin", (CHILD, True, "")),
    ("SetCaptiveMode", (AVI, 10)),
    ("SetGuardianAccounts", (DINA, AVI, False, json.dumps({DINA: "x"}))),
    ("SetGuardianPassword", ("", "my-own-password")),
    ("DisableGuardian", ("",)),
])
def test_a_guarded_administrator_cannot_go_round_the_guardian(home, method, args):
    one_way(home)
    before = home.policy.to_dict()
    assert "approval of dina" in home.call(AVI, method, *args)
    assert home.policy.to_dict() == before and home.created == []


def test_two_way_one_administrator_cannot_approve_for_both_from_another_account(home):
    two_way(home)
    assert home.call(CHILD, "VerifyGuardianAccount", AVI, PASSWORDS[AVI]) is None
    assert "approval of dina" in home.mode(CHILD, "dnsfilter")
    assert home.call(CHILD, "VerifyGuardianAccount", DINA, PASSWORDS[DINA]) is None
    assert home.mode(CHILD, "dnsfilter") is None


def test_two_way_nobody_approves_their_own_change(home):
    two_way(home)
    assert "does not approve" in home.call(AVI, "VerifyGuardianAccount", AVI, PASSWORDS[AVI])
    assert home.mode(AVI, "dnsfilter", PASSWORDS[AVI]) is not None
    assert home.mode(DINA, "dnsfilter", PASSWORDS[AVI]) is None


def test_an_approval_for_one_change_does_not_switch_the_guardian_off(home):
    one_way(home)
    assert home.mode(AVI, "dnsfilter", PASSWORDS[DINA]) is None
    home.clock.t += 120
    assert home.mode(AVI, "whitelist") is None, "still inside the window"
    # Straight after, so it is the kind of approval that counts, not the time.
    assert "approval of dina" in home.call(AVI, "DisableGuardian", "")
    assert "approval of dina" in home.call(AVI, "SetGuardianPassword", "", "my-own-pw")
    assert home.call(AVI, "DisableGuardian", PASSWORDS[DINA]) is None
    assert home.policy.guardian_mode == "none" and home.policy.guards == []


def test_wrong_guesses_lock_that_guardian_out(home):
    one_way(home)
    for _ in range(guardian.MAX_FAILURES):
        home.mode(AVI, "dnsfilter", "wrong-guess")
    assert "too many failed attempts" in home.mode(AVI, "dnsfilter", PASSWORDS[DINA])


def test_asking_without_a_password_is_not_a_wrong_guess(home):
    one_way(home)
    for _ in range(guardian.MAX_FAILURES + 1):
        home.mode(AVI, "dnsfilter")
    assert home.mode(AVI, "dnsfilter", PASSWORDS[DINA]) is None


# -- setting it up ---------------------------------------------------------------------

def test_the_other_administrator_has_to_agree(home):
    for passwords in ({}, {DINA: "wrong"}, {AVI: PASSWORDS[AVI]}):
        error = home.call(AVI, "SetGuardianAccounts", DINA, AVI, False, json.dumps(passwords))
        assert "not dina's password" in error
    assert home.policy.guardian_mode == "none"


def test_a_guardian_needs_a_password_to_approve_with(home):
    # A new account has none until its first sign-in; as a guardian it could
    # approve nothing, and nobody could undo that.
    home.policy.user(CHILD).admin = True
    error = home.call(AVI, "SetGuardianAccounts", AVI, CHILD, False, json.dumps({CHILD: ""}))
    assert "has not chosen a password yet" in error
    assert not home._account_password(CHILD).is_set


def test_only_two_different_administrators(home):
    assert "own guardian" in home.call(AVI, "SetGuardianAccounts", AVI, AVI, False, "{}")
    assert "not an administrator" in home.call(
        AVI, "SetGuardianAccounts", AVI, CHILD, False, json.dumps({CHILD: "x"}))


def test_changing_the_guardian_forgets_what_was_approved_before(home):
    home.call(AVI, "SetGuardianPassword", "", "shared-pw")
    assert home.call(AVI, "VerifyGuardian", "shared-pw") is None
    assert home.call(AVI, "SetGuardianAccounts", AVI, DINA, False,
                     json.dumps({DINA: PASSWORDS[DINA]})) is None
    assert home.mode(AVI, "dnsfilter") is not None
    assert not home.guardian.is_set, "the shared password is gone with its mode"


def test_a_password_can_be_set_again_after_the_guardian_was_turned_off(home):
    # The old hash stayed behind, and the new password was refused for want
    # of an old one nobody was asked for.
    assert home.call(AVI, "SetGuardianPassword", "", "first-pw") is None
    assert home.call(AVI, "DisableGuardian", "first-pw") is None
    assert home.call(AVI, "SetGuardianPassword", "", "second-pw") is None
    assert "needs the guardian password" in home.call(AVI, "SetGuardianPassword", "", "third-pw")
    assert "incorrect" in home.call(AVI, "SetGuardianPassword", "first-pw", "third-pw")
    assert home.call(AVI, "SetGuardianPassword", "second-pw", "third-pw") is None


def test_a_guardian_who_approved_the_change_is_not_asked_to_agree_to_it_as_well(home):
    one_way(home)
    assert home.call(AVI, "VerifyGuardian", PASSWORDS[DINA]) is None
    assert home.call(AVI, "SetGuardianAccounts", AVI, DINA, True, "{}") is None
    assert home.policy.guardian_mode == "account" and len(home.policy.guards) == 2


def test_the_guardian_can_go_over_to_a_shared_password(home):
    one_way(home)
    assert home.call(DINA, "SetGuardianPassword", "", "shared-pw") is None
    assert home.policy.guardian_mode == "password" and home.policy.guards == []


# -- the accounts in it ------------------------------------------------------------------

@pytest.mark.parametrize("uid", [AVI, DINA])
@pytest.mark.parametrize("method, args", [("RemoveUser", ()), ("SetUserAdmin", (False, ""))])
def test_accounts_in_the_arrangement_stay_until_it_is_ended(home, uid, method, args):
    one_way(home)
    assert "Change or turn off the guardian first" in home.call(DINA, method, uid, *args)
    assert home.call(DINA, "DisableGuardian", "") is None
    assert home.call(DINA, method, uid, *args) is None


def test_an_administrator_outside_it_can_be_removed(home):
    one_way(home)
    assert home.call(DINA, "RemoveUser", MOSHE) is None


# -- what the apps ask ---------------------------------------------------------------------

def test_the_apps_are_told_whose_password_to_ask_for(home):
    two_way(home)

    def needed(uid, sender=":1.1"):
        with home.sessions.caller(sender):
            return json.loads(home.impl_GuardianNeeded(_uid=uid).unpack()[0])

    assert needed(AVI)["mode"] == "account" and needed(AVI)["minutes"] == 15
    assert needed(AVI)["approvers"] == [{"uid": DINA, "username": "dina"}]
    assert [a["username"] for a in needed(CHILD)["approvers"]] == ["avi", "dina"]
    home.call(AVI, "VerifyGuardian", PASSWORDS[DINA])
    assert needed(AVI)["approvers"] == []
    assert needed(AVI, ":1.2")["approvers"] == [{"uid": DINA, "username": "dina"}]
    assert needed(AVI)["everyone"] == [{"uid": DINA, "username": "dina"}]


# -- setup ----------------------------------------------------------------------------------

@pytest.fixture
def setup(home, tmp_path, monkeypatch):
    from kosherd import disksecurity

    monkeypatch.setattr(disksecurity, "require_ready", lambda: None)
    monkeypatch.setattr(daemon_mod, "SETUP_STAMP", tmp_path / "setup-done")
    home.setup_complete = lambda: (tmp_path / "setup-done").exists()
    home.policy.users = [home.policy.user(AVI)]
    home.grub = []
    home._set_grub_password = home.grub.append
    return home


@pytest.mark.parametrize("two", [False, True])
def test_setup_creates_the_guardian_as_an_administrator(setup, two):
    assert setup.call(AVI, "FinishSetupWithGuardianAccount", "newdina", "Dina", "dina-pw-1",
                      two, "boot-pw") is None
    new = setup.policy.user(1010)
    assert new.admin and new.mode == "filtered"
    assert {"guarded": AVI, "guardian": 1010} in setup.policy.guards
    assert len(setup.policy.guards) == (2 if two else 1)
    assert setup.grub == ["boot-pw"] and setup.setup_complete()


def test_setup_leaves_no_guardian_behind_when_a_step_fails(setup):
    def fail(_password):
        raise policy_mod.PolicyError("no boot partition")

    setup._set_grub_password = fail
    assert "no boot" in setup.call(AVI, "FinishSetupWithGuardianAccount", "newdina", "Dina",
                                   "dina-pw-1", True, "boot-pw")
    assert setup.created == [] and setup.policy.guardian_mode == "none"
    assert not setup.setup_complete()


def test_setup_removes_an_account_it_could_not_finish(setup, monkeypatch):
    monkeypatch.setattr(daemon_mod.subprocess, "run",
                        lambda *a, **k: type("R", (), {"returncode": 1, "stderr": "no"})())
    assert "could not set password" in setup.call(
        AVI, "FinishSetupWithGuardianAccount", "newdina", "Dina", "dina-pw-1", True, "")
    assert setup.created == ["newdina", -1010]
    assert [u.uid for u in setup.policy.users] == [AVI]


def test_the_guardian_cannot_be_the_first_administrator(setup):
    assert "account of their own" in setup.call(
        AVI, "FinishSetupWithGuardianAccount", "avi", "Avi", "dina-pw-1", True, "")


def test_every_call_that_takes_the_guardian_first_is_also_gated_and_on_the_bus():
    assert access.GUARDIAN_FIRST <= access.GUARDIAN_GATED
    for method in access.GUARDIAN_FIRST | {"GuardianNeeded", "VerifyGuardianAccount",
                                           "FinishSetupWithGuardianAccount"}:
        assert f'<method name="{method}"' in daemon_mod.INTROSPECTION_XML
        assert hasattr(Daemon, f"impl_{method}")


def test_another_connection_cannot_spend_the_same_users_approval(home):
    one_way(home)
    assert home.call(AVI, "Unlock") is None
    assert home.call(AVI, "VerifyGuardian", PASSWORDS[DINA]) is None
    checks = []
    home.authorize = lambda _conn, sender, action, *args: checks.append((sender, action))
    error = home.call(AVI, "SetFilterMode", CHILD, "dnsfilter", "", sender=":1.2")
    assert "approval of dina" in error
    assert (":1.2", access.ACTIONS["SetFilterMode"]) in checks
    assert home.mode(AVI, "dnsfilter") is None
    assert home.mode(AVI, "filtered") is None
    assert checks.count((":1.1", daemon_mod.auth.CONFIRM_PROTECTED)) == 2


def test_cancelling_the_system_prompt_stops_an_unlocked_admin_even_without_guardian(home):
    assert home.call(AVI, "Unlock") is None

    def cancel(_conn, _sender, action, operation):
        assert action == daemon_mod.auth.CONFIRM_PROTECTED
        assert operation == "SetFilterMode"
        raise daemon_mod.auth.NotAuthorized("cancelled")

    home.authorize = cancel
    assert home.mode(AVI, "dnsfilter") == "cancelled"
    assert home.policy.user(CHILD).mode == "filtered"
    assert home.call(AVI, "Status") is None


def test_two_real_bus_clients_share_a_uid_but_no_approval(home, monkeypatch):
    import shutil
    import time

    from gi.repository import Gio, GLib

    if not shutil.which("dbus-daemon"):
        pytest.skip("needs dbus-daemon for a private bus")
    monkeypatch.setattr(daemon_mod.auth, "require", lambda *_: None)
    home.policy.guardian_enabled = True
    monkeypatch.setattr(home.guardian, "verify", lambda password: password == "example")
    bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
    bus.up()
    connections = []
    try:
        for _ in range(3):
            connections.append(Gio.DBusConnection.new_for_address_sync(
                bus.get_bus_address(), Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None))
        server, app, cli = connections
        node = Gio.DBusNodeInfo.new_for_xml(daemon_mod.INTROSPECTION_XML)
        iface = "org.kosherlinux.Daemon1.Session"
        server.register_object(daemon_mod.OBJECT_PATH, node.lookup_interface(iface),
                               home._handle_call, None, None)

        def call(client, method, params=None):
            results = []
            client.call(server.get_unique_name(), daemon_mod.OBJECT_PATH, iface, method, params,
                        None, Gio.DBusCallFlags.NONE, 2000, None, lambda c, r: results.append(r))
            end = time.monotonic() + 5
            while not results and time.monotonic() < end:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.005)
            assert results, method
            return client.call_finish(results[0]).unpack()

        call(app, "Unlock")
        call(app, "VerifyGuardian", GLib.Variant("(s)", ("example",)))
        assert call(app, "Status")[::2] == (True, True)
        assert call(cli, "Status")[::2] == (False, False)
        call(cli, "Unlock")
        assert call(cli, "Status")[::2] == (True, False)
        assert call(app, "Status")[::2] == (True, True)
    finally:
        for connection in connections:
            connection.close_sync(None)
        bus.down()
