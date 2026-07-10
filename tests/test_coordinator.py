"""Tests for multi-device TFIAC coordination and confirmed commands."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tfiac.api import TfiacState, parse_status
from custom_components.tfiac.const import SIGNAL_ENTITIES_CHANGED
from custom_components.tfiac.coordinator import TfiacCommandError, TfiacCoordinator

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


class FakeTransport:
    """In-memory implementation of the understood transport contract."""

    def __init__(self) -> None:
        """Initialize configurable results and command observations."""
        self.scan_result: dict[str, TfiacState] = {}
        self.query_result: TfiacState | BaseException | None = None
        self.query_results: list[TfiacState | BaseException] = []
        self.send_error: BaseException | None = None
        self.sent_hosts: list[str] = []
        self.sent_payloads: list[bytes] = []
        self.commands_in_flight = 0
        self.max_commands_in_flight = 0

    async def async_scan(
        self,
        broadcasts: set[IPv4Address],
        timeout: float,
    ) -> dict[str, TfiacState]:
        """Return the configured discovery snapshot."""
        assert broadcasts == {IPv4Address("192.0.2.255")}
        assert timeout > 0
        return self.scan_result.copy()

    async def async_send(self, host: str, payload: bytes, timeout: float) -> None:
        """Record one command and optionally fail it."""
        assert timeout > 0
        self.sent_hosts.append(host)
        self.sent_payloads.append(payload)
        self.commands_in_flight += 1
        self.max_commands_in_flight = max(
            self.max_commands_in_flight,
            self.commands_in_flight,
        )
        await asyncio.sleep(0)
        if self.send_error is not None:
            self.commands_in_flight -= 1
            raise self.send_error

    async def async_query(self, host: str, timeout: float) -> TfiacState:
        """Return a configured confirmation and finish one command cycle."""
        assert host in self.sent_hosts
        assert timeout > 0
        await asyncio.sleep(0)
        result = self.query_results.pop(0) if self.query_results else self.query_result
        if not self.query_results:
            self.commands_in_flight -= 1
        if isinstance(result, BaseException):
            raise result
        assert result is not None
        return result


async def _broadcasts() -> set[IPv4Address]:
    return {IPv4Address("192.0.2.255")}


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return a registered empty TFIAC config entry."""
    config_entry = MockConfigEntry(domain="tfiac", data={})
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
def fake_transport() -> FakeTransport:
    """Return a fresh transport double."""
    return FakeTransport()


def _coordinator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: FakeTransport,
) -> TfiacCoordinator:
    return TfiacCoordinator(hass, entry, transport, _broadcasts)


async def test_discovers_multiple_devices_and_persists(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """One network entry owns and persists every discovered identity."""
    fake_transport.scan_result = {"tac_a": STATE_A, "tac_b": STATE_B}
    coordinator = _coordinator(hass, entry, fake_transport)
    await coordinator.async_refresh()
    assert set(coordinator.data) == {"tac_a", "tac_b"}
    assert entry.data["known_devices"]["tac_a"]["name"] == "TAC_A"


async def test_offline_startup_restores_persisted_capabilities(
    hass: HomeAssistant,
    fake_transport: FakeTransport,
) -> None:
    """Entities can be recreated before an offline AC answers."""
    entry = MockConfigEntry(
        domain="tfiac",
        data={
            "known_devices": {"tac_a": {"name": "TAC_A", "capabilities": ["Opt_ECO"]}}
        },
    )
    entry.add_to_hass(hass)
    coordinator = _coordinator(hass, entry, fake_transport)
    device = coordinator.data["tac_a"]
    assert device.capabilities == frozenset({"Opt_ECO"})
    assert device.available is False
    assert device.state is None


async def test_device_unavailable_after_three_misses(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """Availability tolerates two missed scans and changes on the third."""
    fake_transport.scan_result = {"tac_a": STATE_A}
    coordinator = _coordinator(hass, entry, fake_transport)
    await coordinator.async_refresh()
    fake_transport.scan_result = {}
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data["tac_a"].available is True
    await coordinator.async_refresh()
    assert coordinator.data["tac_a"].available is False


async def test_ip_change_preserves_identity(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """A DHCP address change updates the same logical device."""
    coordinator = _coordinator(hass, entry, fake_transport)
    fake_transport.scan_result = {"tac_a": STATE_A}
    await coordinator.async_refresh()
    fake_transport.scan_result = {"tac_a": replace(STATE_A, host="192.0.2.99")}
    await coordinator.async_refresh()
    assert list(coordinator.data) == ["tac_a"]
    assert coordinator.data["tac_a"].host == "192.0.2.99"


async def test_duplicate_identity_is_ignored_and_warned_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Two hosts claiming one identity cannot replace each other in one scan."""
    fake_transport.scan_result = {
        "first": STATE_A,
        "collision": replace(STATE_A, host="192.0.2.99"),
    }
    coordinator = _coordinator(hass, entry, fake_transport)
    with caplog.at_level(logging.WARNING):
        await coordinator.async_refresh()
        await coordinator.async_refresh()
    assert coordinator.data["tac_a"].host == STATE_A.host
    warnings = [
        item
        for item in caplog.messages
        if "Duplicate TFIAC device identity tac_a" in item
    ]
    assert len(warnings) == 1


async def test_capability_expansion_dispatches_entity_signal(
    hass: HomeAssistant,
    fake_transport: FakeTransport,
) -> None:
    """Newly observed capabilities notify loaded entity platforms."""
    entry = MockConfigEntry(
        domain="tfiac",
        data={
            "known_devices": {"tac_a": {"name": "TAC_A", "capabilities": ["Opt_ECO"]}}
        },
    )
    entry.add_to_hass(hass)
    seen: list[str] = []
    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_ENTITIES_CHANGED, seen.append)
    )
    fake_transport.scan_result = {
        "tac_a": replace(
            STATE_A,
            capabilities=frozenset({"Opt_ECO", "Opt_display"}),
        )
    }
    coordinator = _coordinator(hass, entry, fake_transport)
    await coordinator.async_refresh()
    assert seen == ["tac_a"]
    assert coordinator.data["tac_a"].capabilities == frozenset(
        {"Opt_ECO", "Opt_display"}
    )


async def test_new_device_is_public_before_entity_signal(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """Dynamic platform callbacks can access a newly signaled device immediately."""
    fake_transport.scan_result = {"tac_a": STATE_A}
    coordinator = _coordinator(hass, entry, fake_transport)
    await coordinator.async_refresh()
    seen_names: list[str] = []

    @callback
    def record_name(device_id: str) -> None:
        seen_names.append(coordinator.data[device_id].name)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_ENTITIES_CHANGED, record_name)
    )
    fake_transport.scan_result = {"tac_a": STATE_A, "tac_b": STATE_B}
    await coordinator.async_refresh()
    assert seen_names == ["TAC_B"]


async def _ready_coordinator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> TfiacCoordinator:
    fake_transport.scan_result = {"tac_a": STATE_A}
    coordinator = _coordinator(hass, entry, fake_transport)
    await coordinator.async_refresh()
    return coordinator


async def test_command_is_confirmed(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """Only the post-command confirmed state updates coordinator data."""
    coordinator = await _ready_coordinator(hass, entry, fake_transport)
    fake_transport.query_result = replace(STATE_A, power=True, mode="cool")
    await coordinator.async_set_core("tac_a", power=True, mode="cool")
    assert coordinator.data["tac_a"].state is not None
    assert coordinator.data["tac_a"].state.power is True
    assert fake_transport.sent_hosts == [STATE_A.host]


@pytest.mark.parametrize("failure", [TimeoutError(), TimeoutError("query")])
async def test_command_timeout_keeps_cached_state(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
    failure: TimeoutError,
) -> None:
    """Transport timeouts surface as translated errors without optimistic state."""
    coordinator = await _ready_coordinator(hass, entry, fake_transport)
    if failure.args:
        fake_transport.query_result = failure
    else:
        fake_transport.send_error = failure
    with pytest.raises(TfiacCommandError):
        await coordinator.async_set_core("tac_a", power=True)
    assert coordinator.data["tac_a"].state == STATE_A


async def test_confirmation_mismatch_keeps_cached_state(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An acknowledgement without the requested state is a failed command."""
    monkeypatch.setattr("custom_components.tfiac.coordinator.COMMAND_TIMEOUT", 0.01)
    monkeypatch.setattr(
        "custom_components.tfiac.coordinator.CONFIRMATION_POLL_INTERVAL",
        0.001,
    )
    coordinator = await _ready_coordinator(hass, entry, fake_transport)
    fake_transport.query_result = STATE_A
    with pytest.raises(TfiacCommandError):
        await coordinator.async_set_core("tac_a", power=True)
    assert coordinator.data["tac_a"].state == STATE_A


async def test_command_waits_for_delayed_confirmation(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """Firmware may report its previous state before a command settles."""
    coordinator = await _ready_coordinator(hass, entry, fake_transport)
    confirmed = replace(STATE_A, power=True)
    fake_transport.query_results = [STATE_A, confirmed]
    await coordinator.async_set_core("tac_a", power=True)
    assert coordinator.data["tac_a"].state == confirmed


async def test_per_device_command_lock_serializes_operations(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_transport: FakeTransport,
) -> None:
    """Concurrent commands for one device never overlap on the wire."""
    coordinator = await _ready_coordinator(hass, entry, fake_transport)
    fake_transport.query_result = replace(STATE_A, power=True)
    await asyncio.gather(
        coordinator.async_set_core("tac_a", power=True),
        coordinator.async_set_core("tac_a", power=True),
    )
    assert fake_transport.max_commands_in_flight == 1
