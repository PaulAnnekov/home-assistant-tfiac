"""Tests for capability-gated TFIAC option switches."""

from __future__ import annotations

from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tfiac.api import TfiacState, parse_status
from custom_components.tfiac.const import (
    CONF_KNOWN_DEVICES,
    DOMAIN,
    OPTION_HEALTH,
)
from custom_components.tfiac.coordinator import TfiacCoordinator
from custom_components.tfiac.switch import TfiacSwitch, async_setup_entry

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity import Entity

STATUS = Path("tests/fixtures/status.xml").read_bytes()
STATE = parse_status(STATUS, "192.0.2.42")
EXPECTED_KEYS = {
    "Opt_ECO",
    "Opt_super",
    "Opt_display",
    "Opt_healthy",
    "Opt_antiMildew",
    "BeepEnable",
}


class _StateTransport:
    """Return a configured state during coordinator discovery."""

    def __init__(self, state: TfiacState) -> None:
        """Store the state exposed by scans."""
        self.state = state

    async def async_scan(
        self,
        broadcasts: set[IPv4Address],
        timeout: float,
    ) -> dict[str, TfiacState]:
        """Return one device."""
        assert broadcasts
        assert timeout > 0
        return {self.state.device_id: self.state}


async def _broadcasts() -> set[IPv4Address]:
    return {IPv4Address("192.0.2.255")}


async def _coordinator(
    hass: HomeAssistant,
    state: TfiacState = STATE,
) -> TfiacCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    result = TfiacCoordinator(hass, entry, _StateTransport(state), _broadcasts)
    await result.async_refresh()
    return result


async def _platform_entities(
    hass: HomeAssistant,
    coordinator: TfiacCoordinator,
) -> list[TfiacSwitch]:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.runtime_data = coordinator
    entities: list[TfiacSwitch] = []

    def add_entities(
        new_entities: Iterable[Entity],
        *,
        update_before_add: bool = False,
    ) -> None:
        del update_before_add
        entities.extend(
            entity for entity in new_entities if isinstance(entity, TfiacSwitch)
        )

    await async_setup_entry(hass, entry, add_entities)
    return entities


async def test_synthetic_capabilities_create_six_switches(hass: HomeAssistant) -> None:
    """Only the six explicitly verified options become controls."""
    entities = await _platform_entities(hass, await _coordinator(hass))
    protocol_keys = {entity.entity_description.protocol_key for entity in entities}
    assert protocol_keys == EXPECTED_KEYS
    values = {
        entity.entity_description.protocol_key: entity.is_on for entity in entities
    }
    assert values["Opt_display"] is True
    assert values["Opt_ECO"] is False
    assert values["BeepEnable"] is True


async def test_offline_restored_device_recreates_switches(
    hass: HomeAssistant,
) -> None:
    """Persisted capabilities recreate optional entities while offline."""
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
    coordinator = TfiacCoordinator(hass, entry, _StateTransport(STATE), _broadcasts)
    entities = await _platform_entities(hass, coordinator)
    protocol_keys = {entity.entity_description.protocol_key for entity in entities}
    assert protocol_keys == EXPECTED_KEYS
    assert all(entity.is_on is None for entity in entities)


async def test_missing_capability_omits_switch(hass: HomeAssistant) -> None:
    """A switch is absent when the device never reported its protocol field."""
    state = replace(STATE, capabilities=STATE.capabilities - {OPTION_HEALTH})
    entities = await _platform_entities(hass, await _coordinator(hass, state))
    assert OPTION_HEALTH not in {
        entity.entity_description.protocol_key for entity in entities
    }


async def test_switch_commands_are_not_optimistic(hass: HomeAssistant) -> None:
    """Switch methods delegate and continue reading confirmed cached state."""
    coordinator = await _coordinator(hass)
    entities = await _platform_entities(hass, coordinator)
    switch = next(
        entity
        for entity in entities
        if entity.entity_description.protocol_key == "Opt_ECO"
    )
    set_option = AsyncMock()
    with patch.object(coordinator, "async_set_option", set_option):
        await switch.async_turn_on()
        await switch.async_turn_off()
    assert switch.is_on is False
    assert set_option.await_args_list == [
        ((STATE.device_id, "Opt_ECO", True), {}),
        ((STATE.device_id, "Opt_ECO", False), {}),
    ]
