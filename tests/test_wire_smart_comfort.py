"""The two Smart Comfort apps expose the same keys with different example inputs."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds.smart_comfort import SmartComfort
from tests.smart_comfort_vectors import WRITES

SIG = "-0000-1000-8000-00805f9b34fb"
WRITE = "0000ffe9" + SIG
STATUS = "0000ffe4" + SIG
NAME = "0000ff91" + SIG
SYSTEM = "a0b1560000000058"
TURN_SEAT = "a0b15689070707ba"
HEAD_2 = "e5fe160100040100"
STOP_2 = "e5fe160000040101"
STOP_0 = "e5fe160000010104"
DEVICE = {"synargy": "a0b155011e000001123456640039", "synergy": "a0b15500640000001234561e003b"}
UPDATED = {
    "synargy": (
        "a0b155011e0100011234561e017d",
        "a0b15501640100011234566401f1",
        "a0b15501040100011234560401b1",
    ),
    "synergy": ("a0b155001e0100011234561e017e",) * 3,
}

type Writes = dict[str, list[tuple[int, str]]]


def test_seat_release_and_memory_sequence() -> None:
    bed, notify = SmartComfort(synargy=True), Mock()

    def send(frame: str, now: int = 0, uuid: str = WRITE) -> None:
        bed.respond("write", uuid, bytes.fromhex(frame), now, notify)

    with pytest.raises(ValueError, match="GATT operation"):
        send(SYSTEM)
    bed.respond("subscribe", STATUS, b"", 0, notify)
    with pytest.raises(ValueError, match="system query"):
        send(HEAD_2)
    send(SYSTEM)
    notify.assert_called_once_with(STATUS, bytes.fromhex(TURN_SEAT))
    notify.reset_mock()
    with pytest.raises(ValueError, match="checksum"):
        send("e5fe160100040101")
    with pytest.raises(ValueError, match="one seat mask"):
        send("e5fe160100030101")
    with pytest.raises(ValueError, match="accessory"):
        send("e5fe1603000410ef")  # Level 3, one below the slider minimum.
    with pytest.raises(ValueError, match="GATT operation"):
        send(HEAD_2, uuid=STATUS)
    send(HEAD_2)
    send(HEAD_2, 100)
    with pytest.raises(ValueError, match="same-seat"):
        send(STOP_0, 150)
    with pytest.raises(ValueError, match="incomplete"):
        bed.respond("before", "-", b"", 175, notify)
    notify.assert_not_called()
    send(STOP_2, 200)
    raised = bytes.fromhex("b0b1b2c80000800000008000000080a4")
    notify.assert_called_once_with(STATUS, raised)
    with pytest.raises(ValueError, match="missing memory prepare"):
        send("e5fe1601100401f0", 200)
    send("e5fe1600400401c1", 200)
    with pytest.raises(ValueError, match="same-seat memory"):
        send("e5fe1601100101f3", 200)
    send("e5fe1601100401f0", 200)
    send("e5fe1602000401ff", 200)
    send(STOP_2, 400)
    notify.assert_called_with(STATUS, bytes.fromhex("b0b1b20000008000000080000000806c"))
    send("e5fe1600400101c4", 400)
    send("e5fe1601200101e3", 400)  # Seat 0 has no memory in slot 1.
    assert notify.call_count == 2
    send("e5fe1600400401c1", 400)
    send("e5fe1601200401e0", 400)
    notify.assert_called_with(STATUS, raised)
    send("536561742041", 400, NAME)
    assert bed.name == "Seat A"
    assert notify.call_count == 3


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("app,delay", [("synargy", 500), ("synergy", 0)])
def test_app_exchange(app: str, delay: int, instant: int) -> None:
    snapshot = wire_store.load(family="smart_comfort")
    case = snapshot["scenarios"]["smart_comfort_" + app]
    wire_store.require_full(case)
    assert not case["info"]["time_controls"]
    gatt = case["info"]["setup"]["gatt"]
    assert dict(gatt["services"]) == {
        "0000ffe5" + SIG: [WRITE],
        "0000ffe0" + SIG: [STATUS],
        "0000ff90" + SIG: [NAME],
    }
    assert gatt["properties"] == {WRITE: ["write"], STATUS: ["notify"], NAME: ["write"]}
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Writes = defaultdict(list)
    reconnect = "reconnect:fault:link_loss"
    subscriptions = []
    for op in stream.operations:
        offset = op.at_ms - commands[op.command]["at_ms"]
        if op.kind == "notify":
            subscriptions.append((offset, op.command, op.characteristic, op.payload))
            continue
        assert op.kind is True
        assert op.characteristic == (NAME if "rename" in op.command else WRITE)
        writes[op.command].append((offset, op.payload.hex()))

    assert subscriptions == [(delay, "connect", STATUS, b""), (delay, reconnect, STATUS, b"")]
    for name in ("connect", reconnect):
        assert writes[name] == [(delay, SYSTEM), (delay + 7, "a0b1550000000158")]
    assert stream.device[:2] == [
        [delay + 7, 2, "notify", STATUS, TURN_SEAT, 0],
        [delay + 14, 3, "notify", STATUS, DEVICE[app], 0],
    ]
    assert writes["rename_device"] == [(0, "426564")]
    assert writes["rename_device_utf8"] == [(0, "536f666120c3b8")]
    _check_vectors(app, writes)
    _check_feedback(app, stream)

    for end, deadline, stops in (("expire", 2000, [2100]), ("stop", 1375, [1475, 1482])):
        name = "lease:" + end
        call = commands[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert commands[name]["ended_ms"] == deadline
        refresh = [(at, "e5fe160100010103") for at in range(0, deadline, 107)]
        assert commands[name]["before_release"] == len(refresh)
        assert writes[name] == [*refresh, *((at, STOP_0) for at in stops)]

    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "ConnectionError"
    assert fault["elapsed_ms"] == 314
    assert writes["fault:link_loss"] == [(0, "e5fe160200010102"), (107, "e5fe160200010102")]
    assert [
        fault["at_ms"] + 155,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device
    assert commands[reconnect]["handles"] == [[258, WRITE], [260, STATUS], [262, NAME]]
    assert writes["after_reconnect:head_down"] == [
        *[(i * 107, "e5fe160200010102") for i in range(10)],
        (1070, STOP_0),
    ]
    assert writes["after_reconnect:seat_2"] == [(0, "a0b1550000000455")]
    assert writes["after_reconnect:back_down"] == [
        *[(i * 107, "e5fe1608000401f9") for i in range(10)],
        (1070, STOP_2),
    ]


def _check_vectors(app: str, writes: Writes) -> None:
    # Preserve the app-specific arguments and require the exact key on the
    # requested seat. Synergy lists the same unmasked system query three times.
    vectors = {
        (action, seat): frame for profile, action, seat, *_, frame in WRITES if profile == app
    }
    assert len(vectors) == (71 if app == "synargy" else 73)
    for (action, seat), frame in vectors.items():
        prefix = f"seat:{seat}:"
        if action == "query_system":
            assert writes["connect"][0][1] == frame
        elif action == "query_device":
            for key in ("select", "refresh"):
                assert writes[prefix + key] == [(0, frame)]
        elif action == "rename":
            assert writes["probe:rename"] == [(0, frame)]
        elif action in ("memory_prepare", "stop"):
            continue  # Checked with every corresponding action below.
        elif action.startswith(("recall_", "save_")):
            key = prefix + action if seat else "memory_" + action.replace("save", "program")
            assert writes[key] == [(0, vectors["memory_prepare", seat]), (7, frame)]
        elif action in {
            "head_up",
            "head_down",
            "lumbar_up",
            "lumbar_down",
            "reclining_up",
            "reclining_down",
            "home",
        }:
            stop = vectors["stop", seat]
            count = 3 if seat else 10
            key = (prefix if seat else "hold_") + action
            assert writes[key] == [*[(107 * i, frame) for i in range(count)], (107 * count, stop)]
        else:
            if seat or action in {"base_brightness", "read_brightness", "color"}:
                key = prefix + action
            elif action.startswith("base_"):
                key = action.replace("base_", "lights_")
            else:
                light, state = action.split("_")
                key = f"switch:smart_comfort_{light}={state}"
            assert writes[key] == [(0, frame)]


def _check_feedback(app: str, stream: wire_contract.Timeline) -> None:
    reports: dict[str, list[str]] = defaultdict(list)
    generation = 0
    for ordinal, event in enumerate(stream.device, 1):
        at, trigger, kind, uuid, frame, subscription = event
        if kind == "disconnect":
            generation += 1
            continue
        request = stream.operations[trigger - 1]
        assert (at, kind, uuid, subscription) == (request.at_ms + 7, "notify", STATUS, generation)
        assert request.characteristic == WRITE
        reports[request.command].append(frame)
        data = bytes.fromhex(frame)
        assert sum(data) % 256 == 255
        updates = {
            key: value
            for ms, source, _, key, value in stream.published
            if source == ordinal and ms == at and key != "smart_comfort_seat"
        }
        if frame == TURN_SEAT:
            assert request.payload.hex() == SYSTEM
            assert updates == {"smart_comfort_model": 137}
        elif frame.startswith("a0b155"):
            assert request.payload.hex().startswith("a0b155")
            assert updates == {
                "smart_comfort_read_brightness": data[4],
                "smart_comfort_read_on": not data[5],
                "smart_comfort_cup_on": not data[7],
                "under_bed_lights_rgb": list(data[8:11]),
                "light_level": data[11],
                "under_bed_lights_on": not data[12],
            }
        else:
            assert data[:3] == b"\xb0\xb1\xb2"
            assert request.payload[:3] == b"\xe5\xfe\x16" and request.payload[6] == 1
            offsets = [int.from_bytes(data[i : i + 4], "little") - 0x80000000 for i in (3, 7, 11)]
            assert updates == pytest.approx(
                {
                    "head": 100 * offsets[0] / 7996,
                    "back": 100 * offsets[1] / 11867,
                    "lumbar": 100 * offsets[2] / 10028,
                }
            )

    assert reports["seat:0:select"] == [
        "a0b1550164010001ff800064010e" if app == "synargy" else "a0b1550064010001ff800064010f"
    ]
    for seat in (1, 2):
        prefix = f"seat:{seat}:"
        assert reports[prefix + "select"] == [DEVICE[app]]
        assert (
            reports[prefix + "recall_1"]
            == reports[prefix + "head_up"]
            == ["b0b1b24101008000000080000000802a"]
        )
        assert (
            reports[prefix + "recall_2"]
            == reports[prefix + "reclining_up"]
            == ["b0b1b20000008041010080000000802a"]
        )
    for seat, reply in enumerate(UPDATED[app]):
        assert reports[f"seat:{seat}:refresh"] == [reply]
    assert reports["reconnect:fault:link_loss"] == [TURN_SEAT, UPDATED[app][0]]
    assert reports["after_reconnect:seat_2"] == [UPDATED[app][2]]
    assert reports["lease:expire"][-1] == "b0b1b234080080000000800000008030"
    assert reports["lease:stop"][-1] == "b0b1b2f70d0080000000800000008068"


def test_replay_detects_altered_smart_comfort_feedback() -> None:
    snapshot = wire_store.load(family="smart_comfort")
    sid = "smart_comfort_synargy"
    events = snapshot["scenarios"][sid]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        original = events[2][4]
        events[2][4] = "b0b1b2000000805b2e00802c27008090"  # Valid checksum, SYNARGY NEX2.
        assert (
            "published" in runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
        )
        events[2][4] = original
        events[0][4] = "a0b15699000000bf"  # NEX4, unrecognized model.
        failures = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "no select spec with key 'smart_comfort_seat'" in failures[sid]
