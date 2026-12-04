"""A frame's slideshow and screen settings: their states, what they send, and the server's defaults."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_restore_cache

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN, SERVICE_SET_VALUE
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN, SERVICE_SELECT_OPTION
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.time import DOMAIN as TIME_DOMAIN, SERVICE_SET_VALUE as SERVICE_SET_TIME
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_OFF, SERVICE_TURN_ON, EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .conftest import FakeReframe

KITCHEN = "f-3a9c01"
HALLWAY = "f-0b0b0b"
TABLET = "f-c0ffee"


async def _call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True)


def _sent(reframe: FakeReframe, frame_id: str) -> list[Any]:
    return reframe.calls("PATCH", f"/frames/{frame_id}")


async def _setup(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()


async def test_states(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, setup_integration: MockConfigEntry
) -> None:
    """Each setting shows the frame's value, and whether it's the frame's own."""
    expected = {
        "number.kitchen_slideshow_interval": "15",
        "select.kitchen_layout": "single",
        "select.kitchen_orientation": "auto",
        "select.kitchen_space_around_photos": "blur",
        "switch.kitchen_shuffle": "on",
        "switch.kitchen_show_date_taken": "on",
        "switch.kitchen_video_sound": "off",
        "number.kitchen_volume": "50",
        "switch.kitchen_turn_off_at_night": "on",
        "time.kitchen_screen_off_at": "23:00:00",
        "time.kitchen_screen_on_at": "07:00:00",
        "switch.kitchen_turn_off_when_dark": "on",
        "number.kitchen_dark_below": "5",
        "number.kitchen_dark_for_at_least": "30",
    }
    for entity_id, state in expected.items():
        assert hass.states.get(entity_id).state == state, entity_id
        assert entity_registry.async_get(entity_id).entity_category is EntityCategory.CONFIG

    own = {"select.kitchen_layout", "switch.kitchen_turn_off_at_night", "time.kitchen_screen_off_at"}
    for entity_id in expected:
        follows = hass.states.get(entity_id).attributes["follows_server_default"]
        assert follows is (entity_id not in own and entity_id != "time.kitchen_screen_on_at"), entity_id

    interval = hass.states.get("number.kitchen_slideshow_interval").attributes
    assert (interval["min"], interval["max"], interval["mode"]) == (3, 3600, "box")
    assert interval["unit_of_measurement"] == "s"
    volume = hass.states.get("number.kitchen_volume").attributes
    assert (volume["min"], volume["max"], volume["mode"], volume["unit_of_measurement"]) == (
        0,
        100,
        "slider",
        "%",
    )
    assert hass.states.get("number.kitchen_dark_below").attributes["unit_of_measurement"] == "lx"
    assert hass.states.get("select.kitchen_orientation").attributes["options"] == [
        "auto",
        "landscape",
        "portrait",
        "landscape-flipped",
        "portrait-flipped",
    ]

    # The browser slideshow's own interval and shuffle.
    assert hass.states.get("number.office_tablet_slideshow_interval").state == "20"
    tablet_shuffle = hass.states.get("switch.office_tablet_shuffle")
    assert tablet_shuffle.state == "off"
    assert tablet_shuffle.attributes["follows_server_default"] is False

    # No night on the hallway frame: the times turning it on would use.
    assert hass.states.get("switch.hallway_turn_off_at_night").state == "off"
    assert hass.states.get("time.hallway_screen_off_at").state == "23:00:00"
    assert hass.states.get("time.hallway_screen_on_at").state == "07:00:00"


@pytest.mark.parametrize(
    ("domain", "service", "entity_id", "data", "settings"),
    [
        (
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            "number.kitchen_slideshow_interval",
            {"value": 45},
            {"display_interval": "45"},
        ),
        (NUMBER_DOMAIN, SERVICE_SET_VALUE, "number.kitchen_volume", {"value": 20}, {"display_volume": "20"}),
        (
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            "number.kitchen_dark_below",
            {"value": 12},
            {"screen_dark_lux": "12"},
        ),
        (
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            "number.kitchen_dark_for_at_least",
            {"value": 90},
            {"screen_dark_seconds": "90"},
        ),
        (
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            "select.kitchen_orientation",
            {"option": "portrait-flipped"},
            {"display_orientation": "portrait-flipped"},
        ),
        (
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            "select.kitchen_space_around_photos",
            {"option": "black"},
            {"display_fill": "black"},
        ),
        (SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_shuffle", {}, {"display_shuffle": "no"}),
        (SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_show_date_taken", {}, {"display_date": "no"}),
        (SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_video_sound", {}, {"display_sound": "yes"}),
        (SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_turn_off_when_dark", {}, {"screen_dark": "no"}),
    ],
)
async def test_change(
    hass: HomeAssistant,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
    domain: str,
    service: str,
    entity_id: str,
    data: dict[str, Any],
    settings: dict[str, str],
) -> None:
    """Each control sends its setting as reframe stores it, and shows the new value as the frame's own."""
    polls = len(reframe.calls("GET", "/state"))
    await _call(hass, domain, service, entity_id, **data)
    assert _sent(reframe, KITCHEN) == [{"settings": settings}]
    assert len(reframe.calls("GET", "/state")) == polls + 1

    state = hass.states.get(entity_id)
    expected = next(iter(settings.values()))
    assert state.state == {"yes": "on", "no": "off"}.get(expected, expected)
    assert state.attributes["follows_server_default"] is False


async def test_browser_frame_setting(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Back to the default value follows the server's default again."""
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.office_tablet_shuffle")
    assert _sent(reframe, TABLET) == [{"settings": {"display_shuffle": "yes"}}]
    shuffle = hass.states.get("switch.office_tablet_shuffle")
    assert shuffle.state == "on"
    assert shuffle.attributes["follows_server_default"] is True


async def test_refused_setting(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A value reframe refuses is an error with its message."""
    # The server now has a smaller range than at setup.
    next(s for s in reframe.frame_settings if s["key"] == "display_volume")["max"] = 80
    with pytest.raises(HomeAssistantError, match="from 0 to 80") as err:
        await _call(hass, NUMBER_DOMAIN, SERVICE_SET_VALUE, "number.kitchen_volume", value=90)
    assert err.value.translation_key == "api_error"
    assert hass.states.get("number.kitchen_volume").state == "50"


async def test_night_off_and_on(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Turning the night off sends always and keeps showing its times; on again brings them back."""
    await _call(hass, TIME_DOMAIN, SERVICE_SET_TIME, "time.kitchen_screen_on_at", time="06:30:00")
    assert _sent(reframe, KITCHEN)[-1] == {"settings": {"screen_schedule": "23:00-06:30"}}

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_turn_off_at_night")
    assert _sent(reframe, KITCHEN)[-1] == {"settings": {"screen_schedule": "always"}}
    night = hass.states.get("switch.kitchen_turn_off_at_night")
    assert night.state == "off"
    # always is the server's default.
    assert night.attributes["follows_server_default"] is True
    assert hass.states.get("time.kitchen_screen_off_at").state == "23:00:00"
    assert hass.states.get("time.kitchen_screen_on_at").state == "06:30:00"

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_turn_off_at_night")
    assert _sent(reframe, KITCHEN)[-1] == {"settings": {"screen_schedule": "23:00-06:30"}}
    assert hass.states.get("switch.kitchen_turn_off_at_night").state == "on"


async def test_night_on_from_always(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A frame that never had a night gets 23:00 to 07:00; a time turns the night on with it."""
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.hallway_turn_off_at_night")
    assert _sent(reframe, HALLWAY) == [{"settings": {"screen_schedule": "23:00-07:00"}}]

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.hallway_turn_off_at_night")
    await _call(hass, TIME_DOMAIN, SERVICE_SET_TIME, "time.hallway_screen_off_at", time="22:15:00")
    assert _sent(reframe, HALLWAY)[-1] == {"settings": {"screen_schedule": "22:15-07:00"}}
    assert hass.states.get("switch.hallway_turn_off_at_night").state == "on"
    assert hass.states.get("time.hallway_screen_off_at").state == "22:15:00"


async def test_night_same_times(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """The screen can't turn off and on at the same minute."""
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, TIME_DOMAIN, SERVICE_SET_TIME, "time.kitchen_screen_off_at", time="07:00:00")
    assert err.value.translation_key == "same_times"
    assert _sent(reframe, KITCHEN) == []


async def test_night_from_server_default(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """With a night as the server's default, turning a frame's night on starts from it."""
    schedule = next(s for s in reframe.frame_settings if s["key"] == "screen_schedule")
    schedule["default"] = "22:00-06:00"
    await _setup(hass, config_entry)
    assert hass.states.get("time.hallway_screen_off_at").state == "22:00:00"
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.hallway_turn_off_at_night")
    assert _sent(reframe, HALLWAY) == [{"settings": {"screen_schedule": "22:00-06:00"}}]


async def test_night_restored(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """The times of a night that was off before a restart come back from Home Assistant."""
    mock_restore_cache(
        hass,
        [State("time.hallway_screen_off_at", "21:30:00"), State("time.hallway_screen_on_at", "06:45:00")],
    )
    await _setup(hass, config_entry)
    assert hass.states.get("time.hallway_screen_off_at").state == "21:30:00"
    assert hass.states.get("time.hallway_screen_on_at").state == "06:45:00"
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.hallway_turn_off_at_night")
    assert _sent(reframe, HALLWAY) == [{"settings": {"screen_schedule": "21:30-06:45"}}]


async def test_server_defaults_button(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """The button drops the frame's own slideshow and screen settings, not its brightness."""
    await _call(hass, BUTTON_DOMAIN, SERVICE_PRESS, "button.kitchen_use_server_defaults_for_display_settings")
    assert _sent(reframe, KITCHEN) == [{"settings": {"display_layout": None, "screen_schedule": None}}]
    assert hass.states.get("select.kitchen_layout").state == "pair"
    assert hass.states.get("select.kitchen_layout").attributes["follows_server_default"] is True
    assert hass.states.get("switch.kitchen_turn_off_at_night").state == "off"
    assert hass.states.get("number.kitchen_screen_brightness").state == "60"

    # Nothing of its own left: nothing to send.
    await _call(hass, BUTTON_DOMAIN, SERVICE_PRESS, "button.kitchen_use_server_defaults_for_display_settings")
    assert len(_sent(reframe, KITCHEN)) == 1


async def test_only_known_and_applying_settings(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    reframe: FakeReframe,
    config_entry: MockConfigEntry,
) -> None:
    """A setting the server doesn't describe, or the frame doesn't list, gets no entity; a new one is skipped."""
    reframe.frame_settings = [s for s in reframe.frame_settings if s["key"] != "display_fill"]
    reframe.frame_settings.append(
        {"key": "display_clock", "name": "clock", "label": "Clock", "kind": "switch", "group": "Slideshow",
         "applies": "slideshow", "default": "no", "options": {"yes": "On", "no": "Off"},
         "min": None, "max": None, "unit": "", "hint": ""}
    )  # fmt: skip
    reframe.frame(TABLET)["settings"].pop("display_date")
    reframe.frame(TABLET)["settings"]["display_clock"] = "no"
    await _setup(hass, config_entry)

    ids = {e.entity_id for e in er.async_entries_for_config_entry(entity_registry, config_entry.entry_id)}
    assert "select.kitchen_space_around_photos" not in ids
    assert "switch.office_tablet_show_date_taken" not in ids
    assert "switch.kitchen_show_date_taken" in ids
    assert not [i for i in ids if "clock" in i]
