"""Setup, polling with the ETag, and frames coming and going."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.reframe import async_remove_config_entry_device
from custom_components.reframe.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import SERVER_ID, URL, FakeReframe, fixture


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int = 11) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_setup_and_unload(hass: HomeAssistant, setup_integration: MockConfigEntry) -> None:
    """The entry loads and unloads."""
    assert setup_integration.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert setup_integration.state is ConfigEntryState.NOT_LOADED


async def test_setup_not_ready(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """An unreachable server retries later."""
    reframe.down = True
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_auth_failed(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """A refused token at setup asks for a new one."""
    reframe.token = "rf_other"
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_devices(
    hass: HomeAssistant, device_registry: dr.DeviceRegistry, setup_integration: MockConfigEntry
) -> None:
    """One server device, and a device per frame below it."""
    server = device_registry.async_get_device_by_identifier((DOMAIN, SERVER_ID), setup_integration.entry_id)
    assert server is not None
    assert server.name == "reframe"
    assert server.sw_version == "0.1.9"
    assert server.configuration_url == URL

    kitchen = device_registry.async_get_device_by_identifier((DOMAIN, "f-3a9c01"), setup_integration.entry_id)
    assert kitchen is not None
    assert kitchen.name == "Kitchen"
    assert kitchen.model == "Cozyla frame"
    assert kitchen.sw_version == "0.5.0"
    assert kitchen.via_device_id == server.id
    assert kitchen.configuration_url == f"{URL}/frames/f-3a9c01"

    devices = dr.async_entries_for_config_entry(device_registry, setup_integration.entry_id)
    assert len(devices) == 4


async def test_poll_uses_etag(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Polls send the ETag back; a 304 keeps the state, a change comes through."""
    coordinator = setup_integration.runtime_data
    data = coordinator.data
    before = reframe.mock.call_count

    await _tick(hass, freezer)
    assert reframe.mock.call_count == before + 1
    _, url, _, headers = reframe.mock.mock_calls[-1]
    assert url.path == "/api/v1/state"
    assert headers["If-None-Match"] == '"v1"'
    assert coordinator.last_update_success
    assert coordinator.data is data

    reframe.frame("f-3a9c01")["photos"] = 500
    reframe.changed()
    await _tick(hass, freezer)
    assert coordinator.data is not data
    assert hass.states.get("sensor.kitchen_photos").state == "500"


async def test_poll_failure_makes_entities_unavailable(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Entities go unavailable while the server is down, and come back."""
    reframe.down = True
    await _tick(hass, freezer)
    assert hass.states.get("sensor.kitchen_photos").state == "unavailable"
    reframe.down = False
    await _tick(hass, freezer)
    assert hass.states.get("sensor.kitchen_photos").state == "412"


async def test_frames_come_and_go(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """A frame added in reframe appears; a removed one's device goes; renames follow."""
    porch = fixture("web_frame.json") | {"id": "f-aaaaaa", "name": "Porch"}
    reframe.frames.append(porch)
    reframe.frame("f-3a9c01")["name"] = "Kitchen wall"
    reframe.changed()
    await _tick(hass, freezer)

    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "f-aaaaaa"), setup_integration.entry_id)
        is not None
    )
    assert hass.states.get("select.porch_album") is not None
    kitchen = device_registry.async_get_device_by_identifier((DOMAIN, "f-3a9c01"), setup_integration.entry_id)
    assert kitchen.name == "Kitchen wall"

    reframe.frames = [f for f in reframe.frames if f["id"] != "f-c0ffee"]
    reframe.changed()
    await _tick(hass, freezer)
    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "f-c0ffee"), setup_integration.entry_id)
        is None
    )
    assert entity_registry.async_get("select.office_tablet_album") is None
    assert hass.states.get("select.office_tablet_album") is None


async def test_features_appear_when_reported(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """A frame whose agent updates to 0.5.0 gains its controls without a reload."""
    assert hass.states.get("switch.hallway_screen") is None
    assert hass.states.get("media_player.hallway") is None

    hallway = reframe.frame("f-0b0b0b")
    hallway["screen"]["hand_control"] = True
    hallway["slideshow"] = {"control": True, "paused": True, "showing": None}
    reframe.changed()
    await _tick(hass, freezer)

    assert hass.states.get("switch.hallway_screen").state == "off"
    # The screen is off, so the slideshow is too.
    assert hass.states.get("media_player.hallway").state == "off"


async def test_remove_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """A frame's device can't be removed in HA while the frame is in reframe."""
    kitchen = device_registry.async_get_device_by_identifier((DOMAIN, "f-3a9c01"), setup_integration.entry_id)
    server = device_registry.async_get_device_by_identifier((DOMAIN, SERVER_ID), setup_integration.entry_id)
    assert not await async_remove_config_entry_device(hass, setup_integration, kitchen)
    assert not await async_remove_config_entry_device(hass, setup_integration, server)

    reframe.frames = [f for f in reframe.frames if f["id"] != "f-3a9c01"]
    setup_integration.runtime_data.data.frames.pop("f-3a9c01")
    assert await async_remove_config_entry_device(hass, setup_integration, kitchen)
