"""Richmat 4.2.0, corrected Garvee CNRN 1.0.2 and the retained HJ transcript."""

from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_beds, wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.richmat_app import RichmatApp, build
from scripts.wire_contract import Timeline
from tests.richmat_key_tables import all_off

_P1 = "garvee:p1"
_P2 = "garvee:p2"
_SIX = "richmat_app"
_SEVEN = "richmat_app:7IRM:v1"
_HJ = "richmat_app_sleep"
_AGAIN = "reconnect:fault:link_loss"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_W4_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_W4_RX = "0000fff1-0000-1000-8000-00805f9b34fb"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_QUERIES = [
    "6e08010178",
    "6e0a000179",
    "6e1a000088",
    "5e1a000179",
    "6e01000170",
    "6e2100008f",
    "6e22000090",
    "6e9ac000c8",
    "6e9a000008",
]
_VERSION = [
    "6e9a100018",
    "6e9a300139",
    "6e9a30023a",
    "6e9a30033b",
    "6e9a30043c",
    "6e9aa000a8",
    "6e9ab000b8",
]


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="richmat_app")
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == (["clock", "alarm"] if sid in (_P1, _P2) else ["clock"])
    return case["commands"], wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)


def _writes(stream: Timeline, commands: dict, name: str) -> list[tuple[int, str]]:
    start = commands[name]["at_ms"]
    return [
        (op.at_ms - start, op.payload.hex())
        for op in stream.operations
        if op.command == name and op.payload
    ]


def _frames(stream: Timeline, name: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == name and op.payload]


def _feedback(stream: Timeline, index: int, name: str, tx: str, reply: str) -> dict:
    at, trigger, kind, _, data, link = stream.device[index - 1]
    write = stream.operations[trigger - 1]
    assert (write.command, write.payload.hex(), kind, data, link) == (
        name,
        tx,
        "notify",
        reply,
        int(name in {_AGAIN, "background"}),
    )
    assert at == write.at_ms + 7
    return {
        k: v for t, n, channel, k, v in stream.published if (t, n, channel) == (at, index, "state")
    }


def test_receiver_enforces_the_selected_product_side_and_clock_pair() -> None:
    case, layout = wire_inputs.case(_SEVEN)
    route = Route(
        case.bed_type,
        case.protocol_variant,
        "other-name",
        layout,
        case.entry_data,
        case.receiver_options,
    )
    assert build(replace(route, variant="garvee_cnrn")) is None
    assert build(replace(route, receiver_options={})) is None
    assert build(replace(route, layout={**layout, "properties": {}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, RichmatApp)
    bed, notify = recipe.bed, Mock()
    now = 0

    def write(frame: str) -> None:
        nonlocal now
        bed.respond("write", _W4_TX, bytes.fromhex(frame), now, notify)
        now += 100

    with pytest.raises(ValueError, match="GATT"):
        write("6e02010071")
    bed.respond("subscribe", _W4_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="query"):
        write("6e08010178")
    for frame in ["6e02010071", *_QUERIES, *_VERSION]:
        write(frame)
    with pytest.raises(ValueError, match="checksum"):
        write("6e010140af")
    write("6e010140b0")
    with pytest.raises(ValueError, match="wrong side"):
        write("6e01006edd")
    with pytest.raises(ValueError, match="without STOP"):
        write("6e01013faf")
    with pytest.raises(ValueError, match="before movement STOP"):
        write("6e88301e44")
    write("6e01016ede")
    with pytest.raises(ValueError, match="target"):
        write("6e883c4476")  # Valid builder example, but 7IRM has no lumbar slider.
    with pytest.raises(ValueError, match="menu"):
        write("6e010059c8")  # CNRN's Lounge is absent.
    write("6e200c080201695735a5003f")
    with pytest.raises(ValueError, match="Incomplete"):
        bed.respond("before", "-", b"", now, notify)
    with pytest.raises(ValueError, match="calendar"):
        write("6e01006edd")
    with pytest.raises(ValueError, match="disagree"):
        write("6e200d08030138071002133843")
    write("6e200d080301380102030405ee")
    assert bed.calendar and bed.calendar.isoformat() == "2026-01-02T03:04:05"
    assert not bed.intended(
        "preset_flat",
        "ValueError",
        "Motor or preset is unavailable for this product",
        declared=False,
    )


def test_rejected_probes_are_limited_to_their_menu_and_session() -> None:
    case, layout = wire_inputs.case(_SIX)
    recipe = build(Route(case.bed_type, case.protocol_variant, _SIX, layout, {}))
    assert recipe
    classify = recipe.bed.intended
    reason = "Motor or preset is unavailable for this product"
    assert classify("preset_flat", "ValueError", reason, declared=False)
    assert not classify("preset_flat", "ValueError", reason, declared=True)
    assert not classify("preset_flat", "ValueError", "missing key", declared=False)
    assert not classify("preset_flat", "TypeError", reason, declared=False)
    assert not classify("head_up", "ValueError", reason, declared=False)

    case, layout = wire_inputs.case(_P2)
    recipe = build(
        Route(case.bed_type, case.protocol_variant, _P2, layout, {}, case.receiver_options)
    )
    assert recipe
    assert not recipe.bed.intended("v1:head", "ValueError", reason, declared=True)
    assert not recipe.bed.intended(
        "fault:link_loss", "ConnectionError", "Richmat app BLE session changed", declared=True
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "tx", "rx", "response", "move", "end", "ticks"),
    [
        (_P1, _N1_TX, _N1_RX, False, "24", "6e", 19),
        (_P2, _W1_TX, _W1_RX, True, "6e01002493", "6e01006edd", 19),
        (_SIX, _W1_TX, _W1_RX, False, "6e01002998", "6e01006edd", 19),
        (_SEVEN, _W4_TX, _W4_RX, True, "6e010140b0", "6e01016ede", 20),
    ],
)
def test_subscribe_release_and_renewal(
    sid: str, tx: str, rx: str, response: bool, move: str, end: str, ticks: int, instant: int
) -> None:
    commands, stream = _capture(sid, instant)
    subscriptions = []
    for op in stream.operations:
        if op.kind in ("notify", "unnotify"):
            assert op.characteristic == rx
            subscriptions.append((op.command, op.kind))
        else:
            assert op.characteristic == tx and op.kind is response
    starts = [("connect", "notify")]
    if sid == _P2:
        starts.append((_AGAIN, "notify"))
    assert subscriptions == [*starts, ("session:unsubscribe", "unnotify")]
    assert all(row[3] == rx for row in stream.device if row[2] == "notify")
    for key, deadline, count, stops in (
        ("lease:expire", 2000, ticks, 1),
        ("lease:stop", 1375, 13, 2),
    ):
        row = commands[key]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        writes = _writes(stream, commands, key)
        assert writes[: count + 1] == [
            (100 * i, move if i <= count else end) for i in range(1, count + 2)
        ]
        # An explicit STOP follows. 7IRM's version 1 has no all-off key, and a position still
        # runs on the left side.
        pressed = ["6e01002493"] * 2 + ["6e01006edd"] if sid == _SEVEN else [all_off(end)]
        assert [frame for _, frame in writes[count + 1 :]] == [*pressed, end] * (stops - 1)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_P1, _P2])
def test_garvee_baseline_buttons_and_alarm_observations(sid: str, instant: int) -> None:
    commands, stream = _capture(sid, instant)
    # Dynamic Garvee zone, calendar and alarm writes remain outside the
    # correction's vector set. These are observations of HA at both instants.
    clock = (
        ["6e200c080201695735a5003f", "6e200d080301380102030405ee"],
        ["6e200c0802016a57eef00549", "6e200d08030138071002133843"],
    )[instant]
    queries = ["01", "01", "00", "01", "01", "00", "00", "00", "00"] if sid == _P1 else _QUERIES
    start = ["00" if sid == _P1 else "6e02010071", *clock, *queries]
    assert _writes(stream, commands, "connect") == [
        (i * 100, frame) for i, frame in enumerate(start)
    ]
    sync = (
        ["6e200c080201695735b5004f", "6e200d080301380102030415fe"],
        ["6e200c0802016a57ef00055a", "6e200d08030138071002140c18"],
    )[instant]
    assert _writes(stream, commands, "sync_clock") == [(93, sync[0]), (193, sync[1])]
    assert _frames(stream, "gesture:early") == []
    up, stop = ("24", "6e") if sid == _P1 else ("6e01002493", "6e01006edd")
    assert _writes(stream, commands, "gesture:first_tick") == [(100, up), (200, stop)]
    # Corrected CNRN table, including the separate save icons and the two memories.
    for key, operand in {
        "cb14d1": "6e010031a0",
        "cb1451": "6e01003cab",
        "cb3b51": "6e01004cbb",
        "cb3ad1": "6e01004ebd",
        "cb3751": "6e010048b7",
        "cb37d1": "6e01005ecd",
        "cafa51": "6e010045b4",
        "save_cafa51": "6e010066d5",
        "cafb51": "6e010046b5",
        "save_cafb51": "6e010069d8",
        "caf9d1": "6e010058c7",
        "save_caf9d1": "6e010064d3",
        "cafad1": "6e010059c8",
        "save_cafad1": "6e010065d4",
        "caf951": "6e01002e9d",
        "save_caf951": "6e01002b9a",
        "caf8d1": "6e01002f9e",
        "save_caf8d1": "6e01002c9b",
    }.items():
        assert _frames(stream, f"button:richmat_app_{key}") == [
            operand[6:8] if sid == _P1 else operand
        ]
    for minutes, frame in ((10, "6e01005fce"), (20, "6e010063d2"), (30, "6e010061d0")):
        assert _frames(stream, f"massage_timer_{minutes}") == [frame[6:8] if sid == _P1 else frame]

    for index, query, frame, event in (
        (1, 0, "6e09010078", "clock_available"),
        (2, 1, "6e0e00037f", "light_available"),
        (3, 2, "6e1a000189", "aroma_available"),
        (4, 7, "6e90c101c0", "detection_available"),
    ):
        state = _feedback(stream, index, "connect", queries[query], frame)
        assert event in state["richmat_app_events"]
        assert "alarm" in state["richmat_app_capabilities"]
        assert stream.device[index - 1][1] == 5 + query
    for index, name, write, reply, event in (
        (5, "set_alarm:True", "6e200d0501010200072d4683a1", "6e07010177", "alarm_saved"),
        (6, "set_alarm:False", "6e200805020102a0", "6e07010278", "alarm_cancelled"),
    ):
        assert _writes(stream, commands, name) == [(93, write)]
        state = _feedback(stream, index, name, write, reply)
        assert state["richmat_app_status"] == event


def test_reconnect_queries_during_next_command_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    create = wire_beds.create

    def defer_wait(*args, **kwargs) -> wire_beds.Recipe:
        recipe = create(*args, **kwargs)
        assert recipe is not None
        # Let the seven version probes run between reconnect and the alarm request.
        (wait,) = recipe.startup
        recipe.extra["v1:alarm"]["before"] = wait
        return replace(recipe, startup=())

    monkeypatch.setattr(wire_beds, "create", defer_wait)
    with asyncio.Runner(debug=False) as runner:
        capture = runner.run(wire_snapshot.capture_all([_P2], family="richmat_app"))
        snapshot = json.loads(wire_store.render(capture))
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
    case = snapshot["scenarios"][_P2]
    for instant in (0, 1):
        stream = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
        assert _frames(stream, "background") == _VERSION
        state = _feedback(stream, 13, "background", "6e9a30023a", "6e90362a16")
        assert state["richmat_app_motor_1"] == 42


@pytest.mark.parametrize("instant", [0, 1])
def test_garvee_version_change_and_disconnected_alarm_gate(instant: int) -> None:
    commands, stream = _capture(_P2, instant)
    # With the startup wait, these movements hit the boundary on different ticks.
    for key, motion, count, stops in (
        ("back_up", "6e01002493", 10, 1),
        ("feet_up", "6e01002695", 10, 1),
        ("cover:richmat_app_head_close", "6e01002594", 10, 1),
        ("hold_richmat_app_cb17d1", "6e01002695", 10, 1),
        ("stop:richmat_app_head_open", "6e01002493", 3, 2),
    ):
        end = "6e01006edd"
        writes = _writes(stream, commands, key)
        assert writes[: count + 1] == [
            (100 * i, motion if i <= count else end) for i in range(1, count + 2)
        ]
        assert [frame for _, frame in writes[count + 1 :]] == [all_off(end), end] * (stops - 1)
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "ConnectionError"
    assert _writes(stream, commands, "fault:link_loss") == [(100, "6e01002493")]
    assert stream.device[6] == [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert commands[_AGAIN]["at_ms"] == fault["at_ms"] + 200
    assert commands[_AGAIN]["handles"] == [[258, _W1_TX], [259, _W1_RX]]
    clock = (
        ["6e200c080201695735c60060", "6e200d0803013801020304260f"],
        ["6e200c0802016a57ef11056b", "6e200d08030138071002141d29"],
    )[instant]
    probes = ["6e02010071", *clock, *_QUERIES, *_VERSION]
    assert _writes(stream, commands, _AGAIN) == [(100 * i, frame) for i, frame in enumerate(probes)]
    for index, query, frame, data in (
        (11, "6e9a000008", "6e900001b7", {"version": 1}),
        (12, "6e9a100018", "6e901200c8", {"bed_mode": 2}),
        (13, "6e9a30023a", "6e90362a16", {"no": 1, "status": 2, "angle": 42}),
        (14, "6e9aa000a8", "6e90a29cf4", {"mode": 1, "massage1": 2, "massage2": 3, "massage3": 4}),
    ):
        state = _feedback(stream, index, _AGAIN, query, frame)
        assert state["richmat_app_events"]["common"] == data
        assert state["richmat_app_capabilities"] == ["detection"]
    assert state["richmat_app_motor_1"] == 42
    assert [state[f"richmat_app_massage_{i}"] for i in range(2)] == [2, 3]
    assert commands["v1:head"]["at_ms"] - commands["v1:alarm"]["at_ms"] == 1000
    for name in ("v1:head", "v1:alarm"):
        assert commands[name]["intended"] and not commands[name]["writes"]
    assert _frames(stream, "v1:flat") == ["6e010031a0"]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_SIX, _SEVEN])
def test_richmat_products_choose_their_own_controls(sid: str, instant: int) -> None:
    commands, stream = _capture(sid, instant)
    probes = ["6e02010071", *_QUERIES]
    if sid == _SEVEN:
        probes.extend(_VERSION)
    assert _writes(stream, commands, "connect") == [
        (100 * i, frame) for i, frame in enumerate(probes)
    ]
    # Both devices acknowledge the clock probe. Neither product lists alarm actions.
    state = _feedback(stream, 1, "connect", "6e08010178", "6e09010078")
    assert state["richmat_app_events"] == {"clock_available": {}}
    assert state["richmat_app_capabilities"] == []
    if sid == _SIX:
        clock = (
            ["6e200c080201695735c0005a", "6e200d08030138010203042009"],
            ["6e200c0802016a57ef0b0565", "6e200d08030138071002141723"],
        )[instant]
        failures = {"preset_flat", "memory_recall_1", "memory_program_1"}
        assert {key for key, row in commands.items() if row.get("intended")} == failures
        assert all(
            commands[key]["error"] == "ValueError" and not commands[key]["writes"]
            for key in failures
        )
        assert _frames(stream, "cover:richmat_app_headAndFoot_open") == ["6e01002998"] * 10 + [
            "6e01006edd"
        ]
        assert _frames(stream, "cover:richmat_app_headAndFoot_close") == ["6e01002a99"] * 10 + [
            "6e01006edd"
        ]
    else:
        clock = (
            ["6e200c080201695735c90063", "6e200d08030138010203042912"],
            ["6e200c0802016a57ef14056e", "6e200d0803013807100214202c"],
        )[instant]
        assert _frames(stream, "preset_flat") == ["6e010031a0"]
        assert _frames(stream, "memory_recall_1") == ["6e01002e9d"]
        assert _frames(stream, "memory_program_1") == ["6e01002b9a"]
        assert commands["lease:setup"]["call"]["value"] == "right"
        assert _frames(stream, "both:save") == ["6e0102f566"]
        assert [
            commands["both:save"]["at_ms"],
            22,
            "state",
            "richmat_app_side",
            "both",
        ] in stream.published
    assert _writes(stream, commands, "sync_clock") == [(93, clock[0]), (193, clock[1])]

    # 4.2.0's runtime lists select specific descriptors even where opcodes coincide.
    fixture = Path(__file__).parent / "fixtures/richmat_app/wire.json.gz"
    literals = {
        v["id"]: v["expected_bytes"].replace(" ", "")
        for v in json.loads(gzip.decompress(fixture.read_bytes()))
    }
    motors = ["cb18d1", "cb1851", "cb17d1", "cb1751"]
    motors += ["cb1d51", "cb1f51"] if sid == _SIX else ["cb16d1", "cb1651", "cb15d1", "cb1551"]
    for detail in motors:
        frames = _frames(stream, "hold_richmat_app_" + detail)
        expected = literals[f"RMDeviceFunctionItemDetialsType@{detail}/False/0/short"]
        assert len(frames) in (10, 11)
        assert frames == [expected] * (len(frames) - 1) + ["6e01006edd"]
    if sid == _SEVEN:
        for detail in (
            "cafb51",
            "cafa51",
            "caf9d1",
            "caf951",
            "caf8d1",
            "caf851",
            "cb0051",
            "cb0851",
        ):
            for prefix, op in (("", "short"), ("save_", "long")):
                assert _frames(stream, f"button:richmat_app_{prefix}{detail}") == [
                    literals[f"RMDeviceFunctionItemDetialsType@{detail}/False/0/{op}"]
                ]


@pytest.mark.parametrize("instant", [0, 1])
def test_7irm_version_one_target_and_paired_intensities(instant: int) -> None:
    commands, stream = _capture(_SEVEN, instant)
    state = _feedback(stream, 3, "connect", "6e9a000008", "6e90000100")
    assert state["richmat_app_events"]["common"] == {"version": 1}
    state = _feedback(stream, 8, "connect", "6e9a30043c", "6e903d4400")
    assert state["richmat_app_events"]["common"] == {"no": 3, "status": 1, "angle": 68}
    assert state["richmat_app_motor_3"] == 68
    assert not any(key.startswith("number:richmat_app_motor_3") for key in commands)
    state = _feedback(stream, 9, "connect", "6e9aa000a8", "6e90a29c00")
    # 4.2.0 decodes the zones in the opposite order from Garvee.
    assert state["richmat_app_events"]["common"] == {
        "mode": 1,
        "massage1": 4,
        "massage2": 3,
        "massage3": 2,
    }
    assert [state[f"richmat_app_massage_{i}"] for i in range(2)] == [4, 3]
    for index, (number, value, write, reply) in enumerate(
        (
            (0, 0, "6e88300026", "6e90300000"),
            (0, 70, "6e8830466c", "6e90304600"),
            (1, 0, "6e8834002a", "6e90340000"),
            (1, 45, "6e88342d57", "6e90342d00"),
            (2, 0, "6e8838002e", "6e90380000"),
            (2, 25, "6e88381947", "6e90381900"),
        ),
        10,
    ):
        key = f"richmat_app_motor_{number}"
        name = f"number:{key}={value}"
        assert _writes(stream, commands, name) == [(93, write)]
        assert _feedback(stream, index, name, write, reply)[key] == value
    assert (
        _feedback(stream, 20, "target:back", "6e88301e44", "6e90301e00")["richmat_app_motor_0"]
        == 30
    )
    for key, payload in (
        ("0=0", "6e88a018ae"),
        ("0=7", "6e88a01fb5"),
        ("1=0", "6e88a0079d"),
        ("1=7", "6e88a03fd5"),
    ):
        assert _frames(stream, "number:richmat_app_massage_" + key) == [payload]
    assert _writes(stream, commands, "massage:pair") == [(93, "6e88a01fb5"), (193, "6e88a019af")]
    state = _feedback(stream, 22, "massage:pair", "6e88a019af", "6e90a29900")
    assert [state[f"richmat_app_massage_{i}"] for i in range(2)] == [1, 3]


@pytest.mark.parametrize("instant", [0, 1])
def test_existing_hj_clock_and_partition_only(instant: int) -> None:
    commands, stream = _capture(_HJ, instant)
    assert set(commands) == {"connect", "stop_all", "sync_clock"}
    assert not stream.device and not stream.published
    subscribe, *writes = stream.operations
    assert (
        subscribe.kind == "notify"
        and subscribe.characteristic == "00000003-3c17-d293-8e48-14fe2e4da212"
    )
    assert [(op.command, op.at_ms) for op in writes] == [
        ("connect", 0),
        ("connect", 107),
        ("sync_clock", 214),
    ]
    epoch, offset = ((1767323045, 0), (1784147696, 5))[instant]
    for n, op in enumerate(writes, 1):
        assert op.characteristic == "00000002-3c17-d293-8e48-14fe2e4da212" and op.kind is True
        header = "0002010027000011034355442000" if n == 2 else f"00{n:02x}01003e000011034355443700"
        body = (
            '{"id":2,"cmd":"s_part","val":12}'
            if n == 2
            else f'{{"id":{n},"cmd":"s_time","val":{{"ts":{epoch},"utc":{offset}}}}}'
        )
        assert op.payload == bytes.fromhex(header) + body.encode()


def test_dock_86_lock_follows_the_bed_and_the_up_only_motor_never_sends_key_zero() -> None:
    commands, stream = _capture("richmat_app:A5RN", 0)
    for name in ("button:richmat_app_caf751", "lock:again"):
        assert _frames(stream, name) == ["6e010084f3"]
    assert [row[4] for row in stream.device if row[4].startswith("6e23")][-2:] == [
        "6e23018416", "6e23008415",
    ]
    commands, stream = _capture("richmat_app:AERM", 0)
    move = "cover:richmat_app_headAndFoot_"
    assert _frames(stream, move + "open") == ["6e01002998"] * 10 + ["6e01006edd"]
    assert commands[move + "close"]["intended"] == "AERM's combined motor has no Down button"
    assert not _frames(stream, move + "close")
    assert "6e0100006f" not in {op.payload.hex() for op in stream.operations if op.payload}


def test_replay_catches_changed_alarm_and_target_feedback() -> None:
    snapshot = wire_store.load(family="richmat_app")
    cases = snapshot["scenarios"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        cases[_P1]["info"]["device"][4][4] = "6e07010278"
        cases[_SEVEN]["info"]["device"][19][4] = "6e90300a00"
        failures = runner.run(wire_snapshot.replay(snapshot, require_full=True))
    assert set(failures) == {_P1, _SEVEN}
    assert all("published" in reason for reason in failures.values())
