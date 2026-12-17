"""Shared fixtures for kosherd's tests.

The policy schema under test is the one in this tree. kosherd prefers the
schema the OS installed at /usr/share/kosher/policy.schema.json, which on a
POM OS developer machine is the RELEASED schema — so a change that adds a
field passed in CI and failed on the developer's own computer with
"Additional properties are not allowed", until the image caught up (#265).
Every test validates against the bundled copy instead.
"""

import pytest

from kosherd import policy as policy_mod


@pytest.fixture(autouse=True)
def _ipv6_loopback(monkeypatch):
    # The listener list must not depend on whether the test host has IPv6.
    from kosherd import apply as apply_mod
    monkeypatch.setattr(apply_mod, "ipv6_loopback", lambda: True)


@pytest.fixture(autouse=True)
def _bundled_policy_schema(monkeypatch, tmp_path):
    monkeypatch.setattr(policy_mod, "SCHEMA_PATH", tmp_path / "no-installed-schema.json")
    monkeypatch.setattr(policy_mod, "_schema_cache", None)
    yield
    policy_mod._schema_cache = None


@pytest.fixture(autouse=True)
def _no_channel_search_on_this_machine(monkeypatch):
    # Whether the channel-search account exists decides if the proxy must
    # run at all (apply.py), and a POM OS developer machine has the
    # account where CI has none — so "the proxy stops when nobody needs
    # it" passed in CI and failed at home. The tests that describe the
    # account present (test_apply.py, test_service_security.py) set it
    # up themselves and write over this.
    from kosherd import apply as apply_mod
    monkeypatch.setattr(apply_mod, "channel_search_uid", lambda: None)


@pytest.fixture(autouse=True)
def _no_installed_inspection_ca(monkeypatch, tmp_path):
    # mitmca.installed() answers for the Protection page, and it reads
    # the paths a running POM OS really has. The state directory is
    # root-only, so on POM OS the check could not even stat it
    # (PermissionError) where CI reads an absent file and carries on.
    # Every path empty: the same machine as CI. The tests that prepare a
    # CA of their own (test_mitmca.py, test_filter_status.py) write over
    # these.
    from kosherd import mitmca
    for name, path in {
        "MITM_DIR": tmp_path / "mitm",
        "CA_PEM": tmp_path / "mitm" / "mitmproxy-ca-cert.pem",
        "ANCHOR": tmp_path / "anchors" / "kosheros-inspect-ca.crt",
        "SYSTEM_BUNDLE": tmp_path / "tls-ca-bundle.pem",
        "FLATPAK_CA_DIR": tmp_path / "kosher-ca",
        "FLATPAK_BUNDLE": tmp_path / "kosher-ca" / "tls-ca-bundle.pem",
        "FLATPAK_OVERRIDE": tmp_path / "overrides" / "global",
        "FIREFOX_POLICY_DIR": tmp_path / "firefox",
        "FIREFOX_POLICY": tmp_path / "firefox" / "policies.json",
    }.items():
        monkeypatch.setattr(mitmca, name, path)


@pytest.fixture(autouse=True)
def _no_live_syncthing_or_test_machine_state(monkeypatch, tmp_path):
    # apply_policy brings the Syncthing services and the test machines'
    # networks in line with the machine's live state files. On POM OS
    # those are real, and the unit layer then asked the live systemd
    # about the developer's own services. Empty state, and no orphan
    # hunt over the live scopes, is the machine the tests describe;
    # test_syncthing.py and test_test_vms.py bring their own, and
    # test_test_vms.py puts the real hunt back where it is the thing
    # under test.
    from kosherd import syncthing, testvm
    monkeypatch.setattr(syncthing, "RUN_STATE", tmp_path / "syncthing-run.json")
    monkeypatch.setattr(syncthing, "REGISTRY", tmp_path / "syncthing-accounts.json")
    monkeypatch.setattr(testvm, "STATE", tmp_path / "testvm-sessions.json")
    monkeypatch.setattr(testvm, "_orphans", lambda sessions, run=None: [])
