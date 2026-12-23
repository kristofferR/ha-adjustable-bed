"""Independent Hestia Motion and ComfortBase (ORE) gesture and RTC examples."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.hestia import Hestia, build

TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
BACK = ("e5fe160000000105", "e5fe160000000204")
LEGS = ("e5fe160000000402", "e5fe1600000008fe")
ALTERNATE = ("e5fe160000000501", "e5fe160000000afc")
RELEASE = "e5fe160000000006"
CANCEL = "e5fe1621000000e5"
LIGHTS = ("e5fe1631000001d4", "e5fe1631000000d5")
WAVE = ("e5fe1610000020d6", "e5fe1610000021d5", "e5fe1610000022d4", "e5fe1610000023d3")
INTENSITY = ("e5fe1610000010e6", "e5fe1610000011e5", "e5fe1610000012e4", "e5fe1610000013e3")
type Writes = dict[str, list[tuple[int, str]]]


def _quiet(uuid: str, data: bytes) -> None:
    pytest.fail(f"No semantic reply on {uuid}: {data.hex()}")


def test_gestures_cannot_cross_commands_or_change_direction_without_release() -> None:
    bed = Hestia(None)
    bed.respond("write", TX, bytes.fromhex(BACK[0]), 0, _quiet)
    with pytest.raises(ValueError, match="100 ms"):
        bed.respond("write", TX, bytes.fromhex(BACK[0]), 99, _quiet)
    with pytest.raises(ValueError, match="direction"):
        bed.respond("write", TX, bytes.fromhex(BACK[1]), 100, _quiet)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 200, _quiet)
    bed.respond("write", TX, bytes.fromhex(RELEASE), 200, _quiet)
    with pytest.raises(ValueError, match="wave before intensity"):
        bed.respond("write", TX, bytes.fromhex(INTENSITY[2]), 300, _quiet)
    bed.respond("write", TX, bytes.fromhex(WAVE[1]), 400, _quiet)
    with pytest.raises(ValueError, match="intensity"):
        bed.respond("before", "-", b"", 500, _quiet)
    bed.respond("write", TX, bytes.fromhex(INTENSITY[2]), 500, _quiet)
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", TX, bytes.fromhex("e5fe160000000100"), 600, _quiet)


def test_app_specific_alarm_options_and_receiver_selection() -> None:
    scenario, layout = wire_inputs.case("comfortbase_ore:1")
    route = Route(scenario.bed_type, None, "test", layout, scenario.entry_data)
    recipe = build(route)
    assert recipe is not None
    bed = recipe.bed
    with pytest.raises(ValueError, match="unknown key"):
        bed.respond("write", TX, bytes.fromhex(LIGHTS[0]), 0, _quiet)
    assert not bed.intended("lights_on", "ServiceValidationError", "different", declared=False)
    # A118 disables all enhancement fields for zero intensity. Hestia can retain wave and timer.
    bed.respond("write", TX, bytes.fromhex("eafe162a3a111906ffffff046c"), 0, _quiet)
    zero = bytes.fromhex("eafe162a04031906ff2232045a")
    with pytest.raises(ValueError, match="enhancement"):
        bed.respond("write", TX, zero, 0, _quiet)
    motion = Hestia(None)
    motion.respond("write", TX, zero, 0, _quiet)
    motion.respond("write", TX, bytes.fromhex("eafe1638220c2d071122300400"), 0, _quiet)
    assert build(Route("hestia_motion", None, "test", layout, {})) is None
    assert build(Route("comfortbase", None, "test", layout, scenario.entry_data)) is None
    layout["properties"][TX].append("write")
    assert build(route) is None


def _tap(key: str, motion: bool) -> list[tuple[int, str]]:
    count = 10 if motion else 1
    return [*((i * 107, key) for i in range(count)), (count * 100 + 100, RELEASE)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid", ["hestia_motion", "comfortbase_ore", *(f"comfortbase_ore:{i}" for i in range(1, 6))]
)
def test_receiver_traffic_and_commanded_state(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="hestia")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    motion = sid == "hestia_motion"
    model = info["setup"]["entry_data"].get("product_type")
    lights = model not in ("1", "4")
    response = not motion and model != "1"
    subscriptions = []
    writes: Writes = defaultdict(list)
    for op in ops:
        if op.kind == "notify":
            assert op.characteristic == RX
            subscriptions.append(op.command)
        else:
            assert op.characteristic == TX and op.kind is response
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    path = "hestia_vectors.json" if motion else "comfortbase_ore/vectors.json"
    vectors = json.loads((Path(__file__).parent / "fixtures" / path).read_text())
    keys = {
        v["expected_bytes"]
        for v in vectors
        if v["expected_bytes"].startswith("e5") and "/" not in v["expected_bytes"]
    }
    assert {op.payload.hex() for op in ops if op.payload.startswith(b"\xe5")} == (
        keys if lights else keys.difference(LIGHTS)
    )
    if model == "0":
        pairs = {
            (v["inputs"]["wave"], v["inputs"]["intensity"]): v["expected_bytes"].split(" / ")
            for v in vectors
            if v["inputs"]["kind"] == "massage_on"
        }
        for wave in range(4):
            expected = [WAVE[wave]]
            for level in range(4):
                expected.extend((INTENSITY[level], *pairs[wave, level]))
            assert writes[f"massage:start_wave_{wave}"] == [
                (100 + 107 * i, frame) for i, frame in enumerate(expected)
            ]

    alternate = "tilt" if model in ("0", "1", "4") else "both"
    for axis, pair in (("back", BACK), ("legs", LEGS), (alternate, ALTERNATE)):
        for action, key in zip(("open", "close"), pair, strict=True):
            assert writes[f"cover:{axis}_{action}"] == _tap(key, motion)
        assert writes[f"cover:{axis}_stop"] == [(100, RELEASE)]
    for end, count, deadline in (("expire", 19, 2000), ("stop", 13, 1375)):
        key = "lease:" + end
        row = rows[key]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        # ComfortBase consumes the preempted gesture's cleanup receipt.
        releases = [(deadline + 100, RELEASE)]
        if motion and end == "stop":
            releases.append((deadline + 207, RELEASE))
        assert writes[key] == [*((i * 107, BACK[0]) for i in range(count)), *releases]

    assert writes["memory_program_1"] == [(100, "e5fe1621000014d1")]
    assert writes["memory_program_2"] == [(100, "e5fe1621000016cf")]
    assert writes["memory:repeat_after_move"] == [
        (100, "e5fe1621000004e1"),
        *((107 + t, frame) for t, frame in _tap(LEGS[0], motion)),
        (1314 if motion else 414, CANCEL),
    ]
    for name in ("lights_toggle", "lights_on", "lights_off"):
        if lights:
            on = name != "lights_off"
            assert writes[name] == [(100, LIGHTS[not on])]
            assert [rows[name]["at_ms"] + 107, 0, "state", "under_bed_lights_on", on] in published
        else:
            assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
            assert not writes[name]

    if motion or model == "0":
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 207
        assert writes["fault:link_loss"] == [(0, BACK[0])]
        at = fault["at_ms"] + 55
        assert device == [[at, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]]
        assert [at, 1, "state", "hestia_alarm", None] in published
        assert subscriptions == ["connect", "reconnect:fault:link_loss"]
        assert rows[subscriptions[1]]["handles"] == [[258, TX], [260, RX]]
        assert writes["after_reconnect:back_up"] == _tap(BACK[0], motion)
    else:
        assert not device and subscriptions == ([] if model == "1" else ["connect"])

    clock = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )
    assert info["time_controls"] == ["alarm"]
    _check_massage_and_alarm(rows, writes, published, motion, start)


def _check_massage_and_alarm(
    rows: dict, writes: Writes, published: list, motion: bool, start: datetime
) -> None:
    if motion:
        for wave, intensity in ((0, 0), (1, 2), (2, 1)):
            name = f"massage:level_{intensity}"
            assert writes[name] == [(100, WAVE[wave]), (207, INTENSITY[intensity])]
            assert [
                rows[name]["at_ms"] + 214,
                0,
                "state",
                "hestia_massage",
                bool(intensity),
            ] in published
        assert writes["switch:hestia_massage=on"] == [(100, WAVE[3]), (207, INTENSITY[3])]
    else:
        assert writes["massage:level_2"] == [
            (100, INTENSITY[2]),
            (207, WAVE[3]),
            (314, INTENSITY[2]),
        ]
        assert writes["massage:wave_2"] == [(100, WAVE[2])]
        assert writes["switch:hestia_massage=on"] == [(100, WAVE[0]), (207, INTENSITY[1])]
    assert writes["switch:hestia_massage=off"] == [(100, INTENSITY[0])]
    for name, fields in (
        ("switch:hestia_alarm=on", "3b17ffffff06" if motion else "3b1711203206"),
        ("switch:hestia_alarm=off", "ffffffffffff"),
        ("alarm:memory_a", "190612223204"),
        ("alarm:zero_intensity", "1906ff223204" if motion else "1906ffffff04"),
        ("alarm:disable", "ffffffffffff"),
    ):
        at = rows[name]["at_ms"]
        now = start + timedelta(milliseconds=at)
        payload = (
            bytes.fromhex("eafe16")
            + bytes((now.second, now.minute, now.hour))
            + bytes.fromhex(fields)
        )
        assert writes[name] == [(0, payload.hex() + f"{~sum(payload) & 255:02x}")]
        assert any(
            t == at + 7 and key == "hestia_alarm" and value is (fields != "ffffffffffff")
            for t, _, _, key, value in published
        )


def test_replay_rejects_preset_cancel_substituted_for_motion_release() -> None:
    snapshot = wire_store.load(family="hestia")
    sid = "comfortbase_ore"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        snapshot["scenarios"][sid]["commands"]["lease:stop"]["writes"][-1][3] = CANCEL
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "command lease:stop write" in failure[sid]
