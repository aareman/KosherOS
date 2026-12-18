"""POM OS Store — browse and install applications.

Open to every user. What it shows is decided by kosherd for the account
at the keyboard (kosherd.appaccess): the apps an administrator has
approved, or — for an account opened to the whole store — everything on
Flathub minus the kinds and apps blocked for it and minus anything rated
above the computer's content ceiling. So anything listed here is already
something this account may have. Installs are performed by kosherd (this
app has no privileges of its own) and progress arrives over D-Bus.

It looks like a store — it opens on the categories, a search box is always
in the header, and choosing a category (or searching) moves the categories
into a sidebar with the apps beside them — and it opens quickly, because
everything it draws is local: the list is one D-Bus reply from an index
kosherd already holds, and each icon is a file flatpak already downloaded
beside the remote's catalogue. Nothing here parses the 40 MB app index or
touches the network, and a shelf of thousands is drawn a page at a time.
"""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from kosherd import appkinds  # noqa: E402
from kosherd import gtktheme  # noqa: E402
from kosherd.client import CLEANUP_REF, DaemonClient  # noqa: E402

APP_ID = "org.kosherlinux.Store"

# The shelves are the kinds of app kosherd blocks by (kosherd.appkinds):
# one vocabulary, so what the admin app calls Games is exactly this shelf.
SHELVES = appkinds.KINDS
ICON_SIZE = 48
FALLBACK_ICON = "application-x-executable"
# When an app has no icon on this machine at all — a fresh install whose
# flatpak metadata has not been fetched yet, or an app whose publisher
# shipped none — draw a lettered tile in its category's colour rather than
# the same grey box forty times. It is distinct per app, instant, and looks
# deliberate instead of broken.
SHELF_TINTS = appkinds.KIND_TINTS
SHELF_ICONS = appkinds.KIND_ICONS
# How many cards a shelf draws before offering the rest. The whole store
# is thousands of apps; a grid of thousands of widgets takes seconds on
# the hardware this runs on, and nobody reads past the first screens
# without searching anyway.
PAGE_SIZE = 80

def _tint_css() -> bytes:
    rules = [".app-letter { border-radius: 12px; font-weight: 800; color: #ffffff; }"]
    for shelf, colour in SHELF_TINTS.items():
        rules.append(f".app-letter.{shelf} {{ background-color: {colour}; }}")
    return "\n".join(rules).encode()


CSS = b"""
.app-card { padding: 12px 14px; }
.app-card button.pill { min-height: 26px; padding: 2px 16px; font-size: 0.92em; }
.app-card:hover { background-color: alpha(currentColor, 0.04); }
.app-card .source-tag { padding: 0 6px; border-radius: 6px; background-color: alpha(currentColor, 0.08); }
.shelf-tile { padding: 8px; }
.app-letter { border-radius: 12px; }
.shelf-tile:hover { background-color: alpha(currentColor, 0.05); }
"""


def _error_text(e: Exception) -> str:
    import re

    msg = re.sub(r"^.*?GDBus\.Error:[\w.]+: ", "", str(e))
    return re.sub(r" \(\d+\)$", "", msg)


def _run_async(work, on_done, on_error) -> None:
    def runner():
        try:
            result = work()
        except Exception as e:  # noqa: BLE001
            GLib.idle_add(on_error, e)
        else:
            GLib.idle_add(on_done, result)

    threading.Thread(target=runner, daemon=True).start()


SOURCE_LABELS = {"flatpak": "Flatpak", "nix": "Nix", "upstream": "Official build",
                 "image": "Built in"}


def source_of(app: dict) -> str:
    """How an app is installed, as the card says it: an entry may say so
    (`source`), else the ref does — nixpkgs#… is a Nix package into the
    account's profile, upstream#… the developer's own build into the
    account's home, anything else a Flatpak from Flathub."""
    ref = str(app.get("ref", ""))
    key = app.get("source") or ("nix" if ref.startswith("nixpkgs#")
                                else "upstream" if ref.startswith("upstream#") else "flatpak")
    return SOURCE_LABELS.get(key, key.capitalize())


def shelf_of(app: dict) -> str:
    """Which shelf an app belongs on, from the categories its publisher set."""
    return appkinds.kind_of(app)


def icon_candidates(app: dict) -> list[str]:
    """Themed icon names to try for an app, best first.

    Its own id (an installed flatpak exports its icon under that name), any
    name the catalogue carries, then the icon for the shelf it sits on — so
    a browser without an icon still looks like a browser, rather than
    twenty identical grey boxes down the page.
    """
    names = [app["ref"], app.get("icon_name") or "",
             app["ref"].rsplit(".", 1)[-1].lower()]
    names += list(SHELF_ICONS.get(shelf_of(app), ()))
    names.append(FALLBACK_ICON)
    return [n for n in dict.fromkeys(names) if n]


def letter_tile(app: dict, size: int = ICON_SIZE) -> Gtk.Label:
    """The app's initial on a tile in its category's colour.

    What is drawn when the machine has no icon for an app: distinct per
    app, and it reads as a choice rather than a missing file.
    """
    name = (app.get("name") or app["ref"].rsplit(".", 1)[-1]).strip()
    letter = next((c for c in name if c.isalnum()), "?").upper()
    label = Gtk.Label(label=letter, width_request=size, height_request=size,
                      valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    label.add_css_class("app-letter")
    label.add_css_class(shelf_of(app))
    # Sized to the tile rather than to the theme, so it matches a real icon.
    attrs = Pango.AttrList()
    attrs.insert(Pango.attr_scale_new(size / 24))
    label.set_attributes(attrs)
    return label


def shelf_icon(key: str) -> str:
    """Use symbolic icons so the category grid can follow the accent."""
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    for icon in SHELF_ICONS.get(key, ()):
        if theme.has_icon(icon + "-symbolic"):
            return icon + "-symbolic"
    return "document-new-symbolic" if key == "work" else "view-grid-symbolic"


def app_icon(app: dict, size: int = ICON_SIZE) -> Gtk.Widget:
    """The app's icon: the file flatpak cached or the app exported, else a
    themed icon, else a lettered tile. Never a network fetch, never an
    error, and never an empty space."""
    from kosherd import apps as apps_mod

    try:
        path = apps_mod.icon_file(app, size)
    except Exception:  # noqa: BLE001 - an icon is never worth a failure
        path = ""
    if path:
        return Gtk.Image(pixel_size=size, file=path)
    display = Gdk.Display.get_default()
    theme = Gtk.IconTheme.get_for_display(display) if display is not None else None
    if theme is not None:
        for name in icon_candidates(app):
            if name != FALLBACK_ICON and theme.has_icon(name):
                return Gtk.Image(pixel_size=size, icon_name=name)
    return letter_tile(app, size)


class AppCard(Gtk.Box):
    """One app: icon, name, what it is, and the button that acts on it."""

    def __init__(self, app: dict, store: "Window", detailed: bool = False):
        # A fixed height as well as a fixed width: a summary that wraps to
        # two lines on a narrow card and one on a wide one changed the row
        # height, which changed whether the list needed a scrollbar, which
        # changed the width — the loop a person sees as flickering.
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                         width_request=280, height_request=96)
        self.app = app
        self.ref = app["ref"]
        self.store = store
        self.add_css_class("card")
        self.add_css_class("app-card")

        top = Gtk.Box(spacing=12)
        top.append(app_icon(app, size=80 if detailed else ICON_SIZE))
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                        hexpand=True)
        title = Gtk.Label(label=app.get("name", self.ref), xalign=0, ellipsize=3,
                          max_width_chars=18)
        title.add_css_class("heading")
        title.set_tooltip_text(app.get("name", self.ref))
        # An ellipsizing label may shrink to its first letter: beside a
        # long tag ("Official build") Hex showed as "H…". A short name
        # keeps all of itself; a long one still gives way to the tag.
        title.set_width_chars(min(len(app.get("name", self.ref)), 4))
        if detailed:
            title.set_ellipsize(Pango.EllipsizeMode.NONE)
            title.set_wrap(True)
            title.add_css_class("title-2")
        # How it is installed, beside the name: a Flatpak from Flathub or a
        # Nix package into this account's own profile. Two different things
        # (one is system-wide and sandboxed, the other is yours and on your
        # PATH), and a person choosing between the two VS Codes needs to
        # see which is which.
        heading = Gtk.Box(spacing=6)
        heading.append(title)
        tag = Gtk.Label(label=source_of(app), valign=Gtk.Align.CENTER)
        tag.add_css_class("caption")
        tag.add_css_class("dim-label")
        tag.add_css_class("source-tag")
        heading.append(tag)
        names.append(heading)
        subtitle = Gtk.Label(label=app.get("summary") or self.ref, xalign=0, wrap=True,
                             lines=2, ellipsize=3, max_width_chars=24,
                             valign=Gtk.Align.START)
        subtitle.add_css_class("dim-label")
        subtitle.add_css_class("caption")
        subtitle.set_tooltip_text(app.get("summary") or self.ref)
        if detailed:
            subtitle.set_lines(-1)
            subtitle.set_ellipsize(Pango.EllipsizeMode.NONE)
            subtitle.set_max_width_chars(60)
        names.append(subtitle)
        top.append(names)

        # A small, quiet button at the end of the row. It used to be a
        # full-width blue bar on every card, which shouted louder than the
        # apps themselves; in a store the app is the thing being looked at
        # and the button is what you reach for once you have chosen.
        # One width whatever it says (Install, Update, Remove, or greyed
        # out while busy), so the card never changes size under it.
        self.button = Gtk.Button(valign=Gtk.Align.CENTER, width_request=96)
        self.button.add_css_class("pill")
        self.button.connect("clicked", self._on_clicked)
        self.button.set_cursor_from_name("pointer")
        top.append(self.button)
        # Beside Update, so an app with an update waiting can still be
        # removed: the one button is the update then, and an app that only
        # ever said Update could not be got rid of anywhere.
        self.remove_button = Gtk.Button(icon_name="user-trash-symbolic",
                                        valign=Gtk.Align.CENTER)
        self.remove_button.add_css_class("flat")
        self.remove_button.add_css_class("circular")
        self.remove_button.connect("clicked", lambda _b: self._act("remove"))
        self.remove_button.set_cursor_from_name("pointer")
        top.append(self.remove_button)
        self.show_remove(False)
        self.append(top)

        # A progress bar is as wide as its text unless the text may be cut:
        # nix and flatpak report long lines, and each one widened the card
        # and pushed the whole grid about.
        self.progress = Gtk.ProgressBar(show_text=True, visible=False,
                                        valign=Gtk.Align.CENTER,
                                        ellipsize=Pango.EllipsizeMode.END)
        self.append(self.progress)
        # The store remembers what is in hand, so a card built while an
        # install is running shows the progress rather than an Install
        # button that would start it a second time.
        percent, status = store.work_of(self.ref)
        self.set_state(store.state_of(self.ref), percent, status)

    def set_state(self, state: str, percent: int = 0, status: str = "") -> None:
        self.state = state
        busy = state == "working"
        self.progress.set_visible(busy)
        if busy:
            # The buttons stay where they are, greyed out, rather than
            # going away: a row that loses a button reflows its text.
            if not self.button.get_label():
                self.button.set_label("Working")
            self.button.set_sensitive(False)
            self.remove_button.set_sensitive(False)
            self.progress.set_fraction(percent / 100)
            self.progress.set_text(status or f"{percent}%")
            return
        self.show_remove(state == "update")
        if state == "update":
            # Installed, and a newer build is on the remote. The main button
            # is the update; the small one beside it removes the app.
            self.button.set_label("Update")
            self.button.set_css_classes(["pill", "suggested-action"])
            self.button.set_sensitive(True)
            self.button.set_tooltip_text(self.store.update_words(self.ref))
            self.remove_button.set_sensitive(self.store.is_admin)
            self.remove_button.set_tooltip_text(
                "Remove" if self.store.is_admin else "Only an admin can remove apps")
            return
        if state == "installed":
            self.button.set_label("Remove")
            self.button.set_css_classes(["pill", "flat"])
            self.button.set_sensitive(self.store.is_admin)
            self.button.set_tooltip_text(
                None if self.store.is_admin else "Only an admin can remove apps")
        else:
            self.button.set_label("Install")
            self.button.set_css_classes(["pill"])
            self.button.set_sensitive(self.store.can_install)
            self.button.set_tooltip_text(
                None if self.store.can_install else
                "App installation is turned off for your account")

    def show_remove(self, on: bool) -> None:
        """The small Remove beside Update. Its place is kept when it is not
        there (it is only invisible), so the card is one width in every
        state and finishing an update does not narrow it."""
        self.remove_button.set_opacity(1 if on else 0)
        self.remove_button.set_can_target(on)
        self.remove_button.set_can_focus(on)
        self.remove_shown = on

    def _on_clicked(self, _b) -> None:
        self._act({"installed": "remove", "update": "update"}.get(self.state, "install"))

    def _act(self, what: str) -> None:
        before = self.state
        if before == "working":
            return  # already in hand: a second request is an error, not a wish
        # Several apps can be requested at once; kosherd queues them.
        self.store.work_started(self.ref)
        self.set_state("working", 0, "Queued…")
        work = {"remove": self.store.client.remove_app,
                "update": self.store.client.update_app,
                "install": self.store.client.install_app}[what]

        def on_error(e):
            self.store.work_ended(self.ref)
            self.set_state(before)
            self.store.toast(_error_text(e))

        _run_async(lambda: work(self.ref), lambda _r: None, on_error)


class ShelfTile(Gtk.Box):
    """One category on the home page: what it is, and how much is on it."""

    def __init__(self, key: str, label: str, count: int, icon: str, words: str = ""):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         width_request=190, height_request=120)
        self.key = key
        self.add_css_class("card")
        self.add_css_class("shelf-tile")
        image = Gtk.Image(icon_name=icon, pixel_size=40, margin_top=14)
        self.append(image)
        name = Gtk.Label(label=label, wrap=True, justify=Gtk.Justification.CENTER)
        name.add_css_class("heading")
        self.append(name)
        n = Gtk.Label(label=words or (f"{count} app" if count == 1 else f"{count} apps"))
        n.add_css_class("dim-label")
        n.add_css_class("caption")
        self.append(n)
        self.append(Gtk.Box(vexpand=True))


class Window(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs, title="POM OS Store",
                         default_width=980, default_height=700)
        gtktheme.install()
        self.client = DaemonClient()
        self.installed: set[str] = set()
        # Everything installed on this machine as the daemon reports it,
        # which is not the same as "catalogue entries whose ref is
        # installed": an app approved once and installed is still here.
        self.installed_apps: list[dict] = []
        # ref -> (percent, what it is doing). Kept by the window, not by
        # the card, so rebuilding the grid never loses an install.
        self.working: dict[str, tuple[int, str]] = {}
        self.updates: dict[str, dict] = {}   # ref -> what is new about it
        self.cards: dict[str, AppCard] = {}
        self.can_install = True
        self.is_admin = False
        self.catalog: list[dict] = []
        # What kind of list this is ("approved" or "store") and whether
        # the daemon has the store's index yet; both change the words.
        self.access = "approved"
        self.ready = True
        self.shelf = "all"
        # How many cards the current shelf is showing (see PAGE_SIZE).
        self.page = PAGE_SIZE
        self.detail_page = None
        self.details_cache = {}
        self._load_css()

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)

        # The search box is always there, in the header, because looking for
        # something by name is what people do in a store.
        self.search = Gtk.SearchEntry(placeholder_text="Search apps",
                                      width_request=320)
        # Let GTK forward typing from the window while preserving shortcuts
        # and normal keyboard navigation in the focused widget.
        self.search.set_key_capture_widget(self)
        self.search.connect("search-started", lambda entry: entry.grab_focus())
        self.search.connect("search-changed", lambda _e: self._on_search())
        self.back = Gtk.Button(icon_name="go-previous-symbolic",
                               tooltip_text="All categories", visible=False)
        self.back.set_cursor_from_name("pointer")
        self.back.connect("clicked", lambda _b: self.go_back())
        header = Adw.HeaderBar(title_widget=self.search)
        header.pack_start(self.back)
        # One click for the lot, shown only on the Updates shelf.
        self.update_all = Gtk.Button(label="Update all", visible=False,
                                     tooltip_text="Install all available app updates")
        self.update_all.add_css_class("suggested-action")
        self.update_all.set_cursor_from_name("pointer")
        self.update_all.connect("clicked", lambda _b: self._update_all())
        header.pack_end(self.update_all)
        # Leftover runtimes: what removed apps left behind. Shown on the
        # Installed shelf when there is something to free (#115).
        self.cleanup_button = Gtk.Button(label="Free up space", visible=False)
        self.cleanup_button.set_cursor_from_name("pointer")
        self.cleanup_button.connect("clicked", lambda _b: self._free_space())
        header.pack_end(self.cleanup_button)
        # Asking the remote what is new. The shelf can only show an update
        # flatpak already knows about, and nothing else on the machine
        # fetches that, so the check is a thing a person can press.
        self.check_button = Gtk.Button(label="Check for updates", visible=False,
                                       tooltip_text="Check for new versions of installed apps")
        self.check_button.set_cursor_from_name("pointer")
        self.check_button.connect("clicked", lambda _b: self._check_updates())
        header.pack_end(self.check_button)
        self.refresh_button = Gtk.Button(icon_name="view-refresh-symbolic",
                                          tooltip_text="Refresh app list")
        self.refresh_button.connect("clicked", lambda _b: self.reload())
        header.pack_end(self.refresh_button)

        # Home: the categories themselves, which is what a store opens on.
        self.tiles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                 homogeneous=True, column_spacing=14, row_spacing=14,
                                 min_children_per_line=2, max_children_per_line=4,
                                 valign=Gtk.Align.START, margin_top=6, margin_bottom=24)
        self.tiles.connect("child-activated", self._on_tile)
        home_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                           margin_start=18, margin_end=18, margin_top=18)
        self.heading = Gtk.Label(label="Approved apps", xalign=0)
        self.heading.add_css_class("title-2")
        home_box.append(self.heading)
        self.home_subtitle = Gtk.Label(xalign=0, wrap=True)
        self.home_subtitle.add_css_class("dim-label")
        home_box.append(self.home_subtitle)
        shortcuts = Gtk.Box(spacing=8)
        for key, label in (("installed", "Installed apps"), ("updates", "Updates")):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda _b, shelf=key: self.show_shelf(shelf))
            shortcuts.append(button)
        home_box.append(shortcuts)
        home_box.append(self.tiles)
        home_clamp = Adw.Clamp(maximum_size=980)
        home_clamp.set_child(home_box)
        home_scroller = Gtk.ScrolledWindow(vexpand=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        home_scroller.set_child(home_clamp)

        # Browsing or searching: the categories move to a sidebar and the
        # results fill the page beside them.
        self.sidebar = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                   margin_top=8, margin_start=8, margin_end=8)
        self.sidebar.add_css_class("navigation-sidebar")
        self.sidebar.connect("row-selected", self._on_sidebar)
        sidebar_scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                              width_request=210, vexpand=True)
        sidebar_scroller.set_child(self.sidebar)

        # Exactly two columns, or exactly one when the window is narrow.
        # Left to choose between one and two for itself, the grid and the
        # scrollbar chased each other — two columns made the cards narrow,
        # narrow cards made the list taller, a taller list wanted a
        # scrollbar, and the scrollbar left room for only one column. The
        # count now follows the window's width and nothing else.
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                activate_on_single_click=True,
                                homogeneous=True, column_spacing=12, row_spacing=12,
                                min_children_per_line=2, max_children_per_line=2,
                                margin_start=14, margin_end=14, margin_top=12,
                                margin_bottom=18, valign=Gtk.Align.START)
        self.grid.connect("child-activated", lambda _grid, child:
                          self.show_details(child.get_child().app))
        # The rest of a long shelf, a page at a time, under the grid.
        self.more = Gtk.Button(halign=Gtk.Align.CENTER, margin_bottom=18, visible=False)
        self.more.add_css_class("pill")
        self.more.set_cursor_from_name("pointer")
        self.more.connect("clicked", lambda _b: self._show_more())
        grid_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        grid_box.append(self.grid)
        grid_box.append(self.more)
        grid_scroller = Gtk.ScrolledWindow(vexpand=True, hexpand=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        grid_scroller.set_child(grid_box)
        self.empty = Adw.StatusPage(icon_name="system-search-symbolic", vexpand=True)
        self.results = Gtk.Stack()
        self.results.add_named(grid_scroller, "grid")
        self.results.add_named(self.empty, "empty")

        browse = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        browse.append(sidebar_scroller)
        browse.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        browse.append(self.results)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(home_scroller, "home")
        self.stack.add_named(browse, "browse")
        self.load_status = Adw.StatusPage(title="Loading apps…",
                                         child=Gtk.Spinner(spinning=True))
        self.stack.add_named(self.load_status, "loading")
        self.stack.set_visible_child_name("loading")

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self.stack)
        self.toasts.set_child(view)

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 880sp"))
        narrow.add_setter(self.grid, "min-children-per-line", 1)
        narrow.add_setter(self.grid, "max-children-per-line", 1)
        self.add_breakpoint(narrow)

        self.client.connect_app_signals(self._on_progress, self._on_finished)
        self.reload()

    @staticmethod
    def _load_css() -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS + b"\n" + _tint_css())
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=text, timeout=5))

    # -- data ------------------------------------------------------------------

    def reload(self) -> None:
        self.refresh_button.set_sensitive(False)
        if self.stack.get_visible_child_name() == "loading":
            self.load_status.set_title("Loading apps…")
            self.load_status.set_description("")
            self.load_status.set_child(Gtk.Spinner(spinning=True))

        def load():
            access, ready = "approved", True
            try:
                store = self.client.list_store_apps()
                catalog = store.get("apps", [])
                access = store.get("access", "approved")
                ready = bool(store.get("ready", True))
            except Exception:  # noqa: BLE001 - an older daemon has only the approved list
                catalog = self.client.list_catalog().get("apps", [])
            installed = set(self.client.list_installed())
            # Only calls that are free for every account. The Store opens on
            # a child's account without a password, and the whole policy or
            # who installed what are an administrator's to read: asking for
            # them put the password prompt on the screen.
            details = []
            try:
                details = self.client.list_my_installed_details()
            except Exception:  # noqa: BLE001 - an older daemon has only the refs
                pass
            mine = None
            try:
                mine = self.client.get_my_settings()
            except Exception:  # noqa: BLE001 - never fail the store over this
                pass
            updates = {}
            try:
                updates = {u["ref"]: u for u in self.client.list_app_updates()}
            except Exception:  # noqa: BLE001 - a store with no update news still opens
                pass
            unused = []
            try:
                unused = self.client.list_unused_apps()
            except Exception:  # noqa: BLE001 - an older daemon has no cleanup
                pass
            return catalog, installed, details, mine, updates, access, ready, unused

        def on_done(result):
            self.refresh_button.set_sensitive(True)
            if self.stack.get_visible_child_name() == "loading":
                self.stack.set_visible_child_name("home")
            (self.catalog, self.installed, self.installed_apps, mine, self.updates,
             self.access, self.ready, self.unused) = result
            if mine and mine.get("managed"):
                self.can_install = mine.get("can_install_apps", True)
                self.is_admin = mine.get("admin", False)
            self._render_home()
            self._render_sidebar()
            self._render()
            self._sync_detail_action()

        def on_error(e):
            self.refresh_button.set_sensitive(True)
            if self.stack.get_visible_child_name() != "loading":
                self.toast("Could not refresh apps: " + _error_text(e))
                return
            self.load_status.set_title("Could not load apps")
            self.load_status.set_description(_error_text(e))
            retry = Gtk.Button(label="Try again", halign=Gtk.Align.CENTER)
            retry.add_css_class("suggested-action")
            retry.connect("clicked", lambda _b: self.reload())
            self.load_status.set_child(retry)

        _run_async(load, on_done, on_error)

    def state_of(self, ref: str) -> str:
        if ref in self.working:
            return "working"
        if ref in self.updates:
            return "update"
        return "installed" if ref in self.installed else "available"

    def work_of(self, ref: str) -> tuple[int, str]:
        """How far along this app is, if anything is happening to it."""
        return self.working.get(ref, (0, "Queued…"))

    def work_started(self, ref: str, status: str = "Queued…") -> None:
        """Remember that an app is being worked on. The card used to hold
        this by itself and forgot the moment the grid was rebuilt, so an
        app being installed showed an Install button, and pressing it
        asked for the same install twice — which is an error, not a wish."""
        fresh = ref not in self.working
        self.working[ref] = (0, status)
        if fresh:
            self._refresh_counts()

    def work_ended(self, ref: str) -> None:
        self.working.pop(ref, None)
        self._refresh_counts()

    def _refresh_counts(self) -> None:
        """The shelves that come and go: Installing, Updates, Installed."""
        self._render_home()
        self._render_sidebar()
        self._sync_detail_action()
        if self.shelf == "installing":
            self._render()

    @staticmethod
    def _readable(ref: str) -> str:
        """'org.gnome.Boxes' -> 'Boxes'. What to call an app the catalogue
        does not describe, rather than showing a person a ref."""
        return (ref.rsplit(".", 1)[-1] or ref).strip() or ref

    def installed_entries(self) -> list[dict]:
        """Every app installed on this computer, best names first.

        Taken from the daemon's own account of what is installed rather
        than by filtering the catalogue to refs that happen to be
        installed: an app that was approved when it was installed and has
        since left the list is still on the machine, and the Installed
        shelf that filtered the catalogue showed nothing at all for it.
        """
        catalog = {a["ref"]: a for a in self.catalog}
        if not self.installed_apps:
            return [catalog[ref] for ref in sorted(self.installed) if ref in catalog]
        out = []
        for detail in self.installed_apps:
            ref = detail.get("ref")
            if not ref:
                continue
            entry = {**detail, **catalog.get(ref, {})}
            entry["name"] = entry.get("name") or detail.get("name") or self._readable(ref)
            if detail.get("icon_name") and not entry.get("icon_name"):
                entry["icon_name"] = detail["icon_name"]
            if not entry.get("summary"):
                entry["summary"] = (
                    "Installed on this computer" if detail.get("approved", True)
                    else "Installed, but no longer on the approved list")
            out.append(entry)
        out.sort(key=lambda a: a["name"].lower())
        return out

    def installing_entries(self) -> list[dict]:
        """What is being installed, updated or removed right now — including
        work another window started, which arrives on the same signals."""
        catalog = {a["ref"]: a for a in self.catalog}
        known = {a["ref"]: a for a in self.installed_entries()}
        out = []
        for ref in sorted(self.working):
            entry = dict(catalog.get(ref) or known.get(ref) or {"ref": ref})
            entry["name"] = entry.get("name") or self._readable(ref)
            if not entry.get("summary"):
                entry["summary"] = self.working[ref][1] or "Working…"
            out.append(entry)
        return out

    def update_words(self, ref: str) -> str:
        """'Version 2.1 is available' / 'A newer build is available'."""
        info = self.updates.get(ref) or {}
        return (f"Version {info['version']} is available" if info.get("version")
                else "A new version is available")

    def shelf_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {"all": len(self.catalog),
                                  "installed": len(self.installed_entries()),
                                  "installing": len(self.working),
                                  "updates": len([a for a in self.catalog
                                                  if a["ref"] in self.updates])}
        for app in self.catalog:
            key = shelf_of(app)
            counts[key] = counts.get(key, 0) + 1
        return counts

    def shelves_with_apps(self) -> list[tuple[str, str]]:
        counts = self.shelf_counts()
        found = [(key, label) for key, label, _claims in SHELVES if counts.get(key)]
        # "Other", not "Everything else": next to an "All apps" tile the
        # latter read as the same thing twice. This is the shelf for apps
        # that fit no category, and that is all it is.
        if counts.get("other"):
            found.append(("other", "Other"))
        return found

    # -- home ---------------------------------------------------------------------

    def go_home(self) -> None:
        self._close_details()
        self.search.set_text("")
        self.shelf = "all"
        self.stack.set_visible_child_name("home")
        self.back.set_visible(False)
        self._render()

    def show_details(self, app: dict) -> None:
        from .details import DetailsPage

        self._close_details()
        self.detail_page = DetailsPage(app, self)
        self.stack.add_named(self.detail_page, "details")
        self.stack.set_visible_child_name("details")
        self.back.set_visible(True)
        self.back.set_tooltip_text("Back to apps")
        self.check_button.set_visible(False)
        self.update_all.set_visible(False)
        self.cleanup_button.set_visible(False)
        self.back.grab_focus()

    def _close_details(self) -> None:
        if self.detail_page is not None:
            self.detail_page.dispose_page()
            self.stack.remove(self.detail_page)
            self.detail_page = None
        self.back.set_tooltip_text("All categories")

    def go_back(self) -> None:
        if self.detail_page is None:
            self.go_home()
            return
        ref = self.detail_page.app["ref"]
        self._close_details()
        self.stack.set_visible_child_name("browse")
        self.check_button.set_visible(self.shelf == "updates")
        self.update_all.set_visible(self.shelf == "updates" and bool(self.shown_apps()))
        self._sync_cleanup_button(True)
        card = self.cards.get(ref)
        if card is not None:
            card.get_parent().grab_focus()

    def _sync_detail_action(self) -> None:
        if self.detail_page is not None:
            self.detail_page.sync_action()

    def _render_home(self) -> None:
        while (child := self.tiles.get_first_child()) is not None:
            self.tiles.remove(child)
        counts = self.shelf_counts()
        self.heading.set_label("Apps" if self.access == "store" else "Approved apps")
        self.home_subtitle.set_label(self.home_words(counts["all"]))
        # The home page is the shelves: the kinds of app, and all of them.
        # Updates, Installed and Installing are not kinds of app, and as
        # tiles here they crowded the categories out; they live in the
        # sidebar, always, with their counts — Updates with or without one
        # waiting, so the feature can be found.
        tiles = [(key, label, shelf_icon(key))
                 for key, label in self.shelves_with_apps()]
        tiles.append(("all", "All apps", "view-grid-symbolic"))
        for key, label, icon in tiles:
            child = Gtk.FlowBoxChild()
            words = ""
            child.set_child(ShelfTile(key, label, counts.get(key, 0), icon, words))
            child.key = key
            child.set_cursor_from_name("pointer")
            self.tiles.append(child)

    def home_words(self, total: int) -> str:
        """What the home page says under its heading: how many apps, and
        where they come from — an administrator's list, or the store."""
        if self.access == "store":
            words = (f"{total} {'app' if total == 1 else 'apps'} available for your account. "
                     "Browse a category or search by name."
                     if total else "No apps available yet.")
            if not self.ready:
                words += (" The app list is still downloading. Approved apps are available now.")
            return words
        if total:
            return (f"{total} approved {'app' if total == 1 else 'apps'}. "
                    "Browse a category or search by name.")
        return ("Ask an administrator to approve apps in POM OS Admin.")

    def _on_tile(self, _box, child) -> None:
        self.show_shelf(getattr(child, "key", "all"))

    # -- sidebar -------------------------------------------------------------------

    def _render_sidebar(self) -> None:
        while (child := self.sidebar.get_first_child()) is not None:
            self.sidebar.remove(child)
        counts = self.shelf_counts()
        rows = [("all", "All apps"), ("updates", "Updates"), ("installed", "Installed")]
        if counts["installing"]:
            rows.insert(0, ("installing", "Installing"))
        rows += self.shelves_with_apps()
        for key, label in rows:
            row = Gtk.ListBoxRow()
            row.key = key
            box = Gtk.Box(spacing=10, margin_top=6, margin_bottom=6,
                          margin_start=6, margin_end=6)
            icon = ("view-grid-symbolic" if key == "all" else
                    "emblem-ok-symbolic" if key == "installed" else
                    "folder-download-symbolic" if key == "installing" else
                    "software-update-available-symbolic" if key == "updates" else
                    shelf_icon(key))
            box.append(Gtk.Image(icon_name=icon, pixel_size=16))
            box.append(Gtk.Label(label=label, xalign=0, hexpand=True, ellipsize=3))
            count = Gtk.Label(label=str(counts.get(key, 0)))
            count.add_css_class("dim-label")
            count.add_css_class("caption")
            box.append(count)
            row.set_child(box)
            row.set_cursor_from_name("pointer")
            self.sidebar.append(row)
        self._select_sidebar(self.shelf)

    def _select_sidebar(self, key: str) -> None:
        row = self.sidebar.get_first_child()
        while row is not None:
            if getattr(row, "key", None) == key:
                self.sidebar.select_row(row)
                return
            row = row.get_next_sibling()

    def _on_sidebar(self, _list, row) -> None:
        if row is None:
            return
        key = getattr(row, "key", "all")
        if key != self.shelf:
            self.shelf = key
            self.page = PAGE_SIZE
            self._render()

    # -- searching and browsing ------------------------------------------------------

    def show_shelf(self, key: str) -> None:
        self._close_details()
        self.shelf = key
        self.page = PAGE_SIZE
        self.stack.set_visible_child_name("browse")
        self.back.set_visible(True)
        self._select_sidebar(key)
        self._render()

    def _on_search(self) -> None:
        text = self.search.get_text().strip()
        self.page = PAGE_SIZE
        if text and self.stack.get_visible_child_name() != "browse":
            self._close_details()
            # Searching takes you into the shelves, across everything.
            self.shelf = "all"
            self.stack.set_visible_child_name("browse")
            self.back.set_visible(True)
            self._select_sidebar("all")
        self._render()

    def shown_apps(self) -> list[dict]:
        needle = self.search.get_text().strip().lower()
        if self.shelf == "installed":
            pool = self.installed_entries()
        elif self.shelf == "installing":
            pool = self.installing_entries()
        else:
            pool = self.catalog
        found = []
        for app in pool:
            if self.shelf == "updates":
                if app["ref"] not in self.updates:
                    continue
            elif self.shelf not in ("all", "installed", "installing") \
                    and shelf_of(app) != self.shelf:
                continue
            if needle and needle not in app.get("name", "").lower() \
                    and needle not in app["ref"].lower() \
                    and needle not in (app.get("summary") or "").lower():
                continue
            found.append(app)
        found.sort(key=lambda a: a.get("name", a["ref"]).lower())
        return found

    def _render(self) -> None:
        while (child := self.grid.get_first_child()) is not None:
            self.grid.remove(child)
        self.cards.clear()
        shown = self.shown_apps()
        browsing = self.stack.get_visible_child_name() == "browse"
        self.update_all.set_visible(self.shelf == "updates" and bool(shown) and browsing)
        self.check_button.set_visible(self.shelf == "updates" and browsing)
        self._sync_cleanup_button(browsing)
        if not shown:
            self.results.set_visible_child_name("empty")
            self.more.set_visible(False)
            if self.search.get_text().strip():
                self.empty.set_title("No matching apps")
                self.empty.set_description("Try another search or choose a different category.")
            elif self.shelf == "updates":
                self.empty.set_title("No updates listed")
                self.empty.set_description("Choose “Check for updates” to look for new versions.")
            elif self.shelf == "installed":
                self.empty.set_title("No apps installed")
                self.empty.set_description("Apps you install appear here. Administrators can remove them.")
            elif self.shelf == "installing":
                self.empty.set_title("No app changes in progress")
                self.empty.set_description("Installations, updates and removals appear here.")
            elif not self.catalog and self.access == "store" and not self.ready:
                self.empty.set_title("Downloading the app list")
                self.empty.set_description(
                    "This computer is still downloading the list of apps. "
                    "Try again in a few minutes.")
            elif not self.catalog and self.access == "store":
                self.empty.set_title("No apps available")
                self.empty.set_description("Ask an administrator to review your app access settings.")
            elif not self.catalog:
                self.empty.set_title("No apps are approved yet")
                self.empty.set_description(
                    "Ask an administrator to approve apps in POM OS Admin.")
            else:
                self.empty.set_title("No apps in this category")
                self.empty.set_description("Try another category.")
            return
        self.results.set_visible_child_name("grid")
        for app in shown[:self.page]:
            card = AppCard(app, self)
            self.cards[card.ref] = card
            child = Gtk.FlowBoxChild()
            child.set_child(card)
            child.set_cursor_from_name("pointer")
            child.update_property([Gtk.AccessibleProperty.LABEL],
                                  [f"View details for {app.get('name', app['ref'])}"])
            self.grid.append(child)
        left = len(shown) - self.page
        self.more.set_visible(left > 0)
        if left > 0:
            self.more.set_label(f"Show {min(left, PAGE_SIZE)} more of {len(shown)}")

    def _show_more(self) -> None:
        self.page += PAGE_SIZE
        self._render()

    def _check_updates(self) -> None:
        """Ask the daemon to fetch the remote's news and say what is new."""
        self.check_button.set_sensitive(False)
        self.check_button.set_label("Checking…")

        def done(found):
            self.updates = {u["ref"]: u for u in found}
            self.check_button.set_sensitive(True)
            self.check_button.set_label("Check for updates")
            self._render_home()
            self._render_sidebar()
            self._render()
            self.toast(f"{len(found)} app can be updated" if len(found) == 1
                       else f"{len(found)} apps can be updated" if found
                       else "No app updates found")

        def failed(e):
            self.check_button.set_sensitive(True)
            self.check_button.set_label("Check for updates")
            self.toast(_error_text(e))

        _run_async(self.client.check_app_updates, done, failed)

    def _sync_cleanup_button(self, browsing: bool) -> None:
        """"Free up 1.2 GB" on the Installed shelf, when removed apps have
        left runtimes behind; nothing otherwise."""
        unused = getattr(self, "unused", None) or []
        show = self.shelf == "installed" and browsing and bool(unused)
        self.cleanup_button.set_visible(show)
        if show:
            total = sum(item.get("size", 0) for item in unused)
            self.cleanup_button.set_label(f"Free up {_size_words(total)}")
            count = len(unused)
            self.cleanup_button.set_tooltip_text(
                f"Remove {count} runtime{'s' if count != 1 else ''} that no installed app needs")

    def _free_space(self) -> None:
        self.cleanup_button.set_sensitive(False)

        def on_done(summary):
            self.toast(f"Freeing {_size_words(summary.get('size', 0))}…"
                       if summary.get("count") else "Nothing to remove")

        def on_error(e):
            self.cleanup_button.set_sensitive(True)
            self.toast(_error_text(e))

        _run_async(self.client.remove_unused_apps, on_done, on_error)

    def _update_all(self) -> None:
        for ref in list(self.updates):
            self.work_started(ref)
        for ref, card in self.cards.items():
            if ref in self.updates:
                card.set_state("working", 0, "Queued…")

        def on_done(count):
            self.toast(f"Updating {count} app" + ("" if count == 1 else "s"))

        def on_error(e):
            self._render()
            self.toast(_error_text(e))

        _run_async(self.client.update_all_apps, on_done, on_error)

    # -- progress ------------------------------------------------------------------

    def _on_progress(self, ref: str, percent: int, status: str) -> None:
        if ref == CLEANUP_REF:
            return  # not an app: no card, no Installing shelf
        fresh = ref not in self.working
        self.working[ref] = (percent, status)
        card = self.cards.get(ref)
        if card is not None:
            card.set_state("working", percent, status)
        self._sync_detail_action()
        if fresh:
            # Something this window did not start — the admin app, or an
            # update — is now in hand. It belongs on the Installing shelf.
            self._refresh_counts()

    def _on_finished(self, ref: str, ok: bool, error: str) -> None:
        if ref == CLEANUP_REF:
            self.cleanup_button.set_sensitive(True)
            self.toast("Leftover runtimes removed" if ok else (error or "Could not free space"))
            self.reload()
            return
        self.working.pop(ref, None)
        card = self.cards.get(ref)
        name = card.app.get("name", ref) if card else ref
        if ok:
            if ref in self.updates:
                self.toast(f"{name} updated")
            else:
                self.toast(f"{name} is ready" if ref not in self.installed
                           else f"{name} removed")
            self.reload()
        else:
            if card is not None:
                card.set_state(self.state_of(ref))
            self._refresh_counts()
            self.toast(error or f"{name} failed")


def _size_words(size: int) -> str:
    """'412 MB' or '1.2 GB', for the Free up button."""
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.1f} GB"
    return f"{max(1, round(size / 1024 ** 2))} MB"


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        (self.get_active_window() or Window(application=self)).present()


def main() -> int:
    return App().run(None)


if __name__ == "__main__":
    raise SystemExit(main())
