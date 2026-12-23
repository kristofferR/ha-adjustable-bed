"""Nordic ASCII gestures from NU503, W.Silver 3.3.7 and corrected ZERO G 1.1."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.richmat_legacy import Legacy, build
from scripts.wire_contract import Timeline
from tests.richmat_legacy_vectors import FROZEN_FRAMES, ZERO_G

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_BUTTON = "button:richmat_legacy_"

type Writes = dict[str, list[tuple[int, bytes]]]


@pytest.fixture(scope="module")
def legacy() -> dict:
    return wire_store.load(family="richmat_legacy")


def _capture(snapshot: dict, sid: str, instant: int) -> tuple[dict, Timeline, Writes]:
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    delta = info["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    stream = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    writes: Writes = {name: [] for name in rows}
    for op in stream.operations:
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload))
    return rows, stream, writes


def test_only_the_selected_legacy_app_screen_and_nordic_writer_are_accepted() -> None:
    layout = {"services": {_SERVICE: [_TX, _RX]}}
    route = Route("sleep_evolution", "auto", "unrelated", layout, {"protocol_variant": "A6"})
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Legacy)
    assert build(replace(route, variant="a6")) is None
    assert build(replace(route, bed_type="wsilver_legacy")) is None
    assert build(replace(route, bed_type="zero_g")) is None
    assert build(replace(route, layout={"services": {"other": [_TX], _SERVICE: [_RX]}})) is None
    for props in ({"*": []}, {"*": ["write"], _TX: []}, {_TX: ["notify"]}):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    props = {"*": [], _TX: ["write-without-response"]}
    assert build(replace(route, layout={**layout, "properties": props}))

    bed, notify = recipe.bed, Mock()
    for action, uuid, data in (
        ("subscribe", _RX, b""),
        ("write", _RX, b"$"),
        ("write", _TX, b"EEE"),
    ):
        with pytest.raises(ValueError, match="Nordic"):
            bed.respond(action, uuid, data, 0, notify)
    with pytest.raises(ValueError, match="Unknown A6"):
        bed.respond("write", _TX, b"e", 0, notify)
    for i in range(3):
        bed.respond("write", _TX, b"E", i * 7, notify)
    bed.respond("write", _TX, b"n", 21, notify)
    with pytest.raises(ValueError, match="Missing legacy release"):
        bed.respond("before", "-", b"", 28, notify)
    bed.respond("write", _TX, b"n", 28, notify)
    bed.respond("before", "-", b"", 35, notify)
    notify.assert_not_called()


def test_a_later_stop_cannot_cover_an_unreleased_motion() -> None:
    route = Route("zero_g", "6B", "other", {"services": {_SERVICE: [_TX]}}, {})
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="wake"):
        bed.respond("write", _TX, b"$", 0, notify)
    bed.respond("write", _TX, b"m", 0, notify)
    bed.respond("write", _TX, b"$", 7, notify)
    with pytest.raises(ValueError, match="Changed"):
        bed.respond("write", _TX, b"%", 300, notify)
    with pytest.raises(ValueError, match="Missing legacy release"):
        bed.respond("before", "-", b"", 600, notify)
    bed.respond("write", _TX, b"n", 600, notify)
    bed.respond("before", "-", b"", 607, notify)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "The physical bed session changed", declared=True
    )


def test_v1_entry_marker_and_exact_confirmation_rejection() -> None:
    route = Route("zero_g", "V1", "other", {"services": {_SERVICE: [_TX]}}, {})
    entry = build(route)
    assert entry
    notify = Mock()
    with pytest.raises(ValueError, match="entry marker"):
        entry.bed.respond("before", "-", b"", 0, notify)
    entry.bed.respond("write", _TX, b"m", 7, notify)
    entry.bed.respond("before", "-", b"", 7, notify)
    detail = "Turn on the confirmation to save the bed position."
    assert entry.bed.intended("save:unconfirmed", "ServiceValidationError", detail, declared=True)
    assert not entry.bed.intended(
        "save:unconfirmed", "ServiceValidationError", "other", declared=True
    )
    assert not entry.bed.intended(
        "save:unconfirmed", "ServiceValidationError", detail, declared=False
    )
    assert not entry.bed.intended("save:confirmed", "ServiceValidationError", detail, declared=True)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "down", "head", "period"),
    [
        ("sleep_evolution", b"$", b"$", 100),
        ("sleep_evolution:A2", b"$", b"$", 100),
        ("sleep_evolution:6B", b"m", b"$", 300),
        ("sleep_evolution:A6", b"$", b"$", 100),
        ("sleep_evolution:B6", b"$", b"$", 100),
        ("sleep_evolution:BE", b"m", b"$", 300),
        ("sleep_evolution:GV", b"m", b"1", 100),
        ("sleep_evolution:ON", b"m", b"$", 300),
        ("sleep_evolution:U3", b"$", b"$", 100),
        ("sleep_evolution:U5", b"$", b"$", 100),
        ("sleep_evolution:X1", b"$", b"$", 300),
        ("wsilver_legacy", b"$", b"$", 100),
        ("wsilver_legacy:GV", b"m", b"$", 300),
        ("wsilver_legacy:TL", b"m", b"$", 300),
        ("zero_g", b"m", b"$", 300),
        ("zero_g:02", b"m", b"$", 300),
        ("zero_g:BE", b"m", b"$", 300),
        ("zero_g:LP", b"m", b"1", 300),
        ("zero_g:T3", b"m", b"$", 300),
        ("zero_g:TW", b"m", b"$", 100),
        ("zero_g:V1", b"m", b"$", 150),
    ],
)
def test_screen_alphabet_and_renewed_head_gestures(
    legacy: dict, instant: int, sid: str, down: bytes, head: bytes, period: int
) -> None:
    rows, stream, writes = _capture(legacy, sid, instant)
    info = legacy["scenarios"][sid]["info"]
    prefix = info["setup"]["protocol_variant"]
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    assert info["time_controls"] == []
    assert writes["connect"] == ([(0, b"m")] if prefix == "V1" else [])
    zero_g = info["bed_type"] == "zero_g"
    response = not zero_g and prefix != "A6"
    assert all(op.characteristic == _TX and op.kind is response for op in stream.operations)
    expected = (
        {
            byte.lower()
            for v in ZERO_G["vectors"]
            if v["inputs"]["command"].split(":")[0].removesuffix("/massage") == prefix
            for byte in v["expected_attempts"]
        }
        if zero_g
        else FROZEN_FRAMES[f"{info['bed_type']}:{prefix}"]
    )
    if sid == "wsilver_legacy:TL":
        expected = expected - {"32"} | {"3c"}  # The light key's own repeat timer.
    elif sid == "zero_g:T3":
        expected = expected | {"25", "27"}  # In the screen's command table, without a key.
    assert {op.payload.hex() for op in stream.operations} == expected
    if zero_g:
        control = rows["sample:two_ticks"]["call"]["args"][0]
        vector = next(v for v in ZERO_G["vectors"] if v["id"] == f"{prefix}:{control}@two-ticks")
        assert [value.hex().upper() for _, value in writes["sample:two_ticks"]] == vector[
            "expected_attempts"
        ]
    if prefix != "U5":
        assert stream.device == []
    assert not info.get("interrupted_writes")
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert row["ended_ms"] == end
        assert row["call"]["renew_after_ms"] == 800
        # Screen timers keep their phase across presses. A pending DOWN
        # serializes the first refresh behind the synthetic 7 ms write.
        first = period - row["at_ms"] % period
        motion = [(0, down), *((max(7, t), head) for t in range(first, end, period))]
        assert row["before_release"] == len(motion)
        release = [(end, b"n")]
        if name == "lease:stop":
            # The coordinator also invokes the screen's separate STOP action.
            release += (
                [(1382, b"m"), (1679, b"2"), (1686, b"n")] if prefix == "LP" else [(1382, b"n")]
            )
        assert writes[name] == motion + release


@pytest.mark.parametrize("instant", [0, 1])
def test_counter_gap_and_a6_extra_short_release(legacy: dict, instant: int) -> None:
    for sid, gap in (("sleep_evolution", 1700), ("wsilver_legacy", 1500)):
        _, _, writes = _capture(legacy, sid, instant)
        assert writes[_BUTTON + "h26_lounge"] == [
            (1000, b"."),
            (1007, b"."),
            (1014, b"."),
            (1021, b"n"),
        ]
        assert writes["memory:gap"] == [(gap, b"n")]
        assert writes[_BUTTON + "h26_lounge_save"] == [(2037, b"+"), (2044, b"n")]
        assert writes[_BUTTON + "h26_tv_save"] == [(2058, b","), (2065, b"n")]
    _, _, a6 = _capture(legacy, "sleep_evolution:A6", instant)
    assert a6["head_up"] == [(0, b"$"), *((t, b"$") for t in range(500, 1000, 100)), (1000, b"n")]
    assert a6["sample:two_ticks"] == [(0, b"$"), (90, b"$"), (190, b"$"), (250, b"n")]
    assert a6[_BUTTON + "iv_post6"] == [
        (1000, b"E"),
        (1007, b"E"),
        (1014, b"E"),
        (1021, b"n"),
        (1028, b"n"),
    ]
    assert a6[_BUTTON + "iv_post6_save"] == [(2006, b"f"), (2013, b"n")]
    for sid in ("sleep_evolution:6B", "zero_g"):
        _, _, six_b = _capture(legacy, sid, instant)
        assert six_b["sample:two_ticks"] == [(0, b"m"), (297, b"$"), (597, b"$"), (797, b"n")]


@pytest.mark.parametrize("instant", [0, 1])
def test_corrected_keys_send_what_their_names_say(legacy: dict, instant: int) -> None:
    def codes(writes: Writes, name: str) -> bytes:
        return b"".join(dict.fromkeys(value for _, value in writes[name]))

    _, _, a2 = _capture(legacy, "sleep_evolution:A2", instant)
    for key, recall, save in (("lounge", b".", b"+"), ("tv", b"/", b","), ("zg", b"0", b"-")):
        assert codes(a2, f"{_BUTTON}h26_{key}") == recall + b"n"
        assert codes(a2, f"{_BUTTON}h26_{key}_save") == save + b"n"
    for sid in ("sleep_evolution:ON", "mlily_legacy:TH", "zero_g:T3"):
        _, _, writes = _capture(legacy, sid, instant)
        for name, code in (("back_up", b"$"), ("back_down", b"%"), ("legs_up", b"&"), ("legs_down", b"'")):
            assert codes(writes, name) == b"m" + code + b"n", (sid, name)
    _, _, y2 = _capture(legacy, "mlily_legacy:Y2", instant)
    assert codes(y2, _BUTTON + "iv_post8_save") == b"fn"
    _, _, light = _capture(legacy, "wsilver_legacy:TL", instant)
    assert codes(light, _BUTTON + "iv_post8") == b"<n"


@pytest.mark.parametrize("instant", [0, 1])
def test_gv_axis_defaults_off_key_and_rejection_of_bed_sides(legacy: dict, instant: int) -> None:
    for app, default, period, head, foot in (
        ("sleep_evolution", b"3", 100, b"1", b"3"),
        ("wsilver_legacy", b"$", 300, b"$", b"&"),
    ):
        rows, _, writes = _capture(legacy, app + ":GV", instant)
        start = 465 if app == "sleep_evolution" else 265
        assert writes["hold_btn_posup"] == [
            (0, b"m"),
            *((t, default) for t in range(start, start + 1000, period)),
            (start + 1000, b"n"),
        ]
        for name, char in (("sample:head", head), ("sample:foot", foot)):
            assert [value for _, value in writes[name]] == [b"m", char, b"n"]
        assert rows["side:right"]["error"] == "ValueError" and not writes["side:right"]
        if app == "wsilver_legacy":
            assert writes["gesture:off"] == [(0, b"m"), (1000, b"n")]
        else:
            assert writes[_BUTTON + "btn_poweroff"] == [
                (0, b"m"),
                *((t, b"G") for t in range(79, 1000, 100)),
                (1000, b"n"),
            ]


@pytest.mark.parametrize("instant", [0, 1])
def test_u3_selector_and_u5_led_flag_on_a_fresh_link(legacy: dict, instant: int) -> None:
    _, _, u3 = _capture(legacy, "sleep_evolution:U3", instant)
    assert u3["hold_h26_tiltup"] == [(1000, b"n")]
    assert u3["select:tilt"] == [(0, b"Y"), (7, b"Y"), (14, b"Y")]
    assert u3[_BUTTON + "h26_zg"] == [*u3["select:tilt"], (1000, b"n")]
    assert u3["selected:up"] == [(0, b"A"), (41, b"A"), (100, b"n")]
    rows, stream, u5 = _capture(legacy, "sleep_evolution:U5", instant)
    assert u3["gesture:release"] == u5["gesture:release"] == [(0, b"m"), (1000, b"n")]
    fault = rows["fault:link_loss"]
    assert u5["fault:link_loss"] == [(0, b"$"), (34, b"$"), (134, b"$")]
    assert stream.device == [
        [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 234
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]
    assert not u5["reconnect:fault:link_loss"]
    assert (
        u5[_BUTTON + "h26_mhinc"]
        == u5["reconnected:light"]
        == [
            (0, b"<"),
            (7, b"<"),
            (14, b"<"),
            (1000, b"n"),
        ]
    )
    assert u5["light:alternate"] == [(0, b"u"), (7, b"u"), (14, b"u"), (1000, b"n")]


@pytest.mark.parametrize("instant", [0, 1])
def test_zero_g_momentary_keys_and_v1_stages(legacy: dict, instant: int) -> None:
    for app, refreshes in (
        ("sleep_evolution", [(272, b"A"), (572, b"A"), (872, b"A"), (1000, b"n")]),
        ("zero_g", [(286, b"A"), (293, b"n")]),
    ):
        rows, stream, writes = _capture(legacy, app + ":BE", instant)
        assert writes["massage_timer_30"] == [(0, b"m"), *refreshes]
        if app == "sleep_evolution":
            assert writes["sample:massage_30"] == [(0, b"m"), (255, b"A"), (375, b"n")]
        # Commanded state has no incoming frame.
        end = rows["massage_timer_30"]["at_ms"] + refreshes[-1][0] + 7
        assert stream.published[-1] == [end, 0, "state", "massage_timer", 30]
    _, _, zero_two = _capture(legacy, "zero_g:02", instant)
    assert zero_two[_BUTTON + "h26_tv"] == [
        (0, b"m"),
        (7, b"X"),
        (14, b"X"),
        (21, b"X"),
        (28, b"n"),
    ]
    assert zero_two[_BUTTON + "h26_tv_save"] == [(0, b"m"), (6251, b"d"), (6258, b"n")]
    rows, _, v1 = _capture(legacy, "zero_g:V1", instant)
    assert v1[_BUTTON + "h26_zg1"] == [(0, b"E"), (7, b"n")]
    assert v1[_BUTTON + "h26_zg1_save"] == [(4000, b"f"), (4007, b"n")]
    assert (
        rows["save:unconfirmed"]["error"] == "ServiceValidationError" and not v1["save:unconfirmed"]
    )
    sequence = v1[_BUTTON + "position_sequence"]
    for start, end, key, markers, first, last in (
        (0, 13000, b"1", 3, 79, 12979),
        (13007, 23007, b"$", 20, 13129, 22879),
        (23014, 28014, b"&", 10, 23029, 27979),
    ):
        stage = [(at, value) for at, value in sequence if start <= at <= end]
        assert stage[0] == (start, b"m") and stage[-1] == (end, b"n")
        assert all(value in (b"m", key) for _, value in stage[:-1])
        assert stage[1] == (first, key) and stage[-2] == (last, key)
        assert sum(value == b"m" for _, value in stage) == markers


def test_file_replay_detects_an_altered_release() -> None:
    snapshot = wire_store.load(family="richmat_legacy")
    sid = "sleep_evolution:A6"
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        release = snapshot["scenarios"][sid]["commands"]["lease:expire"]["writes"][-1]
        assert release[3] == "6e"
        release[3] = "24"
        failures = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
    assert "command lease:expire write" in failures[sid]
