"""Check the frozen MattressPoint UART examples and stateful capture."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.mattresspoint import MattressPoint, build

FAMILY = "mattresspoint"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
BACK_UP = "05020000000100"
TILT_UP = "05020000001000"
STOP = "05020000000000"
REPEAT = "07059208062d000100"
ALARM_NOTIFICATION = "a50c0e009208062d0001"


@pytest.mark.parametrize("box", ["BOX2422", "BOX2442"])
def test_route_gates_motion_and_requires_release(box: str) -> None:
    layout = {"services": {SERVICE: [TX, RX]}, "properties": {TX: ["write-without-response"], RX: ["notify"]}}
    recipe = build(Route(FAMILY, box, "unrelated-label", layout, {}))
    assert recipe is not None and isinstance(recipe.bed, MattressPoint)
    assert build(Route(FAMILY, box, FAMILY, {"services": {SERVICE: [TX, RX]}}, {})) is None

    def unexpected_report(_uuid: str, _payload: bytes) -> None:
        pytest.fail("the position page has no motion report")

    def write(frame: str) -> None:
        assert recipe.bed.respond("write", TX, bytes.fromhex(frame), 0, unexpected_report) == b""

    if box == "BOX2422":
        with pytest.raises(ValueError, match="unknown MattressPoint BOX2422 control"):
            write(TILT_UP)
        write(BACK_UP)
    else:
        write(TILT_UP)
    with pytest.raises(ValueError, match="without STOP"):
        recipe.bed.respond("before", "-", b"", 100, unexpected_report)
    write(STOP)
    assert recipe.bed.respond("before", "-", b"", 100, unexpected_report) == b""


def test_queries_read_current_timer_and_alarm_and_reject_an_altered_alarm() -> None:
    bed = MattressPoint("BOX2422")
    received: list[str] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == RX
        received.append(frame.hex())

    def write(frame: str, now_ms: int) -> None:
        assert bed.respond("write", TX, bytes.fromhex(frame), now_ms, notify) == b""

    assert bed.respond("subscribe", RX, b"", 0, notify) == b""
    with pytest.raises(ValueError, match="adjustment while off"):
        write("05020000020000", 0)
    write("05020000010000", 0)
    write("05020000020000", 100)
    write(REPEAT, 100)
    with pytest.raises(ValueError, match="invalid MattressPoint alarm"):
        write("07059208062d000200", 100)
    assert received == []

    write("00c0", 101)
    for instant in (600_099, 600_100, 1_200_100):
        write("00b0", instant)
    write("070500000000000000", 1_200_101)
    write("00c0", 1_200_102)
    assert received == [
        ALARM_NOTIFICATION,
        "a50b0e000259040204",  # 601 seconds, still in the 20-minute bucket
        "a50b0e000258040204",  # 600 seconds, now in the 10-minute bucket
        "a50b0e000000000000",
        "a50c0e00000000000000",
    ]


@pytest.mark.parametrize("sid", [FAMILY, f"{FAMILY}:BOX2422", f"{FAMILY}:BOX2442"])
def test_capture_checks_both_instants_alarm_readback_and_release(sid: str) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps")
    assert commands["hold_massage_timer"]["intended"]
    assert not commands["hold_massage_timer"]["writes"]

    for instant_id, instant in enumerate(snapshot["capture"]["instants"]):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant_id)
        writes = [op for op in timeline.operations if not isinstance(op.kind, str)]
        assert all(op.characteristic == TX and op.kind is False for op in writes)
        assert [op for op in timeline.operations if op.kind == "notify"][0].characteristic == RX
        assert all(row[2:4] == ["notify", RX] for row in timeline.device)

        for name, expected in (
            ("lease:expire", [
                *((ms, BACK_UP) for ms in range(0, 2000, 300)), (2100, STOP),
            ]),
            ("lease:stop", [
                *((ms, BACK_UP) for ms in range(0, 1375, 300)), (1475, STOP), (1582, STOP),
            ]),
            ("lights_toggle", [(0, "05020002000000"), (307, STOP)]),
        ):
            ops = [op for op in writes if op.command == name]
            assert [(op.at_ms - ops[0].at_ms, op.payload.hex()) for op in ops] == expected

        utc = datetime.fromisoformat(instant["utc"]).replace(tzinfo=ZoneInfo("UTC"))
        for name in ("connect", "sync_clock"):
            first, second = (op for op in writes if op.command == name)
            local = (utc + timedelta(milliseconds=first.at_ms)).astimezone(ZoneInfo(instant["zone"]))
            expected_clock = bytes((
                7, 4, local.year - 2000, local.month, local.day, local.isoweekday(),
                local.hour, local.minute, local.second,
            ))
            assert first.payload == second.payload == expected_clock
            assert second.at_ms - first.at_ms == 500

        once = ("07052005062d000100", "07051005062d000100")[instant_id]
        for name, payload in (
            ("set_alarm:memory_1", once),
            ("set_alarm:massage", "07051208062d000100"),
        ):
            ops = [op for op in writes if op.command == name]
            assert [op.payload.hex() for op in ops] == [payload] * 3 + ["00c0", "00c0"]
            assert [op.at_ms - ops[0].at_ms for op in ops] == [0, 300, 600, 807, 1007]
        assert ALARM_NOTIFICATION in [row[4] for row in timeline.device]
        assert any(
            row[2:4] == ["diagnostic", "alarm_report"]
            and row[4]["repeat_mask"] == 0x92
            and row[4]["wake_action"] == "massage"
            and row[4]["time"] == "06:45"
            for row in timeline.published
        )

        active = [op for op in writes if op.command == "massage:active_adjustments"]
        assert [(op.at_ms - active[2].at_ms, op.payload.hex()) for op in active[2:7]] == [
            (0, "05020000020000"), (300, "05020000020000"), (600, "05020000020000"),
            (900, "05020000020000"), (1000, "00b0"),
        ]
        assert timeline.device[-1][4] == "a50b0e000000000000"
        feedback = {
            key: [row[4] for row in timeline.published
                  if row[0] >= active[0].at_ms and row[3] == f"mattresspoint_massage_{key}"]
            for key in ("timer", "mode", "head_level", "foot_level")
        }
        assert feedback == {
            "timer": [10, 20, *([30] * 7), 0],
            "mode": [4, 4, 4, 4, 4, 4, 4, 1, 4, 0],
            "head_level": [1, 1, 1, 2, 1, 1, 1, 1, 1, 0],
            "foot_level": [2, 2, 2, 2, 2, 3, 2, 2, 2, 0],
        }
