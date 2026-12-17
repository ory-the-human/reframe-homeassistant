"""The dashboard card: served by the integration and loaded on every dashboard."""

from __future__ import annotations

import hashlib
from http import HTTPStatus
from pathlib import Path
import shutil
import subprocess

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.core import HomeAssistant

ROOT = Path(__file__).parent.parent
CARD = ROOT / "custom_components/reframe/frontend/reframe-frame-card.js"
VERSION = hashlib.sha256(
    CARD.read_bytes() + (ROOT / "custom_components/reframe/frontend/slideshow-engine.js").read_bytes()
).hexdigest()[:12]
NODE = shutil.which("node")


async def test_card_registered(hass: HomeAssistant, setup_integration: MockConfigEntry) -> None:
    """Every dashboard loads the card, cache-busted by the hash of the card and engine."""
    assert f"/reframe_static/reframe-frame-card.js?v={VERSION}" in hass.data[DATA_EXTRA_MODULE_URL].urls


async def test_card_served(
    hass_client_no_auth: ClientSessionGenerator, setup_integration: MockConfigEntry
) -> None:
    """The card's file is served as JavaScript, before the frontend has signed in."""
    client = await hass_client_no_auth()
    resp = await client.get(f"/reframe_static/reframe-frame-card.js?v={VERSION}")
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == CARD.read_bytes()
    assert resp.content_type in ("text/javascript", "application/javascript")

    resp = await client.get("/reframe_static/nope.js")
    assert resp.status == HTTPStatus.NOT_FOUND


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_card_javascript() -> None:
    """The card parses, and its slideshow session passes its tests (tests/js)."""
    subprocess.run([NODE, "--check", str(CARD)], check=True, capture_output=True)
    result = subprocess.run(
        [NODE, "--test", str(ROOT / "tests/js/card.test.mjs")], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
