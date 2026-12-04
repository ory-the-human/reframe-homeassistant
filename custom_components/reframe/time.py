"""When a kiosk frame's screen turns off for the night and on again."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from typing import Any, override

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeSettingEntity, async_add_frame_entities
from .settings import ALWAYS_ON, SCHEDULE, has_setting, known_settings, parse_schedule

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ReframeTimeDescription(TimeEntityDescription):
    """One end of the night: 0 when the screen turns off, 1 when it turns on."""

    exists_fn: Callable[[Frame], bool]
    end: int


TIMES = (
    ReframeTimeDescription(
        key="screen_off_at",
        translation_key="screen_off_at",
        entity_category=EntityCategory.CONFIG,
        exists_fn=has_setting(SCHEDULE),
        end=0,
    ),
    ReframeTimeDescription(
        key="screen_on_at",
        translation_key="screen_on_at",
        entity_category=EntityCategory.CONFIG,
        exists_fn=has_setting(SCHEDULE),
        end=1,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the night's two times to each kiosk frame."""
    coordinator = entry.runtime_data
    if not known_settings(coordinator.frame_settings, "schedule", (SCHEDULE,)):
        return

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> TimeEntity:
        return NightTime(coordinator, frame_id, description, SCHEDULE)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: TIMES, make)


class NightTime(ReframeSettingEntity, TimeEntity):
    """One end of the night, in the frame's time zone. While the night is off, reframe keeps the hours."""

    entity_description: ReframeTimeDescription

    @property
    @override
    def native_value(self) -> time:
        return time.fromisoformat(self.coordinator.night(self.frame_id)[self.entity_description.end])

    @override
    async def async_set_value(self, value: time) -> None:
        """Set this end of the night; a night that's off stays off, with the new hours kept."""
        night = list(self.coordinator.night(self.frame_id))
        night[self.entity_description.end] = value.strftime("%H:%M")
        if night[0] == night[1]:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="same_times")
        hours = "-".join(night)
        await self.async_set_setting(hours if parse_schedule(self.setting) else f"{ALWAYS_ON} {hours}")
