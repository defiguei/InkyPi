"""Photo library: import with metadata, duplicates, folders, display."""
import io
import json
import os
from fractions import Fraction

from PIL import Image

from tests.conftest import jpeg_bytes


def exif_with(date=None, lat=None, lon=None):
    exif = Image.Exif()
    if date:
        exif.get_ifd(0x8769)[36867] = date
    if lat is not None:
        gps = exif.get_ifd(0x8825)

        def dms(v):
            v = abs(v)
            d = int(v)
            m = int((v - d) * 60)
            return (Fraction(d), Fraction(m), Fraction(round(((v - d) * 60 - m) * 60, 2)).limit_denominator(100))
        gps[1], gps[2] = ("N" if lat >= 0 else "S"), dms(lat)
        gps[3], gps[4] = ("E" if lon >= 0 else "W"), dms(lon)
    return exif


def upload(env, name, data, **fields):
    form = {"image": (io.BytesIO(data), name), "name": name, **fields}
    return env.client.post("/api/v1/library/import", data=form, content_type="multipart/form-data")


def test_import_reads_exif_date_and_place(env):
    r = upload(env, "IMG_1.jpg", jpeg_bytes((4000, 3000), exif=exif_with("2023:11:29 10:12:00", 46.5197, 6.6323)))
    assert r.status_code == 201
    photo = r.get_json()["photo"]
    assert photo["taken"] == "2023-11-29T10:12:00" and photo["taken_approx"] is False
    assert photo["place"] == "Lausanne, Suisse"
    assert max(photo["width"], photo["height"]) == 1600        # 2x the frame's long side
    assert env.client.get(photo["thumb_url"]).status_code == 200
    assert env.client.get(photo["image_url"]).mimetype == "image/jpeg"


def test_import_uses_metadata_sent_by_the_app(env):
    # the phone downscales the photo (losing EXIF) and sends date and GPS as fields
    r = upload(env, "IMG_2.jpg", jpeg_bytes(), taken="2021-07-14T21:00:00", lat="48.8566", lon="2.3522")
    photo = r.get_json()["photo"]
    assert photo["taken"] == "2021-07-14T21:00:00"
    assert photo["place"] == "Paris, France"


def test_import_guesses_date_from_file_name(env):
    photo = upload(env, "PXL_20250301_101500123.jpg", jpeg_bytes()).get_json()["photo"]
    assert photo["taken"] == "2025-03-01T10:15:00" and photo["taken_approx"] is False
    photo = upload(env, "IMG-20231225-WA0001.jpg", jpeg_bytes()).get_json()["photo"]
    assert photo["taken"] == "2023-12-25T12:00:00" and photo["taken_approx"] is True
    photo = upload(env, "scan.jpg", jpeg_bytes()).get_json()["photo"]
    assert photo["taken"] is None


def test_same_source_key_is_not_imported_twice(env):
    first = upload(env, "a.jpg", jpeg_bytes(), source_key="a.jpg|123|456")
    again = upload(env, "a.jpg", jpeg_bytes(), source_key="a.jpg|123|456")
    assert first.status_code == 201 and again.status_code == 200
    assert again.get_json()["created"] is False
    assert again.get_json()["photo"]["id"] == first.get_json()["photo"]["id"]
    assert len(env.client.get("/api/v1/library").get_json()["photos"]) == 1


def test_unreadable_file_is_refused(env):
    r = upload(env, "notes.jpg", b"not an image")
    assert r.status_code == 400 and "illisible" in r.get_json()["error"]


def test_folders_move_rename_delete(env):
    ids = [env.import_photo(f"p{i}.jpg")["id"] for i in range(3)]
    r = env.post("/api/v1/library/move", {"ids": ids[:2], "new_folder": "Vacances"})
    folder = r.get_json()["folder"]
    assert r.get_json()["moved"] == 2 and folder["name"] == "Vacances"

    data = env.client.get("/api/v1/library").get_json()
    assert data["folders"][0]["count"] == 2
    assert {p["id"] for p in data["photos"] if p["folder"] == folder["id"]} == set(ids[:2])

    # an existing name is reused, not duplicated
    assert env.post("/api/v1/library/folders", {"name": "vacances"}).get_json()["folder"]["id"] == folder["id"]
    r = env.client.patch(f"/api/v1/library/folders/{folder['id']}", data=json.dumps({"name": "Été 2025"}),
                         content_type="application/json")
    assert r.get_json()["folder"]["name"] == "Été 2025"

    assert env.client.delete(f"/api/v1/library/folders/{folder['id']}").status_code == 200
    data = env.client.get("/api/v1/library").get_json()
    assert data["folders"] == [] and len(data["photos"]) == 3   # photos kept, back to "Sans dossier"
    assert all(p["folder"] is None for p in data["photos"])


def test_delete_removes_files(env):
    photo = env.import_photo()
    path = env.library.photo_path(photo["id"])
    assert os.path.exists(path)
    assert env.post("/api/v1/library/delete", {"ids": [photo["id"]]}).get_json()["deleted"] == 1
    assert not os.path.exists(path)
    assert env.post("/api/v1/library/delete", {"ids": ["../../etc"]}).status_code == 400


def test_display_photo_and_pin(env):
    photo = env.import_photo()
    r = env.post(f"/api/v1/library/photos/{photo['id']}/display", {"pin": "1h"})
    assert r.status_code == 202
    assert env.wait_job()["state"] == "done"
    assert env.dm.shown[-1].size == (800, 480)
    status = env.client.get("/api/v1/status").get_json()
    assert status["current"]["kind"] == "photo" and status["current"]["id"] == photo["id"]
    assert status["pin"]["until"] is not None
    assert env.client.delete("/api/v1/pin").get_json()["status"]["pin"] is None


def test_upload_and_display_in_one_go(env):
    folder = env.post("/api/v1/library/folders", {"name": "Envoyées"}).get_json()["folder"]
    data = {"image": (io.BytesIO(jpeg_bytes()), "x.jpg"), "fit": "contain", "background": "black",
            "pin": "forever", "folder": folder["id"]}
    r = env.client.post("/api/v1/display", data=data, content_type="multipart/form-data")
    assert r.status_code == 202
    assert env.wait_job()["state"] == "done"
    photo = env.client.get("/api/v1/library").get_json()["photos"][0]
    assert photo["folder"] == folder["id"] and photo["fit"] == "contain"
    assert env.dm.shown[-1].getpixel((2, 2)) == (0, 0, 0)        # black borders
    assert env.client.get("/api/v1/status").get_json()["pin"]["until"] is None


def test_busy_frame_refuses_a_second_display(env):
    import threading
    photo = env.import_photo()
    gate = threading.Event()
    env.frame.jobs.start(lambda: gate.wait(5), label="lent")
    try:
        r = env.post(f"/api/v1/library/photos/{photo['id']}/display", {})
        assert r.status_code == 409 and r.get_json()["job"]["label"] == "lent"
    finally:
        gate.set()
        env.wait_job()


def test_photos_from_the_first_app_versions_are_migrated(env):
    photo_dir = env.tmp / "static" / "images" / "pwa"
    photo_dir.mkdir(parents=True)
    Image.new("RGB", (800, 480)).save(photo_dir / "20250101-120000-abcdef12.jpg")
    (env.tmp / "config" / "pwa.json").write_text(json.dumps({"photos": [
        {"id": "20250101-120000-abcdef12", "fit": "contain", "background": "white", "created": "2025-01-01T11:00:00+00:00"}]}))
    env.library.reset()
    photos = env.client.get("/api/v1/library").get_json()["photos"]
    assert [(p["id"], p["fit"], p["background"]) for p in photos] == [("20250101-120000-abcdef12", "contain", "white")]
