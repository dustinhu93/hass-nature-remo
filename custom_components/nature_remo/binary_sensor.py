from datetime import UTC, datetime, timedelta
import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .common import (
    NatureRemoConfigEntry,
    NatureUpdateCoordinator,
    RemoSensorEntity,
    check_update,
    create_device_device_info,
    str_to_datetime,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
):
    _LOGGER.debug("Setting up binary_sensor platform.")
    devices: NatureUpdateCoordinator = entry.runtime_data.devices

    def on_add(device: dict):
        device_info = create_device_device_info(device)
        if "mo" in device["newest_events"]:
            yield RemoMotionEntity(devices, device, device_info)

    check_update(entry, async_add_entities, devices, on_add)


class RemoMotionEntity(RemoSensorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.MOTION

    def __init__(
        self,
        coordinator: NatureUpdateCoordinator,
        device: dict,
        device_info: DeviceInfo,
    ):
        super().__init__(coordinator, device, device_info, "mo")

    def _on_data_update(self, device: dict):
        super()._on_data_update(device)
        mo: dict[str, str] = device["newest_events"]["mo"]
        created_at = str_to_datetime(mo["created_at"])
        limit = datetime.now(UTC) - timedelta(minutes=1)
        self._attr_is_on = created_at >= limit
