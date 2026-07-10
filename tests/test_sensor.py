"""Tests for TFIAC sensor entities."""

from __future__ import annotations

from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfTemperature
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tfiac.api import TfiacState, parse_status
from custom_components.tfiac.const import CONF_KNOWN_DEVICES, DOMAIN
from custom_components.tfiac.coordinator import TfiacCoordinator
from custom_components.tfiac.sensor import TfiacSensor, async_setup_entry

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity import Entity

STATUS = Path("tests/fixtures/status.xml").read_bytes()
STATE = parse_status(STATUS, "192.0.2.42")


class _StateTransport:
    """Return the captured state during coordinator discovery."""

    async def async_scan(
        self,
        broadcasts: set[IPv4Address],
        timeout: float,
    ) -> dict[str, TfiacState]:
        """Return one device."""
        assert broadcasts
        assert timeout > 0
        return {STATE.device_id: STATE}


async def _broadcasts() -> set[IPv4Address]:
    return {IPv4Address("192.0.2.255")}


@pytest.fixture
async def coordinator(hass: HomeAssistant) -> TfiacCoordinator:
    """Return a coordinator containing the captured device."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    result = TfiacCoordinator(hass, entry, _StateTransport(), _broadcasts)
    await result.async_refresh()
    return result


async def _platform_entities(
    hass: HomeAssistant,
    coordinator: TfiacCoordinator,
) -> list[TfiacSensor]:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.runtime_data = coordinator
    entities: list[TfiacSensor] = []

    def add_entities(
        new_entities: Iterable[Entity],
        *,
        update_before_add: bool = False,
    ) -> None:
        del update_before_add
        entities.extend(
            entity for entity in new_entities if isinstance(entity, TfiacSensor)
        )

    await async_setup_entry(hass, entry, add_entities)
    return entities


async def test_sensor_metadata_and_values(
    hass: HomeAssistant,
    coordinator: TfiacCoordinator,
) -> None:
    """Outdoor temperature and diagnostic error preserve protocol semantics."""
    entities = await _platform_entities(hass, coordinator)
    sensors = {entity.entity_description.key: entity for entity in entities}
    outdoor = sensors["outdoor_temperature"]
    error = sensors["error_code"]
    assert outdoor.unique_id == "tac_test01_outdoor_temperature"
    assert outdoor.native_value == 37
    assert outdoor.native_unit_of_measurement == UnitOfTemperature.FAHRENHEIT
    assert outdoor.device_class is SensorDeviceClass.TEMPERATURE
    assert outdoor.state_class is SensorStateClass.MEASUREMENT
    assert error.native_value == "0"
    assert error.entity_category is EntityCategory.DIAGNOSTIC


async def test_offline_restored_device_creates_sensors(hass: HomeAssistant) -> None:
    """Persisted identity metadata recreates sensors without live state."""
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
    coordinator = TfiacCoordinator(hass, entry, _StateTransport(), _broadcasts)
    entities = await _platform_entities(hass, coordinator)
    assert {entity.entity_description.key for entity in entities} == {
        "outdoor_temperature",
        "error_code",
    }
    assert all(entity.native_value is None for entity in entities)


async def test_all_platforms_create_expected_entity_ids(hass: HomeAssistant) -> None:
    """Entity names combine the device identity with translated entity names."""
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
    with (
        patch(
            "custom_components.tfiac.UdpTfiacTransport",
            return_value=_StateTransport(),
        ),
        patch(
            "custom_components.tfiac.network.async_get_ipv4_broadcast_addresses",
            return_value={IPv4Address("192.0.2.255")},
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id) is True
        await hass.async_block_till_done()
        assert hass.states.get("sensor.tac_test01_outdoor_temperature") is not None
        assert hass.states.get("sensor.tac_test01_error_code") is not None
        assert hass.states.get("switch.tac_test01_eco") is not None
        assert hass.states.get("switch.tac_test01_beep") is not None
        assert await hass.config_entries.async_unload(entry.entry_id) is True
