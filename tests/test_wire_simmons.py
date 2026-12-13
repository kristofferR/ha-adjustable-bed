"""SIMMONS 1.12.9 revision 004 wire literals and receiver checks."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.simmons import build
from scripts.wire_contract import Operation, Timeline, missing_time_controls, read_json, timeline
from scripts.wire_snapshot import FakeClock, ModelClient, Recorder

_FIXTURES = Path(__file__).parent / "fixtures"
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"

_ROUTES = (
    ("simmons", False, False, _TX, _RX),
    ("simmons:simmons_inclined", False, True, _TX, _RX),
    ("simmons:simmons_inclined_okin", True, True, _TX, _RX),
    ("simmons:simmons_inclined_smartbed", False, True, _TX, _RX),
    ("simmons:simmons_okin", True, False, _TX, _RX),
    ("simmons:simmons_smartbed", False, False, _TX, _RX),
    ("simmons:ffe", True, False, _FFE9, _FFE4),
    ("simmons:mixed", False, True, _TX, _FFE4),
)


@pytest.fixture(scope="module")
def fixture() -> dict:
    return read_json(_FIXTURES / "wire_snapshot/simmons.json")


def _writes(stream: Timeline) -> dict[str, list[Operation]]:
    writes: dict[str, list[Operation]] = defaultdict(list)
    for op in stream.operations:
        if type(op.kind) is bool:
            writes[op.command].append(op)
    return writes


def _clock(instant: dict, operation: Operation, *, okin: bool) -> str:
    start = datetime.fromisoformat(instant["utc"]).replace(tzinfo=UTC)
    local = (start + timedelta(milliseconds=operation.at_ms)).astimezone(ZoneInfo(instant["zone"]))
    fields = bytes((local.year - 1900, local.month - 1, local.day, local.hour, local.minute, local.second))
    if okin:
        body = bytes.fromhex("e78001") + fields
        return (body + bytes((255 - sum(body) % 256,))).hex()
    return (bytes.fromhex("0704") + fields + bytes((local.isoweekday(),))).hex()


@pytest.mark.parametrize(("sid", "okin", "inclined", "tx", "rx"), _ROUTES)
@pytest.mark.parametrize("instant", (0, 1))
def test_route_clock_and_renewable_release(
    fixture: dict, sid: str, okin: bool, inclined: bool, tx: str, rx: str, instant: int,
) -> None:
    case = fixture["scenarios"][sid]
    commands = case["commands"]
    stream = timeline(case, fixture["chars"], instant)
    writes = _writes(stream)
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    assert not missing_time_controls(case)
    assert {(op.kind, op.characteristic) for ops in writes.values() for op in ops} == {(okin, tx)}
    assert stream.operations[0][1:4] == ("connect", rx, "notify")
    assert stream.operations[-1][1:4] == ("session:unsubscribe", rx, "unnotify")
    assert {event[3] for event in stream.device} == {rx}

    query = ["e180039b"] if okin else ["00c0", "00d0"]
    start_clock = ("e780017e00020304050b", "e780017e0610021338b6") if okin else (
        "07047e000203040505", "07047e061002133804",
    )
    assert [op.payload.hex() for op in writes["connect"]] == [start_clock[instant], *query * 3]
    sync = writes["sync_clock"]
    assert [op.payload.hex() for op in sync] == [
        _clock(fixture["capture"]["instants"][instant], sync[0], okin=okin),
    ]

    # E-STOP: both release frames follow the active stream. Lease expiry sets the
    # cancel flag, which SIMMONS sees on the next refresh before its 100 ms delay.
    move = "e6fe16010000000004" if okin else "05020000000100"
    stop = "e6fe16000000000005" if okin else "05020000000000"
    for end, ended, held, offsets in (
        ("expire", 2000, 7, [2200, 2500]),
        ("stop", 1375, 5, [1475, 1775, 1882, 2182]),
    ):
        key = f"lease:{end}"
        lease = commands[key]
        call = lease["call"]
        assert (lease["status"], lease["ended_ms"], lease["before_release"]) == ("ok", ended, held)
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert call["move"]["method"] == "hold_control"
        assert [op.payload.hex() for op in writes[key]] == [move] * held + [stop] * len(offsets)
        start = writes[key][0].at_ms
        assert [op.at_ms - start for op in writes[key]] == [*range(0, 300 * held, 300), *offsets]

    if inclined:
        # E-LAYOUT: inclined frames are raw even while the OKIN response flag
        # and the checksummed STOP remain selected.
        assert [op.payload.hex() for op in writes["button:simmons_inclined_left"]] == [
            "05020000001000", stop, stop,
        ]
        for name in ("preset_zero_g", "preset_tv", "preset_anti_snore"):
            assert commands[name]["intended"] and name not in writes


@pytest.mark.parametrize(("sid", "okin"), [(sid, okin) for sid, okin, *_ in _ROUTES])
@pytest.mark.parametrize("instant", (0, 1))
def test_alarm_readback_and_preserved_peer(
    fixture: dict, sid: str, okin: bool, instant: int,
) -> None:
    case = fixture["scenarios"][sid]
    stream = timeline(case, fixture["chars"], instant)
    writes = _writes(stream)
    once = ("ed80030300401c082d84110000000066", "ed80030300101c082d84110000000096") if okin else (
        "070540090300000101", "070510090300000101",
    )
    weekly = ("ed80030300401c091f83110000000074", "ed80030300101c091f831100000000a4") if okin else (
        "07068305091f000101", "07068305091f000101",
    )
    disabled = ("ed800303000000091f831100000000d0", "ed800303000000091f00000000000064") if okin else (
        "070500000000000000", "070600000000000000",
    )
    for name, command in (
        ("alarm:enable_once", once[instant]), ("alarm:enable_weekly", weekly[instant]),
        ("alarm:disable_slot1", disabled[0]), ("alarm:disable_slot2", disabled[1]),
    ):
        queries = ["e180039b"] if okin else ["00c0", "00d0"]
        assert [op.payload.hex() for op in writes[name]] == [command, *queries]
        assert [op.at_ms - writes[name][0].at_ms for op in writes[name][1:]] == (
            [307] if okin else [307, 614]
        )

    replies = {
        command: [event[4] for event in stream.device if stream.operations[event[1] - 1].command == command]
        for command in ("alarm:enable_once", "alarm:disable_slot1", "alarm:disable_slot2")
    }
    weekday = ("40", "10")[instant]  # 03:00 has passed in UTC, and is upcoming in Kathmandu.
    if okin:
        assert replies == {
            "alarm:enable_once": [f"ed80030300{weekday}1c082d8411"],
            "alarm:disable_slot1": ["ed800303000000091f8311"],
            "alarm:disable_slot2": ["ed800303000000091f0000"],
        }
    else:
        assert replies == {
            "alarm:enable_once": [f"a50c0e00{weekday}0903000001", "a50d0e008405082d0001"],
            "alarm:disable_slot1": ["a50c0e00000000000001", "a50d0e008305091f0001"],
            "alarm:disable_slot2": ["a50c0e00000000000001", "a50d0e00000000000001"],
        }

    states = defaultdict(list)
    for _, _, kind, key, value in stream.published:
        if kind == "state":
            states[key].append(value)
    for slot in (1, 2):
        command = f"alarm:disable_slot{slot}"
        first = writes[command][0].at_ms
        last = writes[command][-1].at_ms + 7
        pending = [
            value for at, _, kind, key, value in stream.published
            if kind == "state" and key == f"simmons_alarm_{slot}_awaiting_reply" and first < at <= last
        ]
        expected = [True, False] if okin else [True, slot == 2, False]
        assert pending == expected
    assert states["simmons_alarm_1_mode"][-1] is None
    assert states["simmons_alarm_2_mode"][-1] is None
    assert states["simmons_alarm_2"][-1] == "09:31"
    assert states["simmons_alarm_2_enabled"][-1] is False
    for rejection in ("alarm:reject_peer_time", "alarm:reject_peer_mode"):
        assert case["commands"][rejection]["intended"] and rejection not in writes


async def test_mixed_route_resolves_roles_independently_and_rejects_bare_uuids(fixture: dict) -> None:
    layout = read_json(_FIXTURES / "wire_inputs/simmons.json")["layouts"]["simmons:mixed"]
    recipe = build(Route("simmons", "simmons_inclined_smartbed", "irrelevant", layout, {}))
    assert recipe is not None
    client = ModelClient(Recorder(FakeClock()), layout, recipe)
    with pytest.raises(ValueError, match=f"ambiguous GATT characteristic {_TX}"):
        await client.write_gatt_char(_TX, bytes.fromhex("05020000000100"))
    with pytest.raises(ValueError, match=f"ambiguous GATT characteristic {_FFE4}"):
        await client.start_notify(_FFE4, lambda *_: None)

    case = fixture["scenarios"]["simmons:mixed"]
    stream = timeline(case, fixture["chars"], 0)
    services = case["info"]["gatt_services"]
    assert {services[str(i)] for i, op in enumerate(stream.operations, 1) if op.characteristic == _TX} == {_UART}
    assert {services[str(i)] for i, op in enumerate(stream.operations, 1) if op.characteristic == _FFE4} == {_FFE0}
    respond = getattr(recipe.bed, "respond_gatt", None)
    assert respond is not None
    with pytest.raises(ValueError, match="unexpected SIMMONS subscribe"):
        respond("subscribe", _UART, _FFE4, b"", 0, lambda *_: None)


def test_report_vectors_and_changed_checksum_or_missing_stop() -> None:
    layout = read_json(_FIXTURES / "wire_inputs/simmons.json")["layouts"]["simmons:ffe"]
    recipe = build(Route("simmons", "simmons_okin", "irrelevant", layout, {}))
    assert recipe is not None
    respond = getattr(recipe.bed, "respond_gatt", None)
    assert respond is not None
    replies: list[str] = []

    def receive(uuid: str, data: bytes) -> None:
        assert uuid == _FFE4
        replies.append(data.hex())

    def write(frame: str, now_ms: int = 0) -> None:
        respond("write", _FFE5, _FFE9, bytes.fromhex(frame), now_ms, receive)

    respond("subscribe", _FFE0, _FFE4, b"", 0, receive)
    write("e780017e0901071e2dbd")  # T26
    write("ed8003071e8211082d841c0000000002")  # T35
    write("e180039b")  # T32
    with pytest.raises(ValueError, match="invalid SIMMONS OKIN alarm table"):
        write("ed8003071e0000082d841c0000000094")
    write("e180039b")
    assert replies == ["ed8003071e8211082d841c"] * 2
    write("ed8003071e0000082d841c0000000095")  # Corrected T40
    write("e180039b")
    assert replies[-1] == "ed8003071e0000082d841c"

    write("e6fe16010000000004", 1000)
    write("e6fe16000000000005", 1100)
    with pytest.raises(ValueError, match="without both STOPs"):
        recipe.bed.respond("before", "-", b"", 1400, receive)
    write("e6fe16000000000005", 1400)
    recipe.bed.respond("before", "-", b"", 1407, receive)
