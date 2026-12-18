"""The approved-app allowlist: catalog, install ledger, remote filter.

The catalog IS the security boundary for app installs, so these cover the
mutations and the rendered filter rather than just the happy path.
"""

import json

import pytest

from kosherd import apps
from kosherd.apps import AppError
from repo_paths import REPO_ROOT


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """Point the module at a temporary catalog, with no remote to apply to."""
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"apps": [
        {"ref": "org.mozilla.firefox", "name": "Firefox", "summary": "Web browser"},
    ]}))
    monkeypatch.setattr(apps, "CATALOG_PATH", path)
    monkeypatch.setattr(apps, "FILTER_PATH", tmp_path / "flathub.filter")
    monkeypatch.setattr(apps, "LEDGER_PATH", tmp_path / "installs.json")
    # write_remote_filter() also pushes the filter to flatpak; skip that half.
    monkeypatch.setattr(apps, "write_remote_filter", lambda: None)
    return path


# -- catalog -----------------------------------------------------------------

def test_load_and_allowed_refs(catalog):
    assert apps.allowed_refs() == {"org.mozilla.firefox"}


def test_missing_catalog_is_empty_not_an_error(catalog, tmp_path, monkeypatch):
    monkeypatch.setattr(apps, "CATALOG_PATH", tmp_path / "absent.json")
    assert apps.load_catalog() == {"apps": []}
    assert apps.allowed_refs() == set()


def test_corrupt_catalog_is_reported_clearly(catalog):
    catalog.write_text("{not json")
    with pytest.raises(AppError, match="not valid JSON"):
        apps.load_catalog()


def test_approve_adds_and_sorts(catalog):
    apps.approve("org.gimp.GIMP", "GIMP", "Image editing")
    names = [a["name"] for a in apps.load_catalog()["apps"]]
    assert names == ["Firefox", "GIMP"]
    entry = next(a for a in apps.load_catalog()["apps"] if a["ref"] == "org.gimp.GIMP")
    assert entry["summary"] == "Image editing"


def test_approve_falls_back_to_the_ref_as_a_name(catalog):
    apps.approve("org.x.Thing")
    entry = next(a for a in apps.load_catalog()["apps"] if a["ref"] == "org.x.Thing")
    assert entry["name"] == "org.x.Thing"
    assert "summary" not in entry


def test_approving_twice_is_refused(catalog):
    with pytest.raises(AppError, match="already approved"):
        apps.approve("org.mozilla.firefox", "Firefox")


def test_unapprove_removes(catalog):
    apps.unapprove("org.mozilla.firefox")
    assert apps.allowed_refs() == set()


def test_unapproving_something_unapproved_is_refused(catalog):
    with pytest.raises(AppError, match="not on the approved list"):
        apps.unapprove("org.videolan.VLC")


def test_catalog_writes_are_atomic(catalog, tmp_path):
    apps.approve("org.gimp.GIMP", "GIMP")
    # No partial temp file left behind for the daemon to read on restart.
    assert not (tmp_path / "catalog.tmp").exists()
    json.loads(catalog.read_text())  # still valid JSON


# -- remote filter -----------------------------------------------------------

def test_filter_allows_by_default_and_denies_only_the_named_apps():
    rendered = apps.render_filter({"org.a.A", "org.b.B"})
    # A filter with any allow line makes deny the default, which would shut
    # the whole store; who may install what is kosherd's decision per
    # account, so the filter must carry no allow line at all.
    assert not any(ln.startswith("allow") for ln in rendered.splitlines())
    deny_lines = [ln for ln in rendered.splitlines() if ln.startswith("deny ")]
    assert deny_lines == ["deny app/org.a.A/*/*", "deny app/org.b.B/*/*"]


def test_filter_denies_the_circumvention_tools_unless_approved(catalog):
    from kosherd import appaccess

    assert apps.denied_refs(set()) == set(appaccess.CIRCUMVENTION)
    one = sorted(appaccess.CIRCUMVENTION)[0]
    assert one not in apps.denied_refs({one})


def test_an_empty_deny_list_is_a_filter_with_only_comments():
    lines = [ln for ln in apps.render_filter(set()).splitlines() if ln.strip()]
    assert lines and all(ln.startswith("#") for ln in lines)


# -- install ledger ----------------------------------------------------------

def test_ledger_records_who_installed_what(catalog):
    apps.record_install("org.gimp.GIMP", 1001, "kid1")
    ledger = json.loads(apps.LEDGER_PATH.read_text())
    assert ledger["org.gimp.GIMP"] == {"uid": 1001, "username": "kid1"}


def test_ledger_forgets_on_removal(catalog):
    apps.record_install("org.gimp.GIMP", 1001, "kid1")
    apps.forget_install("org.gimp.GIMP")
    assert json.loads(apps.LEDGER_PATH.read_text()) == {}


def test_forgetting_an_unknown_app_is_harmless(catalog):
    apps.forget_install("org.never.Installed")  # must not raise


def test_reinstall_overwrites_the_previous_installer(catalog):
    apps.record_install("org.gimp.GIMP", 1001, "kid1")
    apps.record_install("org.gimp.GIMP", 1000, "abba")
    ledger = json.loads(apps.LEDGER_PATH.read_text())
    assert ledger["org.gimp.GIMP"]["username"] == "abba"


def test_missing_or_corrupt_ledger_reads_as_empty(catalog):
    assert apps._load_ledger() == {}
    apps.LEDGER_PATH.write_text("{broken")
    assert apps._load_ledger() == {}


# -- the shipped catalog -----------------------------------------------------

def test_shipped_catalog_entries_are_well_formed():
    from pathlib import Path

    path = (REPO_ROOT / "os-image" / "files" / "etc" / "kosher"
            / "catalog.json")
    entries = json.loads(path.read_text())["apps"]
    refs = [a["ref"] for a in entries]
    assert refs and len(refs) == len(set(refs)), "duplicate refs in the catalog"
    for entry in entries:
        assert entry.get("name"), f"{entry['ref']} has no display name"
        # flatpak application ids are reverse-DNS, and a nixpkgs entry names
        # its package; a typo here ships an app nobody can install
        # (kosherctl check-catalog verifies against the real sources, which
        # needs a network and so is not a unit test).
        if entry["ref"].startswith("nixpkgs#"):
            assert entry["ref"][len("nixpkgs#"):], f"{entry['ref']} names no package"
            continue
        if entry["ref"].startswith("upstream#"):
            from kosherd import upstreamapps
            upstreamapps.package(entry["ref"])  # one POM OS knows how to fetch
            continue
        assert entry["ref"].count(".") >= 2, f"{entry['ref']} is not an app id"


# -- leftover runtimes (#115) -------------------------------------------------

def test_leftover_runtimes_are_listed_with_what_they_take():
    from kosherd import apps

    class Ref:
        def __init__(self, ref, name, size):
            self._ref, self._name, self._size = ref, name, size

        def format_ref(self):
            return self._ref

        def get_name(self):
            return self._name

        def get_installed_size(self):
            return self._size

    class Installation:
        def list_unused_refs(self, arch, cancellable):
            assert arch is None and cancellable is None
            return [Ref("runtime/org.gnome.Platform/x86_64/45", "org.gnome.Platform", 7)]

    assert apps.unused_refs(Installation()) == [
        {"ref": "runtime/org.gnome.Platform/x86_64/45", "name": "org.gnome.Platform", "size": 7}]
    # The ref the daemon reports the cleanup under is the one the client watches.
    from kosherd import client
    assert client.CLEANUP_REF == apps.CLEANUP_REF
