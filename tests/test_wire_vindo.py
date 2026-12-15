"""Vindö 1.0.18 A63 receiver, app-local favourites and recorded GATT traffic."""

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.vindo import Vindo, build

WRITE = "99fa0002-338a-1024-8a49-009c0215f78a"
FOOT = "99fa0027-338a-1024-8a49-009c0215f78a"
HEAD = "99fa0028-338a-1024-8a49-009c0215f78a"
STOP = b"\xff\x00"


def test_receiver_counts_elapsed_motion_until_release() -> None:
    bed = Vindo()
    samples: list[tuple[str, str]] = []

    def notify(char: str, data: bytes) -> None:
        samples.append((char, data.hex()))

    def write(data: str, at_ms: int) -> None:
        bed.respond("write", WRITE, bytes.fromhex(data), at_ms, notify)

    with pytest.raises(ValueError, match="after both subscriptions"):
        write("3700", 0)
    with pytest.raises(ValueError, match="foot, head order"):
        bed.respond("subscribe", HEAD, b"", 0, notify)
    bed.respond("subscribe", FOOT, b"", 0, notify)
    bed.respond("subscribe", HEAD, b"", 0, notify)
    assert samples == [(FOOT, "7300"), (HEAD, "ac00")]
    write("3700", 0)
    write("3500", 500)
    assert samples[-2:] == [(FOOT, "8500"), (HEAD, "c200")]
    with pytest.raises(ValueError, match="two-byte"):
        write("3501", 510)
    with pytest.raises(ValueError, match="Missing Vindö release"):
        bed.respond("before", "-", b"", 1000, notify)
    write("ff00", 1000)
    assert samples[-2:] == [(FOOT, "7300"), (HEAD, "d900")]
    write("9200", 1200)
    write("9100", 1300)
    assert len(samples) == 6
    bed.respond("before", "-", b"", 2500, notify)
    assert samples[-2:] == samples[-4:-2]


@pytest.mark.parametrize(
    ("char", "props", "detail"),
    [
        (WRITE, ["write-without-response"], "Vindö requires control writes with response"),
        (FOOT, ["read"], "Vindö requires both position notification characteristics"),
    ],
)
async def test_invalid_roles_refused_before_subscribing(
    char: str, props: list[str], detail: str
) -> None:
    scenario, layout = wire_inputs.case("vindo")
    route = Route("vindo", None, "arbitrary", layout, scenario.entry_data)
    assert build(route) is not None
    layout["properties"][char] = props
    assert build(route) is None
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.virtual_time(clock):
        configured, client = wire_snapshot.capture_client(scenario, recorder, layout)
        controller = await wire_snapshot._build(configured, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
    assert (result["status"], result["error"], result["detail"]) == ("error", "BleakError", detail)
    assert not result["writes"]


async def test_no_reports_leave_all_original_seek_and_save_errors_visible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Vindo, "_publish", lambda *_: None)
    scenario, layout = wire_inputs.case("vindo")
    captured = await wire_snapshot.capture_scenario(scenario, layout)
    commands = captured["commands"]
    missing = {
        "position_back_50": "PositionFeedbackError",
        "position_legs_50": "PositionFeedbackError",
        "preset_tv": "HomeAssistantError",
        "preset_reading": "HomeAssistantError",
        **{f"button:vindo_preset_{key}": "HomeAssistantError" for key in ("rest", "sleep", "work")},
        **{f"memory_program_{slot}": "ServiceValidationError" for slot in range(1, 6)},
        **{f"memory_recall_{slot}": "ServiceValidationError" for slot in range(2, 6)},
    }
    assert missing.keys() <= set(captured["gaps"])
    for name, error in missing.items():
        row = commands[name]
        assert (row["status"], row["error"], row["writes"]) == ("error", error, [])
        assert "intended" not in row
    assert commands["memory_recall_1"]["intended"]
    assert "intended" not in commands["memory:recall_saved_1"]


@pytest.mark.parametrize("instant", [0, 1])
def test_capture_seeks_saves_releases_and_restores(instant: int) -> None:
    snapshot = wire_store.load(family="vindo")
    case = snapshot["scenarios"]["vindo"]
    info = case["info"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    overlay = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    assert info["time_controls"] == []
    assert [
        (op.command, op.kind, op.characteristic) for op in trace.operations if op.kind is not True
    ] == [
        (action, kind, char)
        for action, kind in (
            ("connect", "notify"),
            ("reconnect:fault:link_loss", "notify"),
            ("link:unsubscribe", "unnotify"),
        )
        for char in (FOOT, HEAD)
    ]
    assert all(op.characteristic == WRITE for op in trace.operations if op.kind is True)

    def writes(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - commands[name]["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == name and op.kind is True
        ]

    def final_counts(name: str) -> tuple[int, int]:
        trigger = next(
            index
            for index, op in enumerate(trace.operations, 1)
            if op.command == name and op.payload == STOP
        )
        counts = {
            char: int.from_bytes(bytes.fromhex(frame), "little")
            for _, source, kind, char, frame, _ in trace.device
            if source == trigger and kind == "notify"
        }
        return counts[HEAD], counts[FOOT]

    # A63 E-feedback. Each publication must come from that exact received sample.
    samples = [(index, row) for index, row in enumerate(trace.device, 1) if row[2] == "notify"]
    for (index, sample), report in zip(samples, trace.published, strict=True):
        at, _, _, char, frame, _ = sample
        axis, scale = ("back", 423) if char == HEAD else ("legs", 319.6)
        assert char in (HEAD, FOOT) and len(frame) == 4
        raw = int.from_bytes(bytes.fromhex(frame), "little")
        published_at, source, kind, key, value = report
        assert (published_at, source, kind, key) == (at, index, "position", axis)
        assert value == pytest.approx(min(100, max(0, 100 * (raw / scale - 0.06))))

    assert writes("preset_flat") == [*((i * 307, "0000") for i in range(66)), (20_000, "ff00")]
    assert final_counts("preset_flat") == (0, 0)
    for name, target in (
        ("preset_tv", (340, 50)),
        ("preset_reading", (400, 180)),
        ("button:vindo_preset_rest", (150, 130)),
        ("button:vindo_preset_sleep", (0, 0)),
        ("button:vindo_preset_work", (400, 250)),
    ):
        assert len(writes(name)) > 2
        assert final_counts(name) == pytest.approx(target, abs=15)
    assert final_counts("position_back_50")[0] == pytest.approx(50, abs=15)
    assert final_counts("position_legs_50")[1] == pytest.approx(50, abs=15)
    assert writes("preset_tv") == [
        (i * 307, frame) for i, frame in enumerate(["3700"] * 5 + ["0b00"] * 20 + ["ff00"])
    ]
    assert commands["memory_recall_1"]["error"] == "ServiceValidationError"
    assert commands["memory_recall_1"]["intended"] and not writes("memory_recall_1")
    for slot in range(1, 6):
        assert commands[f"memory_program_{slot}"]["status"] == "no_writes"
        if slot > 1:
            assert writes(f"memory_recall_{slot}") == [(0, "ff00")]

    for name, frame in (
        ("massage_head_up", "8d00"),
        ("massage_head_down", "8e00"),
        ("massage_foot_up", "8f00"),
        ("massage_foot_down", "9000"),
        ("massage_toggle", "9100"),
        ("lights_on", "9200"),
        ("lights_off", "9300"),
        ("lights_toggle", "9400"),
        ("button:vindo_light_brighter", "9e00"),
        ("button:vindo_light_dimmer", "9f00"),
    ):
        assert writes(name) == [(0, frame)]

    # All five touch favourites active, in their default filtered order (A63-05).
    for pattern in range(1, 6):
        assert writes(f"button:vindo_massage_pattern_{pattern}") == [
            (i * 807, frame) for i, frame in enumerate(["8000", "9100"] + ["8100"] * pattern)
        ]
    assert writes("button:vindo_identify") == [
        (0, "9200"),
        (1007, "9300"),
        (1814, "9200"),
        (2821, "9300"),
    ]

    for ending, deadline, refreshes, stops in (("expire", 2000, 7, 1), ("stop", 1375, 5, 2)):
        name = f"lease:{ending}"
        assert commands[name]["call"]["renew_after_ms"] == 750
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == refreshes
        assert writes(name) == [
            *((i * 307, "0a00") for i in range(refreshes)),
            *((deadline + i * 7, "ff00") for i in range(stops)),
        ]
        moving = [
            (at, int.from_bytes(bytes.fromhex(raw), "little"))
            for _, (at, trigger, _, char, raw, _) in samples
            if isinstance(trigger, int)
            and char == HEAD
            and trace.operations[trigger - 1].command == name
            and trace.operations[trigger - 1].payload == b"\x0a\x00"
        ]
        assert [at - commands[name]["at_ms"] for at, _ in moving] == [
            i * 307 + 7 for i in range(1, refreshes)
        ]
        assert moving[0][1] > moving[-1][1] > final_counts(name)[0]
    assert final_counts("lease:expire")[1] == final_counts("lease:stop")[1]

    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert writes("fault:link_loss") == [(0, "0b00")]
    assert [row for row in trace.device if row[2] != "notify"] == [
        [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = commands["reconnect:fault:link_loss"]["at_ms"]
    assert reconnect == fault["at_ms"] + 307
    assert [(char, raw, sub) for _, (at, _, _, char, raw, sub) in samples if at == reconnect] == [
        (FOOT, "fe00", 2),
        (HEAD, "fc00", 3),
    ]
    assert commands["memory:replace_2"]["status"] == "no_writes"
    for slot, source, first in ((1, "preset_tv", "3500"), (2, "lease:stop", "3600")):
        name = f"memory:recall_saved_{slot}"
        assert writes(name)[0] == (0, first)
        assert final_counts(name) == pytest.approx(final_counts(source), abs=15)


async def test_stale_flat_foot_report_changes_tv_direction() -> None:
    snapshot = wire_store.load(family="vindo")
    case = snapshot["scenarios"]["vindo"]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    trigger = next(
        i
        for i, op in enumerate(trace.operations, 1)
        if op.command == "preset_flat" and op.payload == STOP
    )
    feet = [row for row in case["info"]["device"] if row[3] == FOOT]
    sample = next(row for row in feet if row[1] == trigger)
    stale = next(row for row in feet if row[1] < trigger and row[4] == "3000")
    assert sample[4] != stale[4]
    sample[4] = stale[4]
    failure = await wire_snapshot.replay(snapshot, ["vindo"], require_full=True)
    assert "command preset_tv write" in failure["vindo"]
