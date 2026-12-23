"""MLILY 1.0.3 Settings vectors and gesture checks against the wire fixture."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.mlily_classic import MlilyClassic

_W1 = ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601")
_N1 = ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e")


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="mlily_classic")


@pytest.mark.parametrize(("link", "framed"), [(_W1, True), (_N1, False)])
def test_alarm_transaction_requires_both_valid_frames(link: tuple[str, str], framed: bool) -> None:
    write, reply = link
    bed = MlilyClassic("Y6RM", write, reply, framed=framed)
    reports: list[str] = []

    def notify(uuid: str, payload: bytes) -> None:
        assert uuid == reply
        reports.append(payload.hex())

    def send(frame: str, at_ms: int) -> None:
        bed.respond("write", write, bytes.fromhex(frame), at_ms, notify)

    with pytest.raises(ValueError, match="subscribed link"):
        send("6e08010178", 0)
    bed.respond("subscribe", reply, b"", 0, notify)
    if framed:
        with pytest.raises(ValueError, match="initialization"):
            send("6e08010178", 300)
        send("6e02010071", 300)
    send("6e08010178", 500)
    assert reports == ["6e09010078"]

    # Frozen P1/P2-alarm-90. Mutate the second word and its checksum in turn.
    with pytest.raises(ValueError, match="out-of-order"):
        send("6e06002ea2", 1000)
    send("6e055a00cd", 1000)
    with pytest.raises(ValueError, match="invalid"):
        send("6e06002ea3", 1300)
    assert bed.alarm is None
    assert reports == ["6e09010078"]
    send("6e06002ea2", 1300)
    assert bed.alarm == (90, 0x2E)
    assert reports[-1] == "6e07010177"

    send("6e05000073", 1600)
    bed.respond("disconnect", "-", b"", 1700, notify)
    bed.respond("subscribe", reply, b"", 2000, notify)
    if framed:
        send("6e02010071", 2300)
    with pytest.raises(ValueError, match="out-of-order"):
        send("6e06000074", 2400)
    assert bed.alarm == (90, 0x2E)
    assert reports == ["6e09010078", "6e07010177"]
    send("6e05000073", 2400)
    send("6e06000074", 2700)
    assert bed.alarm is None
    assert reports[-1] == "6e07010278"


@pytest.mark.parametrize(
    ("faceplate", "name", "error", "detail"),
    [
        ("Y6RM", "memory_program_1", "ValueError", "This memory slot is unavailable"),
        (
            "A3RM",
            "memory_recall_2",
            "ServiceValidationError",
            "Contract Test Bed does not support memory_2.",
        ),
        (
            "Y6RM",
            "lights_toggle",
            "ServiceValidationError",
            "Contract Test Bed does not support this remote control.",
        ),
        (
            "GVRM",
            "preset_flat",
            "ServiceValidationError",
            "Contract Test Bed does not support flat.",
        ),
        ("unknown", "memory_program_1", "ValueError", "This memory slot is unavailable"),
    ],
)
def test_losing_a_declared_control_cannot_make_its_failure_expected(faceplate, name, error, detail):
    bed = MlilyClassic(faceplate, *_N1, framed=False)
    assert bed.intended(name, error, detail, declared=False) is None


@pytest.mark.parametrize(
    ("faceplate", "cancel", "other"),
    [
        ("D1RM", "6e01005ecd", "6e01008bfa"),
        ("D9RM", "6e01008bfa", "6e01005ecd"),
    ],
)
def test_direct_slider_cancel_is_faceplate_specific(faceplate, cancel, other):
    bed = MlilyClassic(faceplate, *_N1, framed=False)

    def silent(_uuid: str, _data: bytes) -> None:
        pytest.fail("slider should not send a reply")

    bed.respond("subscribe", _N1[1], b"", 0, silent)
    bed.respond("write", _N1[0], bytes.fromhex(cancel), 10, silent)
    with pytest.raises(ValueError, match="direct timer"):
        bed.respond("write", _N1[0], bytes.fromhex(other), 20, silent)


@pytest.mark.parametrize(("faceplate", "toggle"), [("Y6RM", "3c"), ("A3RM", "46"), ("GVRM", "46")])
def test_p2_led_state_follows_a_press_not_every_refresh(faceplate, toggle):
    bed = MlilyClassic(faceplate, *_N1, framed=False)
    reports: list[str] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _N1[1]
        reports.append(data.hex())

    bed.respond("subscribe", _N1[1], b"", 0, notify)
    query = "6e0a000179"
    for i, frame in enumerate((query, toggle, toggle, "6e", query, toggle, "6e", query)):
        bed.respond("write", _N1[0], bytes.fromhex(frame), i * 170, notify)
    assert reports == ["6e0e00037f", "6e0e00017d", "6e0e00037f"]


def test_p1_release_requires_the_current_mode() -> None:
    write, reply = _W1
    bed = MlilyClassic("FNRM", write, reply, framed=True)

    def notify(uuid: str, payload: bytes) -> None:
        pytest.fail(f"unexpected movement feedback on {uuid}: {payload.hex()}")

    bed.respond("subscribe", reply, b"", 0, notify)
    bed.respond("write", write, bytes.fromhex("6e02010071"), 300, notify)
    bed.respond("write", write, bytes.fromhex("6e01012494"), 500, notify)
    with pytest.raises(ValueError, match="mode or release"):
        bed.respond("write", write, bytes.fromhex("6e01006edd"), 550, notify)
    assert bed.active_control == (1, 0x24)
    bed.respond("write", write, bytes.fromhex("6e01016ede"), 550, notify)
    assert bed.active_control is None


def test_p2_direct_settings_validate_both_rgb_words_without_acknowledging() -> None:
    write, reply = _N1
    bed = MlilyClassic("Y6RM", write, reply, framed=False)

    def notify(uuid: str, payload: bytes) -> None:
        pytest.fail(f"unexpected Settings acknowledgement on {uuid}: {payload.hex()}")

    bed.respond("subscribe", reply, b"", 0, notify)
    bed.respond("write", write, bytes.fromhex("6e0b012ca6"), 10, notify)
    assert bed.led_seconds == 300
    with pytest.raises(ValueError, match="invalid"):
        bed.respond("write", write, bytes.fromhex("6e0cff017a6e0dddff56"), 20, notify)
    assert bed.rgb is None
    bed.respond("write", write, bytes.fromhex("6e0cff017a6e0dddff57"), 20, notify)
    assert bed.rgb == (1, 221, 255)
    for at_ms, frame in ((30, "6e1b003cc5"), (180, "6e1c003cc6"), (330, "6e1d003cc7")):
        bed.respond("write", write, bytes.fromhex(frame), at_ms, notify)
    assert bed.aroma == {0x1B: 60, 0x1C: 60, 0x1D: 60}


@pytest.mark.parametrize(
    ("sid", "link", "init"),
    [
        ("mlily_classic", _W1, "6e02010071"),
        ("mlily_classic:Y6RM:n1", _N1, None),
    ],
)
def test_recorded_settings_at_both_local_instants(
    snapshot: wire_store.Snapshot,
    sid: str,
    link: tuple[str, str],
    init: str | None,
) -> None:
    write, reply = link
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ["alarm"]
    # 07:30 minus 03:04 UTC, then 07:30 minus 02:20 in Kathmandu (the plan
    # takes about 26 virtual seconds, so the second capture crosses a minute).
    for instant, low in enumerate(("6e050a007d", "6e053600a9")):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        connect = [op for op in trace.operations if op.command == "connect"]
        assert connect[0] == (0, "connect", reply, "notify", b"")
        assert connect[1:] == ([(300, "connect", write, True, bytes.fromhex(init))] if init else [])

        for command, frames in {
            "set_alarm:False:none": ("6e05000073", "6e06000074"),
            "set_alarm:True:memory_1": (low, "6e06012ea3"),
            "number:mlily_classic_led_timeout=300": ("6e0b012ca6",),
            "led_color": ("6e0cff017a6e0dddff57",),
            "aroma_timers": ("6e1b003cc5", "6e1c003cc6", "6e1d003cc7"),
        }.items():
            ops = [op for op in trace.operations if op.command == command]
            assert [(op.characteristic, op.kind, op.payload.hex()) for op in ops] == [
                (write, True, frame) for frame in frames
            ]
            if command.startswith("set_alarm:"):
                assert ops[1].at_ms - ops[0].at_ms == 307  # app pause plus first ATT write

        fault_start = case["commands"]["fault:link_loss"]["at_ms"]
        reports = [
            (target, payload)
            for at, _, kind, target, payload, _ in trace.device
            if at < fault_start and kind == "notify"
        ]
        assert reports[-2:] == [(reply, "6e07010278"), (reply, "6e07010177")]
        diagnostics = [
            value
            for at, _, _, key, value in trace.published
            if at < fault_start and key == "settings_replies"
        ]
        assert diagnostics[-2:] == [
            ["alarm_cancel_ack", "alarm_capable", "aroma_capable", "led_off"],
            ["alarm_capable", "alarm_set_ack", "aroma_capable", "led_off"],
        ]


@pytest.mark.parametrize(
    ("sid", "link", "up", "down", "release", "init"),
    [
        ("mlily_classic", _W1, "6e01002493", "6e01002594", "6e01006edd", "6e02010071"),
        ("mlily_classic:Y6RM:n1", _N1, "24", "25", "6e", None),
    ],
)
@pytest.mark.parametrize("instant", [0, 1])
def test_y6rm_loss_during_head_up_rebinds_before_recovery(
    snapshot: wire_store.Snapshot,
    sid: str,
    link: tuple[str, str],
    up: str,
    down: str,
    release: str,
    init: str | None,
    instant: int,
) -> None:
    write, reply = link
    case = snapshot["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    fault, reconnect = "fault:link_loss", "reconnect:fault:link_loss"
    motion, settings = "after_reconnect:head_down", "after_reconnect:settings"
    assert list(rows)[-6:] == ["lease:expire", "lease:stop", fault, reconnect, motion, settings]
    assert (rows[fault]["status"], rows[fault]["error"], rows[fault]["elapsed_ms"]) == (
        "error",
        "BedNotConnectedError",
        350,
    )
    assert rows[fault]["intended"]
    start = rows[fault]["at_ms"]
    rebound = rows[reconnect]["at_ms"]
    lost = start + 225
    assert rebound == start + 350
    assert rows[reconnect]["call"]["reconnect"] == rows["connect"]["call"]["start"]
    assert rows[reconnect]["handles"] == [[258, write], [259, reply]]
    assert all(rows[name]["status"] == "ok" for name in (reconnect, motion, settings))
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))

    # Frozen Y6RM Continue and end. Both writes completed before the injected loss.
    # P1 initializes again 300 ms after subscription. P2 only subscribes.
    expected = [
        (start, fault, write, True, bytes.fromhex(up)),
        (start + 150, fault, write, True, bytes.fromhex(up)),
        (rebound, reconnect, reply, "notify", b""),
    ]
    if init:
        expected.append((rebound + 300, reconnect, write, True, bytes.fromhex(init)))
    recovered = rows[motion]["at_ms"]
    assert recovered == rebound + (307 if init else 0)
    query = rows[settings]["at_ms"]
    assert query == recovered + 1414
    expected += [
        *(
            (recovered + tick, motion, write, True, bytes.fromhex(down))
            for tick in range(0, 1500, 150)
        ),
        (recovered + 1407, motion, write, True, bytes.fromhex(release)),
        (query, settings, write, True, bytes.fromhex("6e08010178")),
        (query + 507, settings, write, True, bytes.fromhex("6e0a000179")),
        (query + 1014, settings, write, True, bytes.fromhex("6e1a000088")),
    ]
    assert [op for op in trace.operations if op.at_ms >= start] == expected
    for at, _, kind, _, _, subscription in trace.device:
        if at < lost and kind == "notify":
            assert subscription == 0
    assert [event for event in trace.device if event[0] >= lost and event[2] == "disconnect"] == [
        [lost, f"before:{fault}", "disconnect", "-", "", "link_loss"]
    ]
    assert [
        (at - query, target, payload, subscription)
        for at, _, kind, target, payload, subscription in trace.device
        if at >= lost and kind == "notify"
    ] == [
        (7, reply, "6e09010078", 1),
        (514, reply, "6e0e00017d", 1),
        (1021, reply, "6e1a000189", 1),
    ]
    assert [
        (at, value)
        for at, _, _, key, value in trace.published
        if at >= lost and key == "settings_replies"
    ] == [
        (rebound, []),
        (query, []),
        (query + 7, ["alarm_capable"]),
        (query + 514, ["alarm_capable", "led_off"]),
        (query + 1021, ["alarm_capable", "aroma_capable", "led_off"]),
    ]


@pytest.mark.parametrize(
    ("sid", "motion", "release", "interval"),
    [
        ("mlily_classic:FNRM:w1", "6e01012595", "6e01016ede", 150),
        ("mlily_classic:6BRM:n1", "37", "6e", 170),
        ("mlily_classic:D6RM:w1", "6e010040af", "6e01006edd", 150),
    ],
)
def test_recorded_lease_renews_then_expires_or_stops(
    snapshot: wire_store.Snapshot,
    sid: str,
    motion: str,
    release: str,
    interval: int,
) -> None:
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = case["commands"][name]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"], row["ended_ms"]) == (
                1200,
                800,
                end,
            )
            writes = [op for op in trace.operations if op.command == name]
            split = row["before_release"]
            moves, stops = writes[:split], writes[split:]
            start = writes[0].at_ms
            assert [(op.at_ms - start, op.payload.hex()) for op in moves] == [
                (at, motion) for at in range(0, end, interval)
            ]
            # Cleanup owns the release. A scheduler STOP presses all off after it.
            expected = [(end + 50, release)]
            if name == "lease:stop" and sid != "mlily_classic:6BRM:n1":  # It has other codes there.
                key = "6e010147b7" if release == "6e01016ede" else "6e010047b6"
                expected += [(end + 57, key), (end + 214, release)]
            assert [(op.at_ms - start, op.payload.hex()) for op in stops] == expected


@pytest.mark.parametrize(
    ("sid", "motion", "release"),
    [
        ("mlily_classic:DYRM:w1", "6e01002190", "6e01006edd"),
        ("mlily_classic:DYRM:n1", "21", "6e"),
    ],
)
def test_dyrm_one_shot_probe_releases_without_refresh(
    snapshot: wire_store.Snapshot,
    sid: str,
    motion: str,
    release: str,
) -> None:
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for name, end in (("lease:expire", 90), ("lease:stop", 40)):
            row = case["commands"][name]
            assert row["call"]["mode"] == "finite_probe"
            assert "renew_after_ms" not in row["call"]
            assert (row["ended_ms"], row["before_release"]) == (end, 1)
            stop = ["47" if release == "6e" else "6e010047b6", release]
            assert [op.payload.hex() for op in trace.operations if op.command == name] == [
                motion,
                release,
                *(stop if name == "lease:stop" else ()),
            ]


def test_a3rm_p2_memory_programs_use_loaded_long_bindings(snapshot: wire_store.Snapshot) -> None:
    case = snapshot["scenarios"]["mlily_classic:A3RM:n1"]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        # P2-layout-042 and P2-layout-050. Old-long 43/45 are unused XML values.
        for command, frames in (
            ("memory_program_1", ["2b", "6e"]),
            ("memory_program_2", ["2c", "6e"]),
        ):
            assert [op.payload.hex() for op in trace.operations if op.command == command] == frames


def test_stale_alarm_ack_breaks_replay(snapshot: wire_store.Snapshot) -> None:
    sid = "mlily_classic:Y6RM:n1"
    case = deepcopy(snapshot["scenarios"][sid])
    isolated = {**snapshot, "scenarios": {sid: case}}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(isolated, require_full=True)) == {}
        # Replace the successful set reply with the earlier valid cancel reply.
        (report,) = (event for event in case["info"]["device"] if event[4] == "6e07010177")
        report[4] = "6e07010278"
        assert "publish" in runner.run(wire.replay(isolated, require_full=True))[sid]
