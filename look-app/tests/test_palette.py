"""The six desktop originals are immutable and reversible."""
import subprocess

import pytest
from PIL import Image

from kosherlook import appearance, palette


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
    monkeypatch.setattr(appearance, "settings", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    appearance.apply(second, 190, True)
    assert calls == [["noctalia", "msg", "wallpaper-set", str(second)]]


def test_gnome_sets_background_lock_and_accent_together(monkeypatch, tmp_path):
    calls = {}

    class FakeSettings:
        def __init__(self, name):
            self.name = name
            self.props = self.settings_schema = self

        def has_key(self, key):
            return True

        def set_string(self, key, value):
            calls[self.name, key] = value
            return True

        def delay(self):
            pass

        def apply(self):
            pass

    monkeypatch.setattr(appearance, "settings", FakeSettings)
    path = tmp_path / "test picture.png"
    appearance.apply(path, 280, False)
    assert calls["desktop.background", "picture-uri"] == path.as_uri()
    assert calls["desktop.background", "picture-uri-dark"] == path.as_uri()
    assert calls["desktop.screensaver", "picture-uri"] == path.as_uri()
    assert calls["desktop.interface", "accent-color"] == "purple"
