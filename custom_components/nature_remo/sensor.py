"""Support for Nature Remo E energy sensor."""

from datetime import datetime, timedelta
import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    LIGHT_LUX,
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util.dt import utcnow

from .common import (
    AppliancesUpdateCoordinator,
    NatureEntity,
    NatureRemoConfigEntry,
    NatureUpdateCoordinator,
    RemoSensorEntity,
    check_update,
    create_appliance_device_info,
    create_device_device_info,
    get_smart_meter_properties,
    modify_utc_z,
    str_to_datetime,
)

_LOGGER = logging.getLogger(__name__)

SMART_METER_TIMEOUT = timedelta(minutes=10)

_ENERGY_UNITS = {
    0x00: 1,
    0x01: 0.1,
    0x02: 0.01,
    0x03: 0.001,
    0x04: 0.0001,
    0x0A: 10,
    0x0B: 100,
    0x0C: 1000,
    0x0D: 10000,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
):
    """Set up the Nature Remo E sensor."""
    _LOGGER.debug("Setting up sensor platform.")
    devices: NatureUpdateCoordinator = entry.runtime_data.devices
    appliances: AppliancesUpdateCoordinator = entry.runtime_data.appliances

    def on_add_device(device):
        device_info = create_device_device_info(device)
        newest_events = device["newest_events"]
        if "te" in newest_events:
            yield RemoSensorValEntity(
                devices,
                device,
                device_info,
                "te",
                SensorDeviceClass.TEMPERATURE,
                UnitOfTemperature.CELSIUS,
            )
        if "hu" in newest_events:
            yield RemoSensorValEntity(
                devices,
                device,
                device_info,
                "hu",
                SensorDeviceClass.HUMIDITY,
                PERCENTAGE,
            )
        if "il" in newest_events:
            yield RemoSensorValEntity(
                devices,
                device,
                device_info,
                "il",
                SensorDeviceClass.ILLUMINANCE,
                LIGHT_LUX,
            )

    def on_add_appliances(appliance):
        if appliance["type"] != "EL_SMART_METER":
            return
        device_info = create_appliance_device_info(appliance)
        # Meters only publish the properties they support
        properties = {x["epc"] for x in get_smart_meter_properties(appliance)}
        if 231 in properties:
            yield PowerEntity(appliances, appliance, device_info)
        if 225 in properties:
            for epc in (224, 227):
                if epc in properties:
                    yield EnergyEntity(appliances, appliance, device_info, epc)

    check_update(entry, async_add_entities, devices, on_add_device)
    check_update(entry, async_add_entities, appliances, on_add_appliances)

    async_add_entities([RateLimitEntity(devices.api.rate_limit)])


class RateLimitEntity(CoordinatorEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:api"
    _attr_name = "Nature Remo Rate Limit"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_unique_id = "rate-limit-remaining"

    def __init__(self, coordinator: DataUpdateCoordinator):
        super().__init__(coordinator)
        self._update_value()

    def _update_value(self):
        if (data := self.coordinator.data_or_none) is not None:
            self._attr_native_value = data["remaining"]

    @callback
    def _handle_coordinator_update(self):
        self._update_value()
        return super()._handle_coordinator_update()


class RemoSensorValEntity(RemoSensorEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: NatureUpdateCoordinator,
        device: dict,
        device_info: DeviceInfo,
        key: str,
        device_class: SensorDeviceClass,
        unit_of_measurement: str,
    ):
        super().__init__(coordinator, device, device_info, key)
        self._attr_device_class = device_class
        self._attr_device_info = device_info
        self._attr_native_unit_of_measurement = unit_of_measurement

    def _on_data_update(self, device: dict):
        super()._on_data_update(device)
        self._attr_native_value = device["newest_events"][self._key]["val"]


class SmartMeterEntity(NatureEntity, SensorEntity):
    """Base entity for smart meter values.

    Meters skip a reading now and then, and so may a request fail. The last value
    is kept until it is older than SMART_METER_TIMEOUT.
    """

    coordinator: AppliancesUpdateCoordinator
    _cancel_expiry: CALLBACK_TYPE | None = None
    _updated_at: datetime

    def __init__(
        self,
        coordinator: AppliancesUpdateCoordinator,
        appliance: dict,
        device_info: DeviceInfo,
        key: int,
    ):
        super().__init__(
            coordinator, appliance["id"], f"{appliance['id']}-{key}", device_info
        )
        self._key = key
        self._on_data_update(appliance)

    @property
    def available(self) -> bool:
        """Return whether the meter exists and its last reading is recent."""
        return (
            self._remo_id in self.coordinator.data
            and utcnow() < self._updated_at + SMART_METER_TIMEOUT
        )

    async def async_added_to_hass(self) -> None:
        """Start watching the age of the reading."""
        await super().async_added_to_hass()
        self._schedule_expiry()
        self.async_on_remove(self._unschedule_expiry)

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place entity_id changes, nothing is keyed on entity_id."""
        super().async_entity_id_changed(old_entity_id)

    @callback
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        self._schedule_expiry()

    @callback
    def _schedule_expiry(self) -> None:
        """Write the state on expiry, as repeated failures don't trigger updates."""
        self._unschedule_expiry()
        expires_at = self._updated_at + SMART_METER_TIMEOUT
        if expires_at > utcnow():
            self._cancel_expiry = async_track_point_in_utc_time(
                self.hass, self._on_expiry, expires_at
            )

    @callback
    def _unschedule_expiry(self) -> None:
        if self._cancel_expiry is not None:
            self._cancel_expiry()
            self._cancel_expiry = None

    @callback
    def _on_expiry(self, _now: datetime) -> None:
        self._cancel_expiry = None
        self.async_write_ha_state()

    def _on_data_update(self, appliance: dict):
        super()._on_data_update(appliance)
        updated_at = get_smart_meter_properties(appliance)[0]["updated_at"]
        self._updated_at = str_to_datetime(updated_at)
        self._attr_extra_state_attributes = {"updated_at": modify_utc_z(updated_at)}


class PowerEntity(SmartMeterEntity):
    """Implementation of a Nature Remo E sensor."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: AppliancesUpdateCoordinator,
        appliance: dict,
        device_info: DeviceInfo,
    ):
        super().__init__(coordinator, appliance, device_info, 231)
        self._attr_name = f"{appliance['nickname']} instantaneous"

    def _on_data_update(self, appliance: dict):
        super()._on_data_update(appliance)
        echonetlite_properties = appliance["smart_meter"]["echonetlite_properties"]
        self._attr_native_value = next(
            value["val"] for value in echonetlite_properties if value["epc"] == 231
        )


class EnergyEntity(SmartMeterEntity):
    """Implementation of a Nature Remo E sensor."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    # breaking changes on core side
    # https://github.com/home-assistant/core/commit/1aaf78ef9944ded259298afbdbedcc07c90b80b0
    # also _attr_[native]_unit_of_measurement

    def __init__(
        self,
        coordinator: AppliancesUpdateCoordinator,
        appliance: dict,
        device_info: DeviceInfo,
        key: int,
    ):
        super().__init__(coordinator, appliance, device_info, key)
        echonetlite_properties = appliance["smart_meter"]["echonetlite_properties"]
        name = next(
            value["name"] for value in echonetlite_properties if value["epc"] == key
        ).split("_")[0]
        self._attr_name = f"{appliance['nickname']} {name} cumulative"

    def _on_data_update(self, appliance: dict):
        super()._on_data_update(appliance)
        echonetlite_properties = appliance["smart_meter"]["echonetlite_properties"]
        cumulative_electric_energy = int(
            next(
                value["val"]
                for value in echonetlite_properties
                if value["epc"] == self._key
            )
        )
        coefficient = int(
            next(
                (
                    value["val"]
                    for value in echonetlite_properties
                    if value["epc"] == 211
                ),
                1,  # optional property, defaults to 1
            )
        )
        cumulative_electric_energy_unit = int(
            next(
                value["val"] for value in echonetlite_properties if value["epc"] == 225
            )
        )
        self._attr_native_value = (
            cumulative_electric_energy
            * coefficient
            * _ENERGY_UNITS[cumulative_electric_energy_unit]
        )
