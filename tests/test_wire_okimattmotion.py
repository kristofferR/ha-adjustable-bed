"""Check report vectors, the two product selectors and timed wire behavior."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okimattmotion import Alarm, OkimattMotion, build

FAMILY = "okimattmotion"
WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"

# Literal frames from the frozen P1 vectors.
BACK_DOWN = "e5fe160000000204"
BOTH_UP = "e5fe160000000501"
MANUAL_STOP = "e5fe160000000006"
QUIET_SLEEP = "e5fe1621000003e2"
PRESET_STOP = "e5fe1621000000e5"
ALARM_SET = "eafe1638220c2d0711223104ff"
ALARM_CANCEL = "eafe1639220cffff1122ffff6b"


def _unexpected_notify(_uuid: str, _data: bytes) -> None:
    pytest.fail("the report supplies no incoming payload")


def _write(bed: OkimattMotion, frame: str, *, uuid: str = WRITE) -> None:
    assert bed.respond("write", uuid, bytes.fromhex(frame), 0, _unexpected_notify) == b""


@pytest.mark.parametrize("entry_data", [{"product_type": "30"}, {"product_type": "40"}, {}])
def test_combined_route_uses_selector_and_keeps_manual_and_preset_stop_separate(
    entry_data: dict[str, str],
) -> None:
    # Deliberately use the base route's label. It must never select the product.
    bed = build(Route(FAMILY, None, f"{FAMILY}:20", {}, entry_data)).bed
    assert isinstance(bed, OkimattMotion)
    assert bed.respond("subscribe", NOTIFY, b"", 0, _unexpected_notify) == b""
    _write(bed, BOTH_UP)
    _write(bed, QUIET_SLEEP)
    assert (bed.motion, bed.preset) == ("both_up", "quiet_sleep")
    _write(bed, MANUAL_STOP)
    assert (bed.motion, bed.preset) == (None, "quiet_sleep")
    _write(bed, PRESET_STOP)
    assert (bed.motion, bed.preset) == (None, None)


def test_base_route_rejects_combined_motion_but_accepts_quiet_sleep() -> None:
    bed = build(Route(FAMILY, None, FAMILY, {}, {"product_type": "20"})).bed
    assert isinstance(bed, OkimattMotion)
    _write(bed, BACK_DOWN)
    with pytest.raises(ValueError, match="unavailable OkimattMotion command 00/05"):
        _write(bed, BOTH_UP)
    with pytest.raises(ValueError, match="unexpected OkimattMotion operation write"):
        _write(bed, MANUAL_STOP, uuid=NOTIFY)
    _write(bed, QUIET_SLEEP)
    assert (bed.motion, bed.preset) == ("back_down", "quiet_sleep")


def test_alarm_decodes_and_invalid_payloads_leave_it_unchanged() -> None:
    bed = OkimattMotion(combined=False)
    _write(bed, ALARM_SET)
    set_alarm = Alarm(time(12, 34, 56), time(7, 45), 20, True)
    assert bed.alarm == set_alarm
    with pytest.raises(ValueError, match="checksum"):
        _write(bed, "eafe1638220c2d071122310400")
    with pytest.raises(ValueError, match="alarm cancel has active options"):
        # Correct checksum, but a cancel cannot carry a wake mode.
        _write(bed, "eafe1639220cffff1122ff0466")
    assert bed.alarm == set_alarm
    _write(bed, ALARM_CANCEL)
    assert bed.alarm == Alarm(time(12, 34, 57), None, None, False)


@pytest.mark.parametrize(("sid", "product"), [(FAMILY, "30"), (f"{FAMILY}:20", "20")])
def test_both_products_capture_local_alarm_and_leased_stop(sid: str, product: str) -> None:
    snapshot = wire_store.expand(wire_store.load(family=FAMILY), [sid])
    case = snapshot["scenarios"][sid]
    assert case["setup"]["entry_data"]["product_type"] == product
    assert case["receiver"] == "model" and case["device"] == []
    assert case["time_controls"] == ["alarm"]
    commands = case["commands"]

    if product == "30":
        assert commands["cover:both_open"]["writes"][0] == [0, WRITE, True, BOTH_UP, 10, 100]
        assert commands["button:okimattmotion_book"]["writes"] == [
            [0, WRITE, True, QUIET_SLEEP, 1, 0],
        ]
    else:
        assert "cover:both_open" not in commands and "button:okimattmotion_book" not in commands

    for rows, instant in zip(
        (commands, case["second"]["commands"]), snapshot["capture"]["instants"], strict=True,
    ):
        start = datetime.fromisoformat(instant["utc"]).replace(tzinfo=ZoneInfo("UTC"))
        zone = ZoneInfo(instant["zone"])
        for enabled, suffix in ((True, "2d0711223104"), (False, "ffff1122ffff")):
            row = rows[f"set_alarm:{enabled}"]
            assert row["status"] == "ok"
            alarm = row["call"]["args"][0]["alarm"]
            assert (alarm["enabled"], alarm["hour"], alarm["minute"]) == (enabled, 7, 45)
            assert alarm["time_provided"] is True
            frames = []
            for offset in (0, 7):
                now = (start + timedelta(milliseconds=row["at_ms"] + offset)).astimezone(zone)
                prefix = bytes.fromhex("eafe16") + bytes((now.second, now.minute, now.hour))
                prefix += bytes.fromhex(suffix)
                frames.append((prefix + bytes((255 - sum(prefix) % 256,))).hex())
            assert frames[0] == frames[1]  # Both writes are in the same second in these captures.
            assert row["writes"] == [[0, WRITE, True, frames[0], 2, 7]]

    expire, stop = commands["lease:expire"], commands["lease:stop"]
    assert expire["call"]["mode"] == stop["call"]["mode"] == "stream"
    assert (expire["ended_ms"], expire["before_release"]) == (2000, 21)
    assert expire["writes"] == [
        [0, WRITE, True, BACK_DOWN, 21, 100],
        [2100, WRITE, True, MANUAL_STOP, 2, 7],
    ]
    assert (stop["ended_ms"], stop["before_release"]) == (1375, 14)
    assert stop["writes"] == [
        [0, WRITE, True, BACK_DOWN, 14, 100],
        # Two manual cleanup writes, then the global STOP sends two more and preset STOP.
        [1375, WRITE, True, MANUAL_STOP, 4, 7],
        [1403, WRITE, True, PRESET_STOP, 1, 0],
    ]
