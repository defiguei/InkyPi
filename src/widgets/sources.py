"""Online data for the widgets, cached in memory.

- Weather: Open-Meteo (free, no account, no API key).
- Calendars: iCal / ICS links (Google Agenda "adresse secrète au format iCal",
  iCloud public calendar, Outlook...).
"""

import logging
import threading
import time
from datetime import date, datetime, timedelta

import requests

logger = logging.getLogger(__name__)

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_TTL = 15 * 60
CALENDAR_TTL = 15 * 60
TIMEOUT = 20
USER_AGENT = "InkyPi-frame/1.0"

_cache = {}
_lock = threading.Lock()


class SourceError(RuntimeError):
    """Data could not be fetched (message shown to the user)."""


def _cached(key, ttl, fetch):
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fetch()
    with _lock:
        _cache[key] = (now, value)
    return value


def clear_cache():
    with _lock:
        _cache.clear()


def _get(url, **kwargs):
    return requests.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, **kwargs)


# ---- weather ----------------------------------------------------------------

def weather(lat, lon):
    """Open-Meteo forecast (current, hourly for 2 days, daily for 7 days) in the location's timezone."""
    if lat is None or lon is None:
        raise SourceError("Choisis un lieu dans les réglages des widgets.")

    def fetch():
        params = {
            "latitude": round(lat, 3), "longitude": round(lon, 3), "timezone": "auto", "forecast_days": 7,
            "current": "temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m,relative_humidity_2m,precipitation",
            "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,uv_index_max",
            "wind_speed_unit": "kmh",
        }
        try:
            response = _get(WEATHER_URL, params=params)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as e:
            raise SourceError(f"Météo indisponible ({e.__class__.__name__}).") from e

    return _cached(("weather", round(lat, 3), round(lon, 3)), WEATHER_TTL, fetch)


def weather_summary(data, now):
    """Plain dict for drawing: current conditions, next hours and next days."""
    current = data.get("current") or {}
    hourly = data.get("hourly") or {}
    daily = data.get("daily") or {}
    local_now = now.replace(tzinfo=None)

    hours = []
    for i, stamp in enumerate(hourly.get("time") or []):
        t = datetime.fromisoformat(stamp)
        if t < local_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1):
            continue
        hours.append({"time": t, "temp": hourly["temperature_2m"][i], "code": hourly["weather_code"][i],
                      "rain": (hourly.get("precipitation_probability") or [None] * (i + 1))[i],
                      "is_day": bool(hourly["is_day"][i])})
        if len(hours) >= 24:
            break

    days = []
    for i, stamp in enumerate(daily.get("time") or []):
        days.append({"date": date.fromisoformat(stamp), "code": daily["weather_code"][i],
                     "max": daily["temperature_2m_max"][i], "min": daily["temperature_2m_min"][i],
                     "rain": (daily.get("precipitation_probability_max") or [None] * (i + 1))[i],
                     "sunrise": _time(daily.get("sunrise"), i), "sunset": _time(daily.get("sunset"), i),
                     "uv": (daily.get("uv_index_max") or [None] * (i + 1))[i]})

    return {
        "temp": current.get("temperature_2m"), "feels": current.get("apparent_temperature"),
        "code": current.get("weather_code"), "is_day": bool(current.get("is_day", 1)),
        "wind": current.get("wind_speed_10m"), "humidity": current.get("relative_humidity_2m"),
        "hours": hours, "days": days,
    }


def _time(values, i):
    try:
        return datetime.fromisoformat(values[i])
    except (TypeError, IndexError, ValueError):
        return None


# ---- calendars --------------------------------------------------------------

def _fetch_calendar(url):
    import icalendar   # imported lazily: only needed when a calendar is configured

    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    try:
        response = _get(url)
        response.raise_for_status()
        return icalendar.Calendar.from_ical(response.content)
    except requests.RequestException as e:
        raise SourceError(f"Calendrier injoignable ({e.__class__.__name__}).") from e
    except Exception as e:
        raise SourceError("Ce lien ne contient pas un calendrier iCal valide.") from e


def events(calendars, start, end, tz):
    """Events between two aware datetimes, sorted, from every calendar that answers.

    Returns (events, errors); an event is {"title", "start", "end", "all_day", "color", "calendar"}
    with naive local datetimes (all-day events start at midnight).
    """
    import recurring_ical_events

    result, errors = [], []
    for cal in calendars or []:
        url = (cal.get("url") or "").strip()
        if not url:
            continue
        try:
            parsed = _cached(("ics", url), CALENDAR_TTL, lambda: _fetch_calendar(url))
            occurrences = recurring_ical_events.of(parsed).between(start, end)
        except SourceError as e:
            errors.append(f"{cal.get('name') or 'Calendrier'} : {e}")
            continue
        except Exception as e:
            logger.warning(f"Calendar {url[:40]}... failed: {e}")
            errors.append(f"{cal.get('name') or 'Calendrier'} : lecture impossible.")
            continue
        for event in occurrences:
            try:
                result.append(_event(event, tz, cal))
            except Exception as e:
                logger.debug(f"Skipping calendar event: {e}")
    result.sort(key=lambda e: (e["start"], not e["all_day"], e["title"]))
    return result, errors


def _local(value, tz):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value
        return value.astimezone(tz).replace(tzinfo=None)
    return datetime(value.year, value.month, value.day)


def _event(event, tz, cal):
    dtstart = event.decoded("dtstart")
    all_day = not isinstance(dtstart, datetime)
    start = _local(dtstart, tz)
    if "dtend" in event:
        end = _local(event.decoded("dtend"), tz)
    elif "duration" in event:
        end = start + event.decoded("duration")
    else:
        end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
    title = str(event.get("summary") or "Sans titre").strip()
    return {"title": title, "start": start, "end": end, "all_day": all_day,
            "color": cal.get("color") or "blue", "calendar": cal.get("name")}
