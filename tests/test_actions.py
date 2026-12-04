"""Actions: what each control sends to reframe, and the refresh after it."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.reframe.const import DOMAIN, FOLLOW_UP_DELAY
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    SERVICE_MEDIA_NEXT_TRACK,
    SERVICE_MEDIA_PAUSE,
)
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN, SERVICE_SET_VALUE
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN, SERVICE_SELECT_OPTION
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN, SERVICE_INSTALL
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from .conftest import FakeReframe

KITCHEN = "f-3a9c01"


async def _call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True)


async def test_pause_refreshes_now_and_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Pause posts the action, polls at once, and again a few seconds later."""
    polls = len(reframe.calls("GET", "/state"))
    await _call(hass, MEDIA_PLAYER_DOMAIN, SERVICE_MEDIA_PAUSE, "media_player.kitchen")

    assert reframe.calls("POST", f"/frames/{KITCHEN}/slideshow") == [{"action": "pause"}]
    assert len(reframe.calls("GET", "/state")) == polls + 1
    assert hass.states.get("media_player.kitchen").state == "paused"

    freezer.tick(timedelta(seconds=FOLLOW_UP_DELAY + 0.5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(reframe.calls("GET", "/state")) == polls + 2


async def test_next(hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry) -> None:
    """Next posts next."""
    await _call(hass, MEDIA_PLAYER_DOMAIN, SERVICE_MEDIA_NEXT_TRACK, "media_player.kitchen")
    assert reframe.calls("POST", f"/frames/{KITCHEN}/slideshow") == [{"action": "next"}]


async def test_refused_action(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A 409 from reframe becomes an error with its message."""
    reframe.frame(KITCHEN)["slideshow"]["control"] = False
    with pytest.raises(HomeAssistantError, match="can't do this") as err:
        await _call(hass, MEDIA_PLAYER_DOMAIN, SERVICE_MEDIA_PAUSE, "media_player.kitchen")
    assert err.value.translation_key == "api_error"


async def test_screen_switch(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Turning the screen off holds it off; the switch shows that until the frame reports."""
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_screen")
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen") == [{"on": False, "until": None}]
    # The frame still reports the screen on, but the new hold is shown.
    state = hass.states.get("switch.kitchen_screen")
    assert state.state == "off"
    assert state.attributes["held"] is True

    # The frame applies the hold, then a touch wakes it.
    frame = reframe.frame(KITCHEN)
    frame["agent"]["screen"]["hold"] = "h-new"
    frame["screen"].update({"on": True, "why": "touch", "hold_pending": False})
    reframe.changed()
    await setup_integration.runtime_data.async_refresh()
    assert hass.states.get("switch.kitchen_screen").state == "on"

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_screen")
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen")[-1] == {"on": True, "until": None}


async def test_follow_schedule(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Follow schedule is its own setting: off and on go to /screen/schedule; on ends a hold."""
    assert hass.states.get("switch.kitchen_follow_schedule").state == "on"
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_follow_schedule")
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen/schedule") == [{"follow": False}]
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen") == []
    assert hass.states.get("switch.kitchen_follow_schedule").state == "off"

    # Setting the screen leaves following as it is.
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_screen")
    assert hass.states.get("switch.kitchen_follow_schedule").state == "off"
    assert hass.states.get("switch.kitchen_screen").attributes["held"] is True

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_follow_schedule")
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen/schedule")[-1] == {"follow": True}
    assert hass.states.get("switch.kitchen_follow_schedule").state == "on"
    assert hass.states.get("switch.kitchen_screen").attributes["held"] is False


async def test_screen_switch_keeps_following(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Turning the screen off while following the schedule doesn't stop following it."""
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_screen")
    assert hass.states.get("switch.kitchen_follow_schedule").state == "on"
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen/schedule") == []


async def test_hold_screen_action(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """reframe.hold_screen sends an end time, from a duration or a time."""
    now = dt_util.utcnow()
    await _call(hass, DOMAIN, "hold_screen", "switch.kitchen_screen", on=True, duration={"hours": 1})
    sent = reframe.calls("PUT", f"/frames/{KITCHEN}/screen")[-1]
    assert sent["on"] is True
    assert abs(sent["until"] - (now.timestamp() + 3600)) < 5

    until = now + timedelta(hours=2)
    await _call(hass, DOMAIN, "hold_screen", "switch.kitchen_screen", on=False, until=until.isoformat())
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/screen")[-1] == {
        "on": False,
        "until": int(until.timestamp()),
    }

    with pytest.raises(ServiceValidationError):
        await _call(
            hass,
            DOMAIN,
            "hold_screen",
            "switch.kitchen_screen",
            on=False,
            until=(now - timedelta(minutes=1)).isoformat(),
        )


async def test_brightness(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Automatic brightness on clears the setting; off fixes what the frame has; the slider fixes it."""
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_automatic_brightness")
    assert reframe.calls("PATCH", f"/frames/{KITCHEN}")[-1] == {"settings": {"screen_brightness": None}}
    assert hass.states.get("switch.kitchen_automatic_brightness").state == "on"
    # The brightness the frame last reported.
    reframe.frame(KITCHEN)["screen"]["brightness"] = 42
    reframe.changed()
    await setup_integration.runtime_data.async_refresh()
    assert hass.states.get("number.kitchen_screen_brightness").state == "42"

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_automatic_brightness")
    assert reframe.calls("PATCH", f"/frames/{KITCHEN}")[-1] == {"settings": {"screen_brightness": 42}}
    assert hass.states.get("switch.kitchen_automatic_brightness").state == "off"

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_automatic_brightness")
    await _call(hass, NUMBER_DOMAIN, SERVICE_SET_VALUE, "number.kitchen_screen_brightness", value=30)
    assert reframe.calls("PATCH", f"/frames/{KITCHEN}")[-1] == {"settings": {"screen_brightness": 30}}
    assert hass.states.get("number.kitchen_screen_brightness").state == "30"
    assert hass.states.get("switch.kitchen_automatic_brightness").state == "off"


async def test_automatic_brightness_again(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """The switch shows the frame's real mode; on asks for automatic even when reframe already does."""
    screen = reframe.frame(KITCHEN)["screen"]
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_automatic_brightness")
    # Someone fixes the brightness on the frame itself.
    screen.update(brightness_auto=False, brightness=35)
    reframe.changed()
    await setup_integration.runtime_data.async_refresh()
    state = hass.states.get("switch.kitchen_automatic_brightness")
    assert state.state == "off"
    assert state.attributes["setting_automatic"] is True
    assert hass.states.get("number.kitchen_screen_brightness").state == "35"

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_automatic_brightness")
    assert (
        reframe.calls("PATCH", f"/frames/{KITCHEN}")[-2:] == [{"settings": {"screen_brightness": None}}] * 2
    )
    assert hass.states.get("switch.kitchen_automatic_brightness").state == "on"


async def test_fix_unknown_brightness(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """With no reported brightness, turning automatic off fixes it at 50 %."""
    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_ON, "switch.kitchen_automatic_brightness")
    reframe.frame(KITCHEN)["screen"]["brightness"] = None
    reframe.changed()
    await setup_integration.runtime_data.async_refresh()

    await _call(hass, SWITCH_DOMAIN, SERVICE_TURN_OFF, "switch.kitchen_automatic_brightness")
    assert reframe.calls("PATCH", f"/frames/{KITCHEN}")[-1] == {"settings": {"screen_brightness": 50}}


async def test_select_album(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Picking an album sets it as the frame's only one, in one call; every album turns them all on."""
    await _call(hass, SELECT_DOMAIN, SERVICE_SELECT_OPTION, "select.kitchen_album", option="Trips")
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/albums") == [{"albums": ["gp-99"]}]
    assert hass.states.get("select.kitchen_album").state == "Trips"

    await _call(hass, SELECT_DOMAIN, SERVICE_SELECT_OPTION, "select.kitchen_album", option="every_album")
    assert reframe.calls("PUT", f"/frames/{KITCHEN}/albums")[-1] == {"every": True}
    assert hass.states.get("select.kitchen_album").state == "every_album"


async def test_select_album_from_every(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """From every album, one album is still a single call."""
    await _call(hass, SELECT_DOMAIN, SERVICE_SELECT_OPTION, "select.hallway_album", option="Garden")
    assert reframe.calls("PUT", "/frames/f-0b0b0b/albums") == [{"albums": ["local-2222"]}]
    assert hass.states.get("select.hallway_album").state == "Garden"


@pytest.mark.parametrize(
    ("entity_id", "path"),
    [
        ("button.reframe_sync_albums", "/sync"),
        ("button.kitchen_take_screenshot", f"/frames/{KITCHEN}/screenshot"),
        ("button.kitchen_restart", f"/frames/{KITCHEN}/reboot"),
    ],
)
async def test_buttons(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry, entity_id: str, path: str
) -> None:
    """Each button posts its request with a JSON body."""
    await _call(hass, BUTTON_DOMAIN, SERVICE_PRESS, entity_id)
    assert reframe.calls("POST", path) == [{}]


async def test_install_agent_update(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """Installing the agent update approves it on the server."""
    await _call(hass, UPDATE_DOMAIN, SERVICE_INSTALL, "update.reframe_frame_agent")
    assert reframe.calls("POST", "/updates/agent") == [{}]


async def test_action_while_down(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """An unreachable server is an error."""
    reframe.down = True
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, BUTTON_DOMAIN, SERVICE_PRESS, "button.reframe_sync_albums")
    assert err.value.translation_key == "cannot_connect"
