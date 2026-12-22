"""Support for Nature Remo AC."""

from collections.abc import Callable
from datetime import timedelta
import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import RestoreEntity

from .common import (
    AppliancesUpdateCoordinator,
    NatureEntity,
    NatureRemoConfigEntry,
    NatureUpdateCoordinator,
    check_update,
    create_appliance_device_info,
)

_LOGGER = logging.getLogger(__name__)

SUPPORT_FLAGS = (
    ClimateEntityFeature.TARGET_TEMPERATURE
    | ClimateEntityFeature.FAN_MODE
    | ClimateEntityFeature.SWING_MODE
    | ClimateEntityFeature.TURN_OFF
    | ClimateEntityFeature.TURN_ON
)

MODE_HA_TO_REMO = {
    HVACMode.AUTO: "auto",
    HVACMode.FAN_ONLY: "blow",
    HVACMode.COOL: "cool",
    HVACMode.DRY: "dry",
    HVACMode.HEAT: "warm",
    HVACMode.OFF: "power-off",
}

MODE_REMO_TO_HA = {
    "auto": HVACMode.AUTO,
    "blow": HVACMode.FAN_ONLY,
    "cool": HVACMode.COOL,
    "dry": HVACMode.DRY,
    "warm": HVACMode.HEAT,
    "power-off": HVACMode.OFF,
}

TEMP_UNIT_REMO_TO_HA = {
    "c": UnitOfTemperature.CELSIUS,
    "f": UnitOfTemperature.FAHRENHEIT,
}

DEFAULT_TEMP = {
    HVACMode.AUTO: 23,
    HVACMode.FAN_ONLY: 23,
    HVACMode.COOL: 23,
    HVACMode.DRY: 23,
    HVACMode.HEAT: 23,
}


async def async_setup_entry(
    hass,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
):
    """Set up the Nature Remo AC."""
    _LOGGER.debug("Setting up climate platform.")
    appliances: AppliancesUpdateCoordinator = entry.runtime_data.appliances
    devices: NatureUpdateCoordinator = entry.runtime_data.devices
    post: Callable = entry.runtime_data.api.post

    def on_add(appliance: dict):
        if appliance["type"] != "AC":
            return
        device_info = create_appliance_device_info(appliance)
        yield AirconEntity(appliances, devices, post, appliance, device_info)

    check_update(entry, async_add_entities, appliances, on_add)


class AirconEntity(NatureEntity, ClimateEntity, RestoreEntity):
    """An air conditioner controlled through a Remo."""

    _attr_supported_features = SUPPORT_FLAGS
    _next_settings = None
    _post_cancel = None
    _updated_at: str = None

    def __init__(
        self,
        appliances: AppliancesUpdateCoordinator,
        devices: NatureUpdateCoordinator,
        post: Callable,
        appliance: dict,
        device_info: DeviceInfo,
    ):
        super().__init__(appliances, appliance["id"], appliance["id"], device_info)
        self._attr_name: str = appliance["nickname"]
        self.devices = devices
        self._device_id: str = appliance["device"]["id"]
        self._post = post
        self._modes: dict = appliance["aircon"]["range"]["modes"]
        self._remo_mode = None
        self._last_target_temperature: dict[str, str] = {}
        self._on_data_update(appliance)
        self._update_from_device()

    async def async_added_to_hass(self) -> None:
        """Restore the previous target temperatures and subscribe to updates."""
        await super().async_added_to_hass()
        self.async_on_remove(self.devices.async_add_listener(self._on_device_update))
        self.async_on_remove(self._cancel_post)
        state = await self.async_get_last_state()
        if state is not None:
            restored = state.attributes.get("previous_target_temperature") or {}
            # Values just received from the API are newer than the restored ones
            self._last_target_temperature = {
                **restored,
                **self._last_target_temperature,
            }

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place entity_id changes, nothing is keyed on entity_id."""
        super().async_entity_id_changed(old_entity_id)

    @property
    def min_temp(self):
        """Return the minimum temperature."""
        temp_range = self._current_mode_temp_range()
        if len(temp_range) == 0:
            return 0
        return min(temp_range)

    @property
    def max_temp(self):
        """Return the maximum temperature."""
        temp_range = self._current_mode_temp_range()
        if len(temp_range) == 0:
            return 0
        return max(temp_range)

    @property
    def target_temperature_step(self):
        """Return the supported step of target temperature."""
        temp_range = self._current_mode_temp_range()
        if len(temp_range) >= 2:
            # determine step from the gap of first and second temperature
            step = round(temp_range[1] - temp_range[0], 1)
            if step in [1.0, 0.5]:  # valid steps
                return step
        return 1

    @property
    def hvac_modes(self):
        """Return the list of available operation modes."""
        remo_modes = list(self._modes.keys())
        ha_modes = list(map(lambda mode: MODE_REMO_TO_HA[mode], remo_modes))
        ha_modes.append(HVACMode.OFF)
        return ha_modes

    @property
    def fan_modes(self):
        """List of available fan modes."""
        return self._modes[self._remo_mode]["vol"]

    @property
    def swing_modes(self):
        """List of available swing modes."""
        return self._modes[self._remo_mode]["dir"]

    @property
    def extra_state_attributes(self):
        """Return device specific state attributes."""
        return {
            "previous_target_temperature": dict(self._last_target_temperature),
            "updated_at": self._updated_at,
        }

    async def async_set_temperature(self, temperature=None, hvac_mode=None, **kwargs):
        data = {}
        if hvac_mode is not None:
            _LOGGER.debug("Set hvac mode: %s", hvac_mode)
            mode = MODE_HA_TO_REMO[hvac_mode]
            if mode == MODE_HA_TO_REMO[HVACMode.OFF]:
                data["button"] = mode
            else:
                data["operation_mode"] = mode
                if self._last_target_temperature.get(mode):
                    data["temperature"] = self._last_target_temperature[mode]
                elif DEFAULT_TEMP.get(hvac_mode):
                    data["temperature"] = DEFAULT_TEMP[hvac_mode]

        if temperature is not None:
            temperature = float(temperature)
            if temperature.is_integer():
                # has to cast to whole number otherwise API will return an error
                temperature = int(temperature)
            _LOGGER.debug("Set temperature: %s", temperature)
            data["temperature"] = f"{temperature}"

        self._set_settings(data)

    async def async_set_hvac_mode(self, hvac_mode):
        await self.async_set_temperature(hvac_mode=hvac_mode)

    async def async_turn_on(self):
        """Turn on in the mode which was last used."""
        await self.async_set_hvac_mode(MODE_REMO_TO_HA[self._remo_mode])

    async def async_turn_off(self):
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_fan_mode(self, fan_mode):
        """Set new target fan mode."""
        _LOGGER.debug("Set fan mode: %s", fan_mode)
        self._set_settings({"air_volume": fan_mode})

    async def async_set_swing_mode(self, swing_mode):
        _LOGGER.debug("Set swing mode: %s", swing_mode)
        self._set_settings({"air_direction": swing_mode})

    def _on_data_update(self, appliance: dict):
        super()._on_data_update(appliance)
        self._on_settings_update(appliance["settings"])

    def _on_settings_update(self, ac_settings: dict):
        # hold this to determin the ac mode while it's turned-off
        self._remo_mode: str = ac_settings["mode"]
        try:
            self._attr_native_target_temperature = float(ac_settings["temp"])
            self._last_target_temperature[self._remo_mode] = ac_settings["temp"]
        except ValueError:
            self._attr_native_target_temperature = None

        if ac_settings["button"] == MODE_HA_TO_REMO[HVACMode.OFF]:
            self._attr_hvac_mode = HVACMode.OFF
        else:
            self._attr_hvac_mode = MODE_REMO_TO_HA[self._remo_mode]

        self._attr_fan_mode = ac_settings["vol"] or None
        self._attr_swing_mode = ac_settings["dir"] or None
        self._attr_native_temperature_unit = TEMP_UNIT_REMO_TO_HA.get(
            ac_settings.get("temp_unit"), UnitOfTemperature.CELSIUS
        )
        self._updated_at: str = ac_settings["updated_at"] or None

    @callback
    def _on_device_update(self):
        if self._update_from_device():
            self.async_write_ha_state()

    def _update_from_device(self) -> bool:
        """Take the room climate from the Remo, which may lack some sensors."""
        if not self.devices.last_update_success:
            return False
        if (device := self.devices.data.get(self._device_id)) is None:
            return False
        newest_events = device["newest_events"]
        if "te" in newest_events:
            self._attr_native_current_temperature = float(newest_events["te"]["val"])
        if "hu" in newest_events:
            self._attr_current_humidity = int(newest_events["hu"]["val"])
        return True

    def _set_settings(self, data: dict):
        if self._next_settings is None:
            self._next_settings = data
        else:
            self._next_settings.update(data)
        self._cancel_post()
        self._post_cancel = async_call_later(
            self.hass, timedelta(milliseconds=100), self._on_post
        )

    @callback
    def _cancel_post(self):
        if self._post_cancel is not None:
            self._post_cancel()
            self._post_cancel = None

    async def _on_post(self, *_):
        self._post_cancel = None
        data = self._next_settings
        self._next_settings = None
        try:
            ac_settings = await self._post(
                f"appliances/{self._remo_id}/aircon_settings", data
            )
        except HomeAssistantError as err:
            _LOGGER.error("Failed to control %s: %s", self.entity_id, err)
            return
        self._on_settings_update(ac_settings)
        self.async_write_ha_state()

    def _current_mode_temp_range(self):
        temp_range = self._modes[self._remo_mode]["temp"]
        return list(map(float, filter(None, temp_range)))
