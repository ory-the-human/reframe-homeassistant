"""Fixtures: a fake reframe server behind Home Assistant's aiohttp mocker."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import re
from typing import Any

from aiohttp import ClientConnectionError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.reframe.const import DOMAIN
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant

URL = "http://192.168.1.10:1992"
TOKEN = "rf_good"
SERVER_ID = "s-1a2b3c4d5e6f"
FIXTURES = Path(__file__).parent / "fixtures"
PNG = b"\x89PNG\r\n\x1a\nfake"
JPEG = b"\xff\xd8\xff\xe0fake"


def fixture(name: str) -> Any:
    """Load a JSON fixture."""
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


class FakeReframe:
    """Answers /api/v1 like docs/api.md, from fixtures it lets tests change."""

    def __init__(self, mock: AiohttpClientMocker) -> None:
        """Register the routes."""
        self.mock = mock
        self.server: dict[str, Any] = fixture("server.json")
        self.frames: list[dict[str, Any]] = [
            fixture("kiosk_frame.json"),
            fixture("old_kiosk_frame.json"),
            fixture("web_frame.json"),
        ]
        self.albums: list[dict[str, Any]] = fixture("albums.json")
        self.frame_settings: list[dict[str, Any]] = fixture("frame_settings.json")["settings"]
        self.token = TOKEN
        self.version = 1
        self.down = False
        api = f"{URL}/api/v1"
        mock.get(f"{api}/server", side_effect=self._server)
        mock.get(f"{api}/state", side_effect=self._state)
        mock.get(f"{api}/frame-settings", side_effect=self._frame_settings)
        mock.get(re.compile(r"/api/v1/frames/[^/]+/showing$"), side_effect=self._showing)
        mock.get(re.compile(r"/api/v1/frames/[^/]+/screenshot\.png$"), side_effect=self._screenshot)
        for method in ("post", "put", "patch", "delete"):
            mock.request(method, re.compile(r"/api/v1/"), side_effect=self._change)

    def frame(self, frame_id: str) -> dict[str, Any]:
        """A frame by id."""
        return next(f for f in self.frames if f["id"] == frame_id)

    def changed(self) -> None:
        """Make the next poll a full reply."""
        self.version += 1

    def calls(self, method: str, path: str) -> list[Any]:
        """The bodies of the requests sent to path."""
        return [
            data
            for m, url, data, _ in self.mock.mock_calls
            if m.lower() == method.lower() and url.path == f"/api/v1{path}"
        ]

    def _headers(self) -> dict[str, str]:
        return self.mock.mock_calls[-1][3] or {}

    def _reply(
        self, method: str, url: Any, status: int = 200, body: Any = None, **headers: str
    ) -> AiohttpClientMockResponse:
        if body is not None and not isinstance(body, bytes):
            headers.setdefault("Content-Type", "application/json")
            body = json.dumps(body).encode()
        return AiohttpClientMockResponse(method, url, status=status, response=body, headers=headers)

    def _check(self, method: str, url: Any) -> AiohttpClientMockResponse | None:
        if self.down:
            return AiohttpClientMockResponse(method, url, exc=ClientConnectionError("down"))
        auth = self._headers().get("Authorization")
        # Without a password the API is open, but a token that is sent is still checked.
        if (self.token is not None or auth is not None) and auth != f"Bearer {self.token}":
            return self._reply(method, url, 401, {"error": {"code": "unauthorized", "message": "Sign in."}})
        return None

    async def _server(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return self._check(method, url) or self._reply(method, url, body=self.server, ETag='"s"')

    async def _state(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if refused := self._check(method, url):
            return refused
        etag = f'"v{self.version}"'
        if self._headers().get("If-None-Match") == etag:
            return self._reply(method, url, 304, ETag=etag)
        body = {"server": self.server, "frames": self.frames, "albums": self.albums, "albums_error": None}
        return self._reply(method, url, body=copy.deepcopy(body), ETag=etag)

    async def _frame_settings(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return self._check(method, url) or self._reply(
            method, url, body={"settings": copy.deepcopy(self.frame_settings)}
        )

    async def _showing(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return self._check(method, url) or self._reply(
            method, url, body=JPEG, **{"Content-Type": "image/jpeg"}
        )

    async def _screenshot(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return self._check(method, url) or self._reply(method, url, body=PNG, **{"Content-Type": "image/png"})

    async def _change(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if refused := self._check(method, url):
            return refused
        parts = url.path.removeprefix("/api/v1/").split("/")
        self.changed()
        if parts[0] == "frames" and len(parts) >= 2:
            frame = self.frame(parts[1])
            action = parts[2] if len(parts) > 2 else None
            if action == "slideshow":
                if not (frame.get("slideshow") or {}).get("control"):
                    return self._reply(
                        method,
                        url,
                        409,
                        {"error": {"code": "no_control", "message": "The frame can't do this."}},
                    )
                frame["slideshow"]["paused"] = data["action"] == "pause"
                return self._reply(method, url, 202, {})
            if action == "screen" and parts[3:] == ["schedule"]:
                return self._follow_schedule(method, url, frame, data)
            if action == "screen":
                if method.upper() == "PUT":
                    frame["screen"]["hold"] = {"id": "h-new", "on": data["on"], "until": data.get("until")}
                    frame["screen"]["hold_pending"] = True
                else:
                    frame["screen"].update(hold=None, hold_pending=False)
                return self._reply(method, url, body=frame)
            if action == "albums":
                self._albums(frame, data)
                return self._reply(method, url, body=frame)
            if action is None and method.upper() == "PATCH":
                if error := self._settings(frame, data.get("settings") or {}):
                    return self._reply(method, url, 400, {"error": {"code": "invalid", "message": error}})
                return self._reply(method, url, body=frame)
        return self._reply(method, url, 202, {"started": True})

    def _follow_schedule(
        self, method: str, url: Any, frame: dict[str, Any], data: Any
    ) -> AiohttpClientMockResponse:
        if not isinstance(data, dict) or not isinstance(data.get("follow"), bool):
            return self._reply(method, url, 400, {"error": {"code": "invalid", "message": "Give follow."}})
        if not frame["screen"].get("hand_control"):
            return self._reply(
                method,
                url,
                409,
                {"error": {"code": "agent_too_old", "message": "The frame's agent is too old."}},
            )
        frame["screen"]["follow_schedule"] = data["follow"]
        if data["follow"]:
            # Following the schedule again ends any hold.
            frame["screen"].update(hold=None, hold_pending=False)
        return self._reply(method, url, body=frame)

    def _settings(self, frame: dict[str, Any], changes: dict[str, Any]) -> str | None:
        """Apply setting changes as reframe does, or say why they're refused."""
        described = {s["key"]: s for s in self.frame_settings}
        defaults = {key: s["default"] for key, s in described.items()}
        values: dict[str, str] = {}
        for key, value in changes.items():
            if key not in defaults:
                return f"no frame setting {key!r}"
            value = "" if value is None else str(value)
            if key == "screen_schedule" and value not in ("", "always"):
                off, _, on = value.removeprefix("always ").partition("-")
                if not (re.fullmatch(r"\d\d:\d\d", off) and re.fullmatch(r"\d\d:\d\d", on)) or off == on:
                    return "schedule: give 'always' or the hours the screen is off, like 23:00-07:00."
            if value and described[key]["kind"] == "number":
                low, high = described[key]["min"], described[key]["max"]
                if not value.isdigit() or not low <= int(value) <= high:
                    return f"{described[key]['name']}: give a whole number from {low} to {high}."
            values[key] = value
        own = set(frame["own_settings"])
        for key, value in values.items():
            # The view lists only the settings that apply to the frame.
            if key in frame["settings"]:
                frame["settings"][key] = value or defaults[key]
            # An empty value, or the default, follows the server's default.
            if value and value != defaults[key]:
                own.add(key)
            else:
                own.discard(key)
        frame["own_settings"] = sorted(own)
        if "screen_brightness" in values and frame.get("screen"):
            # The frame applies it, even when the setting doesn't change.
            auto = not values["screen_brightness"]
            frame["screen"].update(brightness_auto=auto, brightness_setting_auto=auto)
        return None

    def _albums(self, frame: dict[str, Any], data: dict[str, Any]) -> None:
        names = {a["id"]: a["name"] for a in self.albums}
        frame["every_album"] = bool(data.get("every"))
        frame["albums"] = (
            [] if frame["every_album"] else [{"id": i, "name": names[i]} for i in data["albums"]]
        )


@pytest.fixture
def reframe(aioclient_mock: AiohttpClientMocker) -> FakeReframe:
    """The fake server."""
    return FakeReframe(aioclient_mock)


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """A config entry for the fake server."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="reframe (192.168.1.10)",
        unique_id=SERVER_ID,
        data={CONF_URL: URL, CONF_TOKEN: TOKEN},
    )


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> MockConfigEntry:
    """The integration set up against the fake server."""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
