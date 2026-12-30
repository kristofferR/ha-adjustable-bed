"""Independent P1 examples for the five RUF/Richmat app reports."""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.ruf_richmat import build
from tests.wsilver_vectors import INIT_V2

_FAMILY = "ruf_richmat"
_RUF = "ruf_betten"
_RUF_VER1 = "ruf_betten:auto:ver1"
_RUF_VER2 = "ruf_betten:model_bqrm:ver2"
_J2RM = "bailey_bed_control:model_j2rm"
_BAILEY_V2 = "bailey_bed_control:model_2i:ver2"
_STAR_V2 = "richmat_americanstar:model_2i:ver2"
_KARM = "richmat_americanstar:model_karm"
_RESTORED = "richmat_americanstar:auto_karm:restored"
_AGAIN = "reconnect:fault:link_loss"
_2I = "richmat_americanstar:model_2i"
_3I = "richmat_tx:model_3i"
_LDRM = "richmat_tx:model_ldrm"
_L4RM = "wsilver_products:model_l4rm"
_7IRM = "wsilver_products:model_7irm"
_MODE = "ruf_richmat_legacy_command_mode"
_WAIT = "Home Assistant is restoring the bed's command mode. Try again in a moment."
_UNKNOWN = "The app has no model for this Bluetooth name; choose the model explicitly"
_UNRESOLVED = "Richmat MH write role is not resolved"
_LOST = "The bed is not connected. Check that it is powered on and in range, then try again."
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_INIT = [
    "6e9a000008",
    "6e02010071",
    "6e08010178",
    "6e0a000179",
    "6e1a000088",
    "5e1a000179",
    "5e1b00017a",
    "6e2100008f",
    "6e22000090",
    "6e9ac000c8",
    "6e15010185",
]
_MAP2_INIT = [
    "6e9a000008",
    "6e9a100018",
    "6e9a300139",
    "6e9aa000a8",
    "6e08010178",
    "6e2008010300009a",
    "6e2008010500009c",
    "6e20080b020000a3",
    "6e20080201000099",
]
_RUF_VER1_INIT = [
    *_INIT[:9],
    "6e9a100018",
    "6e9a300139",
    "6e9a30023a",
    "6e9a30033b",
    "6e9a30043c",
    "6e9aa000a8",
    "6e9ab000b8",
    "6e15010185",
]
_PAGES = {
    _BAILEY_V2: ("bailey2", "2i", 80),
    _STAR_V2: ("americanstar", "2i", 100),
    _RUF: ("ruf", "bqrm", 150),
    "ruf_betten:model_bqrm": ("ruf", "bqrm", 150),
    "bailey_bed_control:model_2i": ("bailey2", "2i", 80),
    _J2RM: ("bailey2", "j2rm", 80),
    _2I: ("americanstar", "2i", 100),
    _KARM: ("americanstar", "karm", 100),
    _RESTORED: ("americanstar", "karm", 100),
    _3I: ("tx", "3i", 100),
    _LDRM: ("tx", "ldrm", 100),
    "wsilver_products:model_6brm": ("wsilver2", "6brm", 80),
    _L4RM: ("wsilver2", "l4rm", 80),
}
_VECTOR_FILE = Path(__file__).parent / "fixtures/ruf_richmat_control_vectors.json.gz"

# AMERICANSTAR V06 KARM normal-page mode 1 examples, in opcode order.
_RIGHT = [
    "6e01012494",
    "6e01012595",
    "6e01012696",
    "6e01012797",
    "6e01012b9b",
    "6e01012e9e",
    "6e010131a1",
    "6e01013cac",
    "6e010145b5",
    "6e010146b6",
    "6e010166d6",
    "6e010169d9",
]
_MOTORS = {0x24: "head", 0x26: "feet", 0x29: "head_feet", 0x3F: "pillow", 0x41: "lumbar"}
_TAPS = {
    0x31: "preset_flat",
    0x3C: "lights_toggle",
    0x45: "preset_zero_g",
    0x46: "preset_anti_snore",
    0x58: "preset_tv",
    0x59: "preset_lounge",
    0x2B: "memory_program_1",
    0x2C: "memory_program_2",
    0x2D: "memory_program_3",
    0x2E: "memory_recall_1",
    0x2F: "memory_recall_2",
    0x30: "memory_recall_3",
    0xB2: "memory_recall_4",
    0xB3: "memory_program_4",
    0xF4: "memory_recall_5",
    0xF5: "memory_program_5",
}


@pytest.fixture(scope="module")
def vectors() -> dict[tuple[str, str, str], dict[int, str]]:
    selected = {(a, m) for a, m, _ in _PAGES.values()}
    result = defaultdict(dict)
    for app, model, page, code, wire in json.loads(gzip.decompress(_VECTOR_FILE.read_bytes())):
        if (app, model) in selected:
            result[app, model, page][code] = wire
    return result


def _route(sid: str) -> Route:
    case, layout = wire_inputs.case(sid)
    return Route(
        case.bed_type,
        case.protocol_variant,
        "label",
        layout,
        case.entry_data,
        case.receiver_options,
    )


def _run(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert not info.get("interrupted_writes")
    if sid == _7IRM:
        assert info["time_controls"] == ["clock", "alarm"]
    else:
        assert info["time_controls"] == (["alarm"] if sid in {_RUF, _RUF_VER1, _J2RM, _2I, _3I} else [])
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    return commands, wire_contract.timeline(case, data["chars"], instant, write_ms=7)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid", ["bailey_bed_control", "richmat_americanstar", "richmat_tx", "wsilver_products"]
)
def test_automatic_lookup_refuses_only_the_missing_model(sid: str, instant: int) -> None:
    route = _route(sid)
    assert build(replace(route, entry_data={"ble_device_name": "QRRM01234567"})) is None
    assert build(replace(route, entry_data={"ble_device_name": "2i"})) is None
    assert build(replace(route, variant="model_unknown")) is None
    assert build(replace(route, variant="sleep")) is None
    recipe = build(route)
    assert recipe
    bed = recipe.bed
    rows, run = _run(sid, instant)
    assert not run.operations and not run.device and not run.published
    assert list(rows) == ["connect", "head_stop", "back_stop", "legs_stop", "feet_stop", "stop_all"]
    assert rows["connect"]["call"]["refusal"] == {"error": "ValueError", "detail": _UNKNOWN}
    for key, row in rows.items():
        error, message = (
            ("ValueError", _UNKNOWN) if key == "connect" else ("ConnectionError", _UNRESOLVED)
        )
        assert (row["status"], row["error"], row["detail"]) == ("error", error, message)
        assert "expect" not in row["call"] and row["intended"] == bed.intended(
            key, error, message, declared=False
        )
        assert not bed.intended(key, error, message, declared=True)
        assert not bed.intended(key, error, "different", declared=False)
        assert not bed.intended(key, "RuntimeError", message, declared=False)
    assert not bed.intended("head_up", "ConnectionError", _UNRESOLVED, declared=False)
    with pytest.raises(ValueError, match="unselected"):
        bed.respond("subscribe", _N1_RX, b"", 0, Mock())


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _PAGES)
def test_app_session_and_selected_control_vectors(sid: str, instant: int, vectors: dict) -> None:
    app, model, interval = _PAGES[sid]
    rows, run = _run(sid, instant)
    tx, rx = (_W1_TX, _W1_RX) if sid == _RESTORED else (_N1_TX, _N1_RX)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in run.operations:
        if op.kind == "notify":
            assert op.command in {"connect", _AGAIN} and op.characteristic == rx
        else:
            assert op.characteristic == tx and op.kind is (sid == _RESTORED)
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    init = {"wsilver2": ["6e9a000008", "6e02010071", "6e9ac000c8"], "tx": _INIT[:-1]}.get(
        app, _INIT
    )
    map2 = sid in (_BAILEY_V2, _STAR_V2)
    if map2:
        init = _MAP2_INIT
    else:
        assert not any(key.endswith("_angle") for _, _, _, key, _ in run.published)
    if sid == _L4RM:
        init.insert(2, "6e0a000179")
    delay = 300 if app == "tx" else 100
    assert writes["connect"] == [(0, "")] + [
        (delay + 307 * i, frame) for i, frame in enumerate(init)
    ]
    if sid == _RESTORED:
        assert writes[_AGAIN] == writes["connect"]

    frames = vectors[app, model, "D" if map2 else "L"].copy()
    if sid == _L4RM:
        # The W.Silver memory/massage rows are separate from its motor vectors.
        frames.update(
            {0x46: "6e010046b5", 0x69: "6e010069d8", 0x45: "6e010045b4", 0x66: "6e010066d5"}
        )
    if sid == _RESTORED:
        frames = {int(frame[6:8], 16): frame for frame in _RIGHT}
    end = "6e01016ede" if sid == _RESTORED else "6e01006edd"
    assert writes["stop_all"] == [(0, end)]
    if sid == _L4RM:
        # Flat releases after 100 ms. Interrupting it repeats a motor key at
        # 80 ms, then releases after 120 ms. Each GATT write takes 7 ms.
        assert writes["stop:after_preset"] == [
            (0, "6e010031a0"),
            (107, end),
            (114, "6e01002493"),
            (194, "6e01002493"),
            (321, end),
        ]
    release = 0 if app == "ruf" else 120
    motors = dict(_MOTORS)
    if sid == _LDRM:  # Its Pillow and Lumbar tabs open each other's keys.
        motors[0x3F], motors[0x41] = motors[0x41], motors[0x3F]
    for code, axis in motors.items():
        if code not in frames:
            assert f"cover:{axis}_open" not in rows
            continue
        for direction, action, key in (("up", "open", code), ("down", "close", code + 1)):
            frame = frames.pop(key)
            expected = [(n * interval, frame) for n in range(10)] + [
                (9 * interval + 7 + release, end)
            ]
            assert writes[f"cover:{axis}_{action}"] == expected
            if axis in {"head", "feet"}:
                assert writes[f"{axis}_{direction}"] == expected
            assert writes[f"cover:{axis}_stop"] == [(0, end)]
    timers = (120, 180, 300) if sid == _J2RM else (10, 20, 30)
    taps = _TAPS | {
        0x5F: f"massage_timer_{timers[0]}",
        0x63: f"massage_timer_{timers[1]}",
        0x61: f"massage_timer_{timers[2]}",
    }
    for code, frame in frames.items():
        command = taps.get(code, f"button:richmat_mh_{code:02x}")
        assert writes[command] == [
            (0, frame),
            (107 if app in ("bailey2", "wsilver2") else 127, end),
        ]

    # A Bailey refresh lands on the expiry tick. Its 7 ms write completes
    # before the END delay. Explicit STOP also sends a fresh global END.
    up = "6e01012494" if sid == _RESTORED else "6e01002493"
    counts = {80: (26, 18), 100: (20, 14), 150: (14, 10)}[interval]
    if sid == _L4RM:
        # Its lease expires just before the refresh at the deadline.
        counts = (25, 18)
    for name, deadline, count in (
        ("lease:expire", 2000, counts[0]),
        ("lease:stop", 1375, counts[1]),
    ):
        row = rows[name]
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline and row["before_release"] == count
        at = max(deadline, (count - 1) * interval + 7) + release
        ends = [(at, end)] if name == "lease:expire" else [(at, end), (at + 7, end)]
        assert writes[name] == [(n * interval, up) for n in range(count)] + ends


def _feedback(
    run: wire_contract.Timeline, name: str, sent: str, reply: str, *, tick: int = 0, rx: str = _N1_RX
) -> dict:
    """Look up the exact request, its notification, then state published on that input."""
    trigger, op = [
        (i, op)
        for i, op in enumerate(run.operations, 1)
        if op.command == name and op.payload.hex() == sent
    ][tick]
    event = [op.at_ms + 7, trigger, "notify", rx, reply, 0]
    index = run.device.index(event) + 1
    return {
        key: value
        for at, source, kind, key, value in run.published
        if source == index and at == event[0] and kind == "state"
    }


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_RUF_VER1, _RUF_VER2])
def test_motor2_version_handshake_keeps_the_same_remote(sid: str, instant: int) -> None:
    rows, run = _run(sid, instant)
    ver1 = sid == _RUF_VER1
    tx, rx = (_W1_TX, _W1_RX) if ver1 else (_N1_TX, _N1_RX)
    startup = [op for op in run.operations if op.command == "connect"]
    assert startup[0].kind == "notify" and startup[0].characteristic == rx
    queries = startup[1:]
    assert [(op.characteristic, op.kind, op.payload.hex()) for op in queries] == [
        (tx, ver1, frame) for frame in (_RUF_VER1_INIT if ver1 else _MAP2_INIT)
    ]
    assert [op.at_ms for op in queries] == [
        100, *(407 + (407 if ver1 else 307) * i for i in range(len(queries) - 1)),
    ]
    reply = "6e900001ff" if ver1 else "6e900002ff"
    assert run.device[0][2:5] == ["notify", rx, reply]
    assert not any(op.command.startswith(("number:", "memory_", "massage_")) for op in run.operations)
    assert not any(key.endswith("_angle") for _, _, _, key, _ in run.published)
    lease_frames = [op.payload.hex() for op in run.operations if op.command == "lease:expire"]
    assert lease_frames[-1] == "6e01006edd" and set(lease_frames[:-1]) == {"6e01002493"}
    lease_frames = [op.payload.hex() for op in run.operations if op.command == "lease:stop"]
    assert lease_frames[-2:] == ["6e01006edd", "6e01006edd"]
    tick = next(
        i for i, op in enumerate(run.operations, 1)
        if op.command == "head_up" and op.payload.hex() == "6e01002493"
    )
    movement = {
        event[1]: event[4] for event in run.device if event[2] == "notify" and event[1] in (tick, tick + 1)
    }
    assert movement == (
        {tick: "6e90342355", tick + 1: "6e90342456"}
        if ver1 else {tick: "6e200a010302012300c2", tick + 1: "6e200a010302012400c3"}
    )
    if ver1:
        save = ("5e030b010103061e03049c", "5e030b010103061e0214ab")[instant]
        assert _feedback(run, "alarm:once_left", save, "5e030b010103061e95", rx=rx) == {
            "richmat_mh_waist_left_alarm": "06:30",
            "richmat_mh_waist_left_alarm_repeat": "once",
            "richmat_mh_waist_left_alarm_intensity": 3,
        }
    else:
        assert not any(key.startswith(("alarm:", "button:", "select:")) for key in rows)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_RUF, _J2RM, _LDRM, _L4RM])
def test_diagnostic_page_and_results_require_the_capability(sid: str, instant: int) -> None:
    rows, run = _run(sid, instant)
    query = "6e15010185" if sid == _RUF else "6e9ac000c8"
    if sid != _RUF:
        assert _feedback(run, "connect", query, "6e90c101c0") == {}
    start = "button:richmat_mh_start_detection"
    stop = "button:richmat_mh_stop_detection"
    assert rows[start]["step"] < rows[stop]["step"]
    assert _feedback(run, start, "6e88c210c8", "6e90c210d0") == {
        "richmat_mh_detection": "running",
        "richmat_mh_detection_results": {},
    }
    if sid == _RUF:
        music = _feedback(run, "connect", query, "6e90b1e000")
        assert music["ruf_richmat_music_status"] == "reported"
        for raw in ("6e09010078", "6e90d1", "6e90c1", "01c0"):
            assert _feedback(run, "connect", query, raw) == {}
        assert _feedback(run, "connect", query, "6e90d10200") == {}
        assert _feedback(run, start, "6e88c210c8", "6e90c331f2") == {
            "richmat_mh_detection_results": {"motor_3": "pass"}
        }
    if sid == _L4RM:
        assert _feedback(run, start, "6e88c210c8", "6e90c3410507") == {
            "richmat_mh_detection_results": {"motor_4": "pass"}
        }
        assert _feedback(run, start, "6e88c210c8", "6e90c34105076e90c421e3") == {
            "richmat_mh_detection_results": {"motor_4": "pass", "massager_2": "pass"}
        }
    assert _feedback(run, stop, "6e88c220d8", "6e90c220e0") == {"richmat_mh_detection": "stopped"}
    if sid in (_J2RM, _LDRM):
        assert [v for _, _, _, key, v in run.published if key == "massage_timer"] == (
            [120, 180, 300] if sid == _J2RM else [10, 20, 30]
        )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_2I, _3I])
def test_countdown_alarm_and_slot_one_replies(sid: str, instant: int) -> None:
    rows, run = _run(sid, instant)
    _feedback(run, "connect", "6e08010178", "6e09010078")
    # At the save, the local clocks read 03:04 and 02:20. 08:30 is 326 or 370 minutes away.
    for command, low, high, reply, status in (
        (
            "alarm:memory_1",
            ("6e054600b9", "6e057200e5")[instant],
            "6e06012ea3",
            "6e07010177",
            "set",
        ),
        ("alarm:cancel", "6e05000073", "6e06000074", "6e07010278", "cancelled"),
    ):
        assert [
            (op.at_ms - rows[command]["at_ms"], op.payload.hex())
            for op in run.operations
            if op.command == command
        ] == [(0, low), (307, high)]
        if sid == _3I:
            assert _feedback(run, command, high, reply) == {"richmat_mh_alarm": status}
        else:
            assert len(run.device) == 1 and not run.published


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_RUF, _J2RM])
def test_waist_power_settings_and_local_alarm(sid: str, instant: int) -> None:
    rows, run = _run(sid, instant)
    frame = (
        "5e1b00010102020103020403050106020703080109020a030b020203061efb"
        if sid == _RUF
        else "5e1b00010102020103020403050006020703080009020a030b020203061ef9"
    )
    initial = _feedback(run, "connect", "5e1b00017a", frame)
    assert initial["richmat_mh_waist_left_pressure"] == ("level_1" if sid == _RUF else None)
    assert initial["richmat_mh_waist_left_duration"] == ("15_minutes" if sid == _RUF else None)
    assert initial["richmat_mh_waist_right_heat"] == "4_hours"
    # P1 mode, then heat, pressure and duration for left, right and both sides.
    literals = [
        "5e03010062",
        "5e03010163",
        "5e03010264",
        "5e03010365",
        "5e03010466",
        "5e03010567",
        "5e03010668",
        "5e03010769",
        "5e0301086a",
        "5e0301096b",
        "5e03020063",
        "5e03020164",
        "5e03020265",
        "5e03020366",
        "5e03050167",
        "5e03050268",
        "5e03050369",
        "5e0308016a",
        "5e0308026b",
        "5e0308036c",
        "5e03030064",
        "5e03030165",
        "5e03030266",
        "5e03030367",
        "5e03060168",
        "5e03060269",
        "5e0306036a",
        "5e0309016b",
        "5e0309026c",
        "5e0309036d",
        "5e03040065",
        "5e03040166",
        "5e03040267",
        "5e03040368",
        "5e03070169",
        "5e0307026a",
        "5e0307036b",
        "5e030a016c",
        "5e030a026d",
        "5e030a036e",
    ]
    selections = [name for name in rows if name.startswith("select:richmat_mh_waist_")]
    for name, literal in zip(selections, literals, strict=True):
        key, value = name.removeprefix("select:").split("=")
        assert _feedback(run, name, literal, literal) == {key: value}
    save = ("5e030b020203061e03049e", "5e030b020203061e0214ad")[instant]
    assert _feedback(run, "alarm:daily_right", save, "5e030b020203061e97") == {
        "richmat_mh_waist_right_alarm": "06:30",
        "richmat_mh_waist_right_alarm_repeat": "daily",
        "richmat_mh_waist_right_alarm_intensity": 3,
    }
    for side, cancel in (("left", "5e030b107c"), ("right", "5e030b117d"), ("both", "5e030b127e")):
        state = _feedback(run, f"alarm:cancel_{side}", cancel, cancel)
        assert state[f"richmat_mh_waist_{side}_alarm"] == "off"
        assert state[f"richmat_mh_waist_{side}_alarm_repeat"] is None


@pytest.mark.parametrize("instant", [0, 1])
def test_karm_restore_selects_and_loss_between_refreshes(instant: int) -> None:
    waiting, before = _run(_KARM, instant)
    rows, run = _run(_RESTORED, instant)
    assert wire_inputs.case(_KARM)[0].restored_state is None
    assert wire_inputs.case(_RESTORED)[0].restored_state == {"legacy_command_mode": "right"}
    assert not before.published
    for value in ("left", "right"):
        name = f"select:{_MODE}={value}"
        probe = waiting[name]
        assert (
            probe["intended"]
            and probe["error"] == "ServiceValidationError"
            and probe["detail"] == _WAIT
        )
        assert probe["call"]["expect"] == "supported" and not probe["writes"]
        assert rows[name]["status"] == "no_writes"
    assert [v for _, _, _, k, v in run.published if k == _MODE] == [
        "right",
        "left",
        "right",
        "left",
        "right",
        "right",
    ]
    assert [op.payload.hex() for op in run.operations if op.command == "left:head"] == [
        "6e01002493"
    ] * 10 + ["6e01006edd"]
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 220
    assert (fault["error"], fault["detail"]) == ("BedNotConnectedError", _LOST)
    assert run.device == [
        [fault["at_ms"] + 50, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert [op.payload.hex() for op in run.operations if op.command == "fault:link_loss"] == [
        "6e01012494"
    ]
    assert (
        rows[_AGAIN]["at_ms"] == fault["at_ms"] + 220
        and rows[_AGAIN]["call"]["first_handle"] == 257
    )
    assert [op.payload.hex() for op in run.operations if op.command == "after_reconnect:head"] == [
        "6e01012595"
    ] * 10 + ["6e01016ede"]


async def test_replay_rejects_an_earlier_success_in_place_of_cancellation() -> None:
    data = wire_store.load(family=_FAMILY)
    assert not await wire_snapshot.replay(data, [_3I], require_full=True)
    replies = data["scenarios"][_3I]["info"]["device"]
    assert [event[4] for event in replies[-2:]] == ["6e07010177", "6e07010278"]
    replies[-1][4] = replies[-2][4]
    failures = await wire_snapshot.replay(data, [_3I], require_full=True)
    assert "published" in failures[_3I]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BAILEY_V2, _STAR_V2])
def test_map2_changes_both_angles_on_delivered_refreshes(sid: str, instant: int) -> None:
    rows, run = _run(sid, instant)
    _feedback(run, "connect", "6e9a000008", "6e900002ff")
    _feedback(run, "connect", "6e2008010300009a", "6e200d01030201002302001ee5")
    for mode, frame in enumerate(
        ["6e20090b02010000a5", "6e20090b02010001a6", "6e20090b02010002a7"], 1
    ):
        key = f"select:richmat_mh_motor_mode=mode{mode}"
        assert [op.payload.hex() for op in run.operations if op.command == key] == [frame]
        assert any(
            p[0] == rows[key]["at_ms"] + 7 and p[3:] == ["richmat_mh_motor_mode", f"mode{mode}"]
            for p in run.published
        )
    assert [op.payload.hex() for op in run.operations if op.command.startswith("number:")] == [
        "6e200a0103010100009e",
        "6e200a0103010100b452",
        "6e200a0103010200009f",
        "6e200a0103010200b453",
    ]
    assert _feedback(run, "lease:setup", "6e200a010301010014b2", "6e200a010302010014b3") == {
        "richmat_mh_back_angle": 20
    }
    # First delivered press samples the initial angle. A refresh changes it
    # before END. The STOP lease starts where the preceding hold left it.
    resumed = (
        (45, "6e200a01030201002dcc", "6e200a01030201002ecd")
        if sid == _BAILEY_V2
        else (39, "6e200a010302010027c6", "6e200a010302010028c7")
    )
    for command, frame, axis, value, first, second in (
        ("head_up", "6e01002493", "back", 35, "6e200a010302010023c2", "6e200a010302010024c3"),
        ("legs_down", "6e01002796", "foot", 39, "6e200a010302020027c7", "6e200a010302020026c6"),
        ("lease:expire", "6e01002493", "back", 20, "6e200a010302010014b3", "6e200a010302010015b4"),
        ("lease:stop", "6e01002493", "back", *resumed),
    ):
        key = f"richmat_mh_{axis}_angle"
        assert _feedback(run, command, frame, first) == {key: value}
        assert _feedback(run, command, frame, second, tick=1) == {
            key: value + (-1 if axis == "foot" else 1)
        }
        ops = [op for op in run.operations if op.command == command]
        assert ops[1].at_ms + 7 < ops[-1].at_ms and ops[-1].payload.hex() == "6e01006edd"


def _session(sid: str) -> tuple[Bed, Callable[[str, int], None]]:
    recipe = build(_route(sid))
    assert recipe
    bed, notify = recipe.bed, Mock()
    tx, rx = (_W1_TX, _W1_RX) if sid == _RESTORED else (_N1_TX, _N1_RX)

    def write(frame: str, at: int) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), at, notify)

    bed.respond("subscribe", rx, b"", 0, notify)
    for i, frame in enumerate(_MAP2_INIT if sid == _BAILEY_V2 else _INIT):
        write(frame, 107 + 307 * i)
    return bed, write


def test_session_rejects_a_missing_release_or_wrong_side_before_the_next_command() -> None:
    route = _route(_RESTORED)
    assert build(replace(route, bed_type="richmat_sleep_receiver")) is None
    assert build(replace(route, variant="model_2i")) is None
    route.layout["properties"][_W1_TX] = ["read"]
    assert build(route) is None
    bed, write = _session(_RESTORED)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _N1_TX, bytes.fromhex("6e01012494"), 4000, Mock())
    with pytest.raises(ValueError, match="checksum"):
        write("6e01012493", 4000)
    with pytest.raises(ValueError, match="mode"):
        write("6e01022495", 4000)
    with pytest.raises(ValueError, match="key"):
        write("6e01003fae", 4000)
    write("6e01012494", 4000)
    with pytest.raises(ValueError, match="refresh"):
        write("6e01012494", 4080)
    with pytest.raises(ValueError, match="refresh"):
        write("6e01012595", 4100)
    with pytest.raises(ValueError, match="sides"):
        write("6e01006edd", 4100)
    with pytest.raises(ValueError, match="missing END"):
        bed.respond("before", "-", b"", 4100, Mock())
    write("6e01012494", 4100)
    write("6e01016ede", 4227)
    bed.respond("before", "-", b"", 4230, Mock())


def test_restoration_and_link_errors_cannot_mask_a_live_failure() -> None:
    waiting, _ = _session(_KARM)
    ready, write = _session(_RESTORED)
    name = f"select:{_MODE}=right"
    assert waiting.intended(name, "ServiceValidationError", _WAIT, declared=True)
    assert not waiting.intended(name, "ServiceValidationError", _WAIT, declared=False)
    assert not waiting.intended(name, "ValueError", _WAIT, declared=True)
    assert not waiting.intended(name, "ServiceValidationError", "changed", declared=True)
    assert not waiting.intended("head_up", "ServiceValidationError", _WAIT, declared=True)
    assert not ready.intended(name, "ServiceValidationError", _WAIT, declared=True)
    failure = ("fault:link_loss", "BedNotConnectedError", _LOST)
    assert not ready.intended(*failure, declared=True)
    write("6e01012494", 4007)
    ready.respond("disconnect", "-", b"", 4050, Mock())
    assert ready.intended(*failure, declared=True)
    assert not ready.intended(*failure, declared=False)
    assert not ready.intended("head_up", "BedNotConnectedError", _LOST, declared=True)
    assert not ready.intended("fault:link_loss", "BedNotConnectedError", "changed", declared=True)
    with pytest.raises(ValueError, match="GATT"):
        write("6e01016ede", 4227)


def test_receiver_requires_the_reported_page_and_complete_records() -> None:
    recipe = build(_route(_2I))
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _N1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="query order"):
        bed.respond("write", _N1_TX, bytes.fromhex("6e08010178"), 107, notify)
    with pytest.raises(ValueError, match="incomplete"):
        bed.respond("before", "-", b"", 500, notify)
    bed, write = _session(_2I)
    for frame in ("6e88c210c8", "5e03010163", "6e200a010301010014b2"):
        with pytest.raises(ValueError, match="unavailable"):
            write(frame, 4000)
    with pytest.raises(ValueError, match="low minutes"):
        write("6e06012ea3", 4000)
    write("6e054600b9", 4000)
    with pytest.raises(ValueError, match="second countdown"):
        bed.respond("before", "-", b"", 4010, notify)
    write("6e06012ea3", 4307)
    bed.respond("before", "-", b"", 4310, notify)
    _, write = _session(_J2RM)
    for frame in ("5e03050066", "5e03080069", "5e030b006c"):
        with pytest.raises(ValueError, match="waist"):
            write(frame, 4000)
    _, write = _session(_BAILEY_V2)
    for frame in ("6e200a0103010100b553", "6e200a010301030014b4"):
        with pytest.raises(ValueError, match="Map2"):
            write(frame, 4000)


def test_ver2_receiver_accepts_bailey_2i_flat_early_release_frames() -> None:
    # F2i VER2 AR000. Early removal sends the queued key once, then END after
    # 120 ms. HA's direct button instead follows the 100 ms path above.
    bed, write = _session(_BAILEY_V2)
    write("6e010031a0", 4000)
    with pytest.raises(ValueError, match="missing END"):
        write("6e010031a0", 4080)
    with pytest.raises(ValueError, match="missing END"):
        bed.respond("before", "-", b"", 4100, Mock())
    write("6e01006edd", 4120)
    bed.respond("before", "-", b"", 4121, Mock())


# The call and calendar pages set different clocks on the same service. Pin
# both wire plans independently at the two snapshot instants, including the
# signed raw offset and the calendar-day rollover at the second instant.
_CLOCKS = {
    "2i": (
        ("6e13030488", "6e1412ff93"),
        ("6e13021497", "6e1409ff8a"),
    ),
    "3i": (
        ("6e13030488", "6e1412ff93"),
        ("6e13021497", "6e1409ff8a"),
    ),
    "4i": (
        ("6e13030488", "6e1413ff94"),
        ("6e13021497", "6e140aff8b"),
    ),
    "7irm": (
        ("6e13030488", "6e1416ff97"),
        ("6e13021497", "6e140dff8e"),
    ),
    "amrn": (
        ("6e13030488", "6e1416ff97"),
        ("6e13021497", "6e140dff8e"),
    ),
    "czrn": (
        ("6e200c080201695735b2004c", "6e200d080301380102030412fb"),
        ("6e200c0802016a57eefd0556", "6e200d08030138071002140915"),
    ),
    "d2rn": (
        ("6e200c080201695735b4004e", "6e200d080301380102030414fd"),
        ("6e200c0802016a57eeff0558", "6e200d08030138071002140b17"),
    ),
}


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("model", _CLOCKS)
def test_wsilver_clock_frames_at_both_instants(model: str, instant: int) -> None:
    sid = f"wsilver_products:model_{model}"
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][sid]
    assert "clock" in case["info"]["time_controls"] and not case["info"].get("gaps")
    timeline = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    writes = [op for op in timeline.operations if op.command == "sync_clock"]
    assert tuple(op.payload.hex() for op in writes) == _CLOCKS[model][instant]
    assert all(op.characteristic == _N1_TX and op.kind is False for op in writes)
    expected_delay = 207 if model in {"czrn", "d2rn"} else 7
    assert writes[1].at_ms - writes[0].at_ms == expected_delay
    if expected_delay == 7:
        init = [op for op in timeline.operations if op.command == "connect" and op.payload]
        assert tuple(op.payload.hex() for op in init) == INIT_V2
        assert [op.at_ms for op in init] == [100, *(107 + i * 307 for i in range(8))]


@pytest.mark.parametrize("instant", [0, 1])
def test_wsilver_4i_massage_sliders_at_both_instants(instant: int) -> None:
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"]["wsilver_products:model_4i"]
    timeline = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    frames = {
        op.command: (op.at_ms - case["commands"][op.command]["at_ms"], op.payload.hex())
        for op in timeline.operations
        if op.command.startswith("number:richmat_mh_") and "_massage_intensity=" in op.command
    }
    assert frames == {
        "number:richmat_mh_head_massage_intensity=0": (100, "6e200902010101009c"),
        "number:richmat_mh_head_massage_intensity=7": (100, "6e20090201010107a3"),
        "number:richmat_mh_foot_massage_intensity=0": (100, "6e200902010102009d"),
        "number:richmat_mh_foot_massage_intensity=7": (100, "6e20090201010207a4"),
    }


@pytest.mark.parametrize(("instant", "first_frames"), [
    (0, ("6e054601ba", "6e054602bb", "6e054603bc")),
    (1, ("6e057201e6", "6e057202e7", "6e057203e8")),
])
def test_wsilver_fixed_countdowns_at_both_instants(instant, first_frames):
    _, run = _run(_7IRM, instant)
    for slot, first, second, reply in zip(
        (1, 2, 3), first_frames, ("6e06012ea3", "6e06012fa4", "6e060130a5"),
        ("6e90402e6c6e07010177", "6e90402f6d6e07020178", "6e9040306e6e07030179"), strict=True,
    ):
        name = f"alarm:slot_{slot}"
        writes = [op for op in run.operations if op.command == name]
        assert [op.payload.hex() for op in writes] == [first, second]
        assert writes[1].at_ms - writes[0].at_ms == 157
        state = _feedback(run, name, second, reply)
        assert state["richmat_mh_alarm"] == "set"
        assert state["wsilver_call_alarm_results"][str(slot)] == "set"


@pytest.mark.parametrize(("instant", "low"), [(0, "6e054600b9"), (1, "6e057200e5")])
@pytest.mark.parametrize("suffix", ["", ":ver1"])
def test_esrn_alarm_mode_at_both_instants(instant, low, suffix):
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][f"wsilver_products:model_esrn{suffix}"]
    assert case["info"]["time_controls"] == ["alarm"] and not case["info"].get("gaps")
    run = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    for name, first, second, fragment, status in (
        ("alarm:alarm_mode", low, "6e0601f56a", "0177", "set"),
        ("alarm:cancel", "6e05000073", "6e06000074", "0278", "cancelled"),
    ):
        frames = [op for op in run.operations if op.command == name]
        assert [op.payload.hex() for op in frames] == [first, second]
        assert all(op.characteristic == _N1_TX and op.kind is False for op in frames)
        assert frames[1].at_ms - frames[0].at_ms == 307
        assert _feedback(run, name, second, fragment)["richmat_mh_alarm"] == status


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("model", ["egrn", "f2rn"])
def test_wsilver_music_lock_is_absent_from_audio_routes(instant, model):
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][f"wsilver_products:model_{model}"]
    run = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    codes = {op.payload[3] for op in run.operations if op.payload.startswith(b"\x6e\x01")}
    assert {0xD4, 0xD5, 0xD6, 0xD7, 0xD8} <= codes
    assert 0xD9 not in codes
