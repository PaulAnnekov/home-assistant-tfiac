"""Tests for the TFIAC UI configuration flow."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tfiac.api import parse_status
from custom_components.tfiac.const import CONF_KNOWN_DEVICES, DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

STATUS = Path("tests/fixtures/status.xml").read_bytes()
LIVE_STATE = parse_status(STATUS, "192.0.2.42")
STATE_A = replace(LIVE_STATE, device_id="tac_a", name="TAC_A")
STATE_B = replace(
    LIVE_STATE,
    device_id="tac_b",
    name="TAC_B",
    host="192.0.2.43",
)


async def test_user_flow_confirms_discovered_devices(hass: HomeAssistant) -> None:
    """The flow previews all devices and persists stable metadata only."""
    with patch(
        "custom_components.tfiac.config_flow._async_discover",
        return_value={"tac_a": STATE_A, "tac_b": STATE_B},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["devices"] == "TAC_A, TAC_B"
    with patch("custom_components.tfiac.async_setup_entry", return_value=True):
        created = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={},
        )
        await hass.async_block_till_done()
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert set(created["data"][CONF_KNOWN_DEVICES]) == {"tac_a", "tac_b"}
    assert "host" not in str(created["data"])


async def test_user_flow_reports_no_devices(hass: HomeAssistant) -> None:
    """An empty discovery remains on the user step with a useful error."""
    with patch(
        "custom_components.tfiac.config_flow._async_discover",
        return_value={},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "no_devices_found"}


async def test_user_flow_reports_transport_failure(hass: HomeAssistant) -> None:
    """Network failures are translated into a retryable form error."""
    with patch(
        "custom_components.tfiac.config_flow._async_discover",
        side_effect=TimeoutError,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_allows_only_one_network_entry(hass: HomeAssistant) -> None:
    """A second network-wide coordinator is rejected."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"
