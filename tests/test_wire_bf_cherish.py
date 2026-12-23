"""BF revision01 and Cherish P1 literals, stateful alarm feedback and releases."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bf_cherish import BfCherish, build
from tests.keeson_vectors import FROZEN_FRAMES

FAMILY = "bf_cherish"
DUPLICATE = "bf:duplicate_roles"
TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
FIRST = "0000ffff-0000-1000-8000-00805f9b34fb"
LAST = "0000fff0-0000-1000-8000-00805f9b34fb"
BACK = ("e5fe160000000105", "e5fe160000000204")
LEGS = ("e5fe160000000402", "e5fe1600000008fe")
HEAD = ("e5fe1600000010f6", "e5fe1600000020e6")
BOTH = ("e5fe160000000501", "e5fe160000000afc")
RELEASE = "e5fe160000000006"
BF_STOP = "e5fe160100000005"
CH_STOP = "e5fe1621000000e5"
PRESETS = {
    # Command, then BF and Cherish report literals.
    "preset_flat": ("e5fe160100000203", "e5fe1621000002e3"),
    "preset_zero_g": ("e5fe160100000104", "e5fe1621000001e4"),
    "preset_anti_snore": ("e5fe160100000401", "e5fe1621000003e2"),
    "memory_recall_1": ("e5fe1601000008fd", "e5fe1621000004e1"),
    "memory_program_1": ("e5fe1620000008de", "e5fe1621000014d1"),
    "memory_program_2": ("e5fe1620000009dd", "e5fe1621000016cf"),
}
INITIAL = "e2fe16050d00000000f8"
STALE = "e2fe16010000000000f9"
DISABLED = "e2fe16ffff00000000ff"
type Writes = dict[str, list[tuple[int, str]]]


def test_bf_query_round_trip_and_disable_order() -> None:
    bed = BfCherish("bf", FIRST, (FIRST,))
    replies = []

    def send(frame: str) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), 0, lambda *args: replies.append(args))

    query = "e2fe1638220c02a1"
    send(query)
    send("ebfe163a3b17010006010000f973")  # Saturday 23:59, Sunday 00:01, memory B.
    with pytest.raises(ValueError, match="settled alarm"):
        send("ebfe163a3b17010006400000f934")  # Saturday mask, checksum still correct.
    send(query)
    send("ebfe1638220cffff02ffffffff9e")
    with pytest.raises(ValueError, match="second alarm disable"):
        send(query)
    send("eafe1638220cffffffffffffa1")
    send(query)
    assert replies == [(RX, bytes.fromhex(frame)) for frame in (INITIAL, STALE, DISABLED)]


def test_profiles_reject_each_others_keys_and_incomplete_movements() -> None:
    def quiet(uuid: str, frame: bytes) -> None:
        pytest.fail(f"unexpected notification {uuid} {frame.hex()}")

    bf = BfCherish("bf", FIRST, (FIRST,))
    ch = BfCherish("cherish", FIRST, (FIRST,))
    with pytest.raises(ValueError, match="unknown key"):
        bf.respond("write", TX, bytes.fromhex(BOTH[0]), 0, quiet)
    with pytest.raises(ValueError, match="unknown key"):
        ch.respond("write", TX, bytes.fromhex(HEAD[0]), 0, quiet)
    with pytest.raises(ValueError, match="checksum"):
        ch.respond("write", TX, bytes.fromhex("e5fe160000000500"), 0, quiet)
    ch.respond("write", TX, bytes.fromhex(BOTH[0]), 0, quiet)
    with pytest.raises(ValueError, match="200 ms"):
        ch.respond("write", TX, bytes.fromhex(BOTH[0]), 199, quiet)
    ch.respond("write", TX, bytes.fromhex(BOTH[0]), 200, quiet)
    with pytest.raises(ValueError, match="movement release"):
        ch.respond("write", TX, bytes.fromhex(CH_STOP), 207, quiet)
    with pytest.raises(ValueError, match="movement release"):
        ch.respond("before", "-", b"", 214, quiet)
    ch.respond("write", TX, bytes.fromhex(RELEASE), 221, quiet)
    ch.respond("write", TX, bytes.fromhex("eafe160905071e08ffffff04c5"), 228, quiet)
    assert ch.motion is None and ch.alarm == (30, 8, 4)
    with pytest.raises(ValueError, match="unexpected alarm"):
        ch.respond("write", TX, bytes.fromhex("e2fe1638220c02a1"), 235, quiet)
    detail = "Start massage before changing its levels"
    assert not ch.intended("running:massage_wave_next", "ValueError", detail, declared=True)
    assert not ch.intended("massage_wave_next", "ValueError", "other", declared=True)
    assert not bf.intended("massage_wave_next", "ValueError", detail, declared=True)


def test_matching_roles_require_ordinary_write_and_use_the_last_service() -> None:
    _, layout = wire_inputs.case(DUPLICATE)
    route = Route("bf", None, "arbitrary", layout, {})
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, BfCherish)
    with pytest.raises(ValueError, match="last discovered FFE9"):
        recipe.bed.respond_gatt("write", FIRST, TX, bytes.fromhex(RELEASE), 0, lambda *_: None)
    layout["properties"][TX] = ["write-without-response"]
    assert build(route) is None


def _tap(frame: str) -> list[tuple[int, str]]:
    return [*((t, frame) for t in range(0, 2000, 200)), (1807, RELEASE)]


@pytest.mark.parametrize("sid", ["bf", DUPLICATE, "cherish"])
@pytest.mark.parametrize("instant", [0, 1])
def test_app_frames_and_releases(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = {**case["commands"], **delta.get("commands", {})}
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    subscriptions = []
    writes: Writes = defaultdict(list)
    targets = delta.get("gatt_services", info.get("gatt_services", {}))
    for i, op in enumerate(ops, 1):
        if op.kind == "notify":
            assert op.characteristic == RX
            subscriptions.append((op.command, targets.get(str(i))))
        else:
            assert op.kind is True and op.characteristic == TX
            if sid == DUPLICATE:
                assert targets[str(i)] == LAST
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert {op.payload.hex() for op in ops if op.payload.startswith(b"\xe5")} == {
        f for f in FROZEN_FRAMES[info["bed_type"]] if f.startswith("e5")
    }
    if sid == DUPLICATE:
        reconnect = "reconnect:fault:link_loss"
        assert subscriptions == [(cmd, s) for cmd in ("connect", reconnect) for s in (FIRST, LAST)]
        fault = rows["fault:link_loss"]
        assert (
            fault["intended"] and fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 200
        )
        assert writes["fault:link_loss"] == [(0, BACK[0])]
        assert device[2] == [
            fault["at_ms"] + 75,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        assert rows[reconnect]["handles"] == [[258, TX], [259, RX], [261, TX], [262, RX]]
        assert writes["after_reconnect:back_up"] == _tap(BACK[0])
    else:
        assert subscriptions == [("connect", None)]

    cherish = sid == "cherish"
    stop = CH_STOP if cherish else BF_STOP
    axes = {"back": BACK, "legs": LEGS}
    if cherish:
        for direction, key in zip(("up", "down"), BOTH, strict=True):
            rejected = rows[f"head_{direction}"]
            assert (
                rejected["intended"]
                and rejected["error"] == "ValueError"
                and not rejected["writes"]
            )
            assert writes[f"button:bf_cherish_both_{direction}"] == _tap(key)
        _check_cherish(rows, writes, published)
    else:
        axes["head"] = HEAD
    for axis, keys in axes.items():
        for action, direction, key in zip(("open", "close"), ("up", "down"), keys, strict=True):
            assert writes[f"{axis}_{direction}"] == writes[f"cover:{axis}_{action}"] == _tap(key)
            assert writes[f"stop:{axis}_{action}"] == [
                (0, key),
                (200, key),
                (400, RELEASE),
                (407, RELEASE),
                (414, stop),
            ]
        assert writes[f"cover:{axis}_stop"] == writes[f"{axis}_stop"] == [(0, RELEASE)]
    assert writes["stop_all"] == [(0, RELEASE), (7, stop)]
    for name, (bf_frame, cherish_frame) in PRESETS.items():
        assert writes[name] == [(0, cherish_frame if cherish else bf_frame)]
    if cherish:
        assert writes["lights_toggle"] == writes["lights_on"] == [(0, "e5fe1631000001d4")]
        assert writes["lights_off"] == [(0, "e5fe1631000000d5")]
    else:
        assert not any(name.startswith("lights_") for name in writes)
    assert writes["memory:recall_then_stop"] == [
        (0, "e5fe1621000006df" if cherish else "e5fe1601000009fc"),
        (7, stop),
    ]
    # A tap after a save recalls the saved position, where BF's own click count would stop.
    assert writes["memory_recall_2"] == [
        (0, "e5fe1621000006df" if cherish else "e5fe1601000009fc")
    ]
    for end, deadline, count, cleanup in (
        ("expire", 2000, 11, [(2007, RELEASE)]),
        ("stop", 1375, 7, [(1375, RELEASE), (1382, RELEASE), (1389, stop)]),
    ):
        row = rows[f"lease:{end}"]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert writes[f"lease:{end}"] == [*((i * 200, BACK[1]) for i in range(count)), *cleanup]

    assert info["time_controls"] == ["alarm"]
    clock = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )
    _check_alarm(sid, start, ops, device, published)


def _check_cherish(rows: dict, writes: Writes, published: list) -> None:
    start = [(107, "e5fe1610000021d5"), (314, "e5fe1610000011e5")]
    assert writes["massage_toggle"] == [(0, "e5fe1610000030c6"), *start]
    assert writes["massage:restart"] == [(0, "e5fe1610000032c4"), *start]
    assert (
        writes["massage_off"]
        == writes["massage:finish"]
        == [(0, "e5fe1610000010e6"), (107, "e5fe1610000020d6")]
    )
    for minutes, frame in (
        (10, "e5fe1610000030c6"),
        (20, "e5fe1610000031c5"),
        (30, "e5fe1610000032c4"),
    ):
        key = f"massage_timer_{minutes}"
        assert writes[key] == [(0, frame)]
        assert [rows[key]["at_ms"] + 7, 0, "state", "massage_timer", minutes] in published
    for field, action, values in (
        (
            "intensity",
            "massage_intensity_up",
            ("e5fe1610000011e5", "e5fe1610000012e4", "e5fe1610000013e3"),
        ),
        ("wave", "massage_wave_next", ("e5fe1610000021d5", "e5fe1610000022d4", "e5fe1610000023d3")),
    ):
        key = f"bf_cherish_{field}"
        for level, frame in enumerate(values, 1):
            name = action if level == 2 else f"number:{key}={level}"
            after = "massage_off" if level == 2 else "massage_timer_30"
            off, on = rows[name], rows["running:" + name]
            assert rows[after]["step"] < off["step"] < rows["massage:restart"]["step"] < on["step"]
            assert off["error"] == "ValueError" and off["intended"] and not off["writes"]
            assert on["call"] == off["call"] and writes["running:" + name] == [(0, frame)]
            assert [on["at_ms"] + 7, 0, "state", key, level] in published


def _check_alarm(
    sid: str, start: datetime, ops: list[wire_contract.Operation], device: list, published: list
) -> None:
    cherish = sid == "cherish"
    requests = [(i, op) for i, op in enumerate(ops, 1) if op.payload and op.payload[0] != 0xE5]
    names = (
        ["alarm:memory_b", "alarm:disable", "alarm:disable"]
        if cherish
        else [
            "button:bf_query_alarm",
            "alarm:memory_b",
            "alarm:read_enabled",
            "alarm:disable",
            "alarm:disable",
            "alarm:read_disabled",
        ]
    )
    assert [op.command for _, op in requests] == names
    for index, (_, op) in enumerate(requests):
        now = start + timedelta(milliseconds=op.at_ms)
        clock = bytes((now.second, now.minute, now.hour))
        day = now.isoweekday() % 7
        if op.command == "alarm:memory_b":
            # Friday -> Saturday and Thursday -> Thursday at the two instants.
            day_mask = {5: 0x40, 4: 0x10}[day]
            expected = (
                b"\xea\xfe\x16" + clock + bytes.fromhex("2d02ffffff06")
                if cherish
                else (b"\xeb\xfe\x16" + clock + bytes((45, 2, day, day_mask, 0, 0, 249)))
            )
        elif op.command == "alarm:disable":
            expected = b"\xea\xfe\x16" + clock + b"\xff" * 6
            if not cherish and index == 3:
                expected = b"\xeb\xfe\x16" + clock + bytes((255, 255, day)) + b"\xff" * 4
        else:
            expected = b"\xe2\xfe\x16" + clock + bytes([day])
        assert op.payload[:-1] == expected and sum(op.payload) % 256 == 255

    def state(at: int) -> dict:
        return {key: value for t, _, _, key, value in published if t == at}

    for action, value in (("alarm:memory_b", "enabled"), ("alarm:disable", "disabled")):
        at = max(op.at_ms for _, op in requests if op.command == action) + 7
        fields = state(at)
        assert fields["bf_cherish_alarm_source"] == "commanded"
        assert fields["bf_cherish_alarm"] == value
        assert fields["bf_cherish_alarm_memory"] == "memory_2"
        assert (fields["bf_cherish_alarm_hour"], fields["bf_cherish_alarm_minute"]) == (2, 45)
    if cherish:
        assert not device
        return
    reported = [row for row in published if row[3:] == ["bf_cherish_alarm_source", "reported"]]
    assert len(reported) == 3
    for (trigger, op), frame, memory, subscription in zip(
        ((i, op) for i, op in requests if op.payload[0] == 0xE2),
        (INITIAL, "e2fe162d0200000000f9", DISABLED),
        ("memory_1", "memory_2", "none"),
        (1, 3, 3) if sid == DUPLICATE else (0, 0, 0),
        strict=True,
    ):
        at = op.at_ms + 7
        replies = [row for row in device if row[1] == trigger]
        expected = [[at, trigger, "notify", RX, frame, subscription]]
        if sid == DUPLICATE:
            expected.insert(0, [at, trigger, "notify", RX, STALE, subscription - 1])
        assert replies == expected
        ordinal = device.index(replies[-1]) + 1
        assert [at, ordinal, "state", "bf_cherish_alarm_source", "reported"] in reported
        fields = state(at)
        now = start + timedelta(milliseconds=at)
        data = bytes.fromhex(frame)
        assert fields["bf_cherish_alarm"] == ("disabled" if frame == DISABLED else "enabled")
        assert fields["bf_cherish_alarm_memory"] == memory
        assert fields["bf_cherish_alarm_raw_selector"] == data[9]
        assert fields["bf_cherish_alarm_hour"] == (now.hour if frame == DISABLED else data[4])
        assert fields["bf_cherish_alarm_minute"] == (now.minute if frame == DISABLED else data[3])


def test_replay_rejects_a_stale_bf_alarm_and_a_swapped_cherish_level() -> None:
    snapshot = wire_store.load(family=FAMILY)
    events = snapshot["scenarios"]["bf"]["info"]["device"]
    levels = snapshot["scenarios"]["cherish"]["commands"]
    selected = ["bf", "cherish"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, selected, require_full=True)) == {}
        events[1][4] = events[0][4]
        levels["running:massage_wave_next"]["writes"][0][3] = "e5fe1610000012e4"
        failure = runner.run(wire_snapshot.replay(snapshot, selected, require_full=True))
        assert "published" in failure["bf"]
        assert "command running:massage_wave_next write 0" in failure["cherish"]
