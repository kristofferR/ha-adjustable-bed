"""Comfort Motion 2.2.1 corrected command, startup and callback examples."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.comfort_motion import ComfortMotion, build
from scripts.wire_beds.jiecang import build as build_dream
from tests.jiecang_vectors import FROZEN_FRAMES

_FAMILY = "comfort_motion"
_PREFIX = "jiecang_app:comfort_motion:"
_TX = "0000ff01-0000-1000-8000-00805f9b34fb"
_RX = "0000ff02-0000-1000-8000-00805f9b34fb"
_NAME = "0000ff06-0000-1000-8000-00805f9b34fb"
_T2 = "88121427-11e2-52a2-4615-ff00dec16801"
_UP = "f1f1010101037e"
_STOP = "f1f14e004e7e"
_TOGGLE = "f1f10f000f7e"
_START = [
    (200, "f1f1000101027e"),
    (300, "f1f1000101027e"),
    (400, "f1f1000140417e"),
    (500, "f1f1000140417e"),
    (600, "f1f1000108097e"),
    (700, "f1f1000108097e"),
]


def test_profile_and_exchange_reject_wrong_channel_order_or_key() -> None:
    scenario, layout = wire_inputs.case(_PREFIX + "standard_2:g1")
    route = Route("jiecang_app", None, "unrelated", layout, scenario.entry_data)
    assert build_dream(route) is None
    for change in (
        {"jiecang_app_transport": "g3"},
        {"jiecang_app_profile": "dreamotion"},
        {"jiecang_app_layout": "standard_4_bilateral"},
    ):
        assert build(replace(route, entry_data={**route.entry_data, **change})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, ComfortMotion)
    bed = recipe.bed
    layout["properties"][_TX] = ["read"]
    assert build(route) is None
    notify = Mock()

    def write(frame: str, uuid: str = _TX) -> None:
        bed.respond("write", uuid, bytes.fromhex(frame), 800, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_UP)
    bed.respond("subscribe", _RX, b"", 100, notify)
    with pytest.raises(ValueError, match="startup"):
        write(_START[2][1])
    for ms, frame in _START:
        bed.respond("write", _TX, bytes.fromhex(frame), ms, notify)
    assert notify.call_args.args == (_RX, bytes.fromhex("000006000200030040"))
    with pytest.raises(ValueError, match="characteristic"):
        write(_UP, _RX)
    with pytest.raises(ValueError, match="raw"):
        write("01fc0703426564", _NAME)
    for bad in ("f1f1010101027e", "f1f1010201047e", "f1f11901011b7e", "f1f1120208011d7e"):
        with pytest.raises(ValueError):
            write(bad)
    write(_UP)
    with pytest.raises(ValueError, match="release"):
        write("f1f1020101047e")
    with pytest.raises(ValueError, match="release"):
        write("f1f14e020000507e")
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 900, notify)
    write(_STOP)
    bed.respond("before", "-", b"", 950, notify)
    detail = "head is unavailable for standard_2"
    assert bed.intended("head_up", "ValueError", detail, declared=False)
    assert not bed.intended("back_up", "ValueError", detail, declared=False)
    assert not bed.intended("head_up", "ValueError", detail, declared=True)
    assert not bed.intended("head_up", "ValueError", "different", declared=False)
    assert not bed.intended(
        "rename_device", "ValueError", "This bed cannot be renamed", declared=False
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("suffix", "layout"),
    [
        ("standard_2:g1", 2),
        ("standard_2:g2", 2),
        ("standard_3_neck:g1", 4),
        ("standard_4_legacy:g1", 6),
    ],
)
def test_layout_queries_controls_and_finite_cleanup(instant: int, suffix: str, layout: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][_PREFIX + suffix]
    wire_store.require_full(case)
    info = case["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert info["no_lease"] and not info.get("interrupted_writes")
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    shared = suffix.endswith("g2")
    tx, rx = (_T2, _T2) if shared else (_TX, _RX)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    for op in trace.operations:
        start = rows[op.command]["at_ms"]
        if op.kind == "notify":
            subscriptions.append((op.command, op.at_ms - start, op.characteristic))
            continue
        assert op.kind is True
        if op.command == "rename_device":
            assert not shared and op.characteristic == _NAME
        else:
            assert op.characteristic == tx
            assert op.payload.hex() in FROZEN_FRAMES[_FAMILY]
        writes[op.command].append((op.at_ms - start, op.payload.hex()))
    expected_subs = [("connect", 100, rx)]
    assert writes["connect"] == _START
    assert writes["wake:massage"] == [
        (0, "f1f1120208021e7e"),
        (107, _STOP),
        (200, "f1f114020804227e"),
        (307, _STOP),
        (500, "f1f1070101097e"),
    ]
    assert writes["wake_routine"] == [(500, "f1f10801010a7e")]
    assert writes["preset_flat"] == [(0, "f1f10801010a7e"), (107, _STOP)]
    assert writes["memory_program_2"] == [(0, "f1f10c01010e7e")]
    assert writes["memory_recall_2"] == [(0, "f1f10d01010f7e"), (107, _STOP)]
    assert writes["massage_mode_step"] == [(0, "f1f116010a217e")]
    assert writes["massage_off"] == [(0, "f1f11101081a7e")]
    assert writes["massage_head_3"] == [(0, "f1f112020804207e")]
    assert writes["lights_toggle"] == [(0, _TOGGLE)]
    assert writes["stop:back_open"] == [
        (0, _UP),
        (107, _UP),
        (214, _UP),
        (300, _STOP),
        (307, _STOP),
    ]
    for name, end, count, release in (
        ("lease:expire", 260, 3, [(360, _STOP)]),
        ("lease:stop", 160, 2, [(160, _STOP), (167, _STOP)]),
    ):
        assert rows[name]["call"]["mode"] == "finite_probe"
        assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (end, count)
        assert writes[name] == [(i * 107, _UP) for i in range(count)] + release

    rejected = set()
    axes = {"back": (_UP, "f1f1020101047e"), "legs": ("f1f1030101057e", "f1f1040101067e")}
    if layout == 2:
        axes["both"] = ("f1f1050101077e", "f1f1060101087e")
        rejected.update(("head_up", "head_down"))
    else:
        axes["head"] = ("f1f11901011b7e", "f1f11a01011c7e")
    if layout == 6:
        axes["lumbar"] = ("f1f11b01011d7e", "f1f11c01011e7e")
    else:
        rejected.update(("lumbar_up", "lumbar_down"))
    for axis, (up, down) in axes.items():
        for action, key in (("open", up), ("close", down)):
            assert writes[f"cover:{axis}_{action}"] == [(107 * i, key) for i in range(10)] + [
                (1070, _STOP)
            ]

    if shared:
        rejected.update(("rename_device", "fault:link_loss"))
        expected_subs.append(("reconnect:fault:link_loss", 100, rx))
        assert not writes["rename_device"]
        assert writes["fault:link_loss"] == [(0, _UP), (107, _UP)]
        fault = rows["fault:link_loss"]
        assert (fault["error"], fault["elapsed_ms"]) == ("ConnectionError", 314)
        assert [
            fault["at_ms"] + 160,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        reconnect = "reconnect:fault:link_loss"
        assert rows[reconnect]["call"]["first_handle"] == 257
        assert writes[reconnect] == _START
    else:
        assert writes["rename_device"] == [(0, "426564")]
    assert subscriptions == expected_subs

    # A trigger references a one-based operation. The publication references the callback.
    reports = defaultdict(list)
    for index, (at, trigger, kind, uuid, frame, sub) in enumerate(trace.device, 1):
        if kind == "disconnect":
            continue
        request = trace.operations[trigger - 1]
        assert (at, kind, uuid) == (request.at_ms + 7, "notify", rx)
        assert sub == int(
            shared and request.command in ("reconnect:fault:link_loss", "wake:massage")
        )
        state = {
            k: v
            for ms, n, channel, k, v in trace.published
            if (ms, n, channel) == (at, index, "state")
        }
        reports[request.command].append((request.payload.hex(), frame, state))
    hardware = ("f1f1000140417e", f"f2f20f01{layout:02x}007e")
    startup = [(request, frame) for request, frame, _ in reports["connect"]]
    if layout == 4:
        assert startup == [hardware] * 2 and set(reports) == {"connect"}
        rejected.update(("lights_on", "lights_off"))
        assert not writes["lights_on"] and not writes["lights_off"]
    else:
        assert startup == (
            [("f1f1000101027e", "000005000200030040")] * 2
            + [hardware] * 2
            + [("f1f1000108097e", "000006000200030040")] * 2
        )
        assert reports["connect"][-1][2] == {
            "comfort_motion_layout": layout,
            "under_bed_lights_on": True,
            "comfort_motion_head_wire": 2,
            "comfort_motion_foot_wire": 3,
            "massage_head_intensity": 1,
            "massage_foot_intensity": 2,
        }
        for name, on in (("lights_toggle", False), ("lights_on", True), ("lights_off", False)):
            assert writes[name] == [(0, _TOGGLE)]
            assert reports[name][0][2]["under_bed_lights_on"] is on
        assert reports["massage_head_3"][0][1] == "000006000400000000"
        assert reports["massage_head_3"][0][2]["massage_head_intensity"] == 3
        if shared:
            assert reports["reconnect:fault:link_loss"][-1][1] == "000006000400040000"
    assert {name for name, row in rows.items() if row.get("intended")} == rejected


async def test_replay_detects_a_different_valid_zone_report() -> None:
    data = wire_store.load(family=_FAMILY)
    sid = _PREFIX + "standard_2:g1"
    assert await wire_snapshot.replay(data, [sid], require_full=True) == {}
    event = next(
        e for e in data["scenarios"][sid]["info"]["device"] if e[4] == "000006000400000000"
    )
    event[4] = "000006000200000000"
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert "published at" in failures[sid]
