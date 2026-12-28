"""Fahrzeugstatus-Overlay (Agent): offene Türen, Klappen, Fenster, Schlösser, Landstrom.

Der Agent kennt die Geometrie des Fahrzeugs (vehicle.toml) und liefert die Elemente
(GET /vehicle/layout). Hier wird jedem Element eine Entität zugeordnet, ausgewertet und
entschieden, wann das Overlay erscheint:

- Es erscheint bei jedem neuen Warnereignis (offen, ausgefahren, nicht abgesperrt,
  Landstrom verbunden).
- Es verschwindet, wenn alles erledigt ist oder es geschlossen wird (Schließen-Taste im
  Overlay, Schalter, z. B. per Taster).
- Nach dem Schließen kommt es erst bei einem neuen Warnereignis wieder. Geschlossene
  Warnungen sind gespeichert; ein HA-Neustart holt das Overlay deshalb nicht zurück.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import (
    CONF_PANEL_CALLBACK,
    CONF_VSTAT_INVERT,
    CONF_VSTAT_MAP,
    CONF_VSTAT_SIDE,
    DOMAIN,
    VSTAT_COALESCE_S,
)

if TYPE_CHECKING:
    from .bridge import HeadunitBridge

_LOGGER = logging.getLogger(__name__)

UNKNOWN = ("unavailable", "unknown", "", None)
OPEN_STATES = ("on", "open", "opening", "closing", "true", "offen")
UNLOCKED_STATES = ("unlocked", "unlocking", "open", "opening", "jammed", "on", "true")


def is_warning(kind: str, state: State | None, inverted: bool = False) -> bool:
    """Warnung für ein Element: offen/ausgefahren, nicht abgesperrt, Landstrom verbunden.

    Unbekannte Zustände zählen nicht als Warnung (Funk weg ≠ Tür offen).
    """
    if state is None or state.state in UNKNOWN:
        return False
    s = str(state.state).lower()
    domain = state.domain
    if kind == "lock":
        if domain == "lock":
            return s in UNLOCKED_STATES          # lock.*: Sinn steht fest, invert ignoriert
        warn = s in UNLOCKED_STATES              # binary_sensor (device_class lock): an = offen
    elif domain == "sensor":
        try:
            warn = float(s) > 0                  # z. B. Fensterstellung in %
        except ValueError:
            warn = s in OPEN_STATES
    else:
        warn = s in OPEN_STATES
    return warn != inverted


class VehicleStatus:
    def __init__(self, hass: HomeAssistant, bridge: HeadunitBridge) -> None:
        self.hass = hass
        self.bridge = bridge
        self.visible = False
        self.manual = False                      # per Schalter eingeblendet
        self.webhook_id: str | None = None
        self.active: set[str] = set()
        self.last_error: str | None = None
        self._unsub: CALLBACK_TYPE | None = None
        self._cancel: CALLBACK_TYPE | None = None

    # --- Konfiguration ------------------------------------------------------------
    @property
    def _opts(self) -> dict[str, Any]:
        return self.bridge._opts

    @property
    def mapping(self) -> dict[str, str]:
        return {k: v for k, v in (self._opts.get(CONF_VSTAT_MAP) or {}).items() if v}

    @property
    def enabled(self) -> bool:
        return self.bridge.agent_enabled and bool(self.mapping)

    @property
    def elements(self) -> list[dict[str, Any]]:
        """Elemente vom Agent (gespeichert, damit HA ohne laufende Headunit startet)."""
        return list(self.bridge.learned.get("vstat_layout") or [])

    def _kind(self, element_id: str) -> str:
        return next((e.get("kind", "open") for e in self.elements if e.get("id") == element_id), "open")

    def label(self, element_id: str) -> str:
        return next((e.get("label") or element_id for e in self.elements if e.get("id") == element_id),
                    element_id)

    @property
    def acked(self) -> set[str]:
        """Warnungen, die beim Schließen anstanden (bleiben stumm, solange sie anstehen)."""
        return set(self.bridge.learned.get("vstat_acked") or [])

    def _set_acked(self, ids: set[str]) -> None:
        self.bridge._learn("vstat_acked", sorted(ids))

    async def async_fetch_layout(self) -> list[dict[str, Any]] | None:
        """Elemente vom Agent holen und speichern; None, wenn er sie nicht liefert."""
        try:
            result = await self.bridge._agent("GET", "/vehicle/layout")
        except ValueError as err:
            self.last_error = str(err)
            return None
        elements = (result or {}).get("elements")
        if not isinstance(elements, list):
            return None
        clean = [
            {"id": str(e["id"]), "label": str(e.get("label") or e["id"]), "kind": str(e.get("kind", "open"))}
            for e in elements if isinstance(e, dict) and e.get("id")
        ]
        self.bridge._learn("vstat_layout", clean)
        return clean

    # --- Start/Stopp ------------------------------------------------------------------
    async def async_start(self) -> None:
        if not self.enabled:
            return
        wid = self.bridge.learned.get("vstat_webhook")
        if not wid:
            wid = secrets.token_hex(16)
            self.bridge._learn("vstat_webhook", wid)
        self.webhook_id = f"{DOMAIN}_{wid}"
        webhook.async_register(
            self.hass, DOMAIN, "Headunit Fahrzeugstatus", self.webhook_id, self._handle_webhook,
            local_only=True, allowed_methods=["POST"],
        )
        self._unsub = async_track_state_change_event(self.hass, list(self.mapping.values()), self._on_change)
        if not self.elements:
            self.hass.async_create_task(self.async_fetch_layout())
        self._schedule()

    async def async_stop(self) -> None:
        if self.webhook_id:
            webhook.async_unregister(self.hass, self.webhook_id)
            self.webhook_id = None
        for cancel in (self._unsub, self._cancel):
            if cancel:
                cancel()
        self._unsub = self._cancel = None

    # --- Auswertung --------------------------------------------------------------------
    def states(self) -> dict[str, bool]:
        inverted = set(self._opts.get(CONF_VSTAT_INVERT) or [])
        return {
            element_id: is_warning(self._kind(element_id), self.hass.states.get(eid), eid in inverted)
            for element_id, eid in self.mapping.items()
        }

    @callback
    def _on_change(self, _event: Event[EventStateChangedData]) -> None:
        self._schedule()

    @callback
    def _schedule(self) -> None:
        if self._cancel is not None:
            return

        @callback
        def _run(_now: datetime) -> None:
            self._cancel = None
            self.hass.async_create_task(self.async_evaluate())
        self._cancel = async_call_later(self.hass, VSTAT_COALESCE_S, _run)

    async def async_evaluate(self, resend: bool = False) -> None:
        """Ein-/Ausblenden nach den Regeln oben; resend: sichtbares Overlay erneut schicken."""
        if not self.enabled:
            return
        states = self.states()
        active = {k for k, v in states.items() if v}
        changed = active != self.active
        self.active = active
        acked = self.acked & active               # erledigte Warnungen vergessen
        if acked != self.acked:
            self._set_acked(acked)
        if not active and not self.manual:
            if self.visible:
                await self._hide()
        elif active - acked:
            if not self.visible or changed or resend:
                await self._show(states)
        elif self.visible and (changed or resend):
            await self._show(states)
        if changed:
            self.bridge._notify()

    # --- Anzeige -------------------------------------------------------------------------
    def callback_url(self) -> str | None:
        if not self.webhook_id:
            return None
        base = (self._opts.get(CONF_PANEL_CALLBACK) or "").strip().rstrip("/")
        if not base:
            try:
                base = get_url(self.hass, allow_external=False, allow_cloud=False, prefer_external=False)
            except NoURLAvailableError:
                return None
        return f"{base}{webhook.async_generate_path(self.webhook_id)}"

    async def _show(self, states: dict[str, bool] | None = None) -> bool:
        data = {
            "states": states if states is not None else self.states(),
            "side": self._opts.get(CONF_VSTAT_SIDE) or "right",
            "callback": self.callback_url(),
        }
        try:
            ok = await self.bridge._agent("POST", "/vehicle", data) is not None
            self.last_error = None if ok else "Agent nicht erreichbar"
        except ValueError as err:
            ok, self.last_error = False, str(err)
        if ok != self.visible:
            self.visible = ok
            self.bridge._notify()
        return ok

    async def _hide(self) -> None:
        self.visible = False
        self.manual = False
        try:
            await self.bridge._agent("POST", "/vehicle/hide")
        except ValueError as err:
            self.last_error = str(err)
        self.bridge._notify()

    async def async_show(self) -> bool:
        """Schalter an: zeigen, auch ohne Warnung (bis zum Schließen)."""
        self.manual = True
        self.active = {k for k, v in self.states().items() if v}
        return await self._show()

    async def async_dismiss(self, remote: bool = False) -> None:
        """Schließen (Taste im Overlay, Schalter, Taster): stumm bis zum nächsten neuen Ereignis."""
        self.active = {k for k, v in self.states().items() if v}
        self._set_acked(self.active)
        if remote:
            # Der Agent hat schon ausgeblendet
            self.visible = self.manual = False
            self.bridge._notify()
        else:
            await self._hide()

    async def _handle_webhook(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except ValueError:
            return web.Response(status=400, text="JSON erwartet")
        if not isinstance(data, dict) or data.get("vehicle") != "closed":
            return web.Response(status=400, text='{"vehicle": "closed"} erwartet')
        await self.async_dismiss(remote=True)
        return web.json_response({"ok": True})

    def warnings(self) -> list[str]:
        return [self.label(i) for i in sorted(self.active)]
