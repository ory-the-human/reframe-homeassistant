"""Buttons: sync now on the server; screenshot, reboot and back to the schedule on kiosk frames;
and back to the server's defaults on every frame."""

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
from .settings import display_settings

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


@dataclass(frozen=True, kw_only=True)
class ReframeDefaultsButtonDescription(ButtonEntityDescription):
    """Back to the server's defaults for these settings."""

    exists_fn: Callable[[Frame], bool]
    settings: frozenset[str]


def defaults_description(frame_settings: dict[str, dict[str, Any]]) -> ReframeDefaultsButtonDescription:
    """The button for the slideshow and screen settings."""
    settings = frozenset(display_settings(frame_settings))
    return ReframeDefaultsButtonDescription(
        key="display_defaults",
        translation_key="display_defaults",
        entity_category=EntityCategory.CONFIG,
        exists_fn=lambda frame: not settings.isdisjoint(frame.get("settings") or {}),
        settings=settings,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the server's and the frames' buttons."""
    coordinator = entry.runtime_data
    async_add_entities([SyncButton(coordinator, SYNC)])

    descriptions = (*FRAME_BUTTONS, defaults_description(coordinator.frame_settings))

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> ButtonEntity:
        if isinstance(description, ReframeDefaultsButtonDescription):
            return DefaultsButton(coordinator, frame_id, description)
        return FrameButton(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: descriptions, make)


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


class DefaultsButton(ReframeFrameEntity, ButtonEntity):
    """Drop the frame's own slideshow and screen settings; brightness and albums stay."""

    entity_description: ReframeDefaultsButtonDescription

    @override
    async def async_press(self) -> None:
        own = [k for k in self.frame.get("own_settings") or [] if k in self.entity_description.settings]
        if own:
            await self.coordinator.async_action(
                self.coordinator.client.update_frame(self.frame_id, {"settings": dict.fromkeys(own)})
            )
