"""Actions that don't fit an entity."""

from __future__ import annotations

import probatio

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, service

from .const import DOMAIN

ATTR_ON = "on"
ATTR_UNTIL = "until"
ATTR_DURATION = "duration"


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register reframe.hold_screen on the frames' screen switches."""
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
