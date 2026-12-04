"""Buttons: sync now on the server; screenshot, reboot and back to the schedule on kiosk frames."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import ReframeClient
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import (
    Frame,
    ReframeFrameEntity,
    ReframeServerEntity,
    async_add_frame_entities,
    hand_control,
    has_agent,
)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ReframeFrameButtonDescription(ButtonEntityDescription):
    """A frame button."""

    exists_fn: Callable[[Frame], bool]
    press_fn: Callable[[ReframeClient, str], Coroutine[Any, Any, Any]]


FRAME_BUTTONS = (
    ReframeFrameButtonDescription(
        key="screenshot",
        translation_key="screenshot",
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=has_agent,
        press_fn=lambda client, frame_id: client.screenshot(frame_id),
    ),
    ReframeFrameButtonDescription(
        key="reboot",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        exists_fn=has_agent,
        press_fn=lambda client, frame_id: client.reboot(frame_id),
    ),
    ReframeFrameButtonDescription(
        key="screen_schedule",
        translation_key="screen_schedule",
        exists_fn=hand_control,
        press_fn=lambda client, frame_id: client.release_screen(frame_id),
    ),
)

SYNC = ButtonEntityDescription(key="sync", translation_key="sync")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the server's and the frames' buttons."""
    coordinator = entry.runtime_data
    async_add_entities([SyncButton(coordinator, SYNC)])

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> ButtonEntity:
        return FrameButton(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: FRAME_BUTTONS, make)


class SyncButton(ReframeServerEntity, ButtonEntity):
    """Sync every album now."""

    @override
    async def async_press(self) -> None:
        await self.coordinator.async_action(self.coordinator.client.sync())


class FrameButton(ReframeFrameEntity, ButtonEntity):
    """A request to one frame."""

    entity_description: ReframeFrameButtonDescription

    @override
    async def async_press(self) -> None:
        await self.coordinator.async_action(
            self.entity_description.press_fn(self.coordinator.client, self.frame_id)
        )
