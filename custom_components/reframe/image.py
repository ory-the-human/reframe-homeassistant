"""Images: the photo a frame shows now, and a kiosk frame's last screenshot."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.image import ImageEntity, ImageEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import ReframeError
from .const import LOGGER
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, async_add_frame_entities, has_agent, is_ha, slideshow_control

PARALLEL_UPDATES = 0


def showing(frame: Frame) -> dict[str, Any] | None:
    """What the frame shows now, or None."""
    return (frame.get("slideshow") or {}).get("showing")


def showing_path(frame: Frame, frame_id: str) -> str:
    """The showing image's path under /api/v1."""
    url = (showing(frame) or {}).get("url") or f"/api/v1/frames/{frame_id}/showing"
    return url.removeprefix("/api/v1")


@dataclass(frozen=True, kw_only=True)
class ReframeImageDescription(ImageEntityDescription):
    """A frame image: when it changed, and where to get it."""

    exists_fn: Callable[[Frame], bool]
    # A value that changes whenever the image does; None when there's no image.
    version_fn: Callable[[Frame], Any]
    updated_fn: Callable[[Frame], float | None]
    path_fn: Callable[[Frame, str], str]


SHOWING = ReframeImageDescription(
    key="showing",
    translation_key="showing",
    # Home Assistant frames report what their cards show.
    exists_fn=lambda f: slideshow_control(f) or is_ha(f),
    version_fn=lambda f: (s := showing(f)) and (s.get("id"), s.get("since")),
    updated_fn=lambda f: (showing(f) or {}).get("since"),
    path_fn=showing_path,
)

SCREENSHOT = ReframeImageDescription(
    key="screenshot",
    translation_key="screenshot",
    entity_category=EntityCategory.DIAGNOSTIC,
    exists_fn=lambda f: has_agent(f) and f.get("screenshot") is not None,
    version_fn=lambda f: (f.get("screenshot") or {}).get("at"),
    updated_fn=lambda f: (f.get("screenshot") or {}).get("at"),
    path_fn=lambda f, frame_id: f"/frames/{frame_id}/screenshot.png",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add each frame's images."""

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> ImageEntity:
        return FrameImage(hass, coordinator, frame_id, description)

    async_add_frame_entities(
        entry.runtime_data, entry, async_add_entities, lambda _: (SHOWING, SCREENSHOT), make
    )


class FrameImage(ReframeFrameEntity, ImageEntity):
    """An image fetched from the server once per change."""

    entity_description: ReframeImageDescription

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: ReframeCoordinator,
        frame_id: str,
        description: ReframeImageDescription,
    ) -> None:
        """Set up both parents."""
        super().__init__(coordinator, frame_id, description)
        ImageEntity.__init__(self, hass)
        self._version: Any = None
        self._image: bytes | None = None
        self._fetched: Any = None
        self._update_time()

    def _update_time(self) -> None:
        version = self.entity_description.version_fn(self.frame)
        if version != self._version:
            self._version = version
            at = self.entity_description.updated_fn(self.frame)
            self._attr_image_last_updated = (
                dt_util.utc_from_timestamp(at) if isinstance(at, (int, float)) else dt_util.utcnow()
            )

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        self._update_time()
        super()._handle_coordinator_update()

    @override
    async def async_image(self) -> bytes | None:
        if self._version is None:
            return None
        if self._fetched == self._version:
            return self._image
        path = self.entity_description.path_fn(self.frame, self.frame_id)
        try:
            image, content_type = await self.coordinator.client.image(path)
        except ReframeError as err:
            LOGGER.debug("Couldn't fetch %s: %s", path, err)
            return self._image
        self._image, self._fetched = image, self._version
        if content_type:
            self._attr_content_type = content_type.split(";")[0]
        return image
