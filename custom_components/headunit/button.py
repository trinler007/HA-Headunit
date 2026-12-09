"""Tasten: Bedientasten an LIVI/Android Auto, Lautstärke, Herunterfahren, Neustart, WOL."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HeadunitConfigEntry
from .bridge import HeadunitBridge
from .const import KEY_BUTTONS
from .entity import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeadunitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    entities: list[ButtonEntity] = [KeyButton(bridge, entry, key, icon) for key, icon in KEY_BUTTONS]
    entities += [
        VolumeButton(bridge, entry, True),
        VolumeButton(bridge, entry, False),
    ]
    if bridge.agent_enabled:
        entities += [
            PowerButton(bridge, entry, "poweroff", "shutdown", "mdi:power"),
            PowerButton(bridge, entry, "reboot", "reboot", "mdi:restart", ButtonDeviceClass.RESTART),
            WakeButton(bridge, entry),
            CheckUpdatesButton(bridge, entry),
        ]
    async_add_entities(entities)


class _Base(ButtonEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, tkey: str, icon: str) -> None:
        self.bridge = bridge
        self._attr_translation_key = tkey
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_{tkey}"
        self._attr_device_info = device_info(bridge, entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class PowerButton(_Base):
    """Herunterfahren bzw. Neustart über den Agent (sudo livi-power.sh)."""

    def __init__(
        self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, action: str, tkey: str,
        icon: str, device_class: ButtonDeviceClass | None = None,
    ) -> None:
        super().__init__(bridge, entry, tkey, icon)
        self.action = action
        self._attr_device_class = device_class

    @property
    def available(self) -> bool:
        return self.bridge.agent_available is True

    async def async_press(self) -> None:
        try:
            ok = await self.bridge.async_power(self.action)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        if not ok:
            raise HomeAssistantError("Agent nicht erreichbar")


class WakeButton(_Base):
    """Einschalten per Wake-on-LAN (MAC vom Agent gelernt oder in den Optionen eingetragen)."""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry, "wake", "mdi:power-on")

    @property
    def available(self) -> bool:
        return bool(self.bridge.wol_mac)

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"mac": self.bridge.wol_mac}

    async def async_press(self) -> None:
        try:
            await self.bridge.async_wake()
        except (ValueError, OSError) as err:
            raise HomeAssistantError(f"Wake-on-LAN fehlgeschlagen: {err}") from err


class CheckUpdatesButton(_Base):
    """Sofort nach Updates suchen (sonst alle 6 h auf der Headunit)."""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        super().__init__(bridge, entry, "check_updates", "mdi:update")

    @property
    def available(self) -> bool:
        return self.bridge.agent_available is True

    async def async_press(self) -> None:
        try:
            await self.bridge.async_update_run("check")
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err


class KeyButton(_Base):
    """Bedientaste (Telemetriefeld "key"); mit Android Auto im Vordergrund geht sie ans Handy."""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, key: str, icon: str) -> None:
        super().__init__(bridge, entry, f"key_{key.lower()}", icon)
        self.key = key

    @property
    def available(self) -> bool:
        return self.bridge.available is not False

    async def async_press(self) -> None:
        if not await self.bridge.async_press_key(self.key):
            raise HomeAssistantError(f"LIVI nicht erreichbar: {self.bridge.last_error}")


class VolumeButton(_Base):
    """Lautstärke in 5-%-Schritten, ausgehend vom zuletzt gesetzten Wert."""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry, up: bool) -> None:
        super().__init__(
            bridge, entry, "volume_up" if up else "volume_down",
            "mdi:volume-plus" if up else "mdi:volume-minus",
        )
        self.up = up

    @property
    def available(self) -> bool:
        return self.bridge.available is not False

    async def async_press(self) -> None:
        if not await self.bridge.async_volume_step(self.up):
            raise HomeAssistantError(f"LIVI nicht erreichbar: {self.bridge.last_error}")
