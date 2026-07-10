"""Multi-device coordinator for TFIAC."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import (
    TfiacProtocolError,
    TfiacState,
    TfiacTransport,
    build_core_command,
    build_option_command,
    build_swing_command,
    new_sequence,
)
from .const import (
    COMMAND_TIMEOUT,
    CONF_KNOWN_DEVICES,
    CONFIRMATION_POLL_INTERVAL,
    DOMAIN,
    MAX_MISSED_SCANS,
    NAME,
    RESPONSE_WINDOW,
    SIGNAL_ENTITIES_CHANGED,
    UPDATE_INTERVAL,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

type BroadcastProvider = Callable[[], Awaitable[set[IPv4Address]]]
type StatePredicate = Callable[[TfiacState], bool]

_LOGGER = logging.getLogger(__name__)


class TfiacCommandError(HomeAssistantError):
    """Raised when a command is not confirmed by the AC."""


@dataclass(slots=True)
class TfiacDevice:
    """Runtime state and availability for one known AC."""

    device_id: str
    name: str
    capabilities: frozenset[str]
    state: TfiacState | None = None
    host: str | None = None
    missed_scans: int = 0
    available: bool = False
    command_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class TfiacCoordinator(DataUpdateCoordinator[dict[str, TfiacDevice]]):
    """Discover, retain, and control every TFIAC device on the network."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        transport: TfiacTransport,
        broadcast_provider: BroadcastProvider,
    ) -> None:
        """Restore known identities and initialize polling."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=NAME,
            update_interval=UPDATE_INTERVAL,
        )
        self._entry = entry
        self._transport = transport
        self._broadcast_provider = broadcast_provider
        self._warned_duplicate_ids: set[str] = set()
        self._devices = self._restore_devices(entry.data.get(CONF_KNOWN_DEVICES))
        self.data = self._devices.copy()

    @staticmethod
    def _restore_devices(raw: object) -> dict[str, TfiacDevice]:
        if not isinstance(raw, Mapping):
            return {}
        devices: dict[str, TfiacDevice] = {}
        for device_id, metadata in raw.items():
            if not isinstance(device_id, str) or not isinstance(metadata, Mapping):
                continue
            name = metadata.get("name")
            capabilities = metadata.get("capabilities", [])
            if not isinstance(name, str) or not isinstance(capabilities, list):
                continue
            devices[device_id] = TfiacDevice(
                device_id=device_id,
                name=name,
                capabilities=frozenset(
                    capability
                    for capability in capabilities
                    if isinstance(capability, str)
                ),
            )
        return devices

    def _serialized_devices(self) -> dict[str, dict[str, object]]:
        return {
            device_id: {
                "name": device.name,
                "capabilities": sorted(device.capabilities),
            }
            for device_id, device in sorted(self._devices.items())
        }

    def _persist_devices(self) -> None:
        serialized = self._serialized_devices()
        if self._entry.data.get(CONF_KNOWN_DEVICES) == serialized:
            return
        self.hass.config_entries.async_update_entry(
            self._entry,
            data={**self._entry.data, CONF_KNOWN_DEVICES: serialized},
        )

    def _apply_state(self, state: TfiacState) -> bool:
        device = self._devices.get(state.device_id)
        if device is None:
            device = self._devices[state.device_id] = TfiacDevice(
                device_id=state.device_id,
                name=state.name,
                capabilities=state.capabilities,
            )
            entities_changed = True
        else:
            expanded = state.capabilities - device.capabilities
            device.capabilities |= state.capabilities
            device.name = state.name
            entities_changed = bool(expanded)
        device.state = state
        device.host = state.host
        device.missed_scans = 0
        device.available = True
        return entities_changed

    async def _async_update_data(self) -> dict[str, TfiacDevice]:
        broadcasts = await self._broadcast_provider()
        states = await self._transport.async_scan(broadcasts, RESPONSE_WINDOW)
        for device in self._devices.values():
            device.missed_scans += 1
            if device.available:
                device.available = device.missed_scans < MAX_MISSED_SCANS
        seen: set[str] = set()
        entity_changes: list[str] = []
        for state in states.values():
            if state.device_id in seen:
                if state.device_id not in self._warned_duplicate_ids:
                    _LOGGER.warning(
                        "Duplicate TFIAC device identity %s discovered; "
                        "keeping the first response",
                        state.device_id,
                    )
                    self._warned_duplicate_ids.add(state.device_id)
                continue
            seen.add(state.device_id)
            if self._apply_state(state):
                entity_changes.append(state.device_id)
        snapshot = self._devices.copy()
        self.data = snapshot
        self._persist_devices()
        for device_id in entity_changes:
            async_dispatcher_send(
                self.hass,
                SIGNAL_ENTITIES_CHANGED,
                device_id,
            )
        return snapshot

    def _command_error(self, device: TfiacDevice) -> TfiacCommandError:
        return TfiacCommandError(
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"device": device.name},
        )

    def _require_ready_device(self, device_id: str) -> TfiacDevice:
        device = self._devices.get(device_id)
        if device is None or device.state is None or device.host is None:
            fallback = device or TfiacDevice(
                device_id=device_id,
                name=device_id,
                capabilities=frozenset(),
            )
            raise self._command_error(fallback)
        return device

    async def _async_execute(
        self,
        device: TfiacDevice,
        payload: bytes,
        predicate: StatePredicate,
    ) -> None:
        host = device.host
        if host is None:
            raise self._command_error(device)
        try:
            await self._transport.async_send(host, payload, COMMAND_TIMEOUT)
        except (TimeoutError, TfiacProtocolError) as error:
            raise self._command_error(device) from error
        loop = asyncio.get_running_loop()
        deadline = loop.time() + COMMAND_TIMEOUT
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise self._command_error(device)
            try:
                confirmed = await self._transport.async_query(
                    host,
                    min(RESPONSE_WINDOW, remaining),
                )
            except (TimeoutError, TfiacProtocolError) as error:
                raise self._command_error(device) from error
            if confirmed.device_id == device.device_id and predicate(confirmed):
                break
            await asyncio.sleep(min(CONFIRMATION_POLL_INTERVAL, remaining))
        entities_changed = self._apply_state(confirmed)
        self._persist_devices()
        self.async_set_updated_data(self._devices.copy())
        if entities_changed:
            async_dispatcher_send(
                self.hass,
                SIGNAL_ENTITIES_CHANGED,
                device.device_id,
            )

    async def async_set_core(
        self,
        device_id: str,
        *,
        power: bool | None = None,
        mode: str | None = None,
        target_temperature: float | None = None,
        fan_mode: str | None = None,
    ) -> None:
        """Set core climate state and retain only confirmed results."""
        device = self._require_ready_device(device_id)
        async with device.command_lock:
            state = device.state
            assert state is not None  # noqa: S101
            payload = build_core_command(
                state,
                sequence=new_sequence(),
                power=power,
                mode=mode,
                target_temperature=target_temperature,
                fan_mode=fan_mode,
            )
            await self._async_execute(
                device,
                payload,
                lambda confirmed: (
                    (power is None or confirmed.power is power)
                    and (mode is None or confirmed.mode == mode)
                    and (
                        target_temperature is None
                        or confirmed.target_temperature == target_temperature
                    )
                    and (fan_mode is None or confirmed.fan_mode == fan_mode)
                ),
            )

    async def async_set_swing(self, device_id: str, swing_mode: str) -> None:
        """Set swing mode and retain only a confirmed result."""
        device = self._require_ready_device(device_id)
        async with device.command_lock:
            await self._async_execute(
                device,
                build_swing_command(swing_mode, new_sequence()),
                lambda confirmed: confirmed.swing_mode == swing_mode,
            )

    async def async_set_option(
        self,
        device_id: str,
        option_key: str,
        enabled: bool,  # noqa: FBT001
    ) -> None:
        """Set one optional feature and retain only a confirmed result."""
        device = self._require_ready_device(device_id)
        async with device.command_lock:
            await self._async_execute(
                device,
                build_option_command(option_key, enabled, new_sequence()),
                lambda confirmed: confirmed.options.get(option_key) is enabled,
            )


type TfiacConfigEntry = ConfigEntry[TfiacCoordinator]
