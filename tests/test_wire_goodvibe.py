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
        ("bobpowerbase:elite_sh:w1", _W1_TX, _W1_RX, False, "6e01012494", "6e01016ede"),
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
        # The side that was chosen, and before it any other side where a position still runs.
        after = [op.payload.hex() for op in submitted[split:]]
        assert after[0] == after[-1] == release
        ends = {"24", "6e01002493", "47", "6e010047b6", "6e01006edd", release}
        assert set(after) <= (ends if end == "stop" else {release})
        assert all(op.at_ms >= row["at_ms"] + deadline for op in submitted[split:])
        readings = [
            event[_MOTOR_EVENT]["angle"]
            for ms, _, _, key, event in timeline.published
            if submitted[0].at_ms <= ms <= submitted[-1].at_ms + 7
            and key == "goodvibe_events"
            and _MOTOR_EVENT in event
        ]
        assert readings[-1] > readings[0]


def _alarm_reply(
    timeline: wire_contract.Timeline, write: wire_contract.Operation, frame: str
) -> dict:
    trigger = timeline.operations.index(write) + 1
    [(index, reply)] = [
        (index, event)
        for index, event in enumerate(timeline.device, 1)
        if event[1] == trigger and event[2] == "notify"
    ]
    assert reply[4] == frame
    return [
        values
        for ms, consumed, _, key, values in timeline.published
        if consumed == index and ms == reply[0] and key == "goodvibe_events"
    ][-1]


@pytest.mark.parametrize(
    ("sid", "add", "query", "delete", "reply", "code"),
    [
        (
            "bobpowerbase",
            "6e200d0501010200062d45a9c5",
            "6e2008050100009c",
            "6e200805020102a0",
            "6e200d0501020200062d45a9c6",
            0x45,
        ),
        (
            "galaxy:HNRN",
            "6e200d0501010200062d45a9c5",
            "6e2008050100009c",
            "6e200805020102a0",
            "6e200d0501020200062d45a9c6",
            0x45,
        ),
        (
            "mlily:mdrn:mlily",
            "6e200d0501010200062d56a9d6",
            "6e2008050100009c",
            "6e200805020102a0",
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
    delete: str,
    reply: str,
    code: int,
    instant: int,
) -> None:
    info, _, timeline = _capture(sid, instant)
    assert set(info["time_controls"]) == {"clock", "alarm"}
    assert _traffic(timeline, "alarm:enabled_0645")[0].payload.hex() == add
    [read] = _traffic(timeline, "alarm:read")
    assert read.payload.hex() == query
    fields = [2, 0, 6, 45, code, 0xA9]
    before = _alarm_reply(timeline, read, reply)
    assert before["deviceRepeatAlarmListStatusEvent"] == {"alarm_fields": fields}
    mlily = sid.startswith("mlily:")
    records = "repeat_alarm_records" if mlily else "repeat_alarms"
    assert before[records] == ([fields] if mlily else {"2": fields})

    # MLILY also queries automatically during deletion, before our explicit read.
    removal = _traffic(timeline, "alarm:delete")
    assert [op.payload.hex() for op in removal] == ([delete, query] if mlily else [delete])
    [after] = _traffic(timeline, "alarm:read_after_delete")
    assert read.at_ms < removal[0].at_ms <= removal[-1].at_ms < after.at_ms
    assert after.payload.hex() == query
    # Empty lists are silent. HA publishes the cleared collection at write completion.
    assert not any(row[1] == timeline.operations.index(after) + 1 for row in timeline.device)
    cleared = [
        values[records]
        for ms, _, _, key, values in timeline.published
        if ms == after.at_ms + 7 and key == "goodvibe_events"
    ]
    assert cleared[-1] == ([] if mlily else {})


@pytest.mark.parametrize(
    ("instant", "clock", "countdown"),
    [
        (0, "6e200d080301380102030405ee", ["6e05dd0050", "6e060045b9"]),
        (1, "6e200d08030138071002133843", ["6e0509007c", "6e060145ba"]),
    ],
)
def test_calendar_and_single_alarm_use_local_time(
    instant: int,
    clock: str,
    countdown: list[str],
) -> None:
    _, _, bob = _capture("bobpowerbase", instant)
    assert [op.payload.hex() for op in _traffic(bob, "connect")][-2:] == ["6e15010185", clock]
    local_time = ("2026-01-02T06:45:00+00:00", "2026-07-16T06:45:00+05:45")[instant]
    for sid, action in (("galaxy:Y6RM", "3a66ceaa8b98"), ("mlily:brrm:mlily", "61a7fe7954d9")):
        info, _, timeline = _capture(sid, instant)
        assert set(info["time_controls"]) == {"clock", "alarm"}
        add = _traffic(timeline, "alarm:enabled_0645")
        cancel = _traffic(timeline, "alarm:cancel")
        assert [op.payload.hex() for op in add] == countdown
        assert [op.payload.hex() for op in cancel] == ["6e05000073", "6e06000074"]
        assert add[1].at_ms < cancel[0].at_ms
        saved = _alarm_reply(timeline, add[1], "6e07010177")
        assert saved["saved_single"] == {"action": action, "time": local_time}
        cancelled = _alarm_reply(timeline, cancel[1], "6e07010278")
        assert "deviceCancelAlarmSuccessEvent" in cancelled
        assert "saved_single" not in cancelled


async def test_full_requires_an_enabled_alarm_at_the_second_instant() -> None:
    snapshot = wire_store.load(family="goodvibe")
    sid = "galaxy:Y6RM"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    info = snapshot["scenarios"][sid]["info"]
    alarm = info["second"]["commands"]["alarm:enabled_0645"]
    alarm["call"]["data"]["enabled"] = False
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "missing time control writes: ['alarm']" in failures[sid]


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
    assert commands["connect"]["detail"].startswith("MLILY Control requires ")
    assert commands["button:goodvibe_monitor"]["intended"]
    assert commands["sync_clock"]["intended"]
    _, _, positive = _capture(_MLILY_RM_POSITIVE, instant)
    assert positive.operations[0].characteristic == "00000003-3c17-d293-8e48-14fe2e4da212"
    [sync] = _traffic(positive, "sync_clock")
    assert sync.characteristic == "00000002-3c17-d293-8e48-14fe2e4da212"
    assert sync.kind is False
    assert (b"Asia/Kathmandu" if instant else b"UTC") in sync.payload
    assert positive.device == []

    for negative_sid, positive_sid, duration_probe in (
        ("mlily:6brm:no_light_reply", "mlily", "light_timer_5 min"),
        ("bobpowerbase:ultra:no_light_reply", "bobpowerbase:ultra:w1", "gate:light_timer"),
    ):
        _, rows, denied = _capture(negative_sid, instant)
        assert "6e0a000179" in {op.payload.hex() for op in _traffic(denied, "connect")}
        assert "6e0e00037f" not in {row[4] for row in denied.device}
        if duration_probe == "gate:light_timer":
            assert "light_timer_5 min" not in rows
        for command in (duration_probe, "gate:light_off"):
            assert not _traffic(denied, command)
            assert rows[command]["detail"] == "This bed model has no light settings"
            assert rows[command]["intended"]

        _, _, admitted = _capture(positive_sid, instant)
        assert "6e0e00037f" in {row[4] for row in admitted.device}
        assert [op.payload.hex() for op in _traffic(admitted, "light_timer_5 min")] == [
            "6e0b012ca6"
        ]
        assert [op.payload.hex() for op in _traffic(admitted, "light_timer_Always On")] == [
            "6e0bffff77"
        ]

    _, rows, elite = _capture("bobpowerbase:elite_sh:w1", instant)
    assert "6e0e00037f" in {row[4] for row in elite.device}
    assert "6e16010186" in {row[4] for row in elite.device}
    for command in ("gate:light_timer", "gate:light_color", "gate:light_off"):
        assert not _traffic(elite, command)
        assert rows[command]["intended"]
    assert [op.payload.hex() for op in _traffic(elite, "light:right_selected")] == ["6e01013cac"]

    _, _, ultra = _capture("bobpowerbase:ultra_sh:w1", instant)
    assert [op.payload.hex() for op in _traffic(ultra, "light:right_selected")] == ["6e010075e4"]
    assert [op.payload.hex() for op in _traffic(ultra, "light:rgb")] == ["6e0cff10896e0d2030cb"]


@pytest.mark.parametrize("instant", [0, 1])
def test_link_loss_during_motion_rebinds_before_a_fresh_press(instant: int) -> None:
    _, commands, timeline = _capture("bobpowerbase:elite:link_loss", instant)
    name = "fault:link_loss"
    stopped = commands[name]
    assert stopped["status"] == "error"
    assert stopped["detail"] == "Power Bob Base session changed"
    assert stopped["intended"] and stopped["elapsed_ms"] == 207
    [move] = _traffic(timeline, name)
    assert (move.characteristic, move.kind, move.payload.hex()) == (_W1_TX, False, "6e01002493")
    [disconnected] = [row for row in timeline.device if row[2] == "disconnect"]
    assert disconnected == [move.at_ms + 50, f"before:{name}", "disconnect", "-", "", "link_loss"]

    reconnect = f"reconnect:{name}"
    assert commands[reconnect]["at_ms"] == stopped["at_ms"] + stopped["elapsed_ms"]
    assert commands[reconnect]["handles"] == [[258, _W1_TX], [259, _W1_RX]]
    [subscription] = [
        op for op in timeline.operations if op.command == reconnect and op.kind == "notify"
    ]
    assert subscription.characteristic == _W1_RX and subscription.at_ms > disconnected[0]
    assert [op.payload.hex() for op in _traffic(timeline, reconnect)][:3] == [
        "6e02010071",
        "6e08010178",
        "6e0a000179",
    ]
    *moves, release = _traffic(timeline, "after_reconnect:head_up")
    assert moves and {op.payload.hex() for op in moves} == {"6e01002493"}
    assert release.payload.hex() == "6e01006edd"


async def test_replay_rejects_a_different_valid_motor_report() -> None:
    snapshot = wire_store.load(family="goodvibe")
    sid = "goodvibe:selector-0004"
    [first, *_] = snapshot["scenarios"][sid]["info"]["device"]
    assert first[4] == "6e200e01020300012c021402583f"
    first[4] = "6e200e01020300012c022a025855"
    failures = await wire_snapshot.replay(snapshot, [sid])
    assert "published" in failures[sid]
