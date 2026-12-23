"""Two-way Ativitá family captures at both clock instants."""

from itertools import pairwise
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.ativita import BED_TYPES, LATCHED, UART, LiteReceiver, Receiver

OWN_TESTS = ("sleep_az", "ativita_lite")


@pytest.fixture(scope="module")
def snap():
    return wire_store.load(family="ativita")


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid",
    [key + suffix for key in BED_TYPES if key not in OWN_TESTS for suffix in ("", ":dual")],
)
def test_two_way_timing_status_and_reconnect(snap, sid, instant):
    case = snap["scenarios"][sid]
    trace = wire_contract.timeline(case, snap["chars"], instant)

    def ops(name):
        return [op for op in trace.operations if op.command == name]

    def payloads(name):
        return [op.payload for op in ops(name)]

    clock = (b"WT0304056", b"WT0219565")[instant]
    assert [(op.at_ms, op.kind, op.payload) for op in ops("connect")] == [
        (0, "notify", b""),
        (300, False, clock),
        (800, False, b"Z1"),
    ]
    assert all(
        op.characteristic == UART and (op.kind is False or op.kind == "notify")
        for op in trace.operations
    )
    published = [(k, v) for _, _, event, k, v in trace.published if event == "state"]
    assert ("ativita_movement", "Head up") in published
    assert ("ativita_movement", "Stopped") in published
    assert ("ativita_audio_side", "Left") in published
    assert ("ativita_program", 50 if sid.endswith(":dual") else 20) in published
    assert ("ativita_alarm_time", "06:05") in published
    assert (
        ("ativita_left_movement", "Legs up") in published
        if sid.endswith(":dual")
        else not any(k == "ativita_left_movement" for k, v in published)
    )
    for name, end in (("lease:stop", 825), ("lease:expire", 2000)):
        start, clear, *_ = ops(name)
        assert (start.payload, clear.payload) == (b"MCC1CB0PC0PB0", b"MCC0CB0PC0PB0")
        assert clear.at_ms - start.at_ms == end
    start, clear = ops("motion:short")
    assert clear.at_ms - start.at_ms == 100
    assert (start.payload, clear.payload) == (b"MCC0CB1PC0PB0", b"MCC0CB0PC0PB0")
    off, edit, sync = payloads("alarm:edit")
    assert (off, edit) == (b"WG0", b"G0710") and sync.startswith(b"WT")
    alarm = ops("alarm:enable")
    assert alarm[0].payload == b"G0605" and alarm[-2].payload == b"G0605WG1"
    for time, wt in ((alarm[0], alarm[1]), (alarm[-2], alarm[-1])):
        assert (
            wt.at_ms - time.at_ms == 7
            and wt.payload.startswith(b"WT")
            and wt.payload[-1:] == clock[-1:]
        )
    assert (
        payloads("alarm:enable")[2:-2]
        == b"RSI1 RRE1 RTE0 RRE1 RQA0 RRE1 RQI0 RRE1 RSE0 RRE1 RSB0 RRE1 RDO1 RRE1".split()
    )
    assert payloads("alarm:disable") == [b"WG0"]
    for routine, expected in {
        "dormir_bem": b"WB1 WL1 WO1 WU0 N1 B1 D1 C15 L8 O2 P15",
        "despertar": b"WB1 WL0 WO1 WU0 N0 B10 D1 C5 O5 P5",
        "meditacao": b"WB1 WL1 WO0 WU0 N1 B1 D1 C20 L1",
        "anti_stress": b"WB1 WL1 WO1 WU0 N1 B1 D5 C20 L1 O3 P20",
        "free": b"WB0 WL0 WU0 WO0",
    }.items():
        steps = ops("button:ativita_" + routine)
        assert [step.payload for step in steps] == expected.split()
        assert all(b.at_ms - a.at_ms == 307 for a, b in pairwise(steps))
    if sid.startswith("kenko_patto_relax"):
        color_writes = [
            (op.command, op.payload)
            for op in trace.operations
            if op.payload.startswith((b"WO", b"O", b"P"))
        ]
        assert all(command.startswith("button:ativita_") for command, _ in color_writes)
        assert {data for _, data in color_writes} == set(b"WO0 WO1 O2 O3 O5 P5 P15 P20".split())
        assert ("under_bed_lights_on", True) in published
        assert ("ativita_color", "Blue") in published
        assert ("light_timer_option", "5 min") in published
    else:
        colors = "Orange Yellow Green Turquoise Blue Violet Pink Red White F1 F2 F3 F4"
        for number, name in enumerate(colors.split(), 1):
            assert payloads("select:ativita_color=" + name) == [f"O{number}".encode()]
            assert ("ativita_color", name) in published
        assert payloads("lights_on") == [b"WO1"]
        assert payloads("lights_off") == [b"WO0"]
        assert payloads("light_timer_45 min") == [b"P45"]
    assert {key for key, v in case["commands"].items() if v["status"] == "error"} == {
        "fault:link_loss"
    }
    assert case["commands"]["fault:link_loss"]["intended"]
    assert payloads("fault:link_loss") == [b"MCC1CB0PC0PB0"]
    reconnect = payloads("reconnect:fault:link_loss")
    assert reconnect[-1] == b"Z1"
    # The newer rows stop a motor that may still run before anything else.
    assert (reconnect[1] == b"MCC0CB0PC0PB0") is (sid.partition(":")[0] in LATCHED)
    assert payloads("after_reconnect:hold") == [b"MCC0CB0PC0PB1", b"MCC0CB0PC0PB0"]


def _trace(snap, sid, instant):
    case = snap["scenarios"][sid]
    trace = wire_contract.timeline(case, snap["chars"], instant)
    writes: dict[str, list[bytes]] = {}
    for op in trace.operations:
        if op.kind is False:
            writes.setdefault(op.command, []).append(op.payload)
    published = [(k, v) for _, _, event, k, v in trace.published if event == "state"]
    failed = {k: v for k, v in case["commands"].items() if v["status"] == "error"}
    assert all(row["intended"] for row in failed.values())
    return trace, writes, published, set(failed)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["sleep_az", "sleep_az:dual"])
def test_sleep_az_never_moves_and_sends_english_days(snap, sid, instant):
    trace, writes, published, failed = _trace(snap, sid, instant)
    clock = (b"WT0304056", b"WT0219565")[instant]
    assert writes["connect"] == [clock, b"Z1"]
    assert not [op for op in trace.operations if op.payload.startswith((b"M", b"WV", b"WU1"))]
    assert failed == {
        f"{axis}_{way}" for axis in ("head", "back", "legs", "feet") for way in ("up", "down")
    }
    days = [frame for frame in writes["alarm:enable"] if frame[:1] == b"R" and frame[:3] != b"RRE"]
    assert days == b"RMO1 RTU0 RWE0 RTH0 RFR0 RSA0 RSU1".split()
    assert ("ativita_alarm_monday", True) in published
    assert writes["button:ativita_dormir_bem"] == b"WB1 WL1 WO1 WU0 N1 B1 D1 C15 L8 O2 P15".split()
    assert writes["button:ativita_free"] == b"WB0 WL0 WU0 WO0".split()


@pytest.mark.parametrize("instant", [0, 1])
def test_lite_asks_for_the_status_before_it_sets_the_clock(snap, instant):
    trace, writes, published, _ = _trace(snap, "ativita_lite", instant)
    clock = (b"WT0304056", b"WT0219565")[instant]
    assert writes["connect"] == [b"Z1", clock]
    stop = b"MCC0CB0PC0PB0"
    for command, frame in {
        "cover:head_open": b"MCC1CB0PC0PB0",
        "cover:head_legs_open": b"MCC1CB0PC1PB0",
        "cover:head_legs_close": b"MCC0CB1PC0PB1",
        "hold_head_up_legs_down": b"MCC1CB0PC0PB1",
        "hold_head_down_legs_up": b"MCC0CB1PC1PB0",
    }.items():
        assert writes[command] == [frame, stop]
    for value in ("Head up, legs down", "Stopped"):
        assert ("ativita_movement", value) in published
    assert writes["switch:ativita_alarm=on"] == [b"G1500", b"WG1"]
    assert writes["switch:ativita_alarm_repeat=off"] == [b"RRE0"]
    alarm = [frame for frame in writes["alarm:enable"] if frame[:2] != b"WT"]
    assert alarm == b"G0605 RSI1 RTE0 RQA0 RQI0 RSE0 RSB0 RDO1 RRE1 G0605 WG1".split()
    assert writes["fault:link_loss"] == [b"MCC1CB0PC0PB0"]
    assert writes["reconnect:fault:link_loss"][:2] == [stop, b"Z1"]
    for name, end in (("lease:stop", 825), ("lease:expire", 2000)):
        start, clear, *_ = [op for op in trace.operations if op.command == name]
        assert clear.payload == stop and clear.at_ms - start.at_ms == end


@pytest.mark.parametrize("instant", [0, 1])
def test_lite_board_without_legs_keeps_its_n_slots(snap, instant):
    trace, writes, _, _ = _trace(snap, "ativita_lite:partial", instant)
    motion = {op.payload for op in trace.operations if op.payload.startswith(b"M")}
    assert motion == set(b"MCC1CB0PCNPBN MCC0CB1PCNPBN MCC0CB0PCNPBN".split())
    assert writes["reconnect:fault:link_loss"][0] == b"MCC0CB0PCNPBN"
    points = {op.payload for op in trace.operations if op.payload.startswith(b"E")}
    assert points == {b"Es1L0C0P1", b"Es0L0C0P1"}
    assert not any(command.startswith(("alarm", "switch:ativita_alarm")) for command in writes)


def test_lite_fake_board_rejects_the_newer_startup():
    board, notify = LiteReceiver(False), Mock()
    board.respond("subscribe", UART, b"", 0, notify)
    with pytest.raises(ValueError):
        board.respond("write", UART, b"WT0304056", 0, notify)
    board.respond("write", UART, b"Z1", 0, notify)
    assert notify.call_args.args == (UART, b"ZM")
    board.respond("write", UART, b"WT0304056", 7, notify)
    for invalid in (
        b"MCC1CB1PC0PB0",
        b"MECC1CB0PC0PB0",
        b"J99",
        b"U50",
        b"B21",
        b"G0605WG1",
        b"@U1",
    ):
        with pytest.raises(ValueError):
            board.respond("write", UART, invalid, 14, notify)


def test_fake_bed_rejects_wrong_route_or_layout():
    receiver = Receiver(False)
    notify = Mock()
    with pytest.raises(ValueError):
        receiver.respond("write", UART, b"Z1", 0, notify)
    receiver.respond("subscribe", UART, b"", 0, notify)
    receiver.respond("write", UART, b"WT0304056", 307, notify)
    receiver.respond("write", UART, b"Z1", 807, notify)
    for invalid in (
        b"MECC1CB0PC0PB0",
        b"MCC1CB1PC0PB0",
        b"Es1L0C1P1",
        b"ES0L0C0P0",
        b"B21",
        b"J100",
        b"T1",
        b"G2560",
        b"WG1",
    ):
        with pytest.raises(ValueError):
            receiver.respond("write", UART, invalid, 1200, notify)
