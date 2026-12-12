"""Gesundheitswerte der Headunit (vom Agent, GET /health, alle 30 s)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta, datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfInformation,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HeadunitConfigEntry
from .bridge import HeadunitBridge
from .entity import device_info


def path(*keys: str) -> Callable[[dict[str, Any]], Any]:
    def get(d: dict[str, Any]) -> Any:
        for k in keys:
            if not isinstance(d, dict):
                return None
            d = d.get(k)
        return d
    return get


@dataclass(frozen=True, kw_only=True)
class HealthDescription(SensorEntityDescription):
    value: Callable[[dict[str, Any]], Any]


def _boot(d: dict[str, Any]) -> datetime | None:
    ts = d.get("boot_time")
    return datetime.fromtimestamp(ts, timezone.utc) if isinstance(ts, (int, float)) else None


PCT = {"native_unit_of_measurement": PERCENTAGE, "state_class": SensorStateClass.MEASUREMENT}
TEMP = {
    "native_unit_of_measurement": UnitOfTemperature.CELSIUS,
    "device_class": SensorDeviceClass.TEMPERATURE,
    "state_class": SensorStateClass.MEASUREMENT,
}

SENSORS: tuple[HealthDescription, ...] = (
    HealthDescription(key="cpu", translation_key="cpu", icon="mdi:cpu-64-bit",
                      value=path("cpu", "percent"), suggested_display_precision=0, **PCT),
    HealthDescription(key="cpu_temp", translation_key="cpu_temp",
                      value=path("cpu", "temp_c"), suggested_display_precision=0, **TEMP),
    HealthDescription(key="load", translation_key="load", icon="mdi:gauge",
                      state_class=SensorStateClass.MEASUREMENT, value=path("cpu", "load1"),
                      suggested_display_precision=2),
    HealthDescription(key="memory", translation_key="memory", icon="mdi:memory",
                      value=path("memory", "percent"), suggested_display_precision=0, **PCT),
    HealthDescription(key="disk", translation_key="disk", icon="mdi:harddisk",
                      value=path("disk", "percent"), suggested_display_precision=0, **PCT),
    HealthDescription(key="disk_free", translation_key="disk_free",
                      native_unit_of_measurement=UnitOfInformation.BYTES,
                      suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
                      device_class=SensorDeviceClass.DATA_SIZE,
                      state_class=SensorStateClass.MEASUREMENT,
                      suggested_display_precision=1, value=path("disk", "free")),
    HealthDescription(key="boot", translation_key="boot", device_class=SensorDeviceClass.TIMESTAMP,
                      value=_boot),
    HealthDescription(key="ssd_temp", translation_key="ssd_temp",
                      value=path("smart", "temp_c"), entity_registry_enabled_default=True, **TEMP),
    HealthDescription(key="ssd_wear", translation_key="ssd_wear", icon="mdi:harddisk-remove",
                      value=path("smart", "wear_percent"), **PCT),
    HealthDescription(key="ssd_hours", translation_key="ssd_hours", icon="mdi:timer-outline",
                      native_unit_of_measurement=UnitOfTime.HOURS,
                      device_class=SensorDeviceClass.DURATION,
                      state_class=SensorStateClass.TOTAL_INCREASING,
                      value=path("smart", "power_on_hours")),
)


SCAN_INTERVAL = timedelta(seconds=5)


class UpdatesSensor(SensorEntity):
    """Wartung: ausstehende OS-Updates und letzte Prüfung (bleiben ohne Verbindung stehen)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, key: str) -> None:
        self.bridge = bridge
        self.key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info(bridge, entry)
        if key == "os_updates":
            self._attr_icon = "mdi:package-up"
            self._attr_state_class = SensorStateClass.MEASUREMENT
        else:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return bool(self.bridge.updates)

    @property
    def native_value(self) -> Any:
        u = self.bridge.updates or {}
        if self.key == "os_updates":
            return (u.get("os") or {}).get("count")
        ts = u.get("checked")
        return datetime.fromtimestamp(ts, timezone.utc) if isinstance(ts, (int, float)) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.key != "os_updates":
            return None
        os_ = (self.bridge.updates or {}).get("os") or {}
        return {"security": os_.get("security"), "kernel": os_.get("kernel"),
                "packages": [p.get("name") for p in os_.get("packages") or []]}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class GpsSensor(SensorEntity):
    """Diagnose: woher die Position kommt und wie oft sie an LIVI geht.

    Wird alle 5 s abgefragt; die schnell wechselnden Attribute landen nicht im Recorder.
    """

    _attr_has_entity_name = True
    _attr_should_poll = True
    _attr_translation_key = "gps"
    _attr_icon = "mdi:crosshairs-gps"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["teltonika", "tracker", "none"]
    _unrecorded_attributes = frozenset({
        "source_age_s", "last_sent_age_s", "lat", "lng", "accuracy_m", "satellites",
        "speed_ms", "teltonika_fixes", "tracker_updates", "sent", "repeats",
        "push_last_ms", "push_max_ms", "push_merged", "push_timeouts", "push_waiting",
    })

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_unique_id = f"{entry.entry_id}_gps"
        self._attr_device_info = device_info(bridge, entry)
        self._diag: dict[str, Any] = {}

    async def async_update(self) -> None:
        self._diag = self.bridge.gps_diagnostics()

    @property
    def native_value(self) -> str | None:
        return self._diag.get("source")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {k: v for k, v in self._diag.items() if k != "source"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeadunitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    async_add_entities([GpsSensor(bridge, entry)], update_before_add=True)
    if bridge.agent_enabled:
        async_add_entities(HealthSensor(bridge, entry, d) for d in SENSORS)
        async_add_entities(UpdatesSensor(bridge, entry, k) for k in ("os_updates", "updates_checked"))


class HealthSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: HealthDescription

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry,
                 description: HealthDescription) -> None:
        self.bridge = bridge
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_health_{description.key}"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def available(self) -> bool:
        return self.bridge.health is not None and self.native_value is not None

    @property
    def native_value(self) -> Any:
        if self.bridge.health is None:
            return None
        return self.entity_description.value(self.bridge.health)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))
