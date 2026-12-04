"""Switches: a kiosk frame's screen, and whether reframe sets its brightness."""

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
from .entity import Frame, ReframeFrameEntity, agent_report, async_add_frame_entities, hand_control

PARALLEL_UPDATES = 1


def brightness_set(frame: Frame) -> int | None:
    """The brightness reframe sets (1-100), or None for the frame's own."""
    value = (frame.get("settings") or {}).get("screen_brightness")
    try:
        return int(float(value)) if value not in (None, "") else None
    except TypeError, ValueError:
        return None


def brightness_reported(frame: Frame) -> int | None:
    """The brightness the frame last reported, as a percent of 0-255."""
    raw = (agent_report(frame).get("screen") or {}).get("brightness")
    if not isinstance(raw, (int, float)):
        return None
    return max(1, min(100, round(raw * 100 / 255)))


def has_brightness(frame: Frame) -> bool:
    """Brightness needs agent 0.5.0 and a server with the setting."""
    return hand_control(frame) and "screen_brightness" in (frame.get("settings") or {})


@dataclass(frozen=True, kw_only=True)
class ReframeSwitchDescription(SwitchEntityDescription):
    """A frame switch."""

    exists_fn: Callable[[Frame], bool]


SCREEN = ReframeSwitchDescription(key="screen", translation_key="screen", exists_fn=hand_control)
FIXED_BRIGHTNESS = ReframeSwitchDescription(
    key="fixed_brightness",
    translation_key="fixed_brightness",
    entity_category=EntityCategory.CONFIG,
    exists_fn=has_brightness,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches of each frame that has them."""

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> SwitchEntity:
        cls = ScreenSwitch if description is SCREEN else FixedBrightnessSwitch
        return cls(coordinator, frame_id, description)

    async_add_frame_entities(
        entry.runtime_data, entry, async_add_entities, lambda _: (SCREEN, FIXED_BRIGHTNESS), make
    )


class ScreenSwitch(ReframeFrameEntity, SwitchEntity):
    """The screen: on and off by hand, held until the schedule next switches it."""

    @property
    def _screen(self) -> dict[str, Any]:
        return self.frame.get("screen") or {}

    @property
    def _pending_hold(self) -> dict[str, Any] | None:
        """A hold the frame hasn't applied yet."""
        hold = self._screen.get("hold")
        reported = (agent_report(self.frame).get("screen") or {}).get("hold")
        return hold if hold and hold.get("id") != reported else None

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


class FixedBrightnessSwitch(ReframeFrameEntity, SwitchEntity):
    """On while reframe sets the brightness; off leaves it to the frame."""

    @property
    @override
    def is_on(self) -> bool:
        return brightness_set(self.frame) is not None

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        # Keep the brightness the frame has now, so turning this on changes nothing visible.
        value = brightness_reported(self.frame) or 100
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(self.frame_id, {"settings": {"screen_brightness": value}})
        )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(self.frame_id, {"settings": {"screen_brightness": None}})
        )
