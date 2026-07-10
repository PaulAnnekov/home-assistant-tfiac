"""Tests for TFIAC config-entry setup and unload."""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tfiac import PLATFORMS, async_unload_entry
from custom_components.tfiac.const import CONF_KNOWN_DEVICES, DOMAIN
from custom_components.tfiac.coordinator import TfiacCoordinator

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from custom_components.tfiac.api import TfiacState


class _EmptyTransport:
    """Transport whose first discovery scan finds no online devices."""

    def __init__(self) -> None:
        self.broadcasts: set[IPv4Address] | None = None

    async def async_scan(
        self,
        broadcasts: set[IPv4Address],
        timeout: float,
    ) -> dict[str, TfiacState]:
        """Record the scan and return no responses."""
        self.broadcasts = broadcasts
        assert timeout > 0
        return {}


async def test_setup_restores_offline_devices_and_forwards_platforms(
    hass: HomeAssistant,
) -> None:
    """An empty first scan still loads entities from persisted capabilities."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_KNOWN_DEVICES: {
                "tac_a": {"name": "TAC_A", "capabilities": ["Opt_ECO"]}
            }
        },
    )
    entry.add_to_hass(hass)
    transport = _EmptyTransport()
    broadcasts = {IPv4Address("192.0.2.255")}
    forward = AsyncMock()
    with (
        patch("custom_components.tfiac.UdpTfiacTransport", return_value=transport),
        patch(
            "custom_components.tfiac.network.async_get_ipv4_broadcast_addresses",
            return_value=broadcasts,
        ),
        patch.object(hass.config_entries, "async_forward_entry_setups", forward),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id) is True
        await hass.async_block_till_done()
    assert isinstance(entry.runtime_data, TfiacCoordinator)
    assert entry.runtime_data.data["tac_a"].available is False
    assert transport.broadcasts == broadcasts
    forward.assert_awaited_once_with(entry, PLATFORMS)


async def test_unload_delegates_all_platforms(hass: HomeAssistant) -> None:
    """Unload succeeds only when all forwarded platforms unload."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    unload = AsyncMock(return_value=True)
    with patch.object(hass.config_entries, "async_unload_platforms", unload):
        assert await async_unload_entry(hass, entry) is True
    unload.assert_awaited_once_with(entry, PLATFORMS)
