"""Tests for TFIAC climate entities and dynamic entity setup."""

from __future__ import annotations

from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate import ATTR_TEMPERATURE
from homeassistant.components.climate.const import (
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    SWING_BOTH,
    SWING_HORIZONTAL,
    SWING_OFF,
    SWING_VERTICAL,
    HVACMode,
)
from homeassistant.const import Platform, UnitOfTemperature
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tfiac.api import TfiacState, parse_status
from custom_components.tfiac.climate import TfiacClimate
from custom_components.tfiac.const import (
    CONF_KNOWN_DEVICES,
    DOMAIN,
    SIGNAL_ENTITIES_CHANGED,
)
from custom_components.tfiac.coordinator import TfiacCoordinator
from custom_components.tfiac.entity import async_setup_dynamic_entities

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity import Entity

STATUS = Path("tests/fixtures/status.xml").read_bytes()
STATE = parse_status(STATUS, "192.0.2.42")


class _StateTransport:
    """Return one configured discovery state."""

    def __init__(self, state: TfiacState) -> None:
        self.state = state

    async def async_scan(
        self,
        broadcasts: set[IPv4Address],
        timeout: float,
    ) -> dict[str, TfiacState]:
        """Return the current state."""
        assert broadcasts
        assert timeout > 0
        return {self.state.device_id: self.state}


async def _broadcasts() -> set[IPv4Address]:
    return {IPv4Address("192.0.2.255")}


@pytest.fixture
async def coordinator(hass: HomeAssistant) -> TfiacCoordinator:
    """Return a coordinator containing synthetic device state."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    result = TfiacCoordinator(hass, entry, _StateTransport(STATE), _broadcasts)
    await result.async_refresh()
    return result


def test_climate_identity_and_cached_properties(
    coordinator: TfiacCoordinator,
) -> None:
    """Climate identity, units, modes, and host come from cached state."""
    entity = TfiacClimate(coordinator, STATE.device_id)
    assert entity.unique_id == "tac_test01_climate"
    assert entity.extra_state_attributes == {"host": "192.0.2.42"}
    assert entity.native_temperature_unit == UnitOfTemperature.FAHRENHEIT
    assert entity.min_temp == 61
    assert entity.max_temp == 88
    assert entity.target_temperature_step == 1
    assert entity.hvac_mode is HVACMode.OFF
    assert entity.hvac_modes == [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.AUTO,
        HVACMode.DRY,
        HVACMode.FAN_ONLY,
        HVACMode.COOL,
    ]
    assert entity.fan_modes == [FAN_AUTO, FAN_LOW, FAN_MEDIUM, FAN_HIGH]
    assert entity.swing_modes == [
        SWING_OFF,
        SWING_HORIZONTAL,
        SWING_VERTICAL,
        SWING_BOTH,
    ]
    assert entity.native_current_temperature == 74
    assert entity.native_target_temperature == 72


def test_climate_mode_mappings_and_availability(
    coordinator: TfiacCoordinator,
) -> None:
    """Protocol spellings map to HA modes and device availability is respected."""
    entity = TfiacClimate(coordinator, STATE.device_id)
    device = coordinator.data[STATE.device_id]
    assert device.state is not None
    for protocol_mode, ha_mode in (
        ("selfFeel", HVACMode.AUTO),
        ("dehumi", HVACMode.DRY),
        ("fan", HVACMode.FAN_ONLY),
    ):
        device.state = replace(device.state, power=True, mode=protocol_mode)
        assert entity.hvac_mode is ha_mode
    device.available = False
    assert entity.available is False


async def test_climate_methods_delegate_normalized_commands(
    coordinator: TfiacCoordinator,
) -> None:
    """Entity methods delegate without writing optimistic state."""
    entity = TfiacClimate(coordinator, STATE.device_id)
    set_core = AsyncMock()
    set_swing = AsyncMock()
    with (
        patch.object(coordinator, "async_set_core", set_core),
        patch.object(coordinator, "async_set_swing", set_swing),
    ):
        await entity.async_set_temperature(**{ATTR_TEMPERATURE: 72})
        await entity.async_set_hvac_mode(HVACMode.AUTO)
        await entity.async_set_hvac_mode(HVACMode.OFF)
        await entity.async_set_fan_mode(FAN_HIGH)
        await entity.async_set_swing_mode(SWING_BOTH)
        await entity.async_turn_on()
        await entity.async_turn_off()
    assert set_core.await_args_list == [
        ((STATE.device_id,), {"target_temperature": 72.0}),
        ((STATE.device_id,), {"power": True, "mode": "selfFeel"}),
        ((STATE.device_id,), {"power": False}),
        ((STATE.device_id,), {"fan_mode": "high"}),
        ((STATE.device_id,), {"power": True}),
        ((STATE.device_id,), {"power": False}),
    ]
    set_swing.assert_awaited_once_with(STATE.device_id, SWING_BOTH)


def test_dynamic_entity_creation_is_deduplicated(
    hass: HomeAssistant,
    coordinator: TfiacCoordinator,
) -> None:
    """Repeated capability signals never add the same entity twice."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.runtime_data = coordinator
    added: list[TfiacClimate] = []

    def async_add_entities(
        entities: Iterable[Entity],
        *,
        update_before_add: bool = False,
    ) -> None:
        del update_before_add
        added.extend(entities)

    async_setup_dynamic_entities(
        hass,
        entry,
        async_add_entities,
        lambda device_id: [TfiacClimate(coordinator, device_id)],
    )
    async_dispatcher_send(hass, SIGNAL_ENTITIES_CHANGED, STATE.device_id)
    async_dispatcher_send(hass, SIGNAL_ENTITIES_CHANGED, STATE.device_id)
    assert [entity.unique_id for entity in added] == ["tac_test01_climate"]


async def test_climate_platform_creates_expected_entity_id(
    hass: HomeAssistant,
) -> None:
    """The primary device entity receives the stable conventional object ID."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_KNOWN_DEVICES: {
                STATE.device_id: {
                    "name": STATE.name,
                    "capabilities": sorted(STATE.capabilities),
                }
            }
        },
    )
    entry.add_to_hass(hass)
    transport = _StateTransport(STATE)
    with (
        patch("custom_components.tfiac.UdpTfiacTransport", return_value=transport),
        patch(
            "custom_components.tfiac.network.async_get_ipv4_broadcast_addresses",
            return_value={IPv4Address("192.0.2.255")},
        ),
        patch("custom_components.tfiac.PLATFORMS", [Platform.CLIMATE]),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id) is True
        await hass.async_block_till_done()
        state = hass.states.get("climate.tac_test01")
        assert state is not None
        assert state.attributes["host"] == "192.0.2.42"
        assert await hass.config_entries.async_unload(entry.entry_id) is True
