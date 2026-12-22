"""Config flow for the Nature Remo integration."""

from collections.abc import Mapping
import logging
from typing import Any

from aiohttp import ClientError
import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .common import DOMAIN, RESOURCE

_LOGGER = logging.getLogger(__name__)

_DATA_SCHEMA = vol.Schema({vol.Required(CONF_ACCESS_TOKEN): str})


class NatureRemoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for an access token."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up the integration, or replace the token if it is already set up."""
        return await self._async_token_step("user", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a rejected access token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new access token."""
        return await self._async_token_step("reauth_confirm", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user replace the access token."""
        return await self._async_token_step("reconfigure", user_input)

    async def _async_token_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._async_validate(user_input[CONF_ACCESS_TOKEN])
            if error is None:
                return await self._async_finish(user_input)
            errors["base"] = error
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(_DATA_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"token_url": "https://home.nature.global/"},
        )

    async def _async_finish(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
        elif self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
        else:
            entry = await self.async_set_unique_id(DOMAIN)
        if entry is not None:
            return self.async_update_reload_and_abort(entry, data=user_input)
        return self.async_create_entry(title="Nature Remo", data=user_input)

    async def _async_validate(self, token: str) -> str | None:
        """Try the token and return an error key if it can't be used."""
        try:
            response = await async_get_clientsession(self.hass).get(
                f"{RESOURCE}/users/me", headers={"Authorization": f"Bearer {token}"}
            )
        except (ClientError, TimeoutError) as err:
            _LOGGER.debug("Token validation failed: %s", err)
            return "cannot_connect"
        if response.status == 200:
            return None
        if response.status in (401, 429):
            return f"code_{response.status}"
        _LOGGER.debug("Token validation returned status %s", response.status)
        return "cannot_connect"
