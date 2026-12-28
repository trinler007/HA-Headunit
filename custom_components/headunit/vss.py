"""Übersetzung der Telemetrie (LIVI bis 10.x) auf LIVIs API ab v11 (COVESA VSS 6.1).

Die Integration baut ihre Patches weiter im bisherigen Format ({"speedKph": 73, "gps": {...}}).
Für v11 wird jeder Patch hier aufgeteilt:

- feed: Werte, die „das Auto“ liefert, für POST /_livi/feed (Scope provide)
- sets: LIVIs eigene Signale (Seite, Taste, Lautstärke, Einheiten, Helligkeit), die nur
  per VISS-set geändert werden dürfen (Scope actuate)

Einheiten nach VSS: Strecken in m, Druck kPa bzw. hPa, Temperaturen °C, Lautstärke %.
None bzw. null löscht einen Wert in LIVI.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

V = "Vehicle."
HMI = V + "Cabin.Infotainment.HMI."
ENG = V + "Powertrain.CombustionEngine."
FUEL = V + "Powertrain.FuelSystem."
LIGHTS = V + "Body.Lights."
LOC = V + "CurrentLocation."

# Einfache Felder: Name bis 10.x -> (VSS-Pfad, Umrechnung)
SIMPLE: dict[str, tuple[str, Any]] = {
    "speedKph": (V + "Speed", float),
    "rpm": (ENG + "Speed", float),
    "parkingBrake": (V + "Chassis.ParkingBrake.IsEngaged", bool),
    "lights": (LIGHTS + "Beam.Low.IsOn", bool),
    "highBeam": (LIGHTS + "Beam.High.IsOn", bool),
    "hazards": (LIGHTS + "Hazard.IsSignaling", bool),
    "fuelPct": (FUEL + "RelativeLevel", lambda v: max(0, min(100, round(v)))),
    "rangeKm": (V + "Powertrain.Range", lambda v: max(0, round(v * 1000))),
    "odometerKm": (V + "TraveledDistance", lambda v: max(0, round(v * 1000))),
    "odometerTripKm": (V + "TripMeterReading", lambda v: max(0, round(v * 1000))),
    "ambientC": (V + "Exterior.AirTemperature", float),
    "coolantC": (ENG + "EngineCoolant.Temperature", float),
    "oilC": (ENG + "EngineOil.Temperature", float),
    "transmissionC": (V + "Powertrain.Transmission.Temperature", float),
    "iatC": (ENG + "IntakeAirTemperature", float),
    "batteryV": (V + "LowVoltageBattery.CurrentVoltage", float),
    "consumptionLPer100Km": (FUEL + "InstantConsumption", float),
    "consumptionAvgLPer100Km": (FUEL + "AverageConsumption", float),
    "fuelRateLph": (FUEL + "ConsumptionRate", float),
    "ambientLux": (V + "Exterior.Illuminance", float),
    "dimmerPct": (HMI + "Dimmer", float),
    "boostKpa": (ENG + "BoostPressure", float),
    "baroKpa": (V + "Exterior.AirPressure", lambda v: round(v * 10, 1)),   # kPa -> hPa
    "throttlePct": (ENG + "ThrottlePosition", float),
}

GEARS = {"P": 127, "D": 126, "R": -1, "N": 0}

TIRES = {
    "frontLeftKpa": "Row1.Wheel.Left", "frontRightKpa": "Row1.Wheel.Right",
    "rearLeftKpa": "Row2.Wheel.Left", "rearRightKpa": "Row2.Wheel.Right",
}
# Linkslenker: links = Fahrerseite
DOORS = {
    "frontLeft": V + "Cabin.Door.Row1.DriverSide.IsOpen",
    "frontRight": V + "Cabin.Door.Row1.PassengerSide.IsOpen",
    "rearLeft": V + "Cabin.Door.Row2.DriverSide.IsOpen",
    "rearRight": V + "Cabin.Door.Row2.PassengerSide.IsOpen",
    "hood": V + "Body.Hood.IsOpen",
    "trunk": V + "Body.Trunk.Rear.IsOpen",
}
BELTS = {
    "frontLeft": "Row1.DriverSide", "frontRight": "Row1.PassengerSide",
    "rearLeft": "Row2.DriverSide", "rearCenter": "Row2.Middle", "rearRight": "Row2.PassengerSide",
}
TT = V + "Cabin.Telltale."
TELLTALES = {
    "engine": TT + "Engine.IsOn", "coolant": TT + "Coolant.IsOn", "charging": TT + "Charging.IsOn",
    "brake": TT + "Brake.IsOn", "preheat": TT + "Preheat.IsOn", "airbag": TT + "Airbag.IsOn",
    "sideAirbag": TT + "SideAirbag.IsOn", "position": TT + "Position.IsOn",
    "choke": TT + "Choke.IsOn", "autoHighBeam": TT + "AutoHighBeam.IsOn",
    "tyrePressure": TT + "TirePressure.IsOn",
    "abs": V + "ADAS.ABS.IsError", "esc": V + "ADAS.ESC.IsError",
    "frontFog": LIGHTS + "Fog.Front.IsOn", "rearFog": LIGHTS + "Fog.Rear.IsOn",
    "parkingLamps": LIGHTS + "Parking.IsOn",
    "windscreenDefrost": V + "Cabin.HVAC.IsFrontDefrosterActive",
    "rearDefrost": V + "Cabin.HVAC.IsRearDefrosterActive",
}
# ohne Entsprechung in VSS 6.1/LIVI-Overlay: oilPressure, seatBelt, brakeWear,
# passengerAirbagOff (Gurte einzeln über seatBelts), icy

GPS = {
    "lat": LOC + "Latitude", "lng": LOC + "Longitude", "alt": LOC + "Altitude",
    "heading": LOC + "Heading", "accuracyM": LOC + "HorizontalAccuracy",
    "speedMs": LOC + "Speed", "satellites": LOC + "GNSSReceiver.SatelliteCount",
}

FUEL_TYPES = {
    "Diesel": "DIESEL", "DieselWinter": "DIESEL", "Biodiesel": "DIESEL", "HybridDiesel": "DIESEL",
    "Gasoline": "GASOLINE", "HybridGasoline": "GASOLINE", "E85": "E85", "LPG": "LPG",
    "CNG": "CNG", "LNG": "LNG", "Hydrogen": "H2", "Other": "OTHER",
}

# LIVIs eigene Signale (nur per set)
PAGE = HMI + "CurrentPage"
KEY = HMI + "Key"
VOLUME = V + "Cabin.Infotainment.Media.Volume"
BRIGHTNESS = HMI + "Brightness"
DISTANCE_UNIT = HMI + "DistanceUnit"
TEMP_UNIT = HMI + "TemperatureUnit"


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def to_vss(patch: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Patch (Format bis 10.x) -> (feed, sets) für v11."""
    feed: dict[str, Any] = {}
    sets: dict[str, Any] = {}

    for key, value in patch.items():
        if key in SIMPLE:
            path, conv = SIMPLE[key]
            if value is None:
                feed[path] = None
            elif conv is bool:
                feed[path] = bool(value)
            elif (n := _num(value)) is not None:
                feed[path] = conv(n)
        elif key == "turnSignal":
            feed[LIGHTS + "DirectionIndicator.Left.IsSignaling"] = value == "left"
            feed[LIGHTS + "DirectionIndicator.Right.IsSignaling"] = value == "right"
        elif key == "nightMode" and value is not None:
            feed[HMI + "DayNightMode"] = "NIGHT" if value else "DAY"
        elif key == "tirePressure" and isinstance(value, dict):
            for k, v in value.items():
                if k in TIRES and (n := _num(v)) is not None:
                    feed[f"{V}Chassis.Axle.{TIRES[k]}.Tire.Pressure"] = max(0, round(n))
        elif key == "doors" and isinstance(value, dict):
            feed.update({DOORS[k]: bool(v) for k, v in value.items() if k in DOORS and v is not None})
        elif key == "seatBelts" and isinstance(value, dict):
            feed.update({f"{V}Cabin.Seat.{BELTS[k]}.IsBelted": bool(v)
                         for k, v in value.items() if k in BELTS and v is not None})
        elif key == "telltales" and isinstance(value, dict):
            feed.update({TELLTALES[k]: bool(v) for k, v in value.items()
                         if k in TELLTALES and v is not None})
        elif key == "gps" and isinstance(value, dict):
            for k, v in value.items():
                if k in GPS:
                    feed[GPS[k]] = v if v is None or k != "satellites" else int(v)
            if isinstance(ts := value.get("fixTs"), (int, float)):
                feed[LOC + "Timestamp"] = (
                    dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc)
                    .isoformat(timespec="milliseconds").replace("+00:00", "Z")
                )
        elif key == "service" and isinstance(value, dict):
            # Wartung (aus HA-TravelLog): km, s; negativ = überfällig, None löscht
            for k, path, conv in (
                ("due", V + "Service.IsServiceDue", bool),
                ("distanceKm", V + "Service.DistanceToService", lambda n: round(n, 1)),
                ("timeS", V + "Service.TimeToService", lambda n: int(round(n))),
                ("oilS", ENG + "EngineOil.LifeRemaining", lambda n: int(round(n))),
            ):
                if k not in value:
                    continue
                v = value[k]
                if v is None:
                    feed[path] = None
                elif conv is bool:
                    feed[path] = bool(v)
                elif (n := _num(v)) is not None:
                    feed[path] = conv(n)
        elif key == "carType" and value in FUEL_TYPES:
            feed[FUEL + "SupportedFuelTypes"] = [FUEL_TYPES[value]]
        elif key == "units" and value in ("metric", "imperial"):
            sets[DISTANCE_UNIT] = "KILOMETERS" if value == "metric" else "MILES"
        elif key == "temperatureUnit" and value in ("c", "f"):
            sets[TEMP_UNIT] = value.upper()
        elif key == "path" and value:
            sets[PAGE] = value
        elif key == "key" and value:
            sets[KEY] = value
        elif key == "volume" and (n := _num(value)) is not None:
            sets[VOLUME] = max(0, min(100, round(n * 100)))
        elif key == "displayBrightness" and (n := _num(value)) is not None:
            sets[BRIGHTNESS] = max(0.0, min(100.0, round(n * 100, 1)))
        # language: in v11 nur lesbar (CurrentLanguage); icy u. Ä.: keine Entsprechung

    # Gang: reverse nur, wenn kein Gang mitkommt
    gear = patch.get("gear")
    sel = V + "Powertrain.Transmission.SelectedGear"
    if isinstance(gear, bool):
        pass
    elif isinstance(gear, int):
        feed[sel] = gear                              # Schaltgetriebe: -1 = R, 0 = N, 1… = Gang
    elif isinstance(gear, str) and gear.upper() in GEARS:
        feed[sel] = GEARS[gear.upper()]
    elif isinstance(gear, str) and gear.upper() == "S":
        feed[sel] = 126
        feed[V + "Powertrain.Transmission.PerformanceMode"] = "SPORT"
    elif isinstance(gear, str) and gear.upper().startswith("M") and gear[1:].isdigit():
        feed[sel] = int(gear[1:])
        feed[V + "Powertrain.Transmission.GearChangeMode"] = "MANUAL"
    elif "reverse" in patch and "gear" not in patch:
        # Rückwärtsgang aus: Gang löschen statt einen falschen zu behaupten
        feed[V + "Powertrain.Transmission.SelectedGear"] = -1 if patch["reverse"] else None
    return feed, sets
