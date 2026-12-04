"""Diagnostics leave the token and slideshow keys out."""

from __future__ import annotations

import json

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant

from .conftest import TOKEN


async def test_diagnostics(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, setup_integration: MockConfigEntry
) -> None:
    """The token is redacted, the state is there."""
    result = await get_diagnostics_for_config_entry(hass, hass_client, setup_integration)
    assert result["entry"]["token"] == "**REDACTED**"
    assert result["state"]["frames"]["f-3a9c01"]["slideshow_url"] == "**REDACTED**"
    assert result["state"]["server"]["id"] == "s-1a2b3c4d5e6f"
    dumped = json.dumps(result)
    assert TOKEN not in dumped
    assert "secret-key" not in dumped
