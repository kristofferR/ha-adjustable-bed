"""Q-Plus P1, MX and alarm vectors against the recorded exchanges."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.qplus_app import QPlus, build

_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
# V01-V03 and the corresponding press or release on the same selector.
_P1 = {
    "both": ("e5fe160100000005", "e5fe160000000006"),
    "side_a": ("e6fe16010000000103", "e6fe16000000000104"),
    "side_b": ("e6fe16010000000202", "e6fe16000000000203"),
}
_MEMORY = "040200010000"  # V06, confirmed by the scoped MX Memory1 amendment.
_WEEKLY = "ed8003071eff1000000000000000005b"  # Corrected V11/V17.
_TIMER = "a50b0d02580000000000000000200000"
_CONTROLS = {
    "H": {"lumbar_up", "lumbar_massage", "massage_mode_1", "music", "light", "tilt_up"},
    "M1": {"lumbar_massage", "music", "light"},
    "M2": {"tilt_up", "anti_snore"},
    "M3": set(),
    "MX": {"mx_memory1", "light", "tilt_up", "anti_snore"},
}


def test_independent_last_match_and_release_on_the_selected_side() -> None:
    assert build(Route("qplus_app", None, "sample", {"services": {"one": [_FFE_TX]}}, {})) is None
    layout = {"services": {"one": [_FFE_TX, _NUS_RX], "two": [_NUS_TX, _FFE_RX]}}
    recipe = build(Route("qplus_app", "side_a", "sample", layout, {"product_type": "M2"}))
    assert recipe and isinstance(recipe.bed, QPlus)
    bed, notify = recipe.bed, Mock()
    move, release = _P1["side_a"]

    def send(frame: str, at: int) -> None:
        bed.respond("write", _NUS_TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        send(release, 0)
    bed.respond("subscribe", _FFE_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="initial zero"):
        send(move, 0)
    send(release, 0)
    send(move, 10)
    with pytest.raises(ValueError, match="selector"):
        send(_P1["side_b"][1], 110)
    with pytest.raises(ValueError, match="checksum"):
        send("e6fe16000000000100", 120)
    assert bed.held == 1
    send(release, 210)
    assert bed.pulses == [1127, 570] and not bed.held
    notify.assert_called_with(_FFE_RX, bytes.fromhex("00000067043a020000000000000000ff010000"))
    send(release, 800)
    assert bed.pulses == [1127, 570]
    detail = "Choose a control this bed offers and a duration of up to 60 seconds"
    assert bed.intended("reject:lumbar_up", "ValueError", detail, declared=True)
    assert bed.intended("reject:lumbar_up", "ValueError", "unexpected error", declared=True) is None
    assert bed.intended("reject:tilt_up", "ValueError", detail, declared=True) is None


def test_mx_query_does_not_renew_the_opaque_key_or_acknowledge_alarms() -> None:
    bed, notify = QPlus("MX", 0, _NUS_TX, _NUS_RX), Mock()

    def send(frame: str, at: int) -> None:
        bed.respond("write", _NUS_TX, bytes.fromhex(frame), at, notify)

    bed.respond("subscribe", _NUS_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="initialization"):
        send(_MEMORY, 0)
    send("00b0", 0)
    notify.reset_mock()
    send(_WEEKLY, 7)
    with pytest.raises(ValueError, match="invalid alarm record"):
        send("ed8003071e7f100000000000000000db", 14)  # Superseded V11 has a valid checksum.
    send("ed80020102030000000000000000008a", 21)  # V12, already-derived delay fields.
    assert bed.tables == {2: (bytes.fromhex("01020300"),), 3: (bytes.fromhex("071eff10"),)}
    send(_MEMORY, 30)
    send(_MEMORY, 130)
    send("00b0", 245)
    assert bed.held == 0x10000
    with pytest.raises(ValueError, match="zero-mask"):
        send("040200000000", 250)
    send("00b0", 320)
    assert not bed.held
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_layout_gates_subscriptions_leases_and_alarm_dispatch(instant: int) -> None:
    data = wire_store.load(family="qplus_app")
    assert set(data["scenarios"]) == {
        "qplus_app",
        "qplus_app:H",
        "qplus_app:M1",
        "qplus_app:M3",
        "qplus_app:MX",
        "qplus_app:both",
        "qplus_app:side_a",
        "qplus_app:side_b",
    }
    for case in data["scenarios"].values():
        wire_store.require_full(case)
        setup = case["info"]["setup"]
        product = setup["entry_data"]["product_type"]
        mx = product == "MX"
        ffe = product in ("M1", "M3")
        rx, tx = (_FFE_RX, _FFE_TX) if ffe else (_NUS_RX, _NUS_TX)
        side = setup["protocol_variant"] or "both"
        move, release = _P1[side]
        commands = case["commands"]
        controls = set().union(*_CONTROLS.values())
        assert {key for key in controls if f"button:{key}" in commands} == _CONTROLS[product]
        assert not any(key.startswith(("memory_recall_", "memory_program_")) for key in commands)
        assert case["info"]["time_controls"] == ["alarm"]
        assert commands["sync_clock"]["intended"].startswith("E15:")
        for key in ("mx_memory1", "tilt_up", "lumbar_up"):
            if key in _CONTROLS[product]:
                assert commands[f"hold_{key}"]["status"] == "ok"
            else:
                row = commands[f"reject:{key}"]
                assert row["intended"] and row["writes"] == []
        stream = wire_contract.timeline(case, data["chars"], instant)
        writes: dict[str, list[tuple[int, str]]] = {}
        subscriptions = []
        for op in stream.operations:
            if op.kind == "notify":
                assert op.at_ms == commands[op.command]["at_ms"]
                if op.command == "connect":
                    subscriptions.append(op.characteristic)
                continue
            assert op.characteristic == tx and op.kind is (not ffe)
            writes.setdefault(op.command, []).append(
                (op.at_ms - commands[op.command]["at_ms"], op.payload.hex())
            )
        assert subscriptions == ([_FFE_RX] if ffe else [_FFE_RX, _NUS_RX])
        assert writes["connect"] == (
            [(300, "00b0"), (607, "00b0"), (914, "00b0")] if mx else [(0, release)]
        )
        for ending, deadline in (("expire", 2000), ("stop", 1375)):
            label = f"lease:{ending}"
            row = commands[label]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert row["call"]["move"]["args"][0] == ("mx_memory1" if mx else "head_up")
            refresh = [(at, _MEMORY if mx else move) for at in range(0, deadline, 107)]
            assert (row["ended_ms"], row["before_release"]) == (deadline, len(refresh))
            # Explicit Stop follows the held action's own cleanup.
            if mx:
                cleanup = [(deadline + 300 + i * 307, "00b0") for i in range(3)]
                if ending == "stop":
                    cleanup += [(2296, "040200000001"), (2396, "040200000001")]
                    cleanup += [(2703 + i * 307, "00b0") for i in range(3)]
            else:
                cleanup = [(deadline, release)]
                if ending == "stop":
                    cleanup.append((deadline + 7, release))
            assert writes[label] == refresh + cleanup
            if not mx:
                back = [
                    value
                    for _, n, _, key, value in stream.published
                    if key == "back"
                    and stream.operations[stream.device[n - 1][1] - 1].command == label
                ]
                assert len(back) > 2 and back[-1] > back[0]
        if mx:
            assert writes["stop:after_recall"] == [
                (0, "040208000000"),
                (507, "00b0"),
                (814, "00b0"),
                (821, "040200000001"),
                (921, "040200000001"),
                *((1228 + i * 307, "00b0") for i in range(3)),
            ]
        else:
            flat = {
                "both": "e5fe1600000008fe",
                "side_a": "e6fe160000000801fc",
                "side_b": "e6fe160000000802fb",
            }[side]
            assert writes["stop:after_recall"] == [
                (0, flat),
                (7, move),
                (107, move),
                (114, release),
            ]
        # Mode 0 clears weekly, waits 500 ms after ATT, then writes the local-time delay.
        delay = ("ed80020419371000000000000000002c", "ed8002050a041000000000000000006d")[instant]
        assert writes["alarm:weekly"] == [(0, _WEEKLY)]
        assert writes["alarm:one_time"] == [(0, "ed80030000000000000000000000008f"), (507, delay)]
        assert writes["alarm:disable"] == [(0, "ed800200000000000000000000000090")]
        assert writes["stop_wake_routine"] == [(at, "e180049a") for at in (0, 207, 414, 621)]
        if not mx:
            first = 1 if side == "both" else 2
            if first == 2:  # V25: no publication consumes the second-only packet.
                assert [bytes.fromhex(row[4])[16] for row in stream.device[:2]] == [2, 1]
            assert stream.published[:3] == [
                [7, first, "state", "app_timer_status", 0],
                [7, first, "position", "back", 1.0],
                [7, first, "position", "legs", 1.0],
            ]
            assert all(
                row[3] == rx and stream.operations[row[1] - 1].at_ms + 7 == row[0]
                for row in stream.device
            )
            if product == "H":
                assert writes["preset_flat"] == [(0, "e5fe1600000008fe")]  # V04


@pytest.mark.parametrize("instant", [0, 1])
def test_mx_query_feedback_table_capacity_and_new_link(instant: int) -> None:
    data = wire_store.load(family="qplus_app")
    case = data["scenarios"]["qplus_app:MX"]
    stream = wire_contract.timeline(case, data["chars"], instant)
    commands = case["commands"]

    def frames(name: str) -> list[str]:
        return [op.payload.hex() for op in stream.operations if op.command == name]

    assert frames("button:anti_snore") == ["040200008000"] * 10 + ["00b0"] * 3  # V05
    assert frames("button:mx_memory1") == [_MEMORY] * 10 + ["00b0"] * 3
    assert frames("button:zero_g") == ["040200001000", "00b0", "00b0"]
    assert frames("rename:ascii") == ["ef024245442d4100000000000000000000d5"]  # V10
    assert frames("rename:trimmed") == frames("rename:ascii")
    # V26 copies one byte for one Java character under the UTF-8 assumption.
    assert frames("rename:utf8") == ["ef02c300000000000000000000000000004b"]
    assert frames("alarm:three") == ["ed8003071eff1008008100090faa1000"]  # V19
    assert commands["alarm:overflow"]["intended"] and not frames("alarm:overflow")
    assert frames("alarm:reorder_weekly") == ["ed800308008100090faa100a00ff101b"]
    assert frames("alarm:earlier_slot") == [
        ("ed8002053737000a3737100000000095", "ed8002062804000b2804100000000017")[instant]
    ]
    for key, frame in (
        ("massage_head", "040200000800"),
        ("massage_foot", "040200000400"),
        ("massage_timer", "040200000200"),
    ):
        name = f"button:{key}"
        start = commands[name]["at_ms"]
        requests = [(op.at_ms - start, op.payload.hex()) for op in stream.operations if op.command == name]
        assert requests == [(0, frame), *((ms, "00b0") for ms in (500, 600, 800, 900, 1200))]
    start = commands["button:massage_timer"]["at_ms"]
    initial, timer, loss, restored = stream.device
    assert timer[0] == start + 507 and timer[4] == restored[4] == _TIMER
    for event, name, index in (
        (initial, "connect", 1),
        (timer, "button:massage_timer", 1),
        (restored, "reconnect:fault:link_loss", 3),
    ):
        request = stream.operations[event[1] - 1]
        assert (request.command, request.payload.hex()) == (name, "00b0")
        assert event == [request.at_ms + 7, event[1], "notify", _NUS_RX, event[4], index]
    assert stream.published == [
        [307, 1, "state", "app_timer_status", 0],
        [timer[0], 2, "state", "app_timer_status", 10],
        [restored[0], 4, "state", "app_timer_status", 10],
    ]
    fault = commands["fault:link_loss"]
    assert loss == [
        fault["at_ms"] + 3,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert fault["intended"] and frames("fault:link_loss") == [_MEMORY]
    ((ordinal, completed),) = case["info"]["interrupted_writes"]
    assert (
        stream.operations[ordinal - 1].command == "fault:link_loss"
        and completed == fault["at_ms"] + 7
    )
    assert commands["reconnect:fault:link_loss"]["handles"][-2:] == [[260, _NUS_RX], [261, _NUS_TX]]
    assert frames("reconnect:fault:link_loss") == ["", "", "00b0", "00b0", "00b0"]
    assert frames("after_reconnect:hold") == [_MEMORY] * 5 + ["00b0"] * 3


def test_replay_detects_a_timer_crossing_the_v15_boundary() -> None:
    data = wire_store.load(family="qplus_app")
    sid = "qplus_app:MX"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(data, [sid], require_full=True)) == {}
        event = data["scenarios"][sid]["info"]["device"][1]
        assert event[4] == _TIMER
        event[4] = _TIMER.replace(
            "0258", "0259"
        )  # 600 to 601 seconds changes only the published minutes.
        assert "published" in runner.run(wire_snapshot.replay(data, [sid], require_full=True))[sid]
