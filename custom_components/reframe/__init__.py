"""The reframe integration: a reframe photo frame server and its frames."""

from __future__ import annotations

from homeassistant.const import CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import ReframeClient
from .card import async_register_card
from .const import DOMAIN
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import frame_device_info, server_device_info
from .services import async_setup_services
from .views import async_register_views
from .websocket import async_register_commands

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.IMAGE,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
    Platform.UPDATE,
]

# Entities replaced by others, by the end of their unique ids.
REPLACED: dict[str, str] = {Platform.SWITCH: "_fixed_brightness", Platform.SENSOR: "_screen_reason"}

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions, and the dashboard card with its views and commands."""
    async_setup_services(hass)
    async_register_views(hass)
    async_register_commands(hass)
    await async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ReframeConfigEntry) -> bool:
    """Connect to one reframe server."""
    client = ReframeClient(
        async_get_clientsession(hass), entry.data[CONF_URL], entry.data.get(CONF_TOKEN, "")
    )
    coordinator = ReframeCoordinator(hass, entry, client, entry.unique_id)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # The server's device first: each frame's device names it as its via device.
    dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, **server_device_info(coordinator))
    _async_follow_frames(hass, entry, coordinator)
    _async_remove_replaced(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ReframeConfigEntry) -> bool:
    """Disconnect from the server."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@callback
def _async_remove_replaced(hass: HomeAssistant, entry: ReframeConfigEntry) -> None:
    """Drop entities that newer ones replaced, so they don't linger unavailable."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        suffix = REPLACED.get(entity.domain)
        if suffix and entity.unique_id.endswith(suffix):
            registry.async_remove(entity.entity_id)


@callback
def _async_follow_frames(
    hass: HomeAssistant, entry: ReframeConfigEntry, coordinator: ReframeCoordinator
) -> None:
    """Keep frame devices as the server has them: renamed, updated, or removed."""
    registry = dr.async_get(hass)

    @callback
    def _sync() -> None:
        frames = coordinator.data.frames
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            ids = {i[1] for i in device.identifiers if i[0] == DOMAIN}
            if coordinator.server_id in ids:
                server = coordinator.data.server
                if server.get("version") and device.sw_version != server["version"]:
                    registry.async_update_device(device.id, sw_version=server["version"])
                continue
            frame = next((frames[i] for i in ids if i in frames), None)
            if frame is None:
                registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
                continue
            info = frame_device_info(coordinator, frame)
            changes = {
                key: info.get(key)
                for key in ("name", "model", "sw_version")
                if info.get(key) and getattr(device, key) != info.get(key)
            }
            if changes:
                registry.async_update_device(device.id, **changes)

    _sync()
    entry.async_on_unload(coordinator.async_add_listener(_sync))


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ReframeConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let a frame's device go only once the frame is gone from reframe."""
    ids = {i[1] for i in device.identifiers if i[0] == DOMAIN}
    coordinator = entry.runtime_data
    return coordinator.server_id not in ids and not ids & coordinator.data.frames.keys()
