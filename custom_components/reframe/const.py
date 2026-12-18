"""Constants for the reframe integration."""

from datetime import timedelta
import logging

DOMAIN = "reframe"
LOGGER = logging.getLogger(__package__)

UPDATE_INTERVAL = timedelta(seconds=10)
# Frames apply a change within about 5 s, so look again after that.
FOLLOW_UP_DELAY = 6

MANUFACTURER = "reframe"

# The reframe release frontend/slideshow-engine.js comes from.
MIN_SERVER = "0.2.0"
