"""Glideaway Motion 1.0.3 P1 keys, local alarm timing and N1–N5 notification examples."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds.glideaway_motion import Glideaway

TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
AXES = {
    "back": ("e6fe16010000000004", "e6fe16020000000003"),
    "feet": ("e6fe16040000000001", "e6fe160800000000fd"),
    "both": ("e6fe16050000000000", "e6fe160a00000000fb"),
    "tilt": ("e6fe161000000000f5", "e6fe162000000000e5"),
    "bed_height": ("e6fe164000000000c5", "e6fe16800000000085"),
}
EXTRAS = {
    "lights_toggle": "e6fe16000002000003",
    "massage_intensity_up": "e6fe16000c000000f9",
    "massage_intensity_down": "e6fe16000080010084",
    "massage_wave_frequency_up": "e6fe160000001000f5",
    "massage_wave_frequency_down": "e6fe16000000040001",
    "massage_mode_step": "e6fe16000200000003",
    "massage_off": "e6fe16000100000004",
}
STOP = "e6fe16000000000005"
QUERY = "e28003009a"
ALARM = "ed8003061e0411000000000000000056"
UP = AXES["back"][0]
type Writes = dict[str, list[tuple[int, str]]]


def test_receiver_rejects_missing_release_and_unsupported_layout_keys() -> None:
    bed = Glideaway("motion_400")

    def send(frame: str, at: int) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), at, lambda *_: None)

    with pytest.raises(ValueError, match="unexpected"):
        send(UP, 0)
    bed.respond("subscribe", RX, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="absent"):
        send(AXES["tilt"][0], 0)
    send(UP, 0)
    with pytest.raises(ValueError, match="early"):
        send(UP, 299)
    with pytest.raises(ValueError, match="changed"):
        send(AXES["feet"][1], 300)
    for i in (1, 2):
        with pytest.raises(ValueError, match="unfinished"):
            bed.respond("before", "-", b"", 300 * i, lambda *_: None)
        send(STOP, 300 * i)
    send(QUERY, 607)
    with pytest.raises(ValueError, match="second alarm query"):
        send(UP, 907)
    send(QUERY, 907)
    with pytest.raises(ValueError, match="preceding RTC"):
        send(ALARM, 1307)
    send("e780017e0a02ff050603", 1307)  # V29, 00:05:06 local time
    with pytest.raises(ValueError, match="alarm fields"):
        send(ALARM, 1614)  # V26 is a valid frame, but has the wrong day for V29.
    assert not bed.intended(
        "head_up", "ValueError", "motion_400 has no tilt control", declared=True
    )


def _gesture(frame: str, count: int = 1, until: int = 300) -> list[tuple[int, str]]:
    return [*((300 * i, frame) for i in range(count)), (until + 300, STOP), (until + 607, STOP)]


def test_model_selection_is_required() -> None:
    case = wire_store.load(family="glideaway_motion")["scenarios"]["glideaway_motion:unselected"]
    wire_store.require_full(case)
    assert wire_contract.verified_selection_refusal(case)
    assert not case["commands"] and not case["info"]["device"]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "suffix", ["", ":props_wwr", ":props_write", ":motion_450", ":motion_500", ":motion_600"]
)
def test_manual_layout_and_traffic(suffix: str, instant: int) -> None:
    snapshot = wire_store.load(family="glideaway_motion")
    case = snapshot["scenarios"]["glideaway_motion" + suffix]
    wire_store.require_full(case)
    info = case["info"]
    model = suffix[1:] if suffix.startswith(":motion") else "motion_400"
    assert info["setup"]["protocol_variant"] == model
    assert info["time_controls"] == ["clock", "alarm"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in timeline.operations:
        if op.kind == "notify":
            assert op.characteristic == RX
            subscriptions.append(op.command)
        else:
            assert op.characteristic == TX and op.kind is (suffix == ":props_write")
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    axes = {"back", "feet"}
    if model != "motion_400":
        axes.add("bed_height")
    if model in ("motion_400", "motion_500"):
        axes.add("both")
    if model == "motion_600":
        axes.add("tilt")
        assert subscriptions == ["connect", "reconnect:fault:link_loss"]
        assert rows["fault:link_loss"]["intended"] and rows["fault:link_loss"]["elapsed_ms"] == 900
        assert writes["fault:link_loss"] == [(0, UP)]
        assert writes["after_reconnect:back_up"] == _gesture(UP, 10, 3000)
    else:
        assert subscriptions == ["connect"]
    assert {name for name in rows if name.startswith("cover:") and name.endswith("_open")} == {
        f"cover:{axis}_open" for axis in axes
    }
    for axis in axes:
        for action, key in zip(("open", "close"), AXES[axis], strict=True):
            assert writes[f"cover:{axis}_{action}"] == _gesture(key, 10, 3000)
        assert writes[f"cover:{axis}_stop"] == [(300, STOP), (607, STOP)]
    for name, key in zip(("head_up", "head_down"), AXES["tilt"], strict=True):
        if "tilt" in axes:
            assert writes[name] == _gesture(key, 10, 3000)
        else:
            assert rows[name]["intended"] and not writes[name]
    for name, key in EXTRAS.items():
        if model in ("motion_500", "motion_600"):
            assert writes[name] == _gesture(key)
        else:
            assert rows[name]["intended"] and not writes[name]
    assert writes["preset_flat"] == _gesture("e6fe160000000800fd")
    assert writes["preset_anti_snore"] == _gesture("e6fe16008000000085")
    assert writes["preset_zero_g"] == _gesture("e6fe160010000000f5")
    for slot, frame in enumerate(("e6fe160020000000e5", "e6fe160040000000c5"), 1):
        assert writes[f"memory_recall_{slot}"] == _gesture(frame)
        assert writes[f"memory_program_{slot}"] == _gesture(frame, 18, 5200)
    for name, count, until in (("lease:expire", 7, 2000), ("lease:stop", 5, 1375)):
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (until, count)
        extra = [(2289, STOP), (2596, STOP)] if name == "lease:stop" else []
        assert writes[name] == _gesture(UP, count, until) + extra

    clock = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )
    _check_readback(rows, writes, timeline, model, instant, start)


def _check_readback(
    rows: dict,
    writes: Writes,
    timeline: wire_contract.Timeline,
    model: str,
    instant: int,
    start: datetime,
) -> None:
    def rtc(name: str) -> str:
        now = start + timedelta(milliseconds=rows[name]["at_ms"])
        body = bytes(
            (0xE7, 0x80, 1, 126, now.month - 1, now.day - 1, now.hour - 1, now.minute, now.second)
        )
        return body.hex() + f"{~sum(body) & 255:02x}"

    assert writes["sync_clock"] == [(0, rtc("sync_clock"))]
    initial = (
        # The bed's clock and alarm run an hour behind: 6 is 7 AM.
        ("ed8003173b80130000000000000000aa", 0, 59, "memory_2")
        if model == "motion_600"
        else (ALARM, 7, 30, "memory_1")
    )
    expected = {"button:glideaway_motion_query_alarm": initial}
    for setting, read, frame, hour, minute, wake in (
        (
            "memory_a",
            "a",
            ("ed8003051e401100000000000000001b", "ed8003051e201100000000000000003b")[instant],
            6,
            30,
            "memory_1",
        ),
        (
            "memory_b",
            "b",
            ("ed8003012d201300000000000000002e", "ed8003012d101300000000000000003e")[instant],
            2,
            45,
            "memory_2",
        ),
        (
            "no_preset",
            "no_preset",
            ("ed80030000200000000000000000006f", "ed80030000100000000000000000007f")[instant],
            1,
            0,
            "none",
        ),
        ("disable", "disabled", "ed80030000000000000000000000008f", 0, 0, "none"),
    ):
        name = "alarm:" + setting
        assert writes[name] == [(0, rtc(name)), (307, frame)]
        expected["alarm:read_" + read] = (frame, hour, minute, wake)
    for key in expected:
        assert writes[key] == [(0, QUERY), (207, QUERY)]

    events = []
    states = []
    timers = []
    if model in ("motion_500", "motion_600"):
        timers = [(255, 0), (1, 10), (10, 10), (255, 0)]
    if model == "motion_500":
        timers += [(1, 10), (10, 10), (2, 20), (3, 30), (255, 0)]
        assert writes["timer:cycle"] == [
            (914 * i + t, frame)
            for i in range(4)
            for t, frame in _gesture(EXTRAS["massage_mode_step"])
        ]
        assert writes["timer:off"] == _gesture(EXTRAS["massage_off"])
    subscription = 0
    for index, op in enumerate(timeline.operations, 1):
        name = op.command
        at = op.at_ms + 7
        if name == "fault:link_loss":
            events.append(
                [op.at_ms + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
            )
            subscription = 1
        elif name in expected:
            frame, hour, minute, wake = expected[name]
            events.append([at, index, "notify", RX, frame, subscription])
            for key, value in (
                ("alarm", "off" if name == "alarm:read_disabled" else "on"),
                ("alarm_hour", hour),
                ("alarm_minute", minute),
                ("alarm_wake", wake),
            ):
                states.append([at, len(events), "state", "glideaway_motion_" + key, value])
        elif (
            op.payload.hex() in (EXTRAS["massage_mode_step"], EXTRAS["massage_off"])
            and timeline.operations[index - 2].payload != op.payload
        ):
            raw, minutes = timers.pop(0)
            fragments = {
                255: ["edfe000000000000000000000000ff00"],
                1: ["e7fe0000000000000100"],
                10: ["edfe0000000000000000000000000a00"],
                2: ["f4fe000000000000000000000000000000000002000000"],
                3: ["f4fe00000000000000000000000000000000", "0003000000"],
            }
            events.extend([at, index, "notify", RX, part, subscription] for part in fragments[raw])
            states.append([at, len(events), "state", "glideaway_motion_massage_timer", minutes])
            states.append([at, len(events), "state", "glideaway_motion_massage_timer_raw", raw])
    assert not timers
    assert timeline.device == events
    assert timeline.published == states


def test_replay_rejects_stale_alarm_after_reconnect() -> None:
    snapshot = wire_store.load(family="glideaway_motion")
    sid = "glideaway_motion:motion_600"
    case = snapshot["scenarios"][sid]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        events = case["info"]["device"]
        loss = next(i for i, event in enumerate(events) if event[2] == "disconnect")
        events[loss + 1][4] = events[loss - 1][4]
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert failure.keys() == {sid}
