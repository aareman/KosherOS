"""Bake a soft wave of light across the SVG seeds. Requires Inkscape and Pillow."""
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
    position = -123 * math.cos(index * math.pi / 23)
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
