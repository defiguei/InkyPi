"""Calendar (iCal links): agenda of the next days, or the month grid."""

import calendar as pycal
from datetime import datetime, timedelta

import pytz

from widgets import Widget
from widgets.draw import (BLACK, COLORS, RED, WHITE, canvas, ellipsize, font, long_date, relative_day,
                          scale, DAYS_SHORT, MONTHS)
from widgets.sources import events


def event_color(event):
    return COLORS.get(event["color"], COLORS["blue"])


def fetch(ctx, days):
    tz = ctx.now.tzinfo or pytz.utc
    start = ctx.now.replace(hour=0, minute=0, second=0, microsecond=0)
    return events(ctx.calendars, start, start + timedelta(days=days), tz)


def event_time(event):
    if event["all_day"]:
        return "Journée"
    return event["start"].strftime("%H:%M")


def draw_agenda(draw, items, box, today, u, max_days=None, title_size=26, line_size=26, dated=True):
    """Events grouped by day in box (x, y, w, h); returns the y reached."""
    x, y, w, h = box
    bottom = y + h
    day_f, time_f, title_f = font(title_size * u, "SemiBold"), font(line_size * u, "Medium"), font(line_size * u)
    time_w = draw.textlength("Journée", font=time_f) + 18 * u
    current_day, days_shown = None, 0
    for event in items:
        day = max(event["start"].date(), today) if event["all_day"] else event["start"].date()
        if day != current_day:
            if max_days and days_shown >= max_days:
                break
            if y + day_f.size * 1.4 + time_f.size * 1.3 > bottom:
                break
            if current_day is not None:
                y += 8 * u
            current_day = day
            days_shown += 1
            label = relative_day(day, today)
            if dated and (day == today or day == today + timedelta(days=1)):
                longer = f"{label} · {long_date(day)}"
                if draw.textlength(longer, font=day_f) <= w:
                    label = longer
            draw.text((x, y), ellipsize(draw, label, day_f, w), font=day_f, fill=RED if day == today else BLACK)
            y += day_f.size * 1.35
        if y + time_f.size * 1.3 > bottom:
            break
        sq = time_f.size * 0.5
        draw.rectangle([x, y + time_f.size * 0.3, x + sq, y + time_f.size * 0.3 + sq], fill=event_color(event))
        draw.text((x + sq + 8 * u, y), event_time(event), font=time_f, fill=BLACK)
        draw.text((x + sq + 8 * u + time_w, y), ellipsize(draw, event["title"], title_f, w - sq - time_w - 8 * u),
                  font=title_f, fill=BLACK)
        y += time_f.size * 1.32
    return y


class CalendarWidget(Widget):
    id = "calendar"
    name = "Calendrier"
    description = "Tes rendez-vous depuis un ou plusieurs calendriers (Google, iCloud, Outlook…) par lien iCal."
    needs = ("calendars",)
    fields = [
        {"key": "view", "label": "Affichage", "options": [["agenda", "Liste des rendez-vous"], ["month", "Mois"]],
         "default": "agenda"},
        {"key": "days", "label": "Période", "options": [[7, "7 jours"], [14, "14 jours"], [31, "1 mois"]], "default": 14},
    ]
    default_refresh = 60

    def render(self, ctx):
        if not ctx.calendars:
            from widgets.sources import SourceError
            raise SourceError("Ajoute un lien de calendrier dans les réglages des widgets.")
        image, draw = canvas(ctx.size)
        w, h = ctx.size
        u = scale(ctx.size)
        pad = 26 * u
        today = ctx.now.date()

        if ctx.settings["view"] == "month":
            items, errors = fetch(ctx, 45)
            self._month(draw, items, today, (w, h), u, pad)
        else:
            items, errors = fetch(ctx, ctx.settings["days"])
            title_f = font(40 * u, "SemiBold")
            draw.text((pad, pad), "Agenda", font=title_f, fill=BLACK)
            draw.text((w - pad, pad + 12 * u), f"{ctx.now:%H:%M}", font=font(22 * u), fill=BLACK, anchor="ra")
            top = pad + title_f.size * 1.4
            upcoming = [e for e in items if e["end"] > ctx.now.replace(tzinfo=None) or e["all_day"]]
            if upcoming:
                draw_agenda(draw, upcoming, (pad, top, w - 2 * pad, h - top - pad), today, u)
            else:
                draw.text((w / 2, h / 2), f"Rien de prévu ces {ctx.settings['days']} prochains jours",
                          font=font(30 * u), fill=BLACK, anchor="mm")
        if errors:
            draw.text((pad, h - pad / 2), ellipsize(draw, errors[0], font(18 * u), w - 2 * pad), font=font(18 * u),
                      fill=RED, anchor="ld")
        return image

    @staticmethod
    def _month(draw, items, today, size, u, pad):
        w, h = size
        title_f = font(40 * u, "SemiBold")
        draw.text((pad, pad), f"{MONTHS[today.month - 1].capitalize()} {today.year}", font=title_f, fill=BLACK)
        weeks = pycal.Calendar(firstweekday=0).monthdatescalendar(today.year, today.month)
        top = pad + title_f.size * 1.5
        head_f = font(20 * u, "Medium")
        cw = (w - 2 * pad) / 7
        for i, name in enumerate(DAYS_SHORT):
            draw.text((pad + cw * i + cw / 2, top), name.capitalize(), font=head_f, fill=RED if i >= 5 else BLACK, anchor="ma")
        top += head_f.size * 1.5
        rh = (h - top - pad) / len(weeks)
        by_day = {}
        for e in items:
            day = e["start"].date()
            last = (e["end"] - timedelta(seconds=1)).date() if e["all_day"] else day
            while day <= last:
                by_day.setdefault(day, []).append(e)
                day += timedelta(days=1)
        num_f, ev_f = font(22 * u, "Medium"), font(15 * u)
        for r, week in enumerate(weeks):
            for c, day in enumerate(week):
                x, y = pad + cw * c, top + rh * r
                draw.rectangle([x, y, x + cw, y + rh], outline=BLACK, width=1)
                if day.month != today.month:
                    continue
                if day == today:
                    rr = num_f.size * 0.75
                    draw.ellipse([x + 6 * u, y + 4 * u, x + 6 * u + 2 * rr, y + 4 * u + 2 * rr], fill=RED)
                    draw.text((x + 6 * u + rr, y + 4 * u + rr), str(day.day), font=num_f, fill=WHITE, anchor="mm")
                else:
                    draw.text((x + 8 * u, y + 5 * u), str(day.day), font=num_f, fill=BLACK)
                ey = y + num_f.size * 1.6
                for e in by_day.get(day, []):
                    if ey + ev_f.size * 1.2 > y + rh:
                        break
                    draw.rectangle([x + 4 * u, ey + 2, x + cw - 4 * u, ey + ev_f.size * 1.15], fill=event_color(e))
                    color = BLACK if e["color"] in ("yellow", "green") else WHITE
                    draw.text((x + 7 * u, ey + 1), ellipsize(draw, e["title"], ev_f, cw - 14 * u), font=ev_f, fill=color)
                    ey += ev_f.size * 1.3
