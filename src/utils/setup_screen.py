"""Images drawn by the frame itself (InkyPi fork): welcome screen and test pattern.

The welcome screen replaces upstream's "visit http://host.local" image: it
shows QR codes to open the app on the home Wi-Fi and, when Tailscale is set up,
to log the frame in or to open its HTTPS address from anywhere.

Only pure black, white and the panel's primaries are used so that every pixel
maps exactly to a pigment (no dithering noise around the QR codes).
"""

import time

from PIL import Image, ImageDraw

from display.eink_palette import panel_for
from utils.app_utils import get_font

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
BLUE = (0, 0, 255)
RED = (255, 0, 0)


def frame_size(device_config):
    """Size of the picture as seen on the frame (orientation applied)."""
    width, height = device_config.get_resolution()
    if device_config.get_config("orientation") == "vertical":
        width, height = height, width
    return width, height


def draw_qr(draw, data, box, color=BLACK):
    """Draw a QR code for `data` centred in box (x, y, size), with a quiet zone; returns its size."""
    import segno   # imported here: a missing package must not stop the whole app

    x, y, size = box
    qr = segno.make(data, error="m", micro=False)
    modules = len(qr.matrix)
    border = 2
    scale = max(1, size // (modules + 2 * border))
    full = scale * (modules + 2 * border)
    left = x + (size - full) // 2 + border * scale
    top = y + (size - full) // 2 + border * scale
    draw.rectangle([left - border * scale, top - border * scale,
                    left + (modules + border) * scale - 1, top + (modules + border) * scale - 1], fill=WHITE)
    for row, line in enumerate(qr.matrix):
        for col, dark in enumerate(line):
            if dark:
                draw.rectangle([left + col * scale, top + row * scale,
                                left + (col + 1) * scale - 1, top + (row + 1) * scale - 1], fill=color)
    return full


def _wrap(draw, text, font, max_width):
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _text_block(draw, xy, text, font, max_width, fill=BLACK, spacing=1.25, anchor_center=False):
    x, y = xy
    size = font.size
    for line in _wrap(draw, text, font, max_width):
        if anchor_center:
            draw.text((x, y), line, font=font, fill=fill, anchor="ma")
        else:
            draw.text((x, y), line, font=font, fill=fill)
        y += size * spacing
    return y


def _remote_card(remote):
    """(title, text, qr data, colour) for the Tailscale card, or None."""
    state = (remote or {}).get("state")
    if state == "running" and remote.get("url") and remote.get("https", True):
        return ("Partout, en HTTPS", "Scanne, puis « Ajouter à l'écran d'accueil » pour installer l'app.",
                remote["url"], BLUE)
    if state == "running" and remote.get("enable_url"):
        return ("Activer le HTTPS", "Une seule fois : autorise les certificats HTTPS de ton réseau Tailscale.",
                remote["enable_url"], RED)
    if state == "needs_login" and remote.get("auth_url"):
        return ("Accès à distance", "Scanne pour relier le cadre à ton compte Tailscale (gratuit).",
                remote["auth_url"], RED)
    return None


def welcome_image(size, name, local, remote=None, version=None):
    """Welcome screen.

    local:  {"hostname", "ip", "wifi", "url", "ip_url"}  (see remote_access.local_info)
    remote: tailscale_info() plus optional "enable_url", or None
    """
    width, height = size
    portrait = height > width
    image = Image.new("RGB", size, WHITE)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"   # no anti-aliasing: grey edges would be dithered into coloured dots
    unit = min(width, height) / 480

    title_font = get_font("Jost", int(46 * unit), "bold")
    head_font = get_font("Jost", int(24 * unit), "bold")
    text_font = get_font("Jost", int(17 * unit))
    small_font = get_font("Jost", int(14 * unit))
    margin = int(24 * unit)

    # header
    draw.text((margin, margin * 0.6), name or "InkyPi", font=title_font, fill=BLACK)
    wifi = f"Wi-Fi « {local['wifi']} »" if local.get("wifi") else "Réseau local"
    subtitle = f"{wifi}  ·  {local['hostname']}.local" + (f"  ·  {local['ip']}" if local.get("ip") else "")
    header_bottom = margin * 0.6 + title_font.size * 1.15
    draw.text((margin, header_bottom), subtitle, font=text_font, fill=BLACK)
    header_bottom += text_font.size * 1.6
    draw.line([(margin, header_bottom), (width - margin, header_bottom)], fill=BLACK, width=max(1, int(2 * unit)))

    cards = []
    # an IP address works on every phone; .local names are not resolved by all Android versions
    home_url = local.get("ip_url") or local["url"]
    if local.get("ip") or local.get("hostname"):
        cards.append(("À la maison", "Même Wi-Fi que le cadre : scanne pour ouvrir l'app.",
                      home_url, BLACK))
    remote_card = _remote_card(remote)
    if remote_card:
        cards.append(remote_card)

    footer_h = small_font.size * (3.4 if portrait else 2)
    area_top = header_bottom + margin * 0.8
    area_bottom = height - footer_h - margin * 0.4
    count = max(1, len(cards))
    if portrait:
        slot_w, slot_h = width - 2 * margin, (area_bottom - area_top) / count
    else:
        slot_w, slot_h = (width - 2 * margin) / count, area_bottom - area_top

    for i, (title, text, data, color) in enumerate(cards):
        sx = margin + (0 if portrait else i * slot_w)
        sy = area_top + (i * slot_h if portrait else 0)
        number = f"{i + 1}" if len(cards) > 1 else None
        text_room = head_font.size * 1.4 + text_font.size * 1.25 * 3
        qr_size = int(min(slot_w - margin, slot_h - text_room))
        cx = sx + slot_w / 2
        y = sy
        title_text = f"{number}. {title}" if number else title
        draw.text((cx, y), title_text, font=head_font, fill=color if color != BLACK else BLACK, anchor="ma")
        y += head_font.size * 1.4
        y = _text_block(draw, (cx, y), text, text_font, slot_w - margin, anchor_center=True)
        draw_qr(draw, data, (int(cx - qr_size / 2), int(y + 4 * unit), qr_size), BLACK)

    footer = "Cet écran se réaffiche depuis l'app, onglet Réglages."
    if version:
        footer += f"  ·  version {version}"
    lines = _wrap(draw, footer, small_font, width - 2 * margin)
    y = height - margin * 0.5 - small_font.size * 1.2 * len(lines)
    for line in lines:
        draw.text((width / 2, y), line, font=small_font, fill=BLACK, anchor="ma")
        y += small_font.size * 1.2
    return image


def test_pattern(size, display_type):
    """Bars of the panel's colours, labelled, plus grey / skin / hue gradients.

    If a bar does not show the colour written under it, the configured driver
    does not match the panel (e.g. a 7.3" (E) driven as a 7.3" (F)).
    """
    width, height = size
    image = Image.new("RGB", size, WHITE)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    unit = min(width, height) / 480
    panel = panel_for(display_type)
    names = panel["names"] if panel else ["noir", "blanc"]
    colors = panel["device"] if panel else [BLACK, WHITE]

    label_font = get_font("Jost", int(19 * unit), "bold")
    small_font = get_font("Jost", int(15 * unit))
    bars_bottom = int(height * 0.5)
    bar_w = width / len(colors)
    for i, (name, rgb) in enumerate(zip(names, colors)):
        x0, x1 = int(i * bar_w), int((i + 1) * bar_w) - 1
        draw.rectangle([x0, 0, x1, bars_bottom], fill=rgb)
        draw.text(((x0 + x1) / 2, bars_bottom + 8 * unit), f"{i + 1}. {name.upper()}",
                  font=label_font, fill=BLACK, anchor="ma")
    draw.rectangle([0, 0, width - 1, bars_bottom], outline=BLACK, width=2)

    top = bars_bottom + label_font.size * 1.8
    band = (height - top - small_font.size * 3.2) / 3
    for x in range(width):
        t = x / (width - 1)
        v = int(255 * t)
        hue = Image.new("HSV", (1, 1), (int(255 * t), 255, 255)).convert("RGB").getpixel((0, 0))
        for k, rgb in enumerate([(v, v, v), (v, int(v * 0.62), int(v * 0.48)), hue]):
            y0 = top + k * band
            draw.line([(x, y0), (x, y0 + band - 4 * unit)], fill=rgb)

    label = panel_for(display_type)["label"] if panel else (display_type or "écran inconnu")
    lines = [f"Mire de test · driver {display_type} · {label} · {time.strftime('%d.%m.%Y %H:%M')}",
             "Chaque barre doit avoir la couleur écrite dessous. Sinon : mauvais driver pour cet écran."]
    y = height - small_font.size * 2.6
    for line in lines:
        draw.text((width / 2, y), line, font=small_font, fill=BLACK, anchor="ma")
        y += small_font.size * 1.25
    return image
