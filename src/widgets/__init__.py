"""Widgets: screens drawn by the frame (clock, weather, calendar, today, memories).

Each widget declares simple choice settings (shown as a form in the app) and
draws a PIL image at the frame's size. Shared sources (the place for the
weather, the calendar links) live next to the widget settings in frame.json.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional


class NothingToShow(RuntimeError):
    """The widget has no content right now (e.g. no memory for today): playlists skip it."""


@dataclass
class RenderContext:
    size: tuple
    now: datetime                       # aware, in the frame's timezone
    settings: dict
    location: Optional[dict] = None     # {"name", "country", "lat", "lon"}
    calendars: list = field(default_factory=list)
    library: Any = None


class Widget:
    id = ""
    name = ""
    description = ""
    needs = ()              # "location", "calendars", "photos"
    fields = []             # [{"key", "label", "options": [[value, label], ...], "default"}]
    refresh_choices = [[15, "15 min"], [30, "30 min"], [60, "1 h"], [180, "3 h"]]
    default_refresh = 60

    def all_fields(self):
        return self.fields + [{"key": "refresh", "label": "Mise à jour quand il est affiché",
                               "options": self.refresh_choices, "default": self.default_refresh}]

    def settings(self, stored):
        stored = stored or {}
        result = {}
        for f in self.all_fields():
            values = [o[0] for o in f["options"]]
            value = stored.get(f["key"], f["default"])
            result[f["key"]] = value if value in values else f["default"]
        return result

    def validate(self, data):
        result = {}
        for f in self.all_fields():
            if f["key"] in data:
                values = [o[0] for o in f["options"]]
                if data[f["key"]] not in values:
                    raise ValueError(f"Valeur invalide pour « {f['label']} ».")
                result[f["key"]] = data[f["key"]]
        return result

    def render(self, ctx):
        raise NotImplementedError


def _registry():
    from widgets.calendar import CalendarWidget
    from widgets.clock import ClockWidget
    from widgets.memories import MemoriesWidget
    from widgets.today import TodayWidget
    from widgets.weather import WeatherWidget
    return {w.id: w for w in (TodayWidget(), WeatherWidget(), CalendarWidget(), ClockWidget(), MemoriesWidget())}


_widgets = None


def all_widgets():
    global _widgets
    if _widgets is None:
        _widgets = _registry()
    return _widgets


def get_widget(widget_id):
    return all_widgets().get(widget_id)
