"""Integrationstests mit der Home-Assistant-Testumgebung."""

import asyncio
import json

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries  # noqa: E402
from homeassistant.const import CONF_HOST, CONF_NAME  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant_custom_component.common import (  # noqa: E402
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.headunit.const import DOMAIN  # noqa: E402

URL = "http://hu.local:4000/telemetry"
CAM = "http://hu.local:8088"


def _bodies(aioclient_mock):
    return [json.loads(c[2]) if isinstance(c[2], (str, bytes)) else c[2]
            for c in aioclient_mock.mock_calls if str(c[1]) == URL]


async def _setup(hass, aioclient_mock, options):
    aioclient_mock.post(URL, status=204)
    if options.get("camview_enabled"):
        aioclient_mock.get(f"{CAM}/status", json={"layouts": {}})
    if options.get("agent_enabled"):
        aioclient_mock.get("http://hu.local:8090/health", status=404, json={"error": "not found"})
        aioclient_mock.get("http://hu.local:8090/updates", status=404, json={"error": "not found"})
        if not options.get("_v11"):
            aioclient_mock.get("http://hu.local:8090/livi/credentials", status=404,
                               json={"error": "livi-core nicht gefunden"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Headunit",
        data={CONF_NAME: "Headunit", CONF_HOST: "hu.local", "telemetry_port": 4000},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _settle(hass):
    await asyncio.sleep(0.3)  # Bündelungsfenster 200 ms
    await hass.async_block_till_done()


async def test_config_flow(hass, aioclient_mock):
    aioclient_mock.get("https://hu.local:6443/Vehicle/Speed", exc=asyncio.TimeoutError())
    aioclient_mock.post(URL, status=204)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_NAME: "Headunit", CONF_HOST: "hu.local", "telemetry_port": 4000},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == "hu.local"


async def test_config_flow_v11(hass, aioclient_mock):
    """LIVI ab v11: Port 4000 zu, VISS auf 6443 antwortet (Lesen ohne Token)."""
    aioclient_mock.get("https://hu.local:6443/Vehicle/Speed", json={"data": {"path": "Vehicle.Speed"}})
    aioclient_mock.post(URL, exc=asyncio.TimeoutError())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_NAME: "Headunit", CONF_HOST: "hu.local", "telemetry_port": 4000},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_config_flow_cannot_connect(hass, aioclient_mock):
    aioclient_mock.get("https://hu.local:6443/Vehicle/Speed", exc=asyncio.TimeoutError())
    aioclient_mock.post(URL, exc=asyncio.TimeoutError())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_NAME: "Headunit", CONF_HOST: "hu.local", "telemetry_port": 4000},
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_snapshot_and_changes(hass, aioclient_mock):
    hass.states.async_set("sensor.tacho", "36", {"unit_of_measurement": "km/h"})
    hass.states.async_set("binary_sensor.rueckwaerts", "off")
    hass.states.async_set(
        "device_tracker.rutx", "not_home",
        {"latitude": 47.72, "longitude": 10.31, "gps_accuracy": 5},
    )
    await _setup(hass, aioclient_mock, {
        "speedKph": "sensor.tacho",
        "reverse": "binary_sensor.rueckwaerts",
        "gps_tracker": "device_tracker.rutx",
    })
    first = _bodies(aioclient_mock)[0]
    assert first == {
        "speedKph": 36.0, "reverse": False,
        "gps": {"lat": 47.72, "lng": 10.31, "accuracyM": 5.0},
    }
    assert hass.states.get("binary_sensor.headunit_livi_reachable").state == "on"

    n = len(_bodies(aioclient_mock))
    hass.states.async_set("sensor.tacho", "10", {"unit_of_measurement": "m/s"})
    hass.states.async_set("binary_sensor.rueckwaerts", "on")
    await _settle(hass)
    bodies = _bodies(aioclient_mock)[n:]
    assert bodies == [{"speedKph": 36.0, "reverse": True}]  # gebündelt in einem Push


async def test_unreachable_then_back_sends_snapshot(hass, aioclient_mock):
    hass.states.async_set("sensor.tacho", "50", {"unit_of_measurement": "km/h"})
    entry = await _setup(hass, aioclient_mock, {"speedKph": "sensor.tacho"})
    bridge = entry.runtime_data

    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, exc=asyncio.TimeoutError())
    assert not await bridge.async_push({"speedKph": 1})
    assert bridge.available is False
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    assert await bridge.async_push({"speedKph": 60})
    bodies = _bodies(aioclient_mock)
    assert bodies[0] == {"speedKph": 60}
    assert bodies[1] == {"speedKph": 50.0}  # kompletter Stand hinterher


async def test_reverse_triggers_camview(hass, aioclient_mock):
    aioclient_mock.get(f"{CAM}/show", status=200)
    aioclient_mock.get(f"{CAM}/hide", status=200)
    hass.states.async_set("binary_sensor.rueckwaerts", "off")
    await _setup(hass, aioclient_mock, {
        "reverse": "binary_sensor.rueckwaerts",
        "camview_enabled": True, "camview_port": 8088, "camview_token": "geheim",
        "reverse_camera": True, "reverse_layout": "reverse", "reverse_hide_delay": 0,
    })
    hass.states.async_set("binary_sensor.rueckwaerts", "on")
    await _settle(hass)
    shows = [c for c in aioclient_mock.mock_calls if str(c[1]).startswith(f"{CAM}/show")]
    assert shows and "layout=reverse" in str(shows[0][1])
    assert shows[0][3]["Authorization"] == "Bearer geheim"

    hass.states.async_set("binary_sensor.rueckwaerts", "off")
    await hass.async_block_till_done()
    async_fire_time_changed(hass)
    await _settle(hass)
    assert any(str(c[1]).startswith(f"{CAM}/hide") for c in aioclient_mock.mock_calls)


async def test_service_push(hass, aioclient_mock):
    await _setup(hass, aioclient_mock, {})
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    await hass.services.async_call(
        DOMAIN, "push_telemetry", {"data": {"gear": "D"}}, blocking=True
    )
    assert _bodies(aioclient_mock) == [{"gear": "D"}]


def _reset(aioclient_mock):
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    aioclient_mock.get(f"{CAM}/show", status=200)
    aioclient_mock.get(f"{CAM}/hide", status=200)


async def test_override_switches(hass, aioclient_mock):
    aioclient_mock.get(f"{CAM}/show", status=200)
    aioclient_mock.get(f"{CAM}/hide", status=200)
    hass.states.async_set("sensor.nacht", "off")
    entry = await _setup(hass, aioclient_mock, {
        "nightMode": "sensor.nacht",
        "camview_enabled": True, "camview_port": 8088,
        "reverse_camera": True, "reverse_layout": "reverse", "reverse_hide_delay": 0,
    })
    rev = "switch.headunit_reverse_gear_override"
    night = "switch.headunit_night_mode_override"
    assert hass.states.get(rev).state == "off"

    # Rückwärtsgang erzwingen -> sofort gesendet, camview zeigt Layout
    _reset(aioclient_mock)
    await hass.services.async_call("switch", "turn_on", {"entity_id": rev}, blocking=True)
    await hass.async_block_till_done()
    bodies = _bodies(aioclient_mock)
    assert {"reverse": True, "gear": "R"} in bodies
    # LIVIs Kameraseite wird selbst geöffnet (LIVI 10.8 springt sonst auf die Medienseite)
    assert [b["path"] for b in bodies if "path" in b] == ["/-", "/camera"]
    assert any(str(c[1]).startswith(f"{CAM}/show") for c in aioclient_mock.mock_calls)
    assert hass.states.get(rev).state == "on"
    assert entry.runtime_data.snapshot()["reverse"] is True
    assert entry.runtime_data.snapshot()["gear"] == "R"

    # Aufheben ohne zugeordnete Entität -> Grundzustand False, camview zurück
    _reset(aioclient_mock)
    await hass.services.async_call("switch", "turn_off", {"entity_id": rev}, blocking=True)
    await hass.async_block_till_done()
    async_fire_time_changed(hass)
    await _settle(hass)
    bodies = _bodies(aioclient_mock)
    assert {"reverse": False, "gear": "P"} in bodies
    assert [b["path"] for b in bodies if "path" in b] == ["/projection"]
    assert any(str(c[1]).startswith(f"{CAM}/hide") for c in aioclient_mock.mock_calls)

    # Nachtmodus: Übersteuerung schlägt die zugeordnete Entität
    _reset(aioclient_mock)
    await hass.services.async_call("switch", "turn_on", {"entity_id": night}, blocking=True)
    hass.states.async_set("sensor.nacht", "off", {"x": 1})  # Änderung der Quelle
    await _settle(hass)
    assert _bodies(aioclient_mock) == [{"nightMode": True}]  # Quelle ignoriert
    _reset(aioclient_mock)
    await hass.services.async_call("switch", "turn_off", {"entity_id": night}, blocking=True)
    assert _bodies(aioclient_mock) == [{"nightMode": False}]  # Wert der Quelle


async def test_tires_and_telltales(hass, aioclient_mock):
    for pos, v in (("fl", "6.5"), ("fr", "6.4"), ("rl", "7.0"), ("rr", "7.1")):
        hass.states.async_set(f"sensor.reifen_{pos}", v, {"unit_of_measurement": "bar"})
    hass.states.async_set("binary_sensor.vorgluehen", "off")
    entry = await _setup(hass, aioclient_mock, {
        "tire_fl": "sensor.reifen_fl", "tire_fr": "sensor.reifen_fr",
        "tire_rl": "sensor.reifen_rl", "tire_rr": "sensor.reifen_rr",
        "tire_min_bar": 6.0,
        "telltale_preheat": "binary_sensor.vorgluehen",
    })
    snap = entry.runtime_data.snapshot()
    assert snap["tirePressure"] == {
        "frontLeftKpa": 650.0, "frontRightKpa": 640.0, "rearLeftKpa": 700.0, "rearRightKpa": 710.0,
    }
    assert snap["telltales"] == {"preheat": False, "tyrePressure": False}

    _reset(aioclient_mock)
    hass.states.async_set("sensor.reifen_fl", "5.2", {"unit_of_measurement": "bar"})
    hass.states.async_set("binary_sensor.vorgluehen", "on")
    await _settle(hass)
    body = _bodies(aioclient_mock)[-1]
    assert body["tirePressure"]["frontLeftKpa"] == 520.0
    assert body["telltales"] == {"preheat": True, "tyrePressure": True}


AGENT = "http://hu.local:8090"
STATUS_HIDDEN = {"toasts": {"ready": True}, "view": {"visible": False, "url": None}}
STATUS_SHOWN = {"toasts": {"ready": True}, "view": {"visible": True, "url": "http://ha/lovelace/abfahrt"}}


async def test_agent_notify_and_view(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/status", json=STATUS_HIDDEN)
    await _setup(hass, aioclient_mock, {
        "agent_enabled": True, "agent_port": 8090, "agent_token": "geheim",
        "view_path": "/lovelace/abfahrt",
    })
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.headunit_agent_reachable").state == "on"
    view = "switch.headunit_vehicle_view"
    assert hass.states.get(view).state == "off"

    aioclient_mock.post(f"{AGENT}/notify", json=STATUS_HIDDEN)
    await hass.services.async_call(DOMAIN, "notify", {
        "title": "Kühlschrank offen", "message": "seit 2 min", "level": "warning",
    }, blocking=True)
    call = next(c for c in aioclient_mock.mock_calls if str(c[1]) == f"{AGENT}/notify")
    assert call[2] == {"title": "Kühlschrank offen", "message": "seit 2 min", "level": "warning"}
    assert call[3]["Authorization"] == "Bearer geheim"

    aioclient_mock.post(f"{AGENT}/view/show", json=STATUS_SHOWN)
    await hass.services.async_call("switch", "turn_on", {"entity_id": view}, blocking=True)
    call = next(c for c in aioclient_mock.mock_calls if str(c[1]) == f"{AGENT}/view/show")
    assert call[2] == {"path": "/lovelace/abfahrt"}
    assert hass.states.get(view).state == "on"

    aioclient_mock.post(f"{AGENT}/view/hide", json=STATUS_HIDDEN)
    await hass.services.async_call("switch", "turn_off", {"entity_id": view}, blocking=True)
    assert hass.states.get(view).state == "off"


async def test_agent_notify_unreachable(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/status", exc=asyncio.TimeoutError())
    aioclient_mock.post(f"{AGENT}/notify", exc=asyncio.TimeoutError())
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090})
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.headunit_agent_reachable").state == "off"
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "notify", {"title": "x"}, blocking=True)


STATUS = {"layouts": {"reverse": [1, 2], "rangieren": [1, 3, 4, 5]}, "layout": "reverse"}


async def test_layout_switches_open_livi_camera_page(hass, aioclient_mock):
    aioclient_mock.get(f"{CAM}/status", json=STATUS)
    aioclient_mock.get(f"{CAM}/show", json=STATUS)
    aioclient_mock.get(f"{CAM}/hide", json=STATUS)
    await _setup(hass, aioclient_mock, {
        "camview_enabled": True, "camview_port": 8088, "camview_token": "geheim",
    })
    await _settle(hass)
    state = hass.states.get("switch.headunit_kamera_rangieren") or hass.states.get(
        "switch.headunit_camera_rangieren")
    assert state is not None and state.state == "off"
    eid = state.entity_id

    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    aioclient_mock.get(f"{CAM}/show", json=STATUS)
    aioclient_mock.get(f"{CAM}/hide", json=STATUS)
    await hass.services.async_call("switch", "turn_on", {"entity_id": eid}, blocking=True)
    assert hass.states.get(eid).state == "on"
    shows = [c for c in aioclient_mock.mock_calls if str(c[1]).startswith(f"{CAM}/show")]
    assert "layout=rangieren" in str(shows[0][1])
    assert _bodies(aioclient_mock)[-2:] == [{"path": "/-"}, {"path": "/camera"}]

    await hass.services.async_call("switch", "turn_off", {"entity_id": eid}, blocking=True)
    assert hass.states.get(eid).state == "off"
    assert any(str(c[1]).startswith(f"{CAM}/hide") for c in aioclient_mock.mock_calls)
    assert _bodies(aioclient_mock)[-1] == {"path": "/projection"}


AGENT = "http://hu.local:8090"


async def test_power_buttons_and_wake(hass, aioclient_mock, monkeypatch):
    aioclient_mock.get(f"{AGENT}/status", json={
        "toasts": {"ready": True}, "view": {"visible": False, "url": None},
        "host": {"hostname": "hu", "interface": "eth0", "mac": "aa:bb:cc:dd:ee:ff"},
    })
    aioclient_mock.post(f"{AGENT}/power", status=202, json={"power": "poweroff"})
    await _setup(hass, aioclient_mock, {
        "agent_enabled": True, "agent_port": 8090, "agent_token": "t",
        "wol_broadcast": "192.168.107.255",
    })
    await _settle(hass)
    buttons = [s.entity_id for s in hass.states.async_all("button")
               if s.attributes.get("icon") in ("mdi:power", "mdi:restart", "mdi:power-on", "mdi:update")]
    assert len(buttons) == 4
    shutdown = next(b for b in buttons if "herunter" in b or "shut" in b)
    wake = next(b for b in buttons if "wake" in b or "einschalten" in b)

    await hass.services.async_call("button", "press", {"entity_id": shutdown}, blocking=True)
    posts = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{AGENT}/power"]
    assert posts and posts[0][2] == {"action": "poweroff"}

    sent = []

    class FakeSock:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def setsockopt(self, *a): pass
        def sendto(self, data, addr): sent.append((data, addr))

    import custom_components.headunit.bridge as bridge_mod
    monkeypatch.setattr(bridge_mod.socket, "socket", FakeSock)
    await hass.services.async_call("button", "press", {"entity_id": wake}, blocking=True)
    assert sent and sent[0][1] == ("192.168.107.255", 9)
    assert sent[0][0] == b"\xff" * 6 + bytes.fromhex("aabbccddeeff") * 16


HEALTH = {
    "boot_time": 1796700000,
    "cpu": {"percent": 37.5, "load1": 1.2, "temp_c": 54.0},
    "memory": {"percent": 41.0},
    "disk": {"percent": 18.0, "free": 400_000_000_000},
    "services": {"livi-kiosk": "active", "nx01-camview": "failed"},
    "processes": {"livi-ui": True},
    "smart": {"passed": True, "temp_c": 38, "wear_percent": 2, "power_on_hours": 120},
}


async def test_health_sensors(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/health", json=HEALTH)
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "agent_token": "t"})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    await bridge.async_agent_health()
    await hass.async_block_till_done()

    def state(suffix):
        for s in hass.states.async_all():
            if s.entity_id.endswith(suffix):
                return s
        raise AssertionError(f"{suffix} fehlt: {[s.entity_id for s in hass.states.async_all()]}")

    assert state("cpu_usage").state == "37.5"
    assert state("cpu_temperature").state == "54.0"
    assert state("memory_usage").state == "41.0"
    assert float(state("disk_free").state) == 400.0      # vorgeschlagene Einheit GB
    services = state("services")
    assert services.state == "on" and services.attributes["failed"] == ["nx01-camview"]
    assert state("ssd_health").state == "off"
    assert state("ssd_wear").state == "2"


async def test_health_old_agent(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "agent_token": "t"})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    await bridge.async_agent_health()
    await hass.async_block_till_done()
    assert bridge.health is None
    cpu = [s for s in hass.states.async_all("sensor") if s.entity_id.endswith("cpu_usage")][0]
    assert cpu.state == "unavailable"


UPDATES = {
    "updates": {
        "checked": 1796734084,
        "os": {"version": "13.2", "kernel": "6.12.0", "count": 2, "security": 1,
               "packages": [{"name": "openssl", "version": "3.5.1", "source": "trixie-security"},
                            {"name": "curl", "version": "8.14", "source": "trixie"}]},
        "reboot_required": True,
        "livi": {"installed": "v10.7", "latest": "v10.8"},
        "headunit": {"installed": "abc1234", "latest": "abc1234", "behind": 0},
    },
    "job": {"target": "check", "state": "ok", "finished": 1796734090},
}


async def test_updates_entities_keep_last_state(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/updates", json=UPDATES)
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    aioclient_mock.post(f"{AGENT}/updates/run", status=202, json={"started": "livi"})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "agent_token": "t"})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    await bridge.async_agent_status()
    await bridge.async_agent_updates()
    await hass.async_block_till_done()

    def ent(domain, suffix):
        return next(s for s in hass.states.async_all(domain) if s.entity_id.endswith(suffix))

    livi = ent("update", "livi")
    assert livi.state == "on"
    assert livi.attributes["installed_version"] == "v10.7"
    assert livi.attributes["latest_version"] == "v10.8"
    os_ = ent("update", "operating_system")
    assert os_.state == "on" and os_.attributes["latest_version"] == "13.2 (+2)"
    assert ent("update", "headunit_software").state == "off"
    assert ent("sensor", "pending_os_updates").state == "2"
    assert ent("binary_sensor", "restart_required").state == "on"

    await hass.services.async_call("update", "install", {"entity_id": livi.entity_id}, blocking=True)
    runs = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{AGENT}/updates/run"]
    assert runs[0][2] == {"target": "livi"}
    assert ent("update", "livi").attributes["in_progress"] is True

    # Headunit weg: letzter Stand bleibt sichtbar, Installieren schlägt fehl
    bridge.agent_available = False
    bridge.update_job = None
    bridge._notify()
    await hass.async_block_till_done()
    assert ent("update", "livi").state == "on"
    import pytest
    from homeassistant.exceptions import HomeAssistantError
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("update", "install", {"entity_id": livi.entity_id}, blocking=True)


async def test_snapshot_tick_polls_health_and_updates(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "agent_token": "t"})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    aioclient_mock.get(f"{AGENT}/health", json=HEALTH)
    aioclient_mock.get(f"{AGENT}/updates", json=UPDATES)
    from homeassistant.util import dt as dt_util
    bridge._snapshot_tick(dt_util.utcnow())
    await hass.async_block_till_done()
    urls = {str(c[1]) for c in aioclient_mock.mock_calls}
    assert f"{AGENT}/health" in urls and f"{AGENT}/updates" in urls
    assert bridge.health is not None and bridge.updates is not None


async def test_static_fields_and_new_fields(hass, aioclient_mock):
    hass.states.async_set("sensor.blinker", "links")
    hass.states.async_set("sensor.oel", "212", {"unit_of_measurement": "°F"})
    hass.states.async_set("light.dimmer", "on", {"brightness": 128})
    hass.states.async_set("binary_sensor.tuer_fahrer", "on")
    hass.states.async_set("binary_sensor.gurt_fahrer", "off")
    await _setup(hass, aioclient_mock, {
        "car_type": "hybrid_diesel", "units": "metric", "language": "de",
        "turnSignal": "sensor.blinker", "oilC": "sensor.oel",
        "displayBrightness": "light.dimmer",
        "door_fl": "binary_sensor.tuer_fahrer", "belt_fl": "binary_sensor.gurt_fahrer",
        "telltale_choke": "binary_sensor.gurt_fahrer",
    })
    snap = _bodies(aioclient_mock)[0]
    assert snap["carType"] == "HybridDiesel" and snap["units"] == "metric" and snap["language"] == "de"
    assert snap["turnSignal"] == "left"
    assert snap["oilC"] == 100.0
    assert snap["displayBrightness"] == round(128 / 255, 3)
    assert snap["doors"] == {"frontLeft": True}
    assert snap["seatBelts"] == {"frontLeft": False}
    assert snap["telltales"]["choke"] is False

    hass.states.async_set("sensor.blinker", "none")
    hass.states.async_set("light.dimmer", "off")
    await _settle(hass)
    last = _bodies(aioclient_mock)[-1]
    assert last["turnSignal"] == "none" and last["displayBrightness"] == 0.0


async def test_keys_and_volume(hass, aioclient_mock):
    await _setup(hass, aioclient_mock, {})
    await hass.services.async_call(DOMAIN, "press_key", {"key": "voiceAssistant"}, blocking=True)
    assert _bodies(aioclient_mock)[-1] == {"key": "voiceAssistant"}
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "press_key", {"key": "selfDestruct"}, blocking=True)

    play = next(s.entity_id for s in hass.states.async_all("button")
                if s.attributes.get("icon") == "mdi:play-pause")
    await hass.services.async_call("button", "press", {"entity_id": play}, blocking=True)
    assert _bodies(aioclient_mock)[-1] == {"key": "playPause"}

    vol = next(s.entity_id for s in hass.states.async_all("number"))
    await hass.services.async_call("number", "set_value", {"entity_id": vol, "value": 40}, blocking=True)
    assert _bodies(aioclient_mock)[-1] == {"volume": 0.4}
    assert hass.states.get(vol).state == "40"
    up = next(s.entity_id for s in hass.states.async_all("button")
              if s.attributes.get("icon") == "mdi:volume-plus")
    await hass.services.async_call("button", "press", {"entity_id": up}, blocking=True)
    assert _bodies(aioclient_mock)[-1] == {"volume": 0.45}
    await hass.services.async_call(DOMAIN, "set_volume", {"step": -0.15}, blocking=True)
    assert _bodies(aioclient_mock)[-1] == {"volume": 0.3}


async def test_teltonika_gps_signal_and_repeat(hass, aioclient_mock):
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from homeassistant.util import dt as dt_util
    from datetime import timedelta

    await _setup(hass, aioclient_mock, {"gps_teltonika": True, "gps_repeat": True})
    n0 = len(_bodies(aioclient_mock))
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", {
        "latitude": 47.72, "longitude": 10.31, "altitude": 700.0, "speed": 36.0,
        "angle": 90.0, "accuracy": 0.9, "satellites": 11, "fix_status": 1,
    })
    await _settle(hass)
    gps = _bodies(aioclient_mock)[-1]["gps"]
    assert (gps["lat"], gps["lng"], gps["alt"]) == (47.72, 10.31, 700.0)
    assert gps["speedMs"] == 10.0 and gps["heading"] == 90.0   # 36 km/h -> Kurs wird gesendet
    assert gps["accuracyM"] == 4.5 and gps["satellites"] == 11 and "fixTs" in gps
    assert len(_bodies(aioclient_mock)) == n0 + 1

    # Stillstand: kein neuer Fix -> Position wird mit leicht veränderter Genauigkeit wiederholt
    accs = []
    for i in range(1, 4):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1.1 * i))
        await hass.async_block_till_done()
        await asyncio.sleep(0.9)
        await hass.async_block_till_done()
        last = _bodies(aioclient_mock)[-1]
        accs.append(last["gps"]["accuracyM"])
        assert last["gps"]["lat"] == 47.72
    # erster Takt kann noch in die Sperrzeit nach dem echten Fix fallen
    # aufeinanderfolgende Sendungen unterscheiden sich immer (LIVI verwirft Gleiches)
    assert all(a != b for a, b in zip(accs, accs[1:])) and all(abs(a - 4.5) <= 0.011 for a in accs)

    # Der gleiche Fix noch einmal von HA-Teltonika: wird ebenfalls verändert gesendet
    before = _bodies(aioclient_mock)[-1]["gps"]["accuracyM"]
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", {
        "latitude": 47.72, "longitude": 10.31, "altitude": 700.0, "speed": 36.0,
        "angle": 90.0, "accuracy": 0.9, "satellites": 11, "fix_status": 1,
    })
    await _settle(hass)
    assert _bodies(aioclient_mock)[-1]["gps"]["accuracyM"] != before

    # Ungültiger Fix wird ignoriert
    n = len(_bodies(aioclient_mock))
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", {"latitude": 0, "longitude": 0, "fix_status": 0})
    await _settle(hass)
    assert all("gps" not in b or b["gps"]["lat"] == 47.72 for b in _bodies(aioclient_mock)[n:])


async def test_options_general_doors_gps(hass, aioclient_mock):
    entry = await _setup(hass, aioclient_mock, {})
    for step, data in (
        ("general", {"car_type": "diesel", "units": "metric", "temperature_unit": "c", "language": "de"}),
        ("doors", {"door_fl": "binary_sensor.tuer"}),
        ("gps", {"gps_teltonika": True, "gps_repeat": False}),
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU and step in result["menu_options"]
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": step})
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.options.async_configure(result["flow_id"], data)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
    opts = entry.options
    assert opts["car_type"] == "diesel" and opts["door_fl"] == "binary_sensor.tuer"
    assert opts["gps_teltonika"] is True and opts["gps_repeat"] is False


async def test_gps_diagnostic_sensor(hass, aioclient_mock):
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    await _setup(hass, aioclient_mock, {"gps_teltonika": True})
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", {
        "latitude": 47.7, "longitude": 10.3, "accuracy": 1.0, "fix_status": 1})
    await _settle(hass)
    ent = next(s.entity_id for s in hass.states.async_all("sensor") if s.attributes.get("icon") == "mdi:crosshairs-gps")
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call("homeassistant", "update_entity", {"entity_id": ent}, blocking=True)
    st = hass.states.get(ent)
    assert st.state == "teltonika"
    assert st.attributes["teltonika_fixes"] == 1 and st.attributes["sent"] >= 1
    assert st.attributes["lat"] == 47.7 and st.attributes["teltonika_direct"] is True


def test_teltonika_gps_no_heading_when_standing():
    from custom_components.headunit.convert import teltonika_gps
    gps = teltonika_gps({"latitude": 47.7, "longitude": 10.3, "speed": 0.0, "angle": 0.0, "accuracy": 0.5}, 1)
    assert gps["heading"] is None and gps["speedMs"] == 0.0 and gps["accuracyM"] == 2.5


async def test_compass_heading_when_standing(hass, aioclient_mock):
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    hass.states.async_set("sensor.ausrichtung_geo", "123.4", {"unit_of_measurement": "°"})
    await _setup(hass, aioclient_mock, {"gps_teltonika": True, "gps_compass": "sensor.ausrichtung_geo"})
    fix = {"latitude": 47.7, "longitude": 10.3, "speed": 0.0, "angle": 0.0, "accuracy": 0.5, "fix_status": 1}
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", fix)
    await _settle(hass)
    assert _bodies(aioclient_mock)[-1]["gps"]["heading"] == 123.4
    # in Fahrt gilt der GPS-Kurs
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", {**fix, "speed": 50.0, "angle": 270.0})
    await _settle(hass)
    assert _bodies(aioclient_mock)[-1]["gps"]["heading"] == 270.0
    # Kompass nicht verfügbar -> im Stand kein Kurs
    hass.states.async_set("sensor.ausrichtung_geo", "unavailable")
    async_dispatcher_send(hass, "teltonika_gps_fix", "router", fix)
    await _settle(hass)
    assert _bodies(aioclient_mock)[-1]["gps"]["heading"] is None


async def test_new_camview_layout_appears_without_reload(hass, aioclient_mock):
    aioclient_mock.post(URL, status=204)
    aioclient_mock.get(f"{CAM}/status", json={"layouts": {"reverse": [1, 2]}})
    entry = MockConfigEntry(
        domain=DOMAIN, title="Headunit",
        data={CONF_NAME: "Headunit", CONF_HOST: "hu.local", "telemetry_port": 4000},
        options={"camview_enabled": True, "camview_port": 8088},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(hass.states.async_all("switch")) >= 1
    n = len(hass.states.async_all("switch"))
    # camview bekommt ein neues Layout; HA übernimmt es beim nächsten 30-s-Takt
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    aioclient_mock.get(f"{CAM}/status", json={"layouts": {"reverse": [1, 2], "umsicht": [5, 2, 3, 4]}})
    from homeassistant.util import dt as dt_util
    entry.runtime_data._snapshot_tick(dt_util.utcnow())
    await hass.async_block_till_done()
    assert len(hass.states.async_all("switch")) == n + 1
    assert entry.runtime_data.layouts["umsicht"] == [5, 2, 3, 4]


async def test_slow_livi_no_backlog(hass, aioclient_mock):
    """LIVI antwortet langsam: GPS-Flut darf Schalterbefehle nicht minutenlang aufstauen."""
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    await _setup(hass, aioclient_mock, {"gps_teltonika": True, "gps_repeat": False})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    aioclient_mock.clear_requests()

    from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

    async def slow_ok(method, url, data):
        await asyncio.sleep(0.3)
        return AiohttpClientMockResponse(method, url, status=204)
    aioclient_mock.post(URL, side_effect=slow_ok)

    tasks = []
    for i in range(30):
        fix = {"latitude": 47.7 + i * 1e-5, "longitude": 10.3, "accuracy": 1.0, "fix_status": 1}
        async_dispatcher_send(hass, "teltonika_gps_fix", "router", fix)
        tasks.append(hass.async_create_task(bridge.async_push({"gps": {"lat": 1.0 + i, "lng": 2.0}})))
    tasks.append(hass.async_create_task(bridge.async_set_override("nightMode", True)))
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=3)
    await _settle(hass)
    bodies = _bodies(aioclient_mock)
    assert len(bodies) <= 4                      # zusammengefasst statt 30+ Einzelanfragen
    assert any(b.get("nightMode") is True for b in bodies)
    assert bridge.push_stats["merged"] > 0 and not bridge._batches


async def test_keys_and_paths_are_not_merged(hass, aioclient_mock):
    await _setup(hass, aioclient_mock, {})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=204)
    await asyncio.gather(
        bridge.async_press_key("next"), bridge.async_press_key("next"),
        bridge.async_push({"path": "/-"}), bridge.async_push({"path": "/camera"}),
    )
    bodies = _bodies(aioclient_mock)
    assert [b.get("key") for b in bodies if "key" in b] == ["next", "next"]
    assert [b["path"] for b in bodies if "path" in b] == ["/-", "/camera"]


def _agent_calls(aioclient_mock, path):
    return [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{AGENT}{path}"]


async def test_radio_overlay(hass, aioclient_mock):
    hass.states.async_set("sensor.dmr_hotspot_ts1_current_caller", "DG5NEK", {
        "callsign": "DG5NEK", "name": "Heribert", "country": "Germany", "country_code": "DE",
        "talkgroup": "TG 262", "talkgroup_id": 262, "talkgroup_name": "Deutschland",
        "timestamp": "2026-12-12T18:57:02+00:00", "slot": 1})
    hass.states.async_set("sensor.dmr_hotspot_ts1_last_caller", "DL1ABC", {"callsign": "DL1ABC", "name": "Klaus"})
    hass.states.async_set("sensor.dmr_hotspot_ts2_current_caller", "unknown")
    hass.states.async_set("sensor.dmr_hotspot_ts2_last_caller", "OE7ABH", {"callsign": "OE7ABH", "duration": "1.6"})
    aioclient_mock.post(f"{AGENT}/overlay", json={"overlay": {"visible": True}})
    aioclient_mock.post(f"{AGENT}/overlay/hide", json={"overlay": {"visible": False}})
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "agent_token": "t",
                                         "radio_position": "bottom", "radio_width": 70})
    sw = next(s.entity_id for s in hass.states.async_all("switch") if s.attributes.get("icon") == "mdi:radio-handheld")
    assert hass.states.get(sw).state == "off"

    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    calls = _agent_calls(aioclient_mock, "/overlay")
    assert len(calls) == 1
    data = calls[0][2]
    assert data["position"] == "bottom" and data["opacity"] == 0.75 and data["width_pct"] == 70
    ts1, ts2 = data["slots"]
    assert ts1["current"]["callsign"] == "DG5NEK" and ts1["current"]["country_code"] == "DE"
    assert ts1["current"]["talkgroup_name"] == "Deutschland" and ts1["current"]["talkgroup_id"] == 262
    assert ts1["last"] == {"callsign": "DL1ABC", "name": "Klaus"}
    assert ts2["current"] is None and ts2["last"]["duration"] == "1.6"
    assert hass.states.get(sw).state == "on" and hass.states.get(sw).attributes["visible"] is True

    # Neuer Ruf auf TS2 -> Overlay wird aktualisiert
    hass.states.async_set("sensor.dmr_hotspot_ts2_current_caller", "OE7XYZ", {"callsign": "OE7XYZ"})
    await _settle(hass)
    assert _agent_calls(aioclient_mock, "/overlay")[-1][2]["slots"][1]["current"]["callsign"] == "OE7XYZ"

    await hass.services.async_call("switch", "turn_off", {"entity_id": sw}, blocking=True)
    assert len(_agent_calls(aioclient_mock, "/overlay/hide")) == 1
    assert hass.states.get(sw).state == "off"


async def test_radio_overlay_auto_mode(hass, aioclient_mock):
    from homeassistant.util import dt as dt_util
    from datetime import timedelta
    hass.states.async_set("sensor.hs_ts1_current_caller", "unknown")
    hass.states.async_set("sensor.hs_ts1_last_caller", "DL1ABC", {"callsign": "DL1ABC", "timestamp": "t0"})
    aioclient_mock.post(f"{AGENT}/overlay", json={})
    aioclient_mock.post(f"{AGENT}/overlay/hide", json={})
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "radio_prefix": "sensor.hs",
                                         "radio_auto": True, "radio_hold": 10})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    await bridge.async_radio_set(True)
    assert not _agent_calls(aioclient_mock, "/overlay")      # kein Ruf -> nichts zeigen

    # Laufender Ruf -> sofort zeigen; Ende -> bleibt den Nachlauf lang stehen
    hass.states.async_set("sensor.hs_ts1_current_caller", "DG5NEK", {"callsign": "DG5NEK"})
    await _settle(hass)
    assert len(_agent_calls(aioclient_mock, "/overlay")) == 1 and bridge.radio_visible
    # Rufende ohne (noch) geänderten letzten Anrufer: Nachlauf läuft ab jetzt
    bridge._radio_last_active -= 100            # Ruf lief schon lange
    hass.states.async_set("sensor.hs_ts1_current_caller", "unknown")
    await _settle(hass)
    assert not _agent_calls(aioclient_mock, "/overlay/hide") and bridge.radio_visible
    hass.states.async_set("sensor.hs_ts1_last_caller", "DG5NEK", {"callsign": "DG5NEK", "timestamp": "t1"})
    await _settle(hass)
    assert not _agent_calls(aioclient_mock, "/overlay/hide") and bridge.radio_visible
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await _settle(hass)
    assert len(_agent_calls(aioclient_mock, "/overlay/hide")) == 1 and not bridge.radio_visible

    # Kurzer Ruf, den der Hotspot nur noch als „Last Caller“ meldet -> trotzdem zeigen
    n = len(_agent_calls(aioclient_mock, "/overlay"))
    hass.states.async_set("sensor.hs_ts1_last_caller", "OE7ABH", {"callsign": "OE7ABH", "timestamp": "t2"})
    await _settle(hass)
    assert len(_agent_calls(aioclient_mock, "/overlay")) == n + 1 and bridge.radio_visible


async def test_livi_api_v11(hass, aioclient_mock, monkeypatch):
    from custom_components.headunit import viss as viss_mod
    async def _trusted(self):
        return None
    monkeypatch.setattr(viss_mod.VissClient, "async_trust", _trusted)
    LIVI = "https://hu.local:6443"
    aioclient_mock.get(f"{AGENT}/livi/credentials", json={
        "api": "viss", "port": 6443, "token": "a.b.c", "pin": "sha256//X=", "expires": 1})
    aioclient_mock.post(f"{LIVI}/_livi/feed", json={"ts": "now"})
    aioclient_mock.post(f"{LIVI}/", json={"ts": "now"})
    aioclient_mock.get(f"{LIVI}/Vehicle/Cabin/Infotainment/Media/Volume",
                       json={"data": {"path": "Vehicle.Cabin.Infotainment.Media.Volume",
                                      "dp": {"value": "35", "ts": "now"}}})
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    hass.states.async_set("sensor.tacho", "50", {"unit_of_measurement": "km/h"})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090, "agent_token": "t",
                                         "_v11": True, "speedKph": "sensor.tacho", "units": "metric"})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    assert bridge.api == "v11" and bridge.available is True

    feeds = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{LIVI}/_livi/feed"]
    assert feeds and feeds[0][2]["Vehicle.Speed"] == 50
    assert feeds[0][3]["Authorization"] == "Bearer a.b.c"
    sets = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{LIVI}/"]
    assert {"path": "Vehicle.Cabin.Infotainment.HMI.DistanceUnit", "value": "KILOMETERS"} in sets[0][2]["data"]
    assert not any("http://hu.local:4000" in str(c[1]) for c in aioclient_mock.mock_calls)

    # Taste geht als set, Einheiten nicht erneut
    await bridge.async_press_key("playPause")
    sets = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{LIVI}/"]
    assert sets[-1][2] == {"data": [{"path": "Vehicle.Cabin.Infotainment.HMI.Key", "value": "playPause"}]}
    await bridge.async_push_snapshot()
    sets2 = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{LIVI}/"]
    assert len(sets2) == len(sets)

    # Lautstärke wird aus LIVI gelesen
    await bridge.async_read_volume()
    assert bridge.volume == 0.35

    # Zahlen gehen bei set als VISS-Text
    await bridge.async_set_volume(0.4)
    await _settle(hass)
    sets = [c for c in aioclient_mock.mock_calls if str(c[1]) == f"{LIVI}/"]
    assert {"path": "Vehicle.Cabin.Infotainment.Media.Volume", "value": "40"} in sets[-1][2]["data"]


async def test_livi_api_falls_back_to_v10(hass, aioclient_mock):
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090})
    bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
    assert bridge.api == "v10" and bridge.available is True


async def test_livi_api_v11_without_credentials(hass, aioclient_mock):
    """Agent liefert keine Zugangsdaten, LIVI lauscht aber auf 6443: v11 mit klarem Hinweis, nicht Port 4000."""
    from unittest.mock import AsyncMock, patch
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    with patch("custom_components.headunit.bridge.HeadunitBridge._viss_port_open",
               AsyncMock(return_value=True)):
        await _setup(hass, aioclient_mock, {"agent_enabled": True, "agent_port": 8090})
        bridge = hass.config_entries.async_entries("headunit")[0].runtime_data
        assert bridge.api == "v11"
        assert "Agent-Token" in bridge.api_error
        ok = await bridge.async_push({"speedKph": 10})
        assert ok is False and "Agent-Token" in bridge.last_error


ENTS = {"layouts": {"reverse": [1, 2], "entsorgen": [6]}, "layout": "reverse"}
PANEL_OPTS = {
    "camview_enabled": True, "camview_port": 8088,
    "agent_enabled": True, "agent_port": 8090, "agent_token": "t",
    "panel_level": "sensor.grauwasser", "panel_valve": "valve.ablass",
    "panel_power": "switch.ventile", "panel_info": ["sensor.urin", "sensor.text"],
    "panel_callback": "http://192.168.104.1:8123", "speedKph": "sensor.speed",
}


async def _panel_setup(hass, aioclient_mock, **extra):
    from pytest_homeassistant_custom_component.common import async_mock_service
    hass.states.async_set("sensor.grauwasser", "63", {"unit_of_measurement": "%"})
    hass.states.async_set("valve.ablass", "closed")
    hass.states.async_set("switch.ventile", "off")
    hass.states.async_set("sensor.urin", "72", {"unit_of_measurement": "%", "friendly_name": "Urinkanister"})
    hass.states.async_set("sensor.text", "ok", {"friendly_name": "Status"})
    hass.states.async_set("sensor.speed", "0", {"unit_of_measurement": "km/h"})
    calls = {
        "open": async_mock_service(hass, "valve", "open_valve"),
        "close": async_mock_service(hass, "valve", "close_valve"),
        "on": async_mock_service(hass, "homeassistant", "turn_on"),
        "off": async_mock_service(hass, "homeassistant", "turn_off"),
    }
    aioclient_mock.get(f"{CAM}/status", json=ENTS)
    aioclient_mock.get(f"{CAM}/show", json=ENTS)
    aioclient_mock.get(f"{CAM}/hide", json=ENTS)
    aioclient_mock.post(f"{AGENT}/panel", json={"panel": {"visible": True}})
    aioclient_mock.post(f"{AGENT}/panel/hide", json={"panel": {"visible": False}})
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    entry = await _setup(hass, aioclient_mock, {**PANEL_OPTS, **extra})
    await _settle(hass)
    return entry, calls


async def test_control_panel_follows_layout_and_acts(hass, aioclient_mock, hass_client):
    entry, calls = await _panel_setup(hass, aioclient_mock)
    bridge = entry.runtime_data
    sw = next(s.entity_id for s in hass.states.async_all("switch") if s.entity_id.endswith("entsorgen"))

    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    posts = _agent_calls(aioclient_mock, "/panel")
    assert posts, "Panel wurde nicht geschickt"
    data = posts[-1][2]
    assert data["title"] == "Entsorgung" and data["locked"] is None
    assert data["callback"].startswith("http://192.168.104.1:8123/api/webhook/headunit_")
    items = {i.get("id"): i for i in data["items"]}
    assert items["level"]["value"] == 63
    assert items["valve"]["selected"] == "close" and items["valve"]["status"] == "geschlossen"
    assert items["power"]["on"] is False
    assert items["sensor.urin"]["type"] == "level" and items["sensor.urin"]["small"] is True
    assert any(i.get("text") == "Status: ok" for i in data["items"])
    assert bridge.panel.visible

    # Antippen kommt über den Webhook
    client = await hass_client()
    path = data["callback"].removeprefix("http://192.168.104.1:8123")
    resp = await client.post(path, json={"panel": "entsorgung", "id": "valve", "option": "open"})
    assert resp.status == 200
    assert calls["open"][-1].data["entity_id"] == "valve.ablass"
    resp = await client.post(path, json={"id": "power", "option": "on"})
    assert resp.status == 200
    assert calls["on"][-1].data["entity_id"] == "switch.ventile"

    # Zustandsänderung -> neuer Stand ans Panel
    n = len(_agent_calls(aioclient_mock, "/panel"))
    hass.states.async_set("valve.ablass", "opening")
    await _settle(hass)
    data = _agent_calls(aioclient_mock, "/panel")[-1][2]
    assert len(_agent_calls(aioclient_mock, "/panel")) > n
    assert {i.get("id"): i for i in data["items"]}["valve"]["selected"] == "open"

    # Anderes Layout bzw. aus -> Panel weg
    await hass.services.async_call("switch", "turn_off", {"entity_id": sw}, blocking=True)
    assert _agent_calls(aioclient_mock, "/panel/hide")
    assert not bridge.panel.visible
    ok, reason = await bridge.panel.async_action("valve", "close")
    assert not ok and not calls["close"]


async def test_control_panel_locked_while_driving(hass, aioclient_mock):
    entry, calls = await _panel_setup(hass, aioclient_mock)
    bridge = entry.runtime_data
    await bridge.async_layout("entsorgen")
    hass.states.async_set("sensor.speed", "12", {"unit_of_measurement": "km/h"})
    await _settle(hass)
    data = _agent_calls(aioclient_mock, "/panel")[-1][2]
    assert data["locked"] == "Gesperrt während der Fahrt"
    ok, reason = await bridge.panel.async_action("valve", "open")
    assert not ok and reason == "Gesperrt während der Fahrt" and not calls["open"]


async def test_control_panel_power_auto_off(hass, aioclient_mock):
    from homeassistant.util import dt as dt_util
    from datetime import timedelta
    entry, calls = await _panel_setup(hass, aioclient_mock, panel_power_off=20, panel_valve="switch.ventil")
    bridge = entry.runtime_data
    await bridge.async_layout("entsorgen")
    ok, _ = await bridge.panel.async_action("valve", "open")
    assert ok and calls["on"][-1].data["entity_id"] == "switch.ventil"
    ok, _ = await bridge.panel.async_action("power", "on")
    assert ok and calls["on"][-1].data["entity_id"] == "switch.ventile"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=21))
    await hass.async_block_till_done()
    assert calls["off"] and calls["off"][-1].data["entity_id"] == "switch.ventile"


async def test_aa_wifi_bridge(hass, aioclient_mock):
    from homeassistant.util import dt as dt_util
    from datetime import timedelta
    hass.states.async_set("sensor.pixel_wlan_ip", "<not connected>")
    hass.states.async_set("sensor.samsung_wlan_ip", "192.168.30.150")
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False},
                                                 "aa_bridge": {"state": "idle"}})
    aioclient_mock.post(f"{AGENT}/aa-bridge", json={"aa_bridge": {
        "state": "connected", "host": "192.168.30.150", "sessions": 1, "error": None}})
    aioclient_mock.post(f"{AGENT}/aa-bridge/stop", json={"aa_bridge": {"state": "idle", "error": None}})
    entry = await _setup(hass, aioclient_mock, {
        "agent_enabled": True, "agent_port": 8090, "agent_token": "t",
        "aaw_phones": ["sensor.pixel_wlan_ip", "sensor.samsung_wlan_ip"],
    })
    await _settle(hass)
    bridge = entry.runtime_data
    sw = next(s.entity_id for s in hass.states.async_all("switch") if s.attributes.get("icon") == "mdi:android-auto")
    assert hass.states.get(sw).state == "off"
    assert not _agent_calls(aioclient_mock, "/aa-bridge")

    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    calls = _agent_calls(aioclient_mock, "/aa-bridge")
    assert calls and calls[-1][2] == {"hosts": ["192.168.30.150"], "port": 5277}
    st = hass.states.get(sw)
    assert st.state == "on" and st.attributes["connection"] == "connected"
    assert st.attributes["phone"] == "192.168.30.150"

    # Verbunden: kein neuer Versuch
    n = len(_agent_calls(aioclient_mock, "/aa-bridge"))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    # Status meldet: Brücke beendet -> nächster Takt verbindet neu
    bridge.aa_wifi.update({"state": "idle", "error": "Handy hat getrennt"})
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=22))
    await hass.async_block_till_done()
    assert len(_agent_calls(aioclient_mock, "/aa-bridge")) > n

    await hass.services.async_call("switch", "turn_off", {"entity_id": sw}, blocking=True)
    assert _agent_calls(aioclient_mock, "/aa-bridge/stop")
    assert hass.states.get(sw).state == "off"
    # Zustand bleibt gespeichert
    assert bridge.learned.get("aaw_on") is False


async def test_aa_wifi_without_ip(hass, aioclient_mock):
    hass.states.async_set("sensor.handy_ip", "unknown")
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    entry = await _setup(hass, aioclient_mock, {
        "agent_enabled": True, "agent_port": 8090, "agent_token": "t", "aaw_phones": ["sensor.handy_ip"],
    })
    await _settle(hass)
    await entry.runtime_data.aa_wifi.async_set(True)
    assert not _agent_calls(aioclient_mock, "/aa-bridge")
    assert entry.runtime_data.aa_wifi.status["error"] == "kein Handy mit WLAN-IP"
    # IP kommt -> sofort verbinden
    aioclient_mock.post(f"{AGENT}/aa-bridge", json={"aa_bridge": {"state": "connected", "host": "192.168.30.150"}})
    hass.states.async_set("sensor.handy_ip", "192.168.30.150")
    await hass.async_block_till_done()
    assert _agent_calls(aioclient_mock, "/aa-bridge")


VSTAT_LAYOUT = {"elements": [
    {"id": "door", "label": "Eingangstür", "kind": "open"},
    {"id": "lock_door", "label": "Schloss Eingangstür", "kind": "lock"},
    {"id": "window_dinette", "label": "Fenster Dinette", "kind": "window"},
    {"id": "shore_power", "label": "Landstrom verbunden", "kind": "shore"},
]}


async def _vsettle(hass):
    await asyncio.sleep(0.45)   # Bündelung 0,3 s
    await hass.async_block_till_done()


async def _vstat_setup(hass, aioclient_mock):
    hass.states.async_set("binary_sensor.eingang", "off")
    hass.states.async_set("lock.eingang", "locked")
    hass.states.async_set("binary_sensor.dinette", "off")
    hass.states.async_set("binary_sensor.landstrom", "off")
    aioclient_mock.get(f"{AGENT}/status", json={"toasts": {}, "view": {"visible": False}})
    aioclient_mock.get(f"{AGENT}/vehicle/layout", json=VSTAT_LAYOUT)
    aioclient_mock.post(f"{AGENT}/vehicle", json={"vehicle": {"visible": True}})
    aioclient_mock.post(f"{AGENT}/vehicle/hide", json={"vehicle": {"visible": False}})
    entry = await _setup(hass, aioclient_mock, {
        "agent_enabled": True, "agent_port": 8090, "agent_token": "t",
        "vstat_map": {"door": "binary_sensor.eingang", "lock_door": "lock.eingang",
                      "window_dinette": "binary_sensor.dinette", "shore_power": "binary_sensor.landstrom"},
    })
    await _vsettle(hass)
    return entry


async def test_vehicle_status_events(hass, aioclient_mock, hass_client):
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from custom_components.headunit.const import SNAPSHOT_INTERVAL_S
    entry = await _vstat_setup(hass, aioclient_mock)
    v = entry.runtime_data.vstat
    sw = "switch.headunit_vehicle_status"
    assert hass.states.get(sw).state == "off"
    assert not _agent_calls(aioclient_mock, "/vehicle")

    # Tür auf -> Overlay
    hass.states.async_set("binary_sensor.eingang", "on")
    await _vsettle(hass)
    data = _agent_calls(aioclient_mock, "/vehicle")[-1][2]
    assert data["states"] == {"door": True, "lock_door": False, "window_dinette": False, "shore_power": False}
    assert data["side"] == "right"
    assert "/api/webhook/headunit_" in data["callback"]
    assert hass.states.get(sw).state == "on"
    assert hass.states.get(sw).attributes["warnings"] == ["Eingangstür"]

    # Schließen-Taste im Overlay -> Webhook; bleibt aus, solange nichts Neues kommt
    client = await hass_client()
    from urllib.parse import urlparse
    resp = await client.post(urlparse(data["callback"]).path, json={"vehicle": "closed"})
    assert resp.status == 200
    await hass.async_block_till_done()
    assert not v.visible and v.acked == {"door"}
    n = len(_agent_calls(aioclient_mock, "/vehicle"))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=SNAPSHOT_INTERVAL_S + 1))
    await hass.async_block_till_done()
    assert len(_agent_calls(aioclient_mock, "/vehicle")) == n

    # Neues Ereignis (Schloss entriegelt) -> wieder da, mit allen Warnungen
    hass.states.async_set("lock.eingang", "unlocked")
    await _vsettle(hass)
    data = _agent_calls(aioclient_mock, "/vehicle")[-1][2]
    assert data["states"]["door"] and data["states"]["lock_door"]
    assert v.visible

    # Schalter aus (z. B. Taster) = schließen
    await hass.services.async_call("switch", "turn_off", {"entity_id": sw}, blocking=True)
    assert _agent_calls(aioclient_mock, "/vehicle/hide")
    assert not v.visible and v.acked == {"door", "lock_door"}

    # Tür zu und wieder auf = neues Ereignis
    hass.states.async_set("binary_sensor.eingang", "off")
    await _vsettle(hass)
    assert v.acked == {"lock_door"} and not v.visible
    hass.states.async_set("binary_sensor.eingang", "on")
    await _vsettle(hass)
    assert v.visible

    # Alles erledigt -> weg
    hide = len(_agent_calls(aioclient_mock, "/vehicle/hide"))
    hass.states.async_set("binary_sensor.eingang", "off")
    hass.states.async_set("lock.eingang", "locked")
    await _vsettle(hass)
    assert not v.visible and len(_agent_calls(aioclient_mock, "/vehicle/hide")) > hide
    assert v.acked == set()

    # Schalter an zeigt auch ohne Warnung
    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    assert v.visible and _agent_calls(aioclient_mock, "/vehicle")[-1][2]["states"]["door"] is False


async def test_vehicle_status_unknown_and_inverted(hass, aioclient_mock):
    from custom_components.headunit.vehicle_status import is_warning
    from homeassistant.core import State
    assert not is_warning("open", State("binary_sensor.x", "unavailable"))
    assert is_warning("open", State("cover.x", "opening"))
    assert not is_warning("open", State("cover.x", "closed"))
    assert is_warning("window", State("sensor.fenster", "30"))
    assert is_warning("lock", State("lock.x", "unlocked")) and not is_warning("lock", State("lock.x", "locked"))
    assert is_warning("lock", State("binary_sensor.schloss", "on"))
    assert is_warning("lock", State("binary_sensor.verriegelt", "off"), inverted=True)
    assert not is_warning("lock", State("lock.x", "locked"), inverted=True)


async def test_vehicle_status_options(hass, aioclient_mock):
    entry = await _vstat_setup(hass, aioclient_mock)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "vehicle_status"})
    assert result["type"] is FlowResultType.FORM
    keys = [str(k) for k in result["data_schema"].schema]
    assert "Eingangstür" in keys and "Landstrom verbunden" in keys
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "vstat_side": "left", "Eingangstür": "binary_sensor.eingang", "Landstrom verbunden": "binary_sensor.landstrom",
    })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["vstat_map"] == {"door": "binary_sensor.eingang", "shore_power": "binary_sensor.landstrom"}
    assert entry.options["vstat_side"] == "left"


async def test_service_to_livi(hass, aioclient_mock):
    from datetime import date
    from custom_components.headunit.service import add_months, service_value
    from custom_components.headunit.vss import to_vss
    today = date(2026, 12, 28)
    hass.states.async_set("sensor.odo", "102607", {"unit_of_measurement": "km"})
    hass.states.async_set("sensor.travellog_oil", "soon", {
        "last_performed_on": "2026-01-31", "last_odometer_km": "95000",
        "interval_km": "10000", "interval_months": "12"})
    hass.states.async_set("sensor.travellog_brakes", "overdue", {
        "last_performed_on": "2024-06-15", "last_odometer_km": "80000", "interval_months": "24"})
    hass.states.async_set("sensor.travellog_never", "never", {"interval_km": "20000"})
    tasks = ["sensor.travellog_oil", "sensor.travellog_brakes", "sensor.travellog_never"]
    v = service_value(hass, tasks, "sensor.travellog_oil", 102607.0, today)
    assert v["due"] is True                                  # Bremsen überfällig
    assert v["distanceKm"] == 2393.0                         # Öl: 95000 + 10000 - 102607
    assert v["timeS"] == -196 * 86400                        # Bremsen: 15.06.2026, 196 Tage drüber
    assert v["oilS"] == 34 * 86400                           # Öl: 31.01.2027
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    feed, _ = to_vss({"service": v})
    assert feed["Vehicle.Service.IsServiceDue"] is True
    assert feed["Vehicle.Service.DistanceToService"] == 2393.0
    assert feed["Vehicle.Service.TimeToService"] == -196 * 86400
    assert feed["Vehicle.Powertrain.CombustionEngine.EngineOil.LifeRemaining"] == 34 * 86400
    feed, _ = to_vss({"service": {"due": None, "distanceKm": None}})
    assert feed == {"Vehicle.Service.IsServiceDue": None, "Vehicle.Service.DistanceToService": None}

    # In der Integration: im Snapshot, v10 bekommt es nicht
    entry = await _setup(hass, aioclient_mock, {
        "odometerKm": "sensor.odo", "service_tasks": tasks, "service_oil": "sensor.travellog_oil"})
    snap = entry.runtime_data.snapshot()
    assert snap["service"]["due"] is True and snap["service"]["distanceKm"] == 2393.0
    posts = [c for c in aioclient_mock.mock_calls if str(c[1]) == URL]
    assert posts and all("service" not in (c[2] or {}) for c in posts)
