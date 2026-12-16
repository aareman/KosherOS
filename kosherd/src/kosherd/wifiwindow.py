"""In each person's session: the sign-in page of a hotel's or an airport's Wi-Fi.

kosherd finds the page (wifiportal.py) and says so on the system bus. This helper
runs in every graphical session as the person signed in
(kosher-wifi-sign-in.service) and opens the page in a small window of its own,
with nothing kept afterwards. It is an ordinary program of that person's, so
the page goes through their filter like everything else they open.

The window closes by itself once the internet answers. Somebody who closes it
before that gets a notice to open it again.

The helper stays small for the whole session; the window, which needs GTK and
WebKit, is a process of its own (`kosher-wifi-sign-in --window URL`).
"""

from __future__ import annotations

import logging
import subprocess
import sys

log = logging.getLogger("kosher-wifi-sign-in")

APP_NAME = "KosherOS"
ICON = "network-wireless-symbolic"
TITLE = "Sign in to Wi-Fi"
AGAIN_SUMMARY = "This Wi-Fi still needs you to sign in"
AGAIN_BODY = "The internet will not work until you do."
AGAIN_ACTION = "open"
AGAIN_LABEL = "Open sign-in page"
BAD_CERTIFICATE = ("This page's security certificate is not valid, so it was not opened. "
                   "Ask the front desk whether the Wi-Fi has another sign-in page.")
FAILED = "The sign-in page did not load."


class Helper:
    """The decisions, apart from the buses. `start(url)` opens the window and
    returns its process; `notify()` sends the notice and returns its id."""

    def __init__(self, start, notify):
        self._start, self._notify = start, notify
        self.url = ""
        self.window = None
        self._notice = 0

    def changed(self, url: str) -> None:
        self.url = url
        if url:
            self.show()
        elif self.window is not None:
            window, self.window = self.window, None
            window.terminate()

    def show(self) -> None:
        if self.url and self.window is None:
            self.window = self._start(self.url)

    def closed(self, window) -> None:
        """A window's process ended."""
        if window is not self.window:
            return          # one that changed("") closed
        self.window = None
        if self.url:
            try:
                self._notice = int(self._notify() or 0)
            except Exception as e:  # noqa: BLE001 - a lost notice is not a reason to exit
                log.warning("could not show the notification: %s", e)

    def action(self, notification_id: int, key: str) -> None:
        if key == AGAIN_ACTION and int(notification_id) == self._notice:
            self.show()


def show_window(url: str) -> int:  # pragma: no cover - needs a display
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("WebKit", "6.0")
    from gi.repository import Adw, Gio, GLib, Gtk, WebKit

    def activate(app):
        # Nothing is kept: no cookies, history or files after it closes.
        view = WebKit.WebView(network_session=WebKit.NetworkSession.new_ephemeral(),
                              vexpand=True, hexpand=True)
        view.get_network_session().set_tls_errors_policy(WebKit.TLSErrorsPolicy.FAIL)
        view.get_network_session().connect("download-started", lambda _s, d: d.cancel())
        banner = Adw.Banner(button_label="Try again")

        def retry(*_a):
            banner.set_revealed(False)
            view.load_uri(url)

        def failed(text):
            banner.set_title(text)
            banner.set_revealed(True)
            return True

        def load_failed(_view, _event, _uri, error):
            # 102: a page that gave way to another one, not a failure.
            if error.matches(WebKit.network_error_quark(), WebKit.NetworkError.CANCELLED) or \
                    error.matches(WebKit.policy_error_quark(),
                                  WebKit.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE):
                return True
            return failed(FAILED)

        def new_window(_view, action):
            # Some pages open their form in a new window: the same one here.
            view.load_request(action.get_request())

        banner.connect("button-clicked", retry)
        view.connect("load-failed", load_failed)
        view.connect("load-failed-with-tls-errors", lambda *_a: failed(BAD_CERTIFICATE))
        view.connect("create", new_window)

        title = Adw.WindowTitle(title=TITLE)

        def address(*_a):
            uri = view.get_uri()
            host = GLib.Uri.parse(uri, GLib.UriFlags.PARSE_RELAXED).get_host() if uri else ""
            title.set_subtitle(host or "")

        view.connect("notify::uri", address)
        reload = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Reload")
        reload.connect("clicked", lambda *_a: view.reload())
        header = Adw.HeaderBar(title_widget=title)
        header.pack_start(reload)
        page = Adw.ToolbarView(content=view)
        page.add_top_bar(header)
        page.add_top_bar(banner)
        Adw.ApplicationWindow(application=app, title=TITLE, content=page,
                              default_width=560, default_height=720).present()
        view.load_uri(url)

    app = Adw.Application(application_id="org.kosherlinux.WifiSignIn",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", activate)
    return app.run([])


def main(argv=None) -> int:  # pragma: no cover - needs a session bus and a system bus
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s", stream=sys.stderr)
    if len(argv) == 2 and argv[0] == "--window":
        return show_window(argv[1])

    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    from .client import DaemonClient

    session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    client = DaemonClient()

    def start(url):
        process = subprocess.Popen([sys.argv[0], "--window", url])
        GLib.child_watch_add(GLib.PRIORITY_DEFAULT, process.pid,
                             lambda *_a: helper.closed(process))
        return process

    def notify():
        return session.call_sync(
            "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications", "Notify",
            GLib.Variant("(susssasa{sv}i)", (
                APP_NAME, 0, ICON, AGAIN_SUMMARY, AGAIN_BODY, [AGAIN_ACTION, AGAIN_LABEL],
                {"urgency": GLib.Variant("y", 1)}, -1)),
            GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]

    helper = Helper(start, notify)
    session.signal_subscribe(
        "org.freedesktop.Notifications", "org.freedesktop.Notifications", "ActionInvoked",
        "/org/freedesktop/Notifications", None, Gio.DBusSignalFlags.NONE,
        lambda _c, _s, _p, _i, _n, params: helper.action(*params.unpack()))
    client.connect_wifi_sign_in(helper.changed)
    try:
        helper.changed(client.wifi_sign_in())
    except GLib.Error as e:
        log.warning("kosherd did not answer: %s", e.message)
    GLib.MainLoop().run()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
