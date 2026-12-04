"""Pass-through views for Home Assistant frames: the card reaches reframe only through these."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

import aiohttp
from aiohttp import web

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView

from .api import ReframeApiError, ReframeError
from .const import LOGGER
from .coordinator import ReframeCoordinator
from .frames import ha_frame, loaded_coordinator

BASE = "/api/reframe/{entry_id}"
FRAME = BASE + "/frames/{frame_id}"
CHUNK = 64 * 1024

# Headers a media request and its reply carry through.
MEDIA_REQUEST_HEADERS = ("Range", "If-Range", "If-None-Match", "If-Modified-Since")
MEDIA_REPLY_HEADERS = (
    "Content-Type",
    "Content-Length",
    "Content-Range",
    "Accept-Ranges",
    "ETag",
    "Last-Modified",
    "Cache-Control",
)


@callback
def async_register_views(hass: HomeAssistant) -> None:
    """Register the views."""
    for view in (PlaylistView, MediaView, ViewersView, EngineView):
        hass.http.register_view(view())


def _message(message: str, status: HTTPStatus) -> web.Response:
    return HomeAssistantView.json({"message": message}, status)


def _not_found() -> web.Response:
    return _message("No such Home Assistant frame", HTTPStatus.NOT_FOUND)


def _error(err: ReframeError) -> web.Response:
    """reframe's own refusals go through; anything else is a bad gateway."""
    if isinstance(err, ReframeApiError):
        return HomeAssistantView.json(
            {"error": {"code": err.code, "message": err.message}}, status_code=err.status
        )
    LOGGER.debug("reframe pass-through failed: %s", err)
    return _message(f"Can't reach reframe: {err}", HTTPStatus.BAD_GATEWAY)


def _frame(request: web.Request, entry_id: str, frame_id: str) -> ReframeCoordinator | None:
    found = ha_frame(request.app[KEY_HASS], entry_id, frame_id)
    return found[0] if found else None


class PlaylistView(HomeAssistantView):
    """The frame's playlist as reframe's slideshow gets it."""

    url = FRAME + "/playlist"
    name = "api:reframe:frame:playlist"

    async def get(self, request: web.Request, entry_id: str, frame_id: str) -> web.Response:
        """GET the playlist, with its ETag."""
        if (coordinator := _frame(request, entry_id, frame_id)) is None:
            return _not_found()
        etag = request.headers.get("If-None-Match")
        try:
            playlist, etag = await coordinator.client.playlist(frame_id, etag)
        except ReframeError as err:
            return _error(err)
        headers = {"Cache-Control": "no-cache"}
        if etag:
            headers["ETag"] = etag
        if playlist is None:
            return web.Response(status=HTTPStatus.NOT_MODIFIED, headers=headers)
        return self.json(playlist, headers=headers)


class MediaView(HomeAssistantView):
    """A photo or video of the frame, streamed from reframe with range requests."""

    url = FRAME + "/media/{name}"
    name = "api:reframe:frame:media"

    async def get(self, request: web.Request, entry_id: str, frame_id: str, name: str) -> web.StreamResponse:
        """Stream the file."""
        if (coordinator := _frame(request, entry_id, frame_id)) is None:
            return _not_found()
        headers = {k: request.headers[k] for k in MEDIA_REQUEST_HEADERS if k in request.headers}
        # Bytes as they are, so Content-Length and Content-Range stay right.
        headers["Accept-Encoding"] = "identity"
        response: web.StreamResponse | None = None
        try:
            async with coordinator.client.media(frame_id, name, headers) as upstream:
                if upstream.status == HTTPStatus.UNAUTHORIZED:
                    return _error(ReframeError("token refused"))
                response = web.StreamResponse(
                    status=upstream.status,
                    headers={k: upstream.headers[k] for k in MEDIA_REPLY_HEADERS if k in upstream.headers},
                )
                await response.prepare(request)
                async for chunk in upstream.content.iter_chunked(CHUNK):
                    await response.write(chunk)
                await response.write_eof()
                return response
        except (aiohttp.ClientError, TimeoutError) as err:
            if response is not None and response.prepared:
                # Too late for an error reply; the browser asks again with a range.
                LOGGER.debug("Streaming %s stopped: %s", name, err)
                return response
            return _error(ReframeError(str(err) or type(err).__name__))


class ViewersView(HomeAssistantView):
    """A card showing the frame checks in."""

    url = FRAME + "/viewers"
    name = "api:reframe:frame:viewers"

    async def post(self, request: web.Request, entry_id: str, frame_id: str) -> web.Response:
        """Forward the check-in."""
        if (coordinator := _frame(request, entry_id, frame_id)) is None:
            return _not_found()
        try:
            body: Any = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self.json_message("Send a JSON object", HTTPStatus.BAD_REQUEST)
        try:
            await coordinator.client.viewer(frame_id, body)
        except ReframeError as err:
            return _error(err)
        return web.Response(status=HTTPStatus.NO_CONTENT)


class EngineView(HomeAssistantView):
    """reframe's slideshow engine module, kept for each server version."""

    url = BASE + "/engine.js"
    name = "api:reframe:engine"

    def __init__(self) -> None:
        """Start with nothing kept."""
        self._kept: dict[str, tuple[str | None, bytes]] = {}

    async def get(self, request: web.Request, entry_id: str) -> web.Response:
        """GET the module."""
        if (coordinator := loaded_coordinator(request.app[KEY_HASS], entry_id)) is None:
            return _not_found()
        version = coordinator.data.server.get("version")
        kept = self._kept.get(entry_id)
        if kept is None or kept[0] != version or version is None:
            try:
                kept = self._kept[entry_id] = (version, await coordinator.client.engine())
            except ReframeError as err:
                return _error(err)
        return web.Response(
            body=kept[1], content_type="text/javascript", headers={"Cache-Control": "no-cache"}
        )
