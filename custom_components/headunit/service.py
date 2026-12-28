"""Wartung an LIVI (Settings → Car → Maintenance) aus den Aufgaben von HA-TravelLog.

HA-TravelLog legt je Wartungsaufgabe einen Sensor an: Zustand = Bewertung des Servers
(ok, soon, overdue, never, neutral), Attribute u. a. last_performed_on, last_odometer_km,
interval_km, interval_months. Daraus wird hier errechnet:

- due:        eine der ausgewählten Aufgaben ist überfällig  -> Vehicle.Service.IsServiceDue
- distanceKm: kleinster Rest in km                            -> Vehicle.Service.DistanceToService
- timeS:      kleinster Rest in s (ganze Tage)                -> Vehicle.Service.TimeToService
- oilS:       Rest der Aufgabe Motoröl in s                   -> …EngineOil.LifeRemaining

Negative Werte heißen überfällig (LIVI zeigt „… überfällig“). Fehlt etwas (Aufgabe nie
erledigt, kein Intervall, kein Kilometerstand), bleibt der Wert leer (None löscht ihn in
LIVI) statt geschätzt zu werden.
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from homeassistant.core import HomeAssistant, State

DAY_S = 86_400


def _num(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    year, month = d.year + m // 12, m % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def remaining(state: State | None, odometer_km: float | None, today: date) -> dict[str, Any]:
    """Rest einer Aufgabe: {"km": …, "s": …, "overdue": bool}; unbekanntes ist None."""
    out: dict[str, Any] = {"km": None, "s": None, "overdue": False}
    if state is None or state.state in ("unavailable", "unknown"):
        return out
    a = state.attributes
    out["overdue"] = state.state == "overdue"
    last_km, every_km = _num(a.get("last_odometer_km")), _num(a.get("interval_km"))
    if last_km is not None and every_km and odometer_km is not None:
        out["km"] = round(last_km + every_km - odometer_km, 1)
    last, months = _date(a.get("last_performed_on")), _num(a.get("interval_months"))
    if last is not None and months:
        out["s"] = (add_months(last, int(months)) - today).days * DAY_S
    if (out["km"] is not None and out["km"] < 0) or (out["s"] is not None and out["s"] < 0):
        out["overdue"] = True
    return out


def service_value(
    hass: HomeAssistant, tasks: list[str], oil: str | None, odometer_km: float | None, today: date
) -> dict[str, Any]:
    rests = [remaining(hass.states.get(eid), odometer_km, today) for eid in tasks]
    kms = [r["km"] for r in rests if r["km"] is not None]
    secs = [r["s"] for r in rests if r["s"] is not None]
    value: dict[str, Any] = {}
    if tasks:
        known = [eid for eid in tasks if (st := hass.states.get(eid)) and st.state not in ("unavailable", "unknown")]
        value["due"] = any(r["overdue"] for r in rests) if known else None
        value["distanceKm"] = min(kms) if kms else None
        value["timeS"] = min(secs) if secs else None
    if oil:
        value["oilS"] = remaining(hass.states.get(oil), odometer_km, today)["s"]
    return value
