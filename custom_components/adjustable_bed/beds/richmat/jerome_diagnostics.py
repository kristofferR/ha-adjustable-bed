"""Receive-only reports reached by Jerome's Adjustable Base."""

from collections.abc import Iterator
from typing import Final

from ...codec import richmat as codec
from ..richmat_app.receive import EXACT, Value, common, extended, massage_strengths

type Report = tuple[str, dict[str, Value]]

# Last payload byte needed by each shared decoder plus the checksum.
_EXTENDED: Final = {
    (1, 2): ("motor_travel", 11),
    (1, 3): ("motor_angle", 10),
    (2, 2): ("massage", 9),
    (2, 4): ("massage", 9),
    (2, 5): ("massage", 9),
    (2, 6): ("massage", 9),
    (4, 1): ("rgb_strip", 11),
    (4, 2): ("rgb_strip", 10),
    (4, 3): ("rgb_strip", 9),
    (4, 4): ("rgb_strip", 9),
    (6, 1): ("anti_snore_setting", 9),
    (6, 5): ("anti_snore_setting", 10),
    (7, 2): ("lock", 9),
    (9, 1): ("music_status", 9),
    (9, 2): ("music_status", 9),
    (9, 3): ("music_status", 9),
    (9, 4): ("music_status", 9),
    (11, 1): ("press_mode", 9),
    (11, 2): ("press_mode", 9),
    (11, 4): ("press_mode", 9),
    (14, 1): ("fan", 9),
    (16, 1): ("atomizer", 9),
    (16, 2): ("atomizer", 10),
    (17, 2): ("heating_timer", 10),
    (17, 3): ("heating_temperature", 10),
    (17, 5): ("heating_mode", 8),
}
_CHECKS: Final = {1: "motor", 2: "massage", 3: "white_light", 4: "rgb_strip"}
_CHECK_STATES: Final = {1: "start", 2: "stop", 3: "pause", 4: "repeat"}
_COMMON: Final = {
    0: "protocol", 1: "bed_mode", 3: "motor_status", 10: "massage_status",
    11: "music_status", 13: "music_status",
}
_BLANKET: Final = {
    1: ("blanket_power", 9, {"7": "on"}),
    2: ("blanket_delay", 11, {"2f": "enabled", "33": "minutes"}),
    5: ("blanket_mode", 11, {"b": "mode", "f": "zone_a_temperature", "17": "zone_b_temperature"}),
    6: ("blanket_mite_removal", 9, {"23": "enabled"}),
    7: ("blanket_schedule", 22, {"1f": "zone"}),
    8: ("blanket_settings", 9, {}),
    9: ("blanket_status", 13, {"f": "zone_a_temperature", "17": "zone_b_temperature"}),
}


def decode_reports(frame: bytes) -> Iterator[Report]:
    """Decode diagnostics, preserving separate massage zone reports in wire order."""
    if frame[:2] == b"\x6e\x20":
        if len(frame) < 7 or frame[2] != len(frame) or not codec.is_valid(frame):
            return
        group, command, direction = frame[3:6]
        if (group, command) == (2, 1) and direction in (2, 3):
            for zone, strength in massage_strengths(frame):
                yield "massage", {zone: strength}
            return
        report = _extended_report(frame, group, command, direction)
    else:
        report = _common_report(frame)
    if report is not None:
        yield report


def _extended_report(frame: bytes, group: int, command: int, direction: int) -> Report | None:
    if group == 10 and (channel := _CHECKS.get(command)):
        return "check", {"channel": channel}
    if direction not in (2, 3):
        return None
    if (group, command) == (3, 1) and len(frame) >= 9:
        return "white_light", {"power": frame[7] == 1, "state": frame[7]}
    if group == 13 and (blanket := _BLANKET.get(command)):
        name, minimum, fields = blanket
        if len(frame) >= minimum and (values := extended(frame)):
            return name, {label: values[key] for key, label in fields.items()} or {"received": True}
    if report := _EXTENDED.get((group, command)):
        name, minimum = report
        if len(frame) >= minimum and (values := extended(frame)):
            return name, values
    return None


def _common_report(frame: bytes) -> Report | None:
    if len(frame) != 5 or not codec.is_valid(frame):
        return None
    event = EXACT.get(frame.hex())
    if event in ("locked", "unlocked"):
        return "box_lock_subscription", {
            "event": "box_lock" if event == "locked" else "cancel_box_lock"
        }
    if event == "aroma_available":
        return "atomizer_capability", {"available": True}
    if event == "detection_available":
        return "check_capability", {"available": True}
    if frame[:2] != b"\x6e\x90":
        return None
    tag, value = frame[2:4]
    if tag == 0xC2:
        return "check_status", {"status": _CHECK_STATES.get(value >> 4, "start")}
    if 0xC3 <= tag <= 0xC6:
        return "check_result", common(frame)
    if (report_name := _COMMON.get(tag >> 4)) and (fields := common(frame)):
        return report_name, fields
    return None
