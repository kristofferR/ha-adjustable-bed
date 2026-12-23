"""SIMMONS 1.12.9 report 004, fixed controls, T26–T41 and alarm readback."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.simmons import _Alarm, _Receiver, build
from tests.okin_nframe_vectors import FROZEN_FRAMES

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_SHORT = "simmons:ffe"
_MIXED = "simmons:mixed"
_RECONNECT = "reconnect:fault:link_loss"

_ROUTES = (
    ("simmons", False, False, _TX, _RX),
    ("simmons:simmons_inclined", False, True, _TX, _RX),
    ("simmons:simmons_inclined_okin", True, True, _TX, _RX),
    ("simmons:simmons_inclined_smartbed", False, True, _TX, _RX),
    ("simmons:simmons_okin", True, False, _TX, _RX),
    ("simmons:simmons_smartbed", False, False, _TX, _RX),
    (_SHORT, True, False, _FFE9, _FFE4),
    (_MIXED, False, True, _TX, _FFE4),
)

# The inclined keys are raw even when the writer and both STOPs use OKIN.
_KEYS = {
    "head_up": ("e6fe16010000000004", "05020000000100"),
    "head_down": ("e6fe16020000000003", "05020000000200"),
    "legs_up": ("e6fe16040000000001", "05020000000400"),
    "legs_down": ("e6fe160800000000fd", "05020000000800"),
    "flat": ("e6fe160000000800fd", "05020800000000"),
    "memory": ("e6fe16000001000004", "05020001000000"),
    "light": ("e6fe16000002000003", "05020002000000"),
    "zero_g": ("e6fe160010000000f5", "05020000100000"),
    "tv": ("e6fe160040000000c5", "05020000400000"),
    "anti_snore": ("e6fe16008000000085", "05020000800000"),
    "stop": ("e6fe16000000000005", "05020000000000"),
}
_INCLINED = {
    "inclined_left": "05020000001000",
    "inclined_middle": "05020000100000",
    "inclined_right": "05020000002000",
}
_CUSTOM = "ed8003071e8211082d841c0000000002"  # T35
_CLEAR_CUSTOM = "ed8003071e0000082d841c0000000095"  # T40, corrected in IA-001
_CLEAR_FLAT = "ed8003071e8211082d000000000000a2"  # T41
type Writes = dict[str, list[tuple[int, str]]]


@pytest.fixture(scope="module")
def fixture() -> dict:
    return wire_store.load(family="simmons")


def _clock(instant: dict, at_ms: int, *, okin: bool) -> str:
    start = datetime.fromisoformat(instant["utc"]).replace(tzinfo=UTC)
    local = (start + timedelta(milliseconds=at_ms)).astimezone(ZoneInfo(instant["zone"]))
    time = bytes((local.hour, local.minute, local.second))
    if okin:
        date = bytes((local.year - 1900, local.month - 1, local.day))
        body = bytes.fromhex("e78001") + date + time
        return (body + bytes((255 - sum(body) % 256,))).hex()
    date = bytes((local.year - 2000, local.month, local.day, local.isoweekday()))
    return (bytes.fromhex("0704") + date + time).hex()


@pytest.mark.parametrize(("sid", "okin", "inclined", "tx", "rx"), _ROUTES)
@pytest.mark.parametrize("instant", (0, 1))
def test_route_and_exchange(
    fixture: dict,
    sid: str,
    okin: bool,
    inclined: bool,
    tx: str,
    rx: str,
    instant: int,
) -> None:
    case = fixture["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    stream = wire_contract.timeline(case, fixture["chars"], instant)
    assert info["time_controls"] == ["clock", "alarm"]
    assert not wire_contract.missing_time_controls(case)
    writes: Writes = defaultdict(list)
    subscriptions = []
    for i, op in enumerate(stream.operations, 1):
        if op.kind in ("notify", "unnotify"):
            assert op.characteristic == rx
            subscriptions.append((op.command, op.kind))
            service = _UART if rx == _RX else _FFE0
        else:
            assert op.kind is okin and op.characteristic == tx
            writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
            service = _UART if tx == _TX else _FFE5
        if sid != _SHORT:  # Repeated UUIDs on competing services.
            assert info["gatt_services"][str(i)] == service

    starts = ["connect", _RECONNECT] if sid == _SHORT else ["connect"]
    assert subscriptions == [(key, "notify") for key in starts] + [
        ("session:unsubscribe", "unnotify")
    ]
    assert stream.operations[0].kind == "notify" and stream.operations[-1].kind == "unnotify"
    queries = (
        [(0, "e180039b"), (300, "e180039b"), (600, "e180039b")]
        if okin
        else [
            (0, "00c0"),
            (307, "00d0"),
            (314, "00c0"),
            (621, "00d0"),
            (628, "00c0"),
            (935, "00d0"),
        ]
    )
    assert writes["button:simmons_refresh_alarms"] == queries
    for name in (*starts, "sync_clock"):
        expected = _clock(
            fixture["capture"]["instants"][instant], commands[name]["at_ms"], okin=okin
        )
        startup = [] if name == "sync_clock" else [(7 + t, frame) for t, frame in queries]
        assert writes[name] == [(0, expected), *startup]
    _check_controls(commands, writes, okin=okin, inclined=inclined)
    _check_alarms(stream, commands, writes, instant, rx, okin=okin, inclined=inclined)


def _check_controls(commands: dict, writes: Writes, *, okin: bool, inclined: bool) -> None:
    keys = {key: pair[0 if okin else 1] for key, pair in _KEYS.items()}
    profile = "simmons_okin" if okin else "simmons_smartbed"
    assert set(keys.values()) | set(_INCLINED.values()) == FROZEN_FRAMES[profile]
    stop = keys.pop("stop")

    def press(key: str, count: int, *release: int) -> list[tuple[int, str]]:
        return [(300 * i, keys[key]) for i in range(count)] + [(t, stop) for t in release]

    for axis, alias, cover in (("head", "back", "back"), ("legs", "feet", "legs")):
        for direction, action in (("up", "open"), ("down", "close")):
            key = f"{axis}_{direction}"
            expected = press(key, 4, 1007, 1307)
            assert writes[key] == writes[f"{alias}_{direction}"] == expected
            assert writes[f"cover:{cover}_{action}"] == expected
            assert writes[f"stop:{cover}_{action}"] == press(key, 1, 400, 700, 807, 1107)
        for prefix in (axis, alias, f"cover:{cover}"):
            assert writes[f"{prefix}_stop"] == [(100, stop), (400, stop)]
    assert writes["stop_all"] == [(100, stop), (400, stop)]
    assert writes["preset_flat"] == press("flat", 1, 107, 407)
    assert writes["lights_toggle"] == press("light", 1, 107, 407)
    assert writes["memory_recall_1"] == press("memory", 1, 107, 407)
    assert writes["memory_program_1"] == press("memory", 19, 5600, 5900)
    for key in ("zero_g", "tv", "anti_snore"):
        name = f"preset_{key}"
        if inclined:
            assert commands[name]["intended"] and name not in writes
            del keys[key]
        else:
            assert writes[name] == press(key, 1, 107, 407)
    if inclined:
        keys.update(_INCLINED)
        for key in _INCLINED:
            assert writes[f"button:simmons_{key}"] == press(key, 1, 107, 407)
    for key in keys:
        assert writes[f"hold_{key}"] == press(key, 4, 1100, 1400)

    # Expiry releases at +100/+400 ms. Explicit STOP also sends its own pair.
    for end, ended, held, offsets in (
        ("expire", 2000, 7, (2100, 2400)),
        ("stop", 1375, 5, (1475, 1775, 1882, 2182)),
    ):
        lease = commands[f"lease:{end}"]
        call = lease["call"]
        assert (lease["status"], lease["ended_ms"], lease["before_release"]) == ("ok", ended, held)
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert call["move"]["method"] == "hold_control"
        assert writes[f"lease:{end}"] == press("head_up", held, *offsets)
    if _RECONNECT in commands:
        fault = commands["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 700
        assert writes["fault:link_loss"] == [(0, keys["head_up"])]
        assert commands[_RECONNECT]["handles"] == [[258, _FFE4], [260, _FFE9]]
        assert writes["after_reconnect:head_up"] == writes["head_up"]


def _alarm_frames(
    instant: int,
    *,
    okin: bool,
    inclined: bool,
    short_notify: bool,
) -> dict[str, str]:
    # Once at 03:00 is tomorrow in UTC and later today in Kathmandu.
    if okin:
        once = ("ed80030300401c082d84110000000066", "ed80030300101c082d84110000000096")
        weekly = ("ed80030300401c091f83110000000074", "ed80030300101c091f831100000000a4")
        frames = {
            "enable_once": once[instant],
            "enable_weekly": weekly[instant],
            "disable_slot1": "ed800303000000091f831100000000d0",
            "disable_slot2": "ed800303000000091f00000000000064",
        }
        if short_notify:
            frames.update(
                flat_peer="ed800303000000082d841c00000000b7",
                custom_one=_CUSTOM,
                clear_custom=_CLEAR_CUSTOM,
                restore_custom=_CUSTOM,
                clear_flat=_CLEAR_FLAT,
            )
        if not inclined:
            frames["anti_snore"] = (
                "ed8003071e8211060f8810000000002a"
                if short_notify
                else "ed800303000000060f881000000000df"
            )
        return frames

    frames = {
        "enable_once": ("070540090300000101", "070510090300000101")[instant],
        "enable_weekly": "07068305091f000101",
        "disable_slot1": "070500000000000000",
        "disable_slot2": "070600000000000000",
    }
    if short_notify:
        frames.update(
            custom_one="07058205071e000101",
            clear_custom=frames["disable_slot1"],
            custom_two="07068205071e000101",
            clear_custom_two=frames["disable_slot2"],
        )
    if not inclined:
        frames["anti_snore"] = "07068804060f000101"
    return frames


def _check_alarms(
    stream: wire_contract.Timeline,
    commands: dict,
    writes: Writes,
    instant: int,
    rx: str,
    *,
    okin: bool,
    inclined: bool,
) -> None:
    query = ["e180039b"] if okin else ["00c0", "00d0"]
    requests = {i: op for i, op in enumerate(stream.operations, 1) if op.payload.hex() in query}
    replies: dict[str, list[str]] = defaultdict(list)
    states: dict[str, dict] = {}
    losses = []
    for event, row in enumerate(stream.device, 1):
        at, trigger, kind, target, data, index = row
        if kind == "disconnect":
            losses.append(row)
            continue
        op = requests.pop(trigger)
        assert (kind, target, at) == ("notify", rx, op.at_ms + 7)
        assert index == int(bool(losses))
        replies[op.command].append(data)
        # Match the publication to this notification, excluding the earlier
        # optimistic display update at the end of the programming write.
        state = {
            key: value
            for time, source, field, key, value in stream.published
            if (time, source, field) == (at, event, "state")
        }
        slot = 2 if op.payload.hex() == "00d0" else 1
        assert state[f"simmons_alarm_{slot}_awaiting_reply"] is False
        states[op.command] = state
    assert not requests
    initial = (
        ["ed800300000000082d8411"]
        if okin
        else [
            "a50c0e00000000000001",
            "a50d0e008405082d0001",
        ]
    )
    assert replies["connect"] == replies["button:simmons_refresh_alarms"] == initial * 3
    assert states["connect"]["simmons_alarm_2_record"] == [8, 45, 132, 17 if okin else 5, True]
    if _RECONNECT in commands:
        when = commands["fault:link_loss"]["at_ms"] + 150
        assert losses == [[when, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]]
        assert replies[_RECONNECT] == ["ed8003071e8211082d841c"] * 3
        assert states[_RECONNECT]["simmons_alarm_1_record"] == [7, 30, 130, 17, True]
        assert states[_RECONNECT]["simmons_alarm_2_record"] == [8, 45, 132, 28, True]
    else:
        assert not losses

    programs = _alarm_frames(instant, okin=okin, inclined=inclined, short_notify=rx == _FFE4)
    denied = ["reject_peer_time", "reject_peer_mode"]
    if rx == _FFE4:
        denied.append("reject_unconfirmed")
    if inclined:
        denied.append("anti_snore")
    for key in denied:
        name = f"alarm:{key}"
        assert commands[name]["intended"] and name not in writes
    assert {key for key in writes if key.startswith("alarm:")} == {
        f"alarm:{key}" for key in programs
    }

    reports = initial.copy()
    for key, frame in programs.items():
        name = f"alarm:{key}"
        assert writes[name] == [(0, frame), *((307 * i, q) for i, q in enumerate(query, 1))]
        if okin:
            reports = [frame[:22]]  # E-PARSER-SLOTS takes both raw records at once.
        else:
            index = int(frame[2:4]) - 5
            reports[index] = ("a50c0e00", "a50d0e00")[index] + frame[4:12] + "0001"
        assert replies[name] == reports
        start = commands[name]["at_ms"]
        # P1 confirms both slots together. P2's first reply cannot confirm slot 2.
        for slot in (1, 2):
            pending = [
                (t - start, value)
                for t, _, kind, attr, value in stream.published
                if kind == "state"
                and attr == f"simmons_alarm_{slot}_awaiting_reply"
                and start < t <= start + 307 * len(query) + 7
            ]
            if okin:
                assert pending == [(7, True), (314, False)]
            else:
                selected = frame[2:4] == ("05" if slot == 1 else "06")
                assert pending == [(7, selected), (314, selected and slot == 2), (621, False)]

    # The P1 display overlay keeps the local once mask. The next two-slot
    # write above must still preserve the actual weekday returned by the bed.
    mask = 0x80 if okin else (0x40, 0x10)[instant]
    assert states["alarm:enable_once"]["simmons_alarm_1_record"] == [
        3,
        0,
        mask,
        28 if okin else 9,
        True,
    ]
    assert states["alarm:enable_weekly"]["simmons_alarm_2_record"] == [
        9,
        31,
        131,
        17 if okin else 5,
        True,
    ]
    off = states["alarm:disable_slot2"]
    assert off["simmons_alarm_1_mode"] is off["simmons_alarm_2_mode"] is None
    assert off["simmons_alarm_2"] == "09:31" and off["simmons_alarm_2_enabled"] is False
    if not inclined:
        assert states["alarm:anti_snore"]["simmons_alarm_2_mode"] == "anti_snore"


@pytest.mark.parametrize("missing", (_FFE0, _FFE5))
async def test_missing_gatt_role_refuses_before_subscription_or_write(missing: str) -> None:
    scenario, layout = wire_inputs.case(_SHORT)
    del layout["services"][missing]
    assert build(Route("simmons", None, "irrelevant", layout, scenario.entry_data)) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    client = wire_snapshot.FakeClient(recorder, layout, {})
    controller = await wire_snapshot._build(scenario, client)
    with pytest.raises(
        ValueError, match="SIMMONS requires Nordic UART or FFE5/FFE9 plus FFE0/FFE4 roles"
    ):
        await controller.async_discover_capabilities()
    assert not recorder.events


async def test_mixed_route_rejects_bare_uuids_and_wrong_services() -> None:
    scenario, layout = wire_inputs.case(_MIXED)
    recipe = build(
        Route("simmons", scenario.protocol_variant, "renamed", layout, scenario.entry_data)
    )
    assert recipe is not None and isinstance(recipe.bed, _Receiver)
    client = wire_snapshot.ModelClient(
        wire_snapshot.Recorder(wire_snapshot.FakeClock()), layout, recipe
    )
    with pytest.raises(ValueError, match=f"ambiguous GATT characteristic {_TX}"):
        await client.write_gatt_char(_TX, bytes.fromhex("05020000000100"))
    with pytest.raises(ValueError, match=f"ambiguous GATT characteristic {_FFE4}"):
        await client.start_notify(_FFE4, lambda *_: None)
    with pytest.raises(ValueError, match="unexpected SIMMONS subscribe"):
        recipe.bed.respond_gatt("subscribe", _UART, _FFE4, b"", 0, lambda *_: None)
    recipe.bed.respond_gatt("subscribe", _FFE0, _FFE4, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="unexpected SIMMONS write"):
        recipe.bed.respond_gatt("write", _FFE5, _TX, bytes.fromhex("00c0"), 0, lambda *_: None)


def test_receiver_checks_checksum_peer_fields_and_release_pair() -> None:
    scenario, layout = wire_inputs.case(_SHORT)
    recipe = build(Route("simmons", None, "renamed", layout, scenario.entry_data))
    assert recipe is not None
    bed = recipe.bed
    assert isinstance(bed, _Receiver)
    replies: list[str] = []

    def receive(uuid: str, data: bytes) -> None:
        assert uuid == _FFE4
        replies.append(data.hex())

    def write(frame: str, at_ms: int = 0) -> None:
        bed.respond_gatt("write", _FFE5, _FFE9, bytes.fromhex(frame), at_ms, receive)

    bed.respond_gatt("subscribe", _FFE0, _FFE4, b"", 0, receive)
    write("e780017e0901071e2dbd")  # T26
    with pytest.raises(ValueError, match="changed the peer"):
        write(_CUSTOM)
    write("ed800300000000082d841c00000000ba")
    write(_CUSTOM)
    with pytest.raises(ValueError, match="invalid SIMMONS OKIN alarm table"):
        write("ed8003071e0000082d841c0000000094")
    with pytest.raises(ValueError, match="clear the type"):
        write("ed8003071e0011082d841c0000000084")  # R002, obsolete type retained
    write("e180039b")
    write(_CLEAR_CUSTOM)
    write("e180039b")
    assert replies == ["ed8003071e8211082d841c", "ed8003071e0000082d841c"]

    # R003 clears the selected type and retains the disabled peer's type.
    bed.alarms = [_Alarm(7, 30, 0x82, 17), _Alarm(8, 45, 0, 28)]
    write("ed8003071e0000082d001c0000000019")
    write("e180039b")
    assert replies[-1] == "ed8003071e0000082d001c"

    write("e6fe16010000000004", 1000)
    write("e6fe16000000000005", 1100)
    with pytest.raises(ValueError, match="without both STOPs"):
        bed.respond("before", "-", b"", 1400, receive)
    with pytest.raises(ValueError, match="second STOP"):
        write("e6fe16000000000005", 1399)
    write("e6fe16000000000005", 1400)
    bed.respond("before", "-", b"", 1407, receive)


def test_only_expected_inclined_refusals_are_explained(fixture: dict) -> None:
    scenario, layout = wire_inputs.case(_MIXED)
    recipe = build(
        Route("simmons", scenario.protocol_variant, "renamed", layout, scenario.entry_data)
    )
    assert recipe is not None
    intended = recipe.bed.intended
    rows = fixture["scenarios"][_MIXED]["commands"]
    for name, declared in (
        ("preset_tv", False),
        ("alarm:anti_snore", True),
        ("alarm:reject_unconfirmed", True),
    ):
        row = rows[name]
        assert intended(name, "ValueError", row["detail"], declared=declared)
        assert not intended(name, "ValueError", row["detail"], declared=not declared)
        assert not intended(name, "ValueError", "unrelated failure", declared=declared)
        assert not intended(name, "TypeError", row["detail"], declared=declared)
        assert not intended("preset_flat", "ValueError", row["detail"], declared=declared)
    # No peer has been reported yet.
    conflict = "alarm:reject_peer_mode"
    assert not intended(conflict, "ValueError", rows[conflict]["detail"], declared=True)


def test_replay_rejects_stale_type_and_wrong_smartbed_slot() -> None:
    snapshot = wire_store.load(family="simmons")
    selected = [_SHORT, _MIXED]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, selected, require_full=True)) == {}
        for sid, original, changed in (
            (_SHORT, "ed8003071e0000082d841c", "ed8003071e0011082d841c"),
            (_MIXED, "a50d0e008205071e0001", "a50c0e008205071e0001"),
        ):
            events = snapshot["scenarios"][sid]["info"]["device"]
            (reply,) = [event for event in events if event[4] == original]
            reply[4] = changed
        failures = runner.run(wire_snapshot.replay(snapshot, selected, require_full=True))
        assert "published" in failures[_SHORT]  # The eight bytes no longer confirm the write.
        # The wrong reply leaves slot 2 unknown, so its next edit needs another query.
        assert "gaps: ['alarm:clear_custom_two']" in failures[_MIXED]
