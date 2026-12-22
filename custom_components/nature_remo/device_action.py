"""Provides device actions for Nature Remo."""

import voluptuous as vol

from homeassistant.const import (
    ATTR_COMMAND,
    ATTR_ENTITY_ID,
    CONF_DEVICE_ID,
    CONF_DOMAIN,
    CONF_ENTITY_ID,
    CONF_TYPE,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.typing import ConfigType, TemplateVarsType

from .common import DOMAIN

ACTION_SCHEMA = cv.DEVICE_ACTION_BASE_SCHEMA.extend(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_id_or_uuid,
        vol.Required(CONF_DOMAIN): DOMAIN,
        vol.Required(CONF_TYPE): "send_command",
        vol.Required(ATTR_COMMAND): cv.string,
    }
)


async def async_get_actions(
    hass: HomeAssistant, device_id: str
) -> list[dict[str, str]]:
    """List device actions."""
    actions = []
    for entry in _get_remotes(hass, device_id):
        if not _get_commands(hass, entry.entity_id):
            continue
        actions.append(
            {
                CONF_TYPE: "send_command",
                CONF_DEVICE_ID: device_id,
                CONF_ENTITY_ID: entry.id,
                CONF_DOMAIN: DOMAIN,
            }
        )
    return actions


async def async_get_action_capabilities(
    hass: HomeAssistant, config: ConfigType
) -> dict[str, vol.Schema]:
    """List action capabilities."""
    entity_id = er.async_resolve_entity_id(er.async_get(hass), config[ATTR_ENTITY_ID])
    commands = _get_commands(hass, entity_id) if entity_id else {}
    return {"extra_fields": vol.Schema({vol.Required(ATTR_COMMAND): vol.In(commands)})}


async def async_call_action_from_config(
    hass: HomeAssistant,
    config: ConfigType,
    variables: TemplateVarsType,
    context: Context | None,
) -> None:
    """Execute a device action."""
    # Look up the remote by its device, as stored entity ids may be outdated.
    # Targeting the device doesn't work, that skips entities with a category.
    remotes = _get_remotes(hass, config[CONF_DEVICE_ID])
    if not remotes:
        raise HomeAssistantError(f"No remote found for device {config[CONF_DEVICE_ID]}")
    await hass.services.async_call(
        "remote",
        "send_command",
        service_data={ATTR_COMMAND: config[ATTR_COMMAND]},
        blocking=True,
        context=context,
        target={ATTR_ENTITY_ID: [entry.entity_id for entry in remotes]},
    )


def _get_remotes(hass: HomeAssistant, device_id: str) -> list[er.RegistryEntry]:
    """Return the remotes of a device."""
    return [
        entry
        for entry in er.async_entries_for_device(er.async_get(hass), device_id)
        if entry.domain == "remote" and entry.platform == DOMAIN
    ]


def _get_commands(hass: HomeAssistant, entity_id: str) -> dict[str, str]:
    """Return the commands of a remote with their labels."""
    if (state := hass.states.get(entity_id)) is None:
        return {}
    commands = {v["id"]: v["name"] for v in state.attributes.get("signals") or []}
    commands.update(
        {v["name"]: v["label"] for v in state.attributes.get("buttons") or []}
    )
    return commands
