"""Local, reversible wallpaper rendering. Hue is in degrees on the HSV wheel."""
from __future__ import annotations

import colorsys
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageChops

from kosherd.colors import POMEGRANATE

GALLERY = Path("/usr/share/backgrounds/kosheros")
if not (GALLERY / "pair.jpg").exists():
    GALLERY = Path(__file__).resolve().parents[4] / "branding/wallpapers"

SCENES = {"pair": "Together", "noir": "Midnight", "branch": "On the branch",
          "grove": "Orchard", "jewels": "Jewels", "dusk": "Glass"}
ACCENTS = {"red": 355, "orange": 23, "yellow": 47, "green": 125, "teal": 170,
           "blue": 215, "purple": 277, "pink": 330}


def distance(a, b):
    return abs((a - b + 180) % 360 - 180)


def accent(hue):
    return min(ACCENTS, key=lambda name: distance(hue, ACCENTS[name]))


def sample(image):
    """Find the most prominent saturated hue, ignoring neutral backgrounds."""
    thumbnail = image.resize((64, 36)).convert("HSV")
    bins = [0] * 36
    for h, s, v in (thumbnail.getpixel((x, y)) for y in range(36) for x in range(64)):
        bins[round(h * 36 / 255) % 36] += s * s * v
    return 10 * bins.index(max(bins)) if max(bins) else POMEGRANATE


def tint(image, hue):
    """Shift the fruit and reflected light, keeping leaves, pith and shadows."""
    if hue == POMEGRANATE:
        return image
    h, s, v = image.convert("HSV").split()
    # A soft mask avoids banding at the boundary between fruit and foliage.
    reds = h.point([round(255 * min(1, max(0, (47 - distance(i * 360 / 255, 355)) / 25)))
                    for i in range(256)])
    pigment = s.point([min(255, max(0, (i - 10) * 4)) for i in range(256)])
    shift = round((hue - POMEGRANATE) * 255 / 360)
    shifted = h.point([(i + shift) % 255 for i in range(256)])
    color = Image.merge("HSV", (shifted, s, v)).convert("RGB")
    return Image.composite(color, image, ImageChops.multiply(reds, pigment))


def panel_color(hue, bright=False):
    rgb = colorsys.hsv_to_rgb(hue / 360, .43, 1 if bright else .16)
    return "#%02x%02x%02x" % tuple(round(255 * c) for c in rgb)


def render(scene, hue, folder):
    """Keep at most two files. Alternate names so the shell reloads the image."""
    original = GALLERY / f"{scene}.jpg"
    if hue == POMEGRANATE:
        return original
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths = [folder / name for name in ("first.png", "second.png")]
    target = min(paths, key=lambda p: p.stat().st_mtime_ns if p.exists() else -1)
    with Image.open(original) as src:
        image = tint(src.convert("RGB"), hue)
    with NamedTemporaryFile(dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        image.save(path, format="PNG", compress_level=2)
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)
    return target
