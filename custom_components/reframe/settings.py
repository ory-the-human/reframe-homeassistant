"""A frame's slideshow and screen settings, as reframe describes them at /api/v1/frame-settings."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import re
from typing import Any

# The groups of settings that change what a frame shows; Size and Videos are about syncing.
DISPLAY_GROUPS = frozenset({"Slideshow", "Screen"})
# Has its own controls: Screen brightness and Fixed brightness.
BRIGHTNESS = "screen_brightness"

SCHEDULE = "screen_schedule"
ALWAYS_ON = "always"
# The night when neither the frame nor the server has had one.
DEFAULT_NIGHT = ("23:00", "07:00")

_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


def parse_schedule(value: str | None) -> tuple[str, str] | None:
    """'23:00-07:00' -> ('23:00', '07:00'), off from and on at; None for 'always' and anything else."""
    off, _, on = (value or "").partition("-")
    if _HHMM.fullmatch(off) and _HHMM.fullmatch(on) and off != on:
        return off, on
    return None


def schedule_hours(value: str | None) -> tuple[str, str] | None:
    """The night's hours, also while it's off: 'always 23:00-07:00' is always on, keeping them."""
    value = value or ""
    return parse_schedule(value.removeprefix(ALWAYS_ON + " ") if value.startswith(ALWAYS_ON + " ") else value)


def has_setting(key: str) -> Callable[[dict[str, Any]], bool]:
    """Whether the frame's view lists the setting, i.e. it applies to the frame."""
    return lambda frame: key in (frame.get("settings") or {})


def known_settings(
    frame_settings: Mapping[str, dict[str, Any]], kind: str, keys: Iterable[str]
) -> list[dict[str, Any]]:
    """The settings among keys the server describes, and with the kind expected."""
    return [frame_settings[k] for k in keys if (frame_settings.get(k) or {}).get("kind") == kind]


def display_settings(frame_settings: Mapping[str, dict[str, Any]]) -> set[str]:
    """The slideshow and screen settings, without brightness."""
    return {
        key
        for key, setting in frame_settings.items()
        if setting.get("group") in DISPLAY_GROUPS and key != BRIGHTNESS
    }
