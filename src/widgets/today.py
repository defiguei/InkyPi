"""Today: the date, the weather and the next appointments on one screen."""

import logging
from datetime import timedelta

from widgets import Widget
from widgets.calendar import draw_agenda, fetch
from widgets.draw import (BLACK, BLUE, RED, canvas, degrees, ellipsize, fit_font, font, scale,
                          weather_icon, weather_text, DAYS, MONTHS)
from widgets.sources import SourceError, weather, weather_summary

logger = logging.getLogger(__name__)


class TodayWidget(Widget):
    id = "today"
    name = "Tableau du jour"
    description = "La date, la météo et les prochains rendez-vous sur un seul écran."
    needs = ("location", "calendars")
    fields = []
    default_refresh = 30

    def render(self, ctx):
        image, draw = canvas(ctx.size)
        w, h = ctx.size
        u = scale(ctx.size)
        pad = 26 * u
        today = ctx.now.date()
        portrait = h > w

        weather_data, events_list, notes = None, [], []
        if ctx.location:
            try:
                weather_data = weather_summary(weather(ctx.location["lat"], ctx.location["lon"]), ctx.now)
            except SourceError as e:
                notes.append(str(e))
        if ctx.calendars:
            events_list, errors = fetch(ctx, 7)
            notes.extend(errors)
            now_naive = ctx.now.replace(tzinfo=None)
            events_list = [e for e in events_list if e["end"] > now_naive or e["all_day"]]
        if not weather_data and not ctx.calendars:
            raise SourceError(notes[0] if notes else "Choisis un lieu ou ajoute un calendrier dans les réglages des widgets.")

        # date block
        left_w = w * 0.40 if not portrait else w - 2 * pad
        day_name = DAYS[today.weekday()].capitalize()
        draw.text((pad, pad), day_name, font=font(44 * u, "SemiBold"), fill=BLACK)
        num_f = font((150 if not portrait else 130) * u, "Medium")
        draw.text((pad - 6 * u, pad + 50 * u), str(today.day), font=num_f, fill=RED)
        num_w = draw.textlength(str(today.day), font=num_f)
        month_f = font(36 * u, "Medium")
        mx = pad + num_w + 12 * u
        draw.text((mx, pad + 92 * u), MONTHS[today.month - 1], font=fit_font(draw, MONTHS[today.month - 1], left_w - num_w - 12 * u, month_f.size, "Medium"), fill=BLACK)
        draw.text((mx, pad + 136 * u), str(today.year), font=font(30 * u), fill=BLACK)
        y = pad + 50 * u + num_f.size * 1.15

        # weather block
        if weather_data:
            draw.line([pad, y, pad + left_w, y], fill=BLACK, width=max(2, int(2 * u)))
            y += 16 * u
            icon_s = 110 * u
            weather_icon(image, draw, weather_data["code"], (pad, y, icon_s), weather_data["is_day"])
            tx = pad + icon_s + 14 * u
            draw.text((tx, y + 2 * u), degrees(weather_data["temp"]), font=font(66 * u, "Medium"), fill=BLACK)
            if weather_data["days"]:
                d = weather_data["days"][0]
                draw.text((tx, y + 78 * u), degrees(d["max"]), font=font(28 * u, "Medium"), fill=RED)
                draw.text((tx + draw.textlength(degrees(d["max"]) + "  ", font=font(28 * u, "Medium")), y + 78 * u),
                          degrees(d["min"]), font=font(28 * u, "Medium"), fill=BLUE)
            y += icon_s + 6 * u
            desc = weather_text(weather_data["code"])
            if weather_data["days"] and weather_data["days"][0].get("rain") is not None:
                desc = f"{desc} · pluie {weather_data['days'][0]['rain']} %"
            draw.text((pad, y), ellipsize(draw, desc, font(24 * u), left_w), font=font(24 * u), fill=BLACK)
            y += 34 * u
            place = (ctx.location or {}).get("name")
            if place:
                draw.text((pad, y), ellipsize(draw, place, font(20 * u), left_w), font=font(20 * u), fill=BLACK)
                y += 30 * u

        # appointments (or the next hours when no calendar is set)
        if portrait:
            box = (pad, y + 14 * u, w - 2 * pad, h - y - 14 * u - pad)
            draw.line([pad, y + 4 * u, w - pad, y + 4 * u], fill=BLACK, width=max(2, int(2 * u)))
        else:
            x = pad + left_w + 30 * u
            draw.line([x - 16 * u, pad, x - 16 * u, h - pad], fill=BLACK, width=max(2, int(2 * u)))
            box = (x, pad, w - x - pad, h - 2 * pad)
        if ctx.calendars:
            if events_list:
                draw_agenda(draw, events_list, box, today, u, max_days=4, title_size=28, line_size=25, dated=False)
            else:
                draw.text((box[0], box[1]), "Rien de prévu cette semaine", font=font(30 * u), fill=BLACK)
        elif weather_data:
            self._hours(image, draw, weather_data, box, u)
        if notes:
            draw.text((pad, h - 8 * u), ellipsize(draw, notes[0], font(16 * u), w - 2 * pad), font=font(16 * u),
                      fill=RED, anchor="ld")
        return image

    @staticmethod
    def _hours(image, draw, data, box, u):
        x, y, w, h = box
        draw.text((x, y), "Prochaines heures", font=font(28 * u, "SemiBold"), fill=BLACK)
        y += 46 * u
        row_h = 62 * u
        for slot in data["hours"][::2]:
            if y + row_h > box[1] + h:
                break
            weather_icon(image, draw, slot["code"], (x, y, row_h * 0.9), slot["is_day"])
            draw.text((x + row_h, y + row_h * 0.22), f"{slot['time']:%H} h", font=font(26 * u, "Medium"), fill=BLACK)
            draw.text((x + row_h + 90 * u, y + row_h * 0.22), degrees(slot["temp"]), font=font(26 * u, "Medium"), fill=BLACK)
            if slot["rain"] is not None and slot["rain"] >= 20:
                draw.text((x + row_h + 170 * u, y + row_h * 0.22), f"pluie {slot['rain']} %", font=font(24 * u), fill=BLUE)
            y += row_h
