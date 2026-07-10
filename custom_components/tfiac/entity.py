"""Shared entity helpers for TFIAC platforms."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SIGNAL_ENTITIES_CHANGED
from .coordinator import TfiacCoordinator, TfiacDevice

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import TfiacConfigEntry

type EntityFactory = Callable[[str], Iterable[Entity]]


class TfiacEntity(CoordinatorEntity[TfiacCoordinator]):
    """Base entity tied to one stable TFIAC identity."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TfiacCoordinator,
        device_id: str,
        entity_suffix: str,
    ) -> None:
        """Initialize stable identity and coordinator context."""
        super().__init__(coordinator, context=device_id)
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{entity_suffix}"

    @property
    def device(self) -> TfiacDevice:
        """Return current runtime data for this identity."""
        return self.coordinator.data[self._device_id]

    @property
    def device_info(self) -> DeviceInfo:
        """Describe the physical AC shared by all its entities."""
        device = self.device
        return DeviceInfo(
            identifiers={(DOMAIN, device.device_id)},
            name=device.name,
            manufacturer="TFIAC",
            model="Wi-Fi air conditioner",
            sw_version=device.state.wifi_version if device.state else None,
        )

    @property
    def available(self) -> bool:
        """Require both coordinator health and a recently seen device."""
        return super().available and self.device.available


def async_setup_dynamic_entities(
    hass: HomeAssistant,
    entry: TfiacConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: EntityFactory,
) -> None:
    """Add current and later-discovered entities exactly once."""
    coordinator = entry.runtime_data
    known_unique_ids: set[str] = set()

    @callback
    def async_add_device(device_id: str) -> None:
        entities: list[Entity] = []
        for entity in factory(device_id):
            unique_id = entity.unique_id
            if unique_id is None or unique_id in known_unique_ids:
                continue
            known_unique_ids.add(unique_id)
            entities.append(entity)
        if entities:
            async_add_entities(entities)

    for device_id in coordinator.data:
        async_add_device(device_id)
    entry.async_on_unload(
        async_dispatcher_connect(
            hass,
            SIGNAL_ENTITIES_CHANGED,
            async_add_device,
        )
    )
