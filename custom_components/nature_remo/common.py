"""Shared code for the Nature Remo integration."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
from typing import Any

from aiohttp import ClientError, ClientResponse, ClientSession

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util.dt import utcnow

_LOGGER = logging.getLogger(__name__)

DOMAIN = "nature_remo"

RESOURCE = "https://api.nature.global/1"

UPDATE_INTERVAL = timedelta(minutes=1)
MIN_UPDATE_INTERVAL = timedelta(seconds=5)
MAX_UPDATE_INTERVAL = timedelta(minutes=2)

ICONS_MAP = {
    "ico_0": "mdi:numeric-0",
    "ico_1": "mdi:numeric-1",
    "ico_2": "mdi:numeric-2",
    "ico_3": "mdi:numeric-3",
    "ico_4": "mdi:numeric-4",
    "ico_5": "mdi:numeric-5",
    "ico_6": "mdi:numeric-6",
    "ico_7": "mdi:numeric-7",
    "ico_8": "mdi:numeric-8",
    "ico_9": "mdi:numeric-9",
    "ico_10": "mdi:numeric-10",
    "ico_ac_fan": "mdi:fan",
    "ico_arrow_bottom": "mdi:arrow-down-drop-circle",
    "ico_arrow_top": "mdi:arrow-up-drop-circle",
    "ico_blast": "mdi:weather-windy",
    "ico_io": "mdi:power",
    "ico_minus": "mdi:minus",
    "ico_night_light": "mdi:weather-night",
    "ico_off": "mdi:toggle-switch-off-outline",
    "ico_on": "mdi:toggle-switch",
    "ico_plus": "mdi:plus",
}


type NatureRemoConfigEntry = ConfigEntry[NatureRemoData]


class NatureRemoApi:
    """Minimal client for the Nature Remo cloud API."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: NatureRemoConfigEntry,
        session: ClientSession,
        rate_limit: DataUpdateCoordinator[dict],
    ) -> None:
        """Initialize the client."""
        self.rate_limit = rate_limit
        self._entry = entry
        self._hass = hass
        self._session = session

    @property
    def rate_limited(self) -> bool:
        """Return whether the request quota is used up."""
        data = self.rate_limit.data_or_none
        return data is not None and data["remaining"] <= 0

    async def request(
        self, method: str, path: str, data: dict | None = None
    ) -> ClientResponse:
        """Send a request and record the reported rate limit."""
        headers = {"Authorization": f"Bearer {self._entry.data[CONF_ACCESS_TOKEN]}"}
        response = await self._session.request(
            method, f"{RESOURCE}/{path}", data=data, headers=headers
        )
        remaining = response.headers.get("x-rate-limit-remaining")
        reset = response.headers.get("x-rate-limit-reset")
        if remaining is not None and reset is not None:
            self.rate_limit.async_set_updated_data(
                {
                    "remaining": int(remaining),
                    "reset": datetime.fromtimestamp(int(reset), UTC),
                }
            )
        return response

    async def post(self, path: str, data: dict | None = None) -> Any:
        """Send a command."""
        _LOGGER.debug("Trying to request post:%s, data:%s", path, data)
        try:
            response = await self.request("POST", path, data)
            if response.status == 200:
                return await response.json()
        except (ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                f"Error communicating with the Nature API: {err}"
            ) from err
        if response.status == 401:
            self._entry.async_start_reauth(self._hass)
            raise HomeAssistantError("The Nature API rejected the access token")
        if response.status == 429:
            raise HomeAssistantError("The Nature API rate limit is exceeded")
        raise HomeAssistantError(
            f"The Nature API returned status code {response.status}"
        )


class NatureUpdateCoordinator(DataUpdateCoordinator[dict[str, dict]]):
    """Poll one of the list endpoints."""

    config_entry: NatureRemoConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: NatureRemoConfigEntry,
        api: NatureRemoApi,
        path: str,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"Nature Remo {path} update",
            update_interval=UPDATE_INTERVAL,
        )
        self.api = api
        self.path = path

    async def _async_update_data(self) -> dict[str, dict]:
        """Fetch the latest data."""
        # Failed updates are retried at the normal interval
        self.update_interval = UPDATE_INTERVAL
        response = await self.api.request("GET", self.path)
        if response.status == 401:
            raise ConfigEntryAuthFailed("The Nature API rejected the access token")
        if response.status == 429:
            raise UpdateFailed(
                "The Nature API rate limit is exceeded",
                retry_after=self._seconds_until_reset(),
            )
        if response.status != 200:
            raise UpdateFailed(f"status code: {response.status}")
        data = await response.json()
        self.update_interval = self._get_update_interval(data)
        return {x["id"]: x for x in data}

    def _seconds_until_reset(self) -> float | None:
        """Return the time until requests are accepted again."""
        if (data := self.api.rate_limit.data_or_none) is None:
            return None
        delay = (data["reset"] - utcnow()).total_seconds()
        return delay if delay > 0 else None

    def _get_update_interval(self, data: list[dict]) -> timedelta:
        """Return the time to wait until the next update."""
        return UPDATE_INTERVAL


class AppliancesUpdateCoordinator(NatureUpdateCoordinator):
    """Poll appliances, in step with the smart meter if there is one."""

    def __init__(
        self, hass: HomeAssistant, entry: NatureRemoConfigEntry, api: NatureRemoApi
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, entry, api, "appliances")

    def _get_update_interval(self, data: list[dict]) -> timedelta:
        """Aim for shortly after the smart meter publishes its next value."""
        updated_at = max(
            (
                str_to_datetime(properties[0]["updated_at"])
                for x in data
                if (properties := get_smart_meter_properties(x))
            ),
            default=None,
        )
        if updated_at is None:
            return UPDATE_INTERVAL

        now = utcnow()
        target = updated_at + timedelta(seconds=62)
        if target <= now:
            late = now - target
            if late <= timedelta(seconds=10):
                # The new value is due any moment
                return MIN_UPDATE_INTERVAL
            # Keep the phase of the meter without polling more often
            target = now + UPDATE_INTERVAL - late % UPDATE_INTERVAL
        return min(max(target - now, MIN_UPDATE_INTERVAL), MAX_UPDATE_INTERVAL)


@dataclass
class NatureRemoData:
    """Runtime data of a config entry."""

    api: NatureRemoApi
    devices: NatureUpdateCoordinator
    appliances: AppliancesUpdateCoordinator


class NatureEntity(CoordinatorEntity[NatureUpdateCoordinator]):
    """Base entity."""

    def __init__(
        self,
        coordinator: NatureUpdateCoordinator,
        remo_id: str,
        unique_id: str,
        device_info: DeviceInfo,
    ):
        super().__init__(coordinator)
        self._remo_id = remo_id
        self._attr_device_info = device_info
        self._attr_unique_id = unique_id

    @property
    def available(self):
        return self._attr_available

    @callback
    def _handle_coordinator_update(self):
        if (
            not self.coordinator.last_update_success
            and self.coordinator.api.rate_limited
        ):
            return
        self._attr_available = (
            self.coordinator.last_update_success
            and self._remo_id in self.coordinator.data
        )
        if self._attr_available:
            self._on_data_update(self.coordinator.data[self._remo_id])
        self.async_write_ha_state()

    def _on_data_update(self, data: dict):
        pass


class RemoSensorEntity(NatureEntity):
    """Base entity for values measured by a Remo."""

    def __init__(
        self,
        coordinator: NatureUpdateCoordinator,
        device: dict,
        device_info: DeviceInfo,
        key: str,
    ):
        super().__init__(
            coordinator, device["id"], f"{device['id']}-{key}", device_info
        )
        self._attr_name = f"{device['name']} {key}"
        self._key = key
        self._on_data_update(device)

    def _on_data_update(self, device: dict):
        newest_events = device["newest_events"]
        self._attr_extra_state_attributes = {
            "created_at": modify_utc_z(newest_events[self._key]["created_at"]),
        }
        return super()._on_data_update(device)


def create_appliance_device_info(
    appliance: dict, via_device_id: str | None = None
) -> DeviceInfo:
    """Build the device info of an appliance.

    Only the setup code knows the registry id of the Remo. Entities leave it out
    and attach to the device which has already been linked.
    """
    model = appliance["model"] or {}
    info = DeviceInfo(
        identifiers={(DOMAIN, appliance["id"])},
        name=appliance["nickname"],
        manufacturer=model.get("manufacturer"),
        model=model.get("name"),
    )
    if via_device_id is not None:
        info.via_device_id = via_device_id
    return info


def create_device_device_info(device: dict) -> DeviceInfo:
    """Build the device info of a Remo."""
    return DeviceInfo(
        connections={(CONNECTION_NETWORK_MAC, device["mac_address"])},
        identifiers={(DOMAIN, device["id"])},
        manufacturer="Nature Inc.",
        model=device["firmware_version"].split("/")[0],
        name=device["name"],
        sw_version=device["firmware_version"],
    )


def check_update(
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    coordinator: NatureUpdateCoordinator,
    found: Callable[[dict], Iterable],
) -> None:
    """Add entities for current items, and for items which appear later."""
    added: set[str] = set()

    @callback
    def updated() -> None:
        if not coordinator.last_update_success:
            return
        entities = []
        for item_id, item in coordinator.data.items():
            if item_id in added:
                continue
            entities.extend(found(item))
            added.add(item_id)
        if entities:
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(updated))
    updated()


def get_smart_meter_properties(appliance: dict) -> list[dict]:
    """Return the ECHONET Lite properties of a smart meter."""
    return (appliance.get("smart_meter") or {}).get("echonetlite_properties") or []


def modify_utc_z(s: str) -> str:
    """Replace the Z suffix with a numeric UTC offset."""
    return s.replace("Z", "+00:00")


def str_to_datetime(s: str) -> datetime:
    """Parse a timestamp of the API."""
    return datetime.fromisoformat(modify_utc_z(s))
