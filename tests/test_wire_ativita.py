"""Two-way Ativitá family captures at both clock instants."""

from itertools import pairwise
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.ativita import BED_TYPES, UART, Receiver


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [key + suffix for key in BED_TYPES for suffix in ("", ":dual")])
def test_two_way_timing_status_and_reconnect(sid, instant):
    snap = wire_store.load(family="ativita")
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
    assert payloads("reconnect:fault:link_loss")[-1] == b"Z1"
    assert payloads("after_reconnect:hold") == [b"MCC0CB0PC0PB1", b"MCC0CB0PC0PB0"]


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
