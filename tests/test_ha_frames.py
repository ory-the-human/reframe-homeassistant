"""Home Assistant frames: the pass-through views, the websocket commands and reframe.add_frame."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator, WebSocketGenerator

from custom_components.reframe.const import DOMAIN
from homeassistant.auth.models import User
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import device_registry as dr

from .conftest import JPEG, PLAYLIST, VIDEO, FakeReframe

LIVING_ROOM = "f-4a4a4a"
OFFICE = "f-c0ffee"


def _frame_url(entry: MockConfigEntry, what: str, frame_id: str = LIVING_ROOM) -> str:
    return f"/api/reframe/{entry.entry_id}/frames/{frame_id}/{what}"


# Views


async def test_playlist(
    hass_client: ClientSessionGenerator, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """The playlist comes as reframe has it, with its ETag; the ETag back gives a 304."""
    client = await hass_client()
    resp = await client.get(_frame_url(setup_integration, "playlist"))
    assert resp.status == HTTPStatus.OK
    assert await resp.json() == PLAYLIST
    assert resp.headers["ETag"] == '"p1"'
    assert reframe.headers(f"/api/v1/frames/{LIVING_ROOM}/playlist")[-1]["Authorization"] == "Bearer rf_good"

    resp = await client.get(_frame_url(setup_integration, "playlist"), headers={"If-None-Match": '"p1"'})
    assert resp.status == HTTPStatus.NOT_MODIFIED
    assert resp.headers["ETag"] == '"p1"'


async def test_media_whole_file(
    hass_client: ClientSessionGenerator, setup_integration: MockConfigEntry
) -> None:
    """A video streams through whole, with its type, length and ETag."""
    client = await hass_client()
    resp = await client.get(_frame_url(setup_integration, "media/waves.mp4"))
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == VIDEO
    assert resp.headers["Content-Type"] == "video/mp4"
    assert resp.headers["Content-Length"] == str(len(VIDEO))
    assert resp.headers["ETag"] == '"waves.mp4"'
    assert resp.headers["Accept-Ranges"] == "bytes"


async def test_media_range(
    hass_client: ClientSessionGenerator, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A range request goes to reframe and its 206 comes back."""
    client = await hass_client()
    resp = await client.get(
        _frame_url(setup_integration, "media/waves.mp4"), headers={"Range": "bytes=1000-1999"}
    )
    assert resp.status == HTTPStatus.PARTIAL_CONTENT
    assert await resp.read() == VIDEO[1000:2000]
    assert resp.headers["Content-Range"] == f"bytes 1000-1999/{len(VIDEO)}"
    assert resp.headers["Content-Length"] == "1000"
    sent = reframe.headers(f"/api/v1/frames/{LIVING_ROOM}/media/waves.mp4")[-1]
    assert sent["Range"] == "bytes=1000-1999"
    assert sent["Authorization"] == "Bearer rf_good"

    resp = await client.get(
        _frame_url(setup_integration, "media/waves.mp4"), headers={"Range": "bytes=1000-"}
    )
    assert resp.status == HTTPStatus.PARTIAL_CONTENT
    assert await resp.read() == VIDEO[1000:]

    resp = await client.get(
        _frame_url(setup_integration, "media/waves.mp4"), headers={"Range": f"bytes={len(VIDEO)}-"}
    )
    assert resp.status == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
    assert resp.headers["Content-Range"] == f"bytes */{len(VIDEO)}"

    resp = await client.get(
        _frame_url(setup_integration, "media/waves.mp4"), headers={"If-None-Match": '"waves.mp4"'}
    )
    assert resp.status == HTTPStatus.NOT_MODIFIED


async def test_media_signed_path(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    hass_access_token: str,
    setup_integration: MockConfigEntry,
) -> None:
    """The frontend loads photos and videos with signed paths; without one it's refused."""
    client = await hass_client_no_auth()
    path = _frame_url(setup_integration, "media/beach.jpg")
    resp = await client.get(path)
    assert resp.status == HTTPStatus.UNAUTHORIZED

    refresh_token = hass.auth.async_validate_access_token(hass_access_token)
    signed = async_sign_path(hass, path, timedelta(minutes=5), refresh_token_id=refresh_token.id)
    resp = await client.get(signed)
    assert resp.status == HTTPStatus.OK
    assert await resp.read() == JPEG
    assert resp.headers["Content-Type"] == "image/jpeg"


async def test_media_missing(hass_client: ClientSessionGenerator, setup_integration: MockConfigEntry) -> None:
    """A file reframe doesn't have is a 404."""
    client = await hass_client()
    resp = await client.get(_frame_url(setup_integration, "media/gone.jpg"))
    assert resp.status == HTTPStatus.NOT_FOUND


async def test_media_server_down(
    hass_client: ClientSessionGenerator, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """An unreachable server is a bad gateway."""
    reframe.down = True
    client = await hass_client()
    resp = await client.get(_frame_url(setup_integration, "media/beach.jpg"))
    assert resp.status == HTTPStatus.BAD_GATEWAY


@pytest.mark.parametrize(
    ("method", "what"),
    [("get", "playlist"), ("get", "media/beach.jpg"), ("post", "viewers")],
)
async def test_only_ha_frames(
    hass_client: ClientSessionGenerator,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
    method: str,
    what: str,
) -> None:
    """Other frames, unknown frames and unknown entries are a 404, without asking reframe."""
    client = await hass_client()
    calls = len(reframe.mock.mock_calls)
    for url in (
        _frame_url(setup_integration, what, OFFICE),
        _frame_url(setup_integration, what, "f-nope"),
        f"/api/reframe/nope/frames/{LIVING_ROOM}/{what}",
    ):
        resp = await getattr(client, method)(url, json={"viewer": "card-1", "showing": None})
        assert resp.status == HTTPStatus.NOT_FOUND, url
    assert len(reframe.mock.mock_calls) == calls


async def test_viewers(
    hass_client: ClientSessionGenerator, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A card's check-in goes to reframe as it is."""
    client = await hass_client()
    body = {"viewer": "card-1", "showing": {"id": "beach.jpg", "kind": "photo", "since": 1764700090}}
    resp = await client.post(_frame_url(setup_integration, "viewers"), json=body)
    assert resp.status == HTTPStatus.NO_CONTENT
    assert reframe.viewers[LIVING_ROOM] == [body]


async def test_viewers_refused(
    hass_client: ClientSessionGenerator, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """reframe's refusal comes back with its code; a body that isn't an object is a 400 here."""
    client = await hass_client()
    resp = await client.post(_frame_url(setup_integration, "viewers"), json={"viewer": "no spaces"})
    assert resp.status == HTTPStatus.BAD_REQUEST
    assert (await resp.json())["error"]["code"] == "bad_request"

    resp = await client.post(_frame_url(setup_integration, "viewers"), data=b"[1]")
    assert resp.status == HTTPStatus.BAD_REQUEST
    assert LIVING_ROOM not in reframe.viewers


async def test_playlist_server_too_old(
    hass_client: ClientSessionGenerator, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A server older than the card's engine gets the card's update message, and reframe isn't asked."""
    reframe.server["version"] = "0.1.9"
    reframe.changed()
    await setup_integration.runtime_data.async_refresh()
    resp = await (await hass_client()).get(_frame_url(setup_integration, "playlist"))
    assert resp.status == HTTPStatus.CONFLICT
    assert (await resp.json())["error"] == {
        "code": "server_too_old",
        "message": "Update reframe to 0.2.0 or later to use this card.",
    }
    assert reframe.headers(f"/api/v1/frames/{LIVING_ROOM}/playlist") == []


# Websocket commands


async def test_ws_frames(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    setup_integration: MockConfigEntry,
) -> None:
    """Only Home Assistant frames, with their devices."""
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "reframe/frames"})
    msg = await ws.receive_json()
    assert msg["success"]
    device = device_registry.async_get_device_by_identifier((DOMAIN, LIVING_ROOM), setup_integration.entry_id)
    assert msg["result"] == [
        {
            "entry_id": setup_integration.entry_id,
            "frame_id": LIVING_ROOM,
            "name": "Living room",
            "device_id": device.id,
        }
    ]


async def test_ws_albums(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """A server's albums, and a not_found for an unknown server."""
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "reframe/albums", "entry_id": setup_integration.entry_id})
    msg = await ws.receive_json()
    assert msg["result"] == [
        {"id": "local-1a2b3c4d5e6f", "name": "Family"},
        {"id": "gp-99", "name": "Trips"},
        {"id": "local-2222", "name": "Garden"},
    ]

    await ws.send_json_auto_id({"type": "reframe/albums", "entry_id": "nope"})
    msg = await ws.receive_json()
    assert not msg["success"]
    assert msg["error"]["code"] == "not_found"


async def test_ws_albums_none(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    reframe: FakeReframe,
    config_entry: MockConfigEntry,
) -> None:
    """No albums is an empty list."""
    reframe.albums = []
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "reframe/albums", "entry_id": config_entry.entry_id})
    assert (await ws.receive_json())["result"] == []


async def test_ws_add_frame(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Adding a frame with an album: its id comes back once its device exists."""
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id(
        {
            "type": "reframe/add_frame",
            "entry_id": setup_integration.entry_id,
            "name": " Bedroom ",
            "album_id": "gp-99",
        }
    )
    msg = await ws.receive_json()
    assert msg["success"], msg
    assert msg["result"] == {"frame_id": "f-new1"}
    assert reframe.calls("POST", "/frames") == [{"kind": "ha", "name": "Bedroom", "albums": ["gp-99"]}]
    device = device_registry.async_get_device_by_identifier((DOMAIN, "f-new1"), setup_integration.entry_id)
    assert device is not None
    assert device.name == "Bedroom"
    assert device.model == "Home Assistant"

    await ws.send_json_auto_id({"type": "reframe/frames"})
    frames = (await ws.receive_json())["result"]
    assert {
        "entry_id": setup_integration.entry_id,
        "frame_id": "f-new1",
        "name": "Bedroom",
        "device_id": device.id,
    } in frames

    await hass.async_block_till_done()
    assert hass.states.get("select.bedroom_album").state == "Trips"
    assert hass.states.get("sensor.bedroom_showing").state == "0"


async def test_ws_add_frame_every_album(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Without an album, the frame shows every album."""
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id(
        {"type": "reframe/add_frame", "entry_id": setup_integration.entry_id, "name": "Hall"}
    )
    assert (await ws.receive_json())["success"]
    assert reframe.calls("POST", "/frames") == [{"kind": "ha", "name": "Hall"}]


async def test_ws_add_frame_refused(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Only admins add frames; an unknown server or album is an error."""
    entry_id = setup_integration.entry_id
    ws = await hass_ws_client(hass, access_token=hass_read_only_access_token)
    await ws.send_json_auto_id({"type": "reframe/add_frame", "entry_id": entry_id, "name": "Hall"})
    msg = await ws.receive_json()
    assert msg["error"]["code"] == "unauthorized"

    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "reframe/add_frame", "entry_id": "nope", "name": "Hall"})
    assert (await ws.receive_json())["error"]["code"] == "not_found"

    await ws.send_json_auto_id(
        {"type": "reframe/add_frame", "entry_id": entry_id, "name": "Hall", "album_id": "missing"}
    )
    msg = await ws.receive_json()
    assert not msg["success"]
    assert msg["error"]["message"].startswith("reframe has no album missing")

    await ws.send_json_auto_id({"type": "reframe/add_frame", "entry_id": entry_id, "name": "  "})
    assert (await ws.receive_json())["error"]["code"] == "invalid_format"
    assert reframe.calls("POST", "/frames") == []

    reframe.down = True
    await ws.send_json_auto_id({"type": "reframe/add_frame", "entry_id": entry_id, "name": "Hall"})
    assert (await ws.receive_json())["error"]["code"] == "home_assistant_error"


# The action


async def test_add_frame_action(
    hass: HomeAssistant,
    hass_admin_user: User,
    device_registry: dr.DeviceRegistry,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """reframe.add_frame takes an album by name or id, and returns the frame's id."""
    result = await hass.services.async_call(
        DOMAIN,
        "add_frame",
        {"config_entry_id": setup_integration.entry_id, "name": "Bedroom", "album": "Garden"},
        blocking=True,
        return_response=True,
        context=Context(user_id=hass_admin_user.id),
    )
    assert result == {"frame_id": "f-new1"}
    assert reframe.calls("POST", "/frames") == [{"kind": "ha", "name": "Bedroom", "albums": ["local-2222"]}]
    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "f-new1"), setup_integration.entry_id)
        is not None
    )

    await hass.services.async_call(
        DOMAIN,
        "add_frame",
        {"config_entry_id": setup_integration.entry_id, "name": "Hall", "album": "gp-99"},
        blocking=True,
    )
    assert reframe.calls("POST", "/frames")[-1] == {"kind": "ha", "name": "Hall", "albums": ["gp-99"]}


async def test_add_frame_action_refused(
    hass: HomeAssistant, hass_read_only_user: User, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A non-admin, an unknown album or server are refused before reframe is asked; reframe's own refusal is an error."""
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "add_frame",
            {"config_entry_id": setup_integration.entry_id, "name": "Hall"},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "add_frame",
            {"config_entry_id": setup_integration.entry_id, "name": "Hall", "album": "Nope"},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "add_frame", {"config_entry_id": "nope", "name": "Hall"}, blocking=True
        )
    assert reframe.calls("POST", "/frames") == []

    reframe.down = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            "add_frame",
            {"config_entry_id": setup_integration.entry_id, "name": "Hall"},
            blocking=True,
        )


async def test_ws_slideshow_and_subscribe(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """A card's next goes to reframe, and every subscribed card hears that the timeline moved."""
    ws = await hass_ws_client(hass)
    frame = {"entry_id": setup_integration.entry_id, "frame_id": LIVING_ROOM}
    await ws.send_json_auto_id({"type": "reframe/subscribe_frame", **frame})
    subscribed = await ws.receive_json()
    assert subscribed["success"], subscribed

    await ws.send_json_auto_id({"type": "reframe/slideshow", **frame, "action": "next"})
    replies = [await ws.receive_json(), await ws.receive_json()]
    event = next(r for r in replies if r["type"] == "event")
    result = next(r for r in replies if r["type"] == "result")
    assert result["success"], result
    assert event["id"] == subscribed["id"]
    assert event["event"] == {"changed": True}
    assert reframe.calls("POST", f"/frames/{LIVING_ROOM}/slideshow") == [{"action": "next"}]

    # A refresh with nothing new for the frame says nothing.
    await setup_integration.runtime_data.async_refresh()
    await ws.send_json_auto_id({"type": "reframe/frames"})
    assert (await ws.receive_json())["type"] == "result"

    await ws.send_json_auto_id({"type": "unsubscribe_events", "subscription": subscribed["id"]})
    assert (await ws.receive_json())["success"]


async def test_ws_slideshow_refused(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    reframe: FakeReframe,
    setup_integration: MockConfigEntry,
) -> None:
    """Only Home Assistant frames of a loaded server, and only the four actions."""
    ws = await hass_ws_client(hass)
    for msg in (
        {
            "type": "reframe/slideshow",
            "entry_id": setup_integration.entry_id,
            "frame_id": OFFICE,
            "action": "next",
        },
        {"type": "reframe/slideshow", "entry_id": "nope", "frame_id": LIVING_ROOM, "action": "next"},
        {"type": "reframe/subscribe_frame", "entry_id": setup_integration.entry_id, "frame_id": "f-gone00"},
    ):
        await ws.send_json_auto_id(msg)
        reply = await ws.receive_json()
        assert not reply["success"]
        assert reply["error"]["code"] == "not_found"
    await ws.send_json_auto_id(
        {
            "type": "reframe/slideshow",
            "entry_id": setup_integration.entry_id,
            "frame_id": LIVING_ROOM,
            "action": "stop",
        }
    )
    assert (await ws.receive_json())["error"]["code"] == "invalid_format"
    assert reframe.calls("POST", f"/frames/{LIVING_ROOM}/slideshow") == []
