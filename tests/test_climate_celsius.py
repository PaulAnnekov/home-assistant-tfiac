"""Celsius behaviour, end to end through the climate service."""

from __future__ import annotations

from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from xml.etree import ElementTree as ET

import pytest
from homeassistant.const import Platform
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import MockConfigEntry

from custom_components.tfiac.api import TfiacState, parse_status
from custom_components.tfiac.const import DOMAIN

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from homeassistant.core import HomeAssistant

ENTITY_ID = "climate.tac_test01"
STATE = parse_status(Path("tests/fixtures/status.xml").read_bytes(), "192.0.2.42")


class FakeAc:
    """Keep whole Fahrenheit degrees only, like the real unit."""

    def __init__(self) -> None:
        """Start at 70 °F."""
        self.state = replace(STATE, target_temperature=70.0, current_temperature=70.0)
        self.sent: list[str] = []

    async def async_scan(self, *_: object) -> dict[str, TfiacState]:
        """Return the only device."""
        return {self.state.device_id: self.state}

    async def async_query(self, *_: object) -> TfiacState:
        """Return the current state."""
        return self.state

    async def async_send(self, _host: str, payload: bytes, _timeout: float) -> None:
        """Drop the fraction of the requested temperature."""
        value = ET.fromstring(payload).findtext("SetMessage/SetTemp")
        assert value is not None
        self.sent.append(value)
        self.state = replace(self.state, target_temperature=float(int(float(value))))


@pytest.fixture
async def ac(
    hass: HomeAssistant, request: pytest.FixtureRequest
) -> AsyncGenerator[FakeAc]:
    """Set up the integration with a simulated AC and the given unit system."""
    hass.config.units = request.param
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    fake = FakeAc()
    with (
        patch("custom_components.tfiac.UdpTfiacTransport", return_value=fake),
        patch(
            "custom_components.tfiac.network.async_get_ipv4_broadcast_addresses",
            return_value={IPv4Address("192.0.2.255")},
        ),
        patch("custom_components.tfiac.PLATFORMS", [Platform.CLIMATE]),
        patch("custom_components.tfiac.coordinator.COMMAND_TIMEOUT", 0.3),
        patch("custom_components.tfiac.coordinator.CONFIRMATION_POLL_INTERVAL", 0.05),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield fake
        await hass.config_entries.async_unload(entry.entry_id)


async def _set(hass: HomeAssistant, value: float) -> dict[str, Any]:
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": ENTITY_ID, "temperature": value},
        blocking=True,
    )
    state = hass.states.get(ENTITY_ID)
    assert state is not None
    return dict(state.attributes)


@pytest.mark.usefixtures("ac")
@pytest.mark.parametrize("ac", [METRIC_SYSTEM], indirect=True)
async def test_celsius_shows_whole_degrees(hass: HomeAssistant) -> None:
    """Targets and limits are whole degrees; the reading keeps one decimal."""
    state = hass.states.get(ENTITY_ID)
    assert state is not None
    attrs = state.attributes
    assert (attrs["temperature"], attrs["current_temperature"]) == (21, 21.1)
    assert (attrs["min_temp"], attrs["max_temp"]) == (16, 31)
    assert attrs["target_temp_step"] == 1


@pytest.mark.parametrize("ac", [METRIC_SYSTEM], indirect=True)
@pytest.mark.parametrize("celsius", range(16, 32))
async def test_celsius_every_setting_is_confirmed(
    hass: HomeAssistant, ac: FakeAc, celsius: int
) -> None:
    """Every whole Celsius degree is sent as whole Fahrenheit and confirmed."""
    attrs = await _set(hass, celsius)
    assert attrs["temperature"] == celsius
    assert "." not in ac.sent[-1]


@pytest.mark.parametrize("ac", [US_CUSTOMARY_SYSTEM], indirect=True)
async def test_fahrenheit_is_unchanged(hass: HomeAssistant, ac: FakeAc) -> None:
    """Fahrenheit systems send the requested value as is."""
    attrs = await _set(hass, 71)
    assert attrs["temperature"] == 71
    assert ac.sent == ["71"]
