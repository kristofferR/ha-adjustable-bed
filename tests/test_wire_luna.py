"""Luna 1.0.12 (1001203), A133 P1–P7, corrected fixtures and timing addendum."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.luna import _Luna, build

_BASE = "yuanfang_luna"
_BT = "-0000-1000-8000-00805f9b34fb"
_FFE1 = "0000ffe1" + _BT
_FFF1 = "0000fff1" + _BT
_SINO = "00010203-0405-0607-0809-0a0b0c0d080a"
_OKIN_SERVICE = "5a020001-c591-e131-0eb8-a30e24fe1275"
_OKIN_TX = "5a020002-c591-e131-0eb8-a30e24fe1275"
_OKIN_RX = "5a020003-c591-e131-0eb8-a30e24fe1275"
_MM_TX = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
_MM_RX = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
_V = {
    row["id"].removeprefix("A133-"): bytes.fromhex(row["expected_bytes"])
    for row in json.loads((Path(__file__).parent / "fixtures/luna_vectors.json").read_bytes())
}


def _control(service: int, prop: int, value: int | str) -> bytes:
    return (
        b'{"method":"control","clientToken":"","params":[{"siid":'
        + f'{service},"piid":{prop},"value":{json.dumps(value)}'.encode()
        + b"}]}\r\n"
    )


class _Run(NamedTuple):
    rows: dict
    trace: wire_contract.Timeline
    info: dict

    def writes(self, name: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - self.rows[name].get("at_ms", 0), op.payload)
            for op in self.trace.operations
            if op.command == name and isinstance(op.kind, bool)
        ]

    def notifications(self, name: str) -> list[tuple[int, list]]:
        return [
            (i, event)
            for i, event in enumerate(self.trace.device, 1)
            if event[2] == "notify" and self.trace.operations[event[1] - 1].command == name
        ]

    def published(self, source: int, category: str) -> dict:
        return {
            key: value
            for at, index, kind, key, value in self.trace.published
            if index == source and kind == category and at == self.trace.device[source - 1][0]
        }


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="luna")


def _run(snapshot: wire_store.Snapshot, suffix: str, instant: int) -> _Run:
    case = snapshot["scenarios"][_BASE + suffix]
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    return _Run(rows, wire_contract.timeline(case, snapshot["chars"], instant), info)


def _route(suffix: str) -> Route:
    sc, layout = wire_inputs.case(_BASE + suffix)
    return Route(_BASE, sc.protocol_variant, "renamed", layout, sc.entry_data, sc.receiver_options)


def _model(suffix: str) -> _Luna:
    recipe = build(_route(suffix))
    assert recipe and isinstance(recipe.bed, _Luna)
    return recipe.bed


def test_endpoint_selection_uses_the_selected_product_service_and_live_roles() -> None:
    route = _route(":okin_two")
    assert build(route)
    with pytest.raises(ValueError, match="wrong Luna service"):
        _model(":okin_two").respond_gatt("subscribe", "other", _OKIN_RX, b"", 0, lambda *_: None)
    del route.layout["service_scoped"]
    assert not build(route)
    assert not build(replace(_route(":aidi"), variant="okin"))
    assert not build(replace(_route(":jinyatu"), bed_type="other"))

    # P4's first property match wins even when the exact UUID follows it.
    route = _route("")
    route.layout["services"][_OKIN_SERVICE].insert(0, "first")
    route.layout["properties"]["first"] = ["notify", "write"]
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, _Luna)
    assert recipe.bed.endpoint[1:] == ("first", "first")

    route = _route(":aidi")
    route.layout["properties"] = {"*": ["write", "notify"]}
    assert build(route)
    route.layout["properties"][_FFE1] = []
    assert not build(route)

    # The two FFF0 products diverge on both selection and subscription.
    route = _route(":jinyatu")
    route.layout["services"]["0000fff0" + _BT].insert(0, "fallback")
    route.layout["properties"]["fallback"] = ["write"]
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, _Luna) and recipe.bed.endpoint.tx == _FFF1
    recipe = build(replace(route, variant="xiaomeng"))
    assert recipe and isinstance(recipe.bed, _Luna)
    assert recipe.bed.endpoint[1:] == ("fallback", _FFF1)
    route.layout["properties"][_FFF1] = []
    assert not build(route)
    recipe = build(replace(route, variant="xiaomeng"))
    assert recipe and isinstance(recipe.bed, _Luna)
    assert recipe.bed.endpoint.rx is None
    recipe.bed.respond(
        "write", "fallback", _V["P7-17"], 1500, lambda *_: pytest.fail("no notifier")
    )


def test_luna_rejections_are_specific_to_the_product_and_action() -> None:
    mattress = _model(":sino_mattress")
    frame = _model(":sino_frame")
    detail = "Contract Test Bed does not support Motor movement."
    assert mattress.intended("legs_down", "ServiceValidationError", detail, declared=False)
    assert not frame.intended("legs_down", "ServiceValidationError", detail, declared=False)
    assert not mattress.intended("legs_down", "ServiceValidationError", detail, declared=True)
    assert not mattress.intended("legs_down", "ServiceValidationError", "stale", declared=False)
    assert not mattress.intended("legs_down", "TimeoutError", detail, declared=False)
    assert not mattress.intended("preset_flat", "ServiceValidationError", detail, declared=False)
    preset = "Contract Test Bed does not support Preset."
    assert _model(":jinyatu").intended(
        "preset_reading", "ServiceValidationError", preset, declared=False
    )
    assert not _model(":xiaomeng").intended(
        "preset_reading", "ServiceValidationError", preset, declared=False
    )


async def test_held_edges_cannot_be_hidden_by_a_later_command() -> None:
    aidi = _model(":aidi")
    incoming: list[bytes] = []

    def notify(uuid: str, payload: bytes) -> None:
        assert uuid == _FFE1
        incoming.append(payload)

    with pytest.raises(ValueError, match="subscription"):
        aidi.respond("write", _FFE1, _V["P1-03"], 0, notify)
    aidi.respond("subscribe", _FFE1, b"", 0, notify)
    aidi.respond("write", _FFE1, _V["P1-03"], 120, notify)
    with pytest.raises(ValueError, match="without neutral"):
        aidi.respond("before", "-", b"", 200, notify)
    with pytest.raises(ValueError, match="before release"):
        aidi.respond("write", _FFE1, _V["P1-10"], 210, notify)
    aidi.respond("write", _FFE1, _V["P1-09"], 340, notify)
    with pytest.raises(ValueError, match="420 ms"):
        aidi.respond("write", _FFE1, _V["P1-16"], 760, notify)
    aidi.respond("write", _FFE1, _V["P1-16"], 767, notify)
    assert incoming[0][9:17] == bytes.fromhex("0c221a0535aa3535")
    with pytest.raises(ValueError, match="invalid AiDi"):
        aidi.respond("write", _FFE1, _V["P1-22"][:-1] + b"\x00", 770, notify)

    text = _model(":xiaomeng")

    def send(data: bytes, at: int) -> None:
        text.respond("write", _FFF1, data, at, lambda *_: None)

    text.respond("subscribe", _FFF1, b"", 0, lambda *_: None)
    send(_V["P7-17"], 1500)
    send(_V["P7-03"], 1700)
    with pytest.raises(ValueError, match="before release"):
        send(_V["P7-02"], 1800)
    with pytest.raises(ValueError, match="missing matching release"):
        text.respond("before", "-", b"", 1900, lambda *_: None)
    send(_V["P7-04"], 1950)


def test_sino_splits_messages_and_keeps_axis_and_mattress_commands_separate() -> None:
    frame = _model(":sino_frame")
    mattress = _model(":sino_mattress")
    unheated = build(replace(_route(":sino_mattress"), receiver_options={}))
    assert unheated and isinstance(unheated.bed, _Luna)
    replies: list[bytes] = []

    def notify(uuid: str, packet: bytes) -> None:
        assert uuid == _SINO
        replies.append(packet)

    def write(bed: _Luna, data: bytes) -> None:
        bed.respond("write", _SINO, data, 1000, notify)

    for bed, service, clock in ((frame, 8, 3), (mattress, 9, 2), (unheated.bed, 9, 2)):
        bed.respond("subscribe", _SINO, b"", 0, notify)
        write(bed, _control(service, 4, 80))
        write(bed, _control(service, clock, 1700000000))
    write(frame, _V["P5-02"])
    with pytest.raises(ValueError, match="wrong Sino axis"):
        write(frame, _V["P5-06"])
    with pytest.raises(ValueError, match="missing Sino axis"):
        frame.respond("before", "-", b"", 1000, notify)
    write(frame, _V["P5-05"])
    write(frame, _V["P5-11"][:20])
    assert not replies
    write(frame, _V["P5-11"][20:])
    assert replies == [_V["P5-15"]]
    with pytest.raises(ValueError, match="frame command"):
        write(frame, _V["P6-01"])
    with pytest.raises(ValueError, match="mattress control"):
        write(mattress, _V["P5-02"])
    with pytest.raises(ValueError, match="mattress control"):
        write(unheated.bed, _V["P6-02"])
    with pytest.raises(ValueError, match="alarm"):
        write(mattress, _control(8, 6, "02a2181e02"))
    write(mattress, _control(8, 6, "00a2071e02"))
    write(mattress, b'{"method":"get_status","clientToken":"","params":[{"siid":8,"piid":6}]}\r\n')
    assert json.loads(replies[-1])["params"] == [
        {"siid": 8, "piid": 6, "value": "00a2071e02", "code": 0}
    ]
    write(mattress, _control(6, 4, 3))
    with pytest.raises(ValueError, match="pattern"):
        write(mattress, _control(6, 3, 5))
    write(mattress, _control(6, 6, 5))


def test_meimeng_crc_and_partial_encrypted_pressures() -> None:
    bed = _model(":meimeng")
    replies: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _MM_RX
        replies.append(data)

    bed.respond("subscribe", _MM_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="before status"):
        bed.respond("write", _MM_TX, _V["P3-03"], 150, notify)
    with pytest.raises(ValueError, match="CRC"):
        bed.respond("write", _MM_TX, _V["P3-01"][:-1] + b"\x00", 300, notify)
    bed.respond("write", _MM_TX, _V["P3-01"], 500, notify)
    bed.respond("write", _MM_TX, _V["P3-07"][:20], 650, notify)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 670, notify)
    bed.respond("write", _MM_TX, _V["P3-07"][20:], 687, notify)
    bed.respond("write", _MM_TX, _V["P3-03"], 850, notify)
    bed.respond("write", _MM_TX, _V["P3-01"], 1010, notify)
    assert [data[4:12] for data in replies] == [
        bytes.fromhex("0437010004410000"),
        bytes.fromhex("0437010004410100"),
    ]
    with pytest.raises(ValueError, match="unknown Meimeng"):
        # The selected UI uses side-specific 104/105 for snore, not catalog 137.
        bed.respond("write", _MM_TX, _V["P3-05"], 1200, notify)


@pytest.mark.parametrize("instant", (0, 1))
def test_sessions_use_their_own_roles_response_modes_and_heartbeats(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for suffix, tx, rx, heartbeat in (
        (":aidi", _FFE1, _FFE1, "P1-20"),
        (":jinyatu", _FFF1, _FFF1, "P2-16"),
        (":meimeng", _MM_TX, _MM_RX, "P3-01"),
        ("", _OKIN_TX, _OKIN_RX, "P4-02"),
        (":okin_two", _OKIN_TX, _OKIN_RX, "P4-02"),
        (":sino_frame", _SINO, _SINO, "P6-05"),
        (":sino_mattress", _SINO, _SINO, "P6-05"),
        (":xiaomeng", _FFF1, _FFF1, "P7-17"),
    ):
        run = _run(snapshot, suffix, instant)
        trace = run.trace
        assert run.info["receiver"] == "model" and not run.info.get("gaps")
        assert not run.info.get("interrupted_writes")
        assert trace.operations[0] == (0, "connect", rx, "notify", b"")
        assert trace.operations[-1][1:] == ("session:unsubscribe", rx, "unnotify", b"")
        for op in trace.operations:
            if isinstance(op.kind, bool):
                assert op.characteristic == tx and op.kind is (tx != _OKIN_TX)
            else:
                assert op.kind in ("notify", "unnotify") and op.characteristic == rx
        assert all(event[3] == rx for event in trace.device if event[2] == "notify")
        assert {packet for _, packet in run.writes("background")} == {_V[heartbeat]}
        if suffix != ":aidi":
            assert not any(p[2] == "position" for p in trace.published)
        if suffix == ":okin_two":
            assert run.info["gatt_services"] == {
                str(i): _OKIN_SERVICE for i in range(1, len(trace.operations) + 1)
            }
        expected = {
            "sino_mattress": ["clock", "alarm"],
            "sino_frame": ["clock"],
            "meimeng": ["clock"],
        }
        assert run.info["time_controls"] == expected.get(run.info["setup"]["protocol_variant"], [])
        for name, row in run.rows.items():
            if row["status"] == "error" and name != "fault:link_loss":
                assert (
                    row["intended"]
                    and row["error"] == "ServiceValidationError"
                    and not run.writes(name)
                )


@pytest.mark.parametrize("instant", (0, 1))
def test_renewed_frame_holds_press_refresh_and_release(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    # The first streaming deadline is measured from submission, then from
    # completion. A queued release waits the route's normal transaction delay.
    for suffix, press, times, release, delay in (
        (":aidi", _V["P1-04"], [120], _V["P1-09"], 120),
        (":jinyatu", _V["P2-02"], [120, 520, 927, 1334, 1741], None, 120),
        ("", bytes.fromhex("55710000010403688383"), [120, 620, 1127, 1634], _V["P4-17"], 120),
        (
            ":okin_two",
            _V["P4-14"],
            [120, 620, 1127, 1634],
            bytes.fromhex("550800000103028383"),
            120,
        ),
        (":sino_frame", _V["P5-02"], [400], _V["P5-05"], 400),
        (":xiaomeng", _V["P7-03"], [0, 400, 807, 1214, 1621], _V["P7-04"], 0),
    ):
        run = _run(snapshot, suffix, instant)
        for name, deadline in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = run.rows[name]
            call = row["call"]
            assert call["duration_ms"] == 1200 and call["renew_after_ms"] == 800
            assert call["mode"] == ("latched" if len(times) == 1 else "stream")
            assert call["move"]["duration_ms"] == (10000 if len(times) == 1 else 30000)
            assert row["ended_ms"] == deadline
            held = [(ms, press) for ms in times if ms < deadline]
            assert row["before_release"] == len(held)
            assert run.writes(name) == held + ([(deadline + delay, release)] if release else [])


@pytest.mark.parametrize("instant", (0, 1))
def test_aidi_moving_feedback_delayed_query_and_favorite(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    run = _run(snapshot, ":aidi", instant)
    assert run.info["setup"]["environment"]["disable_angle_sensing"] is False
    for name, start in (("lease:expire", 40), ("lease:stop", 30)):
        row = run.rows[name]
        notices = run.notifications(name)
        assert [event[0] - row["at_ms"] for _, event in notices] == [127, 527, 1127]
        for (i, event), back in zip(notices, (start, start - 2, start - 5), strict=True):
            op = run.trace.operations[event[1] - 1]
            assert (
                op.payload == _V["P1-04"]
                and op.at_ms + 7 <= event[0] < row["at_ms"] + row["ended_ms"]
            )
            packet = bytes.fromhex(event[4])
            assert packet[:8] == bytes.fromhex("ffffffff01001814")
            assert packet[10:12] == bytes((back, 27)) and packet[14:16] == b"\x55\x35"
            assert int.from_bytes(packet[18:], "little") == sum(packet[:18])
            assert run.published(i, "position") == {"back": back, "legs": 27}

    for name, vector in (
        ("memory_program_1", "P1-16"),
        ("memory_recall_1", "P1-17"),
        ("angle:save", "P1-18"),
        ("angle:recall", "P1-19"),
    ):
        assert run.writes(name) == [(120, _V["P1-09"]), (547, _V[vector])]
    assert run.writes("angle:low") == [
        (120, bytes.fromhex("ffffffff0100161464021900000000000000a604")),
        (2747, _V["P1-21"]),
    ]
    assert run.writes("angle:flat") == [
        (ms, bytes.fromhex("ffffffff01001614550200000000000000007e04")) for ms in (120, 847)
    ] + [(ms, bytes.fromhex("ffffffff01001614550300000000000000007f04")) for ms in (2174, 4101)]
    for name, back, legs, motor in (
        ("read_positions", 60, 19, 0x35),
        ("position_back_30", 34, 19, 0x55),
        ("angle:after_hold", 23, 27, 0x35),
        ("angle:high", 51, 27, 0xAA),
        ("angle:settled", 60, 27, 0x35),
        ("angle:flat_report", 0, 0, 0x35),
        ("angle:recalled_report", 60, 27, 0x35),
    ):
        ((index, event),) = run.notifications(name)
        query = run.trace.operations[event[1] - 1]
        assert query.payload == _V["P1-21"] and query.at_ms + 7 == event[0]
        assert bytes.fromhex(event[4])[14] == motor
        assert run.published(index, "position") == {"back": back, "legs": legs}


@pytest.mark.parametrize("instant", (0, 1))
def test_okin_negotiates_width_and_releases_at_600_ms(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for suffix, width, response, up, neutral in (
        ("", 3, "5503000081020003", bytes.fromhex("558e0000010403858383"), _V["P4-17"]),
        (":okin_two", 2, "5502000081020200", _V["P4-13"], bytes.fromhex("550800000103028383")),
    ):
        run = _run(snapshot, suffix, instant)
        assert run.writes("connect") == [(120, _V["P4-01"]), (447, _V["P4-02"]), (724, _V["P4-03"])]
        assert run.trace.device == [
            [127, 2, "notify", _OKIN_RX, response, 0],
            [731, 4, "notify", _OKIN_RX, _V["P4-18"].hex(), 0],
        ]
        assert run.published(1, "diagnostic") == {"motor_count": width}
        assert run.published(2, "state") == {"under_bed_lights_on": True}
        for slot in (1, 2):
            assert run.writes(f"memory_recall_{slot}") == [(120, _V[f"P4-{slot + 8:02d}"])]
            assert run.writes(f"memory_program_{slot}") == [(120, _V[f"P4-{slot + 10}"])]
        assert run.rows["gesture:short"]["call"]["duration_ms"] == 599
        assert run.rows["gesture:long"]["call"]["duration_ms"] == 600
        presses = [(120, up), (620, up)]
        assert run.writes("gesture:short") == presses
        assert run.writes("gesture:long") == [*presses, (840, neutral)]


def test_okin_wrong_width_and_idle_after_short_press() -> None:
    bed = _model(":okin_two")
    bed.respond("subscribe", _OKIN_RX, b"", 0, lambda *_: None)

    def send(at: int, data: bytes) -> None:
        bed.respond("write", _OKIN_TX, data, at, lambda *_: None)

    for at, key in ((127, "P4-01"), (454, "P4-02"), (731, "P4-03")):
        send(at, _V[key])
    with pytest.raises(ValueError, match="unavailable"):
        send(850, _V["P4-17"])
    send(1007, _V["P4-13"])
    send(1507, _V["P4-13"])
    with pytest.raises(ValueError, match="before gesture completion"):
        send(1590, _V["P4-04"])
    # A 599 ms hold starting at 1000 ms needs no neutral, even after an idle gap.
    bed.respond("before", "-", b"", 1600, lambda *_: None)
    send(1607, _V["P4-04"])


@pytest.mark.parametrize("instant", (0, 1))
def test_jinyatu_duration_preamble_and_separate_lowering_worker(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    run = _run(snapshot, ":jinyatu", instant)
    assert run.writes("connect") == [(120, _V["P2-14"]), (247, _V["P2-15"])]
    assert run.trace.device == [[127, 2, "notify", _FFF1, _V["P2-18"].hex(), 0]]
    assert run.published(1, "diagnostic") == {"reply_e0": "010203"}
    assert run.writes("duration:lullaby") == [(120, bytes.fromhex("eebffa00710f0003270d0a"))]
    assert run.writes("number:luna_zero_g_minutes=60") == [
        (120, bytes.fromhex("eebffa00753c0003580d0a"))
    ]
    assert run.writes("duration:zero_g") == [
        (120, _V["P2-17"]),
        (247, _V["P2-17"]),
        (374, _V["P2-11"]),
    ]
    assert run.writes("preset_tv") == [(120, _V["P2-07"])]
    assert not run.writes("stop_all")
    assert run.writes("duration:cancel") == [(120, _V["P2-01"]), (520, _V["P2-01"])]
    assert run.writes("stop_after_flat") == [
        (120, _V["P2-06"]), (247, _V["P2-01"]), (647, _V["P2-01"]),
    ]
    # Floating-point 400 ms ticks put the virtual 30 s tick just before the
    # deadline. This capture includes an extra queued pair at that boundary.
    assert run.writes("button:luna_stop_and_reset") == [
        (tick + offset, _V[key])
        for tick in range(0, 30_001, 400)
        for offset, key in ((120, "P2-02"), (247, "P2-04"))
    ]


@pytest.mark.parametrize("instant", (0, 1))
def test_xiaomeng_cradle_exit_then_link_loss_between_refreshes(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    run = _run(snapshot, ":xiaomeng", instant)
    assert run.writes("button:luna_cradle") == [(0, _V["P7-15"])]
    assert run.writes("stop_after_flat")[1:] == [
        (7, bytes.fromhex("7365746b65793d303430302c30310d0a")),
        (407, bytes.fromhex("7365746b65793d303430302c30310d0a")),
        (414, bytes.fromhex("7365746b65793d303430302c30300d0a")),
    ]
    assert run.writes("cradle:exit") == [(0, _V["P7-09"]), (20007, _V["P7-16"])]
    failed = run.rows["fault:link_loss"]
    assert failed["error"] == "BedNotConnectedError" and failed["intended"]
    assert failed["elapsed_ms"] == 807 < failed["call"]["duration_ms"]
    assert run.writes("fault:link_loss") == [(0, _V["P7-03"]), (400, _V["P7-03"])]
    assert run.trace.device[1] == [
        failed["at_ms"] + 600,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert run.rows["reconnect:fault:link_loss"]["handles"] == [[258, _FFF1]]
    for subscription, name in enumerate(("connect", "reconnect:fault:link_loss")):
        assert run.writes(name) == [(1500, _V["P7-17"])]
        ((index, event),) = run.notifications(name)
        assert event[0] == run.rows[name].get("at_ms", 0) + 1507 and event[5] == subscription
        assert bytes.fromhex(event[4]) == b"MAC=02:00:00:00:00:01\r\n"
        assert run.published(index, "diagnostic") == {"identity_received": True}
    assert run.writes("after_reconnect:legs") == [
        (0, _V["P7-05"]),
        (400, _V["P7-05"]),
        (750, _V["P7-06"]),
    ]


@pytest.mark.parametrize("instant", (0, 1))
def test_finite_mattress_controls_finish_the_inflight_write(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for suffix, delay, key, value, packet in (
        (
            ":meimeng",
            150,
            "luna_right_mode",
            "off",
            bytes.fromhex("aa10159a1e985f1df8f16ea7345babdb3ae95b8976"),
        ),
        (":sino_mattress", 200, "luna_left_mode", "smart", _control(6, 1, 1)),
    ):
        run = _run(snapshot, suffix, instant)
        assert run.info["no_lease"]
        for name, offset in (("lease:expire", 5), ("lease:stop", 3)):
            row = run.rows[name]
            assert row["call"]["mode"] == "finite_probe" and row["before_release"] == 1
            assert row["ended_ms"] == delay + offset
            assert run.writes(name) == [(delay, packet)]
            assert any(
                at == row["at_ms"] + delay + 7 and fields == ["state", key, value]
                for at, _, *fields in run.trace.published
            )


_EPOCHS = (1767323045, 1784147696)


@pytest.mark.parametrize("instant", (0, 1))
def test_meimeng_encrypted_clock_and_pressure_readback(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    run = _run(snapshot, ":meimeng", instant)
    ((at, clock),) = run.writes("sync_clock")
    assert at == 150 and run.writes("connect") == [(150, _V["P3-01"]), (307, clock)]
    assert clock[:3] == b"\xaa\x10\x15"
    decrypt = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB()).decryptor()
    assert (
        decrypt.update(clock[3:-2]) + decrypt.finalize()
        == b"\x07\x06\x12" + _EPOCHS[instant].to_bytes(4, "big") + b"\x09" * 9
    )
    assert run.writes("select:luna_left_mode=smart") == [(150, _V["P3-03"])]
    assert run.writes("select:luna_right_mode=manual") == [(150, _V["P3-04"])]
    assert run.writes("firmness:left_legs") == [(150, _V["P3-07"])]
    for source, mode, level in (("connect", "manual", 40), ("background", "off", 100)):
        ((index, event),) = run.notifications(source)
        req = run.trace.operations[event[1] - 1]
        assert req.payload == _V["P3-01"] and event[0] == req.at_ms + 7
        state = run.published(index, "state")
        assert state["luna_left_presence"] is True and state["luna_right_presence"] is False
        assert state["luna_left_mode"] == state["luna_right_mode"] == mode
        assert state["luna_left_legs_firmness"] == 40
        assert state["luna_right_legs_firmness"] == state["luna_left_hip_firmness"] == level


@pytest.mark.parametrize("instant", (0, 1))
def test_sino_zone_and_epoch_pairs(snapshot: wire_store.Snapshot, instant: int) -> None:
    for suffix, delay, service, prop, elapsed in (
        (":sino_frame", 400, 8, 3, 16),
        (":sino_mattress", 200, 9, 2, 5),
    ):
        run = _run(snapshot, suffix, instant)
        for name, seconds in (("connect", 0), ("sync_clock", elapsed)):
            assert run.writes(name)[:2] == [
                (delay, _control(service, 4, 80)),
                (delay * 2 + 7, _control(service, prop, _EPOCHS[instant] + seconds)),
            ]


@pytest.mark.parametrize("instant", (0, 1))
def test_sino_frame_target_acknowledgments(snapshot: wire_store.Snapshot, instant: int) -> None:
    run = _run(snapshot, ":sino_frame", instant)
    assert run.writes("connect")[2:] == [(1214, _V["P5-13"])]
    assert run.published(1, "diagnostic") == {"fault": 0, "mode": 4}
    name = "button:luna_pregnancy"
    assert run.writes(name) == [(400, _V["P5-11"]), (807, _V["P5-12"])]
    assert run.writes("target:ack") == [(400, _V["P5-11"])]
    assert run.writes("stop_after_flat")[1:] == [(807, _control(11, 1, 1)), (1014, _V["P5-05"])]
    for (index, event), (axis, prop, value) in zip(
        run.notifications(name) + run.notifications("target:ack"),
        (("back", 1, 42), ("legs", 3, 50), ("back", 1, 42)),
        strict=True,
    ):
        op = run.trace.operations[event[1] - 1]
        assert op.payload == _control(10, prop, value) and event[0] == op.at_ms + 7
        if axis == "back":
            assert bytes.fromhex(event[4]) == _V["P5-15"]
        assert run.published(index, "state") == {f"luna_{axis}_target": value}


@pytest.mark.parametrize("instant", (0, 1))
def test_sino_mattress_startup_side_patterns_and_local_alarm(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    run = _run(snapshot, ":sino_mattress", instant)
    queries = run.writes("connect")[2:]
    assert [at for at, _ in queries] == [614 + i * 207 for i in range(23)]
    fields = [(s, p) for s, size in ((7, 4), (3, 8), (4, 8), (5, 12)) for p in range(1, size + 1)]
    fields += [(6, p) for p in (1, 4, 7, 8)] + [(8, p) for p in range(1, 11)]
    for (_, query), pair in zip(queries, zip(fields[::2], fields[1::2], strict=True), strict=True):
        assert json.loads(query) == {
            "method": "get_status",
            "clientToken": "",
            "params": [{"siid": s, "piid": p} for s, p in pair],
        }
    assert run.trace.device[0][:4] == [621, 4, "notify", _SINO]
    assert run.published(1, "state") == {
        "luna_left_mattress_temperature": 34,
        "luna_right_mattress_temperature": 32,
    }
    assert run.writes("heat:right") == [(200, _V["P6-02"])]
    assert run.writes("firmness:left_waist") == [(200, _V["P6-01"])]
    assert run.writes("switch:luna_left_snore=on") == [(200, _V["P6-03"])]
    assert run.writes("select:luna_left_mode=wave") == [
        (200, _control(6, 1, 2)),
        (407, _control(6, 2, 2)),
    ]
    assert run.writes("select:luna_right_mode=foot_traction") == [
        (200, _control(6, 4, 3)),
        (407, _control(6, 6, 5)),
    ]

    # Right slot 1 maps to property 6. Disable preserves the read or just-written schedule.
    reply = run.trace.device[13]
    assert reply[:4] == [4761, 24, "notify", _SINO]
    assert json.loads(bytes.fromhex(reply[4]))["params"][1] == {
        "siid": 8,
        "piid": 6,
        "value": "02a2071e02",
        "code": 0,
    }
    once = ("0220071e02", "0210071e02")[instant]
    assert run.writes("alarm:disable_readback") == [(200, _control(8, 6, "00a2071e02"))]
    assert run.writes("alarm:weekly") == [(200, _V["P6-04"])]
    assert run.writes("alarm:once") == [(200, _control(8, 6, once))]
    assert run.writes("alarm:disable_once") == [(200, _control(8, 6, "00" + once[2:]))]


async def test_replay_rejects_stale_position_ack_and_alarm_bank(
    snapshot: wire_store.Snapshot,
) -> None:
    aidi = _run(snapshot, ":aidi", 0)
    (first, _), _, (last, _) = aidi.notifications("lease:stop")
    aidi.info["device"][last - 1][4] = aidi.info["device"][first - 1][4]
    frame = _run(snapshot, ":sino_frame", 0)
    ((older, _),) = frame.notifications("position_back_34")
    ((newer, _),) = frame.notifications("target:ack")
    frame.info["device"][newer - 1][4] = frame.info["device"][older - 1][4]
    mattress = _run(snapshot, ":sino_mattress", 0)
    mattress.info["device"][13][4] = mattress.info["device"][12][4]
    ids = [_BASE + suffix for suffix in (":aidi", ":sino_frame", ":sino_mattress")]
    failures = await wire_snapshot.replay(snapshot, ids, require_full=True)
    assert "published" in failures[ids[0]]
    end = frame.info["plan_end_ms"]
    assert failures[ids[1]] == f"plan_end_ms: {end + 15000} != {end}"
    assert "command alarm:disable_readback" in failures[ids[2]]
