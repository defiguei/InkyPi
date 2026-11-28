"""Generate the PWA icons in src/static/pwa/icons/ (run from the repo root).

    python scripts/make_pwa_icons.py

Design: a dark bezel with a white "e-ink" screen showing a sun and mountains.
"any" icons have rounded transparent corners; maskable / apple-touch icons are
full-bleed (the OS applies its own mask) with the artwork inside the safe zone.
"""

import os
from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(__file__), "..", "src", "static", "pwa", "icons")
BEZEL = (31, 42, 46, 255)
PAPER = (244, 241, 234, 255)
INK = (47, 93, 98, 255)
INK_DARK = (31, 42, 46, 255)
SUPER = 4  # supersampling for smooth edges


def draw_icon(size, full_bleed, safe_ratio):
    s = size * SUPER
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if full_bleed:
        d.rectangle([0, 0, s, s], fill=BEZEL)
    else:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=BEZEL)

    # screen (5:4-ish landscape) centred inside the safe area
    area = s * safe_ratio
    sw, sh = area * 0.86, area * 0.66
    x0, y0 = (s - sw) / 2, (s - sh) / 2
    x1, y1 = x0 + sw, y0 + sh
    d.rounded_rectangle([x0, y0, x1, y1], radius=int(s * 0.03), fill=PAPER)

    # sun
    r = sh * 0.13
    cx, cy = x0 + sw * 0.72, y0 + sh * 0.3
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=INK)

    # mountains
    base = y1 - sh * 0.12
    d.polygon([(x0 + sw * 0.08, base), (x0 + sw * 0.36, y0 + sh * 0.36), (x0 + sw * 0.62, base)], fill=INK_DARK)
    d.polygon([(x0 + sw * 0.40, base), (x0 + sw * 0.64, y0 + sh * 0.50), (x0 + sw * 0.92, base)], fill=INK)
    d.rectangle([x0 + sw * 0.08, base, x0 + sw * 0.92, base + s * 0.008], fill=INK_DARK)

    return img.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(OUT, exist_ok=True)
    targets = {
        "icon-192.png": (192, False, 0.86),
        "icon-512.png": (512, False, 0.86),
        "icon-512-maskable.png": (512, True, 0.72),   # maskable safe zone = 80% circle
        "apple-touch-icon.png": (180, True, 0.80),
    }
    for name, (size, full_bleed, safe) in targets.items():
        icon = draw_icon(size, full_bleed, safe)
        if full_bleed:
            icon = icon.convert("RGB")   # iOS dislikes transparency in touch icons
        icon.save(os.path.join(OUT, name), optimize=True)
        print("wrote", name)


if __name__ == "__main__":
    main()
