"""Tests for the reversible live TFIAC validation harness."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from custom_components.tfiac.api import TfiacState, parse_status
from custom_components.tfiac.const import OPTION_KEYS
from scripts.live_probe import async_exercise

STATUS = Path("tests/fixtures/status.xml").read_bytes()
INITIAL = parse_status(STATUS, "192.0.2.42")


class _ExerciseTransport:
    """Apply real generated XML commands to an in-memory confirmed state."""

    def __init__(
        self,
        *,
        fail_at: int | None = None,
        confirmation_delay_queries: int = 0,
    ) -> None:
        """Initialize with captured state and an optional one-shot failure."""
        self.state = INITIAL
        self.fail_at = fail_at
        self.send_count = 0
        self.commands: list[dict[str, str]] = []
        self.confirmation_delay_queries = confirmation_delay_queries
        self.pending_fields: dict[str, str] | None = None
        self.pending_queries = 0

    async def async_query(self, host: str, timeout: float) -> TfiacState:
        """Return current confirmed state."""
        assert host == INITIAL.host
        assert timeout > 0
        if self.pending_fields is not None:
            if self.pending_queries:
                self.pending_queries -= 1
            else:
                self._apply(self.pending_fields)
                self.pending_fields = None
        return self.state

    async def async_send(self, host: str, payload: bytes, timeout: float) -> None:
        """Apply one SetMessage unless this is the injected failure."""
        assert host == INITIAL.host
        assert timeout > 0
        root = ET.fromstring(payload)
        body = root.find("SetMessage")
        assert body is not None
        fields = {child.tag: child.text or "" for child in body}
        self.commands.append(fields)
        self.send_count += 1
        if self.send_count == self.fail_at:
            self.fail_at = None
            raise RuntimeError("injected command failure")
        if self.confirmation_delay_queries:
            self.pending_fields = fields
            self.pending_queries = self.confirmation_delay_queries
            self.confirmation_delay_queries = 0
        else:
            self._apply(fields)

    def _apply(self, fields: dict[str, str]) -> None:
        state = self.state
        options = state.options.copy()
        for option in OPTION_KEYS & fields.keys():
            options[option] = fields[option] == "on"
        horizontal = fields.get(
            "WindDirection_H",
            "on" if state.swing_mode in {"horizontal", "both"} else "off",
        )
        vertical = fields.get(
            "WindDirection_V",
            "on" if state.swing_mode in {"vertical", "both"} else "off",
        )
        swing = {
            ("off", "off"): "off",
            ("on", "off"): "horizontal",
            ("off", "on"): "vertical",
            ("on", "on"): "both",
        }[(horizontal, vertical)]
        fan = fields.get("WindSpeed", state.fan_mode).casefold()
        if fan == "middle":
            fan = "medium"
        self.state = replace(
            state,
            power=fields.get("TurnOn", "on" if state.power else "off") == "on",
            mode=fields.get("BaseMode", state.mode),
            target_temperature=float(fields.get("SetTemp", state.target_temperature)),
            fan_mode=fan,
            swing_mode=swing,
            options=options,
        )


def _control_state(state: TfiacState) -> tuple[object, ...]:
    return (
        state.power,
        state.mode,
        state.target_temperature,
        state.fan_mode,
        state.swing_mode,
        state.options,
    )


async def test_exercise_changes_confirms_and_restores_every_control() -> None:
    """The success path tests both option directions and restores the snapshot."""
    transport = _ExerciseTransport()
    result = await async_exercise(transport, INITIAL.host)
    assert _control_state(result.initial) == _control_state(INITIAL)
    assert _control_state(result.final) == _control_state(INITIAL)
    for option in OPTION_KEYS:
        sent_values = {
            fields[option] for fields in transport.commands if option in fields
        }
        assert sent_values == {"on", "off"}
    mode_command = next(
        fields for fields in transport.commands if fields.get("BaseMode") == "cool"
    )
    assert mode_command["TurnOn"] == "on"
    assert any(fields.get("SetTemp") == "73" for fields in transport.commands)
    assert any(fields.get("WindSpeed") == "Low" for fields in transport.commands)
    assert any(fields.get("WindDirection_H") == "on" for fields in transport.commands)


async def test_exercise_restores_after_mid_run_failure() -> None:
    """A one-shot command failure still runs every restoration step."""
    transport = _ExerciseTransport(fail_at=4)
    with pytest.raises(RuntimeError, match="injected command failure"):
        await async_exercise(transport, INITIAL.host)
    assert _control_state(transport.state) == _control_state(INITIAL)
    for option, initial_value in INITIAL.options.items():
        last_value = next(
            fields[option]
            for fields in reversed(transport.commands)
            if option in fields
        )
        assert last_value == ("on" if initial_value else "off")
    last_core = next(
        fields for fields in reversed(transport.commands) if "TurnOn" in fields
    )
    assert last_core["TurnOn"] == "off"
    assert last_core["BaseMode"] == INITIAL.mode
    assert last_core["SetTemp"] == "72"
    assert last_core["WindSpeed"] == "Auto"


async def test_exercise_waits_for_delayed_device_confirmation() -> None:
    """Firmware that reports the old state once is polled until it settles."""
    transport = _ExerciseTransport(confirmation_delay_queries=1)
    result = await async_exercise(transport, INITIAL.host)
    assert _control_state(result.final) == _control_state(INITIAL)
