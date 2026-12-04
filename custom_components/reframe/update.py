"""Updates: the frame agent (approved from here) and the server (shown only)."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.update import UpdateEntity, UpdateEntityDescription, UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ReframeConfigEntry
from .entity import ReframeServerEntity

PARALLEL_UPDATES = 1

AGENT = UpdateEntityDescription(key="agent_update", translation_key="agent")
SERVER = UpdateEntityDescription(key="server_update", translation_key="server")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReframeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the two update entities to the server device."""
    coordinator = entry.runtime_data
    async_add_entities([AgentUpdate(coordinator, AGENT), ServerUpdate(coordinator, SERVER)])


class _ReleaseUpdate(ReframeServerEntity, UpdateEntity):
    """A release reframe's update check knows about."""

    _part: str

    @property
    def _release(self) -> dict[str, Any] | None:
        return (self.server.get("updates") or {}).get(self._part)

    @property
    @override
    def latest_version(self) -> str | None:
        if release := self._release:
            return release.get("version")
        # With update checks off nothing is known about newer releases.
        if (self.server.get("updates") or {}).get("check"):
            return self.installed_version
        return None

    @property
    @override
    def release_url(self) -> str | None:
        return (self._release or {}).get("url")


class AgentUpdate(_ReleaseUpdate):
    """The agent release kiosk frames run; installing approves the newer one."""

    _part = "agent"

    @property
    @override
    def installed_version(self) -> str | None:
        return self.server.get("agent_version")

    @property
    @override
    def supported_features(self) -> UpdateEntityFeature:
        if (self._release or {}).get("compatible"):
            return UpdateEntityFeature.INSTALL
        return UpdateEntityFeature(0)

    @property
    @override
    def release_summary(self) -> str | None:
        release = self._release
        if release and not release.get("compatible") and release.get("min_server"):
            return f"Needs reframe {release['min_server']} or later."
        return None

    @override
    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        await self.coordinator.async_action(self.coordinator.client.update_agent())


class ServerUpdate(_ReleaseUpdate):
    """The server's own version; it updates outside Home Assistant."""

    _part = "server"

    @property
    @override
    def installed_version(self) -> str | None:
        return self.server.get("version")
