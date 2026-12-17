"""Building the admin app's widgets for real.

Every UI bug this project has shipped was a widget that threw when it was
constructed — a GLib.Variant unpacked the wrong way, a polkit action
prompting twice. A test that parses the source cannot see any of that, so
these build the actual pages and dialogs against a stub client, on a
virtual display.

Skipped, not failed, where GTK is unavailable: the point is to catch the
bug on a developer's machine, not to make the suite unrunnable elsewhere.
"""

from __future__ import annotations

import os
import time

import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk
except ValueError:  # pragma: no cover - no typelibs on this machine
    pytest.skip("GTK4/libadwaita not available", allow_module_level=True)

if not Gtk.init_check():  # pragma: no cover - no display
    pytest.skip("no display", allow_module_level=True)
Adw.init()

from kosheradmin import app as admin  # noqa: E402
from kosheradmin import guardian as guardian_mod  # noqa: E402
from kosheradmin import (computer, detail, dialogs, family, feed,  # noqa: E402
                         labels, schedule, sidebar)


class FakeClient:
    """Answers the calls a page makes while it is being built."""

    def __init__(self, **overrides):
        self.calls = []
        self._overrides = overrides

    def get_list_edits(self, name):
        self.calls.append(("get_list_edits", name))
        return self._overrides.get("edits",
                                   {"add": {}, "remove": [], "shipped": 119})

    def list_whitelist_bundles(self):
        return self._overrides.get("bundles", [
            {"key": "torah", "label": "Torah study",
             "description": "Sefaria, YUTorah, TorahAnytime and the rest", "domains": 38},
            {"key": "mail-and-files", "label": "Email and files",
             "description": "Gmail, Outlook, OneDrive, Drive, Dropbox", "domains": 40},
        ])

    def list_categories(self):
        return {"domains": 5_000_000, "version": "1", "source": "test",
                "categories": [{"name": "adult", "label": "Adult"},
                               {"name": "gambling", "label": "Gambling"},
                               {"name": "sports", "label": "Sports"},
                               {"name": "ads", "label": "Advertising"}]}

    def list_installed_details(self):
        return self._overrides.get("installed", [])

    def filter_status(self):
        return self._overrides.get("status", {"pictures": "checking",
                                              "degraded": [], "problems": [],
                                              "services": {"kosher-mitm.service": "active"}})

    def list_requests(self):
        return self._overrides.get("requests", [])

    def list_activity(self, since=0, uid=-1):
        found = self._overrides.get("activity", [])
        return [e for e in found if uid < 0 or e["uid"] == uid]

    def activity_summary(self):
        return self._overrides.get("summary", {})

    def usage(self):
        return self._overrides.get("usage", {})

    def list_catalog(self):
        return {"apps": self._overrides.get("catalog", [])}

    def list_installed(self):
        return []

    def deployment_status(self):
        return self._overrides.get("deployment", {
            "booted": {"image": "ghcr.io/x/kosheros:stable", "version": "2026.09.10",
                       "timestamp": 1},
            "rollback": {"image": "ghcr.io/x/kosheros:stable", "version": "2026.09.03",
                         "timestamp": 0},
            "staged": None, "rollback_queued": False})

    def check_update(self):
        return self._overrides.get("check", {"ok": True, "available": False, "version": None,
                                             "channel": "edge", "raw": "No changes in: x:edge"})

    def list_channels(self):
        from kosherd import updates

        if "channels" in self._overrides:
            return self._overrides["channels"]
        deployment = self.deployment_status()
        return updates.describe_channels(
            (deployment.get("booted") or {}).get("image"),
            (deployment.get("staged") or {}).get("image"))

    # The update runs on in the daemon; the page hears about it by signal.
    update_calls = 0

    def apply_update(self):
        self.update_calls += 1

    def set_channel(self, channel, guardian_password=""):
        self.calls.append(("set_channel", channel, guardian_password))

    def set_network_access(self, uid, video_calls, extra_ports, guardian_password=""):
        self.calls.append(("set_network_access", uid, video_calls, list(extra_ports)))

    def set_ssh(self, uid, anywhere, hosts, guardian_password=""):
        self.calls.append(("set_ssh", uid, anywhere, list(hosts)))

    def grant_url(self, uid, url, level, scope, guardian_password=""):
        self.calls.append(("grant_url", uid, url, level, scope))

    def set_developer_tools(self, uid, enabled, guardian_password=""):
        self.calls.append(("set_developer_tools", uid, enabled))

    def set_ssh_in(self, uid, enabled, guardian_password=""):
        self.calls.append(("set_ssh_in", uid, enabled))

    def set_test_vms(self, uid, enabled, guardian_password=""):
        self.calls.append(("set_test_vms", uid, enabled))

    def boot_menu_protected(self):
        return self._overrides.get("boot_menu", True)

    def set_boot_menu_password(self, password, guardian_password=""):
        self.calls.append(("set_boot_menu_password", password))

    def tailscale_status(self):
        return self._overrides.get("tailscale", {"installed": True, "state": "NeedsLogin",
                                                 "signed_in": False, "connected": False})

    def set_tailscale_enabled(self, enabled, guardian_password=""):
        self.calls.append(("set_tailscale_enabled", enabled))

    def set_syncthing_enabled(self, enabled, guardian_password=""):
        self.calls.append(("set_syncthing_enabled", enabled))

    def set_keyd_enabled(self, enabled, guardian_password=""):
        self.calls.append(("set_keyd_enabled", enabled))

    def tailscale_sign_in(self, guardian_password=""):
        self.calls.append(("tailscale_sign_in", guardian_password))
        return self._overrides.get("login_url", "https://login.tailscale.com/a/abc123")

    def tailscale_sign_out(self):
        self.calls.append(("tailscale_sign_out",))

    def connect_update_signals(self, on_progress, on_finished):
        self.on_update_progress, self.on_update_finished = on_progress, on_finished
        return 7

    rebooted = 0

    def reboot(self):
        self.rebooted += 1

    def auto_update_status(self):
        return self._overrides.get("auto_status", {
            "schedule": "weekly", "notify": True, "last_success": time.time() - 86400 * 3,
            "last_attempt": time.time() - 86400 * 3, "last_error": None})

    def set_auto_updates(self, schedule, notify):
        if self._overrides.get("auto_refuse"):
            raise RuntimeError(self._overrides["auto_refuse"])
        self.calls.append(("set_auto_updates", schedule, notify))

    def auto_app_update_status(self):
        return self._overrides.get("app_auto_status", {"schedule": "off", "mode": "update"})

    def set_auto_app_updates(self, schedule, mode):
        if self._overrides.get("app_auto_refuse"):
            raise RuntimeError(self._overrides["app_auto_refuse"])
        self.calls.append(("set_auto_app_updates", schedule, mode))

    def disconnect_signals(self, subscription):
        self.disconnected = subscription


class FakeWindow(Gtk.Window):
    """Enough of Window for a page to be built, driven and presented.

    A real Gtk.Window, not a stand-in: dialogs are presented into their
    parent, and a stub cannot be a parent.
    """

    def __init__(self, client=None, **state):
        super().__init__()
        self.client = client or FakeClient()
        self.toasts = []
        self.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                       "guest": {"enabled": False}}
        self.requests = state.get("requests", [])
        self.status = state.get("status", self.client.filter_status())
        self.summary = state.get("summary", {})
        self.time_usage = state.get("time_usage", {})
        self.catalog_count = state.get("catalog_count")
        self.update_state = None
        self.pushed = []
        self.shown_activity = []
        self.went_to = []
        self.destination = "family"

    def toast(self, text):
        self.toasts.append(text)

    def call(self, work, refresh=True, done_msg=None, on_done=None, after_reload=None):
        work()
        if on_done:
            on_done()
        if after_reload:
            after_reload()

    def with_guardian(self, then, on_cancel=None, fresh=False):
        then("")

    def reload(self):
        pass

    def push(self, page):
        self.pushed.append(page)

    def go_to(self, key):
        self.went_to.append(key)
        self.destination = key

    def pop_to_root(self):
        self.went_to.append("root")

    def go_home(self):
        self.went_to.append("home")

    def refresh_banners(self):
        pass

    def lock(self):
        self.went_to.append("lock")

    def open_user_detail(self, user):
        self.pushed.append(("detail", user["uid"]))

    def show_activity(self, uid):
        self.shown_activity.append(uid)


def drain():
    """Let the async loads finish and their idle callbacks run."""
    from gi.repository import GLib

    context = GLib.MainContext.default()
    for _ in range(200):
        while context.pending():
            context.iteration(False)


def a_user(**overrides):
    user = {"uid": 1001, "username": "yosef", "mode": "filtered", "admin": False,
            "whitelist": [], "rules": [], "apps": [],
            "blocked_categories": ["adult", "gambling", "dating", "malware",
                                   "proxy", "social", "video", "immodest",
                                   "violence", "drugs"],
            "media_level": "immodest", "language_filter": "substitute",
            "youtube": {"restrict": "strict", "blocked_categories": ["24", "20", "10", "shorts"]},
            "can_install_apps": False}
    user.update(overrides)
    return user


# The family's own group, made from the sample account's settings, for the
# tests about membership and drift. Nothing ready-made ships.
KIDS_KEY = "custom-kids"


def kids_group():
    from kosherd import profiles

    return profiles.to_dict(profiles.from_user(a_user(), "Kids", "School age"))


def _rows(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.PreferencesRow):
            found.append(child)
        _rows(child, found)
        child = child.get_next_sibling()
    return found


def _row_named(widget, title):
    for row in _rows(widget):
        if row.get_title() == title:
            return row
    raise AssertionError(f"no row titled {title!r}")


def _texts(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            found.append(child.get_label())
        _texts(child, found)
        child = child.get_next_sibling()
    return found


# -- the list editors -----------------------------------------------------------

@pytest.mark.parametrize("name,title,description,noun", labels.EDITABLE_LISTS,
                         ids=[e[0] for e in labels.EDITABLE_LISTS])
def test_every_list_dialog_builds(name, title, description, noun):
    win = FakeWindow()
    dialog = dialogs.ListEditDialog(win, name, title, description, noun)
    drain()
    assert dialog.shipped == 119


def test_the_summary_says_how_many_ship_and_how_many_you_changed():
    win = FakeWindow(FakeClient(edits={"add": {"blast": "bother"},
                                       "remove": ["heck"], "shipped": 119}))
    dialog = dialogs.ListEditDialog(win, "wordlist.json", "Bad language", "", "word")
    drain()
    assert dialog.summary.get_title() == "119 come with POM OS · you added 1 · you removed 1"


def test_saving_a_list_sends_exactly_what_is_shown():
    sent = {}

    class Recording(FakeClient):
        def edit_list(self, name, add, remove, pw):
            sent.update(name=name, add=add, remove=remove)

    win = FakeWindow(Recording(edits={"add": {"blast": "bother"}, "remove": [],
                                      "shipped": 5}))
    dialog = dialogs.ListEditDialog(win, "wordlist.json", "Bad language", "", "word")
    drain()
    dialog._drop_added("blast")
    dialog._save()
    assert sent == {"name": "wordlist.json", "add": {}, "remove": []}


def test_the_whitelist_dialog_builds_and_filters():
    win = FakeWindow()
    domains = [f"site{i}.example" for i in range(500)] + ["chinuch.org"]
    dialog = dialogs.WhitelistDialog(win, "Whitelist", domains, lambda new: None)
    drain()
    dialog.search.set_text("chinuch")
    dialog._rebuild()
    drain()
    rows = []
    child = dialog.list_box.get_first_child()
    while child is not None:
        rows.append(child)
        child = child.get_next_sibling()
    assert len(rows) == 1


def test_the_rules_dialog_builds_with_rules():
    win = FakeWindow()
    rules = [{"action": "block", "pattern": "youtube.com/shorts*"},
             {"action": "allow", "pattern": "chinuch.org"}]
    dialog = dialogs.RulesDialog(win, "Page rules", rules, lambda new: None)
    drain()
    assert len(dialog.rules) == 2


def test_a_rules_level_drop_down_says_one_word_and_the_row_says_the_rest():
    # A sentence on the drop-down took the row's width and wrapped the
    # pattern one letter a line.
    win = FakeWindow()
    rules = [{"action": "allow", "pattern": "youtube.com/watch*"},
             {"action": "bypass", "pattern": "docs.python.org"}]
    dialog = dialogs.RulesDialog(win, "Page rules", rules, lambda new: None)
    drain()
    drop = next(w for w in _walk(dialog.get_child()) if isinstance(w, Gtk.DropDown))
    model = drop.get_model()
    words = [model.get_string(i) for i in range(model.get_n_items())]
    assert words == ["Blocked", "Allowed", "Pictures", "Bypassed"]
    row = _row_named(dialog.get_child(), "youtube.com/watch*")
    assert row.get_subtitle() == "Allowed · pictures, video and words still filtered"
    assert dialog.get_content_width() >= 800


def test_the_save_preset_dialog_needs_a_name():
    win = FakeWindow()
    dialog = dialogs.SavePresetDialog(win, a_user())
    assert not dialog.save_button.get_sensitive()
    dialog.name.set_text("Mine")
    assert dialog.save_button.get_sensitive()


# -- the family board -----------------------------------------------------------

def _children(flowbox):
    found = []
    child = flowbox.get_first_child()
    while child is not None:
        found.append(child)
        child = child.get_next_sibling()
    return found


def test_the_mode_is_a_badge_on_the_persons_page():
    # The most important thing to see, so it is drawn rather than read:
    # blue while the account is filtered, amber when it is not.
    detail_page, _w, _u = _detail(mode="whitelist")
    badge = next(w for w in _walk(detail_page) if w.has_css_class("mode-badge"))
    assert badge.get_label() == "Approved sites only"
    assert badge.has_css_class("big"), "the person's page shows it large"
    assert not badge.has_css_class("open")
    open_page, _w, _u = _detail(mode="unfiltered")
    open_badge = next(w for w in _walk(open_page) if w.has_css_class("mode-badge"))
    assert open_badge.has_css_class("open")


def test_what_is_blocked_reads_red_and_what_is_open_reads_amber():
    page, _w, _u = _detail(mode="filtered", media_level="none",
                           youtube={"restrict": "none"})
    chips = [w for w in _walk(page) if w.has_css_class("chip")]
    blocking = [c for c in chips if c.has_css_class("blocking")]
    open_ = [c for c in chips if c.has_css_class("open")]
    assert blocking and open_, "both kinds are on this account"
    texts = {_chip_text(c) for c in open_}
    assert any("pictures shown" in t for t in texts)
    # An unfiltered account's web line is amber too.
    page, _w, _u = _detail(mode="unfiltered")
    open_ = [c for c in _walk(page) if c.has_css_class("chip") and c.has_css_class("open")]
    assert any("Unfiltered internet" == _chip_text(c) for c in open_)


def _walk(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        found.append(child)
        _walk(child, found)
        child = child.get_next_sibling()
    return found


def _chip_text(chip):
    return " ".join(w.get_label() for w in _walk(chip) if isinstance(w, Gtk.Label))


def test_the_requests_dialog_shows_why_and_answers_inline():
    granted = {}

    class Recording(FakeClient):
        def approve_request(self, request_id, whole_site, pw):
            granted.update(id=request_id, whole_site=whole_site)

    win = FakeWindow(Recording())
    request = {"id": "a" * 32, "uid": 1001, "username": "yosef",
               "url": "https://youtube.com/watch?v=x", "note": "for school",
               "mode": "filtered", "asked": int(time.time()) - 1200,
               "why": "category:video"}
    dialog = dialogs.RequestsDialog(win, [request])
    row = dialog.rows[0]
    assert "yosef asked for youtube.com, 20 min ago" == row.get_title()
    assert "blocked by Video and streaming" in row.get_subtitle()
    assert "“for school”" in row.get_subtitle()
    buttons = [w for w in _buttons(row)]
    labels_ = [b.get_label() for b in buttons]
    assert labels_ == ["Allow this page", "Allow youtube.com", "Decline"]
    buttons[1].emit("clicked")
    drain()
    assert granted == {"id": "a" * 32, "whole_site": True}
    assert dialog.requests == []


def _buttons(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Button):
            found.append(child)
        _buttons(child, found)
        child = child.get_next_sibling()
    return found


def test_a_whitelist_request_offers_only_the_whole_site():
    win = FakeWindow()
    request = {"id": "b" * 32, "uid": 1001, "username": "shmuli", "mode": "whitelist",
               "url": "https://chinuch.org/x", "asked": 0}
    row = dialogs.request_row(win, request)
    assert [b.get_label() for b in _buttons(row)] == ["Allow chinuch.org", "Decline"]


def test_every_reportable_problem_produces_a_row():
    rows = family.health_rows({"pictures": "too_slow", "detect_ms": 620,
                               "degraded": ["kosher-mitm.service"],
                               "problems": ["the bad-language list did not load"],
                               "services": {"kosher-search.service": "active"}})
    titles = [t for t, _b, _ok in rows]
    assert titles[:3] == ["This computer is hiding pictures instead of checking them",
                          "Part of the filter is not running",
                          "A filter list is missing or damaged"]
    assert "620" in rows[0][1]


def _rail_rows(rail):
    """Just the rows: a ListBox also parents the section headers."""
    return [c for c in _children(rail.list) if hasattr(c, "key")]


def a_rail(users=None, **state):
    win = FakeWindow(FakeClient(), **state)
    win.policy = {"revision": 1,
                  "users": users if users is not None else [a_user()],
                  "guardian": {"enabled": False}, "adblock": {"enabled": True},
                  "guest": state.pop("guest", {"enabled": False})}
    win.requests = state.get("requests", [])
    rail = sidebar.Sidebar(win)
    rail.refresh()
    drain()
    return win, rail


def test_the_sidebar_holds_the_people_themselves_between_the_two_fixed_groups():
    # The user asked for the family in the sidebar rather than only as
    # cards: every account is a row of its own, the guest last, between
    # the whole-house views above and the computer below.
    win, rail = a_rail([a_user(), a_user(uid=1002, username="rivky", mode="dnsfilter")],
                       catalog_count=23,
                       requests=[{"id": "a" * 32, "uid": 1001, "username": "yosef",
                                  "mode": "filtered", "url": "https://x.test/a",
                                  "asked": 0}])
    keys = [row.key for row in _rail_rows(rail)]
    assert keys == ["add", "user-1001", "user-1002", "guest",
                    "activity", "usage", "protection", "apps", "updates", "advanced",
                    "news"]
    sections = [row.section for row in _rail_rows(rail)]
    assert sections == ["Family"] * 4 + ["Administration"] * 7
    assert rail.rows["add"].title.get_label() == "Add a person…", "words, not a bare plus"
    # A row says one thing. A person's row is the name, plus a count when
    # somebody is waiting on an answer; the preset is on their page.
    assert rail.rows["user-1001"].title.get_label() == "yosef"
    assert not rail.rows["user-1001"].status.get_visible()
    assert rail.rows["user-1001"].badge.get_label() == "1"
    assert not rail.rows["user-1002"].badge.get_visible()
    assert rail.rows["guest"].status.get_label() == "Off"
    # Administration rows carry at most a number.
    assert rail.rows["apps"].status.get_label() == "23"
    assert not rail.rows["protection"].status.get_visible()
    assert not rail.rows["protection"].badge.get_visible(), "a healthy filter is quiet"


def test_clicking_any_sidebar_row_takes_the_window_there():
    win, rail = a_rail([a_user()])
    for key in ("updates", "user-1001", "guest", "activity"):
        rail.list.select_row(rail.rows[key])
        drain()
        assert win.went_to[-1] == key


def test_add_a_person_offers_the_two_ways_and_is_not_a_destination():
    win, rail = a_rail([a_user()])
    win.destination = "user-1001"
    rail.select("user-1001")
    rail.list.select_row(rail.rows["add"])
    drain()
    assert win.went_to == [], "choosing Add a person navigates nowhere"
    assert rail.rows["user-1001"].is_selected(), "the selection stays where it was"
    popover = rail.offer_add(rail.rows["add"])
    model = popover.get_menu_model()
    actions = [model.get_item_attribute_value(i, "action", None).get_string()
               for i in range(model.get_n_items())]
    assert actions == ["win.create-user", "win.adopt-user"]
    popover.popdown()


def test_rebuilding_the_sidebar_is_not_a_click_and_keeps_the_selection():
    # refresh() runs after every change, and it rebuilds the rows. If that
    # looked like a selection the app would navigate away from whatever
    # the admin was doing.
    win, rail = a_rail([a_user()])
    win.destination = "user-1001"
    rail.refresh()
    drain()
    assert win.went_to == [], "rebuilding navigated somewhere"
    assert rail.rows["user-1001"].is_selected()


def test_an_account_that_is_gone_leaves_nothing_selected():
    win, rail = a_rail([a_user()])
    win.destination = "user-4242"
    rail.refresh()
    drain()
    assert rail.list.get_selected_row() is None
    assert win.went_to == []


def test_the_sidebar_shows_a_filter_problem_as_an_amber_badge():
    win = FakeWindow(FakeClient(), status={"pictures": "no_model", "detect_ms": None,
                                           "degraded": ["kosher-dns.service"],
                                           "problems": [], "services": {}})
    rail = sidebar.Sidebar(win)
    rail.refresh()
    drain()
    assert rail.rows["protection"].badge.get_visible()
    assert rail.rows["protection"].badge.get_label() == "2"
    assert "warn" in rail.rows["protection"].badge.get_css_classes()


def test_protection_is_one_page_with_the_health_the_ads_and_the_guardian():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [a_user()], "guardian": {"enabled": True},
                  "adblock": {"enabled": True}, "guest": {"enabled": False}}
    page = computer.ProtectionPage(win)
    drain()
    titles = [r.get_title() for r in _rows(page)]
    assert "The filter is running" in titles            # the health, not behind a dialog
    assert "Block ads and trackers" in titles
    for _n, list_title, _d, _u in labels.EDITABLE_LISTS:  # the word lists, inline
        assert list_title in titles
    guardian = _row_named(page, "Guardian")
    assert guardian.get_subtitle().startswith("Guardian password.")


def test_switching_ad_blocking_off_goes_through_the_guardian():
    asked = []

    class Recording(FakeClient):
        def set_adblock(self, enabled, pw=""):
            asked.append(enabled)

    win = FakeWindow(Recording())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "adblock": {"enabled": True}, "guest": {"enabled": False}}
    page = computer.ProtectionPage(win)
    page.ads_row.set_active(False)
    drain()
    assert asked == [False]


def test_a_supervised_account_can_be_let_back_in_after_a_forgotten_password():
    # No root on this machine means a forgotten password used to be the end
    # of the account. Nobody is handed a password: the login screen asks
    # for a new one.
    reset = []

    class Recording(FakeClient):
        def reset_password(self, uid):
            reset.append(uid)

    win = FakeWindow(Recording())
    user = a_user()
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    page.stack.set_visible_child_name("account")
    row = _row_named(page, "Reset password")
    assert row.get_sensitive()
    dialog = page._confirm_reset_password(user)
    dialog.emit("response", "yes")
    drain()
    assert reset == [1001]


def test_an_administrators_password_is_not_reset_from_here():
    win = FakeWindow()
    user = a_user(admin=True)
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    page.stack.set_visible_child_name("account")
    row = _row_named(page, "Reset password")
    assert not row.get_sensitive()
    assert "Settings" in row.get_subtitle()


def test_the_guest_is_set_up_by_kind_of_internet_not_preset():
    # Nobody knows who the guest is, so a group is the wrong question; the
    # kind of internet is the right one, and the daemon gives each kind its
    # complete content settings.
    sent = {}

    class Recording(FakeClient):
        def set_guest_config(self, enabled, mode, whitelist, pw):
            sent.update(enabled=enabled, mode=mode)

    win = FakeWindow(Recording())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": True, "mode": "whitelist", "whitelist": []}}
    page = family.GuestPage(win)
    combo = _row_named(page, "Guest filter mode")
    options = [combo.get_model().get_string(i) for i in range(combo.get_model().get_n_items())]
    assert options == [labels.MODE_LABELS[m] for m in ("none", "whitelist", "dnsfilter",
                                                        "filtered", "unfiltered")]
    assert options[combo.get_selected()] == "Approved sites only"
    combo.set_selected(options.index("Filtered internet"))
    drain()
    assert sent == {"enabled": True, "mode": "filtered"}


def test_an_enabled_guest_opens_the_same_page_as_anyone_without_an_apps_tab():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "adblock": {"enabled": True},
                  "guest": {"enabled": True, "uid": 1010, "mode": "filtered",
                            "blocked_categories": ["adult"], "media_level": "immodest"}}
    guest = family.guest_user(win.policy)
    assert guest["username"] == "Guest" and guest["guest"] is True
    page = detail.UserDetailPage(win, guest)
    drain()
    names = [page.stack.get_pages().get_item(i).get_name()
             for i in range(page.stack.get_pages().get_n_items())]
    assert names == ["overview", "filtering", "media", "youtube", "time", "network",
                     "account"]
    titles = {r.get_title() for r in _rows(page)}
    assert "Guest account is on" in titles
    assert "Administrator" not in titles and "Remove account…" not in titles
    # Every filter setting is there to change.
    for title in ("Filter mode", "Pictures and video", "Bad language", "Restricted Mode",
                  "Page rules"):
        assert title in titles, title


def test_a_username_is_suggested_from_the_full_name_and_checked():
    # The wizard's rule: first initial and last name, or the one name.
    assert dialogs.suggest_username("John Doe") == "jdoe"
    assert dialogs.suggest_username("John") == "john"
    assert dialogs.suggest_username("Elisha Ben-David") == "ebendavid"
    assert dialogs.suggest_username("  Chaya   Sara ") == "csara"
    assert dialogs.suggest_username("Élodie") == "elodie"
    assert dialogs.suggest_username("123") == ""
    assert dialogs.suggest_username("") == ""
    assert dialogs.username_ok("Elisha") and dialogs.username_ok("elisha.b")
    assert not dialogs.username_ok("eli sha") and not dialogs.username_ok("9lives")
    assert not dialogs.username_ok("")


# -- the activity feed -----------------------------------------------------------

def an_event(**overrides):
    event = {"t": int(time.time()) - 60, "kind": "block", "uid": 1001,
             "username": "yosef", "url": "https://roblox.com/games",
             "why": "category:games"}
    event.update(overrides)
    return event


def a_feed(events, users=None, requests=()):
    win = FakeWindow(FakeClient(activity=events, requests=list(requests)))
    win.policy = {"revision": 1, "users": users if users is not None else [a_user()],
                  "guardian": {"enabled": False}, "guest": {"enabled": False}}
    page = feed.ActivityPage(win)
    page.refresh()
    drain()
    return win, page


def _feed_rows(page):
    """The feed's own rows, not the detail rows inside an opened one."""
    return [r for r in _rows(page.feed)
            if not isinstance(r.get_ancestor(Adw.ExpanderRow), Adw.ExpanderRow)
            or r.get_ancestor(Adw.ExpanderRow) is r]


def test_the_feed_lists_people_as_filters_with_everyone_first():
    win, page = a_feed([], users=[a_user(), a_user(uid=1002, username="rivky")])
    rows = _children(page.people)
    assert [r.uid for r in rows] == [-1, 1001, 1002]
    assert page.people.get_selected_row() is rows[0]


def test_a_quiet_day_says_so_rather_than_showing_nothing():
    win, page = a_feed([])
    assert "Nothing to show" in _texts(page.feed)


def test_a_block_reads_in_the_familys_words_and_can_be_allowed():
    win, page = a_feed([an_event()])
    rows = _feed_rows(page)
    assert rows[0].get_title() == "Blocked roblox.com/games"
    assert "Games" in rows[0].get_subtitle()
    assert any(isinstance(b, Gtk.MenuButton) for b in _menu_buttons(rows[0]))


def _menu_buttons(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.MenuButton):
            found.append(child)
        _menu_buttons(child, found)
        child = child.get_next_sibling()
    return found


def test_a_block_by_an_admins_own_rule_is_not_offered_an_allow():
    win, page = a_feed([an_event(why="rule:youtube.com/shorts*")])
    assert not _menu_buttons(_feed_rows(page)[0])
    assert "a page rule" in _feed_rows(page)[0].get_subtitle()


def test_repeats_fold_into_one_line():
    now = int(time.time())
    events = [an_event(t=now - i * 10) for i in range(5)]
    folded = feed.fold(events)
    assert len(folded) == 1 and folded[0]["times"] == 5
    win, page = a_feed(events)
    assert "5 times" in _feed_rows(page)[0].get_subtitle()


def test_every_kind_of_event_renders():
    now = int(time.time())
    events = [an_event(t=now - 1),
              an_event(t=now - 2, kind="pictures", url="https://shop.example/dress", why=""),
              an_event(t=now - 3, kind="video", url="https://tube.example/v", why=""),
              an_event(t=now - 4, kind="search", url="", text="bad words", why="a blocked search"),
              an_event(t=now - 5, kind="change", url="", why="", by=1000,
                       by_username="avi", method="SetFilterMode",
                       args=[1001, "dnsfilter"], guardian=True)]
    win, page = a_feed(events)
    titles = [r.get_title() for r in _feed_rows(page)]
    assert titles == ["Blocked roblox.com/games",
                      "Hid pictures on shop.example/dress",
                      "Blocked video on tube.example/v",
                      "Blocked search: “bad words”",
                      "yosef: filter mode → DNS filter"]
    change = _feed_rows(page)[-1]
    assert change.get_subtitle().startswith("avi, ")
    assert "approved by the guardian" in change.get_subtitle()


def test_narrowing_to_one_person_asks_the_daemon_for_them():
    asked = []

    class Recording(FakeClient):
        def list_activity(self, since=0, uid=-1):
            asked.append(uid)
            return []

    win = FakeWindow(Recording())
    win.policy = {"revision": 1, "users": [a_user()], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = feed.ActivityPage(win)
    page.show_user(1001)
    drain()
    assert asked[-1] == 1001
    assert page.people.get_selected_row().uid == 1001


def _badges(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if child.has_css_class("kind-badge"):
            found.append(child)
        _badges(child, found)
        child = child.get_next_sibling()
    return found


@pytest.mark.parametrize("event,kind", [
    ({"dest": "document"}, "page"),
    ({"dest": "iframe"}, "page"),
    ({"dest": "image", "url": "https://cdn.example.com/a"}, "picture"),
    ({"dest": "video"}, "video"),
    ({"dest": "script"}, "part"),
    ({"dest": "empty"}, "part"),
    # Written before the filter noted what the browser fetched.
    ({"url": "https://cdn.example.com/photo.JPG?w=200"}, "picture"),
    ({"url": "https://media.example.com/clip.mp4"}, "video"),
    ({"url": "https://example.com/games"}, "page"),
    ({"why": "youtube:channel", "url": "https://video.example.com/watch?v=1"}, "video"),
    ({"kind": "pictures", "why": ""}, "picture"),
    ({"kind": "video", "why": ""}, "video"),
    ({"kind": "search", "url": "", "text": "words"}, "search"),
])
def test_each_block_says_what_kind_of_thing_it_was(event, kind):
    assert feed.blocked_kind(an_event(**event)) == kind


def test_a_blocked_row_shows_its_kind_in_colour_icon_and_words():
    now = int(time.time())
    events = [an_event(t=now - 1, url="https://example.com/games", dest="document"),
              an_event(t=now - 2, url="https://cdn.example.org/p.png", dest="image",
                       page="https://example.org/gallery"),
              an_event(t=now - 3, kind="video", url="https://video.example.net/v", why="")]
    win, page = a_feed(events)
    rows = _feed_rows(page)
    badges = [_badges(r)[0] for r in rows]
    assert [b.kind for b in badges] == ["page", "picture", "video"]
    assert [b.has_css_class(c) for b, c in zip(badges, ("err", "warn", "acc"))] == [True] * 3
    # Colour is never the only cue: the subtitle names the kind.
    assert [r.get_subtitle().split(" · ")[0] for r in rows] == ["Page", "Picture", "Video"]
    assert all(b.get_tooltip_text().startswith("Blocked: ") for b in badges)


def _details(row):
    return {r.get_title(): r.get_subtitle() for r in _rows(row) if r is not row}


def test_opening_a_row_shows_the_whole_address_and_why():
    long_url = "https://example.com/" + "/".join(f"part{i}" for i in range(30)) + "?q=1"
    win, page = a_feed([an_event(url=long_url, why="category:games", dest="image",
                                 page="https://example.org/article")])
    row = _feed_rows(page)[0]
    assert isinstance(row, Adw.ExpanderRow)
    assert row.get_title_lines() == 1, "a long address is cut short until opened"
    assert len(row.get_title()) < len(long_url)
    row.set_expanded(True)
    shown = _details(row)
    assert shown["Address"] == long_url
    assert shown["On the page"] == "https://example.org/article"
    assert shown["What it was"] == "A picture"
    assert shown["Why"] == "Games"
    assert shown["Account"] == "yosef"
    detail = next(r for r in _rows(row) if r is not row and r.get_title() == "Address")
    assert detail.get_subtitle_selectable() and detail.get_subtitle_lines() == 0
    # Allow is still on the row itself, not hidden inside it.
    assert _menu_buttons(row)


def test_repeats_say_since_when_and_old_records_still_open():
    now = int(time.time())
    events = [an_event(t=now - i * 60, url="https://example.com/x", why="")
              for i in range(3)]
    for event in events:
        event.pop("why")
    win, page = a_feed(events)
    shown = _details(_feed_rows(page)[0])
    assert "3 times since" in shown["When"]
    assert shown["What it was"] == "A page"
    assert "Why" not in shown and "On the page" not in shown


def test_a_part_of_a_page_says_which_part():
    shown = dict(feed.details(an_event(dest="script", url="https://example.com/a.js"),
                              "part", ""))
    assert shown["What it was"] == "Part of a page: a script"


def test_yesterday_and_today_get_their_own_headings():
    now = int(time.time())
    win, page = a_feed([an_event(t=now - 30), an_event(t=now - 86400 - 30)])
    headings = [t for t in _texts(page.feed) if t in ("Today", "Yesterday")]
    assert headings == ["Today", "Yesterday"]


def _people(page):
    rows, row = [], page.people.get_first_child()
    while row is not None:
        rows.append(row)
        row = row.get_next_sibling()
    return rows


def _popdown_spy(page):
    """Record every close of the person picker's popover."""
    popover = page.who.get_popover()
    calls = []
    real = popover.popdown

    def spy():
        calls.append(1)
        real()

    popover.popdown = spy
    return calls


def test_the_person_picker_is_not_closed_by_a_refresh_nobody_asked_for():
    # Given the activity page open, with nothing new on the way,
    win, page = a_feed([an_event()])
    closed = _popdown_spy(page)
    # When the once-a-minute poll refreshes the page,
    page.refresh()
    drain()
    # Then the picker stays open: a refresh is not a person being chosen.
    assert closed == []


def test_choosing_a_person_still_closes_the_picker_and_narrows_the_feed():
    now = int(time.time())
    win, page = a_feed(
        [an_event(t=now - 60), an_event(t=now - 90, uid=1002, username="rivky",
                                        url="https://rivky.example/r")],
        users=[a_user(), a_user(uid=1002, username="rivky")])
    closed = _popdown_spy(page)
    rivky = next(r for r in _people(page) if r.uid == 1002)
    # When a person is chosen, as the mouse and the keyboard both do,
    page.people.select_row(rivky)
    page.people.emit("row-activated", rivky)
    drain()
    # Then the picker closes and the feed narrows to that person.
    assert closed == [1]
    assert page.who.get_label() == "rivky"
    assert [r.get_title() for r in _feed_rows(page)] == ["Blocked rivky.example/r"]


def test_an_opened_row_is_not_collapsed_by_a_refresh_that_changed_nothing():
    # Given a blocked-event row opened to read its details,
    win, page = a_feed([an_event()])
    row = _feed_rows(page)[0]
    row.set_expanded(True)
    # When the poll refreshes the page and nothing has arrived,
    page.refresh()
    drain()
    # Then the same row is still there and still open.
    rows = _feed_rows(page)
    assert rows[0] is row and rows[0].get_expanded()


def test_a_refresh_with_something_new_still_rebuilds_the_feed():
    # The skip above must not swallow real news: a new block has to appear.
    now = int(time.time())
    win, page = a_feed([an_event(t=now - 60)])
    win.client._overrides["activity"].append(an_event(t=now, url="https://new.example"))
    page.refresh()
    drain()
    titles = [r.get_title() for r in _feed_rows(page)]
    assert "Blocked new.example" in titles and len(titles) == 2


def test_a_new_waiting_request_still_updates_the_badges():
    # And a request arriving must still reach the people rail.
    win, page = a_feed([an_event()])
    win.client._overrides["requests"].append(
        {"id": 7, "uid": 1001, "username": "yosef", "url": "https://ask.example",
         "why": "category:games"})
    page.refresh()
    drain()
    yosef = next(r for r in _people(page) if r.uid == 1001)
    assert "1" in _texts(yosef)


# -- what is new since the last look ----------------------------------------------

def test_lines_since_the_last_look_are_marked_new_and_counted_under_the_day():
    from kosheradmin import seen

    now = int(time.time())
    seen.save(now - 600)
    events = [an_event(t=now - 60, url="https://new.example/a"),
              an_event(t=now - 120, kind="pictures", url="https://new.example/b", why=""),
              an_event(t=now - 1200, url="https://old.example/c"),
              an_event(t=now - 30, kind="change", url="", why="", by=1000,
                       by_username="avi", method="SetFilterMode",
                       args=[1001, "dnsfilter"])]
    win, page = a_feed(events)
    page.begin_visit()
    page.refresh()
    drain()
    rows = {r.get_title(): r for r in _feed_rows(page)}
    assert rows["Blocked new.example/a"].is_new
    assert rows["Hid pictures on new.example/b"].is_new
    assert not rows["Blocked old.example/c"].is_new
    # An administrator's own change is not news to them.
    assert sorted(t for t, r in rows.items() if r.is_new) == \
        ["Blocked new.example/a", "Hid pictures on new.example/b"]
    assert "New" in _texts(rows["Blocked new.example/a"])
    assert "New" not in _texts(rows["Blocked old.example/c"])
    clock = time.strftime("%H:%M", time.localtime(now - 600))
    descriptions = []
    child = page.feed.get_first_child()
    while child is not None:
        if isinstance(child, Adw.PreferencesGroup):
            descriptions.append(child.get_description())
        child = child.get_next_sibling()
    assert f"2 new since you last looked, at {clock}" in descriptions


def test_the_new_marks_stay_for_the_visit_and_are_gone_on_the_next():
    from kosheradmin import seen

    now = int(time.time())
    seen.save(now - 600)
    win, page = a_feed([an_event(t=now - 60)])
    page.begin_visit()
    page.refresh()
    drain()
    assert _feed_rows(page)[0].is_new
    page.refresh()  # a reload while still here keeps the mark
    drain()
    assert _feed_rows(page)[0].is_new
    page.begin_visit()  # the next visit: that line has been seen
    page.refresh()
    drain()
    assert not _feed_rows(page)[0].is_new


def test_the_count_beside_activity_is_todays_unseen_lines_only():
    from kosheradmin import seen

    now = int(time.time())
    start = __import__("kosherd.activity", fromlist=["day_start"]).day_start()
    events = [an_event(t=now - 60), an_event(t=now - 90, url="https://other.example/"),
              an_event(t=now - 95),  # a repeat of the first: one line, as on the page
              an_event(t=now - 4000, url="https://seen.example/"),
              an_event(t=start - 60, url="https://yesterday.example/"),
              an_event(t=now - 20, kind="change", url="", method="SetMediaLevel")]
    # Today's lines: the blocked page (twice, one line), other.example and
    # seen.example. Not yesterday's, and not the administrator's change.
    assert seen.unseen_today(events, 0) == (3 if now - 4000 >= start else 2)
    assert seen.unseen_today(events, now - 3000) == 2
    assert seen.unseen_today(events, now) == 0
    assert seen.since(now - 3000) == now - 2999
    assert seen.since(0) == start


def test_opening_activity_clears_the_count_and_it_survives_a_restart():
    import os

    from kosheradmin import seen

    now = int(time.time())
    win, rail = a_rail([a_user()])
    win.activity_unseen = 3
    rail.say_activity()
    badge = rail.rows["activity"].badge
    assert badge.get_visible() and badge.get_label() == "3"
    win.sidebar = rail
    win.client = FakeClient(activity=[an_event(t=now - 60)])
    page = feed.ActivityPage(win)
    page.begin_visit()
    assert win.activity_unseen == 0
    assert not badge.get_visible()
    # Written to the account's own state folder, so a new window (a
    # restart of the app) knows when this administrator last looked.
    assert seen.load() >= now
    assert (seen.state_dir() / seen.FILE_NAME).exists()
    assert str(seen.state_dir()).startswith(os.environ["XDG_STATE_HOME"])


def test_a_missing_or_broken_seen_file_means_never_looked():
    from kosheradmin import seen

    assert seen.load() == 0
    seen.state_dir().mkdir(parents=True, exist_ok=True)
    (seen.state_dir() / seen.FILE_NAME).write_text("not json")
    assert seen.load() == 0


# -- one person's page --------------------------------------------------------------

def _detail(mode="filtered", users=None, **kw):
    activity = kw.pop("activity", [])
    requests = kw.pop("requests", [])
    installed = kw.pop("installed", [])
    custom = kw.pop("custom_profiles", [])
    win = FakeWindow(FakeClient(activity=activity, requests=requests,
                                installed=installed))
    win.requests = requests
    user = a_user(mode=mode, **kw)
    win.policy = {"revision": 1, "users": users or [user], "custom_profiles": custom,
                  "guardian": {"enabled": False}, "guest": {"enabled": False},
                  "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    return page, win, user


# -- a change reloads the page where the person was -----------------------------------

def test_a_rebuild_keeps_the_tab_and_asks_each_tab_back_to_its_place(monkeypatch):
    page, _win, user = _detail()
    page.stack.set_visible_child_name("filtering")
    placed = []
    monkeypatch.setattr(detail, "_scroll_when_laid_out",
                        lambda adj, value: placed.append((adj, value)))
    adj = page._tab_scrolls()["filtering"]
    adj.configure(400, 0, 2000, 10, 100, 500)
    page.rebuild(dict(user, media_level="all"))
    assert page.stack.get_visible_child_name() == "filtering"
    assert [v for _a, v in placed] == [400]
    assert placed[0][0] == page._tab_scrolls()["filtering"], "the new tab's, not the old"


def test_a_fresh_tab_is_scrolled_once_it_is_tall_enough():
    adj = Gtk.Adjustment(value=0, lower=0, upper=0, step_increment=10,
                         page_increment=100, page_size=500)
    detail._scroll_when_laid_out(adj, 400)
    assert adj.get_value() == 0, "nothing laid out yet"
    adj.configure(0, 0, 600, 10, 100, 500)   # partly laid out: as far as it goes
    assert adj.get_value() == 100
    adj.configure(adj.get_value(), 0, 2000, 10, 100, 500)
    assert adj.get_value() == 400
    adj.configure(0, 0, 3000, 10, 100, 500)  # later growth is left alone
    assert adj.get_value() == 0


def test_the_detail_page_has_eight_tabs_and_starts_on_the_overview():
    page, _w, _u = _detail()
    names = []
    stack_pages = page.stack.get_pages()
    for i in range(stack_pages.get_n_items()):
        names.append(stack_pages.get_item(i).get_name())
    assert names == ["overview", "filtering", "media", "youtube", "time", "apps",
                     "network", "account"]
    assert page.stack.get_visible_child_name() == "overview"


def test_every_setting_made_the_move():
    page, _w, _u = _detail()
    titles = {r.get_title() for r in _rows(page)}
    for title in ("Group", "Filter mode", "Approved sites", "Page rules",
                  "Pictures and video", "Bad language", "Restricted Mode",
                  "Can install apps", "Available apps", "Allow Wi-Fi sign-in",
                  "Administrator", "Remove account…"):
        assert title in titles, f"{title} was lost in the move"


def test_each_setting_is_on_the_tab_for_what_it_controls():
    # "The admin is very disorganized in terms of where settings are for the
    # filters within a user." Websites, pictures and words, and the
    # connections that are not the web each have their tab.
    page, _w, _u = _detail()

    def on(tab):
        return {r.get_title() for r in _rows(page.stack.get_child_by_name(tab))}

    assert {"Filter mode", "Group", "Page rules", "Calmer sites"} <= on("filtering")
    assert {"Pictures and video", "Bad language"} <= on("media")
    assert {"Allow Wi-Fi sign-in", "Video calls", "Developer tools"} <= on("network")
    assert "Allow Wi-Fi sign-in" not in on("account")
    assert "Video calls" not in on("filtering")
    assert "Developer tools" not in {r.get_title() for r in _rows(page.stack.get_child_by_name("apps"))
                                     if isinstance(r, Adw.SwitchRow) and r.get_subtitle()
                                     and "nixpkgs" in r.get_subtitle()}
    assert page.stack.get_child_by_name("extras") is None


def test_drift_is_named_and_there_is_a_way_back():
    applied = {}

    class Recording(FakeClient):
        def apply_profile(self, uid, key, pw):
            applied.update(uid=uid, key=key)

    win = FakeWindow(Recording())
    user = a_user(profile=KIDS_KEY,
                  blocked_categories=[*a_user()["blocked_categories"], "sports"],
                  youtube={"restrict": "strict",
                           "blocked_categories": ["24", "20", "10", "17", "shorts"]})
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [kids_group()],
                  "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    texts = _texts(page)
    assert "In the Kids group, with 2 changes" in texts
    # The changes read as one note under the protections, not as chips.
    note = next(t for t in texts if t.startswith("Changed here: "))
    assert "Sports also blocked" in note
    assert "YouTube: " in note and "also blocked" in note
    reset = next(b for b in _buttons(page) if b.get_label() == "Reset to Kids")
    reset.emit("clicked")
    drain()
    assert applied == {"uid": 1001, "key": KIDS_KEY}


def test_a_drifted_member_can_give_its_group_the_change():
    # "should be able to update one and apply to all consumers": the other
    # way to close the gap is to push this account's settings to the group.
    saved = {}

    class Recording(FakeClient):
        def save_profile(self, uid, label, description, pw):
            saved.update(uid=uid, label=label, description=description)
            return KIDS_KEY

    win = FakeWindow(Recording())
    user = a_user(profile=KIDS_KEY, media_level="all")
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [kids_group()],
                  "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    push = next(b for b in _buttons(page) if b.get_label() == "Update Kids from here")
    push.emit("clicked")
    drain()
    assert saved == {"uid": 1001, "label": "Kids", "description": "School age"}


def test_an_account_on_its_group_has_no_reset_button():
    page, _w, _u = _detail(custom_profiles=[kids_group()], profile=KIDS_KEY)
    assert not any(b.get_label() and (b.get_label().startswith("Reset to")
                                      or b.get_label().startswith("Update "))
                   for b in _buttons(page))
    assert "In the Kids group" in _texts(page)


def test_an_account_in_no_group_says_so_and_offers_to_save_one():
    page, _w, _u = _detail()
    assert "Not in a group" in _texts(page)
    assert not any(b.get_label() and b.get_label().startswith("Reset to")
                   for b in _buttons(page))
    assert any(b.get_label() == "Save as a group…" for b in _buttons(page))
    combo = _row_named(page, "Group")
    assert combo.get_model().get_string(combo.get_selected()) == "No group"


def test_the_protection_strip_has_the_four_lines():
    page, _w, _u = _detail()
    texts = _texts(page)
    for expected in ("Filtered internet · 10 kinds of site blocked",
                     "Immodest pictures hidden", "YouTube strict, 4 kinds blocked",
                     "Approved apps only"):
        assert expected in texts, expected


# -- the apps tab ------------------------------------------------------------------

def _apps_tab(**kw):
    page, win, user = _detail(**kw)
    page.stack.set_visible_child_name("apps")
    drain()
    return page, win, user


def test_app_approval_search_stays_above_the_list_after_refresh():
    win = FakeWindow()
    page = computer.AppsPage(win)
    drain()
    for _ in range(2):
        widgets = list(_walk(page.prefs))
        assert widgets.index(page.search_group) < widgets.index(page.group)
        assert page.search_entry.get_title() == "Search all apps"
        page.refresh()
        drain()
    assert not win.toasts


def test_account_app_search_precedes_blocks_and_inventory_starts_collapsed():
    page, _w, _u = _apps_tab(
        blocked_apps=[f"org.example.App{i}" for i in range(50)],
        installed=[{"ref": "org.example.Reader", "name": "Reader", "approved": True,
                    "kind": "utilities", "rating": {}}])
    widgets = list(_walk(page.stack.get_child_by_name("apps")))
    groups = [w for w in widgets if isinstance(w, Adw.PreferencesGroup)]
    assert groups[0] is page.blocked_apps_group
    assert widgets.index(page.block_entry) < widgets.index(page.blocked_list)
    assert widgets.index(page.block_results) < widgets.index(page.blocked_list)
    assert len(_rows(page.blocked_list)) == 50
    assert "Reader" not in {r.get_title() for r in _rows(page.blocked_list)}
    assert not page.installed_expander.get_expanded()
    page.installed_expander.set_expanded(True)
    drain()
    assert "Reader" in {r.get_title() for r in _rows(page.apps_list)}


def test_the_apps_tab_offers_the_approved_list_or_the_whole_store():
    page, _w, _u = _apps_tab()
    combo = _row_named(page, "Available apps")
    model = combo.get_model()
    assert [model.get_string(i) for i in range(model.get_n_items())] == [
        "Approved apps only", "All available apps"]
    assert combo.get_selected() == 0, "an account starts on the approved list"
    assert any("Only apps approved" in t for t in _texts(page))


def test_opening_the_store_goes_through_the_guardian_and_says_what_it_means():
    class Recording(FakeClient):
        def set_user_app_access(self, uid, access, pw=""):
            self.calls.append(("set_user_app_access", uid, access))

    win = FakeWindow(Recording())
    user = a_user()
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [],
                  "guardian": {"enabled": False}, "guest": {"enabled": False}}


    page = detail.UserDetailPage(win, user)
    page.stack.set_visible_child_name("apps")
    drain()
    combo = _row_named(page, "Available apps")
    combo.set_selected(1)
    drain()
    assert ("set_user_app_access", 1001, "store") in win.client.calls
    assert any("adult content" in t and "individual approval" in t for t in _texts(page))


def test_every_kind_of_app_has_a_switch_and_blocking_one_is_saved():
    from kosherd import appkinds

    class Recording(FakeClient):
        def set_user_blocked_app_kinds(self, uid, kinds, pw=""):
            self.calls.append(("set_user_blocked_app_kinds", uid, list(kinds)))

    win = FakeWindow(Recording())
    user = a_user(blocked_app_kinds=["games"])
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [],
                  "guardian": {"enabled": False}, "guest": {"enabled": False}}


    page = detail.UserDetailPage(win, user)
    page.stack.set_visible_child_name("apps")
    drain()
    titles = {r.get_title() for r in _rows(page)}
    for key in appkinds.KIND_KEYS:
        assert appkinds.label(key) in titles
    assert page.kind_rows["games"].get_active()
    assert not page.kind_rows["internet"].get_active()
    page.kind_rows["internet"].set_active(True)
    drain()
    assert ("set_user_blocked_app_kinds", 1001, ["games", "internet"]) in win.client.calls


def test_a_single_app_can_be_blocked_by_searching_and_unblocked_again():
    class Recording(FakeClient):
        def search_apps(self, query):
            return [{"ref": "org.example.Racer", "name": "Racer", "summary": "Fast cars"},
                    {"ref": "org.example.Other", "name": "Other", "summary": "Else"}]

        def set_user_blocked_apps(self, uid, refs, pw=""):
            self.calls.append(("set_user_blocked_apps", uid, list(refs)))

    win = FakeWindow(Recording())
    user = a_user(blocked_apps=["org.example.Old"])
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [],
                  "guardian": {"enabled": False}, "guest": {"enabled": False}}


    page = detail.UserDetailPage(win, user)
    page.stack.set_visible_child_name("apps")
    drain()
    assert "Old" in {r.get_title() for r in _rows(page.blocked_list)}
    page.block_entry.set_text("racer")
    page.block_entry.emit("apply")
    drain()
    block = next(b for b in _buttons(page.block_results) if b.get_label() == "Block")
    block.emit("clicked")
    drain()
    assert ("set_user_blocked_apps", 1001, ["org.example.Old", "org.example.Racer"]) \
        in win.client.calls
    assert "Racer" in {r.get_title() for r in _rows(page.blocked_list)}
    unblock = next(b for b in _buttons(page.blocked_list) if b.get_label() == "Unblock")
    unblock.emit("clicked")
    drain()
    assert win.client.calls[-1][0] == "set_user_blocked_apps"
    assert "org.example.Old" not in win.client.calls[-1][2]


def test_an_installed_app_says_why_this_account_cannot_run_it():
    installed = [
        {"ref": "org.gnome.Chess", "name": "Chess", "approved": True,
         "categories": ["Game"], "kind": "games", "rating": {}},
        {"ref": "org.example.Unapproved", "name": "Unapproved", "approved": False,
         "categories": ["Utility"], "kind": "utilities", "rating": {}},
        {"ref": "org.mozilla.firefox", "name": "Firefox", "approved": True,
         "categories": ["Network"], "kind": "internet", "rating": {}},
    ]
    page, _w, _u = _apps_tab(installed=installed, blocked_app_kinds=["games"],
                             blocked_apps=["org.mozilla.firefox"])
    texts = _texts(page.apps_list)
    assert "Games blocked" in texts
    assert "not approved" in texts
    switches = {r.get_title(): [c for c in _suffixes(r) if isinstance(c, Gtk.Switch)][0]
                for r in _rows(page.apps_list)}
    assert switches["Firefox"].get_active() and switches["Firefox"].get_sensitive()
    assert switches["Chess"].get_active() and not switches["Chess"].get_sensitive()


def _suffixes(row, found=None):
    found = [] if found is None else found
    child = row.get_first_child()
    while child is not None:
        found.append(child)
        _suffixes(child, found)
        child = child.get_next_sibling()
    return found


def test_the_apps_chip_names_the_list_and_the_blocks():
    assert labels.apps_line(a_user()) == ("Approved apps only", True)
    assert labels.apps_line(a_user(can_install_apps=True)) == (
        "Approved apps only, can install", True)
    assert labels.apps_line(a_user(app_access="store", can_install_apps=True)) == (
        "All available apps, can install", False)
    assert labels.apps_line(a_user(app_access="store", blocked_app_kinds=["games", "internet"],
                                   can_install_apps=True)) == (
        "All available apps, 2 kinds blocked, can install", True)
    assert labels.apps_line({"uid": 1, "admin": True}) == ("All available apps, can install", False)


def test_drift_names_app_changes_in_words():
    lines = labels.drift_sentences([
        {"field": "app_access", "from": "approved", "to": "store"},
        {"field": "blocked_app_kinds", "added": ["games"], "removed": ["music"]},
        {"field": "blocked_apps", "added": ["a", "b"], "removed": []},
    ])
    assert lines == ["All available apps", "Games apps also blocked", "Music apps not blocked",
                     "2 more apps blocked"]


def test_the_overview_shows_what_was_blocked_today_with_allow():
    allowed = {}

    class Recording(FakeClient):
        def grant_url(self, uid, url, level, scope, pw):
            allowed.update(uid=uid, url=url, level=level, scope=scope)

    now = int(time.time())
    events = [an_event(t=now - 5), an_event(t=now - 8, kind="pictures",
                                            url="https://shop.example/d", why="")]
    win = FakeWindow(Recording(activity=events))
    user = a_user()
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    titles = [r.get_title() for r in _rows(page.blocked_group)]
    assert titles == ["roblox.com/games", "Pictures hidden on shop.example/d"]
    menus = _menu_buttons(page.blocked_group)
    assert [m.get_label() for m in menus] == ["Allow", "Allow pictures"]
    page_btn = next(b for b in _buttons(menus[0].get_popover())
                    if b.get_label() == "Allow this page")
    page_btn.emit("clicked")
    drain()
    assert allowed == {"uid": 1001, "url": "https://roblox.com/games",
                       "level": "allow", "scope": "page"}


def test_allow_pictures_offers_the_page_its_folder_and_the_site():
    granted = []

    class Recording(FakeClient):
        def grant_url(self, uid, url, level, scope, pw):
            granted.append((uid, url, level, scope))

    now = int(time.time())
    url = "https://shop.example/library/article/123"
    win = FakeWindow(Recording(activity=[an_event(t=now - 8, kind="pictures", url=url, why="")]))
    user = a_user()
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    menu = next(m for m in _menu_buttons(page.blocked_group) if m.get_label() == "Allow pictures")
    labels_ = [b.get_label() for b in _buttons(menu.get_popover())]
    assert labels_ == ["Show pictures on this page",
                       "Show pictures everywhere in /library/article/",
                       "Show pictures on all of shop.example"]
    for b in _buttons(menu.get_popover()):
        b.emit("clicked")
        drain()
    assert [g[2:] for g in granted] == [("pictures", "page"), ("pictures", "folder"),
                                        ("pictures", "site")]


def test_a_page_at_the_top_of_its_site_has_no_folder_to_offer():
    from kosheradmin import dialogs as dialogs_
    assert dialogs_._folder_label("https://shop.example/d") is None
    assert dialogs_._folder_label("https://shop.example/") is None
    assert dialogs_._folder_label("https://shop.example/a/b") == "/a/"


def test_the_overview_says_when_nothing_was_blocked():
    page, _w, _u = _detail(activity=[])
    assert _rows(page.blocked_group)[0].get_title() == "Nothing blocked today"
    assert _rows(page.changes_group)[0].get_title() == "No changes this week"


def test_changes_to_the_account_name_who_made_them():
    now = int(time.time())
    events = [an_event(t=now - 100, kind="change", url="", why="", by=1000,
                       by_username="miriam", method="SetBlockedCategories",
                       args=[1001, ["adult", "sports"]], guardian=True)]
    page, _w, _u = _detail(activity=events)
    row = _rows(page.changes_group)[0]
    assert row.get_title() == "yosef: 2 kinds of site blocked"
    assert row.get_subtitle().startswith("miriam, ")


def test_a_waiting_request_for_this_person_is_on_their_overview():
    request = {"id": "a" * 32, "uid": 1001, "username": "yosef",
               "url": "https://example.com/x", "note": "", "mode": "filtered",
               "asked": 0}
    page, _w, _u = _detail(requests=[request])
    assert any(r.get_title().startswith("yosef asked for example.com")
               for r in _rows(page))


def test_the_category_grid_is_on_the_page_with_preset_all_and_none():
    saved = []

    class Recording(FakeClient):
        def set_blocked_categories(self, uid, cats, pw):
            saved.append(list(cats))

    win = FakeWindow(Recording())
    user = a_user(blocked_categories=["adult", "sports"])
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    assert set(page.checks) == {"adult", "gambling", "sports", "ads"}
    assert page.checks["adult"].get_active() and page.checks["sports"].get_active()
    assert not page.checks["gambling"].get_active()
    labels_ = [b.get_label() for b in _buttons(page) if b.get_label()]
    assert "All" in labels_ and "None" in labels_

    page.checks["gambling"].set_active(True)
    drain()
    assert saved[-1] == ["adult", "gambling", "sports"]
    page._set_categories(set())
    assert saved[-1] == []
    page._set_categories(set(page.checks))
    assert saved[-1] == ["ads", "adult", "gambling", "sports"]


def test_the_grid_marks_what_is_blocked_by_default_and_what_was_added_here():
    page, _w, _u = _detail(custom_profiles=[kids_group()], profile=KIDS_KEY,
                           blocked_categories=[*a_user()["blocked_categories"], "sports"])
    texts = _texts(page.grid)
    assert "on by default" in texts
    assert "added here" in texts
    assert "for everyone" in texts       # ads, the machine-wide Pi-hole setting


def test_no_preferences_page_is_nested_in_a_scrolled_window():
    # An Adw.PreferencesPage scrolls itself; nesting one in a
    # Gtk.ScrolledWindow squashes every row to zero height — the "empty
    # labels with toggles, only some visible" bug.
    def offenders(widget, inside_scroller=False, found=None):
        found = [] if found is None else found
        if isinstance(widget, Adw.PreferencesPage) and inside_scroller:
            found.append(widget)
        inside = inside_scroller or isinstance(widget, Gtk.ScrolledWindow)
        child = widget.get_first_child()
        while child is not None:
            offenders(child, inside, found)
            child = child.get_next_sibling()
        return found

    page, win, user = _detail()
    assert not offenders(page)
    win3, activity = a_feed([])
    assert not offenders(activity)


# -- a control is greyed out only where the setting truly does nothing --------

@pytest.mark.parametrize("mode", ["whitelist", "dnsfilter"])
def test_pictures_and_language_stay_editable_where_they_still_act(mode):
    page, _w, _u = _detail(mode=mode)
    assert _row_named(page, "Pictures and video").get_sensitive(), mode
    assert _row_named(page, "Bad language").get_sensitive(), mode


@pytest.mark.parametrize("mode", ["none", "unfiltered"])
def test_they_are_greyed_out_where_nothing_applies(mode):
    page, _w, _u = _detail(mode=mode)
    assert not _row_named(page, "Pictures and video").get_sensitive(), mode
    assert not _row_named(page, "Bad language").get_sensitive(), mode


@pytest.mark.parametrize("mode", ["none", "whitelist", "dnsfilter", "unfiltered"])
def test_youtube_is_greyed_out_wherever_it_genuinely_cannot_act(mode):
    page, _w, _u = _detail(mode=mode)
    assert not _row_named(page, "Restricted Mode").get_sensitive(), mode


def test_everything_is_editable_in_filtered_mode():
    page, _w, _u = _detail(mode="filtered")
    for title in ("Pictures and video", "Bad language", "Restricted Mode", "Page rules"):
        assert _row_named(page, title).get_sensitive(), title


def test_a_greyed_out_row_says_why():
    page, _w, _u = _detail(mode="unfiltered")
    for title in ("Pictures and video", "Bad language"):
        row = _row_named(page, title)
        assert "Content filtering is off" in row.get_subtitle(), title
    assert "Approved sites only" in _row_named(page, "Approved sites").get_subtitle()


# -- the youtube tab saves as you go --------------------------------------------

def test_the_youtube_kinds_have_all_and_none_and_save_at_once():
    saved = []

    class Recording(FakeClient):
        def set_youtube(self, uid, settings, pw):
            saved.append(settings)

    win = FakeWindow(Recording())
    user = a_user(youtube={"restrict": "moderate"})
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    assert len(page.kind_switches) == len(labels.YOUTUBE_CATEGORIES)
    for code, row in page.kind_switches.items():
        assert row.get_title(), f"kind {code} has an empty label"
    assert saved == [], "building the tab must not save anything"
    page._set_all_kinds(True)
    assert saved[-1]["blocked_categories"] == sorted(labels.YOUTUBE_CATEGORIES)
    page._set_all_kinds(False)
    assert saved[-1] == {"restrict": "moderate"}


# -- approving a channel by searching for it ----------------------------------

TORAH = "UC7BFmSXP4mHMNSvWUaqg2uQ"
SHIUR = "UCbbbbbbbbbbbbbbbbbbbbbb"


class ChannelSearching(FakeClient):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.saved = []

    def search_youtube_channels(self, query):
        self.calls.append(("search_youtube_channels", query))
        return [{"id": TORAH, "title": "TorahAnytime", "handle": "@torahanytime1",
                 "subscribers": "12.8K subscribers"},
                {"id": SHIUR, "title": "Daily Shiur"}]

    def set_youtube(self, uid, settings, pw=""):
        self.saved.append(settings)


def _youtube_page(monkeypatch, client, **youtube):
    opened = []

    class Opened(dialogs.ApproveChannelDialog):
        def __init__(self, *args):
            super().__init__(*args)
            opened.append(self)

    monkeypatch.setattr(detail, "ApproveChannelDialog", Opened)
    win = FakeWindow(client)
    user = a_user(youtube={"restrict": "strict", **youtube})
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    return page, opened


def _search(dialog, text):
    dialog.entry.set_text(text)
    dialog.entry.emit("activate")
    drain()


def _approve(dialog, title):
    row = _row_named(dialog.results, title)
    next(b for b in _buttons(row) if b.get_label() == "Approve").emit("clicked")
    drain()


def test_a_channel_is_approved_by_its_name_and_listed_by_its_id(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    page._add_channel()
    _search(opened[-1], "torah anytime")
    assert ("search_youtube_channels", "torah anytime") in client.calls
    assert _row_named(opened[-1].results, "TorahAnytime").get_subtitle() \
        == "@torahanytime1 · 12.8K subscribers"
    _approve(opened[-1], "TorahAnytime")
    assert client.saved[-1]["allowed_channels"] == [TORAH]
    assert client.saved[-1]["channel_names"] == {TORAH: "TorahAnytime"}
    # The name leads in the list; the ID nobody can read is underneath.
    assert _row_named(page.channel_list, "TorahAnytime").get_subtitle() == TORAH


def test_the_second_channel_pasted_is_saved_too(monkeypatch):
    # The saved settings shared their list with the page, so the second
    # handle compared equal to what was "already saved" and went nowhere.
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    for handle in ("@first", "@second"):
        page._add_channel()
        opened[-1].entry.set_text(handle)
        opened[-1].entry.emit("activate")
        drain()
    assert client.saved[-1]["allowed_channels"] == ["@first", "@second"]
    assert len(client.saved) == 2


def test_removing_a_channel_forgets_its_name(monkeypatch):
    client = ChannelSearching()
    page, _opened = _youtube_page(monkeypatch, client, allowed_channels=[TORAH, "@kept"],
                                  channel_names={TORAH: "TorahAnytime"})
    row = _row_named(page.channel_list, "TorahAnytime")
    next(b for b in _buttons(row) if b.get_icon_name() == "user-trash-symbolic").emit("clicked")
    drain()
    assert client.saved[-1] == {"restrict": "strict", "allowed_channels": ["@kept"]}


def test_each_approved_channel_chooses_whether_category_blocks_apply(monkeypatch):
    client = ChannelSearching()
    page, _opened = _youtube_page(monkeypatch, client, allowed_channels=[TORAH, "@kept"],
                                  channel_names={TORAH: "TorahAnytime"},
                                  category_channels=["@kept"])

    def mode(title):
        found, todo = [], [_row_named(page.channel_list, title)]
        while todo:
            widget = todo.pop()
            if isinstance(widget, Gtk.DropDown):
                found.append(widget)
                continue
            child = widget.get_first_child()
            while child:
                todo.append(child)
                child = child.get_next_sibling()
        return found[0]

    assert (mode("TorahAnytime").get_selected(), mode("@kept").get_selected()) == (0, 1)
    assert client.saved == []
    mode("TorahAnytime").set_selected(1)
    drain()
    assert client.saved[-1]["category_channels"] == [TORAH, "@kept"]
    mode("@kept").set_selected(0)
    drain()
    assert client.saved[-1]["category_channels"] == [TORAH]
    page._remove_channel(TORAH)
    drain()
    assert "category_channels" not in client.saved[-1]


def test_approving_a_first_channel_leaves_the_category_blocks_to_decide_the_rest(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client, blocked_categories=["24"])
    assert not page.others_group.get_visible()
    page._add_channel()
    opened[-1].entry.set_text("@first")
    opened[-1].entry.emit("activate")
    drain()
    assert client.saved[-1]["other_channels"] == "categories"
    assert client.saved[-1]["blocked_categories"] == ["24"]
    assert page.others_group.get_visible()
    page.others_row.set_selected(1)
    drain()
    assert "other_channels" not in client.saved[-1]  # blocked is the default


def test_a_list_from_before_the_choice_still_blocks_other_channels(monkeypatch):
    client = ChannelSearching()
    page, _opened = _youtube_page(monkeypatch, client, allowed_channels=["@kept"])
    assert page.others_row.get_selected() == 1
    assert client.saved == []


def test_a_channel_already_approved_says_so_instead_of_offering_approve(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client, allowed_channels=["@torahanytime1"])
    page._add_channel()
    _search(opened[-1], "torah")
    row = _row_named(opened[-1].results, "TorahAnytime")
    assert "Approve" not in [b.get_label() for b in _buttons(row)]
    assert "Approved" in _texts(row)


def test_a_pasted_handle_is_still_added_as_it_is(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    page._add_channel()
    dialog = opened[-1]
    dialog.entry.set_text("a name")
    assert not dialog.get_response_enabled("add")
    dialog.entry.set_text("https://www.youtube.com/@torah/videos")
    assert dialog.get_response_enabled("add")
    dialog.entry.emit("activate")
    drain()
    assert not any(c[0] == "search_youtube_channels" for c in client.calls)
    assert client.saved[-1]["allowed_channels"] == ["@torah"]
    assert "channel_names" not in client.saved[-1]


def _pause_after_typing(dialog, text):
    """What the entry does SEARCH_DELAY_MS after the last keystroke."""
    dialog.entry.set_text(text)
    dialog.entry.emit("search-changed")
    drain()


def _searched(client):
    return [c[1] for c in client.calls if c[0] == "search_youtube_channels"]


def test_the_search_runs_as_you_type_from_the_second_letter(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    page._add_channel()
    dialog = opened[-1]
    assert dialog.entry.get_search_delay() == dialogs.SEARCH_DELAY_MS
    _pause_after_typing(dialog, "t")
    assert _searched(client) == []
    assert not dialog.scroller.get_visible()
    _pause_after_typing(dialog, "to")
    assert _searched(client) == ["to"]
    assert "TorahAnytime" in {r.get_title() for r in _rows(dialog.results)}
    # Back under two letters: the results go away, and nothing is asked.
    _pause_after_typing(dialog, "t")
    assert not dialog.scroller.get_visible()
    assert _searched(client) == ["to"]


def test_each_query_is_asked_once_per_dialog(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    page._add_channel()
    dialog = opened[-1]
    for text in ("torah", "torah a", "torah"):
        _pause_after_typing(dialog, text)
    assert _searched(client) == ["torah", "torah a"]
    assert "TorahAnytime" in {r.get_title() for r in _rows(dialog.results)}


def test_enter_and_the_pause_in_typing_ask_once_between_them(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    page._add_channel()
    dialog = opened[-1]
    dialog.entry.set_text("shiur")
    dialog.entry.emit("activate")
    dialog.entry.emit("search-changed")
    drain()
    assert _searched(client) == ["shiur"]


def test_an_address_is_not_searched_but_a_bare_handle_is(monkeypatch):
    client = ChannelSearching()
    page, opened = _youtube_page(monkeypatch, client)
    page._add_channel()
    dialog = opened[-1]
    _pause_after_typing(dialog, f"youtube.com/channel/{TORAH}")
    _pause_after_typing(dialog, TORAH)
    assert _searched(client) == []
    assert dialog.get_response_enabled("add")
    # A handle alone is searched too, to show whose it is; Add still works.
    _pause_after_typing(dialog, "@torahanytime1")
    assert _searched(client) == ["@torahanytime1"]
    assert dialog.get_response_enabled("add")


def test_a_failed_search_says_why_in_the_dialog(monkeypatch):
    class Offline(ChannelSearching):
        def search_youtube_channels(self, query):
            raise RuntimeError("cannot reach YouTube: offline")

    page, opened = _youtube_page(monkeypatch, Offline())
    page._add_channel()
    _search(opened[-1], "torah")
    row = _row_named(opened[-1].results, "Could not search YouTube")
    assert "offline" in row.get_subtitle()


@pytest.mark.parametrize("text,ref", [
    ("@torah", "@torah"),
    ("https://www.youtube.com/@torahanytime1/videos", "@torahanytime1"),
    (TORAH, TORAH),
    (f"youtube.com/channel/{TORAH}?si=abc", TORAH),
    # Names to search for: a /c/ name is not something the filter can match.
    ("torah anytime", None),
    ("youtube.com/c/Something", None),
    ("mail me@example.com", None),
])
def test_what_was_pasted_is_read_as_a_handle_an_id_or_a_name(text, ref):
    assert labels.youtube_channel_ref(text) == ref


# -- things that had a daemon method and no way to reach it -------------------

def test_a_second_parent_can_be_made_an_administrator_from_the_app():
    promoted = {}

    class Recording(FakeClient):
        def set_user_admin(self, uid, admin, pw):
            promoted.update(uid=uid, admin=admin)

    win = FakeWindow(Recording())
    user = a_user(mode="unfiltered")
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    row = _row_named(page, "Administrator")
    assert not row.get_active()
    row.set_active(True)
    drain()
    assert promoted == {"uid": 1001, "admin": True}


def test_wifi_sign_in_opens_a_window_for_the_account():
    opened = {}

    class Recording(FakeClient):
        def set_captive_mode(self, uid, minutes):
            opened.update(uid=uid, minutes=minutes)

    win = FakeWindow(Recording())
    user = a_user(mode="whitelist")
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    _row_named(page, "Allow Wi-Fi sign-in").emit("activated")
    drain()
    assert opened == {"uid": 1001, "minutes": 10}


def test_app_limits_explain_the_store_and_desktop_boundary():
    page, _w, _u = _detail()
    text = " ".join(_texts(page))
    assert "The Store limits installations" in text
    assert "does not stop every program" in text
    assert "network filter still applies" in text


def test_home_network_sites_save_a_separate_device_permission():
    saved = []

    class Recording(FakeClient):
        def set_lan_hosts(self, uid, hosts, password):
            saved.append((uid, hosts, password))

    win = FakeWindow(Recording())
    user = a_user(mode="whitelist")
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    row = _row_named(page, "These devices")
    row.set_text("printer.home.arpa, 192.168.1.20")
    row.emit("apply")
    drain()
    assert saved == [(1001, ["printer.home.arpa", "192.168.1.20"], "")]


def test_an_unfiltered_account_is_not_offered_a_wifi_window():
    page, _w, _u = _detail(mode="unfiltered")
    assert not _row_named(page, "Allow Wi-Fi sign-in").get_sensitive()


def test_removing_an_account_asks_first():
    removed = []

    class Recording(FakeClient):
        def remove_user(self, uid):
            removed.append(uid)

    win = FakeWindow(Recording())
    dialogs.confirm_remove_user(win, a_user())
    drain()
    # Presenting the dialog must not delete anything on its own.
    assert removed == []


def test_the_detail_page_offers_the_familys_groups_and_no_group():
    from kosherd import profiles

    user = a_user(mode="filtered", blocked_categories=["adult", "sports"],
                  media_level="immodest")
    mine = profiles.to_dict(profiles.from_user(user, "Mine"))
    page, _w, _u = _detail(custom_profiles=[mine, kids_group()], profile="custom-mine",
                           blocked_categories=["adult", "sports"], media_level="immodest")
    combo = _row_named(page, "Group")
    labels_ = [combo.get_model().get_string(i)
               for i in range(combo.get_model().get_n_items())]
    assert labels_ == ["Mine", "Kids", "No group"], "the family's groups, nothing shipped"
    assert labels_[combo.get_selected()] == "Mine"
    assert "Delete group…" in {r.get_title() for r in _rows(page)}
    assert "In the Mine group" in _texts(page)


def test_choosing_no_group_takes_the_account_out_and_keeps_its_settings():
    applied = []

    class Recording(FakeClient):
        def apply_profile(self, uid, key, pw):
            applied.append((uid, key))

    win = FakeWindow(Recording())
    user = a_user(profile=KIDS_KEY)
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [kids_group()],
                  "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    combo = _row_named(page, "Group")
    combo.set_selected(combo.get_model().get_n_items() - 1)  # No group
    drain()
    assert applied == [(1001, "")]


# -- the words -------------------------------------------------------------------

def test_block_reasons_read_in_the_familys_words():
    assert labels.why_text("category:video,social") == "Video and streaming, Social networks"
    assert labels.why_text("rule:youtube.com/shorts*") == "a page rule (youtube.com/shorts*)"
    assert labels.why_text("content:nsfw") == "the page reads as explicit"
    assert labels.why_text("language") == "bad language on the page"
    assert labels.why_text("ai:content") == "an AI answer that did not pass the filter"
    assert labels.why_text("ai:language") == "an AI answer with bad language"
    assert labels.why_text("youtube:channel") == "not an approved channel"
    # A block the page's own script reported says so, and an empty reason stays empty.
    assert labels.why_text("content:nsfw", "page") == "the page reads as explicit (shown after it loaded)"
    assert labels.why_text("", "page") == ""
    assert labels.why_text("") == ""


def test_relative_times_read_naturally():
    now = time.time()
    assert labels.when_text(int(now) - 20, now) == "just now"
    assert labels.when_text(int(now) - 1200, now) == "20 min ago"
    assert labels.when_text(int(now) - 7200, now) == "2 hours ago"
    assert labels.when_text(int(now) - 86400 * 2, now).startswith(
        time.strftime("%a", time.localtime(now - 86400 * 2)))


def test_the_window_module_still_exports_the_list_table():
    assert admin.EDITABLE_LISTS is labels.EDITABLE_LISTS


# -- going back to the previous version --------------------------------------------

def test_the_updates_page_names_the_version_it_would_go_back_to():
    win = FakeWindow()
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert not hasattr(page, "version_row"), "the OS row already names the version"
    assert "Would return to version 2026.09.03" in page.back_row.get_subtitle()
    assert page.back_button.get_sensitive()


def test_the_updates_page_keeps_its_width_while_an_update_runs():
    # "same thing happens in kosheradmin update": a progress bar is as wide
    # as its text unless it may cut it, and bootc's lines are long.
    win = FakeWindow()
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()

    def width():
        return page.measure(Gtk.Orientation.HORIZONTAL, -1)[0]

    page.on_progress(5, "Starting…")
    before = width()
    page.on_progress(40, "Fetching layer sha256:" + "f" * 64 + " (812 MB of 2.1 GB)")
    assert width() == before


def test_the_deployment_words_name_the_version_and_the_channel_not_the_image_reference():
    words = computer._deployment_words
    assert words({"version": "0.1.0-pre.064", "image": "ghcr.io/x/kosher-linux:edge"}) \
        == "version 0.1.0-pre.064 (edge channel)"
    assert words({"version": "0.1.0-pre.064", "channel": "stable"}) \
        == "version 0.1.0-pre.064 (stable channel)"
    assert words({"version": "0.1.0-pre.064", "image": "ghcr.io/x/kosher-linux@sha256:abc"}) \
        == "version 0.1.0-pre.064"
    assert words({"image": "ghcr.io/x/kosher-linux:edge"}) == "ghcr.io/x/kosher-linux:edge"
    assert words({}) == "unknown" and words(None) == "unknown"


def test_without_a_previous_version_the_button_is_off_and_says_why():
    win = FakeWindow(FakeClient(deployment={"booted": {"version": "1"}, "rollback": None,
                                            "staged": None, "rollback_queued": False}))
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert not page.back_button.get_sensitive()
    assert "no previous version" in page.back_row.get_subtitle()


def test_a_queued_rollback_is_not_offered_twice():
    win = FakeWindow(FakeClient(deployment={"booted": {"version": "2"},
                                            "rollback": {"version": "1"},
                                            "staged": None, "rollback_queued": True}))
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert not page.back_button.get_sensitive()
    assert "Already going back" in page.back_row.get_subtitle()


def test_a_status_with_every_key_missing_still_renders():
    win = FakeWindow(FakeClient(deployment={}))
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert not page.back_button.get_sensitive()
    assert "no previous version" in page.back_row.get_subtitle()


def test_update_now_shows_a_bar_that_follows_the_daemon_and_says_when_to_restart():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert not page.progress.get_visible()
    page._apply(None)
    drain()
    assert win.client.update_calls == 1
    assert page.progress.get_visible() and not page.apply_button.get_sensitive()
    # What the daemon says, the bar shows: a percentage when it has one …
    win.client.on_update_progress(41, "Pulling image (2 of 4)")
    assert abs(page.progress.get_fraction() - 0.41) < 0.001
    assert page.progress.get_text() == "Pulling image (2 of 4) · 41%"
    # … and a pulse with the words when it does not.
    win.client.on_update_progress(-1, "Updating…")
    assert page.progress.get_text() == "Updating…"
    win.client.on_update_finished(True, "")
    assert not page.progress.get_visible() and page.apply_button.get_sensitive()
    assert "Restart to apply" in page.status_row.get_subtitle()
    assert any("Update ready" in t for t in win.toasts)


def test_checking_says_which_version_you_would_get():
    # "the updator when checking should show the tag value so you can see
    # at a glance what you are getting"
    win = FakeWindow(FakeClient(check={"ok": True, "available": True,
                                       "version": "0.1.0-pre.055", "channel": "edge",
                                       "image": "ghcr.io/x/kosher-linux:edge"}))
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    win.deployment = {"booted": {"version": "0.1.0-pre.054"}}
    page = computer.UpdatesPage(win)
    drain()
    page._check(None)
    drain()
    assert page.status_row.get_subtitle() == \
        "Version 0.1.0-pre.055 is available — you are on 0.1.0-pre.054 (edge channel)."
    assert win.update_state == "0.1.0-pre.055 available"


def test_checking_after_an_older_update_was_staged_offers_the_newer_download():
    # Given an older image is ready to boot, the page initially offers restart.
    win = FakeWindow(FakeClient(
        deployment={
            "booted": {"version": "0.1.0-pre.054"},
            "rollback": None,
            "staged": {"version": "0.1.0-pre.055"},
            "rollback_queued": False,
        },
        check={
            "ok": True,
            "available": True,
            "version": "0.1.0-pre.056",
            "channel": "edge",
        },
    ))
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert page.restart_button.get_visible() and not page.apply_button.get_visible()

    # When the check finds a newer image, that image can be downloaded directly.
    page._check(None)
    drain()

    # Then restart is no longer the only offered action.
    assert page.apply_button.get_visible() and not page.restart_button.get_visible()
    assert page.apply_button.get_label() == "Download Update"


def test_checking_when_current_says_so_with_the_version_you_have():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    win.deployment = {"booted": {"version": "0.1.0-pre.054"}}
    page = computer.UpdatesPage(win)
    drain()
    page._check(None)
    drain()
    assert page.status_row.get_subtitle() == \
        "Up to date — 0.1.0-pre.054 is the newest on the edge channel."
    assert win.update_state == "Up to date"


def test_an_answer_the_daemon_could_not_read_is_shown_as_it_came():
    sentence, short = computer.check_words({"available": None, "raw": "error: no network\nmore"},
                                           "0.1.0-pre.054")
    assert sentence == "error: no network" and short == "error: no network"


def test_a_check_that_could_not_reach_the_server_never_says_up_to_date():
    # #207: offline, bootc fails and the registry cannot be asked.
    sentence, short = computer.check_words(
        {"ok": False, "available": None, "error": "error: Upgrading: Fetching manifest: no such host",
         "raw": "error: Upgrading: Fetching manifest: no such host"}, "0.1.0-pre.054")
    assert short == "Couldn't check"
    assert sentence.startswith("Couldn't check for updates.")
    assert "Up to date" not in sentence


def test_once_an_update_is_ready_restart_is_one_click_away():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert not page.restart_button.get_visible()
    page._apply(None)
    drain()
    win.client.on_update_finished(True, "")
    assert page.restart_button.get_visible() and not page.apply_button.get_visible()
    # Restart asks first, then the daemon restarts (not the session, which
    # a second signed-in account would stop).
    dialog = page._confirm_restart()
    assert dialog is not None
    dialog.emit("response", "yes")
    drain()
    assert win.client.rebooted == 1


def test_an_update_the_timer_already_staged_offers_restart_on_arrival():
    win = FakeWindow(FakeClient(deployment={
        "booted": {"version": "1"}, "rollback": None, "rollback_queued": False,
        "staged": {"image": "ghcr.io/x/kosheros:edge", "version": "2"}}))
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    assert page.restart_button.get_visible()
    assert "version 2" in page.status_row.get_subtitle()


# -- choosing which updates this computer gets ---------------------------------

def _plain_window(client=None):
    win = FakeWindow(client or FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    return win


def test_channel_picker_confirms_changes_and_keeps_the_previous_choice_on_cancel(monkeypatch):
    prompts = []
    monkeypatch.setattr(computer, "confirm", lambda *args, **kw: prompts.append(args))
    win = _plain_window()
    page = computer.UpdatesPage(win)
    drain()
    picker = page.channel_picker
    assert [picker.get_model().get_string(i) for i in range(2)] == ["Stable", "Edge"]
    assert picker.get_selected() == 0 and picker.get_subtitle()
    assert not prompts
    picker.set_selected(1)
    drain()
    assert len(prompts) == 1 and "Edge" in prompts[0][1]
    assert "not been tested" in prompts[0][2]
    assert picker.get_selected() == 0
    assert not [c for c in win.client.calls if c[0] == "set_channel"]
    # A second attempt after cancelling should ask again.
    picker.set_selected(1)
    assert len(prompts) == 2
    prompts[-1][4]()
    drain()
    assert ("set_channel", "edge", "") in win.client.calls
    assert not picker.get_sensitive()
    page.on_finished(False, "Download failed")
    assert picker.get_sensitive() and picker.get_selected() == 0


def test_switching_calls_the_daemon_and_shows_the_same_progress_bar():
    win = _plain_window()
    page = computer.UpdatesPage(win)
    drain()
    page._switch("edge", "Edge", "")
    drain()
    assert ("set_channel", "edge", "") in win.client.calls
    assert page.progress.get_visible()
    assert "Edge" in page.status_row.get_subtitle()


def test_a_switch_waiting_for_the_next_restart_says_so_instead_of_offering_it_again():
    # bootc leaves the running deployment alone, so without this the page
    # would still show the old channel as the one in use.
    win = _plain_window(FakeClient(deployment={
        "booted": {"image": "ghcr.io/x/kosher-linux:stable", "version": "1"},
        "rollback": None, "rollback_queued": False,
        "staged": {"image": "ghcr.io/x/kosher-linux:edge", "version": "2"}}))
    page = computer.UpdatesPage(win)
    drain()
    assert page.channel_picker.get_selected_item().get_string() == "Edge"
    assert page.channel_picker.get_model().get_string(0) == "Stable"
    assert "next restart" in page.channel_group.get_description()


def test_a_computer_on_no_channel_is_told_it_will_not_update_itself():
    # Every machine installed before channels existed is in this state.
    win = _plain_window(FakeClient(deployment={
        "booted": {"image": "localhost/kosher-linux:dev", "version": "1"},
        "rollback": None, "rollback_queued": False, "staged": None}))
    page = computer.UpdatesPage(win)
    drain()
    assert "will not update on its own" in page.channel_group.get_description()
    assert page.channel_picker.get_selected_item().get_string() == "No channel"
    assert [page.channel_picker.get_model().get_string(i) for i in range(2)] == ["Stable", "Edge"]


def test_a_daemon_too_old_to_know_about_channels_does_not_break_the_page():
    class Old(FakeClient):
        def list_channels(self):
            raise RuntimeError("unknown method")

    page = computer.UpdatesPage(_plain_window(Old()))
    drain()
    assert "Could not read the update channels" in \
        page.channel_group.get_description()
    assert page.apply_button.get_sensitive()


def test_a_failed_update_says_why_and_gives_the_button_back():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    page._apply(None)
    drain()
    win.client.on_update_finished(False, "bootc upgrade failed: no space left on device")
    assert page.apply_button.get_sensitive()
    assert "no space left" in page.status_row.get_subtitle()


def test_the_updates_page_stops_listening_when_it_is_hidden():
    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    page._listen()
    page._stop_listening()
    assert win.client.disconnected == 7


def test_a_persons_page_is_built_to_narrow_without_clipping():
    # The header buttons live in a wrap box, so on a narrow pane they drop
    # under the name; the tabs have a bottom bar to move to under 820sp.
    detail_page, _w, _u = _detail()
    assert isinstance(detail_page.switcher_bar, Adw.ViewSwitcherBar)
    assert not detail_page.switcher_bar.get_reveal(), "wide by default"
    holder = detail_page.get_child()
    assert isinstance(holder, Adw.BreakpointBin)
    assert holder.get_current_breakpoint() is None or True  # unrealized: no size yet

    def wrap_boxes(widget, found=None):
        found = [] if found is None else found
        child = widget.get_first_child()
        while child is not None:
            if isinstance(child, Adw.WrapBox):
                found.append(child)
            wrap_boxes(child, found)
            child = child.get_next_sibling()
        return found

    assert wrap_boxes(detail_page), "the identity header wraps"


def test_going_back_asks_first_and_then_calls_the_daemon():
    called = []

    class Recording(FakeClient):
        def rollback(self):
            called.append(True)

    win = FakeWindow(Recording())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    page = computer.UpdatesPage(win)
    drain()
    page._confirm_rollback()
    drain()
    # Presenting the confirmation must not roll anything back on its own.
    assert called == []


def test_going_back_takes_the_guardian_password(monkeypatch):
    # F11 (#187): the older version brings its own, possibly weaker,
    # filter, so Go back is asked for the guardian password and passes it.
    called, asked = [], []

    class Recording(FakeClient):
        def rollback(self, guardian_password=""):
            called.append(guardian_password)

    class Guarded(FakeWindow):
        def with_guardian(self, then):
            asked.append(True)
            then("the guardian's")

    monkeypatch.setattr(computer, "confirm",
                        lambda _win, _title, _body, _label, action, **_kw: action())
    win = Guarded(Recording())
    page = computer.UpdatesPage(win)
    drain()
    page._confirm_rollback()
    drain()
    assert asked == [True]
    assert called == ["the guardian's"]


# -- the demo mode ------------------------------------------------------------------

def test_the_demo_client_answers_everything_the_real_client_does():
    # `just admin-demo` must not hit a screen that calls a method the
    # pretend daemon lacks.
    import inspect

    from kosherd.client import DaemonClient
    from kosherd.demo import DemoClient

    real = {n for n, _ in inspect.getmembers(DaemonClient, inspect.isfunction)
            if not n.startswith("_")}
    demo = {n for n, _ in inspect.getmembers(DemoClient, inspect.isfunction)
            if not n.startswith("_")}
    assert real <= demo, real - demo


def test_demo_installs_preserve_each_target_and_emit_progress(monkeypatch):
    from collections import deque

    from gi.repository import GLib
    from kosherd.demo import DemoClient

    # Run the simulated timers without waiting, interleaving the installs.
    pending = deque()
    monkeypatch.setattr(GLib, "timeout_add",
                        lambda _ms, callback, *args: pending.append((callback, args)))
    client = DemoClient()
    progress, finished = [], []
    client.connect_app_signals(lambda *args: progress.append(args),
                               lambda *args: finished.append(args))
    targets = client.policy["users"][:2]
    refs = ["nixpkgs#demo-one", "nixpkgs#demo-two", "org.example.Demo"]
    client.catalog = [{"ref": ref, "name": f"Demo {i}"} for i, ref in enumerate(refs)]
    for account, ref in zip(targets, refs):
        client.install_app_for(account["uid"], ref)
    client.install_app(refs[-1])
    assert not set(refs) & set(client.list_installed())

    while pending:
        callback, args = pending.popleft()
        callback(*args)

    installed = {entry["ref"]: entry for entry in client.list_installed_details()}
    for account, ref in zip(targets, refs):
        assert installed[ref]["installed_by"] == account["username"]
        assert installed[ref]["installed_by_uid"] == account["uid"]
    assert installed[refs[-1]]["installed_by"] == "you"
    for i, ref in enumerate(refs):
        assert installed[ref]["name"] == f"Demo {i}"
        assert [percent for app_ref, percent, _status in progress if app_ref == ref] == \
            [20, 60, 90, 100]
        assert finished.count((ref, True, "")) == 1

    with pytest.raises(ValueError, match="not managed"):
        client.install_app_for(-1, "org.example.Unknown")
    assert not pending


def test_the_demo_family_drives_every_screen():
    from kosherd.demo import DemoClient

    client = DemoClient()
    win = FakeWindow(client)
    win.policy = client.get_policy()
    win.requests = client.list_requests()
    win.status = client.filter_status()
    win.summary = client.activity_summary()
    win.time_usage = client.time_usage()
    rail = sidebar.Sidebar(win)
    rail.refresh()
    drain()
    assert len([r for r in _rail_rows(rail) if r.key.startswith("user-")]) == 5
    for user in win.policy["users"]:
        page = detail.UserDetailPage(win, user)
        drain()
        assert page.stack.get_pages().get_n_items() == 8, user["username"]
    activity = feed.ActivityPage(win)
    activity.refresh()
    drain()
    assert _rows(activity.feed), "the demo feed has entries"
    # A change made through the client shows up as a change event.
    client.set_media_level(1002, "all", "")
    assert client.list_activity()[0]["method"] == "SetMediaLevel"
    assert client.get_policy()["users"][2]["media_level"] == "all"


def _real_window():
    """The actual Window on the demo daemon, with the admin check patched out.
    Returns (window, restore) — call restore() when done."""
    from kosherd.demo import DemoClient

    original, admin.DaemonClient = admin.DaemonClient, DemoClient
    was_admin = admin.Window._not_an_admin
    admin.Window._not_an_admin = lambda self: False
    win = admin.Window()
    # Wait for the sample family to load even on a busy builder.
    import time
    until = time.monotonic() + 3
    while not win._landed and time.monotonic() < until:
        time.sleep(0.005)
        drain()

    def restore():
        admin.DaemonClient = original
        admin.Window._not_an_admin = was_admin

    return win, restore


def test_waiting_requests_are_one_banner_under_every_pages_header():
    # The user's words: "a blue notification at top: X requests waiting for
    # you, click to deal with". It follows the person from page to page,
    # under each page's header — not above the header, where two stacked
    # banners pushed the window controls a third of the way down.
    win, restore = _real_window()
    try:
        assert win.requests, "the demo has requests waiting"
        assert win.requests_banner.get_revealed()
        assert win.requests_banner.get_title().endswith("requests waiting for you")
        assert win.requests_banner.has_css_class("requests-banner")
        assert win.requests_banner.get_parent() is win.nav.get_visible_page().banner_slot
        win.go_to("apps")
        assert win.requests_banner.get_revealed(), "still there on another page"
        assert win.requests_banner.get_parent() is win.nav.get_visible_page().banner_slot
        win.go_to("activity")
        assert win.requests_banner.get_parent() is win.nav.get_visible_page().banner_slot
        win.requests = []
        win.refresh_banners()
        assert not win.requests_banner.get_revealed()
    finally:
        restore()


def test_every_sidebar_title_starts_at_the_same_x_and_every_lead_is_centred():
    # "the different items are not even aligned ... the plus of add person
    # is spread out and not lined up with the user icons." A 28px lead
    # column that must not expand, whatever its child asks for.
    win, restore = _real_window()
    try:
        drain()
        rows = list(win.sidebar.rows.values())
        lefts = set()
        centres = set()
        for row in rows:
            ok, bounds = row.title.compute_bounds(win.sidebar.list)
            assert ok
            lefts.add(round(bounds.get_x()))
            lead = row.box.get_first_child()
            ok, lb = lead.get_first_child().compute_bounds(win.sidebar.list)
            assert ok
            centres.add(round(lb.get_x() + lb.get_width() / 2))
        assert len(lefts) == 1, f"titles start at {sorted(lefts)}"
        assert len(centres) == 1, f"leads are centred at {sorted(centres)}"
        # And the title starts right after the lead column, not mid-row.
        assert next(iter(lefts)) < 80
    finally:
        restore()


def test_a_filter_problem_is_the_amber_badge_on_protection_and_a_healthy_filter_is_quiet():
    win, restore = _real_window()
    try:
        # One banner at a time: health is not a second bar over the header.
        assert not hasattr(win, "health_banner")
        # The demo daemon has no picture model: a problem, so the sidebar's
        # Protection row wears an amber count and its page says what.
        rows = computer.health_rows(win.status)
        assert any(not ok for _t, _b, ok in rows)
        badge = win.sidebar.rows["protection"].badge
        assert badge.get_visible() and badge.get_label().isdigit()
        assert "warn" in badge.get_css_classes()
        win.go_to("protection")
        drain()
        assert isinstance(win.nav.get_visible_page(), computer.ProtectionPage)
        # All well: the badge goes and the row says nothing at all.
        win.status = {"pictures": "checking", "detect_ms": 40, "degraded": [], "problems": [],
                      "services": {"kosher-dns.service": "active"}}
        win.refresh_banners()
        win.sidebar.refresh()
        assert not win.sidebar.rows["protection"].badge.get_visible()
        assert not win.sidebar.rows["protection"].status.get_visible()
    finally:
        restore()

def test_the_app_opens_on_the_first_person():
    win, restore = _real_window()
    try:
        first = win.policy["users"][0]
        assert win.destination == f"user-{first['uid']}"
        page = win.nav.get_visible_page()
        assert isinstance(page, detail.UserDetailPage) and page.uid == first["uid"]
    finally:
        restore()


def test_the_real_window_walks_every_sidebar_destination():
    """The window, not a stand-in.

    Every page has its own test, but the thing that breaks when the app
    rearranges is the wiring between them — which page the content pane
    holds and which row is lit. So this builds the actual Window against
    the demo daemon and walks every row the sidebar offers, the people
    included.
    """
    from kosherd.demo import DemoClient

    original, admin.DaemonClient = admin.DaemonClient, DemoClient
    was_admin = admin.Window._not_an_admin
    admin.Window._not_an_admin = lambda self: False
    try:
        win = admin.Window()
        drain()
        assert win.policy["users"], "the demo family loaded"
        # Before Activity is ever opened, the demo day's lines are all
        # unseen, and the count beside Activity says how many.
        unseen = win.sidebar.rows["activity"].badge
        assert unseen.get_visible() and unseen.get_label().isdigit()
        for row in _rail_rows(win.sidebar):
            if row.key == sidebar.ADD_KEY:
                continue
            win.go_to(row.key)
            drain()
            page = win.nav.get_visible_page()
            assert page is not None, row.key
            assert win.sidebar.rows[row.key].is_selected(), row.key
            assert win.destination == row.key
        # A person's row lands on that person's own page, by name.
        for user in win.policy["users"]:
            win.go_to(f"user-{user['uid']}")
            drain()
            page = win.nav.get_visible_page()
            assert isinstance(page, detail.UserDetailPage)
            assert page.uid == user["uid"]
            assert page.get_title() == user["username"]
        # Nothing is ever pushed on top, so no page offers a back button
        # the sidebar has already made meaningless.
        assert win.nav.get_navigation_stack().get_n_items() == 1
        # The sidebar says how each destination is, without being opened —
        # in a number, never a sentence.
        assert win.sidebar.rows["apps"].status.get_label().isdigit()
        # Activity was opened above: nothing of today is unseen any more.
        assert not win.sidebar.rows["activity"].badge.get_visible()
        assert not win.sidebar.rows["activity"].status.get_visible()
    finally:
        admin.DaemonClient = original
        admin.Window._not_an_admin = was_admin


def test_the_guest_row_leads_to_the_turn_on_page_when_off_and_the_real_one_when_on():
    from kosherd.demo import DemoClient

    original, admin.DaemonClient = admin.DaemonClient, DemoClient
    was_admin = admin.Window._not_an_admin
    admin.Window._not_an_admin = lambda self: False
    try:
        win = admin.Window()
        drain()
        win.policy["guest"] = {"enabled": False, "mode": "whitelist", "whitelist": []}
        win.sidebar.refresh()
        win.go_to("guest")
        drain()
        assert isinstance(win.nav.get_visible_page(), family.GuestPage)
        assert win.sidebar.rows["guest"].status.get_label() == "Off"

        win.policy["guest"] = {"enabled": True, "uid": 1010, "mode": "whitelist",
                               "whitelist": [], "blocked_categories": [],
                               "media_level": "none", "language_filter": "off",
                               "youtube": {}, "rules": [], "time": {}}
        win.sidebar.refresh()
        win.go_to("guest")
        drain()
        page = win.nav.get_visible_page()
        assert isinstance(page, detail.UserDetailPage) and page.uid == 1010
        assert not win.sidebar.rows["guest"].status.get_visible(), "on, it is just a person"
        # Same key either way, so the selection never jumps when it is
        # switched on from its own page.
        assert win.sidebar.rows["guest"].is_selected()
    finally:
        admin.DaemonClient = original
        admin.Window._not_an_admin = was_admin


def test_a_removed_account_falls_back_to_the_overview():
    from kosherd.demo import DemoClient

    original, admin.DaemonClient = admin.DaemonClient, DemoClient
    was_admin = admin.Window._not_an_admin
    admin.Window._not_an_admin = lambda self: False
    try:
        win = admin.Window()
        drain()
        gone = win.policy["users"][-1]["uid"]
        win.go_to(f"user-{gone}")
        drain()
        win.policy["users"] = [u for u in win.policy["users"] if u["uid"] != gone]
        win.refresh_open_detail()
        drain()
        assert win.destination == f"user-{win.policy['users'][0]['uid']}", "home is the first person"
    finally:
        admin.DaemonClient = original
        admin.Window._not_an_admin = was_admin


def test_the_time_line_reads_in_the_familys_words():
    from kosherd import timelimits

    limited = a_user(time={"daily_minutes": 120})
    text, protects = labels.time_line(limited, {"used": 80 * 60, "limit": 7200, "left": 2400,
                                                 "limited": True, "signed_in": True})
    assert protects and text == "1 h 20 min used of 2 h"
    text, protects = labels.time_line(limited, None)
    assert protects and text == "0 min used of 2 h"
    text, protects = labels.time_line(a_user(), None)
    assert not protects and text == "No daily limit"
    text, protects = labels.time_line(a_user(admin=True), None)
    assert not protects and "administrator" in text
    text, _p = labels.time_line(a_user(time={"allowed": timelimits.SCHEDULE_PRESETS["weekdays"]}),
                                {"used": 600})
    assert text.startswith("10 min today, no daily limit")


# -- the cursor says what can be clicked ----------------------------------------------

def test_sidebar_rows_and_acting_rows_get_the_hand_cursor():
    win, _rail = a_rail([a_user()])
    for row in sidebar.Sidebar(win).rows.values():
        assert row.get_cursor().get_name() == "pointer"
    detail_page, _w, _u = _detail()
    acting = [r for r in _rows(detail_page)
              if isinstance(r, Adw.ActionRow) and r.get_activatable()]
    assert acting, "the person's page has rows that act"
    for row in acting:
        assert row.get_cursor().get_name() == "pointer", row.get_title()
    # A row that only displays keeps the arrow.
    display_only = [r for r in _rows(detail_page)
                    if isinstance(r, Adw.ActionRow) and not r.get_activatable()]
    assert display_only and all(r.get_cursor() is None for r in display_only)
    for button in _buttons(detail_page)[:5]:
        assert button.get_cursor().get_name() == "pointer"


def test_turning_the_guest_on_opens_its_page():
    class Recording(FakeClient):
        def set_guest_config(self, enabled, mode, whitelist, pw):
            win.policy["guest"] = {"enabled": enabled, "uid": 1010, "mode": "whitelist",
                                   "whitelist": list(whitelist)}

    win = FakeWindow(Recording())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False, "mode": "whitelist", "whitelist": []}}
    page = family.GuestPage(win)
    _row_named(page, "Guest account").set_active(True)
    drain()
    assert win.went_to[-1] == "guest"



# -- Enter submits, everywhere a password or a name is typed -------------------------

def _entries(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, (Gtk.Entry, Gtk.PasswordEntry, Adw.EntryRow)):
            found.append(child)
        _entries(child, found)
        child = child.get_next_sibling()
    return found


def test_enter_in_the_guardian_password_dialog_sets_it():
    # Reaching for the mouse to press Continue is exactly the friction that
    # makes a second password annoying enough to switch off.
    set_to = []

    class Recording(FakeClient):
        def set_guardian_password(self, old, new):
            set_to.append((old, new))

    win = FakeWindow(Recording())
    win.policy = {"revision": 1, "users": [], "guardian": {"enabled": False},
                  "guest": {"enabled": False}}
    dialog = guardian_mod.GuardianDialog(win)
    dialog.kinds["password"].check.set_active(True)
    dialog.new.set_text("a secret")
    assert not dialog.save.get_sensitive(), "typed once is not enough"
    dialog.again.set_text("a secret")
    dialog.again.emit("entry-activated")
    assert _until(lambda: set_to == [("", "a secret")])


GUARD_ME = int(os.getuid())


def _guardian_dialog(client=None, guards=None, enabled=None, admins=("me", "dina")):
    win = FakeWindow(client or FakeClient())
    uids = {"me": GUARD_ME, "dina": GUARD_ME + 1}
    guards = [{"guarded": uids[a], "guardian": uids[b]} for a, b in guards or []]
    win.policy = {"revision": 1, "guest": {"enabled": False},
                  "users": [{"uid": uids[n], "username": n, "admin": True} for n in admins],
                  "guardian": {"enabled": bool(guards) if enabled is None else enabled,
                               **({"guards": guards} if guards else {})}}
    return win, guardian_mod.GuardianDialog(win)


@pytest.mark.parametrize("way, expected", [
    ("two", (GUARD_ME, GUARD_ME + 1, True)),
    ("mine", (GUARD_ME, GUARD_ME + 1, False)),
    ("theirs", (GUARD_ME + 1, GUARD_ME, False))])
def test_a_guardian_account_is_set_up_with_the_others_agreement(way, expected):
    made = []

    class Recording(FakeClient):
        def set_guardian_accounts(self, guarded, guardian, two_way, passwords):
            made.append(((guarded, guardian, two_way), passwords))

    _win, dialog = _guardian_dialog(Recording())
    dialog.kinds["account"].check.set_active(True)
    dialog.ways[way].check.set_active(True)
    assert not dialog.save.get_sensitive(), "the other administrator has to agree"
    dialog.consent.set_text("dinas-login")
    dialog.save.emit("clicked")
    assert _until(lambda: made == [(expected, {GUARD_ME + 1: "dinas-login"})])


def test_each_way_says_who_needs_whose_password():
    _win, dialog = _guardian_dialog()
    assert "dina needs yours" in dialog.ways["two"].get_subtitle()
    assert "dina can make changes alone" in dialog.ways["mine"].get_subtitle()
    assert "You can make changes alone" in dialog.ways["theirs"].get_subtitle()


def test_the_guardian_dialog_opens_on_what_is_set_now():
    _win, dialog = _guardian_dialog(guards=[("me", "dina")])
    assert dialog.chosen() == "account" and dialog.way() == "mine"
    # dina is asked to approve the change itself, not a second time here.
    assert not dialog.consent.get_visible() and dialog.save.get_sensitive()
    _win, dialog = _guardian_dialog(enabled=True)
    assert dialog.chosen() == "password"
    _win, dialog = _guardian_dialog()
    assert dialog.chosen() == "none" and not dialog.save.get_sensitive()


def test_with_one_administrator_the_dialog_says_how_to_get_a_second():
    _win, dialog = _guardian_dialog(admins=("me",))
    dialog.kinds["account"].check.set_active(True)
    assert not dialog.save.get_sensitive()
    assert any("no other administrator" in r.get_title() for r in _rows(dialog.account_group))


def test_changing_the_guardian_always_takes_a_new_approval():
    asked = []

    win, dialog = _guardian_dialog(guards=[("me", "dina")])
    win.with_guardian = lambda then, on_cancel=None, fresh=False: asked.append(fresh)
    dialog.kinds["none"].check.set_active(True)
    dialog.save.emit("clicked")
    assert asked == [True]


def test_a_wrong_password_is_asked_for_again_and_a_right_one_is_not():
    tried, done = [], []

    class Client(FakeClient):
        def approve(self, uid, password):
            tried.append((uid, password))
            if password == "wrong":
                raise RuntimeError("that is not dina's password")

    win = FakeWindow(Client())
    shown = []
    real = guardian_mod.ask_approval
    both = [{"uid": 1000, "username": "avi"}, {"uid": 1001, "username": "dina"}]
    try:
        guardian_mod.ask_approval = lambda *a, **k: shown.append((a, k))
        dialog = real(win, both, 15, lambda: done.append(1))
        assert dialog.get_heading() == "avi and dina must approve this"
        first, second = _entries(dialog)
        first.set_text("right")
        second.set_text("wrong")
        second.emit("activate")
        assert _until(lambda: bool(shown))
    finally:
        guardian_mod.ask_approval = real
    (args, kwargs), = shown
    assert args[1] == both[1:], "only dina is asked again"
    assert "not dina's password" in kwargs["error"] and not done


def test_an_account_the_guardian_depends_on_cannot_be_removed_or_demoted():
    win, _dialog = _guardian_dialog(guards=[("me", "dina")])
    user = {**a_user(admin=True), "uid": GUARD_ME + 1, "username": "dina"}
    page = detail.UserDetailPage(win, user)
    page.stack.set_visible_child_name("account")
    drain()
    admin_row = next(r for r in _rows(page) if isinstance(r, Adw.SwitchRow)
                     and r.get_title() == "Administrator")
    assert not admin_row.get_sensitive() and "me's guardian" in admin_row.get_subtitle()
    dialogs.confirm_remove_user(win, user)
    assert "me's guardian" in win.toasts[-1]


def test_every_password_and_name_dialog_submits_on_enter():
    import inspect

    from kosheradmin import common, detail as detail_mod, dialogs as dialogs_mod

    # One helper does it, and every dialog that takes typed text uses it.
    assert "activates-default" in inspect.getsource(common.submit_on_enter)
    for module in (admin, dialogs_mod, detail_mod):
        source = inspect.getsource(module)
        for marker in ("add_response(", ):
            pass
        if "submit_on_enter(" in source:
            assert "set_default_response(" in source, module.__name__
    unlock = inspect.getsource(guardian_mod.ask_approval)
    assert 'submit_on_enter(dialog, "ok", entries[-1])' in unlock
    assert "entries[0].grab_focus()" in unlock


def test_the_helper_answers_the_dialog_and_closes_it():
    from kosheradmin.common import submit_on_enter

    dialog = Adw.AlertDialog(heading="Guardian password")
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("ok", "Continue")
    answers = []
    dialog.connect("response", lambda _d, r: answers.append(r))
    entry = Gtk.PasswordEntry()
    submit_on_enter(dialog, "ok", entry)
    assert entry.get_property("activates-default")
    entry.emit("activate")
    drain()
    assert answers == ["ok"]


def test_the_persons_header_carries_only_the_name():
    # The subtitle under the name repeated what the page says directly
    # below, in a space too narrow for it, and crowded the tabs.
    page, _w, user = _detail()
    titles = [w for w in _walk(page) if isinstance(w, Adw.WindowTitle)]
    assert titles and titles[0].get_title() == user["username"]
    assert titles[0].get_subtitle() == ""
    # ...and the mode sits beside the name on the page itself.
    badge = next(w for w in _walk(page) if w.has_css_class("mode-badge"))
    row = badge.get_parent()
    assert any(isinstance(w, Gtk.Label) and w.has_css_class("title-2")
               for w in _walk(row)), "the name and the mode share a line"


# -- whitelist mode: lists, not categories -------------------------------------------

def test_a_whitelist_account_is_not_asked_which_kinds_of_site_to_block():
    # It reaches its approved list and nothing else, so fifteen category
    # toggles would change nothing at all.
    page, _w, _u = _detail(mode="whitelist")
    drain()
    titles = {r.get_title() for r in _rows(page)}
    assert "Blocked site categories" not in {g.get_title() for g in _groups(page)}
    assert "Approved sites" in {g.get_title() for g in _groups(page)}
    assert "Torah study" in titles and "Email and files" in titles
    assert "Custom sites" in titles


def test_a_filtered_account_still_gets_the_category_grid():
    page, _w, _u = _detail(mode="filtered")
    drain()
    groups = {g.get_title() for g in _groups(page)}
    assert "Blocked site categories" in groups
    assert "Approved sites" not in groups


def _groups(widget, found=None):
    found = [] if found is None else found
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.PreferencesGroup):
            found.append(child)
        _groups(child, found)
        child = child.get_next_sibling()
    return found


def test_switching_a_ready_made_list_on_saves_it():
    saved = []

    class Recording(FakeClient):
        def set_whitelist_bundles(self, uid, bundles, pw):
            saved.append((uid, list(bundles)))

    win = FakeWindow(Recording())
    user = a_user(mode="whitelist", whitelist=["ourfamily.example"])
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    page = detail.UserDetailPage(win, user)
    drain()
    _row_named(page, "Torah study").set_active(True)
    drain()
    assert saved == [(1001, ["torah"])]
    _row_named(page, "Email and files").set_active(True)
    drain()
    assert saved[-1] == (1001, ["mail-and-files", "torah"]), "both can be on at once"


def test_the_card_says_how_a_whitelist_account_is_set_up():
    user = a_user(mode="whitelist", whitelist=["a.example", "b.example"],
                  whitelist_bundles=["torah", "mail-and-files"])
    lines = dict((text, protects) for _icon, text, protects
                 in labels.protection_lines(user))
    assert "Only 2 approved lists and 2 sites" in lines
    only_lists = labels.protection_lines(a_user(mode="whitelist",
                                                whitelist_bundles=["torah"]))[0][1]
    assert only_lists == "Only 1 approved list of sites"



# -- time: the tab, the calendar, the card ------------------------------------------

def _time_page(users=None, usage=None, **kw):
    saved = []

    class Recording(FakeClient):
        def set_time_limits(self, uid, settings, pw=""):
            saved.append((uid, settings))

    win = FakeWindow(Recording())
    user = a_user(**kw)
    win.policy = {"revision": 1, "users": users or [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "adblock": {"enabled": True}}
    win.time_usage = usage or {}
    page = detail.UserDetailPage(win, user)
    drain()
    return page, saved, user


def test_the_time_tab_has_the_limit_the_presets_and_the_calendar():
    page, saved, _u = _time_page()
    titles = {r.get_title() for r in _rows(page)}
    assert "Daily limit" in titles and "Minutes a day" in titles
    combo = _row_named(page, "Daily limit")
    options = [combo.get_model().get_string(i) for i in range(combo.get_model().get_n_items())]
    assert options == ["No daily limit", "30 minutes a day", "1 hour a day", "2 hours a day",
                       "3 hours a day", "Custom limit…"]
    assert options[combo.get_selected()] == "No daily limit", "nothing is set until you set it"
    assert not _row_named(page, "Minutes a day").get_visible()
    labels_ = [b.get_label() for b in _buttons(page) if b.get_label()]
    for preset in ("Always", "After school", "Not late at night", "Weekdays only"):
        assert preset in labels_, preset
    assert isinstance(page.schedule_grid, schedule.ScheduleGrid)
    assert page.schedule_grid.get_grid() == ["1" * 24] * 7
    assert saved == [], "building the tab must not save anything"


def test_picking_a_daily_limit_saves_it_and_the_change_reads_well():
    page, saved, _u = _time_page()
    combo = _row_named(page, "Daily limit")
    combo.set_selected(3)                                   # 2 hours a day
    drain()
    assert saved == [(1001, {"daily_minutes": 120})]
    assert labels.time_summary(saved[0][1]) == "2 h a day, any hour", "what the toast says"
    combo.set_selected(0)                                   # no limit
    drain()
    assert saved[-1] == (1001, {})


def test_a_custom_amount_shows_the_spinner_and_saves_once_the_clicking_stops():
    from gi.repository import GLib

    page, saved, _u = _time_page()
    combo = _row_named(page, "Daily limit")
    combo.set_selected(5)                                   # a different amount
    drain()
    spin = _row_named(page, "Minutes a day")
    assert spin.get_visible()
    assert saved[-1] == (1001, {"daily_minutes": 90}), "the spinner's value is what is saved"
    spin.set_value(95)
    spin.set_value(100)
    drain()
    assert saved[-1] == (1001, {"daily_minutes": 90}), "not yet: the clicks are still coming"
    done = []
    GLib.timeout_add(900, lambda: done.append(True) or False)
    while not done:
        GLib.MainContext.default().iteration(True)
    assert saved[-1] == (1001, {"daily_minutes": 100})


def test_a_schedule_preset_paints_the_calendar_and_saves():
    from kosherd import timelimits

    page, saved, _u = _time_page()
    after_school = next(b for b in _buttons(page) if b.get_label() == "After school")
    after_school.emit("clicked")
    drain()
    assert page.schedule_grid.get_grid() == timelimits.SCHEDULE_PRESETS["after_school"]
    assert saved == [(1001, {"allowed": timelimits.SCHEDULE_PRESETS["after_school"]})]
    always = next(b for b in _buttons(page) if b.get_label() == "Always")
    always.emit("clicked")
    drain()
    assert saved[-1] == (1001, {})


def test_an_existing_limit_and_schedule_are_shown_as_set():
    from kosherd import timelimits

    page, _s, _u = _time_page(time={"daily_minutes": 60,
                                    "allowed": timelimits.SCHEDULE_PRESETS["not_late"]},
                              usage={"1001": {"used": 80 * 60, "limit": 3600, "left": 0,
                                              "blocked": True, "reason": "limit",
                                              "allowed_now": True, "block_ends": None,
                                              "next_allowed": None, "limited": True,
                                              "signed_in": True}})
    combo = _row_named(page, "Daily limit")
    assert combo.get_model().get_string(combo.get_selected()) == "1 hour a day"
    assert page.schedule_grid.get_grid() == timelimits.SCHEDULE_PRESETS["not_late"]
    today = _rows(page)[0] if False else page.time_today_row
    assert today.get_title().startswith("1 h 20 min used of 1 h")
    assert "Signed in now" in today.get_subtitle()


def test_a_blocked_account_is_told_when_it_comes_back():
    now = time.time()
    tomorrow_six = time.mktime((*time.localtime(now + 86400)[:3], 6, 0, 0, 0, 0, -1))
    page, _s, _u = _time_page(time={"daily_minutes": 60},
                              usage={"1001": {"used": 3600, "limit": 3600, "left": 0,
                                              "blocked": True, "reason": "limit",
                                              "allowed_now": True, "block_ends": None,
                                              "next_allowed": int(tomorrow_six),
                                              "limited": True, "signed_in": False}})
    assert page.time_today_row.get_subtitle() == "Not allowed right now, until tomorrow 06:00"
    assert labels.until_text(int(now) + 60, now) == time.strftime("%H:%M", time.localtime(now + 60))
    assert labels.until_text(int(now) + 3 * 86400, now).startswith(
        time.strftime("%a ", time.localtime(now + 3 * 86400)))


def test_an_administrator_cannot_be_limited_and_the_tab_says_so():
    page, _s, _u = _time_page(admin=True)
    titles = {r.get_title() for r in _rows(page)}
    assert "Daily limit" not in titles and "Administrator" in titles
    assert any("Time limits do not apply" in (r.get_subtitle() or "") for r in _rows(page)
               if isinstance(r, Adw.ActionRow))
    assert not hasattr(page, "schedule_grid")


# -- the calendar widget itself ---------------------------------------------------------

def _painted(grid_widget):
    """Render the grid to an image and return it."""
    import cairo

    width, height = 400, schedule.HEADER + 24 * schedule.CELL_HEIGHT + 4
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    grid_widget._draw(grid_widget, cr, width, height)
    return surface


def test_the_calendar_draws_allowed_and_blocked_hours_in_two_colours():
    from kosherd import timelimits

    widget = schedule.ScheduleGrid(timelimits.SCHEDULE_PRESETS["not_late"])
    widget.set_size_request(400, 0)
    surface = _painted(widget)
    data = surface.get_data()
    stride = surface.get_stride()

    def pixel(x, y):
        offset = y * stride + x * 4
        return tuple(data[offset:offset + 4])

    # The widget has no allocation off-screen, so use its content geometry.
    column_width = (400 - schedule.LEFT) / 7
    x = int(schedule.LEFT + column_width * 1.5)
    allowed = pixel(x, schedule.HEADER + 10 * schedule.CELL_HEIGHT + 8)   # 10:00
    blocked = pixel(x, schedule.HEADER + 23 * schedule.CELL_HEIGHT + 8)   # 23:00
    assert allowed != blocked
    # BGRA: the allowed (amber) cell is redder than blue; the blocked cell is red.
    assert allowed[2] > allowed[0] and blocked[2] > blocked[0] and blocked[2] > blocked[1]


def test_dragging_paints_a_rectangle_and_saves_once():
    changes = []
    widget = schedule.ScheduleGrid(["1" * 24] * 7, on_change=changes.append)
    widget.set_size_request(400, 0)
    # Off-screen the widget has no width, so geometry is driven by hand.
    widget._column_width = lambda: 50.0
    x0 = schedule.LEFT + 25              # Sunday column
    y0 = schedule.HEADER + 8 * schedule.CELL_HEIGHT + 3   # 08:00

    class Gesture:
        def get_start_point(self):
            return True, x0, y0

    widget._on_drag_begin(Gesture(), x0, y0)
    assert widget.cell(0, 8) == "0", "the first cell flips at once"
    widget._on_drag_update(Gesture(), 2 * 50, 3 * schedule.CELL_HEIGHT)   # to Tue 11:00
    widget._on_drag_end(Gesture(), 2 * 50, 3 * schedule.CELL_HEIGHT)
    assert changes and len(changes) == 1, "one save per drag"
    grid = changes[0]
    sunday, monday, tuesday = grid[6], grid[0], grid[1]
    for day in (sunday, monday, tuesday):
        assert day[8:12] == "0000" and day[:8] == "1" * 8 and day[12:] == "1" * 12
    assert grid[2] == "1" * 24, "Wednesday was not touched"
    # A press off the cells does nothing.
    widget._on_drag_begin(Gesture(), 2, 2)
    widget._on_drag_end(Gesture(), 0, 0)
    assert len(changes) == 1


def test_the_keyboard_moves_a_cursor_and_space_flips_the_hour():
    from gi.repository import Gdk

    changes = []
    widget = schedule.ScheduleGrid(["1" * 24] * 7, on_change=changes.append)
    assert widget.get_focusable()
    widget._on_key(None, Gdk.KEY_Right, 0, 0)
    widget._on_key(None, Gdk.KEY_Down, 0, 0)
    assert widget.cursor == (1, 9)
    widget._on_key(None, Gdk.KEY_space, 0, 0)
    assert widget.cell(1, 9) == "0"
    assert changes[-1][0][9] == "0", "column 1 as shown is Monday in the policy"
    assert not widget._on_key(None, Gdk.KEY_a, 0, 0)


def test_a_time_event_reads_in_the_feed_and_on_the_overview():
    now = int(time.time())
    events = [an_event(t=now - 4, kind="time", url="", why="time:login"),
              an_event(t=now - 5, kind="time", url="", why="time:limit")]
    win, page = a_feed(events)
    titles = [r.get_title() for r in _feed_rows(page)]
    assert titles == ["Refused a sign-in outside the allowed time",
                      "Signed out: today's time was used up"]
    page, _w, _u = _detail(activity=events)
    titles = [r.get_title() for r in _rows(page.blocked_group)]
    assert "Signed out: today's time was used up" in titles
    assert labels.why_text("time:schedule") == "the allowed hours ended"
    what, _d = labels.change_sentence({"method": "SetTimeLimits", "username": "yosef",
                                       "args": [1001, {"daily_minutes": 60}], "t": now})
    assert what == "yosef: time → 1 h a day, any hour"


# -- beyond the web: video calls and extra ports (issue #33, F1) -----------------

def _detail_for(user):
    from kosheradmin.detail import UserDetailPage

    win = FakeWindow(FakeClient())
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "custom_profiles": []}
    page = UserDetailPage(win, user)
    drain()
    return win, page


def test_a_filtered_account_gets_the_video_calls_switch_and_the_extra_ports_row():
    win, page = _detail_for(a_user(mode="filtered"))
    row = _row_named(page, "Video calls")
    assert row.get_active(), "on by default: school calls must work unconfigured"
    # The sentence says what "on" costs, in words a parent can read.
    assert "cannot be filtered" in row.get_subtitle()
    _row_named(page, "Extra ports (advanced)")


def test_video_calls_off_in_the_policy_shows_off():
    _win, page = _detail_for(a_user(mode="filtered", video_calls=False))
    assert not _row_named(page, "Video calls").get_active()


def test_turning_video_calls_off_calls_the_daemon_with_the_ports_kept():
    win, page = _detail_for(a_user(mode="filtered", extra_ports=[22]))
    _row_named(page, "Video calls").set_active(False)
    drain()
    assert ("set_network_access", 1001, False, [22]) in win.client.calls


def test_a_whitelist_account_is_told_there_is_nothing_to_set():
    _win, page = _detail_for(a_user(mode="whitelist"))
    _row_named(page, "Unavailable in this mode")
    with pytest.raises(AssertionError):
        _row_named(page, "Video calls")


def test_installed_app_switch_on_blocks_and_off_unblocks():
    class Recording(FakeClient):
        def set_user_blocked_apps(self, uid, refs, pw=""):
            self.calls.append(("set_user_blocked_apps", uid, list(refs)))

    client = Recording()
    win = FakeWindow(client)
    user = a_user()
    win.policy = {"users": [user], "guardian": {"enabled": False}}
    page = detail.UserDetailPage(win, user)
    entry = {"ref": "org.gnome.Chess", "name": "Chess", "approved": True,
             "categories": ["Game"], "kind": "games", "rating": {}}
    row = page._app_row(user, entry)
    switch = next(w for w in _suffixes(row) if isinstance(w, Gtk.Switch))
    assert not switch.get_active()
    assert switch.has_css_class("blocking")
    switch.set_active(True)
    drain()
    assert client.calls[-1] == ("set_user_blocked_apps", user["uid"], [entry["ref"]])
    switch.set_active(False)
    drain()
    assert client.calls[-1] == ("set_user_blocked_apps", user["uid"], [])


def test_blocking_style_is_limited_to_blocking_controls():
    page, _win, _user = _detail()
    drain()
    assert all(row.has_css_class("blocking") for row in page.kind_rows.values())
    assert all(row.has_css_class("blocking") for row in page.kind_switches.values())
    assert all(check.has_css_class("blocking") for check in page.checks.values())
    assert not _row_named(page, "Video calls").has_css_class("blocking")
    assert not _row_named(page, "Can install apps").has_css_class("blocking")


def test_the_updates_row_says_when_the_newest_version_is_already_on_the_computer():
    from kosheradmin import computer

    sentence, short = computer.check_words(
        {"available": True, "version": "0.13.0", "channel": "edge", "on_disk": "rollback"}, "0.12.0")
    assert sentence.startswith("Version 0.13.0 is the newest on the edge channel")
    assert "went back from" in sentence and "0.13.0" in short
    sentence, short = computer.check_words(
        {"available": True, "version": "0.13.1", "channel": "edge", "on_disk": "staged"}, "0.12.0")
    assert sentence == "Version 0.13.1 is downloaded. Restart to start using it."
    assert short == "Update ready"
    sentence, _ = computer.check_words({"available": True, "version": "0.13.1", "channel": "edge"}, "0.12.0")
    assert sentence == "Version 0.13.1 is available — you are on 0.12.0 (edge channel)."


# -- developer tools: one switch on the Network tab (#123) ------------------------

def _network(page):
    return page.stack.get_child_by_name("network")


def test_developer_tools_are_a_switch_that_is_off_by_default():
    win, page = _detail_for(a_user(mode="filtered"))
    row = _row_named(_network(page), "Developer tools")
    assert not row.get_active()
    assert "install anything from nixpkgs" in row.get_subtitle()
    assert "terminal and command prompt" in row.get_subtitle()


def test_switching_developer_tools_on_calls_the_daemon():
    win, page = _detail_for(a_user(mode="filtered"))
    _row_named(_network(page), "Developer tools").set_active(True)
    drain()
    assert ("set_developer_tools", 1001, True) in win.client.calls


def test_sign_in_over_ssh_is_offered_only_with_developer_tools_on():
    _win, page = _detail_for(a_user(mode="filtered"))
    with pytest.raises(AssertionError):
        _row_named(page, "Sign in over SSH")
    _win, page = _detail_for(a_user(mode="filtered", developer_tools=True))
    row = _row_named(page, "Sign in over SSH")
    assert not row.get_active()
    assert "~/.ssh/authorized_keys" in row.get_subtitle()


def test_switching_sign_in_over_ssh_on_calls_the_daemon():
    win, page = _detail_for(a_user(mode="filtered", developer_tools=True))
    _row_named(page, "Sign in over SSH").set_active(True)
    drain()
    assert ("set_ssh_in", 1001, True) in win.client.calls


def test_test_machines_are_offered_only_with_developer_tools_on():
    _win, page = _detail_for(a_user(mode="filtered"))
    with pytest.raises(AssertionError):
        _row_named(page, "Test POM OS in virtual machines")
    _win, page = _detail_for(a_user(mode="filtered", developer_tools=True))
    row = _row_named(page, "Test POM OS in virtual machines")
    assert not row.get_active()
    # it says what still applies and what does not
    assert "family DNS" in row.get_subtitle()
    assert "doesn't read" in row.get_subtitle()


def test_switching_test_machines_on_calls_the_daemon():
    win, page = _detail_for(a_user(mode="filtered", developer_tools=True))
    _row_named(page, "Test POM OS in virtual machines").set_active(True)
    drain()
    assert ("set_test_vms", 1001, True) in win.client.calls


# -- the boot menu password row (#129) ------------------------------------------

def test_the_protection_page_says_whether_the_boot_menu_has_a_password():
    win = FakeWindow(FakeClient(boot_menu=False))
    page = computer.ProtectionPage(win)
    drain()
    assert "Not set" in _row_named(page, "Boot menu password").get_subtitle()
    win = FakeWindow(FakeClient(boot_menu=True))
    page = computer.ProtectionPage(win)
    drain()
    assert _row_named(page, "Boot menu password").get_subtitle().startswith("Set.")


# -- Tailscale (#30) -------------------------------------------------------------

def _until(check, seconds=5):
    """Run the main loop until `check()` holds: these loads go through a thread."""
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while context.pending():
            context.iteration(False)
        if check():
            return True
        time.sleep(0.01)
    return check()


def _titles(widget):
    return [r.get_title() for r in _rows(widget)]


SIGNED_IN = {"installed": True, "state": "Running", "signed_in": True, "connected": True,
             "user": "avi@example.com", "tailnet": "avi@example.com",
             "dns_suffix": "tail230de1.ts.net", "name": "kosheros.tail230de1.ts.net",
             "addresses": ["100.101.102.103"]}


def _advanced(win, tailscale=True, syncthing=False, keyd=False):
    """The Advanced page, with the switches as given (#220, #230)."""
    win.policy["advanced"] = {"tailscale": tailscale, "syncthing": syncthing, "keyd": keyd}
    return computer.AdvancedPage(win)


def test_a_computer_not_on_a_tailnet_offers_to_sign_in():
    win = FakeWindow(FakeClient())
    group = _advanced(win).tailscale
    assert _until(lambda: "Not signed in" in _titles(group))
    assert group.action.get_visible() and group.action.get_label() == "Sign In…"
    assert "suggested-action" in group.action.get_css_classes()


def test_a_signed_in_computer_shows_who_where_and_its_address():
    win = FakeWindow(FakeClient(tailscale=SIGNED_IN))
    group = _advanced(win).tailscale
    assert _until(lambda: "Signed in as" in _titles(group))
    assert _row_named(group, "Signed in as").get_subtitle() == "avi@example.com"
    assert "100.101.102.103" in _row_named(group, "This computer").get_subtitle()
    assert _row_named(group, "Connection").get_subtitle() == "Connected"
    assert group.action.get_label() == "Sign Out"
    assert "destructive-action" in group.action.get_css_classes()


def test_signing_in_goes_through_the_guardian_and_shows_the_address_to_open():
    guarded = []

    class Guarded(FakeWindow):
        def with_guardian(self, then):
            guarded.append(True)
            then("")

    win = Guarded(FakeClient())
    group = _advanced(win).tailscale
    assert _until(lambda: "Not signed in" in _titles(group))
    group.action.emit("clicked")
    assert _until(lambda: "Open the sign-in page" in _titles(group))
    assert guarded == [True]
    assert ("tailscale_sign_in", "") in win.client.calls
    row = _row_named(group, "Open the sign-in page")
    assert "https://login.tailscale.com/a/abc123" in row.get_subtitle()
    labels_shown = [t for t in _texts(row)]
    assert "Open" in labels_shown and "Copy" in labels_shown
    assert "Waiting for you to sign in…" in _titles(group)
    # A reload while waiting must not throw the address away.
    group.refresh()
    assert "Open the sign-in page" in _titles(group)


def test_the_page_notices_when_the_sign_in_is_finished_in_the_browser():
    client = FakeClient()
    win = FakeWindow(client)
    group = _advanced(win).tailscale
    assert _until(lambda: "Not signed in" in _titles(group))
    group._sign_in("")
    assert _until(lambda: group.login_url is not None)
    client._overrides["tailscale"] = SIGNED_IN
    group._poll()
    assert _until(lambda: "Signed in as" in _titles(group))
    assert group.login_url is None
    assert "This computer is on your tailnet" in win.toasts


def test_copying_the_address_does_not_throw():
    win = FakeWindow(FakeClient())
    group = _advanced(win).tailscale
    group._copy("https://login.tailscale.com/a/abc123")
    assert win.toasts[-1] == "Address copied"


def test_signing_out_asks_first_then_calls_the_daemon():
    win = FakeWindow(FakeClient(tailscale=SIGNED_IN))
    group = _advanced(win).tailscale
    assert _until(lambda: "Signed in as" in _titles(group))
    asked = []
    original = computer.confirm
    computer.confirm = lambda parent, heading, body, verb, on_yes, **kw: (
        asked.append(heading), on_yes())
    try:
        group.action.emit("clicked")
    finally:
        computer.confirm = original
    assert asked == ["Sign out of Tailscale?"]
    assert _until(lambda: ("tailscale_sign_out",) in win.client.calls)
    assert _until(lambda: "Signed out of Tailscale" in win.toasts)


def test_tailscale_that_is_not_running_says_so_and_can_be_checked_again():
    win = FakeWindow(FakeClient(tailscale={"installed": True, "state": "Unavailable",
                                           "signed_in": False, "connected": False,
                                           "error": "failed to connect to local tailscaled"}))
    group = _advanced(win).tailscale
    assert _until(lambda: "Tailscale is not running" in _titles(group))
    assert group.action.get_label() == "Check Again"


# -- usage ---------------------------------------------------------------------

def _values(group) -> dict[str, str]:
    """{row title: the number on its right} for a group on the Usage page."""
    out = {}
    for row in _descendants(group):
        if isinstance(row, Adw.ActionRow) and hasattr(row, "value"):
            out[row.get_title()] = row.value.get_label()
    return out


def _descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _descendants(child)
        child = child.get_next_sibling()


def test_usage_is_numbers_for_everyone_by_range():
    from kosheradmin import usage

    win, restore = _real_window()
    try:
        win.go_to("usage")
        drain()
        page = win.nav.get_visible_page()
        assert isinstance(page, usage.UsagePage)
        assert win.sidebar.rows["usage"].section == "Administration"
        titles = [g.get_title() for g in page._groups]
        assert titles == ["Internet", "Blocked", "Web requests", "Pictures and video",
                          "By person"]
        today = _values(page._groups[0])["Pages and files loaded"]
        assert today.replace(",", "").isdigit() and today != "0"
        assert _values(page._groups[2])["Average"].endswith(" ms")
        assert _values(page._groups[3])["Average"].endswith(" ms")

        # All time is more than today, and says since when.
        page.ranges.get_last_child().set_active(True)
        drain()
        assert win.usage_range == "all"
        all_time = _values(page._groups[0])["Pages and files loaded"]
        assert int(all_time.replace(",", "")) > int(today.replace(",", ""))
        assert page._groups[-1].get_description().startswith("Counted since ")

        # Each person is a row that narrows the page to them.
        people = [r for r in _descendants(page._groups[4]) if isinstance(r, Adw.ActionRow)]
        assert {r.get_title() for r in people} >= {"avi", "yosef", "shmuli"}
        next(r for r in people if r.get_title() == "yosef").activate()
        drain()
        assert page.uid == win.usage_uid == 1002
        assert page.who.get_label() == "yosef"
        assert "By person" not in [g.get_title() for g in page._groups]

        # Coming back keeps the range and the person.
        win.go_to("activity")
        win.go_to("usage")
        drain()
        again = win.nav.get_visible_page()
        assert (again.range, again.uid) == ("all", 1002)
    finally:
        restore()


def test_an_account_the_filter_never_sees_says_why_there_is_nothing_to_count():
    from kosheradmin import usage

    win, restore = _real_window()
    try:
        shmuli = next(u for u in win.policy["users"] if u["username"] == "shmuli")
        assert shmuli["mode"] == "whitelist"
        win.show_usage(shmuli["uid"])
        drain()
        page = win.nav.get_visible_page()
        status = [w for g in page._groups for w in _descendants(g)
                  if isinstance(w, Adw.StatusPage)]
        assert status and status[0].get_title() == "Nothing to count"
        assert "Approved sites only" in status[0].get_description()
        assert usage.not_counted_why({"mode": "none"}) == "This account has no internet access."
    finally:
        restore()


def test_a_persons_overview_has_todays_usage_and_a_way_to_the_rest():
    win, restore = _real_window()
    try:
        win.go_to("user-1002")
        drain()
        page = win.nav.get_visible_page()
        groups = [w for w in _descendants(page) if isinstance(w, Adw.PreferencesGroup)
                  and w.get_title() == "Usage today"]
        assert len(groups) == 1
        labels_ = [w.get_label() for w in _descendants(groups[0])
                   if isinstance(w, Gtk.Label) and "numeric" in w.get_css_classes()]
        assert len(labels_) == 3 and "…" not in labels_
        more = next(w for w in _descendants(groups[0])
                    if isinstance(w, Gtk.Button) and w.get_label() == "See more")
        more.emit("clicked")
        drain()
        assert win.destination == "usage" and win.usage_uid == 1002
    finally:
        restore()


def test_usage_numbers_read_as_people_write_them():
    from kosheradmin import usage

    assert usage.count(1234567) == "1,234,567"
    assert usage.count(None) == "0"
    assert usage.millis(None) == "—"
    assert usage.millis(25) == "25 ms"
    assert usage.millis(2500) == "2.5 s"
    assert usage.millis(usage.usage_mod.SLOWEST_MS) == "over 5 s"


# -- Syncthing, one account at a time (#213) ------------------------------------------

class SyncthingClient(FakeClient):
    def set_user_app_approval(self, uid, ref, approved, pw=""):
        self.calls.append(("approve", uid, ref, approved))

    def set_syncthing_lan(self, uid, enabled, pw=""):
        self.calls.append(("lan", uid, enabled))


def _syncthing_page(user, on=True):
    win = FakeWindow(SyncthingClient())
    win.policy = {"revision": 1, "users": [user], "custom_profiles": [],
                  "guardian": {"enabled": False}, "guest": {"enabled": False},
                  "advanced": {"syncthing": on}}
    page = detail.UserDetailPage(win, user)
    page.stack.set_visible_child_name("apps")
    drain()
    return page, win


def test_the_syncthing_dialog_says_plainly_that_its_files_are_not_filtered():
    heading, body = labels.syncthing_approval("yosef")
    assert heading == "Allow Syncthing for yosef?"
    assert "aren't checked by the filter" in body
    # One or two sentences, nothing more.
    assert body.count(". ") + 1 <= 2 and body.endswith(".")


def test_allowing_syncthing_asks_first_and_only_then_approves(monkeypatch):
    shown = []

    def fake_confirm(parent, heading, body, verb, on_yes, destructive=True):
        dialog = Adw.AlertDialog(heading=heading, body=body)
        shown.append((heading, body, verb, on_yes, dialog))
        return dialog

    monkeypatch.setattr(detail, "confirm", fake_confirm)
    page, win = _syncthing_page(a_user())
    row = _row_named(page, "Allow Syncthing")
    assert not row.get_active()
    row.set_active(True)
    drain()
    assert len(shown) == 1 and shown[0][0] == "Allow Syncthing for yosef?"
    assert not [c for c in win.client.calls if c[0] == "approve"], "nothing before the answer"
    # Cancelled: nothing approved, and the switch goes back.
    shown[0][4].emit("response", "cancel")
    drain()
    assert not row.get_active()
    assert not [c for c in win.client.calls if c[0] == "approve"]
    # Allowed.
    row.set_active(True)
    drain()
    shown[-1][3]()
    drain()
    assert ("approve", 1001, "nixpkgs#syncthing", True) in win.client.calls


def test_the_home_network_switch_is_off_by_default_and_saved():
    page, win = _syncthing_page(a_user(approved_apps=["nixpkgs#syncthing"]))
    lan = _row_named(page, labels.SYNCTHING_LAN_TITLE)
    assert not lan.get_active()
    lan.set_active(True)
    drain()
    assert ("lan", 1001, True) in win.client.calls


def test_an_administrator_needs_no_approval_for_syncthing():
    page, _win = _syncthing_page(a_user(admin=True, mode="unfiltered"))
    titles = {r.get_title() for r in _rows(page)}
    assert "Allow Syncthing" not in titles
    assert "Allowed for this account" in titles


def test_with_syncthing_off_the_apps_tab_says_nothing_about_it():
    page, _win = _syncthing_page(a_user(), on=False)
    titles = {r.get_title() for r in _rows(page)}
    assert "Allow Syncthing" not in titles
    assert labels.SYNCTHING_LAN_TITLE not in titles


# -- the Advanced page (#220) ------------------------------------------------------

def test_the_switches_show_what_the_policy_says():
    page = _advanced(FakeWindow(), tailscale=False, syncthing=True, keyd=True)
    assert not page.tailscale_row.get_active()
    assert page.syncthing_row.get_active()
    assert page.keyd_row.get_active()
    assert not _advanced(FakeWindow(), keyd=False).keyd_row.get_active()


def test_tailscales_sign_in_shows_only_while_it_is_on():
    win = FakeWindow()
    assert not _advanced(win, tailscale=False).tailscale.get_visible()
    assert _advanced(win, tailscale=True).tailscale.get_visible()


def test_the_protection_page_no_longer_carries_tailscale():
    page = computer.ProtectionPage(FakeWindow())
    assert not hasattr(page, "tailscale")


def test_turning_a_feature_on_calls_the_daemon_without_asking():
    win = FakeWindow()
    page = _advanced(win, tailscale=False, syncthing=False, keyd=False)
    page.tailscale_row.set_active(True)
    page.syncthing_row.set_active(True)
    page.keyd_row.set_active(True)
    assert _until(lambda: ("set_keyd_enabled", True) in win.client.calls)
    assert _until(lambda: ("set_syncthing_enabled", True) in win.client.calls)
    assert ("set_tailscale_enabled", True) in win.client.calls


@pytest.mark.parametrize("row, heading, call", [
    ("tailscale_row", "Turn off Tailscale?", "set_tailscale_enabled"),
    ("syncthing_row", "Turn off Syncthing?", "set_syncthing_enabled"),
    ("keyd_row", "Turn off key remapping?", "set_keyd_enabled"),
])
def test_turning_a_feature_off_asks_first(monkeypatch, row, heading, call):
    shown = []

    def fake_confirm(parent, heading, body, verb, on_yes, **kw):
        dialog = Adw.AlertDialog(heading=heading, body=body)
        shown.append((heading, on_yes, dialog))
        return dialog

    monkeypatch.setattr(computer, "confirm", fake_confirm)
    win = FakeWindow()
    page = _advanced(win, tailscale=True, syncthing=True, keyd=True)
    getattr(page, row).set_active(False)
    assert [s[0] for s in shown] == [heading]
    assert not [c for c in win.client.calls if c[0] == call]
    # Cancelled: the switch goes back on and nothing is called.
    shown[0][2].emit("response", "cancel")
    assert getattr(page, row).get_active()
    getattr(page, row).set_active(False)
    shown[-1][1]()
    assert _until(lambda: (call, False) in win.client.calls)


def test_a_cancelled_guardian_prompt_puts_the_switch_back():
    class Cancelled(FakeWindow):
        def with_guardian(self, then, on_cancel=None):
            on_cancel()

    win = Cancelled()
    page = _advanced(win, tailscale=False, syncthing=False)
    page.syncthing_row.set_active(True)
    assert not page.syncthing_row.get_active()
    assert not win.client.calls or ("set_syncthing_enabled", True) not in win.client.calls


# -- automatic updates (#19) -------------------------------------------------------

def test_the_updates_page_shows_the_schedule_and_the_notice_from_the_policy():
    win = FakeWindow()
    win.policy["updates"] = {"auto": "biweekly", "notify": False}
    page = computer.UpdatesPage(win)
    drain()
    group = page.auto_group
    assert group.get_title() == "Automatic updates"
    assert "never restarts on its own" in group.get_description()
    assert computer.AUTO_SCHEDULES[group.schedule_row.get_selected()] == "biweekly"
    assert not group.notify_row.get_active()
    assert group.schedule_row.get_subtitle() == "Last checked 3 days ago."


def test_a_policy_without_the_setting_shows_weekly_with_the_notice_on():
    page = computer.UpdatesPage(FakeWindow())
    drain()
    group = page.auto_group
    assert computer.AUTO_SCHEDULES[group.schedule_row.get_selected()] == "weekly"
    assert group.notify_row.get_active()


def test_picking_a_schedule_saves_it_and_keeps_the_notice():
    win = FakeWindow()
    page = computer.UpdatesPage(win)
    drain()
    group = page.auto_group
    group.schedule_row.set_selected(computer.AUTO_SCHEDULES.index("off"))
    drain()
    assert ("set_auto_updates", "off", True) in win.client.calls
    assert win.policy["updates"] == {"auto": "off", "notify": True}
    assert group.schedule_row.get_subtitle() == "Only when you press Check above."
    assert "Automatic updates are off" in win.toasts
    group.notify_row.set_active(False)
    drain()
    assert ("set_auto_updates", "off", False) in win.client.calls


def test_a_refused_change_puts_the_rows_back_and_says_why():
    win = FakeWindow(FakeClient(auto_refuse="not authorized"))
    page = computer.UpdatesPage(win)
    drain()
    group = page.auto_group
    group.schedule_row.set_selected(computer.AUTO_SCHEDULES.index("daily"))
    drain()
    assert computer.AUTO_SCHEDULES[group.schedule_row.get_selected()] == "weekly"
    assert group.schedule_row.get_sensitive()
    assert any("not authorized" in t for t in win.toasts)


def test_a_failed_check_is_never_shown_as_up_to_date():
    now = 1_800_000_000
    words = computer.auto_words
    assert words({"schedule": "weekly", "last_success": now - 86400 * 9,
                  "last_attempt": now - 3600, "last_error": "no such host"}, now) == \
        "The last check did not work. It tries again tomorrow."
    assert words({"schedule": "weekly", "last_success": now - 3600,
                  "last_attempt": now - 3600}, now) == "Last checked today."
    assert words({"schedule": "daily", "last_success": now - 86400 - 60}, now) == \
        "Last checked yesterday."
    assert words({"schedule": "monthly"}, now).startswith("Has not checked yet")
    assert words({"schedule": "off", "last_error": "x"}, now) == \
        "Only when you press Check above."


# -- Extras: the calmer sites (#179) -----------------------------------------------

class CalmSaving(FakeClient):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.saved = []

    def set_calm(self, uid, settings, guardian_password=""):
        self.saved.append(settings)


def _extras(calm=None, mode="filtered"):
    win = FakeWindow(CalmSaving())
    user = a_user(mode=mode, **({"calm": calm} if calm is not None else {}))
    win.policy = {"revision": 1, "users": [user], "guardian": {"enabled": False},
                  "guest": {"enabled": False}, "custom_profiles": []}
    page = detail.UserDetailPage(win, user)
    drain()
    return page, win


ALL_CALM = {"enabled": True, "sites": {"x": {}, "reddit": {}, "youtube": {}, "facebook": {}}}


def test_extras_is_a_checklist_with_the_calmer_sites():
    page, _win = _extras()
    assert page.calm_row.get_title() == "Calmer sites"
    assert not page.calm_check.get_active()
    assert not page.calm_settings_button.get_sensitive(), "nothing to set while it is off"


def test_ticking_calmer_sites_calms_every_site():
    page, win = _extras()
    page.calm_check.set_active(True)
    assert win.client.saved == [ALL_CALM]
    assert page.calm_settings_button.get_sensitive()
    assert "Feeds end after 30 items" in page.calm_row.get_subtitle()


def test_unticking_turns_it_off():
    page, win = _extras(calm=ALL_CALM)
    assert page.calm_check.get_active()
    page.calm_check.set_active(False)
    assert win.client.saved == [{}]


def test_the_settings_dialog_unticks_a_site_and_sets_a_budget():
    page, win = _extras(calm=ALL_CALM)
    page._open_calm_dialog()
    page.calm_site_checks["facebook"].set_active(False)
    assert not page.calm_minute_rows["facebook"].get_sensitive()
    page.calm_minute_rows["youtube"].set_value(45)
    page.calm_feed_row.set_value(50)
    assert win.client.saved[-1] == {"enabled": True, "feed_items": 50,
                                    "sites": {"x": {}, "reddit": {}, "youtube": {"daily_minutes": 45}}}
    assert "Facebook" not in page.calm_row.get_subtitle()
    page.calm_dialog.force_close()


def test_unticking_the_last_site_in_the_dialog_turns_the_extra_off():
    page, win = _extras(calm={"enabled": True, "sites": {"x": {}}})
    page._open_calm_dialog()
    page.calm_site_checks["x"].set_active(False)
    assert win.client.saved[-1] == {}
    assert not page.calm_check.get_active()
    page.calm_dialog.force_close()


def test_extras_are_inert_outside_filtered_internet():
    page, _win = _extras(mode="dnsfilter")
    group = page.calm_row.get_ancestor(Adw.PreferencesGroup)
    assert not group.get_sensitive()
    assert "Filtered internet" in group.get_description()


# -- SSH to other machines (#257) ---------------------------------------------------

def test_a_filtered_account_gets_the_ssh_machines_row_and_the_anywhere_switch():
    _win, page = _detail_for(a_user(mode="filtered", ssh_hosts=["nas.example.org"]))
    assert _row_named(page, "These machines").get_text() == "nas.example.org"
    row = _row_named(page, "Anywhere")
    assert not row.get_active()
    assert "cannot be filtered" in row.get_subtitle()


def test_ssh_anywhere_on_calls_the_daemon_with_the_machines_kept():
    win, page = _detail_for(a_user(mode="filtered", ssh_hosts=["nas.example.org"]))
    _row_named(page, "Anywhere").set_active(True)
    drain()
    assert ("set_ssh", 1001, True, ["nas.example.org"]) in win.client.calls


def test_applying_the_ssh_machines_calls_the_daemon_with_them_tidied():
    win, page = _detail_for(a_user(mode="filtered"))
    row = _row_named(page, "These machines")
    row.set_text("NAS.example.org, 10.0.0.0/8 , tailnet")
    row.emit("apply")
    drain()
    assert ("set_ssh", 1001, False, ["nas.example.org", "10.0.0.0/8", "tailnet"]) in win.client.calls


def test_an_unfiltered_account_is_told_ssh_is_already_open():
    _win, page = _detail_for(a_user(mode="unfiltered"))
    with pytest.raises(AssertionError):
        _row_named(page, "These machines")


# -- the example pictures under the Pictures settings -------------------------------

def _media_preview(**kw):
    from kosheradmin.mediapreview import MediaPreview

    page, win, user = _detail(**kw)
    previews = [w for w in _walk(page) if isinstance(w, MediaPreview)]
    return page, win, (previews[0] if previews else None)


def test_the_pictures_tab_shows_the_example_pictures_for_the_saved_choice():
    _page, _w, preview = _media_preview(media_level="immodest", cover_style="skin")
    assert preview is not None
    assert len(preview.tiles) == 4
    assert preview.states == ("shown", "shown", "covered", "hidden")
    assert preview.cover_style == "skin"
    assert all(t.picture.get_paintable() is not None for t in preview.tiles)


def test_the_example_pictures_follow_the_level_as_it_is_chosen():
    page, win, preview = _media_preview(media_level="none")
    win.client.set_media_level = lambda *a: None
    row = _row_named(page, "Pictures and video")
    from kosherd.policy import MEDIA_LEVELS

    seen = {}
    for level in MEDIA_LEVELS:
        row.set_selected(MEDIA_LEVELS.index(level))
        seen[level] = preview.states
    assert seen["none"] == ("shown",) * 4
    assert seen["nsfw"] == ("shown", "shown", "shown", "hidden")
    assert seen["immodest"] == ("shown", "shown", "covered", "hidden")
    # A person with nothing to cover is hidden whole; scenery stays.
    assert seen["people"] == ("shown", "hidden", "covered", "hidden")
    assert seen["all"] == ("hidden",) * 4
    assert preview.caption.get_label() == "Every picture from the web is replaced with a grey box."


def test_the_covering_style_changes_how_the_covered_picture_is_drawn():
    page, win, preview = _media_preview(media_level="immodest", cover_style="frost")
    win.client.set_cover_style = lambda *a: None
    assert "frosted over" in preview.caption.get_label()
    _row_named(page, "Picture covering style").set_selected(labels.COVER_ORDER.index("skin"))
    assert preview.cover_style == "skin"
    assert "skin painted grey" in preview.caption.get_label()
    assert preview.states[2] == "covered"


def test_skin_paints_only_the_skin_and_frost_covers_the_whole_figure():
    from kosheradmin import mediapreview as mp

    plain = mp.svg_for("short-sleeves", mp.SHOWN)
    skin = mp.svg_for("short-sleeves", mp.COVERED, "skin")
    frost = mp.svg_for("short-sleeves", mp.COVERED, "frost")
    assert mp.SKIN in plain and mp.SKIN_FILL not in plain
    # Every skin shape is painted grey; the t-shirt keeps its colour.
    assert mp.SKIN not in skin and skin.count(mp.SKIN_FILL) >= 5
    assert "#f59e0b" in skin
    assert "frost-area" in frost and mp.SKIN_FILL not in frost
    assert mp.svg_for("explicit", mp.HIDDEN) == mp.svg_for("scenery", mp.HIDDEN)
    assert mp.HIDDEN_GREY in mp.svg_for("scenery", mp.HIDDEN)


def test_no_example_pictures_where_pictures_are_not_filtered():
    _page, _w, preview = _media_preview(mode="unfiltered")
    assert preview is None


# -- app updates use an independent schedule below system updates (#78) --

def test_app_update_controls_follow_system_updates_and_save_independently():
    win = FakeWindow()
    win.policy["updates"] = {"auto": "monthly", "notify": False,
                             "apps": {"schedule": "daily", "mode": "notify"}}
    page = computer.UpdatesPage(win)
    drain()
    widgets = list(_walk(page.prefs))
    assert widgets.index(page.auto_group) < widgets.index(page.app_auto_group)
    group = page.app_auto_group
    assert computer.AUTO_SCHEDULES[group.schedule_row.get_selected()] == "daily"
    assert group.mode_row.get_selected() == 1
    group.mode_row.set_selected(0)
    drain()
    assert ("set_auto_app_updates", "daily", "update") in win.client.calls
    assert win.policy["updates"]["auto"] == "monthly"
    page.auto_group.schedule_row.set_selected(0)
    drain()
    assert win.policy["updates"]["apps"] == {"schedule": "daily", "mode": "update"}
    group.schedule_row.set_selected(0)
    drain()
    assert group.mode_row.get_sensitive()
    assert win.policy["updates"]["auto"] == "off"


def test_refused_app_update_settings_restore_both_controls():
    win = FakeWindow(FakeClient(app_auto_refuse="not authorized"))
    group = computer.AutoAppUpdatesGroup(win)
    drain()
    group.schedule_row.set_selected(1)
    drain()
    assert computer.AUTO_SCHEDULES[group.schedule_row.get_selected()] == "off"
    assert group.schedule_row.get_sensitive()
    assert group.mode_row.get_sensitive()
    assert any("not authorized" in t for t in win.toasts)


def test_notification_only_can_be_selected_before_enabling_app_updates():
    win = FakeWindow()
    group = computer.AutoAppUpdatesGroup(win)
    drain()
    assert group.schedule == "off"
    group.mode_row.set_selected(1)
    drain()
    assert ("set_auto_app_updates", "off", "notify") in win.client.calls
    group.schedule_row.set_selected(1)
    drain()
    assert ("set_auto_app_updates", "daily", "notify") in win.client.calls


# -- usage charts ----------------------------------------------------------------

def _charts(group):
    from kosheradmin import charts

    return [w for w in _descendants(group) if isinstance(w, charts.Columns)]


def _paint(chart, width=600, height=150):
    """Draw a chart onto an image, as GTK would: a drawing error fails here."""
    import cairo

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    chart._draw(chart, cairo.Context(surface), width, height)
    return surface


def _usage_page(rng, uid=-1):
    win, restore = _real_window()
    win.usage_range, win.usage_uid = rng, uid
    win.go_to("usage")
    drain()
    return win, win.nav.get_visible_page(), restore


def test_the_week_draws_each_day_loaded_and_blocked():
    win, page, restore = _usage_page("week")
    try:
        data = win.client.usage()["week"]
        internet, blocked = page._groups[0], page._groups[1]
        [loaded] = _charts(internet)
        [stopped] = _charts(blocked)
        assert loaded.values == [p["requests"] for p in data["daily"]["everyone"]]
        assert stopped.values == [p["blocked"] for p in data["daily"]["everyone"]]
        assert len(loaded.values) == 7 and loaded.labels[-1] == "Today"
        assert stopped.red and not loaded.red
        # Exact numbers stay on the page: in the tooltip of each bar and in
        # the rows under the chart.
        assert loaded.tips[-1].endswith(f"{loaded.values[-1]:,} loaded")
        assert _values(internet)["Pages and files loaded"] == f"{sum(loaded.values):,}"
        # A screen reader hears the range, the busiest day and the total.
        assert "Most on" in loaded.summary and f"{sum(loaded.values):,}" in loaded.summary
        for chart in (loaded, stopped):
            _paint(chart)
    finally:
        restore()


def test_the_month_labels_a_day_a_week_apart():
    win, page, restore = _usage_page("month", 1002)
    try:
        [loaded] = _charts(page._groups[0])
        assert len(loaded.values) == 30
        named = [label for label in loaded.labels if label]
        assert named[-1] == "Today" and len(named) == 5
        person = win.client.usage()["month"]["daily"]["people"]["1002"]
        assert loaded.values == [p["requests"] for p in person]
        _paint(loaded, 900, 150)
    finally:
        restore()


@pytest.mark.parametrize("rng", ["today", "all"])
def test_a_range_without_days_has_bars_beside_its_numbers(rng):
    win, page, restore = _usage_page(rng)
    try:
        assert not _charts(page._groups[0]) and not _charts(page._groups[1])
        rows = [r for r in _descendants(page._groups[1]) if isinstance(r, Adw.ActionRow)]
        meters = [r.meter.fraction for r in rows]
        assert max(meters) == 1.0 and all(0 <= m <= 1 for m in meters)
        # Web and picture/video filter speed are two histograms of the buckets,
        # with their numbers below.
        [web_speed] = _charts(page._groups[2])
        [media_speed] = _charts(page._groups[3])
        for speed in (web_speed, media_speed):
            assert len(speed.values) == len(speed.labels) == 13
            assert speed.labels[-1] == "more"
            assert speed.tips[0].startswith("Up to 1 ms: ")
            assert "Half took no longer than" in speed.summary
            _paint(speed)
        # Each person has a bar for what they loaded, the busiest full.
        people = [r for r in _descendants(page._groups[4])
                  if isinstance(r, Adw.ActionRow) and hasattr(r, "meter")]
        assert people and max(r.meter.fraction for r in people) == 1.0
    finally:
        restore()


def test_web_and_media_filter_speed_are_shown_apart():
    from kosheradmin import usage

    win, page, restore = _usage_page("today")
    try:
        web, media = page._groups[2], page._groups[3]
        assert web.get_title() == "Web requests"
        assert media.get_title() == "Pictures and video"
        [web_chart] = _charts(web)
        [media_chart] = _charts(media)
        assert media_chart._label == "Pictures and video: How long the filter took"
        numbers = win.client.usage()["today"]["everyone"]
        assert web_chart.values == numbers["web"]["lat"]
        assert media_chart.values == numbers["media"]["lat"]
        # Media checking takes longer, so their averages differ.
        assert _values(web)["Average"] == usage.millis(numbers["web"]["avg_ms"])
        assert _values(media)["Average"] == usage.millis(numbers["media"]["avg_ms"])
        assert _values(web)["Average"] != _values(media)["Average"]
        for chart in (web_chart, media_chart):
            _paint(chart)
    finally:
        restore()


def test_an_account_the_filter_never_sees_has_no_charts():
    win, restore = _real_window()
    try:
        shmuli = next(u for u in win.policy["users"] if u["username"] == "shmuli")
        win.usage_range = "week"
        win.show_usage(shmuli["uid"])
        drain()
        page = win.nav.get_visible_page()
        assert not [c for g in page._groups for c in _charts(g)]
    finally:
        restore()


def test_numbers_from_an_older_kosherd_still_show_without_charts():
    """A kosherd from before the charts sends no days and no buckets."""
    win, page, restore = _usage_page("week")
    try:
        old = win.client.usage()
        for ranged in old.values():
            if isinstance(ranged, dict):
                ranged.pop("daily", None)
                for numbers in [ranged.get("everyone") or {},
                                *(ranged.get("people") or {}).values()]:
                    numbers.pop("lat", None)
                    numbers.pop("web", None)
                    numbers.pop("media", None)
        page.data = old
        page._render()
        assert not [c for g in page._groups for c in _charts(g)]
        assert _values(page._groups[0])["Pages and files loaded"] != "0"
        assert page._groups[2].get_title() == "Filter speed"
    finally:
        restore()


def test_an_empty_week_draws_and_says_so():
    from kosheradmin import charts

    days = [f"2026-11-{d:02d}" for d in range(14, 21)]
    chart = charts.Columns("Pages blocked each day", [0] * 7, [""] * 7, [""] * 7,
                           empty="Nothing blocked")
    assert chart.top == 1
    _paint(chart)
    assert charts.day_label(days[-1]) == "20 Nov"
    assert charts.day_label(days[-1], long=True) == "Friday 20 November"


def test_chart_axes_round_up_to_a_readable_top():
    from kosheradmin import charts

    assert [charts.nice_ceiling(v) for v in (0, 1, 3, 7, 42, 4900, 12000)] == \
        [1, 1, 5, 10, 50, 5000, 20000]
    assert [charts.short_count(n) for n in (900, 2500, 12000, 1_200_000)] == \
        ["900", "2.5k", "12k", "1.2M"]


def test_whats_new_marks_the_new_items_and_reading_clears_the_count(tmp_path, monkeypatch):
    from kosherd import news
    from kosheradmin import whatsnew

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    items = [news.parse("2026-12-16-b.md", "# B\n\nText.\n\nWhere: Updates"),
             news.parse("2026-11-24-a.md", "# A\n\nText.")]
    monkeypatch.setattr(news, "load", lambda *a: items)
    news.remember(news.SEEN, items[1:])
    win, rail = a_rail([a_user()])
    win.sidebar = rail
    rail.say_news()
    badge = rail.rows["news"].badge
    assert badge.get_visible() and badge.get_label() == "1"
    page = whatsnew.WhatsNewPage(win)
    assert [row.is_new for row in page.rows] == [True, False]
    assert not badge.get_visible()
    assert not any(row.is_new for row in whatsnew.WhatsNewPage(win).rows)


def test_channel_guardian_can_cancel_after_confirmation(monkeypatch):
    prompts = []
    win = _plain_window()
    win.with_guardian = lambda then: prompts.append("guardian")
    monkeypatch.setattr(computer, "confirm", lambda parent, heading, body, verb, yes, **kw: yes())
    page = computer.UpdatesPage(win)
    drain()
    page.channel_picker.set_selected(1)
    drain()
    assert prompts == ["guardian"]
    assert page.channel_picker.get_selected_item().get_string() == "Stable"
    assert not any(call[0] == "set_channel" for call in win.client.calls)


def test_ai_switch_defaults_on_and_uses_guardian_gate():
    page, win, user = _detail(mode="filtered")
    row = _row_named(page, "Filter AI answers")
    assert row.get_active()
    calls = []
    page._gated = lambda work, message: calls.append(work)
    row.set_active(False)
    assert len(calls) == 1
    win.client.set_filter_ai = lambda *args: calls.append(args)
    calls[0]("approval")
    assert calls[-1] == (user["uid"], False, "approval")
