"""Actions that don't fit an entity."""

from __future__ import annotations

import probatio

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, ATTR_NAME
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv, service

from .const import DOMAIN
from .frames import async_add_ha_frame

ATTR_ON = "on"
ATTR_UNTIL = "until"
ATTR_DURATION = "duration"
ATTR_ALBUM = "album"
ATTR_FRAME_ID = "frame_id"


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register reframe.hold_screen on the frames' screen switches, and reframe.add_frame."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        "hold_screen",
        entity_domain=SWITCH_DOMAIN,
        schema={
            probatio.Required(ATTR_ON): cv.boolean,
            probatio.Exclusive(ATTR_UNTIL, "end"): cv.datetime,
            probatio.Exclusive(ATTR_DURATION, "end"): cv.positive_time_period,
        },
        func="async_hold_screen",
    )

    async def _add_frame(call: ServiceCall) -> ServiceResponse:
        entry = service.async_get_config_entry(hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID])
        frame_id = await async_add_ha_frame(
            hass, entry.entry_id, call.data[ATTR_NAME], call.data.get(ATTR_ALBUM)
        )
        return {ATTR_FRAME_ID: frame_id}

    service.async_register_admin_service(
        hass,
        DOMAIN,
        "add_frame",
        _add_frame,
        schema=probatio.Schema(
            {
                probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
                probatio.Required(ATTR_NAME): probatio.All(cv.string, probatio.Strip, probatio.Length(min=1)),
                probatio.Optional(ATTR_ALBUM): cv.string,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
