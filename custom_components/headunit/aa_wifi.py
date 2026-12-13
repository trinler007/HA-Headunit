"""Android Auto über das normale WLAN (AA-Brücke im Agent).

Wireless Android Auto über Bluetooth lässt das Handy dem Hotspot der Headunit nur als lokales
Netz ohne Internet beitreten. Stattdessen bleibt das Handy im normalen Fahrzeug-WLAN und
startet in den Android-Auto-Entwicklereinstellungen den „Server für Infotainmentsystem“
(TCP 5277). Der Agent verbindet dann Handy und LIVI (POST /aa-bridge).

Der Schalter heißt „halten“: Solange er an ist, versucht HA alle AAW_RETRY_S Sekunden zu
verbinden, wenn keine Brücke steht und ein Handy eine WLAN-IP meldet (bei IP-Änderung sofort).
Die Handy-IP kommt aus den Sensoren der HA-Companion-App (WLAN-IP-Adresse).
"""

from __future__ import annotations

import ipaddress
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .const import AAW_RETRY_S, CONF_AAW_PHONES, CONF_AAW_PORT, DEFAULT_AAW_PORT

if TYPE_CHECKING:
    from .bridge import HeadunitBridge

_LOGGER = logging.getLogger(__name__)


def _ip(value: Any) -> str | None:
    try:
        ip = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return None
    if ip.is_unspecified or ip.is_loopback or ip.is_link_local:
        return None
    return str(ip)


class AAWifi:
    def __init__(self, hass: HomeAssistant, bridge: HeadunitBridge) -> None:
        self.hass = hass
        self.bridge = bridge
        self.on = False                # aus dem Speicher in async_start (learned ist dann geladen)
        self.status: dict[str, Any] = {"state": "idle"}
        self._busy = False
        self._unsubs: list[CALLBACK_TYPE] = []

    @property
    def phones(self) -> list[str]:
        return list(self.bridge._opts.get(CONF_AAW_PHONES) or [])

    @property
    def enabled(self) -> bool:
        return self.bridge.agent_enabled and bool(self.phones)

    def hosts(self) -> list[str]:
        out = []
        for eid in self.phones:
            st = self.hass.states.get(eid)
            if st and (ip := _ip(st.state)) and ip not in out:
                out.append(ip)
        return out

    @property
    def connected(self) -> bool:
        return self.status.get("state") == "connected"

    # --- Start/Stopp --------------------------------------------------------------------
    async def async_start(self) -> None:
        self.on = bool(self.bridge.learned.get("aaw_on", False))
        if not self.enabled:
            return
        self._unsubs.append(async_track_state_change_event(self.hass, self.phones, self._on_ip))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, timedelta(seconds=AAW_RETRY_S)))
        if self.on:
            self.hass.async_create_task(self.async_try())

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    # --- Zustand ---------------------------------------------------------------------------
    @callback
    def update(self, status: dict[str, Any] | None) -> None:
        """Stand aus der Agent-Antwort (POST /aa-bridge oder GET /status)."""
        if not isinstance(status, dict) or status == self.status:
            return
        self.status = status
        self.bridge._notify()

    async def async_set(self, on: bool) -> None:
        self.on = on
        self.bridge._learn("aaw_on", on)
        self.bridge._notify()
        if on:
            await self.async_try()
        else:
            result = await self.bridge._agent("POST", "/aa-bridge/stop", {})
            self.update((result or {}).get("aa_bridge"))

    async def async_try(self) -> None:
        if not (self.enabled and self.on) or self._busy or self.connected:
            return
        hosts = self.hosts()
        if not hosts:
            self.update({**self.status, "state": "idle", "error": "kein Handy mit WLAN-IP"})
            return
        self._busy = True
        try:
            result = await self.bridge._agent(
                "POST", "/aa-bridge",
                {"hosts": hosts, "port": int(self.bridge._opts.get(CONF_AAW_PORT, DEFAULT_AAW_PORT))},
            )
        except ValueError as err:          # älterer Agent ohne /aa-bridge
            self.update({"state": "idle", "error": str(err)})
            return
        finally:
            self._busy = False
        self.update((result or {}).get("aa_bridge"))

    @callback
    def _tick(self, _now: datetime) -> None:
        if self.on:
            self.hass.async_create_task(self._refresh_then_try())

    async def _refresh_then_try(self) -> None:
        if self.connected:
            # Brücke evtl. inzwischen beendet (Handy weg, AA am Handy getrennt): Stand holen
            await self.bridge.async_agent_status()
        if not self.connected:
            await self.async_try()

    @callback
    def _on_ip(self, event: Event[EventStateChangedData]) -> None:
        self.bridge._notify()
        if self.on and not self.connected:
            self.hass.async_create_task(self.async_try())
