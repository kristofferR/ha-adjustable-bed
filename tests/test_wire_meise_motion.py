"""meise.motion 1.0.3 corrected selectors and synthetic state exchanges."""

from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot
from scripts.wire_beds import Route
from scripts.wire_beds.meise_motion import _MeiseMotion, build
from scripts.wire_contract import Timeline, ordered, read_json, timeline

_SNAPSHOT = Path(__file__).parent / "fixtures/wire_snapshot/meise_motion.json"
_NORDIC = "-b5a3-f393-e0a9-e50e24dcca9e"
_SIG = "-0000-1000-8000-00805f9b34fb"
_NUS_TX, _NUS_RX = "6e400002" + _NORDIC, "6e400003" + _NORDIC
_FFE_TX, _FFE_RX = "0000ffe9" + _SIG, "0000ffe4" + _SIG
_FOUR = "meise_motion"
_OKIN_FOUR = "meise_motion:okin:four"
_OKIN_SIX = "meise_motion:okin:six"
_SLEEP = "meise_motion:sleep:six"


def _reports(run: Timeline, command: str) -> dict[int, str]:
    result = {}
    for index, event in enumerate(run.device, 1):
        if event[2] == "notify":
            source = run.operations[event[1] - 1]
            if source.command == command:
                assert event[0] - source.at_ms == 7
                result[index] = event[4]
    return result


def _exchange(sid: str, instant: int) -> tuple[Timeline, dict, dict[str, list[tuple[int, str]]]]:
    snapshot = read_json(_SNAPSHOT)
    case = snapshot["scenarios"][sid]
    info = case["info"]
    setup = info["setup"]
    assert setup["factory_kwargs"]["device_name"] == setup["entry_data"]["ble_device_name"]
    trace = timeline(case, snapshot["chars"], instant)
    calls = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
    assert (
        info["receiver"] == "model" and not info.get("gaps") and not info.get("interrupted_writes")
    )
    assert info["time_controls"] == ["clock", "alarm"]
    writes: dict[str, list[tuple[int, str]]] = {name: [] for name in calls}
    for op in trace.operations:
        if op.kind is False:
            writes[op.command].append((op.at_ms - calls[op.command]["at_ms"], op.payload.hex()))
    return trace, calls, writes


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", (_FOUR, _OKIN_FOUR, _OKIN_SIX, _SLEEP))
def test_clock_alarm_and_endpoints(instant: int, sid: str) -> None:
    trace, _, writes = _exchange(sid, instant)
    tx, rx = (_NUS_TX, _NUS_RX) if sid in (_FOUR, _OKIN_FOUR) else (_FFE_TX, _FFE_RX)
    assert trace.operations[0].kind == "notify"
    assert [(op.kind, op.characteristic) for op in trace.operations if op.kind == "notify"] == [
        ("notify", rx)
    ] * (2 if sid == _SLEEP else 1)
    assert all(event[3] == rx for event in trace.device if event[2] == "notify")
    assert all(
        op.kind is False and op.characteristic == tx
        for op in trace.operations
        if op.kind not in ("notify", "read")
    )

    # RECHECK reverses the original clock and alarm selector table.
    if sid in (_OKIN_FOUR, _OKIN_SIX):
        clock = ("e780017e00020304050b", "e780017e0610021338b6")[instant]
        assert writes["connect"] == [(0, clock), (7, clock)]
        assert not [op for op in trace.operations if op.kind == "read"]
        assert not _reports(trace, "button:meise_motion_settings_refresh")
        manual = (
            ("e780017e0002030415fb", "e780017e061002140ce1")
            if sid == _OKIN_FOUR
            else ("e780017e0002030417f9", "e780017e061002140edf")
        )[instant]
        assert writes["sync_clock"] == [(0, manual), (7, manual)]
        query, disable = "e180039b", "ed80030000000000000000000000008f"
        one_shot = ("ed80034011020f00000000000000002d", "ed80032011020f00000000000000004d")[instant]
        recurring, mode = "ed80038611072a0000000000000000c7", "11"
        if sid == _OKIN_FOUR:
            one_shot = ("ed80034013020f00000000000000002b", "ed80032013020f00000000000000004b")[
                instant
            ]
    else:
        clock = ("07047e000204030405", "07047e061003021338")[instant]
        assert writes["connect"] == [(0, clock), (7, "00b0"), (314, "00b0")]
        assert [
            (op.at_ms, op.characteristic)
            for op in trace.operations
            if op.command == "connect" and op.kind == "read"
        ] == [(321, "00002a26" + _SIG), (321, "00002a27" + _SIG)]
        manual = (
            ("07047e00020403040f", "07047e061003021406")
            if sid == _FOUR
            else ("07047e000204030410", "07047e061003021407")
        )[instant]
        assert writes["sync_clock"] == [(0, manual)]
        query, disable = "00c0", "070500000000000000"
        one_shot = ("07054005020f000101", "07052005020f000101")[instant]
        recurring, mode = "07058605072a000101", "05"

    mask = ("40", "20")[instant]
    once_mode = "13" if sid == _OKIN_FOUR else mode
    for command, frame, reply, time, weekdays in (
        ("alarm:one_shot", one_shot, f"a50c0e00{mask}{once_mode}020f0001", "02:15", []),
        ("alarm:weekdays", recurring, f"a50c0e0086{mode}072a0001", "07:42", ["monday", "tuesday"]),
        ("alarm:disable", disable, "a50c0e00000000000000", None, None),
    ):
        assert writes[command] == [(0, frame), (307, query)]
        replies = _reports(trace, command)
        assert list(replies.values()) == [reply]
        wake = "memory_2" if sid == _OKIN_FOUR and command == "alarm:one_shot" else "memory_1"
        assert {
            key: value for _, trigger, _, key, value in trace.published if trigger in replies
        } == {
            "meise_motion_alarm_enabled": time is not None,
            "meise_motion_alarm_time": time,
            "weekdays": weekdays,
            "wake_action": wake if time else None,
        }


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", (_FOUR, _OKIN_FOUR, _OKIN_SIX, _SLEEP))
def test_model_controls_and_release(instant: int, sid: str) -> None:
    trace, calls, writes = _exchange(sid, instant)
    extended = sid in (_OKIN_FOUR, _OKIN_SIX)
    move, stop, delay = (
        ("e6fe16010000000004", "e6fe16000000000005", 300)
        if extended
        else ("05020000000100", "05020000000000", 100)
    )
    if sid in (_FOUR, _OKIN_FOUR):
        for axis, raw, checked in (
            ("neck", "05020000001000", "e6fe161000000000f5"),
            ("lumbar", "05020000004000", "e6fe164000000000c5"),
        ):
            assert writes[f"cover:{axis}_open"] == [
                (0, checked if extended else raw),
                (200 + delay, stop),
            ]
        for name, raw, checked in (
            ("memory_recall_2", "05020004000000", "e6fe16000004000001"),
            ("preset_anti_snore", "05020000800000", "e6fe16008000000085"),
        ):
            assert writes[name] == [(0, checked if extended else raw), (300 + delay, stop)]
        assert writes["button:meise_motion_light"] == [
            (0, "e6fe16000002000003" if extended else "05020002000000")
        ]
        for name, raw, checked in (
            ("switch:meise_motion_massage=on", "05020000010000", "e6fe16000100000004"),
            ("switch:meise_motion_massage=off", "05020200000000", "e6fe16000000020003"),
            ("button:meise_motion_massage_wave", "05021000000000", "e6fe160000001000f5"),
            ("button:meise_motion_massage_intensity", "050200000c0000", "e6fe16000c000000f9"),
            ("button:meise_motion_massage_timer", "05020000020000", "e6fe16000200000003"),
        ):
            assert writes[name] == (
                [(0, checked)] if extended else [(0, raw), (7, "00b0"), (314, "00b0")]
            )
        blocked = {"preset_tv", "memory_program_1", "memory_program_2"}
    else:
        for axis, okin, sleep in (
            ("neck", "05022000001000", "0502e000000000"),
            ("lumbar", "05022000004000", "0502a000000000"),
            ("tilt", "e6fe161000000000f5", "05020000004000"),
            ("bed_height", "05020000005000", "05020000005000"),
        ):
            assert writes[f"cover:{axis}_open"] == [
                (0, okin if extended else sleep),
                (200 + delay, stop),
            ]
        assert writes["hold_tv"] == [
            *((at, "05020000400000") for at in range(0, 1000, 300)),
            (1000 + delay, stop),
        ]
        blocked = {"preset_anti_snore", "lights_toggle"}
        assert "button:meise_motion_light" not in calls
        # HA agrees with the original vectors here. The December 3 addendum
        # gives different save words, and no receiver result is established.
        for command, frame in (
            ("memory_program_1", "05020005000000"),
            ("button:meise_motion_save_tv", "05020004400000"),
            ("button:meise_motion_save_zero_g", "05020004100000"),
        ):
            assert writes[command] == [(200, "05020000000300"), (1200, frame)]
            assert not _reports(trace, command)
    assert {k for k, v in calls.items() if v["status"] == "error"} == blocked | (
        {"fault:link_loss"} if sid == _SLEEP else set()
    )
    for name in blocked:
        assert calls[name]["error"] == "ServiceValidationError" and calls[name]["intended"]
        assert not writes[name]

    for end, count, elapsed in (("expire", 10, 2000), ("stop", 7, 1375)):
        command = f"lease:{end}"
        assert calls[command]["call"]["renew_after_ms"] == 800
        assert calls[command]["before_release"] == count
        assert calls[command]["ended_ms"] == elapsed
        assert writes[command] == [
            *((i * 200, move) for i in range(count)),
            (elapsed + delay, stop),
        ]


@pytest.mark.parametrize("sid", (_FOUR, _SLEEP))
@pytest.mark.parametrize("instant", (0, 1))
def test_sleep_settings_history_and_fragment_dispatch(sid: str, instant: int) -> None:
    trace, commands, writes = _exchange(sid, instant)
    off = "a50b" + "00" * 18
    if sid == _SLEEP:
        # The December 5b example never becomes an A5 0B reply. Only the second
        # probe publishes settings, and privacy needs the device information reads.
        assert list(_reports(trace, "connect").values()) == [
            "a5fe160000000000000000000000000106000102",
            "31323334",
            off,
        ]
        assert [
            (source, key, value) for _, source, _, key, value in trace.published if 0 < source <= 5
        ] == [
            (3, "meise_motion_anti_snore", False),
            (3, "meise_motion_anti_snore_level", "Low"),
            (5, "meise_motion_privacy", False),
        ]
    else:
        assert list(_reports(trace, "connect").values()) == [off, off]
    privacy = off[:-4] + ("0100" if sid == _SLEEP else "0002")
    for command, key, response, field, value in (
        ("switch:meise_motion_privacy=on", "01b201", privacy, "meise_motion_privacy", True),
        ("switch:meise_motion_privacy=off", "01b200", off, "meise_motion_privacy", False),
        (
            "anti_snore:head_low",
            "040b010101",
            off[:30] + "0101000000",
            "meise_motion_anti_snore",
            True,
        ),
        (
            "anti_snore:enable",
            "040b010206",
            off[:30] + "0106000000",
            "meise_motion_anti_snore_level",
            "High",
        ),
        ("anti_snore:disable", "040b000000", off, "meise_motion_anti_snore", False),
    ):
        assert writes[command] == (
            [(0, key), (7, "00b0"), (314, "00b0")]
            if field == "meise_motion_privacy"
            else [(0, key), (307, key), (314, "00b0"), (621, "00b0")]
        )
        reports = _reports(trace, command)
        assert list(reports.values()) == [response, response]
        # The following switch also publishes its commanded state before its
        # own first reply. Only readings at the notification time come from it.
        assert [
            (src, v)
            for at, src, _, k, v in trace.published
            if src in reports and field == k and at == trace.device[src - 1][0]
        ] == [(index, value) for index in reports]
    assert writes["button:meise_motion_anti_snore_demo_elevation"] == [
        (0, "040b020102"),
        (307, "040b020102"),
        (414, "05020000000000"),
    ]

    recent = "a63000000003017e0001170a"
    assert writes["history:new"] == writes["history:no_new"] == [(0, "01b102"), (107, "01b102")]
    assert writes["history:all"] == [
        (0, "01b101"),
        (107, "01b101"),
        (1007, "01b301"),
        (1114, "01b301"),
    ]
    assert list(_reports(trace, "history:new").values()) == [recent]
    assert list(_reports(trace, "history:all").values()) == ["a63100000003017e00011700" + recent]
    assert not _reports(trace, "history:no_new")

    if sid == _SLEEP:
        lost = commands["fault:link_loss"]
        assert lost["error"] == "BedNotConnectedError" and lost["intended"]
        assert writes["fault:link_loss"] == [(0, "05020000000100")]
        assert [row for row in trace.device if row[2] == "disconnect"] == [
            [lost["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        reconnect = commands["reconnect:fault:link_loss"]
        assert reconnect["at_ms"] == lost["at_ms"] + 300
        assert reconnect["handles"][-2:] == [[264, _FFE_TX], [266, _FFE_RX]]
        assert writes["after:reconnect"] == [(0, "05020000000200"), (300, "05020000000000")]


@pytest.mark.parametrize(
    ("layout", "name", "clock", "altered", "move", "stop", "delay"),
    [
        (
            "four",
            "SLEEP",
            "07047e0b0606132a23",
            "07047e0b0607132a23",
            "05020000001000",
            "05020000000000",
            100,
        ),
        (
            "six",
            "OKIN",
            "e780017e0b06132a23a8",
            "e780017e0b06132a23a9",
            "05022000001000",
            "e6fe16000000000005",
            300,
        ),
    ],
)
def test_report_literals_and_release_gate(
    layout: str,
    name: str,
    clock: str,
    altered: str,
    move: str,
    stop: str,
    delay: int,
) -> None:
    # The classifier and the model are independent of the transport and label.
    gatt = {"services": {"6e400001" + _NORDIC: [_NUS_TX, _NUS_RX]}}
    entry = {"product_type": layout, "ble_device_name": name, "has_light": True}
    recipe = build(Route("meise_motion", None, "unrelated", gatt, entry))
    assert recipe is not None and isinstance(recipe.bed, _MeiseMotion)
    bed, notify = recipe.bed, Mock()

    def send(frame: str, at: int) -> None:
        bed.respond("write", _NUS_TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="Unexpected GATT write"):
        send(clock, 0)
    bed.respond("subscribe", _NUS_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="clock"):
        send(altered, 0)
    send(clock, 1)
    assert bed.clock == datetime(2026, 12, 6, 19, 42, 35)
    if name == "OKIN":
        send(clock, 8)
    send(move, 15)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 15 + delay, notify)
    with pytest.raises(ValueError, match="before.*release"):
        send(stop, 14 + delay)
    send(stop, 15 + delay)
    bed.respond("before", "-", b"", 15 + delay, notify)
    if layout == "six":
        with pytest.raises(ValueError, match="Unavailable"):
            send("e6fe16000002000003", 400)
        with pytest.raises(ValueError, match="Invalid control frame"):
            send("0502e000000000", 401)
        send("05020000000300", 500)
        with pytest.raises(ValueError, match="Incomplete"):
            bed.respond("before", "-", b"", 600, notify)
        with pytest.raises(ValueError, match="Invalid.*save"):
            send("05020005000000", 1499)
        send("05020005000000", 1500)
    else:
        send("05020002000000", 400)
        with pytest.raises(ValueError, match="Unavailable"):
            send("05020000010000", 401)
    notify.assert_not_called()


def test_recheck_m2_is_exclusive_to_the_two_slot_layout() -> None:
    gatt = {"services": {"6e400001" + _NORDIC: [_NUS_TX, _NUS_RX]}}
    for layout in ("four", "six"):
        entry = {"product_type": layout, "ble_device_name": "OKIN"}
        recipe = build(Route("meise_motion", None, "irrelevant", gatt, entry))
        assert recipe is not None
        bed, notify = recipe.bed, Mock()
        bed.respond("subscribe", _NUS_RX, b"", 0, notify)
        frame = bytes.fromhex("ed80030113173b000000000000000029")
        if layout == "six":
            with pytest.raises(ValueError, match="wake action"):
                bed.respond("write", _NUS_TX, frame, 1, notify)
            continue
        bed.respond("write", _NUS_TX, frame, 1, notify)
        bed.respond("write", _NUS_TX, bytes.fromhex("e180039b"), 308, notify)
        notify.assert_called_once_with(_NUS_RX, bytes.fromhex("a50c0e000113173b0001"))


async def test_replay_rejects_publishing_the_ignored_fragment() -> None:
    snapshot = read_json(_SNAPSHOT)
    assert not await wire_snapshot.replay(snapshot, [_SLEEP], require_full=True)
    first = snapshot["scenarios"][_SLEEP]["info"]["device"][0]
    first[4] = "a50b" + first[4][4:]
    mismatch = await wire_snapshot.replay(snapshot, [_SLEEP], require_full=True)
    assert "published" in mismatch[_SLEEP]
