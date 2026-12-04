"""Config flow: by hand, zeroconf, reauth and reconfigure."""

from __future__ import annotations

from ipaddress import ip_address

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.reframe.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .conftest import SERVER_ID, TOKEN, URL, FakeReframe

ZEROCONF = ZeroconfServiceInfo(
    ip_address=ip_address("192.168.1.10"),
    ip_addresses=[ip_address("192.168.1.10")],
    hostname="nas.local.",
    name="reframe on nas._reframe._tcp.local.",
    port=1992,
    type="_reframe._tcp.local.",
    properties={"id": SERVER_ID, "version": "0.1.9", "api": "/api/v1"},
)


async def test_user_flow(hass: HomeAssistant, reframe: FakeReframe) -> None:
    """A typed URL and token make an entry with the server's id."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: "192.168.1.10:1992/api/v1/", CONF_TOKEN: f" {TOKEN} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "reframe (192.168.1.10)"
    assert result["data"] == {CONF_URL: URL, CONF_TOKEN: TOKEN}
    assert result["result"].unique_id == SERVER_ID


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"token": "rf_bad"}, "invalid_auth"),
        ({"down": True}, "cannot_connect"),
        ({"no_id": True}, "server_too_old"),
    ],
)
async def test_user_flow_errors(hass: HomeAssistant, reframe: FakeReframe, change: dict, error: str) -> None:
    """Errors show on the form, and the flow recovers once fixed."""
    token = change.get("token", TOKEN)
    reframe.down = change.get("down", False)
    if change.get("no_id"):
        del reframe.server["id"]
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_TOKEN: token}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    reframe.down = False
    reframe.server["id"] = SERVER_ID
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_bad_url(hass: HomeAssistant, reframe: FakeReframe) -> None:
    """A URL that isn't one is refused before asking anything."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: "ftp://x", CONF_TOKEN: TOKEN}
    )
    assert result["errors"] == {CONF_URL: "invalid_url"}


async def test_user_flow_no_password(hass: HomeAssistant, reframe: FakeReframe) -> None:
    """A server without a password needs no token."""
    reframe.token = None
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_URL: URL})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: URL, CONF_TOKEN: ""}


async def test_user_flow_already_configured(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """The same server by another address updates the entry instead."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_zeroconf_flow(hass: HomeAssistant, reframe: FakeReframe) -> None:
    """A discovered server asks only for the token."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=ZEROCONF
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"url": URL}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "rf_bad"})
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: TOKEN})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: URL, CONF_TOKEN: TOKEN}
    assert result["result"].unique_id == SERVER_ID


async def test_zeroconf_updates_known_server(
    hass: HomeAssistant, reframe: FakeReframe, config_entry: MockConfigEntry
) -> None:
    """A known server seen at a new address gets its URL updated."""
    config_entry.add_to_hass(hass)
    moved = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.20"),
        ip_addresses=[ip_address("192.168.1.20")],
        hostname=ZEROCONF.hostname,
        name=ZEROCONF.name,
        port=1992,
        type=ZEROCONF.type,
        properties=ZEROCONF.properties,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=moved
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.data[CONF_URL] == "http://192.168.1.20:1992"


async def test_zeroconf_without_id(hass: HomeAssistant, reframe: FakeReframe) -> None:
    """An announcement without an id is from a server too old to add."""
    old = ZeroconfServiceInfo(
        ip_address=ZEROCONF.ip_address,
        ip_addresses=ZEROCONF.ip_addresses,
        hostname=ZEROCONF.hostname,
        name=ZEROCONF.name,
        port=1992,
        type=ZEROCONF.type,
        properties={},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=old)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "server_too_old"


async def test_reauth(hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry) -> None:
    """A revoked token starts reauth; a new token fixes the entry."""
    reframe.token = "rf_new"
    reframe.changed()
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"

    flow_id = flows[0]["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow_id, {CONF_TOKEN: "rf_wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(flow_id, {CONF_TOKEN: "rf_new"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert setup_integration.data[CONF_TOKEN] == "rf_new"


async def test_reauth_other_server(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """A token for a server that now answers with another id is refused."""
    result = await setup_integration.start_reauth_flow(hass)
    reframe.server["id"] = "s-000000000000"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: TOKEN})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_server"


async def test_reconfigure(
    hass: HomeAssistant, reframe: FakeReframe, setup_integration: MockConfigEntry
) -> None:
    """The URL and token can be changed; the server must stay the same."""
    result = await setup_integration.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: f"{URL}/", CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
