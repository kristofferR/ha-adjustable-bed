"""Base Remote 1.0.1 inputs02 menu literals and synthetic receiver exchanges."""

from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.baseremote import BaseRemote, build
from scripts.wire_contract import Timeline
from tests.richmat_key_tables import all_off

_SIX = "richmat_classic_apps:baseremote:6BRM"
_NORDIC = _SIX + ":nordic"
_BURM = "richmat_classic_apps:baseremote:BURM"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_P2_END = ("6e01006edd", "6e01016ede", "6e01026edf")
_RECONNECT = "reconnect:fault:link_loss"


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="baseremote")
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == (["alarm"] if sid == _BURM else [])
    return case["commands"], wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)


def _writes(stream: Timeline, commands: dict, name: str) -> list[tuple[int, str]]:
    start = commands[name]["at_ms"]
    return [
        (op.at_ms - start, op.payload.hex())
        for op in stream.operations
        if op.command == name and op.payload
    ]


def test_receiver_checks_mode_release_menu_and_settings() -> None:
    case, layout = wire_inputs.case(_BURM)
    route = Route(
        case.bed_type,
        case.protocol_variant,
        "other-id",
        layout,
        case.entry_data,
        case.receiver_options,
    )
    assert build(replace(route, variant="svenson")) is None
    assert build(replace(route, entry_data={"product_type": "6BRM"})) is None
    assert build(replace(route, layout={**layout, "properties": {}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, BaseRemote)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _W1_TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="GATT"):
        write("6e02010071")
    bed.respond("subscribe", _W1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write("6e08010178")
    for frame in ("6e02010071", "6e08010178", "6e0a000179", "6e1a000088"):
        write(frame)
    with pytest.raises(ValueError, match="checksum"):
        write("6e01002494")
    with pytest.raises(ValueError, match="mode"):
        write("6e01032496")
    with pytest.raises(ValueError, match="menu"):
        write("6e010034a3")  # The loaded Nordic 6BRM override has no place on BURM.
    write("6e01022495")
    with pytest.raises(ValueError, match="another mode"):
        write(_P2_END[0])
    with pytest.raises(ValueError, match="between keys"):
        write("6e01022596")
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 0, notify)
    write(_P2_END[2])
    with pytest.raises(ValueError, match="RGB pair"):
        write("6e0cff98116e0dcb0045")
    with pytest.raises(ValueError, match="setting"):
        write("6e06052ea7")
    write("6e05a00013")
    with pytest.raises(ValueError, match="alarm high"):
        write("6e01022495")
    write("6e06052ea7")
    assert bed.alarm == (1440, 0x2E)
    notify.assert_called_with(_W1_RX, bytes.fromhex("6e07010177"))
    write("6e0b000079")
    assert bed.lamp_word == 0
    with pytest.raises(ValueError, match="lamp duration"):
        write("6e0bffff77")
    detail = "Choose a control available on this bed layout and Bluetooth connection."
    assert bed.intended("lights_toggle", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("lights_toggle", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("lights_toggle", "ServiceValidationError", "wrong", declared=False)
    assert not bed.intended("lights_toggle", "ValueError", detail, declared=False)
    assert not bed.intended("light_color", "ServiceValidationError", detail, declared=False)
    alarm = "Choose an alarm action and massage combination offered by this bed layout."
    assert not bed.intended("alarm:memory", "ServiceValidationError", alarm, declared=True)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "tx", "rx", "response", "start"),
    [
        (
            _SIX,
            "0000fff2-0000-1000-8000-00805f9b34fb",
            "0000fff1-0000-1000-8000-00805f9b34fb",
            True,
            [(300, "6e02010071"), (307, "6e0a000179"), (814, "6e1a000088")],
        ),
        (
            _NORDIC,
            "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
            "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
            True,
            [(0, "6e0a000179"), (507, "6e1a000088")],
        ),
        (
            _BURM,
            _W1_TX,
            _W1_RX,
            False,
            [(300, "6e02010071"), (307, "6e08010178"), (814, "6e0a000179"), (1321, "6e1a000088")],
        ),
    ],
)
def test_settings_and_subscription(
    sid: str, tx: str, rx: str, response: bool, start: list[tuple[int, str]], instant: int
) -> None:
    commands, stream = _capture(sid, instant)
    assert _writes(stream, commands, "connect") == start
    subscriptions = []
    for op in stream.operations:
        if op.kind in ("notify", "unnotify"):
            assert op.characteristic == rx
            subscriptions.append((op.command, op.kind))
        else:
            assert op.kind is response and op.characteristic == tx
    expected = [("connect", "notify")]
    if sid == _BURM:
        assert _writes(stream, commands, _RECONNECT) == start
        expected.append((_RECONNECT, "notify"))
    assert subscriptions == [*expected, ("session:unsubscribe", "unnotify")]
    failures = {name for name, row in commands.items() if row.get("intended")}
    assert failures == (
        {"lights_toggle"} if sid == _BURM else {"lights_toggle", "light_color", "alarm:memory"}
    )
    assert all(
        commands[name]["error"] == "ServiceValidationError" and not commands[name]["writes"]
        for name in failures
    )
    for key, value, payload in (
        ("aroma_on_time", 1, "6e1b00018a"),
        ("aroma_on_time", 60, "6e1b003cc5"),
        ("aroma_interval", 1, "6e1c00018b"),
        ("aroma_interval", 60, "6e1c003cc6"),
        ("aroma_pause", 1, "6e1d00018c"),
        ("aroma_pause", 12, "6e1d000c97"),
    ):
        name = f"number:baseremote_{key}={value}"
        assert _writes(stream, commands, name) == [(0, payload)]
        assert [
            commands[name]["at_ms"] + 7,
            4 if sid == _BURM else 1,
            "state",
            f"baseremote_{key}",
            value,
        ] in stream.published
    if sid != _BURM:
        [(at, trigger, kind, char, frame, link)] = stream.device
        request = stream.operations[trigger - 1]
        assert (request.command, request.payload.hex()) == ("connect", "6e1a000088")
        assert (at, kind, char, frame, link) == (request.at_ms + 7, "notify", rx, "6e1a000189", 0)
        assert [row[4]["menu"] for row in stream.published if row[2] == "diagnostic"] == [["aroma"]]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "protocol", "layout", "count"),
    [(_SIX, "P2", "6BRM", 6), (_NORDIC, "P1", "6BRM", 6), (_BURM, "P2", "BURM", 25)],
)
def test_product_menu_and_release(
    sid: str, protocol: str, layout: str, count: int, instant: int
) -> None:
    commands, stream = _capture(sid, instant)
    rows = json.loads(
        gzip.decompress(
            (Path(__file__).parent / "fixtures/baseremote/commands.json.gz").read_bytes()
        )
    )
    menu = [row for row in rows if row[:2] == [protocol, layout]]
    assert len(menu) == count
    ends = ("6e",) if sid == _NORDIC else _P2_END[: 3 if sid == _BURM else 1]
    tick = 177 if sid == _NORDIC else 157
    for mode, end in enumerate(ends):
        for _, _, node, event, operand, literal, _, _ in menu:
            key = f"baseremote_m{mode}_n{node}"
            data = literal.lower()
            if mode:
                prefix = bytes.fromhex(f"6e01{mode:02x}{operand}")
                data = prefix.hex() + f"{sum(prefix) & 255:02x}"
            motor = sid != _BURM or 9 <= node <= 14
            if motor:
                for action, repeats, duration in (
                    ("button:", 10, (tick - 7) * 10),
                    ("hold_", 6 if sid == _NORDIC else 7, 1000),
                ):
                    writes = _writes(stream, commands, f"{action}{key}_53")
                    assert writes[:-1] == [(i * tick, data) for i in range(repeats)]
                    # The last fractional sleep is rounded up to a whole ms.
                    assert writes[-1] in [(duration + 50, end), (duration + 51, end)]
            else:
                save = event == "long-threshold"
                delay = 3000 if save else 0
                command = f"button:{key}{'_save' if save else ''}_53"
                assert _writes(stream, commands, command) == [(delay, data), (delay + 157, end)]

    # All-off on each mode, and 150 ms later a release on each. The remote has none on Nordic.
    keys = [] if sid == _NORDIC else [(7 * i, all_off(end)) for i, end in enumerate(ends)]
    start = keys[-1][0] + 107 if keys else 0
    stop = [*keys, *((start + 50 + 57 * i, end) for i, end in enumerate(ends))]
    for name in ("head_stop", "feet_stop", "back_stop", "legs_stop", "stop_all"):
        assert _writes(stream, commands, name) == stop
    # Home Assistant's own gesture end sends this button's release.
    assert _writes(stream, commands, "button:baseremote_release") == []
    first = {_NORDIC: "34", _SIX: "6e01002493", _BURM: "6e01022495"}[sid]
    for name, deadline in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = commands[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"], row["ended_ms"]) == (
            1200,
            800,
            deadline,
        )
        refresh = [(ms, first) for ms in range(0, deadline, tick)]
        assert row["before_release"] == len(refresh)
        # Gesture cleanup always uses its own mode. Explicit STOP then visits each mode.
        assert _writes(stream, commands, name) == [
            *refresh,
            (deadline + 50, ends[-1]),
            *(((deadline + 57 + ms, frame) for ms, frame in stop) if name == "lease:stop" else ()),
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_burm_countdown_light_and_reconnect(instant: int) -> None:
    commands, stream = _capture(_BURM, instant)
    memory = (("6e05a00013", "6e06052ea7"), ("6e052d00a0", "6e06002ea2"))[instant]
    massage = (("6e052c009f", "6e060181f6"), ("6e055900cc", "6e060181f6"))[instant]
    cancel = ("6e05000073", "6e06000074")
    for name, (low, high) in (
        ("alarm:memory", memory),
        ("alarm:massage", massage),
        ("alarm:cancel", cancel),
    ):
        assert _writes(stream, commands, name) == [(0, low), (307, high)]

    # LedLampActivity uses seconds as a big-endian word (0000 at zero).
    assert _writes(stream, commands, "number:baseremote_lamp_timeout=0") == [(0, "6e0b000079")]
    assert _writes(stream, commands, "number:baseremote_lamp_timeout=300") == [(0, "6e0b012ca6")]
    assert _writes(stream, commands, "light_color") == [(0, "6e0cffff786e0d8000fb")]
    assert _writes(stream, commands, "light:green") == [(0, "6e0cff98116e0dcb0046")]
    assert [
        commands["light:green"]["at_ms"] + 7,
        12,
        "state",
        "under_bed_lights_rgb",
        [152, 203, 0],
    ] in stream.published
    assert _writes(stream, commands, "fault:link_loss") == [(0, "6e01022495")]
    assert commands["fault:link_loss"]["elapsed_ms"] == 157
    lost = commands["fault:link_loss"]["at_ms"] + 60
    assert stream.device[7] == [lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    assert [lost, 8, "state", "richmat_classic_status", "disconnected"] in stream.published

    replies = []
    for index, (at, trigger, kind, rx, frame, link) in enumerate(stream.device, 1):
        if kind == "disconnect":
            continue
        op = stream.operations[trigger - 1]
        assert (at, kind, rx) == (op.at_ms + 7, "notify", _W1_RX)
        state = next(
            value
            for time, n, channel, key, value in stream.published
            if (time, n, channel, key) == (at, index, "diagnostic", "state")
        )
        if frame == "6e09":
            assert state["buffer"] == frame and not state["alarm_capable"]
        elif frame == "010078":
            assert state["alarm_capable"] and state["menu"] == ["alarm"]
        elif frame.startswith("6e0e"):
            assert state["light_capable"] and state["menu"] == ["alarm", "light"]
            assert [at, index, "state", "under_bed_lights_on", bool(link)] in stream.published
        elif frame == "6e1a000189":
            assert state["aroma_capable"] and state["menu"] == ["alarm", "aroma", "light"]
        else:
            assert state["alarm_enabled"] is (op.command != "alarm:cancel")
        replies.append((link, op.command, op.payload.hex(), frame))
    assert replies == [
        (0, "connect", "6e08010178", "6e09"),
        (0, "connect", "6e08010178", "010078"),
        (0, "connect", "6e0a000179", "6e0e00017d"),
        (0, "connect", "6e1a000088", "6e1a000189"),
        (0, "alarm:memory", memory[1], "6e07010177"),
        (0, "alarm:massage", massage[1], "6e07010177"),
        (0, "alarm:cancel", cancel[1], "6e07010278"),
        (1, _RECONNECT, "6e08010178", "6e09"),
        (1, _RECONNECT, "6e08010178", "010078"),
        (1, _RECONNECT, "6e0a000179", "6e0e00037f"),
        (1, _RECONNECT, "6e1a000088", "6e1a000189"),
    ]


def test_replay_detects_another_accessory_and_wrong_ack() -> None:
    snapshot = wire_store.load(family="baseremote")
    cases = snapshot["scenarios"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        cases[_BURM]["info"]["device"][4][4] = "6e07010278"
        cases[_SIX]["info"]["device"][0][4] = "6e0e00017d"
        failures = runner.run(wire_snapshot.replay(snapshot, require_full=True))
    assert "published" in failures[_BURM]
    assert "no number spec with key 'baseremote_aroma_on_time'" in failures[_SIX]
