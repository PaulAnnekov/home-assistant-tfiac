"""Climate platform for TFIAC air conditioners."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from homeassistant.components.climate import ATTR_TEMPERATURE, ClimateEntity
from homeassistant.components.climate.const import (
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    SWING_BOTH,
    SWING_HORIZONTAL,
    SWING_OFF,
    SWING_VERTICAL,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import UnitOfTemperature

from .entity import TfiacEntity, async_setup_dynamic_entities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .api import TfiacState
    from .coordinator import TfiacConfigEntry, TfiacCoordinator

HVAC_TO_HA = {
    "heat": HVACMode.HEAT,
    "selfFeel": HVACMode.AUTO,
    "dehumi": HVACMode.DRY,
    "fan": HVACMode.FAN_ONLY,
    "cool": HVACMode.COOL,
}
HA_TO_HVAC = {value: key for key, value in HVAC_TO_HA.items()}
FAN_MODES = [FAN_AUTO, FAN_LOW, FAN_MEDIUM, FAN_HIGH]
SWING_MODES = [SWING_OFF, SWING_HORIZONTAL, SWING_VERTICAL, SWING_BOTH]

MIN_TEMPERATURE = 61.0
MAX_TEMPERATURE = 88.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TfiacConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up climate entities for current and future devices."""
    coordinator = entry.runtime_data
    async_setup_dynamic_entities(
        hass,
        entry,
        async_add_entities,
        lambda device_id: (TfiacClimate(coordinator, device_id),),
    )


class TfiacClimate(TfiacEntity, ClimateEntity):
    """Climate controls backed only by confirmed coordinator state."""

    _attr_name = None
    _attr_temperature_unit = UnitOfTemperature.FAHRENHEIT
    _attr_min_temp = MIN_TEMPERATURE
    _attr_max_temp = MAX_TEMPERATURE
    _attr_hvac_modes: ClassVar[list[HVACMode]] = [HVACMode.OFF, *HVAC_TO_HA.values()]
    _attr_fan_modes: ClassVar[list[str]] = FAN_MODES
    _attr_swing_modes: ClassVar[list[str]] = SWING_MODES
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: TfiacCoordinator, device_id: str) -> None:
        """Initialize the primary climate entity."""
        super().__init__(coordinator, device_id, "climate")

    @property
    def _state(self) -> TfiacState | None:
        return self.device.state

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Expose the current DHCP address for diagnostics."""
        return {"host": self.device.host} if self.device.host else None

    @property
    def current_temperature(self) -> float | None:
        """Return the last confirmed indoor temperature."""
        return self._state.current_temperature if self._state else None

    @property
    def target_temperature(self) -> float | None:
        """Return the last confirmed target temperature."""
        return self._state.target_temperature if self._state else None

    @property
    def target_temperature_step(self) -> float:
        """Return whole- or half-degree support reported by the device."""
        return 0.5 if self._state and self._state.half_degree else 1.0

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Map the confirmed protocol power and mode to Home Assistant."""
        if self._state is None:
            return None
        if not self._state.power:
            return HVACMode.OFF
        return HVAC_TO_HA.get(self._state.mode)

    @property
    def fan_mode(self) -> str | None:
        """Return the normalized confirmed fan mode."""
        return self._state.fan_mode if self._state else None

    @property
    def swing_mode(self) -> str | None:
        """Return the normalized confirmed swing mode."""
        return self._state.swing_mode if self._state else None

    async def async_set_temperature(self, **kwargs: float) -> None:
        """Set the target temperature through confirmed coordinator control."""
        temperature = float(kwargs[ATTR_TEMPERATURE])
        await self.coordinator.async_set_core(
            self._device_id,
            target_temperature=temperature,
        )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set power and protocol mode."""
        if hvac_mode is HVACMode.OFF:
            await self.coordinator.async_set_core(self._device_id, power=False)
            return
        await self.coordinator.async_set_core(
            self._device_id,
            power=True,
            mode=HA_TO_HVAC[hvac_mode],
        )

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set the normalized fan mode."""
        await self.coordinator.async_set_core(
            self._device_id,
            fan_mode=fan_mode.casefold(),
        )

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set the normalized swing mode."""
        await self.coordinator.async_set_swing(self._device_id, swing_mode)

    async def async_turn_on(self) -> None:
        """Turn the AC on without changing its last confirmed core settings."""
        await self.coordinator.async_set_core(self._device_id, power=True)

    async def async_turn_off(self) -> None:
        """Turn the AC off without changing its last confirmed core settings."""
        await self.coordinator.async_set_core(self._device_id, power=False)
