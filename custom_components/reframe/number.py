"""A kiosk frame's screen brightness."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, async_add_frame_entities
from .switch import brightness_reported, brightness_set, has_brightness

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ReframeNumberDescription(NumberEntityDescription):
    """A frame number."""

    exists_fn: Callable[[Frame], bool]


BRIGHTNESS = ReframeNumberDescription(
    key="brightness",
    translation_key="brightness",
    native_min_value=1,
    native_max_value=100,
    native_step=1,
    native_unit_of_measurement=PERCENTAGE,
    mode=NumberMode.SLIDER,
    exists_fn=has_brightness,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a brightness control to each frame that takes one."""

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> NumberEntity:
        return BrightnessNumber(coordinator, frame_id, description)

    async_add_frame_entities(entry.runtime_data, entry, async_add_entities, lambda _: (BRIGHTNESS,), make)


class BrightnessNumber(ReframeFrameEntity, NumberEntity):
    """The brightness reframe sets; while it sets none, the frame's own as last reported."""

    @property
    @override
    def native_value(self) -> int | None:
        value = brightness_set(self.frame)
        return value if value is not None else brightness_reported(self.frame)

    @override
    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(
                self.frame_id, {"settings": {"screen_brightness": round(value)}}
            )
        )
