#!/usr/bin/env python3
"""Build the desktop, sign-in and boot artwork. Run with --out to preview."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

# (width, height) aspect pairs, and the resolution to advertise each as in
# the XML. gnome-bg picks the entry whose aspect is nearest the screen's.
ASPECTS = (
    ((16, 9), (1920, 1080)),
    ((16, 10), (1920, 1200)),
    ((3, 2), (1920, 1280)),
    ((4, 3), (1600, 1200)),
    ((5, 4), (1280, 1024)),
    ((21, 9), (2560, 1080)),
)


def fitted(src: Image.Image, size: int) -> Image.Image:
    """The logo inside a size×size transparent square, aspect kept."""
    im = src.copy()
    im.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return canvas


def home_icon(size: int = 256) -> Image.Image:
    """Four seeds form an app grid, distinct from the Admin fruit."""
    icon = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(icon)
    for x in (16, 138):
        for y in (16, 138):
            draw.rounded_rectangle((x, y, x + 102, y + 102), radius=36, fill="#ae1944")
    return icon.resize((size, size), Image.LANCZOS)


def lockup(src: Image.Image, height: int = 72, gap: int = 14,
           colour: tuple | None = None) -> Image.Image:
    """Align the wordmark with the middle of the fruit, below its crown."""
    logo = fitted(src, height)
    with Image.open(Path(__file__).with_name("wordmark.png")) as image:
        text = image.convert("RGBA")
    h = round(height * .39)
    text = text.resize((round(h * text.width / text.height), h), Image.Resampling.LANCZOS)
    if colour:
        tinted = Image.new("RGBA", text.size, colour)
        tinted.putalpha(text.getchannel("A"))
        text = tinted
    canvas = Image.new("RGBA", (height + gap + text.width, height))
    canvas.paste(logo, (0, 0))
    canvas.paste(text, (height + gap, round(height * .56 - h / 2)))
    return canvas


def wallpaper_crop(src: Image.Image, aspect: tuple[int, int]) -> Image.Image:
    """Keep the fruit on the right and centre vertically on wide screens."""
    aw, ah = aspect
    w, h = src.size
    if w * ah > h * aw:
        width = h * aw // ah
        return src.crop((w - width, 0, w, h))
    height = w * ah // aw
    y = (h - height) // 2
    return src.crop((0, y, w, y + height))


# --- the GRUB menu ------------------------------------------------------------
# The deep plum of the boot splash, so the menu, the splash and the installer
# read as one product. GRUB draws the menu itself, from a theme.txt and a
# background it can reach at boot; see 09_kosheros_theme.cfg in
# os-image/files/usr/lib/bootupd/grub2-static/configs.d for how it finds them.
GRUB_PLUM = (41, 17, 32, 255)
GRUB_PLUM_HEX = "#291120"
GRUB_TEXT = (255, 228, 223, 255)
GRUB_SIZE = (1920, 1080)
# grub2-install copies exactly one theme directory from /usr/share/grub/themes
# onto the boot partition, and by default that directory is named
# "starfield". Fedora ships no theme of that name, so the POM OS theme
# takes the name and the BIOS boot path gets it for free.
GRUB_THEME_DIR = "usr/share/grub/themes/starfield"
# bootupd copies every /usr/lib/efi/<component>/<version>/EFI tree onto the
# EFI system partition, which is where UEFI GRUB can read it ($cmdpath).
GRUB_EFI_COMPONENT = "usr/lib/efi/kosheros-grub-theme/{version}/EFI/fedora/kosheros"
GRUB_FONT_SOURCES = ("/usr/share/grub/unicode.pf2",)

GRUB_THEME = f"""# POM OS GRUB theme. Drawn by GRUB itself, so only what GRUB's theme
# language offers: a background, the menu, a label, the countdown.
desktop-image: "background.png"
desktop-image-scale-method: "crop"
desktop-color: "{GRUB_PLUM_HEX}"
title-text: ""
terminal-font: "Unicode Regular 16"

+ boot_menu {{
    left = 20%
    top = 46%
    width = 60%
    height = 34%
    item_font = "Unicode Regular 16"
    item_color = "#ffe4df"
    selected_item_font = "Unicode Regular 16"
    selected_item_color = "#ffffff"
    item_height = 40
    item_padding = 10
    item_spacing = 6
    scrollbar = false
}}

+ progress_bar {{
    id = "__timeout__"
    left = 30%
    top = 84%
    width = 40%
    height = 6
    fg_color = "#ff8097"
    bg_color = "#59233d"
    border_color = "#59233d"
    show_text = false
    text = ""
}}

+ label {{
    left = 0
    top = 88%
    width = 100%
    align = "center"
    font = "Unicode Regular 16"
    color = "#e7becb"
    text = "Starting POM OS. Press Enter to start now."
}}
"""


def grub_background(src: Image.Image, size: tuple[int, int] = GRUB_SIZE) -> Image.Image:
    """Plum, with the lockup (mark and name) in the upper third, where the
    menu below it leaves room."""
    w, h = size
    canvas = Image.new("RGBA", size, GRUB_PLUM)
    mark = lockup(src, height=max(96, h // 8), gap=28, colour=GRUB_TEXT)
    if mark.width > w * 0.8:
        mark.thumbnail((int(w * 0.8), h), Image.LANCZOS)
    canvas.paste(mark, ((w - mark.width) // 2, int(h * 0.22) - mark.height // 2), mark)
    return canvas.convert("RGB")


def grub_theme_files(logo: Image.Image, font: bytes | None) -> dict[str, bytes]:
    """The theme directory's contents: theme.txt, background.png, and the
    font where the EFI copy needs to carry its own."""
    import io

    buffer = io.BytesIO()
    grub_background(logo).save(buffer, format="PNG", optimize=True)
    files = {"theme.txt": GRUB_THEME.encode(), "background.png": buffer.getvalue()}
    if font is not None:
        files["unicode.pf2"] = font
    return files


def read_grub_font() -> bytes | None:
    for candidate in GRUB_FONT_SOURCES:
        try:
            return Path(candidate).read_bytes()
        except OSError:
            continue
    return None


def background_xml(entries: list[tuple[tuple[int, int], Path]]) -> str:
    lines = ['<?xml version="1.0"?>',
             '<!DOCTYPE wallpapers SYSTEM "gnome-wp-list.dtd">',
             "<background>", "  <static>", "    <duration>8640000.0</duration>",
             "    <file>"]
    for (w, h), path in entries:
        lines.append(f'      <size width="{w}" height="{h}">{path}</size>')
    lines += ["    </file>", "  </static>", "</background>", ""]
    return "\n".join(lines)


def build(src_dir: Path, out: Path, version: str = "0") -> list[Path]:
    made: list[Path] = []

    def save(im: Image.Image, rel: str) -> None:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        im.save(path)
        made.append(path)

    def write(rel: str, data: bytes) -> None:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        made.append(path)

    logo = Image.open(src_dir / "logo.png").convert("RGBA")
    save(fitted(logo, 256), "usr/share/plymouth/themes/kosheros/logo.png")
    save(fitted(logo, 256), "usr/share/pixmaps/kosheros-logo.png")
    save(fitted(logo, 256), "usr/share/pixmaps/kosheros.png")
    save(home_icon(256), "usr/share/pixmaps/kosheros-home.png")
    save(lockup(logo), "usr/share/pixmaps/kosheros-logo-login.png")
    # The admin app's icon is the POM OS mark: it is the one app that IS
    # the product. Named by app id, which is how GNOME finds an app's icon.
    for size in (48, 128, 256, 512):
        save(fitted(logo, size),
             f"usr/share/icons/hicolor/{size}x{size}/apps/org.kosherlinux.Admin.png")

    wall = Image.open(src_dir / "wallpapers/pair.jpg").convert("RGB")
    save(wall, "usr/share/backgrounds/kosheros/kosheros.png")
    gallery = []
    for photo in sorted((src_dir / "wallpapers").glob("*.jpg")):
        rel = f"usr/share/backgrounds/kosheros/{photo.name}"
        write(rel, photo.read_bytes())
        gallery.append(f"<wallpaper><name>POM OS · {photo.stem.title()}</name>"
                       f"<filename>/{rel}</filename><options>zoom</options></wallpaper>")
    write("usr/share/gnome-background-properties/pom-os.xml",
          ("<wallpapers>" + "".join(gallery) + "</wallpapers>").encode())
    entries = []
    for aspect, advertised in ASPECTS:
        rel = f"usr/share/backgrounds/kosheros/sizes/kosheros-{aspect[0]}x{aspect[1]}.png"
        save(wallpaper_crop(wall, aspect), rel)
        entries.append((advertised, Path("/") / rel))
    xml = out / "usr/share/backgrounds/kosheros/kosheros.xml"
    xml.write_text(background_xml(entries))
    made.append(xml)

    # The GRUB menu, twice: once where grub2-install picks it up for BIOS
    # machines, once where bootupd carries it to the EFI system partition.
    # The EFI copy carries the font too, because a UEFI-only install never
    # runs grub2-install and so has no fonts/ on its boot partition.
    theme = grub_theme_files(logo, None)
    for name, data in theme.items():
        write(f"{GRUB_THEME_DIR}/{name}", data)
    efi_dir = GRUB_EFI_COMPONENT.format(version=version)
    for name, data in grub_theme_files(logo, read_grub_font()).items():
        write(f"{efi_dir}/{name}", data)
    return made


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--src", type=Path, default=Path("/usr/share/kosher/branding"))
    p.add_argument("--out", type=Path, default=Path("/"),
                   help="root to write under (default: the filesystem root)")
    p.add_argument("--version", default=None,
                   help="product version (default: /usr/share/kosher/VERSION)")
    args = p.parse_args(argv)
    version = args.version
    if version is None:
        try:
            version = Path("/usr/share/kosher/VERSION").read_text().strip()
        except OSError:
            version = "0"
    for path in build(args.src, args.out, version):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
