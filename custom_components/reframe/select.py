"""The album a frame shows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, async_add_frame_entities

PARALLEL_UPDATES = 1

# The option for every album; album names can't clash with it as it's not a plain name.
EVERY_ALBUM = "every_album"


@dataclass(frozen=True, kw_only=True)
class ReframeSelectDescription(SelectEntityDescription):
    """A frame select."""

    exists_fn: Callable[[Frame], bool]


ALBUM = ReframeSelectDescription(key="album", translation_key="album", exists_fn=lambda frame: True)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an album select to every frame."""

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> SelectEntity:
        return AlbumSelect(coordinator, frame_id, description)

    async_add_frame_entities(entry.runtime_data, entry, async_add_entities, lambda _: (ALBUM,), make)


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
        client = self.coordinator.client
        if option == EVERY_ALBUM:
            await self.coordinator.async_action(client.frame_albums(self.frame_id, {"every": True}))
            return
        album_id = self._albums()[option]

        async def _only(frame_id: str) -> None:
            frame = self.frame
            if frame.get("every_album"):
                # Lists every current album, so they can be hidden one by one.
                frame = await client.frame_albums(frame_id, {"every": False})
            # Show the new one first: hiding a frame's only album is refused.
            frame = await client.frame_albums(frame_id, {"album": album_id, "show": True})
            for album in frame.get("albums") or []:
                if album.get("id") != album_id:
                    frame = await client.frame_albums(frame_id, {"album": album["id"], "show": False})

        await self.coordinator.async_action(_only(self.frame_id))
