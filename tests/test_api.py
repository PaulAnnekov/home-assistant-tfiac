"""Tests for the dependency-free TFIAC protocol layer."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from custom_components.tfiac.api import (
    TfiacProtocolError,
    build_core_command,
    build_option_command,
    build_status_request,
    build_swing_command,
    normalize_device_id,
    parse_status,
)
from custom_components.tfiac.const import MAX_DATAGRAM_SIZE

STATUS = Path("tests/fixtures/status.xml").read_bytes()


def test_parse_synthetic_status() -> None:
    """A synthetic device response is normalized without losing capabilities."""
    state = parse_status(STATUS, "192.0.2.42")
    assert state.device_id == "tac_test01"
    assert state.name == "TAC_TEST01"
    assert state.host == "192.0.2.42"
    assert state.power is False
    assert state.mode == "cool"
    assert state.target_temperature == 72
    assert state.current_temperature == 74
    assert state.outdoor_temperature == 86
    assert state.fan_mode == "auto"
    assert state.swing_mode == "off"
    assert state.error_code == "0"
    assert state.wifi_version == "1"
    assert state.options["Opt_display"] is True
    assert state.options["Opt_ECO"] is False


def test_invalid_optional_value_does_not_discard_status() -> None:
    """One unknown optional value must not make the entire device unavailable."""
    payload = STATUS.replace(b"<Opt_ECO>off</Opt_ECO>", b"<Opt_ECO>unknown</Opt_ECO>")
    state = parse_status(payload, "192.0.2.42")
    assert state.device_id == "tac_test01"
    assert "Opt_ECO" not in state.options
    assert "Opt_ECO" in state.capabilities


@pytest.mark.parametrize(
    "payload",
    [
        b"not xml",
        b"<!DOCTYPE msg><msg />",
        b'<msg msgid="other"><statusUpdateMsg /></msg>',
        b'<msg msgid="statusUpdateMsg"><statusUpdateMsg /></msg>',
    ],
)
def test_reject_invalid_status(payload: bytes) -> None:
    """Malformed, unsafe, unrelated, and incomplete packets are rejected."""
    with pytest.raises(TfiacProtocolError):
        parse_status(payload, "192.0.2.1")


def test_build_messages() -> None:
    """Commands use the wire names and spellings expected by the AC."""
    state = parse_status(STATUS, "192.0.2.42")
    status = ET.fromstring(build_status_request("1234567"))
    core = ET.fromstring(
        build_core_command(
            state,
            sequence="1234567",
            power=True,
            mode="cool",
            target_temperature=72,
            fan_mode="high",
        )
    )
    swing = ET.fromstring(build_swing_command("both", "1234567"))
    option = ET.fromstring(build_option_command("Opt_ECO", True, "1234567"))
    assert status.attrib["msgid"] == "SyncStatusReq"
    assert core.findtext("SetMessage/TurnOn") == "on"
    assert core.findtext("SetMessage/BaseMode") == "cool"
    assert core.findtext("SetMessage/SetTemp") == "72"
    assert core.findtext("SetMessage/WindSpeed") == "High"
    assert swing.findtext("SetMessage/WindDirection_H") == "on"
    assert swing.findtext("SetMessage/WindDirection_V") == "on"
    assert option.findtext("SetMessage/Opt_ECO") == "on"


def test_normalize_device_id() -> None:
    """Device identity is stable across whitespace and case changes."""
    assert normalize_device_id(" TAC_TEST01 ") == "tac_test01"


def test_optional_outdoor_temperature_is_tolerant() -> None:
    """Missing, malformed, and non-finite optional telemetry stays optional."""
    missing = STATUS.replace(b"<OutdoorTemp>86</OutdoorTemp>", b"")
    malformed = STATUS.replace(
        b"<OutdoorTemp>86</OutdoorTemp>",
        b"<OutdoorTemp>unknown</OutdoorTemp>",
    )
    non_finite = STATUS.replace(
        b"<OutdoorTemp>86</OutdoorTemp>",
        b"<OutdoorTemp>nan</OutdoorTemp>",
    )
    assert parse_status(missing, "192.0.2.1").outdoor_temperature is None
    assert parse_status(malformed, "192.0.2.1").outdoor_temperature is None
    assert parse_status(non_finite, "192.0.2.1").outdoor_temperature is None


def test_middle_fan_spelling_is_normalized() -> None:
    """The protocol's Middle spelling maps to HA's medium fan mode."""
    payload = STATUS.replace(
        b"<WindSpeed>Auto</WindSpeed>",
        b"<WindSpeed>Middle</WindSpeed>",
    )
    assert parse_status(payload, "192.0.2.1").fan_mode == "medium"


@pytest.mark.parametrize(
    "payload",
    [
        b'<msg msgid="statusUpdateMsg"></msg>',
        STATUS.replace(b"<TurnOn>off</TurnOn>", b"<TurnOn>maybe</TurnOn>"),
        STATUS.replace(b"<SetTemp>72</SetTemp>", b"<SetTemp>unknown</SetTemp>"),
        STATUS.replace(b"<IndoorTemp>74</IndoorTemp>", b"<IndoorTemp>nan</IndoorTemp>"),
        b"x" * (MAX_DATAGRAM_SIZE + 1),
    ],
)
def test_reject_additional_invalid_status_boundaries(payload: bytes) -> None:
    """Required fields, finite temperatures, and datagram limits are enforced."""
    with pytest.raises(TfiacProtocolError):
        parse_status(payload, "192.0.2.1")


def test_reject_empty_device_identity() -> None:
    """An empty protocol identity cannot become a Home Assistant unique ID."""
    with pytest.raises(TfiacProtocolError):
        normalize_device_id("  ")


def test_reject_invalid_builder_inputs() -> None:
    """Message builders reject values outside the verified wire vocabulary."""
    state = parse_status(STATUS, "192.0.2.42")
    invalid_builders = (
        lambda: build_status_request("short"),
        lambda: build_core_command(state, sequence="1234567", mode="invalid"),
        lambda: build_core_command(state, sequence="1234567", fan_mode="invalid"),
        lambda: build_core_command(
            state,
            sequence="1234567",
            target_temperature=float("inf"),
        ),
        lambda: build_swing_command("invalid", "1234567"),
        lambda: build_option_command("unknown", True, "1234567"),
    )
    for builder in invalid_builders:
        with pytest.raises(TfiacProtocolError):
            builder()
