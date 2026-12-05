"""Which entities each kind of frame gets, and their states."""

from __future__ import annotations

from http import HTTPStatus

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.reframe.const import DOMAIN
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.const import ATTR_ENTITY_PICTURE, ATTR_SUPPORTED_FEATURES
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import JPEG, PNG, FakeReframe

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
        "switch.kitchen_automatic_brightness",
        "number.kitchen_screen_brightness",
        "select.kitchen_album",
        "button.kitchen_take_screenshot",
        "button.kitchen_restart",
        "switch.kitchen_follow_schedule",
        "binary_sensor.kitchen_online",
        "sensor.kitchen_status",
        "sensor.kitchen_photos",
        "sensor.kitchen_screen_status",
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
    brightness = hass.states.get("switch.kitchen_automatic_brightness")
    assert brightness.state == "off"
    assert brightness.attributes["setting_automatic"] is False
    assert hass.states.get("switch.kitchen_follow_schedule").state == "on"
    assert hass.states.get("binary_sensor.kitchen_online").state == "on"
    assert hass.states.get("sensor.kitchen_illuminance").state == "120.0"
    assert hass.states.get("sensor.kitchen_cpu_temperature").state == "48.0"
    status = hass.states.get("sensor.kitchen_screen_status")
    assert status.state == "On until 23:00"
    assert status.attributes["reason"] == "on"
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
        "sensor.hallway_screen_status",
        "sensor.hallway_last_seen",
        "sensor.hallway_address",
        "sensor.hallway_cpu_temperature",
    } | _settings("hallway", SLIDESHOW, KIOSK)
    assert hass.states.get("binary_sensor.hallway_online").state == "off"
    assert hass.states.get("select.hallway_album").state == "every_album"
    assert hass.states.get("sensor.hallway_status").state == "warn"
    assert hass.states.get("sensor.hallway_screen_status").state == "Off for the night until 07:00"


async def test_screen_switches_need_the_fields(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    reframe: FakeReframe,
    config_entry: MockConfigEntry,
) -> None:
    """Follow schedule and Automatic brightness come only with a server that reports them."""
    for key in ("follow_schedule", "brightness_auto"):
        del reframe.frame("f-3a9c01")["screen"][key]
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    ids = _ids(entity_registry, config_entry, "f-3a9c01")
    assert "switch.kitchen_screen" in ids
    assert "number.kitchen_screen_brightness" in ids
    assert "switch.kitchen_follow_schedule" not in ids
    assert "switch.kitchen_automatic_brightness" not in ids


async def test_replaced_entities_removed(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    reframe: FakeReframe,
    config_entry: MockConfigEntry,
) -> None:
    """Fixed brightness and Screen reason, from before, leave the registry on setup."""
    config_entry.add_to_hass(hass)
    for domain, key in (("switch", "fixed_brightness"), ("sensor", "screen_reason")):
        entity_registry.async_get_or_create(
            domain, DOMAIN, f"f-3a9c01_{key}", config_entry=config_entry, suggested_object_id=f"kitchen_{key}"
        )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert entity_registry.async_get("switch.kitchen_fixed_brightness") is None
    assert entity_registry.async_get("sensor.kitchen_screen_reason") is None
    assert entity_registry.async_get_entity_id("switch", DOMAIN, "f-3a9c01_automatic_brightness")
    assert entity_registry.async_get_entity_id("sensor", DOMAIN, "f-3a9c01_screen_status")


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


async def test_ha_frame_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, setup_integration: MockConfigEntry
) -> None:
    """A Home Assistant frame: its album, slideshow settings, Showing, Now showing and status."""
    assert _ids(entity_registry, setup_integration, "f-4a4a4a") == {
        "select.living_room_album",
        "sensor.living_room_status",
        "sensor.living_room_photos",
        "sensor.living_room_showing",
        "image.living_room_now_showing",
        "media_player.living_room",
    } | _settings("living_room", SLIDESHOW)
    showing = hass.states.get("sensor.living_room_showing")
    assert showing.state == "2"
    assert showing.attributes["unit_of_measurement"] == "screens"
    assert showing.attributes["last_seen"].isoformat() == "2025-12-02T18:28:20+00:00"
    status = hass.states.get("sensor.living_room_status")
    assert status.state == "ok"
    assert status.attributes["text"] == "Showing on 2 screens"
    assert hass.states.get("select.living_room_album").state == "every_album"
    assert hass.states.get("media_player.living_room").state == "playing"


async def test_ha_frame_not_on_screen(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """No card showing it: 0 screens, a neutral status, and no photo."""
    frame = reframe.frame("f-4a4a4a")
    frame.update(
        viewers={"count": 0, "last_seen": None},
        status={"state": "off", "text": "Not on screen"},
        slideshow={
            "control": True,
            "paused": False,
            "showing": None,
            "timeline": {"start": 0.0, "paused_at": None},
        },
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    showing = hass.states.get("sensor.living_room_showing")
    assert showing.state == "0"
    assert showing.attributes["last_seen"] is None
    assert hass.states.get("sensor.living_room_status").state == "off"
    assert hass.states.get("image.living_room_now_showing").state == "unknown"
    # Nobody's looking: idle, not playing.
    assert hass.states.get("media_player.living_room").state == "idle"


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

    resp = await client.get("/api/image_proxy/image.living_room_now_showing")
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == JPEG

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
