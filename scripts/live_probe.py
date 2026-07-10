"""Read-only discovery and explicitly reversible live TFIAC validation."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

from custom_components.tfiac.api import (
    TfiacState,
    TfiacTransport,
    UdpTfiacTransport,
    build_core_command,
    build_option_command,
    build_swing_command,
    new_sequence,
)
from custom_components.tfiac.const import (
    COMMAND_TIMEOUT,
    CONFIRMATION_POLL_INTERVAL,
    OPTION_ANTI_MILDEW,
    OPTION_BEEP,
    OPTION_DISPLAY,
    OPTION_ECO,
    OPTION_HEALTH,
    OPTION_TURBO,
    RESPONSE_WINDOW,
)

if TYPE_CHECKING:
    from argparse import Namespace

VERIFIED_OPTIONS = (
    OPTION_ECO,
    OPTION_TURBO,
    OPTION_DISPLAY,
    OPTION_HEALTH,
    OPTION_ANTI_MILDEW,
    OPTION_BEEP,
)
MAX_TARGET_TEMPERATURE = 88

type StatePredicate = Callable[[TfiacState], bool]


class LiveProbeError(RuntimeError):
    """Raised when a live command is not confirmed."""


class LiveProbeRestorationError(LiveProbeError):
    """Raised when the initial control state could not be restored."""


@dataclass(frozen=True, slots=True)
class ExerciseResult:
    """Initial/final state and successfully confirmed exercise operations."""

    initial: TfiacState
    final: TfiacState
    operations: tuple[str, ...]


def _control_state(state: TfiacState) -> tuple[object, ...]:
    return (
        state.device_id,
        state.power,
        state.mode,
        state.target_temperature,
        state.fan_mode,
        state.swing_mode,
        state.options,
    )


async def _set_and_confirm(
    transport: TfiacTransport,
    host: str,
    payload: bytes,
    predicate: StatePredicate,
    label: str,
) -> TfiacState:
    await transport.async_send(host, payload, COMMAND_TIMEOUT)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + COMMAND_TIMEOUT
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise LiveProbeError(f"Command was not confirmed: {label}")
        try:
            confirmed = await transport.async_query(
                host,
                min(RESPONSE_WINDOW, remaining),
            )
        except TimeoutError:
            confirmed = None
        if confirmed is not None and predicate(confirmed):
            return confirmed
        await asyncio.sleep(min(CONFIRMATION_POLL_INTERVAL, remaining))


async def _restore_initial(
    transport: TfiacTransport,
    host: str,
    initial: TfiacState,
) -> tuple[TfiacState | None, list[str]]:
    errors: list[str] = []

    async def attempt(
        label: str,
        payload_factory: Callable[[TfiacState], bytes],
        predicate: StatePredicate,
    ) -> None:
        try:
            current = await transport.async_query(host, COMMAND_TIMEOUT)
            await _set_and_confirm(
                transport,
                host,
                payload_factory(current),
                predicate,
                label,
            )
        except BaseException as error:  # noqa: BLE001
            errors.append(f"{label}: {error}")

    await attempt(
        "restore core",
        lambda current: build_core_command(
            current,
            sequence=new_sequence(),
            power=current.power,
            mode=initial.mode,
            target_temperature=initial.target_temperature,
            fan_mode=initial.fan_mode,
        ),
        lambda state: (
            state.mode == initial.mode
            and state.target_temperature == initial.target_temperature
            and state.fan_mode == initial.fan_mode
        ),
    )
    await attempt(
        "restore swing",
        lambda _current: build_swing_command(initial.swing_mode, new_sequence()),
        lambda state: state.swing_mode == initial.swing_mode,
    )
    for option in VERIFIED_OPTIONS:
        if option not in initial.options:
            continue
        value = initial.options[option]
        await attempt(
            f"restore {option}",
            lambda _current, key=option, enabled=value: build_option_command(
                key,
                enabled,
                new_sequence(),
            ),
            lambda state, key=option, enabled=value: state.options.get(key) is enabled,
        )
    await attempt(
        "restore power",
        lambda current: build_core_command(
            current,
            sequence=new_sequence(),
            power=initial.power,
            mode=initial.mode,
            target_temperature=initial.target_temperature,
            fan_mode=initial.fan_mode,
        ),
        lambda state: (
            state.power is initial.power
            and state.mode == initial.mode
            and state.target_temperature == initial.target_temperature
            and state.fan_mode == initial.fan_mode
        ),
    )
    try:
        final = await transport.async_query(host, COMMAND_TIMEOUT)
    except BaseException as error:  # noqa: BLE001
        errors.append(f"final query: {error}")
        return None, errors
    if _control_state(final) != _control_state(initial):
        errors.append("final controllable state differs from initial state")
    return final, errors


async def async_exercise(
    transport: TfiacTransport,
    host: str,
) -> ExerciseResult:
    """Exercise supported controls and restore the exact control snapshot."""
    initial = await transport.async_query(host, COMMAND_TIMEOUT)
    current = initial
    operations: list[str] = []
    exercise_error: BaseException | None = None
    final: TfiacState | None = None
    restore_errors: list[str] = []
    try:
        alternate_mode = "cool" if initial.mode != "cool" else "heat"
        current = await _set_and_confirm(
            transport,
            host,
            build_core_command(
                current,
                sequence=new_sequence(),
                power=True,
                mode=alternate_mode,
            ),
            lambda state: state.power and state.mode == alternate_mode,
            f"mode {alternate_mode}",
        )
        operations.append(f"mode={alternate_mode}")

        alternate_temperature = (
            initial.target_temperature + 1
            if initial.target_temperature < MAX_TARGET_TEMPERATURE
            else initial.target_temperature - 1
        )
        current = await _set_and_confirm(
            transport,
            host,
            build_core_command(
                current,
                sequence=new_sequence(),
                target_temperature=alternate_temperature,
            ),
            lambda state: state.target_temperature == alternate_temperature,
            f"temperature {alternate_temperature}",
        )
        operations.append(f"target_temperature={alternate_temperature:g}")

        alternate_fan = "low" if initial.fan_mode != "low" else "high"
        current = await _set_and_confirm(
            transport,
            host,
            build_core_command(
                current,
                sequence=new_sequence(),
                fan_mode=alternate_fan,
            ),
            lambda state: state.fan_mode == alternate_fan,
            f"fan {alternate_fan}",
        )
        operations.append(f"fan={alternate_fan}")

        alternate_swing = (
            "horizontal" if initial.swing_mode != "horizontal" else "vertical"
        )
        current = await _set_and_confirm(
            transport,
            host,
            build_swing_command(alternate_swing, new_sequence()),
            lambda state: state.swing_mode == alternate_swing,
            f"swing {alternate_swing}",
        )
        operations.append(f"swing={alternate_swing}")

        for option in VERIFIED_OPTIONS:
            if option not in initial.options:
                continue
            alternate = not initial.options[option]
            current = await _set_and_confirm(
                transport,
                host,
                build_option_command(option, alternate, new_sequence()),
                lambda state, key=option, enabled=alternate: (
                    state.options.get(key) is enabled
                ),
                f"{option} {alternate}",
            )
            operations.append(f"{option}={'on' if alternate else 'off'}")
            current = await _set_and_confirm(
                transport,
                host,
                build_option_command(option, initial.options[option], new_sequence()),
                lambda state, key=option, enabled=initial.options[option]: (
                    state.options.get(key) is enabled
                ),
                f"{option} {initial.options[option]}",
            )
            operations.append(f"{option}={'on' if initial.options[option] else 'off'}")
    except BaseException as error:  # noqa: BLE001
        exercise_error = error
    finally:
        final, restore_errors = await _restore_initial(
            transport,
            host,
            initial,
        )
    if restore_errors:
        message = "; ".join(restore_errors)
        raise LiveProbeRestorationError(message) from exercise_error
    if exercise_error is not None:
        raise exercise_error
    if final is None:
        raise LiveProbeRestorationError("Final state is unavailable")
    return ExerciseResult(initial, final, tuple(operations))


def _state_dict(state: TfiacState) -> dict[str, object]:
    return {
        "device_id": state.device_id,
        "name": state.name,
        "host": state.host,
        "power": state.power,
        "mode": state.mode,
        "target_temperature": state.target_temperature,
        "current_temperature": state.current_temperature,
        "outdoor_temperature": state.outdoor_temperature,
        "fan_mode": state.fan_mode,
        "swing_mode": state.swing_mode,
        "error_code": state.error_code,
        "wifi_version": state.wifi_version,
        "half_degree": state.half_degree,
        "options": dict(sorted(state.options.items())),
        "capabilities": sorted(state.capabilities),
    }


def _print_state(label: str, state: TfiacState) -> None:
    print(f"{label}: {json.dumps(_state_dict(state), sort_keys=True)}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--broadcast", type=IPv4Address)
    target.add_argument("--host")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true")
    mode.add_argument("--exercise-and-restore", action="store_true")
    return parser


async def _async_main(args: Namespace) -> int:
    transport = UdpTfiacTransport()
    if args.broadcast is not None:
        if args.read_only or args.exercise_and_restore:
            raise LiveProbeError("Broadcast discovery does not accept a host mode")
        devices = await transport.async_scan({args.broadcast}, RESPONSE_WINDOW)
        for device_id in sorted(devices):
            _print_state("discovered", devices[device_id])
        return 0
    if not args.read_only and not args.exercise_and_restore:
        raise LiveProbeError("--host requires --read-only or --exercise-and-restore")
    if args.read_only:
        _print_state(
            "state",
            await transport.async_query(args.host, COMMAND_TIMEOUT),
        )
        return 0
    result = await async_exercise(transport, args.host)
    _print_state("initial", result.initial)
    for operation in result.operations:
        print(f"confirmed: {operation}")
    _print_state("restored", result.final)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run discovery, a read-only query, or explicit reversible exercise."""
    try:
        return asyncio.run(_async_main(_parser().parse_args(argv)))
    except (LiveProbeError, OSError, TimeoutError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
