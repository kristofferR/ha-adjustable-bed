"""Passive replies read by the ComfortCareBed app."""

from typing import Final

EXACT: Final = {
    bytes.fromhex("6e09010078"): "clock_feature",
    bytes.fromhex("6e0e00037f"): "light_feature",
}


def decode_report(frame: bytes) -> tuple[str, bool] | None:
    """Read a checksum-validated Comfort setting reply for diagnostics."""
    if (
        len(frame) < 8
        or frame[:2] != b"\x6e\x20"
        or frame[3] != 6
        or frame[5] not in (2, 3)
    ):
        return None
    if frame[4] == 1 and len(frame) >= 9:
        return "anti_snore_enabled", frame[7] == 1
    if frame[4] == 3:
        return "sleep_name_present", len(frame) > 8
    return None
