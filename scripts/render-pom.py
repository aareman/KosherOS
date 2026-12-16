"""Bake a soft wave of light across both pomegranates. Requires Inkscape and Pillow."""
import io
import math
import re
import subprocess
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "os-image/files/usr/share/plymouth/themes/kosheros"


def frame(svg, index):
    # The icon stays still. The highlight eases to rest off either edge,
    # so the same frames can play in reverse without a jump at either end.
    # Travel in the SVG's shared coordinate system, then project the
    # highlight into each fruit's rotated local coordinates.
    center = 174 - 226 * math.cos(index * math.pi / 23)
    position = center - 119
    offset = (center - 260) / .71
    gradient = f"""<linearGradient id="glint" gradientUnits="userSpaceOnUse"
        gradientTransform="rotate(-31)" x1="{offset - 66}" x2="{offset + 66}" y1="0" y2="0">
        <stop stop-color="#ffdfb9" stop-opacity="0"/>
        <stop offset=".5" stop-color="#ffdfb9" stop-opacity=".42"/>
        <stop offset="1" stop-color="#ffdfb9" stop-opacity="0"/>
    </linearGradient>"""
    svg = svg.replace("</defs>", gradient + "</defs>").replace(
        "</g>", '<use xlink:href="#fruit" fill="url(#glint)"/></g>', 1)
    angle = math.radians(-9)

    def shine(match):
        x, y = map(float, match.group(1, 2))
        delta = x * math.cos(angle) - y * math.sin(angle) - position
        opacity = .48 * math.exp(-((delta / 28) ** 2))
        highlight = re.sub('fill="[^"]+"', f'fill="#ffdfb9" opacity="{opacity:.3f}"', match[0])
        return match[0] + highlight

    return re.sub(r'<path data-seed="(-?\d+),(-?\d+)" [^>]+/>', shine, svg)


if __name__ == "__main__":
    source = (ROOT / "branding/pom.svg").read_text()
    for i in range(24):
        result = subprocess.run(["inkscape", "--pipe", "--export-type=png", "-w", "512",
                                 "--export-filename=-"], input=frame(source, i).encode(),
                                stdout=subprocess.PIPE, check=True)
        image = Image.open(io.BytesIO(result.stdout)).convert("RGBA")
        canvas = Image.new("RGBA", (512, 512))
        canvas.paste(image, (0, (512 - image.height) // 2))
        canvas.resize((256, 256), Image.Resampling.LANCZOS).quantize(192).save(FOLDER / f"pom-{i}.png")
