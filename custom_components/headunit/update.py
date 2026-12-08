"""Updates der Headunit: Betriebssystem, LIVI und Headunit-Software (über den Agent).

Der letzte bekannte Stand bleibt stehen, wenn die Headunit aus oder nicht erreichbar ist;
installieren lässt sich dann nichts.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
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
    bridge = entry.runtime_data
    if bridge.agent_enabled:
        async_add_entities(
            [OsUpdate(bridge, entry), LiviUpdate(bridge, entry), HeadunitUpdate(bridge, entry)]
        )


class _Base(UpdateEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
    target = ""

    def __init__(self, bridge: HeadunitBridge, entry: HeadunitConfigEntry) -> None:
        self.bridge = bridge
        self._attr_translation_key = f"update_{self.target}"
        self._attr_unique_id = f"{entry.entry_id}_update_{self.target}"
        self._attr_device_info = device_info(bridge, entry)

    @property
    def _data(self) -> dict[str, Any]:
        return (self.bridge.updates or {}).get(self.target) or {}

    @property
    def available(self) -> bool:
        return bool(self.bridge.updates) and self.installed_version is not None

    @property
    def in_progress(self) -> bool:
        return self.bridge.update_running(self.target)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        job = self.bridge.update_job or {}
        attrs: dict[str, Any] = {"checked": (self.bridge.updates or {}).get("checked"),
                                 "reachable": bool(self.bridge.agent_available)}
        if job.get("target") == self.target:
            attrs.update(last_run=job.get("state"), last_run_finished=job.get("finished"),
                         last_run_log=job.get("log_tail"))
        return attrs

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        try:
            await self.bridge.async_update_run(self.target)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.add_listener(self.async_write_ha_state))


class OsUpdate(_Base):
    """Debian-Pakete. Version = Debian-Stand, „+N“ = ausstehende Pakete."""

    target = "os"

    @property
    def installed_version(self) -> str | None:
        return self._data.get("version")

    @property
    def latest_version(self) -> str | None:
        v, n = self._data.get("version"), self._data.get("count") or 0
        return v if not n or v is None else f"{v} (+{n})"

    @property
    def release_summary(self) -> str | None:
        pkgs = self._data.get("packages") or []
        if not pkgs:
            return None
        sec = self._data.get("security") or 0
        head = f"{len(pkgs)} Pakete" + (f", davon {sec} Sicherheitsupdates" if sec else "")
        names = ", ".join(p["name"] for p in pkgs[:25])
        return f"{head}: {names}" + (" …" if len(pkgs) > 25 else "")


class LiviUpdate(_Base):
    target = "livi"
    _attr_release_url = "https://github.com/f-io/LIVI/releases"

    @property
    def installed_version(self) -> str | None:
        return self._data.get("installed")

    @property
    def latest_version(self) -> str | None:
        return self._data.get("latest") or self.installed_version


class HeadunitUpdate(_Base):
    """Headunit-Software (Repo + deploy.sh --pull)."""

    target = "headunit"

    @property
    def installed_version(self) -> str | None:
        return self._data.get("installed")

    @property
    def latest_version(self) -> str | None:
        return self._data.get("latest") or self.installed_version

    @property
    def release_summary(self) -> str | None:
        n = self._data.get("behind") or 0
        return f"{n} neue Commits" if n else None
