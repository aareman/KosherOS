"""Build the first-boot setup window for real and drive its flow.

The graphical wizard is the path a parent on real hardware actually sees,
and until now nothing constructed it outside a booted machine. The first
hands-on run found four things at once: Back jumped to the welcome page,
passwords gave no feedback, a failed finish step left the account created
but forced a second one, and the boot password could not be written. The
UI half of those is pinned here; the daemon half in services/kosherd/tests.
"""

import pytest

gi = pytest.importorskip("gi")
from gi.repository import GLib  # noqa: E402
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk
except ValueError:  # pragma: no cover - no typelibs
    pytest.skip("GTK4/libadwaita not available", allow_module_level=True)
if not Gtk.init_check():  # pragma: no cover - no display
    pytest.skip("no display", allow_module_level=True)
Adw.init()

from koshersetup import app as setup  # noqa: E402
from kosherd import timezones  # noqa: E402

ZONES = [timezones.Zone("Pacific/Auckland", "Auckland", "New Zealand"),
         timezones.Zone("Asia/Jerusalem", "Jerusalem", "Israel"),
         timezones.Zone("Europe/London", "London", "Britain (UK)"),
         timezones.Zone("America/New_York", "New York", "United States"),
         timezones.Zone("UTC", "UTC", "")]


class FakeTimezones:
    """The wizard's view of the clock, without the internet or timedated:
    nothing in a test may change this machine's time zone."""

    Zone = timezones.Zone
    zone_for = staticmethod(timezones.zone_for)

    def __init__(self, guess="", current="America/New_York"):
        self._guess, self._current = guess, current
        self.set = []

    def zones(self):
        return list(ZONES)

    def valid(self, zone_id):
        return zone_id in {z.id for z in ZONES}

    def current(self):
        return self._current

    def guess(self):
        return self._guess

    def set_zone(self, zone_id):
        self.set.append(zone_id)


class FakeClient:
    def __init__(self, admin: str = ""):
        self.admin = admin
        self.created = []
        self.joined = []

    def setup_complete(self):
        return False

    def admin_exists(self):
        return (bool(self.admin), self.admin)

    def existing_accounts(self):
        return []

    def create_first_admin(self, username, full_name, password):
        self.created.append(username)
        return 1000

    def finish_setup(self, guardian, grub):
        pass

    def disk_security(self):
        return {"encrypted": False, "supported": False, "recovery_saved": False,
                "message": "This system disk is not encrypted."}

    # -- first-boot network: offline, with a Wi-Fi card, two networks in range
    status = {"online": False, "kind": "", "name": "", "wifi_hardware": True}

    def network_status(self):
        return dict(self.status)

    def list_wifi(self):
        return [{"ssid": "Home", "signal": 82, "secured": True, "active": False},
                {"ssid": "Shul Guest", "signal": 61, "secured": False, "active": False}]

    def connect_wifi(self, ssid, password=""):
        self.joined.append((ssid, password))
        self.status = {"online": True, "kind": "wifi", "name": ssid, "wifi_hardware": True}


def window(admin: str = "", tz: FakeTimezones | None = None) -> setup.Window:
    # The client is consulted in __init__ for resume, so it has to be in
    # place before the window is built.
    setup.DaemonClient = lambda: FakeClient(admin)  # type: ignore[assignment]
    setup.timezones = tz or FakeTimezones()  # type: ignore[assignment]
    return setup.Window(application=setup.App())


def page(win) -> str:
    return win.stack.get_visible_child_name()


def test_the_setup_window_builds():
    assert page(window()) == "welcome"


def test_plain_disk_information_requires_acknowledgement(monkeypatch):
    monkeypatch.setattr(setup, "_run_async", lambda work, done, error: done(work()))
    win = window()
    win._go("disk")
    assert win.disk_status.get_title() == "Disk not encrypted"
    assert not win.next.get_sensitive()
    win.disk_ack.set_active(True)
    assert win.next.get_sensitive()
    win._advance()
    assert page(win) == "firmware"


def test_recovery_key_is_cleared_after_verifying_the_written_copy(monkeypatch):
    monkeypatch.setattr(setup, "_run_async", lambda work, done, error: done(work()))
    win = window()
    win.client.disk_security = lambda: {"encrypted": True, "supported": True,
        "recovery_saved": False, "message": "This system disk is encrypted."}
    seen = {}
    key = "01234567-" * 7 + "01234567"
    win.client.prepare_disk_recovery = lambda password: seen.setdefault("password", password) and key
    win.client.confirm_disk_recovery = lambda value: seen.setdefault("key", value)
    win._go("disk")
    assert not win.next.get_sensitive()
    win.disk_password.set_text("installer-passphrase")
    win._prepare_recovery()
    assert seen["password"] == "installer-passphrase"
    assert win.disk_password.get_text() == ""
    assert win.disk_key.get_text() == key
    assert not win.next.get_sensitive()
    win.disk_confirm.set_text(key)
    win._verify_recovery()
    assert seen["key"] == key
    assert win.disk_key.get_text() == "" and win.disk_confirm.get_text() == ""
    assert win.next.get_sensitive()


def test_back_goes_to_the_previous_page_not_the_start():
    win = window()
    win._go("firmware")
    win._back()
    assert page(win) == "disk", "Back from the last page must go one page back"
    win._go("admin")
    win._back()
    assert page(win) == "timezone"
    win._back()
    assert page(win) == "network"


def test_back_is_hidden_once_the_account_exists():
    # Nothing to go back TO: the account step is done and cannot be redone.
    win = window()
    win._go("guardian")
    assert not win.back.get_visible()


def test_an_interrupted_wizard_resumes_past_the_account_step():
    # A failed finish step left "abba" created; the wizard must not demand a
    # second administrator.
    win = window(admin="abba")
    assert page(win) == "guardian"
    win._go("protect")
    assert not win.next.get_sensitive(), "the earlier administrator password is no longer in memory"
    win.grub_pw.entry.set_text("new-boot-password")
    win.grub_pw.confirm.set_text("new-boot-password")
    assert win.next.get_sensitive()


def test_password_strength_words():
    assert setup.password_strength("")[1] == ""
    assert setup.password_strength("abc")[1] == "Too short"
    assert setup.password_strength("abcdef")[0] >= 1
    strong = setup.password_strength("Correct-Horse-42")
    assert strong[0] == 4 and strong[1] == "Strong"


def test_password_feedback_is_live_and_gates_the_button():
    win = window()
    win._go("admin")
    win.username.set_text("abba")
    assert not win.next.get_sensitive(), "no password yet"

    win.admin_pw.entry.set_text("Correct-Horse-42")
    assert win.admin_pw.hint.get_text() == "Strong"
    assert win.admin_pw.bar.get_value() == 4
    assert not win.next.get_sensitive(), "not confirmed yet"

    win.admin_pw.confirm.set_text("Correct-Horse-4")
    assert "do not match" in win.admin_pw.match.get_text()
    assert not win.next.get_sensitive()

    win.admin_pw.confirm.set_text("Correct-Horse-42")
    assert "match" in win.admin_pw.match.get_text()
    assert "not" not in win.admin_pw.match.get_text()
    assert win.next.get_sensitive(), "valid input enables Create Account"


def test_a_bad_username_keeps_the_button_off():
    win = window()
    win._go("admin")
    win.admin_pw.entry.set_text("Correct-Horse-42")
    win.admin_pw.confirm.set_text("Correct-Horse-42")
    win.username.set_text("Abba Areman")
    assert not win.next.get_sensitive()


def test_the_boot_menu_password_is_on_by_default_and_empty_means_the_administrators():
    # Editing the boot menu is the way round every other protection (#129);
    # the switch is on from the start and, left alone, takes the
    # administrator's own password — nothing to type, nothing to know.
    win = window()
    win._go("protect")
    assert win.grub_switch.get_active()
    assert win.next.get_sensitive(), "on and empty: the administrator's password"
    win.grub_pw.entry.set_text("boot-pass-1")
    assert not win.next.get_sensitive(), "a started password has to be finished"
    win.grub_pw.confirm.set_text("boot-pass-1")
    assert win.next.get_sensitive()
    win.grub_switch.set_active(False)
    assert win.next.get_sensitive(), "off: nothing to validate"


def test_finishing_hands_the_daemon_the_administrators_password_for_the_boot_menu(monkeypatch):
    win = window()
    win._go("admin")
    win.username.set_text("abba")
    win.admin_pw.entry.set_text("Correct-Horse-42")
    win.admin_pw.confirm.set_text("Correct-Horse-42")
    win._go("protect")
    seen = {}
    win.client.finish_setup = lambda guardian, grub: seen.update(guardian=guardian, grub=grub)
    monkeypatch.setattr(setup, "_run_async", lambda work, on_done, on_error: work())
    win._finish()
    assert seen == {"guardian": "", "grub": "Correct-Horse-42"}
    # ...and a typed one wins over it
    win.grub_pw.entry.set_text("boot-pass-1")
    win.grub_pw.confirm.set_text("boot-pass-1")
    win._finish()
    assert seen["grub"] == "boot-pass-1"


def test_the_username_follows_the_full_name_as_it_is_typed():
    # It used to fill only an empty field, so "J" made "j" and "John Doe"
    # stayed "j".
    win = window()
    win._go("admin")
    win.admin_pw.entry.set_text("Correct-Horse-42")
    win.admin_pw.confirm.set_text("Correct-Horse-42")
    typed = ""
    for ch in "John Doe":
        typed += ch
        win.full_name.set_text(typed)
    assert win.username.get_text() == "jdoe"
    assert win.next.get_sensitive()
    for name, expected in [("John", "john"), ("JOHN", "john"), ("Mary Ann Smith", "msmith"),
                           ("", ""), ("Sarah Cohen", "scohen")]:
        win.full_name.set_text(name)
        assert win.username.get_text() == expected


@pytest.mark.parametrize("custom", ["yossi", ""])
def test_a_username_the_person_typed_is_left_alone(custom):
    win = window()
    win.full_name.set_text("John")
    win.username.set_text(custom)
    win.full_name.set_text("John Doe")
    assert win.username.get_text() == custom


def test_a_typed_username_is_lowercased():
    win = window()
    win.username.set_text("JDoe")
    assert win.username.get_text() == "jdoe"


def test_a_pre_existing_account_is_offered_not_hidden():
    # The dev disk used to bake in "abba"; an installer or kickstart may
    # do the same. The wizard must say so and offer it.
    class WithAccount(FakeClient):
        def existing_accounts(self):
            return ["abba"]

    setup.DaemonClient = lambda: WithAccount()  # type: ignore[assignment]
    win = setup.Window(application=setup.App())
    assert win.username.get_text() == "abba"
    assert "abba" in win.existing_note.get_title()
    win.full_name.set_text("John Doe")
    assert win.username.get_text() == "abba", "the account already there is not renamed"


# -- the hands-on UX round: button placement, tab order, loading screens ------

def _tab_stops(root):
    """Every focusable widget under root, in tree order."""
    stops = []

    def walk(w):
        if w.get_focusable():
            stops.append(w)
        c = w.get_first_child()
        while c is not None:
            walk(c)
            c = c.get_next_sibling()

    walk(root)
    return stops


def test_no_in_row_icon_sits_in_the_tab_chain():
    # Tab must travel field -> field. The password rows' peek eyes and the
    # entry rows' edit icons used to be stops, so tabbing out of a field
    # landed on a button nobody wanted.
    win = window()
    win._go("admin")
    for stop in _tab_stops(win.stack):
        assert not isinstance(stop, (Gtk.Button, Gtk.ToggleButton)), \
            f"a {type(stop).__name__} inside the form is still tabbable"


def test_next_and_back_live_in_the_bottom_action_bar_not_the_header():
    win = window()
    # Walking up from the button must reach the window WITHOUT passing a
    # header bar: the actions live at the bottom of the content box.
    w = win.next
    while w is not None:
        assert not isinstance(w, Adw.HeaderBar), "Next is still in the header"
        w = w.get_parent()


def test_creating_the_account_shows_a_loading_screen():
    class SlowClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.finished = False

    win = window()
    win._go("admin")
    win.username.set_text("abba")
    win.admin_pw.entry.set_text("Correct-Horse-42")
    win.admin_pw.confirm.set_text("Correct-Horse-42")
    win._busy("Creating the account…", "detail")
    assert page(win) == "working"
    assert win.spinner.get_spinning()
    assert "Creating" in win.working_label.get_text()
    assert not win.next.get_sensitive(), "nothing to press while working"
    win._unbusy("protect")
    assert page(win) == "protect"
    assert not win.spinner.get_spinning()


def test_a_failure_returns_to_the_page_that_was_being_filled_in():
    win = window()
    win._go("admin")
    win._busy("Creating the account…")
    win._unbusy("admin")
    assert page(win) == "admin"


def test_enter_walks_the_admin_form():
    # The wiring exists: each field's activation hands focus onward, and the
    # confirm field submits when the page is valid.
    win = window()
    win._go("admin")
    win.full_name.set_text("Abba")
    win.username.set_text("abba")
    win.admin_pw.entry.set_text("Correct-Horse-42")
    win.admin_pw.confirm.set_text("Correct-Horse-42")
    assert win._page_valid()
    win.admin_pw.confirm.emit("entry-activated")
    # _advance on a valid admin page calls create_first_admin via the fake
    # and lands on the working page (async completion needs a main loop).
    assert page(win) in ("working", "guardian")


def test_tab_from_the_confirm_field_reaches_the_next_button():
    # GTK4 has no focus chain; without an explicit hop, Tab out of the
    # confirm field wandered into the list machinery and never reached
    # Next. The hop is a key controller on the row; drive its handler the
    # way a Tab keypress would.
    from gi.repository import Gdk

    win = window()
    win.present()  # focus only moves in a mapped window
    while GLib.MainContext.default().iteration(False):
        pass
    win._go("admin")

    def controllers(w):
        obs = w.observe_controllers()
        return [obs.get_item(i) for i in range(obs.get_n_items())]

    keys = [c for c in controllers(win.admin_pw.confirm)
            if isinstance(c, Gtk.EventControllerKey)]
    assert keys, "no key controller on the confirm field"
    # Spy on the destination: what matters is that the hop sends focus to
    # Next. (Where GTK ultimately parks focus inside an off-screen test
    # window is its own business and flaky under xvfb.)
    grabbed = []
    original = win.next.grab_focus
    win.next.grab_focus = lambda: (grabbed.append(True), original())[1]
    try:
        handled = [k.emit("key-pressed", Gdk.KEY_Tab, 23, Gdk.ModifierType(0))
                   for k in keys]
    finally:
        win.next.grab_focus = original
    assert any(handled), "Tab was not claimed by the hop"
    assert grabbed, "Tab from confirm did not send focus to Next"


def test_shift_tab_from_the_confirm_field_is_left_alone():
    from gi.repository import Gdk

    win = window()
    win._go("admin")
    obs = win.admin_pw.confirm.observe_controllers()
    keys = [obs.get_item(i) for i in range(obs.get_n_items())
            if isinstance(obs.get_item(i), Gtk.EventControllerKey)]
    handled = [k.emit("key-pressed", Gdk.KEY_Tab, 23,
                      Gdk.ModifierType.SHIFT_MASK) for k in keys]
    assert not any(handled), "Shift+Tab must keep its normal behaviour"


def test_enter_on_the_welcome_page_starts_the_wizard():
    # Nothing to type on the first page, so the keyboard belongs on the
    # button: a person who reads the screen and presses Enter must not find
    # that nothing happens.
    win = window()
    assert page(win) == "welcome"
    assert win.get_focus() is win.next


def test_the_wizard_is_set_in_larger_type():
    # It is read once, by somebody setting up a new computer, often at
    # arm's length. One number moves the whole wizard, in em so the
    # platform's own scaling still applies on top.
    from koshersetup import app as setup

    win = setup.Window.__new__(setup.Window)
    assert b".kosher-wizard { font-size: 1.2em; }" in setup.WIZARD_CSS
    assert b".title-1 { font-size: 2.1em; }" in setup.WIZARD_CSS
    source = (__import__("pathlib").Path(setup.__file__)).read_text()
    assert 'self.add_css_class("kosher-wizard")' in source
    assert "default_width=860" in source
    del win


# -- the optional internet step ----------------------------------------------------

def settle():
    """Let the wizard's worker threads finish and their idle callbacks run."""
    import time

    context = GLib.MainContext.default()
    for _ in range(60):
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def rows(listbox):
    found, child = [], listbox.get_first_child()
    while child is not None:
        found.append(child)
        child = child.get_next_sibling()
    return found


def test_the_internet_step_sits_between_welcome_and_the_account_and_never_blocks():
    win = window()
    win._advance()                      # Get Started
    assert page(win) == "network"
    assert win.next.get_sensitive(), "optional: always passable"
    settle()
    assert win.next.get_label() == "Skip for now"
    win._advance()
    assert page(win) == "timezone"
    win._back()
    assert page(win) == "network"


def test_offline_with_a_wifi_card_lists_the_networks_nearby():
    win = window()
    win._go("network")
    settle()
    assert "Not connected" in win.net_row.get_title()
    assert win.wifi_group.get_visible()
    names = [r.get_title() for r in rows(win.wifi_list)]
    assert names == ["Home", "Shul Guest"]
    assert rows(win.wifi_list)[0].get_subtitle() == "Password needed"
    assert rows(win.wifi_list)[1].get_subtitle() == "Open network"


def test_an_open_network_joins_at_once_and_the_button_turns_into_continue():
    win = window()
    win._go("network")
    settle()
    win._join({"ssid": "Shul Guest", "secured": False})
    assert page(win) == "working"
    settle()
    assert win.client.joined == [("Shul Guest", "")]
    assert page(win) == "network"
    assert win.online and win.next.get_label() == "Continue"
    assert "Connected by Wi-Fi: Shul Guest" in win.net_row.get_title()
    assert not win.wifi_group.get_visible()


def test_a_secured_network_asks_for_its_password_first():
    win = window()
    win._go("network")
    settle()
    dialog = win._join({"ssid": "Home", "secured": True})
    assert dialog is not None and "Home" in dialog.get_heading()
    assert win.client.joined == []
    dialog.get_extra_child().set_text("letmein")
    dialog.emit("response", "join")
    settle()
    assert win.client.joined == [("Home", "letmein")]


def test_a_refused_password_comes_back_to_the_page_with_the_reason():
    class Refusing(FakeClient):
        def connect_wifi(self, ssid, password=""):
            raise RuntimeError("That password was not accepted. Check it and try again.")

    setup.DaemonClient = lambda: Refusing()  # type: ignore[assignment]
    win = setup.Window(application=setup.App())
    win._go("network")
    settle()
    win._connect_wifi("Home", "wrong")
    settle()
    assert page(win) == "network"
    assert not win.online and win.next.get_label() == "Skip for now"


def test_already_online_by_cable_says_so_and_offers_no_list():
    class Wired(FakeClient):
        status = {"online": True, "kind": "ethernet", "name": "Wired connection 1",
                  "wifi_hardware": True}

    setup.DaemonClient = lambda: Wired()  # type: ignore[assignment]
    win = setup.Window(application=setup.App())
    win._go("network")
    settle()
    assert win.net_row.get_title().startswith("Connected by a network cable")
    assert not win.wifi_group.get_visible()
    assert win.next.get_label() == "Continue"


def test_no_wifi_card_says_a_cable_will_do_and_lets_the_person_skip():
    class Desktop(FakeClient):
        status = {"online": False, "kind": "", "name": "", "wifi_hardware": False}

    setup.DaemonClient = lambda: Desktop()  # type: ignore[assignment]
    win = setup.Window(application=setup.App())
    win._go("network")
    settle()
    assert "no Wi-Fi found" in win.net_row.get_title()
    assert not win.wifi_group.get_visible()
    assert win.next.get_sensitive() and win.next.get_label() == "Skip for now"


# -- the time zone step --------------------------------------------------------

def visible_zones(win):
    """The places the list shows, in the order it shows them."""
    found, index = [], 0
    while (row := win.tz_list.get_row_at_index(index)) is not None:
        if row.get_child_visible():
            found.append(row.zone.id)
        index += 1
    return found


def test_the_time_zone_step_follows_the_internet_step():
    tz = FakeTimezones()
    win = window(tz=tz)
    win._go("network")
    win._advance()
    assert page(win) == "timezone"
    assert win.next.get_label() == "Continue" and win.next.get_sensitive()
    assert win.back.get_visible()


def test_the_internet_guess_is_preselected_and_continue_sets_it():
    tz = FakeTimezones(guess="Asia/Jerusalem")
    win = window(tz=tz)
    win._go("timezone")
    settle()
    assert win.tz_chosen == "Asia/Jerusalem"
    assert win.tz_row.get_title() == "Jerusalem, Israel"
    assert "there now" in win.tz_row.get_subtitle()
    assert not win.tz_scroller.get_visible(), "no list of cities until one is searched for"
    win._advance()                      # Continue: one click
    settle()
    assert tz.set == ["Asia/Jerusalem"]
    assert page(win) == "admin"


@pytest.mark.parametrize("guess", ["", "Mars/Olympus_Mons"])
def test_no_guess_or_a_wrong_one_keeps_the_zone_the_machine_has(guess):
    tz = FakeTimezones(guess=guess, current="Europe/London")
    win = window(tz=tz)
    win._go("timezone")
    settle()
    assert win.tz_chosen == "Europe/London"
    assert win.tz_row.get_title() == "London, Britain (UK)"
    win._advance()
    settle()
    assert tz.set == ["Europe/London"]


def test_a_place_the_person_picks_is_what_gets_set_even_if_the_guess_comes_later():
    tz = FakeTimezones(guess="America/New_York", current="UTC")
    win = window(tz=tz)
    win._go("timezone")
    win._tz_pick("Asia/Jerusalem")      # before the guess has answered
    settle()
    assert win.tz_chosen == "Asia/Jerusalem"
    win._advance()
    settle()
    assert tz.set == ["Asia/Jerusalem"]


def test_searching_narrows_the_list_by_city_or_country_and_enter_takes_the_first():
    win = window()
    win._go("timezone")
    settle()
    win.tz_search.set_text("israel")
    win._tz_filter()
    assert win.tz_scroller.get_visible()
    assert visible_zones(win) == ["Asia/Jerusalem"]
    win.tz_search.set_text("new york")
    win._tz_filter()
    assert visible_zones(win) == ["America/New_York"]
    win.tz_search.set_text("new")
    win._tz_filter()
    assert visible_zones(win) == ["America/New_York", "Pacific/Auckland"], \
        "a city named New... comes before a country that is"
    win.tz_search.set_text("lon")
    win._tz_filter()
    win._tz_pick_first()
    assert win.tz_chosen == "Europe/London"
    # Chosen: the list goes away and the choice is what the page shows.
    assert win.tz_search.get_text() == "" and not win.tz_scroller.get_visible()
    assert win.tz_row.get_title() == "London, Britain (UK)"


def test_a_zone_that_cannot_be_set_is_told_and_does_not_trap_the_person():
    class Refusing(FakeTimezones):
        def set_zone(self, zone_id):
            raise RuntimeError("timedated is not running")

    win = window(tz=Refusing())
    win._go("timezone")
    settle()
    win._advance()
    settle()
    assert page(win) == "admin"


def test_the_place_names_are_text_not_markup():
    # "Trinidad & Tobago" is a country name, not a broken entity.
    win = window()
    assert not win.tz_row.get_use_markup()
    assert all(not r.get_use_markup() for r in rows(win.tz_list) if hasattr(r, "zone"))


def test_tpm_is_optional_and_scheduling_clears_the_password(monkeypatch):
    monkeypatch.setattr(setup, "_run_async", lambda work, done, error: done(work()))
    win = window()
    status = {"encrypted": True, "supported": True, "recovery_saved": True,
              "message": "Encrypted", "tpm": {"available": True, "pending": False,
              "enrolled": False, "message": "Automatic unlock is optional."}}
    win.client.disk_security = lambda: status
    seen = []
    def configure(password, enabled):
        seen.append((password, enabled))
        status["tpm"]["pending"] = enabled
    win.client.setup_disk_tpm = configure
    win._go("disk")
    assert win.next.get_sensitive(), "TPM must not be required to finish setup"
    assert win.tpm_save.get_visible() and not win.tpm_choice.get_active()
    win.tpm_choice.set_active(True)
    win.tpm_password.set_text("disk-test-password")
    win._save_tpm_choice()
    assert seen == [("disk-test-password", True)]
    assert win.tpm_password.get_text() == ""
    assert win.tpm_choice.get_active()
    win.tpm_choice.set_active(False)
    win._save_tpm_choice()
    assert seen[-1] == ("", False)


def test_no_tpm_keeps_encryption_and_recovery_available(monkeypatch):
    monkeypatch.setattr(setup, "_run_async", lambda work, done, error: done(work()))
    win = window()
    win.client.disk_security = lambda: {"encrypted": True, "supported": True,
        "recovery_saved": True, "message": "Encrypted", "tpm": {"available": False,
        "message": "This computer needs its disk password."}}
    win._go("disk")
    assert win.disk_status.get_title() == "Disk encrypted"
    assert win.next.get_sensitive()
    assert not win.tpm_choice.get_visible()
    assert "disk password" in win.tpm_status.get_subtitle()


def test_disk_recovery_and_tpm_controls_can_scroll_on_a_small_laptop():
    win = window()
    disk_page = win.stack.get_child_by_name("disk")
    scroller = disk_page.get_ancestor(Gtk.ScrolledWindow)
    assert scroller is not None
    assert scroller.get_policy()[1] == Gtk.PolicyType.AUTOMATIC
    assert win.next.get_ancestor(Gtk.ScrolledWindow) is None, "Continue must remain outside the form"


# -- the guardian step (#80) ---------------------------------------------------------

def _finish(win):
    seen = []
    win.client.finish_setup = lambda *a: seen.append(("password", a))
    win.client.finish_setup_with_guardian_account = lambda *a: seen.append(("account", a))
    win._finish()
    for _ in range(200):
        _drain_once()
        if seen:
            break
    return seen


def _drain_once():
    import time

    from gi.repository import GLib

    while GLib.MainContext.default().pending():
        GLib.MainContext.default().iteration(False)
    time.sleep(0.01)


def _at_guardian(admin=""):
    win = window(admin)
    win.username.set_text("avi")
    win.admin_pw.entry.set_text("avi-login-1")
    win.admin_pw.confirm.set_text("avi-login-1")
    win._go("guardian")
    return win


def _type_guardian_password(win, pw="dina-login-1"):
    win.guardian_pw.entry.set_text(pw)
    win.guardian_pw.confirm.set_text(pw)


def test_no_guardian_is_the_default_and_shows_nothing_to_fill_in():
    win = _at_guardian()
    assert win._guardian_choice() == "none" and win.next.get_sensitive()
    for group in (win.guardian_way_group, win.guardian_name_group, win.guardian_pw_group):
        assert not group.get_visible()
    assert _finish(win) == [("password", ("", "avi-login-1"))]


def test_a_guardian_password_is_also_the_boot_menus():
    # The administrator knows their own password, and the boot menu is the
    # way round the guardian.
    win = _at_guardian()
    win.guardian_kind["password"].set_active(True)
    assert not win.guardian_name_group.get_visible() and not win.next.get_sensitive()
    _type_guardian_password(win)
    assert win.next.get_sensitive()
    win._advance()
    assert page(win) == "protect"
    assert "guardian's password" in win.grub_switch.get_subtitle()
    assert _finish(win) == [("password", ("dina-login-1", "dina-login-1"))]


@pytest.mark.parametrize("way, two_way", [("two", True), ("one", False)])
def test_a_guardian_account_is_created_with_the_guardians_password(way, two_way):
    win = _at_guardian()
    win.guardian_kind["account"].set_active(True)
    win.guardian_way[way].set_active(True)
    win.guardian_full.set_text("Dina Levi")
    assert win.guardian_user.get_text() == "dlevi"
    _type_guardian_password(win)
    assert win.next.get_sensitive()
    assert _finish(win) == [("account", ("dlevi", "Dina Levi", "dina-login-1", two_way,
                                         "dina-login-1"))]


@pytest.mark.parametrize("name", ["", "avi", "9lives"])
def test_the_guardian_needs_an_account_of_their_own(name):
    win = _at_guardian()
    win.guardian_kind["account"].set_active(True)
    _type_guardian_password(win)
    win.guardian_user.set_text(name)
    assert not win.next.get_sensitive()


def test_a_resumed_setup_with_a_guardian_needs_no_separate_boot_password():
    win = window("avi")
    assert page(win) == "guardian"
    win._go("protect")
    assert not win._page_valid(), "nobody's password is known"
    win._go("guardian")
    win.guardian_kind["password"].set_active(True)
    _type_guardian_password(win)
    win._go("protect")
    assert win._page_valid()
