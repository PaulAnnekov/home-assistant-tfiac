"""Dependency-free TFIAC UDP/XML protocol."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from .const import MAX_DATAGRAM_SIZE, OPTION_KEYS

VALID_MODES = frozenset({"heat", "selfFeel", "dehumi", "fan", "cool"})
VALID_FANS = {"auto": "Auto", "low": "Low", "medium": "Middle", "high": "High"}
VALID_SWINGS = {
    "off": ("off", "off"),
    "horizontal": ("on", "off"),
    "vertical": ("off", "on"),
    "both": ("on", "on"),
}
SEQUENCE_LENGTH = 7


class TfiacProtocolError(ValueError):
    """Raised when a datagram is not a valid TFIAC message."""


@dataclass(frozen=True, slots=True)
class TfiacState:
    """One confirmed TFIAC status response."""

    device_id: str
    name: str
    host: str
    power: bool
    mode: str
    target_temperature: float
    current_temperature: float
    outdoor_temperature: float | None
    fan_mode: str
    swing_mode: str
    error_code: str
    wifi_version: str | None
    half_degree: bool
    options: dict[str, bool]
    capabilities: frozenset[str]


def normalize_device_id(name: str) -> str:
    """Return a stable case-insensitive identity."""
    value = name.strip().casefold()
    if not value:
        raise TfiacProtocolError("DeviceName is empty")
    return value


def new_sequence() -> str:
    """Return the seven-digit sequence used by TFIAC messages."""
    return str(int(time.time() * 1000))[-7:]


def _required(fields: dict[str, str], key: str) -> str:
    if not (value := fields.get(key, "").strip()):
        raise TfiacProtocolError(f"Missing required field: {key}")
    return value


def _on_off(value: str, key: str) -> bool:
    if value == "on":
        return True
    if value == "off":
        return False
    raise TfiacProtocolError(f"Invalid {key}: {value}")


def _optional_float(value: str | None) -> float | None:
    if not value:
        return None
    try:
        result = float(value)
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def _parse_fields(payload: bytes) -> dict[str, str]:
    if len(payload) > MAX_DATAGRAM_SIZE:
        raise TfiacProtocolError("Datagram is too large")
    upper = payload.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise TfiacProtocolError("Unsafe XML declaration")
    try:
        # ElementTree remains dependency-free; declarations that enable entity
        # expansion are rejected above before parsing.
        root = ET.fromstring(payload)  # noqa: S314
    except ET.ParseError as error:
        raise TfiacProtocolError("Malformed XML") from error
    if root.tag != "msg" or root.attrib.get("msgid") != "statusUpdateMsg":
        raise TfiacProtocolError("Not a TFIAC status response")
    status = root.find("statusUpdateMsg")
    if status is None:
        raise TfiacProtocolError("Missing statusUpdateMsg body")
    return {child.tag: (child.text or "").strip() for child in status}


def parse_status(payload: bytes, host: str) -> TfiacState:
    """Parse and normalize one statusUpdateMsg datagram."""
    fields = _parse_fields(payload)
    name = _required(fields, "DeviceName")
    horizontal = _on_off(_required(fields, "WindDirection_H"), "WindDirection_H")
    vertical = _on_off(_required(fields, "WindDirection_V"), "WindDirection_V")
    swing = {
        (False, False): "off",
        (True, False): "horizontal",
        (False, True): "vertical",
        (True, True): "both",
    }[(horizontal, vertical)]
    fan = _required(fields, "WindSpeed").casefold()
    if fan == "middle":
        fan = "medium"
    options: dict[str, bool] = {}
    for key in OPTION_KEYS:
        if fields.get(key) == "on":
            options[key] = True
        elif fields.get(key) == "off":
            options[key] = False
    try:
        target = float(_required(fields, "SetTemp"))
        current = float(_required(fields, "IndoorTemp"))
    except ValueError as error:
        raise TfiacProtocolError("Invalid temperature") from error
    if not math.isfinite(target) or not math.isfinite(current):
        raise TfiacProtocolError("Invalid temperature")
    return TfiacState(
        device_id=normalize_device_id(name),
        name=name,
        host=host,
        power=_on_off(_required(fields, "TurnOn"), "TurnOn"),
        mode=_required(fields, "BaseMode"),
        target_temperature=target,
        current_temperature=current,
        outdoor_temperature=_optional_float(fields.get("OutdoorTemp")),
        fan_mode=fan,
        swing_mode=swing,
        error_code=fields.get("ErrorCode", "0"),
        wifi_version=fields.get("WifiVer") or None,
        half_degree=fields.get("Degree_Half") == "on",
        options=options,
        capabilities=frozenset(fields),
    )


def _message(message_id: str, sequence: str) -> tuple[ET.Element, ET.Element]:
    if len(sequence) != SEQUENCE_LENGTH or not sequence.isdecimal():
        raise TfiacProtocolError("Sequence must contain seven digits")
    root = ET.Element(
        "msg",
        {"msgid": message_id, "type": "Control", "seq": sequence},
    )
    return root, ET.SubElement(root, message_id)


def _serialize(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", short_empty_elements=False)


def build_status_request(sequence: str) -> bytes:
    """Build a device status request."""
    root, _body = _message("SyncStatusReq", sequence)
    return _serialize(root)


def _build_set_message(fields: tuple[tuple[str, str], ...], sequence: str) -> bytes:
    root, body = _message("SetMessage", sequence)
    for key, value in fields:
        ET.SubElement(body, key).text = value
    return _serialize(root)


def _format_temperature(value: float) -> str:
    if not math.isfinite(value):
        raise TfiacProtocolError("Temperature must be finite")
    return str(int(value)) if value.is_integer() else str(value)


def build_core_command(  # noqa: PLR0913
    state: TfiacState,
    *,
    sequence: str,
    power: bool | None = None,
    mode: str | None = None,
    target_temperature: float | None = None,
    fan_mode: str | None = None,
) -> bytes:
    """Build a full core-state command overlaid on confirmed state."""
    selected_power = state.power if power is None else power
    selected_mode = state.mode if mode is None else mode
    selected_temperature = (
        state.target_temperature
        if target_temperature is None
        else float(target_temperature)
    )
    selected_fan = state.fan_mode if fan_mode is None else fan_mode.casefold()
    if selected_mode not in VALID_MODES:
        raise TfiacProtocolError(f"Unsupported mode: {selected_mode}")
    if selected_fan not in VALID_FANS:
        raise TfiacProtocolError(f"Unsupported fan mode: {selected_fan}")
    return _build_set_message(
        (
            ("TurnOn", "on" if selected_power else "off"),
            ("BaseMode", selected_mode),
            ("SetTemp", _format_temperature(selected_temperature)),
            ("WindSpeed", VALID_FANS[selected_fan]),
        ),
        sequence,
    )


def build_swing_command(swing_mode: str, sequence: str) -> bytes:
    """Build a command containing both swing direction fields."""
    if swing_mode not in VALID_SWINGS:
        raise TfiacProtocolError(f"Unsupported swing mode: {swing_mode}")
    horizontal, vertical = VALID_SWINGS[swing_mode]
    return _build_set_message(
        (("WindDirection_H", horizontal), ("WindDirection_V", vertical)),
        sequence,
    )


def build_option_command(
    option_key: str,
    enabled: bool,  # noqa: FBT001
    sequence: str,
) -> bytes:
    """Build a command for one explicitly supported device option."""
    if option_key not in OPTION_KEYS:
        raise TfiacProtocolError(f"Unsupported option: {option_key}")
    return _build_set_message(
        ((option_key, "on" if enabled else "off"),),
        sequence,
    )
