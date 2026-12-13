"""Independent checks on device dynamics and the file-only pilot replay."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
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


def test_linak_timer_requires_the_recurrence_and_commit() -> None:
    # Bed Control 6.0.9, 3,600-second event and 31 daily recurrences.
    timer = "99fa0051-338a-1024-8a49-009c0215f78a"
    bed = Linak("bed_control")
    notify = Mock()
    bed.respond("write", timer, bytes.fromhex("00100e010e000100"), 0, notify)
    with pytest.raises(ValueError, match="recurrence"):
        bed.respond("write", timer, b"\x20", 7, notify)
    bed.respond("write", timer, bytes.fromhex("10a0fd"), 14, notify)
    notify.assert_not_called()
    assert bed.respond("read", timer, b"", 21, notify) == bytes.fromhex("20000000")
    bed.respond("write", timer, b"\x20", 28, notify)
    notify.assert_called_once_with(timer, bytes.fromhex("20100e010e000100"))


def test_linak_bed_control_alarm_switches_the_high_seconds_bit() -> None:
    data = wire_store.load(family="linak")
    case = data["scenarios"]["linak:bed_control"]
    # Time to 03:00 from Friday 03:04:05 and Thursday 02:19:56, respectively.
    for instant, until in enumerate((86_155, 2_404)):
        trace = wire_contract.timeline(case, data["chars"], instant)
        enable, event, repeat, commit = [op for op in trace.operations if op.command == "probe:alarm_once"]
        seconds = (until * 1000 - event.at_ms) // 1000
        assert enable.payload == bytes.fromhex("893b800001")
        assert event.payload == (
            bytes([1 - instant]) + (seconds & 0xFFFF).to_bytes(2, "little")
            + bytes.fromhex("010e0001009100010094000100")
        )
        assert (repeat.payload, commit.payload) == (bytes.fromhex("100000"), b"\x20")
        updates = [value for _, _, _, key, value in trace.published if key == "linak_alarm_seconds"]
        assert updates[-2:] == [seconds, 0]


def test_pilot_replay_needs_neither_the_plan_nor_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = wire_store.load(family="linak")
    sid = "linak:aa_control_my_bed"
    case = snapshot["scenarios"][sid]
    snapshot["scenarios"] = {sid: case}
    # A JSON reader is free to return object members in any order.
    case["commands"] = dict(sorted(case["commands"].items()))
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "build_scenarios", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    monkeypatch.setattr(wire, "_preparation", forbidden)
    monkeypatch.setattr(wire, "load_inputs", forbidden)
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
        bed = Octo(locked=True)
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
    snapshot = wire_store.load(family="sleeptracker")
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
    snapshot = wire_store.load(family="ore_ultramatic")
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
        bed.respond("write", rx, bind, 150, notify)
        await asyncio.sleep(0.13)
        assert notify.call_count == 4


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
            assert [lost["at_ms"] + 50, "before:fault:link_loss", "disconnect", "-", "", "link_loss"] in case["info"]["device"]
            rebind = commands["reconnect:fault:link_loss"]
            assert rebind["status"] == commands["after_reconnect:read_positions"]["status"] == "ok"
            rebind["call"]["first_handle"] = 1
            assert "handles" in runner.run(wire.replay(snapshot, [sid]))[sid]
        case = snapshot["scenarios"][ids[-1]]
        case["info"]["device"].pop()
        assert ids[-1] in runner.run(wire.replay(snapshot, [ids[-1]]))
    forbidden.assert_not_called()


async def test_lost_link_and_stale_characteristics_reject_writes() -> None:
    recorder = wire.Recorder(wire.FakeClock())
    client = wire.ReplayClient(recorder, {"pool": ["control"]}, [])
    old = client.services.get_characteristic("control")
    client.lose_link(0)
    with pytest.raises(ConnectionError, match="lost"):
        await client.write_gatt_char(old, b"1")
    client.services = wire.FakeServices({"pool": ["control"], "first_handle": 257})
    client.lost = False
    client.rebound = True
    with pytest.raises(ValueError, match="stale"):
        await client.write_gatt_char(old, b"1")
    assert not recorder.events


async def test_readback_is_explicit_and_independent_of_capture() -> None:
    """A controller may react to single, batched and position updates within one command."""
    from types import SimpleNamespace

    coordinator = wire.Coordinator("linak", None, {}, (1, 100))
    recorder = wire.Recorder(wire.FakeClock())
    coordinator.client = SimpleNamespace(_recorder=recorder)
    for full in (False, True):
        coordinator.cache_feedback = full
        coordinator.cache_updates = not full
        coordinator.position("back", 8.25)
        coordinator.handle_controller_state_update("running", False)
        coordinator.handle_controller_state_updates(SimpleNamespace(key="timer", value=10))
        assert coordinator.position_data == ({"back": 8.25} if full else {})
        assert coordinator.controller_state == ({"running": False, "timer": 10} if full else {"timer": 10})
        coordinator.controller_state.clear()
    assert len(recorder.published) == 6
    assert recorder.published[:3] == recorder.published[3:]


async def test_duplicate_characteristics_keep_service_and_subscription() -> None:
    layout = {"service_scoped": True, "services": {"head": ["rx", "tx"], "feet": ["rx", "tx"]}}
    bed = Mock()
    bed.respond_gatt.side_effect = (
        lambda action, service, uuid, data, now, notify: notify("rx", data) if action == "write" else b""
    )
    recorder = wire.Recorder(wire.FakeClock())
    client = wire.ModelClient(recorder, layout, wire.wire_beds.Recipe(bed))
    head, feet = client.services
    reports = []
    for service in (head, feet):
        await client.start_notify(service.get_characteristic("rx"), lambda char, frame: reports.append(
            (char.service_uuid, bytes(frame))
        ))
    with pytest.raises(ValueError, match="ambiguous"):
        await client.write_gatt_char("tx", b"?")
    await client.write_gatt_char(feet.get_characteristic("tx"), b"1")
    await client.stop_notify(feet.get_characteristic("rx"))
    await client.write_gatt_char(head.get_characteristic("tx").handle, b"2")
    assert reports == [("feet", b"1"), ("head", b"2")]
    assert [event[-1] for event in recorder.device] == [1, 0]
    assert recorder.gatt_services == {"1": "head", "2": "feet", "3": "feet", "4": "feet", "5": "head"}


@pytest.mark.parametrize(("family", "sid"), [
    ("octo", "cosyworld:4:indicate"), ("octo", "octo:star2"),
    ("sleep_number", "sleep_number:unbonded"), ("ifit", "ifit"), ("morpheus", "morpheus"),
])
async def test_receiver_setup_survives_a_scenario_rename(family: str, sid: str) -> None:
    from dataclasses import replace

    from scripts.wire_inputs import case

    scenario, layout = case(sid)
    expected = wire_store.load(family=family)["scenarios"][sid]["info"]
    result = await wire.capture_scenario(replace(scenario, id="renamed"), layout)
    assert result["receiver"] == "model"
    assert result["device"] == expected["device"]
    assert result["setup"]["entry_data"] == scenario.entry_data
