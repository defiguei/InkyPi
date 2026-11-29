"""Clock: big time (or a clock face) with the date."""

import math

from widgets import Widget
from widgets.draw import BLACK, COLORS, WHITE, canvas, fit_font, font, long_date, scale

ACCENTS = [["red", "Rouge"], ["blue", "Bleu"], ["green", "Vert"], ["black", "Noir"]]


class ClockWidget(Widget):
    id = "clock"
    name = "Horloge"
    description = "L'heure en grand et la date. L'écran e-ink se met à jour toutes les quelques minutes, pas chaque seconde."
    fields = [
        {"key": "face", "label": "Cadran", "options": [["digital", "Chiffres"], ["analog", "Aiguilles"]], "default": "digital"},
        {"key": "accent", "label": "Couleur", "options": ACCENTS, "default": "red"},
    ]
    refresh_choices = [[5, "5 min"], [10, "10 min"], [15, "15 min"], [30, "30 min"]]
    default_refresh = 10

    def render(self, ctx):
        image, draw = canvas(ctx.size)
        w, h = ctx.size
        u = scale(ctx.size)
        accent = COLORS[ctx.settings["accent"]]
        now = ctx.now
        date_text = long_date(now.date(), with_year=True).capitalize()
        week = f"Semaine {now.isocalendar()[1]}"

        if ctx.settings["face"] == "digital":
            time_text = now.strftime("%H:%M")
            big = fit_font(draw, time_text, w * 0.86, int(h * (0.42 if w > h else 0.24)), "Medium")
            box = draw.textbbox((0, 0), time_text, font=big, anchor="ls")
            text_h = box[3] - box[1]
            date_f = fit_font(draw, date_text, w * 0.86, int(44 * u), "Regular")
            block = text_h + 30 * u + date_f.size * 1.2 + 26 * u * 1.2
            top = (h - block) / 2
            draw.text((w / 2, top + text_h), time_text, font=big, fill=BLACK, anchor="ms")
            y = top + text_h + 30 * u
            draw.line([w * 0.3, y, w * 0.7, y], fill=accent, width=max(3, int(5 * u)))
            y += 18 * u
            draw.text((w / 2, y), date_text, font=date_f, fill=BLACK, anchor="ma")
            y += date_f.size * 1.3
            draw.text((w / 2, y), week, font=font(26 * u, "Regular"), fill=accent, anchor="ma")
            return image

        # analog face, with the date beside (landscape) or below (portrait)
        if w > h:
            r = h * 0.40
            cx, cy = w * 0.32, h / 2
            tx, ty, tw = w * 0.62, h / 2, w * 0.34
        else:
            r = w * 0.40
            cx, cy = w / 2, h * 0.36
            tx, ty, tw = w / 2, h * 0.78, w * 0.86
        self._face(draw, cx, cy, r, now, accent, u)
        day_f = fit_font(draw, long_date(now.date()).capitalize(), tw, int(48 * u), "Medium")
        anchor = "lm" if w > h else "mm"
        draw.text((tx if w > h else tx, ty - 30 * u), long_date(now.date()).capitalize(), font=day_f, fill=BLACK, anchor=anchor)
        draw.text((tx, ty + 26 * u), f"{now.year} · {week.lower()}", font=font(28 * u), fill=accent, anchor=anchor)
        return image

    @staticmethod
    def _face(draw, cx, cy, r, now, accent, u):
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=WHITE, outline=BLACK, width=max(3, int(6 * u)))
        for i in range(60):
            a = math.radians(i * 6 - 90)
            outer = r * 0.92
            inner = r * (0.78 if i % 5 == 0 else 0.87)
            width = max(2, int((6 if i % 5 == 0 else 2) * u))
            draw.line([cx + math.cos(a) * inner, cy + math.sin(a) * inner,
                       cx + math.cos(a) * outer, cy + math.sin(a) * outer], fill=BLACK, width=width)
        minutes = now.minute + now.second / 60
        hours = (now.hour % 12) + minutes / 60
        for angle, length, width, color in ((hours * 30, 0.5, 12, BLACK), (minutes * 6, 0.76, 7, BLACK)):
            a = math.radians(angle - 90)
            draw.line([cx, cy, cx + math.cos(a) * r * length, cy + math.sin(a) * r * length],
                      fill=color, width=max(3, int(width * u)))
        c = max(6, 12 * u)
        draw.ellipse([cx - c, cy - c, cx + c, cy + c], fill=accent, outline=BLACK, width=2)
