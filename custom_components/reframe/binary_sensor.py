"""Binary sensors: whether a kiosk frame checks in, and the server's sync."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import (
    Frame,
    ReframeFrameEntity,
    ReframeServerEntity,
    agent_report,
    async_add_frame_entities,
    has_agent,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ReframeFrameBinaryDescription(BinarySensorEntityDescription):
    """A frame binary sensor."""

    value_fn: Callable[[Frame], bool | None]
    exists_fn: Callable[[Frame], bool]


@dataclass(frozen=True, kw_only=True)
class ReframeServerBinaryDescription(BinarySensorEntityDescription):
    """A server binary sensor."""

    value_fn: Callable[[dict[str, Any]], bool | None]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


def _last_sync(server: dict[str, Any]) -> dict[str, Any] | None:
    return (server.get("sync") or {}).get("last")


def _sync_problem(server: dict[str, Any]) -> bool | None:
    last = _last_sync(server)
    if last is None:
        return None
    return bool(last.get("error")) or bool(last.get("frames_failed"))


ONLINE = ReframeFrameBinaryDescription(
    key="online",
    translation_key="online",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
    # No report yet means the agent hasn't been heard from.
    value_fn=lambda f: bool(agent_report(f).get("online")),
    exists_fn=has_agent,
)

SERVER_BINARY_SENSORS = (
    ReframeServerBinaryDescription(
        key="syncing",
        translation_key="syncing",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda s: (s.get("sync") or {}).get("running"),
    ),
    ReframeServerBinaryDescription(
        key="sync_problem",
        translation_key="sync_problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_sync_problem,
        attrs_fn=lambda s: {"error": (_last_sync(s) or {}).get("error")},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the server's binary sensors and each kiosk frame's."""
    coordinator = entry.runtime_data
    async_add_entities(ServerBinarySensor(coordinator, d) for d in SERVER_BINARY_SENSORS)

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> BinarySensorEntity:
        return FrameBinarySensor(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, lambda _: (ONLINE,), make)


class ServerBinarySensor(ReframeServerEntity, BinarySensorEntity):
    """A binary sensor of the server."""

    entity_description: ReframeServerBinaryDescription

    @property
    def is_on(self) -> bool | None:
        """From the server's state."""
        return self.entity_description.value_fn(self.server)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """More about the state."""
        fn = self.entity_description.attrs_fn
        return fn(self.server) if fn else None


class FrameBinarySensor(ReframeFrameEntity, BinarySensorEntity):
    """A binary sensor of a frame."""

    entity_description: ReframeFrameBinaryDescription

    @property
    def is_on(self) -> bool | None:
        """From the frame's state."""
        return self.entity_description.value_fn(self.frame)
