"""Auswertung aus den Langzeit-Statistiken des Recorders (Stundenwerte).

Je Entität: Energie (kWh), Mittel, Spitze und Grundlast über den Zeitraum. Die Grundlast ist der
Median der nächtlichen Tiefstwerte (Stundenmittel zwischen 0 und 5 Uhr) – das, was auch nachts
immer läuft. Kosten rechnet das Panel mit dem Strompreis aus den Einstellungen.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

NIGHT = range(0, 5)
MAX_DAYS = 31


def _stats(hass: HomeAssistant, start: datetime, end: datetime, ids: set[str]) -> dict[str, list]:
    from homeassistant.components.recorder.statistics import statistics_during_period

    return statistics_during_period(hass, start, end, ids, "hour", None, {"mean", "max", "min"})


def _ts(v) -> datetime:
    if isinstance(v, datetime):
        return v
    return dt_util.utc_from_timestamp(v if v < 1e11 else v / 1000)


def summarize(rows: list[dict], hours: float) -> dict[str, Any] | None:
    means = [(r, r.get("mean")) for r in rows if r.get("mean") is not None]
    if not means:
        return None
    kwh = sum(m for _, m in means) / 1000
    nights: dict[str, float] = {}
    for r, m in means:
        local = dt_util.as_local(_ts(r["start"]))
        if local.hour in NIGHT:
            day = local.date().isoformat()
            nights[day] = min(nights.get(day, m), m)
    base = median(nights.values()) if nights else min(m for _, m in means)
    peaks = [r["max"] for r, _ in means if r.get("max") is not None]
    return {
        "kwh": round(kwh, 3),
        "avg": round(kwh * 1000 / max(len(means), 1), 1),
        "peak": round(max(peaks), 1) if peaks else None,
        "base": round(max(base, 0), 1),
        "nights": len(nights),
        # Anteil der Stunden mit Daten; < 1 heißt Lücken (Zähler war aus oder neu)
        "coverage": round(len(means) / hours, 2) if hours else None,
    }


async def analyse(hass: HomeAssistant, entities: set[str], days: int) -> dict[str, Any]:
    from homeassistant.components.recorder import get_instance

    days = max(1, min(MAX_DAYS, int(days)))
    end = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    rows = await get_instance(hass).async_add_executor_job(_stats, hass, start, end, set(entities))
    hours = days * 24
    stats = {}
    for eid, r in rows.items():
        s = summarize([dict(x) for x in r], hours)
        if s:
            stats[eid] = s
    return {"start": start.isoformat(), "end": end.isoformat(), "days": days, "stats": stats}
