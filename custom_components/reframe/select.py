"""Selects: the album a frame shows, and the frame's choice settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, ReframeSettingEntity, async_add_frame_entities
from .settings import has_setting, known_settings

PARALLEL_UPDATES = 1

# The option for every album; album names can't clash with it as it's not a plain name.
EVERY_ALBUM = "every_album"


@dataclass(frozen=True, kw_only=True)
class ReframeSelectDescription(SelectEntityDescription):
    """A frame select."""

    exists_fn: Callable[[Frame], bool]


ALBUM = ReframeSelectDescription(key="album", translation_key="album", exists_fn=lambda frame: True)

# The choice settings this integration knows.
SETTINGS = ("display_layout", "display_orientation", "display_fill")


def setting_descriptions(frame_settings: dict[str, dict[str, Any]]) -> list[ReframeSelectDescription]:
    """A select for each known choice setting the server has, with the server's options."""
    return [
        ReframeSelectDescription(
            key=setting["key"],
            translation_key=setting["key"],
            entity_category=EntityCategory.CONFIG,
            options=list(setting.get("options") or {}),
            exists_fn=has_setting(setting["key"]),
        )
        for setting in known_settings(frame_settings, "choice", SETTINGS)
        if setting.get("options")
    ]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an album select to every frame, and the choice settings to each that has them."""
    coordinator = entry.runtime_data
    descriptions = (ALBUM, *setting_descriptions(coordinator.frame_settings))

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> SelectEntity:
        if description is ALBUM:
            return AlbumSelect(coordinator, frame_id, description)
        return SettingSelect(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: descriptions, make)


class AlbumSelect(ReframeFrameEntity, SelectEntity):
    """Show one album, or every album. A frame showing several shows no option."""

    def _albums(self) -> dict[str, str]:
        """Option -> album id, for the server's albums and the frame's own."""
        albums: dict[str, str] = {}
        names: dict[str, int] = {}
        known = [*self.coordinator.data.albums, *(self.frame.get("albums") or [])]
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for album in known:
            if album.get("id") and album["id"] not in seen:
                seen.add(album["id"])
                unique.append(album)
        for album in unique:
            name = str(album.get("name") or album["id"])
            names[name] = names.get(name, 0) + 1
        for album in unique:
            name = str(album.get("name") or album["id"])
            if names[name] > 1 or name == EVERY_ALBUM:
                name = f"{name} ({album['id']})"
            albums[name] = album["id"]
        return albums

    @property
    @override
    def options(self) -> list[str]:
        return [EVERY_ALBUM, *self._albums()]

    @property
    @override
    def current_option(self) -> str | None:
        frame = self.frame
        if frame.get("every_album"):
            return EVERY_ALBUM
        shown = [a.get("id") for a in frame.get("albums") or []]
        if len(shown) != 1:
            return None
        return next((name for name, album_id in self._albums().items() if album_id == shown[0]), None)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"albums": [a.get("name") for a in self.frame.get("albums") or []]}

    @override
    async def async_select_option(self, option: str) -> None:
        album_ids = None if option == EVERY_ALBUM else [self._albums()[option]]
        await self.coordinator.async_action(
            self.coordinator.client.set_frame_albums(self.frame_id, album_ids)
        )


class SettingSelect(ReframeSettingEntity, SelectEntity):
    """A choice setting."""

    @property
    @override
    def current_option(self) -> str | None:
        value = self.setting
        return value if value in self.options else None

    @override
    async def async_select_option(self, option: str) -> None:
        await self.async_set_setting(option)
