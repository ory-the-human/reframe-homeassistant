"""Sensors of the server and its frames."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import LIGHT_LUX, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .coordinator import ReframeConfigEntry, ReframeCoordinator
from .entity import (
    Frame,
    ReframeFrameEntity,
    ReframeServerEntity,
    agent_report,
    async_add_frame_entities,
    has_agent,
    is_ha,
)

PARALLEL_UPDATES = 0

STATUSES = ["ok", "warn", "error", "off"]


def _time(value: Any) -> datetime | None:
    return dt_util.utc_from_timestamp(value) if isinstance(value, (int, float)) else None


def _host(address: str | None) -> str | None:
    """192.168.1.50:5555 -> 192.168.1.50."""
    if not address:
        return None
    if address.startswith("["):
        return address[1:].split("]", 1)[0]
    return address.rsplit(":", 1)[0] if address.count(":") == 1 else address


def _enum(value: Any, options: list[str]) -> str | None:
    return value if value in options else None


@dataclass(frozen=True, kw_only=True)
class ReframeFrameSensorDescription(SensorEntityDescription):
    """A frame sensor."""

    value_fn: Callable[[Frame], StateType | datetime]
    exists_fn: Callable[[Frame], bool]
    attrs_fn: Callable[[Frame], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class ReframeServerSensorDescription(SensorEntityDescription):
    """A server sensor."""

    value_fn: Callable[[dict[str, Any]], StateType | datetime]
    attrs_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


FRAME_SENSORS = (
    ReframeFrameSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUSES,
        value_fn=lambda f: _enum((f.get("status") or {}).get("state"), STATUSES),
        attrs_fn=lambda f: {"text": (f.get("status") or {}).get("text")},
        exists_fn=lambda f: True,
    ),
    ReframeFrameSensorDescription(
        key="viewers",
        translation_key="viewers",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda f: (f.get("viewers") or {}).get("count", 0),
        attrs_fn=lambda f: {"last_seen": _time((f.get("viewers") or {}).get("last_seen"))},
        exists_fn=is_ha,
    ),
    ReframeFrameSensorDescription(
        key="photos",
        translation_key="photos",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda f: f.get("photos"),
        exists_fn=lambda f: "photos" in f,
    ),
    ReframeFrameSensorDescription(
        key="screen_status",
        translation_key="screen_status",
        value_fn=lambda f: (f.get("screen") or {}).get("text"),
        attrs_fn=lambda f: {"reason": (f.get("screen") or {}).get("why")},
        exists_fn=lambda f: f.get("screen") is not None,
    ),
    ReframeFrameSensorDescription(
        key="illuminance",
        device_class=SensorDeviceClass.ILLUMINANCE,
        native_unit_of_measurement=LIGHT_LUX,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda f: (f.get("screen") or {}).get("lux"),
        exists_fn=lambda f: (f.get("screen") or {}).get("lux") is not None,
    ),
    ReframeFrameSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda f: _time(agent_report(f).get("reported_at")),
        exists_fn=has_agent,
    ),
    ReframeFrameSensorDescription(
        key="address",
        translation_key="address",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda f: _host(f.get("address")),
        exists_fn=lambda f: f.get("kind") == "cozyla_adb",
    ),
)


@cache
def _temperature(name: str) -> ReframeFrameSensorDescription:
    label = name.upper() if len(name) <= 3 else name.replace("_", " ").capitalize()
    return ReframeFrameSensorDescription(
        key=f"temperature_{name}",
        translation_key="temperature",
        translation_placeholders={"sensor": label},
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda f: (agent_report(f).get("temperatures") or {}).get(name),
        exists_fn=lambda f: name in (agent_report(f).get("temperatures") or {}),
    )


def frame_sensors(frame: Frame) -> Iterable[ReframeFrameSensorDescription]:
    """The fixed sensors and one per temperature the agent reports."""
    yield from FRAME_SENSORS
    for name in agent_report(frame).get("temperatures") or {}:
        yield _temperature(str(name))


def _last_sync(server: dict[str, Any]) -> dict[str, Any]:
    return (server.get("sync") or {}).get("last") or {}


SERVER_SENSORS = (
    ReframeServerSensorDescription(
        key="last_sync",
        translation_key="last_sync",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda s: _time(_last_sync(s).get("finished")),
        attrs_fn=lambda s: {
            "error": _last_sync(s).get("error"),
            "frames": _last_sync(s).get("frames"),
            "frames_failed": _last_sync(s).get("frames_failed"),
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the server's sensors, and each frame's as it reports them."""
    coordinator = entry.runtime_data
    async_add_entities(ServerSensor(coordinator, d) for d in SERVER_SENSORS)

    def make(coordinator: ReframeCoordinator, frame_id: str, description: Any) -> SensorEntity:
        return FrameSensor(coordinator, frame_id, description)

    async_add_frame_entities(coordinator, entry, async_add_entities, frame_sensors, make)


class ServerSensor(ReframeServerEntity, SensorEntity):
    """A sensor of the server."""

    entity_description: ReframeServerSensorDescription

    @property
    def native_value(self) -> StateType | datetime:
        """The value from the server's state."""
        return self.entity_description.value_fn(self.server)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """More about the value."""
        fn = self.entity_description.attrs_fn
        return fn(self.server) if fn else None


class FrameSensor(ReframeFrameEntity, SensorEntity):
    """A sensor of a frame."""

    entity_description: ReframeFrameSensorDescription

    @property
    def native_value(self) -> StateType | datetime:
        """The value from the frame's state."""
        return self.entity_description.value_fn(self.frame)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """More about the value."""
        fn = self.entity_description.attrs_fn
        return fn(self.frame) if fn else None
