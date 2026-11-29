"""Photo metadata: when and where it was taken (EXIF, then the file name)."""

import re
from datetime import datetime

EXIF_IFD = 0x8769
GPS_IFD = 0x8825
DATETIME_ORIGINAL = 36867
DATETIME_DIGITIZED = 36868
DATETIME = 306

# IMG_20231225_143000.jpg, PXL_20231225_143000123.jpg, 2023-12-25 14.30.00.jpg, IMG-20231225-WA0001.jpg
FILENAME_DATETIME = re.compile(r"(?<!\d)(20\d{2}|19\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[-_ T.]?(\d{2})[-_.:h]?(\d{2})[-_.:m]?(\d{2})(?!\d{4,})")
FILENAME_DATE = re.compile(r"(?<!\d)(20\d{2}|19\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?!\d)")


def _valid(dt):
    return dt if dt and datetime(1900, 1, 1) <= dt <= datetime(2100, 1, 1) else None


def parse_exif_datetime(value):
    if isinstance(value, bytes):
        value = value.decode(errors="ignore")
    if not isinstance(value, str):
        return None
    value = value.strip().replace("\x00", "")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return _valid(datetime.strptime(value[:19], fmt))
        except ValueError:
            continue
    return None


def _ratio(value):
    try:
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        try:
            return value[0] / value[1]
        except Exception:
            return None


def _gps_coordinate(dms, ref):
    try:
        degrees, minutes, seconds = (_ratio(x) for x in dms)
    except (TypeError, ValueError):
        return None
    if degrees is None or minutes is None or seconds is None:
        return None
    value = degrees + minutes / 60 + seconds / 3600
    if isinstance(ref, bytes):
        ref = ref.decode(errors="ignore")
    if ref and ref.strip().upper() in ("S", "W"):
        value = -value
    return round(value, 6)


def from_image(img):
    """{"taken": datetime|None, "lat": float|None, "lon": float|None} from a PIL image's EXIF."""
    result = {"taken": None, "lat": None, "lon": None}
    try:
        exif = img.getexif()
    except Exception:
        return result
    if not exif:
        return result
    try:
        sub = exif.get_ifd(EXIF_IFD)
    except Exception:
        sub = {}
    for value in (sub.get(DATETIME_ORIGINAL), sub.get(DATETIME_DIGITIZED), exif.get(DATETIME)):
        taken = parse_exif_datetime(value)
        if taken:
            result["taken"] = taken
            break
    try:
        gps = exif.get_ifd(GPS_IFD)
    except Exception:
        gps = {}
    if gps and 2 in gps and 4 in gps:
        lat = _gps_coordinate(gps[2], gps.get(1))
        lon = _gps_coordinate(gps[4], gps.get(3))
        if lat is not None and lon is not None and (lat, lon) != (0, 0) and -90 <= lat <= 90 and -180 <= lon <= 180:
            result["lat"], result["lon"] = lat, lon
    return result


def from_filename(name):
    """Capture date guessed from a camera / messaging app file name, or None."""
    if not name:
        return None
    match = FILENAME_DATETIME.search(name)
    if match:
        try:
            return _valid(datetime(*(int(x) for x in match.groups())))
        except ValueError:
            pass
    match = FILENAME_DATE.search(name)
    if match:
        try:
            return _valid(datetime(*(int(x) for x in match.groups()), 12, 0))
        except ValueError:
            pass
    return None


def parse_client_datetime(value):
    """Local date-time sent by the app ("2023-12-25T14:30:00"), or None."""
    if not value:
        return None
    try:
        return _valid(datetime.fromisoformat(str(value)[:19]))
    except ValueError:
        return parse_exif_datetime(value)


def parse_coordinate(value, limit):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 6) if -limit <= number <= limit else None
