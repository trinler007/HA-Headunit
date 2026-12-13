"""Erreichbarkeit von LIVI, camview und Agent; Zustand von Diensten und SSD."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HeadunitConfigEntry
from .bridge import HeadunitBridge
from .entity import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeadunitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    entities: list[BinarySensorEntity] = [LiviConnected(bridge, entry)]
    if bridge.camview_enabled:
        entities.append(CamviewConnected(bridge, entry))
    if bridge.agent_enabled:
        entities += [AgentConnected(bridge, entry), ServicesProblem(bridge, entry),
                     SmartProblem(bridge, entry), RebootRequired(bridge, entry)]
    async_add_entities(entities)


class _Base(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_device_info = device_info(bridge, entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class LiviConnected(_Base):
    _attr_translation_key = "livi_connected"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry)
        self._attr_unique_id = f"{entry.entry_id}_livi_connected"

    @property
    def is_on(self) -> bool | None:
        return self.bridge.available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "url": self.bridge.telemetry_url,
            "api": self.bridge.api,
            "api_error": self.bridge.api_error,
            "last_push": self.bridge.last_push.isoformat() if self.bridge.last_push else None,
            "last_error": self.bridge.last_error,
        }


class CamviewConnected(_Base):
    _attr_translation_key = "camview_connected"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry)
        self._attr_unique_id = f"{entry.entry_id}_camview_connected"

    @property
    def is_on(self) -> bool | None:
        return self.bridge.camview_available


class AgentConnected(_Base):
    _attr_translation_key = "agent_connected"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry)
        self._attr_unique_id = f"{entry.entry_id}_agent_connected"

    @property
    def is_on(self) -> bool | None:
        return self.bridge.agent_available


class _Problem(_Base):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, key: str) -> None:
        super().__init__(bridge, entry)
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"


class ServicesProblem(_Problem):
    """An, wenn ein überwachter Dienst nicht läuft oder ein LIVI-Prozess fehlt."""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry, "services_problem")

    @property
    def available(self) -> bool:
        return self.bridge.health is not None

    def _failed(self) -> list[str]:
        h = self.bridge.health or {}
        bad = [n for n, st in (h.get("services") or {}).items() if st != "active"]
        bad += [n for n, up in (h.get("processes") or {}).items() if not up]
        return bad

    @property
    def is_on(self) -> bool | None:
        return bool(self._failed()) if self.bridge.health is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        h = self.bridge.health or {}
        return {"failed": self._failed(), "services": h.get("services"),
                "processes": h.get("processes")}


class SmartProblem(_Problem):
    """An, wenn SMART den Datenträger nicht mehr als in Ordnung meldet."""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry, "smart_problem")

    @property
    def _smart(self) -> dict[str, Any] | None:
        return (self.bridge.health or {}).get("smart")

    @property
    def available(self) -> bool:
        return bool(self._smart) and self._smart.get("passed") is not None

    @property
    def is_on(self) -> bool | None:
        return None if not self.available else not self._smart["passed"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict(self._smart or {})


class RebootRequired(_Base):
    """Neustart nötig (neuer Kernel bzw. Debian-Markierung); bleibt ohne Verbindung stehen."""

    _attr_device_class = None
    _attr_icon = "mdi:restart-alert"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry)
        self._attr_translation_key = "reboot_required"
        self._attr_unique_id = f"{entry.entry_id}_reboot_required"

    @property
    def available(self) -> bool:
        return bool(self.bridge.updates)

    @property
    def is_on(self) -> bool | None:
        return bool((self.bridge.updates or {}).get("reboot_required"))
