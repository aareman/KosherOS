"""Account-local wallpaper and desktop accents. Never edit the shell's config."""
from __future__ import annotations

import json

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from kosherd import gtktheme  # noqa: E402
from . import desktop, palette  # noqa: E402


class Appearance(Adw.PreferencesGroup):
    def __init__(self, advanced, run_async, toast):
        super().__init__(title="Wallpaper and color",
                         description="Preview a new look for this account. Startup keeps its classic colors.")
        self.advanced, self.run_async, self.toast = advanced, run_async, toast
        self.state = gtktheme.preferences()
        self.folder = self.state.parent
        self.scenes = list(palette.SCENES)
        names = list(palette.SCENES.values())
        self.personal = None if advanced else desktop.current_photo()
        if advanced or self.personal:
            names.append("Current wallpaper")
            self.scenes.append("current")
        self.picture = Gtk.Picture(can_shrink=True, height_request=170,
                                   alternative_text="Preview of the selected wallpaper")
        self.frame = frame = Gtk.Frame(margin_top=12, margin_bottom=10, overflow=Gtk.Overflow.HIDDEN)
        frame.set_child(self.picture)
        frame.add_css_class("card")
        self.picture.set_content_fit(Gtk.ContentFit.COVER)
        self.add(frame)
        self.scene = Adw.ComboRow(title="Wallpaper", model=Gtk.StringList.new(names))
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
        self.row.add_css_class("pom-hue-label")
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
        try:
            data = json.loads(self.state.read_text())
            index = self.scenes.index(data["scene"])
            self.color.set_value(int(data["hue"]))
            self.scene.set_selected(index)
            self.tint.set_active(bool(data["tint"]))
            self.match.set_active(bool(data["match"]))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass
        self.active_wallpaper = None
        self.explicit_scene = False
        if advanced or self.personal:
            self.scene.set_selected(self.scenes.index("current"))
        self.scene.connect("notify::selected", self._choose_scene)
        self.color.connect("value-changed", self._preview)
        self.match.connect("notify::active", self._preview)
        self.tint.connect("notify::active", self._preview)
        self._load()
        if advanced:
            self.set_sensitive(False)
            self.scene.set_subtitle("Checking the current wallpaper…")
            connectors = self._connectors()

            def read_wallpaper():
                path = desktop.noctalia_wallpaper(connectors)
                scene = desktop.built_in_scene(path, self.folder, desktop.saved_selection(self.state))
                return path, scene, None if scene else desktop.photo(path)

            def ready(result):
                self.active_wallpaper, scene, self.personal = result
                self.scene.set_selected(self.scenes.index(scene or "current"))
                self.explicit_scene = False
                self._load()
                self.set_sensitive(True)

            run_async(read_wallpaper, ready, lambda _error: ready((None, None, None)))

    def _connectors(self):
        return tuple(m.get_connector() for m in self.get_display().get_monitors())

    def _choose_scene(self, *_):
        self.explicit_scene = True
        self._load()

    def _reset(self, *_):
        self.match.set_active(False)
        self.color.set_value(palette.POMEGRANATE)
        self.tint.set_active(True)

    def _load(self, *_):
        self.key = self.scenes[self.scene.get_selected()]
        if self.key == "current":
            self.original = self.personal
        else:
            self.original = desktop.thumbnail(palette.GALLERY / f"{self.key}.jpg")
        available = self.original is not None
        self.frame.set_visible(available)
        self.tint.set_visible(self.key != "current")
        self.match.set_visible(available)
        self.scene.set_subtitle("Keep the wallpaper on each display." if self.key == "current"
                                else "Apply to all displays." if self.advanced else "")
        self.sample = palette.sample(self.original) if available else None
        self._preview()

    def _preview(self, *_):
        auto = self.match.get_active() and self.sample is not None
        self.color.set_sensitive(not auto)
        self.tint.set_sensitive(not auto and self.key != "current")
        self.hue = self.sample if auto else round(self.color.get_value())
        self.wall_hue = self.hue if self.tint.get_active() and self.tint.get_sensitive() else palette.POMEGRANATE
        # Only this process previews a drag. Other apps follow the saved hue.
        gtktheme.install().set_hue(self.hue)
        color = palette.accent(self.hue).capitalize()
        self.row.set_subtitle(f"{color} · {self.hue}°")
        if self.original is None:
            return
        image = palette.tint(self.original, self.wall_hue)
        texture = Gdk.MemoryTexture.new(image.width, image.height, Gdk.MemoryFormat.R8G8B8,
                                        GLib.Bytes.new(image.tobytes()), image.width * 3)
        self.picture.set_paintable(texture)

    def _save(self, *_):
        self.set_sensitive(False)
        selection = dict(scene=self.key, hue=self.hue, match=self.match.get_active() and self.sample is not None,
                         tint=self.tint.get_active())
        wall_hue = self.wall_hue
        follow = self.advanced and not self.explicit_scene and self.key != "current"
        connectors = self._connectors() if follow else ()

        def work():
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = None
            # A wallpaper chosen in the shell while Look was open wins over
            # a hue-only edit. Only an explicit scene choice replaces it.
            if follow and desktop.noctalia_wallpaper(connectors) != self.active_wallpaper:
                selection["scene"] = "current"
            if selection["scene"] != "current":
                path = palette.render(selection["scene"], wall_hue, self.folder)
                if path.parent == self.folder:
                    selection["rendered"] = path.name
            desktop.apply(path, selection["hue"], self.advanced)
            desktop.save(self.state, selection)
            if not self.advanced:
                desktop.refresh_watcher()
            return path

        def applied(path):
            self.explicit_scene = False
            self.active_wallpaper = path
            if selection["scene"] != self.key:
                self.scene.set_selected(self.scenes.index("current"))
            finish(None)

        def finish(error):
            self.set_sensitive(True)
            self.toast(Adw.Toast(title=str(error) if error else "Your desktop has been updated."))

        self.run_async(work, applied, finish)
