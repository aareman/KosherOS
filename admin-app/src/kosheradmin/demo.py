"""Run the admin app against a pretend daemon, to look at the UI.

    just admin-demo          (or: python3 -m kosheradmin.demo)

No kosherd, no D-Bus, no polkit: the window opens unlocked on a sample
family, and every control works on the sample data. See kosherd.demo.
"""

from __future__ import annotations

from kosherd.demo import DemoClient  # noqa: F401 - re-exported for the tests


def main() -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw

    from . import app as app_mod

    app_mod.DaemonClient = DemoClient
    app_mod.Window._not_an_admin = lambda self: False

    class DemoApp(Adw.Application):
        def __init__(self):
            super().__init__(application_id="org.kosherlinux.AdminDemo")

        def do_activate(self):
            win = self.get_active_window() or app_mod.Window(application=self)
            win.set_title("POM OS Admin (demo: nothing here is real)")
            win.present()

    return DemoApp().run(None)


if __name__ == "__main__":
    raise SystemExit(main())
