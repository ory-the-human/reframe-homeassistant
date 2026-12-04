"""The reframe frame dashboard card: served by the integration and loaded on every dashboard."""

from __future__ import annotations

import hashlib
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

STATIC_URL = "/reframe_static"
CARD_FILE = "reframe-frame-card.js"
FRONTEND_DIR = Path(__file__).parent / "frontend"


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card and have the frontend load it, cache-busted by the file's own hash.

    The file is served with long cache headers, so the hash (not the version, which only
    changes on release) makes browsers fetch a changed card at once.
    """
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), cache_headers=True)]
    )
    data = await hass.async_add_executor_job((FRONTEND_DIR / CARD_FILE).read_bytes)
    add_extra_js_url(hass, f"{STATIC_URL}/{CARD_FILE}?v={hashlib.sha256(data).hexdigest()[:12]}")
