"""Sensor platform for TFIAC air conditioners."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature

from .entity import TfiacEntity, async_setup_dynamic_entities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import TfiacConfigEntry, TfiacCoordinator

SENSORS = (
    SensorEntityDescription(
        key="outdoor_temperature",
        translation_key="outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="error_code",
        translation_key="error_code",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TfiacConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors for current and future devices."""
    coordinator = entry.runtime_data
    async_setup_dynamic_entities(
        hass,
        entry,
        async_add_entities,
        lambda device_id: (
            TfiacSensor(coordinator, device_id, description) for description in SENSORS
        ),
    )


class TfiacSensor(TfiacEntity, SensorEntity):
    """A read-only value from confirmed TFIAC state."""

    entity_description: SensorEntityDescription

    def __init__(
        self,
        coordinator: TfiacCoordinator,
        device_id: str,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize one device sensor."""
        super().__init__(coordinator, device_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | str | None:
        """Return the last confirmed protocol value."""
        state = self.device.state
        if state is None:
            return None
        if self.entity_description.key == "outdoor_temperature":
            return state.outdoor_temperature
        return state.error_code
