"""A small client for reframe's JSON API (/api/v1)."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Any
from urllib.parse import quote, urlsplit

import aiohttp

API = "/api/v1"
TIMEOUT = aiohttp.ClientTimeout(total=15)
# Videos can take a while to send; only waiting for the server counts.
STREAM_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=60)
ENGINE = "/static/slideshow-engine.js"


class ReframeError(Exception):
    """Any failure talking to reframe."""


class ReframeConnectionError(ReframeError):
    """The server can't be reached or sent something that isn't the API."""


class ReframeAuthError(ReframeError):
    """The token was refused (401)."""


class ReframeApiError(ReframeError):
    """The server refused a request with one of its error codes."""

    def __init__(self, status: int, code: str, message: str) -> None:
        """Keep the status and the server's code."""
        super().__init__(message or code or str(status))
        self.status = status
        self.code = code
        self.message = message or code or str(status)


def normalize_url(url: str) -> str:
    """Turn what a person types into the server's base URL."""
    url = url.strip()
    if "://" not in url:
        url = f"http://{url}"
    url = url.rstrip("/")
    if url.endswith(API):
        url = url[: -len(API)].rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(url)
    return url


class ReframeClient:
    """Calls one reframe server, with an API token unless the server has no password."""

    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        """Set up for the server at url."""
        self._session = session
        self.url = url.rstrip("/")
        self._token = token

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        if extra:
            headers.update(extra)
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        api: bool = True,
    ) -> tuple[int, Any, dict[str, str]]:
        """Send a request; return the status, the JSON body (or bytes) and headers."""
        url = f"{self.url}{API if api else ''}{path}"
        kwargs: dict[str, Any] = {"headers": self._headers(headers), "timeout": TIMEOUT}
        if body is not None or method in ("POST", "PUT", "PATCH"):
            # reframe refuses a POST without a JSON content type, even when empty.
            kwargs["json"] = body if body is not None else {}
        try:
            async with self._session.request(method, url, **kwargs) as resp:
                status = resp.status
                reply_headers = {k.lower(): v for k, v in resp.headers.items()}
                content_type = (resp.content_type or "").lower()
                if status == 401:
                    raise ReframeAuthError("token refused")
                if status in (204, 304):
                    return status, None, reply_headers
                if content_type == "application/json":
                    data = await resp.json()
                else:
                    data = await resp.read()
        except ReframeError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ReframeConnectionError(str(err) or type(err).__name__) from err
        except ValueError as err:
            raise ReframeConnectionError("not a reframe server") from err
        if status >= 400:
            error = data.get("error") if isinstance(data, dict) else None
            if not isinstance(error, dict):
                raise ReframeConnectionError(f"HTTP {status}")
            raise ReframeApiError(status, str(error.get("code") or ""), str(error.get("message") or ""))
        return status, data, reply_headers

    async def _json(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        _, data, _ = await self._request(method, path, body)
        if data is not None and not isinstance(data, dict):
            raise ReframeConnectionError("not a reframe server")
        return data

    # Reading

    async def server(self) -> dict[str, Any]:
        """GET /server."""
        return await self._json("GET", "/server")

    async def state(self, etag: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
        """GET /state; (None, etag) when it hasn't changed since etag."""
        headers = {"If-None-Match": etag} if etag else None
        status, data, reply_headers = await self._request("GET", "/state", headers=headers)
        if status == 304:
            return None, etag
        if not isinstance(data, dict) or "frames" not in data:
            raise ReframeConnectionError("not a reframe server")
        return data, reply_headers.get("etag")

    async def frame_settings(self) -> list[dict[str, Any]]:
        """GET /frame-settings: what each frame setting is."""
        data = await self._json("GET", "/frame-settings")
        settings = (data or {}).get("settings")
        if not isinstance(settings, list):
            raise ReframeConnectionError("not a reframe server")
        return [s for s in settings if isinstance(s, dict) and s.get("key")]

    async def image(self, path: str) -> tuple[bytes | None, str | None]:
        """GET an image under /api/v1; (None, None) when there's none (404)."""
        try:
            _, data, headers = await self._request("GET", path)
        except ReframeApiError as err:
            if err.status == 404:
                return None, None
            raise
        if not isinstance(data, bytes):
            return None, None
        return data, headers.get("content-type")

    async def playlist(self, frame_id: str, etag: str | None = None) -> tuple[Any, str | None]:
        """GET /frames/<id>/playlist; (None, etag) when it hasn't changed since etag."""
        headers = {"If-None-Match": etag} if etag else None
        status, data, reply_headers = await self._request(
            "GET", f"/frames/{frame_id}/playlist", headers=headers
        )
        if status == 304:
            return None, etag
        if not isinstance(data, dict):
            raise ReframeConnectionError("not a playlist")
        return data, reply_headers.get("etag")

    def media(
        self, frame_id: str, name: str, headers: dict[str, str]
    ) -> AbstractAsyncContextManager[aiohttp.ClientResponse]:
        """GET /frames/<id>/media/<name>, unread, for streaming it on."""
        url = f"{self.url}{API}/frames/{frame_id}/media/{quote(name, safe='')}"
        return self._session.get(url, headers=self._headers(headers), timeout=STREAM_TIMEOUT)

    async def engine(self) -> bytes:
        """The slideshow engine module, /static/slideshow-engine.js."""
        _, data, _ = await self._request("GET", ENGINE, api=False)
        if not isinstance(data, bytes):
            raise ReframeConnectionError("not the slideshow engine")
        return data

    # Changing

    async def create_frame(self, kind: str, name: str, album_ids: list[str] | None = None) -> dict[str, Any]:
        """POST /frames: a new frame, showing these albums or every album."""
        body: dict[str, Any] = {"kind": kind, "name": name}
        if album_ids:
            body["albums"] = album_ids
        frame = await self._json("POST", "/frames", body)
        if not isinstance(frame, dict) or not frame.get("id"):
            raise ReframeConnectionError("not a frame")
        return frame

    async def viewer(self, frame_id: str, body: dict[str, Any]) -> None:
        """POST /frames/<id>/viewers: a card showing the frame checks in."""
        await self._json("POST", f"/frames/{frame_id}/viewers", body)

    async def update_frame(self, frame_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """PATCH /frames/<id>."""
        return await self._json("PATCH", f"/frames/{frame_id}", changes)

    async def hold_screen(self, frame_id: str, on: bool, until: int | None = None) -> dict[str, Any]:
        """PUT /frames/<id>/screen."""
        return await self._json("PUT", f"/frames/{frame_id}/screen", {"on": on, "until": until})

    async def follow_schedule(self, frame_id: str, follow: bool) -> dict[str, Any]:
        """PUT /frames/<id>/screen/schedule: follow the schedule (ending any hold) or not."""
        return await self._json("PUT", f"/frames/{frame_id}/screen/schedule", {"follow": follow})

    async def set_frame_albums(self, frame_id: str, album_ids: list[str] | None) -> dict[str, Any]:
        """PUT /frames/<id>/albums: exactly these albums, or every album for None."""
        body = {"every": True} if album_ids is None else {"albums": album_ids}
        return await self._json("PUT", f"/frames/{frame_id}/albums", body)

    # Actions

    async def sync(self) -> None:
        """POST /sync."""
        await self._json("POST", "/sync")

    async def screenshot(self, frame_id: str) -> None:
        """POST /frames/<id>/screenshot."""
        await self._json("POST", f"/frames/{frame_id}/screenshot")

    async def reboot(self, frame_id: str) -> None:
        """POST /frames/<id>/reboot."""
        await self._json("POST", f"/frames/{frame_id}/reboot")

    async def slideshow(self, frame_id: str, action: str) -> None:
        """POST /frames/<id>/slideshow: pause, play, next or previous."""
        await self._json("POST", f"/frames/{frame_id}/slideshow", {"action": action})

    async def update_agent(self) -> None:
        """POST /updates/agent."""
        await self._json("POST", "/updates/agent")
