"""A frame's slideshow as a media player (kiosk frames whose agent takes slideshow control, and Home
Assistant frames, whose cards all follow the server's timeline)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityDescription,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import ReframeError
from .const import LOGGER
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, async_add_frame_entities, is_ha, slideshow_control
from .image import showing, showing_path

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ReframeMediaPlayerDescription(MediaPlayerEntityDescription):
    """The slideshow."""

    exists_fn: Callable[[Frame], bool]


SLIDESHOW = ReframeMediaPlayerDescription(key="slideshow", name=None, exists_fn=slideshow_control)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a slideshow player to each frame that takes slideshow control."""

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> MediaPlayerEntity:
        return SlideshowPlayer(coordinator, frame_id, description)

    async_add_frame_entities(entry.runtime_data, entry, async_add_entities, lambda _: (SLIDESHOW,), make)


class SlideshowPlayer(ReframeFrameEntity, MediaPlayerEntity):
    """Play, pause, next and previous; off while the screen is off."""

    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PREVIOUS_TRACK
    )
    _attr_media_image_remotely_accessible = False

    @property
    def _slideshow(self) -> dict[str, Any]:
        return self.frame.get("slideshow") or {}

    @property
    @override
    def state(self) -> MediaPlayerState | None:
        if (self.frame.get("screen") or {}).get("on") is False:
            return MediaPlayerState.OFF
        if self._slideshow.get("paused"):
            return MediaPlayerState.PAUSED
        if is_ha(self.frame) and not (self.frame.get("viewers") or {}).get("count"):
            # A Home Assistant frame plays only on dashboards, and none is showing it.
            return MediaPlayerState.IDLE
        return MediaPlayerState.PLAYING

    @property
    @override
    def media_content_id(self) -> str | None:
        return (showing(self.frame) or {}).get("id")

    @property
    @override
    def media_content_type(self) -> MediaType | None:
        kind = (showing(self.frame) or {}).get("kind")
        return {"photo": MediaType.IMAGE, "video": MediaType.VIDEO}.get(kind)

    @property
    @override
    def media_image_hash(self) -> str | None:
        if (now := showing(self.frame)) is None:
            return None
        return f"{now.get('id')}-{now.get('since')}"

    @override
    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        try:
            return await self.coordinator.client.image(showing_path(self.frame, self.frame_id))
        except ReframeError as err:
            LOGGER.debug("Couldn't fetch what %s shows: %s", self.frame_id, err)
            return None, None

    async def _do(self, action: str) -> None:
        await self.coordinator.async_action(self.coordinator.client.slideshow(self.frame_id, action))

    @override
    async def async_media_play(self) -> None:
        await self._do("play")

    @override
    async def async_media_pause(self) -> None:
        await self._do("pause")

    @override
    async def async_media_next_track(self) -> None:
        await self._do("next")

    @override
    async def async_media_previous_track(self) -> None:
        await self._do("previous")
