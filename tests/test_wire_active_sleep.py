"""Verify Active Sleep's A96 wire literals and stateful receiver."""

from dataclasses import replace

import pytest

from custom_components.adjustable_bed.beds.active_sleep.controller import ActiveSleepController
from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Recipe, Route
from scripts.wire_beds.active_sleep import _Bed, build
from scripts.wire_inputs import case

_CHANNEL = "06d1e5e7-79ad-4a71-8faa-373789f7d93c"
_START = ["810081", "820082", "84103031323334353637383941424344454692"]
_HEAD_UP = "b405027f7f7f7fb3"
_HEIGHT_DOWN = "b405077f7f7f7fb6"
_STOP = "b405007f7f7f7fb1"
_A96_CAPTURED_VECTORS = {
    *_START,
    _HEAD_UP,
    _HEIGHT_DOWN,
    _STOP,
    "b405017f7f7f7fb0",
    "b405037f7f7f7fb2",
    "b405047f7f7f7fb5",
    "b405057f7f7f7fb4",
    "b405067f7f7f7fb7",
    "b405087f7f7f7fb9",
    "b405097f7f7f7fb8",
    "b405107f7f7f7fa1",
    "b405117f7f7f7fa0",
    "b100b1",
    "b200b2",
    "c100c1",
    "a200a2",
    "b303000000b0",
    "b303010001b0",
}


def test_rejects_corrupt_release_and_stops_reporting_travel_after_stop() -> None:
    scenario, layout = case("active_sleep")
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "renamed", layout, {}))
    assert recipe is not None
    reports: list[str] = []

    def notify(uuid: str, payload: bytes) -> None:
        assert uuid == _CHANNEL
        reports.append(payload.hex())

    def write(command: str, time_ms: int) -> None:
        recipe.bed.respond("write", _CHANNEL, bytes.fromhex(command), time_ms, notify)

    with pytest.raises(ValueError, match="subscribed write characteristic"):
        write(_START[0], 0)
    recipe.bed.respond("subscribe", _CHANNEL, b"", 0, notify)
    with pytest.raises(ValueError, match="in order"):
        write(_START[2], 0)
    for frame in _START:
        write(frame, 0)

    write(_HEAD_UP, 50)
    write(_HEAD_UP, 257)
    # B4 writes and 34 reports share the selector. Synthetic head moved by 2 degrees.
    assert reports[-2:] == ["3406020a052a0000", "3406020c052a0000"]
    with pytest.raises(ValueError, match="checksum"):
        write("b405007f7f7f7fb0", 457)
    with pytest.raises(ValueError, match="without STOP"):
        recipe.bed.respond("before", "-", b"", 457, notify)

    write(_STOP, 457)
    write("b200b2", 1457)
    assert reports[-2:] == ["3406000e052a0000", "32080e052a0000000000"]


def test_mattress_write_uses_only_the_send_side_fukatto_bit() -> None:
    bed = _Bed()
    replies = []

    def notify(_uuid: str, data: bytes) -> None:
        replies.append(data)

    bed.respond("subscribe", _CHANNEL, b"", 0, notify)
    for frame in (*_START, "c100c1", "c2042143659352"):
        bed.respond("write", _CHANNEL, bytes.fromhex(frame), 0, notify)
    # The read parser accepts either bit, but the sender only sets bit 4.
    with pytest.raises(ValueError, match="Fukatto"):
        bed.respond("write", _CHANNEL, bytes.fromhex("c204214365a362"), 0, notify)
    bed.respond("write", _CHANNEL, bytes.fromhex("c100c1"), 0, notify)
    assert replies[-1][2:6].hex() == "21436593"


@pytest.mark.parametrize("base", [True, False], ids=["base-only", "mattress-only"])
async def test_product_gates_and_reauthentication(base: bool) -> None:
    scenario, layout = case("active_sleep")
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    recipe = Recipe(_Bed(base=base, mattress=not base, analyzer=False))
    client = wire_snapshot.ModelClient(recorder, layout, recipe)
    denied = replace(scenario, entry_data={"active_sleep_auth_id": "1123456789ABCDEF"})

    with wire_snapshot.virtual_time(clock):
        rejected = await wire_snapshot._build(denied, client)
        result = await wire_snapshot._connect(rejected, recorder, clock)
        assert result["error"] == "ServiceValidationError"
        assert (
            result["detail"]
            == "The bed rejected the existing authentication ID. Check it in Configure."
        )
        assert [frame.hex() for _, _, kind, frame in recorder.events if kind is True] == [
            *_START[:2],
            "84103131323334353637383941424344454693",
        ]
        assert recorder.device[-1][4] == "040101"

        await client.disconnect()
        client.is_connected = True
        controller = await wire_snapshot._build(scenario, client)
        assert isinstance(controller, ActiveSleepController)
        result = await wire_snapshot._connect(controller, recorder, clock)
        assert result["status"] == "ok", result
        queries = ["b100b1", "b200b2"] if base else ["c100c1"]
        assert [frame.hex() for _, _, kind, frame in recorder.events if kind is True] == [
            *_START,
            *queries,
        ]
        assert tuple(spec.key for spec in controller.motor_control_specs) == (
            ("head", "legs", "height", "tilt") if base else ()
        )
        assert len(controller.controller_number_specs) == (0 if base else 6)
        assert not controller.supports_clock_sync
        assert controller.alarm_capability is None

    client.check_model()


@pytest.mark.parametrize("instant", [0, 1])
def test_capture_records_renewed_motion_and_confirmed_controls(instant: int) -> None:
    data = wire_store.load(family="active_sleep")
    capture = data["scenarios"]["active_sleep"]
    stream = wire_contract.timeline(capture, data["chars"], instant)
    rows = capture["commands"]

    def writes(name: str) -> list[tuple[int, str]]:
        start = rows[name]["at_ms"]
        return [
            (op.at_ms - start, op.payload.hex())
            for op in stream.operations
            if op.command == name and op.kind is True
        ]

    def values(name: str, key: str) -> list[int | str]:
        triggers = {i for i, op in enumerate(stream.operations, 1) if op.command == name}
        events = {i for i, row in enumerate(stream.device, 1) if row[1] in triggers}
        return [
            value
            for _, event, _, field, value in stream.published
            if field == key and event in events
        ]

    assert capture["info"]["receiver"] == "model"
    assert capture["info"]["time_controls"] == []
    assert not capture["info"].get("gaps")
    assert stream.operations[0] == (0, "connect", _CHANNEL, "notify", b"")
    assert all(op.kind is True and op.characteristic == _CHANNEL for op in stream.operations[1:])
    assert _A96_CAPTURED_VECTORS.issubset(op.payload.hex() for op in stream.operations[1:])
    assert writes("connect") == list(
        zip(
            range(0, 42, 7),
            [*_START, "b100b1", "b200b2", "c100c1"],
            strict=True,
        )
    )

    for end, deadline, stops in (("expire", 2000, (2200,)), ("stop", 1375, (1575, 1782))):
        name = f"lease:{end}"
        moves = [(t, _HEAD_UP) for t in range(50, deadline, 207)]
        assert rows[name]["call"]["renew_after_ms"] == 600
        assert rows[name]["ended_ms"] == deadline
        assert rows[name]["before_release"] == len(moves)
        assert writes(name) == [*moves, *((t, _STOP) for t in stops)]
        head = values(name, "head")
        assert len(head) == len(moves) + len(stops)
        assert head == sorted(head) and head[0] < head[-1]

    lock = "switch:active_sleep_lock_head=on"
    assert writes(lock) == [(0, "b200b2"), (7, "b303010001b0"), (14, "b200b2")]
    assert values(lock, "active_sleep_lock_head") == [False, True]

    pressure = "number:active_sleep_firmness_head=1"
    assert writes(pressure) == [(0, "c100c1"), (7, "c204a1aaaa8fe8"), (14, "c100c1")]
    assert values(pressure, "active_sleep_pressure_head") == [10, 1]
    assert values(pressure, "active_sleep_pressure_shoulder") == [10, 10]
    assert values("read_positions", "active_sleep_respiration") == [15]
    assert values("read_positions", "active_sleep_heart") == [72]

    assert rows["button:active_sleep_height_ack"]["intended"]
    assert rows["height:blocked"]["intended"]
    assert writes("height:blocked") == writes("height:acknowledge") == []
    assert values("height:approach_warning", "active_sleep_height") == [42, 39, 37, 35, 33, 31, 27]
    assert values("height:acknowledged_move", "active_sleep_height") == [27, 25, 23, 20]
    lowered = writes("height:acknowledged_move")
    assert lowered[0] == (50, _HEIGHT_DOWN)
    assert lowered[-1][1] == _STOP
    boundary = rows["height:blocked"]["at_ms"]
    assert [
        value
        for at, _, _, key, value in stream.published
        if at == boundary and key == "active_sleep_height_warning"
    ] == [True, False]


async def test_replay_rejects_a_movement_echo_in_place_of_stop() -> None:
    data = wire_store.load(family="active_sleep")
    scenario = data["scenarios"]["active_sleep"]
    stream = wire_contract.timeline(scenario, data["chars"], 0)
    (release,) = (
        index
        for index, op in enumerate(stream.operations, 1)
        if op.command == "lease:expire" and op.payload.hex() == _STOP
    )
    (reply,) = (event for event in scenario["info"]["device"] if event[1] == release)
    assert reply[4].startswith("340600")
    reply[4] = "340602" + reply[4][6:]
    failures = await wire_snapshot.replay(data, ["active_sleep"], require_full=True)
    assert "lease:expire" in failures["active_sleep"]
