"""Base entities for reframe: the server device and one device per frame."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, override

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import ReframeConfigEntry, ReframeCoordinator

type Frame = dict[str, Any]

# A frame shown by cards on Home Assistant dashboards.
HA_KIND = "ha"


def is_ha(frame: Frame) -> bool:
    """Whether the frame is a Home Assistant frame."""
    return frame.get("kind") == HA_KIND


def has_agent(frame: Frame) -> bool:
    """Whether the frame runs reframe's agent (a kiosk frame)."""
    return frame.get("screen") is not None or frame.get("screenshot") is not None


def hand_control(frame: Frame) -> bool:
    """Whether the screen can be held on or off and its brightness set (agent 0.5.0+)."""
    return bool((frame.get("screen") or {}).get("hand_control"))


def slideshow_control(frame: Frame) -> bool:
    """Whether the frame reports what it shows and takes pause, play, next and previous."""
    return bool((frame.get("slideshow") or {}).get("control"))


def agent_report(frame: Frame) -> dict[str, Any]:
    """The agent's last report, or {} before the first."""
    return frame.get("agent") or {}


def server_device_info(coordinator: ReframeCoordinator) -> DeviceInfo:
    """The reframe server's device."""
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.server_id)},
        manufacturer=MANUFACTURER,
        model="reframe server",
        name="reframe",
        sw_version=coordinator.data.server.get("version"),
        configuration_url=coordinator.client.url,
    )


def frame_device_info(coordinator: ReframeCoordinator, frame: Frame) -> DeviceInfo:
    """A frame's device, below the server's."""
    return DeviceInfo(
        identifiers={(DOMAIN, frame["id"])},
        manufacturer=MANUFACTURER,
        model=frame.get("kind_label") or frame.get("kind"),
        name=frame.get("name") or frame["id"],
        sw_version=agent_report(frame).get("agent_version"),
        via_device_id=dr.async_get_device_id_by_identifier(
            coordinator.hass,
            (DOMAIN, coordinator.server_id),
            config_entry_id=coordinator.config_entry.entry_id,
        ),
        configuration_url=f"{coordinator.client.url}/frames/{frame['id']}",
    )


class ReframeEntity(CoordinatorEntity[ReframeCoordinator]):
    """Anything reframe, with a translated name."""

    _attr_has_entity_name = True


class ReframeServerEntity(ReframeEntity):
    """An entity of the server device."""

    def __init__(self, coordinator: ReframeCoordinator, description: EntityDescription) -> None:
        """Set up for the server."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.server_id}_{description.key}"
        self._attr_device_info = server_device_info(coordinator)

    @property
    def server(self) -> dict[str, Any]:
        """The server part of the state."""
        return self.coordinator.data.server


class ReframeFrameEntity(ReframeEntity):
    """An entity of one frame's device."""

    def __init__(
        self, coordinator: ReframeCoordinator, frame_id: str, description: EntityDescription
    ) -> None:
        """Set up for the frame with this id."""
        super().__init__(coordinator)
        self.frame_id = frame_id
        self.entity_description = description
        self._attr_unique_id = f"{frame_id}_{description.key}"
        self._attr_device_info = frame_device_info(coordinator, coordinator.data.frames[frame_id])

    @property
    def frame(self) -> Frame:
        """The frame as the server last reported it."""
        return self.coordinator.data.frames.get(self.frame_id) or {}

    @property
    @override
    def available(self) -> bool:
        exists = getattr(self.entity_description, "exists_fn", None)
        frame = self.coordinator.data.frames.get(self.frame_id)
        return super().available and frame is not None and (exists is None or exists(frame))


class ReframeSettingEntity(ReframeFrameEntity):
    """A frame setting: the frame's own value, or the server's default."""

    def __init__(
        self,
        coordinator: ReframeCoordinator,
        frame_id: str,
        description: EntityDescription,
        setting_key: str | None = None,
    ) -> None:
        """Set up for the setting with the description's key, or setting_key."""
        super().__init__(coordinator, frame_id, description)
        self.setting_key = setting_key or description.key

    @property
    def setting(self) -> str | None:
        """The setting's value as the server stores it."""
        return (self.frame.get("settings") or {}).get(self.setting_key)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"follows_server_default": self.setting_key not in (self.frame.get("own_settings") or [])}

    async def async_set_setting(self, value: str) -> None:
        """Give the frame its own value; the server's default makes it follow the default again."""
        await self.coordinator.async_action(
            self.coordinator.client.update_frame(self.frame_id, {"settings": {self.setting_key: value}})
        )


@callback
def async_add_frame_entities(
    coordinator: ReframeCoordinator,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    descriptions: Callable[[Frame], Iterable[Any]],
    make: Callable[[ReframeCoordinator, str, Any], Entity],
) -> None:
    """Add each frame's entities once the frame reports what they need, now and after each poll.

    descriptions(frame) gives the descriptions that could apply; each one's exists_fn decides.
    """
    added: set[tuple[str, str]] = set()

    @callback
    def _add() -> None:
        new: list[Entity] = []
        frames = coordinator.data.frames
        for frame_id, frame in frames.items():
            for description in descriptions(frame):
                key = (frame_id, description.key)
                if key in added or not description.exists_fn(frame):
                    continue
                added.add(key)
                new.append(make(coordinator, frame_id, description))
        added.intersection_update({k for k in added if k[0] in frames})
        if new:
            async_add_entities(new)

    _add()
    entry.async_on_unload(coordinator.async_add_listener(_add))
