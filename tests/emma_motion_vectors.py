"""Emma Remote Control 1.3.3 literals from its frozen report. Never build these from the codec."""


def _uuid(short: str) -> str:
    return f"0000{short}-5571-cc8e-f24f-eb3c1a014cfa"


SERVICE = _uuid("2000")
STATE, ERROR, SETUP, LEVEL = _uuid("2001"), _uuid("2100"), _uuid("2010"), _uuid("2006")

# Button key: bytes on the level characteristic, the same on both hardware versions.
STEPS = {
    "emma_motion_shoulder_softer": "0000",
    "emma_motion_shoulder_firmer": "0001",
    "emma_motion_hip_softer": "0100",
    "emma_motion_hip_firmer": "0101",
}
# Action: characteristic and bytes, by hardware version.
COMMANDS = {
    "v1": {
        "smart_mode": (_uuid("2005"), "00"),
        "reset": (_uuid("2003"), "00"),
        "remove": (_uuid("2007"), "00"),
    },
    "v2": {"smart_mode": (SETUP, "01"), "reset": (SETUP, "55"), "remove": (SETUP, "aa")},
}
INVENTORY_REQUEST = "08"

SIDE_SLEEPER = "01020203040500"
EMPTY_CALIBRATING = "00000000000001"
SHORT_STATE = "010202030405"
LEVEL_SIX = "01020603040500"
INVENTORY = "250361626305312e322e33"

ERRORS = (
    "none",
    "initialization_failed",
    "insufficient_shoulder_delta",
    "insufficient_hip_delta",
    "shoulder_leak",
    "hip_leak",
    "pressure_mat_inoperable",
    "both_deltas_insufficient",
    "pump_defective",
    "implausible_shoulder_distance",
    "implausible_hip_distance",
)
