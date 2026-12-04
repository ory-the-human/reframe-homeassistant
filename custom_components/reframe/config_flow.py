"""Config flow for reframe: a server URL (typed or discovered) and an API token."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override
from urllib.parse import urlsplit

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import ReframeAuthError, ReframeClient, ReframeError, normalize_url
from .const import DOMAIN, LOGGER

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
        probatio.Optional(CONF_TOKEN): TOKEN_SELECTOR,
    }
)
TOKEN_SCHEMA = probatio.Schema({probatio.Optional(CONF_TOKEN): TOKEN_SELECTOR})


class ServerTooOld(Exception):
    """The server doesn't report an id: it predates API tokens."""


def _title(url: str) -> str:
    return f"reframe ({urlsplit(url).hostname})"


class ReframeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one reframe server."""

    VERSION = 1

    def __init__(self) -> None:
        """Start empty."""
        self._url: str | None = None

    async def _server_id(self, url: str, token: str) -> str:
        """Ask the server for its id, checking the token on the way."""
        client = ReframeClient(async_get_clientsession(self.hass), url, token)
        server = await client.server()
        if not isinstance(server.get("id"), str) or not server["id"]:
            raise ServerTooOld
        return server["id"]

    async def _check(self, url: str, token: str, errors: dict[str, str]) -> str | None:
        """The server's id, or None with errors filled in."""
        try:
            return await self._server_id(url, token)
        except ReframeAuthError:
            errors["base"] = "invalid_auth"
        except ServerTooOld:
            errors["base"] = "server_too_old"
        except ReframeError:
            errors["base"] = "cannot_connect"
        except Exception:
            LOGGER.exception("Unexpected error asking %s", url)
            errors["base"] = "unknown"
        return None

    @override
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A URL and token typed by hand."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                token = user_input.get(CONF_TOKEN, "").strip()
                if server_id := await self._check(url, token, errors):
                    await self.async_set_unique_id(server_id, raise_on_progress=False)
                    self._abort_if_unique_id_configured(updates={CONF_URL: url, CONF_TOKEN: token})
                    return self.async_create_entry(title=_title(url), data={CONF_URL: url, CONF_TOKEN: token})
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    @override
    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """A server announcing _reframe._tcp."""
        server_id = discovery_info.properties.get("id")
        if not server_id:
            return self.async_abort(reason="server_too_old")
        host = discovery_info.host
        if ":" in host:
            host = f"[{host}]"
        url = f"http://{host}:{discovery_info.port}"
        await self.async_set_unique_id(server_id)
        self._abort_if_unique_id_configured(updates={CONF_URL: url})
        self._url = url
        name = discovery_info.name.removesuffix(f".{discovery_info.type}")
        self.context["title_placeholders"] = {"name": name or _title(url)}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the token for a discovered server."""
        assert self._url is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input.get(CONF_TOKEN, "").strip()
            if server_id := await self._check(self._url, token, errors):
                if server_id != self.unique_id:
                    return self.async_abort(reason="wrong_server")
                return self.async_create_entry(
                    title=_title(self._url), data={CONF_URL: self._url, CONF_TOKEN: token}
                )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=TOKEN_SCHEMA,
            description_placeholders={"url": self._url},
            errors=errors,
        )

    @override
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The token stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a new token."""
        entry = self._get_reauth_entry()
        url = entry.data[CONF_URL]
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input.get(CONF_TOKEN, "").strip()
            if server_id := await self._check(url, token, errors):
                await self.async_set_unique_id(server_id)
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=TOKEN_SCHEMA,
            description_placeholders={"url": url},
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the server's URL or the token."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                token = user_input.get(CONF_TOKEN, "").strip()
                if server_id := await self._check(url, token, errors):
                    await self.async_set_unique_id(server_id)
                    self._abort_if_unique_id_mismatch(reason="wrong_server")
                    return self.async_update_reload_and_abort(
                        entry, data_updates={CONF_URL: url, CONF_TOKEN: token}
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or {CONF_URL: entry.data[CONF_URL]}
            ),
            errors=errors,
        )
