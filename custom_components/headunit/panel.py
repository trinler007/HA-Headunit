"""Steuerpanel über LIVIs Kameraseite (Agent), z. B. für die Entsorgung.

Erscheint, solange per Schalter das zugeordnete camview-Layout gezeigt wird. Der Agent
zeichnet es und meldet Antippen per Webhook zurück; hier wird die Aktion ausgeführt und
der neue Stand geschickt. Das Panel zeigt also immer den Zustand aus HA.

Sicherheit: ab einer einstellbaren Geschwindigkeit gesperrt (Anzeige bleibt, Tippen wirkt
nicht – auch serverseitig geprüft); der Webhook nimmt nur Anfragen aus dem lokalen Netz an.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import (
    CONF_PANEL_CALLBACK,
    CONF_PANEL_INFO,
    CONF_PANEL_LAYOUT,
    CONF_PANEL_LEVEL,
    CONF_PANEL_LEVEL_LABEL,
    CONF_PANEL_LOCK_SPEED,
    CONF_PANEL_POWER,
    CONF_PANEL_POWER_LABEL,
    CONF_PANEL_POWER_OFF,
    CONF_PANEL_SIDE,
    CONF_PANEL_TITLE,
    CONF_PANEL_VALVE,
    CONF_PANEL_VALVE_LABEL,
    CONF_PANEL_WARN,
    DEFAULT_PANEL_LAYOUT,
    DEFAULT_PANEL_LEVEL_LABEL,
    DEFAULT_PANEL_LOCK_SPEED,
    DEFAULT_PANEL_POWER_LABEL,
    DEFAULT_PANEL_TITLE,
    DEFAULT_PANEL_VALVE_LABEL,
    DEFAULT_PANEL_WARN,
    DOMAIN,
)

if TYPE_CHECKING:
    from .bridge import HeadunitBridge

_LOGGER = logging.getLogger(__name__)

PANEL_ID = "entsorgung"
VALVE_STATUS = {
    "open": "offen", "closed": "geschlossen", "opening": "öffnet …", "closing": "schließt …",
    "on": "offen", "off": "geschlossen",
}
UNAVAILABLE = ("unavailable", "unknown", None)


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class ControlPanel:
    def __init__(self, hass: HomeAssistant, bridge: HeadunitBridge) -> None:
        self.hass = hass
        self.bridge = bridge
        self.visible = False
        self.webhook_id: str | None = None
        self._unsub: CALLBACK_TYPE | None = None
        self._power_cancel: CALLBACK_TYPE | None = None
        self._push_cancel: CALLBACK_TYPE | None = None
        self.last_action: dict[str, Any] | None = None

    # --- Konfiguration ----------------------------------------------------------
    @property
    def _opts(self) -> dict[str, Any]:
        return self.bridge._opts

    @property
    def enabled(self) -> bool:
        o = self._opts
        return self.bridge.agent_enabled and bool(
            o.get(CONF_PANEL_VALVE) or o.get(CONF_PANEL_POWER) or o.get(CONF_PANEL_LEVEL)
        )

    @property
    def layout(self) -> str:
        return (self._opts.get(CONF_PANEL_LAYOUT) or DEFAULT_PANEL_LAYOUT).strip()

    def entities(self) -> list[str]:
        o = self._opts
        ids = [o.get(CONF_PANEL_LEVEL), o.get(CONF_PANEL_VALVE), o.get(CONF_PANEL_POWER)]
        ids += list(o.get(CONF_PANEL_INFO) or [])
        return [e for e in ids if e]

    # --- Start/Stopp ----------------------------------------------------------------
    async def async_start(self) -> None:
        if not self.enabled:
            return
        wid = self.bridge.learned.get("panel_webhook")
        if not wid:
            wid = secrets.token_hex(16)
            self.bridge._learn("panel_webhook", wid)
        self.webhook_id = f"{DOMAIN}_{wid}"
        webhook.async_register(
            self.hass, DOMAIN, "Headunit Steuerpanel", self.webhook_id, self._handle_webhook,
            local_only=True, allowed_methods=["POST"],
        )
        if ents := self.entities():
            self._unsub = async_track_state_change_event(self.hass, ents, self._on_change)

    async def async_stop(self) -> None:
        if self.webhook_id:
            webhook.async_unregister(self.hass, self.webhook_id)
            self.webhook_id = None
        for cancel in (self._unsub, self._power_cancel, self._push_cancel):
            if cancel:
                cancel()
        self._unsub = self._power_cancel = self._push_cancel = None

    # --- Anzeige ----------------------------------------------------------------------
    def callback_url(self) -> str | None:
        if not self.webhook_id:
            return None
        base = (self._opts.get(CONF_PANEL_CALLBACK) or "").strip().rstrip("/")
        if not base:
            try:
                base = get_url(self.hass, allow_external=False, allow_cloud=False, prefer_external=False)
            except NoURLAvailableError:
                _LOGGER.warning("Steuerpanel: keine interne HA-Adresse bekannt – bitte in den Optionen angeben")
                return None
        return f"{base}{webhook.async_generate_path(self.webhook_id)}"

    def locked(self) -> str | None:
        limit = _num(self._opts.get(CONF_PANEL_LOCK_SPEED, DEFAULT_PANEL_LOCK_SPEED)) or 0
        if limit <= 0:
            return None
        speed = _num(self.bridge.snapshot().get("speedKph"))
        if speed is not None and speed >= limit:
            return "Gesperrt während der Fahrt"
        return None

    def _state(self, entity_id: str | None):
        return self.hass.states.get(entity_id) if entity_id else None

    def data(self) -> dict[str, Any]:
        o = self._opts
        items: list[dict[str, Any]] = []
        if st := self._state(o.get(CONF_PANEL_LEVEL)):
            items.append({
                "type": "level", "id": "level",
                "label": o.get(CONF_PANEL_LEVEL_LABEL) or DEFAULT_PANEL_LEVEL_LABEL,
                "value": _num(st.state), "warn": _num(o.get(CONF_PANEL_WARN, DEFAULT_PANEL_WARN)),
            })
        if eid := o.get(CONF_PANEL_VALVE):
            st = self._state(eid)
            state = st.state if st else None
            items.append({
                "type": "choice", "id": "valve",
                "label": o.get(CONF_PANEL_VALVE_LABEL) or DEFAULT_PANEL_VALVE_LABEL,
                "status": "nicht erreichbar" if state in UNAVAILABLE else VALVE_STATUS.get(state, state),
                "options": [{"id": "open", "label": "Öffnen"}, {"id": "close", "label": "Schließen"}],
                "selected": {"open": "open", "opening": "open", "on": "open",
                             "closed": "close", "closing": "close", "off": "close"}.get(state),
            })
        if eid := o.get(CONF_PANEL_POWER):
            st = self._state(eid)
            on = bool(st and st.state == "on")
            status = "nicht erreichbar" if not st or st.state in UNAVAILABLE else ("an" if on else "aus")
            items.append({
                "type": "toggle", "id": "power",
                "label": o.get(CONF_PANEL_POWER_LABEL) or DEFAULT_PANEL_POWER_LABEL,
                "on": on, "status": status,
                "on_label": "Strom an – Ventil fährt", "off_label": "Ventil anfahren",
            })
        for eid in o.get(CONF_PANEL_INFO) or []:
            st = self._state(eid)
            if st is None:
                continue
            name = st.attributes.get("friendly_name") or eid
            unit = st.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            value = _num(st.state)
            if unit == "%" and value is not None:
                items.append({"type": "level", "id": eid, "label": name, "value": value,
                              "warn": _num(o.get(CONF_PANEL_WARN, DEFAULT_PANEL_WARN)), "small": True})
            else:
                text = "–" if st.state in UNAVAILABLE else f"{st.state}{' ' + unit if unit else ''}"
                items.append({"type": "text", "text": f"{name}: {text}"})
        return {
            "id": PANEL_ID,
            "title": o.get(CONF_PANEL_TITLE) or DEFAULT_PANEL_TITLE,
            "side": o.get(CONF_PANEL_SIDE) or "right",
            "locked": self.locked(),
            "callback": self.callback_url(),
            "items": items,
        }

    async def async_layout_changed(self, layout: str | None) -> None:
        """Vom Layout-Schalter: Panel mit dem passenden Layout zeigen, sonst ausblenden."""
        if not self.enabled:
            return
        if layout == self.layout:
            await self.async_show()
        elif self.visible:
            await self.async_hide()

    async def async_show(self) -> bool:
        ok = await self.bridge._agent("POST", "/panel", self.data()) is not None
        self.visible = ok
        self.bridge._notify()
        return ok

    async def async_hide(self) -> None:
        self.visible = False
        await self.bridge._agent("POST", "/panel/hide")
        self.bridge._notify()

    @callback
    def refresh(self) -> None:
        """Neuen Stand schicken (gebündelt), wenn das Panel steht."""
        if not self.visible or self._push_cancel is not None:
            return

        @callback
        def _run(_now: datetime) -> None:
            self._push_cancel = None
            if self.visible:
                self.hass.async_create_task(self.async_show())
        self._push_cancel = async_call_later(self.hass, 0.2, _run)

    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        if event.data["entity_id"] == self._opts.get(CONF_PANEL_POWER):
            new = event.data["new_state"]
            if not (new and new.state == "on") and self._power_cancel:
                self._power_cancel()
                self._power_cancel = None
        self.refresh()

    # --- Antippen ------------------------------------------------------------------------
    async def _handle_webhook(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except ValueError:
            return web.Response(status=400, text="JSON erwartet")
        if not isinstance(data, dict):
            return web.Response(status=400, text="JSON-Objekt erwartet")
        ok, reason = await self.async_action(str(data.get("id")), str(data.get("option")))
        return web.json_response({"ok": ok, "reason": reason}, status=200 if ok else 409)

    async def async_action(self, item: str, option: str) -> tuple[bool, str | None]:
        o = self._opts
        reason: str | None = None
        if not self.visible:
            reason = "Panel nicht sichtbar"
        elif lock := self.locked():
            reason = lock
        elif item == "valve" and option in ("open", "close") and (eid := o.get(CONF_PANEL_VALVE)):
            domain = eid.split(".", 1)[0]
            if domain == "valve":
                service = "open_valve" if option == "open" else "close_valve"
            else:
                domain, service = "homeassistant", "turn_on" if option == "open" else "turn_off"
            await self.hass.services.async_call(domain, service, {"entity_id": eid}, blocking=True)
        elif item == "power" and option in ("on", "off") and (eid := o.get(CONF_PANEL_POWER)):
            await self.hass.services.async_call(
                "homeassistant", f"turn_{option}", {"entity_id": eid}, blocking=True
            )
            if self._power_cancel:
                self._power_cancel()
                self._power_cancel = None
            delay = _num(o.get(CONF_PANEL_POWER_OFF)) or 0
            if option == "on" and delay > 0:
                @callback
                def _off(_now: datetime) -> None:
                    self._power_cancel = None
                    self.hass.async_create_task(self.hass.services.async_call(
                        "homeassistant", "turn_off", {"entity_id": eid}))
                self._power_cancel = async_call_later(self.hass, delay, _off)
        else:
            reason = "unbekannte Aktion"
        self.last_action = {"item": item, "option": option, "ok": reason is None, "reason": reason}
        if not reason:
            self.refresh()          # Markierung im Panel löst sich spätestens jetzt
        if reason:
            _LOGGER.info("Steuerpanel: %s/%s abgelehnt: %s", item, option, reason)
            # Gesperrt o. ä.: Stand erneut schicken, damit die Markierung verschwindet
            if self.visible:
                self.hass.async_create_task(self.async_show())
        self.bridge._notify()
        return reason is None, reason
