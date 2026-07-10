"""Config flow for network-wide TFIAC discovery."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components import network

from .api import TfiacState, UdpTfiacTransport
from .const import CONF_KNOWN_DEVICES, DOMAIN, RESPONSE_WINDOW

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.data_entry_flow import FlowResult


async def _async_discover(hass: HomeAssistant) -> dict[str, TfiacState]:
    """Discover all TFIAC devices reachable through enabled IPv4 adapters."""
    broadcasts = await network.async_get_ipv4_broadcast_addresses(hass)
    return await UdpTfiacTransport().async_scan(broadcasts, RESPONSE_WINDOW)


class TfiacConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure the single network-wide TFIAC coordinator."""

    VERSION = 1

    async def async_step_user(
        self,
        user_input: dict[str, object] | None = None,
    ) -> FlowResult:
        """Discover devices when the user starts the flow."""
        del user_input
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        try:
            states = await _async_discover(self.hass)
        except OSError, TimeoutError:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({}),
                errors={"base": "cannot_connect"},
            )
        if not states:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({}),
                errors={"base": "no_devices_found"},
            )
        self._pending_states = states
        return await self.async_step_confirm()

    async def async_step_confirm(
        self,
        user_input: dict[str, object] | None = None,
    ) -> FlowResult:
        """Preview discovered identities and create their network entry."""
        states = self._pending_states
        if user_input is None:
            names = ", ".join(sorted(state.name for state in states.values()))
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema({}),
                description_placeholders={"devices": names},
            )
        known_devices = {
            state.device_id: {
                "name": state.name,
                "capabilities": sorted(state.capabilities),
            }
            for state in sorted(states.values(), key=lambda item: item.device_id)
        }
        return self.async_create_entry(
            title="TFIAC network",
            data={CONF_KNOWN_DEVICES: known_devices},
        )
