"""Personal Comfort 2.6.1 (A58). Verify the recorded GATT exchanges at both instants."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.personal_comfort import ANM3, ANM5, RA, Base, build
from tests.hold_lease_wire import virtual_clock

_SIG = "-0000-1000-8000-00805f9b34fb"
_V3 = "0000ffe9" + _SIG
_V3_NOTIFY = "0000ffe4" + _SIG
_CURRENT = "5504830000000003dfaa"
_ACK = "5504850000000000deaa"
_V5 = "0000ffe1" + _SIG
_V5_NOTIFY = "0000ffe2" + _SIG
_SELECT = b"C>TPCH>0\n"
_QUERY = b"R>SP\n"
_STOP = b"C>STOPN\n"
_FIRMWARE = "00002a26" + _SIG
_RA_NOTIFY = "084103c2-3350-4fec-9900-84e468c702df"
_RA_LEFT = "95ae8e50-29af-47bc-aa34-55daac0202df"
_RA_RIGHT = "ace41e3d-1e48-4fac-bcae-43d7e7d202df"
_READ_LEFT = "a3cded49-47e6-4d77-8e10-3e2c5d6602df"
_READ_RIGHT = "0638f1b8-f242-4c47-b5b1-a07623cc02df"
_MALOUF = "d44bc439-abfd-45a2-b575-925416129600"
_V1 = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_SUFFIX = "-f324-29c3-38d1-85c0c2e86885"
_PILLOW, _HEAD, _FEET = (prefix + _SUFFIX for prefix in ("db801020", "db801021", "db801022"))
_LIGHT = "db8010a0" + _SUFFIX
_RECONNECT = "reconnect:fault:link_loss"
_LEFT = "number:personal_comfort_left_firmness="
_RIGHT = "number:personal_comfort_right_firmness="

type Traffic = dict[str, list[tuple[int, str, str]]]


def _capture(
    variant: str, instant: int
) -> tuple[wire_store.Snapshot, wire_contract.Timeline, Traffic]:
    snapshot = wire_store.load(family="personal_comfort")
    case = snapshot["scenarios"][
        "personal_comfort" + (":" + variant if variant != "malouf" else "")
    ]
    wire_store.require_full(case)
    assert case["info"]["time_controls"] == []
    commands = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Traffic = {key: [] for key in commands}
    for op in stream.operations:
        if op.kind in ("notify", "read"):
            continue
        assert op.kind is True
        writes[op.command].append(
            (op.at_ms - commands[op.command]["at_ms"], op.characteristic, op.payload.hex())
        )
    return commands, stream, writes


def _state(stream: wire_contract.Timeline, ordinal: int) -> dict[str, object]:
    at = stream.device[ordinal - 1][0]
    return {
        key.removeprefix("personal_comfort_"): value
        for ms, source, kind, key, value in stream.published
        if (ms, source, kind) == (at, ordinal, "state")
    }


def _firmness(left: int, right: int) -> dict[str, object]:
    return {"left_firmness": left, "right_firmness": right, "adjustment": "idle"}


@pytest.mark.parametrize("instant", [0, 1])
def test_v3_busy_ready_direction_ack_and_measured_sides(instant: int) -> None:
    commands, stream, writes = _capture("anm3", instant)
    assert stream.operations[0] == (0, "connect", _V3_NOTIFY, "notify", b"")
    assert writes["connect"] == [(0, _V3, _CURRENT)]
    assert stream.device[0] == [7, 2, "notify", _V3_NOTIFY, "550483002832000000aa", 0]
    assert _state(stream, 1) == _firmness(50, 40)
    # A58-002 through -007 and the two extrema of each slider.
    targets = {
        _LEFT + "5": ("5504690505000003cfaa", "550402050500000368aa", 5, 40),
        _LEFT + "50": ("550469323200000329aa", "5504013232000003c1aa", 50, 40),
        _RIGHT + "5": ("5504690005000002c9aa", "550402000500000262aa", 50, 5),
        _RIGHT + "50": ("5504690032000002f6aa", "55040100320000028eaa", 50, 50),
        "left:20": ("5504691414000003edaa", "550402141400000386aa", 20, 50),
        "left:40": ("550469282800000315aa", "5504012828000003adaa", 40, 50),
        "right:20": ("5504690014000002d8aa", "550402001400000271aa", 40, 20),
        "right:35": ("5504690023000002e7aa", "55040100230000027faa", 40, 35),
    }
    for name, (ready, move, left, right) in targets.items():
        retry = 1007 if name == _LEFT + "5" else 0
        assert writes[name] == [
            (0, _V3, ready),
            *([(retry, _V3, ready)] if retry else []),
            (retry + 57, _V3, move),
            (retry + 64, _V3, _ACK),
            (retry + 271, _V3, _CURRENT),
        ]
        responses = []
        for i, (at, trigger, kind, uuid, payload, subscription) in enumerate(stream.device, 1):
            request = stream.operations[trigger - 1]
            if request.command != name:
                continue
            assert (kind, uuid, subscription) == ("notify", _V3_NOTIFY, 0)
            responses.append(
                (
                    at - request.at_ms,
                    request.payload.hex(),
                    payload,
                    _state(stream, i)["adjustment"],
                )
            )
        assert responses == [
            *([(7, ready, "550488", "busy")] if retry else []),
            (57, ready, "550469", "idle"),
            (7, move, move[:6], "adjusting"),
            (7, move, "550485", "idle"),
            (7, _CURRENT, f"55048300{right:02x}{left:02x}000000aa", "idle"),
        ]
        report = next(
            i
            for i, event in enumerate(stream.device, 1)
            if stream.operations[event[1] - 1].command == name and event[4].startswith("550483")
        )
        assert _state(stream, report) == _firmness(left, right)
    assert not writes["left:unchanged"] and not writes["stop_all"]
    for end, deadline in (("expire", 35), ("stop", 15)):
        name = f"lease:{end}"
        assert commands[name]["ended_ms"] == deadline
        assert writes[name] == [(0, _V3, "5504691414000003edaa")]
    assert commands["lease:stop"]["call"]["cancel_only"]


@pytest.mark.parametrize("instant", [0, 1])
def test_v5_selection_polls_and_pump_stop(instant: int) -> None:
    commands, stream, writes = _capture("anm5", instant)
    assert stream.operations[0] == (0, "connect", _V5_NOTIFY, "notify", b"")
    query = [(0, _V5, _SELECT.hex()), (207, _V5, _SELECT.hex()), (414, _V5, _QUERY.hex())]
    assert writes["connect"] == query
    after = [(t + 507, uuid, frame) for t, uuid, frame in query]
    assert writes["stop_all"] == [(0, _V5, _STOP.hex()), *after]
    assert stream.device[0] == [421, 4, "notify", _V5_NOTIFY, b"RET>SP>00004221420042".hex(), 0]
    assert _state(stream, 1) == _firmness(27, 50)
    reports: dict[str, list[tuple[bytes, dict[str, object]]]] = {}
    for i, (at, trigger, kind, uuid, payload, subscription) in enumerate(stream.device, 1):
        request = stream.operations[trigger - 1]
        assert request.payload == _QUERY
        assert (at, kind, uuid, subscription) == (request.at_ms + 7, "notify", _V5_NOTIFY, 0)
        reports.setdefault(request.command, []).append((bytes.fromhex(payload), _state(stream, i)))
    # HA currently repeats both TPCH selects on each poll. A58's adjustment
    # row lists R>SP alone, distinct from the complete initial query.
    for name, target, before, result, left, right in (
        (_LEFT + "5", b"C>SETP>0>0\n", "2142", "0042", 5, 50),
        (_LEFT + "50", b"C>SETP>0>66\n", "0042", "4242", 50, 50),
        (_RIGHT + "5", b"C>SETP>1>0\n", "4242", "4200", 50, 5),
        (_RIGHT + "50", b"C>SETP>1>66\n", "4200", "4242", 50, 50),
        ("left:30", b"C>SETP>0>36\n", "2442", "2442", 29, 50),
    ):
        assert writes[name] == [
            (0, _V5, target.hex()),
            *after,
            *((t + 500, uuid, frame) for t, uuid, frame in after),
        ]
        assert reports[name] == [
            (f"RET>SP>000142{before}0042".encode(), {"adjustment": "adjusting"}),
            (f"RET>SP>000042{result}0042".encode(), _firmness(left, right)),
        ]
    assert not writes["right:unchanged"]
    target = (0, _V5, b"C>SETP>0>36\n".hex())
    assert writes["lease:expire"] == [target, *after]
    assert reports["lease:expire"] == [(b"RET>SP>00014242420042", {"adjustment": "adjusting"})]
    assert writes["lease:stop"] == [target, (200, _V5, _STOP.hex())]
    assert commands["lease:stop"]["before_release"] == 1


@pytest.mark.parametrize("instant", [0, 1])
def test_ra_reads_only_the_changed_side_and_retries_on_read_failure(instant: int) -> None:
    commands, stream, writes = _capture("ra", instant)
    assert stream.operations[:4] == [
        (0, "connect", _RA_NOTIFY, "notify", b""),
        (0, "background", _FIRMWARE, "read", b""),
        (0, "background", _READ_LEFT, "read", b""),
        (0, "background", _READ_RIGHT, "read", b""),
    ]
    assert stream.device[:3] == [
        [0, 2, "value", _FIRMWARE, b"71RU2265.04".hex()],
        [0, 3, "value", _READ_LEFT, "32"],
        [0, 4, "value", _READ_RIGHT, "32"],
    ]
    assert _state(stream, 3) == {"left_firmness": 25, "right_firmness": 25}
    for name, writer, reader, frame, code, status, left, right in (
        (_LEFT + "5", _RA_LEFT, _READ_LEFT, "0a0f0f", "0300", "left_foot_deflating", 5, 25),
        (_LEFT + "50", _RA_LEFT, _READ_LEFT, "640f0f", "0003", "left_foot_inflating", 50, 25),
        (_RIGHT + "5", _RA_RIGHT, _READ_RIGHT, "0a0f0f", "0600", "right_foot_deflating", 50, 5),
        (_RIGHT + "50", _RA_RIGHT, _READ_RIGHT, "640f0f", "0006", "right_foot_inflating", 50, 50),
        ("right:25", _RA_RIGHT, _READ_RIGHT, "320f0f", "0600", "right_foot_deflating", 25, 25),
    ):
        assert writes[name] == [(0, writer, frame)]
        start = commands[name]["at_ms"]
        op = next(i for i, row in enumerate(stream.operations, 1) if row.command == name)
        events = [
            (i, e)
            for i, e in enumerate(stream.device, 1)
            if stream.operations[e[1] - 1].command == name
        ]
        assert events[0][1] == [start + 7, op, "notify", _RA_NOTIFY, code, 0]
        assert _state(stream, events[0][0]) == {"adjustment": status}
        assert events[1][1] == [start + 107, op, "notify", _RA_NOTIFY, "0000", 0]
        assert _state(stream, events[1][0]) == {"adjustment": "idle"}
        retry = name == _LEFT + "5"
        if retry:
            assert events[2][1] == [
                start + 5007,
                op + 1,
                "read_error",
                reader,
                "",
                "RA pressure temporarily unavailable",
            ]
            assert not _state(stream, events[2][0])
        at = start + 5007 + 500 * retry
        assert events[-1][1] == [at, op + 1 + retry, "value", reader, frame[:2]]
        assert stream.operations[op + retry] == (at, name, reader, "read", b"")
        assert _state(stream, events[-1][0]) == {"left_firmness": left, "right_firmness": right}
    assert not writes["left:unchanged"] and not writes["stop_all"]
    for end, deadline in (("expire", 250), ("stop", 80)):
        name = "lease:" + end
        assert commands[name]["ended_ms"] == deadline
        assert writes[name] == [(0, _RA_LEFT, "320f0f")]
    assert commands["lease:stop"]["call"]["cancel_only"]
    assert writes["left:25"] == [(0, _RA_LEFT, "320f0f")]
    [(index, value)] = [
        (i, event)
        for i, event in enumerate(stream.device, 1)
        if stream.operations[event[1] - 1].command == "left:25" and event[2] == "value"
    ]
    assert value[3:] == [_READ_LEFT, "32"]
    assert _state(stream, index) == {"left_firmness": 25, "right_firmness": 50}


@pytest.mark.parametrize("instant", [0, 1])
def test_pf4_refresh_ends_without_a_release_frame(instant: int) -> None:
    commands, stream, writes = _capture("malouf", instant)
    assert not stream.device and not stream.published
    assert all(op.characteristic == _MALOUF and op.kind is True for op in stream.operations)
    for name, frame in {
        "head_up": "6e01002493",
        "head_down": "6e01002594",
        "feet_up": "6e01002695",
        "feet_down": "6e01002796",
        "pillow_up": "6e01003fae",
        "pillow_down": "6e010040af",
    }.items():
        assert (
            writes[name]
            == writes["hold_" + name]
            == [(t, _MALOUF, frame) for t in range(0, 1000, 200)]
        )
    for name, frame in {
        "preset_flat": "6e010031a0",
        "preset_zero_g": "6e010045b4",
        "preset_anti_snore": "6e010046b5",
        "memory_recall_1": "6e01002e9d",
        "memory_program_1": "6e01002b9a",
        "memory_recall_2": "6e01002f9e",
        "memory_program_2": "6e01002c9b",
        "lights_toggle": "6e01003cab",
        "massage_off": "6e010047b6",
        "button:personal_comfort_massage_head": "6e01004cbb",
        "button:personal_comfort_massage_head_down": "6e01004dbc",
        "button:personal_comfort_massage_foot": "6e01004ebd",
        "button:personal_comfort_massage_foot_down": "6e01004fbe",
        "button:personal_comfort_massage_mode": "6e010048b7",
    }.items():
        assert writes[name] == [(0, _MALOUF, frame)]
    assert not writes["stop_all"]
    # In this plan the final 200 ms refresh starts at the expiry instant,
    # ordered before cancellation. There is no global "n" write.
    for end, deadline, count in (("expire", 2000, 11), ("stop", 1375, 7)):
        row = commands["lease:" + end]
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert row["call"]["mode"] == "stream"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert writes["lease:" + end] == [(200 * i, _MALOUF, "6e01002493") for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
def test_v1_global_release_xor_and_light_exception(instant: int) -> None:
    commands, stream, writes = _capture("reverie_v1", instant)
    assert not stream.device and not stream.published
    assert all(op.characteristic == _V1 and op.kind is True for op in stream.operations)
    for name, frame in {
        "head_up": "550154",
        "head_down": "550356",
        "feet_up": "550257",
        "feet_down": "550451",
    }.items():
        assert writes[name] == [(0, _V1, frame), (1000, _V1, "55ffaa")]
    for name, frame in {
        "preset_flat": "550550",
        "preset_zero_g": "551540",
        "preset_anti_snore": "551643",
        "lights_toggle": "555b",
        "massage_off": "553560",
        "stop_all": "55ffaa",
        "button:personal_comfort_massage_head": "553164",
        "button:personal_comfort_massage_foot": "553267",
        "massage_mode_step": "5541ccd8",
        "button:personal_comfort_massage_mode": "5542ccdb",
        "wave:step_3": "5543ccda",
        "wave:step_4": "5544ccdd",
        "wave:step_5": "5545ccdc",
        "wave:step_6": "5541ccd8",
    }.items():
        assert writes[name] == [(0, _V1, frame)]
    for name in ("memory_recall_1", "memory_program_1", "pillow_up", "pillow_down"):
        assert commands[name]["intended"] and not writes[name]
    assert writes["lease:expire"] == [(0, _V1, "550154"), (2000, _V1, "55ffaa")]
    assert writes["lease:stop"] == [
        (0, _V1, "550154"),
        (1375, _V1, "55ffaa"),
        (1382, _V1, "55ffaa"),
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_v2_axis_release_light_readback_and_link_loss(instant: int) -> None:
    commands, stream, writes = _capture("reverie_v2", instant)
    for axis, char in (("head", _HEAD), ("feet", _FEET), ("pillow", _PILLOW)):
        for direction, frame in (("up", "01"), ("down", "02")):
            assert writes[f"{axis}_{direction}"] == [(0, char, frame), (1000, char, "00")]
    for name, frame in {
        "preset_flat": "03",
        "preset_zero_g": "01",
        "preset_anti_snore": "02",
        "memory_recall_1": "04",
        "memory_program_1": "84",
        "memory_recall_2": "05",
        "memory_program_2": "85",
    }.items():
        assert writes[name] == [(0, "db8010d0" + _SUFFIX, frame)]
    for name, frame in {
        "massage_off": "00",
        "massage_mode_step": "01",
        "button:personal_comfort_massage_mode": "02",
        "wave:step_3": "03",
        "wave:step_4": "04",
        "wave:step_5": "05",
        "wave:step_6": "01",
    }.items():
        assert writes[name] == [(0, "db801080" + _SUFFIX, frame)]
    assert writes["button:personal_comfort_massage_head"] == [(0, "db801061" + _SUFFIX, "32")]
    assert writes["button:personal_comfort_massage_foot"] == [(0, "db801060" + _SUFFIX, "32")]
    assert writes["lease:expire"] == [(0, _HEAD, "01"), (2000, _HEAD, "00")]
    # Captured axis cleanup, followed by the coordinator's explicit stop_all.
    assert writes["lease:stop"] == [
        (0, _HEAD, "01"),
        (1375, _HEAD, "00"),
        (1382, _HEAD, "00"),
        (1389, _FEET, "00"),
        (1396, _PILLOW, "00"),
    ]
    assert writes["fault:link_loss"] == [(0, _HEAD, "01")]
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 1000
    assert stream.device[2] == [
        fault["at_ms"] + 50,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert [262, _LIGHT] in commands[_RECONNECT]["handles"]
    assert writes["after_reconnect:head"] == [(0, _HEAD, "01"), (1000, _HEAD, "00")]
    assert writes["lights_toggle"] == writes["lights_off"] == [(0, _LIGHT, "00")]
    assert writes["lights_on"] == writes["after_reconnect:toggle"] == [(0, _LIGHT, "64")]
    reads = []
    for at, trigger, kind, uuid, frame, *_ in stream.device:
        if kind == "value":
            op = stream.operations[trigger - 1]
            assert (op.at_ms, op.characteristic, op.kind, uuid) == (at, _LIGHT, "read", _LIGHT)
            reads.append((op.command, frame))
    assert reads == [
        ("connect", "64"),
        ("read_light_state", "00"),
        (_RECONNECT, "00"),
        ("after_reconnect:read", "64"),
    ]
    assert [(source, key, value) for _, source, _, key, value in stream.published] == [
        (source, "under_bed_lights_on", v)
        for source, v in [
            (1, True),
            (1, False),
            (1, True),
            (1, False),
            (3, None),
            (4, False),
            (4, True),
        ]
    ]


@pytest.mark.parametrize("variant", ["malouf", "reverie_v1", "reverie_v2"])
def test_intended_marks_require_undeclared_matching_probes(variant: str) -> None:
    commands, _, writes = _capture(variant, 0)
    base = Base(variant)
    for name in ("lumbar_up", "lumbar_down", "massage_toggle"):
        row = commands[name]
        assert row["intended"] and not writes[name]
        assert not base.intended(name, row["error"], row["detail"], declared=True)
        assert not base.intended(name, row["error"], "different failure", declared=False)
        assert not base.intended("head_up", row["error"], row["detail"], declared=False)
    assert not base.intended(
        "fault:link_loss",
        "ConnectionError",
        "Personal Comfort operation lost its physical session",
        declared=True,
    )


def test_base_rejects_dormant_keys_and_missing_or_wrong_releases() -> None:
    notify = Mock()
    malouf = Base("malouf")
    for hex_frame in ("6e01006edd", "6e010041b0", "6e01012494", "6e01002492"):
        with pytest.raises(ValueError, match="Malouf"):
            malouf.respond("write", _MALOUF, bytes.fromhex(hex_frame), 0, notify)
    malouf.respond("write", _MALOUF, bytes.fromhex("6e01002493"), 0, notify)
    with pytest.raises(ValueError, match="200 ms"):
        malouf.respond("write", _MALOUF, bytes.fromhex("6e01002493"), 199, notify)
    v1 = Base("reverie_v1")
    with pytest.raises(ValueError, match="V1 key"):
        v1.respond("write", _V1, bytes.fromhex("55110044"), 0, notify)
    v1.respond("write", _V1, bytes.fromhex("550154"), 0, notify)
    with pytest.raises(ValueError, match="global V1 release"):
        v1.respond("write", _V1, bytes.fromhex("550257"), 100, notify)
    v2 = Base("reverie_v2")
    v2.respond("write", _HEAD, b"\1", 0, notify)
    with pytest.raises(ValueError, match="active V2 axis"):
        v2.respond("write", _FEET, b"\0", 100, notify)
    with pytest.raises(ValueError, match="Missing base release"):
        v2.respond("before", "-", b"", 100, notify)
    v2.respond("write", _HEAD, b"\0", 100, notify)
    notify.assert_not_called()


async def test_v3_requires_matching_preparation_and_ack() -> None:
    notify = Mock()
    receiver = ANM3()

    def write(frame: str) -> None:
        receiver.respond("write", _V3, bytes.fromhex(frame), 0, notify)

    with virtual_clock():
        receiver.respond("subscribe", _V3_NOTIFY, b"", 0, notify)
        with pytest.raises(ValueError, match="current-pressure"):
            write("550469282800000315aa")
        write(_CURRENT)
        with pytest.raises(ValueError, match="checksum"):
            write("550469282800000314aa")
        write("5504691414000003edaa")
        with pytest.raises(ValueError, match="preparation"):
            write("550402141400000386aa")
        await asyncio.sleep(0.06)
        with pytest.raises(ValueError, match="preparation"):
            write("55040100230000027faa")  # Valid, but on the other side.
        write("550402141400000386aa")
        with pytest.raises(ValueError, match="acknowledgment"):
            write(_CURRENT)
        write(_ACK)
        write(_CURRENT)
        notify.assert_called_with(_V3_NOTIFY, bytes.fromhex("550483002814000000aa"))


def test_v5_rejects_a_third_channel_and_cancels_an_active_target() -> None:
    receiver, notify = ANM5(), Mock()

    def write(frame: bytes, ms: int) -> None:
        receiver.respond("write", _V5, frame, ms, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_SELECT, 0)
    receiver.respond("subscribe", _V5_NOTIFY, b"", 0, notify)
    write(_SELECT, 0)
    with pytest.raises(ValueError, match="two V5 channel"):
        write(_QUERY, 200)
    write(_SELECT, 200)
    write(_QUERY, 400)
    for invalid in (b"C>SETP>2>0\n", b"C>SETP>1>67\n", b"C>SETP>0>36"):
        with pytest.raises(ValueError, match="V5 pressure"):
            write(invalid, 500)
    write(b"C>SETP>0>36\n", 500)
    write(_QUERY, 1000)
    notify.assert_called_with(_V5_NOTIFY, b"RET>SP>00014221420042")
    write(_STOP, 1200)
    write(_SELECT, 1700)
    write(_SELECT, 1900)
    write(_QUERY, 2100)
    notify.assert_called_with(_V5_NOTIFY, b"RET>SP>00004221420042")


def test_ra_requires_firmware_and_side_specific_roles() -> None:
    unit, notify = RA(), Mock()
    unit.respond("subscribe", _RA_NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="firmware"):
        unit.respond("read", _READ_LEFT, b"", 0, notify)
    unit.respond("read", _FIRMWARE, b"", 0, notify)
    with pytest.raises(ValueError, match="RA pressure"):
        unit.respond("write", _READ_RIGHT, bytes.fromhex("320f0f"), 0, notify)
    scenario, layout = wire_inputs.case("personal_comfort:ra")
    route = Route(scenario.bed_type, "ra", "renamed", layout, scenario.entry_data)
    assert build(route)
    layout["properties"][_RA_RIGHT] = ["write-without-response"]
    assert build(route) is None


def test_replay_detects_a_valid_stale_pressure() -> None:
    snapshot = wire_store.load(family="personal_comfort")
    sid = "personal_comfort:anm5"
    events = snapshot["scenarios"][sid]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        # Idle before the first adjustment, substituted for idle after it.
        assert events[3][4] != events[0][4]
        events[3][4] = events[0][4]
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "published" in failure[sid]
