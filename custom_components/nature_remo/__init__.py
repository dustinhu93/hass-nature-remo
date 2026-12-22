"""The Nature Remo integration."""

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .common import (
    DOMAIN,
    AppliancesUpdateCoordinator,
    NatureRemoApi,
    NatureRemoConfigEntry,
    NatureRemoData,
    NatureUpdateCoordinator,
    create_appliance_device_info,
    create_device_device_info,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.REMOTE,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: NatureRemoConfigEntry) -> bool:
    """Set up Nature Remo from a config entry."""
    device_registry = dr.async_get(hass)

    rate_limit: DataUpdateCoordinator[dict] = DataUpdateCoordinator(
        hass, _LOGGER, config_entry=entry, name="Nature Remo rate limit"
    )
    api = NatureRemoApi(hass, entry, async_get_clientsession(hass), rate_limit)
    devices = NatureUpdateCoordinator(hass, entry, api, "devices")
    appliances = AppliancesUpdateCoordinator(hass, entry, api)

    await devices.async_config_entry_first_refresh()
    await appliances.async_config_entry_first_refresh()
    entry.runtime_data = NatureRemoData(api, devices, appliances)

    @callback
    def update_device_info() -> None:
        if not devices.last_update_success:
            return
        for device in devices.data.values():
            device_registry.async_get_or_create_from_info(
                config_entry_id=entry.entry_id,
                device_info=create_device_device_info(device),
            )

    @callback
    def update_appliance_info() -> None:
        if not appliances.last_update_success:
            return
        for appliance in appliances.data.values():
            hub = device_registry.async_get_device_by_identifier(
                (DOMAIN, appliance["device"]["id"]), entry.entry_id
            )
            device_registry.async_get_or_create_from_info(
                config_entry_id=entry.entry_id,
                device_info=create_appliance_device_info(
                    appliance, hub.id if hub else None
                ),
            )

    update_device_info()
    update_appliance_info()
    entry.async_on_unload(devices.async_add_listener(update_device_info))
    entry.async_on_unload(appliances.async_add_listener(update_appliance_info))

    # Remove devices which no longer exist in the Nature account
    known_ids = devices.data.keys() | appliances.data.keys()
    for device in list(
        dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    ):
        ids = {x[1] for x in device.identifiers if x[0] == DOMAIN}
        if ids and not ids & known_ids:
            device_registry.async_remove_device(device.id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NatureRemoConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
