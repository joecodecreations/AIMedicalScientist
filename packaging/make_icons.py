"""Generate AIMS desktop application icons (PNG, ICO, and macOS ICNS)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ICONS_DIR = Path(__file__).resolve().parent / "icons"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
ICONSET_SPECS = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]


def _make_gradient(size: int) -> Image.Image:
    """Create a deep teal-to-indigo diagonal gradient background."""
    # Draw gradient at small resolution and upscale smoothly for speed and quality.
    grid = 256
    grad = Image.new("RGBA", (grid, grid))
    pixels = grad.load()
    assert pixels is not None

    # Deep teal (#0B6E75) -> Deep indigo (#2B2D7A)
    r0, g0, b0 = 11, 110, 117
    r1, g1, b1 = 43, 45, 122

    denom = float((grid - 1) * 2)
    for y in range(grid):
        for x in range(grid):
            t = (x + y) / denom
            r = int(r0 + (r1 - r0) * t)
            g = int(g0 + (g1 - g0) * t)
            b = int(b0 + (b1 - b0) * t)
            pixels[x, y] = (r, g, b, 255)

    return grad.resize((size, size), Image.Resampling.BICUBIC)


def render_icon(size: int = 1024) -> Image.Image:
    """Render the AIMS icon at `size` x `size` with 2x supersampling."""
    hi = size * 2
    bg = _make_gradient(hi)

    # Rounded-square mask with subtle outer margin for macOS Dock proportions.
    margin = int(hi * 0.04)
    radius = int(hi * 0.21)
    mask = Image.new("L", (hi, hi), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        [margin, margin, hi - margin, hi - margin],
        radius=radius,
        fill=255,
    )

    canvas = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    canvas.paste(bg, (0, 0), mask)

    draw = ImageDraw.Draw(canvas)

    # Subtle inner border highlight.
    border_inset = margin + int(hi * 0.012)
    draw.rounded_rectangle(
        [border_inset, border_inset, hi - border_inset, hi - border_inset],
        radius=max(radius - int(hi * 0.012), 1),
        outline=(255, 255, 255, 38),
        width=max(int(hi * 0.008), 2),
    )

    # Stylised molecule: 3 nodes joined by clean white bonds.
    nodes = [
        (int(hi * 0.44), int(hi * 0.32), int(hi * 0.095)),  # top node
        (int(hi * 0.29), int(hi * 0.68), int(hi * 0.085)),  # bottom-left node
        (int(hi * 0.68), int(hi * 0.64), int(hi * 0.105)),  # bottom-right node
    ]
    bonds = [(0, 1), (0, 2), (1, 2)]
    bond_width = int(hi * 0.036)

    for i, j in bonds:
        x0, y0, _ = nodes[i]
        x1, y1, _ = nodes[j]
        draw.line([(x0, y0), (x1, y1)], fill=(255, 255, 255, 235), width=bond_width)

    # Draw outer white circles and subtle tinted cores so nodes read cleanly.
    for cx, cy, rad in nodes:
        draw.ellipse(
            [cx - rad, cy - rad, cx + rad, cy + rad],
            fill=(255, 255, 255, 255),
        )
        inner = int(rad * 0.42)
        draw.ellipse(
            [cx - inner, cy - inner, cx + inner, cy + inner],
            fill=(22, 84, 120, 255),
        )

    # Small crisp medical plus/cross in the upper-right quadrant.
    px, py = int(hi * 0.72), int(hi * 0.28)
    arm_len = int(hi * 0.095)
    arm_thick = int(hi * 0.034)
    cross_r = int(arm_thick * 0.45)
    draw.rounded_rectangle(
        [px - arm_len, py - arm_thick, px + arm_len, py + arm_thick],
        radius=cross_r,
        fill=(255, 255, 255, 255),
    )
    draw.rounded_rectangle(
        [px - arm_thick, py - arm_len, px + arm_thick, py + arm_len],
        radius=cross_r,
        fill=(255, 255, 255, 255),
    )

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def generate_icons(output_dir: Path = ICONS_DIR) -> list[Path]:
    """Generate PNG, multi-size ICO, and (on macOS) ICNS icon files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    master = render_icon(1024)

    png_path = output_dir / "aims.png"
    master.save(png_path, format="PNG")
    written = [png_path]

    ico_path = output_dir / "aims.ico"
    master.save(ico_path, format="ICO", sizes=ICO_SIZES)
    written.append(ico_path)

    if sys.platform == "darwin" and shutil.which("iconutil"):
        icns_path = output_dir / "aims.icns"
        with tempfile.TemporaryDirectory(prefix="aims_iconset_") as tmp:
            iconset_dir = Path(tmp) / "aims.iconset"
            iconset_dir.mkdir(parents=True, exist_ok=True)
            for filename, dim in ICONSET_SPECS:
                resized = master.resize((dim, dim), Image.Resampling.LANCZOS)
                resized.save(iconset_dir / filename, format="PNG")
            subprocess.run(
                ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(icns_path)],
                check=True,
            )
        written.append(icns_path)

    return written


def main() -> None:
    """CLI entry point for generating AIMS desktop icons."""
    paths = generate_icons()
    for path in paths:
        print(f"Generated {path}")


if __name__ == "__main__":
    main()
