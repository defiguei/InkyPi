"""Weather (Open-Meteo): now, today and the next days or hours."""

from widgets import Widget
from widgets.draw import (BLACK, BLUE, RED, canvas, degrees, ellipsize, fit_font, font, long_date,
                          scale, weather_icon, weather_text, DAYS_SHORT)
from widgets.sources import weather, weather_summary


class WeatherWidget(Widget):
    id = "weather"
    name = "Météo"
    description = "Le temps qu'il fait et les prévisions (Open-Meteo, gratuit, sans compte)."
    needs = ("location",)
    fields = [
        {"key": "detail", "label": "En bas", "options": [["days", "Les 5 prochains jours"], ["hours", "Les prochaines heures"]],
         "default": "days"},
    ]
    default_refresh = 60

    def render(self, ctx):
        loc = ctx.location or {}
        data = weather_summary(weather(loc.get("lat"), loc.get("lon")), ctx.now)
        image, draw = canvas(ctx.size)
        w, h = ctx.size
        u = scale(ctx.size)
        pad = 24 * u
        portrait = h > w

        # header: place and update time
        head_f = font(26 * u, "Medium")
        draw.text((pad, pad), ellipsize(draw, loc.get("name") or "", head_f, w * 0.6), font=head_f, fill=BLACK)
        draw.text((w - pad, pad), f"{long_date(ctx.now.date()).capitalize()} · {ctx.now:%H:%M}",
                  font=font(20 * u), fill=BLACK, anchor="ra")

        today = data["days"][0] if data["days"] else {}
        top = pad + 44 * u
        bottom_h = h * (0.33 if not portrait else 0.26)
        main_h = h - top - bottom_h - pad / 2
        facts = self._facts(data, today)
        fact_f = font(25 * u)

        # now: icon + temperature + description, facts beside (landscape) or below (portrait)
        if portrait:
            icon_s = min(main_h * 0.42, w * 0.42)
            weather_icon(image, draw, data["code"], (w / 2 - icon_s / 2, top, icon_s), data["is_day"])
            ty = top + icon_s + 4 * u
            temp_f = font(100 * u, "Medium")
            draw.text((w / 2, ty), degrees(data["temp"]), font=temp_f, fill=BLACK, anchor="mt")
            ty += temp_f.size * 1.05
            desc_f = fit_font(draw, weather_text(data["code"]), w - 2 * pad, int(34 * u), "Regular")
            draw.text((w / 2, ty), weather_text(data["code"]), font=desc_f, fill=BLACK, anchor="mt")
            ty += desc_f.size * 1.6
            for parts in facts:
                if ty + fact_f.size > top + main_h:
                    break
                self._parts(draw, parts, (w / 2, ty), fact_f, centered=True)
                ty += fact_f.size * 1.4
        else:
            icon_s = min(main_h * 0.95, w * 0.26)
            weather_icon(image, draw, data["code"], (pad, top + (main_h - icon_s) / 2, icon_s), data["is_day"])
            x = pad + icon_s + 18 * u
            temp_f = font(min(main_h * 0.5, 100 * u), "Medium")
            ty = top + main_h * 0.12
            draw.text((x, ty), degrees(data["temp"]), font=temp_f, fill=BLACK)
            fx = w * 0.62
            desc_f = fit_font(draw, weather_text(data["code"]), fx - x - 10 * u, int(32 * u), "Regular")
            draw.text((x, ty + temp_f.size * 1.15), weather_text(data["code"]), font=desc_f, fill=BLACK)
            fy = top + (main_h - len(facts) * fact_f.size * 1.4) / 2
            for parts in facts:
                self._parts(draw, parts, (fx, fy), fit_font(draw, "".join(t for t, _ in parts), w - fx - pad, fact_f.size))
                fy += fact_f.size * 1.4

        # bottom: next days or hours
        by = h - bottom_h - pad / 2
        draw.line([pad, by, w - pad, by], fill=BLACK, width=max(2, int(2 * u)))
        if ctx.settings["detail"] == "hours":
            slots = [hr for hr in data["hours"][::3]][: (4 if portrait else 6)]
            cells = [(f"{s['time']:%H} h", s["code"], s["is_day"], degrees(s["temp"]), None, s["rain"]) for s in slots]
        else:
            days = data["days"][1:(5 if portrait else 6)]
            cells = [(DAYS_SHORT[d["date"].weekday()].capitalize(), d["code"], True, degrees(d["max"]), degrees(d["min"]), d["rain"])
                     for d in days]
        self._row(image, draw, cells, (pad, by + 10 * u, w - 2 * pad, bottom_h - 10 * u), u)
        return image

    @staticmethod
    def _facts(data, today):
        """Lines of (text, colour) parts."""
        lines = []
        if today:
            lines.append([("Max ", BLACK), (degrees(today.get("max")), RED), ("   Min ", BLACK), (degrees(today.get("min")), BLUE)])
        if data.get("feels") is not None:
            lines.append([(f"Ressenti {degrees(data['feels'])}", BLACK)])
        if data.get("wind") is not None:
            lines.append([(f"Vent {round(data['wind'])} km/h", BLACK)])
        if today.get("rain") is not None:
            lines.append([("Pluie ", BLACK), (f"{today['rain']} %", BLUE if today["rain"] >= 30 else BLACK)])
        if today.get("sunrise") and today.get("sunset"):
            lines.append([(f"Soleil {today['sunrise']:%H:%M} – {today['sunset']:%H:%M}", BLACK)])
        return lines

    @staticmethod
    def _parts(draw, parts, xy, f, centered=False):
        x, y = xy
        if centered:
            x -= sum(draw.textlength(t, font=f) for t, _ in parts) / 2
        for text, color in parts:
            draw.text((x, y), text, font=f, fill=color)
            x += draw.textlength(text, font=f)

    @staticmethod
    def _row(image, draw, cells, box, u):
        x, y, width, height = box
        if not cells:
            return
        cw = width / len(cells)
        label_f, temp_f, small_f = font(24 * u, "Medium"), font(26 * u, "Medium"), font(20 * u)
        icon_s = min(cw * 0.62, height * 0.46)
        for i, (label, code, is_day, high, low, rain) in enumerate(cells):
            cx = x + cw * i + cw / 2
            draw.text((cx, y), label, font=label_f, fill=BLACK, anchor="ma")
            weather_icon(image, draw, code, (cx - icon_s / 2, y + label_f.size * 1.15, icon_s), is_day)
            ty = y + label_f.size * 1.15 + icon_s + 2 * u
            if low is None:
                draw.text((cx, ty), high, font=temp_f, fill=BLACK, anchor="ma")
            else:
                gap = 8 * u
                draw.text((cx - gap / 2, ty), high, font=temp_f, fill=RED, anchor="ra")
                draw.text((cx + gap / 2, ty), low, font=temp_f, fill=BLUE, anchor="la")
            if rain is not None and rain >= 20 and ty + temp_f.size * 2.2 < y + height + 10 * u:
                draw.text((cx, ty + temp_f.size * 1.2), f"{rain} %", font=small_f, fill=BLUE, anchor="ma")
