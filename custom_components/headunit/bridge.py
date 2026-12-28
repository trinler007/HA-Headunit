"""Brücke HA -> LIVI-Telemetrie und HA -> camview."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import re
import socket
import time
from datetime import datetime, timedelta
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, CONF_HOST
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from homeassistant.util.ssl import get_default_no_verify_context
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)

from .aa_wifi import AAWifi
from .panel import ControlPanel
from .service import service_value
from .vehicle_status import VehicleStatus
from homeassistant.util import dt as dt_util

from .const import (
    API_RECHECK_S,
    API_REFRESH_S,
    CONF_LIVI_API,
    CONF_LIVI_PIN,
    CONF_LIVI_TOKEN,
    CONF_RADIO_AUTO,
    CONF_RADIO_HOLD,
    CONF_RADIO_OPACITY,
    CONF_RADIO_POSITION,
    CONF_RADIO_PREFIX,
    CONF_RADIO_WIDTH,
    DEFAULT_RADIO_WIDTH,
    DEFAULT_RADIO_HOLD,
    DEFAULT_RADIO_OPACITY,
    DEFAULT_RADIO_POSITION,
    DEFAULT_RADIO_PREFIX,
    RADIO_FIELDS,
    CAR_TYPES,
    CONF_CAR_TYPE,
    CONF_GPS_COMPASS,
    CONF_GPS_REPEAT,
    CONF_GPS_TELTONIKA,
    DEFAULT_GPS_ACCURACY_M,
    GPS_REPEAT_S,
    GPS_STALE_S,
    KEYS,
    SIGNAL_TELTONIKA_GPS,
    STATIC_FIELDS,
    VOLUME_STEP,
    CONF_AGENT_ENABLED,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_VIEW_PATH,
    CONF_WOL_BROADCAST,
    CONF_WOL_MAC,
    DEFAULT_WOL_BROADCAST,
    DOMAIN,
    LIVI_CAMERA_PAGE,
    LIVI_PATH_RESET,
    LIVI_RETURN_PAGE,
    WOL_PORT,
    DEFAULT_AGENT_PORT,
    DEFAULT_VIEW_PATH,
    CONF_CAMVIEW_ENABLED,
    CONF_CAMVIEW_PORT,
    CONF_CAMVIEW_TOKEN,
    CONF_GPS_ACCURACY,
    CONF_GPS_ALTITUDE,
    CONF_GPS_HEADING,
    CONF_GPS_SPEED,
    CONF_GPS_TRACKER,
    CONF_REVERSE_CAMERA,
    CONF_REVERSE_HIDE_DELAY,
    CONF_REVERSE_LAYOUT,
    CONF_TELEMETRY_PORT,
    DEFAULT_CAMVIEW_PORT,
    DEFAULT_REVERSE_HIDE_DELAY,
    DEFAULT_REVERSE_LAYOUT,
    DEFAULT_TELEMETRY_PORT,
    CONF_TIRE_MAX,
    CONF_TIRE_MIN,
    CONF_TIRE_WARNING,
    CONF_SERVICE_OIL,
    CONF_SERVICE_TASKS,
    FIELDS,
    GPS_KEYS,
    NESTED,
    HTTP_TIMEOUT_S,
    PUSH_COALESCE_S,
    SNAPSHOT_INTERVAL_S,
)
from .convert import convert, gps_patch, teltonika_gps, to_bool
from .viss import DEFAULT_PORT as VISS_DEFAULT_PORT, PinMismatch, TokenRejected, VissClient
from .vss import DISTANCE_UNIT, TEMP_UNIT, VOLUME, to_vss

_LOGGER = logging.getLogger(__name__)


# Felder, die LIVI zum Vergleich mit der zuletzt gesendeten Position heranzieht
GPS_FIX_KEYS = ("lat", "lng", "accuracyM", "alt", "speedMs", "heading")


# Felder, die nicht zusammengefasst werden dürfen: jede Taste bzw. jeder Seitenwechsel
# zählt einzeln (z. B. path "/-" und danach "/camera")
_EVENT_FIELDS = ("key", "path")


class _Batch:
    """Wartende Telemetrie-Anfrage; weitere Patches werden hineingemischt."""

    def __init__(self, patch: dict[str, Any]) -> None:
        self.patch: dict[str, Any] = dict(patch)
        self.keepalive = False
        self.waiters: list[asyncio.Future[bool]] = []

    def can_take(self, patch: dict[str, Any]) -> bool:
        return not any(f in patch and f in self.patch for f in _EVENT_FIELDS)

    def merge(self, patch: dict[str, Any]) -> None:
        for k, v in patch.items():
            old = self.patch.get(k)
            if k != "gps" and isinstance(v, dict) and isinstance(old, dict):
                self.patch[k] = {**old, **v}      # Reifen, Warnleuchten, Türen …
            else:
                self.patch[k] = v                 # gps: immer der neueste Fix komplett

class HeadunitBridge:
    """Beobachtet die zugeordneten Entitäten und schickt Änderungen an LIVI."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._session = async_get_clientsession(hass)
        self._pending: dict[str, Any] = {}
        self._flush_cancel: CALLBACK_TYPE | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._hide_cancel: CALLBACK_TYPE | None = None
        # Sendewarteschlange: nie mehr als eine Anfrage gleichzeitig an LIVI; was sich
        # währenddessen ansammelt, geht zusammengefasst als nächste Anfrage raus
        self._batches: list[_Batch] = []
        self._sender: asyncio.Task | None = None
        self.push_stats: dict[str, Any] = {"last_ms": None, "max_ms": 0, "merged": 0, "timeouts": 0}
        # GPS: letzte Live-Position aus HA-Teltonika, zuletzt gesendete Position
        self._gps_live: dict[str, Any] | None = None
        self._gps_live_at = 0.0
        self._gps_source_at = 0.0
        self._last_gps: dict[str, Any] | None = None
        self._last_gps_sent = 0.0
        self._gps_jitter = False
        self._sent_fix: tuple[Any, ...] | None = None
        # Funk-Overlay
        self.radio_visible = False
        self._radio_cancel: CALLBACK_TYPE | None = None
        self._radio_hold_cancel: CALLBACK_TYPE | None = None
        self._radio_last_active = -1e9
        self._radio_lasts: tuple[str, ...] | None = None
        self._radio_was_active = False
        self._gps_source = "-"
        self.gps_stats: dict[str, int] = {"teltonika_fixes": 0, "tracker_updates": 0, "sent": 0, "repeats": 0}
        # LIVI-API: v10 (HTTP :4000) oder v11 (VISS :6443, Token + Pin)
        self.api = "v10"
        self.api_error: str | None = None
        self._viss: VissClient | None = None
        self._api_checked = 0.0
        self._api_lock = asyncio.Lock()
        self._sent_sets: dict[str, Any] = {}        # Einheiten nur bei Änderung setzen
        self.available: bool | None = None
        self.last_push: datetime | None = None
        self.last_error: str | None = None
        self.camview_available: bool | None = None
        self.agent_available: bool | None = None
        self.view_visible: bool | None = None
        self.view_url: str | None = None
        self._listeners: list[Callable[[], None]] = []
        # Manuelle Übersteuerung (Schalter): Feld -> Wert, hat Vorrang vor der Zuordnung
        self.overrides: dict[str, Any] = {}
        # Kameralayouts aus camview (Name -> Kanäle) und das per Schalter gewählte
        self.layouts: dict[str, list[int]] = {}
        self.active_layout: str | None = None
        # Gelernte Werte, die auch bei ausgeschalteter Headunit gebraucht werden
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.learned: dict[str, Any] = {}
        self._layout_listeners: list[Callable[[], None]] = []
        # Gesundheitswerte vom Agent (GET /health), None = nicht verfügbar
        self.health: dict[str, Any] | None = None
        # Wartung (GET /updates): letzter bekannter Stand, bleibt bei Nichterreichbarkeit
        # stehen und überdauert HA-Neustarts (gespeichert)
        self.updates: dict[str, Any] | None = None
        self.update_job: dict[str, Any] | None = None
        # Steuerpanel über der Kameraseite (Agent), z. B. Entsorgung
        self.panel = ControlPanel(hass, self)
        # Android Auto über das normale WLAN (AA-Brücke im Agent)
        self.aa_wifi = AAWifi(hass, self)
        # Fahrzeugstatus-Overlay (Türen, Klappen, Fenster, Schlösser, Landstrom)
        self.vstat = VehicleStatus(hass, self)

    # --- Konfiguration ------------------------------------------------------
    @property
    def _opts(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def telemetry_url(self) -> str:
        if self._viss is not None:
            return self._viss.base
        port = self._opts.get(CONF_TELEMETRY_PORT, DEFAULT_TELEMETRY_PORT)
        return f"http://{self._opts[CONF_HOST]}:{port}/telemetry"

    # --- LIVI-API v10/v11 -----------------------------------------------------
    async def _recheck_then_snapshot(self) -> None:
        await self.async_detect_api()
        await self.async_push_snapshot()

    async def async_detect_api(self, force: bool = False) -> None:
        """Welche API spricht LIVI? v11 braucht Token und Pin: vom Agent (automatisch)
        oder aus den Optionen. Ohne Zugang bleibt es bei v10."""
        async with self._api_lock:
            mode = self._opts.get(CONF_LIVI_API, "auto")
            self._api_checked = time.monotonic()
            if mode == "v10":
                self._use_v10()
                return
            token, pin = self._opts.get(CONF_LIVI_TOKEN), self._opts.get(CONF_LIVI_PIN)
            if not (token and pin) and self.agent_enabled:
                path = "/livi/credentials" + ("?renew=1" if force else "")
                try:
                    creds = await self._agent("GET", path)
                except ValueError as err:          # 404: kein v11 auf der Headunit
                    creds = None
                    self.api_error = str(err)
                if creds:
                    token, pin = creds.get("token"), creds.get("pin")
            if token and pin:
                if self._viss is None or (self._viss.token, self._viss.pin) != (token, pin):
                    self._viss = VissClient(
                        self._session, get_default_no_verify_context(), self._opts[CONF_HOST],
                        token, pin, timeout=HTTP_TIMEOUT_S,
                    )
                    self._sent_sets.clear()
                    _LOGGER.info("LIVI-API v11 (VISS) an %s", self._viss.base)
                self.api = "v11"
                self.api_error = None
            elif mode == "v11" or await self._viss_port_open():
                # v11 läuft (Port 6443 offen), aber ohne Zugang – nicht auf den toten Port 4000 ausweichen
                self._viss = None
                self.api = "v11"
                self.api_error = (
                    "LIVI spricht API v11, Zugang fehlt: Agent-Token eintragen "
                    "(oder Token/Pin in den Optionen)"
                    if self.agent_enabled or mode != "v11" else "kein Token/Pin (Agent oder Optionen)"
                )
            else:
                self._use_v10()

    async def _viss_port_open(self) -> bool:
        """Lauscht LIVI auf dem VISS-Port (v11)? Nur ein TCP-Verbindungsaufbau."""
        try:
            _reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self._opts[CONF_HOST], VISS_DEFAULT_PORT), timeout=3
            )
        except (OSError, TimeoutError):
            return False
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return True

    def _use_v10(self) -> None:
        if self.api != "v10":
            _LOGGER.info("LIVI-API v10 (HTTP-Telemetrie)")
        self.api, self._viss = "v10", None

    async def _send_viss(self, patch: dict[str, Any], keepalive: bool) -> bool:
        viss = self._viss
        if viss is None:
            self.last_error = self.api_error or "kein Zugang zu LIVIs API v11"
            return False
        feed, sets = to_vss(patch)
        # Einheiten sind Einstellungen in LIVI: nur bei Änderung setzen
        for path in (DISTANCE_UNIT, TEMP_UNIT):
            if path in sets and self._sent_sets.get(path) == sets[path]:
                del sets[path]
        try:
            if feed:
                await viss.feed(feed)
                if viss.refused:
                    _LOGGER.debug("LIVI lehnt Werte ab: %s", "; ".join(viss.refused))
            if sets:
                await viss.set_many(sets)
                self._sent_sets.update(sets)
            if not feed and not sets and keepalive:
                await viss.get("Vehicle.Speed")
            self.last_error = None
            return True
        except TokenRejected as err:
            self.last_error = f"Token abgelehnt: {err}"
            # neues Token holen; der nächste Versuch nutzt es
            self.hass.async_create_task(self.async_detect_api(force=True))
        except PinMismatch as err:
            self.last_error = str(err)
            self.hass.async_create_task(self.async_detect_api())
        except (aiohttp.ClientError, TimeoutError) as err:
            self.last_error = str(err) or type(err).__name__
            if isinstance(err, TimeoutError):
                self.push_stats["timeouts"] += 1
        return False

    async def async_read_volume(self) -> None:
        """v11: echte Lautstärke aus LIVI lesen (auch am Gerät geändert)."""
        if self._viss is None:
            return
        try:
            value = await self._viss.get(VOLUME)
        except (aiohttp.ClientError, TimeoutError):
            return
        try:
            level = round(float(value) / 100, 2)
        except (TypeError, ValueError):
            return
        if level != self.volume:
            self._learn("volume", level)
            self._notify()

    @property
    def agent_enabled(self) -> bool:
        return bool(self._opts.get(CONF_AGENT_ENABLED))

    @property
    def camview_enabled(self) -> bool:
        return bool(self._opts.get(CONF_CAMVIEW_ENABLED))

    def _field_map(self) -> dict[str, str]:
        """LIVI-Feld -> entity_id (nur belegte)."""
        return {f.key: self._opts[f.key] for f in FIELDS if self._opts.get(f.key)}

    def _nested_map(self) -> dict[str, tuple[str, str, str, str]]:
        """Option -> (entity_id, Block, Feld, Art) für belegte verschachtelte Felder."""
        return {
            opt: (self._opts[opt], block, field, kind)
            for opt, block, field, kind in NESTED
            if self._opts.get(opt)
        }

    def _nested_value(self) -> dict[str, dict[str, Any]]:
        """tirePressure/telltales aus den zugeordneten Entitäten (+ Reifenwarnung)."""
        out: dict[str, dict[str, Any]] = {}
        for eid, block, field, kind in self._nested_map().values():
            st = self.hass.states.get(eid)
            if st is None:
                continue
            v = convert(kind, st.state, st.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
            if v is not None:
                out.setdefault(block, {})[field] = v
        warn = self._tire_warning(out.get("tirePressure", {}))
        if warn is not None:
            out.setdefault("telltales", {})["tyrePressure"] = warn
        return out

    def _tire_warning(self, kpa: dict[str, Any]) -> bool | None:
        """Reifendruck-Warnleuchte: zugeordnete Entität, sonst aus Grenzwerten (bar)."""
        if eid := self._opts.get(CONF_TIRE_WARNING):
            st = self.hass.states.get(eid)
            return to_bool(st.state) if st else None
        lo, hi = self._opts.get(CONF_TIRE_MIN), self._opts.get(CONF_TIRE_MAX)
        if not kpa or (lo is None and hi is None):
            return None
        vals = [v / 100.0 for v in kpa.values()]
        return any((lo is not None and v < lo) or (hi is not None and v > hi) for v in vals)

    def _gps_entities(self) -> dict[str, str]:
        return {k: self._opts[k] for k in GPS_KEYS if self._opts.get(k)}

    def _reverse_entity(self) -> str | None:
        return self._opts.get("reverse")

    # --- Lebenszyklus -------------------------------------------------------
    async def async_load(self) -> None:
        """Gelernte Werte (MAC, Layouts) laden – vor dem Aufbau der Entitäten."""
        self.learned = await self._store.async_load() or {}
        self.layouts = {k: list(v) for k, v in self.learned.get("layouts", {}).items()}
        self.updates = self.learned.get("updates")
        self.update_job = self.learned.get("update_job")

    def _learn(self, key: str, value: Any) -> None:
        if self.learned.get(key) != value:
            self.learned[key] = value
            self._store.async_delay_save(lambda: self.learned, 5)

    async def async_start(self) -> None:
        if self.camview_enabled:
            self.hass.async_create_task(self.async_camview_status())
        if self.agent_enabled and self.radio_on:
            self.hass.async_create_task(self.async_radio_update())
        if self.agent_enabled:
            self.hass.async_create_task(self.async_agent_status())
            self.hass.async_create_task(self.async_agent_health())
            self.hass.async_create_task(self.async_agent_updates())
        watched = (
            set(self._field_map().values())
            | set(self._gps_entities().values())
            | {e for e, *_ in self._nested_map().values()}
        )
        if self._opts.get(CONF_TIRE_WARNING):
            watched.add(self._opts[CONF_TIRE_WARNING])
        if self.agent_enabled:
            watched |= set(self.radio_entities().values())
        watched |= set(self._service_entities())
        if watched:
            self._unsubs.append(
                async_track_state_change_event(self.hass, sorted(watched), self._on_change)
            )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._snapshot_tick, timedelta(seconds=SNAPSHOT_INTERVAL_S)
            )
        )
        if self._opts.get(CONF_GPS_TELTONIKA):
            self._unsubs.append(
                async_dispatcher_connect(self.hass, SIGNAL_TELTONIKA_GPS, self._on_teltonika_fix)
            )
        if self._opts.get(CONF_GPS_REPEAT, True):
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._gps_repeat_tick, timedelta(seconds=GPS_REPEAT_S)
                )
            )
        self.hass.async_create_task(self._recheck_then_snapshot())
        await self.panel.async_start()
        await self.aa_wifi.async_start()
        await self.vstat.async_start()

    async def async_stop(self) -> None:
        await self.panel.async_stop()
        await self.aa_wifi.async_stop()
        await self.vstat.async_stop()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for cancel in (self._flush_cancel, self._hide_cancel, self._radio_cancel,
                       self._radio_hold_cancel):
            if cancel:
                cancel()
        if self._sender is not None and not self._sender.done():
            self._sender.cancel()
        for batch in self._batches:
            for fut in batch.waiters:
                if not fut.done():
                    fut.set_result(False)
        self._batches.clear()

    @callback
    def add_listener(self, cb: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    # --- Werte bilden -------------------------------------------------------
    def _field_value(self, key: str, entity_id: str) -> Any:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        kind = next(f.kind for f in FIELDS if f.key == key)
        if kind == "ratio" and state.domain == "light":
            # Licht/Dimmer: Helligkeit 0–255, aus = 0
            if state.state == "off":
                return 0.0
            return convert(kind, str(state.attributes.get("brightness", 255)))
        return convert(kind, state.state, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))

    def _with_compass(self, gps: dict[str, Any]) -> dict[str, Any]:
        """Im Stand (kein GPS-Kurs) die Ausrichtung aus dem Kompass-Sensor einsetzen."""
        if gps.get("heading") is not None or not (ent := self._opts.get(CONF_GPS_COMPASS)):
            return gps
        state = self.hass.states.get(ent)
        deg = convert("number", state.state) if state else None
        if isinstance(deg, (int, float)) and 0 <= deg <= 360:
            return {**gps, "heading": round(float(deg) % 360, 1)}
        return gps

    def _gps_value(self) -> dict[str, Any] | None:
        if self._gps_live is not None and time.monotonic() - self._gps_live_at < GPS_STALE_S:
            return self._with_compass(dict(self._gps_live))
        ents = self._gps_entities()
        tracker = self.hass.states.get(ents.get(CONF_GPS_TRACKER, ""))
        if tracker is None:
            return None

        def st(key: str) -> str | None:
            s = self.hass.states.get(ents.get(key, ""))
            return s.state if s else None

        speed = None
        if CONF_GPS_SPEED in ents and (s := self.hass.states.get(ents[CONF_GPS_SPEED])):
            speed = (s.state, s.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
        return gps_patch(
            dict(tracker.attributes),
            altitude=st(CONF_GPS_ALTITUDE),
            speed=speed,
            heading=st(CONF_GPS_HEADING),
            accuracy=st(CONF_GPS_ACCURACY),
        )

    def snapshot(self) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        for key, entity_id in self._field_map().items():
            value = self._field_value(key, entity_id)
            if value is not None:
                patch[key] = value
        if (gps := self._gps_value()) is not None:
            patch["gps"] = gps
        patch.update(self._nested_value())
        for opt, field in STATIC_FIELDS:
            if value := self._opts.get(opt):
                if opt == CONF_CAR_TYPE:
                    value = CAR_TYPES.get(value, value)
                patch[field] = value
        if self._service_entities():
            patch["service"] = self.service()
        patch.update(self.overrides)
        return patch

    # --- Wartung (HA-TravelLog -> LIVI) ------------------------------------------
    def _service_entities(self) -> list[str]:
        tasks = list(self._opts.get(CONF_SERVICE_TASKS) or [])
        if oil := self._opts.get(CONF_SERVICE_OIL):
            tasks.append(oil)
        return tasks

    def service(self) -> dict[str, Any]:
        odo = self.effective("odometerKm")
        return service_value(
            self.hass, list(self._opts.get(CONF_SERVICE_TASKS) or []), self._opts.get(CONF_SERVICE_OIL),
            odo if isinstance(odo, (int, float)) else None, dt_util.now().date(),
        )

    def effective(self, key: str) -> Any:
        """Aktueller Wert eines Felds: Übersteuerung, sonst zugeordnete Entität."""
        if key in self.overrides:
            return self.overrides[key]
        if eid := self._field_map().get(key):
            return self._field_value(key, eid)
        return None

    async def async_set_override(self, key: str, value: Any) -> None:
        """Übersteuerung setzen (value) oder aufheben (None) und sofort senden."""
        before = self.effective(key)
        if key == "reverse":
            # LIVI zeigt den Gang aus "gear" an (P/R/N/D); Android Auto/CarPlay werten beides.
            # Rückwärtsgang erzwingt daher auch gear=R, beim Aufheben gilt wieder die
            # Gang-Zuordnung bzw. LIVIs Ausgangszustand P.
            if value is None:
                self.overrides.pop("gear", None)
            elif value:
                self.overrides["gear"] = "R"
        if value is None:
            self.overrides.pop(key, None)
        else:
            self.overrides[key] = value
        after = self.effective(key)
        patch: dict[str, Any] = {}
        # Aufgehoben ohne zugeordnete Entität: Grundzustand senden (bool -> False)
        send = after if after is not None else (False if isinstance(before, bool) else None)
        if send is not None:
            patch[key] = send
        if key == "reverse":
            gear = self.effective("gear")
            patch["gear"] = gear if gear is not None else ("R" if after else "P")
            if to_bool(str(after)) != to_bool(str(before)):
                self._reverse_changed(bool(after))
        if patch:
            await self.async_push(patch)
        self._notify()

    # --- GPS: Live-Position und Wiederholung ----------------------------------
    @callback
    def _on_teltonika_fix(self, _entry_id: str, fix: dict[str, Any]) -> None:
        """Jeder NMEA-Fix aus HA-Teltonika: sofort (gebündelt mit 200 ms) an LIVI."""
        gps = teltonika_gps(fix, int(time.time() * 1000))
        if gps is None:
            return
        gps = self._with_compass(gps)
        now = time.monotonic()
        self._gps_live, self._gps_live_at, self._gps_source_at = gps, now, now
        self.gps_stats["teltonika_fixes"] += 1
        self._pending["gps"] = gps
        if self._flush_cancel is None:
            self._flush_cancel = async_call_later(self.hass, PUSH_COALESCE_S, self._flush)

    @callback
    def _gps_repeat_tick(self, _now: datetime) -> None:
        """Letzte Position wiederholen, solange die Quelle frisch ist.

        LIVI reicht nur geänderte Positionen an Android Auto weiter; steht das Fahrzeug,
        käme sonst nichts mehr an und das Handy wechselt auf sein eigenes GPS. Die
        Genauigkeit wird daher minimal verändert, damit LIVI die Wiederholung weitergibt.
        """
        mono = time.monotonic()
        if (
            self._last_gps is None
            or self.available is False
            or mono - self._gps_source_at > GPS_STALE_S
            or mono - self._last_gps_sent < GPS_REPEAT_S * 0.8
            or "gps" in self._pending
        ):
            return
        self._last_gps_sent = mono       # nicht doppelt anstoßen, falls der Push dauert
        self.hass.async_create_task(self._push_repeat(dict(self._last_gps)))

    async def _push_repeat(self, gps: dict[str, Any]) -> None:
        if await self.async_push({"gps": gps}):
            self.gps_stats["repeats"] += 1

    def _unique_gps(self, gps: dict[str, Any]) -> dict[str, Any]:
        """Gleiche Position wie zuletzt gesendet -> Genauigkeit um 0,01 m verändern.

        LIVI verwirft eine Position, die der zuletzt an Android Auto gesendeten gleicht
        (fixTs zählt dabei nicht). Im Stand liefert das NMEA oft mehrfach dieselbe
        Position; ohne Änderung käme beim Handy nichts an und es nimmt sein eigenes GPS.
        """
        if tuple(gps.get(k) for k in GPS_FIX_KEYS) != self._sent_fix:
            return gps
        base = float(gps.get("accuracyM") or DEFAULT_GPS_ACCURACY_M)
        self._gps_jitter = not self._gps_jitter
        return {**gps, "accuracyM": round(base + (0.01 if self._gps_jitter else -0.01), 2)}

    def gps_diagnostics(self) -> dict[str, Any]:
        """Momentaufnahme für den Diagnose-Sensor."""
        mono = time.monotonic()
        live = self._gps_live is not None and mono - self._gps_live_at < GPS_STALE_S
        if live:
            source = "teltonika"
        elif self._gps_entities():
            source = "tracker"
        else:
            source = "none"
        last = self._last_gps or {}
        return {
            "source": source,
            "teltonika_direct": bool(self._opts.get(CONF_GPS_TELTONIKA)),
            "repeat": bool(self._opts.get(CONF_GPS_REPEAT, True)),
            "source_age_s": round(mono - self._gps_source_at, 1) if self._gps_source_at else None,
            "last_sent_age_s": round(mono - self._last_gps_sent, 1) if self._last_gps_sent else None,
            "lat": last.get("lat"),
            "lng": last.get("lng"),
            "accuracy_m": last.get("accuracyM"),
            "satellites": last.get("satellites"),
            "speed_ms": last.get("speedMs"),
            **self.gps_stats,
            # Telemetrie allgemein: Antwortzeit von LIVI, zusammengefasste Anfragen
            "push_last_ms": self.push_stats["last_ms"],
            "push_max_ms": self.push_stats["max_ms"],
            "push_merged": self.push_stats["merged"],
            "push_timeouts": self.push_stats["timeouts"],
            "push_waiting": len(self._batches),
        }

    # --- Tasten und Lautstärke ----------------------------------------------
    async def async_press_key(self, key: str) -> bool:
        if key not in KEYS:
            raise ValueError(f"Unbekannte Taste: {key}")
        return await self.async_push({"key": key})

    @property
    def volume(self) -> float | None:
        v = self.learned.get("volume")
        return float(v) if isinstance(v, (int, float)) else None

    async def async_set_volume(self, level: float) -> bool:
        level = round(min(max(float(level), 0.0), 1.0), 2)
        ok = await self.async_push({"volume": level})
        if ok:
            self._learn("volume", level)
            self._notify()
        return ok

    async def async_volume_step(self, up: bool) -> bool:
        """Lauter/leiser ausgehend vom zuletzt gesendeten Wert (LIVI meldet ihn nicht)."""
        base = self.volume if self.volume is not None else 0.5
        return await self.async_set_volume(base + (VOLUME_STEP if up else -VOLUME_STEP))

    # --- Ereignisse ---------------------------------------------------------
    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        for key, eid in self._field_map().items():
            if eid == entity_id and key not in self.overrides:
                value = self._field_value(key, eid)
                if value is not None:
                    self._pending[key] = value
        if entity_id in self._gps_entities().values():
            self._gps_source_at = time.monotonic()
            self.gps_stats["tracker_updates"] += 1
            if (gps := self._gps_value()) is not None:
                self._pending["gps"] = gps
        nested_ids = {e for e, *_ in self._nested_map().values()}
        if entity_id in nested_ids or entity_id == self._opts.get(CONF_TIRE_WARNING):
            # Ganze Blöcke senden; LIVI führt sie Feld für Feld zusammen
            for block, values in self._nested_value().items():
                self._pending[block] = values
        if entity_id in self.radio_entities().values() and self.radio_on:
            self._schedule_radio()
        if self._service_entities() and (
            entity_id in self._service_entities() or entity_id == self._field_map().get("odometerKm")
        ):
            self._pending["service"] = self.service()
        if self.panel.visible and entity_id == self._field_map().get("speedKph"):
            self.panel.refresh()        # Sperre während der Fahrt
        if entity_id == self._reverse_entity() and "reverse" not in self.overrides:
            new = event.data["new_state"]
            on = to_bool(new.state) if new else None
            if on is not None:
                self._reverse_changed(on)
        if self._pending and self._flush_cancel is None:
            self._flush_cancel = async_call_later(self.hass, PUSH_COALESCE_S, self._flush)

    @callback
    def _flush(self, _now: datetime) -> None:
        self._flush_cancel = None
        patch, self._pending = self._pending, {}
        if patch:
            self.hass.async_create_task(self.async_push(patch))

    @callback
    def _snapshot_tick(self, _now: datetime) -> None:
        since = time.monotonic() - self._api_checked
        if since > API_REFRESH_S or (self.available is False and since > API_RECHECK_S):
            # LIVI aktualisiert (v10 <-> v11) oder Token/Pin neu? Zugang neu ermitteln
            self.hass.async_create_task(self._recheck_then_snapshot())
        else:
            self.hass.async_create_task(self.async_push_snapshot())
        if self.api == "v11":
            self.hass.async_create_task(self.async_read_volume())
        if self.camview_enabled:
            # auch bei bekannten Layouts: neue/geänderte Layouts in camview übernehmen
            self.hass.async_create_task(self.async_camview_status())
        if self.agent_enabled:
            self.hass.async_create_task(self.async_agent_status())
            self.hass.async_create_task(self.async_agent_health())
            self.hass.async_create_task(self.async_agent_updates())
            if self.radio_visible:
                # Agent/LIVI neu gestartet? Overlay regelmäßig erneut schicken
                self.hass.async_create_task(self.async_radio_update())
            self.panel.refresh()
            # sichtbar: erneut schicken (Agent neu gestartet?); ausstehend: erneut versuchen
            self.hass.async_create_task(self.vstat.async_evaluate(resend=True))

    # --- Rückwärtsgang -> camview --------------------------------------------
    @callback
    def _reverse_changed(self, on: bool) -> None:
        if not (self.camview_enabled and self._opts.get(CONF_REVERSE_CAMERA)):
            return
        if self._hide_cancel:
            self._hide_cancel()
            self._hide_cancel = None
        if on:
            layout = self._opts.get(CONF_REVERSE_LAYOUT, DEFAULT_REVERSE_LAYOUT)
            self.hass.async_create_task(self._reverse_show(layout))
        else:
            delay = self._opts.get(CONF_REVERSE_HIDE_DELAY, DEFAULT_REVERSE_HIDE_DELAY)

            @callback
            def _hide(_now: datetime) -> None:
                self._hide_cancel = None
                if self.active_layout:
                    # Vorher per Schalter gewähltes Layout wiederherstellen
                    self.hass.async_create_task(self.async_camera_show(layout=self.active_layout))
                else:
                    self.hass.async_create_task(self._reverse_hide())

            self._hide_cancel = async_call_later(self.hass, delay, _hide)

    async def _reverse_show(self, layout: str) -> None:
        """Rückwärtsgang: Layout wählen und LIVIs Kameraseite selbst öffnen.

        LIVI holt die Kamera beim Rückwärtsgang zwar selbst nach vorn, seine Oberfläche
        springt dabei aber aus Android Auto auf die Medienseite (LIVI 10.8: Wechsel nach
        "Kamera vorn" wird auf der Projektionsseite wie "LIVI vorn" behandelt). Die
        Kameraseite über "path" zu öffnen umgeht das.
        """
        if await self.async_camera_show(layout=layout):
            await self.async_push({"path": LIVI_PATH_RESET})
            await self.async_push({"path": LIVI_CAMERA_PAGE})

    async def _reverse_hide(self) -> None:
        await self.async_camera_hide()
        await self.async_push({"path": LIVI_RETURN_PAGE})

    # --- HTTP -----------------------------------------------------------------
    async def async_push_snapshot(self) -> bool:
        return await self.async_push(self.snapshot(), keepalive=True)

    async def async_push(self, patch: dict[str, Any], keepalive: bool = False) -> bool:
        """Ein Patch an LIVI. Leerer Patch nur als Erreichbarkeitsprüfung.

        Anfragen werden nicht gestapelt: Ist gerade eine unterwegs, wird der Patch mit
        den übrigen wartenden zusammengeführt (neuere Werte gewinnen). So entsteht kein
        Rückstau, wenn LIVI langsam antwortet – sonst kämen Schalterbefehle erst Minuten
        später an, weil vor ihnen jede GPS-Position einzeln abgearbeitet würde.
        """
        if not patch and not keepalive:
            return True
        fut: asyncio.Future[bool] = self.hass.loop.create_future()
        last = self._batches[-1] if self._batches else None
        if last is not None and last.can_take(patch):
            last.merge(patch)
            self.push_stats["merged"] += 1
        else:
            last = _Batch(patch)
            self._batches.append(last)
        last.keepalive |= keepalive
        last.waiters.append(fut)
        if self._sender is None or self._sender.done():
            self._sender = self.hass.async_create_background_task(
                self._send_loop(), "headunit telemetry sender"
            )
        return await fut

    async def _send_loop(self) -> None:
        while self._batches:
            batch = self._batches.pop(0)
            try:
                ok = await self._send(batch.patch, batch.keepalive)
            except Exception:  # noqa: BLE001 - Wartende nie hängen lassen
                _LOGGER.exception("Senden an LIVI fehlgeschlagen")
                ok = False
            for fut in batch.waiters:
                if not fut.done():
                    fut.set_result(ok)

    async def _send_v10(self, patch: dict[str, Any]) -> bool:
        # Wartungswerte gibt es erst ab v11
        patch = {k: v for k, v in patch.items() if k != "service"}
        try:
            async with self._session.post(
                self.telemetry_url,
                json=patch,
                timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S),
            ) as resp:
                ok = resp.status < 300
                self.last_error = None if ok else f"HTTP {resp.status}"
        except (aiohttp.ClientError, TimeoutError) as err:
            ok = False
            self.last_error = str(err) or type(err).__name__
            if isinstance(err, TimeoutError):
                self.push_stats["timeouts"] += 1
        return ok

    async def _send(self, patch: dict[str, Any], keepalive: bool) -> bool:
        sent_gps = None
        if isinstance(patch.get("gps"), dict):
            original = patch["gps"]
            sent_gps = self._unique_gps(original)
            patch = {**patch, "gps": sent_gps}
        t0 = time.monotonic()
        if self.api == "v11":
            ok = await self._send_viss(patch, keepalive)
        else:
            ok = await self._send_v10(patch)
        ms = round((time.monotonic() - t0) * 1000)
        self.push_stats["last_ms"] = ms
        self.push_stats["max_ms"] = max(self.push_stats["max_ms"], ms)
        if ms > 1000:
            _LOGGER.debug("LIVI antwortet langsam: %s ms", ms)
        was = self.available
        self.available = ok
        if ok:
            self.last_push = datetime.now().astimezone()
            if sent_gps is not None:
                self._last_gps = original
                self._sent_fix = tuple(sent_gps.get(k) for k in GPS_FIX_KEYS)
                self._last_gps_sent = time.monotonic()
                self.gps_stats["sent"] += 1
        if ok and was is False:
            _LOGGER.info("LIVI wieder erreichbar")
            if not keepalive:
                # LIVI war weg (Neustart?) – kompletten Stand nachschieben
                self.hass.async_create_task(self.async_push_snapshot())
        elif not ok and was is not False:
            _LOGGER.info("LIVI nicht erreichbar: %s", self.last_error)
        if was != ok or keepalive:
            self._notify()
        return ok

    async def _camview(self, path: str, params: dict[str, str] | None = None) -> bool:
        return await self._camview_json(path, params) is not None

    async def _camview_json(
        self, path: str, params: dict[str, str] | None = None
    ) -> dict[str, Any] | None:
        if not self.camview_enabled:
            return None
        port = self._opts.get(CONF_CAMVIEW_PORT, DEFAULT_CAMVIEW_PORT)
        url = f"http://{self._opts[CONF_HOST]}:{port}{path}"
        headers = {}
        if token := self._opts.get(CONF_CAMVIEW_TOKEN):
            headers["Authorization"] = f"Bearer {token}"
        body: dict[str, Any] | None = None
        try:
            async with self._session.get(
                url, params=params, headers=headers,
                timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S),
            ) as resp:
                ok = resp.status < 300
                if ok:
                    try:
                        data = await resp.json(content_type=None)
                    except ValueError:
                        data = None
                    body = data if isinstance(data, dict) else {}
                else:
                    _LOGGER.warning("camview %s: HTTP %s", path, resp.status)
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("camview %s nicht erreichbar: %s", path, err)
            ok = False
        if self.camview_available != ok:
            self.camview_available = ok
            self._notify()
        if body and isinstance(body.get("layouts"), dict):
            self._set_layouts(body["layouts"])
        return body

    def _set_layouts(self, layouts: dict[str, Any]) -> None:
        clean = {
            str(k): [int(c) for c in v]
            for k, v in layouts.items()
            if isinstance(v, list)
        }
        if clean != self.layouts:
            self.layouts = clean
            self._learn("layouts", clean)
            for cb in list(self._layout_listeners):
                cb()

    def add_layout_listener(self, cb: Callable[[], None]) -> CALLBACK_TYPE:
        self._layout_listeners.append(cb)
        return lambda: self._layout_listeners.remove(cb)

    async def async_camview_status(self) -> dict[str, Any] | None:
        return await self._camview_json("/status")

    async def async_layout(self, name: str | None) -> bool:
        """Layout in camview wählen und LIVIs Kameraseite öffnen; None = zurück zu Android Auto.

        LIVI öffnet eine Seite über das Telemetriefeld "path" nur, wenn es sich ändert –
        daher vorher ein Platzhalter, damit die Kameraseite jedes Mal aufgeht.
        """
        if name is None:
            ok = await self.async_camera_hide()
            await self.async_push({"path": LIVI_RETURN_PAGE})
            self.active_layout = None
            await self.panel.async_layout_changed(None)
            self._notify()
            return ok
        ok = await self.async_camera_show(layout=name)
        if ok:
            await self.async_push({"path": LIVI_PATH_RESET})
            await self.async_push({"path": LIVI_CAMERA_PAGE})
            self.active_layout = name
            await self.panel.async_layout_changed(name)
            self._notify()
        return ok

    async def async_camera_show(
        self, layout: str | None = None, cams: list[int] | None = None
    ) -> bool:
        params = {"layout": layout} if layout else {"cams": ",".join(map(str, cams or [1]))}
        return await self._camview("/show", params)

    async def async_camera_hide(self) -> bool:
        return await self._camview("/hide")

    # --- Agent: Meldungen und Fahrzeugansicht ---------------------------------
    async def _agent(self, method: str, path: str, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if not self.agent_enabled:
            return None
        port = self._opts.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT)
        url = f"http://{self._opts[CONF_HOST]}:{port}{path}"
        headers = {}
        if token := self._opts.get(CONF_AGENT_TOKEN):
            headers["Authorization"] = f"Bearer {token}"
        result: dict[str, Any] | None = None
        try:
            async with self._session.request(
                method, url, json=data, headers=headers,
                timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S + 7),
            ) as resp:
                body = await resp.json(content_type=None)
                ok = resp.status < 300
                if ok:
                    result = body
                else:
                    _LOGGER.warning("Agent %s: HTTP %s %s", path, resp.status, body)
                    if resp.status in (400, 401, 404):
                        raise ValueError(str(body.get("error", resp.status)) if isinstance(body, dict) else str(resp.status))
                reachable = ok or resp.status != 503
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Agent %s nicht erreichbar: %s", path, err)
            reachable = False
        changed = self.agent_available != reachable
        self.agent_available = reachable
        if result and isinstance(result.get("host"), dict) and result["host"].get("mac"):
            self._learn("mac", result["host"]["mac"])
        if result and isinstance(result.get("aa_bridge"), dict):
            self.aa_wifi.update(result["aa_bridge"])
        if result and isinstance(result.get("view"), dict):
            vis = bool(result["view"].get("visible"))
            changed |= vis != self.view_visible
            self.view_visible, self.view_url = vis, result["view"].get("url")
        if changed:
            self._notify()
        return result

    async def async_agent_status(self) -> dict[str, Any] | None:
        return await self._agent("GET", "/status")

    async def async_agent_updates(self) -> None:
        """Stand der Wartung holen; bei Fehlern bleibt der letzte Stand stehen."""
        try:
            result = await self._agent("GET", "/updates")
        except ValueError:      # älterer Agent ohne /updates
            return
        if not result:
            return
        upd, job = result.get("updates"), result.get("job")
        changed = False
        if upd is not None and upd != self.updates:
            self.updates = upd
            self._learn("updates", upd)
            changed = True
        if job is not None and job != self.update_job:
            self.update_job = job
            self._learn("update_job", job)
            changed = True
        if changed:
            self._notify()

    async def async_update_run(self, target: str) -> None:
        """Wartung auf der Headunit starten: check | os | livi | headunit."""
        if not self.agent_available:
            raise ValueError("Headunit nicht erreichbar")
        result = await self._agent("POST", "/updates/run", {"target": target})
        if result is None:
            raise ValueError("Wartung läuft bereits oder konnte nicht gestartet werden")
        # Sofort als laufend anzeigen; der echte Stand kommt mit der nächsten Abfrage
        self.update_job = {"target": target, "state": "running", "started": int(time.time())}
        self._notify()

    def update_running(self, target: str | None = None) -> bool:
        job = self.update_job or {}
        if job.get("state") != "running" or (target is not None and job.get("target") != target):
            return False
        # Hängengebliebener Stand (z. B. Headunit während der Wartung ausgeschaltet)
        return time.time() - (job.get("started") or 0) < 2 * 3600

    async def async_agent_health(self) -> None:
        """CPU, RAM, Datenträger, Temperatur, Dienste, SMART (Agent ab 06.12.)."""
        try:
            result = await self._agent("GET", "/health")
        except ValueError:      # älterer Agent ohne /health
            result = None
        if result != self.health:
            self.health = result
            self._notify()

    async def async_notify(
        self, title: str, message: str = "", level: str = "info", timeout: float | None = None
    ) -> bool:
        data: dict[str, Any] = {"title": title, "message": message, "level": level}
        if timeout is not None:
            data["timeout"] = timeout
        return await self._agent("POST", "/notify", data) is not None

    async def async_view_show(self, url: str | None = None, path: str | None = None) -> bool:
        data: dict[str, Any] = {}
        if url:
            data["url"] = url
        else:
            data["path"] = path or self._opts.get(CONF_VIEW_PATH, DEFAULT_VIEW_PATH)
        return await self._agent("POST", "/view/show", data) is not None

    async def async_view_hide(self) -> bool:
        return await self._agent("POST", "/view/hide") is not None

    # --- Funk-Overlay (HA-HAM-Hotspot) ------------------------------------------
    def radio_entities(self) -> dict[str, str]:
        """TS1/TS2 aktueller und letzter Anrufer aus dem Präfix (wie beim Caller Board)."""
        prefix = (self._opts.get(CONF_RADIO_PREFIX) or DEFAULT_RADIO_PREFIX).strip()
        return {
            f"ts{n}_{state}": f"{prefix}_ts{n}_{state}_caller"
            for n in (1, 2) for state in ("current", "last")
        }

    @property
    def radio_on(self) -> bool:
        return bool(self.learned.get("radio_on"))

    def _call(self, entity_id: str) -> dict[str, Any] | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable", "", "None"):
            return None
        call = {k: state.attributes.get(k) for k in RADIO_FIELDS}
        call["callsign"] = call["callsign"] or state.state
        return {k: v for k, v in call.items() if v not in (None, "")}

    def radio_data(self) -> dict[str, Any]:
        ents = self.radio_entities()
        return {
            "position": self._opts.get(CONF_RADIO_POSITION, DEFAULT_RADIO_POSITION),
            "opacity": float(self._opts.get(CONF_RADIO_OPACITY, DEFAULT_RADIO_OPACITY)),
            "width_pct": float(self._opts.get(CONF_RADIO_WIDTH, DEFAULT_RADIO_WIDTH)),
            "slots": [
                {"slot": n, "current": self._call(ents[f"ts{n}_current"]),
                 "last": self._call(ents[f"ts{n}_last"])}
                for n in (1, 2)
            ],
        }

    async def async_radio_set(self, on: bool) -> None:
        """Schalter „Funk-Overlay“."""
        self._learn("radio_on", on)
        if on:
            await self.async_radio_update()
        else:
            await self._radio_hide()
        self._notify()

    @callback
    def _schedule_radio(self) -> None:
        if self._radio_cancel is None:
            @callback
            def _run(_now: datetime) -> None:
                self._radio_cancel = None
                self.hass.async_create_task(self.async_radio_update())
            self._radio_cancel = async_call_later(self.hass, PUSH_COALESCE_S, _run)

    async def async_radio_update(self, expired: bool = False) -> None:
        """Overlay zeigen bzw. aktualisieren (expired: Nachlauf-Timer ist abgelaufen).

        Automatik: zeigen, solange ein Ruf läuft oder kurz nachdem einer neu bei
        „Last Caller“ aufgetaucht ist, dann noch den Nachlauf lang. Kurze Rufe sieht
        HA-HAM-Hotspot oft gar nicht als laufend (Abfrage alle paar Sekunden) – sie
        erscheinen gleich als letzter Anrufer und zählen deshalb auch als Aktivität.
        Ausgeblendet wird nur über den Nachlauf-Timer.
        """
        if not (self.radio_on and self.agent_enabled):
            return
        data = self.radio_data()
        if self._opts.get(CONF_RADIO_AUTO):
            active = any(s["current"] for s in data["slots"])
            lasts = tuple(
                (s["last"] or {}).get("callsign", "") + "|" + str((s["last"] or {}).get("timestamp", ""))
                for s in data["slots"]
            )
            new_last = self._radio_lasts is not None and lasts != self._radio_lasts
            self._radio_lasts = lasts
            hold = max(float(self._opts.get(CONF_RADIO_HOLD, DEFAULT_RADIO_HOLD)), 5.0)
            # Nachlauf zählt ab Rufende, nicht ab Rufbeginn
            if active or new_last or self._radio_was_active:
                self._radio_last_active = time.monotonic()
            self._radio_was_active = active
            if self._radio_hold_cancel:
                self._radio_hold_cancel()
                self._radio_hold_cancel = None
            if active:
                pass                      # läuft: kein Timer, erst nach Rufende
            elif expired and not new_last:
                await self._radio_hide()
                return
            elif time.monotonic() - self._radio_last_active < hold:
                @callback
                def _expire(_now: datetime) -> None:
                    self._radio_hold_cancel = None
                    self.hass.async_create_task(self.async_radio_update(expired=True))
                wait = hold - (time.monotonic() - self._radio_last_active)
                self._radio_hold_cancel = async_call_later(self.hass, max(wait, 0.5), _expire)
            else:
                await self._radio_hide()
                return
        try:
            ok = await self._agent("POST", "/overlay", data) is not None
        except ValueError as err:
            _LOGGER.warning("Funk-Overlay: %s", err)
            ok = False
        if ok != self.radio_visible:
            self.radio_visible = ok
            self._notify()

    async def _radio_hide(self) -> None:
        if self._radio_hold_cancel:
            self._radio_hold_cancel()
            self._radio_hold_cancel = None
        if self.agent_enabled and self.radio_visible:
            try:
                await self._agent("POST", "/overlay/hide")
            except ValueError:
                pass
        if self.radio_visible:
            self.radio_visible = False
            self._notify()

    # --- Ein/Aus -----------------------------------------------------------------
    async def async_power(self, action: str) -> bool:
        """Herunterfahren ("poweroff") oder Neustart ("reboot") über den Agent."""
        return await self._agent("POST", "/power", {"action": action}) is not None

    @property
    def wol_mac(self) -> str | None:
        return self._opts.get(CONF_WOL_MAC) or self.learned.get("mac")

    async def async_wake(self) -> None:
        """Wake-on-LAN: Magic Packet an die (eingetragene oder gelernte) MAC-Adresse."""
        mac = self.wol_mac
        if not mac:
            raise ValueError("MAC-Adresse unbekannt (Agent noch nie erreicht und keine eingetragen)")
        packet = magic_packet(mac)
        target = self._opts.get(CONF_WOL_BROADCAST) or DEFAULT_WOL_BROADCAST

        def send() -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.sendto(packet, (target, WOL_PORT))

        await self.hass.async_add_executor_job(send)
        _LOGGER.info("Wake-on-LAN an %s über %s gesendet", mac, target)


def magic_packet(mac: str) -> bytes:
    """6× 0xFF, dann 16× die MAC-Adresse."""
    hexmac = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(hexmac) != 12:
        raise ValueError(f"ungültige MAC-Adresse: {mac}")
    return b"\xff" * 6 + bytes.fromhex(hexmac) * 16
