"""Legacy OKIN keys and the capture-backed Custom OKIN session."""

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_64bit import build
from tests.okin_nframe_vectors import FROZEN_FRAMES

_NORDIC = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_CUSTOM = (
    "62741523-52f9-8864-b1ab-3b3a8d65950b",
    "62741525-52f9-8864-b1ab-3b3a8d65950b",
    "62741625-52f9-8864-b1ab-3b3a8d65950b",
)
_UP = "08020000000100000000"
_DOWN = "08020000000200000000"
_STOP = "08020000000000000000"
_QUERY = "0802e18001"


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", ("okin_64bit", "okin_64bit:nordic", "okin_64bit:custom"))
def test_legacy_keys_finite_pulses_and_session(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="okin_64bit")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    custom = sid == "okin_64bit:custom"
    service, tx, rx = _CUSTOM if custom else _NORDIC
    gatt = info["setup"]["gatt"]
    assert gatt["services"] == [[service, [tx, rx]]]
    assert gatt["properties"][tx] == ["write" if custom else "write-without-response"]
    assert gatt["properties"][rx] == ["notify"]
    assert not published and not info.get("interrupted_writes")
    assert info["no_lease"] and not info["time_controls"]
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in ops:
        if op.kind == "notify":
            assert custom and op.characteristic == rx
        else:
            assert op.kind is custom and op.characteristic == tx
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    keys = {op.payload.hex() for op in ops if len(op.payload) == 10}
    assert keys == FROZEN_FRAMES["okin_64bit_custom" if custom else "okin_64bit_nordic"]
    for name, frame in (
        ("head_up", _UP),
        ("head_down", _DOWN),
        ("legs_up", "08020000000400000000"),
        ("legs_down", "08020000000800000000"),
        ("lumbar_up", "08020000001000000000"),
        ("lumbar_down", "08020000002000000000"),
    ):
        assert writes[name] == [*((ms, frame) for ms in range(0, 970, 107)), (970, _STOP)]
    for slot, recall in enumerate(("08020001000000000000", "08020004000000000000"), 1):
        assert writes[f"memory_recall_{slot}"] == [(0, recall)]
        save = rows[f"memory_program_{slot}"]
        assert save["error"] == "ServiceValidationError" and save["intended"] and not save["writes"]
    assert writes["lights_on"] == [(0, "08020000000000000040")]
    assert writes["lights_off"] == [(0, "08020000000000000080")]
    assert writes["massage_mode_step"] == [(0, "08021000000000000000")]
    for end, elapsed, stops in (("expire", 450, [450]), ("stop", 250, [250, 257])):
        key = f"lease:{end}"
        assert rows[key]["call"]["mode"] == "finite_probe"
        assert rows[key]["ended_ms"] == elapsed
        moves = [(ms, _UP) for ms in range(0, elapsed, 107)]
        assert rows[key]["before_release"] == len(moves)
        assert writes[key] == [*moves, *((ms, _STOP) for ms in stops)]

    if not custom:
        assert not device and not writes["connect"]
        return
    # Resident iPhone capture uses UTC even when HA has crossed local midnight.
    for key, clock in (
        ("connect", ("e780017e0002030405", "e780017e060f142238")[instant]),
        ("reconnect:fault:link_loss", ("e780017e000203041c", "e780017e060f142313")[instant]),
    ):
        assert writes[key] == [(0, ""), (0, clock), (127, clock), (254, _QUERY), (381, _QUERY)]
    fault = rows["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["intended"]
    assert fault["elapsed_ms"] == 214
    assert writes["fault:link_loss"] == [(0, _UP), (107, _UP)]
    assert device == [
        [fault["at_ms"] + 165, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, tx], [259, rx]]
    assert writes["after_reconnect:back_down"] == [
        *((ms, _DOWN) for ms in range(0, 970, 107)),
        (970, _STOP),
    ]


def test_custom_does_not_fall_back_to_nordic_or_a_wildcard_writer() -> None:
    _, layout = wire_inputs.case("okin_64bit")
    route = Route("okin_64bit", "custom", "okin_64bit", layout, {})
    assert build(route) is None
    service, tx, rx = _CUSTOM
    layout["services"][service] = [tx, rx]
    layout["properties"]["*"] = ["notify", "write"]
    assert build(route)
    layout["properties"][tx] = []
    assert build(route) is None


def test_custom_requires_a_fresh_session_and_release() -> None:
    _, layout = wire_inputs.case("okin_64bit:custom")
    recipe = build(Route("okin_64bit", "custom", "renamed", layout, {}))
    assert recipe
    bed, notify = recipe.bed, Mock()
    _, tx, rx = _CUSTOM

    def write(frame: str) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), 0, notify)

    clock = "e780017e0a0f153235"  # Resident capture, 2026-11-15 21:50:53 UTC
    bed.respond("subscribe", rx, b"", 0, notify)
    write(clock)
    with pytest.raises(ValueError, match="out of order"):
        write(_QUERY)
    write(clock)
    write(_QUERY)
    write(_QUERY)
    with pytest.raises(ValueError, match="Unknown"):
        write("5a0103103000a5")  # Adjustable bed P2 is a different transport profile.
    write(_UP)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="before STOP"):
        write("08020002000000000000")
    write(_STOP)
    bed.respond("disconnect", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="subscription"):
        write(_UP)
    notify.assert_not_called()
    assert (
        bed.intended("memory_program_1", "ServiceValidationError", "unexpected", declared=False)
        is None
    )


async def test_replay_detects_replaced_finite_release() -> None:
    data = wire_store.load(family="okin_64bit")
    writes = data["scenarios"]["okin_64bit"]["commands"]["lease:expire"]["writes"]
    assert writes[-1][3] == _STOP
    writes[-1][3] = _DOWN
    failures = await wire_snapshot.replay(data, ["okin_64bit"], require_full=True)
    assert "command lease:expire write" in failures["okin_64bit"]
