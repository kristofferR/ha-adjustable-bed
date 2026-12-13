"""Independent checks on device dynamics and the file-only pilot replay."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot as wire
from scripts.wire_beds.linak import Linak


async def test_linak_moves_between_writes_then_stops() -> None:
    from tests.hold_lease_wire import virtual_clock

    control = "99fa0002-338a-1024-8a49-009c0215f78a"
    back = "99fa0028-338a-1024-8a49-009c0215f78a"
    bed = Linak("bed_control")
    reports: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == back
        reports.append(data)

    with virtual_clock():
        bed.respond("write", control, bytes.fromhex("0b00"), 0, notify)
        await asyncio.sleep(0.6)
        # One write, several spontaneous four-byte reference-output reports.
        samples = [int.from_bytes(frame, "little") for frame in reports]
        assert len(samples) >= 3
        assert all((a & 0xFFFF) < (b & 0xFFFF) for a, b in zip(samples, samples[1:], strict=False))
        assert all(word >> 20 for word in samples)
        bed.respond("write", control, bytes.fromhex("ff00"), 600, notify)
        count = len(reports)
        assert int.from_bytes(reports[-1], "little") >> 20 == 0
        await asyncio.sleep(0.8)
        assert len(reports) == count
        assert bed.respond("read", back, b"", 1400, notify) == reports[-1]


def test_pilot_replay_needs_neither_the_plan_nor_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = json.loads(wire.SNAPSHOT_PATH.read_text())
    sid = "linak:aa_control_my_bed"
    case = snapshot["scenarios"][sid]
    snapshot["scenarios"] = {sid: case}
    # A JSON reader is free to return object members in any order.
    case["commands"] = dict(sorted(case["commands"].items()))
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "build_scenarios", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    monkeypatch.setattr(wire, "STARTUP_HOOKS", None)
    monkeypatch.setattr(wire, "LAYOUTS_PATH", None)
    # Use the CLI's loop settings. Debug tracebacks on every virtual-clock
    # yield otherwise dominate the two real sessions.
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot)) == {}
        later = case["info"]["second"]
        assert set(later["commands"]) == {"set_alarm:True"}
        later["commands"]["set_alarm:True"]["writes"][1][3] = "00"
        assert "second clock" in runner.run(wire.replay(snapshot))[sid]
    forbidden.assert_not_called()


def test_octo_requires_ordered_discovery_and_pin_on_each_connection() -> None:
    from scripts.wire_beds.octo import Octo

    endpoint = "0000ffe1-0000-1000-8000-00805f9b34fb"
    # Raw request vectors from Octo Smart Control 1.03.02.
    motion = "40027000010b0240"
    reports: list[str] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == endpoint
        reports.append(data.hex())

    def send(frame: str) -> None:
        bed.respond("write", endpoint, bytes.fromhex(frame), 0, notify)

    for _ in range(2):
        bed = Octo("octo")
        bed.respond("subscribe", endpoint, b"", 0, notify)
        with pytest.raises(ValueError, match="out of order"):
            send("4020710000ef40")
        send("40207f0000e140")
        assert reports[-1] == "40217f0000e040"
        send("4020700000f040")
        send("4020710000ef40")
        assert reports[-1].endswith("ffffff00000040")
        send("4020430004190000000040")
        assert reports[-1] == "40214300011b0040"
        send(motion)
        assert bed.motion is None
        send("40204300040f0102030440")
        assert reports[-1] == "40214300011a0140"
        send(motion)
        assert bed.motion == bytes.fromhex(motion)
        send("40027300000b40")
        assert bed.motion is None


def test_sleeptracker_does_not_accept_authentication_from_a_previous_link() -> None:
    from scripts.wire_beds.sleeptracker import CONFIG, CONTROL, HELLO, Sleeptracker

    bed = Sleeptracker()
    replies: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == CONFIG
        replies.append(data)

    def connect() -> bytes:
        for channel in (HELLO, CONFIG, CONTROL):
            bed.respond("subscribe", channel, b"", 0, notify)
        return bed.respond("read", HELLO, b"", 0, notify)

    # Reuse the integration's wire output, so a fixed success response would
    # fail this test even with a well-formed login and the same processor MAC.
    snapshot = json.loads(wire.SNAPSHOT_PATH.read_text())
    session = snapshot["scenarios"]["sleeptracker"]["commands"]["connect"]
    login = next(bytes.fromhex(data) for _, char, _, data, *_ in session["writes"]
                 if snapshot["chars"][char] == CONFIG and data)
    with pytest.raises(ValueError, match="before hello"):
        bed.respond("write", CONFIG, login, 0, notify)
    first = connect()
    bed.respond("write", CONFIG, login, 7, notify)
    assert json.loads(replies[0][2:])["details"]["token"]
    bed.respond("disconnect", "-", b"", 8, notify)
    assert connect() != first
    with pytest.raises(ValueError, match="unexpected processor authentication"):
        bed.respond("write", CONFIG, login, 15, notify)
    assert len(replies) == 1


@pytest.mark.parametrize(("write", "reply", "initialize"), [
    ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601", True),
    ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e", False),
])
def test_mlily_alarm_uses_both_writes_on_each_transport(write, reply, initialize):
    from scripts.wire_beds.mlily_classic import MlilyClassic

    bed = MlilyClassic("Y6RM")
    reports = []

    def notify(target: str, data: bytes) -> None:
        assert target == reply
        reports.append(data.hex())

    def send(frame: str) -> None:
        bed.respond("write", write, bytes.fromhex(frame), 300, notify)

    bed.respond("subscribe", reply, b"", 0, notify)
    if initialize:
        with pytest.raises(ValueError, match="initialization"):
            send("6e08010178")
        send("6e02010071")
    send("6e08010178")
    assert reports == ["6e09010078"]
    with pytest.raises(ValueError, match="out-of-order"):
        send("6e06002ea2")
    send("6e055a00cd")
    assert bed.alarm is None
    assert reports == ["6e09010078"]
    send("6e06002ea2")
    assert bed.alarm == (90, 0x2E)
    assert reports[-1] == "6e07010177"
    send("6e05000073")
    send("6e06000074")
    assert bed.alarm is None
    assert reports[-1] == "6e07010278"
    with pytest.raises(ValueError, match="invalid"):
        send("6e08010179")


def test_ore_keeps_both_preset_calls_and_the_renewed_lease(monkeypatch):
    sid = "ore_ultramatic:P2:3"
    snapshot = json.loads(wire.SNAPSHOT_PATH.read_text())
    case = snapshot["scenarios"][sid]
    snapshot["scenarios"] = {sid: case}
    commands = case["commands"]
    control, preset = commands["hold_preset_tv"], commands["hold_preset_tv#2"]
    assert control["call"]["method"] == "hold_control"
    assert preset["call"]["method"] == "hold_preset"
    assert control["step"] < preset["step"]
    assert control["writes"] == preset["writes"]
    assert case["info"]["published"][:2] == [
        [0, 2, "state", "ore_ultramatic_massage_timer", 2],
        [0, 2, "state", "ore_ultramatic_massage_intensity", 2],
    ]
    monkeypatch.setattr(wire, "plan_commands", Mock(side_effect=AssertionError("used capture plan")))
    case["commands"] = dict(sorted(commands.items()))
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot)) == {}
        # Without renewal the pulse train ends before the recorded expiry.
        del commands["lease:expire"]["call"]["renew_after_ms"]
        assert "lease:expire" in runner.run(wire.replay(snapshot))[sid]


def test_hjbed_real_w1_characteristics_and_menu_reports() -> None:
    from scripts.wire_beds.hjbed import HJBed

    bed = HJBed(["write", "write-without-response"])
    rx = "d44bc439-abfd-45a2-b575-925416129601"
    tx = "d44bc439-abfd-45a2-b575-925416129600"
    replies = []

    def notify(target: str, frame: bytes) -> None:
        assert target == rx
        replies.append(frame.hex())

    def write(frame: str, at: int) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), at, notify)

    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="ExitLimit"):
        write("6e08010178", 0)
    write("6e02010071", 0)
    write("6e08010178", 300)
    write("6e0a000179", 600)
    write("6e15010185", 900)
    assert replies == ["6e09010078", "6e0e00037f", "6e16010186"]
    write("6e01002493", 1000)
    write("6e01006edd", 1100)
    assert replies[-1] == "6e200a010302010015b4"
