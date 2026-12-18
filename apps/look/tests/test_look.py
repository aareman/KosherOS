"""Building Look for real, on a virtual display, against fakes for the
daemon and the blur settings.

The window is what the tests hold: which desktop is marked, that choosing
one reaches the daemon for THIS account and the running session when it
can, and that nothing here writes until the person moves something.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
except ValueError:  # pragma: no cover - no typelibs on this machine
    pytest.skip("GTK4/libadwaita not available", allow_module_level=True)

if not Gtk.init_check():  # pragma: no cover - no display
    pytest.skip("no display", allow_module_level=True)
Adw.init()

from kosherd.policy import COMPOSITORS, LAYOUTS  # noqa: E402
from kosherlook import app  # noqa: E402

ROOT = Path(__file__).parents[3]


class FakeClient:
    def __init__(self, layout="classic", fail=False, compositor="niri"):
        self.layout = layout
        self.compositor = compositor
        self.fail = fail
        self.chosen = []
        self.compositors_chosen = []

    def my_layout(self):
        return self.layout

    def my_compositor(self):
        return self.compositor

    def set_my_compositor(self, compositor):
        if self.fail:
            raise RuntimeError("GDBus.Error:org.kosherlinux.Error: not now")
        self.compositors_chosen.append(compositor)
        self.compositor = compositor

    def set_my_layout(self, layout):
        if self.fail:
            raise RuntimeError("GDBus.Error:org.kosherlinux.Error: not now")
        self.chosen.append(layout)
        self.layout = layout


PIPELINES = (
    "{'pipeline_default': {'name': <'Default'>, 'effects': <[<{'type': <'native_static_gaussian_blur'>, "
    "'id': <'d'>, 'params': <{'unscaled_radius': <20.0>, 'brightness': <0.8>}>}>]>}, "
    "'kosher_panel': {'name': <'POM OS taskbar'>, 'effects': <[<{'type': <'native_static_gaussian_blur'>, "
    "'id': <'p'>, 'params': <{'unscaled_radius': <20.0>, 'brightness': <0.8>}>}>]>}, "
    "'kosher_windows': {'name': <'POM OS windows'>, 'effects': <[<{'type': <'native_static_gaussian_blur'>, "
    "'id': <'w'>, 'params': <{'unscaled_radius': <20.0>, 'brightness': <0.8>}>}>, "
    "<{'type': <'corner'>, 'id': <'c'>, 'params': <{'radius': <15>}>}>]>}}"
)


class FakeSettings:
    """Enough of Gio.Settings for the Glass class: typed get/set/reset over
    a dict, with the defaults the image ships."""

    def __init__(self, defaults):
        self.defaults = dict(defaults)
        self.values = dict(defaults)

    def get_boolean(self, k): return self.values[k]
    def get_string(self, k): return self.values[k]
    def get_int(self, k): return self.values[k]
    def get_value(self, k): return self.values[k]
    def set_boolean(self, k, v): self.values[k] = v
    def set_int(self, k, v): self.values[k] = v
    def set_value(self, k, v):
        assert v.get_type_string() == "a{sa{sv}}"
        self.values[k] = v
    def reset(self, k): self.values[k] = self.defaults[k]


def _glass(panel=True, windows=True):
    root = FakeSettings({"pipelines": GLib.Variant.parse(None, PIPELINES, None, None)})
    return app.Glass(root=root, parts={
        "panel": FakeSettings({"blur": panel, "pipeline": "kosher_panel"}),
        "applications": FakeSettings({"blur": windows, "pipeline": "kosher_windows",
                                      "opacity": 225}),
    })


def _blur(glass):
    return [p.values["blur"] for p in glass.parts.values()]


def _pump(seconds=0.5):
    """Let the worker thread and the idle callbacks it queues run."""
    deadline = GLib.get_monotonic_time() + int(seconds * 1e6)
    ctx = GLib.MainContext.default()
    while GLib.get_monotonic_time() < deadline:
        ctx.iteration(False)


def _window(client=None, glass=None, running=None, compositors=COMPOSITORS):
    applied = []
    win = app.Window(None, client=client or FakeClient(), glass=glass or _glass(),
                     apply=applied.append, running=running, compositors=compositors,
                     quit=lambda r: win.quits.append(r))
    win.quits = []
    _pump()
    return win, applied


# ---- the desktops ----------------------------------------------------------

def test_the_desktops_offered_are_exactly_the_layouts_kosherd_knows():
    assert tuple(k for k, _, _ in app.DESKTOPS) == LAYOUTS


def test_the_current_desktop_is_marked_and_classic_needs_no_sign_out():
    win, _ = _window(FakeClient("classic"))
    assert win.checks["classic"].get_active()
    assert not win.checks["tiling"].get_active()
    assert not win.banner.get_revealed()


def test_choosing_tiling_reaches_the_daemon_and_the_running_session():
    client = FakeClient("classic")
    win, applied = _window(client)
    win.checks["tiling"].set_active(True)
    _pump()
    assert client.chosen == ["tiling"]
    assert applied == ["tiling"], "a GNOME desktop switches in place"
    assert not win.banner.get_revealed()


def test_choosing_advanced_waits_for_the_next_sign_in():
    client = FakeClient("classic")
    win, applied = _window(client)
    win.checks["advanced"].set_active(True)
    _pump()
    assert client.chosen == ["advanced"]
    assert applied == [], "a different session cannot be switched to in place"
    assert win.banner.get_revealed()


def test_under_niri_the_gnome_desktops_wait_too():
    client = FakeClient("advanced")
    win, applied = _window(client, running="niri")
    assert not win.banner.get_revealed(), "running what was chosen: nothing to announce"
    win.checks["classic"].set_active(True)
    _pump()
    assert client.chosen == ["classic"]
    assert applied == [], "kosher-layout writes GNOME settings; this is not GNOME"
    assert win.banner.get_revealed()


# ---- what Advanced runs on --------------------------------------------------

def test_the_compositors_offered_are_exactly_the_ones_kosherd_knows():
    assert tuple(k for k, _, _ in app.COMPOSITOR_CHOICES) == COMPOSITORS
    assert set(app.QUIT) == set(COMPOSITORS)


def test_the_compositor_choice_shows_only_under_advanced():
    win, _ = _window(FakeClient("classic"))
    assert not win.compositor_group.get_visible()
    win.checks["advanced"].set_active(True)
    _pump()
    assert win.compositor_group.get_visible()
    assert win.compositor_checks["niri"].get_active()


def test_choosing_hyprland_under_niri_reaches_the_daemon_and_asks_for_a_sign_out():
    client = FakeClient("advanced", compositor="niri")
    win, applied = _window(client, running="niri")
    assert not win.banner.get_revealed()
    win.compositor_checks["hyprland"].set_active(True)
    _pump()
    assert client.compositors_chosen == ["hyprland"]
    assert client.chosen == [], "the layout stays advanced"
    assert applied == []
    assert win.banner.get_revealed()
    win.banner.emit("button-clicked")
    assert win.quits == ["niri"], "signing out leaves the compositor that is running"


@pytest.mark.parametrize("running", COMPOSITORS)
def test_running_the_chosen_compositor_needs_no_sign_out(running):
    win, _ = _window(FakeClient("advanced", compositor=running), running=running)
    assert not win.banner.get_revealed()
    assert win.compositor_checks[running].get_active()


def test_under_umbriel_choosing_classic_signs_out_of_umbriel():
    client = FakeClient("advanced", compositor="umbriel")
    win, applied = _window(client, running="umbriel")
    win.checks["classic"].set_active(True)
    _pump()
    assert applied == []
    assert win.banner.get_revealed()
    win.banner.emit("button-clicked")
    assert win.quits == ["umbriel"]


def test_only_installed_compositors_are_offered():
    win, _ = _window(FakeClient("advanced"), compositors=("niri", "umbriel"))
    assert set(win.compositor_checks) == {"niri", "umbriel"}
    alone, _ = _window(FakeClient("advanced"), compositors=("niri",))
    assert alone.compositor_group is None, "nothing to choose between"


def test_a_chosen_compositor_that_is_gone_counts_as_niri():
    win, _ = _window(FakeClient("advanced", compositor="hyprland"), running="niri",
                     compositors=("niri", "umbriel"))
    assert win.compositor_checks["niri"].get_active()
    assert not win.banner.get_revealed()


def test_a_refused_compositor_goes_back_to_what_it_was():
    client = FakeClient("advanced", compositor="niri", fail=True)
    win, _ = _window(client, running="niri")
    win.compositor_checks["umbriel"].set_active(True)
    _pump()
    assert client.compositors_chosen == []
    assert win.compositor_checks["niri"].get_active()
    assert win.compositor == "niri"
    assert not win.banner.get_revealed()


def test_the_running_compositor_is_read_from_the_session():
    assert app.running_compositor("niri") == "niri"
    assert app.running_compositor("Hyprland") == "hyprland"
    assert app.running_compositor("Umbriel") == "umbriel"
    assert app.running_compositor("GNOME") is None
    assert app.running_compositor("") is None


def test_installed_compositors_are_the_ones_with_a_session(tmp_path):
    (tmp_path / "niri.desktop").write_text("[Desktop Entry]\n")
    (tmp_path / "umbriel.desktop").write_text("[Desktop Entry]\n")
    (tmp_path / "gnome.desktop").write_text("[Desktop Entry]\n")
    assert app.installed_compositors(str(tmp_path)) == ("niri", "umbriel")


def test_a_refused_choice_goes_back_to_what_it_was():
    client = FakeClient("classic", fail=True)
    win, applied = _window(client)
    win.checks["tiling"].set_active(True)
    _pump()
    assert client.chosen == []
    assert applied == []
    assert win.checks["classic"].get_active()
    assert win.layout == "classic"


def test_the_daemon_being_away_is_a_page_not_a_crash():
    class Away:
        def my_layout(self):
            raise RuntimeError("GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: gone")
    win = app.Window(None, client=Away(), glass=_glass(), apply=lambda _l: None, running=None)
    _pump()
    page = win.view.get_content()
    assert isinstance(page, Adw.StatusPage)
    assert page.get_title() == app.TEXT["error_title"]


# ---- the glass --------------------------------------------------------------

def test_one_switch_blurs_the_taskbar_and_the_windows_together():
    glass = _glass(panel=True, windows=False)
    win, _ = _window(glass=glass)
    assert win.glass_group.get_visible()
    assert win.blur_row.get_active(), "on when either part is blurred"
    win.blur_row.set_active(False)
    assert _blur(glass) == [False, False]
    assert not win.strength_row.get_sensitive(), "nothing to tune with the blur off"
    win.blur_row.set_active(True)
    assert _blur(glass) == [True, True]
    assert win.strength_row.get_sensitive() and win.transparency_row.get_sensitive()


def test_opening_look_writes_nothing():
    glass = _glass(panel=False, windows=True)
    _window(glass=glass)
    assert _blur(glass) == [False, True]
    assert glass.root.values == glass.root.defaults
    assert glass.parts["applications"].values["opacity"] == 225


def _radii(glass):
    found = {}
    for name, body in glass.root.values["pipelines"].unpack().items():
        found[name] = [e["params"] for e in body["effects"]]
    return found


def test_how_much_sets_the_radius_of_the_taskbar_and_window_blur_only():
    glass = _glass()
    win, _ = _window(glass=glass)
    assert win.strength.get_value() == 38, "radius 20 of 2..50"
    win.strength.set_value(100)
    radii = _radii(glass)
    assert radii["kosher_panel"][0]["unscaled_radius"] == 50.0
    assert radii["kosher_windows"][0]["unscaled_radius"] == 50.0
    assert radii["pipeline_default"][0]["unscaled_radius"] == 20.0, "popups keep theirs"
    # Everything else in the pipeline keeps its value and its type.
    assert radii["kosher_windows"][0]["brightness"] == 0.8
    corner = glass.root.values["pipelines"].lookup_value("kosher_windows", None)
    assert "<{'radius': <15>}>" in corner.print_(False), "the corner radius stays an int"


def test_transparency_is_the_windows_opacity_and_stays_readable():
    glass = _glass()
    win, _ = _window(glass=glass)
    assert win.transparency.get_value() == 12, "225 of 255 is 12% see-through"
    assert win.transparency.get_adjustment().get_upper() == 50
    win.transparency.set_value(40)
    assert glass.parts["applications"].values["opacity"] == 153
    glass.transparency = 0.9
    assert glass.parts["applications"].values["opacity"] == 128, "never past half"


def test_back_to_the_kosheros_look_unsets_everything():
    glass = _glass()
    win, _ = _window(glass=glass)
    win.strength.set_value(90)
    win.transparency.set_value(45)
    win.blur_row.set_active(False)
    win.reset_button.emit("clicked")
    assert glass.root.values == glass.root.defaults
    assert all(p.values == p.defaults for p in glass.parts.values())
    assert win.blur_row.get_active()
    assert win.strength.get_value() == 38 and win.transparency.get_value() == 12


@pytest.mark.parametrize("running", COMPOSITORS)
def test_outside_gnome_there_is_no_blur_switch(running):
    win, _ = _window(FakeClient("advanced", compositor=running), running=running)
    assert not win.glass_group.get_visible()


def test_without_the_extension_the_switch_is_left_out():
    win, _ = _window(glass=app.Glass(root=None, parts={"panel": None, "applications": None}))
    assert win.glass_group is None
    assert win.checks["classic"].get_active()


# ---- the image --------------------------------------------------------------

def test_the_image_installs_the_app_and_its_launcher():
    containerfile = (ROOT / "os-image/Containerfile").read_text()
    assert "COPY apps/ /tmp/apps/" in containerfile
    assert "/tmp/apps/*/pyproject.toml" in containerfile
    assert 'pip install --prefix=/usr --no-deps "$@"' in containerfile
    entry = (ROOT / "os-image/files/usr/share/applications/org.kosherlinux.Look.desktop").read_text()
    assert "Exec=kosher-look" in entry
    assert "Icon=org.kosherlinux.Look" in entry
    pyproject = (ROOT / "apps/look/pyproject.toml").read_text()
    assert re.search(r'kosher-look = "kosherlook\.app:main"', pyproject)


def test_the_test_suite_is_run_by_just_test():
    justfile = (ROOT / "Justfile").read_text()
    assert "apps/*/tests" in justfile


def test_live_wallpaper_preview_only_applies_when_requested(monkeypatch, tmp_path):
    from kosherlook import desktop, palette

    applied = []
    monkeypatch.setattr(desktop, "refresh_watcher", lambda: None)
    monkeypatch.setattr(desktop.GLib, "get_user_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(desktop, "apply", lambda *args: applied.append(args))
    win, _ = _window()
    panel = win.appearance
    panel.color.set_value(280)
    assert panel.wall_hue == 280
    panel.match.set_active(True)
    assert panel.hue == panel.sample and panel.wall_hue == palette.POMEGRANATE
    panel.match.set_active(False)
    panel.tint.set_active(False)
    assert panel.wall_hue == palette.POMEGRANATE and panel.hue == 280
    assert not applied and not panel.state.exists()
    panel._save()
    _pump()
    assert applied == [(palette.GALLERY / "pair.jpg", 280, False)]
    assert panel.state.is_file()
    panel._reset()
    assert panel.color.get_value() == palette.POMEGRANATE


@pytest.mark.parametrize("source", ["personal", "unknown", "changed"])
def test_noctalia_hue_preserves_the_current_wallpaper(monkeypatch, tmp_path, source):
    from PIL import Image
    from kosherlook import desktop, palette

    photo = tmp_path / "My photograph.png"
    Image.new("RGB", (32, 18), "green").save(photo)
    active = {"personal": photo, "unknown": None, "changed": palette.GALLERY / "grove.jpg"}[source]
    monkeypatch.setattr(desktop.GLib, "get_user_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(desktop, "noctalia_wallpaper", lambda outputs: active)
    applied = []
    monkeypatch.setattr(desktop, "apply", lambda *args: applied.append(args))
    win, _ = _window(FakeClient("advanced"), running="niri")
    panel = win.appearance
    assert panel.key == ("grove" if source == "changed" else "current")
    if source == "changed":
        active = photo
    else:
        assert not panel.tint.get_sensitive()
        assert not panel.tint.get_visible()
        assert panel.match.get_visible() == (source == "personal")
    panel.color.set_value(282)
    panel._save()
    _pump()
    assert applied == [(None, 282, True)]
    assert desktop.saved_selection(panel.state)["scene"] == "current"
    assert panel.key == "current"
    panel.scene.set_selected(panel.scenes.index("noir"))
    panel.tint.set_active(False)
    panel._save()
    _pump()
    assert applied[-1] == (palette.GALLERY / "noir.jpg", 282, True)
