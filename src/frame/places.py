"""Offline place names: GPS coordinates -> nearest town, and town search.

Data: GeoNames cities1000 (towns of 1000+ inhabitants, CC BY 4.0), shipped
compressed in src/data. Nothing leaves the frame. The table is loaded on first
use (~1 s on a Pi Zero 2 W) and kept in memory.
"""

import gzip
import logging
import math
import os
import threading
import unicodedata
from array import array

from utils.app_utils import resolve_path

logger = logging.getLogger(__name__)

CITIES_FILE = os.path.join("data", "cities.tsv.gz")
COUNTRIES_FILE = os.path.join("data", "countries.tsv")
MAX_DISTANCE_KM = 40          # farther than this from any town: no place name (sea, desert...)
CELL = 1.0                    # grid cell size in degrees
TOWN_RADIUS = 0.006           # km per sqrt(inhabitant): 2 M -> 8.5 km, 140 000 -> 2.2 km, 1000 -> 0.2 km

# GeoNames uses English names for a few big francophone towns
NAME_OVERRIDES = {("Geneva", "CH"): "Genève"}

COUNTRY_FR = {
    "CH": "Suisse", "FR": "France", "DE": "Allemagne", "IT": "Italie", "AT": "Autriche", "BE": "Belgique",
    "LU": "Luxembourg", "NL": "Pays-Bas", "ES": "Espagne", "PT": "Portugal", "GB": "Royaume-Uni",
    "IE": "Irlande", "LI": "Liechtenstein", "MC": "Monaco", "AD": "Andorre", "DK": "Danemark",
    "NO": "Norvège", "SE": "Suède", "FI": "Finlande", "IS": "Islande", "PL": "Pologne",
    "CZ": "Tchéquie", "SK": "Slovaquie", "HU": "Hongrie", "SI": "Slovénie", "HR": "Croatie",
    "BA": "Bosnie-Herzégovine", "RS": "Serbie", "ME": "Monténégro", "AL": "Albanie", "MK": "Macédoine du Nord",
    "GR": "Grèce", "BG": "Bulgarie", "RO": "Roumanie", "MT": "Malte", "CY": "Chypre", "TR": "Turquie",
    "UA": "Ukraine", "RU": "Russie", "EE": "Estonie", "LV": "Lettonie", "LT": "Lituanie",
    "US": "États-Unis", "CA": "Canada", "MX": "Mexique", "BR": "Brésil", "AR": "Argentine",
    "CL": "Chili", "PE": "Pérou", "CO": "Colombie", "CU": "Cuba", "MA": "Maroc", "TN": "Tunisie",
    "DZ": "Algérie", "EG": "Égypte", "SN": "Sénégal", "CI": "Côte d'Ivoire", "ZA": "Afrique du Sud",
    "MU": "Maurice", "RE": "La Réunion", "MG": "Madagascar", "KE": "Kenya", "TZ": "Tanzanie",
    "JP": "Japon", "CN": "Chine", "KR": "Corée du Sud", "TH": "Thaïlande", "VN": "Viêt Nam",
    "ID": "Indonésie", "IN": "Inde", "LK": "Sri Lanka", "AE": "Émirats arabes unis", "IL": "Israël",
    "JO": "Jordanie", "AU": "Australie", "NZ": "Nouvelle-Zélande", "PF": "Polynésie française",
    "GP": "Guadeloupe", "MQ": "Martinique", "NC": "Nouvelle-Calédonie", "SG": "Singapour",
    "MY": "Malaisie", "PH": "Philippines", "NP": "Népal", "QC": "Québec",
}


def _fold(text):
    """Lowercase without accents, for search."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


class Places:
    def __init__(self, cities_file=None, countries_file=None):
        self._cities_file = cities_file
        self._countries_file = countries_file
        self._lock = threading.Lock()
        self._loaded = False

    def _load(self):
        with self._lock:
            if self._loaded:
                return
            names, countries, pops = [], [], array("i")
            lats, lons = array("f"), array("f")
            grid = {}
            path = self._cities_file or resolve_path(CITIES_FILE)
            try:
                with gzip.open(path, "rt", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("#"):
                            continue
                        name, cc, lat, lon, pop = line.rstrip("\n").split("\t")
                        lat, lon = float(lat), float(lon)
                        index = len(names)
                        names.append(NAME_OVERRIDES.get((name, cc), name))
                        countries.append(cc)
                        lats.append(lat)
                        lons.append(lon)
                        pops.append(int(pop))
                        grid.setdefault((math.floor(lat / CELL), math.floor(lon / CELL)), array("i")).append(index)
            except OSError as e:
                logger.warning(f"Place names unavailable ({path}): {e}")
            english = {}
            try:
                with open(self._countries_file or resolve_path(COUNTRIES_FILE), encoding="utf-8") as f:
                    for line in f:
                        if not line.startswith("#") and "\t" in line:
                            code, name = line.rstrip("\n").split("\t", 1)
                            english[code] = name
            except OSError:
                pass
            self._names, self._countries, self._pops = names, countries, pops
            self._lats, self._lons, self._grid = lats, lons, grid
            self._country_names = english
            self._folded = None
            self._loaded = True
            logger.info(f"Loaded {len(names)} place names")

    def country_name(self, code):
        self._load()
        return COUNTRY_FR.get(code) or self._country_names.get(code) or code

    def _entry(self, index, distance=None):
        cc = self._countries[index]
        entry = {"name": self._names[index], "country_code": cc, "country": self.country_name(cc),
                 "lat": round(float(self._lats[index]), 4), "lon": round(float(self._lons[index]), 4)}
        if distance is not None:
            entry["distance_km"] = round(distance, 1)
        return entry

    def nearest(self, lat, lon):
        """Nearest town as {"name", "country", ...}, or None if nothing within MAX_DISTANCE_KM."""
        if lat is None or lon is None:
            return None
        self._load()
        if not self._names:
            return None
        cell_lat, cell_lon = math.floor(lat / CELL), math.floor(lon / CELL)
        cos_lat = math.cos(math.radians(lat))
        best, best_score, best_distance = None, None, None
        for dlat in (-1, 0, 1):
            for dlon in (-1, 0, 1):
                for i in self._grid.get((cell_lat + dlat, cell_lon + dlon), ()):
                    dy = self._lats[i] - lat
                    dx = (self._lons[i] - lon) * cos_lat
                    distance = math.sqrt(dx * dx + dy * dy) * 111.2
                    if distance > MAX_DISTANCE_KM:
                        continue
                    # a big town "covers" a wider area than a village (Paris over its arrondissements,
                    # Lausanne over its districts), but a village next door still wins
                    score = distance - TOWN_RADIUS * math.sqrt(max(self._pops[i], 0))
                    if best_score is None or score < best_score:
                        best, best_score, best_distance = i, score, distance
        if best is None:
            return None
        return self._entry(best, best_distance)

    def search(self, query, limit=8):
        """Towns whose name starts with (then contains) the query, biggest first."""
        query = _fold(query.strip())
        if len(query) < 2:
            return []
        self._load()
        with self._lock:
            if self._folded is None:
                self._folded = [_fold(n) for n in self._names]
        starts, contains = [], []
        for i, name in enumerate(self._folded):
            if name.startswith(query):
                starts.append(i)
            elif query in name:
                contains.append(i)
        ranked = sorted(starts, key=lambda i: -self._pops[i]) + sorted(contains, key=lambda i: -self._pops[i])
        return [self._entry(i) for i in ranked[:limit]]


places = Places()


def place_label(place):
    if not place:
        return None
    return f"{place['name']}, {place['country']}" if place.get("country") else place["name"]
