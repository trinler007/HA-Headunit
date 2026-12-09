"""Übersetzung von HA-Zuständen in LIVI-Telemetriewerte.

Bewusst ohne Home-Assistant-Importe, damit es ohne HA testbar ist.
"""

from __future__ import annotations

from typing import Any

UNAVAILABLE = {"unavailable", "unknown", "none", ""}
TRUE_STATES = {"on", "true", "1", "yes", "home", "open", "below_horizon"}
FALSE_STATES = {"off", "false", "0", "no", "not_home", "closed", "above_horizon"}

_SPEED_TO_KPH = {
    "km/h": 1.0,
    "kph": 1.0,
    "m/s": 3.6,
    "mph": 1.609344,
    "kn": 1.852,
    "kt": 1.852,
}
_DIST_TO_KM = {"km": 1.0, "m": 0.001, "mi": 1.609344, "ft": 0.0003048}
_SPEED_TO_MS = {k: v / 3.6 for k, v in _SPEED_TO_KPH.items()}
_PRESSURE_TO_KPA = {"kpa": 1.0, "bar": 100.0, "mbar": 0.1, "psi": 6.894757, "pa": 0.001, "hpa": 0.1}

GEARS_AUTOMATIC = {"P", "R", "N", "D", "S"}


def _num(state: str) -> float | None:
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):  # NaN/inf
        return None
    return value


def to_bool(state: str | None) -> bool | None:
    """on/off & Co. nach bool; unbekannt -> None."""
    if state is None:
        return None
    s = str(state).strip().lower()
    if s in TRUE_STATES:
        return True
    if s in FALSE_STATES:
        return False
    return None


# Blinker: Zustand eines Sensors/Selects -> LIVI turnSignal
TURN = {
    "left": ("left", "links", "l"),
    "right": ("right", "rechts", "r"),
    "none": ("none", "off", "aus", "0", "", "false"),
}


def convert(kind: str, state: str | None, unit: str | None = None) -> Any:
    """Einen HA-Zustand für ein LIVI-Feld umrechnen. None = nicht senden."""
    if kind == "turn" and state is not None and str(state).strip().lower() in TURN["none"] + ("none",):
        return "none"
    if state is None or str(state).strip().lower() in UNAVAILABLE:
        return None
    unit = (unit or "").strip()

    if kind == "bool":
        return to_bool(state)

    if kind == "gear":
        s = str(state).strip().upper()
        if s in GEARS_AUTOMATIC or (s.startswith("M") and s[1:].isdigit()):
            return s
        n = _num(s)
        if n is not None and -1 <= n <= 10:
            return int(n)
        return None

    if kind == "turn":
        s = str(state).strip().lower()
        for out, names in TURN.items():
            if s in names:
                return out
        return None

    value = _num(state)
    if value is None:
        return None

    if kind == "speed":
        factor = _SPEED_TO_KPH.get(unit.lower(), 1.0)
        return round(max(value * factor, 0.0), 1)
    if kind == "distance":
        factor = _DIST_TO_KM.get(unit.lower(), 1.0)
        return round(value * factor, 1)
    if kind == "temp":
        if unit in ("°F", "F"):
            value = (value - 32.0) * 5.0 / 9.0
        elif unit in ("K",):
            value -= 273.15
        return round(value, 1)
    if kind == "pressure":
        factor = _PRESSURE_TO_KPA.get(unit.lower(), 100.0 if value < 20 else 1.0)
        return round(value * factor, 1)
    if kind == "ratio":
        # 0–1; Prozentangaben (Einheit % oder Wert > 1) umrechnen, Lichthelligkeit 0–255
        if unit == "%" or 1 < value <= 100:
            value /= 100.0
        elif value > 100:
            value /= 255.0
        return round(min(max(value, 0.0), 1.0), 3)
    if kind == "pct":
        return round(min(max(value, 0.0), 100.0), 1)
    if kind == "voltage":
        if unit == "mV":
            value /= 1000.0
        return round(value, 2)
    return value


def speed_ms(state: str | None, unit: str | None) -> float | None:
    """Geschwindigkeit in m/s für gps.speedMs."""
    if state is None:
        return None
    value = _num(state)
    if value is None:
        return None
    return round(max(value * _SPEED_TO_MS.get((unit or "km/h").lower(), 1 / 3.6), 0.0), 2)


def gps_patch(
    tracker_attrs: dict[str, Any] | None,
    altitude: str | None = None,
    speed: tuple[str | None, str | None] | None = None,
    heading: str | None = None,
    accuracy: str | None = None,
) -> dict[str, Any] | None:
    """gps-Block aus device_tracker-Attributen und optionalen Sensoren bauen."""
    if not tracker_attrs:
        return None
    lat = tracker_attrs.get("latitude")
    lng = tracker_attrs.get("longitude")
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    gps: dict[str, Any] = {"lat": float(lat), "lng": float(lng)}

    acc = _num(accuracy) if accuracy is not None else None
    if acc is None:
        acc = tracker_attrs.get("gps_accuracy")
    if isinstance(acc, (int, float)) and acc > 0:
        gps["accuracyM"] = float(acc)

    alt = _num(altitude) if altitude is not None else tracker_attrs.get("altitude")
    if isinstance(alt, (int, float)):
        gps["alt"] = float(alt)

    if speed is not None:
        sms = speed_ms(*speed)
        if sms is not None:
            gps["speedMs"] = sms

    hdg = _num(heading) if heading is not None else tracker_attrs.get("course")
    if isinstance(hdg, (int, float)) and 0 <= hdg <= 360:
        gps["heading"] = float(hdg) % 360
    return gps


def teltonika_gps(fix: dict[str, Any], now_ms: int) -> dict[str, Any] | None:
    """gps-Block aus einem HA-Teltonika-NMEA-Fix (Signal teltonika_gps_fix)."""
    from .const import HDOP_TO_M, HEADING_MIN_SPEED_MS

    lat, lng = fix.get("latitude"), fix.get("longitude")
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None
    if fix.get("fix_status") == 0 or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    gps: dict[str, Any] = {"lat": float(lat), "lng": float(lng), "fixTs": now_ms}
    if isinstance(alt := fix.get("altitude"), (int, float)):
        gps["alt"] = float(alt)
    if isinstance(kmh := fix.get("speed"), (int, float)):
        gps["speedMs"] = round(max(kmh, 0.0) / 3.6, 2)
    # Kurs erst ab 2 m/s: im Stand liefert der Empfänger 0° bzw. einen veralteten Wert
    # (null statt weglassen: LIVI führt den gps-Block feldweise zusammen und behielte sonst 0°)
    if isinstance(course := fix.get("angle"), (int, float)) and gps.get("speedMs", 0) >= HEADING_MIN_SPEED_MS:
        gps["heading"] = float(course) % 360
    else:
        gps["heading"] = None
    if isinstance(hdop := fix.get("accuracy"), (int, float)) and hdop > 0:
        gps["accuracyM"] = round(hdop * HDOP_TO_M, 1)
    if isinstance(sats := fix.get("satellites"), int):
        gps["satellites"] = sats
    return gps
