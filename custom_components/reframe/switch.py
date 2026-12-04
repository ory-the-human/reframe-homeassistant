"""Switches: a kiosk frame's screen, its schedule, automatic brightness, and on/off settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, override

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, ReframeSettingEntity, async_add_frame_entities, hand_control
from .settings import ALWAYS_ON, SCHEDULE, has_setting, known_settings, parse_schedule

PARALLEL_UPDATES = 1


def brightness_set(frame: Frame) -> int | None:
    """The brightness reframe sets (1-100), or None for the frame's own."""
    value = (frame.get("settings") or {}).get("screen_brightness")
    try:
        return int(float(value)) if value not in (None, "") else None
    except TypeError, ValueError:
        return None


def brightness_reported(frame: Frame) -> int | None:
    """The brightness the frame last reported, in percent."""
    value = (frame.get("screen") or {}).get("brightness")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return max(1, min(100, round(value)))


def has_brightness(frame: Frame) -> bool:
    """Brightness needs agent 0.5.0 and a server with the setting."""
    return hand_control(frame) and "screen_brightness" in (frame.get("settings") or {})


def has_screen_field(key: str) -> Callable[[Frame], bool]:
    """Whether the frame takes hand control and its view has this screen field."""
    return lambda frame: hand_control(frame) and key in (frame.get("screen") or {})


@dataclass(frozen=True, kw_only=True)
class ReframeSwitchDescription(SwitchEntityDescription):
    """A frame switch."""

    exists_fn: Callable[[Frame], bool]


SCREEN = ReframeSwitchDescription(key="screen", translation_key="screen", exists_fn=hand_control)
FOLLOW_SCHEDULE = ReframeSwitchDescription(
    key="follow_schedule",
    translation_key="follow_schedule",
    exists_fn=has_screen_field("follow_schedule"),
)
AUTOMATIC_BRIGHTNESS = ReframeSwitchDescription(
    key="automatic_brightness",
    translation_key="automatic_brightness",
    entity_category=EntityCategory.CONFIG,
    exists_fn=lambda frame: has_brightness(frame) and has_screen_field("brightness_auto")(frame),
)

# The on/off settings this integration knows.
SETTINGS = ("display_shuffle", "display_date", "display_sound", "screen_dark")


def setting_descriptions(frame_settings: dict[str, dict[str, Any]]) -> list[ReframeSwitchDescription]:
    """A switch for each known on/off setting the server has, and the night schedule's."""
    return [
        ReframeSwitchDescription(
            key=setting["key"],
            translation_key=setting["key"],
            entity_category=EntityCategory.CONFIG,
            exists_fn=has_setting(setting["key"]),
        )
        for setting in [
            *known_settings(frame_settings, "switch", SETTINGS),
            *known_settings(frame_settings, "schedule", (SCHEDULE,)),
        ]
    ]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches of each frame that has them."""
    coordinator = entry.runtime_data
    descriptions = (
        SCREEN,
        FOLLOW_SCHEDULE,
        AUTOMATIC_BRIGHTNESS,
        *setting_descriptions(coordinator.frame_settings),
    )
    classes: dict[str, type[SwitchEntity]] = {
        SCREEN.key: ScreenSwitch,
        FOLLOW_SCHEDULE.key: FollowScheduleSwitch,
        AUTOMATIC_BRIGHTNESS.key: AutomaticBrightnessSwitch,
        SCHEDULE: NightSwitch,
    }

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> SwitchEntity:
        return classes.get(description.key, SettingSwitch)(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: descriptions, make)


class FollowScheduleSwitch(ReframeFrameEntity, SwitchEntity):
    """On while the schedule and the room's light decide the screen.

    Off, the screen stays as it is until someone sets it or turns this back on.
    """

    @property
    @override
    def is_on(self) -> bool | None:
        return (self.frame.get("screen") or {}).get("follow_schedule")

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        # Also ends any hold, so the schedule decides at once.
        await self.coordinator.async_action(self.coordinator.client.follow_schedule(self.frame_id, True))

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_action(self.coordinator.client.follow_schedule(self.frame_id, False))


class ScreenSwitch(ReframeFrameEntity, SwitchEntity):
    """The screen: on or off as you set it, until the schedule next switches it."""

    @property
    def _screen(self) -> dict[str, Any]:
        return self.frame.get("screen") or {}

    @property
    def _pending_hold(self) -> dict[str, Any] | None:
        """A hold the frame hasn't applied yet."""
        hold = self._screen.get("hold")
        return hold if hold and self._screen.get("hold_pending") else None

    @property
    @override
    def is_on(self) -> bool | None:
        # Show a new hold straight away; otherwise what the frame reports.
        if pending := self._pending_hold:
            return bool(pending.get("on"))
        return self._screen.get("on")

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        hold = self._screen.get("hold")
        until = hold.get("until") if hold else None
        return {
            "held": hold is not None,
            "held_until": dt_util.utc_from_timestamp(until).isoformat() if until else None,
        }

    async def _hold(self, on: bool, until: int | None = None) -> None:
        await self.coordinator.async_action(self.coordinator.client.hold_screen(self.frame_id, on, until))

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._hold(True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hold(False)

    async def async_hold_screen(
        self, on: bool, until: datetime | None = None, duration: timedelta | None = None
    ) -> None:
        """reframe.hold_screen: hold on or off, until a time or for a while."""
        end: datetime | None = None
        if until is not None:
            end = dt_util.as_utc(
                until if until.tzinfo else until.replace(tzinfo=dt_util.get_default_time_zone())
            )
        elif duration is not None:
            end = dt_util.utcnow() + duration
        if end is not None and end <= dt_util.utcnow():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="until_passed")
        await self._hold(on, None if end is None else int(end.timestamp()))


class AutomaticBrightnessSwitch(ReframeFrameEntity, SwitchEntity):
    """On while the frame sets its brightness from the room's light, as it reports; off while it's fixed."""

    @property
    @override
    def is_on(self) -> bool | None:
        return (self.frame.get("screen") or {}).get("brightness_auto")

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"setting_automatic": (self.frame.get("screen") or {}).get("brightness_setting_auto")}

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        # Sent even when the setting is already automatic: reframe then applies it again.
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(self.frame_id, {"settings": {"screen_brightness": None}})
        )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        # Fix the brightness the frame has now, so turning this off changes nothing visible.
        value = brightness_reported(self.frame) or 50
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(self.frame_id, {"settings": {"screen_brightness": value}})
        )


class SettingSwitch(ReframeSettingEntity, SwitchEntity):
    """An on/off setting, stored as yes or no."""

    @property
    @override
    def is_on(self) -> bool | None:
        return {"yes": True, "no": False}.get(self.setting or "")

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_set_setting("yes")

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_set_setting("no")


class NightSwitch(ReframeSettingEntity, SwitchEntity):
    """The screen schedule: off for the night between the two times, or always on."""

    @property
    @override
    def is_on(self) -> bool:
        return parse_schedule(self.setting) is not None

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_set_setting("-".join(self.coordinator.night(self.frame_id)))

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        # Keeps the hours on the server, for turning the night back on.
        await self.async_set_setting(f"{ALWAYS_ON} {'-'.join(self.coordinator.night(self.frame_id))}")
