"""TrueMotion 2.7.9 P1 single and right-side split editors at both instants."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.truemotion import TrueMotion, build

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_TX = "0000fffa-0000-1000-8000-00805f9b34fb"
_RX = "0000fffb-0000-1000-8000-00805f9b34fb"
_STOP = b"AT+CTRL=BOTH STOP\r\n"
_VERSION = b"AT+GETSYSTEM=VERSION\r\n"
_RECONNECT = "reconnect:fault:link_loss"
_CASES = [
    ("truemotion", "SUTA-M510", None),
    *(
        (f"truemotion:{m}", "SUTA-" + m, None)
        for m in ("B202", "B205", "B206A", "B207", "B301", "B402", "B603", "B903")
    ),
    ("truemotion:split:B202D", "SUTA-B202D", "B202"),
    ("truemotion:split:B205", "SUTA-B205", "B206"),
    ("truemotion:split:B604", "SUTA-B604", "B206A"),
]
type Writes = dict[str, list[tuple[int, bytes]]]


def test_fff0_last_roles_model_gates_and_release() -> None:
    scenario, layout = wire_inputs.case("truemotion:B202")
    layout["services"][_SERVICE] = ["early", _TX, _RX, "last"]
    layout["properties"].update(
        {"early": ["write", "notify"], _TX: ["write"], "last": ["indicate"]}
    )
    layout["services"]["other"] = ["early"]
    route = Route("truemotion", None, "renamed", layout, scenario.entry_data)
    assert build(replace(route, bed_type="suta")) is None
    assert build(replace(route, entry_data={"ble_device_name": "SUTA‑B604"})) is None
    assert build(replace(route, receiver_options={"split_editor": "B603"})) is None
    assert build(replace(route, layout={"services": {"other": [_TX, _RX]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, TrueMotion)
    bed = recipe.bed
    notify = Mock()

    def write(frame: bytes) -> None:
        bed.respond("write", _TX, frame, 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_VERSION)
    for rx in ("early", "last"):
        with pytest.raises(ValueError, match="subscription"):
            bed.respond("subscribe", rx, b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="FFF0"):
        bed.respond("write", "early", _VERSION, 0, notify)
    write(b"AT+MASS=BOTH HEAD LV00\r\n")
    for frame in (
        b"AT+MASS=BOTH FOOT LV00\r\n",
        b"AT+CTRL=RIGHT BACK UP\r\n",
        b"AT+CTRL=BOTH T/L UP\r\n",
        b"AT+MODE=BOTH M8\r\n",
        b"AT+GA\r\n",
        b"AT+SETLOCK=ON\r\n",
        b"AT+CTRL=BOTH BACK UP\n",
    ):
        with pytest.raises(ValueError):
            write(frame)
    write(b"AT+CTRL=BOTH BACK UP\r\n")
    write(_STOP)
    write(_STOP)
    with pytest.raises(ValueError, match="before release"):
        write(b"AT+CTRL=BOTH FOOT DOWN\r\n")
    with pytest.raises(ValueError, match="three release"):
        bed.respond("before", "-", b"", 300, notify)
    write(_STOP)
    bed.respond("before", "-", b"", 400, notify)
    notify.assert_not_called()
    error = "ServiceValidationError"
    detail = "This trueMotion layout does not offer the {} control or the requested duration."
    assert bed.intended("head_up", error, detail.format("head_up"), declared=False)
    assert not bed.intended("head_up", error, detail.format("head_up"), declared=True)
    assert not bed.intended("head_up", error, detail.format("head_down"), declared=False)
    assert not bed.intended("back_up", error, detail.format("back_up"), declared=False)
    assert not bed.intended("lights_on", error, detail.format("light"), declared=False)


def _burst(data: bytes, at: int = 100, count: int = 3) -> list[tuple[int, bytes]]:
    return [(at + 100 * i, data) for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("sid", "name", "split_editor"), _CASES)
def test_editor_commands(sid: str, name: str, split_editor: str | None, instant: int) -> None:
    snapshot = wire_store.load(family="truemotion")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert not info["time_controls"] and not info.get("interrupted_writes")
    split = split_editor is not None
    model = split_editor or ("B206" if name == "SUTA-B205" else name[5:])
    scenario, _ = wire_inputs.case(sid)
    assert info["setup"]["pair_primary"] == (name if split else None)
    assert info["setup"]["entry_data"]["ble_device_name"] == ("SUTA-B202D-right" if split else name)
    assert scenario.receiver_options.get("split_editor") == split_editor
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX
            subscriptions.append(op.command)
        else:
            assert op.characteristic == _TX and op.kind is False
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload))
    assert subscriptions == (["connect", _RECONNECT] if model == "M510" else ["connect"])
    missing = set()
    if model not in ("B603", "B903"):
        missing.update(("head_up", "head_down"))
    else:
        missing.add("preset_anti_snore")
    if model in ("B301", "B402"):
        missing.update(f"{k}_{d}" for k in ("back", "legs", "feet") for d in ("up", "down"))
        missing.update(
            ("preset_zero_g", "preset_anti_snore", "memory_recall_1", "memory_program_1")
        )
        if model == "B402":
            missing.update(("preset_flat", "preset_tv"))
        else:
            assert writes["preset_tv"] == [(0, b"AT+MODE=BOTH TV\r\n")]
    else:
        assert writes["memory_recall_1"] == [(0, b"AT+MODE=BOTH M1\r\n")]
        assert writes["memory_program_1"] == _burst(
            b"AT+SETMODE=BOTH M1\r\n", 3100, 2 if split else 3
        )
        assert writes["button:truemotion_beep"] == [(0, b"AT+ENABLE=BEEP\r\n")]
    if model in ("B202", "B903"):
        assert writes["lights_on"] == _burst(b"AT+ENABLE=LIGHT\r\n")
        assert writes["lights_off"] == _burst(b"AT+DISABLE=LIGHT\r\n")
    else:
        missing.update(("lights_on", "lights_off"))
    if model == "B207":
        assert writes["switch:truemotion_lock=on"] == _burst(b"AT+SETLOCK=ON\r\n")
        assert writes["switch:truemotion_lock=off"] == _burst(b"AT+SETLOCK=OFF\r\n")
    if split and model == "B206A":
        missing.add("probe:inactive_level")
    for probe in missing:
        assert rows[probe]["error"] == "ServiceValidationError" and not rows[probe]["writes"]
    assert {k for k, row in rows.items() if row.get("intended")} == (
        missing | ({"fault:link_loss"} if model == "M510" else set())
    )
    _check_motion(model, rows, writes)
    _check_massage(model, split, writes)
    if split:
        assert "button:truemotion_version" not in rows
        assert not trace.device and not trace.published
    else:
        _check_version(trace, rows, writes, model)


def _check_motion(model: str, rows: dict, writes: Writes) -> None:
    axes = {"back": ("BACK", 150), "legs": ("FOOT", 150), "combined": ("TWO", 150)}
    if model in ("B301", "B402"):
        axes = {"combined": ("TWO", 100)}
    if model in ("B603", "B903"):
        axes.update(head=("HEAD", 100), tl=("T/L", 100 if model == "B603" else 150))
        if model == "B903":
            del axes["combined"]
    assert {key for key in writes if key.startswith("hold_")} == {
        f"hold_{axis}_{direction}" for axis in axes for direction in ("up", "down")
    }
    for axis, (token, tick) in axes.items():
        for direction, action in (("up", "open"), ("down", "close")):
            frame = f"AT+CTRL=BOTH {token} {direction.upper()}\r\n".encode()
            assert writes[f"cover:{axis}_{action}"] == [(0, frame), *_burst(_STOP, 107)]
            assert writes[f"hold_{axis}_{direction}"] == [
                *((t, frame) for t in range(tick, 1001, tick)),
                *_burst(_STOP, 1107 if tick == 100 else 1100),
            ]
    dedicated = model in ("M510", "B202", "B206A", "B603")
    large = [
        (0, _STOP),
        (150, b"AT+MASS=BOTH HEAD DT00\r\n"),
        (200, b"AT+MASS=BOTH FOOT DT00\r\n"),
        (250, b"AT+MASS=BOTH HEAD DT00\r\n"),
        (300, b"AT+MASS=BOTH FOOT DT00\r\n"),
    ]
    assert writes["stop_all"] == (large if dedicated else _burst(_STOP))
    axis = "tl" if "tl" in axes else next(iter(axes))
    token, tick = axes[axis]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert row["call"]["move"]["args"] == [f"{axis}_up", 30000]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        # Binary64 clock ordering admits the coincident tick on B402 and B603.
        count = 19 if model == "B301" and name == "lease:expire" else end // tick
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        release = max(end, count * tick + 7)
        assert writes[name] == [
            *((i * tick, f"AT+CTRL=BOTH {token} UP\r\n".encode()) for i in range(1, count + 1)),
            *_burst(_STOP, release + 100),
            *((release + 307 + t, p) for t, p in large if name == "lease:stop" and dedicated),
        ]


def _check_massage(model: str, split: bool, writes: Writes) -> None:
    if model not in ("B202", "B206A", "B603", "B903", "M510"):
        assert "button:truemotion_level" not in writes
        return
    head, foot = b"AT+MASS=BOTH HEAD ", b"AT+MASS=BOTH FOOT "
    for zone, prefix in (("head", head), ("foot", foot)):
        assert writes[f"button:truemotion_timer_{zone}"] == _burst(prefix + b"DT20\r\n")
    level = writes["button:truemotion_level"]
    if model in ("B202", "B603"):
        delay = 107 if model == "B202" else 150
        assert level == sorted(_burst(head + b"LV10\r\n") + _burst(foot + b"LV10\r\n", delay))
        if model == "B202":
            assert writes["massage:timers_off"] == sorted(
                _burst(head + b"LV10\r\n") + _burst(foot + b"DT00\r\n", 107)
            )
        else:
            assert writes["massage:foot_after_wrap"] == [
                frame
                for i, code in enumerate(("DT20", "DT33", "DT50", "DT00", "DT20", "LV00"))
                for frame in _burst(foot + code.encode() + b"\r\n", 100 + 307 * i)
            ]
    else:
        assert level == [(0, head + b"LV10\r\n"), (150, foot + b"LV10\r\n")]
        if model == "B206A" and not split:
            assert writes["massage:wrap_level"][-2:] == [
                (1392, head + b"LV00\r\n"),
                (1542, foot + b"LV00\r\n"),
            ]


def _check_version(trace: wire_contract.Timeline, rows: dict, writes: Writes, model: str) -> None:
    expected = []
    published = []
    assert writes["button:truemotion_version"] == [(0, _VERSION)]
    if model == "M510":
        fault = rows["fault:link_loss"]
        assert writes["fault:link_loss"] == [
            (150, b"AT+CTRL=BOTH BACK DOWN\r\n"),
            (300, b"AT+CTRL=BOTH BACK DOWN\r\n"),
        ]
        assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 450
        assert rows[_RECONNECT]["handles"] == [[258, _TX], [259, _RX]]
        assert writes["after_reconnect:version"] == [(0, _VERSION)]
    for i, op in enumerate(trace.operations, 1):
        if op.command == _RECONNECT:
            expected.append(
                [
                    rows["fault:link_loss"]["at_ms"] + 375,
                    "before:fault:link_loss",
                    "disconnect",
                    "-",
                    "",
                    "link_loss",
                ]
            )
            published.append([op.at_ms, len(expected), "state", "truemotion_firmware", "2.3"])
        elif op.payload == _VERSION:
            subscription = int(op.command == "after_reconnect:version")
            expected.extend(
                [op.at_ms + 7, i, "notify", _RX, part.hex(), subscription]
                for part in (b"+OK:Ver", b"sion=2.3\r\n")
            )
            published.append([op.at_ms + 7, len(expected), "state", "truemotion_firmware", "2.3"])
    assert trace.device == expected
    assert trace.published == published


async def test_replay_detects_changed_firmware_fragment() -> None:
    data = wire_store.load(family="truemotion")
    sid = "truemotion"
    assert await wire_snapshot.replay(data, [sid], require_full=True) == {}
    data["scenarios"][sid]["info"]["device"][1][4] = b"sion=2.4\r\n".hex()
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("published at 0") and "truemotion_firmware" in failures[sid]
