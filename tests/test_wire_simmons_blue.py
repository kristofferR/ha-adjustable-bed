"""Simmons Blue P1 control literals, release order and alarm readback."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.simmons_blue import SimmonsBlue, build
from tests.okin_nframe_vectors import SIMMONS_BLUE_CONTROLS as KEYS

FAMILY = "simmons_blue"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
MONDAY = "050207058205071e00010000"
REPORT = "a50c00008205071e0001"


def test_acknowledged_link_selection_and_release_guard() -> None:
    _, layout = wire_inputs.case(FAMILY)
    route = Route(FAMILY, None, "unrelated", layout, {})
    assert build(replace(route, entry_data={"product_type": "motion5"})) is None
    assert build(replace(route, layout={"services": {SERVICE: [TX], "other": [RX]}})) is None
    for props in ({"*": ["notify", "write-without-response"]}, {"*": ["write", "notify"], RX: []}):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    props = {"*": ["indicate"], TX: ["write"]}
    recipe = build(replace(route, layout={**layout, "properties": props}))
    assert recipe and isinstance(recipe.bed, SimmonsBlue)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscribed"):
        write(KEYS["first_up"])
    bed.respond("subscribe", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="balance key"):
        write(KEYS["second_up"])
    write(KEYS["first_up"])
    with pytest.raises(ValueError, match="before STOP"):
        write(KEYS["light"])
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 200, notify)
    write(KEYS["stop"])
    write(KEYS["flat"])
    bed.respond("before", "-", b"", 207, notify)
    with pytest.raises(ValueError, match="weekday"):
        write("050207041a0b18030d2d0600")
    with pytest.raises(ValueError, match="Invalid Simmons Blue alarm"):
        write("050207058205071e00020000")
    write(MONDAY)
    with pytest.raises(ValueError, match="slot query"):
        write("00d0")
    notify.assert_not_called()
    write("00c0")
    notify.assert_called_once_with(RX, bytes.fromhex(REPORT))

    detail = "Contract Test Bed does not support head."
    assert bed.intended("head_up", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("head_up", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("feet_up", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("head_up", "ValueError", detail, declared=False)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("layout", ["balance", "motion2", "motion3", "motion4"])
def test_sections_clocks_and_slot_reports(layout: str, instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    sid = FAMILY if layout == "balance" else f"{FAMILY}:{layout}"
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == ["clock", "alarm"]
    assert info["setup"]["gatt"]["services"] == [[SERVICE, [TX, RX]]]
    assert not delta.get("interrupted_writes", info.get("interrupted_writes"))
    writes: dict[str, list[tuple[int, str]]] = {}
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == RX
            continue
        assert op.characteristic == TX and op.kind is True
        writes.setdefault(op.command, []).append(
            (op.at_ms - rows[op.command]["at_ms"], op.payload.hex())
        )
    point = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(point["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(point["zone"]))
    )
    for name in ("connect", "sync_clock", "reconnect:fault:link_loss"):
        if name not in rows:
            continue
        local = start + timedelta(milliseconds=rows[name]["at_ms"])
        clock = bytes(
            (
                5,
                2,
                7,
                4,
                local.year - 2000,
                local.month,
                local.day,
                local.isoweekday(),
                local.hour,
                local.minute,
                local.second,
                0,
            )
        )
        assert writes[name] == [(0, clock.hex())]
        if name != "sync_clock":
            assert [op.kind for op in trace.operations if op.command == name] == ["notify", True]

    def held(key: str, end: int) -> list[tuple[int, str]]:
        return [(ms, KEYS[key]) for ms in range(0, end, 200)] + [(end, KEYS["stop"])]

    controls = {"first_up", "first_down"}
    if layout != "balance":
        controls.update(("second_up", "second_down", "relax", "anti_snore", "tv", "flat"))
    if layout in ("motion3", "motion4"):
        controls.update(("combined_up", "combined_down"))
    if layout == "motion4":
        controls.add("incline")
    assert {key.removeprefix("hold_") for key in writes if key.startswith("hold_")} == controls
    for control in controls:
        assert writes[f"hold_{control}"] == held(control, 1000)
        if control != "flat":
            assert writes[f"button:{control}"] == held(control, 1000)
    assert writes["preset_flat"] == (
        [(0, KEYS["flat"])] if layout == "balance" else held("flat", 1000)
    )
    assert writes["lights_toggle"] == [(0, KEYS["light"])]
    for slot in (1, 2):
        assert writes[f"memory_program_{slot}"] == held(f"memory_{slot}", 5500)
        assert writes[f"memory_recall_{slot}"] == held(f"memory_{slot}", 200)
    for end, at in (("expire", 2000), ("stop", 1375)):
        row = rows[f"lease:{end}"]
        assert row["call"]["renew_after_ms"] == 800
        sequence = held("first_up", at)
        # Refresh and expiry share a millisecond. On these two timelines the
        # refresh was submitted first, so the acknowledged write settles.
        if end == "expire" and layout in {"balance", "motion2"}:
            sequence = held("first_up", at + 7)
        assert (row["ended_ms"], row["before_release"]) == (at, len(sequence) - 1)
        if end == "stop":
            sequence.append((1382, KEYS["stop"]))
        assert writes[f"lease:{end}"] == sequence

    queries = [(0, "00c0"), (7, "00d0"), (14, "00e0")]
    assert writes["button:refresh_alarms"] == queries
    assert writes["alarm:monday"] == [(0, MONDAY), (7, "00c0")]
    assert writes["alarm:disable_second"] == [(0, "050207060009080f00000000"), (7, "00d0")]
    reports = [
        "a50c0000000000000001",
        "a50d00008206080f0001",
        "a50e00007f0206000001",
        REPORT,
        "a50d00000009080f0000",
    ]
    rejected = {
        f"{axis}_{direction}"
        for axis in ("head", "back", "legs", "feet")
        for direction in ("up", "down")
    }
    assert not rejected.intersection(writes)
    if layout == "balance":
        assert writes["alarm:once"] == [(0, "050207050006173b00010000"), (7, "00c0")]
        reports.append("a50c00000006173b0001")
    if layout == "motion4":
        assert writes["alarm:daily"] == [(0, "05020707ff02060000010000"), (7, "00e0")]
        reports.append("a50e0000ff0206000001")
        rejected.add("fault:link_loss")
        fault = rows["fault:link_loss"]
        assert writes["fault:link_loss"] == [(0, KEYS["first_up"])]
        assert trace.device[6] == [
            fault["at_ms"] + 120,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        assert (fault["elapsed_ms"], fault["error"]) == (200, "BedNotConnectedError")
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, TX], [259, RX]]
        assert writes["after_reconnect:move"] == held("first_down", 1000)
        assert writes["after_reconnect:alarms"] == queries
        reports.extend(reports[3:6])
    assert {name for name, row in rows.items() if row.get("intended")} == rejected
    assert [d[4] for d in trace.device if d[2] == "notify"] == reports
    for index, (ms, trigger, kind, uuid, payload, subscription) in enumerate(trace.device, 1):
        if kind == "disconnect":
            continue
        request = trace.operations[trigger - 1]
        slot = bytes.fromhex(payload)[1] - 0x0B
        assert (uuid, subscription, ms, request.payload.hex()) == (
            RX,
            int(index > 7),
            request.at_ms + 7,
            queries[slot - 1][1],
        )
        state = {
            key: value
            for at, event, _, key, value in trace.published
            if event == index and at == ms
        }
        assert len(state) == 4
        if payload == REPORT:
            assert state == {
                "simmons_blue_alarm_1_time": "07:30",
                "simmons_blue_alarm_1_enabled": True,
                "simmons_blue_alarm_1_mode": "Memory 1",
                "simmons_blue_alarm_1_weekdays": ["monday"],
            }
        if index == 1:
            assert state["simmons_blue_alarm_1_enabled"] is False
        if index == 3:
            assert state["simmons_blue_alarm_3_weekdays"] == []
        if index == 5:
            assert state["simmons_blue_alarm_2_enabled"] is False


async def test_replay_detects_stale_first_slot() -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert await wire_snapshot.replay(snapshot, [FAMILY], require_full=True) == {}
    device = snapshot["scenarios"][FAMILY]["info"]["device"]
    assert device[3][4] == REPORT
    device[3][4] = device[0][4]
    failure = await wire_snapshot.replay(snapshot, [FAMILY])
    assert "published" in failure[FAMILY]
