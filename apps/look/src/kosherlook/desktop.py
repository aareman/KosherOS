"""Apply the account palette and follow GNOME wallpaper changes when requested."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from gi.repository import Gio, GLib
from PIL import Image

from kosherd.colors import colors, preferences
from . import palette

def settings(name: str, directory: str | None = None):
    """A Gio.Settings for a schema, or None when the machine has no such
    schema (a development box without the extension, say): the window
    then leaves the control out rather than crashing on it."""
    schema_id = "org.gnome." + name
    source = Gio.SettingsSchemaSource.get_default()
    if not directory and source and source.lookup(schema_id, True) is None:
        extensions = {"shell.extensions.dash-to-panel": "dash-to-panel@jderose9.github.com",
                      "shell.extensions.user-theme": "user-theme@gnome-shell-extensions.gcampax.github.com",
                      "shell.extensions.arcmenu": "arcmenu@arcmenu.com"}
        if name in extensions:
            directory = f"/usr/share/gnome-shell/extensions/{extensions[name]}/schemas"
    if directory is not None and os.path.isdir(directory):
        try:
            source = Gio.SettingsSchemaSource.new_from_directory(directory, source, False)
        except GLib.Error:
            return None
    schema = source.lookup(schema_id, True) if source is not None else None
    if schema is None:
        return None
    return Gio.Settings.new_full(schema, None, None)


def noctalia_wallpaper(connectors):
    """Return the shared wallpaper, or None if any output differs or is unknown."""
    paths = set()
    for connector in connectors or (None,):
        args = ["noctalia", "msg", "wallpaper-get"]
        if connector:
            args.append(connector)
        try:
            result = subprocess.run(args, check=True, timeout=2, capture_output=True, text=True)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            return None
        path = Path(result.stdout.rstrip("\n"))
        if not path.is_absolute():
            return None
        paths.add(path)
        if len(paths) > 1:
            return None
    return paths.pop()


def built_in_scene(path, folder, saved):
    if path == palette.GALLERY / "kosheros.png":
        return "pair"
    if path and path.parent == palette.GALLERY and path.suffix == ".jpg" and path.stem in palette.SCENES:
        return path.stem
    if path in (folder / "first.png", folder / "second.png") and isinstance(saved, dict):
        key = saved.get("scene")
        if isinstance(key, str) and key in palette.SCENES and saved.get("rendered") == path.name:
            return key
    return None


def apply(path, hue, advanced):
    if advanced and path is not None:
        subprocess.run(["noctalia", "msg", "wallpaper-set", str(path)], check=True, timeout=10)
    elif path is not None:
        background = settings("desktop.background")
        if not background:
            raise RuntimeError("Desktop background settings are unavailable.")
        background.delay()
        for key in ("picture-uri", "picture-uri-dark"):
            if not background.set_string(key, path.as_uri()):
                background.revert()
                raise RuntimeError("The desktop background is locked.")
        background.apply()
        screen = settings("desktop.screensaver")
        if screen:
            screen.set_string("picture-uri", path.as_uri())
    apply_colors(hue, advanced)


def apply_colors(hue, advanced=False):
    interface = settings("desktop.interface")
    if interface and interface.props.settings_schema.has_key("accent-color"):
        interface.set_string("accent-color", palette.accent(hue))
    if advanced:
        return
    # Both GNOME layouts ship the same family of glass themes. Leave a
    # manually installed shell theme (or the system high-contrast one) alone.
    shell = settings("shell.extensions.user-theme")
    themes = {f"POM-{name}" for name in palette.ACCENTS}
    if shell and shell.get_string("name") in themes | {"KosherOS-Aura"}:
        shell.set_string("name", f"POM-{palette.accent(hue)}")
    menu = settings("shell.extensions.arcmenu")
    if menu and menu.props.settings_schema.has_key("menu-button-fg-color"):
        color = colors(hue, False)["accent"]
        menu.set_value("menu-button-fg-color", GLib.Variant("(bs)", (True, color)))
    panel = settings("shell.extensions.dash-to-panel")
    if panel:
        for key in ("trans-bg-color", "focus-highlight-color", *(f"dot-color-{i}" for i in range(1, 5))):
            if panel.props.settings_schema.has_key(key):
                panel.set_string(key, palette.panel_color(hue, key != "trans-bg-color"))


def save(path, selection):
    Gio.File.new_for_path(str(path)).replace_contents(
        json.dumps(selection).encode(), None, False, Gio.FileCreateFlags.PRIVATE, None)


def thumbnail(path):
    with Image.open(path) as src:
        src.thumbnail((520, 235))
        return src.convert("RGB")


def wallpaper_path(background, interface):
    dark = interface.get_string("color-scheme") == "prefer-dark"
    uri = background.get_string("picture-uri-dark" if dark else "picture-uri")
    if not uri.startswith("file:///"):
        return None
    path = Path(Gio.File.new_for_uri(uri).get_path())
    if path == palette.GALLERY / "kosheros.xml":
        return palette.GALLERY / "pair.jpg"
    return path


def photo(path):
    """Only read ordinary local images. Skip slideshows, invalid and oversized files."""
    try:
        if path and path.is_file() and path.stat().st_size <= 64 * 1024 * 1024:
            return thumbnail(path)
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


def current_photo():
    background = settings("desktop.background")
    interface = settings("desktop.interface")
    if background and interface:
        path = wallpaper_path(background, interface)
        if path and path.parent not in (palette.GALLERY, preferences().parent):
            return photo(path)
    return None


def refresh_watcher():
    # The image ships this unit. An app running from a checkout need not have it.
    if Path("/usr/lib/systemd/user/pom-wallpaper.service").is_file():
        subprocess.run(["systemctl", "--user", "restart", "pom-wallpaper.service"],
                       timeout=10, check=True)


def follow(background, interface, path):
    selection = saved_selection(path)
    if not isinstance(selection, dict) or selection.get("match") is not True:
        return False
    image = photo(wallpaper_path(background, interface))
    if image is not None:
        hue = palette.sample(image)
        # A manual Apply while the photo was decoding takes precedence.
        if saved_selection(path) != selection:
            return False
        apply_colors(hue)
        if hue != selection.get("hue"):
            save(path, dict(selection, hue=hue))
    return True


def saved_selection(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def main():
    """One unprivileged listener only while following the wallpaper in GNOME."""
    if "gnome" not in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
        return
    background = settings("desktop.background")
    interface = settings("desktop.interface")
    if not background or not interface:
        return
    path = preferences()
    loop = GLib.MainLoop()
    pending = None

    def sync():
        nonlocal pending
        pending = None
        if not follow(background, interface, path):
            loop.quit()
        return GLib.SOURCE_REMOVE

    def schedule(*_):
        nonlocal pending
        if pending:
            GLib.source_remove(pending)
        pending = GLib.timeout_add(300, sync)

    background.connect("changed::picture-uri", schedule)
    background.connect("changed::picture-uri-dark", schedule)
    interface.connect("changed::color-scheme", schedule)
    if follow(background, interface, path):
        loop.run()
