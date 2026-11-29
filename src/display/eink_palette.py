"""Colour reduction tuned to what a colour e-ink panel really shows.

Waveshare drivers map every pixel to the nearest *ideal* colour (pure red
255,0,0, pure white...). Real pigments are much duller: the panel's "white"
is a light grey, its "red" a brick red. Dithering against the ideal colours
therefore pushes most of a photo to white/black and gives flat, washed-out
pictures.

Here the image is dithered against a palette blended between the ideal colours
and the colours measured on the panel (`strength`, 0 = driver behaviour,
1 = measured colours, like the "saturation" of Pimoroni's Inky library). The
result is written back with the ideal colours, so the driver's own
quantisation then maps every pixel exactly to the intended pigment.

The same dithering, written back with the measured colours, gives a preview of
what the panel will look like.
"""

from PIL import Image

DEFAULT_STRENGTH = 0.8

# "device": the colours the driver's getbuffer() expects, in its palette order.
# "real": approximate colours of the pigments (sRGB), as photographed on panels.
PANELS = {
    # Spectra 6 (Waveshare 7.3" (E), 4" (E), 13.3" (E)...)
    "spectra6": {
        "label": "Spectra 6 (6 couleurs)",
        "names": ["noir", "blanc", "jaune", "rouge", "bleu", "vert"],
        "device": [(0, 0, 0), (255, 255, 255), (255, 255, 0), (255, 0, 0), (0, 0, 255), (0, 255, 0)],
        "real": [(25, 30, 33), (225, 226, 222), (230, 210, 50), (170, 30, 35), (30, 75, 165), (40, 95, 55)],
    },
    # ACeP 7 colours (Waveshare 7.3" (F), 5.65" (F), 4.01" (F))
    "acep7": {
        "label": "ACeP (7 couleurs)",
        "names": ["noir", "blanc", "vert", "bleu", "rouge", "jaune", "orange"],
        "device": [(0, 0, 0), (255, 255, 255), (0, 255, 0), (0, 0, 255), (255, 0, 0), (255, 255, 0), (255, 128, 0)],
        "real": [(57, 48, 57), (230, 230, 225), (58, 91, 70), (61, 59, 94), (156, 72, 75), (208, 190, 71), (177, 106, 73)],
    },
}

# Waveshare model -> panel family. Models not listed keep the driver's own behaviour.
WAVESHARE_PANELS = {
    "epd7in3e": "spectra6",
    "epd4in0e": "spectra6",
    "epd13in3e": "spectra6",
    "epd7in3f": "acep7",
    "epd5in65f": "acep7",
    "epd4in01f": "acep7",
}


def panel_for(display_type):
    """Panel description for a display type, or None if colour reduction does not apply."""
    family = WAVESHARE_PANELS.get(display_type or "")
    return PANELS.get(family) if family else None


def _palette_image(colors):
    flat = [c for rgb in colors for c in rgb]
    # pad with the first colour: zero padding would add extra "black" entries
    flat += list(colors[0]) * (256 - len(colors))
    palette = Image.new("P", (1, 1))
    palette.putpalette(flat)
    return palette


def _blend(device, real, strength):
    return [tuple(round(d + (r - d) * strength) for d, r in zip(dc, rc)) for dc, rc in zip(device, real)]


def reduce_colors(image, panel, strength=DEFAULT_STRENGTH, preview=False):
    """Dither `image` to the panel's colours.

    Returns an RGB image made only of the panel's ideal colours (to feed the
    driver), or of its measured colours when `preview` is true.
    """
    strength = min(1.0, max(0.0, float(strength)))
    target = _blend(panel["device"], panel["real"], strength)
    indexed = image.convert("RGB").quantize(palette=_palette_image(target),
                                            dither=Image.Dither.FLOYDSTEINBERG)
    shown = panel["real"] if preview else panel["device"]
    indexed.putpalette([c for rgb in shown for c in rgb] + list(shown[0]) * (256 - len(shown)))
    return indexed.convert("RGB")
