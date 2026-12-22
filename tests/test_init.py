"""Test the integration against a fake API."""

from datetime import timedelta
import re

import pytest
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.nature_remo import device_action
from homeassistant.components import automation
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util.dt import utcnow

from .conftest import API, HEADERS, ac_settings


async def _call(hass, domain, service, entity_id, **data):
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )


async def _advance(hass, seconds):
    async_fire_time_changed(hass, utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


def _posts(mock):
    return [
        (str(url).removeprefix(API), data)
        for method, url, data, _ in mock.mock_calls
        if method.upper() == "POST"
    ]


async def test_setup_and_unload(hass, setup, caplog):
    """Everything loads, with stable ids and without deprecated API use."""
    states = {s.entity_id: s.state for s in hass.states.async_all()}
    assert states["climate.ac1"] == "cool"
    assert states["sensor.living_te"] == "21.5"
    assert states["binary_sensor.living_mo"] == "on"
    assert states["sensor.meter_instantaneous"] == "500"
    assert float(states["sensor.meter_normal_cumulative"]) == pytest.approx(1234.5)
    assert {"media_player.tv", "remote.tv", "remote.lamp", "button.fan_s_on"} <= set(
        states
    )
    assert {
        (e.domain, e.unique_id)
        for e in er.async_entries_for_config_entry(er.async_get(hass), setup.entry_id)
    } == {
        ("binary_sensor", "remo-mo"),
        ("button", "s_off"),
        ("button", "s_on"),
        ("climate", "ac1"),
        ("climate", "ac2"),
        ("media_player", "tv-tv"),
        ("number", "remo_humidity_offset"),
        ("number", "remo_temperature_offset"),
        ("remote", "fan"),
        ("remote", "lamp"),
        ("remote", "tv"),
        ("sensor", "meter-224"),
        ("sensor", "meter-231"),
        ("sensor", "rate-limit-remaining"),
        ("sensor", "remo-hu"),
        ("sensor", "remo-il"),
        ("sensor", "remo-te"),
    }

    registry = dr.async_get(hass)
    hub = registry.async_get_device_by_identifier(
        ("nature_remo", "remo"), setup.entry_id
    )
    ac = registry.async_get_device_by_identifier(("nature_remo", "ac1"), setup.entry_id)
    assert ac.via_device_id == hub.id

    assert await hass.config_entries.async_unload(setup.entry_id)
    assert setup.state is ConfigEntryState.NOT_LOADED
    # Loading any custom integration logs a warning
    problems = [
        r.getMessage()
        for r in caplog.records
        if r.levelname in ("WARNING", "ERROR") and "has not been tested" not in r.msg
    ]
    assert not [p for p in problems if "nature_remo" in p or "deprecated" in p]


async def test_stale_device_removed(hass, entry, account, aioclient_mock):
    """Devices which are gone from the account are removed."""
    registry = dr.async_get(hass)
    old = registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("nature_remo", "gone")}
    )
    for path, data in account.items():
        aioclient_mock.get(f"{API}/{path}", json=data, headers=HEADERS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert registry.async_get(old.id) is None


async def test_climate(hass, setup, account, aioclient_mock):
    """Control an AC."""
    # Remembered temperatures aren't shared between ACs
    remembered = "previous_target_temperature"
    assert hass.states.get("climate.ac1").attributes[remembered] == {"cool": "26"}
    assert hass.states.get("climate.ac2").attributes[remembered] == {"cool": "18"}
    assert hass.states.get("climate.ac1").attributes["current_temperature"] == 21.5

    url = f"{API}/appliances/ac1/aircon_settings"
    aioclient_mock.post(url, json=ac_settings(button="power-off"))
    await _call(hass, "climate", "turn_off", "climate.ac1")
    await _advance(hass, 1)
    assert _posts(aioclient_mock)[-1][1] == {"button": "power-off"}
    assert hass.states.get("climate.ac1").state == "off"

    aioclient_mock.clear_requests()
    aioclient_mock.post(url, json=ac_settings(temp="26.5"))
    await _call(hass, "climate", "turn_on", "climate.ac1")
    await _call(hass, "climate", "set_temperature", "climate.ac1", temperature=26.5)
    await _advance(hass, 1)
    assert [x[1] for x in _posts(aioclient_mock)] == [
        {"operation_mode": "cool", "temperature": "26.5"}
    ]
    assert hass.states.get("climate.ac1").attributes["temperature"] == 26.5

    # Changes made elsewhere arrive by polling
    account["appliances"][0]["settings"] = ac_settings(mode="warm", temp="20")
    for path, data in account.items():
        aioclient_mock.get(f"{API}/{path}", json=data, headers=HEADERS)
    await _advance(hass, 130)
    assert hass.states.get("climate.ac1").state == "heat"


async def test_commands(hass, setup, aioclient_mock):
    """Control the other appliances."""
    aioclient_mock.post(re.compile(f"{API}/signals/.*"), json={})
    aioclient_mock.post(f"{API}/appliances/tv/tv", json={"input": "bs"})
    aioclient_mock.post(
        f"{API}/appliances/lamp/light", json={"power": "on", "last_button": "on"}
    )
    aioclient_mock.post(f"{API}/devices/remo/temperature_offset", json={})

    await _call(hass, "button", "press", "button.fan_s_on")
    await _call(hass, "remote", "delete_command", "remote.fan", command=["a", "b"])
    await _call(hass, "remote", "turn_on", "remote.lamp")
    await _call(hass, "media_player", "media_stop", "media_player.tv")
    await _call(
        hass, "number", "set_value", "number.living_temperature_offset", value=1
    )
    assert _posts(aioclient_mock) == [
        ("/signals/s_on/send", None),
        ("/signals/a/delete", None),
        ("/signals/b/delete", None),
        ("/appliances/lamp/light", {"button": "on"}),
        ("/appliances/tv/tv", {"button": "stop"}),
        ("/devices/remo/temperature_offset", {"offset": 1.0}),
    ]
    assert hass.states.get("remote.lamp").state == "on"


async def test_command_errors(hass, setup, aioclient_mock):
    """Failed commands raise, and a rejected token starts reauthentication."""
    aioclient_mock.post(f"{API}/signals/s_on/send", status=429)
    with pytest.raises(HomeAssistantError, match="rate limit"):
        await _call(hass, "button", "press", "button.fan_s_on")
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{API}/signals/s_on/send", status=401)
    with pytest.raises(HomeAssistantError, match="access token"):
        await _call(hass, "button", "press", "button.fan_s_on")
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"


async def test_rate_limited_poll_keeps_state(hass, setup, aioclient_mock):
    """States are kept while the quota is used up."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        re.compile(f"{API}/.*"),
        status=429,
        headers={**HEADERS, "x-rate-limit-remaining": "0"},
    )
    await _advance(hass, 130)
    assert not setup.runtime_data.devices.last_update_success
    assert hass.states.get("sensor.living_te").state == "21.5"


async def test_missing_sensors_and_headers(hass, entry, account, aioclient_mock):
    """A Remo without sensors, and no rate limit headers, are fine."""
    account["devices"][0]["newest_events"] = {}
    for path, data in account.items():
        aioclient_mock.get(f"{API}/{path}", json=data)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("climate.ac1").state == "cool"


async def test_device_action(hass, setup, aioclient_mock):
    """Send a command by a device action in an automation."""
    aioclient_mock.post(f"{API}/signals/s_on/send", json={})
    device = dr.async_get(hass).async_get_device_by_identifier(
        ("nature_remo", "fan"), setup.entry_id
    )
    (action,) = await device_action.async_get_actions(hass, device.id)
    caps = await device_action.async_get_action_capabilities(hass, action)
    assert caps["extra_fields"]({"command": "s_on"})
    # Automations saved by earlier versions contain the entity id
    old_action = {**action, "entity_id": "remote.fan"}
    assert await async_setup_component(
        hass,
        automation.DOMAIN,
        {
            "automation": [
                {
                    "triggers": {"trigger": "event", "event_type": "go"},
                    "actions": [{**a, "command": "s_on"} for a in (action, old_action)],
                }
            ]
        },
    )
    hass.bus.async_fire("go")
    await hass.async_block_till_done()
    assert _posts(aioclient_mock) == [("/signals/s_on/send", None)] * 2


@pytest.mark.parametrize(
    ("age", "expected"), [(0, 62), (65, 5), (70, 5), (92, 30), (600, 2), (-9999, 120)]
)
async def test_smart_meter_interval(hass, setup, account, freezer, age, expected):
    """Polling follows the smart meter within limits."""
    data = [account["appliances"][-1]]
    for x in data[0]["smart_meter"]["echonetlite_properties"]:
        x["updated_at"] = (utcnow() - timedelta(seconds=age)).isoformat()
    interval = setup.runtime_data.appliances._get_update_interval(data)
    assert interval.total_seconds() == max(expected, 5)


@pytest.mark.parametrize("failure", ["skipped reading", "server error"])
async def test_smart_meter_availability(
    hass, setup, account, aioclient_mock, freezer, failure
):
    """The meter survives short gaps, but not long ones."""
    if failure == "server error":
        aioclient_mock.clear_requests()
        aioclient_mock.get(re.compile(f"{API}/.*"), status=500)

    async def tick(seconds):
        freezer.tick(seconds)
        await _advance(hass, 0)

    for _ in range(4):
        await tick(130)
        assert hass.states.get("sensor.meter_instantaneous").state == "500"
    await tick(130)
    assert hass.states.get("sensor.meter_instantaneous").state == "unavailable"
    assert hass.states.get("sensor.meter_normal_cumulative").state == "unavailable"

    now = utcnow().isoformat()
    for x in account["appliances"][-1]["smart_meter"]["echonetlite_properties"]:
        x["updated_at"] = now
    aioclient_mock.clear_requests()
    for path, data in account.items():
        aioclient_mock.get(f"{API}/{path}", json=data, headers=HEADERS)
    await tick(130)
    assert hass.states.get("sensor.meter_instantaneous").state == "500"
