"""Independent FSM Relax 1.9, Caresse 1.3, stawett Remote 1.3 and PM Control 1.4 examples and recorded exchanges."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.fsm_relax import build
from scripts.wire_beds.limoss import dd_frame, decode_dd
from tests.limoss_vectors import WIRE_FRAMES

_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_RECONNECT = "reconnect:fault:link_loss"
_CHAIR = "fsm_relax:chair"
_CARESSE_CHAIR = "caresse_limoss:chair"
_CARESSE_BED = "caresse_limoss:bed_accessories"
_CARESSE_KEYS = {
    "12": "back_up",
    "13": "back_down",
    "22": "legs_up",
    "23": "legs_down",
    "32": "extra_section_up",
    "33": "extra_section_down",
    "50": "combined_up",
    "51": "combined_down",
    "52": "extra_movement_up",
    "53": "extra_movement_down",
    "64": "both_massage_up",
    "65": "both_massage_down",
    "70": "under_bed_light",
}
# Selected eight-key tables in keyboard order (FSM E08/E09, Caresse E10).
_TABLES = {
    "fsm_relax": "12 13 22 23 50 51 52 53",
    "fsm_relax:massage_light": "12 13 64 22 23 65 50 51 70 52 53",
    _CHAIR: "22 23 12 13 50 51",
    "caresse_limoss": "12 13 22 23 50 51 52 53",
    _CARESSE_BED: "12 13 64 22 23 65 50 51 70 52 53",
    _CARESSE_CHAIR: "12 13 22 23 50 51 32 33",
}
type Writes = dict[str, list[tuple[int, str]]]


@pytest.mark.parametrize("profile", ["fsm_relax", "caresse_limoss", "stawett_remote", "pm_control"])
def test_report_vectors(profile: str) -> None:
    # FSM V043 is a cipher example only. It is never a live hardware query.
    for body, counter, frame in WIRE_FRAMES[profile]:
        raw, expected = bytes.fromhex(body), bytes.fromhex(frame)
        assert dd_frame(raw, counter) == expected
        assert decode_dd(expected) == (raw, counter & 255)


def test_receiver_requires_ordered_queries_and_separate_complete_releases() -> None:
    scenario, layout = wire_inputs.case("fsm_relax")
    route = Route("fsm_relax", None, "renamed", layout, scenario.entry_data)
    assert build(replace(route, layout={"services": {_FFE1: [_FFE1]}})) is None
    assert build(replace(route, bed_type="limoss_remote")) is None
    recipe = build(route)
    assert recipe
    bed = recipe.bed
    reports: list[str] = []

    def notify(uuid: str, packet: bytes) -> None:
        assert uuid == _FFE1
        reports.append(decode_dd(packet)[0].hex())

    def send(at: int, frame: str) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="GATT"):
        send(0, "ddb4b0bf6c3e4f750270")
    bed.respond("subscribe", _FFE1, b"", 0, notify)
    assert not reports
    with pytest.raises(ValueError, match="expected query 02"):
        send(0, "dd5f7afa96da2202c70b")  # V008
    send(0, "ddb4b0bf6c3e4f750270")  # V003
    with pytest.raises(ValueError, match="expected query 00"):
        send(60, "dd8fe3b94f8267bd9895")
    send(120, "dd9afc185029d7131907")  # V001
    send(240, "dd8fe3b94f8267bd9895")  # V002
    with pytest.raises(ValueError, match="unexpected keyboard body"):
        send(250, "ddd38905b3757e79d431")  # V043
    with pytest.raises(ValueError, match="unexpected keyboard body"):
        send(260, "dd4ee817eaf4b3fe742d")  # V042 needs two reversals.
    send(300, "dd5f7afa96da2202c70b")
    with pytest.raises(ValueError, match="missing keyboard"):
        bed.respond("before", "-", b"", 310, notify)
    with pytest.raises(ValueError, match="without keyboard release"):
        send(320, dd_frame(bytes.fromhex("8000000000"), 8).hex())
    with pytest.raises(ValueError, match="without keyboard release"):
        send(330, "ddf3b6e1dd55b83ffe8e")  # V004
    for i in range(4):
        send(360 + 60 * i, "dd1ccd6b601a4af101e7")  # V033
    with pytest.raises(ValueError, match="missing keyboard"):
        bed.respond("before", "-", b"", 560, notify)
    with pytest.raises(ValueError, match="incomplete keyboard"):
        send(580, "dd9acfa5bb77b9189785")
    send(600, "dd1ccd6b601a4af101e7")
    send(660, "dd7d1ea96bfe1e275322")  # V007 target zero
    with pytest.raises(ValueError, match="recall requires 03"):
        send(675, "dd1ccd6b601a4af101e7")
    for i in range(5):
        send(690 + 60 * i, "ddf3b6e1dd55b83ffe8e")
    send(990, "dd9acfa5bb77b9189785")  # V006, 48 + 60 up - 30 toward zero
    assert reports == ["0208010002", "0001020304", "0102030405", "100000004e"]
    with pytest.raises(ValueError, match="expected query 20"):
        send(1000, "dd9052aec9efa366acda")
    detail = "Save this memory position before recalling it"
    assert bed.intended("memory_recall_1", "ValueError", detail, declared=True)
    assert not bed.intended("memory_recall_1", "ValueError", detail, declared=False)
    assert not bed.intended("recall_memory_1", "ValueError", detail, declared=True)
    assert not bed.intended(
        "memory_recall_1", "ValueError", "Selected memory slot is unavailable", declared=True
    )


def test_caresse_rejects_the_fsm_release() -> None:
    scenario, layout = wire_inputs.case("caresse_limoss")
    recipe = build(Route(scenario.bed_type, None, "renamed", layout, scenario.entry_data))
    assert recipe
    bed = recipe.bed
    bed.respond("subscribe", _FFE1, b"", 0, lambda *_: None)
    # Caresse V-tx-02, V-tx-00, V-tx-01 and V-tx-12.
    for at, packet in (
        (0, "dd8fd94cb634c825cd35"),
        (120, "dd85170abaee6afe41d4"),
        (240, "dd337b02400a76458416"),
        (300, "dd9ae4baf6899273ed86"),
    ):
        bed.respond("write", _FFE1, bytes.fromhex(packet), at, lambda *_: None)
    with pytest.raises(ValueError, match="without keyboard release"):
        bed.respond("write", _FFE1, bytes.fromhex("dd1ccd6b601a4af101e7"), 360, lambda *_: None)
    assert not bed.intended(
        "memory_recall_1",
        "ValueError",
        "Save this memory position before recalling it",
        declared=True,
    )


@pytest.mark.parametrize("sid", ["fsm_relax", "fsm_relax:massage_light"])
async def test_silent_fsm_preserves_setup_timeout_and_unavailable_memory_probes(sid: str) -> None:
    # Replay just the original probes with all four capability requests unanswered.
    scenario, layout = wire_inputs.case(sid)
    saved = wire_store.load(family="fsm_relax")["scenarios"][sid]
    stops = ("head_stop", "back_stop", "legs_stop", "feet_stop", "stop_all")
    memory = ("memory_recall_1", "memory_program_1", "recall_memory_1")
    saved["commands"] = {
        name: saved["commands"][name] for name in ("connect", *stops, *memory, "calibrate")
    }
    saved["commands"]["memory_recall_1"].pop("intended")
    saved["info"]["device"] = []
    saved["info"]["second"] = {"instant": 1, "commands": {}}
    case = await wire_snapshot.capture_scenario(scenario, layout, saved=saved)
    rows = case["commands"]
    assert case["connect_error"] == "timeout" and case["device"] == []
    assert case["second"]["commands"] == {}
    writes = rows["connect"]["writes"]
    assert writes[0] == [0, _FFE1, "notify", "", 1, 0]
    assert [
        (ms, decode_dd(bytes.fromhex(payload))[0].hex()) for ms, _, _, payload, *_ in writes[1:]
    ] == [(ms, "0200000003") for ms in (0, 1000, 2000, 3000)]
    assert rows["head_stop"]["at_ms"] == 4000
    for name in stops:
        assert [
            (ms, decode_dd(bytes.fromhex(payload))[0].hex())
            for ms, _, _, payload, *_ in rows[name]["writes"]
        ] == _series("ff00000000")
    for name in memory:
        assert rows[name]["detail"] == "Selected memory slot is unavailable"
        assert rows[name]["error"] == "ValueError" and not rows[name]["writes"]
    assert rows["calibrate"]["error"] == "ConnectionError" and not rows["calibrate"]["writes"]
    assert (
        rows["calibrate"]["detail"]
        == "Reconnect the bed so it reports its memory positions, then try again"
    )


def _series(body: str, first: int = 60, count: int = 5) -> list[tuple[int, str]]:
    return [(first + 60 * i, body) for i in range(count)]


def _traffic(sid: str, instant: int) -> tuple[dict, Writes, wire_contract.Timeline]:
    snapshot = wire_store.load(family="fsm_relax")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == []
    assert info["setup"]["gatt"]["services"] == [[_FFE0, [_FFE1]]]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Writes = defaultdict(list)
    subscriptions = []
    counter = 0
    for op in wire.operations:
        assert op.characteristic == _FFE1
        if op.kind == "notify":
            subscriptions.append(op.command)
            continue
        assert op.kind is False
        body, sequence = decode_dd(op.payload)
        assert sequence == counter & 255
        counter += 1
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], body.hex()))
    assert counter > 256
    reconnect = sid in {_CHAIR, _CARESSE_CHAIR, "stawett_remote:chair"}
    assert subscriptions == (["connect", _RECONNECT] if reconnect else ["connect"])
    setup = [(0, "0200000003"), (127, "0000000003"), (254, "0100000003")]
    if sid == "fsm_relax:massage_light":
        assert writes["connect"] == [(0, "0200000003"), (1000, "0200000003")] + [
            (2000 + ms, packet) for ms, packet in setup
        ]
        assert wire.operations[3].payload.hex() == "ddb4b0bf6c3e4f750270"  # V003
        assert wire.device[0][0] == 2007
    elif sid == "stawett_remote":
        assert writes["connect"] == [(0, "0200000003")] + [
            (1000 + ms, packet) for ms, packet in setup
        ]
        assert wire.operations[2].payload.hex() == "dd9e68bf461bb7227450"
    else:
        assert writes["connect"] == setup
    if sid.startswith("caresse_limoss"):
        assert [op.payload.hex() for op in wire.operations[1:4]] == [
            "dd8fd94cb634c825cd35",
            "dd85170abaee6afe41d4",
            "dd337b02400a76458416",
        ]  # V-tx-02, V-tx-00, V-tx-01
    if reconnect:
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 180
        assert writes["fault:link_loss"] == [(60, "1201010000" if sid == _CHAIR else "1200000000")]
        assert [
            fault["at_ms"] + 90,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in wire.device
        assert rows[_RECONNECT]["handles"] == [[258, _FFE1]]
        assert writes[_RECONNECT] == setup
    return rows, writes, wire


def _feedback(sid: str, rows: dict, wire: wire_contract.Timeline) -> dict[str, list[int]]:
    caresse = sid.startswith("caresse_limoss")
    positions: dict[str, list[int]] = defaultdict(list)
    callbacks = []
    setup = []
    for i, (at, trigger, kind, char, packet, subscription) in enumerate(wire.device, 1):
        if kind == "disconnect":
            continue
        origin = wire.operations[trigger - 1]
        assert (at, kind, char) == (origin.at_ms + 7, "notify", _FFE1)
        assert subscription == int(_RECONNECT in rows and at >= rows[_RECONNECT]["at_ms"])
        body, _ = decode_dd(bytes.fromhex(packet))
        op = body[0]
        assert op == decode_dd(origin.payload)[0][0]
        values = {
            key: value
            for t, event, group, key, value in wire.published
            if (t, event, group) == (at, i, "state")
        }
        if op in (2, 0, 1):
            setup.append((origin.command, op))
        if op == 2:
            if sid == _CARESSE_CHAIR:
                assert packet == "dde4a752e7ea08cc76d5"  # V-rx-02 normalizes 3 keys to 8.
            assert values == {
                "fsm_relax_key_count": 8,
                "fsm_relax_reported_memory_count": 2,
                "fsm_relax_vibration_count": 1,
            }
        elif op == 0:
            assert values == {"fsm_relax_hardware_version": "1.23" if caresse else "12.34"}
        elif op == 1:
            assert values == {
                "fsm_relax_software_version": "12.3" if caresse else "23.45",
                "fsm_relax_optional_information": "Observed",
            }
        elif op == 5:
            callbacks.append(origin.command)
            assert packet == "dd6f6ff906b1a73ac612"  # V-rx-05
            assert values == {"fsm_relax_calibration_observed": True}
        else:
            assert op in (0x10, 0x20, 0x30, 0x40)
            raw = int.from_bytes(body[1:], "big", signed=True)
            assert values == {f"fsm_relax_motor_{op >> 4}_raw": raw}
            positions[origin.command].append(raw)
    assert callbacks == (["calibrate", "button:caresse_calibrate"] if caresse else [])
    assert setup == [
        (name, op) for name in ("connect", _RECONNECT) if name in rows for op in (2, 0, 1)
    ]
    return positions


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _TABLES)
def test_layout_keys_and_renewed_leases(sid: str, instant: int) -> None:
    rows, writes, _ = _traffic(sid, instant)
    caresse = sid.startswith("caresse_limoss")
    flags = "01010000" if sid == _CHAIR else "00000000"
    release = ("80" if caresse else "ff") + flags
    assert writes["stop_all"] == _series(release)
    keys = _TABLES[sid].split()
    controls = [_CARESSE_KEYS[k] if caresse else f"command_{k}" for k in keys]
    assert [name for name in rows if name.startswith("hold_")] == [f"hold_{c}" for c in controls]
    for key, control in zip(keys, controls, strict=True):
        button = f"caresse_{control}" if caresse else f"fsm_relax_{key}"
        assert writes[f"hold_{control}"] == _series(key + flags, count=16) + _series(release, 1027)
        assert writes[f"button:{button}"] == _series(key + flags, count=10) + _series(release, 667)
    if sid == _CARESSE_BED:
        assert writes["accessories:off"] == _series("7100000000", count=10) + _series(
            "6600000000", 667, 10
        )
    else:
        assert "accessories:off" not in rows
    for end, ms, count in (("expire", 2000, 33), ("stop", 1375, 22)):
        name = f"lease:{end}"
        lease = rows[name]
        assert (lease["ended_ms"], lease["before_release"]) == (ms, count)
        assert lease["call"]["renew_after_ms"] == 750
        assert lease["call"]["move"]["args"] == ["back_up" if caresse else "command_12", 30000]
        # In addition to the hold's cleanup, a scheduled STOP invokes stop_all.
        releases = (
            _series(release, 2100)
            if end == "expire"
            else _series(release, 1435) + _series(release, 1742)
        )
        assert writes[name] == _series("12" + flags, count=count) + releases


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _TABLES)
def test_signed_local_memory_and_confirmed_calibration(sid: str, instant: int) -> None:
    rows, writes, wire = _traffic(sid, instant)
    positions = _feedback(sid, rows, wire)
    caresse = sid.startswith("caresse_limoss")
    assert rows["calibration:unconfirmed"]["intended"] and not writes["calibration:unconfirmed"]
    assert writes["calibrate"] == [(0, "0501010000" if sid == _CHAIR else "0500000000")]
    if caresse:
        assert writes["button:caresse_calibrate"] == writes["calibrate"]
    else:
        assert rows["memory_recall_1"]["intended"] and not writes["memory_recall_1"]
    original = [48, 96 if caresse else -96, 144, 192]
    if sid == _CHAIR:
        original = [48, -96, -(2**31), 0x12345678]
    saves = (
        "memory_program_1",
        "memory_program_2",
        "memory:sample_after_hold",
        "memory:readback",
    )
    assert set(positions) == set(saves)
    assert sum(p[3].endswith("_raw") for p in wire.published) == 4 * len(saves)
    moved = -3367 if sid == _CHAIR else 3463
    for save in saves:
        assert writes[save] == [(7 * i, f"{i + 1}000000000") for i in range(4)]
        assert positions[save] == (
            [moved, *original[1:]] if save == "memory:sample_after_hold" else original
        )
    targets = [
        (axis * 60, f"{axis}1{raw & 0xFFFFFFFF:08x}") for axis, raw in enumerate(original, 1)
    ]
    if caresse:
        assert writes["memory_recall_1"] == targets + _series("0300000000", 660)
    assert writes["recall_memory_1"] == targets + _series("0300000000", 1060)
    assert writes["memory:restore_after_hold"] == targets + _series("0300000000", 4560)


@pytest.mark.parametrize("sid", ["fsm_relax", "caresse_limoss", "stawett_remote"])
async def test_saved_position_changes_the_next_recall(sid: str) -> None:
    snapshot = wire_store.load(family="fsm_relax")
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    wire = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], 0)
    replies = {
        wire.operations[event[1] - 1].command: event
        for event in wire.device
        if decode_dd(bytes.fromhex(event[4]))[0][0] == 0x10
    }
    replies["memory_program_1"][4] = replies["memory:sample_after_hold"][4]
    failure = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "command recall_memory_1 write 0" in failure[sid]


_PM_CHAIR = "stawett_remote:pm_control_chair"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid", ("stawett_remote", "stawett_remote:chair", "stawett_remote:incline", _PM_CHAIR)
)
def test_stawett_keyboard_and_memory_have_different_releases(sid: str, instant: int) -> None:
    rows, writes, wire = _traffic(sid, instant)
    flags = {"stawett_remote": "01000101", _PM_CHAIR: "00010001"}.get(sid, "00000000")
    release = "80" + flags
    assert writes["lease:expire"] == _series("12" + flags, count=33) + _series(release, 2100)
    assert writes["lease:stop"] == (
        _series("12" + flags, count=22) + _series(release, 1435) + _series(release, 1742)
    )
    assert rows["calibration:unconfirmed"]["intended"] and not writes["calibration:unconfirmed"]
    assert writes["calibrate"] == writes["button:stawett_calibrate"] == [(0, "05" + flags)]
    axes = 3 if sid.endswith(":incline") or sid == _PM_CHAIR else 4
    original = [48, -96, 144, 192][:axes]
    moved = -3367 if sid == "stawett_remote" else 3463
    positions = [value for _, _, _, key, value in wire.published if key.endswith("_raw") and "motor" in key]
    assert positions == original * 2 + [moved, *original[1:]] + original
    assert writes["memory:sample_after_hold"] == [
        (i * 7, f"{i + 1}000000000") for i in range(axes)
    ]
    assert writes["memory:restore_after_hold"] == [
        (i * 60, f"{i}1{raw & 0xFFFFFFFF:08x}") for i, raw in enumerate(original, 1)
    ] + _series("0300000000", 4560)
    assert {value for _, _, _, key, value in wire.published if key == "fsm_relax_recall_reply_raw"} == {original[-1]}


@pytest.mark.parametrize("instant", [0, 1])
def test_pm_control_chair_sends_each_key_with_its_own_release(instant: int) -> None:
    rows, writes, _ = _traffic(_PM_CHAIR, instant)
    flags, release = "00010001", "8000010001"
    # A312 section 6: the six-key chair in screen order, named by the app's chair pictures.
    keys = {
        "chair_back_down": "12", "chair_back_up": "13", "footrest_up": "22", "footrest_down": "23",
        "recline": "50", "upright": "51", "stand_up_lift_up": "32", "stand_up_lift_down": "33",
    }
    assert [name for name in rows if name.startswith("hold_")] == [f"hold_{key}" for key in keys]
    for control, key in keys.items():
        assert writes[f"hold_{control}"] == _series(key + flags, count=16) + _series(release, 1027)
        assert writes[f"button:stawett_{control}"] == (
            _series(key + flags, count=10) + _series(release, 667)
        )
    assert rows["lease:expire"]["call"]["move"]["args"] == ["chair_back_down", 30000]
