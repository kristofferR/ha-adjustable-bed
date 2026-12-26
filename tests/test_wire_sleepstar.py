"""SleepSpa S9000AI bed controls, reports and release under the CB37 envelope."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.sleepstar import SleepStar, build

FAMILY = "sleepstar"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
PAGE = "2a000005810901ffff00002225124b"
STOP = "aa00000902075a010310300fa5"
HEAD_UP = "aa00000902075a0103103000a5"
HEAD_DOWN = "aa00000902075a0103103001a5"
MOTORS = "aa00000902045ad000a5"
WAKE = "aa000009020f5a160bff000102630002071e0001a5"
SLEEP = "aa000009020f5a150bff636363630001160f0001a5"
AXES = ("head", "feet", "lumbar", "sleepstar_part4", "sleepstar_part5")
type Writes = dict[str, list[tuple[int, str]]]


def _startup(raw: str, wrapped: str) -> list[str]:
    return [
        PAGE,
        raw,
        wrapped,
        "2a0000088100",
        MOTORS,
        "aa00000902045ab000a5",
        "2a0000078100",
        "2a000009810101",
        "aa0000090308000200000001b81b",
        "aa00000902045ac000a5",
    ]


def test_cb37_only_and_held_key_boundaries() -> None:
    _, layout = wire_inputs.case(FAMILY)
    route = Route(FAMILY, None, "any", layout, {"ble_device_name": "SLEEPSTAR"})
    for name in (None, "SLEEPBT"):
        assert build(replace(route, entry_data={"ble_device_name": name})) is None
    assert build(replace(route, layout={"services": {SERVICE: [RX], "other": [TX]}})) is None
    for props in ({"*": ["write", "notify"]}, {"*": ["write-without-response", "notify"], TX: []}):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, SleepStar)
    bed, notify = recipe.bed, Mock()

    def write(frame: str, ms: int = 0) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="subscribed"):
        write(PAGE)
    bed.respond("subscribe", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write(HEAD_UP)
    # The local July 16, 13:45:30 +02 clock pair in the independent tests.
    for frame in _startup("aa00000301081a0710040d2d1e02", "aa000009020b5a14074a0710040d2d1ea5"):
        write(frame)
    assert notify.call_count == 2
    for bad in ("5a0103103001a5", "aa00000902065a0103103001a5", "aa00000903075a0103103001a5"):
        with pytest.raises(ValueError, match="tunnel"):
            write(bad)
    with pytest.raises(ValueError, match="target"):
        write("aa00000902075af003073200a5")
    with pytest.raises(ValueError, match="extended"):
        write("aa00000902085ae00411030200a5")
    write(HEAD_UP)
    write(PAGE)
    with pytest.raises(ValueError, match="before STOP"):
        write(HEAD_DOWN)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 100, notify)
    write(HEAD_UP, 107)
    notify.assert_called_with(RX, bytes.fromhex(_positions("0b141e28323c46")))
    write(STOP, 114)
    # Store, change zone 0, then recall the retained pose.
    save = "aa00000902075a0103103094a5"
    write(save, 120)
    with pytest.raises(ValueError, match="Incomplete"):
        bed.respond("before", "-", b"", 130, notify)
    for step in range(1, 55):
        write(save, 120 + step * 107)
    write("aa00000902075af003003200a5", 6100)
    notify.assert_called_with(RX, bytes.fromhex(_positions("32141e28323c46")))
    for step in range(3):
        write("aa00000902075a010310301aa5", 6200 + step * 107)
    write(STOP, 6521)
    notify.assert_called_with(RX, bytes.fromhex(_positions("0b141e28323c46")))
    assert not bed.intended(
        "alarm:same_time",
        "ServiceValidationError",
        "The sleep and wake-up alarms can't both be on at the same time. Choose a different time.",
        declared=True,
    )


def _repeated(frame: str, count: int, *releases: int) -> list[tuple[int, str]]:
    return [(i * 107, frame) for i in range(count)] + [(ms, STOP) for ms in releases]


@pytest.mark.parametrize("instant", [0, 1])
def test_tunneled_controls_and_loss(instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][FAMILY]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == ["alarm"]
    assert info["setup"]["gatt"]["services"] == [[SERVICE, [TX, RX]]]
    assert info["no_lease"] == "Controller declares no renewable hold"
    assert not delta.get("interrupted_writes", info.get("interrupted_writes"))
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == RX
            subscriptions.append(op.command)
        else:
            assert op.characteristic == TX and op.kind is False
            writes[op.command].append(
                (op.at_ms - rows[op.command].get("at_ms", 0), op.payload.hex())
            )
    reconnect = "reconnect:fault:link_loss"
    assert subscriptions == ["connect", reconnect]
    point = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(point["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(point["zone"]))
    )
    enabled = {
        "alarm:sleep": SLEEP,
        "alarm:wake": WAKE,
        "alarm:anti_snore": "aa000009020f5a150bff040063630003160f0001a5",
    }
    for name in (*subscriptions, *enabled):
        local = start + timedelta(milliseconds=rows[name]["at_ms"])
        fields = bytes(
            (
                local.year - 2000,
                local.month,
                local.day,
                local.isoweekday(),
                local.hour,
                local.minute,
                local.second,
            )
        ).hex()
        # The Star clock's year has 2000 taken off twice: 4A for 2026.
        wrapped = f"aa000009020b5a14074a{fields[2:]}a5"
        if name in subscriptions:
            raw = f"aa0000030108{fields}{('00', '05')[instant]}"
            assert writes[name] == [
                (i * 107, frame) for i, frame in enumerate(_startup(raw, wrapped))
            ]
            assert next(op for op in trace.operations if op.command == name).kind == "notify"
        else:
            alarm = enabled[name]
            assert writes[name] == [(0, wrapped), (107, alarm), (214, alarm)]
    assert writes["background"] == [(12722, PAGE)]
    assert writes["alarm:reported_off"] == _repeated(
        "aa000009020f5a160bff006303630003071e0000a5", 2
    )
    assert writes["alarm:wake_off"] == _repeated("aa000009020f5a160bff000102630002071e0000a5", 2)
    assert {name for name, row in rows.items() if row.get("intended")} == {
        "fault:link_loss",
        "alarm:same_time",
    }
    assert (
        rows["alarm:same_time"]["error"] == "ServiceValidationError"
        and "alarm:same_time" not in writes
    )
    for end, ms, count, stops in (("expire", 550, 6, (550,)), ("stop", 250, 3, (250, 257))):
        row = rows[f"lease:{end}"]
        assert (row["call"]["mode"], row["ended_ms"], row["before_release"]) == (
            "finite_probe",
            ms,
            count,
        )
        assert writes[f"lease:{end}"] == _repeated(HEAD_UP, count, *stops)
    fault = rows["fault:link_loss"]
    assert writes["fault:link_loss"] == _repeated("aa00000902075a0103103003a5", 2)
    assert trace.device[-7] == [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert (fault["elapsed_ms"], fault["error"]) == (214, "BedNotConnectedError")
    assert rows[reconnect]["handles"] == [[258, TX], [259, RX]]
    assert writes["after_reconnect:head"] == _repeated(HEAD_DOWN, 10, 970)
    assert writes["after_reconnect:read"] == writes["read_positions"] == [(0, MOTORS)]
    _check_motion(writes)
    _check_lights_sonic_and_audio(writes)
    _check_notifications(trace)


def _check_motion(writes: Writes) -> None:
    for zone, (axis, up) in enumerate(zip(AXES, (0, 2, 4, 8, 10), strict=True)):
        assert writes[f"position_{axis}_50"] == [(0, f"aa00000902075af003{zone:02x}3200a5")]
        for direction, key in (("open", up), ("close", up + 1)):
            frame = f"aa00000902075a01031030{key:02x}a5"
            assert writes[f"cover:{axis}_{direction}"] == _repeated(frame, 10, 970)
            assert writes[f"stop:{axis}_{direction}"] == _repeated(frame, 3, 321, 328)
        assert writes[f"cover:{axis}_stop"] == [(0, STOP)]
    assert writes["preset_both_up"] == _repeated("aa00000902075a010310300ca5", 10, 970)
    assert writes["neck_down"] == _repeated("aa00000902075a0103103009a5", 10, 977)
    assert writes["stop_all"] == [(0, STOP)]
    for name, key in {
        "preset_flat": "10",
        "preset_tv": "11",
        "preset_zero_g": "13",
        "preset_anti_snore": "16",
        "preset_lounge": "17",
        "memory_recall_1": "1a",
        "memory_recall_2": "1b",
    }.items():
        assert writes[name] == _repeated(f"aa00000902075a01031030{key}a5", 3, 321)
    for name, key in {
        "button:sleepstar_save_tv": "92",
        "button:sleepstar_save_zero_g": "90",
        "button:sleepstar_save_lounge": "91",
        "button:sleepstar_reset_memory": "96",
        "memory_program_1": "94",
        "memory_program_2": "95",
    }.items():
        assert writes[name] == _repeated(f"aa00000902075a01031030{key}a5", 55)


def _check_lights_sonic_and_audio(writes: Writes) -> None:
    for name, key in {"on": "73", "off": "74"}.items():
        assert writes[f"lights_{name}"] == _repeated(f"aa00000902075a01031030{key}a5", 2, 214)
    assert writes["light_level_0"] == writes["lights_off"]
    for prefix, key in (
        ("light_level", "00"),
        ("massage_head", "0f"),
        ("massage_foot", "10"),
        ("massage_all", "11"),
    ):
        for level in range(1 if key == "00" else 0, 7):
            second = level if key == "11" else 0
            assert writes[f"{prefix}_{level}"] == _repeated(
                f"aa00000902085ae004{key}0{level}0{second}00a5", 2, 214
            )
    for level in range(1, 8):
        # Color mode and STOP first, because a light in white mode takes no color.
        color = _repeated(f"aa00000902085ae004010{level}0000a5", 2, 214)
        mode = _repeated("aa00000902075a010310308aa5", 1, 107)
        assert writes[f"select:sleepstar_light_color={level}"] == [
            *mode, *((at + 214, frame) for at, frame in color)
        ]
    for frequency, value in ((30, "05"), (40, "09"), (50, "0d")):
        assert writes[f"select:sleepstar_massage_frequency={frequency}"] == _repeated(
            f"aa00000902085ae00409{value}0000a5", 2, 214
        )
    assert writes["massage_mode_step"] == _repeated("aa00000902085ae00408000000a5", 2, 214)
    for i, name in enumerate(
        ("massage_off", "massage_timer_10", "massage_timer_20", "massage_timer_30")
    ):
        assert writes[name] == _repeated(f"aa00000902085ae0040b0{i}0000a5", 2, 214)
    for name, key in {
        "previous_track": "18",
        "play_pause": "1a",
        "next_track": "19",
        "volume_up": "16",
        "volume_down": "17",
    }.items():
        count = 1 if name.startswith("volume") else 2
        assert writes[f"button:sleepstar_{name}"] == _repeated(
            f"aa00000902075a01031040{key}a5", count, count * 107
        )
    for option, key in {
        "sonic_mode=massage": "12",
        "sonic_mode=music": "13",
        "noise_sound=off": "23",
        "noise_sound=white": "20",
        "noise_sound=pink": "21",
        "noise_sound=brown": "22",
    }.items():
        assert writes[f"select:sleepstar_{option}"] == _repeated(
            f"aa00000902075a01031040{key}a5", 2, 214
        )
    for name, key in {
        "classical": "33",
        "jazz": "3a",
        "pop": "32",
        "rock": "34",
        "relax": "3b",
        "game": "3c",
    }.items():
        assert writes[f"select:sleepstar_sound_preset={name}"] == _repeated(
            f"aa00000902075a01031040{key}a5", 2
        )
    for level in (1, 5):
        assert writes[f"number:sleepstar_noise_volume={level}"] == _repeated(
            f"aa00000902085ae0040a0{level}0000a5", 2, 214
        )
    assert writes["button:sleepstar_reset_sound"] == _repeated("aa00000902075a0103104035a5", 2)
    assert writes["switch:sleepstar_usb_music=on"] == _repeated(
        "aa00000902075a0103105003a5", 2, 214
    )
    assert writes["switch:sleepstar_usb_music=off"] == _repeated("aa00000902075a0103104031a5", 2)


def _positions(fields: str) -> str:
    """A position report in the box's own envelope."""
    return f"2a0000090212a50d0000{fields}" + "00" * 7


def _check_notifications(trace: wire_contract.Timeline) -> None:
    assert trace.device[0][4] == _positions("0a141e28323c46")
    assert trace.device[1][4] == "2a0000090219a50c16ff040163630001160f0000ff006303630003071e0000"
    assert trace.device[-5][4] == "2a0000090219a50c16ff636363630001160f0001ff000102630002071e0001"
    assert trace.device[-6][4] == trace.device[-8][4]
    assert trace.device[-1][4] == trace.device[-2][4]
    previous = {}
    movement = set()
    for index, (ms, trigger, kind, uuid, payload, subscription) in enumerate(trace.device, 1):
        if kind == "disconnect":
            continue
        op = trace.operations[trigger - 1]
        assert (
            ms == op.at_ms + 7 and uuid == RX and subscription == int(index > len(trace.device) - 6)
        )
        repeated = index > 1 and trace.device[index - 2][4] == payload
        if repeated and ms - trace.device[index - 2][0] < 200:
            continue  # The app ignores an identical report too.
        states = {
            key: value
            for at, event, _, key, value in trace.published
            if at == ms and event == index
        }
        if payload.startswith("2a0000090219a50c"):
            assert op.payload.hex() == "aa00000902045ac000a5"
            assert states["sleepstar_alarm_response"] == payload[12:]
            assert (
                states["sleepstar_sleep_alarm"]
                is states["sleepstar_wake_up_alarm"]
                is bool(subscription)
            )
            assert states["sleepstar_sleep_alarm_time"] == "22:15"
            assert states["sleepstar_sleep_alarm_wake_action"] == (
                "none" if subscription else "anti_snore"
            )
            assert states["sleepstar_wake_up_alarm_time"] == "07:30"
            assert states["sleepstar_wake_up_alarm_wake_action"] == "flat"
            continue
        assert payload.startswith("2a0000090212")
        raw = bytes.fromhex(payload[12:])
        assert op.payload != bytes.fromhex(STOP)
        assert raw[:4] == b"\xa5\x0d\x00\x00"
        positions = {axis: raw[offset] for axis, offset in zip(AXES, (4, 6, 8, 10, 5), strict=True)}
        assert states["sleepstar_positions"] == positions
        assert states["sleepstar_part6_position"] == 40
        assert all(states[axis] == float(value) for axis, value in positions.items())
        if op.payload[7] == 0xF0:
            assert positions[AXES[op.payload[9]]] == 50
        elif op.payload[7] == 1 and op.payload[11] < 15:
            key = op.payload[11]
            changed = {
                axis: positions[axis] - previous[axis]
                for axis in AXES
                if positions[axis] != previous[axis]
            }
            axes = AXES[:2] if key == 12 else (AXES[(0, 2, 4, 8, 10).index(key & ~1)],)
            assert changed == dict.fromkeys(axes, -1 if key % 2 else 1)
            movement.add(op.command)
        previous = positions
    assert {
        "lease:expire",
        "lease:stop",
        "fault:link_loss",
        "after_reconnect:head",
        "preset_both_up",
    } <= movement
    assert all(
        f"cover:{axis}_{direction}" in movement for axis in AXES for direction in ("open", "close")
    )
    assert [value for *_, key, value in trace.published if key == "sleepstar_usb_music"] == [
        True,
        False,
    ]
    assert [value for *_, key, value in trace.published if key == "sleepstar_light_color"] == list(
        "1234567"
    )
    assert [value for *_, key, value in trace.published if key == "sleepstar_wake_up_alarm"] == [
        False,
        False,
        True,
        True,
        False,
    ]


async def test_stale_motion_and_pre_disconnect_alarms_fail_replay() -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert await wire_snapshot.replay(snapshot, [FAMILY], require_full=True) == {}
    events = snapshot["scenarios"][FAMILY]["info"]["device"]
    fresh = events[3][4]
    events[3][4] = events[2][4]
    failure = await wire_snapshot.replay(snapshot, [FAMILY])
    assert "published" in failure[FAMILY]
    events[3][4] = fresh
    events[-5][4] = events[1][4]
    failure = await wire_snapshot.replay(snapshot, [FAMILY])
    # The stale report clears the conflict, admitting a 221 ms clock + on pair.
    end = snapshot["scenarios"][FAMILY]["info"]["plan_end_ms"]
    assert failure[FAMILY] == f"plan_end_ms: {end + 221} != {end}"
