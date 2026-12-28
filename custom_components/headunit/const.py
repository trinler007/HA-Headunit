"""Konstanten der Headunit-Integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

DOMAIN: Final = "headunit"

CONF_TELEMETRY_PORT: Final = "telemetry_port"
CONF_CAMVIEW_ENABLED: Final = "camview_enabled"
CONF_CAMVIEW_PORT: Final = "camview_port"
CONF_CAMVIEW_TOKEN: Final = "camview_token"
CONF_AGENT_ENABLED: Final = "agent_enabled"
CONF_AGENT_PORT: Final = "agent_port"
CONF_AGENT_TOKEN: Final = "agent_token"
CONF_VIEW_PATH: Final = "view_path"
DEFAULT_AGENT_PORT: Final = 8090
DEFAULT_VIEW_PATH: Final = "/lovelace/0"
# Wake-on-LAN (Einschalten nach Herunterfahren); MAC lernt die Integration vom Agent
CONF_WOL_MAC: Final = "wol_mac"
CONF_WOL_BROADCAST: Final = "wol_broadcast"
DEFAULT_WOL_BROADCAST: Final = "255.255.255.255"
WOL_PORT: Final = 9
# LIVI-Seiten (Telemetriefeld "path"): Kameraseite und zurück zu Android Auto
LIVI_CAMERA_PAGE: Final = "/camera"
LIVI_RETURN_PAGE: Final = "/projection"
# Platzhalter, damit LIVI "/camera" erneut als Wechsel erkennt (öffnet nur bei Änderung)
LIVI_PATH_RESET: Final = "/-"
CONF_REVERSE_CAMERA: Final = "reverse_camera"
CONF_REVERSE_LAYOUT: Final = "reverse_layout"
CONF_REVERSE_HIDE_DELAY: Final = "reverse_hide_delay"
CONF_GPS_TRACKER: Final = "gps_tracker"
CONF_GPS_ALTITUDE: Final = "gps_altitude"
CONF_GPS_SPEED: Final = "gps_speed"
CONF_GPS_HEADING: Final = "gps_heading"
CONF_GPS_ACCURACY: Final = "gps_accuracy"
# Position direkt aus HA-Teltonika (Dispatcher-Signal je NMEA-Fix, ohne Entitäten/Recorder)
CONF_GPS_TELTONIKA: Final = "gps_teltonika"
# Ausrichtung (geografisch, ° von Nord) aus eigenem Sensor: ersetzt im Stand den GPS-Kurs
CONF_GPS_COMPASS: Final = "gps_compass"
HEADING_MIN_SPEED_MS: Final = 2.0
SIGNAL_TELTONIKA_GPS: Final = "teltonika_gps_fix"
# Letzte Position im Sekundentakt wiederholen: LIVI gibt nur geänderte Positionen an
# Android Auto weiter; ohne Wiederholung hält das Handy die Fahrzeugposition im Stand
# für veraltet und springt auf sein eigenes GPS
CONF_GPS_REPEAT: Final = "gps_repeat"
GPS_REPEAT_S: Final = 1.0
GPS_STALE_S: Final = 10.0
HDOP_TO_M: Final = 5.0          # grobe Umrechnung HDOP -> Genauigkeit in Metern
DEFAULT_GPS_ACCURACY_M: Final = 10.0

# Feste Angaben zum Fahrzeug (Optionen "Allgemein")
CONF_CAR_TYPE: Final = "car_type"
CONF_UNITS: Final = "units"
CONF_TEMP_UNIT: Final = "temperature_unit"
CONF_LANGUAGE: Final = "language"
# Option (Übersetzungsschlüssel, nur a-z0-9_) -> LIVI-Wert
CAR_TYPES: Final = {
    "diesel": "Diesel",
    "diesel_winter": "DieselWinter",
    "biodiesel": "Biodiesel",
    "gasoline": "Gasoline",
    "e85": "E85",
    "lpg": "LPG",
    "cng": "CNG",
    "lng": "LNG",
    "electric": "Electric",
    "hydrogen": "Hydrogen",
    "hybrid_gasoline": "HybridGasoline",
    "hybrid_diesel": "HybridDiesel",
    "other": "Other",
}
STATIC_FIELDS: Final = (
    (CONF_CAR_TYPE, "carType"),
    (CONF_UNITS, "units"),
    (CONF_TEMP_UNIT, "temperatureUnit"),
    (CONF_LANGUAGE, "language"),
)

# Tasten (Telemetriefeld "key"): bei Android Auto im Vordergrund gehen sie ans Handy
KEYS: Final = (
    "up", "down", "left", "right", "selectUp", "selectDown", "back",
    "knobLeft", "knobRight", "knobUp", "knobDown", "home", "cycleSession",
    "clusterLayout", "clusterContent", "zoomIn", "zoomOut",
    "playPause", "play", "pause", "next", "prev",
    "acceptPhone", "rejectPhone",
    "phoneKey0", "phoneKey1", "phoneKey2", "phoneKey3", "phoneKey4", "phoneKey5",
    "phoneKey6", "phoneKey7", "phoneKey8", "phoneKey9", "phoneKeyStar", "phoneKeyHash",
    "phoneKeyHookSwitch", "voiceAssistant", "voiceAssistantRelease",
)
# Tasten, die als Button-Entitäten angelegt werden (Rest über headunit.press_key)
KEY_BUTTONS: Final = (
    ("playPause", "mdi:play-pause"), ("next", "mdi:skip-next"), ("prev", "mdi:skip-previous"),
    ("voiceAssistant", "mdi:microphone"), ("acceptPhone", "mdi:phone"),
    ("rejectPhone", "mdi:phone-hangup"), ("home", "mdi:home"), ("back", "mdi:arrow-left"),
    ("cycleSession", "mdi:cellphone-arrow-down"),
)
VOLUME_STEP: Final = 0.05

DEFAULT_TELEMETRY_PORT: Final = 4000
DEFAULT_CAMVIEW_PORT: Final = 8088
DEFAULT_REVERSE_LAYOUT: Final = "reverse"
DEFAULT_REVERSE_HIDE_DELAY: Final = 3

# Änderungen innerhalb dieses Fensters werden zu einem Push zusammengefasst
PUSH_COALESCE_S: Final = 0.2
# Vollständiger Stand in diesem Takt: hält LIVI nach Neustart aktuell und
# dient als Erreichbarkeitsprüfung
SNAPSHOT_INTERVAL_S: Final = 30
HTTP_TIMEOUT_S: Final = 3


@dataclass(frozen=True, slots=True)
class Field:
    """Ein LIVI-Telemetriefeld und wie ein HA-Zustand dorthin übersetzt wird."""

    key: str          # Name im LIVI-JSON
    kind: str         # bool | speed | temp | pct | distance | voltage | gear | number
    domains: tuple[str, ...] = ("sensor", "binary_sensor", "input_number", "input_boolean")


# Reihenfolge = Reihenfolge im Optionsdialog
FIELDS: Final[tuple[Field, ...]] = (
    Field("speedKph", "speed", ("sensor", "input_number")),
    Field("reverse", "bool", ("binary_sensor", "input_boolean", "switch")),
    Field("gear", "gear", ("sensor", "select", "input_select")),
    Field("parkingBrake", "bool", ("binary_sensor", "input_boolean", "switch")),
    Field("lights", "bool", ("binary_sensor", "light", "switch", "input_boolean")),
    Field("highBeam", "bool", ("binary_sensor", "light", "switch", "input_boolean")),
    Field("hazards", "bool", ("binary_sensor", "switch", "input_boolean")),
    Field("nightMode", "bool", ("binary_sensor", "input_boolean", "sun")),
    Field("fuelPct", "pct", ("sensor", "input_number")),
    Field("rangeKm", "distance", ("sensor", "input_number")),
    Field("odometerKm", "distance", ("sensor", "input_number")),
    Field("ambientC", "temp", ("sensor", "input_number")),
    Field("coolantC", "temp", ("sensor", "input_number")),
    Field("batteryV", "voltage", ("sensor", "input_number")),
    Field("rpm", "number", ("sensor", "input_number")),
    Field("turnSignal", "turn", ("sensor", "select", "input_select")),
    Field("oilC", "temp", ("sensor", "input_number")),
    Field("transmissionC", "temp", ("sensor", "input_number")),
    Field("odometerTripKm", "distance", ("sensor", "input_number")),
    Field("consumptionLPer100Km", "number", ("sensor", "input_number")),
    Field("consumptionAvgLPer100Km", "number", ("sensor", "input_number")),
    Field("fuelRateLph", "number", ("sensor", "input_number")),
    Field("ambientLux", "number", ("sensor", "input_number")),
    Field("dimmerPct", "pct", ("sensor", "input_number", "number")),
    Field("displayBrightness", "ratio", ("sensor", "input_number", "number", "light")),
    Field("iatC", "temp", ("sensor", "input_number")),
    Field("icy", "bool", ("binary_sensor", "input_boolean")),
    Field("boostKpa", "pressure", ("sensor", "input_number")),
    Field("baroKpa", "pressure", ("sensor", "input_number")),
    Field("throttlePct", "pct", ("sensor", "input_number")),
)

GPS_KEYS: Final = (
    CONF_GPS_TRACKER,
    CONF_GPS_ALTITUDE,
    CONF_GPS_SPEED,
    CONF_GPS_HEADING,
    CONF_GPS_ACCURACY,
)

# Verschachtelte LIVI-Felder: LIVI führt diese Blöcke Feld für Feld zusammen.
# (Option, LIVI-Block, LIVI-Feld, Art)
TIRES: Final = (
    ("tire_fl", "tirePressure", "frontLeftKpa", "pressure"),
    ("tire_fr", "tirePressure", "frontRightKpa", "pressure"),
    ("tire_rl", "tirePressure", "rearLeftKpa", "pressure"),
    ("tire_rr", "tirePressure", "rearRightKpa", "pressure"),
)
CONF_TIRE_WARNING: Final = "tire_warning"
CONF_TIRE_MIN: Final = "tire_min_bar"
CONF_TIRE_MAX: Final = "tire_max_bar"

# Warnleuchten im LIVI-Dashboard (telltales) – Auswahl, die in einem Lkw/Wohnmobil sinnvoll ist
TELLTALES: Final = (
    "engine", "oilPressure", "coolant", "charging", "brake", "brakeWear", "abs", "esc",
    "preheat", "seatBelt", "airbag", "sideAirbag", "passengerAirbagOff", "position",
    "parkingLamps", "frontFog", "rearFog", "autoHighBeam", "windscreenDefrost",
    "rearDefrost", "choke",
)
# Türen und Gurte: (Option, LIVI-Block, LIVI-Feld, Art)
DOORS: Final = (
    ("door_fl", "doors", "frontLeft", "bool"),
    ("door_fr", "doors", "frontRight", "bool"),
    ("door_rl", "doors", "rearLeft", "bool"),
    ("door_rr", "doors", "rearRight", "bool"),
    ("door_hood", "doors", "hood", "bool"),
    ("door_trunk", "doors", "trunk", "bool"),
)
BELTS: Final = (
    ("belt_fl", "seatBelts", "frontLeft", "bool"),
    ("belt_fr", "seatBelts", "frontRight", "bool"),
    ("belt_rl", "seatBelts", "rearLeft", "bool"),
    ("belt_rc", "seatBelts", "rearCenter", "bool"),
    ("belt_rr", "seatBelts", "rearRight", "bool"),
)
NESTED: Final = TIRES + DOORS + BELTS + tuple(
    (f"telltale_{t}", "telltales", t, "bool") for t in TELLTALES
)

SERVICE_PUSH: Final = "push_telemetry"
SERVICE_CAMERA_SHOW: Final = "camera_show"
SERVICE_CAMERA_HIDE: Final = "camera_hide"
SERVICE_NOTIFY: Final = "notify"
SERVICE_VIEW_SHOW: Final = "view_show"
SERVICE_VIEW_HIDE: Final = "view_hide"
SERVICE_PRESS_KEY: Final = "press_key"
SERVICE_SET_VOLUME: Final = "set_volume"

# Funk-Overlay (Agent POST /overlay) mit Daten aus HA-HAM-Hotspot
CONF_RADIO_PREFIX: Final = "radio_prefix"
CONF_RADIO_POSITION: Final = "radio_position"
CONF_RADIO_OPACITY: Final = "radio_opacity"
CONF_RADIO_AUTO: Final = "radio_auto"
CONF_RADIO_HOLD: Final = "radio_hold"
CONF_RADIO_WIDTH: Final = "radio_width"
DEFAULT_RADIO_PREFIX: Final = "sensor.dmr_hotspot"
DEFAULT_RADIO_POSITION: Final = "top"
DEFAULT_RADIO_OPACITY: Final = 0.75
DEFAULT_RADIO_HOLD: Final = 15
DEFAULT_RADIO_WIDTH: Final = 100
RADIO_POSITIONS: Final = ("top", "bottom")
# Attribute eines Rufs, die an den Agent gehen
RADIO_FIELDS: Final = (
    "callsign", "name", "country", "country_code", "talkgroup", "talkgroup_id",
    "talkgroup_name", "duration",
    "ber", "loss", "timestamp", "source",
)

# LIVI-API: bis 10.x HTTP-Telemetrie (Port 4000), ab v11 VISS/HTTPS (Port 6443)
CONF_LIVI_API: Final = "livi_api"            # auto | v10 | v11
CONF_LIVI_TOKEN: Final = "livi_token"        # nur ohne Agent: Token mit provide + actuate
CONF_LIVI_PIN: Final = "livi_pin"            # nur ohne Agent: sha256//…
LIVI_APIS: Final = ("auto", "v10", "v11")
API_RECHECK_S: Final = 60                    # bei Nichterreichbarkeit Zugang neu prüfen
API_REFRESH_S: Final = 6 * 3600              # Zugangsdaten vom Agent regelmäßig auffrischen

# Steuerpanel (Agent, seitlich über der Kameraseite), z. B. Entsorgung
CONF_PANEL_LAYOUT: Final = "panel_layout"            # camview-Layout, mit dem das Panel erscheint
CONF_PANEL_TITLE: Final = "panel_title"
CONF_PANEL_LEVEL: Final = "panel_level"              # Füllstand (%), groß
CONF_PANEL_LEVEL_LABEL: Final = "panel_level_label"
CONF_PANEL_WARN: Final = "panel_warn"                # ab diesem Füllstand rot
CONF_PANEL_VALVE: Final = "panel_valve"              # valve.* oder switch.* (Ventilstellung vorwählen)
CONF_PANEL_VALVE_LABEL: Final = "panel_valve_label"
CONF_PANEL_POWER: Final = "panel_power"              # switch.* (Stromversorgung der Ventile)
CONF_PANEL_POWER_LABEL: Final = "panel_power_label"
CONF_PANEL_POWER_OFF: Final = "panel_power_off"      # Strom nach so vielen s wieder aus (0 = nie)
CONF_PANEL_INFO: Final = "panel_info"                # weitere Anzeigen (nur lesend)
CONF_PANEL_SIDE: Final = "panel_side"                # right | left
CONF_PANEL_LOCK_SPEED: Final = "panel_lock_speed"    # ab dieser Geschwindigkeit gesperrt (0 = nie)
CONF_PANEL_CALLBACK: Final = "panel_callback"        # HA-Adresse für Rückmeldungen (leer = automatisch)
DEFAULT_PANEL_LAYOUT: Final = "entsorgen"
DEFAULT_PANEL_TITLE: Final = "Entsorgung"
DEFAULT_PANEL_LEVEL_LABEL: Final = "Grauwasser"
DEFAULT_PANEL_VALVE_LABEL: Final = "Ablassventil"
DEFAULT_PANEL_POWER_LABEL: Final = "Ventilantrieb"
DEFAULT_PANEL_WARN: Final = 85
DEFAULT_PANEL_LOCK_SPEED: Final = 3
PANEL_SIDES: Final = ("right", "left")

# Android Auto über das normale WLAN: AA-Brücke im Agent (Server für Infotainmentsystem am Handy)
CONF_AAW_PHONES: Final = "aaw_phones"        # Sensoren mit der WLAN-IP der Handys (Companion-App)
CONF_AAW_PORT: Final = "aaw_port"
DEFAULT_AAW_PORT: Final = 5277
AAW_RETRY_S: Final = 10                      # so oft versucht HA zu verbinden, solange der Schalter an ist

# Fahrzeugstatus-Overlay (Agent): Draufsicht mit offenen Türen, Klappen, Fenstern, Schlössern,
# Landstrom. Die Elemente (Geometrie) liefert der Agent (GET /vehicle/layout).
CONF_VSTAT_MAP: Final = "vstat_map"          # Element-id -> entity_id
CONF_VSTAT_INVERT: Final = "vstat_invert"    # Entitäten, deren „an“ hier „in Ordnung“ heißt
CONF_VSTAT_SIDE: Final = "vstat_side"        # right | left
VSTAT_COALESCE_S: Final = 0.3                # Änderungen kurz sammeln (mehrere Türen auf einmal)

# Wartung an LIVI (Settings → Car → Maintenance) aus HA-TravelLog-Aufgaben
CONF_SERVICE_TASKS: Final = "service_tasks"  # Aufgaben-Sensoren, die als Fahrzeugwartung zählen
CONF_SERVICE_OIL: Final = "service_oil"      # Aufgabe Motoröl (Restzeit -> EngineOil.LifeRemaining)
