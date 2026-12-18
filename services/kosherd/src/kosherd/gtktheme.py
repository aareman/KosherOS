"""Shared colors for the POM OS GTK clients. Loaded only in the user's session."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .colors import colors, preferences, saved_hue  # noqa: E402


def stylesheet(hue: int, dark: bool, high_contrast: bool) -> str:
    if high_contrast:
        return ""
    values = colors(hue, dark)
    values["sidebar-backdrop"] = values["sidebar-bg"]
    values["headerbar-backdrop"] = values["headerbar-bg"]
    # Some project widgets use GTK's named colors, libadwaita uses variables.
    named = "\n".join(f"@define-color {key.replace('-', '_')}_color {value};"
                      for key, value in values.items())
    variables = "\n".join(f"  --{key}-color: {value};" for key, value in values.items())
    return named + "\n:root {\n" + variables + "\n}\n" + """
    .navigation-sidebar > row:selected {
        background-color: alpha(@accent_bg_color, .16);
        color: @accent_color;
    }
    .shelf-tile image, .pom-hue-label { color: @accent_color; }
    .shelf-tile:hover { background-color: alpha(@accent_bg_color, .12); }
    """


class _Theme:
    """One provider per process. Reload open windows when Look saves a choice."""

    def __init__(self, display, path):
        self.path = path
        self.provider = Gtk.CssProvider()
        self.manager = Adw.StyleManager.get_default()
        self.hue = saved_hue(path)
        self.refresh()
        Gtk.StyleContext.add_provider_for_display(
            display, self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.manager.connect("notify::dark", self.refresh)
        self.manager.connect("notify::high-contrast", self.refresh)
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.monitor = Gio.File.new_for_path(str(path)).monitor_file(
                Gio.FileMonitorFlags.NONE, None)
            self.monitor.connect("changed", self.reload)
        except (OSError, GLib.Error):
            # The installer and read-only homes can still show the default.
            self.monitor = None

    def reload(self, *_):
        self.set_hue(saved_hue(self.path))

    def set_hue(self, hue):
        if hue != self.hue:
            self.hue = hue
            self.refresh()

    def refresh(self, *_):
        css = stylesheet(self.hue, self.manager.get_dark(), self.manager.get_high_contrast())
        self.provider.load_from_string(css)


_theme = None


def install():
    global _theme
    display = Gdk.Display.get_default()
    if display is not None and _theme is None:
        _theme = _Theme(display, preferences())
    return _theme
