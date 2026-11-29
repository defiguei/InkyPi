"""Playlists: schedule rules, the scheduler and the API."""
from datetime import datetime, timedelta

import pytest

from frame import playlists as pl
from frame.core import FrameError


def make(**fields):
    data = {"name": "P", "widgets": ["clock"], **fields}
    return pl.validate(data, known_widgets={"clock", "weather"})


# --- rules -------------------------------------------------------------------

def test_validation_messages():
    with pytest.raises(pl.PlaylistError, match="nom"):
        pl.validate({"widgets": ["clock"]}, known_widgets={"clock"})
    with pytest.raises(pl.PlaylistError, match="au moins"):
        pl.validate({"name": "Vide"}, known_widgets={"clock"})
    with pytest.raises(pl.PlaylistError, match="début et l'heure de fin"):
        make(start="07:00")
    with pytest.raises(pl.PlaylistError, match="avant"):
        make(date_from="2026-12-31", date_to="2026-12-01")
    with pytest.raises(pl.PlaylistError, match="Fréquence"):
        make(frequency=7)
    assert make(widgets=["clock", "nope", "clock"])["widgets"] == ["clock"]


def test_hours_days_and_dates():
    weekdays = make(days=[0, 1, 2, 3, 4], start="07:00", end="09:00")
    monday = datetime(2026, 11, 30, 8, 0)
    assert pl.is_active(weekdays, monday)
    assert not pl.is_active(weekdays, monday.replace(hour=9))
    assert not pl.is_active(weekdays, monday + timedelta(days=6))          # Sunday

    night = make(days=[4], start="22:00", end="06:00")                      # Friday night
    friday = datetime(2026, 12, 4, 23, 0)
    assert pl.is_active(night, friday)
    assert pl.is_active(night, friday + timedelta(hours=5))                 # Saturday 4:00, still Friday's night
    assert not pl.is_active(night, friday + timedelta(days=1))

    christmas = make(date_from="2026-12-01", date_to="2027-01-06")
    assert pl.is_active(christmas, datetime(2026, 12, 24, 12))
    assert not pl.is_active(christmas, datetime(2027, 1, 7, 0, 1))
    assert pl.is_over(christmas, datetime(2027, 1, 7).date())
    assert not pl.is_active(make(enabled=False), monday)


def test_most_specific_playlist_wins():
    always = make(name="Toujours")
    morning = make(name="Matin", start="07:00", end="09:00")
    christmas = make(name="Noël", date_from="2026-12-01", date_to="2026-12-31")
    at = datetime(2026, 12, 2, 8, 0)
    assert pl.active_playlist([always, morning, christmas], at)["name"] == "Noël"
    assert pl.active_playlist([always, morning], at)["name"] == "Matin"
    assert pl.active_playlist([always, morning], at.replace(hour=12))["name"] == "Toujours"


def test_next_start():
    morning = make(days=[0], start="07:00", end="09:00")
    assert pl.next_start(morning, datetime(2026, 11, 29, 12, 0)) == datetime(2026, 11, 30, 7, 0)
    assert pl.next_start(make(date_to="2020-01-01"), datetime(2026, 1, 1)) is None


# --- scheduler ---------------------------------------------------------------

def run_now(action, label, preview):
    action()


def test_scheduler_rotates_and_waits(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(3)]
    env.frame.save_playlist({"name": "Tout", "photos": ids, "frequency": 30, "order": "oldest"})
    now = env.frame.now()
    assert env.frame.tick(now, run=run_now) == "next"
    first = env.frame.current()
    assert first["kind"] == "photo" and first["playlist"]
    assert env.frame.tick(now + timedelta(minutes=10), run=run_now) == "wait"
    assert env.frame.tick(datetime.fromisoformat(first["since"]) + timedelta(minutes=31), run=run_now) == "next"
    assert env.frame.current()["id"] != first["id"]
    assert len(env.dm.shown) == 2


def test_shuffle_shows_everything_before_repeating(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(4)]
    playlist = env.frame.save_playlist({"name": "Mélange", "photos": ids, "order": "shuffle"})
    seen = [env.frame.next_item(playlist) for _ in range(4)]
    assert sorted(seen) == sorted(f"photo:{i}" for i in ids)


def test_manual_photo_waits_one_period_then_playlist_resumes(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(2)]
    env.frame.save_playlist({"name": "Tout", "photos": ids, "frequency": 60})
    image, meta = env.frame.render_item(f"photo:{ids[0]}")
    env.frame.show_image(image, meta)                       # "Afficher" without keeping it
    now = env.frame.now()
    assert env.frame.tick(now + timedelta(minutes=5), run=run_now) == "wait"
    assert env.frame.tick(now + timedelta(minutes=61), run=run_now) == "next"


def test_pin_freezes_the_playlist(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(2)]
    env.frame.save_playlist({"name": "Tout", "photos": ids, "frequency": 5})
    env.frame.set_pin(None)
    assert env.frame.tick(env.frame.now() + timedelta(hours=5), run=run_now) == "pinned"
    env.frame.set_pin(env.frame.now() - timedelta(minutes=1))   # expired
    assert env.frame.tick(run=run_now) == "next"


def test_pinned_widget_is_redrawn_at_its_pace(env):
    env.frame.save_widget_settings("clock", {"refresh": 10})
    image, meta = env.frame.render_item("widget:clock")
    env.frame.show_image(image, meta)
    env.frame.set_pin(None)
    now = env.frame.now()
    assert env.frame.tick(now + timedelta(minutes=5), run=run_now) == "pinned"
    assert env.frame.tick(now + timedelta(minutes=11), run=run_now) == "refresh-widget"
    assert len(env.dm.shown) == 2


def test_widget_failing_is_skipped(env):
    env.import_photo("p.jpg")
    photo_id = env.library.photos()[0]["id"]
    env.frame.save_playlist({"name": "Mix", "photos": [photo_id], "widgets": ["weather"], "order": "oldest"})
    # weather has no place configured: the playlist falls back to the photo
    assert env.frame.tick(run=run_now) == "next"
    assert env.frame.current()["kind"] == "photo"


def test_switching_playlist_changes_image_right_away(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(2)]
    a = env.frame.save_playlist({"name": "A", "photos": [ids[0]], "frequency": 1440})
    env.frame.tick(run=run_now)
    assert env.frame.current()["playlist"] == a["id"]
    env.frame.save_playlist({"name": "B", "photos": [ids[1]], "frequency": 1440,
                             "date_from": env.frame.now().date().isoformat()})
    assert env.frame.tick(run=run_now) == "next"
    assert env.frame.current()["id"] == ids[1]


# --- API ---------------------------------------------------------------------

def test_playlist_api(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(2)]
    folder = env.post("/api/v1/library/move", {"ids": ids, "new_folder": "Été"}).get_json()["folder"]
    r = env.post("/api/v1/playlists", {"name": "Été", "folders": [folder["id"]], "widgets": ["clock"],
                                       "frequency": 15, "days": [5, 6]})
    assert r.status_code == 201
    playlist = r.get_json()["playlist"]
    view = r.get_json()["playlists"][0]
    assert view["photo_count"] == 2 and view["widget_names"] == ["Horloge"] and view["folder_names"] == ["Été"]
    assert view["status"] in ("active", "scheduled")

    assert env.post("/api/v1/playlists", {"name": "Vide"}).status_code == 400
    r = env.put(f"/api/v1/playlists/{playlist['id']}", {"frequency": 60})
    assert r.get_json()["playlist"]["frequency"] == 60 and r.get_json()["playlist"]["days"] == [5, 6]

    extra = env.import_photo("extra.jpg")["id"]
    r = env.post(f"/api/v1/playlists/{playlist['id']}/add", {"photos": [extra]})
    assert r.get_json()["playlist"]["photos"] == [extra]

    r = env.post(f"/api/v1/playlists/{playlist['id']}/play", {"pin": "1h"})
    assert r.status_code == 202 and env.wait_job()["state"] == "done"
    status = env.client.get("/api/v1/status").get_json()
    assert status["playlist"]["id"] == playlist["id"] and status["playlist"]["forced"] is True

    assert env.client.delete(f"/api/v1/playlists/{playlist['id']}").status_code == 200
    assert env.client.get("/api/v1/status").get_json()["pin"] is None


def test_next_button_without_playlist(env):
    assert env.post("/api/v1/frame/next").status_code == 409
    with pytest.raises(FrameError):
        env.frame.show_next_now()


def test_root_answers_200_for_the_autoupdate_health_check(env):
    r = env.client.get("/")
    assert r.status_code == 200 and b"/app/" in r.data


def test_timezone_falls_back_to_the_system_one(env, monkeypatch):
    import frame.core as core
    env.config.config.pop("timezone")
    monkeypatch.setattr(core, "system_timezone", lambda: "Europe/Zurich")
    assert env.frame.tz().zone == "Europe/Zurich"
    assert env.client.get("/api/v1/settings").get_json()["frame"]["timezone"] == "Europe/Zurich"
