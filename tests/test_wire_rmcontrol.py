"""Independent RMControl 21.3.7 packet, settings-menu and feedback examples."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.rmcontrol import RMControl, build
from scripts.wire_contract import Timeline

_ADRM = "rmcontrol:ADRM:right:w1"
_MXRN = "rmcontrol:MXRN:w1"
_HNRN = "rmcontrol:HNRN:n1"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_START = (
    [
        "6e02010071",
        "6e200c080201695735a5003f",
        "6e200d080301380102030405ee",
        "6e08010178",
        "6e0a000179",
    ],
    [
        "6e02010071",
        "6e200c0802016a57eef00549",
        "6e200d08030138071002133843",
        "6e08010178",
        "6e0a000179",
    ],
)


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="rmcontrol")
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ([] if sid == _HNRN else ["clock", "alarm"])
    return case["commands"], wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)


def _frames(stream: Timeline, command: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == command and op.payload]


def _replies(stream: Timeline, command: str) -> list[tuple[str, str, dict[str, object]]]:
    """Join each triggering write to its own notification and resulting state."""
    replies = []
    for index, (at, trigger, kind, _, frame, _) in enumerate(stream.device, 1):
        if kind != "notify":
            continue
        op = stream.operations[trigger - 1]
        if op.command == command:
            assert at == op.at_ms + 7
            state = {
                key: value
                for time, count, channel, key, value in stream.published
                if count == index and time == at and channel == "state"
            }
            replies.append((op.payload.hex(), frame, state))
    return replies


def _rejected(commands: dict, *names: str) -> None:
    for name in names:
        row = commands[name]
        assert row["status"] in {"error", "unsupported"} and row["intended"]
        assert not row.get("writes")


def test_opt_in_and_handset_specific_rejections() -> None:
    scenario, layout = wire_inputs.case(_ADRM)
    route = Route("richmat", None, "renamed", layout, scenario.entry_data)
    assert build(replace(route, entry_data={})) is None
    assert build(replace(route, entry_data={"rmcontrol_product": ""})) is None
    assert build(replace(route, variant="nordic")) is None
    assert build(replace(route, bed_type="other")) is None
    read_only = {**layout, "properties": {_W1_TX: ["read"], _W1_RX: ["notify"]}}
    assert build(replace(route, layout=read_only)) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, RMControl)
    fresh = build(route)
    assert fresh and recipe.bed is not fresh.bed
    reject = recipe.bed.intended
    detail = "Action is absent or ambiguous for this RMControl product"
    assert reject("lumbar_up", "ValueError", detail, declared=False)
    assert not reject("lumbar_up", "ValueError", detail, declared=True)
    assert not reject("lumbar_up", "ValueError", "different failure", declared=False)
    assert not reject("lumbar_up", "TypeError", detail, declared=False)
    assert not reject("pillow_up", "ValueError", detail, declared=False)
    assert not reject(
        "sync_clock",
        "ValueError",
        "Alarm time synchronization requires an aware datetime",
        declared=True,
    )


def test_receiver_checks_side_release_and_countdown_order() -> None:
    scenario, layout = wire_inputs.case(_ADRM)
    recipe = build(Route("richmat", None, "renamed", layout, scenario.entry_data))
    assert recipe is not None
    bed, notify = recipe.bed, Mock()

    def write(ms: int, frame: str) -> None:
        bed.respond("write", _W1_TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="roles"):
        write(0, "6e02010071")
    bed.respond("subscribe", _W1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write(0, "6e08010178")
    for i, frame in enumerate(_START[0]):
        write(100 * i, frame)
    with pytest.raises(ValueError, match="Unexpected"):
        write(500, "6e01240194")  # Superseded field order still has a valid sum.
    with pytest.raises(ValueError, match="checksum"):
        write(500, "6e01012495")
    with pytest.raises(ValueError, match="Unknown ADRM"):
        write(500, "6e0101cf3f")  # MXRN airbag key with ADRM's side.
    write(500, "6e01012494")
    notify.assert_called_with(_W1_RX, bytes.fromhex("6e200a01030301242df1"))
    with pytest.raises(ValueError, match="spacing"):
        write(599, "6e01012494")
    with pytest.raises(ValueError, match="without STOP"):
        write(600, "6e01012595")
    with pytest.raises(ValueError, match="Unfinished"):
        bed.respond("before", "-", b"", 600, notify)
    write(600, "6e01016ede")
    notify.assert_called_with(_W1_RX, bytes.fromhex("6e200a01030301242ef2"))
    with pytest.raises(ValueError, match="low frame"):
        write(700, "6e060259cf")
    write(700, "6e05010074")
    with pytest.raises(ValueError, match="immediately after low"):
        write(800, "6e010159c9")
    with pytest.raises(ValueError, match="countdown action"):
        write(800, "6e0602f268")  # Reading is available on MXRN only in this sample.
    write(800, "6e060259cf")
    notify.assert_called_with(_W1_RX, bytes.fromhex("6e07010177"))
    write(900, "6e200c0802016a57eef00549")
    with pytest.raises(ValueError, match="calendar disagrees"):
        write(1000, "6e200d08030138071003133844")  # One local hour too late.
    write(1000, "6e200d08030138071002133843")


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "writer", "notifier", "response", "down", "stop"),
    [
        (_ADRM, _W1_TX, _W1_RX, True, "6e01012595", "6e01016ede"),
        (_MXRN, _W1_TX, _W1_RX, False, "6e01002594", "6e01006edd"),
        (_HNRN, _N1_TX, _N1_RX, False, "25", "6e"),
    ],
)
def test_queue_and_renewed_holds(
    sid: str, writer: str, notifier: str, response: bool, down: str, stop: str, instant: int
) -> None:
    commands, stream = _capture(sid, instant)
    assert stream.operations[0].kind == "notify"
    last = -100
    for op in stream.operations:
        if op.kind == "notify":
            assert op.characteristic == notifier and op.command in {
                "connect",
                "reconnect:fault:link_loss",
            }
        else:
            assert op.characteristic == writer and op.kind is response
            assert op.at_ms >= last + 100
            last = op.at_ms
    assert all(event[3] == notifier for event in stream.device if event[2] == "notify")
    assert all(row[2] != "position" for row in stream.published)
    for name, row in commands.items():
        if name != "fault:link_loss" and row["status"] not in ("ok", "same"):
            _rejected(commands, name)
    # Two inherited toggle probes write even on products without massage.
    # Their presence in this capture must not imply advertised controls.
    for name in ("massage_head_toggle", "massage_foot_toggle"):
        assert "expect" not in commands[name]["call"]
        assert not _replies(stream, name)
    for command, start, count, deadline, releases, initial in (
        ("lease:expire", 93, 20, 2000, 1, 45),
        ("lease:stop", 0, 14, 1375, 2, 25),
    ):
        row = commands[command]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        # Expiry sends cleanup. An explicit STOP also sends the requested stop.
        explicit = releases - 1
        all_off = {"6e": "47", "6e01006edd": "6e010047b6"}.get(stop, "6e010147b7")
        assert _frames(stream, command) == [down] * count + [stop] + [all_off, stop] * explicit
        assert [op.at_ms - row["at_ms"] for op in stream.operations if op.command == command] == [
            *(start + 100 * i for i in range(count + releases)), *([start + 100 * count + 207] * explicit)
        ]
        replies = _replies(stream, command)
        assert [tx for tx, _, _ in replies] == [down] * count + [stop]
        for i, (_, frame, state) in enumerate(replies):
            assert bytes.fromhex(frame)[-2] == initial - i
            assert state == {
                "rmcontrol_motor_angle_position": 1,
                "rmcontrol_motor_angle_angle": initial - i,
            }


@pytest.mark.parametrize("instant", [0, 1])
def test_adrm_right_clock_light_and_countdown(instant: int) -> None:
    commands, stream = _capture(_ADRM, instant)
    assert _frames(stream, "connect") == _START[instant]
    assert _replies(stream, "connect") == [
        ("6e08010178", "6e09010078", {"rmcontrol_capability_alarm": True}),
        ("6e0a000179", "6e0e00037f", {"rmcontrol_capability_light": True}),
    ]
    assert _frames(stream, "pillow_up") == ["6e01013faf"] * 7 + ["6e01016ede"]
    assert _frames(stream, "preset_lounge") == ["6e010159c9"]  # Packet appendix V4.
    assert _frames(stream, "memory_recall_1") == ["6e01012e9e"]
    assert _frames(stream, "memory_program_1") == ["6e01012b9b"]
    assert _frames(stream, "lights_toggle") == ["6e01013cac"]
    assert _replies(stream, "light:rgb") == [
        (
            "6e0cff017a6e0d020380",
            "6e200b04010300010203a7",
            {"rmcontrol_rgb_rgb": [1, 2, 3], "under_bed_lights_rgb": [1, 2, 3]},
        )
    ]
    assert _replies(stream, "light_timer_5 min") == [
        (
            "6e0b012ca6",
            "6e200a04020200012ccd",
            {"rmcontrol_light_timer_seconds": 300, "light_timer_option": "5 min"},
        )
    ]
    assert _frames(stream, "light_timer_Always On") == ["6e0bffff77"]
    assert _frames(stream, "light_timer_15 min") == ["6e0b038400"]
    # UTC versus Kathmandu (+05:45). Only the zone byte truncates to whole hours.
    assert (
        _frames(stream, "sync_clock")
        == [
            ["6e200c080201695735b60050", "6e200d080301380102030416ff"],
            ["6e200c0802016a57ef01055b", "6e200d08030138071002140d19"],
        ][instant]
    )
    assert commands["rmcontrol_sync_alarm_time"]["call"]["args"] == [{"time": "local_wall"}]
    _rejected(
        commands,
        "lumbar_up",
        "lights_on",
        "rmcontrol_sync_alarm_time",
        "rmcontrol_alarm_30",
        "rmcontrol_query_alarms",
        "rmcontrol_delete_alarm_1",
        "alarm:unlisted",
    )
    assert _frames(stream, "alarm:30") == ["6e051e0091", "6e060058cc"]
    # At write time 11:37 is 513 or 557 minutes away. The first is the reviewed 0x59 vector.
    assert _frames(stream, "alarm:once") == [("6e05010074", "6e052d00a0")[instant], "6e060259cf"]
    assert _replies(stream, "alarm:once") == [
        ("6e060259cf", "6e07010177", {"rmcontrol_single_alarm_result": "added"})
    ]
    assert _frames(stream, "alarm:cancel") == ["6e05000073", "6e06000074"]
    assert _replies(stream, "alarm:cancel") == [
        ("6e06000074", "6e07010278", {"rmcontrol_single_alarm_result": "cancelled"})
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_mxrn_repeat_records_survive_loss_and_selective_delete(instant: int) -> None:
    commands, stream = _capture(_MXRN, instant)
    assert _frames(stream, "connect") == _START[instant]
    assert (
        _frames(stream, "sync_clock")
        == [
            ["6e200c080201695735b5004f", "6e200d080301380102030415fe"],
            ["6e200c0802016a57ef00055a", "6e200d08030138071002140c18"],
        ][instant]
    )
    assert _frames(stream, "lumbar_up") == ["6e01003fae"] * 7 + ["6e01006edd"]
    assert _frames(stream, "preset_lounge") == ["6e010059c8"]  # Packet appendix V1.
    _rejected(commands, "alarm:30", "pillow_up", "preset_anti_snore", "lights_toggle")
    query = "6e2008050100009c"
    assert _frames(stream, "rmcontrol_query_alarms") == [query]
    assert not _replies(stream, "rmcontrol_query_alarms")
    assert _frames(stream, "alarm:repeat") == ["6e200d050101030007235983ab"]
    assert _frames(stream, "alarm:reading") == ["6e200d05010101000723f25110"]
    lounge = {
        "alarm_id": 3,
        "record_flag": 0,
        "hour": 7,
        "minute": 35,
        "command": 0x59,
        "repeat_mask": 0x83,
    }
    reading = {**lounge, "alarm_id": 1, "command": 0xF2, "repeat_mask": 0x51}
    expected = [
        (query, frame, {f"rmcontrol_repeat_alarm_{k}": v for k, v in record.items()})
        for frame, record in (
            ("6e200d050102030007235983ac", lounge),
            ("6e200d05010201000723f25111", reading),
        )
    ]
    assert _replies(stream, "alarm:readback") == expected
    fault = commands["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["intended"]
    assert _frames(stream, "fault:link_loss") == ["6e01002493"]
    assert [row for row in stream.device if row[2] == "disconnect"] == [
        [fault["at_ms"] + 60, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = "reconnect:fault:link_loss"
    assert commands[reconnect]["handles"] == [[258, _W1_TX], [259, _W1_RX]]
    assert _frames(stream, reconnect) == [
        "6e02010071",
        ("6e200c080201695735c3005d", "6e200c0802016a57ef0e0568")[instant],
        ("6e200d0803013801020304230c", "6e200d08030138071002141a26")[instant],
        "6e08010178",
        "6e0a000179",
    ]
    assert _replies(stream, reconnect) == _replies(stream, "connect")
    assert _frames(stream, "alarm:delete") == ["6e200805020103a1"]
    assert _replies(stream, "alarm:remaining") == expected[1:]
    assert [row[5] for row in stream.device[-3:]] == [1, 1, 1]
    assert [row[4] for row in stream.published if row[3] == "last_received_alarm_records"] == [
        {"3": lounge, "1": reading},
        {"1": reading},
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_hnrn_advertisement_unlocks_snore_but_clock_cannot_supply_an_alarm_list(
    instant: int,
) -> None:
    commands, stream = _capture(_HNRN, instant)
    assert _frames(stream, "connect") == ["00", "6e2008060300009f", "01", "01"]
    assert _replies(stream, "connect") == [
        (
            "6e2008060300009f",
            "6e200a0603030041ffe4",
            {"rmcontrol_anti_snore_sleep_advertisement": [65, 255]},
        ),
        ("01", "6e09010078", {"rmcontrol_capability_alarm": True}),
        ("01", "6e0e00037f", {"rmcontrol_capability_light": True}),
    ]
    _rejected(
        commands,
        "alarm:no_catalog",
        "memory_program_1",
        "memory_recall_1",
        "set_synchro_on",
        "set_synchro_off",
    )
    assert _frames(stream, "preset_flat") == ["31"] * 7 + ["6e"]
    buttons = "button:product_action_rmcontrol_detailspagedisplaylist_"
    assert _frames(stream, buttons + "itemsyncon_9_long") == ["bc"]
    assert _frames(stream, buttons + "itemsyncoff_10_long") == ["bd"]
    switch, config = "6e2008060100009d", "6e20090605000000a2"
    assert _replies(stream, "rmcontrol_query_anti_snore") == [
        (switch, "6e20090601030001a2", {"rmcontrol_anti_snore_enabled": True}),
        (config, "6e200a060502000214bb", {"rmcontrol_anti_snore_intervention_time": 20}),
    ]
    assert _frames(stream, "rmcontrol_anti_snore_switch_on") == ["6e20090601010001a0"]
    assert _frames(stream, "rmcontrol_anti_snore_switch_off") == ["6e200906010100009f"]
    assert _frames(stream, "anti_snore_count") == ["6e200a060501010003a8"]
    # The specialized review varies only mode, keeping the value at nine.
    assert _frames(stream, "snore:count") == ["6e200a060501010009ae"]
    assert _frames(stream, "snore:time") == ["6e200a060501020009af"]
    off = (switch, "6e20090601030000a1", {"rmcontrol_anti_snore_enabled": False})
    assert _replies(stream, "snore:count_readback") == [
        off,
        (config, "6e200a060502000109af", {"rmcontrol_anti_snore_intervention_count": 9}),
    ]
    assert _replies(stream, "snore:time_readback") == [
        off,
        (config, "6e200a060502000209b0", {"rmcontrol_anti_snore_intervention_time": 9}),
    ]


def test_replay_detects_wrong_capability_and_valid_but_changed_alarm_record() -> None:
    snapshot = wire_store.load(family="rmcontrol")
    cases = snapshot["scenarios"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        # Each replacement is checksum-valid. An ordinary snore event cannot replace the name.
        cases[_ADRM]["info"]["device"][0][4] = "6e0e00037f"
        cases[_HNRN]["info"]["device"][0][4] = "6e2100008f"
        report = next(
            row for row in cases[_MXRN]["info"]["device"] if row[4] == "6e200d050102030007235983ac"
        )
        report[4] = "6e200d050102030007245983ad"
        failures = runner.run(wire_snapshot.replay(snapshot, require_full=True))
    assert set(failures) == {_ADRM, _MXRN, _HNRN}
    assert "alarm:once" in failures[_ADRM]
    assert "rmcontrol_query_anti_snore" in failures[_HNRN]
    assert "rmcontrol_repeat_alarm_minute" in failures[_MXRN]
