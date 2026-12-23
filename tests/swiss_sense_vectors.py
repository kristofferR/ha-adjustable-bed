"""Frozen frames of Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT.

Spirit Adaptix and Swiss Sense 2.070601.18.20 (5), OCTO-Intelligent Home 1.1.3 (13), PMT 1.0.4 (4).
"""

# Spirit Adaptix V1-V7.
SPIRIT_ADAPTIX = {
    "back_up": "683031303030303030313036313816",
    "back_down": "683031303030303030313039313B16",
    "legs_up": "683031303030303030313034313616",
    "legs_down": "683031303030303030313037313916",
    "back_legs_up": "683031303030303030313237313B16",
    "back_legs_down": "683031303030303030313238313C16",
    "light": "683031303030303030313239313D16",
}
# Swiss Sense T1-T7.
SWISS_SENSE = {
    "back_up": "683031303030303030313036313816",
    "back_down": "683031303030303030313039313b16",
    "legs_up": "683031303030303030313034313616",
    "legs_down": "683031303030303030313037313916",
    "back_legs_up": "683031303030303030313237313b16",
    "back_legs_down": "683031303030303030313238313c16",
    "light": "683031303030303030313239313d16",
}
# OCTO-Intelligent Home TV-P1-01..07.
OCTO_INTELLIGENT_HOME = {
    "back_up": "683031303030303030313036313816",
    "back_down": "683031303030303030313039313b16",
    "legs_up": "683031303030303030313034313616",
    "legs_down": "683031303030303030313037313916",
    "back_legs_up": "683031303030303030313237313b16",
    "back_legs_down": "683031303030303030313238313c16",
    "light": "683031303030303030313239313d16",
}
# PMT (com.ute.smartcontrol) 1.0.4 (4) reachable frames.
# On PMT's recliner icons, 0x07 extends (raises) the footrest and 0x04 retracts it.
PMT = {
    "backrest_up": "683031303030303030313036313816",
    "backrest_down": "683031303030303030313039313b16",
    "footrest_retract": "683031303030303030313034313616",
    "footrest_extend": "683031303030303030313037313916",
    "combined_upright": "683031303030303030313237313b16",
    "combined_recline": "683031303030303030313238313c16",
    "light_toggle": "683031303030303030313239313d16",
}
DISCONNECT_ALERT = "04"
FIRMWARE_VERSION = ("56312e3032", "V1.02")
