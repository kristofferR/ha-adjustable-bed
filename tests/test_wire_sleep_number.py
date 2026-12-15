"""SleepIQ 5.4.11 sessions, link loss and authenticated replay."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire


async def test_fuzion_auth_and_available_blob_follow_the_link() -> None:
    from scripts.wire_beds.sleep_number import Fuzion
    from tests.hold_lease_wire import virtual_clock

    bed = Fuzion()
    auth = "8d4675a5-b5fa-42b2-b587-0ee71c46b709"
    bam = "421e00f3-ae76-4c49-ab6e-39e4df4a5333"
    config = bytes.fromhex("66557a496f4e1300000053594347203cb4f0d0")
    notify = Mock()
    with virtual_clock():
        with pytest.raises(ValueError, match="Auth"):
            bed.respond("write", bam, config, 0, notify)
        session = bed.respond("read", auth, b"", 0, notify)
        bed.respond("subscribe", bam, b"", 0, notify)
        bed.respond("write", bam, config[:10], 0, notify)
        bed.respond("write", bam, config[10:], 0, notify)
        assert bed.respond("read", bam, b"", 0, notify) == b""
        await asyncio.sleep(0.13)
        notify.assert_called_once_with(bam, session)
        parts = [bed.respond("read", bam, b"", 130, notify) for _ in range(3)]
        assert all(parts)
        assert b"".join(parts)[10:-4] == b"PASS:dual yes yes yes no heat_cool" + b" yes" * 10
        bed.respond("write", bam, config, 130, notify)
        bed.respond("disconnect", "-", b"", 150, notify)
        await asyncio.sleep(0.13)
        notify.assert_called_once()


def test_fuzion_favorites_and_temperature_controls_stay_on_the_addressed_side():
    from scripts.wire_beds.sleep_number import Fuzion

    bed = Fuzion()
    bed._reply("ACPS", "left favorite 46 16", 0)
    bed._reply("ACSP", "right favorite 0", 10)
    bed._reply("ACSP", "left favorite 0", 10)
    assert bed._reply("ACTG", "left head", 2000) == "PASS:46"
    assert bed._reply("ACTG", "right head", 2000) == "PASS:32"
    bed._reply("THMS", "left cooling_pull_low 120", 2100)
    assert bed._reply("THMG", "right", 2100) == "PASS:off 0"
    assert bed._reply("CLMG", "left", 2100) == "PASS:off 0"


def test_mcr_saved_preset_survives_travel_and_only_resets_on_the_addressed_side():
    from scripts.wire_beds.sleep_number import MCR

    bed = MCR()
    for side in (0, 1):
        bed._command(0x42, 0x16, side, b"\x01", 0)
        bed._command(0x42, 0x15, side, b"\x05\x00", 100)
    status = bed._command(0x42, 0x12, 0, b"", 2000)
    assert status[1:5] == bytes([33, 33, 29, 29])
    assert status[14] == 0x55
    bed._command(0x52, 0x1B, 0, b"MFRL1", 2000)
    for side in (0, 1):
        bed._command(0x42, 0x15, side, b"\x01\x00", 2100)
    assert bed._command(0x42, 0x12, 0, b"", 4000)[1:5] == bytes([35, 32, 22, 17])


async def test_mcr_reassembles_split_bind_and_requires_new_binding_after_disconnect() -> None:
    from scripts.wire_beds.sleep_number import MCR
    from tests.hold_lease_wire import virtual_clock

    bed = MCR()
    rx = "ffffd1fd-388d-938b-344a-939d1f6efee2"
    tx = "ffffd1fd-388d-938b-344a-939d1f6efee1"
    bind = bytes.fromhex("161602000000000200000008010203040506070800fe")
    unassigned = bytes.fromhex("1616421234567842123415020400104c")
    notify = Mock()
    with virtual_clock():
        bed.respond("subscribe", tx, b"", 0, notify)
        with pytest.raises(ValueError, match="bind"):
            bed.respond("write", rx, unassigned, 0, notify)
        bed.respond("write", rx, bind, 0, notify)
        await asyncio.sleep(0.11)
        assert notify.call_count == 1
        await asyncio.sleep(0.02)
        assert notify.call_count == 2
        chunks = [call.args[1] for call in notify.call_args_list]
        assert b"".join(chunks)[12:-2] == bind[12:-2] + b"\x07\x08"
        with pytest.raises(ValueError, match="destination"):
            bed.respond("write", rx, unassigned, 130, notify)
        bed.respond("disconnect", "-", b"", 130, notify)
        bed.respond("subscribe", tx, b"", 140, notify)
        addressed = bytes.fromhex("16164207085678420708150204000cfd")
        with pytest.raises(ValueError, match="bind"):
            bed.respond("write", rx, addressed, 145, notify)
        bed.respond("write", rx, bind, 150, notify)
        await asyncio.sleep(0.13)
        assert notify.call_count == 4
        bed.respond("write", rx, addressed, 280, notify)
        await asyncio.sleep(0.13)
        ack = b"".join(call.args[1] for call in notify.call_args_list[4:])
        assert ack[2:-2] == bytes.fromhex("41567807084156789500")


@pytest.mark.parametrize(
    ("instant", "utc"),
    [(0, b"SYTS 2026-01-02T03:05:31"), (1, b"SYTS 2026-07-15T20:36:22")],
)
def test_clock_and_finite_move_release(instant: int, utc: bytes) -> None:
    snapshot = wire_store.load(family="sleep_number")
    fuzion = snapshot["scenarios"]["sleep_number"]
    mcr = snapshot["scenarios"]["sleep_number_mcr"]
    first = wire_contract.timeline(fuzion, snapshot["chars"], instant)
    second = wire_contract.timeline(mcr, snapshot["chars"], instant)
    clock = [
        op.payload[10:-4] for op in first.operations if op.command == "sync_clock" and op.payload
    ]
    # Home Assistant uses UTC for SYTS even when the local zone is Kathmandu.
    assert clock == [utc]
    for name, halt_ms, stop_ms in (("lease:expire", 90, 625), ("lease:stop", 40, 475)):
        for case in (fuzion, mcr):
            assert case["info"]["no_lease"]
            assert case["commands"][name]["call"]["mode"] == "finite_probe"

        # P1-target-builder and P1-halt-builder from SleepIQ wire_vectors.json.
        bam = [op for op in first.operations if op.command == name and op.payload]
        assert all(op.kind is False for op in bam)
        assert (
            bam[0].payload.hex()
            == "66557a496f4e2000000041435453206c6566742068656164203130302dd04318"
        )
        assert bam[1].payload.hex() == "66557a496f4e130000004143484120428f7baf"
        assert bam[1].at_ms - bam[0].at_ms == halt_ms

        # MCR checks status and pinch first. Interrupting either would miss motion.
        uart = [op for op in second.operations if op.command == name and op.payload]
        assert all(op.kind is True for op in uart)
        assert uart[2].payload[10:-2] == bytes.fromhex("110c6400" + "ff" * 10)
        assert uart[3].payload[10:-2] == b"\x1b\x07MFHR110"
        assert uart[3].at_ms - uart[0].at_ms == stop_ms
        assert uart[2].at_ms < uart[3].at_ms


def _replies(timeline: wire_contract.Timeline, name: str) -> list[tuple[int, bytes]]:
    """Pair notifications and read values with the operation which produced them."""
    return [
        (trigger, bytes.fromhex(frame))
        for _, trigger, kind, _, frame, *_ in timeline.device
        if isinstance(trigger, int)
        and timeline.operations[trigger - 1].command == name
        and kind in {"notify", "value"}
    ]


def _publications(timeline: wire_contract.Timeline, name: str) -> dict:
    return {
        key: value
        for _, consumed, _, key, value in timeline.published
        if consumed
        and isinstance(i := timeline.device[consumed - 1][1], int)
        and timeline.operations[i - 1].command == name
    }


@pytest.mark.parametrize("instant", [0, 1])
def test_fuzion_standalone_footwarmer_writes_and_reads_only_the_selected_side(instant):
    snapshot = wire_store.load(family="sleep_number")
    thermal = snapshot["scenarios"]["sleep_number"]
    warmer = snapshot["scenarios"]["sleep_number:footwarmer"]
    timeline = wire_contract.timeline(warmer, snapshot["chars"], instant)
    for action, level in (("off", b"off"), ("on", b"low")):
        name = f"turn_footwarming_{action}"
        rejected = thermal["commands"][name]
        assert rejected["intended"] and not rejected["writes"]
        requests = [
            op.payload[10:-4] for op in timeline.operations if op.command == name and op.payload
        ]
        assert requests == [b"FWTS left " + level + b" 120"]
    status = _publications(timeline, "warming:readback")
    assert status["footwarming_level_left"] == "low"
    assert status["footwarming_remaining_time_minutes_left"] == 120
    assert status["footwarming_level_right"] == "off"
    assert status["footwarming_remaining_time_minutes_right"] == 0
    for name in ("lease:expire", "lease:stop"):
        assert "back" in _publications(timeline, name)


@pytest.mark.parametrize("instant", [0, 1])
def test_fuzion_monitors_homing_and_preset_then_reloads_only_the_cooled_side(instant):
    snapshot = wire_store.load(family="sleep_number")
    case = snapshot["scenarios"]["sleep_number"]
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    for name, status, final, head, foot in (
        ("button:sleepiq_home", b"ACHG ", b"done", 0, 0),
        ("preset_zero_g", b"AGCP left", b"zero_g", 33, 29),
    ):
        states = [
            raw[10:-4]
            for i, raw in _replies(timeline, name)
            if timeline.operations[i - 1].kind == "read"
            and timeline.operations[i - 2].payload[10:-4] == status
        ]
        assert states[0] == b"PASS:in_progress"
        assert states[-1] == b"PASS:" + final
        positions = _publications(timeline, name)
        assert (positions["back"], positions["legs"]) == (head, foot)

    hydrated = _publications(timeline, "reconnect:fault:link_loss")
    assert hydrated["thermal_mode_left"] == "cooling_pull_low"
    assert hydrated["thermal_mode_right"] == "off"


@pytest.mark.parametrize("instant", [0, 1])
def test_fuzion_late_move_reply_precedes_halt_readback_and_stopped_positions(instant):
    snapshot = wire_store.load(family="sleep_number")
    case = snapshot["scenarios"]["sleep_number"]
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    stopped = _publications(timeline, "stop:back_open")
    assert [stopped[k] for k in ("back", "legs", "right_back", "right_legs")] == [56, 50, 35, 22]
    delta = case["info"]["second"].get("commands", {}) if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], delta))
    for name, halts in (("lease:expire", 1), ("lease:stop", 2)):
        assert commands[name]["status"] == "ok"
        # The ACTS and ACHA notifications identify the same session. Both
        # must arrive before the first read, even when STOP came at 40 ms.
        replies = _replies(timeline, name)
        move, halt, first_read = replies[:3]
        assert move[1] == halt[1] and len(move[1]) == 16
        assert move[0] + 1 == halt[0] == first_read[0] - 1
        assert timeline.operations[first_read[0] - 1].kind == "read"
        assert timeline.operations[first_read[0] - 1].at_ms == (
            timeline.operations[halt[0] - 1].at_ms + 127
        )
        reads = [raw[10:-4] for i, raw in replies if timeline.operations[i - 1].kind == "read"]
        assert reads == [b"PASS:ACK", b"PASS:1", b"PASS:0", b"PASS:0", b"PASS:0"] * halts
        positions = [
            (key, value)
            for _, consumed, kind, key, value in timeline.published
            if kind == "position"
            and consumed
            and isinstance(i := timeline.device[consumed - 1][1], int)
            and timeline.operations[i - 1].command == name
        ]
        assert positions == [("back", 1), ("legs", 0), ("right_back", 0), ("right_legs", 0)] * halts
    assert _publications(timeline, "after_stop:read_positions")["back"] == 1
    assert _publications(timeline, "after_reconnect:read_positions")["back"] == 1


@pytest.mark.parametrize("instant", [0, 1])
def test_mcr_side_specific_firmness_and_preset_halt(instant):
    snapshot = wire_store.load(family="sleep_number")
    case = snapshot["scenarios"]["sleep_number_mcr"]
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)

    def frames(name, key):
        chunks = _replies(timeline, name)
        return [
            a + b
            for (i, a), (j, b) in zip(chunks[::2], chunks[1::2], strict=True)
            if i == j and a[10:12] == key
        ]

    # Hardware trace #939. Five points on the left must change only byte 2.
    assert frames("connect", b"\x92\x13")[0][12:-2] == bytes([0, 50, 50])
    writes = [o.payload[10:-2] for o in timeline.operations if o.command == "pressure:left"]
    assert writes == [bytes.fromhex("0200"), bytes.fromhex("11120037")]
    for name in ("pressure:readback", "reconnect:fault:link_loss"):
        assert frames(name, b"\x92\x13")[0][12:-2] == bytes([0, 50, 55])
        values = _publications(timeline, name)
        assert values["pump_dual_chamber"] is True
        assert (values["sleep_number_right"], values["sleep_number_left"]) == (50, 55)
        assert (values["sleep_number_favorite_right"], values["sleep_number_favorite_left"]) == (
            65,
            60,
        )

    # #1263 confirms the addressed half clears on halt. HA still infers
    # Flat from stationary near-zero positions when the nibble is zero.
    assert frames("foundation:flat", b"\x92\x0f")[-1][12 + 14] == 0x44
    assert [
        o.payload[12:-2] for o in timeline.operations if o.command == "foundation:stop_right"
    ] == [b"MFHR110"]
    assert frames("foundation:readback", b"\x92\x0f")[-1][12 + 14] == 0x40
    assert _publications(timeline, "foundation:readback")["foundation_preset_right"] == "Flat"


def test_feedback_changes_the_published_position() -> None:
    snapshot = wire_store.load(family="sleep_number")
    sid = "sleep_number_mcr"
    device = snapshot["scenarios"][sid]["info"]["device"]
    # Change just right-head in the last two-part foundation reply. Preserve
    # the weighted checksum so the controller accepts the altered report.
    start, end = device[-2:]
    assert start[1] == end[1] and start[2] == end[2] == "notify"
    reply = bytearray.fromhex(start[4] + end[4])
    assert reply[10:12] == b"\x92\x0f"
    previous = reply[13]
    reply[13] ^= 1
    body = reply[2:-2]
    total = sum(value * weight for weight, value in enumerate(reversed(body), 1))
    reply[-2:] = total.to_bytes(2, "big")
    end[4] = reply[len(bytes.fromhex(start[4])) :].hex()
    with asyncio.Runner(debug=False) as runner:
        mismatch = runner.run(wire.replay(snapshot, [sid]))[sid]
        assert mismatch.startswith("published at ")
        changed, recorded = mismatch.split(" != ")
        assert f"'position', 'right_back', {float(reply[13])}]" in changed
        assert f"'position', 'right_back', {float(previous)}]" in recorded


def test_link_loss_requires_new_handles_and_another_authenticated_read(monkeypatch):
    snapshot = wire_store.load(family="sleep_number")
    forbidden = Mock(side_effect=AssertionError("used capture inputs during fault replay"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    ids = ["sleep_number", "sleep_number_mcr", "sleep_number:unbonded"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, ids)) == {}
        for sid in ids[:2]:
            case = snapshot["scenarios"][sid]
            commands = case["commands"]
            lost = commands["fault:link_loss"]
            assert lost["intended"] and lost["elapsed_ms"] > 50
            assert [
                lost["at_ms"] + 50,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ] in case["info"]["device"]
            rebind = commands["reconnect:fault:link_loss"]
            assert rebind["status"] == commands["after_reconnect:read_positions"]["status"] == "ok"
            rebind["call"]["first_handle"] = 1
            assert "handles" in runner.run(wire.replay(snapshot, [sid]))[sid]
        case = snapshot["scenarios"][ids[-1]]
        case["info"]["device"][-1][-1] = "Insufficient encryption"
        wire_contract.timeline(case, snapshot["chars"], 0)
        assert runner.run(wire.replay(snapshot, [ids[-1]]))[ids[-1]] == (
            "command connect detail: Insufficient encryption != Insufficient authentication"
        )
    forbidden.assert_not_called()
