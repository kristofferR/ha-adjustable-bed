"""Receiver and capture checks against independently frozen GoodVibe app layouts."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, call
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.goodvibe import build
from scripts.wire_inputs import case

_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_UNKNOWN_GOODVIBE = "goodvibe"
_MLILY_RM_NEGATIVE = "mlily:sleep_rm:mlily_sleep"
_MLILY_RM_POSITIVE = "mlily:sleep_rm:split_properties"
_MOTOR_EVENT = "deviceMotorCurrentHeightStatusEvent"


def _capture(sid: str, instant: int) -> tuple[dict, dict, wire_contract.Timeline]:
    snapshot = wire_store.load(family="goodvibe")
    saved = snapshot["scenarios"][sid]
    info = saved["info"]
    commands = {**saved["commands"], **(info["second"]["commands"] if instant else {})}
    return info, commands, wire_contract.timeline(saved, snapshot["chars"], instant)


def _traffic(timeline: wire_contract.Timeline, command: str) -> list[wire_contract.Operation]:
    return [op for op in timeline.operations if op.command == command and isinstance(op.kind, bool)]


def test_receiver_uses_elapsed_motion_and_rejects_altered_frames() -> None:
    scenario, layout = case("bobpowerbase")
    recipe = build(
        Route(scenario.bed_type, scenario.protocol_variant, "different-label", layout, {})
    )
    assert recipe is not None
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _W1_RX, b"", 0, notify)

    def write(frame: str, ms: int) -> None:
        assert bed.respond("write", _W1_TX, bytes.fromhex(frame), ms, notify) == b""

    # Bob queue001's left head-up, right STOP, and left STOP. The input angle,
    # motion rate and height are synthetic; offsets are from the frozen parser.
    with pytest.raises(ValueError, match="invalid bed frame"):
        write("6e01002492", 100)  # Changed checksum.
    write("6e01002493", 100)
    write("6e01002493", 200)
    write("6e01016ede", 250)  # Correct STOP frame for the other side.
    write("6e01006edd", 300)
    write("6e01006edd", 450)
    assert notify.call_args_list == [
        call(_W1_RX, bytes.fromhex("6e200e01020300012c021402583f")),
        call(_W1_RX, bytes.fromhex("6e200e01020300012c0215025840")),
    ]


@pytest.mark.parametrize(
    ("sid", "tx", "rx", "response", "move", "release"),
    [
        ("bobpowerbase:props_write", _W1_TX, _W1_RX, True, "6e01002493", "6e01006edd"),
        ("bobpowerbase:elite_sh:n1", _N1_TX, _N1_RX, False, "24", "6e"),
        ("galaxy:6BRM:nordic", _N1_TX, _N1_RX, False, "34", "6e"),
        ("mlily:6brm:mlily_nordic", _N1_TX, _N1_RX, False, "34", "6e"),
        ("goodvibe:selector-0004", _W1_TX, _W1_RX, False, "6e01002493", "6e01006edd"),
    ],
)
@pytest.mark.parametrize("instant", [0, 1])
def test_sampled_leases_move_then_release(
    sid: str,
    tx: str,
    rx: str,
    response: bool,
    move: str,
    release: str,
    instant: int,
) -> None:
    _info, commands, timeline = _capture(sid, instant)
    assert timeline.operations[0] == (0, "connect", rx, "notify", b"")
    if sid == "bobpowerbase:elite_sh:n1":
        setup = commands["lease:setup"]
        assert setup["status"] == "no_writes"
        assert setup["step"] + 1 == commands["lease:expire"]["step"]
        assert setup["call"] == {
            "entity": "select",
            "key": "goodvibe_side",
            "value": "0",
            "expect": "supported",
        }

    for end, deadline in (("expire", 2000), ("stop", 1275)):
        name = f"lease:{end}"
        row = commands[name]
        submitted = _traffic(timeline, name)
        assert row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline
        assert all(op.kind is response and op.characteristic == tx for op in submitted)
        assert submitted[0].at_ms - row["at_ms"] == 100
        split = row["before_release"]
        assert split > 1
        assert {op.payload.hex() for op in submitted[:split]} == {move}
        assert submitted[split - 1].at_ms >= row["at_ms"] + 800
        assert {op.payload.hex() for op in submitted[split:]} == {release}
        assert all(op.at_ms >= row["at_ms"] + deadline for op in submitted[split:])
        readings = [
            event[_MOTOR_EVENT]["angle"]
            for ms, _, _, key, event in timeline.published
            if submitted[0].at_ms <= ms <= submitted[-1].at_ms + 7
            and key == "goodvibe_events"
            and _MOTOR_EVENT in event
        ]
        assert readings[-1] > readings[0]


@pytest.mark.parametrize(
    ("sid", "add", "query", "reply", "code"),
    [
        (
            "bobpowerbase",
            "6e200d0501010200062d45a9c5",
            "6e2008050100009c",
            "6e200d0501020200062d45a9c6",
            0x45,
        ),
        (
            "galaxy:HNRN",
            "6e0d200501010200062d45a9c5",
            "6e0820050100009c",
            "6e200d0501020200062d45a9c6",
            0x45,
        ),
        (
            "mlily:mdrn:mlily",
            "6e200d0501010200062d56a9d6",
            "6e2008050100009c",
            "6e200d0501020200062d56a9d7",
            0x56,
        ),
    ],
)
@pytest.mark.parametrize("instant", [0, 1])
def test_repeat_alarm_writes_schedule_and_reads_it_back(
    sid: str,
    add: str,
    query: str,
    reply: str,
    code: int,
    instant: int,
) -> None:
    info, _, timeline = _capture(sid, instant)
    assert set(info["time_controls"]) == {"clock", "alarm"}
    assert _traffic(timeline, "alarm:enabled_0645")[0].payload.hex() == add
    assert _traffic(timeline, "alarm:read")[0].payload.hex() == query
    expected = {"alarm_fields": [2, 0, 6, 45, code, 0xA9]}
    alarm_event = "deviceRepeatAlarmListStatusEvent"

    def input_commands(frame: str) -> set[str]:
        return {
            timeline.operations[trigger - 1].command
            for _, trigger, _, _, payload, *_ in timeline.device
            if payload == frame
        }

    assert "alarm:read" in input_commands(reply)
    assert "alarm:read_after_delete" not in input_commands(reply)
    [delete, *_] = _traffic(timeline, "alarm:delete")
    assert any(
        key == "goodvibe_events" and values.get(alarm_event) == expected
        for ms, _, _, key, values in timeline.published
        if ms <= delete.at_ms
    )


@pytest.mark.parametrize(
    ("instant", "clock", "countdown"),
    [
        (0, "6e200d08030138010203042c15", ["6e05dd0050", "6e060045b9"]),
        (1, "6e200d0803013807100214232f", ["6e0509007c", "6e060145ba"]),
    ],
)
def test_calendar_and_single_alarm_use_local_time(
    instant: int,
    clock: str,
    countdown: list[str],
) -> None:
    _, _, bob = _capture("bobpowerbase", instant)
    assert [op.payload.hex() for op in _traffic(bob, "sync_clock")] == [clock]
    for sid in ("galaxy:Y6RM", "mlily:brrm:mlily"):
        info, _, timeline = _capture(sid, instant)
        assert set(info["time_controls"]) == {"clock", "alarm"}
        assert [op.payload.hex() for op in _traffic(timeline, "alarm:enabled_0645")] == countdown
        assert [op.payload.hex() for op in _traffic(timeline, "alarm:cancel")] == [
            "6e05000073",
            "6e06000074",
        ]
        assert {row[4] for row in timeline.device} >= {"6e07010177", "6e07010278"}


def test_every_motor_route_reports_travel_and_uses_the_local_calendar() -> None:
    snapshot = wire_store.load(family="goodvibe")
    for case_data in snapshot["scenarios"].values():
        info = case_data["info"]
        if "lease:expire" not in case_data["commands"]:
            continue
        for index, instant in enumerate(snapshot["capture"]["instants"]):
            trace = wire_contract.timeline(case_data, snapshot["chars"], index)
            for end in ("lease:expire", "lease:stop"):
                angles = [
                    bytes.fromhex(payload)[10]
                    for _, trigger, kind, _, payload, *_ in trace.device
                    if kind == "notify"
                    and payload.startswith("6e200e010203")
                    and trace.operations[trigger - 1].command == end
                ]
                assert len(angles) >= 2 and angles == sorted(angles) and angles[0] < angles[-1]

            # Galaxy D1RM can cross a second while its first frame waits in the FIFO.
            # Both frames encode the same reading, taken at command start.
            delta = info["second"]["commands"] if index else {}
            start = delta.get("sync_clock", case_data["commands"]["sync_clock"])["at_ms"]
            utc = datetime.fromisoformat(instant["utc"]).replace(tzinfo=UTC)
            local = (utc + timedelta(milliseconds=start)).astimezone(ZoneInfo(instant["zone"]))
            frames = _traffic(trace, "sync_clock")
            assert frames[-1].payload[6:-1] == bytes(
                (
                    local.year - 1970,
                    local.month,
                    local.day,
                    local.hour,
                    local.minute,
                    local.second,
                )
            )
            if info["bed_type"] == "bobpowerbase":
                assert len(frames) == 1
            else:
                assert len(frames) == 2
                assert (
                    int.from_bytes(frames[0].payload[6:10], "big")
                    == int(utc.timestamp()) + start // 1000
                )
                assert frames[0].payload[10] == (5 if index else 0)


@pytest.mark.parametrize("instant", [0, 1])
def test_product_selection_sleep_roles_and_light_gate(instant: int) -> None:
    snapshot = wire_store.load(family="goodvibe")
    assert wire_contract.verified_selection_refusal(snapshot["scenarios"][_UNKNOWN_GOODVIBE])
    _, commands, negative = _capture(_MLILY_RM_NEGATIVE, instant)
    assert negative.operations == negative.device == []
    assert commands["connect"]["intended"]
    assert commands["button:goodvibe_monitor"]["intended"]
    assert commands["sync_clock"]["intended"]
    _, _, positive = _capture(_MLILY_RM_POSITIVE, instant)
    assert positive.operations[0].characteristic == "00000003-3c17-d293-8e48-14fe2e4da212"
    [sync] = _traffic(positive, "sync_clock")
    assert sync.characteristic == "00000002-3c17-d293-8e48-14fe2e4da212"
    assert sync.kind is False
    assert (b"Asia/Kathmandu" if instant else b"UTC") in sync.payload
    assert positive.device == []

    _, commands, denied = _capture("mlily:6brm:no_light_reply", instant)
    assert not _traffic(denied, "light_timer_5 min")
    assert commands["light_timer_5 min"]["detail"] == "This bed model has no light settings"
    assert commands["light_timer_5 min"]["intended"]
    _, _, admitted = _capture("mlily", instant)
    assert [op.payload.hex() for op in _traffic(admitted, "light_timer_5 min")] == ["6e0b012ca6"]
    assert [op.payload.hex() for op in _traffic(admitted, "light_timer_Always On")] == [
        "6e0bffff77"
    ]


async def test_replay_rejects_a_different_valid_motor_report() -> None:
    snapshot = wire_store.load(family="goodvibe")
    sid = "goodvibe:selector-0004"
    [first, *_] = snapshot["scenarios"][sid]["info"]["device"]
    assert first[4] == "6e200e01020300012c021402583f"
    first[4] = "6e200e01020300012c022a025855"
    failures = await wire_snapshot.replay(snapshot, [sid])
    assert "published" in failures[sid]
