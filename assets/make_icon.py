"""Draws the Local AI Maker icon: one geometry, written as SVG (the page) and as a multi-size .ico
(the window, the Start menu shortcut and .laim files). Run it again after changing the drawing:

    python assets/make_icon.py

It writes local_ai_maker/web/icon.svg, local_ai_maker/web/icon.ico and installer/icon.ico.
The icon of installer.exe itself is a Windows resource built from installer/icon.ico, committed as
installer/rsrc_windows_amd64.syso (go build picks it up). Rebuild it after a new drawing:

    go install github.com/tc-hib/go-winres@v0.3.3
    cd installer && go-winres simply --icon icon.ico --manifest none --arch amd64
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SIZE = 256                                  # drawing units: the SVG viewBox and the largest icon
RADIUS = 58                                 # rounded corners of the tile
TOP, BOTTOM = (91, 108, 240), (139, 92, 246)   # indigo to violet, the colours of the app
# Sparkles: (centre x, centre y, half-length of a branch, waist). The waist is how far the curved
# sides stay from the centre: small = thin rays.
SPARKLES = [(118, 140, 74, 13), (186, 74, 30, 5.5)]
ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def sparkle_path(cx: float, cy: float, r: float, w: float) -> str:
    """A four-pointed star with curved sides (quadratic curves), as SVG path data."""
    pts = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
    ctrl = [(cx + w, cy - w), (cx + w, cy + w), (cx - w, cy + w), (cx - w, cy - w)]
    d = f"M{pts[0][0]:g} {pts[0][1]:g}"
    for i in range(4):
        (qx, qy), (x, y) = ctrl[i], pts[(i + 1) % 4]
        d += f" Q{qx:g} {qy:g} {x:g} {y:g}"
    return d + "Z"


def sparkle_points(cx: float, cy: float, r: float, w: float, steps: int = 40) -> list[tuple[float, float]]:
    """The same star as a polygon, for PIL."""
    pts = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
    ctrl = [(cx + w, cy - w), (cx + w, cy + w), (cx - w, cy + w), (cx - w, cy - w)]
    out = []
    for i in range(4):
        p0, (qx, qy), p1 = pts[i], ctrl[i], pts[(i + 1) % 4]
        for k in range(steps):
            t = k / steps
            out.append(((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * qx + t * t * p1[0],
                        (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * qy + t * t * p1[1]))
    return out


def svg() -> str:
    hexa = lambda c: "#%02x%02x%02x" % c  # noqa: E731
    stars = "".join(f'<path d="{sparkle_path(*s)}" fill="#fff"/>' for s in SPARKLES)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SIZE} {SIZE}">'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{hexa(TOP)}"/><stop offset="1" stop-color="{hexa(BOTTOM)}"/>'
            f'</linearGradient></defs>'
            f'<rect width="{SIZE}" height="{SIZE}" rx="{RADIUS}" fill="url(#g)"/>{stars}</svg>\n')


def raster(size: int) -> Image.Image:
    """Drawn 4x larger then reduced: smooth edges at every size."""
    big, k = size * 4, size * 4 / SIZE
    grad = Image.new("RGBA", (big, big))
    px = grad.load()
    for y in range(big):
        for x in range(big):
            t = (x + y) / (2 * (big - 1))
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)) + (255,)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=RADIUS * k, fill=255)
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    tile.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(tile)
    for cx, cy, r, w in SPARKLES:
        draw.polygon([(x * k, y * k) for x, y in sparkle_points(cx, cy, r, w)], fill=(255, 255, 255, 255))
    return tile.resize((size, size), Image.LANCZOS)


def main() -> None:
    (ROOT / "local_ai_maker" / "web" / "icon.svg").write_text(svg(), encoding="utf-8")
    images = [raster(s) for s in ICO_SIZES]
    for dest in (ROOT / "local_ai_maker" / "web" / "icon.ico", ROOT / "installer" / "icon.ico"):
        images[-1].save(dest, format="ICO", sizes=[(s, s) for s in ICO_SIZES], append_images=images[:-1])
    images[-1].save(ROOT / "assets" / "icon-256.png")
    print("icon written")


if __name__ == "__main__":
    main()
