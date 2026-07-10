"""Optional feature switches for TFIAC air conditioners."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription

from .const import (
    OPTION_ANTI_MILDEW,
    OPTION_BEEP,
    OPTION_DISPLAY,
    OPTION_ECO,
    OPTION_HEALTH,
    OPTION_TURBO,
)
from .entity import TfiacEntity, async_setup_dynamic_entities

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import TfiacConfigEntry, TfiacCoordinator


@dataclass(frozen=True, kw_only=True)
class TfiacSwitchEntityDescription(SwitchEntityDescription):
    """Describe one verified TFIAC SetMessage option."""

    protocol_key: str


SWITCHES = (
    TfiacSwitchEntityDescription(
        key="eco",
        translation_key="eco",
        protocol_key=OPTION_ECO,
    ),
    TfiacSwitchEntityDescription(
        key="turbo",
        translation_key="turbo",
        protocol_key=OPTION_TURBO,
    ),
    TfiacSwitchEntityDescription(
        key="display",
        translation_key="display",
        protocol_key=OPTION_DISPLAY,
    ),
    TfiacSwitchEntityDescription(
        key="health",
        translation_key="health",
        protocol_key=OPTION_HEALTH,
    ),
    TfiacSwitchEntityDescription(
        key="anti_mildew",
        translation_key="anti_mildew",
        protocol_key=OPTION_ANTI_MILDEW,
    ),
    TfiacSwitchEntityDescription(
        key="beep",
        translation_key="beep",
        protocol_key=OPTION_BEEP,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TfiacConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up supported switches for current and future devices."""
    coordinator = entry.runtime_data

    def create_entities(device_id: str) -> Iterable[TfiacSwitch]:
        capabilities = coordinator.data[device_id].capabilities
        return (
            TfiacSwitch(coordinator, device_id, description)
            for description in SWITCHES
            if description.protocol_key in capabilities
        )

    async_setup_dynamic_entities(
        hass,
        entry,
        async_add_entities,
        create_entities,
    )


class TfiacSwitch(TfiacEntity, SwitchEntity):
    """A capability-gated option backed by confirmed state."""

    entity_description: TfiacSwitchEntityDescription

    def __init__(
        self,
        coordinator: TfiacCoordinator,
        device_id: str,
        description: TfiacSwitchEntityDescription,
    ) -> None:
        """Initialize one optional switch."""
        super().__init__(coordinator, device_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the last confirmed option value."""
        state = self.device.state
        if state is None:
            return None
        return state.options.get(self.entity_description.protocol_key)

    async def async_turn_on(self, **kwargs: object) -> None:
        """Enable this option and wait for coordinator confirmation."""
        del kwargs
        await self.coordinator.async_set_option(
            self._device_id,
            self.entity_description.protocol_key,
            True,  # noqa: FBT003
        )

    async def async_turn_off(self, **kwargs: object) -> None:
        """Disable this option and wait for coordinator confirmation."""
        del kwargs
        await self.coordinator.async_set_option(
            self._device_id,
            self.entity_description.protocol_key,
            False,  # noqa: FBT003
        )
