"""Gemeinsame Geräteinformationen der Headunit-Entitäten."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .bridge import HeadunitBridge
from .const import DOMAIN


def device_info(bridge: HeadunitBridge, entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="LIVI",
        model="Headunit",
        configuration_url=bridge.telemetry_url.removesuffix("/telemetry"),
    )
