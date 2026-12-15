"""Ronco Motion 1.2, replaying the two layouts on all five reported GATT routes."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ronco_motion import RoncoMotion, build
from tests.ronco_motion_vectors import VECTORS

_FAMILY = "ronco_motion"
_CASES = [
    _FAMILY,
    *(f"{_FAMILY}:{layout}:{n}" for layout in ("economy", "premium") for n in range(5)),
]
_SIG = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_LINKS = (
    ("6e400001" + _UART, "6e400002" + _UART, "6e400003" + _UART),
    (
        "0000fee9" + _SIG,
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    (
        "0000fee9-0000-1000-8000-00805f9b34bb",
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    ("0000ffe0" + _SIG, "0000ffe2" + _SIG, "0000ffe1" + _SIG),
    ("0000fff0" + _SIG, "0000fff2" + _SIG, "0000fff1" + _SIG),
)
_FRAME = {v["action"]: v["expected_bytes"] for v in VECTORS}
_START = [
    (0, _FRAME["startup_alarm_query"]),
    (307, _FRAME["startup_led_query"]),
    (614, _FRAME["startup_music_query"]),
]
_SHORT = {
    "preset_flat": "flat",
    "preset_zero_g": "zero_gravity_recall",
    "button:save_zero_g": "zero_gravity_save",
    "preset_anti_snore": "anti_snore_recall",
    "button:save_anti_snore": "anti_snore_save",
    "memory_recall_1": "memory_recall",
    "memory_program_1": "memory_save",
}
_WAKE = {"zero_g": 0x45, "anti_snore": 0x46, "memory_1": 0x2E, "none": 0}
_EXAMPLES = {
    "alarm:525": ("zero_g", 11, 49, "alarm_next_morning"),
    "alarm:tomorrow": ("memory_1", 3, 4, "alarm_same_time"),
    "alarm:one_minute": ("anti_snore", 3, 5, "alarm_one_minute"),
}


def _pair(minutes: int, wake: str) -> list[tuple[int, str]]:
    def frame(kind: int, a: int, b: int) -> str:
        return bytes((0x6E, kind, a, b, (0x6E + kind + a + b) % 256)).hex()

    return [(0, frame(5, minutes % 256, 0)), (127, frame(6, minutes // 256, _WAKE[wake]))]


def _check_countdowns(
    clock: dict, commands: dict, writes: dict[str, list[tuple[int, str]]], sid: str, instant: int
) -> None:
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )
    for wake in _WAKE:
        # Keep the old naive-wall request byte-for-byte. At the second instant
        # it measures from the UTC minute, so it is unsuitable as a local alarm.
        legacy = f"set_alarm:{wake != 'none'}:{wake}"
        alarm = commands[legacy]["call"]["args"][0]["alarm"]
        assert (alarm["reference_time"], alarm["hour"], alarm["minute"], alarm["wake_action"]) == (
            "local_wall",
            7,
            15,
            wake,
        )
        assert writes[legacy] == _pair((251, 640)[instant] if wake != "none" else 0, wake)

    targets = {f"local_alarm:{wake}": (wake, 7, 15, "") for wake in _WAKE}
    if sid == _FAMILY:
        targets.update(_EXAMPLES)
    for name, (wake, hour, minute, literal) in targets.items():
        row = commands[name]
        alarm = row["call"]["args"][0]["alarm"]
        assert (alarm["reference_time"], alarm["hour"], alarm["minute"], alarm["wake_action"]) == (
            "local_start",
            hour,
            minute,
            wake,
        )
        # The second clock crosses a minute before the first alarm is sent.
        now = start + timedelta(milliseconds=row["at_ms"])
        minutes = ((hour - now.hour) * 60 + minute - now.minute) % 1440 or 1440
        if not literal:
            assert minutes == (251, 295)[instant]
        assert writes[name] == _pair(minutes if wake != "none" else 0, wake)
        if literal and not instant:
            assert " ; ".join(payload for _, payload in writes[name]) == _FRAME[literal]


@pytest.mark.parametrize("sid", _CASES)
@pytest.mark.parametrize("instant", (0, 1))
def test_keep_short_and_countdown(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == ["alarm"]
    premium = ":premium:" in sid
    setup = info["setup"]
    assert setup["protocol_variant"] == ("premium" if premium else "economy")
    service, tx, rx = _LINKS[int(sid[-1]) if sid != _FAMILY else 0]
    assert setup["gatt"]["services"] == [[service, [tx, rx]]]
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    assert not any(row.get("intended") for row in commands.values())
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    for op in ops:
        row = commands[op.command]
        if op.kind == "notify":
            assert op.characteristic == rx and op.at_ms == row["at_ms"]
            subscriptions.append(op.command)
            continue
        assert op.characteristic == tx and op.kind is True
        writes[op.command].append((op.at_ms - row["at_ms"], op.payload.hex()))
    assert subscriptions == (
        ["connect", "reconnect:fault:link_loss"] if sid == _FAMILY else ["connect"]
    )
    assert writes["connect"] == _START
    assert commands["head_up"]["at_ms"] == 921

    short = _SHORT.copy()
    axes = {"head": "head", "legs": "leg"}
    if premium:
        axes["pillow"] = "pillow"
        short["button:ronco_motion_light"] = "ubl_toggle_premium"
    else:
        assert not any("pillow" in name or "light" in name for name in commands)
    for name, action in short.items():
        assert writes[name] == [(0, _FRAME[action]), (107, _FRAME["end_short_command"])]
    for axis, stem in axes.items():
        for gesture, direction in (("open", "up"), ("close", "down")):
            command = f"cover:pillow_{gesture}" if axis == "pillow" else f"{axis}_{direction}"
            key = f"{stem}_{direction}" + ("_premium" if axis == "pillow" else "")
            expected = [(i * 107, _FRAME[key]) for i in range(10)]
            assert writes[command] == expected
            assert writes[f"stop:{axis}_{gesture}"] == expected[:3]
    assert {commands[name]["status"] for name in ("head_stop", "legs_stop", "stop_all")} == {
        "no_writes"
    }
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = commands[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert row["ended_ms"] == call["end_after_ms"] == deadline
        assert writes[name] == [(t, _FRAME["head_down"]) for t in range(0, deadline, 107)]
        assert row["before_release"] == len(writes[name])

    _check_countdowns(snapshot["capture"]["instants"][instant], commands, writes, sid, instant)

    # Only the high half of a complete pair can provoke an ACK. Coalesced
    # and partial callbacks must not produce an alarm state of their own.
    states = []
    acknowledged = []
    for index, event in enumerate(device, 1):
        when, trigger, kind, target, packet, _ = event
        if kind == "disconnect":
            states.append([when, index, "state", "ronco_motion_alarm", None])
            continue
        op = ops[trigger - 1]
        assert (kind, target, when) == ("notify", rx, op.at_ms + 7)
        if packet.startswith("6e90"):
            assert op.payload.hex() == _FRAME["startup_music_query"]
            continue
        assert op.payload[:2] == b"\x6e\x06"
        if packet in ("6e070101776e07010278", "6e0701"):
            continue
        delete = op.payload.hex() == _FRAME["alarm_delete_second"]
        assert packet == ("6e07010278" if delete else "6e07010177")
        acknowledged.append(op.command)
        states.append(
            [when, index, "state", "ronco_motion_alarm", "deleted" if delete else "added"]
        )
    assert acknowledged == [
        name for name in commands if commands[name]["call"].get("method") == "configure_alarm"
    ]
    assert [row for row in published if row[2] == "state"] == states

    if sid == _FAMILY:
        assert {event[4] for event in device if event[2] == "notify"} == {
            v["expected_bytes"] for v in VECTORS if "notification" in v["inputs"]
        }
        assert published[2] == [
            621,
            3,
            "diagnostic",
            "received",
            {
                "music_switch": 1,
                "music_play_pause": 1,
                "music_mode_on_off": 1,
                "music_on_off": 1,
                "music_volume": -128,
                "music_intensity": -1,
            },
        ]
        fault = commands["fault:link_loss"]
        assert writes["fault:link_loss"] == [(0, _FRAME["head_up"]), (107, _FRAME["head_up"])]
        assert (fault["status"], fault["elapsed_ms"]) == ("ok", 214)
        assert device[-4] == [
            fault["at_ms"] + 155,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        assert commands["reconnect:fault:link_loss"]["handles"] == [[258, tx], [259, rx]]
        assert writes["reconnect:fault:link_loss"] == _START
        assert writes["after_reconnect:flat"] == writes["preset_flat"]


def test_transaction_boundaries_and_unsupported_controls() -> None:
    _, tx, rx = _LINKS[0]
    bed = RoncoMotion(tx, rx, premium=False, parser_examples=False)
    replies: list[str] = []

    def send(frame: str) -> None:
        bed.respond(
            "write", tx, bytes.fromhex(frame), 0, lambda _, packet: replies.append(packet.hex())
        )

    def boundary() -> None:
        bed.respond("before", "-", b"", 0, lambda *_: None)

    bed.respond("subscribe", rx, b"", 0, lambda *_: None)
    for _, frame in _START:
        send(frame)
    for invalid in (
        "24",
        "6e01012494",
        "6e01002492",
        "6e01003fae",
        "6e01003cab",
        "6e060045b9",
        "6e01006edd",
    ):
        with pytest.raises(ValueError):
            send(invalid)
    send("6e01002493")
    with pytest.raises(ValueError, match="KEEP"):
        send("6e01006edd")
    boundary()
    send("6e010031a0")
    with pytest.raises(ValueError, match="SHORT"):
        send("6e01002493")
    with pytest.raises(ValueError, match="incomplete"):
        boundary()
    send("6e01006edd")
    send("6e05000073")
    with pytest.raises(ValueError, match="incomplete"):
        boundary()
    for invalid in ("6e05010074", "6e060045b9", "6e060645bf", "6e060131a6"):
        with pytest.raises(ValueError, match="pair"):
            send(invalid)
    assert not replies
    send("6e06000074")
    assert replies == ["6e07010278"]


def test_exact_roles_even_with_reversed_w2_suffixes() -> None:
    service, tx, rx = _LINKS[2]
    props = {"*": ["write-without-response"], rx: ["indicate"]}
    layout = {"services": {service: [rx, tx]}, "properties": props}
    route = Route(_FAMILY, "premium", "test", layout, {})
    assert build(route) is not None
    props[tx] = []
    assert build(route) is None
    props[tx] = ["write"]
    layout["services"] = {service: [tx], _LINKS[0][0]: [rx]}
    assert build(route) is None


def test_replay_rejects_added_ack_in_place_of_deleted() -> None:
    sid = "ronco_motion:premium:2"
    snapshot = wire_store.load(family=_FAMILY)
    device = snapshot["scenarios"][sid]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        assert device[3][4] == "6e07010278"
        device[3][4] = device[2][4]
        failures = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "published" in failures[sid]
