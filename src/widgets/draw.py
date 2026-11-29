"""Drawing helpers shared by the widgets.

Widgets use only the panel's pure colours (black, white, yellow, red, blue,
green) and draw text without anti-aliasing: every pixel maps to a pigment, so
the e-ink rendering is crisp, with no dithering noise.
"""

import math
import os
from datetime import date

from PIL import Image, ImageDraw, ImageFont

from utils.app_utils import resolve_path

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
YELLOW = (255, 255, 0)
RED = (255, 0, 0)
BLUE = (0, 0, 255)
GREEN = (0, 255, 0)
DARK_GREEN = (0, 255, 0)   # the panel has one green

COLORS = {"black": BLACK, "red": RED, "blue": BLUE, "green": GREEN, "yellow": YELLOW}

DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
DAYS_SHORT = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]

_fonts = {}


def font(size, weight="Regular"):
    """Jost (variable font) at `size` px; weight: Light, Regular, Medium, SemiBold, Bold."""
    size = max(8, int(size))
    key = (size, weight)
    if key not in _fonts:
        path = resolve_path(os.path.join("static", "fonts", "Jost.ttf"))
        f = ImageFont.truetype(path, size)
        try:
            f.set_variation_by_name(weight)
        except Exception:
            pass
        _fonts[key] = f
    return _fonts[key]


def canvas(size, background=WHITE):
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"   # no anti-aliasing
    return image, draw


def fit_font(draw, text, max_width, size, weight="Regular", min_size=10):
    """Largest font <= size in which `text` fits on one line."""
    while size > min_size and draw.textlength(text, font=font(size, weight)) > max_width:
        size -= 2
    return font(size, weight)


def ellipsize(draw, text, f, max_width):
    if draw.textlength(text, font=f) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=f) > max_width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(draw, text, f, max_width, max_lines=None):
    lines, line = [], ""
    for word in str(text).split():
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=f) <= max_width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = ellipsize(draw, lines[-1] + " …", f, max_width)
    return [ellipsize(draw, l, f, max_width) for l in lines]


def long_date(d, with_year=False):
    text = f"{DAYS[d.weekday()]} {d.day}{'er' if d.day == 1 else ''} {MONTHS[d.month - 1]}"
    return f"{text} {d.year}" if with_year else text


def relative_day(d, today):
    delta = (d - today).days
    if delta == 0:
        return "Aujourd'hui"
    if delta == 1:
        return "Demain"
    return long_date(d).capitalize()


def scale(size):
    """Unit length: 1.0 on an 800x480 frame, in either orientation."""
    return min(size) / 480


# ---- weather icons ----------------------------------------------------------

WEATHER_TEXT = {
    0: "Ciel dégagé", 1: "Plutôt ensoleillé", 2: "Partiellement nuageux", 3: "Couvert",
    45: "Brouillard", 48: "Brouillard givrant",
    51: "Bruine légère", 53: "Bruine", 55: "Bruine forte", 56: "Bruine verglaçante", 57: "Bruine verglaçante",
    61: "Pluie faible", 63: "Pluie", 65: "Forte pluie", 66: "Pluie verglaçante", 67: "Pluie verglaçante",
    71: "Neige faible", 73: "Neige", 75: "Forte neige", 77: "Grains de neige",
    80: "Averses", 81: "Averses", 82: "Fortes averses", 85: "Averses de neige", 86: "Fortes averses de neige",
    95: "Orage", 96: "Orage et grêle", 99: "Orage et grêle",
}


def weather_text(code):
    return WEATHER_TEXT.get(code, "")


def weather_kind(code):
    if code is None:
        return "cloud"
    if code == 0:
        return "clear"
    if code in (1, 2):
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (51, 53, 55, 56, 57):
        return "drizzle"
    if code in (61, 63, 65, 66, 67):
        return "rain"
    if code in (80, 81, 82):
        return "showers"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "storm"
    return "cloud"


def _sun(draw, cx, cy, r, line):
    for i in range(8):
        a = i * math.pi / 4
        x1, y1 = cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35
        x2, y2 = cx + math.cos(a) * r * 1.75, cy + math.sin(a) * r * 1.75
        draw.line([x1, y1, x2, y2], fill=BLACK, width=max(2, line))
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=YELLOW, outline=BLACK, width=line)


def _moon(draw, cx, cy, r, line, background):
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=YELLOW, outline=BLACK, width=line)
    o = r * 0.55
    draw.ellipse([cx - r + o, cy - r - o * 0.4, cx + r + o, cy + r - o * 0.4], fill=background)
    # redraw the outline of the crescent's inner edge
    draw.arc([cx - r + o, cy - r - o * 0.4, cx + r + o, cy + r - o * 0.4], 95, 255, fill=BLACK, width=line)


def _cloud(draw, x, y, w, h, line, fill=WHITE):
    """Cloud in the box (x, y, w, h), outlined."""
    parts = [
        ("ellipse", (x + 0.05 * w, y + 0.40 * h, x + 0.45 * w, y + h)),
        ("ellipse", (x + 0.22 * w, y + 0.05 * h, x + 0.72 * w, y + 0.85 * h)),
        ("ellipse", (x + 0.52 * w, y + 0.30 * h, x + 0.95 * w, y + h)),
        ("rect", (x + 0.25 * w, y + 0.55 * h, x + 0.75 * w, y + h)),
    ]
    for kind, (x1, y1, x2, y2) in parts:   # outline: the same shapes, a bit bigger, in black
        box = [x1 - line, y1 - line, x2 + line, y2 + line]
        (draw.ellipse if kind == "ellipse" else draw.rectangle)(box, fill=BLACK)
    for kind, box in parts:
        (draw.ellipse if kind == "ellipse" else draw.rectangle)(list(box), fill=fill)


def weather_icon(image, draw, code, box, is_day=True, background=WHITE):
    """Draw the icon for a WMO weather code in box (x, y, size)."""
    x, y, s = box
    kind = weather_kind(code)
    line = max(2, round(s / 28))
    celestial = _sun if is_day else None

    def body(cx, cy, r):
        if is_day:
            _sun(draw, cx, cy, r, line)
        else:
            _moon(draw, cx, cy, r, line, background)

    if kind == "clear":
        body(x + s / 2, y + s / 2, s * 0.26)
        return
    if kind in ("partly", "showers"):
        body(x + s * 0.36, y + s * 0.34, s * 0.19)
        _cloud(draw, x + s * 0.22, y + s * 0.38, s * 0.74, s * 0.42, line)
        if kind == "showers":
            _rain(draw, x + s * 0.30, y + s * 0.84, s * 0.55, s * 0.14, line, 3)
        return
    if kind == "fog":
        _cloud(draw, x + s * 0.12, y + s * 0.14, s * 0.76, s * 0.44, line)
        for i in range(3):
            yy = y + s * (0.68 + i * 0.1)
            draw.line([x + s * (0.12 + 0.06 * (i % 2)), yy, x + s * (0.88 - 0.06 * (i % 2)), yy], fill=BLACK, width=line)
        return
    cloud_y = y + s * 0.14
    _cloud(draw, x + s * 0.1, cloud_y, s * 0.8, s * 0.48, line)
    if kind == "cloud":
        return
    if kind == "drizzle":
        _rain(draw, x + s * 0.28, y + s * 0.70, s * 0.5, s * 0.14, line, 3, short=True)
    elif kind == "rain":
        _rain(draw, x + s * 0.24, y + s * 0.68, s * 0.56, s * 0.22, line, 4)
    elif kind == "snow":
        for i, (fx, fy) in enumerate(((0.3, 0.74), (0.5, 0.86), (0.7, 0.74))):
            _flake(draw, x + s * fx, y + s * fy, s * 0.07, line)
    elif kind == "storm":
        bx, by = x + s * 0.42, y + s * 0.5
        bolt = [(bx + s * 0.08, by), (bx - s * 0.06, by + s * 0.24), (bx + s * 0.04, by + s * 0.24),
                (bx - s * 0.04, by + s * 0.46), (bx + s * 0.18, by + s * 0.16), (bx + s * 0.07, by + s * 0.16),
                (bx + s * 0.16, by)]
        draw.polygon(bolt, fill=YELLOW, outline=BLACK, width=line)


def _rain(draw, x, y, w, h, line, count, short=False):
    step = w / max(1, count - 1)
    for i in range(count):
        x1 = x + i * step
        length = h * (0.6 if short else 1)
        draw.line([x1 + length * 0.35, y, x1, y + length], fill=BLUE, width=line + 1)


def _flake(draw, cx, cy, r, line):
    for i in range(3):
        a = i * math.pi / 3
        dx, dy = math.cos(a) * r, math.sin(a) * r
        draw.line([cx - dx, cy - dy, cx + dx, cy + dy], fill=BLUE, width=line)


def degrees(value):
    return "–" if value is None else f"{round(value)}°"
