"""The six desktop originals are immutable and reversible."""
import subprocess

import pytest
from PIL import Image

from kosherlook import desktop, palette


@pytest.mark.parametrize("scene", palette.SCENES)
def test_each_scene_shifts_without_mutating_original(scene):
    with Image.open(palette.GALLERY / f"{scene}.jpg") as source:
        source.thumbnail((128, 72))
        original = source.convert("RGB")
    before = original.tobytes()
    purple = palette.tint(original, 280)
    assert purple.tobytes() != before
    assert palette.tint(original, palette.POMEGRANATE).tobytes() == before
    assert original.tobytes() == before


def test_accent_can_come_from_the_image_or_a_hue():
    assert palette.accent(0) == "red"
    assert palette.accent(280) == "purple"
    assert palette.accent(palette.sample(Image.new("RGB", (5, 4), "blue"))) == "blue"
    assert palette.sample(Image.new("RGB", (5, 4), "white")) == palette.POMEGRANATE
    assert palette.panel_color(280) != palette.panel_color(280, True)


def test_cached_renders_are_bounded_and_advanced_uses_the_shell(tmp_path, monkeypatch):
    first = palette.render("pair", 280, tmp_path)
    second = palette.render("pair", 190, tmp_path)
    assert first != second
    assert palette.render("grove", 105, tmp_path) == first
    assert len(list(tmp_path.iterdir())) == 2
    assert palette.render("pair", palette.POMEGRANATE, tmp_path) == palette.GALLERY / "pair.jpg"
    calls = []
    monkeypatch.setattr(desktop, "settings", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    desktop.apply(second, 190, True)
    assert calls == [["noctalia", "msg", "wallpaper-set", str(second)]]


def test_gnome_sets_background_lock_and_accent_together(monkeypatch, tmp_path):
    calls = {}

    class FakeSettings:
        def __init__(self, name):
            self.name = name
            self.props = self.settings_schema = self

        def has_key(self, key):
            return True

        def get_string(self, key):
            return "KosherOS-Aura"

        def set_value(self, key, value):
            calls[self.name, key] = value.unpack()
            return True

        def set_string(self, key, value):
            calls[self.name, key] = value
            return True

        def delay(self):
            pass

        def apply(self):
            pass

    monkeypatch.setattr(desktop, "settings", FakeSettings)
    path = tmp_path / "test picture.png"
    desktop.apply(path, 280, False)
    assert calls["desktop.background", "picture-uri"] == path.as_uri()
    assert calls["desktop.background", "picture-uri-dark"] == path.as_uri()
    assert calls["desktop.screensaver", "picture-uri"] == path.as_uri()
    assert calls["desktop.interface", "accent-color"] == "purple"
    assert calls["shell.extensions.user-theme", "name"] == "POM-purple"
    assert calls["shell.extensions.arcmenu", "menu-button-fg-color"][0]


def test_follow_personal_photo_until_manual_override(tmp_path, monkeypatch):
    image = tmp_path / "photo.png"
    Image.new("RGB", (12, 12), "blue").save(image)

    class Settings:
        def get_string(self, key):
            return "default" if key == "color-scheme" else image.as_uri()

    seen = []
    monkeypatch.setattr(desktop, "apply_colors", seen.append)
    path = tmp_path / "selection.json"
    desktop.save(path, dict(match=True, hue=355))
    assert desktop.follow(Settings(), Settings(), path)
    assert seen == [240]
    desktop.save(path, dict(match=False, hue=280))
    assert not desktop.follow(Settings(), Settings(), path)
    assert seen == [240]


def test_noctalia_color_only_does_not_send_a_wallpaper_command(monkeypatch):
    colors = []
    monkeypatch.setattr(desktop, "apply_colors", lambda *args: colors.append(args))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected wallpaper command"))
    desktop.apply(None, 280, True)
    assert colors == [(280, True)]


def test_noctalia_keeps_distinct_monitor_wallpapers(monkeypatch):
    def query(args, **kwargs):
        assert args[:3] == ["noctalia", "msg", "wallpaper-get"]
        return subprocess.CompletedProcess(args, 0, stdout=f"/photos/{args[-1]} today.jpg\n")

    monkeypatch.setattr(subprocess, "run", query)
    assert desktop.noctalia_wallpaper(["DP-1", "DP-2"]) is None
    assert str(desktop.noctalia_wallpaper(["DP-1"])) == "/photos/DP-1 today.jpg"


def test_noctalia_only_recolors_a_known_scene(tmp_path):
    saved = {"scene": "grove", "rendered": "first.png"}
    assert desktop.built_in_scene(tmp_path / "first.png", tmp_path, saved) == "grove"
    assert desktop.built_in_scene(tmp_path / "second.png", tmp_path, saved) is None
    assert desktop.built_in_scene(tmp_path / "grove.jpg", tmp_path, saved) is None
    assert desktop.built_in_scene(palette.GALLERY / "noir.jpg", tmp_path, saved) == "noir"
