"""Which entities each kind of frame gets, and their states."""

from __future__ import annotations

from http import HTTPStatus

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.components.update import UpdateEntityFeature
from homeassistant.const import ATTR_ENTITY_PICTURE, ATTR_SUPPORTED_FEATURES
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import JPEG, PNG

# The slideshow settings, for browser and kiosk frames.
SLIDESHOW = (
    "number.{}_slideshow_interval",
    "select.{}_layout",
    "select.{}_orientation",
    "select.{}_space_around_photos",
    "switch.{}_shuffle",
    "switch.{}_show_date_taken",
    "button.{}_use_server_defaults_for_display_settings",
)
# The kiosk frames' sound and screen settings.
KIOSK = (
    "switch.{}_video_sound",
    "number.{}_volume",
    "switch.{}_turn_off_at_night",
    "time.{}_screen_off_at",
    "time.{}_screen_on_at",
    "switch.{}_turn_off_when_dark",
    "number.{}_dark_below",
    "number.{}_dark_for_at_least",
)


def _settings(name: str, *groups: tuple[str, ...]) -> set[str]:
    return {entity_id.format(name) for group in groups for entity_id in group}


def _ids(entity_registry: er.EntityRegistry, entry: MockConfigEntry, prefix: str) -> set[str]:
    return {
        e.entity_id
        for e in er.async_entries_for_config_entry(entity_registry, entry.entry_id)
        if e.unique_id.startswith(prefix)
    }


async def test_kiosk_frame_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, setup_integration: MockConfigEntry
) -> None:
    """A kiosk frame on agent 0.5.0 with slideshow control gets everything."""
    assert _ids(entity_registry, setup_integration, "f-3a9c01") == {
        "media_player.kitchen",
        "image.kitchen_now_showing",
        "image.kitchen_last_screenshot",
        "switch.kitchen_screen",
        "switch.kitchen_fixed_brightness",
        "number.kitchen_screen_brightness",
        "select.kitchen_album",
        "button.kitchen_take_screenshot",
        "button.kitchen_restart",
        "button.kitchen_screen_back_to_schedule",
        "binary_sensor.kitchen_online",
        "sensor.kitchen_status",
        "sensor.kitchen_photos",
        "sensor.kitchen_screen_reason",
        "sensor.kitchen_illuminance",
        "sensor.kitchen_last_seen",
        "sensor.kitchen_address",
        "sensor.kitchen_cpu_temperature",
        "sensor.kitchen_battery_temperature",
    } | _settings("kitchen", SLIDESHOW, KIOSK)

    player = hass.states.get("media_player.kitchen")
    assert player.state == "playing"
    assert player.attributes["media_content_type"] == "image"
    assert player.attributes["media_content_id"] == "p-77aa"
    assert player.attributes[ATTR_ENTITY_PICTURE].startswith("/api/media_player_proxy/media_player.kitchen")

    screen = hass.states.get("switch.kitchen_screen")
    assert screen.state == "on"
    assert screen.attributes["held"] is False

    assert hass.states.get("number.kitchen_screen_brightness").state == "60"
    assert hass.states.get("switch.kitchen_fixed_brightness").state == "on"
    assert hass.states.get("binary_sensor.kitchen_online").state == "on"
    assert hass.states.get("sensor.kitchen_illuminance").state == "120.0"
    assert hass.states.get("sensor.kitchen_cpu_temperature").state == "48.0"
    assert hass.states.get("sensor.kitchen_screen_reason").state == "on"
    assert hass.states.get("sensor.kitchen_address").state == "192.168.1.50"
    assert hass.states.get("sensor.kitchen_last_seen").state == "2025-12-02T18:28:20+00:00"

    album = hass.states.get("select.kitchen_album")
    assert album.state == "Family"
    assert album.attributes["options"] == ["every_album", "Family", "Trips", "Garden"]


async def test_older_kiosk_frame_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, setup_integration: MockConfigEntry
) -> None:
    """An agent before 0.5.0: no slideshow, hand control or brightness."""
    assert _ids(entity_registry, setup_integration, "f-0b0b0b") == {
        "image.hallway_last_screenshot",
        "select.hallway_album",
        "button.hallway_take_screenshot",
        "button.hallway_restart",
        "binary_sensor.hallway_online",
        "sensor.hallway_status",
        "sensor.hallway_photos",
        "sensor.hallway_screen_reason",
        "sensor.hallway_last_seen",
        "sensor.hallway_address",
        "sensor.hallway_cpu_temperature",
    } | _settings("hallway", SLIDESHOW, KIOSK)
    assert hass.states.get("binary_sensor.hallway_online").state == "off"
    assert hass.states.get("select.hallway_album").state == "every_album"
    assert hass.states.get("sensor.hallway_status").state == "warn"


async def test_browser_frame_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, setup_integration: MockConfigEntry
) -> None:
    """A browser slideshow has no agent: its album, status, photos and slideshow settings."""
    assert _ids(entity_registry, setup_integration, "f-c0ffee") == {
        "select.office_tablet_album",
        "sensor.office_tablet_status",
        "sensor.office_tablet_photos",
    } | _settings("office_tablet", SLIDESHOW)
    # Two albums shown: no single option fits.
    album = hass.states.get("select.office_tablet_album")
    assert album.state == "unknown"
    assert album.attributes["albums"] == ["Family", "Trips"]


async def test_server_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, setup_integration: MockConfigEntry
) -> None:
    """The server has sync, its sync status and the two updates."""
    assert _ids(entity_registry, setup_integration, "s-") == {
        "button.reframe_sync_albums",
        "binary_sensor.reframe_syncing",
        "binary_sensor.reframe_sync_problem",
        "sensor.reframe_last_sync",
        "update.reframe_frame_agent",
        "update.reframe_server",
    }
    assert hass.states.get("binary_sensor.reframe_syncing").state == "off"
    assert hass.states.get("binary_sensor.reframe_sync_problem").state == "off"
    assert hass.states.get("sensor.reframe_last_sync").state == "2025-12-02T18:27:22+00:00"

    agent = hass.states.get("update.reframe_frame_agent")
    assert agent.state == "on"
    assert agent.attributes["installed_version"] == "0.5.0"
    assert agent.attributes["latest_version"] == "0.5.1"
    assert agent.attributes[ATTR_SUPPORTED_FEATURES] == UpdateEntityFeature.INSTALL

    server = hass.states.get("update.reframe_server")
    assert server.state == "off"
    assert server.attributes["installed_version"] == "0.1.9"
    assert server.attributes[ATTR_SUPPORTED_FEATURES] == 0


async def test_images(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, setup_integration: MockConfigEntry
) -> None:
    """Images come from the server, with the token."""
    client = await hass_client()

    resp = await client.get("/api/image_proxy/image.kitchen_now_showing")
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == JPEG
    assert resp.content_type == "image/jpeg"

    resp = await client.get("/api/image_proxy/image.kitchen_last_screenshot")
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == PNG

    picture = hass.states.get("media_player.kitchen").attributes[ATTR_ENTITY_PICTURE]
    resp = await client.get(picture)
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == JPEG


async def test_no_screenshot_yet(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, setup_integration: MockConfigEntry
) -> None:
    """A frame that never sent a screenshot has no image."""
    client = await hass_client()
    resp = await client.get("/api/image_proxy/image.hallway_last_screenshot")
    assert resp.status != HTTPStatus.OK
