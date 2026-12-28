"""Schalter der Headunit.

- Übersteuern (Rückwärtsgang, Nachtmodus): zum Simulieren und als Übergangslösung, solange
  kein Fahrzeugsignal anliegt. Ein = Wert erzwingen, Aus = Übersteuerung aufheben.
- Fahrzeugansicht (HA-Dashboard über LIVI).
- Kameralayouts: je Layout aus camview ein Schalter. Ein = Layout zeigen und LIVIs
  Kameraseite öffnen, Aus = zurück zu Android Auto. Es ist immer höchstens eines aktiv.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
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
    entities: list[SwitchEntity] = [OverrideSwitch(bridge, entry, *o) for o in OVERRIDES]
    if bridge.agent_enabled:
        entities.append(ViewSwitch(bridge, entry))
        entities.append(RadioOverlaySwitch(bridge, entry))
        if bridge.aa_wifi.enabled:
            entities.append(AAWifiSwitch(bridge, entry))
        if bridge.vstat.enabled:
            entities.append(VehicleStatusSwitch(bridge, entry))
    async_add_entities(entities)

    if not bridge.camview_enabled:
        return
    # Layouts kommen aus camview (und sind für den Start ohne Headunit gespeichert);
    # neue Layouts ergeben neue Schalter, sobald camview sie meldet
    known: set[str] = set()

    @callback
    def add_layouts() -> None:
        new = [n for n in bridge.layouts if n not in known]
        known.update(new)
        if new:
            async_add_entities(LayoutSwitch(bridge, entry, n) for n in new)

    add_layouts()
    entry.async_on_unload(bridge.add_layout_listener(add_layouts))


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


class ViewSwitch(SwitchEntity):
    """Fahrzeugansicht (HA-Dashboard über LIVI) ein-/ausblenden."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "vehicle_view"
    _attr_icon = "mdi:view-dashboard"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_unique_id = f"{entry.entry_id}_vehicle_view"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def available(self) -> bool:
        return self.bridge.agent_available is not False

    @property
    def is_on(self) -> bool | None:
        return self.bridge.view_visible

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"url": self.bridge.view_url}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.bridge.async_view_show()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.bridge.async_view_hide()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class RadioOverlaySwitch(SwitchEntity):
    """Funk-Overlay (DMR-Verkehr aus HA-HAM-Hotspot) als Streifen über LIVI."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "radio_overlay"
    _attr_icon = "mdi:radio-handheld"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_unique_id = f"{entry.entry_id}_radio_overlay"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def available(self) -> bool:
        return self.bridge.agent_available is not False

    @property
    def is_on(self) -> bool:
        return self.bridge.radio_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Im Automatik-Modus kann der Schalter an sein, der Streifen aber gerade aus
        return {"visible": self.bridge.radio_visible, "entities": self.bridge.radio_entities()}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.bridge.async_radio_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.bridge.async_radio_set(False)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class AAWifiSwitch(SwitchEntity):
    """Android Auto über das normale WLAN: AA-Brücke halten (Server für Infotainmentsystem am Handy)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "aa_wifi"
    _attr_icon = "mdi:android-auto"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_unique_id = f"{entry.entry_id}_aa_wifi"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def available(self) -> bool:
        return self.bridge.agent_available is not False

    @property
    def is_on(self) -> bool:
        return self.bridge.aa_wifi.on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self.bridge.aa_wifi.status
        return {
            "connection": st.get("state"),
            "phone": st.get("host"),
            "since": st.get("since"),
            "error": st.get("error"),
            "sessions": st.get("sessions"),
            "phones": self.bridge.aa_wifi.hosts(),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.bridge.aa_wifi.async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.bridge.aa_wifi.async_set(False)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class VehicleStatusSwitch(SwitchEntity):
    """Fahrzeugstatus-Overlay: an = sichtbar. Aus = schließen (wie die Taste im Overlay),
    z. B. per Taster; an = zeigen, auch ohne Warnung."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "vehicle_status"
    _attr_icon = "mdi:car-door"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_unique_id = f"{entry.entry_id}_vehicle_status"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def available(self) -> bool:
        return self.bridge.agent_available is not False

    @property
    def is_on(self) -> bool:
        return self.bridge.vstat.visible

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        v = self.bridge.vstat
        return {
            "warnings": v.warnings(),
            "acknowledged": [v.label(i) for i in sorted(v.acked)],
            "error": v.last_error,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.bridge.vstat.async_show()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.bridge.vstat.async_dismiss()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class LayoutSwitch(SwitchEntity):
    """Ein Kameralayout aus camview auf LIVIs Kameraseite zeigen."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:cctv"

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, layout: str) -> None:
        self.bridge = bridge
        self.layout = layout
        self._attr_translation_key = "camera_layout"
        self._attr_translation_placeholders = {"layout": layout}
        self._attr_unique_id = f"{entry.entry_id}_layout_{layout}"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def available(self) -> bool:
        return self.bridge.camview_available is not False and self.layout in self.bridge.layouts

    @property
    def is_on(self) -> bool:
        return self.bridge.active_layout == self.layout

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"cameras": self.bridge.layouts.get(self.layout, [])}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.bridge.async_layout(self.layout)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.bridge.active_layout == self.layout:
            await self.bridge.async_layout(None)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))
