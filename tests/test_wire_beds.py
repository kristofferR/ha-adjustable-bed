"""Independent checks on device dynamics and the file-only replay."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import ANY, Mock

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
        with pytest.raises(ValueError, match="memory frame"):
            bed.respond("write", control, b"8", 600, notify)
        bed.respond("write", control, bytes.fromhex("3800"), 600, notify)
        assert bed.memories[0][4] > samples[-1] & 0xFFFF
        bed.respond("write", control, bytes.fromhex("ff00"), 600, notify)
        assert bed.memories[0] == bed.positions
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
        alarm_replies = {}
        for ordinal, (_, trigger, action, *_) in enumerate(trace.device, 1):
            if action == "notify" and isinstance(trigger, int):
                command = trace.operations[trigger - 1].command
                if command in {"probe:alarm_once", "probe:alarm_off"}:
                    alarm_replies[ordinal] = command
        updates = [
            (alarm_replies[origin], value)
            for _, origin, _, key, value in trace.published
            if key == "linak_alarm_seconds" and origin in alarm_replies
        ]
        assert updates == [("probe:alarm_once", seconds), ("probe:alarm_off", 0)]


def test_recorded_replay_needs_neither_the_plan_nor_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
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

    bed = Octo(locked=True)
    for _ in range(2):
        bed.respond("subscribe", endpoint, b"", 0, notify)
        with pytest.raises(ValueError, match="out of order"):
            send("4020710000ef40")
        send("40207f0000e140")
        assert reports[-1] == "40217f0000e040"
        send("4020700000f040")
        send("4020710000ef40")
        assert reports[-1].endswith("ffffff00000040")
        assert not bed.unlocked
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
        bed.respond("disconnect", "-", b"", 0, notify)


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


def test_sleeptracker_receiver_follows_the_owner_tests_in_1668() -> None:
    from scripts.wire_beds.sleeptracker import CONTROL, Sleeptracker

    bed = Sleeptracker()
    bed.token, bed.ready = "t", True

    def send(now: int, request: dict | None = None) -> None:
        envelope: dict = {"authToken": "t", "wsCommand": "motor-status"}
        if request is not None:
            verb = "motor-animation" if "statement" in request else "motor-command"
            envelope = {**envelope, "wsCommand": verb, "request": request}
        raw = json.dumps(envelope).encode()
        bed.respond("write", CONTROL, (len(raw) | 0xC000).to_bytes(2, "little") + raw, now, Mock())

    def target(axis: str, count: int) -> dict:
        settings = {"position": {"side": 0}, "pulseCountSettings": [{"location": axis, "pulseCount": count}]}
        statement = {"type": "command", "command": {"pulseCounts": settings}, "startDelayMs": 0}
        return {"statement": {"type": "sequence", "statements": [statement]}}

    send(0, target("head", 20000))
    send(4000)  # Reading status does not interrupt the move.
    assert bed.count("head") == 5609 + 1952
    send(4000, target("foot", 0))  # Ends the head move and is itself ignored.
    send(9000)
    assert (bed.count("head"), bed.count("foot")) == (7561, 10882)
    send(9000, target("head", 0))
    send(11000, {"stop": {"action": "massage", "position": {"side": 0}}})  # Also ignored.
    send(20000)
    assert (bed.count("head"), bed.snapshot["massagePattern"]) == (7561 - 976, 2)
    send(20000, target("head", 20000))
    send(22000, {"stop": {"action": "all", "position": {"side": 0}}})
    send(30000)
    assert bed.count("head") == 7561
    send(30000, target("head", 20000))
    send(70000)
    assert bed.count("head") == 13902  # The motor's own limit.


def test_sleeptracker_targets_poll_until_the_count_settles() -> None:
    snapshot = wire_store.load(family="sleeptracker")
    case = snapshot["scenarios"]["sleeptracker"]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for command, axis, settled, at_limit in (
            ("number:sleeptracker_back_position=0", "head", 0, False),
            ("number:sleeptracker_back_position=20000", "head", 13902, True),
            ("number:sleeptracker_legs_position=0", "foot", 0, False),
            ("number:sleeptracker_legs_position=20000", "foot", 13370, True),
        ):
            ops = [op for op in trace.operations if op.command == command]
            counts = [
                value for t, _, _, key, value in trace.published
                if ops[0].at_ms <= t <= ops[-1].at_ms and key == f"sleeptracker_{axis}_pulse_count"
            ]
            # Status every 2 s until the count reaches the target, or an
            # unchanged reading shows the motor stopped at its limit.
            assert counts[-1] == settled and len(set(counts)) > 5
            assert (counts[-2] == settled) is at_limit
            sent = b"".join(op.payload[2:] for op in ops if op.kind is True)
            assert sent.count(b"motor-status") > 5 and b'"stop"' not in sent
        sync = [value for *_, key, value in trace.published if key == "sleeptracker_wireless_sync"]
        assert sync and set(sync) == {False}


async def test_lost_link_and_stale_characteristics_reject_writes() -> None:
    recorder = wire.Recorder(wire.FakeClock())
    client = wire.ReplayClient(recorder, {"pool": ["control"]}, [])
    old = client.services.get_characteristic("control")
    client.lose_link(0)
    with pytest.raises(ConnectionError, match="lost"):
        await client.write_gatt_char(old, b"1")
    client.services = wire.FakeServices({"pool": ["control"], "first_handle": 257})
    client.lost = False
    client.is_connected = True
    client.rebound = True
    with pytest.raises(ValueError, match="stale"):
        await client.write_gatt_char(old, b"1")
    assert not recorder.events


async def test_callbacks_and_inflight_writes_cannot_cross_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.hold_lease_wire import virtual_clock

    recorder = wire.Recorder(wire.FakeClock())
    client = wire.FakeClient(recorder, {"pool": ["control"]}, {"control": "00"})
    received = Mock()
    with virtual_clock():
        await client.start_notify("control", received)
        await client.stop_notify("control")
        await asyncio.sleep(0)
        client.publish(1, b"report")
        received.assert_not_called()
        respond = Mock(wraps=client.respond)
        monkeypatch.setattr(client, "respond", respond)
        data = bytearray(b"old")
        asyncio.get_running_loop().call_soon(data.extend, b"new")
        await client.write_gatt_char("control", data)
        respond.assert_called_once_with(ANY, "write", "control", b"old")
        asyncio.get_running_loop().call_soon(client.drop, 4)
        with pytest.raises(ConnectionError, match="during write"):
            await client.write_gatt_char("control", data)
        with pytest.raises(ConnectionError, match="lost"):
            await client.read_gatt_char("control")
        assert len(recorder.interrupted_writes) == 1
        respond.assert_called_once()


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
    ("linak", "linak:bed_control"), ("sleeptracker", "sleeptracker"),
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


@pytest.mark.parametrize(("family", "sid"), [
    ("linak", "linak:bed_control"), ("octo", "octo"), ("sleeptracker", "sleeptracker"),
])
def test_replay_detects_a_changed_receiver_reply(family: str, sid: str) -> None:
    snapshot = wire_store.load(family=family)
    case = snapshot["scenarios"][sid]
    snapshot["scenarios"] = {sid: case}
    events = case["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot)) == {}
        if family == "linak":
            event = next(row for row in events if row[2] == "notify" and row[3].startswith("99fa0028"))
            event[4] = "c8000000"  # Report a different initial back extension.
        elif family == "octo":
            event = next(row for row in events if row[4] == "40214300011a0140")
            event[4] = "40214300011b0040"  # A valid negative PIN reply.
        else:
            event = events[0]
            assert b"demo-1" in bytes.fromhex(event[4])
            event[4] = bytes.fromhex(event[4]).replace(b"demo-1", b"demo-2").hex()
        assert sid in runner.run(wire.replay(snapshot))


def test_measured_lift_and_authenticated_releases_at_both_instants() -> None:
    for family, sid in (("linak", "linak:bed_control"), ("octo", "octo"), ("sleeptracker", "sleeptracker")):
        snapshot = wire_store.load(family=family)
        case = snapshot["scenarios"][sid]
        for instant in (0, 1):
            trace = wire_contract.timeline(case, snapshot["chars"], instant)
            for cmd in ("lease:expire", "lease:stop"):
                row = case["commands"][cmd]
                start = row["at_ms"]
                end = start + row["ended_ms"]
                ops = [op for op in trace.operations if op.command == cmd]
                split = row["before_release"]
                assert ops[split - 1].at_ms < end == ops[split].at_ms
                if family == "linak":
                    assert ops[0].payload == bytes.fromhex("0a00")
                    assert ops[split].payload == bytes.fromhex("ff00")
                    positions = [
                        position for t, _, kind, key, position in trace.published
                        if start <= t < end and kind == "position" and key == "back"
                    ]
                    assert len(positions) >= 3 and positions[0] > positions[-1]
                elif family == "octo":
                    assert ops[0].payload == bytes.fromhex("40027000010b0240")
                    assert ops[split].payload == bytes.fromhex("40027300000b40")
                else:
                    assert row["call"]["mode"] == "finite_probe"
                    assert ops[-1].kind == "disconnect"
                    press = json.loads(b"".join(op.payload[2:] for op in ops[:2]))
                    release = json.loads(b"".join(op.payload[2:] for op in ops[split:-1]))
                    assert release["authToken"] == press["authToken"]
                    assert release["request"]["movement"] == {
                        "position": {"side": 0, "location": "head"}, "action": "stop",
                    }


def test_octo_refresh_uses_the_reported_pin_capability() -> None:
    snapshot = wire_store.load(family="octo")
    for sid in ("octo", "octo:standard"):
        case = snapshot["scenarios"][sid]
        assert case["info"]["setup"]["entry_data"]["octo_pin"] == "1234"
        for instant in (0, 1):
            ops = wire_contract.timeline(case, snapshot["chars"], instant).operations
            assert ops[-1].at_ms > 25_000
            pins = [op for op in ops if op.payload == bytes.fromhex("40204300040f0102030440")]
            if sid == "octo":
                assert len(pins) > 1 and pins[0].command == "connect"
            else:
                assert not pins


async def test_tempur_wake_does_not_brake_the_motor() -> None:
    from tests.hold_lease_wire import virtual_clock

    bed = Linak("tempur_relax")
    control = "99fa0002-338a-1024-8a49-009c0215f78a"
    reports: list[bytes] = []

    def notify(_uuid: str, data: bytes) -> None:
        reports.append(data)

    with virtual_clock():
        bed.respond("write", control, b"\x0b\x00", 0, notify)
        await asyncio.sleep(0.1)
        bed.respond("write", control, b"\xfe\x00", 100, notify)
        assert len(reports) == 1 and int.from_bytes(reports[0], "little") >> 20
        bed.respond("write", control, b"\x0b\x00", 100, notify)
        await asyncio.sleep(0.2)
        assert int.from_bytes(reports[-1], "little") >> 20
        await asyncio.sleep(0.1)
        assert int.from_bytes(reports[-1], "little") >> 20 == 0


def test_family_capture_imports_only_its_own_receiver(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import wire_beds

    load = Mock(wraps=wire_beds.import_module)
    monkeypatch.setattr(wire_beds, "import_module", load)
    wire_beds._factories.cache_clear()
    with asyncio.Runner(debug=False) as runner:
        runner.run(wire.capture_all(["linak"], family="linak"))
    load.assert_called_once_with("scripts.wire_beds.linak")


@pytest.mark.parametrize(("family", "sid", "key"), [
    ("stareep", "stareep:fi10", "button:stareep_fi_flexible_help_stand"),
    ("sleep_assistant", "softide_335:heating", "button:softide_335_start_waist_care"),
])
def test_scene_timing_survives_label_change(family: str, sid: str, key: str) -> None:
    snapshot = wire_store.load(family=family)
    case = snapshot["scenarios"][sid]
    for commands in (case["commands"], case["info"]["second"]["commands"]):
        if key in commands:
            commands[key]["name"] = "renamed scene"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, [sid])) == {}
