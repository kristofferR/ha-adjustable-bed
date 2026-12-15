"""Saatva 1.1.0 P1 vectors and selected-side behavior on a single physical link."""

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.saatva import Saatva, build
from scripts.wire_contract import Timeline

_SERVICE = "0000fee9-0000-1000-8000-00805f9b34fb"
_TX = "d44bc439-abfd-45a2-b575-925416129600"
_TOP = "saatva:bt3000fh_split_top"
_ROUTES = {
    "saatva": ("bt2000_standard", "standard"),
    "saatva:bt2000_split": ("bt2000_split", "split"),
    "saatva:bt3000_standard": ("bt3000_standard", "standard"),
    "saatva:bt3000_split": ("bt3000_split", "split"),
    _TOP: ("bt3000fh_split_top", "splitTop"),
}
_TAPS = {
    "preset_flat": "6e010031a0",
    "preset_zero_g": "6e010045b4",
    "preset_anti_snore": "6e010046b5",
    "memory_program_1": "6e01002b9a",
    "memory_program_2": "6e01002c9b",
    "memory_recall_1": "6e01002e9d",
    "memory_recall_2": "6e01002f9e",
}
_PLUS = {
    "preset_tv": "6e010058c7",
    "massage_head_up": "6e01004cbb",
    "massage_head_down": "6e01004dbc",
    "massage_foot_up": "6e01004ebd",
    "massage_foot_down": "6e01004fbe",
    "massage_toggle": "6e01005dcc",
    "massage_mode_step": "6e010048b7",
    "massage_timer_10": "6e01005fce",
    "massage_timer_20": "6e010063d2",
    "lights_toggle": "6e01003cab",
}
_RIGHT_MASSAGE = {"massage_head_up": "6e01014cbc", "massage_head_down": "6e01014dbd"}


def test_only_selected_model_layout_and_p1_writer_match() -> None:
    scenario, layout = wire_inputs.case(_TOP)
    route = Route("saatva", "bt3000fh_split_top", "probe", layout, scenario.entry_data)
    assert build(route) is not None
    assert build(replace(route, variant="bt3000_split")) is None
    assert build(replace(route, entry_data={**route.entry_data, "product_type": "split"})) is None
    assert build(replace(route, layout={**layout, "services": {"other": [_TX]}})) is None
    for flags in (["write"], ["write-without-response"]):
        layout["properties"][_TX] = flags
        assert build(route) is None


def test_receiver_rejects_dormant_keys_invalid_sides_and_out_of_order_presses() -> None:
    bed = Saatva("bt3000fh_split_top")
    notify = Mock()

    def send(frame: str, at: int) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("subscribe", _TX, b"", 0, notify)
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("write", "other", bytes.fromhex("6e01002493"), 0, notify)
    for frame in ("6e01002492", "ee01051234567800c0"):
        with pytest.raises(ValueError, match="P1 frame"):
            send(frame, 0)
    for frame in ("6e01002998", "6e01005ecd", "6e01013cac", "6e01012696", "6e01006edd"):
        with pytest.raises(ValueError, match="side or key"):
            send(frame, 0)
    send("6e01002493", 7)
    send("6e01012494", 14)
    for frame, at in (("6e01012494", 21), ("6e01002493", 99), ("6e01002594", 107)):
        with pytest.raises(ValueError, match="repeat or side"):
            send(frame, at)
    send("6e01002493", 107)
    bed.respond("before", "-", b"", 150, notify)
    send("6e010031a0", 157)
    with pytest.raises(ValueError, match="repeat"):
        send("6e010031a0", 257)
    bed = Saatva("bt2000_split")
    for frame in ("6e01012494", "6e010058c7", "6e01003cab", "6e01004cbb"):
        with pytest.raises(ValueError, match="side or key"):
            send(frame, 0)
    notify.assert_not_called()


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    data = wire_store.load(family="saatva")
    case = data["scenarios"][sid]
    info = case["info"]
    variant, product = _ROUTES[sid]
    assert info["setup"]["entry_data"] == {"protocol_variant": variant, "product_type": product}
    assert info["setup"]["gatt"] == {
        "services": [[_SERVICE, [_TX]]],
        "properties": {_TX: ["write", "write-without-response"]},
    }
    assert info["time_controls"] == []
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    stream = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    assert all(op.characteristic == _TX for op in stream.operations)
    # The synthetic 7 ms write at the setup test's 2 s deadline never reaches the receiver.
    end = rows["button:test_head"]["at_ms"] + 2000
    interrupted = delta.get("interrupted_writes", info["interrupted_writes"])
    [(index, at)] = interrupted
    op = stream.operations[index - 1]
    assert (op.command, op.at_ms, at) == ("button:test_head", end, end)
    return rows, stream


def _motion(left: str, right: str | None = None, *, last: int = 900) -> list[tuple[int, bool, str]]:
    frames = [(0, left)]
    if right:
        frames.append((7, right))
    return [
        (tick + offset, False, frame)
        for tick in range(0, last + 1, 100)
        for offset, frame in frames
        if tick + offset <= last
    ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _ROUTES)
def test_model_keys_movements_and_end_of_refresh(sid: str, instant: int) -> None:
    rows, stream = _capture(sid, instant)
    top = sid == _TOP

    def writes(name: str) -> list[tuple[int, bool | str | None, str]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.kind, op.payload.hex())
            for op in stream.operations
            if op.command == name
        ]

    for name in ("connect", "stop_all", "head_stop", "feet_stop", "back_stop", "legs_stop"):
        assert rows[name]["status"] == "no_writes" and not writes(name)
    right_up = "6e01012494" if top else None
    right_down = "6e01012595" if top else None
    assert writes("head_up") == _motion("6e01002493", right_up, last=907)
    assert writes("head_down") == _motion("6e01002594", right_down, last=907)
    assert writes("feet_up") == _motion("6e01002695")
    assert writes("feet_down") == _motion("6e01002796")
    assert writes("button:test_head") == _motion("6e01002493", last=2000)
    assert writes("stop:back_open") == _motion("6e01002493", right_up, last=300)
    for name, elapsed in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        expected = _motion("6e01002594", right_down, last=elapsed)
        assert row["call"]["pulse_lease"]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (elapsed, len(expected))
        assert writes(name) == expected

    if not top:
        assert stream.device == []
    for name, frame in _TAPS.items():
        assert writes(name) == [(0, True, frame)]
    if sid in ("saatva", "saatva:bt2000_split"):
        assert not rows.keys() & _PLUS.keys()
        assert stream.published == []
        return
    for name, frame in _PLUS.items():
        expected_tap = [(0, True, frame)]
        if top and name in _RIGHT_MASSAGE:
            expected_tap.append((7, True, _RIGHT_MASSAGE[name]))
        assert writes(name) == expected_tap
    # A commanded timer is the sole publication. There is no measured state.
    assert stream.published == [
        [rows[f"massage_timer_{minutes}"]["at_ms"] + 7, 0, "state", "massage_timer", minutes]
        for minutes in (10, 20)
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_split_top_selected_head_shared_controls_and_recovery(instant: int) -> None:
    rows, stream = _capture(_TOP, instant)
    for name, frame, count, response in (
        ("left:head_up", "6e01002493", 10, False),
        ("right:head_down", "6e01012595", 10, False),
        ("right:massage_head_up", "6e01014cbc", 1, True),
        ("right:foot_down", "6e01002796", 10, False),
        ("right:flat", "6e010031a0", 1, True),
        ("right:lights_toggle", "6e01003cab", 1, True),
        ("right:memory_recall_1", "6e01002e9d", 1, True),
        ("fault:link_loss", "6e01012494", 2, False),
        ("right:head_up", "6e01012494", 10, False),
    ):
        row = rows[name]
        assert row["call"]["side"] == ("left" if name.startswith("left:") else "right")
        assert [
            (op.at_ms - row["at_ms"], op.kind, op.payload.hex())
            for op in stream.operations
            if op.command == name
        ] == [(100 * i, response, frame) for i in range(count)]

    denied = rows["right:test_head"]
    assert (
        denied["error"] == "ServiceValidationError" and denied["intended"] and not denied["writes"]
    )
    fault = rows["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["intended"]
    assert stream.device == [
        [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = rows["reconnect:fault:link_loss"]
    assert reconnect["status"] == "no_writes" and reconnect["handles"] == [[258, _TX]]
    assert reconnect["at_ms"] == fault["at_ms"] + 200 == rows["right:head_up"]["at_ms"]
    assert fault["call"] == rows["right:head_up"]["call"]
    bed = Saatva("bt3000fh_split_top")
    for name, row in (("right:test_head", denied), ("fault:link_loss", fault)):
        assert bed.intended(name, row["error"], "different failure", declared=True) is None
    assert bed.intended("fault:link_loss", fault["error"], fault["detail"], declared=True) is None


def test_replay_rejects_substituting_the_left_frame_for_the_right_head() -> None:
    data = wire_store.load(family="saatva")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(data, [_TOP], require_full=True)) == {}
        writes = data["scenarios"][_TOP]["commands"]["head_up"]["writes"]
        writes[1][3] = "6e01002493"
        failures = runner.run(wire_snapshot.replay(data, [_TOP], require_full=True))
    assert "command head_up write" in failures[_TOP]
