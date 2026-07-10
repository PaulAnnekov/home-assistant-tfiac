"""The TFIAC integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components import network
from homeassistant.const import Platform

from .api import UdpTfiacTransport
from .coordinator import TfiacConfigEntry, TfiacCoordinator

if TYPE_CHECKING:
    from ipaddress import IPv4Address

    from homeassistant.core import HomeAssistant

PLATFORMS = [Platform.CLIMATE, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: TfiacConfigEntry) -> bool:
    """Set up TFIAC from one network-wide config entry."""

    async def async_broadcasts() -> set[IPv4Address]:
        return await network.async_get_ipv4_broadcast_addresses(hass)

    coordinator = TfiacCoordinator(
        hass,
        entry,
        UdpTfiacTransport(),
        async_broadcasts,
    )
    entry.runtime_data = coordinator
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TfiacConfigEntry) -> bool:
    """Unload every platform owned by the config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
