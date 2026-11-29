"""Widgets: drawing (with fake weather and calendar data) and the API."""
from datetime import datetime, timedelta

import pytest
import pytz

from widgets import NothingToShow, RenderContext, all_widgets, get_widget
from widgets import memories, sources

PURE = {(0, 0, 0), (255, 255, 255), (255, 255, 0), (255, 0, 0), (0, 0, 255), (0, 255, 0)}
TZ = pytz.timezone("Europe/Zurich")
NOW = TZ.localize(datetime(2026, 11, 29, 13, 30))
PLACE = {"name": "Lausanne", "country": "Suisse", "lat": 46.52, "lon": 6.63}


def fake_weather(lat, lon):
    hours = [(datetime(2026, 11, 29, 0) + timedelta(hours=i)).isoformat() for i in range(48)]
    days = [(datetime(2026, 11, 29) + timedelta(days=i)).date().isoformat() for i in range(7)]
    return {
        "current": {"temperature_2m": 6.2, "apparent_temperature": 4.1, "weather_code": 61, "is_day": 1,
                    "wind_speed_10m": 12, "relative_humidity_2m": 80},
        "hourly": {"time": hours, "temperature_2m": [5 + i % 5 for i in range(48)],
                   "weather_code": [[0, 2, 3, 61, 71, 95][i % 6] for i in range(48)],
                   "precipitation_probability": [i * 2 % 100 for i in range(48)], "is_day": [1] * 48},
        "daily": {"time": days, "weather_code": [61, 0, 2, 45, 80, 71, 95], "temperature_2m_max": [9] * 7,
                  "temperature_2m_min": [2] * 7, "precipitation_probability_max": [60] * 7,
                  "sunrise": [f"{d}T07:50" for d in days], "sunset": [f"{d}T16:50" for d in days],
                  "uv_index_max": [1] * 7},
    }


EVENTS = [
    {"title": "Dentiste", "start": datetime(2026, 11, 29, 15), "end": datetime(2026, 11, 29, 16), "all_day": False, "color": "red", "calendar": "Perso"},
    {"title": "Anniversaire", "start": datetime(2026, 11, 30), "end": datetime(2026, 12, 1), "all_day": True, "color": "green", "calendar": "Famille"},
]


@pytest.fixture
def fake_sources(monkeypatch):
    monkeypatch.setattr("widgets.weather.weather", fake_weather)
    monkeypatch.setattr("widgets.today.weather", fake_weather)
    monkeypatch.setattr("widgets.calendar.events", lambda cals, start, end, tz: (EVENTS, []))


@pytest.mark.parametrize("size", [(800, 480), (480, 800)])
def test_every_widget_draws_with_pure_colours(env, fake_sources, size):
    for widget in all_widgets().values():
        if widget.id == "memories":
            continue
        for field in widget.fields:
            for value, _ in field["options"]:
                ctx = RenderContext(size=size, now=NOW, settings=widget.settings({field["key"]: value}),
                                    location=PLACE, calendars=[{"url": "https://x", "name": "Perso", "color": "red"}])
                image = widget.render(ctx)
                assert image.size == size
                colours = {c for _, c in image.getcolors(1 << 20)}
                assert colours <= PURE, (widget.id, field["key"], value, colours - PURE)
        if not widget.fields:
            image = widget.render(RenderContext(size=size, now=NOW, settings=widget.settings({}), location=PLACE,
                                                calendars=[{"url": "https://x", "name": "Perso", "color": "red"}]))
            assert {c for _, c in image.getcolors(1 << 20)} <= PURE


def test_widget_without_source_says_what_to_do(env):
    weather = get_widget("weather")
    with pytest.raises(sources.SourceError, match="lieu"):
        weather.render(RenderContext(size=(800, 480), now=NOW, settings=weather.settings({})))
    today = get_widget("today")
    with pytest.raises(sources.SourceError):
        today.render(RenderContext(size=(800, 480), now=NOW, settings={}))


def test_settings_are_validated():
    clock = get_widget("clock")
    assert clock.settings({"face": "analog", "accent": "nope"}) == {"face": "analog", "accent": "red", "refresh": 10}
    with pytest.raises(ValueError):
        clock.validate({"face": "sundial"})


def test_memories_pick_photos_from_this_day(env):
    today = NOW.date()
    photos = [
        {"id": "a", "taken": "2023-11-29T10:00:00"},
        {"id": "b", "taken": "2021-12-01T10:00:00"},
        {"id": "c", "taken": "2026-11-29T10:00:00"},                    # this year: not a memory
        {"id": "d", "taken": "2020-11-29T10:00:00", "taken_approx": True},
        {"id": "e", "taken": None},
    ]
    assert [p["id"] for p in memories.candidates(photos, today, 0)] == ["a"]
    assert [p["id"] for p in memories.candidates(photos, today, 3)] == ["a", "b"]
    assert memories.years_ago(datetime(2025, 11, 29).date(), today) == "Il y a 1 an"


def test_memories_widget_with_a_photo(env):
    from tests.conftest import jpeg_bytes
    import io
    data = {"image": (io.BytesIO(jpeg_bytes()), "IMG.jpg"), "taken": "2023-11-29T10:00:00", "lat": "46.52", "lon": "6.63"}
    env.client.post("/api/v1/library/import", data=data, content_type="multipart/form-data")
    widget = get_widget("memories")
    ctx = RenderContext(size=(800, 480), now=NOW, settings=widget.settings({}), library=env.library)
    assert widget.render(ctx).size == (800, 480)
    later = RenderContext(size=(800, 480), now=NOW + timedelta(days=60), settings=widget.settings({}), library=env.library)
    with pytest.raises(NothingToShow):
        widget.render(later)


# --- API ---------------------------------------------------------------------

def test_widgets_api(env, fake_sources, monkeypatch):
    data = env.client.get("/api/v1/widgets").get_json()
    assert [w["id"] for w in data["widgets"]] == ["today", "weather", "calendar", "clock", "memories"]
    weather = next(w for w in data["widgets"] if w["id"] == "weather")
    assert weather["missing"] == ["location"]

    places = env.client.get("/api/v1/places?q=lausa").get_json()["places"]
    assert places[0]["name"] == "Lausanne" and places[0]["country"] == "Suisse"
    r = env.put("/api/v1/widgets/sources", {"location": places[0]})
    assert r.get_json()["location"]["name"] == "Lausanne"

    monkeypatch.setattr("blueprints.widgets_api._fetch_calendar", lambda url: None)
    secret = "https://calendar.google.com/calendar/ical/secret-token-1234567890/basic.ics"
    r = env.put("/api/v1/widgets/sources", {"calendars": [{"name": "Perso", "url": secret, "color": "red"}]})
    shown = r.get_json()["calendars"][0]["url"]
    assert shown != secret and shown.endswith("…")                     # the secret link is not sent back
    # saving the masked link again keeps the real one
    env.put("/api/v1/widgets/sources", {"calendars": [{"name": "Perso 2", "url": shown, "color": "blue"}]})
    assert env.frame.sources()["calendars"][0]["url"] == secret
    assert env.put("/api/v1/widgets/sources", {"calendars": [{"name": "X", "url": "ftp://x"}]}).status_code == 400

    r = env.put("/api/v1/widgets/clock", {"face": "analog"})
    assert next(w for w in r.get_json()["widgets"] if w["id"] == "clock")["settings"]["face"] == "analog"
    assert env.put("/api/v1/widgets/clock", {"face": "sundial"}).status_code == 400

    r = env.post("/api/v1/widgets/weather/preview")
    assert r.status_code == 200
    assert env.client.get(r.get_json()["preview_url"]).mimetype == "image/png"
    assert env.post("/api/v1/widgets/memories/preview").status_code == 422   # no photo yet

    r = env.post("/api/v1/widgets/today/display", {"pin": "forever"})
    assert r.status_code == 202 and env.wait_job()["state"] == "done"
    status = env.client.get("/api/v1/status").get_json()
    assert status["current"] == {**status["current"], "kind": "widget", "id": "today", "label": "Tableau du jour"}
