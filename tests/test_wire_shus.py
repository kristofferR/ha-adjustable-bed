"""SHUS 1.0.1 (6), guest session, comfort layouts and cached lift releases."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import reduce
from operator import xor
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.shus import build
from scripts.wire_contract import Operation, Timeline

_WRITE = "00003001-0606-0505-0404-030302020101"
_NOTIFY = "00003002-0606-0505-0404-030302020101"


def _route(sid: str) -> Route:
    scenario, layout = wire_inputs.case(sid)
    return Route("shus", None, "renamed", layout, scenario.entry_data)


def test_shus_requires_two_unique_roles_and_explains_only_unselected_lift_probes() -> None:
    route = _route("shus")
    recipe = build(route)
    assert recipe and recipe.finite
    detail = "This movement is unavailable for the selected SHUS lift layout."
    reason = recipe.bed.intended
    assert reason("head_up", "ServiceValidationError", detail, declared=False)
    assert not reason("head_up", "ServiceValidationError", detail, declared=True)
    assert not reason("head_up", "ServiceValidationError", "no feedback", declared=False)
    assert not reason("head_up", "TimeoutError", detail, declared=False)
    assert not reason("lights_on", "ServiceValidationError", detail, declared=False)
    lift = build(_route("shus:lift-split"))
    assert lift and not lift.bed.intended(
        "head_up", "ServiceValidationError", detail, declared=False
    )
    assert not build(replace(route, entry_data={"product_type": "other"}))
    route.layout["properties"] = {"*": ["write", "notify"]}
    assert build(route)
    for uuid in (_WRITE, _NOTIFY):
        route.layout["properties"][uuid] = []
        assert not build(route)
        del route.layout["properties"][uuid]
        route.layout["services"]["duplicate"] = [uuid]
        assert not build(route)


def test_split_receiver_tracks_travel_and_requires_the_last_target_between_ticks() -> None:
    recipe = build(_route("shus:lift-split"))
    assert recipe and recipe.timed_lease
    bed = recipe.bed
    replies: list[str] = []

    def report(uuid: str, data: bytes) -> None:
        assert uuid == _NOTIFY
        replies.append(data.hex())

    def write(frame: str, at: int) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), at, report)

    target = "aa08c70f0906091412"
    with pytest.raises(ValueError, match="subscription"):
        write(target, 0)
    bed.respond("subscribe", _NOTIFY, b"", 0, report)
    assert replies[-2:] == ["bb1231050307", "090a01080f010077061e1faa"]
    with pytest.raises(ValueError, match="unexpected SHUS GATT"):
        bed.respond("write", _NOTIFY, bytes.fromhex(target), 0, report)
    for bad in ("aa08c70f0906081412", "aa08c70f0906091413", "aa08d1061e1f00df"):
        with pytest.raises(ValueError, match="invalid SHUS write"):
            write(bad, 0)
    with pytest.raises(ValueError, match="overwrote another setpoint"):
        write("aa06c5371d", 0)
    with pytest.raises(ValueError, match="pressure layout"):
        write("aa08c5283c140f", 0)
    write(target, 0)
    write(target, 300)
    assert replies[-1].startswith("bb12310506060909")
    write(target, 600)
    with pytest.raises(ValueError, match="cached-target release"):
        bed.respond("before", "-", b"", 700, report)
    write("aa08c70e0906091412", 705)
    with pytest.raises(ValueError, match="cached-target release"):
        bed.respond("before", "-", b"", 710, report)
    write("aa08c70e0906091412", 750)
    bed.respond("before", "-", b"", 1500, report)
    assert replies[-1].startswith("bb1231050e060909")


def _ops(trace: Timeline, name: str) -> list[Operation]:
    return [op for op in trace.operations if op.command == name]


def _reply(trace: Timeline, op: Operation, prefix: str, kind: str) -> dict:
    """Associate a publication with this delivered write, even at a command boundary."""
    trigger = trace.operations.index(op) + 1
    (index,) = (
        i
        for i, event in enumerate(trace.device, 1)
        if event[:4] == [op.at_ms + 7, trigger, "notify", _NOTIFY] and event[4].startswith(prefix)
    )
    return {
        key: value
        for at, source, category, key, value in trace.published
        if source == index and at == op.at_ms + 7 and category == kind
    }


@pytest.mark.parametrize("instant", (0, 1))
def test_guest_clock_heartbeat_and_weekly_schedule_feedback(instant: int) -> None:
    snapshot = wire_store.load(family="shus")
    anchor = snapshot["capture"]["instants"][instant]
    utc_start = datetime.fromisoformat(anchor["utc"]).replace(tzinfo=UTC)
    zone = ZoneInfo(anchor["zone"])
    for case in snapshot["scenarios"].values():
        assert case["info"]["time_controls"] == ["clock", "alarm"]
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        starts = [op.at_ms for op in trace.operations if op.kind == "notify"]
        assert starts[0] == 0
        assert [
            (op.kind, op.characteristic) for op in trace.operations if op.kind is not False
        ] == [*(("notify", _NOTIFY) for _ in starts), ("unnotify", _NOTIFY)]
        assert trace.operations[-1].command == "session:unsubscribe"
        assert all(op.characteristic == _WRITE for op in trace.operations if op.kind is False)
        background = _ops(trace, "background")
        heartbeats = [op.at_ms for op in background if op.payload.hex() == "aa07c9000000ce"]
        assert heartbeats[: len(starts)] == [start + 10 for start in starts]
        assert heartbeats[-1] >= starts[-1] + 10010
        assert all((t - max(s for s in starts if s <= t) - 10) % 5000 == 0 for t in heartbeats)
        assert not any(start + 5010 in heartbeats for start in starts)
        clocks = [op for op in background if op.payload[2] == 0xC3]
        assert [op.at_ms for op in clocks] == [start + 1000 for start in starts]
        assert (
            clocks[0].payload.hex()
            == ("aa10c31a0102030406f101000000013a", "aa10c31a0710021339f1010000000107")[instant]
        )
        (manual,) = _ops(trace, "sync_clock")
        for op in [*clocks, manual]:
            local = (utc_start + timedelta(milliseconds=op.at_ms)).astimezone(zone)
            fields = bytes(
                (local.year - 2000, local.month, local.day, local.hour, local.minute, local.second)
            )
            assert op.payload[:-1] == b"\xaa\x10\xc3" + fields + bytes.fromhex("f10100000001")
            assert not reduce(xor, op.payload[1:])
            _reply(trace, op, "bb05280100", "diagnostic")
        assert _reply(trace, manual, "bb05280100", "diagnostic")["reply_status"] == {"40": 1}
        for name, wire, key, schedule in (
            ("set_alarm:True", "aa08d1061e1f00de", "awakening", (6, 30, 31)),
            ("set_alarm:False", "aa08d1061e0000c1", "awakening", (6, 30, 0)),
            ("inflation:on", "aa08c8080f0100c6", "inflation", (8, 15, 1)),
            ("inflation:off", "aa08c8080f0000c7", "inflation", (8, 15, 0)),
        ):
            (op,) = _ops(trace, name)
            assert op.payload.hex() == wire
            observed = _reply(trace, op, "bb123105", "diagnostic")["settings"][key]
            assert tuple(observed[field] for field in ("hour", "minute", "days")) == schedule


@pytest.mark.parametrize("instant", (0, 1))
def test_comfort_layouts_preserve_other_setpoints_and_publish_current_levels(instant: int) -> None:
    snapshot = wire_store.load(family="shus")
    for case in snapshot["scenarios"].values():
        info = case["info"]
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        for level, wire in ((0, "aa05c400"), (5, "aa05c405")):
            (op,) = _ops(trace, f"number:shus_heat={level}")
            assert op.payload.hex() == wire
            assert _reply(trace, op, "bb123101", "state")["shus_heat"] == level
        for mode, value in (("off", 0), ("anti_snore", 1), ("child", 4), ("pregnancy", 8)):
            (op,) = _ops(trace, f"select:shus_mode={mode}")
            assert op.payload.hex() == f"aa0ad8{value:02x}0000000000"
            assert _reply(trace, op, "bb123105", "state")["shus_mode"] == mode

        entry = info["setup"]["entry_data"]
        if "shus_lift_layout" not in entry:
            assert rows["head_up"]["intended"] and not _ops(trace, "head_up")
            assert not any(event[2] == "position" for event in trace.published)
            for name, ms in (("lease:expire", 5), ("lease:stop", 3)):
                assert rows[name]["call"]["mode"] == "finite_probe" and rows[name]["ended_ms"] == ms
                (op,) = _ops(trace, name)
                assert op.payload.hex() == "aa05c402"
                assert _reply(trace, op, "bb123101", "state")["shus_heat"] == 2

        product = entry["product_type"]
        if product == "shus_heat":
            assert trace.device[0][4] == "bb12310103141e1923131d000000000000ff"
            assert not any(op.payload[2:3] == b"\xc5" for op in trace.operations)
            continue
        (left,) = _ops(trace, "number:shus_left_firmness=5")
        assert (
            left.payload.hex()
            == {
                "shus_one": "aa06c5053c",
                "shus_two": "aa08c5053c140f",
                "shus_three": "aa08c5053c0505",
            }[product]
        )
        assert _reply(trace, left, "bb123101", "state")["shus_right_firmness"] == 60
        restore = [op.payload.hex() for op in _ops(trace, "firmness:restore")]
        if product == "shus_one":
            for side, target, other in ((0, 50, 100), (1, 85, 50)):
                stages = _ops(trace, "gauge:left" if side == 0 else "gauge:right")
                assert [op.payload[3 + side] for op in stages] == [100, 20, 80, 30, target]
                assert [op.payload[4 - side] for op in stages] == [other] * 5
                assert [op.at_ms - stages[0].at_ms for op in stages] == [0, 7, 1000, 2000, 3000]
            if "shus_lift_layout" not in entry:
                assert restore == ["aa06c5323c", "aa06c5373c", "aa06c5283c"]
        elif product == "shus_two":
            (waist,) = _ops(trace, "number:shus_left_waist_firmness=5")
            assert waist.payload.hex() == "aa08c56464050f"
            assert (
                _reply(trace, waist, "bb0b3106", "state")["shus_left_current_waist_firmness"] == 3
            )
            assert restore[-2:] == ["aa08c5283c14a0", "aa08c5283c140f"]
        else:
            assert [op.payload.hex() for op in trace.operations if "traction" in op.command] == [
                "aa08c5283ca00f",
                "aa08c5283c050f",
                "aa08c5283c05a0",
                "aa08c5283c0505",
                "aa08c56464050a",
            ]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("split", (False, True))
def test_live_lift_feedback_cached_release_and_local_recall(split: bool, instant: int) -> None:
    snapshot = wire_store.load(family="shus")
    case = snapshot["scenarios"]["shus:lift-split" if split else "shus:lift-whole"]
    info = case["info"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    assert info["setup"]["environment"]["disable_angle_sensing"] is False
    assert not info.get("interrupted_writes")
    assert not _ops(trace, "stop_all")
    # The combined gesture submits two targets per tick, then one cached
    # release. Its last ordinary write must not be mistaken for that release.
    combined = _ops(trace, "move_back_legs_up")
    assert [op.at_ms - combined[0].at_ms for op in combined] == [
        *(tick + offset for tick in range(0, 1201, 300) for offset in (0, 7)),
        1214,
    ]
    assert combined[-1].payload == combined[-2].payload
    for name, deadline, first, last in (
        (
            ("lease:expire", 2000, "08090e09", "07090e09"),
            ("lease:stop", 1925, "06090e09", "05090e09"),
        )
        if split
        else (
            ("lease:expire", 2000, "0c050c05", "0b050b05"),
            ("lease:stop", 1925, "0a050a05", "09050905"),
        )
    ):
        row = rows[name]
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline and row["before_release"] == 7
        held = _ops(trace, name)
        assert [op.at_ms - row["at_ms"] for op in held] == [*range(0, 1801, 300), deadline]
        assert [op.payload.hex() for op in held] == [f"aa08c7{first}1412"] * 5 + [
            f"aa08c7{last}1412"
        ] * 3
        # A delivered refresh after renewal must show travel before UP/CANCEL.
        earlier = _reply(trace, held[1], "bb123105", "position")
        back, foot, right, shared = bytes.fromhex(last)
        report = bytes((back, right, foot, shared)).hex()
        final = _reply(trace, held[-2], f"bb123105{report}08080f000077061e00aa", "position")
        assert earlier["back"] == final["back"] + 5
        assert final == {
            "back": back * 5,
            "legs": shared * 5,
            **({"right_back": 70} if split else {}),
        }
        assert held[-2].at_ms + 7 < held[-1].at_ms
    if not split:
        assert [op.payload.hex() for op in _ops(trace, "whole:pregnancy")] == [
            "aa0ad8080000000000",
            "aa08c70a090a091412",
        ]
        return

    assert [e[4] for e in trace.device[1:3]] == ["bb1231050307", "090a01080f010077061e1faa"]
    assert [p[3:] for p in trace.published if p[2] == "position" and p[1] <= 3] == [
        ["back", 15],
        ["right_back", 35],
        ["legs", 50],
    ]
    # The prior recall just requested a flat foot. Local memory records the
    # observed right head and shared foot before travel has had time to finish.
    (previous,) = _ops(trace, "memory_recall_1")
    assert previous.payload.hex() == "aa08c7000007001412"
    assert not _ops(trace, "memory_program_2")
    (report_index,) = (
        i for i, event in enumerate(trace.device, 1) if event[1] == "before:memory_program_2"
    )
    assert trace.device[report_index - 1][0] == previous.at_ms + 7
    assert [p[3:] for p in trace.published if p[1:3] == [report_index, "position"]] == [
        ["back", 15],
        ["right_back", 35],
        ["legs", 50],
    ]
    (recalled,) = _ops(trace, "memory_recall_2")
    assert recalled.payload.hex() == "aa08c7000a070a1412"
    assert not _ops(trace, "split:save")
    loss = rows["fault:link_loss"]
    assert loss["call"]["duration_ms"] == 1500
    lost = _ops(trace, "fault:link_loss")
    assert [(op.at_ms - loss["at_ms"], op.payload.hex()) for op in lost] == [
        (0, "aa08c70f0905091412"),
        (300, "aa08c70f0905091412"),
    ]
    assert _reply(trace, lost[-1], "bb1231050f050909", "position")["right_back"] == 25
    assert [
        loss["at_ms"] + 450,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert (
        loss["error"] == "BedNotConnectedError" and loss["intended"] and loss["elapsed_ms"] == 600
    )
    reconnect = rows["reconnect:fault:link_loss"]
    assert reconnect["handles"] == [[258, _WRITE], [260, _NOTIFY]]
    assert reconnect["at_ms"] == loss["at_ms"] + 600
    for command in ("split:target", "after_reconnect:recall"):
        (op,) = _ops(trace, command)
        assert op.payload.hex() == "aa08c70f0906091412"


async def test_replay_detects_a_stale_position_on_the_final_refresh() -> None:
    snapshot = wire_store.load(family="shus")
    sid = "shus:lift-split"
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    early, late = [
        event
        for event in case["info"]["device"]
        if isinstance(event[1], int) and trace.operations[event[1] - 1].command == "lease:stop"
    ]
    assert early[4] != late[4]
    late[4] = early[4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published" in failures[sid]
