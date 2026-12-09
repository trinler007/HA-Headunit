"""Lautstärke der Headunit (Telemetriefeld "volume", 0–1)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HeadunitConfigEntry
from .bridge import HeadunitBridge
from .entity import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeadunitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([VolumeNumber(entry.runtime_data, entry)])


class VolumeNumber(NumberEntity):
    """Zuletzt gesetzte Lautstärke. LIVI meldet Änderungen am Gerät nicht zurück."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "volume"
    _attr_icon = "mdi:volume-high"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_unique_id = f"{entry.entry_id}_volume"
        self._attr_device_info = device_info(bridge, entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.bridge.available is not False

    @property
    def native_value(self) -> float | None:
        v = self.bridge.volume
        return None if v is None else round(v * 100)

    async def async_set_native_value(self, value: float) -> None:
        if not await self.bridge.async_set_volume(value / 100):
            raise HomeAssistantError(f"LIVI nicht erreichbar: {self.bridge.last_error}")
