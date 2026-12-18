"""Screen crops keep the fruit visible and GDM shows the product name."""

import configparser
import importlib.util
import sys
from pathlib import Path

import pytest
from repo_paths import REPO_ROOT as ROOT

FILES = ROOT / "os-image/files"
BRANDING = ROOT / "branding"

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

spec = importlib.util.spec_from_file_location("rasters", BRANDING / "rasters.py")
rasters = importlib.util.module_from_spec(spec)
sys.modules["rasters"] = rasters
spec.loader.exec_module(rasters)


def _marked(w=300, h=200):
    """A test picture with a distinct top-left pixel and bottom-right pixel."""
    im = Image.new("RGB", (w, h), (200, 200, 200))
    im.putpixel((0, 0), (255, 0, 0))
    im.putpixel((w - 1, h - 1), (0, 0, 255))
    return im


@pytest.mark.parametrize("aspect,_adv", rasters.ASPECTS)
def test_crops_keep_the_right_edge_or_centre(aspect, _adv):
    out = rasters.wallpaper_crop(_marked(), aspect)
    aw, ah = aspect
    # Integer pixel rounding on a small test picture; the real one is much wider.
    assert abs(out.width / out.height - aw / ah) < 0.02
    if aw * 2 <= ah * 3:
        assert out.getpixel((out.width - 1, out.height - 1)) == (0, 0, 255)
    else:
        assert out.getpixel((0, 0)) == (200, 200, 200)
    assert out.width <= 300 and out.height <= 200


def test_crops_trim_only_one_axis():
    src = _marked(300, 200)  # 3:2
    wide = rasters.wallpaper_crop(src, (16, 9))
    assert wide.width == 300 and wide.height < 200
    narrow = rasters.wallpaper_crop(src, (4, 3))
    assert narrow.height == 200 and narrow.width < 300


def test_the_shapes_cover_laptops_monitors_and_the_vm():
    aspects = {a for a, _ in rasters.ASPECTS}
    for needed in ((16, 9), (16, 10), (4, 3), (3, 2)):
        assert needed in aspects


def test_the_background_xml_lists_every_crop_for_gnome():
    entries = [(adv, Path(f"/x/{a[0]}x{a[1]}.png")) for a, adv in rasters.ASPECTS]
    xml = rasters.background_xml(entries)
    assert xml.startswith('<?xml version="1.0"?>')
    assert xml.count("<size ") == len(rasters.ASPECTS)
    assert '<size width="1920" height="1080">/x/16x9.png</size>' in xml
    assert "<static>" in xml and "</background>" in xml


def test_the_desktop_points_at_the_xml_not_the_single_picture():
    cp = configparser.ConfigParser()
    cp.read_string((FILES / "etc/dconf/db/local.d/10-kosheros-branding").read_text())
    for section in ("org/gnome/desktop/background", "org/gnome/desktop/screensaver"):
        assert cp[section]["picture-uri"] == \
            "'file:///usr/share/backgrounds/kosheros/kosheros.xml'"
    assert cp["org/gnome/desktop/background"]["picture-uri-dark"] == \
        "'file:///usr/share/backgrounds/kosheros/noir.jpg'"


def test_the_login_lockup_has_the_name_beside_the_logo():
    logo = Image.new("RGBA", (400, 300), (120, 100, 80, 255))
    strip = rasters.lockup(logo, height=72)
    assert strip.height == 72
    # Logo square, a gap, then the word: much wider than tall.
    assert strip.width > 72 * 2
    # Something dark was drawn to the right of the logo square.
    right_half = strip.crop((72 + 14, 0, strip.width, 72))
    dark = [p for p in right_half.getdata() if p[3] > 0 and p[0] < 120]
    assert dark, "no wordmark pixels were drawn"


def test_the_fitted_logo_is_square_and_keeps_aspect():
    logo = Image.new("RGBA", (400, 200), (0, 0, 0, 255))
    out = rasters.fitted(logo, 100)
    assert out.size == (100, 100)
    assert out.getpixel((50, 10)) == (0, 0, 0, 0), "padding above a wide logo"
    assert out.getpixel((50, 50))[3] == 255


def test_the_build_runs_the_script_on_real_artwork(tmp_path):
    # The whole thing, on the actual files, into a scratch root — what the
    # Containerfile does with --out /.
    made = rasters.build(BRANDING, tmp_path)
    names = {p.relative_to(tmp_path).as_posix() for p in made}
    assert "usr/share/pixmaps/kosheros-logo-login.png" in names
    assert "usr/share/plymouth/themes/kosheros/logo.png" in names
    assert "usr/share/backgrounds/kosheros/kosheros.xml" in names
    assert "usr/share/backgrounds/kosheros/sizes/kosheros-16x9.png" in names
    xml = (tmp_path / "usr/share/backgrounds/kosheros/kosheros.xml").read_text()
    assert "/usr/share/backgrounds/kosheros/sizes/kosheros-4x3.png" in xml


def test_boot_frames_and_gallery_are_complete(tmp_path):
    import xml.etree.ElementTree as ET

    folder = FILES / "usr/share/plymouth/themes/kosheros"
    frames = [folder / f"pom-{i}.png" for i in range(24)]
    for path in frames:
        with Image.open(path) as frame:
            assert frame.size == (256, 256)
            assert frame.convert("RGBA").getpixel((0, 0))[3] == 0
    assert frames[0].read_bytes() != frames[12].read_bytes()
    assert sum(p.stat().st_size for p in frames) < 1024 * 1024
    rasters.build(BRANDING, tmp_path)
    root = ET.parse(tmp_path / "usr/share/gnome-background-properties/pom-os.xml")
    files = root.findall("wallpaper/filename")
    assert len(files) == 6
    for file in files:
        assert (tmp_path / file.text.lstrip("/")).is_file()


@pytest.mark.parametrize("app", ["Store", "Setup", "Look", "MyFilter"])
def test_each_launcher_points_to_its_shipped_icon(app):
    ident = "org.kosherlinux." + app
    share = FILES / "usr/share"
    entry = (share / "applications" / f"{ident}.desktop").read_text()
    assert f"Icon={ident}\n" in entry
    assert (share / "icons/hicolor/scalable/apps" / f"{ident}.svg").is_file()
