"""Exercise the A63 Vindö 1.0.18 vectors and the controller's captured motion."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.position_seek import PositionFeedbackError
from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.vindo import Vindo, build

# Frozen report's GATT roles and two-byte vectors.
WRITE = "99fa0002-338a-1024-8a49-009c0215f78a"
FOOT = "99fa0027-338a-1024-8a49-009c0215f78a"
HEAD = "99fa0028-338a-1024-8a49-009c0215f78a"
STOP = bytes.fromhex("ff00")


async def test_receiver_motion_requires_subscriptions_and_a_valid_frame() -> None:
    clock = wire_snapshot.FakeClock()
    bed = Vindo()
    reports: list[tuple[str, bytes]] = []

    def notify(char: str, data: bytes) -> None:
        reports.append((char, data))

    def send(frame: str) -> None:
        bed.respond("write", WRITE, bytes.fromhex(frame), round(clock.now * 1000), notify)

    with wire_snapshot.virtual_time(clock):
        with pytest.raises(ValueError, match="after both subscriptions"):
            send("3700")
        bed.respond("subscribe", FOOT, b"", 0, notify)
        bed.respond("subscribe", HEAD, b"", 0, notify)
        assert reports == [(FOOT, b"\x73\x00"), (HEAD, b"\xac\x00")]

        send("3700")  # Both axes up.
        await asyncio.sleep(0.250)
        assert reports[-2:] == [(FOOT, b"\x7d\x00"), (HEAD, b"\xb8\x00")]
        with pytest.raises(ValueError, match="expected Vindö control frame"):
            send("3501")  # Alter the zero padding on the mixed-direction vector.
        send("ff00")
        assert reports[-2:] == [(FOOT, b"\x82\x00"), (HEAD, b"\xbe\x00")]
        await asyncio.sleep(0.750)
        assert len(reports) == 6

        send("3500")  # Back up, legs down. Let the synthetic watchdog expire.
        await asyncio.sleep(0.900)
        assert reports[-2:] == [(FOOT, b"\x5b\x00"), (HEAD, b"\xef\x00")]
        after_expiry = len(reports)
        await asyncio.sleep(0.750)
        assert len(reports) == after_expiry

        send("9200")
        send("9e00")
        assert bed.light and bed.brightness == 4
        send("9300")
        send("9100")
        send("8100")
        assert not bed.light and bed.massage and bed.massage_mode == 1
        assert len(reports) == after_expiry


async def test_seek_requires_fresh_samples_on_the_current_link() -> None:
    scenario, layout = wire_inputs.case("vindo")
    route = Route("vindo", None, "arbitrary-label", layout, scenario.entry_data)
    first, second = build(route), build(route)
    assert first is not None and second is not None and first.bed is not second.bed
    assert build(Route("vindo", None, "vindo", {}, scenario.entry_data)) is None
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.virtual_time(clock):
        configured, client = wire_snapshot.capture_client(scenario, recorder, layout)
        controller = await wire_snapshot._build(configured, client)
        assert (await wire_snapshot._connect(controller, recorder, clock))["status"] == "ok"
        await asyncio.sleep(2.1)  # Age both initial samples beyond the controller's limit.

        recorder.events.clear()
        with pytest.raises(PositionFeedbackError, match="has not reported where back is"):
            await controller.set_motor_position("back", 300)
        with pytest.raises(HomeAssistantError, match="has not reported a recent position"):
            await controller.preset_tv()
        with pytest.raises(ServiceValidationError, match="memory 1 was not saved"):
            await controller.program_memory(1)
        assert recorder.events == []
        assert controller.persisted_app_state == {}

        clock.begin_phase()
        asyncio.get_running_loop().call_later(0.173, client.respond, "sample", "before", "-")
        await controller.preset_tv()
        writes = [(round(at * 1000), data.hex()) for at, _, kind, data in recorder.events
                  if kind is True]
        assert writes[0] == (173, "3500")  # First fresh pair is 172/115, TV targets 340/50.
        assert writes[-1][1] == "ff00"
        await controller.program_memory(1)
        assert controller.persisted_app_state["1"] == pytest.approx((340, 50), abs=15)


@pytest.mark.parametrize("instant", [0, 1])
def test_capture_follows_presets_and_saved_position_and_releases(instant: int) -> None:
    snapshot = wire_store.load(family="vindo")
    case = snapshot["scenarios"]["vindo"]
    commands = case["commands"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert case["info"]["time_controls"] == []
    assert [(op.kind, op.characteristic) for op in trace.operations if op.command == "connect"] == [
        ("notify", FOOT), ("notify", HEAD),
    ]
    assert [(op.kind, op.characteristic) for op in trace.operations if op.command == "stop_notify"] == [
        ("unnotify", FOOT), ("unnotify", HEAD),
    ]
    assert all(op.kind is True and op.characteristic == WRITE for op in trace.operations
               if op.command not in {"connect", "stop_notify"})

    def writes(name: str) -> list[wire_contract.Operation]:
        return [op for op in trace.operations if op.command == name and op.kind is True]

    def final_counts(name: str) -> tuple[int, int]:
        trigger = next(index for index, op in enumerate(trace.operations, 1)
                       if op.command == name and op.payload == STOP)
        counts = {char: int.from_bytes(bytes.fromhex(frame), "little")
                  for _, source, kind, char, frame, _ in trace.device
                  if source == trigger and kind == "notify"}
        return counts[HEAD], counts[FOOT]

    # A63 E-feedback maps the first little-endian reports to the display scale.
    for index, (sample, report) in enumerate(zip(trace.device, trace.published, strict=True), 1):
        at, _, received, char, frame, _ = sample
        axis, scale = ("back", 423) if char == HEAD else ("legs", 319.6)
        assert received == "notify" and char in (HEAD, FOOT) and len(frame) == 4
        raw = int.from_bytes(bytes.fromhex(frame), "little")
        published_at, source, kind, key, value = report
        assert (published_at, source, kind, key) == (at, index, "position", axis)
        assert value == pytest.approx(min(100, max(0, 100 * (raw / scale - 0.06))))

    for name, target in (
        ("preset_tv", (340, 50)),
        ("preset_reading", (400, 180)),
        ("button:vindo_preset_rest", (150, 130)),
        ("button:vindo_preset_sleep", (0, 0)),
        ("button:vindo_preset_work", (400, 250)),
    ):
        assert len(writes(name)) > 2
        assert final_counts(name) == pytest.approx(target, abs=15)
    assert {op.payload.hex() for op in writes("preset_tv")} == {"3700", "0b00", "ff00"}
    assert commands["memory_recall_1"]["error"] == "ServiceValidationError"
    assert commands["memory_recall_1"]["intended"]
    assert not writes("memory_recall_1")
    for slot in range(1, 6):
        assert commands[f"memory_program_{slot}"]["status"] == "no_writes"
    assert final_counts("memory_recall_1:saved") == pytest.approx(final_counts("preset_tv"), abs=15)
    assert [op.payload.hex() for op in writes("button:vindo_identify")] == [
        "9200", "9300", "9200", "9300",
    ]
    assert [op.payload.hex() for op in writes("button:vindo_massage_pattern_1")] == [
        "8000", "9100", "8100",
    ]

    for ending, deadline, refreshes, stops in (("expire", 2000, 7, 1), ("stop", 1375, 5, 2)):
        name = f"lease:{ending}"
        rows = writes(name)
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == refreshes
        assert [(op.at_ms - rows[0].at_ms, op.payload.hex()) for op in rows] == [
            *((index * 307, "0a00") for index in range(refreshes)),
            *((deadline + index * 7, "ff00") for index in range(stops)),
        ]
    expired = final_counts("lease:expire")
    stopped = final_counts("lease:stop")
    assert final_counts("button:vindo_preset_work")[0] > expired[0] > stopped[0] > 0
    assert expired[1] == stopped[1]
