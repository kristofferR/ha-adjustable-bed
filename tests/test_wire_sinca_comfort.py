"""Independent A44 examples and virtual exchanges for The Comfort Bed App 1.0.2."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scripts import wire_snapshot
from scripts.wire_beds import Route
from scripts.wire_beds.sinca_comfort import build
from scripts.wire_contract import Timeline, ordered, read_json, timeline
from scripts.wire_inputs import case

_SNAPSHOT = Path(__file__).parent / "fixtures/wire_snapshot/sinca_comfort.json"
_UART_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"


def _window(run: Timeline, command: str) -> list[tuple[int, str]]:
    writes = [op for op in run.operations if op.command == command and op.kind is False]
    return [(op.at_ms - writes[0].at_ms, op.payload.hex()) for op in writes]


def _held(key: str, stop: str, held_ms: int, delay: int) -> list[tuple[int, str]]:
    """A key repeated every 200 ms until it is let go, then its delayed release."""
    return [*((at, key) for at in range(0, held_ms, 200)), (held_ms + delay, stop)]


def _notify(run: Timeline, command: str) -> list[str]:
    return [
        event[4]
        for event in run.device
        if event[2] == "notify" and run.operations[event[1] - 1].command == command
    ]


def _state(run: Timeline, command: str, key: str) -> list[object]:
    triggers = {
        index
        for index, event in enumerate(run.device, start=1)
        if event[2] == "notify" and run.operations[event[1] - 1].command == command
    }
    return [
        value
        for _, source, kind, name, value in run.published
        if source in triggers and kind == "state" and name == key
    ]


def _clock(variant: str, local: datetime) -> str:
    """A44 clock table and TX-53–56, evaluated at the start of each write."""
    year, month, day = local.year, local.month, local.day
    hms = (local.hour, local.minute, local.second)
    if variant == "okin":
        body = bytes((0xE7, 0x80, 1, year - 1900, month - 1, day, *hms))
        return (body + bytes(((255 - sum(body)) % 256,))).hex()
    if variant == "smartsainuo":
        return f"0704{local:%y%m%d}{local.isoweekday() % 7:02x}{local:%H%M%S}"
    if variant == "sleep":
        fields = (year - 1900, month - 1, day, local.weekday(), *hms)
    else:
        fields = (year - 2000, month - 1, day, local.isoweekday(), *hms)
    return bytes((7, 4, *fields)).hex()


@pytest.mark.parametrize(
    ("suffix", "tx", "rx", "third", "duplicate_axis"),
    [
        ("", _UART_TX, _UART_RX, False, False),
        (":okin:four", _UART_TX, _UART_RX, True, True),
        (":smart:triple", _UART_TX, _UART_RX, True, False),
        (":smartsainuo:two", _FFE_TX, _FFE_RX, False, False),
        (":unknown:unknown", _FFE_TX, _FFE_RX, True, True),
    ],
)
def test_clock_alarm_and_leases_on_both_instants(
    suffix: str,
    tx: str,
    rx: str,
    third: bool,
    duplicate_axis: bool,
) -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"]["sinca_comfort" + suffix]
    info = captured["info"]
    variant = info["setup"]["protocol_variant"]
    extended = variant == "okin"
    assert info["time_controls"] == ["clock", "alarm"]
    assert info["receiver"] == "model" and not info.get("gaps")
    press = "e6fe16010000000004" if extended else "05020000000100"
    stop = "e6fe16000000000005" if extended else "05020000000000"
    delay = 300 if extended else 100
    alarm_query = "e180039b" if extended else "00c0"
    alarm_off = "ed80030000000000000000000000008f" if extended else "070500000000000000"
    third_up = "e6fe161000000000f5" if extended else "05020000001000"
    memory = "e6fe16000001000004" if extended else "05020001000000"
    gates = {"settings:anti_snore", "settings:demo_anti_snore"}
    rejected = {"history:unconfirmed_all"} if variant == "sleep" else gates.copy()
    if not third:
        rejected.update({"neck_up", "neck_down"})
    if not duplicate_axis:
        rejected.update({"lumbar_up", "lumbar_down"})

    for instant, local in enumerate(
        (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))
    ):
        commands = dict(
            ordered(captured["commands"], info["second"]["commands"] if instant else {})
        )
        lost = {"fault:link_loss"} if variant == "sleep" else set()
        assert {k for k, v in commands.items() if v["status"] == "error"} == rejected | lost
        for name in rejected:
            assert commands[name]["error"] == "ServiceValidationError"
            assert commands[name]["intended"]
            if name != "history:unconfirmed_all":
                assert not commands[name]["writes"]
            if name in gates:
                assert (
                    commands[name]["detail"]
                    == "This action is available only on the Sleep receiver."
                )
        assert ("switch:sinca_privacy=on" in commands) == (variant == "sleep")
        run = timeline(captured, snapshot["chars"], instant)
        assert [
            (op.kind, op.characteristic)
            for op in run.operations
            if op.kind in ("notify", "unnotify")
        ] == ([("notify", rx)] * (2 if not suffix else 1) + [("unnotify", rx)])
        assert [
            op.characteristic[:8]
            for op in run.operations
            if op.kind == "read" and op.command == "connect"
        ] == ["00002a26", "00002a27"]
        assert all(
            op.kind is False and op.characteristic == tx
            for op in run.operations
            if isinstance(op.kind, bool) or op.kind is None
        )
        assert all(event[3] == rx for event in run.device if event[2] == "notify")

        clock_frame = _clock(variant, local)
        followup = 1000 if variant == "smartsainuo" else 300
        assert [
            (op.at_ms, op.payload.hex())
            for op in run.operations
            if op.command == "connect" and op.kind is False
        ] == (
            [(100, clock_frame), (107, clock_frame), (114, stop), (414, stop)]
            if extended
            else [(100, clock_frame), (107, "00b0"), (107 + followup, "00b0")]
        )
        sync_at = next(op.at_ms for op in run.operations if op.command == "sync_clock")
        frame = _clock(variant, local + timedelta(milliseconds=sync_at))
        assert _window(run, "sync_clock") == (
            [(0, frame), (7, frame)] if extended else [(0, frame)]
        )

        assert _window(run, "neck_up") == (_held(third_up, stop, 1000, delay) if third else [])
        assert _window(run, "lumbar_up") == (_window(run, "neck_up") if duplicate_axis else [])
        if not duplicate_axis:
            assert commands["lumbar_up"]["intended"].endswith("has no lumbar row in the app.")
        if not third:
            assert commands["neck_up"]["intended"].endswith("has no neck row in the app.")
        # Even an unavailable axis's STOP probe sends the global release.
        assert _window(run, "lumbar_stop") == [(0, stop)]
        assert _window(run, "memory_recall_1") == [(0, memory), (7 + delay, stop)]
        assert _window(run, "memory_program_1") == _held(memory, stop, 5500, delay)
        assert _window(run, "lights_toggle") == [
            (0, "e6fe16000002000003" if extended else "05020002000000")
        ]

        for command, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = commands[command]
            held = _held(press, stop, end, delay)
            assert (row["call"]["mode"], row["call"]["renew_after_ms"]) == ("stream", 800)
            assert (row["ended_ms"], row["before_release"]) == (end, len(held) - 1)
            assert _window(run, command) == held

        if extended:
            assert (
                _notify(run, "connect")
                == ["f4fe160000000000000000020400000000000002", "000200"] * 2
            )
            # Only a complete F4 message updates the state. The first zero releases
            # a held key, while the two idle zero writes ask for status.
            assert [i for _, i, _, k, _ in run.published if k == "sinca_massage_wave"][:2] == [4, 6]
            assert _window(run, "massage_toggle") == [
                (0, "e6fe16000100000004"),
                (500, stop),
                (507, stop),
                (807, stop),
            ]
            assert _window(run, "button:sinca_massage_head") == [
                (0, "e6fe160008000000fd"),
                (307, stop),
                (314, stop),
                (614, stop),
            ]
            assert len(_notify(run, "massage_toggle")) == 4
        else:
            status = (
                "a50b00005802020103" + "00" * 11 if variant == "sleep" else "a50b00000258020103"
            )
            assert _notify(run, "connect") == [status] * 2
            assert _window(run, "massage_toggle") == [
                (0, "05020000010000"),
                (300, stop),
                (500, "00b0"),
                (500 + followup, "00b0"),
            ]
            assert _window(run, "button:sinca_massage_head") == [
                (0, "05020000080000"),
                (107, stop),
                (307, "00b0"),
                (307 + followup, "00b0"),
            ]
        assert _state(run, "connect", "sinca_massage_timer") == [2, 2]
        assert _state(run, "connect", "massage_foot_intensity") == [2, 2]
        assert _state(run, "connect", "massage_head_intensity") == [1, 1]
        assert _state(run, "massage_toggle", "massage_head_intensity") == [0, 0]
        assert _state(run, "button:sinca_massage_head", "massage_head_intensity") == [1, 1]

        refresh, disable = "button:sinca_refresh_alarm", "button:sinca_disable_alarm"
        assert _window(run, refresh) == [(0, alarm_query), (300, alarm_query), (600, alarm_query)]
        assert _window(run, disable) == [
            (0, alarm_off),
            (300, alarm_query),
            (600, alarm_query),
            (900, alarm_query),
        ]
        mode = "02" if variant == "smartsainuo" else "05"
        assert (
            _notify(run, refresh)
            == ["ed800307258511" if extended else f"a50c0e0085{mode}07250001"] * 3
        )
        assert _notify(run, disable) == ["ed800300000000" if extended else "a50c00"] * 3
        assert _state(run, refresh, "sinca_alarm_enabled") == [True] * 3
        assert _state(run, disable, "sinca_alarm_enabled") == [False] * 3
        assert _state(run, refresh, "sinca_alarm_time") == ["07:37"] * 3
        assert _state(run, disable, "sinca_alarm_time") == [None] * 3
        assert set(_state(run, "alarm:weekdays", "sinca_alarm_time")) == {"07:42"}
        assert set(_state(run, "alarm:one_shot", "sinca_alarm_time")) == {"02:15"}
        assert [(k, v) for _, _, kind, k, v in run.published if kind == "diagnostic"] == [
            ("alarm_action", "memory_1"),
            ("alarm_repeat", 133),
            ("alarm_action", "zero_g"),
            ("alarm_repeat", 0),
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_settings_and_history_follow_writes(instant: int) -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"]["sinca_comfort"]
    run = timeline(captured, snapshot["chars"], instant)
    assert _state(run, "switch:sinca_privacy=on", "sinca_privacy") == [True, True]
    assert _state(run, "switch:sinca_privacy=off", "sinca_privacy") == [False, False]
    for command, control, level in (
        ("settings:anti_snore", "040b010602", "high"),
        ("settings:head_medium", "040b010301", "medium"),
        ("settings:elevation_low", "040b010102", "low"),
    ):
        assert _window(run, command) == [(0, control), (300, control), (307, "00b0"), (607, "00b0")]
        assert _state(run, command, "sinca_anti_snore_level") == [level, level]
    assert _window(run, "settings:demo_anti_snore") == [(0, "040b020102"), (300, "040b020102")]
    assert _window(run, "settings:demo_head") == [(0, "040b020101"), (300, "040b020101")]
    assert _state(run, "settings:anti_snore_off", "sinca_anti_snore") == [False, False]

    recent, older = "a63000000003017e0001170a", "a63100000003017e00011700"
    ack = [(2007, "01b301"), (2107, "01b301")]
    assert _window(run, "history:new") == [(0, "01b102"), (100, "01b102"), *ack]
    assert _notify(run, "history:new") == [recent]
    assert _window(run, "history:no_new") == [(0, "01b102"), (100, "01b102")]
    assert not _notify(run, "history:no_new")
    for confirmed in (False, True):
        command = "history:confirmed_all" if confirmed else "history:unconfirmed_all"
        assert _notify(run, command) == [older + recent]
        assert _window(run, command) == [
            (0, "01b101"),
            (100, "01b101"),
            *(ack if confirmed else []),
        ]


def test_dropped_held_key_does_not_go_out_on_the_replacement_link() -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"]["sinca_comfort"]
    run = timeline(captured, snapshot["chars"], 0)
    fault = captured["commands"]["fault:link_loss"]
    # The next refresh finds the link gone, and the release has nowhere to go.
    assert (fault["error"], fault["elapsed_ms"]) == ("BedNotConnectedError", 300)
    assert fault["intended"]
    assert not captured["info"].get("interrupted_writes")
    assert _window(run, "fault:link_loss") == [(0, "05020000000100")]
    assert [row for row in run.device if row[2] == "disconnect"] == [
        [fault["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = captured["commands"]["reconnect:fault:link_loss"]
    assert reconnect["at_ms"] == fault["at_ms"] + 300
    assert reconnect["handles"][:2] == [[258, _UART_TX], [259, _UART_RX]]
    assert [x[5] for x in run.device if x[2] == "notify"][-2:] == [1, 1]
    assert _window(run, "after:reconnect") == _held("05020000000200", "05020000000000", 1000, 100)


def test_altered_product_and_unreleased_press_are_rejected() -> None:
    scenario, layout = case("sinca_comfort")

    def no_reply(uuid: str, data: bytes) -> None:
        pytest.fail(f"unexpected response {data.hex()} on {uuid}")

    for product in ("two", "triple"):
        recipe = build(
            Route(scenario.bed_type, "sleep", "unused label", layout, {"product_type": product})
        )
        assert recipe is not None
        bed = recipe.bed
        bed.respond("subscribe", _UART_RX, b"", 0, no_reply)
        # The two-motor route lacks the third actuator.
        third_up = bytes.fromhex("05 02 00 00 00 10 00")
        if product == "two":
            with pytest.raises(ValueError, match="Third actuator is unavailable"):
                bed.respond("write", _UART_TX, third_up, 10, no_reply)
            continue
        bed.respond("write", _UART_TX, third_up, 10, no_reply)
        with pytest.raises(ValueError, match="without STOP"):
            bed.respond("write", _UART_TX, third_up, 110, no_reply)
        bed.respond("write", _UART_TX, third_up, 210, no_reply)
        with pytest.raises(ValueError, match="left active"):
            bed.respond("before", "-", b"", 3000, no_reply)
        bed.respond("write", _UART_TX, bytes.fromhex("05 02 00 00 00 00 00"), 3001, no_reply)
        bed.respond("before", "-", b"", 3002, no_reply)


def test_altered_extended_clock_checksum_is_rejected() -> None:
    scenario, layout = case("sinca_comfort:okin:four")
    recipe = build(Route(scenario.bed_type, "okin", "unused label", layout, scenario.entry_data))
    assert recipe is not None

    def no_reply(uuid: str, data: bytes) -> None:
        pytest.fail(f"unexpected response {data.hex()} on {uuid}")

    bed = recipe.bed
    bed.respond("subscribe", _UART_RX, b"", 0, no_reply)
    clock = bytes.fromhex("e7 80 01 7e 0a 18 0d 25 2a 9b")  # TX-53
    bed.respond("write", _UART_TX, clock, 0, no_reply)
    with pytest.raises(ValueError, match="Missing second OKIN clock"):
        bed.respond("before", "-", b"", 1, no_reply)
    bed.respond("write", _UART_TX, clock, 7, no_reply)
    with pytest.raises(ValueError, match="Invalid extended clock packet"):
        bed.respond(
            "write", _UART_TX, bytes.fromhex("e7 80 01 7e 0a 18 0d 25 2b 9b"), 1000, no_reply
        )
    # The alarm table starts with the time. With the days first it is no alarm.
    bed.respond(
        "write", _UART_TX, bytes.fromhex("ed8003071182110000000000000000e4"), 1001, no_reply
    )
    with pytest.raises(ValueError, match="Invalid Sinca alarm days"):
        bed.respond(
            "write", _UART_TX, bytes.fromhex("ed8003821107110000000000000000e4"), 1002, no_reply
        )


async def test_replay_detects_a_different_wave_in_the_second_fragment() -> None:
    snapshot = read_json(_SNAPSHOT)
    sid = "sinca_comfort:okin:four"
    assert not await wire_snapshot.replay(snapshot, [sid], require_full=True)
    replies = snapshot["scenarios"][sid]["info"]["device"]
    next(row for row in replies if row[4] == "000200")[4] = "000300"
    mismatch = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published" in mismatch[sid] and "sinca_massage_wave" in mismatch[sid]
