"""Schalter zum manuellen Übersteuern (Rückwärtsgang, Nachtmodus).

Zum Simulieren und als Übergangslösung, solange kein Fahrzeugsignal anliegt:
Ein = Wert erzwingen, Aus = Übersteuerung aufheben (zugeordnete Entität gilt wieder).
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HeadunitConfigEntry
from .bridge import HeadunitBridge
from .entity import device_info

OVERRIDES: tuple[tuple[str, str, str], ...] = (
    # (LIVI-Feld, translation_key, Icon)
    ("reverse", "reverse_override", "mdi:car-back"),
    ("nightMode", "night_mode_override", "mdi:weather-night"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeadunitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    async_add_entities(OverrideSwitch(bridge, entry, *o) for o in OVERRIDES)


class OverrideSwitch(SwitchEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, key: str, tkey: str, icon: str
    ) -> None:
        self.bridge = bridge
        self.key = key
        self._attr_translation_key = tkey
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_{tkey}"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def is_on(self) -> bool:
        return self.bridge.overrides.get(self.key) is True

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"field": self.key, "effective": self.bridge.effective(self.key)}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.bridge.async_set_override(self.key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.bridge.async_set_override(self.key, None)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))
