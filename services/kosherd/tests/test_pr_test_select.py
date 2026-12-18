"""What `just pr-test` runs for a change, by the paths it touches (#173)."""

import sys
from repo_paths import REPO_ROOT as ROOT

sys.path.insert(0, str(ROOT / "scripts"))

from pr_test_select import FILTER_SUITES, SUITES, select  # noqa: E402


def test_docs_alone_run_nothing():
    sel = select(["docs/testing.md", "README.md", "services/kosherd/tests/test_nft.py"])
    assert sel.empty
    assert all("nothing to run" in r for r in sel.reasons)


def test_the_issue_closer_runs_on_github_and_nothing_here():
    sel = select([".github/workflows/close-linked-issues.yml", "scripts/close-linked-issues.py"])
    assert sel.empty


def test_a_desktop_app_runs_the_signed_in_session_only():
    sel = select(["apps/look/src/kosherlook/app.py"])
    assert sel.desktop == {"session"} and not sel.suites and not sel.boot


def test_a_check_on_the_signed_in_desktop_runs_the_session():
    sel = select(["scripts/vm-tests/desktop/keyd.sh", "scripts/vm-tests/desktop/keys.py"])
    assert sel.desktop == {"session"} and not sel.suites and not sel.boot


def test_the_filter_runs_the_filtering_suites_and_the_block_page():
    sel = select(["services/kosherd/src/kosherd/nft.py", "services/mitm/kosher_filter.py"])
    assert sel.suites == set(FILTER_SUITES)
    assert sel.desktop == {"filter"} and not sel.boot


def test_what_changes_power_on_to_setup_is_a_fresh_install():
    for path in ("os-image/files/usr/lib/bootupd/grub2-static/configs.d/09_kosheros_theme.cfg",
                 "os-image/files/usr/lib/systemd/system/kosher-firstboot.service",
                 "os-image/files/usr/lib/systemd/system/kosher-nix-store.service",
                 "os-image/files/usr/lib/systemd/system/nix.mount",
                 "apps/setup/src/koshersetup/app.py", "os-image/dev-config.toml"):
        sel = select([path])
        assert sel.boot, path
        assert sel.suites == set(SUITES)


def test_the_containerfile_is_a_fresh_install_only_where_it_touches_booting():
    plain = select(["os-image/Containerfile"], "+RUN dnf install -y htop\n")
    assert not plain.boot and plain.suites == set(SUITES)
    kargs = select(["os-image/Containerfile"], '+    && printf \'kargs = ["quiet"]\'\n')
    assert kargs.boot


def test_a_suite_runs_itself():
    sel = select(["scripts/vm-tests/40-guest.sh"])
    assert sel.suites == {"40-guest"} and not sel.desktop


def test_an_unknown_path_runs_everything_and_flags_override():
    assert select(["something/new.txt"]).suites == set(SUITES)
    assert select(["docs/x.md"], everything=True).suites == set(SUITES)
    full = select(["docs/x.md"], full=True)
    assert full.boot and full.suites == set(SUITES) and full.desktop == {"session", "filter"}


def test_every_suite_in_the_tree_is_one_the_harness_runs():
    """A suite left off the list is skipped without a word."""
    found = {p.stem for p in (ROOT / "scripts/vm-tests").glob("[0-9][0-9]-*.sh")}
    assert found == set(SUITES)


def test_separate_projects_and_unit_tests_do_not_request_an_os_vm():
    paths = ["projects/portal/src/kosherportal/main.py", "apps/setup/tests/test_widgets.py",
             "services/search/tests/test_server.py", "services/kosherd/tests/test_policy.py"]
    for path in paths:
        assert select([path]).empty, path


def test_store_and_search_keep_their_own_vm_suites():
    store = select(["apps/store/src/kosherstore/app.py"])
    assert "30-apps" in store.suites and "session" in store.desktop
    search = select(["services/search/src/kosher_search/server.py"])
    assert search.suites == set(FILTER_SUITES) and search.desktop == {"filter"}
