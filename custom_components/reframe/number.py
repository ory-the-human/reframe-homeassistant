"""Numbers: a kiosk frame's screen brightness, and the frame's number settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import LIGHT_LUX, PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import Frame, ReframeFrameEntity, ReframeSettingEntity, async_add_frame_entities
from .settings import has_setting, known_settings
from .switch import brightness_reported, brightness_set, has_brightness

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class ReframeNumberDescription(NumberEntityDescription):
    """A frame number."""

    exists_fn: Callable[[Frame], bool]


BRIGHTNESS = ReframeNumberDescription(
    key="brightness",
    translation_key="brightness",
    native_min_value=1,
    native_max_value=100,
    native_step=1,
    native_unit_of_measurement=PERCENTAGE,
    mode=NumberMode.SLIDER,
    exists_fn=has_brightness,
)

# The number settings this integration knows, and how each is set.
SETTINGS = {
    "display_interval": NumberMode.BOX,
    "display_volume": NumberMode.SLIDER,
    "screen_dark_lux": NumberMode.BOX,
    "screen_dark_seconds": NumberMode.BOX,
}
# The server's units.
UNITS: dict[str, tuple[str, NumberDeviceClass | None]] = {
    "seconds": (UnitOfTime.SECONDS, NumberDeviceClass.DURATION),
    "%": (PERCENTAGE, None),
    "lux": (LIGHT_LUX, NumberDeviceClass.ILLUMINANCE),
}


def setting_descriptions(frame_settings: dict[str, dict[str, Any]]) -> list[ReframeNumberDescription]:
    """A number for each known number setting the server has."""
    descriptions = []
    for setting in known_settings(frame_settings, "number", SETTINGS):
        if setting.get("min") is None or setting.get("max") is None:
            continue
        key = setting["key"]
        unit, device_class = UNITS.get(setting.get("unit") or "", (setting.get("unit") or None, None))
        descriptions.append(
            ReframeNumberDescription(
                key=key,
                translation_key=key,
                entity_category=EntityCategory.CONFIG,
                device_class=device_class,
                native_min_value=setting["min"],
                native_max_value=setting["max"],
                native_step=1,
                native_unit_of_measurement=unit,
                mode=SETTINGS[key],
                exists_fn=has_setting(key),
            )
        )
    return descriptions


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add brightness and the number settings to each frame that has them."""
    coordinator = entry.runtime_data
    descriptions = (BRIGHTNESS, *setting_descriptions(coordinator.frame_settings))

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> NumberEntity:
        if description is BRIGHTNESS:
            return BrightnessNumber(coordinator, frame_id, description)
        return SettingNumber(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: descriptions, make)


class BrightnessNumber(ReframeFrameEntity, NumberEntity):
    """The fixed brightness; while automatic, the brightness the frame last reported."""

    @property
    @override
    def native_value(self) -> int | None:
        if (self.frame.get("screen") or {}).get("brightness_auto"):
            return brightness_reported(self.frame)
        value = brightness_set(self.frame)
        return value if value is not None else brightness_reported(self.frame)

    @override
    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(
                self.frame_id, {"settings": {"screen_brightness": round(value)}}
            )
        )


class SettingNumber(ReframeSettingEntity, NumberEntity):
    """A whole-number setting."""

    @property
    @override
    def native_value(self) -> int | None:
        try:
            return int(self.setting or "")
        except ValueError:
            return None

    @override
    async def async_set_native_value(self, value: float) -> None:
        await self.async_set_setting(str(round(value)))
