# /// script
# requires-python = ">=3.10"
# dependencies = ["resvg-py", "pillow"]
# ///
"""Draw the app icon: a droplet, part filled, with the BAC curve for the surface.

    uv run mobile/icons/build_icons.py

writes the PNGs Briefcase puts in the Android app (their names are fixed by its `icon` setting)
and the desktop window's widmark.ico. Commit what it writes. BACKGROUND is also
splash_background_color in pyproject.toml, which Android draws behind the adaptive icon.
"""

import io
from pathlib import Path

import resvg_py
from PIL import Image

HERE = Path(__file__).parent
ICO = HERE.parents[1] / "src" / "widmark_desktop" / "widmark.ico"
BACKGROUND = "#14304f"

# On Android's 108-unit adaptive canvas: launchers show the middle 72, and only a circle 66 across
# is never cut off, so the droplet stays inside that.
DROP = "M54 24 C62 38 74 48 74 62 A20 20 0 0 1 34 62 C34 48 46 38 54 24 Z"
ART = f"""
<clipPath id="drop"><path d="{DROP}"/></clipPath>
<path d="{DROP}" fill="#fff"/>
<path d="M30 72 C42 72 43 51 50 51 C55 51 60 58 80 70 V90 H30 Z" fill="#ffb300" clip-path="url(#drop)"/>"""
SHAPES = {
    "adaptive": "",  # Android draws the background and cuts the shape
    "round": f'<circle cx="54" cy="54" r="36" fill="{BACKGROUND}"/>',
    "square": f'<rect x="18" y="18" width="72" height="72" rx="14" fill="{BACKGROUND}"/>',
}


def draw(shape, px):
    box = "0 0 108 108" if shape == "adaptive" else "18 18 72 72"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" width="{px}" height="{px}">'
           f"{SHAPES[shape]}{ART}</svg>")
    return Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=svg))))


def main():
    for px in (48, 72, 96, 144, 192):
        for shape in ("round", "square"):
            draw(shape, px).save(HERE / f"widmark-{shape}-{px}.png", optimize=True)
    for px in (108, 162, 216, 324, 432):
        draw("adaptive", px).save(HERE / f"widmark-adaptive-{px}.png", optimize=True)
    for px in (320, 480, 640, 960, 1280):  # the splash screen, on the same background
        draw("adaptive", px).save(HERE / f"widmark-square-{px}.png", optimize=True)
    sizes = [draw("square", px) for px in (256, 64, 48, 32, 24, 20, 16)]
    sizes[0].save(ICO, sizes=[im.size for im in sizes], append_images=sizes[1:])


if __name__ == "__main__":
    main()
