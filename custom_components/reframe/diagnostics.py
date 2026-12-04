"""Diagnostics: the entry and the server's last state, without secrets."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant

from .coordinator import ReframeConfigEntry

# slideshow_url holds the frame's secret slideshow key.
TO_REDACT = {CONF_TOKEN, "slideshow_url"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ReframeConfigEntry
) -> dict[str, Any]:
    """The entry's data and the last /api/v1/state."""
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "state": async_redact_data(asdict(coordinator.data), TO_REDACT),
    }
