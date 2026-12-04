"""Home Assistant frames: finding them for the card, and adding one."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import HA_KIND, Frame, frame_device_info, is_ha


def loaded_entries(hass: HomeAssistant) -> list[ReframeConfigEntry]:
    """The reframe servers that are set up."""
    return hass.config_entries.async_loaded_entries(DOMAIN)


def loaded_coordinator(hass: HomeAssistant, entry_id: str) -> ReframeCoordinator | None:
    """The coordinator of a set-up reframe entry, or None."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        return None
    return entry.runtime_data


def ha_frame(hass: HomeAssistant, entry_id: str, frame_id: str) -> tuple[ReframeCoordinator, Frame] | None:
    """A Home Assistant frame of a set-up entry, or None for anything else."""
    coordinator = loaded_coordinator(hass, entry_id)
    if coordinator is None:
        return None
    frame = coordinator.data.frames.get(frame_id)
    if frame is None or not is_ha(frame):
        return None
    return coordinator, frame


def album_id(coordinator: ReframeCoordinator, album: str) -> str:
    """An album's id, from its id or its name."""
    albums = coordinator.data.albums
    for key in ("id", "name"):
        if found := next((a["id"] for a in albums if a.get("id") and a.get(key) == album), None):
            return found
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="unknown_album", translation_placeholders={"album": album}
    )


async def async_add_ha_frame(hass: HomeAssistant, entry_id: str, name: str, album: str | None) -> str:
    """Add a Home Assistant frame in reframe and return its id once its device is here."""
    coordinator = loaded_coordinator(hass, entry_id)
    if coordinator is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    albums = [album_id(coordinator, album)] if album else None
    frame = await coordinator.async_action(coordinator.client.create_frame(HA_KIND, name, albums))
    frame = coordinator.data.frames.get(frame["id"]) or frame
    # Entities add the device as well, but the card's editor needs it at once.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=coordinator.config_entry.entry_id, **frame_device_info(coordinator, frame)
    )
    return frame["id"]
