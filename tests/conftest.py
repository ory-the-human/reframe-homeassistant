"""Fixtures: a fake reframe server behind Home Assistant's aiohttp mocker."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import re
from typing import Any

from aiohttp import ClientConnectionError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockModule, mock_integration
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.reframe.const import DOMAIN
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, UrlManager
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

URL = "http://192.168.1.10:1992"
TOKEN = "rf_good"
SERVER_ID = "s-1a2b3c4d5e6f"
FIXTURES = Path(__file__).parent / "fixtures"
PNG = b"\x89PNG\r\n\x1a\nfake"
JPEG = b"\xff\xd8\xff\xe0fake"
# A video bigger than one streamed chunk.
VIDEO = bytes(range(256)) * 1000
ENGINE_JS = b"export function start(root, options) {}\n"
PLAYLIST = {
    "display": {"interval": 15, "layout": "pair"},
    "page_version": "7",
    "items": [
        {"name": "beach.jpg", "kind": "photo", "width": 4000, "height": 3000, "taken": 1764000000},
        {"name": "waves.mp4", "kind": "video", "width": 1920, "height": 1080, "taken": None},
    ],
}
MEDIA = {"beach.jpg": (JPEG, "image/jpeg"), "waves.mp4": (VIDEO, "video/mp4")}


def fixture(name: str) -> Any:
    """Load a JSON fixture."""
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None, hass: HomeAssistant) -> None:
    """Load custom_components/ in every test, with a stand-in for the frontend.

    The real frontend needs the frontend's files installed; the card only adds a module URL to it.
    """

    async def setup_frontend(hass: HomeAssistant, config: ConfigType) -> bool:
        hass.data[DATA_EXTRA_MODULE_URL] = UrlManager(lambda *_: None, [])
        return True

    mock_integration(hass, MockModule("frontend", async_setup=setup_frontend))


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
            fixture("ha_frame.json"),
        ]
        self.albums: list[dict[str, Any]] = fixture("albums.json")
        self.frame_settings: list[dict[str, Any]] = fixture("frame_settings.json")["settings"]
        self.token = TOKEN
        self.version = 1
        self.down = False
        self.next_frame = 1
        # Viewer check-ins by frame id.
        self.viewers: dict[str, list[Any]] = {}
        api = f"{URL}/api/v1"
        mock.get(f"{api}/server", side_effect=self._server)
        mock.get(f"{api}/state", side_effect=self._state)
        mock.get(f"{api}/frame-settings", side_effect=self._frame_settings)
        mock.get(re.compile(r"/api/v1/frames/[^/]+/showing$"), side_effect=self._showing)
        mock.get(re.compile(r"/api/v1/frames/[^/]+/screenshot\.png$"), side_effect=self._screenshot)
        mock.get(re.compile(r"/api/v1/frames/[^/]+/playlist$"), side_effect=self._playlist)
        mock.get(re.compile(r"/api/v1/frames/[^/]+/media/[^/]+$"), side_effect=self._media)
        mock.get(f"{URL}/static/slideshow-engine.js", side_effect=self._engine)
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

    def headers(self, path: str) -> list[dict[str, str]]:
        """The headers of the GET requests sent to path."""
        return [
            dict(headers or {})
            for m, url, _, headers in self.mock.mock_calls
            if m.lower() == "get" and url.path == path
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

    async def _playlist(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if refused := self._check(method, url):
            return refused
        if self.frame(url.path.split("/")[4])["kind"] not in ("web", "ha"):
            return self._reply(
                method, url, 404, {"error": {"code": "not_found", "message": "No such frame."}}
            )
        if self._headers().get("If-None-Match") == '"p1"':
            return self._reply(method, url, 304, ETag='"p1"')
        return self._reply(method, url, body=copy.deepcopy(PLAYLIST), ETag='"p1"')

    async def _media(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if refused := self._check(method, url):
            return refused
        name = url.path.rsplit("/", 1)[1]
        if name not in MEDIA:
            return self._reply(method, url, 404, {"error": {"code": "not_found", "message": "No such file."}})
        body, content_type = MEDIA[name]
        headers = {"Content-Type": content_type, "ETag": f'"{name}"', "Accept-Ranges": "bytes"}
        sent = self._headers()
        if sent.get("If-None-Match") == headers["ETag"]:
            return self._reply(method, url, 304, **headers)
        if match := re.fullmatch(r"bytes=(\d+)-(\d*)", sent.get("Range", "")):
            start = int(match[1])
            end = min(int(match[2] or len(body) - 1), len(body) - 1)
            if start >= len(body):
                return self._reply(method, url, 416, b"", **{"Content-Range": f"bytes */{len(body)}"})
            part = body[start : end + 1]
            headers.update(
                {"Content-Range": f"bytes {start}-{end}/{len(body)}", "Content-Length": str(len(part))}
            )
            return self._reply(method, url, 206, part, **headers)
        return self._reply(method, url, 200, body, **{**headers, "Content-Length": str(len(body))})

    async def _engine(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if self.down:
            return AiohttpClientMockResponse(method, url, exc=ClientConnectionError("down"))
        return self._reply(method, url, body=ENGINE_JS, **{"Content-Type": "text/javascript; charset=utf-8"})

    def _create(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        names = {a["id"]: a["name"] for a in self.albums}
        albums = data.get("albums")
        if albums is not None and (not albums or any(i not in names for i in albums)):
            return self._reply(
                method, url, 404, {"error": {"code": "not_found", "message": "No such album."}}
            )
        frame = {
            **fixture("ha_frame.json"),
            "id": f"f-new{self.next_frame}",
            "name": data["name"],
            "every_album": albums is None,
            "albums": [{"id": i, "name": names[i]} for i in albums or []],
            "own_settings": [],
            "status": {"state": "off", "text": "Not on screen"},
            "viewers": {"count": 0, "last_seen": None},
            "slideshow": {
                "control": True,
                "paused": False,
                "showing": None,
                "timeline": {"start": 1764700000.0, "paused_at": None},
            },
        }
        self.next_frame += 1
        self.frames.append(frame)
        return self._reply(method, url, 201, frame, Location=f"/api/v1/frames/{frame['id']}")

    def _viewer(self, method: str, url: Any, frame: dict[str, Any], data: Any) -> AiohttpClientMockResponse:
        if frame["kind"] != "ha":
            return self._reply(method, url, 409, {"error": {"code": "not_ha", "message": "Not an ha frame."}})
        if not isinstance(data, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(data.get("viewer"))):
            return self._reply(
                method, url, 400, {"error": {"code": "bad_request", "message": "Give viewer."}}
            )
        self.viewers.setdefault(frame["id"], []).append(data)
        return self._reply(method, url, 204)

    async def _change(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if refused := self._check(method, url):
            return refused
        parts = url.path.removeprefix("/api/v1/").split("/")
        if len(parts) == 3 and parts[0] == "frames" and parts[2] == "viewers":
            return self._viewer(method, url, self.frame(parts[1]), data)
        self.changed()
        if parts == ["frames"] and method.upper() == "POST":
            return self._create(method, url, data)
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
                if timeline := frame["slideshow"].get("timeline"):
                    # Enough like reframe's: a pause holds, next and previous move the start.
                    shift = {"next": -10.0, "previous": 10.0}.get(data["action"], 0.0)
                    frame["slideshow"]["timeline"] = {
                        "start": timeline["start"] + shift,
                        "paused_at": 1764700100.0 if data["action"] == "pause" else None,
                    }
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
