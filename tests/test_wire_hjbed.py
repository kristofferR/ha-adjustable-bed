"""HJBed 2.1.2 repair002 wire vectors, GATT refusal and alarm replay."""

from __future__ import annotations

import asyncio

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.hjbed import HJBed, build

_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_NORDIC_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NORDIC_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_RFRN = "hjbed:restored_rfrn_nordic"
_WWR = "hjbed:props_wwr"
_CLOCK = (
    ("6e200c080201695735a5003f", "6e200d080301380102030405ee"),
    ("6e200c0802016a57eef00549", "6e200d08030138071002133843"),
)
_MENU = ["6e09010078", "6e0e00037f", "6e16010186"]
_ALARM_REPORT = "6e200d0501020100071e2efff6"
_ANGLE = "deviceMotorCurrentAngleStatusEvent"


def _capture(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    snapshot = wire_store.load(family="hjbed")
    case = snapshot["scenarios"][sid]
    return case, wire_contract.timeline(case, snapshot["chars"], instant)


def _writes(stream: wire_contract.Timeline, command: str) -> list[str]:
    return [
        op.payload.hex()
        for op in stream.operations
        if op.command == command and not isinstance(op.kind, str)
    ]


def _receiver(sid: str) -> HJBed:
    scenario, gatt = wire_inputs.case(sid)
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "independent", gatt, {}))
    assert recipe and isinstance(recipe.bed, HJBed)
    return recipe.bed


def test_receiver_checks_side_checksum_and_startup_order() -> None:
    receiver = _receiver("hjbed")
    replies: list[tuple[str, bytes]] = []

    def notify(uuid: str, data: bytes) -> None:
        replies.append((uuid, data))

    def write(frame: str, now_ms: int) -> None:
        assert receiver.respond("write", _W1_TX, bytes.fromhex(frame), now_ms, notify) == b""

    with pytest.raises(ValueError, match="GATT operation"):
        write("6e02010071", 0)
    with pytest.raises(ValueError, match="GATT operation"):
        receiver.respond("subscribe", _W1_TX, b"", 0, notify)
    receiver.respond("subscribe", _W1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="ExitLimit"):
        write("6e08010178", 0)
    write("6e02010071", 0)
    # Without alarms the app asks for the menus at once, and never sets the clock.
    with pytest.raises(ValueError, match="product-menu query"):
        write("6e200c0802016aea3638fb62", 100)
    for at, query in zip((300, 600, 900), ("6e08010178", "6e0a000179", "6e15010185"), strict=True):
        write(query, at)
    assert [(uuid, data.hex()) for uuid, data in replies] == [(_W1_RX, frame) for frame in _MENU]

    with pytest.raises(ValueError, match="checksum"):
        write("6e01012493", 1000)  # Right-side head command carrying the left-side checksum.
    write("6e01012494", 1000)
    write("6e01006edd", 1100)  # Left STOP must leave the right motor moving.
    with pytest.raises(ValueError, match="same-side STOP"):
        receiver.respond("before", "-", b"", 1200, notify)
    write("6e01016ede", 1200)
    receiver.respond("before", "-", b"", 1200, notify)
    # Synthetic position1 advances from 20 to 22 degrees during right-side motion.
    assert replies[-1] == (_W1_RX, bytes.fromhex("6e200a010302010016b5"))


def test_nordic_accepts_compact_motion_and_rejects_the_w1_encoding() -> None:
    receiver = _receiver(_RFRN)

    def discard(_uuid: str, _data: bytes) -> None:
        pass

    receiver.respond("subscribe", _NORDIC_RX, b"", 0, discard)
    receiver.respond("write", _NORDIC_TX, b"\x00", 0, discard)
    # Exact timestamp/calendar vectors from the accepted report, including UTC-5.
    with pytest.raises(ValueError, match="timestamp then calendar"):
        receiver.respond(
            "write", _NORDIC_TX, bytes.fromhex("6e200d080301380b030e1e0019"), 100, discard
        )
    startup = ("6e200c0802016aea3638fb62", "6e200d080301380b030e1e0019", "01", "01", "01")
    for tick, frame in enumerate(startup, 1):
        receiver.respond("write", _NORDIC_TX, bytes.fromhex(frame), tick * 100, discard)
    with pytest.raises(ValueError, match="command frame"):
        receiver.respond("write", _NORDIC_TX, bytes.fromhex("6e01002493"), 600, discard)
    receiver.respond("write", _NORDIC_TX, bytes.fromhex("24"), 600, discard)
    receiver.respond("write", _NORDIC_TX, bytes.fromhex("6e"), 700, discard)
    receiver.respond("before", "-", b"", 700, discard)


@pytest.mark.parametrize(("sid", "response"), [("hjbed", False), ("hjbed:props_write", True)])
@pytest.mark.parametrize("instant", [0, 1])
def test_w1_write_properties_clock_and_renewed_holds(
    sid: str, response: bool, instant: int
) -> None:
    case, stream = _capture(sid, instant)
    wire_store.require_full(case)
    info = case["info"]
    commands = {**case["commands"], **info["second"]["commands"]} if instant else case["commands"]
    assert info["time_controls"] == ["clock"]
    assert not wire_contract.missing_time_controls(case)
    assert _writes(stream, "connect") == [
        "6e02010071",
        "6e08010178",
        "6e0a000179",
        "6e15010185",
    ]
    assert [(op.command, op.characteristic) for op in stream.operations if op.kind == "notify"] == [
        ("connect", _W1_RX),
        *([("reconnect:fault:link_loss", _W1_RX)] if sid == "hjbed" else []),
    ]
    assert all(
        op.characteristic == _W1_TX and op.kind is response
        for op in stream.operations
        if isinstance(op.kind, bool)
    )
    assert [row[4] for row in stream.device[:3]] == _MENU
    assert _writes(stream, "sync_clock") == list(
        (
            ("6e200c080201695735e2007c", "6e200d080301380102030506f0"),
            ("6e200c0802016a57ef2d0587", "6e200d08030138071002143945"),
        )[instant]
    )
    assert _writes(stream, "memory_recall_1") == ["6e01002e9d"] * 10
    assert _writes(stream, "memory_program_1") == ["6e01002b9a"]
    assert _writes(stream, "cover:hjbed_lumber_open")[0] == "6e01003fae"
    assert _writes(stream, "cover:hjbed_lumber_close")[0] == "6e010040af"
    assert _writes(stream, "cover:hjbed_pillow_open")[0] == "6e010041b0"
    assert _writes(stream, "cover:hjbed_pillow_close")[0] == "6e010042b1"
    assert _writes(stream, "button:hjbed_music_next_song") == ["6e0100d342"]
    assert _writes(stream, "button:hjbed_music_previous_song") == ["6e0100d241"]
    assert "6e200903010200019e" in [row[4] for row in stream.device]
    assert any(
        row[3] == "hjbed_events" and row[4].get("deviceWhiteLedStatusEvent") is True
        for row in stream.published
    )
    assert commands["alarm:repeat_unavailable"]["intended"].startswith("BJRN")
    assert _writes(stream, "alarm:repeat_unavailable") == []
    _verify_leases(commands, stream, "6e01002493", "6e01006edd")


def _verify_leases(commands: dict, stream: wire_contract.Timeline, up: str, stop: str) -> None:
    for ending, ended, refreshes, release_ms in (
        ("expire", 2000, 19, (2000,)),
        # Explicit scheduler STOP sends a STOP after the held gesture releases.
        ("stop", 1375, 13, (1400, 1500)),
    ):
        name = f"lease:{ending}"
        row = commands[name]
        assert row["call"]["renew_after_ms"] == 800
        assert (row["ended_ms"], row["before_release"]) == (ended, refreshes)
        assert [
            (op.at_ms - row["at_ms"], op.payload.hex())
            for op in stream.operations
            if op.command == name
        ] == [
            *((i * 100, up) for i in range(1, refreshes + 1)),
            *((offset, stop) for offset in release_ms),
        ]
        angles = [
            payload[_ANGLE][0]["angle"]
            for at, _, kind, key, payload in stream.published
            if row["at_ms"] < at <= row["at_ms"] + release_ms[0] + 7
            and kind == "state"
            and key == "hjbed_events"
            and _ANGLE in payload
        ]
        assert angles == sorted(angles)
        assert len(set(angles)) > 1


@pytest.mark.parametrize("instant", [0, 1])
def test_wwr_only_refuses_with_all_original_probes(instant: int) -> None:
    case, stream = _capture(_WWR, instant)
    wire_store.require_full(case)
    commands = case["commands"]
    assert len(commands) == 77
    assert not stream.operations
    assert not stream.device
    assert all(row["intended"] for row in commands.values() if row["status"] == "error")
    assert commands["connect"]["call"]["refusal"] == {
        "error": "ValueError",
        "detail": "HJBed requires its writable and notification characteristics",
    }
    assert commands["head_up"]["detail"] == "The HJBed BLE session changed"
    assert [row[4] for row in stream.published if row[3] == "hjbed_layout"] == ["Normal", "Motion"]


@pytest.mark.parametrize("instant", [0, 1])
def test_interrupted_second_refresh_and_fresh_subscription(instant: int) -> None:
    case, stream = _capture("hjbed", instant)
    info = case["info"]
    commands = {**case["commands"], **info["second"]["commands"]} if instant else case["commands"]
    fault = commands["fault:link_loss"]
    assert fault["elapsed_ms"] == 300
    assert fault["error"] == "ConnectionError" and fault["intended"]
    assert _writes(stream, "fault:link_loss") == ["6e01002493"] * 2
    assert [row for row in stream.device if row[2] == "disconnect"] == [
        [fault["at_ms"] + 203, "before:fault:link_loss", "disconnect", "-", "", "link_loss"],
    ]
    (interrupted,) = (
        info["second"].get("interrupted_writes", info["interrupted_writes"])
        if instant
        else info["interrupted_writes"]
    )
    write_index, observed_ms = interrupted
    assert stream.operations[write_index - 1].command == "fault:link_loss"
    assert observed_ms == fault["at_ms"] + 207
    reconnect = commands["reconnect:fault:link_loss"]
    assert reconnect["handles"] == [[258, _W1_TX], [259, _W1_RX]]
    fresh_subscription = [row[4] for row in stream.device if row[2] == "notify" and row[-1] == 1]
    assert fresh_subscription[:3] == _MENU
    assert fresh_subscription[3:] and all(
        frame.startswith("6e200a010302") for frame in fresh_subscription[3:]
    )
    assert _writes(stream, "fault:after_reconnect") == ["6e01002493"] * 10 + ["6e01006edd"]


@pytest.mark.parametrize("instant", [0, 1])
def test_nordic_rfrn_alarm_programming_and_readback(instant: int) -> None:
    case, stream = _capture(_RFRN, instant)
    wire_store.require_full(case)
    info = case["info"]
    commands = {**case["commands"], **info["second"]["commands"]} if instant else case["commands"]
    assert info["time_controls"] == ["clock", "alarm"]
    assert not wire_contract.missing_time_controls(case)
    assert stream.operations[0].characteristic == _NORDIC_RX
    assert all(op.characteristic == _NORDIC_TX and op.kind is True for op in stream.operations[1:])
    assert _writes(stream, "connect") == ["00", *_CLOCK[instant], "01", "01", "01"]
    assert _writes(stream, "sync_clock") == list(
        (
            ("6e200c080201695735cc0066", "6e200d08030138010203042c15"),
            ("6e200c0802016a57ef170571", "6e200d0803013807100214232f"),
        )[instant]
    )
    assert _writes(stream, "alarm:repeat_set") == ["6e200d0501010100071e2efff5"]
    assert (
        _writes(stream, "alarm:repeat_query")
        == _writes(stream, "alarm:repeat_empty")
        == ["6e2008050100009c"]
    )
    assert _writes(stream, "alarm:repeat_delete") == ["6e2008050201019f"]
    assert commands["alarm:single_unavailable"]["intended"].startswith("FlexxLink")
    assert _writes(stream, "alarm:single_unavailable") == []
    (reply,) = [row for row in stream.device if row[4].startswith("6e200d050102")]
    assert reply[3:5] == [_NORDIC_RX, _ALARM_REPORT]
    assert stream.operations[reply[1] - 1].command == "alarm:repeat_query"
    records = [row[4] for row in stream.published if row[3] == "hjbed_alarms"]
    assert [
        {"number": 1, "kind": 0, "hour": 7, "minute": 30, "code": 46, "repeat": 255, "data": []}
    ] in records
    assert records[-1] == []
    _verify_leases(commands, stream, "24", "6e")


def test_full_rejects_a_second_instant_alarm_without_delivery() -> None:
    case, _ = _capture(_RFRN, 0)
    row = case["commands"]["alarm:repeat_set"]
    case["info"]["second"]["commands"]["alarm:repeat_set"] = {
        **row,
        "writes": [],
        "status": "no_writes",
    }
    assert wire_contract.missing_time_controls(case) == {"alarm"}
    with pytest.raises(ValueError, match=r"missing time control writes: \['alarm'\]"):
        wire_store.require_full(case)


def test_replay_rejects_a_changed_alarm_report() -> None:
    snapshot = wire_store.load(family="hjbed")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_RFRN], require_full=True)) == {}
        events = snapshot["scenarios"][_RFRN]["info"]["device"]
        reply = next(event for event in events if event[4] == _ALARM_REPORT)
        reply[4] = "6e200d0501020100071f2efff7"  # 07:31 with a valid checksum.
        failure = runner.run(wire_snapshot.replay(snapshot, [_RFRN], require_full=True))
        assert "published" in failure[_RFRN]
