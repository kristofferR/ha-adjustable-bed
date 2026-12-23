"""AHF Remote 1.0.4, repaired key, status and lock vectors V001–V017."""

import json
from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Notify, Route
from scripts.wire_beds.timotion_ahf import Ahf, build

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_KEYS = {
    "control_1_up": "ddddff0101000000000000",
    "control_1_down": "ddddff0202000000000000",
    "control_2_up": "ddddff0404000000000000",
    "control_2_down": "ddddff0808000000000000",
    "control_3_up": "ddddff1010000000000000",
    "control_3_down": "ddddff2020000000000000",
    "control_4_up": "ddddff0000010100000000",
    "control_4_down": "ddddff0000020200000000",
    "control_5_up": "ddddff0000040400000000",
    "control_5_down": "ddddff0000080800000000",
    "night": "ddddff0000101000000000",
    "light": "ddddff0000202000000000",
    "chair": "ddddff0000404000000000",
}
_STOP = "ddddff0000000000000000"
_CLEAR = "9d0000000000000000000000000000"
_LOCKED = "9dff410380ff010203040506070867"


def test_role_properties_and_key_release() -> None:
    layout = {"services": {_SERVICE: [_TX, _RX]}}
    route = Route("timotion_ahf", None, "any", layout, {})
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, layout={"services": {"elsewhere": [_TX, _RX]}})) is None
    for props in (
        {"*": []},
        {_TX: []},
        {_RX: ["notify"]},
        {_RX: [], "*": ["read", "notify", "write"]},
    ):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Ahf)
    bed, notify = recipe.bed, Mock()

    def write(hex_frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(hex_frame), 0, notify)

    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="unavailable"):
        write(_KEYS["control_1_up"])
    assert bed.respond("read", _RX, b"", 0, notify).hex() == _CLEAR
    for invalid in ("ddddff0102000000000000", "ddddff0101010100000000", "ddddff0303000000000000"):
        # V015 is the app's dirty shared buffer. HA starts each action from neutral.
        with pytest.raises(ValueError, match="AHF"):
            write(invalid)
    write(_KEYS["control_1_up"])
    with pytest.raises(ValueError, match="before release"):
        write(_KEYS["control_2_up"])
    for _ in range(2):
        write(_STOP)
    with pytest.raises(ValueError, match="three neutral"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="before release"):
        write(_KEYS["control_1_up"])
    write(_STOP)
    bed.respond("before", "-", b"", 0, notify)
    notify.assert_not_called()
    detail = "Chair is locked on the bed. Unlock it, then try again"
    assert bed.intended("locked:chair", "ValueError", detail, declared=True) is None
    write(_KEYS["control_1_up"])
    bed.respond("disconnect", "-", b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    assert bed.respond("read", _RX, b"", 0, notify).hex() == _LOCKED
    with pytest.raises(ValueError, match="unavailable"):
        write(_KEYS["chair"])
    assert bed.intended("locked:chair", "ValueError", detail, declared=True)
    assert not bed.intended("locked:control_1_up", "ValueError", detail, declared=True)
    assert not bed.intended("locked:chair", "ValueError", detail, declared=False)
    assert not bed.intended("locked:chair", "ConnectionError", detail, declared=True)


def _run(frame: str, count: int, at: int = 0) -> list[tuple[int, str]]:
    # HA waits 100 ms between completed 7 ms writes.
    return [(at + i * 107, frame) for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid", ["timotion_ahf", "timotion_ahf:props_write", "timotion_ahf:props_wwr"]
)
def test_status_held_keys_and_new_session(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="timotion_ahf")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    change = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], change.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not change.get("interrupted_writes", info.get("interrupted_writes"))
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.characteristic == _RX:
            assert op.command in ("connect", "reconnect:fault:link_loss")
            continue
        assert op.characteristic == _TX and op.kind is (sid != "timotion_ahf:props_wwr")
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    early = sid == "timotion_ahf"
    for name, frame in _KEYS.items():
        if name == "light" and early:
            tap = [(0, frame)] + _run(_STOP, 3, 107)
            hold = [(100, frame)] + _run(_STOP, 3, 207)
        else:
            tap = _run(frame, 10) + _run(_STOP, 3, 970)
            hold = _run(frame, 9, 100) + _run(_STOP, 3, 1000)
        assert writes[f"button:timotion_ahf_{name}"] == tap
        assert writes[f"hold_{name}"] == hold
    for end, duration, count, release in (("expire", 2000, 18, 2026), ("stop", 1375, 12, 1375)):
        row = rows[f"lease:{end}"]
        assert (row["ended_ms"], row["before_release"]) == (duration, count)
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        # STOP invokes both HA cleanup and an explicit triple-neutral command.
        tail = _run(_STOP, 3, release) + (_run(_STOP, 3, 1596) if end == "stop" else [])
        assert writes[f"lease:{end}"] == _run(_KEYS["control_1_up"], count, 100) + tail

    fault = rows["fault:link_loss"]
    assert writes["fault:link_loss"] == [(100, _KEYS["control_1_up"])]
    assert fault["elapsed_ms"] == 207 and fault["error"] == "BedNotConnectedError"
    assert trace.device[-3] == [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]
    assert {name for name, row in rows.items() if row.get("intended")} == {
        "fault:link_loss",
        "locked:control_1_up",
        "locked:chair",
    }
    for key in ("control_1_up", "chair"):
        row = rows[f"locked:{key}"]
        assert row["error"] == "ValueError" and row["writes"] == []
    assert writes["after_reconnect:control_2_up"] == writes["button:timotion_ahf_control_2_up"]
    assert writes["after_reconnect:light"] == [(0, _KEYS["light"])] + _run(_STOP, 3, 107)

    lamp_reports = []
    for index, (time, trigger, kind, uuid, payload, *args) in enumerate(trace.device, 1):
        if kind == "disconnect":
            continue
        op = trace.operations[trigger - 1]
        assert uuid == _RX
        if kind == "value":
            assert payload == (_CLEAR if index == 1 else _LOCKED)
            assert op.kind == "read" and trace.operations[trigger - 2].kind == "notify"
            assert op.at_ms == time
        else:
            assert kind == "notify" and args == [int(index == len(trace.device))]
            assert op.payload.hex() == _KEYS["light"]
            lamp_reports.append(op.command)
            assert time == op.at_ms + 7
        status = bytes.fromhex(payload)
        assert status[-1] == sum(status[2:-1]) & 0x7F
        assert [time, index, "state", "timotion_ahf_status", "ready"] in trace.published
        assert [time, index, "state", "timotion_ahf_lock_mask", status[2]] in trace.published
        assert [
            time,
            index,
            "state",
            "timotion_ahf_lamp_display_code",
            status[3],
        ] in trace.published
    assert lamp_reports == (
        ["lights_toggle", "hold_light", "button:timotion_ahf_light"] if early else []
    ) + ["after_reconnect:light"]
    codes = [bytes.fromhex(d[4])[3] for d in trace.device if d[2] != "disconnect"]
    assert codes == ([0, 1, 0, 1, 3, 0] if early else [0, 3, 0])


async def test_lamp_report_at_final_neutral_cannot_cancel_the_next_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid = "timotion_ahf:props_write"
    write = Ahf._write

    def late_lamp(bed: Ahf, data: bytes, notify: Notify) -> None:
        last_neutral = bed.held == (0, 0x20) and bed.neutrals == 2 and not bed.lamp_during_press
        write(bed, data, notify)
        if last_neutral:
            bed._lamp_changed(notify)

    with monkeypatch.context() as capture:
        capture.setattr(Ahf, "_write", late_lamp)
        raw = await wire_snapshot.capture_all([sid], family="timotion_ahf")
    saved = json.loads(wire_store.render(raw, isolated=True))
    # The unsupported probes between these actions are absent from file replay.
    case = saved["scenarios"][sid]
    rows = case["commands"]
    assert "lights_on" not in rows
    assert rows["cover:back_open"]["as"] == "back_up"
    trace = wire_contract.timeline(case, saved["chars"], 0)
    at, trigger, kind, uuid, *_ = trace.device[1]
    assert (at, kind, uuid) == (rows["cover:back_open"]["at_ms"], "notify", _RX)
    assert trace.operations[trigger - 1].payload.hex() == _STOP
    assert trace.operations[trigger].command == "cover:back_open"
    assert await wire_snapshot.replay(saved, [sid], require_full=True) == {}


async def test_replay_rejects_previous_sessions_lock_mask() -> None:
    snapshot = wire_store.load(family="timotion_ahf")
    sid = "timotion_ahf:props_wwr"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    events = snapshot["scenarios"][sid]["info"]["device"]
    assert events[-2][4] == _LOCKED and events[-1][4] != _LOCKED
    # Valid checksum and the same lamp transition, but an obsolete lock mask.
    events[-1][4] = events[0][4]
    failure = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published at" in failure[sid]
