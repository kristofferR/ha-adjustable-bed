"""Check report vectors, the two product selectors and timed wire behavior."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okimattmotion import Alarm, OkimattMotion, build

FAMILY = "okimattmotion"
WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_LAYOUT = {"services": {"0000ffe5-0000-1000-8000-00805f9b34fb": [WRITE]}}

# Literal frames from the frozen P1 vectors.
BACK_DOWN = "e5fe160000000204"
BACK_UP = "e5fe160000000105"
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
    recipe = build(Route(FAMILY, None, f"{FAMILY}:20", _LAYOUT, entry_data))
    assert recipe is not None
    bed = recipe.bed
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
    assert build(Route(FAMILY, None, FAMILY, {"services": {"ffe0": [WRITE]}}, {})) is None
    recipe = build(Route(FAMILY, None, FAMILY, _LAYOUT, {"product_type": "20"}))
    assert recipe is not None
    bed = recipe.bed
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


@pytest.mark.parametrize(("sid", "product"), [(FAMILY, None), (f"{FAMILY}:20", "20")])
def test_both_products_capture_local_alarm_and_leased_stop(sid: str, product: str | None) -> None:
    snapshot = wire_store.expand(wire_store.load(family=FAMILY), [sid])
    case = snapshot["scenarios"][sid]
    assert case["setup"]["entry_data"].get("product_type") == product
    assert case["receiver"] == "model"
    assert case["time_controls"] == ["alarm"]
    commands = case["commands"]

    if product is None:
        assert commands["cover:both_open"]["writes"][0] == [0, WRITE, True, BOTH_UP, 10, 100]
        assert commands["button:okimattmotion_book"]["writes"] == [
            [0, WRITE, True, QUIET_SLEEP, 1, 0],
        ]
    else:
        assert "cover:both_open" not in commands and "button:okimattmotion_book" not in commands

    for rows, instant in zip(
        (commands, {**commands, **case["second"]["commands"]}),
        snapshot["capture"]["instants"],
        strict=True,
    ):
        start = datetime.fromisoformat(instant["utc"]).replace(tzinfo=ZoneInfo("UTC"))
        zone = ZoneInfo(instant["zone"])
        # E10: the power switch sends wave before intensity, unlike the level buttons.
        assert rows["switch:okimattmotion_massage_power=on"]["writes"] == [
            [0, WRITE, True, "e5fe1610000021d5", 1, 0],
            [107, WRITE, True, "e5fe1610000011e5", 1, 0],
            [114, WRITE, True, "e5fe1610000030c6", 1, 0],
        ]
        assert rows["switch:okimattmotion_massage_power=off"]["writes"] == [
            [0, WRITE, True, "e5fe1610000020d6", 1, 0],
            [107, WRITE, True, "e5fe1610000010e6", 1, 0],
        ]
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

    assert not any(kind == "position" for _, _, kind, *_ in case["published"])
    assert [
        (key, value) for _, _, _, key, value in case["published"] if key == "under_bed_lights_on"
    ] == [
        ("under_bed_lights_on", True),
        ("under_bed_lights_on", False),
    ]

    for name, end, count, release in (
        ("expire", 2000, 21, [[2007, WRITE, True, MANUAL_STOP, 2, 7]]),
        # The global STOP still issues both manual writes and the independent preset STOP.
        (
            "stop",
            1375,
            14,
            [
                [1375, WRITE, True, MANUAL_STOP, 4, 7],
                [1403, WRITE, True, PRESET_STOP, 1, 0],
            ],
        ),
    ):
        row = commands[f"lease:{name}"]
        assert row["call"]["mode"] == "stream"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1250, 750)
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        assert row["writes"] == [[0, WRITE, True, BACK_DOWN, count, 100], *release]

    loss = commands["fault:link_loss"]
    assert loss["intended"] and loss["writes"] == [[0, WRITE, True, BACK_UP, 1, 0]]
    assert case["device"] == [
        [loss["at_ms"] + 3, "before:fault:link_loss", "disconnect", "-", "", "link_loss"],
    ]
    assert commands["reconnect:fault:link_loss"]["status"] == "no_writes"
    assert commands["after_reconnect:back_up"]["writes"] == [
        [0, WRITE, True, BACK_UP, 10, 100],
        [907, WRITE, True, MANUAL_STOP, 2, 7],
    ]


async def test_replay_detects_preset_stop_substituted_for_manual_cleanup() -> None:
    snapshot = wire_store.load(family=FAMILY)
    cases = [FAMILY, f"{FAMILY}:20"]
    assert await wire_snapshot.replay(snapshot, cases, require_full=True) == {}
    stop = snapshot["scenarios"][FAMILY]["commands"]["lease:expire"]["writes"][-1]
    assert stop[3] == MANUAL_STOP
    stop[3] = PRESET_STOP
    failures = await wire_snapshot.replay(snapshot, cases, require_full=True)
    assert "command lease:expire write" in failures[FAMILY]
    assert cases[1] not in failures
