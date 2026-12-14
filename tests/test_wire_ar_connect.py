"""AR Connect native bed and headboard transcripts at both frozen instants."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.ar_connect import Headboard, NativeBed

_VECTORS = Path(__file__).parent / "fixtures" / "ar_connect"
_TX = {
    row["id"]: bytes.fromhex(row["expected_hex"])
    for row in json.loads((_VECTORS / "app-vectors.json").read_bytes())
}
_RX = {
    row["id"]: bytes.fromhex(row["input_hex"])
    for row in json.loads((_VECTORS / "parser-vectors.json").read_bytes())
}
_BASE = "-0000-1000-8000-00805f9b34fb"
_NATIVE = "-338a-1024-8a49-009c0215f78a"
_COMMAND, _ERROR, _SPEED, _MASK, _TIMER = (
    "99fa00" + token + _NATIVE for token in ("02", "03", "11", "29", "51")
)
_REFS = ["99fa002" + token + _NATIVE for token in "87654"]
_NAME = "00002a00" + _BASE
_STOP = _TX["gesture.release"]
_CLOCKS = (
    b'{"seconds":5,"minutes":4,"hours":3,"date":2,"day":5,"month":0,"year":126}',
    b'{"seconds":56,"minutes":19,"hours":2,"date":16,"day":4,"month":6,"year":126}',
)


def _uuid(token: str) -> str:
    return "0000" + token + _BASE


class _Run(NamedTuple):
    info: dict
    rows: dict
    stream: wire_contract.Timeline

    def gatt(self, name: str) -> list[tuple[int, str, str | bool | None, bytes]]:
        start = self.rows[name]["at_ms"]
        return [
            (op.at_ms - start, op.characteristic, op.kind, op.payload)
            for op in self.stream.operations
            if op.command == name
        ]

    def replies(self, name: str, uuid: str) -> list[tuple[int, list]]:
        return [
            (index, event)
            for index, event in enumerate(self.stream.device, 1)
            if isinstance(event[1], int)
            and self.stream.operations[event[1] - 1].command == name
            and event[3] == uuid
        ]

    def published(self, index: int, key: str, value: object) -> None:
        at_ms = self.stream.device[index - 1][0]
        assert [at_ms, index, "state", key, value] in self.stream.published

    def rejected(self, name: str) -> None:
        row = self.rows[name]
        assert row["status"] == "error" and row["error"] == "ServiceValidationError"
        assert row["intended"] and not self.gatt(name)


def _capture(sid: str, instant: int) -> _Run:
    snapshot = wire_store.load(family="ar_connect")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    rows = wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    return _Run(info, dict(rows), wire_contract.timeline(case, snapshot["chars"], instant))


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "mask", "model"),
    [
        ("ar_connect", 0xC0, "advanced"),
        ("ar_connect:alarm", 0xF0, "advanced_with_alarm"),
        ("ar_connect:back_legs", 0xC0, "advanced"),
        ("ar_connect:standard", None, "standard"),
        ("ar_connect:td3", 0, "td3"),
    ],
)
def test_native_discovery_controls_and_renewal(
    instant: int, sid: str, mask: int | None, model: str
) -> None:
    run = _capture(sid, instant)
    timer = model == "advanced_with_alarm"
    response = sid != "ar_connect:back_legs"
    selected = _REFS[: (mask or 0).bit_count()]
    start: list[tuple[int, str, str | bool, bytes]] = [(0, "-", "pair", b"")]
    if mask is not None:
        start.append((0, _MASK, "read", b""))
        assert run.stream.device[0] == [0, 2, "value", _MASK, f"{mask:02x}"]
    if timer:
        start.append((0, _TIMER, "notify", b""))
        assert not run.replies("connect", _TIMER)
    start.append((0, _NAME, "read", b""))
    if mask:
        for role in [*_REFS, _ERROR]:
            start.extend([(0, role, "notify", b""), (0, role, "read", b"")])
    for i, axis in enumerate(("back", "legs", "feet", "base")):
        start.append((700 + 107 * i, _SPEED, True, _TX[f"startup_speed.{axis}"]))
    if mask:
        start.extend((1128, role, "read", b"") for role in [*selected, _ERROR])
    assert run.gatt("connect") == start
    assert run.info["time_controls"] == []
    positions = {"back": 200, "legs": 200} if mask else {}
    if timer:
        positions.update(head=0, feet=0)
    assert [p[3:] for p in run.stream.published if p[2] == "diagnostic"] == [
        ["model", model],
        ["mask", mask or 0],
        ["positions", positions],
        ["error_record", "010000" if mask else None],
    ]

    def writes(name: str, *frames: tuple[int, bytes]) -> None:
        assert run.gatt(name) == [(t, _COMMAND, response, data) for t, data in frames]

    def held(name: str, data: bytes, end: int = 1000) -> None:
        writes(name, *((t, data) for t in range(400, end, 400)), (end, _STOP))

    writes("stop_all")
    writes("stop:back_open", (300, _TX["gesture.cancel"]))
    writes("lights_toggle", (0, _TX["light.toggle"]))
    # The identification and optional-motor probes target one physical address.
    writes(
        "button:ar_connect_identify",
        (0, b"\x0b\0"),
        (5007, _STOP),
        (5514, b"\x0a\0"),
        (10521, _STOP),
    )
    writes(
        "button:ar_connect_probe",
        (0, b"\x03\0"),
        (2007, _STOP),
        (2014, b"\x02\0"),
        (4021, _STOP),
        (4028, b"\x05\0"),
        (6035, _STOP),
        (6042, b"\x04\0"),
        (8049, _STOP),
    )
    held("sections:back_up_legs_down", b"\x35\0")
    if sid == "ar_connect:back_legs":
        for name in (
            "head_up",
            "head_down",
            "feet_up",
            "feet_down",
            "sections:back_head_up",
            "sections:all_down",
        ):
            run.rejected(name)
    else:
        held("sections:back_head_up", b"\x33\0")
        held("sections:all_down", b"\0\0")
        held("silent:head_up", b"\x03\x40")
    for slot, preset in enumerate(("television", "zeroGravity", "reading", "favorite"), 1):
        held(f"memory_recall_{slot}", _TX[f"recall.{preset}"], 1957 if mask and slot == 2 else 1500)
        held("silent:" + ("zero_g" if slot == 2 else preset), _TX[f"recall_slow.{preset}"])
        if slot == 2:
            run.rejected("memory_program_2")
        else:
            writes(f"memory_program_{slot}", (0, _TX[f"save.{preset}"]))
    assert all(op.payload != _TX["adapter_only.save.zeroGravity"] for op in run.stream.operations)
    if mask:
        # Saving Reading at 200/200 changes its next recall from the initial
        # synthetic 300/0. The last reply restarts the 750 ms watchdog.
        held("preset_reading", _TX["recall.reading"], 1957)
        for axis, role in zip(("back", "legs"), _REFS[:2], strict=True):
            index, event = run.replies("preset_reading", role)[-1]
            assert event[0] == run.rows["preset_reading"]["at_ms"] + 1207
            assert event[4] == "c8000000"
            run.published(index, f"ar_connect_{axis}_position", 200.0)

    for name, end, samples in (
        ("lease:expire", 2000, [0, 100, 200, 300, 400]),
        ("lease:stop", 1375, [400, 500, 600, 643]),
    ):
        row = run.rows[name]
        assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
        assert (row["ended_ms"], row["before_release"]) == (end, len(samples) - 1)
        held(name, b"\x0b\0", end)
        replies = run.replies(name, _REFS[0])
        times = [*range(400, end, 400), end]
        if not mask:
            assert not replies
            continue
        for (index, event), t, count in zip(replies, times, samples, strict=True):
            assert event[0] == row["at_ms"] + t + 7
            assert event[2:] == [
                "notify",
                _REFS[0],
                count.to_bytes(2, "little").hex() + ("0000" if t == end else "a000"),
                int(timer),
            ]
            run.published(index, "ar_connect_back_position", float(count))


@pytest.mark.parametrize("instant", [0, 1])
def test_native_loss_ends_motion_and_restarts_subscriptions(instant: int) -> None:
    run = _capture("ar_connect:alarm", instant)
    loss = "fault:link_loss"
    assert run.gatt(loss) == [(400, _COMMAND, True, b"\x0b\0")]
    assert [
        run.rows[loss]["at_ms"] + 600,
        "before:" + loss,
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in run.stream.device
    reconnect = "reconnect:" + loss
    assert run.rows[reconnect]["call"]["first_handle"] == 257
    assert run.gatt(reconnect) == run.gatt("connect")
    assert run.gatt("fault:after_reconnect") == [
        (400, _COMMAND, True, b"\x0a\0"),
        (800, _COMMAND, True, b"\x0a\0"),
        (1000, _COMMAND, True, _STOP),
    ]
    assert [e[5] for _, e in run.replies("fault:after_reconnect", _REFS[0])] == [8, 8, 8]
    [(index, read)] = run.replies("fault:readback", _REFS[0])
    assert read[2:] == ["value", _REFS[0], "87010000"]
    run.published(index, "ar_connect_back_position", 391.0)


async def test_empty_native_mask_fails_admission_before_name_or_speed() -> None:
    scenario, layout = wire_inputs.case("ar_connect")
    scenario = replace(scenario, receiver_options={"mask": ""})
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.deterministic_process_state(), wire_snapshot.virtual_time(clock):
        scenario, client = wire_snapshot.capture_client(
            scenario, recorder, layout, family="ar_connect"
        )
        controller = await wire_snapshot._build(scenario, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
    assert result["error"] == "ServiceValidationError"
    assert result["detail"] == "The bed returned an empty motor mask. Reconnect and try again."
    assert result["writes"] == [[0, "-", "pair", "", 1, 0], [0, _MASK, "read", "", 1, 0]]
    assert recorder.device == [[0, 2, "value", _MASK, ""]]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("config", [0, 1, 2, 3, 99])
def test_headboard_start_clock_and_finite_controls(instant: int, config: int) -> None:
    run = _capture(f"ar_connect:headboard_{config}", instant)
    clock = _CLOCKS[instant]
    subscribed = ("fa01", "ff01", "ff02", "fd01", "fe01", "fc03")
    reads = ("fa01", "ff01", "ff02", "fd01", "fe01", "fe02")
    assert run.gatt("connect") == [
        (0, _uuid("fa01"), "read", b""),
        (0, _uuid("fc02"), "read", b""),
        (0, _uuid("fc01"), True, clock),
        (7, _uuid("fc04"), "read", b""),
        (7, _uuid("fc05"), "read", b""),
        *((7, _uuid(token), "notify", b"") for token in subscribed),
        *((7, _uuid(token), "read", b"") for token in reads),
    ]
    assert run.info["time_controls"] == ["clock", "alarm"]
    assert run.gatt("sync_clock") == [(0, _uuid("fc01"), True, clock)]
    assert [p[3:] for p in run.stream.published if p[2] == "diagnostic"] == [
        ["config", config],
        ["version", "1.0"],
        ["timeouts", {"advertising": 30, "pairing": 60}],
    ]
    run.rejected("head_up")
    assert run.rows["preset_zero_g"]["status"] == "unsupported"
    assert run.rows["preset_zero_g"]["intended"] and not run.gatt("preset_zero_g")
    for name, end in (("lease:expire", 5), ("lease:stop", 3)):
        row = run.rows[name]
        assert row["call"]["mode"] == "finite_probe"
        assert row["call"].get("cancel_only", False) is (name == "lease:stop")
        assert (row["ended_ms"], row["before_release"]) == (end, 1)
        [(trigger, write)] = [
            (index, op) for index, op in enumerate(run.stream.operations, 1) if op.command == name
        ]
        assert all(index != trigger for index, _ in run.info.get("interrupted_writes", ()))
        if config == 2:
            # A second probe follows the two-second drain window.
            later = clock.replace(b'"seconds":5,', b'"seconds":7,').replace(
                b'"seconds":56,', b'"seconds":58,'
            )
            assert run.gatt(name) == [(0, _uuid("fc01"), True, clock if end == 5 else later)]
        else:
            assert run.gatt(name) == [(0, _uuid("ff01"), True, _TX["headboard.live.True"])]
            [(index, ack)] = run.replies(name, _uuid("ff01"))
            assert ack[:3] == [write.at_ms + 7, trigger, "notify"]
            run.published(index, "under_bed_lights_on", True)

    if config == 2:
        for name in ("lights_on", "lights_off", "read_light_state", "light_color_rgbw"):
            run.rejected(name)
        assert {op.characteristic for op in run.stream.operations if isinstance(op.kind, bool)} == {
            _uuid("fc01"),
            _uuid("fd01"),
            _uuid("fd02"),
        }
        return
    for enabled, state in ((True, "on"), (False, "off")):
        for name, token, mode, key, field in (
            ("lights_" + state, "ff01", "live", "under_bed_lights_on", "livestat"),
            (
                "switch:ar_headboard_mood=" + state,
                "fe01",
                "mood",
                "ar_headboard_mood_on",
                "scenstat",
            ),
        ):
            assert run.gatt(name) == [(0, _uuid(token), True, _TX[f"headboard.{mode}.{enabled}"])]
            [(index, event)] = run.replies(name, _uuid(token))
            assert event[2] == "notify" and json.loads(bytes.fromhex(event[4])) == {field: enabled}
            run.published(index, key, enabled)
    assert run.gatt("mood:five_steps") == [
        (0, _uuid("fe02"), True, _TX["headboard.mood.five_steps"])
    ]
    for color in ("red", "white", "mixed_half"):
        assert run.gatt("live:" + color) == [
            (0, _uuid("ff02"), True, _TX["headboard.live." + color])
        ]
    assert run.gatt("live:readback") == [(0, _uuid(k), "read", b"") for k in ("ff01", "ff02")]
    for name, kind in (("live:mixed_half", "notify"), ("live:readback", "value")):
        [(index, sample)] = run.replies(name, _uuid("ff02"))
        assert sample[2] == kind and bytes.fromhex(sample[4]) == b"32,32,0,64"
        run.published(index, "under_bed_lights_rgbw", [32, 32, 0, 64])
        run.published(index, "light_intensity", 128)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("config", [0, 1, 2, 3, 99])
def test_headboard_alarm_edit_delete_and_sound_list(instant: int, config: int) -> None:
    run = _capture(f"ar_connect:headboard_{config}", instant)
    fd01, fd02 = _uuid("fd01"), _uuid("fd02")
    initial = run.replies("connect", fd01)
    assert [bytes.fromhex(e[4]) for _, e in initial] == [
        _RX["FD01.length"],
        _RX["FD01.first_chunk"],
        _RX["FD01.completed_chunks"],
    ]
    monday = _TX["headboard.routine.wake"]
    run.published(initial[-1][0], "ar_headboard_routines", {"12": json.loads(monday)})
    assert not any(
        p[1] == initial[1][0] and p[3] == "ar_headboard_routines" for p in run.stream.published
    )
    [(index, rgbw)] = run.replies("connect", _uuid("ff02"))
    assert bytes.fromhex(rgbw[4]) == _RX["FF02.four"]
    run.published(index, "under_bed_lights_rgbw", [1, 2, 3, 4])

    # The shared alarm is enabled, with no weekdays. The app editor supplies
    # volume 50 on create and retains the existing volume on replacement.
    wake = monday.replace(b'"monday":true', b'"monday":false').replace(
        b'"volume":0', b'"volume":50'
    )
    sleep = wake.replace(
        b'"wake","hour":7,"minute":30,"duration":10', b'"sleep","hour":22,"minute":45,"duration":5'
    )
    replacement = wake.replace(b'"enabled":true', b'"enabled":false').replace(
        b'"hour":7,"minute":30,"duration":10,"track":null,"volume":50',
        b'"hour":8,"minute":0,"duration":20,"track":null,"volume":0',
    )
    assert run.rows["routine:create_wake"]["call"]["method"] == "configure_alarm"
    assert run.gatt("routine:create_wake") == [(0, fd01, True, wake)]
    assert run.gatt("routine:create_sleep") == [(0, fd01, True, sleep)]
    [(index, created)] = run.replies("routine:create_wake", fd01)
    assert created[2:] == ["notify", fd01, _RX["FD01.created"].hex(), 3]
    run.published(index, "ar_headboard_last_created_routine_id", "13")
    run.published(index, "ar_headboard_routines", None)
    refresh = (0, fd01, "read", b"")
    remove = (0, fd02, True, _TX["headboard.routine.remove"])
    assert run.gatt("routine:update_12") == [refresh, remove, (7, fd01, True, replacement)]
    assert run.gatt("routine:delete_12") == [refresh, remove]
    deleted = run.replies("routine:delete_12", fd01)
    remaining = {"13": json.loads(wake), "14": json.loads(sleep)}
    run.published(
        deleted[-2][0], "ar_headboard_routines", {**remaining, "12": json.loads(replacement)}
    )
    assert bytes.fromhex(deleted[-1][1][4]) == _RX["FD01.deleted"]
    run.published(deleted[-1][0], "ar_headboard_routines", remaining)

    sounds = run.replies("connect", _uuid("fa01"))
    version = b'{"version":"1.0"}'
    if config == 1:
        assert [bytes.fromhex(e[4]) for _, e in sounds] == [version, version]
        run.rejected("routine:volume")
        assert "routine:sound" not in run.rows
    else:
        # FA01 and explicit track selection are later AR guide/runtime examples.
        assert [bytes.fromhex(e[4]) for _, e in sounds] == [
            version,
            b'{"length":30}',
            b'{"1":"rai',
            b'n.mp3","2":"owl.mp3"}',
        ]
        run.published(sounds[-1][0], "ar_headboard_soundtracks", ["rain.mp3", "owl.mp3"])
        sound = monday.replace(b'"track":null,"volume":0', b'"track":"rain.mp3","volume":30')
        assert run.gatt("routine:volume") == [(0, fd01, True, monday)]
        assert run.gatt("routine:sound") == [(0, fd01, True, sound)]
        remaining.update({"12": json.loads(monday), "15": json.loads(sound)})
    assert run.gatt("routine:readback") == [refresh]
    (_, header), *parts = run.replies("routine:readback", fd01)
    assert all(e[1] == header[1] and e[2] == "notify" for _, e in parts)
    body = b"".join(bytes.fromhex(e[4]) for _, e in parts)
    assert json.loads(bytes.fromhex(header[4])) == {"length": len(body)}
    assert json.loads(body) == remaining
    run.published(parts[-1][0], "ar_headboard_routines", remaining)
    run.published(parts[-1][0], "ar_headboard_routine_count", len(remaining))


@pytest.mark.parametrize("instant", [0, 1])
def test_interrupted_headboard_write_never_reaches_the_receiver(instant: int) -> None:
    run = _capture("ar_connect:headboard_0", instant)
    loss = "fault:link_loss"
    ff01 = _uuid("ff01")
    start = run.rows[loss]["at_ms"]
    assert run.gatt(loss) == [(0, ff01, True, _TX["headboard.live.False"])]
    assert run.rows[loss]["error"] == "ConnectionError" and run.rows[loss]["intended"]
    assert [start + 3, "before:" + loss, "disconnect", "-", "", "link_loss"] in run.stream.device
    [(ordinal, at)] = run.info["interrupted_writes"]
    assert run.stream.operations[ordinal - 1].command == loss and at == start + 7
    assert not run.replies(loss, ff01)
    reconnect = "reconnect:" + loss
    assert run.rows[reconnect]["call"]["first_handle"] == 257
    [(index, mood)] = run.replies(reconnect, _uuid("fe02"))
    assert bytes.fromhex(mood[4]) == _TX["headboard.mood.five_steps"]
    run.published(index, "ar_headboard_mood_repeat", True)
    run.published(index, "ar_headboard_mood_delay", "2")
    [(index, read)] = run.replies(reconnect, ff01)
    assert read[2:] == ["value", ff01, b'{"livestat":true}'.hex()]
    run.published(index, "under_bed_lights_on", True)
    assert run.gatt("fault:after_reconnect") == run.gatt(loss)
    [(index, ack)] = run.replies("fault:after_reconnect", ff01)
    assert ack[2:] == ["notify", ff01, b'{"livestat":false}'.hex(), 7]
    run.published(index, "under_bed_lights_on", False)


def test_headboard_accepts_report_clock_and_rejects_wrong_local_weekday() -> None:
    def silent(_uuid: str, _data: bytes) -> None:
        pytest.fail("no subscriptions during version, config and clock setup")

    def sync(clock: bytes) -> None:
        board = Headboard(0, link_loss=False)
        board.respond("read", _uuid("fa01"), b"", 0, silent)
        board.respond("read", _uuid("fc02"), b"", 0, silent)
        board.respond("write", _uuid("fc01"), clock, 7, silent)

    # The report uses Saturday, November 28. The captures use January and July.
    clock = _TX["headboard.clock.local"]
    sync(clock)
    with pytest.raises(ValueError, match="weekday"):
        sync(clock.replace(b'"day":6', b'"day":0'))


def test_missing_release_and_adapter_only_save_fail_closed() -> None:
    def silent(_uuid: str, _data: bytes) -> None:
        pytest.fail("standard beds have no feedback")

    bed = NativeBed(None, timer=False, layout="back_legs", configure=False)
    bed.respond("read", _NAME, b"", 0, silent)
    bed.respond("write", _COMMAND, b"\x0b\0", 400, silent)
    with pytest.raises(ValueError, match="missing FE00"):
        bed.respond("before", "-", b"", 500, silent)
    with pytest.raises(ValueError, match="missing FE00"):
        bed.respond("write", _COMMAND, _TX["light.toggle"], 500, silent)
    bed.respond("write", _COMMAND, _STOP, 500, silent)
    for invalid in (b"\xff\0", b"\x0b\x01", _TX["adapter_only.save.zeroGravity"]):
        with pytest.raises(ValueError, match="native"):
            bed.respond("write", _COMMAND, invalid, 1000, silent)
    error = "ServiceValidationError"
    detail = "Contract Test Bed does not support saving this preset."
    assert bed.intended("memory_program_2", error, detail, declared=True) is None
    assert bed.intended("memory_program_1", error, detail, declared=False) is None
    assert bed.intended("memory_program_2", error, "different error", declared=False) is None
    board = Headboard(1, link_loss=False)
    assert (
        board.intended(
            "lights_on",
            error,
            "Contract Test Bed does not support headboard lights.",
            declared=False,
        )
        is None
    )
    assert (
        board.intended(
            "fault:link_loss", "ConnectionError", "GATT link lost during write", declared=True
        )
        is None
    )


async def test_replay_uses_feedback_for_motion_and_retained_alarm_volume() -> None:
    snapshot = wire_store.load(family="ar_connect")
    native, board = "ar_connect", "ar_connect:headboard_0"
    paths = [native, board]
    assert not await wire_snapshot.replay(snapshot, paths, require_full=True)
    # Both substitutions preserve frame size and are valid parser inputs.
    run = _capture(native, 0)
    peaceful = "button:ar_connect_peaceful"
    assert run.gatt(peaceful)[-3:] == [
        (400, _COMMAND, True, b"\x35\0"),
        (800, _COMMAND, True, b"\x35\0"),
        (1200, _COMMAND, True, _STOP),
    ]
    index, legs = run.replies(peaceful, _REFS[1])[0]
    assert legs[2:] == ["value", _REFS[1], "c8000000"]
    snapshot["scenarios"][native]["info"]["device"][index - 1][4] = "00000000"
    index, fragment = _capture(board, 0).replies("routine:update_12", _uuid("fd01"))[1]
    data = bytes.fromhex(fragment[4])
    assert b'"volume":0' in data
    snapshot["scenarios"][board]["info"]["device"][index - 1][4] = data.replace(
        b'"volume":0', b'"volume":7'
    ).hex()
    failures = await wire_snapshot.replay(snapshot, paths, require_full=True)
    assert failures[native].startswith("command button:ar_connect_peaceful write")
    assert failures[board].startswith("command routine:update_12 write")
