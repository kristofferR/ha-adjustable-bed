"""ELECTROBED 1.6 W11 vectors and Dec 5 Q1-Q3 layout and reply branches."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Recipe, Route
from scripts.wire_beds.electrobed import Electrobed, build

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_SHORT = ("2800039f09", "3000031f0e", "1800039f06", "2000031ecb", "3800039ecc")
_LONG = ("2800091f0e", "310009cec9", "1600097ec2", "1f0009aec0", "3a0009bf0b")
_BACK = ("ffffffff05000000039701", "ffffffff0500000004d6c3")
_LEGS = ("ffffffff05000000065702", "ffffffff050000000796c2")
_LIFT = ("ffffffff050000000d16c5", "ffffffff050000000e56c4")
_STOP = "ffffffff0500000000d700"
_ALARM = "ffffffff01000213010642000a010101016904"
_REPORT = "ffffffff010004130f0642000a01010101"


def test_receiver_enforces_name_layout_preset_and_release() -> None:
    layout = {"services": {"synthetic": [_FFE1]}}

    def receiver(name: str) -> Recipe | None:
        return build(Route("electrobed", None, "unused", layout, {"ble_device_name": name}))

    assert receiver("QMS2") is None
    recipe = receiver("S3-4 S5-Y")
    assert recipe is not None and isinstance(recipe.bed, Electrobed)
    bed, notify = recipe.bed, Mock()

    def write(frame: str, ms: int = 2400) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="FFE1"):
        bed.respond("subscribe", "other", b"", 0, notify)
    bed.respond("subscribe", _FFE1, b"", 0, notify)
    with pytest.raises(ValueError, match="bootstrap"):
        write("ffffffff03002800039f09", 299)
    with pytest.raises(ValueError, match="bootstrap"):
        write("ffffffff03002800091f0e", 307)
    for ms, frame in _startup(_SHORT, "ffffffff01000111030406052601024a04"):
        write(frame, ms + 7)
    assert notify.call_args_list[0].args == (_FFE1, bytes.fromhex("ffffffff0306000a"))
    with pytest.raises(ValueError, match="unknown control"):
        write("ffffffff05000500e4c74a")  # W3 cycles only.
    with pytest.raises(ValueError, match="anti-snore"):
        write("ffffffff050000f00fd304")
    with pytest.raises(ValueError, match="wrong recall"):
        write("ffffffff050000b10be297")
    with pytest.raises(ValueError, match="checksum"):
        write(_ALARM[:-2] + "05")
    with pytest.raises(ValueError, match="weekday"):
        write("ffffffff01000111030406042601024904")
    write(_BACK[0])
    with pytest.raises(ValueError, match="without D7 00"):
        bed.respond("before", "-", b"", 3400, notify)
    write(_STOP, 3400)
    assert bed.intended("head_stop", "ServiceValidationError", "changed", declared=False) is None
    assert (
        bed.intended(
            "head_stop",
            "ServiceValidationError",
            "Contract Test Bed does not support head movement.",
            declared=True,
        )
        is None
    )
    assert bed.intended("fault:link_loss", "BedNotConnectedError", "", declared=True) is None


def _startup(queries: tuple[str, ...], clock: str) -> list[tuple[int, str]]:
    q = ["ffffffff0300" + query for query in queries]
    return [
        (300, q[0]),
        (500, "ffffffff02000e0b001704"),
        (800, q[1]),
        (1000, clock),
        (1007, "ffffffff050005ff23c728"),
        (1300, q[2]),
        (1500, "ffffffff01000a0b0f2104"),
        (1800, q[3]),
        (2300, q[4]),
    ]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("suffix", "layout", "short"),
    [
        ("", 11, True),
        (":w13", 13, False),
        (":w3", 3, False),
        (":w3_qms2", 3, True),
        (":w3_qms3", 3, True),
        (":w4", 4, True),
    ],
)
def test_electrobed_startup_controls_and_feedback(
    suffix: str, layout: int, short: bool, instant: int
) -> None:
    fixture = wire_store.load(family="electrobed")
    case = fixture["scenarios"]["electrobed" + suffix]
    wire_store.require_full(case)
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    stream = wire_contract.timeline(case, fixture["chars"], instant)
    spec = fixture["capture"]["instants"][instant]
    start = datetime.fromisoformat(spec["utc"]).replace(tzinfo=UTC)

    def clock(at: int) -> str:
        local = (start + timedelta(milliseconds=at)).astimezone(ZoneInfo(spec["zone"]))
        data = bytes.fromhex("ffffffff01000111" + local.strftime("%H%M%S0%u%y%m%d"))
        return (data + sum(data).to_bytes(2, "little")).hex()

    compound = suffix == ":w3_qms2"
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    for op in stream.operations:
        assert op.characteristic == _FFE1
        if op.kind == "notify":
            subscriptions.append((op.command, op.at_ms))
        else:
            assert op.kind is compound
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert info["startup_state"] == {"light_level": 5, "synchro_mode": False}
    assert info["time_controls"] == ["clock", "alarm"]
    assert not any(event[2] == "position" for event in stream.published)
    assert subscriptions == [("connect", 0)] + (
        [] if short else [("reconnect:fault:link_loss", rows["reconnect:fault:link_loss"]["at_ms"])]
    )
    for command, at in subscriptions:
        assert writes[command] == _startup(_SHORT if short else _LONG, clock(at + 1000))
    for command in ("sync_clock", "alarm:readback"):
        assert writes[command] == [(0, clock(rows[command]["at_ms"]))]
    assert writes["alarm:enable"] == [(0, _ALARM)]
    for name in (
        "head_up",
        "head_down",
        "head_stop",
        "feet_up",
        "feet_down",
        "feet_stop",
        "memory_program_1:unconfirmed",
    ):
        assert rows[name]["intended"] and not writes[name]
    for name in ("lights_on", "memory_recall_2", "memory_recall_2:cleared"):
        assert rows[name]["status"] == "no_writes" and not writes[name]
    assert writes["lights_on:from_off"] == [(0, "ffffffff05000001239749")]
    assert writes["memory_recall_1"] == [(0, "ffffffff050000a10a2e97")]
    assert writes["memory_program_1"] == [(0, "ffffffff050000af0a2af7")]
    assert writes["button:program_memory_1"] == [(0, "ffffffff050000a00a2f07")]
    assert writes["memory_program_2"] == writes["memory_save_2"] == [(0, "ffffffff050000b00be307")]
    assert writes["button:program_memory_2"] == [(0, "ffffffff050000bf0be6f7")]
    assert writes["memory_recall_2:saved"] == [(0, "ffffffff050000b10be297")]
    assert writes["preset_tv:saved"] == [(0, "ffffffff05000051052a93")]
    assert writes["preset_zero_g:saved"] == [(0, "ffffffff05000091097a96")]
    if layout == 11:
        assert "button:electrobed_program_anti_snore" not in rows
    else:
        assert writes["preset_anti_snore:saved"] == [(0, "ffffffff050000f10fd294")]
    if compound:
        assert rows["massage_head_up"]["intended"] and "massage_timer_10" not in rows
    else:
        assert writes["massage_timer_cancel"] == [(0, "ffffffff050000001cd6c9")]

    axes = {"back": _BACK, "legs": _LEGS}
    if layout == 11:
        axes["lift"] = _LIFT
        # HA uses a timed move here. The app quick panel sends a press and stops on background.
        assert writes["button:electrobed_rise"] == [(0, _LIFT[0]), (1000, _STOP)]
    if layout in (3, 13):
        axes["lumbar"] = _LIFT
    if layout == 3:
        axes["back_legs"] = ("ffffffff050005002b871e", "ffffffff050005002cc6dc")
    if layout == 13:
        axes["lift"] = ("ffffffff05000000211718", "ffffffff05000000225719")
        axes["tilt"] = ("ffffffff0500000028d71e", "ffffffff050000002916de")
        assert writes["button:electrobed_rise"] == [(0, axes["lift"][0])]
        assert writes["button:electrobed_tilt_backward"] == [(0, axes["tilt"][1])]
    assert {key[6:-5] for key in rows if key.startswith("cover:") and key.endswith("_open")} == set(
        axes
    )
    for axis, (up, down) in axes.items():
        for action, frame in (("open", up), ("close", down)):
            assert writes[f"cover:{axis}_{action}"] == [(0, frame), (1000, _STOP)]
            assert writes[f"stop:{axis}_{action}"] == [(0, frame), (300, _STOP), (307, _STOP)]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        lease = rows[name]
        assert lease["call"]["mode"] == "latched"
        assert lease["call"]["renew_after_ms"] == 800
        assert lease["before_release"] == 1 and lease["ended_ms"] == end
        # STOP sends a fresh command after the interrupted move's cleanup.
        assert writes[name] == [(0, _BACK[1]), (end, _STOP)] + (
            [(end + 7, _STOP)] if name == "lease:stop" else []
        )

    replies = {}
    for n, (at, trigger, kind, uuid, frame, subscription) in enumerate(stream.device, 1):
        if kind != "notify":
            continue
        op = stream.operations[trigger - 1]
        assert (at, uuid, subscription) == (
            op.at_ms + 7,
            _FFE1,
            int(op.command == "reconnect:fault:link_loss"),
        )
        replies[op.command, op.payload.hex()] = frame
        if frame == _REPORT:
            assert [at, n, "state", "electrobed_alarm_time", "06:42"] in stream.published
            assert [at, n, "state", "electrobed_alarm_enabled", True] in stream.published
        if frame == "ffffffff05000002211678":
            assert [at, n, "state", "massage_foot_intensity", 1] in stream.published
        if frame == "ffffffff0100090b011204":
            assert [at, n, "state", "synchro_mode", True] in stream.published
    assert replies["connect", writes["connect"][0][1]] == (
        "ffffffff0306000a" if short else "ffffffff031200aa"
    )
    assert replies["alarm:readback", writes["alarm:readback"][0][1]] == _REPORT
    assert replies["set_synchro_on", "ffffffff0100090b011204"] == "ffffffff0100090b011204"
    if not compound:
        assert replies["massage_foot_up", "ffffffff0500000012570d"] == "ffffffff05000002211678"
    diagnostics = {
        key: value for _, _, kind, key, value in stream.published if kind == "diagnostic"
    }
    assert diagnostics["sleep_timer"] == 30
    assert diagnostics["alarm"] == {
        "enabled": True,
        "time": "06:42",
        "weekdays": [1, 3],
        "mode": 1,
        "massage": True,
        "ring": True,
    }
    if not short:
        loss = rows["fault:link_loss"]
        assert loss["intended"] and loss["elapsed_ms"] == 1000
        assert writes["fault:link_loss"] == [(0, _BACK[0])]
        assert [
            loss["at_ms"] + 300,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in stream.device
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _FFE1]]
        assert replies["reconnect:fault:link_loss", "ffffffff0300310009cec9"] == "ffffffff031200ab"
        assert diagnostics["selected_presets"] == ["memory_1", "memory_2"] + (
            ["tv"] if layout == 3 else []
        )
        assert (
            writes["after_reconnect:tv"]
            == writes["preset_tv:saved" if layout == 3 else "preset_tv"]
        )
        assert writes["after_reconnect:back_up"] == [(0, _BACK[0]), (1000, _STOP)]


async def test_replay_rejects_a_stale_m1_clear_in_place_of_m2_save() -> None:
    fixture = wire_store.load(family="electrobed")
    sid = "electrobed"
    assert await wire_snapshot.replay(fixture, [sid], require_full=True) == {}
    events = fixture["scenarios"][sid]["info"]["device"]
    event = next(row for row in events if row[4] == "ffffffff050000b00be307")
    event[4] = "ffffffff050000af0a2af7"
    failures = await wire_snapshot.replay(fixture, [sid], require_full=True)
    assert "button:program_memory_2" in failures[sid]
