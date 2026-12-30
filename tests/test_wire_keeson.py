"""Independent literals and parser checks for the calibrated Keeson receiver."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.keeson import build

_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_UART_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_BASE_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
_UART_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="keeson")


def _run(snapshot: dict, sid: str, instant: int) -> wire_contract.Timeline:
    return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("variant", "tx", "rx", "response", "hold", "saved"), [
    ("purple_premium", _FFE9, _FFE4, True, "e5fe160200000004", "e5fe1600400000c6"),
    ("purple_premium_plus", _UART_TX, _UART_RX, False, "04020000000200", "04020000200000"),
])
def test_purple_smart_base_wire_contract(snapshot, instant, variant, tx, rx, response, hold, saved):
    sid = f"keeson:{variant}"
    wire_store.require_full(snapshot["scenarios"][sid], snapshot)
    trace = _run(snapshot, sid, instant)
    writes = [op for op in trace.operations if isinstance(op.kind, bool)]
    assert writes and all(op.characteristic == tx and op.kind is response for op in writes)
    assert any(op.kind == "notify" and op.characteristic == rx for op in trace.operations)
    assert {packet[:4] for _, _, kind, uuid, packet, *_ in trace.device if kind == "notify" and uuid == rx} == {
        "a50b", "a50c",
    }

    def frames(action):
        sent = [op for op in writes if op.command == action]
        return [(op.at_ms - sent[0].at_ms, op.payload.hex()) for op in sent]

    assert frames("connect") == [(0, "01c000"), (7, "00b0")]
    for lease in ("lease:stop", "lease:expire"):
        held = frames(lease)
        assert held[:-1] == [(100 * i, hold) for i in range(len(held) - 1)]
        assert held[-1] == (1375 if lease == "lease:stop" else 2000, "04020000000000")
    assert frames("memory_program_2") == [(200 * i, saved) for i in range(26)]
    assert frames("button:program_memory_2") == [(200 * i, saved) for i in range(26)]
    assert frames("light_timer_0 s") == [(0, "00b0"), (7, "02060005"), (14, "00b0")]
    for zone, word in (("Head", "08"), ("Legs", "04"), ("Both", "01")):
        for minutes in (10, 20, 30):
            repeats = minutes // 10 - 1
            prepare = variant == "purple_premium" and zone == "Head" and minutes == 10
            offset = 7 if prepare else 0
            assert frames(f"massage:{zone}:{minutes}") == [
                *([(0, "00b0")] if prepare else []),
                (offset, "04020200000000"), (offset + 500, f"04020000{word}0000"),
                *((offset + 1500 + i * 1000, "04020000020000") for i in range(repeats)),
            ]


@pytest.mark.parametrize("instant", [0, 1])
def test_members_mark_clocks_alarms_and_held_release(snapshot: dict, instant: int) -> None:
    sid = "members_mark:M2:side_a"
    wire_store.require_full(snapshot["scenarios"][sid], snapshot)
    run = _run(snapshot, sid, instant)

    def writes(command: str) -> list[str]:
        return [
            op.payload.hex() for op in run.operations if op.command == command and op.kind is False
        ]

    assert writes("connect") == [("e780017e000203040709", "e780017e061002133ab4")[instant]]
    assert writes("sync_clock") == [("e780017e0002030414fc", "e780017e061002140be2")[instant]]
    assert writes("alarm:move_to_one_time_tv") == [
        "ed8003061e0420000000000000000047",
        ("ed8002111937300000000000000000ff", "ed8002120a0430000000000000000040")[instant],
    ]
    assert writes("button:dismiss_alarm") == ["e180049a"] * 4
    for command in ("lease:expire", "lease:stop", "stop:back_open"):
        frames = writes(command)
        assert len(frames) > 2 and frames[0] == "e6fe16010000000103"
        assert set(frames[:-1]) == {"e6fe16010000000103"}
        assert frames[-1] == "e6fe16000000000104"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("layout", ["H", "M1", "M2", "M3"])
def test_members_mark_publishes_angles_for_the_selected_mode(
    snapshot: dict, instant: int, layout: str
) -> None:
    for mode in ("both", "side_a", "side_b"):
        run = _run(snapshot, f"members_mark:{layout}:{mode}", instant)
        angle_keys = (
            {("position", "back"), ("position", "legs")}
            if mode == "both"
            else {("state", "members_mark_back_angle"), ("state", "members_mark_legs_angle")}
        )
        angles = [
            (ms, (kind, key), value)
            for ms, _, kind, key, value in run.published
            if kind == "position" or key.startswith("members_mark_")
        ]
        assert {key for _, key, _ in angles} == angle_keys, mode
        assert {key: value for ms, key, value in angles if ms == 0} == dict.fromkeys(angle_keys, 1)
        assert any(ms > 0 and value > 1 for ms, _, value in angles)


def test_members_mark_uses_all_receive_matches_and_the_last_writer(snapshot: dict) -> None:
    sid = "members_mark:M2:wwr"
    run = _run(snapshot, sid, 0)
    connect = [op for op in run.operations if op.command == "connect"]
    assert [(op.characteristic, op.kind) for op in connect] == [
        (_FFE4, "notify"),
        (_FFE4, "notify"),
        (_FFE9, False),
    ]
    targets = snapshot["scenarios"][sid]["info"]["gatt_services"]
    assert [targets[str(index)] for index in (1, 2, 3)] == [
        "0000ffff-0000-1000-8000-00805f9b34fb",
        "0000ffe0-0000-1000-8000-00805f9b34fb",
        _BASE_SERVICE,
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_records_motor_stop_and_query_on_their_original_roles(
    snapshot: dict, instant: int
) -> None:
    ff04 = "0000ff04-0000-1000-8000-00805f9b34fb"
    b002 = "0000b002-0000-1000-8000-00805f9b34fb"
    p5 = _run(snapshot, "sleep_assist_pro:p5:ksslbed", instant)
    p4 = _run(snapshot, "sleep_assist_pro:p4", instant)
    for run, command, uuid, expected in (
        (p5, "lease:expire", ff04, "AA050300040000"),
        (p5, "lease:stop", ff04, "AA050300040000"),
        (p5, "button:sleep_assist_pro_refresh_status", ff04, "AA00030002XXXX"),
        (p4, "preset_zero_g", b002, "AA00030002XXXX"),
    ):
        writes = [op for op in run.operations if op.command == command]
        assert all(op.characteristic == uuid and op.kind is True for op in writes)
        assert all(0 < len(op.payload) <= 20 for op in writes)
        stream = b"".join(op.payload for op in writes).decode()
        decoder = json.JSONDecoder()
        frames = []
        while stream:
            frame, end = decoder.raw_decode(stream)
            frames.append(frame)
            stream = stream[end:]
        tail = frames[-1]
        assert tail["cmd"] == expected
        assert tail["type"] == 12
        assert tail["id"] == ("KSSLBED_TEST" if uuid == ff04 else "KSWF012345678901")
        assert tail["ts"] != 0
        if command in ("lease:expire", "lease:stop"):
            assert {frame["cmd"] for frame in frames[:-1]} == {"AA010805014000000000B94D"}
        if uuid == b002:
            assert [frame["cmd"]["key"] for frame in frames[:-1]] == ["00001000", "00000000"]


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_records_passive_ff02_readings_at_both_clocks(
    snapshot: dict, instant: int
) -> None:
    ff02 = "0000ff02-0000-1000-8000-00805f9b34fb"
    hidden = (None, None, None)
    single = b'{"data":{"heart":61,"breath":14,', b'"status":[0,1,2]}}'
    split = (
        b'{"id":"KSSLBED03-LAB","data":{"heart":44,"breath":8,"status":[0,1,2]}}'
        b'{"id":"KSSLBED06-LAB","data":{"heart":52,"breath":9,"status":[2]}}',
    )
    for route, chunks, readings in (
        ("kspsbed", single, {"": [
            (1000, (61, 14, 0)), (2000, hidden), (3000, (61, 14, 1)), (13000, hidden),
        ]}),
        ("ksslbed", split, {
            "left_": [(1000, (44, 8, 0)), (2000, hidden), (3000, (44, 8, 1)), (13000, hidden)],
            "right_": [(1000, (52, 9, 1)), (11000, hidden)],
        }),
    ):
        run = _run(snapshot, f"sleep_assist_pro:p5:{route}", instant)
        assert [
            (kind, char, bytes.fromhex(payload))
            for ms, _, kind, char, payload, _ in run.device if ms == 0
        ] == [("notify", ff02, chunk) for chunk in chunks]
        assert [
            (op.at_ms, op.characteristic)
            for op in run.operations if op.kind == "notify"
        ] == [(0, ff02)]
        for side, expected in readings.items():
            for index, measure in enumerate(("heart_rate", "breathing_rate", "body_movement_count")):
                assert [
                    (ms, value)
                    for ms, _, kind, key, value in run.published
                    if ms and kind == "state" and key == f"sleep_assist_pro_{side}{measure}"
                ] == [(ms, value[index]) for ms, value in expected]


@pytest.mark.parametrize("variant", ["ergomotion_sync_mancini", "ergomotion_sync_rio_6"])
def test_sync_records_only_the_three_massage_keys(snapshot: dict, variant: str) -> None:
    sid = f"keeson:{variant}"
    keys = {
        "massage_head_toggle": "040200000800",
        "massage_foot_toggle": "040200000400",
        "massage_mode_step": "040200000200",
    }
    commands = snapshot["scenarios"][sid]["commands"]
    assert {name for name in commands if name.startswith("massage_")} == keys.keys()
    assert sorted(
        (op.command, op.payload.hex())
        for op in _run(snapshot, sid, 0).operations
        if op.command.startswith("massage_")
    ) == sorted(keys.items())


@pytest.mark.parametrize("instant", [0, 1])
def test_simon_li_requires_write_even_when_notifications_work(snapshot: dict, instant: int) -> None:
    # Simon Li 1.0.1 E17 checks PROPERTY_WRITE before submitting any control.
    base = "keeson:simon_li:props_"
    good, denied = (snapshot["scenarios"][base + mode] for mode in ("write", "wwr"))
    assert good["info"]["setup"]["gatt"]["services"] == denied["info"]["setup"]["gatt"]["services"]
    assert denied["info"]["setup"]["rejected_writer"]["uuid"] == _FFE9
    wire_store.require_full(denied, snapshot)
    assert {key: row["call"] for key, row in good["commands"].items()} == {
        key: row["call"] for key, row in denied["commands"].items()
    }
    blocked = _run(snapshot, base + "wwr", instant)
    assert [(op.command, op.characteristic, op.kind) for op in blocked.operations] == [
        ("connect", _FFE4, "notify")
    ] * 3
    refused = {name for name, row in denied["commands"].items() if row["status"] == "error"}
    accepted = _run(snapshot, base + "write", instant)
    assert len(refused) == 50
    assert {
        op.command for op in accepted.operations if op.characteristic == _FFE9 and op.kind is True
    } == refused
    plan = dict(
        wire_contract.ordered(
            good["commands"], good["info"]["second"]["commands"] if instant else {}
        )
    )
    for end, delays in (("expire", [2010]), ("stop", [1385, 1392])):
        name = f"lease:{end}"
        assert [
            op.at_ms - plan[name]["at_ms"]
            for op in accepted.operations
            if op.command == name and op.payload.hex() == "e5fe160000000006"
        ] == delays


def test_rejected_writer_requires_exact_silent_control_failures(snapshot: dict) -> None:
    original = snapshot["scenarios"]["keeson:simon_li:props_wwr"]
    for change in ("write", "different_error", "traffic", "success", "missing_lease", "second"):
        case = deepcopy(original)
        info, rows = case["info"], case["commands"]
        if change == "write":
            info["setup"]["gatt"]["properties"][_FFE9] = ["write", "write-without-response"]
        elif change == "different_error":
            rows["head_up"]["detail"] = "The link was lost"
        elif change == "traffic":
            rows["lease:stop"]["writes"].append([0, "0000ffe9", False, "e5fe160000000006", 1, 0])
        elif change == "success":
            rows["head_up"]["status"] = "ok"
        elif change == "missing_lease":
            del rows["lease:stop"]
        else:
            info["second"]["commands"]["lease:expire"] = {**rows["lease:expire"], "status": "ok"}
        with pytest.raises(ValueError, match="tracker level"):
            wire_store.require_full(case, snapshot)
        with pytest.raises(ValueError, match="invalid rejected writer"):
            wire_contract.timeline(case, snapshot["chars"], 0)


@pytest.mark.parametrize("change", ["other_writer", "no_notify", "other_subscription", "wrong_count"])
def test_rejected_writer_requires_declared_gatt_roles(snapshot: dict, change: str) -> None:
    case = deepcopy(snapshot["scenarios"]["keeson:simon_li:props_wwr"])
    setup = case["info"]["setup"]
    subscription = case["commands"]["connect"]["writes"][0]
    if change == "other_writer":
        setup["rejected_writer"]["uuid"] = "0000b002-0000-1000-8000-00805f9b34fb"
    elif change == "no_notify":
        setup["gatt"]["properties"][_FFE4] = ["read"]
    elif change == "other_subscription":
        subscription[1] = "0000ffe9"
    else:
        subscription[4] -= 1
    with pytest.raises(ValueError, match="tracker level MISSING"):
        wire_store.require_full(case, snapshot)
    with pytest.raises(ValueError, match="invalid rejected writer"):
        wire_contract.timeline(case, snapshot["chars"], 0)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("command", ["head_up", "connect"])
def test_rejected_controls_need_a_working_plan_at_both_clocks(snapshot: dict, instant: int, command: str) -> None:
    denied = snapshot["scenarios"]["keeson:simon_li:props_wwr"]
    pair = {"chars": snapshot["chars"], "scenarios": {"blocked": denied}}
    with pytest.raises(ValueError, match="tracker level ONE-WAY"):
        wire_store.require_full(denied, pair)
    peer = deepcopy(snapshot["scenarios"]["keeson:simon_li:props_write"])
    pair["scenarios"]["compatible"] = peer
    wire_store.require_full(denied, pair)
    rows = peer["info"]["second"]["commands"] if instant else peer["commands"]
    rows[command] = {
        **peer["commands"][command],
        "writes": [] if command == "connect" else [[0, _FFE4 if instant else "0000ffe4", "notify", "", 1, 0]],
    }
    wire_contract.timeline(peer, snapshot["chars"], instant)
    with pytest.raises(ValueError, match="tracker level ONE-WAY"):
        wire_store.require_full(denied, pair)


def test_compatible_simon_writer_needs_notify_and_uses_android_default_mode(snapshot: dict) -> None:
    denied = snapshot["scenarios"]["keeson:simon_li:props_wwr"]
    peer = deepcopy(snapshot["scenarios"]["keeson:simon_li:props_write"])
    pair = {"chars": snapshot["chars"], "scenarios": {"blocked": denied, "compatible": peer}}
    properties = peer["info"]["setup"]["gatt"]["properties"]
    properties[_FFE4] = ["read"]
    with pytest.raises(ValueError, match="tracker level ONE-WAY"):
        wire_store.require_full(denied, pair)
    properties[_FFE4] = ["notify"]
    properties[_FFE9] = ["write", "write-without-response"]
    with pytest.raises(ValueError, match="tracker level ONE-WAY"):
        wire_store.require_full(denied, pair)
    for row in peer["commands"].values():
        for write in row.get("writes", []):
            if write[1] == "0000ffe9":
                write[2] = False
    wire_store.require_full(denied, pair)


@pytest.mark.parametrize("instant", [0, 1])
def test_simon_li_recovers_on_new_handles_after_two_presses(snapshot: dict, instant: int) -> None:
    sid = "keeson:simon_li"
    case = snapshot["scenarios"][sid]
    trace = _run(snapshot, sid, instant)
    rows = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    fault = rows["fault:link_loss"]
    start = fault["at_ms"]
    assert trace.device == [
        [start + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 224
    rebound = rows["reconnect:fault:link_loss"]
    assert rebound["call"]["first_handle"] == 257
    assert all(handle > 257 for handle, _ in rebound["handles"])
    # E12-E17. With both properties Android retains the default no-response mode.
    end = rows["stop:after_memory"]["at_ms"]
    assert [
        (op.at_ms - start, op.characteristic, op.kind, op.payload.hex())
        for op in trace.operations
        if start <= op.at_ms < end
    ] == [
        (0, _FFE9, False, "e5fe160000000402"),
        (107, _FFE9, False, "e5fe160000000402"),
        *[(224, _FFE4, "notify", "")] * 3,
        (224, _FFE9, False, "e5fe1600000008fe"),
        (331, _FFE9, False, "e5fe1600000008fe"),
        (438, _FFE9, False, "e5fe1600000008fe"),
        (555, _FFE9, False, "e5fe160000000006"),
    ]


@pytest.mark.parametrize(
    "sid, command, characteristic, response, literal",
    [
        # The literal rows are from each named app's own sealed report. The WWR
        # branch and FFE/UART distinction are separate assertions from the bytes.
        ("axis", "head_up", _UART_TX, True, "040200000001"),
        ("betterliving2:p1:2", "head_up", _FFE9, True, "e5fe160000000105"),
        (
            "betterliving2:p2:2",
            "probe:enabled_alarm",
            _FFE9,
            True,
            "ed8003071ebe1100000000000000009b",
        ),
        ("betterliving2:p3:2", "probe:enabled_alarm", _UART_TX, True, "0705be05071e000100"),
        ("comfortbase:accord", "head_up", _FFE9, True, "e6fe16010000000004"),
        ("dunlopillo:d1", "head_up", _FFE9, False, "e5fe160100000005"),
        (
            "dynasty_base_a:p2:20",
            "head_up",
            "62741525-52f9-8864-b1ab-3b3a8d65950b",
            False,
            "040200000001",
        ),
        ("enso:3", "head_up", _FFE9, True, "e5fe160100000005"),
        ("ergoguest", "head_up", _UART_TX, False, "aa03000a00040101000000f9f355"),
        ("ergosportive:hardware221", "head_up", _UART_TX, True, "aa03000a00040101000000f9f355"),
        ("gardaflex", "head_up", _FFE9, True, "e5fe160100000005"),
        ("jalon", "head_up", _UART_TX, False, "05020000000100"),
        ("jalon:p2", "head_up", _FFE9, False, "e6fe16010000000004"),
        ("jd_jingzao:plus", "head_up", _UART_TX, True, "04020000000100"),
        ("junasleep:b", "head_up", _FFE9, True, "e5fe160100000005"),
        ("keeson:adjustable_lite:props_wwr", "head_up", _UART_TX, False, "040200000001"),
        ("keeson:comfortfurniture", "back_up", _FFE9, False, "e5fe160000000105"),
        ("keeson:restonic_a:props_wwr", "head_up", _FFE9, False, "e5fe160100000005"),
        ("keeson:sialiy", "back_up", _FFE9, True, "e5fe160000000105"),
        ("keeson:simon_li:props_write", "head_up", _FFE9, True, "e5fe160000000402"),
        ("kingkoil", "head_up", _UART_TX, True, "040200000001"),
        ("konfurt:2:no_response", "head_up", _FFE9, False, "e6fe16010000000004"),
        ("luffabenzpro3", "head_up", _FFE9, False, "e5fe160000000105"),
        ("movita", "set_alarm:weekdays", _FFE9, False, "ed8003061ebe0d0000000000000000a0"),
        ("ormatek:okin24:lite:nordic", "head_up", _UART_TX, False, "05020000000100"),
        ("powersbedding:p2_uart", "head_up", _UART_TX, False, "e6fe16010000000004"),
        ("sherwood", "head_up", _FFE9, True, "e5fe160100000005"),
        ("sleep_assist_pro", "head_up", _UART_TX, True, "aa03000a00040101000000f9f355"),
        ("smartrest", "head_up", _FFE9, True, "e5fe160000000105"),
        ("soflier", "head_up", _FFE9, True, "e5fe160100000005"),
        ("somos:e", "lease:expire", _UART_TX, True, "05020000000100"),
        ("symphony_sleep:400E:box2", "probe:enabled_alarm", _UART_TX, True, "0705ff020645000100"),
        ("tempur_china", "head_up", _FFE9, False, "e5fe160100000005"),
        ("titan_enso", "head_up", _FFE9, True, "e5fe160100000005"),
        ("yamada:p2", "head_up", _FFE9, True, "05020000000100"),
    ],
)
def test_app_local_literal_on_selected_gatt_role(
    snapshot: dict,
    sid: str,
    command: str,
    characteristic: str,
    response: bool,
    literal: str,
) -> None:
    expected = bytes.fromhex(literal)
    for instant in (0, 1):
        writes = [op for op in _run(snapshot, sid, instant).operations if op.command == command]
        assert any(
            op.payload == expected and op.characteristic == characteristic and op.kind is response
            for op in writes
        )


@pytest.mark.parametrize(
    ("sid", "move", "release"),
    [
        ("axis", "040200000001", None),
        ("jd_jingzao", "04020000000100", "04020000000000"),
        ("keeson:restonic_a", "e5fe160100000005", "e5fe160000000006"),
        ("symphony_sleep:400E:box2", "05020000000100", "05020000000000"),
    ],
)
def test_renewed_stream_stops_and_releases_as_its_app_requires(
    snapshot: dict,
    sid: str,
    move: str,
    release: str | None,
) -> None:
    for instant in (0, 1):
        timeline = _run(snapshot, sid, instant)
        for end, deadline in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            ops = [op for op in timeline.operations if op.command == name]
            row = snapshot["scenarios"][sid]["commands"][name]
            assert row["ended_ms"] == deadline
            assert row["call"]["renew_after_ms"] == 800
            motion = [op for op in ops if op.payload.hex() == move]
            assert motion and motion[-1].at_ms - row["at_ms"] >= 1200
            assert ops[0] == motion[0]
            if release is None:
                assert ops == motion
                assert motion[-1].at_ms - row["at_ms"] < deadline
            else:
                assert ops[-1].payload.hex() == release
                assert ops[-1].at_ms - row["at_ms"] >= deadline


@pytest.mark.parametrize("sid", ["askona", "askona:element"])
def test_askona_one_shot_cancels_the_pending_write_without_stop(
    snapshot: dict,
    sid: str,
) -> None:
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        timeline = _run(snapshot, sid, instant)
        overlay = case["info"]["second"] if instant else {}
        row = overlay.get("commands", {}).get("lease:stop", case["commands"]["lease:stop"])
        assert row["call"]["cancel_only"] is True
        assert row["ended_ms"] == 2
        writes = [
            (index, op)
            for index, op in enumerate(timeline.operations, 1)
            if op.command == "lease:stop"
        ]
        ((index, command),) = writes
        assert command.payload == bytes.fromhex("e5fe170000000005")
        interrupted = overlay.get("interrupted_writes", case["info"]["interrupted_writes"])
        assert [index, command.at_ms + 2] in interrupted
        assert case["commands"]["stop_all"]["intended"]
        assert not any(event[1] == index for event in timeline.device)


def test_askona_feedback_drives_the_steps_and_stops_within_the_finite_probe(snapshot: dict) -> None:
    sid = "askona:180x200"
    for instant in (0, 1):
        run = _run(snapshot, sid, instant)
        for command, axis, key, target in (
            ("position_back_32", "back", "e5fe160200000004", 32),
            ("position_legs_11", "legs", "e5fe1608000000fe", 11),
        ):
            times = [op.at_ms for op in run.operations if op.command == command]
            assert times
            assert all(op.payload.hex() == key for op in run.operations if op.command == command)
            positions = [
                event[4]
                for event in run.published
                if times[0] <= event[0] <= times[-1] + 7 and event[2:4] == ["position", axis]
            ]
            assert positions and positions[-1] <= target + 1
        assert all(
            op.payload.hex() == "e5fe160200000004"
            for op in run.operations
            if op.command in {"lease:expire", "lease:stop"}
        )


@pytest.mark.parametrize(
    "instant, clock", [(0, "e780017e00020304050b"), (1, "e780017e0610021338b6")]
)
def test_yamada_keeps_the_other_slot_across_clock_and_alarm_readback(
    snapshot: dict,
    instant: int,
    clock: str,
) -> None:
    run = _run(snapshot, "yamada", instant)
    assert [
        op.payload.hex() for op in run.operations if op.command == "connect" and op.kind is True
    ] == [clock]
    assert [op.payload.hex() for op in run.operations if op.command == "probe:enabled_alarm"] == [
        "ed8003071ebe0d082dff0f000000005c",
        "e180039b",
    ]
    assert any(row[4] == "ed8003071ebe0d082dff0f" for row in run.device)
    state = {row[3]: row[4] for row in run.published if row[2] == "state"}
    assert state["yamada_alarm_1"] == state["yamada_alarm_2"] == "on"
    assert (state["yamada_hour_1"], state["yamada_minute_1"], state["yamada_week_1"]) == (
        7,
        30,
        190,
    )
    assert (state["yamada_hour_2"], state["yamada_minute_2"], state["yamada_week_2"]) == (
        8,
        45,
        255,
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_readback_is_published_after_the_query(snapshot: dict, instant: int) -> None:
    run = _run(snapshot, "symphony_sleep:400E:box2", instant)
    (set_alarm,) = [
        op for op in run.operations if op.payload == bytes.fromhex("0705ff020645000100")
    ]
    assert any(
        time > set_alarm.at_ms and key == "symphony_alarm_time" and value == "06:45"
        for time, _, kind, key, value in run.published
        if kind == "state"
    )
    assert any(row[4] == "000c0000ff0206450001" for row in run.device)


@pytest.mark.parametrize(
    "instant,expected",
    [(0, "2026-01-02T03:06:32.850000+00:00"), (1, "2026-07-15T20:37:23.850000+00:00")],
)
def test_json_timer_publication_uses_the_frozen_utc_clock(
    snapshot: dict,
    instant: int,
    expected: str,
) -> None:
    run = _run(snapshot, "ergo_wellness", instant)
    deadline = next(
        row[4] for row in run.published if row[3] == "ergo_wellness_circulation_ends" and row[4]
    )
    assert deadline == {"iso": expected}


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_reads_back_an_enabled_wake_in_the_first_record(
    snapshot: dict,
    instant: int,
) -> None:
    run = _run(snapshot, "sleep_assist_pro", instant)
    records = [row[4] for row in run.published if row[3] == "legacy_alarm_records"]
    assert records == [
        [
            {"action_code": 16, "enabled": True, "hour": 7, "minute": 30, "week_mask": 62},
            None,
            None,
            None,
            None,
            None,
        ]
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_p3_independent_recording_queries(snapshot: dict, instant: int) -> None:
    sid = "sleep_assist_pro"
    scenario = snapshot["scenarios"][sid]
    wire_store.require_full(scenario, snapshot)
    run = _run(snapshot, sid, instant)
    writes = [op for op in run.operations if op.kind is True]
    (off,) = (op for op in writes if op.command == "sleep:off_with_first_configuration")
    assert (off.characteristic, off.payload) == (_UART_TX, b"600473653D0086")
    (configuration,) = (row for row in run.device if row[4].startswith("8d"))
    assert configuration[0] == off.at_ms + 57
    assert configuration[3:5] == [_UART_RX, "8d140200474433221188776655bbaa9988ffeeddcc00"]
    assert [(op.at_ms - off.at_ms, op.characteristic, op.payload) for op in writes if op.command == "background"] == [
        (57, _UART_TX, b"610473653D3F46"),
        (10107, _UART_TX, b"610473653D3F46"),
    ]
    assert [
        (at - off.at_ms, value) for at, _, kind, key, value in run.published
        if at > off.at_ms and kind == "state" and key == "recording_mode"
    ][:2] == [(64, "off"), (10114, "off")]
    equal_gain = "sleep:keep_matching_zero_gain"
    assert scenario["commands"][equal_gain]["status"] == "no_writes"
    assert not any(op.command == equal_gain for op in run.operations)


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_p3_sleep_settings_full_wire(snapshot: dict, instant: int) -> None:
    sid = "sleep_assist_pro:p3:recording"
    wire_store.require_full(snapshot["scenarios"][sid], snapshot)
    run = _run(snapshot, sid, instant)

    def sent(command):
        ops = [op for op in run.operations if op.command == command and isinstance(op.kind, bool)]
        assert ops and all(op.characteristic == _UART_TX and op.kind is True for op in ops)
        return [op.payload for op in ops]

    assert sent("button:sleep_assist_pro_refresh_recording") == [b"610473653D3F46"]
    head_up = bytes.fromhex("aa03000a00040101000000f9f355")
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    assert sent("sleep:stop_before_recording_write") == [head_up, head_up, neutral]
    assert sent("sleep:enable_recording") == [b"600473653D0185", b"610473653D3F46"]
    assert sent("sleep:disable_recording") == [b"600473653D0086", b"610473653D3F46"]
    assert sent("sleep:apply_gain") == [b"75041B001B0050"]
    assert sent("sleep:apply_bed_leave") == [b"741311223344556677888899AABBCCDDEEFFF8"]
    assert b"".join(sent("sync_clock")) == (b"7308141A01020503043017", b"7308141A071004021427FE")[instant]
    for lease in ("lease:stop", "lease:expire"):
        frames = sent(lease)
        assert len(frames) > 1
        assert frames[:-1] == [head_up] * (len(frames) - 1)
        assert frames[-1] == neutral
    assert {
        bytes.fromhex(packet) for _, _, kind, uuid, packet, *_ in run.device
        if kind == "notify" and uuid == _UART_RX and packet.startswith("90")
    } == {
        bytes.fromhex("900561653d0200"), bytes.fromhex("900561653d0100"),
        bytes.fromhex("900561653d0000"),
    }
    assert [value for _, _, kind, key, value in run.published if kind == "state" and key == "recording_mode"] == [
        None, "left_only", "left_only", "all", "off",
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_picker_wire_timing_and_lighting(snapshot: dict, instant: int) -> None:
    def timeline(route, key):
        sid = f"sleep_assist_pro:picker:{route}:{key}"
        wire_store.require_full(snapshot["scenarios"][sid], snapshot)
        return _run(snapshot, sid, instant)

    def frames(run, command):
        return [op for op in run.operations if op.command == command and isinstance(op.kind, bool)]

    def relative(run, command):
        sent = frames(run, command)
        return [(op.at_ms - sent[0].at_ms, op.payload) for op in sent]

    p1_old = timeline("p1", "1.1.3:39")
    p1_new = timeline("p1", "1.2.0:90")
    p2_old = timeline("p2", "1.1.3:66")
    p2_new = timeline("p2", "1.2.0:75")
    for old, current, neutral in (
        (p1_old, p1_new, bytes.fromhex("e6fe16000000000005")), (p2_old, p2_new, b"\x00\xb0"),
    ):
        assert relative(old, "preset_flat") == relative(current, "preset_flat")[:1]
        assert relative(current, "preset_flat")[1:] == [(800, neutral)]
        assert relative(old, "lease:expire")[1][0] == 200
        assert relative(current, "lease:expire")[1][0] == 250
        assert relative(old, "catalog:set_rgb") == [(0, bytes.fromhex("090a0002000001f3ddc700"))]

    p3_old = timeline("p3", "1.1.3:18")
    p3_new = timeline("p3", "1.2.0:1")
    p3_neutral = bytes.fromhex("aa03000a00040100000000faf355")
    assert not frames(p3_old, "button:sleep_assist_pro_sleep_routine")
    assert relative(p3_old, "preset_zero_g") == [
        (0, bytes.fromhex("aa03000a00040100100000eaf355")), (900, p3_neutral), (1100, p3_neutral),
    ]
    assert relative(p3_new, "catalog:set_dimmer") == [
        (0, bytes.fromhex("aa0100090021000002000dc555")), (207, p3_neutral),
    ]
    assert relative(p3_new, "catalog:p3_model_motion") == [
        (0, bytes.fromhex("aa050109004600320807323755")), (907, b"600473653D0185"),
    ]
    assert relative(p1_old, "catalog:apply_model_motion") == [
        (0, bytes.fromhex("aa0501090028003c08073c4155")), (907, b"600473653D0185"),
    ]

    def envelopes(run, command):
        start = None
        packet = bytearray()
        result = []
        for offset, data in relative(run, command):
            if start is None:
                start = offset
            packet.extend(data)
            if packet.endswith(b"}"):
                result.append((start, json.loads(packet)))
                packet.clear()
                start = None
        assert not packet
        return result

    p4_old = timeline("p4", "1.1.3:25")
    p4_new = timeline("p4", "1.2.0:25")
    bed_in = "button:sleep_assist_pro_bed_in"
    assert envelopes(p4_old, bed_in) == envelopes(p4_new, bed_in)[:2]
    assert [(offset, envelope["cmd"]["key"]) for offset, envelope in envelopes(p4_old, bed_in)] == [
        (0, "40000000"), (900, "00000000"),
    ]
    offset, query = envelopes(p4_new, bed_in)[-1]
    assert (offset, query["type"], query["cmd"]) == (2100, 12, "AA00030002XXXX")

    p5_old = timeline("p5", "1.1.3:80")
    p5_new = timeline("p5", "1.2.0:80")
    old_lease = envelopes(p5_old, "lease:expire")
    new_lease = envelopes(p5_new, "lease:expire")
    assert old_lease[1][0] == 200 and new_lease[1][0] == 500
    assert {envelope["cmd"] for _, envelope in old_lease} == {"AA010805010100000000F84D"}
    assert new_lease[-1][1]["cmd"] == "AA050300040000"
    assert len(envelopes(p5_old, "preset_flat")) == 1
    offset, query = envelopes(p5_new, "preset_flat")[-1]
    assert (offset, query["cmd"]) == (1200, "AA00030002XXXX")

    manual = "sleep_assist_pro:p5:dawnhouse_tags"
    wire_store.require_full(snapshot["scenarios"][manual], snapshot)
    dawn = _run(snapshot, manual, instant)
    for action, key in (
        ("lights_toggle", "AA010805010000020000F74D"),
        ("button:sleep_assist_pro_massage_all", "AA010805010001000000F84D"),
        ("button:sleep_assist_pro_bed_in", "AA010805010000004000B94D"),
        ("button:sleep_assist_pro_bed_out", "AA010805010000008000794D"),
    ):
        packets = envelopes(dawn, action)
        assert [(offset, envelope["cmd"]) for offset, envelope in packets] == [
            (0, key), (900, "AA00030002XXXX"), (2100, "AA00030002XXXX"),
        ]
        assert all(envelope["id"] == "KSSLBED_TEST" and envelope["type"] == 12 for _, envelope in packets)
        assert all(op.characteristic == "0000ff04-0000-1000-8000-00805f9b34fb" for op in frames(dawn, action))
    assert not frames(dawn, "button:sleep_assist_pro_bed_up")
    assert not frames(dawn, "button:sleep_assist_pro_bed_down")


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_p3_firmware_loss_leaves_only_original_link_cleanup(
    snapshot: dict, instant: int,
) -> None:
    sid = "sleep_assist_pro:p3:preset_firmware"
    wire_store.require_full(snapshot["scenarios"][sid], snapshot)
    run = _run(snapshot, sid, instant)
    key = bytes.fromhex("aa03000a000401008000007af355")
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    for command, releases in (
        ("button:sleep_assist_pro_anti_snore", [(800, neutral)]),
        ("hold_anti_snore", [(1000, neutral), (1500, neutral)]),
    ):
        writes = [op for op in run.operations if op.command == command and isinstance(op.kind, bool)]
        assert all(op.characteristic == _UART_TX and op.kind is True for op in writes)
        assert [(op.at_ms - writes[0].at_ms, op.payload) for op in writes] == [(0, key), *releases]


def test_model_refuses_wrong_att_role_and_single_byte_checksum_mutation() -> None:
    layout = {"services": {_BASE_SERVICE: [_FFE9], "0000ffe0-0000-1000-8000-00805f9b34fb": [_FFE4]}}
    recipe = build(Route("keeson", "restonic_a", "renamed case", layout, {}))
    assert recipe is not None
    bed = recipe.bed
    valid = bytes.fromhex("e5fe160100000005")

    def silent(_uuid: str, _frame: bytes) -> None:
        raise AssertionError("Restonic BT has no write acknowledgment")

    assert bed.respond("write", _FFE9, valid, 0, silent) == b""
    with pytest.raises(ValueError, match="unexpected restonic_a write"):
        bed.respond("write", _FFE4, valid, 0, silent)
    with pytest.raises(ValueError, match="invalid e5le key"):
        bed.respond("write", _FFE9, valid[:-1] + b"\x04", 0, silent)


def test_replay_detects_an_older_valid_alarm_report(snapshot: dict) -> None:
    sid = "yamada"
    case = deepcopy(snapshot["scenarios"][sid])
    sample = {**snapshot, "scenarios": {sid: case}}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(sample)) == {}
        updated = next(row for row in case["info"]["device"] if row[4] == "ed8003071ebe0d082dff0f")
        updated[4] = "ed800300000000082dff0f"
        assert sid in runner.run(wire_snapshot.replay(sample))


@pytest.mark.parametrize(
    "mode,expected", [(b"\x04\x02\x00\x00\x00\x01", True), (b"\x04\x02\x00\x00\x00\x01\x00", False)]
)
def test_axis_and_jingzao_have_distinct_key_lengths(mode: bytes, expected: bool) -> None:
    layout = {"services": {_UART_SERVICE: [_UART_TX, _UART_RX]}}
    axis = build(Route("axis", None, "renamed case", layout, {"product_type": "mancini"}))
    jingzao = build(Route("jd_jingzao", None, "renamed case", layout, {"product_type": "104"}))
    assert axis is not None and jingzao is not None
    accepts, rejects = (axis.bed, jingzao.bed) if expected else (jingzao.bed, axis.bed)
    assert accepts.respond("write", _UART_TX, mode, 0, lambda *_: None) == b""
    with pytest.raises(ValueError, match="invalid .* key"):
        rejects.respond("write", _UART_TX, mode, 0, lambda *_: None)


@pytest.mark.parametrize(
    ("variant", "foreign"),
    [
        ("p1", ("07047e000205030405", "0705be01071e000100", "0706be01071e000100", "00c0", "00d0")),
        ("p2", ("e780017e00020304050b", "ed8003071ebe0d082dff0f000000005c", "e180039b")),
    ],
)
def test_yamada_rejects_other_dialects_clock_alarms_and_queries(
    variant: str,
    foreign: tuple[str, ...],
) -> None:
    layout = {"services": {_BASE_SERVICE: [_FFE9, _FFE4]}}
    recipe = build(Route("yamada", variant, "cross-dialect", layout, {}))
    assert recipe is not None

    def silent(_uuid: str, _payload: bytes) -> None:
        pytest.fail("wrong-route alarm reply")

    for frame in foreign:
        with pytest.raises(ValueError, match=f"unexpected Yamada {variant} request"):
            recipe.bed.respond("write", _FFE9, bytes.fromhex(frame), 0, silent)


@pytest.mark.parametrize(
    ("sid", "release", "offsets"),
    [
        ("smartrest", "e5fe160000000006", [0]),
        ("yamada", "e6fe16000000000005", [100, 400]),
        ("yamada:p2", "05020000000000", [100, 400]),
    ],
)
def test_stop_uses_completed_gesture_cleanup(
    snapshot: dict,
    sid: str,
    release: str,
    offsets: list[int],
) -> None:
    for instant in (0, 1):
        trace = _run(snapshot, sid, instant)
        row = snapshot["scenarios"][sid]["commands"]["lease:stop"]
        writes = [op for op in trace.operations if op.command == "lease:stop" and op.payload]
        end = row["at_ms"] + row["ended_ms"]
        assert [(op.at_ms - end, op.payload.hex()) for op in writes if op.at_ms >= end] == [
            (offset, release) for offset in offsets
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_coway_holds_saves_and_alarm_exchange(snapshot: dict, instant: int) -> None:
    from tests.okin_coway_vectors import DISABLE, END_REPORT, REMOTE

    wire_store.require_full(snapshot["scenarios"]["okin_coway"], snapshot)
    timeline = _run(snapshot, "okin_coway", instant)
    writes = [op for op in timeline.operations if op.characteristic == _FFE9]
    assert all(op.kind is False for op in writes)
    for gesture in ("lease:expire", "lease:stop"):
        frames = [op.payload.hex() for op in writes if op.command == gesture]
        assert frames[-2:] == [REMOTE["stop"]] * 2
        assert set(frames[:-2]) == {REMOTE["back_up"]}
    for preset in ("zero_g", "tv", "memory_1", "memory_2"):
        save = [op for op in writes if op.command == f"button:program_{preset}"]
        assert [op.payload.hex() for op in save] == [REMOTE[preset]] * 70
        assert [op.at_ms - save[0].at_ms for op in save] == list(range(0, 7000, 100))
    # The simulated link takes 7 ms to finish each write.
    clock, first, second = [op for op in writes if op.command == "alarm:weekly"]
    assert first.at_ms - clock.at_ms == 127 and second.at_ms - first.at_ms == 7
    assert first.payload == second.payload == bytes.fromhex("ed8003071ebe0f00000000000000009d")
    assert [op.payload.hex() for op in writes if op.command == "alarm:disable"] == [DISABLE] * 2
    assert [op.at_ms for op in writes if op.payload.hex() == END_REPORT] == [
        row[0] for row in timeline.device if row[3] == _FFE4
    ]
    assert [row[4] for row in timeline.published if row[3] == "okin_coway_alarm_time"] == ["06:30", "07:30"]
