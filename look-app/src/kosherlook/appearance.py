"""Account-local wallpaper and desktop accents. Never edit the shell's config."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import gi
from PIL import Image

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import palette  # noqa: E402


def settings(name):
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup("org.gnome." + name, True) if source else None
    return Gio.Settings.new_full(schema, None, None) if schema else None


def apply(path, hue, advanced):
    if advanced:
        subprocess.run(["noctalia", "msg", "wallpaper-set", str(path)], check=True, timeout=10)
    else:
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
    interface = settings("desktop.interface")
    if interface and interface.props.settings_schema.has_key("accent-color"):
        interface.set_string("accent-color", palette.accent(hue))
    panel = settings("shell.extensions.dash-to-panel")
    if panel:
        for key in ("trans-bg-color", "focus-highlight-color", *(f"dot-color-{i}" for i in range(1, 5))):
            if panel.props.settings_schema.has_key(key):
                panel.set_string(key, palette.panel_color(hue, key != "trans-bg-color"))


class Appearance(Adw.PreferencesGroup):
    def __init__(self, advanced, run_async, toast):
        super().__init__(title="Wallpaper and color",
                         description="Preview a new look for this account. Startup keeps its classic colors.")
        self.advanced, self.run_async, self.toast = advanced, run_async, toast
        self.folder = Path(GLib.get_user_data_dir()) / "pom-os" / "appearance"
        self.scenes = list(palette.SCENES)
        self.picture = Gtk.Picture(can_shrink=True, height_request=170,
                                   alternative_text="Preview of the selected wallpaper")
        frame = Gtk.Frame(margin_top=12, margin_bottom=10, overflow=Gtk.Overflow.HIDDEN)
        frame.set_child(self.picture)
        frame.add_css_class("card")
        self.picture.set_content_fit(Gtk.ContentFit.COVER)
        self.add(frame)
        self.scene = Adw.ComboRow(title="Wallpaper", model=Gtk.StringList.new(list(palette.SCENES.values())))
        self.add(self.scene)
        self.match = Adw.SwitchRow(title="Match the wallpaper",
                                   subtitle="Use the main color of the original picture.")
        self.add(self.match)
        self.color = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 359, 1)
        self.color.set_hexpand(True)
        self.color.set_size_request(160, -1)
        self.color.add_css_class("pom-hue")
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
            .pom-hue trough {
                min-height: 10px;
                background: linear-gradient(to right, #d92746, #f3b927, #44b766,
                    #17bacd, #4e67d7, #af3cd4, #d92746);
            }
            .pom-hue highlight { background: transparent; }
        """)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.color.set_value(palette.POMEGRANATE)
        self.color.update_property([Gtk.AccessibleProperty.LABEL], ["Hue"])
        self.row = Adw.ActionRow(title="Hue")
        self.row.add_suffix(self.color)
        self.add(self.row)
        self.tint = Adw.SwitchRow(title="Recolor the fruit", active=True)
        self.add(self.tint)
        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=10)
        reset = Gtk.Button(label="Original colors")
        reset.connect("clicked", self._reset)
        actions.append(reset)
        button = Gtk.Button(label="Apply")
        button.add_css_class("suggested-action")
        button.connect("clicked", self._save)
        actions.append(button)
        self.add(actions)
        self.state = self.folder / "selection.json"
        try:
            data = json.loads(self.state.read_text())
            index = self.scenes.index(data["scene"])
            self.color.set_value(int(data["hue"]))
            self.scene.set_selected(index)
            self.tint.set_active(bool(data["tint"]))
            self.match.set_active(bool(data["match"]))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass
        self.scene.connect("notify::selected", self._load)
        self.color.connect("value-changed", self._preview)
        self.match.connect("notify::active", self._preview)
        self.tint.connect("notify::active", self._preview)
        self._load()

    def _reset(self, *_):
        self.match.set_active(False)
        self.color.set_value(palette.POMEGRANATE)
        self.tint.set_active(True)

    def _load(self, *_):
        self.key = self.scenes[self.scene.get_selected()]
        with Image.open(palette.GALLERY / f"{self.key}.jpg") as src:
            src.thumbnail((520, 235))
            self.original = src.convert("RGB")
        self.sample = palette.sample(self.original)
        self._preview()

    def _preview(self, *_):
        auto = self.match.get_active()
        self.color.set_sensitive(not auto)
        self.tint.set_sensitive(not auto)
        self.hue = self.sample if auto else round(self.color.get_value())
        self.wall_hue = self.hue if self.tint.get_active() and not auto else palette.POMEGRANATE
        color = palette.accent(self.hue).capitalize()
        self.row.set_subtitle(f"{color} · {self.hue}°")
        image = palette.tint(self.original, self.wall_hue)
        texture = Gdk.MemoryTexture.new(image.width, image.height, Gdk.MemoryFormat.R8G8B8,
                                        GLib.Bytes.new(image.tobytes()), image.width * 3)
        self.picture.set_paintable(texture)

    def _save(self, *_):
        self.set_sensitive(False)
        selection = dict(scene=self.key, hue=self.hue, match=self.match.get_active(),
                         tint=self.tint.get_active())
        wall_hue = self.wall_hue

        def work():
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = palette.render(selection["scene"], wall_hue, self.folder)
            apply(path, selection["hue"], self.advanced)
            self.state.write_text(json.dumps(selection))

        def finish(error):
            self.set_sensitive(True)
            self.toast(Adw.Toast(title=str(error) if error else "Your desktop has been updated."))

        self.run_async(work, finish, finish)
