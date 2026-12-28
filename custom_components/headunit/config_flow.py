"""Einrichtung und Optionen."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.ssl import get_default_no_verify_context

from .viss import DEFAULT_PORT as VISS_DEFAULT_PORT
from .const import (
    CONF_AAW_PHONES,
    CONF_AAW_PORT,
    DEFAULT_AAW_PORT,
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
    CONF_SERVICE_OIL,
    CONF_SERVICE_TASKS,
    CONF_VSTAT_INVERT,
    CONF_VSTAT_MAP,
    CONF_VSTAT_SIDE,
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
    PANEL_SIDES,
    CONF_LIVI_API,
    CONF_LIVI_PIN,
    CONF_LIVI_TOKEN,
    LIVI_APIS,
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
    RADIO_POSITIONS,
    CONF_AGENT_ENABLED,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_VIEW_PATH,
    CONF_WOL_BROADCAST,
    CONF_WOL_MAC,
    DEFAULT_WOL_BROADCAST,
    DEFAULT_AGENT_PORT,
    DEFAULT_VIEW_PATH,
    CONF_CAMVIEW_ENABLED,
    CONF_CAMVIEW_PORT,
    CONF_CAMVIEW_TOKEN,
    BELTS,
    CAR_TYPES,
    CONF_CAR_TYPE,
    CONF_GPS_COMPASS,
    CONF_GPS_REPEAT,
    CONF_GPS_TELTONIKA,
    CONF_LANGUAGE,
    CONF_TEMP_UNIT,
    CONF_UNITS,
    DOORS,
    CONF_GPS_ACCURACY,
    CONF_GPS_ALTITUDE,
    CONF_GPS_HEADING,
    CONF_GPS_SPEED,
    CONF_GPS_TRACKER,
    CONF_REVERSE_CAMERA,
    CONF_REVERSE_HIDE_DELAY,
    CONF_REVERSE_LAYOUT,
    CONF_TELEMETRY_PORT,
    CONF_TIRE_MAX,
    CONF_TIRE_MIN,
    CONF_TIRE_WARNING,
    TELLTALES,
    TIRES,
    DEFAULT_CAMVIEW_PORT,
    DEFAULT_REVERSE_HIDE_DELAY,
    DEFAULT_REVERSE_LAYOUT,
    DEFAULT_TELEMETRY_PORT,
    DOMAIN,
    FIELDS,
    HTTP_TIMEOUT_S,
)

PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))


async def _probe(hass, host: str, port: int) -> bool:
    """LIVI erreichbar? Ab v11 per VISS (HTTPS 6443, Lesen ohne Token), bis v10 per
    leerem Telemetrie-Patch (204)."""
    session = async_get_clientsession(hass)
    try:
        # Selbst signiertes Zertifikat: hier nur „antwortet LIVI?“, die Pin-Prüfung kommt im Betrieb
        async with session.get(
            f"https://{host}:{VISS_DEFAULT_PORT}/Vehicle/Speed",
            ssl=get_default_no_verify_context(),
            timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S),
        ) as resp:
            if resp.status < 500:
                return True
    except (aiohttp.ClientError, TimeoutError):
        pass
    try:
        async with session.post(
            f"http://{host}:{port}/telemetry",
            json={},
            timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_S),
        ) as resp:
            return resp.status < 300
    except (aiohttp.ClientError, TimeoutError):
        return False


class HeadunitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Headunit hinzufügen."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_TELEMETRY_PORT]
            await self.async_set_unique_id(f"{host}:{port}")
            self._abort_if_unique_id_configured()
            if not await _probe(self.hass, host, port) and not user_input.get("skip_check"):
                errors["base"] = "cannot_connect"
            else:
                data = {k: v for k, v in user_input.items() if k != "skip_check"}
                data[CONF_HOST] = host
                return self.async_create_entry(title=user_input[CONF_NAME], data=data)

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Headunit"): str,
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_TELEMETRY_PORT, default=DEFAULT_TELEMETRY_PORT): PORT,
                vol.Optional("skip_check", default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HeadunitOptionsFlow()


def _entity(domains: tuple[str, ...] | list[str]) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=list(domains)))


class HeadunitOptionsFlow(OptionsFlow):
    """Zuordnung Entitäten -> LIVI-Felder, GPS, camview."""

    def __init__(self) -> None:
        self._opts: dict[str, Any] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["general", "vehicle", "tires", "doors", "telltales", "gps", "camview", "agent", "radio", "panel", "vehicle_status", "service", "aa_wifi", "api"])

    def _current(self) -> dict[str, Any]:
        return {**self.config_entry.options, **self._opts}

    def _save(self, user_input: dict[str, Any], keys: list[str]) -> ConfigFlowResult:
        merged = {k: v for k, v in self._current().items() if k not in keys}
        # Geleerte Felder entfernen statt leere Strings zu speichern
        merged.update({k: v for k, v in user_input.items() if v not in (None, "")})
        return self.async_create_entry(data=merged)

    async def async_step_vehicle(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [f.key for f in FIELDS]
        if user_input is not None:
            return self._save(user_input, keys)
        schema = vol.Schema({vol.Optional(f.key): _entity(f.domains) for f in FIELDS})
        return self.async_show_form(
            step_id="vehicle",
            data_schema=self.add_suggested_values_to_schema(schema, self._current()),
        )

    async def async_step_tires(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [t[0] for t in TIRES] + [CONF_TIRE_WARNING, CONF_TIRE_MIN, CONF_TIRE_MAX]
        if user_input is not None:
            return self._save(user_input, keys)
        sensor = _entity(("sensor", "input_number"))
        bar = selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, max=12, step=0.1, unit_of_measurement="bar",
                                          mode=selector.NumberSelectorMode.BOX)
        )
        schema = vol.Schema(
            {
                **{vol.Optional(t[0]): sensor for t in TIRES},
                vol.Optional(CONF_TIRE_WARNING): _entity(("binary_sensor", "input_boolean")),
                vol.Optional(CONF_TIRE_MIN): bar,
                vol.Optional(CONF_TIRE_MAX): bar,
            }
        )
        return self.async_show_form(
            step_id="tires",
            data_schema=self.add_suggested_values_to_schema(schema, self._current()),
        )

    async def async_step_telltales(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [f"telltale_{t}" for t in TELLTALES]
        if user_input is not None:
            return self._save(user_input, keys)
        ent = _entity(("binary_sensor", "input_boolean", "switch", "light"))
        schema = vol.Schema({vol.Optional(k): ent for k in keys})
        return self.async_show_form(
            step_id="telltales",
            data_schema=self.add_suggested_values_to_schema(schema, self._current()),
        )

    async def async_step_general(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_CAR_TYPE, CONF_UNITS, CONF_TEMP_UNIT, CONF_LANGUAGE]
        if user_input is not None:
            return self._save(user_input, keys)

        def pick(options: list[str] | tuple[str, ...], key: str) -> selector.SelectSelector:
            return selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(options), translation_key=key,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_CAR_TYPE): pick(list(CAR_TYPES), CONF_CAR_TYPE),
                vol.Optional(CONF_UNITS): pick(["metric", "imperial"], CONF_UNITS),
                vol.Optional(CONF_TEMP_UNIT): pick(["c", "f"], CONF_TEMP_UNIT),
                vol.Optional(CONF_LANGUAGE): str,
            }
        )
        return self.async_show_form(
            step_id="general",
            data_schema=self.add_suggested_values_to_schema(schema, self._current()),
        )

    async def async_step_doors(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [d[0] for d in DOORS + BELTS]
        if user_input is not None:
            return self._save(user_input, keys)
        ent = _entity(("binary_sensor", "input_boolean", "switch", "cover"))
        schema = vol.Schema({vol.Optional(k): ent for k in keys})
        return self.async_show_form(
            step_id="doors",
            data_schema=self.add_suggested_values_to_schema(schema, self._current()),
        )

    async def async_step_gps(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_GPS_TELTONIKA, CONF_GPS_REPEAT, CONF_GPS_COMPASS, CONF_GPS_TRACKER, CONF_GPS_ALTITUDE,
                CONF_GPS_SPEED, CONF_GPS_HEADING, CONF_GPS_ACCURACY]
        if user_input is not None:
            return self._save(user_input, keys)
        cur = self._current()
        sensor = _entity(("sensor", "input_number"))
        schema = vol.Schema(
            {
                vol.Required(CONF_GPS_TELTONIKA, default=cur.get(CONF_GPS_TELTONIKA, False)): bool,
                vol.Required(CONF_GPS_REPEAT, default=cur.get(CONF_GPS_REPEAT, True)): bool,
                vol.Optional(CONF_GPS_COMPASS): sensor,
                vol.Optional(CONF_GPS_TRACKER): _entity(("device_tracker",)),
                vol.Optional(CONF_GPS_ALTITUDE): sensor,
                vol.Optional(CONF_GPS_SPEED): sensor,
                vol.Optional(CONF_GPS_HEADING): sensor,
                vol.Optional(CONF_GPS_ACCURACY): sensor,
            }
        )
        return self.async_show_form(
            step_id="gps",
            data_schema=self.add_suggested_values_to_schema(schema, self._current()),
        )

    async def async_step_camview(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [
            CONF_CAMVIEW_ENABLED, CONF_CAMVIEW_PORT, CONF_CAMVIEW_TOKEN,
            CONF_REVERSE_CAMERA, CONF_REVERSE_LAYOUT, CONF_REVERSE_HIDE_DELAY,
        ]
        if user_input is not None:
            return self._save(user_input, keys)
        cur = self._current()
        schema = vol.Schema(
            {
                vol.Required(CONF_CAMVIEW_ENABLED, default=cur.get(CONF_CAMVIEW_ENABLED, False)): bool,
                vol.Required(CONF_CAMVIEW_PORT, default=cur.get(CONF_CAMVIEW_PORT, DEFAULT_CAMVIEW_PORT)): PORT,
                vol.Optional(CONF_CAMVIEW_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(CONF_REVERSE_CAMERA, default=cur.get(CONF_REVERSE_CAMERA, True)): bool,
                vol.Required(
                    CONF_REVERSE_LAYOUT, default=cur.get(CONF_REVERSE_LAYOUT, DEFAULT_REVERSE_LAYOUT)
                ): str,
                vol.Required(
                    CONF_REVERSE_HIDE_DELAY,
                    default=cur.get(CONF_REVERSE_HIDE_DELAY, DEFAULT_REVERSE_HIDE_DELAY),
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=60)),
            }
        )
        return self.async_show_form(
            step_id="camview",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_CAMVIEW_TOKEN: cur.get(CONF_CAMVIEW_TOKEN)}
            ),
        )

    async def async_step_api(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_LIVI_API, CONF_LIVI_TOKEN, CONF_LIVI_PIN]
        errors: dict[str, str] = {}
        if user_input is not None:
            pin = (user_input.get(CONF_LIVI_PIN) or "").strip()
            if pin and not pin.startswith("sha256//"):
                errors[CONF_LIVI_PIN] = "invalid_pin"
            else:
                return self._save(user_input, keys)
        cur = self._current()
        schema = vol.Schema(
            {
                vol.Required(CONF_LIVI_API, default=cur.get(CONF_LIVI_API, "auto")): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=list(LIVI_APIS), translation_key=CONF_LIVI_API,
                                                  mode=selector.SelectSelectorMode.LIST)
                ),
                vol.Optional(CONF_LIVI_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional(CONF_LIVI_PIN): str,
            }
        )
        return self.async_show_form(
            step_id="api", errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, cur),
        )

    async def async_step_radio(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_RADIO_PREFIX, CONF_RADIO_POSITION, CONF_RADIO_WIDTH, CONF_RADIO_OPACITY,
                CONF_RADIO_AUTO, CONF_RADIO_HOLD]
        if user_input is not None:
            return self._save(user_input, keys)
        cur = self._current()
        schema = vol.Schema(
            {
                vol.Required(CONF_RADIO_PREFIX, default=cur.get(CONF_RADIO_PREFIX, DEFAULT_RADIO_PREFIX)): str,
                vol.Required(
                    CONF_RADIO_POSITION, default=cur.get(CONF_RADIO_POSITION, DEFAULT_RADIO_POSITION)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(RADIO_POSITIONS), translation_key=CONF_RADIO_POSITION,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(
                    CONF_RADIO_WIDTH, default=cur.get(CONF_RADIO_WIDTH, DEFAULT_RADIO_WIDTH)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=30, max=100, step=5, unit_of_measurement="%",
                                                  mode=selector.NumberSelectorMode.SLIDER)
                ),
                vol.Required(
                    CONF_RADIO_OPACITY, default=cur.get(CONF_RADIO_OPACITY, DEFAULT_RADIO_OPACITY)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0.2, max=1.0, step=0.05,
                                                  mode=selector.NumberSelectorMode.SLIDER)
                ),
                vol.Required(CONF_RADIO_AUTO, default=cur.get(CONF_RADIO_AUTO, False)): bool,
                vol.Required(
                    CONF_RADIO_HOLD, default=cur.get(CONF_RADIO_HOLD, DEFAULT_RADIO_HOLD)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=600, step=5, unit_of_measurement="s",
                                                  mode=selector.NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="radio", data_schema=schema)

    async def async_step_aa_wifi(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_AAW_PHONES, CONF_AAW_PORT]
        if user_input is not None:
            return self._save(user_input, keys)
        cur = self._current()
        schema = vol.Schema(
            {
                vol.Optional(CONF_AAW_PHONES): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", multiple=True)),
                vol.Required(CONF_AAW_PORT, default=cur.get(CONF_AAW_PORT, DEFAULT_AAW_PORT)):
                    selector.NumberSelector(selector.NumberSelectorConfig(
                        min=1, max=65535, step=1, mode=selector.NumberSelectorMode.BOX)),
            }
        )
        return self.async_show_form(step_id="aa_wifi", data_schema=self.add_suggested_values_to_schema(schema, cur))

    async def async_step_panel(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_PANEL_LAYOUT, CONF_PANEL_TITLE, CONF_PANEL_LEVEL, CONF_PANEL_LEVEL_LABEL,
                CONF_PANEL_WARN, CONF_PANEL_VALVE, CONF_PANEL_VALVE_LABEL, CONF_PANEL_POWER,
                CONF_PANEL_POWER_LABEL, CONF_PANEL_POWER_OFF, CONF_PANEL_INFO, CONF_PANEL_SIDE,
                CONF_PANEL_LOCK_SPEED, CONF_PANEL_CALLBACK]
        if user_input is not None:
            return self._save(user_input, keys)
        cur = self._current()
        text = selector.TextSelector()
        schema = vol.Schema(
            {
                vol.Required(CONF_PANEL_LAYOUT, default=cur.get(CONF_PANEL_LAYOUT, DEFAULT_PANEL_LAYOUT)): str,
                vol.Optional(CONF_PANEL_TITLE, default=cur.get(CONF_PANEL_TITLE, DEFAULT_PANEL_TITLE)): text,
                vol.Optional(CONF_PANEL_LEVEL): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")),
                vol.Optional(CONF_PANEL_LEVEL_LABEL, default=cur.get(CONF_PANEL_LEVEL_LABEL, DEFAULT_PANEL_LEVEL_LABEL)): text,
                vol.Required(CONF_PANEL_WARN, default=cur.get(CONF_PANEL_WARN, DEFAULT_PANEL_WARN)):
                    selector.NumberSelector(selector.NumberSelectorConfig(
                        min=0, max=100, step=5, unit_of_measurement="%", mode=selector.NumberSelectorMode.BOX)),
                vol.Optional(CONF_PANEL_VALVE): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["valve", "switch"])),
                vol.Optional(CONF_PANEL_VALVE_LABEL, default=cur.get(CONF_PANEL_VALVE_LABEL, DEFAULT_PANEL_VALVE_LABEL)): text,
                vol.Optional(CONF_PANEL_POWER): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["switch", "input_boolean"])),
                vol.Optional(CONF_PANEL_POWER_LABEL, default=cur.get(CONF_PANEL_POWER_LABEL, DEFAULT_PANEL_POWER_LABEL)): text,
                vol.Required(CONF_PANEL_POWER_OFF, default=cur.get(CONF_PANEL_POWER_OFF, 0)):
                    selector.NumberSelector(selector.NumberSelectorConfig(
                        min=0, max=600, step=1, unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX)),
                vol.Optional(CONF_PANEL_INFO): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", multiple=True)),
                vol.Required(CONF_PANEL_SIDE, default=cur.get(CONF_PANEL_SIDE, "right")):
                    selector.SelectSelector(selector.SelectSelectorConfig(
                        options=list(PANEL_SIDES), translation_key=CONF_PANEL_SIDE,
                        mode=selector.SelectSelectorMode.LIST)),
                vol.Required(CONF_PANEL_LOCK_SPEED, default=cur.get(CONF_PANEL_LOCK_SPEED, DEFAULT_PANEL_LOCK_SPEED)):
                    selector.NumberSelector(selector.NumberSelectorConfig(
                        min=0, max=50, step=1, unit_of_measurement="km/h", mode=selector.NumberSelectorMode.BOX)),
                vol.Optional(CONF_PANEL_CALLBACK): text,
            }
        )
        return self.async_show_form(step_id="panel", data_schema=self.add_suggested_values_to_schema(schema, cur))

    async def async_step_vehicle_status(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Fahrzeugstatus: je Element (Geometrie vom Agent) eine Entität."""
        bridge = getattr(self.config_entry, "runtime_data", None)
        if bridge is None or not bridge.agent_enabled:
            return self.async_abort(reason="agent_required")
        vstat = bridge.vstat
        elements = await vstat.async_fetch_layout() or vstat.elements
        if not elements:
            return self.async_abort(reason="no_vehicle_layout")
        # Feldnamen = Bezeichnungen aus vehicle.toml (eindeutig gemacht)
        fields: dict[str, dict[str, Any]] = {}
        for el in elements:
            name = el["label"] if el["label"] not in fields else f"{el['label']} ({el['id']})"
            fields[name] = el
        cur = self._current()
        mapping = dict(cur.get(CONF_VSTAT_MAP) or {})
        if user_input is not None:
            new_map = {el["id"]: user_input.get(name) for name, el in fields.items() if user_input.get(name)}
            return self._save(
                {CONF_VSTAT_MAP: new_map, CONF_VSTAT_SIDE: user_input.get(CONF_VSTAT_SIDE),
                 CONF_VSTAT_INVERT: user_input.get(CONF_VSTAT_INVERT) or []},
                [CONF_VSTAT_MAP, CONF_VSTAT_SIDE, CONF_VSTAT_INVERT],
            )
        domains = {
            "open": ["binary_sensor", "cover", "valve", "switch", "input_boolean", "sensor"],
            "window": ["binary_sensor", "cover", "switch", "input_boolean", "sensor"],
            "lock": ["lock", "binary_sensor", "input_boolean", "sensor"],
            "shore": ["binary_sensor", "switch", "input_boolean", "sensor"],
        }
        schema: dict[Any, Any] = {
            vol.Required(CONF_VSTAT_SIDE, default=cur.get(CONF_VSTAT_SIDE, "right")):
                selector.SelectSelector(selector.SelectSelectorConfig(
                    options=list(PANEL_SIDES), translation_key=CONF_PANEL_SIDE,
                    mode=selector.SelectSelectorMode.LIST)),
        }
        suggested: dict[str, Any] = {CONF_VSTAT_INVERT: cur.get(CONF_VSTAT_INVERT) or []}
        for name, el in fields.items():
            schema[vol.Optional(name)] = _entity(domains.get(el["kind"], domains["open"]))
            if mapping.get(el["id"]):
                suggested[name] = mapping[el["id"]]
        schema[vol.Optional(CONF_VSTAT_INVERT)] = selector.EntitySelector(
            selector.EntitySelectorConfig(multiple=True))
        return self.async_show_form(
            step_id="vehicle_status",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), suggested),
        )

    async def async_step_service(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Wartung an LIVI: Aufgaben aus HA-TravelLog."""
        keys = [CONF_SERVICE_TASKS, CONF_SERVICE_OIL]
        if user_input is not None:
            return self._save(user_input, keys)
        schema = vol.Schema(
            {
                vol.Optional(CONF_SERVICE_TASKS): selector.EntitySelector(
                    selector.EntitySelectorConfig(integration="travellog", domain="sensor", multiple=True)),
                vol.Optional(CONF_SERVICE_OIL): selector.EntitySelector(
                    selector.EntitySelectorConfig(integration="travellog", domain="sensor")),
            }
        )
        return self.async_show_form(step_id="service", data_schema=self.add_suggested_values_to_schema(schema, self._current()))

    async def async_step_agent(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        keys = [CONF_AGENT_ENABLED, CONF_AGENT_PORT, CONF_AGENT_TOKEN, CONF_VIEW_PATH,
                CONF_WOL_MAC, CONF_WOL_BROADCAST]
        if user_input is not None:
            return self._save(user_input, keys)
        cur = self._current()
        schema = vol.Schema(
            {
                vol.Required(CONF_AGENT_ENABLED, default=cur.get(CONF_AGENT_ENABLED, False)): bool,
                vol.Required(CONF_AGENT_PORT, default=cur.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT)): PORT,
                vol.Optional(CONF_AGENT_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(CONF_VIEW_PATH, default=cur.get(CONF_VIEW_PATH, DEFAULT_VIEW_PATH)): str,
                vol.Optional(CONF_WOL_MAC): str,
                vol.Required(
                    CONF_WOL_BROADCAST, default=cur.get(CONF_WOL_BROADCAST, DEFAULT_WOL_BROADCAST)
                ): str,
            }
        )
        return self.async_show_form(
            step_id="agent",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_AGENT_TOKEN: cur.get(CONF_AGENT_TOKEN), CONF_WOL_MAC: cur.get(CONF_WOL_MAC)}
            ),
        )
