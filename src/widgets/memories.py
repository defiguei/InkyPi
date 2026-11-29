"""Memories: a photo taken on this day in a previous year."""

import random
from datetime import date, datetime, timedelta

from frame.render import fit_photo, open_photo
from widgets import NothingToShow, Widget
from widgets.draw import BLACK, RED, WHITE, ellipsize, font, long_date, scale

from PIL import ImageDraw


def _taken(photo):
    try:
        return datetime.fromisoformat(photo["taken"]).date() if photo.get("taken") else None
    except ValueError:
        return None


def candidates(photos, today, window_days):
    """Photos taken in earlier years within `window_days` of today's day and month."""
    found = []
    for photo in photos:
        taken = _taken(photo)
        if not taken or taken.year >= today.year or photo.get("taken_approx"):
            continue
        try:
            anniversary = taken.replace(year=today.year)
        except ValueError:                  # 29 February
            anniversary = date(today.year, 2, 28)
        if abs((anniversary - today).days) <= window_days:
            found.append(photo)
    return found


def years_ago(taken, today):
    years = today.year - taken.year
    return "Il y a 1 an" if years == 1 else f"Il y a {years} ans"


class MemoriesWidget(Widget):
    id = "memories"
    name = "Souvenirs"
    description = "Une photo prise ce jour-là les années précédentes, avec « il y a 3 ans · Lausanne »."
    needs = ("photos",)
    fields = [
        {"key": "window", "label": "Photos du", "options": [[0, "Même jour"], [3, "Même jour ± 3 jours"], [7, "Même semaine"]],
         "default": 3},
        {"key": "caption", "label": "Légende", "options": [["on", "Afficher"], ["off", "Masquer"]], "default": "on"},
    ]
    default_refresh = 180

    def pick(self, ctx):
        today = ctx.now.date()
        photos = candidates(ctx.library.photos(), today, ctx.settings["window"])
        if not photos:
            raise NothingToShow(f"Aucune photo prise autour du {long_date(today)} les années précédentes.")
        # favour exact anniversaries
        exact = [p for p in photos if _taken(p).month == today.month and _taken(p).day == today.day]
        return random.choice(exact or photos)

    def render(self, ctx):
        photo = self.pick(ctx)
        w, h = ctx.size
        u = scale(ctx.size)
        caption = ctx.settings["caption"] == "on"
        band = int(86 * u) if caption else 0
        with open_photo(ctx.library.photo_path(photo["id"]), (w, h - band)) as img:
            picture = fit_photo(img, (w, h - band), "cover")
        if not caption:
            return picture
        from PIL import Image
        image = Image.new("RGB", (w, h), WHITE)
        image.paste(picture, (0, 0))
        draw = ImageDraw.Draw(image)
        draw.fontmode = "1"
        taken = _taken(photo)
        today = ctx.now.date()
        pad = 22 * u
        y = h - band + band / 2
        title = years_ago(taken, today)
        title_f = font(38 * u, "SemiBold")
        draw.text((pad, y), title, font=title_f, fill=RED, anchor="lm")
        x = pad + draw.textlength(title, font=title_f) + 18 * u
        place = (photo.get("place") or {}).get("name")
        detail = long_date(taken, with_year=True) + (f" · {place}" if place else "")
        detail_f = font(26 * u)
        draw.text((x, y), ellipsize(draw, detail, detail_f, w - x - pad), font=detail_f, fill=BLACK, anchor="lm")
        return image
