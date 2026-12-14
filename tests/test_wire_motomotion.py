"""MotoMotion 3.1.9 report vectors and the P1–P5 app routes, including repair 003."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.motomotion import MotoMotion, build
from tests.motomotion_vectors import REPORT_VECTORS

ONE = "motomotion"
FIVE = "motomotion:SOFA000005S00FM"
SIX = "motomotion:SOFA000006AD00H"
BIND = "motomotion:ffe0_binding"
DENIED = "motomotion:ffe0_other_owner"
FFF1 = "0000fff1-0000-1000-8000-00805f9b34fb"
FFF2 = "0000fff2-0000-1000-8000-00805f9b34fb"
FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
FFE2 = "0000ffe2-0000-1000-8000-00805f9b34fb"
LEFT = b"$#000000000000000R\r"
RIGHT = b"$#000001000000001R\r"
BINARY = bytes.fromhex("24230000000000410d")
MAIN = b"$#014450000000004R\r"
UNBIND = "button:motomotion_unbind"
RECONNECT = "reconnect:fault:link_loss"


class _Trace:
    def __init__(self, sid: str, instant: int) -> None:
        snapshot = wire_store.load(family="motomotion")
        case = snapshot["scenarios"][sid]
        self.info = case["info"]
        self.rows = {**case["commands"], **(self.info["second"]["commands"] if instant else {})}
        self.stream = wire_contract.timeline(case, snapshot["chars"], instant)

    def writes(self, name: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - self.rows[name]["at_ms"], op.payload)
            for op in self.stream.operations
            if op.command == name and isinstance(op.kind, bool)
        ]

    def report(
        self, name: str, request: bytes, reply: bytes, sub: int = 0, *, side: str = "left"
    ) -> dict:
        """Only state from this subscription/write, after this specific report was consumed."""
        [(index, event)] = [
            (i, event)
            for i, event in enumerate(self.stream.device, 1)
            if event[2] == "notify"
            and self.stream.operations[event[1] - 1].command == name
            and self.stream.operations[event[1] - 1].payload == request
        ]
        op = self.stream.operations[event[1] - 1]
        at = op.at_ms + (7 if request else 0)
        assert event == [
            at,
            event[1],
            "notify",
            FFE1 if op.characteristic == FFE1 else FFF2,
            reply.hex(),
            sub,
        ]
        # The following side selection can share both the millisecond and
        # the event ordinal. Keep each publication together across the switch.
        reports: list[dict] = []
        for t, consumed, kind, key, value in self.stream.published:
            if (t, consumed, kind) == (at, index, "state"):
                if key == "motomotion_status":
                    reports.append({})
                reports[-1][key.removeprefix("motomotion_")] = value
        return next(state for state in reversed(reports) if state["side"] == side)


def test_panel_and_endpoint_restrictions_and_release_cleanup() -> None:
    case, layout = wire_inputs.case(FIVE)
    # Labels cannot choose a panel or authorize a foreign binding.
    route = Route("motomotion", None, DENIED, layout, case.entry_data)
    model = build(route)
    assert model is not None
    bed, notify = model.bed, Mock()
    assert build(Route("motomotion", None, FIVE, {}, case.entry_data)) is None
    assert build(Route("motomotion", None, FIVE, layout, {})) is None
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("subscribe", FFF1, b"", 0, notify)
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("write", FFF1, LEFT, 0, notify)
    bed.respond("subscribe", FFF2, b"", 0, notify)
    for bad in (b"$#000020000000003R\r", b"$#327760000000007A\r", BINARY, b"$#"):
        with pytest.raises(ValueError, match="checksum"):
            bed.respond("write", FFF1, bad, 1, notify)
    for bad in (b"$#003370000000007R\r", b"$#M23\r", b"$#V01\r$#T02\r$#B02\r$#M08\r"):
        with pytest.raises(ValueError, match="command|order"):
            bed.respond("write", FFF1, bad, 1, notify)
    bed.respond("write", FFF1, b"$#000021000000003R\r", 100, notify)
    with pytest.raises(ValueError, match="wrong side"):
        bed.respond("write", FFF1, LEFT, 150, notify)
    bed.respond("write", FFF1, RIGHT, 150, notify)
    with pytest.raises(ValueError, match="starting side"):
        bed.respond("write", FFF1, LEFT, 157, notify)
    with pytest.raises(ValueError, match="Incomplete"):
        bed.respond("before", "-", b"", 161, notify)
    for ms in (157, 164):
        bed.respond("write", FFF1, RIGHT, ms, notify)
    bed.respond("before", "-", b"", 165, notify)
    notify.assert_called_once_with(FFF2, b"$0 0 0 30 1 0 0 0 60 3 0\r")


@pytest.mark.parametrize(
    ("sid", "move", "stop"),
    [
        (ONE, b"$#000020000000002R\r", LEFT),
        (FIVE, b"$#000021000000003R\r", RIGHT),
        (SIX, b"$#000020000000002R\r", LEFT),
        (BIND, bytes.fromhex("24230002000002410d"), BINARY),
    ],
)
def test_movement_endpoints_and_both_finite_endings(sid: str, move: bytes, stop: bytes) -> None:
    for instant in (0, 1):
        trace = _Trace(sid, instant)
        assert trace.info["no_lease"] == "Controller declares no renewable hold"
        assert trace.info["time_controls"] == []
        assert all(row[2] != "position" for row in trace.stream.published)
        assert not trace.info.get("interrupted_writes")
        for op in trace.stream.operations:
            if op.kind == "notify":
                assert op.characteristic == (FFE1 if sid == BIND else FFF2)
            elif op.kind == "disconnect":
                assert sid == BIND and op.command == UNBIND
            else:
                assert op.kind is (op.command != UNBIND)
                binding = op.command in ("connect", f"reconnect:{UNBIND}")
                assert op.characteristic == (FFF1 if sid != BIND else FFE2 if binding else FFE1)
        # First tick at 100 ms. Three timers share a 50 ms release deadline,
        # serialized by the 7 ms writer. Explicit STOP also sends its own set.
        for ending, deadline in (("expire", 650), ("stop", 350)):
            name = f"lease:{ending}"
            row = trace.rows[name]
            assert row["call"]["mode"] == "finite_probe"
            assert row["ended_ms"] == deadline
            pulses = [(ms, move) for ms in range(100, deadline, 100)]
            assert row["before_release"] == len(pulses)
            releases = [deadline + 50] if ending == "expire" else [deadline + 50, deadline + 121]
            assert trace.writes(name) == pulses + [
                (start + i * 7, stop) for start in releases for i in range(3)
            ]
        if sid != BIND:
            assert trace.rows[UNBIND]["intended"] and not trace.writes(UNBIND)
            assert trace.writes("head_down")[0] == (100, bytes.fromhex(REPORT_VECTORS["a-left"][0]))
        if sid == ONE:
            for key in ("back_up", "back_down", "legs_up", "legs_down"):
                assert trace.rows[key]["intended"] and not trace.writes(key)
            assert {p for _, p in trace.writes("hold_motomotion_home")} == {b"$#002620000000006R\r"}
        else:
            assert trace.writes("back_up") and trace.writes("legs_down")


async def test_matching_owner_uses_ffe1_without_resending_a_code() -> None:
    foreign, layout = wire_inputs.case(DENIED)
    case = replace(
        foreign,
        restored_state={"bind_code": REPORT_VECTORS["e-bind"][0]},
        receiver_options={"bound": True},
    )
    clock = wire_snapshot.FakeClock()
    with wire_snapshot.virtual_time(clock):
        recorder = wire_snapshot.Recorder(clock)
        case, client = wire_snapshot.capture_client(case, recorder, layout, family="motomotion")
        assert isinstance(client, wire_snapshot.ModelClient)
        controller = await wire_snapshot._build(case, client)
        assert (await wire_snapshot._connect(controller, recorder, clock))["status"] == "ok"
        await controller.move_head_up()
        client.check_model()
    # The 100 ms FFE0 subscription delay still applies, without an FFE2 write.
    assert recorder.events[0] == (0.1, FFE1, "notify", b"")
    assert [(uuid, kind, data) for _, uuid, kind, data in recorder.events[1:]] == [
        *[(FFE1, True, bytes.fromhex("24230002000002410d"))] * 10,
        *[(FFE1, True, BINARY)] * 3,
    ]


def test_first_binding_rebind_and_foreign_owner() -> None:
    receiver, notify = MotoMotion("MOTOA0000600000"), Mock()
    code = bytes.fromhex(REPORT_VECTORS["e-bind"][0])
    for bad in (code[:-1], code[:-1] + b"\xff"):
        with pytest.raises(ValueError, match="binding code"):
            receiver.respond("write", FFE2, bad, 7, notify)
    receiver.respond("write", FFE2, code, 7, notify)
    with pytest.raises(ValueError, match="100 ms"):
        receiver.respond("subscribe", FFE1, b"", 106, notify)
    receiver.respond("subscribe", FFE1, b"", 107, notify)
    with pytest.raises(ValueError, match="binding code"):
        receiver.respond("write", FFE2, code, 108, notify)
    with pytest.raises(ValueError, match="checksum"):
        receiver.respond("write", FFE1, bytes.fromhex("2423811a00009a410d"), 110, notify)

    for instant in (0, 1):
        trace = _Trace(BIND, instant)
        assert trace.info["setup"]["factory_kwargs"]["manufacturer_data"] == {"1465": "01"}
        entropy = trace.info["entropy"]
        assert [draw[:2] for draw in entropy] == [["below", 255]] * 16
        for i, name in enumerate(("connect", f"reconnect:{UNBIND}")):
            ops = [op for op in trace.stream.operations if op.command == name]
            generated = bytes(int(draw[2], 16) for draw in entropy[8 * i : 8 * i + 8])
            assert [(op.at_ms - trace.rows[name]["at_ms"], op.kind, op.payload) for op in ops] == [
                (0, True, generated),
                (107, "notify", b""),
            ]
        assert trace.writes("memory_program_1") == [(0, bytes.fromhex(REPORT_VECTORS["b-save"][0]))]
        assert trace.writes("memory_recall_1")[0] == (100, bytes.fromhex("24238009000089410d"))
        assert trace.writes("hold_motomotion_tilt_up")[0] == (
            100,
            bytes.fromhex("24230200000002410d"),
        )
        assert trace.writes(UNBIND) == [(0, bytes.fromhex(REPORT_VECTORS["a-unpair"][0]))]
        [close] = [event for event in trace.stream.device if event[2] == "disconnect"]
        assert (
            close[0]
            == trace.rows[UNBIND]["at_ms"] + 1007
            == trace.rows[f"reconnect:{UNBIND}"]["at_ms"]
        )
        assert trace.stream.operations[close[1] - 1].command == UNBIND
        # Unbind publishes the old heat level. Restoring the replacement controller
        # clears that live reading before the new subscription supplies feedback.
        assert [
            value
            for at, _, channel, key, value in trace.stream.published
            if (at, channel, key) == (close[0], "state", "motomotion_heat")
        ] == [1, None]
        assert trace.rows["lease:expire"]["step"] > trace.rows[f"reconnect:{UNBIND}"]["step"]

        denied = _Trace(DENIED, instant)
        assert denied.stream.operations == denied.stream.device == []
        setup = denied.info["setup"]
        assert setup["factory_kwargs"]["manufacturer_data"] == {"1465": "02" + code.hex()}
        assert setup["restored_state"]["bind_code"] == "000102037f80fdfd"
        assert denied.rows["connect"]["intended"]
        assert (
            denied.rows["connect"]["detail"]
            == "MotoMotion binding ownership does not match this address's saved code"
        )
        assert all(row["status"] == "no_writes" or row["intended"] for row in denied.rows.values())
        matched = _Trace(ONE, instant)
        assert (
            matched.info["setup"]["factory_kwargs"]["manufacturer_data"]
            == setup["factory_kwargs"]["manufacturer_data"]
        )
        assert matched.info["setup"]["restored_state"]["bind_code"] == code.hex()
        assert matched.rows["connect"]["status"] == "ok"


@pytest.mark.parametrize("sid", [ONE, FIVE])
def test_ascii_equalizer_preserves_volume_and_unlocks_in_custom_mode(sid: str) -> None:
    for instant in (0, 1):
        trace = _Trace(sid, instant)
        wide = b"".join(bytes.fromhex(frame) for frame in REPORT_VECTORS["c-mode"])
        assert trace.writes("select:motomotion_music_mode=wide") == [(0, wide)]
        live = "select:motomotion_music_mode=live"
        assert trace.writes(live) == [(0, b"$#M08\r$#T10\r$#B15\r$#V13\r")]
        assert trace.writes("eq:custom") == [(0, b"$#M22\r$#T02\r$#B02\r$#V07\r")]
        for name, letter in (("treble", "T"), ("bass", "B")):
            for level in (0, 15):
                old = f"number:motomotion_{name}={level}"
                assert (
                    trace.rows[live]["step"]
                    < trace.rows[old]["step"]
                    < trace.rows["eq:custom"]["step"]
                )
                assert trace.rows[old]["intended"] and trace.writes(old) == []
                assert trace.writes(f"custom:{name}={level}") == [
                    (0, f"$#{letter}{level:02}\r".encode())
                ]


def test_rgb_feedback_drives_the_second_toggle() -> None:
    for instant in (0, 1):
        trace = _Trace(ONE, instant)
        for name, vector, value in (
            ("button:motomotion_light_toggle", "repair-long-RGB-0", "120"),
            ("light:after_white", "repair-long-RGB-7", "0"),
        ):
            # Compare emitted bytes only. We use short, well-formed CM reports.
            frames = [bytes.fromhex(frame) for frame in REPORT_VECTORS[vector]]
            assert trace.writes(name) == list(zip((0, 107, 214), frames, strict=True))
            reply = f"${value} {value} {value} 30 1 0 0 0 0 0 0\r"
            state = trace.report(name, frames[-1], reply.encode())
            assert state["received"]["rgb"] == [value] * 3
            assert (state["heat"], state["massage"]) == (1, 1)


def test_slider_direction_and_side_specific_comfort() -> None:
    for instant in (0, 1):
        trace = _Trace(FIVE, instant)
        # Panel Five's slider has the opposite direction from the button bar.
        assert trace.writes("back_up")[0] == (100, b"$#000160000000007R\r")
        assert trace.writes("back_down")[0] == (100, b"$#000320000000001R\r")
        assert trace.writes("hold_motomotion_main_up")[0] == (100, b"$#327760000000007R\r")
        assert trace.writes("hold_motomotion_main_down")[0] == (100, b"$#327750000000004R\r")
        assert trace.writes("right:save") == [(0, bytes.fromhex(REPORT_VECTORS["a-right-save"][0]))]
        for name, frame, left, right in (
            ("button:motomotion_heat_down", b"$#003350000000005R\r", (0, 1), (2, 3)),
            ("button:motomotion_heat_up", b"$#003320000000002R\r", (1, 1), (2, 3)),
            ("button:motomotion_massage_down", b"$#003530000000005R\r", (1, 0), (2, 3)),
            ("button:motomotion_massage_up", b"$#003500000000006R\r", (1, 1), (2, 3)),
            ("right:heat_up", b"$#003341000000005R\r", (1, 1), (3, 3)),
            ("right:massage_down", b"$#003511000000006R\r", (1, 1), (3, 2)),
        ):
            assert trace.writes(name) == [(200, frame)]
            reply = f"$0 0 0 {left[0] * 30} {left[1]} 0 0 0 {right[0] * 30} {right[1]} 0\r"
            selected = "right" if name.startswith("right:") else "left"
            state = trace.report(name, frame, reply.encode(), side=selected)
            assert (state["heat_left"], state["massage_left"]) == left
            assert (state["heat_right"], state["massage_right"]) == right
            assert (state["heat"], state["massage"]) == (left if selected == "left" else right)


def test_six_heat_cycle_and_lift_flag_across_loss_and_rediscovery() -> None:
    for instant in (0, 1):
        trace = _Trace(SIX, instant)
        assert trace.writes("back_up")[0] == (100, b"$#000320000000001R\r")
        for key in ("memory_recall_1", "memory_program_1", "recall_memory_1"):
            assert trace.rows[key]["intended"] and not trace.writes(key)
        fault = trace.rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 250
        assert trace.writes("fault:link_loss") == [(100, MAIN)]
        assert [
            fault["at_ms"] + 150,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.stream.device
        assert trace.rows[RECONNECT]["handles"] == [[258, FFF1], [259, FFF2]]
        assert trace.rows[RECONNECT]["at_ms"] == fault["at_ms"] + 250
        for name, frame, heat, lifting, sub in (
            ("hold_motomotion_main_up", MAIN, 0, True, 0),
            ("hold_motomotion_main_up", LEFT, 0, False, 0),
            ("button:motomotion_heat_cycle", b"$#003320000000002R\r", 1, False, 0),
            ("heat:next", b"$#003340000000004R\r", 3, False, 0),
            ("fault:link_loss", MAIN, 3, True, 0),
            (RECONNECT, b"", 3, False, 1),
            ("heat:after_reconnect", b"$#003350000000005R\r", 0, False, 1),
        ):
            fields = ["0"] * 39
            fields[4], fields[16], fields[33] = "500" if lifting else "0", "1", str(30 * heat)
            state = trace.report(name, frame, ("$" + " ".join(fields) + "\r").encode(), sub)
            assert state["heat"] == state["panel_heat"] == heat
            assert state["lift_status"] is lifting
            assert state["received"]["cm"]["calibrated"] is True


def test_posture_requires_measurements_and_saves_a_complete_target() -> None:
    # P4 generator at height 170, buttocks 100 and knee 55 cm.
    layouts = {
        "upright": "41494f4b0048015605ab055f0088520d",
        "recline": "41494f4b025400a6036901a00000520d",
        "tv": "41494f4b00a70156055801a0026f520d",
        "lay": "41494f4b00000000000000000000520d",
    }
    for instant in (0, 1):
        trace = _Trace(SIX, instant)
        for action in (*layouts, "recall", "save", "reset"):
            old = "button:motomotion_posture_" + action
            assert trace.rows[old]["intended"] and not trace.writes(old)
            assert trace.rows[old]["step"] < trace.rows["number:motomotion_height=122"]["step"]
        for posture, payload in layouts.items():
            assert trace.writes("posture:" + posture) == [(0, bytes.fromhex(payload))]
        order = bytes.fromhex(REPORT_VECTORS["d-order"][0])
        assert trace.writes("posture:fine_tune") == [
            (0, bytes.fromhex("41494f4b00010000000000000000520d")),
            (7, bytes.fromhex("41494f4b00010000000000020000520d")),
            (14, bytes.fromhex("41494f4b00010000000300020000520d")),
            (21, bytes.fromhex("41494f4b00010004000300020000520d")),
            (28, order),
        ]
        assert trace.rows["posture:save"]["status"] == "no_writes"
        assert trace.writes("posture:recall") == [(0, order)]
        assert trace.writes("posture:reset") == [(0, bytes.fromhex(layouts["lay"]))]


def test_only_exact_refusals_are_intended() -> None:
    one = MotoMotion("SOFA000001MC00H")
    detail = "Application unbinding requires the FFE0/FFE1 layout"
    assert one.intended(UNBIND, "ValueError", detail, declared=True)
    assert one.intended(UNBIND, "ValueError", detail + "!", declared=True) is None
    assert one.intended(UNBIND, "ConnectionError", detail, declared=True) is None
    assert one.intended("head_up", "ValueError", detail, declared=True) is None
    bind = MotoMotion("MOTOA0000600000")
    assert bind.intended(UNBIND, "ValueError", detail, declared=True) is None
    detail = "MotoMotion notification session is unavailable"
    assert bind.intended("stop_all", "ConnectionError", detail, declared=True) is None
    denied = MotoMotion("MOTOA0000600000", other_owner=True)
    assert denied.intended("stop_all", "ConnectionError", detail, declared=True)
    assert denied.intended("new", "ConnectionError", detail, declared=True) is None
    assert denied.intended("stop_all", "ConnectionError", detail, declared=False) is None
    assert (
        one.intended(
            "number:motomotion_bass=15",
            "ValueError",
            "Treble and bass require custom music mode",
            declared=True,
        )
        is None
    )


@pytest.mark.parametrize(
    ("sid", "trigger", "next_write"),
    [
        (ONE, "button:motomotion_light_toggle", "light:after_white"),
        (SIX, RECONNECT, "heat:after_reconnect"),
    ],
)
async def test_replay_rejects_a_stale_but_valid_report(
    sid: str, trigger: str, next_write: str
) -> None:
    snapshot = wire_store.load(family="motomotion")
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    case = snapshot["scenarios"][sid]
    stream = wire_contract.timeline(case, snapshot["chars"], 0)
    events = case["info"]["device"]
    [changed] = [
        e for e in events if e[2] == "notify" and stream.operations[e[1] - 1].command == trigger
    ]
    assert changed[4] != events[0][4]
    changed[4] = events[0][4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert failures[sid].startswith(f"command {next_write} write 0")
