"""Websocket commands for the dashboard card and its editor."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .entity import is_ha
from .frames import async_add_ha_frame, loaded_coordinator, loaded_entries


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the commands."""
    websocket_api.async_register_command(hass, ws_frames)
    websocket_api.async_register_command(hass, ws_albums)
    websocket_api.async_register_command(hass, ws_add_frame)


@websocket_api.websocket_command({probatio.Required("type"): "reframe/frames"})
@callback
def ws_frames(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The Home Assistant frames of every reframe server."""
    frames = []
    for entry in loaded_entries(hass):
        for frame_id, frame in entry.runtime_data.data.frames.items():
            if not is_ha(frame):
                continue
            frames.append(
                {
                    "entry_id": entry.entry_id,
                    "frame_id": frame_id,
                    "name": frame.get("name") or frame_id,
                    "device_id": dr.async_get_device_id_by_identifier(
                        hass, (DOMAIN, frame_id), config_entry_id=entry.entry_id
                    ),
                }
            )
    connection.send_result(msg["id"], frames)


@websocket_api.websocket_command(
    {probatio.Required("type"): "reframe/albums", probatio.Required("entry_id"): str}
)
@callback
def ws_albums(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A reframe server's albums."""
    if (coordinator := loaded_coordinator(hass, msg["entry_id"])) is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "No such reframe server")
        return
    connection.send_result(
        msg["id"],
        [
            {"id": album["id"], "name": album.get("name") or album["id"]}
            for album in coordinator.data.albums
            if album.get("id")
        ],
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): "reframe/add_frame",
        probatio.Required("entry_id"): str,
        probatio.Required("name"): probatio.All(str, probatio.Strip, probatio.Length(min=1)),
        probatio.Optional("album_id"): probatio.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_add_frame(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Add a Home Assistant frame; reply once its device exists."""
    if loaded_coordinator(hass, msg["entry_id"]) is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "No such reframe server")
        return
    frame_id = await async_add_ha_frame(hass, msg["entry_id"], msg["name"], msg.get("album_id"))
    connection.send_result(msg["id"], {"frame_id": frame_id})
