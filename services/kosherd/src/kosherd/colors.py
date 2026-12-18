"""Appearance preferences shared by the desktop clients, without loading GTK."""
from __future__ import annotations

import colorsys
import json
from pathlib import Path

from gi.repository import GLib

POMEGRANATE = 355


def preferences() -> Path:
    return Path(GLib.get_user_data_dir()) / "pom-os" / "appearance" / "selection.json"


def saved_hue(path: Path) -> int:
    try:
        hue = json.loads(path.read_text())["hue"]
        if type(hue) is int and 0 <= hue < 360:
            return hue
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return POMEGRANATE


def colors(hue: int, dark: bool) -> dict[str, str]:
    """Use the same hue at different strengths. Keep white legible on buttons."""
    # The fruit's rind runs slightly pinker than its seeds.
    tone = (hue - 10 if hue == POMEGRANATE else hue) / 360

    def tint(lightness, saturation):
        channels = colorsys.hls_to_rgb(tone, lightness, saturation)
        return "#%02x%02x%02x" % tuple(round(255 * c) for c in channels)

    lightness = .46
    while True:
        rgb = colorsys.hls_to_rgb(tone, lightness, .76)
        linear = [((v + .055) / 1.055) ** 2.4 if v > .04045 else v / 12.92 for v in rgb]
        if sum(c * w for c, w in zip(linear, (.2126, .7152, .0722))) < .155:
            break
        lightness -= .015
    fill = tint(lightness, .76)
    return {
        "accent-bg": fill,
        "accent-fg": "#ffffff",
        "accent": tint(.79, .92) if dark else tint(lightness * .87, .78),
        "window-bg": tint(.115, .21) if dark else tint(.97, .36),
        "window-fg": tint(.96, .35) if dark else tint(.145, .29),
        "view-bg": tint(.095, .20) if dark else tint(.992, .30),
        "headerbar-bg": tint(.155, .30) if dark else tint(.945, .50),
        "sidebar-bg": tint(.15, .25) if dark else tint(.934, .41),
        "card-bg": tint(.19, .16) if dark else "#ffffff",
    }
