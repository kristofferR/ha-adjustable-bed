"""A103, A156 (corrected E5) and A158 gateway controls on simulated receivers."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_gateway_apps import build

_FAMILY = "okin_gateway_apps"
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_FAULT = "fault:link_loss"
_AGAIN = "reconnect:fault:link_loss"
_CASES = {
    "bicoflex": ("layout1", (), 4),
    "bicoflex:p2": ("layout2", ("head", "feet"), 4),
    "bicoflex:62211": ("62211", (), 4),
    "rummel_remote": ("typ2", ("head", "feet"), 2),
    "rummel_remote:typ3": ("typ3", ("head",), 3),
    "rummel_remote:typ4": ("typ4", (), 3),
    "swissflex": ("81", ("head", "feet"), 4),
    "swissflex:82": ("82", ("feet",), 4),
    "swissflex:83": ("83", ("head",), 4),
    "swissflex:84": ("84", (), 4),
}
_MOTORS = {
    "back": ("e5fe160000000105", "e5fe160000000204", "040200000001", "040200000002"),
    "legs": ("e5fe160000000402", "e5fe1600000008fe", "040200000004", "040200000008"),
    "head": ("e5fe1600000010f6", "e5fe1600000020e6", "040200000010", "040200000020"),
    "feet": ("e5fe1600000040c6", "e5fe160000008086", "040200000040", "040200000080"),
    "combined": ("e5fe1600000055b1", "e5fe16000000aa5c", "040200000055", "0402000000aa"),
}
_IDLE = "e5fe160000000006"
_ARM = "e5fe160001000005"
_LOCK = "e5fe1608000000fe"
_SYNC = "e5fe160000010005"


def _hold(frame: str, idle: str, end: int) -> list[tuple[int, str]]:
    return [
        *((at, frame) for at in range(0, end, 90)),
        (end, idle),
        *((end + 7 + 90 * i, idle) for i in range(11)),
    ]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", _CASES)
def test_gateway_controls_and_releases(sid: str, instant: int) -> None:
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][sid]
    info = case["info"]
    wire_store.require_full(case)
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    variant, hidden, slots = _CASES[sid]
    bico, swiss = sid.startswith("bicoflex"), sid.startswith("swissflex")
    p2 = variant in ("layout2", "62211")
    loss = variant in ("62211", "typ4", "84")
    assert info["setup"]["protocol_variant"] == variant
    assert not info["time_controls"] and not delta.get(
        "interrupted_writes", info.get("interrupted_writes")
    )
    idle = "040200000000" if p2 else _IDLE
    writes = defaultdict(list)
    setup = defaultdict(list)
    for op in trace.operations:
        delay = op.at_ms - rows[op.command]["at_ms"]
        if op.characteristic == _TX:
            assert op.kind is (not p2)
            writes[op.command].append((delay, op.payload.hex()))
        else:
            setup[op.command].append((delay, op.characteristic, op.kind, op.payload.hex()))

    reads = [(0, key, "read", "") for key in (_MAKER, _MAKER, _MODEL)]
    led = (0, _RX, "notify", "")
    expected = [led, *reads] if bico else [*reads, led]
    if p2:
        expected = [
            (0, _RANGE, "notify", ""),
            (0, _QUERY, True, "0102"),
            (7, _RX, "notify", ""),
            (7, _MODEL, "read", ""),
            (7, _MODEL, "read", ""),
        ]
        assert setup.pop("rename_device") == [(0, _QUERY, True, "0304426564")]
    assert setup == ({"connect": expected, _AGAIN: expected} if loss else {"connect": expected})
    for name in setup:
        assert writes[name] == (
            [(1710 + i * 90, _LOCK if i < 10 else _IDLE) for i in range(15)] if swiss else []
        )

    errors = {"preset_flat"}
    if not p2:
        errors.add("rename_device")
    for axis, frames in _MOTORS.items():
        up, down = frames[2:] if p2 else frames[:2]
        if axis == "combined" and variant in ("81", "82"):
            up, down = "e5fe1600000015f1", "e5fe160000002adc"
        for direction, action, frame in (("up", "open", up), ("down", "close", down)):
            key = f"{axis}_{direction}"
            cover = f"cover:{axis}_{action}"
            if axis in hidden:
                errors.add(key)
                assert cover not in rows and f"hold_{key}" not in rows
                continue
            assert writes[cover] == _hold(frame, idle, 360)
            if axis != "combined":
                assert writes[key] == writes[cover]
            assert writes[f"hold_{key}"] == _hold(frame, idle, 1000)
            assert writes[f"stop:{axis}_{action}"] == [*_hold(frame, idle, 300), (1214, idle)]
    assert writes["stop_all"] == [(0, idle)]

    memories = (
        ("040200001000", "040200002000", "040200004000", "040200008000")
        if p2
        else ("e5fe1600001000f6", "e5fe1600002000e6", "e5fe1600004000c6", "e5fe160000800086")
    )
    for slot, frame in enumerate(memories[:slots], 1):
        for prefix in ("memory_recall", "recall_memory", "hold_memory"):
            assert writes[f"{prefix}_{slot}"] == _hold(frame, idle, 1000)
        if bico:
            errors.add(f"memory_program_{slot}")
        else:
            save = [(i * 90, _ARM if i < 9 else frame) for i in range(14)]
            assert (
                writes[f"memory_program_{slot}"] == writes[f"button:program_memory_{slot}"] == save
            )
    assert f"memory_recall_{slots + 1}" not in rows
    if bico:
        errors.add("lights_toggle")
        assert writes["button:memory_save_key"] == _hold("040200010000" if p2 else _ARM, idle, 90)
        assert writes["button:pocket_light"] == _hold(
            "040200020000" if p2 else "e5fe160002000004", idle, 90
        )
    else:
        assert writes["lights_toggle"] == _hold("e5fe160002000004", idle, 90)
        assert writes["button:toggle_sync"] == _hold(_SYNC, idle, 90)
        assert writes["button:toggle_outlet"] == _hold("e5fe160000020004", idle, 90)
        assert writes["button:toggle_child_lock"] == _hold(_LOCK, idle, 90)
        if swiss:
            errors.add("probe:save_with_lock")
            assert writes["hold_sync_shortcut"] == [(90 * i, _SYNC) for i in range(12)]
            assert writes["button:sync_shortcut"] == [(0, _SYNC)]
        else:
            assert writes["probe:save_with_lock"] == writes["memory_program_1"]

    for key, end, count in (("lease:expire", 2000, 23), ("lease:stop", 1375, 16)):
        row = rows[key]
        assert row["call"]["mode"] == "stream"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        assert writes[key] == _hold("040200000001" if p2 else "e5fe160000000105", idle, end)
    for key in errors:
        assert rows[key]["error"] == "ServiceValidationError" and not rows[key]["writes"]
    if loss:
        errors.add(_FAULT)
        fault = rows[_FAULT]
        assert fault["call"]["args"] == ["back_down", 1000]
        assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 180
        assert writes[_FAULT] == [
            (t, "040200000002" if p2 else "e5fe160000000204") for t in (0, 90)
        ]
        assert [
            fault["at_ms"] + 150,
            f"before:{_FAULT}",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        assert rows[_AGAIN]["at_ms"] == fault["at_ms"] + 180
        handles = dict(rows[_AGAIN]["handles"])
        assert handles[260 if p2 else 261] == _TX
        assert handles[261 if p2 else 263] == _RX
        assert writes["after_reconnect:memory"] == _hold(memories[0], idle, 1000)
    assert {k for k, v in rows.items() if v.get("intended")} == errors
    _check_feedback(trace, bico=bico, swiss=swiss, p2=p2)


def _check_feedback(trace: wire_contract.Timeline, *, bico: bool, swiss: bool, p2: bool) -> None:
    indicators = {
        n: value
        for _, n, kind, key, value in trace.published
        if kind == "diagnostic" and key == "app_indicators"
    }
    states = [row for row in trace.published if row[2] != "diagnostic"]
    # Each swissflex report sets the binary sensor of the indicator it names.
    assert {key for _, _, _, key, _ in states} == (
        {f"okin_gateway_{role}" for role in ("light", "sync", "plug", "child_lock")} if swiss else set()
    )
    for _, n, kind, key, value in states:
        assert kind == "state"
        assert value is (indicators[n][key.removeprefix("okin_gateway_")] == "red")
    status = {key: value for _, _, _, key, value in trace.published}
    assert status["device_information"] == (
        {"model": "Example"} if p2 else {"manufacturer": "Demo", "model": "Example"}
    )
    notifications = {}
    for n, (at, source, kind, uuid, value, *index) in enumerate(trace.device, 1):
        if kind != "notify":
            continue
        op = trace.operations[source - 1]
        if uuid == _RANGE:
            assert (op.characteristic, op.payload, at, value) == (
                _QUERY,
                b"\x01\x02",
                op.at_ms + 7,
                "0103d8",
            )
            assert p2 and status["receiver_range_raw"] == -40
            continue
        assert uuid == _RX
        if op.kind == "notify":
            assert op.characteristic == _RX
            if bico:
                assert value == ("050b7000500080" if p2 else "e6fe0b7000500088")
            elif op.command == _AGAIN:
                assert index == [1] and value[4:6] == "06"
            else:
                assert index == [0] and value[4:6] == "07"
            continue
        assert op.characteristic == _TX and at == op.at_ms + 7
        if op.command == "after_reconnect:memory":
            assert index == [3]
        assert op.command not in notifications
        notifications[op.command] = (value, indicators[n])
    if bico:
        assert status["wire_mode"] == ("P2" if p2 else "P1")
        assert status["feedback_status"] == (128 if p2 else 136)
        header = "02" if p2 else "e3fe"
        assert notifications["memory_recall_1"] == (
            "02091000" if p2 else "e3fe071000",
            {"memory_1": False, "memory_2": False, "memory_3": True, "memory_4": False},
        )
        assert notifications["recall_memory_1"][0] == header + "061000"
        assert notifications["recall_memory_1"][1]["memory_1"] is True
        assert notifications["recall_memory_2"][0] == ("02092000" if p2 else "e3fe072000")
        assert notifications["memory_recall_4"][0] == header + "068000"
        return
    for command, role, signature in (
        ("lights_toggle", "light", "0600020000"),
        ("button:toggle_outlet", "plug", "0600000200"),
        ("button:toggle_child_lock", "child_lock" if swiss else "lock", "0604000000"),
        ("button:toggle_sync", "sync", "0710000000" if swiss else "0610000000"),
    ):
        value, icons = notifications[command]
        assert value[4:14] == signature
        assert icons[role] == ("red" if signature.startswith("06") else "normal")
    if swiss:
        assert notifications["connect"][0] == "e3fe070400000013"


def _route(sid: str) -> Route:
    case, layout = wire_inputs.case(sid)
    return Route(case.bed_type, case.protocol_variant, "any", layout, case.entry_data)


def test_exact_gateway_roles_and_negative_probes() -> None:
    route = _route("bicoflex:p2")
    recipe = build(route)
    assert recipe
    detail = "Choose a movement or memory control available on this layout."
    assert recipe.bed.intended("head_up", "ServiceValidationError", detail, declared=False)
    assert not recipe.bed.intended("back_up", "ServiceValidationError", detail, declared=False)
    assert not recipe.bed.intended("head_up", "ServiceValidationError", detail, declared=True)
    assert not recipe.bed.intended(
        "head_up", "ServiceValidationError", detail + "!", declared=False
    )
    assert build(replace(route, variant="typ2")) is None
    props = route.layout["properties"]
    props["*"] = ["write"]
    props[_TX] = []
    assert build(route) is None
    del props[_TX]
    assert build(route)
    props[_TX] = ["write", "write-without-response"]
    assert build(route) is None
    props[_TX] = ["write"]
    route.layout["descriptors"][_RANGE].clear()
    assert build(route) is None
    route = _route("rummel_remote")
    detail = "Contract Test Bed cannot change its Bluetooth name."
    route.layout["services"][_SERVICE] = [_NAME]
    for modes in ([], ["write"], ["write-without-response"]):
        route.layout["properties"][_NAME] = modes
        recipe = build(route)
        assert recipe
        assert bool(
            recipe.bed.intended("rename_device", "ServiceValidationError", detail, declared=True)
        ) == (not modes)


def test_rummel_requires_the_whole_release_and_one_save_slot() -> None:
    recipe = build(_route("rummel_remote"))
    assert recipe
    bed, notify = recipe.bed, Mock()

    def send(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    for uuid in (_MAKER, _MAKER, _MODEL):
        bed.respond("read", uuid, b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    for wrong in (
        "e3fe160000000107",
        "e5fe160000000104",
        "040200000001",
        "e5fe1600000010f6",
        "e5fe1600004000c6",
    ):
        with pytest.raises(ValueError):
            send(wrong)
    send("e5fe160000000105")
    for _ in range(11):
        send(_IDLE)
    with pytest.raises(ValueError, match="before neutral"):
        send(_ARM)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 0, notify)
    send(_IDLE)
    for _ in range(8):
        send(_ARM)
    with pytest.raises(ValueError, match="nine arm"):
        send("e5fe1600001000f6")
    send(_ARM)
    send("e5fe1600001000f6")
    with pytest.raises(ValueError, match="selected slot"):
        send("e5fe1600002000e6")


async def test_p1_range_query_is_independent_of_selector() -> None:
    case, layout = wire_inputs.case("bicoflex:p2")
    layout["services"][_SERVICE].remove(_MARKER)
    capture = await wire_snapshot.capture_scenario(case, layout, family=_FAMILY)
    assert capture["commands"]["connect"]["writes"][1] == [0, _QUERY, True, "0102", 1, 0]
    assert capture["commands"]["back_up"]["writes"][0] == [0, _TX, False, "e5fe160000000105", 4, 90]
    assert capture["device"][0] == [7, 2, "notify", _RANGE, "0103d8", 0]


@pytest.mark.parametrize("sid", ("bicoflex", "rummel_remote", "swissflex"))
async def test_gateway_requires_receiver_confirmation(sid: str) -> None:
    case, layout = wire_inputs.case(sid)
    capture = await wire_snapshot.capture_scenario(
        replace(case, entry_data={}), layout, family=_FAMILY
    )
    assert capture["build_error"] == (
        "BedNotConnectedError: Home Assistant could not verify the receiver's address "
        "and Bluetooth control channels."
    )
    assert not capture["commands"] and not capture["device"]


@pytest.mark.parametrize(
    ("sid", "old", "new"),
    [
        ("bicoflex:p2", "02091000", "02062000"),
        ("rummel_remote", "00000700020000", "00000600020000"),
        ("swissflex", "e3fe070400000013", "e3fe060400000014"),
    ],
)
async def test_stale_report_changes_replay(sid: str, old: str, new: str) -> None:
    data = wire_store.load(family=_FAMILY)
    assert not await wire_snapshot.replay(data, [sid], require_full=True)
    events = data["scenarios"][sid]["info"]["device"]
    earlier = next(event for event in events if event[4] == old)
    target = next(event for event in events if event[4] == new)
    assert earlier[0] < target[0]
    target[4] = earlier[4]
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("plan_end_ms:" if sid == "swissflex" else "published at ")


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", ("ruf_betten_motor", "ruf_betten_motor:p2"))
def test_ruf_betten_motor_moves_in_the_format_the_table_selects(sid: str, instant: int) -> None:
    """A315's seven frames per format, eleven idle writes and both setup sequences."""
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][sid]
    info = case["info"]
    wire_store.require_full(case)
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    p2 = sid.endswith("p2")
    idle = "040200000000" if p2 else _IDLE
    writes, setup = defaultdict(list), defaultdict(list)
    for op in trace.operations:
        if op.characteristic == _TX:
            assert op.kind is (not p2)
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        else:
            setup[op.command].append((op.characteristic, op.kind, op.payload.hex()))

    expected = (
        [
            (_RANGE, "notify", ""), (_QUERY, True, "0102"), (_RX, "notify", ""),
            (_MODEL, "read", ""), (_MODEL, "read", ""),
        ]
        if p2
        else [(_RX, "notify", ""), *[(_MAKER, "read", "")] * 2, (_MODEL, "read", "")]
    )
    name = (_QUERY, True, "0304426564") if p2 else (_NAME, True, "426564")
    assert setup == {
        "connect": expected, "rename_device": [name], **({_AGAIN: expected} if p2 else {})
    }
    assert "connect" not in writes  # No lock check and no keys before the first press.

    def held(frame: str, end: int) -> list[tuple[int, str]]:
        return _hold(frame, idle, end)[:-1]

    assert {key for key in rows if key.startswith("cover:") and key.endswith("_open")} == {
        "cover:back_open", "cover:legs_open", "cover:combined_open"
    }
    for axis in ("back", "legs", "combined"):
        frames = _MOTORS[axis][2:] if p2 else _MOTORS[axis][:2]
        for direction, action, frame in zip(("up", "down"), ("open", "close"), frames, strict=True):
            assert writes[f"cover:{axis}_{action}"] == held(frame, 360)
            assert writes[f"hold_{axis}_{direction}"] == held(frame, 1000)
    up, down = _MOTORS["back"][2:] if p2 else _MOTORS["back"][:2]
    assert writes["lease:expire"] == held(up, 2000)
    assert writes["lease:stop"] == held(up, 1375)
    assert not any("memory" in key and row["writes"] for key, row in rows.items())
    assert not any(key.startswith("button:") for key in rows)
    status = {}
    for _at, _source, kind, key, value in trace.published:
        assert kind == "diagnostic"
        status.setdefault(key, []).append(value)
    # The masked state at connect, then cleared once the first movement was released.
    assert status["receiver_state_raw"][:2] == [0x4000000, 0]
    assert set(status["wire_mode"]) == {"P2" if p2 else "P1"}
    assert set(status["feedback_status"]) == {0x7F}
    assert set(status.get("receiver_range_raw", [])) == ({-40} if p2 else set())
    if p2:
        assert rows[_FAULT]["error"] == "BedNotConnectedError"
        assert writes[_FAULT] == [(0, down), (90, down)]
        assert writes["after_reconnect:legs_up"] == held(_MOTORS["legs"][2], 360)


async def test_ruf_receiver_rejects_foreign_keys_and_a_twelfth_idle_write() -> None:
    recipe = build(_route("ruf_betten_motor"))
    assert recipe
    bed, notify = recipe.bed, Mock()

    def send(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    bed.respond("subscribe", _RX, b"", 0, notify)
    for uuid in (_MAKER, _MAKER, _MODEL):
        bed.respond("read", uuid, b"", 0, notify)
    for foreign in ("e5fe1600000010f6", "e5fe1600001000f6", "040200000001", _ARM):
        with pytest.raises(ValueError):
            send(foreign)
    send("e5fe160000000105")
    for _ in range(10):
        send(_IDLE)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 0, notify)
    send(_IDLE)
    bed.respond("before", "-", b"", 0, notify)
