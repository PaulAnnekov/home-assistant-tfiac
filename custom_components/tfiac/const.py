"""Constants for the TFIAC integration."""

from datetime import timedelta

DOMAIN = "tfiac"
NAME = "TFIAC"

PORT = 7777
RESPONSE_WINDOW = 2.0
COMMAND_TIMEOUT = 5.0
CONFIRMATION_POLL_INTERVAL = 0.5
UPDATE_INTERVAL = timedelta(seconds=30)
MAX_MISSED_SCANS = 3
MAX_DATAGRAM_SIZE = 8192

CONF_KNOWN_DEVICES = "known_devices"
SIGNAL_ENTITIES_CHANGED = f"{DOMAIN}_entities_changed"

OPTION_ECO = "Opt_ECO"
OPTION_TURBO = "Opt_super"
OPTION_DISPLAY = "Opt_display"
OPTION_HEALTH = "Opt_healthy"
OPTION_ANTI_MILDEW = "Opt_antiMildew"
OPTION_BEEP = "BeepEnable"

OPTION_KEYS = frozenset(
    {
        OPTION_ANTI_MILDEW,
        OPTION_BEEP,
        OPTION_DISPLAY,
        OPTION_ECO,
        OPTION_HEALTH,
        OPTION_TURBO,
    }
)
