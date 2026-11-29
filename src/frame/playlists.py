"""Playlists: photos, folders and widgets shown in turn.

A playlist has three simple settings:
- frequency: how often the image changes (minutes);
- period: the days of the week and the hours when it runs;
- duration: from / until which date it is active (or always).

When several playlists are active at the same time, the most specific one
wins (dated > hours or days restricted > always), then the most recent.
"""

import uuid
from datetime import date, datetime, time, timedelta

FREQUENCIES = [5, 15, 30, 60, 120, 180, 360, 720, 1440]
ORDERS = ("shuffle", "oldest", "newest")
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]
MAX_NAME = 60


class PlaylistError(ValueError):
    pass


def _time(value, label):
    if value in (None, ""):
        return None
    try:
        return time.fromisoformat(str(value)).strftime("%H:%M")
    except ValueError:
        raise PlaylistError(f"Heure de {label} invalide.")


def _date(value, label):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise PlaylistError(f"Date de {label} invalide.")


def _ids(value, known=None):
    if value is None:
        return []
    if not isinstance(value, list):
        raise PlaylistError("Contenu invalide.")
    seen, result = set(), []
    for item in value:
        item = str(item)
        if item not in seen and (known is None or item in known):
            seen.add(item)
            result.append(item)
    return result


def validate(data, existing=None, known_widgets=None):
    """Clean playlist from request data (merged onto `existing` when editing)."""
    p = dict(existing or {})
    if "name" in data or not existing:
        name = " ".join(str(data.get("name") or "").split())[:MAX_NAME]
        if not name:
            raise PlaylistError("Donne un nom à la playlist.")
        p["name"] = name
    for key in ("photos", "folders"):
        if key in data or not existing:
            p[key] = _ids(data.get(key))
    if "widgets" in data or not existing:
        p["widgets"] = _ids(data.get("widgets"), known_widgets)
    if "frequency" in data or not existing:
        try:
            frequency = int(data.get("frequency", 60))
        except (TypeError, ValueError):
            raise PlaylistError("Fréquence invalide.")
        if frequency not in FREQUENCIES:
            raise PlaylistError("Fréquence invalide.")
        p["frequency"] = frequency
    if "order" in data or not existing:
        order = data.get("order", "shuffle")
        if order not in ORDERS:
            raise PlaylistError("Ordre invalide.")
        p["order"] = order
    if "days" in data or not existing:
        days = data.get("days", ALL_DAYS)
        if not isinstance(days, list) or not days or any(d not in ALL_DAYS for d in days):
            raise PlaylistError("Choisis au moins un jour.")
        p["days"] = sorted(set(days))
    for key, label in (("start", "début"), ("end", "fin")):
        if key in data or not existing:
            p[key] = _time(data.get(key), label)
    if bool(p.get("start")) != bool(p.get("end")):
        raise PlaylistError("Indique l'heure de début et l'heure de fin, ou aucune des deux.")
    if p.get("start") and p["start"] == p["end"]:
        p["start"] = p["end"] = None   # same hours = all day
    for key, label in (("date_from", "début"), ("date_to", "fin")):
        if key in data or not existing:
            p[key] = _date(data.get(key), label)
    if p.get("date_from") and p.get("date_to") and p["date_from"] > p["date_to"]:
        raise PlaylistError("La date de fin est avant la date de début.")
    if "enabled" in data or not existing:
        p["enabled"] = bool(data.get("enabled", True))
    now = datetime.now().isoformat(timespec="seconds")
    p.setdefault("id", uuid.uuid4().hex[:8])
    p.setdefault("created", now)
    p["updated"] = now
    if not (p["photos"] or p["folders"] or p["widgets"]):
        raise PlaylistError("Ajoute au moins une photo, un dossier ou un widget.")
    return p


def _in_hours(p, moment):
    """Within the playlist's hours; for overnight hours (22:00-06:00) the day is the evening's."""
    if not p.get("start"):
        return moment.weekday() in p["days"]
    start, end = time.fromisoformat(p["start"]), time.fromisoformat(p["end"])
    t = moment.time()
    if start < end:
        return start <= t < end and moment.weekday() in p["days"]
    if t >= start:
        return moment.weekday() in p["days"]
    if t < end:
        return (moment - timedelta(days=1)).weekday() in p["days"]
    return False


def _in_dates(p, day):
    if p.get("date_from") and day.isoformat() < p["date_from"]:
        return False
    if p.get("date_to") and day.isoformat() > p["date_to"]:
        return False
    return True


def is_active(p, moment):
    """`moment` is a naive or aware datetime in the frame's timezone."""
    return bool(p.get("enabled", True)) and _in_dates(p, moment.date()) and _in_hours(p, moment)


def is_over(p, day):
    return bool(p.get("date_to")) and day.isoformat() > p["date_to"]


def specificity(p):
    score = 0
    if p.get("date_from") or p.get("date_to"):
        score += 4
    if p.get("start"):
        score += 2
    if len(p.get("days") or ALL_DAYS) < 7:
        score += 1
    return score


def active_playlist(playlists, moment):
    active = [p for p in playlists if is_active(p, moment)]
    if not active:
        return None
    return max(active, key=lambda p: (specificity(p), p.get("created") or ""))


def next_start(p, moment, horizon_days=400):
    """When the playlist next becomes active after `moment` (naive), or None."""
    if not p.get("enabled", True):
        return None
    naive = moment.replace(tzinfo=None, second=0, microsecond=0)
    for offset in range(horizon_days):
        day = naive.date() + timedelta(days=offset)
        if not _in_dates(p, day) or day.weekday() not in p["days"]:
            continue
        start = datetime.combine(day, time.fromisoformat(p["start"]) if p.get("start") else time(0, 0))
        if start > naive:
            return start
    return None
