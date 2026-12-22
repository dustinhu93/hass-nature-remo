"""Test the config flow."""

from unittest.mock import patch

from aiohttp import ClientError
import pytest

from homeassistant.data_entry_flow import FlowResultType

from .conftest import API

TOKEN = {"access_token": "new"}
ME = f"{API}/users/me"


@pytest.fixture(autouse=True)
def mock_setup():
    """Don't set up the entry."""
    with patch("custom_components.nature_remo.async_setup_entry", return_value=True):
        yield


async def _submit(hass, result):
    result = await hass.config_entries.flow.async_configure(result["flow_id"], TOKEN)
    await hass.async_block_till_done()
    return result


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"status": 401}, "code_401"),
        ({"status": 429}, "code_429"),
        ({"status": 500}, "cannot_connect"),
        ({"exc": ClientError()}, "cannot_connect"),
    ],
)
async def test_user(hass, aioclient_mock, response, error):
    """Set up after an error."""
    result = await hass.config_entries.flow.async_init(
        "nature_remo", context={"source": "user"}
    )
    aioclient_mock.get(ME, **response)
    result = await _submit(hass, result)
    assert result["errors"] == {"base": error}
    aioclient_mock.clear_requests()
    aioclient_mock.get(ME, json={"id": "me", "nickname": "Me"})
    result = await _submit(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == TOKEN


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("user", "reauth_successful"),
        ("reauth", "reauth_successful"),
        ("reconfigure", "reconfigure_successful"),
    ],
)
async def test_replace_token(hass, aioclient_mock, entry, source, reason):
    """Each way to replace the token updates the existing entry."""
    if source == "reauth":
        result = await entry.start_reauth_flow(hass)
    elif source == "reconfigure":
        result = await entry.start_reconfigure_flow(hass)
    else:
        result = await hass.config_entries.flow.async_init(
            "nature_remo", context={"source": "user"}
        )
    assert result["type"] is FlowResultType.FORM
    aioclient_mock.get(ME, json={"id": "me", "nickname": "Me"})
    result = await _submit(hass, result)
    assert result["reason"] == reason
    assert entry.data == TOKEN
