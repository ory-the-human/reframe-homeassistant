"""Polls reframe's /api/v1/state."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass, field
from typing import Any, override

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ReframeApiError, ReframeAuthError, ReframeClient, ReframeError
from .const import DOMAIN, FOLLOW_UP_DELAY, LOGGER, UPDATE_INTERVAL

type ReframeConfigEntry = ConfigEntry[ReframeCoordinator]


@dataclass
class ReframeData:
    """One reply of /api/v1/state."""

    server: dict[str, Any]
    frames: dict[str, dict[str, Any]] = field(default_factory=dict)
    albums: list[dict[str, Any]] = field(default_factory=list)
    albums_error: str | None = None

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> ReframeData:
        """Build from the JSON reply."""
        return cls(
            server=state.get("server") or {},
            frames={f["id"]: f for f in state.get("frames") or [] if f.get("id")},
            albums=list(state.get("albums") or []),
            albums_error=state.get("albums_error"),
        )


class ReframeCoordinator(DataUpdateCoordinator[ReframeData]):
    """Keeps the server's state, asking only for changes (ETag)."""

    config_entry: ReframeConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ReframeConfigEntry,
        client: ReframeClient,
        server_id: str,
    ) -> None:
        """Set up the coordinator for one server."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            always_update=False,
        )
        self.client = client
        self.server_id = server_id
        self.etag: str | None = None
        self._follow_up: CALLBACK_TYPE | None = None

    @override
    async def _async_update_data(self) -> ReframeData:
        try:
            state, etag = await self.client.state(self.etag if self.data else None)
        except ReframeAuthError as err:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except ReframeError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        if state is None:
            return self.data
        self.etag = etag
        return ReframeData.from_state(state)

    async def async_action(self, call: Awaitable[Any]) -> Any:
        """Run a change on the server, then look at the state now and again shortly."""
        try:
            result = await call
        except ReframeAuthError as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except ReframeApiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="api_error",
                translation_placeholders={"message": err.message},
            ) from err
        except ReframeError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.async_refresh()
        self._schedule_follow_up()
        return result

    @callback
    def _schedule_follow_up(self) -> None:
        if self._follow_up:
            self._follow_up()

        @callback
        def _refresh(_now: Any) -> None:
            self._follow_up = None
            self.config_entry.async_create_background_task(
                self.hass, self.async_refresh(), "reframe follow-up refresh"
            )

        self._follow_up = async_call_later(self.hass, FOLLOW_UP_DELAY, _refresh)

    @override
    async def async_shutdown(self) -> None:
        if self._follow_up:
            self._follow_up()
            self._follow_up = None
        await super().async_shutdown()
