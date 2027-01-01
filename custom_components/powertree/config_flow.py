"""Einrichtung: legt das Netz an (übernimmt ggf. das alte »Stromnetz«), bearbeitet wird im Panel."""

from __future__ import annotations

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN
from .migrate import MIGRATE_KEY, OLD, async_prepare


class PowerTreeConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        # Installation aus der Zeit als »Stromnetz« übernehmen statt leer anzufangen
        if self.hass.config_entries.async_entries(OLD):
            if user_input is not None:
                src = await async_prepare(self.hass)
                return self.async_create_entry(title="PowerTree", data={MIGRATE_KEY: src} if src else {})
            return self.async_show_form(step_id="migrate")
        if user_input is not None:
            return self.async_create_entry(title="PowerTree", data={})
        return self.async_show_form(step_id="user")

    async def async_step_migrate(self, user_input=None) -> ConfigFlowResult:
        return await self.async_step_user(user_input if user_input is not None else {})
