"""Fixtures with a fake Nature account."""

from copy import deepcopy

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.util.dt import utcnow

API = "https://api.nature.global/1"
HEADERS = {"x-rate-limit-remaining": "28", "x-rate-limit-reset": "1900000000"}


def _signal(id, image):
    return {"id": id, "name": id, "image": image}


def _appliance(id, type, **kwargs):
    return {
        "id": id,
        "type": type,
        "nickname": id,
        "device": {"id": "remo"},
        "model": None,
        "signals": [],
        **kwargs,
    }


def _ac(id, temp):
    return _appliance(
        id,
        "AC",
        model={"manufacturer": "Acme", "name": "Cooler"},
        settings=ac_settings(temp=temp),
        aircon={
            "range": {
                "modes": {
                    m: {"temp": t, "vol": ["auto", "1"], "dir": ["swing"]}
                    for m, t in {
                        "cool": ["18", "18.5", "26", "30"],
                        "warm": ["14", "15", "30"],
                        "blow": [""],
                    }.items()
                }
            }
        },
    )


def ac_settings(**kwargs):
    """Return AC settings."""
    return {
        "mode": "cool",
        "temp": "26",
        "temp_unit": "c",
        "button": "",
        "vol": "auto",
        "dir": "swing",
        "updated_at": "2026-12-01T00:00:00Z",
        **kwargs,
    }


@pytest.fixture
def account():
    """Return the content of the account."""
    now = utcnow().isoformat().replace("+00:00", "Z")
    return deepcopy(
        {
            "devices": [
                {
                    "id": "remo",
                    "name": "Living",
                    "mac_address": "aa:bb:cc:dd:ee:ff",
                    "firmware_version": "Remo/1.0.0",
                    "temperature_offset": 0,
                    "humidity_offset": 0,
                    "newest_events": {
                        k: {"val": v, "created_at": now}
                        for k, v in {"te": 21.5, "hu": 40, "il": 12, "mo": 1}.items()
                    },
                }
            ],
            "appliances": [
                _ac("ac1", "26"),
                _ac("ac2", "18"),
                _appliance(
                    "tv",
                    "TV",
                    tv={
                        "state": {"input": "t"},
                        "buttons": [
                            {"name": n, "label": n}
                            for n in ("power", "stop", "pause", "input-bs")
                        ],
                    },
                ),
                _appliance(
                    "lamp",
                    "LIGHT",
                    light={
                        "state": {"power": "off", "last_button": "off"},
                        "buttons": [
                            {"name": n, "label": n} for n in ("on", "off", "night")
                        ],
                    },
                ),
                _appliance(
                    "fan",
                    "IR",
                    signals=[_signal("s_on", "ico_on"), _signal("s_off", "ico_off")],
                ),
                _appliance(
                    "meter",
                    "EL_SMART_METER",
                    smart_meter={
                        "echonetlite_properties": [
                            {"epc": e, "name": n, "val": v, "updated_at": now}
                            for e, n, v in (
                                (224, "normal_direction_x", "12345"),
                                (225, "unit", "1"),
                                (231, "measured", "500"),
                            )
                        ]
                    },
                ),
            ],
        }
    )


@pytest.fixture
def entry(hass):
    """Return an entry as created by earlier versions."""
    entry = MockConfigEntry(
        domain="nature_remo", unique_id="nature_remo", data={"access_token": "old"}
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup(hass, entry, account, aioclient_mock):
    """Set up the integration."""
    for path, data in account.items():
        aioclient_mock.get(f"{API}/{path}", json=data, headers=HEADERS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
