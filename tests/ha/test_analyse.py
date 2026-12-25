"""Auswertung: Energie, Mittel, Spitze, Grundlast aus Stundenwerten."""
from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from custom_components.stromnetz.analyse import summarize


def test_summarize() -> None:
    tz = dt_util.get_default_time_zone()
    start = datetime(2026, 12, 1, 0, 0, tzinfo=tz)
    rows = []
    for h in range(48):
        t = start + timedelta(hours=h)
        # nachts 20 W, tagsüber 100 W, eine Spitze 900 W
        mean = 20.0 if t.hour < 5 else 100.0
        rows.append({"start": t.timestamp(), "mean": mean, "max": 900.0 if h == 30 else mean * 1.5, "min": mean * 0.5})
    s = summarize(rows, 48)
    assert s["kwh"] == round((10 * 20 + 38 * 100) / 1000, 3)
    assert s["base"] == 20.0 and s["nights"] == 2
    assert s["peak"] == 900.0 and s["coverage"] == 1.0
    assert summarize([], 24) is None
