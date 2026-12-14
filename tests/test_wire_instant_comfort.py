"""Instant Comfort A59. PF4 timer cancellation and P2 main/lumbar control."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.instant_comfort import FourChannelAir, Malouf, build
from tests.instant_comfort_vectors import FROZEN_FRAMES, MALOUF

_BASE = "instant_comfort"
_AIR = "instant_comfort:anm5:four"
_BASE_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe2-0000-1000-8000-00805f9b34fb"
_RECONNECT = "reconnect:fault:link_loss"
_SELECT = b"C>TPCH>0\n"
_QUERY = b"R>SP\n"
_STOP = b"C>STOPN\n"
_CHANNELS = (
    "personal_comfort_left_firmness",
    "instant_comfort_left_lumbar_firmness",
    "personal_comfort_right_firmness",
    "instant_comfort_right_lumbar_firmness",
)
_ADJUSTMENT = "personal_comfort_adjustment"

type Writes = dict[str, list[tuple[int, bytes]]]


def _capture(sid: str, instant: int) -> tuple[wire_store.Snapshot, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family="instant_comfort")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    assert case["info"]["time_controls"] == []
    delta = case["info"]["second"]["commands"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], delta))
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Writes = {name: [] for name in commands}
    for op in stream.operations:
        start = commands[op.command]["at_ms"]
        if sid == _AIR and op.kind == "notify":
            assert (
                op.command in ("connect", _RECONNECT)
                and op.at_ms == start
                and op.characteristic == _NOTIFY
            )
            continue
        assert op.kind is True
        assert op.characteristic == (_BASE_WRITE if sid == _BASE else _WRITE)
        writes[op.command].append((op.at_ms - start, op.payload))
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["status"] == "error"
    assert [
        fault["at_ms"] + 60,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device
    return commands, stream, writes


@pytest.mark.parametrize("instant", [0, 1])
def test_pf4_actions_refresh_and_fault_recovery(instant: int) -> None:
    commands, stream, writes = _capture(_BASE, instant)
    # The write-only base clears local light state on loss. No device reported it.
    assert len(stream.device) == 1
    assert stream.published == [[stream.device[0][0], 1, "state", "under_bed_lights_on", None]]
    # All twenty reachable or conditionally reachable P4 actions. The base
    # receives no target-side bits, even for commands gated by a peer.
    aliases = {
        "zero_g": "preset_zero_g",
        "flat": "preset_flat",
        "anti_snore": "preset_anti_snore",
        "memory_1": "memory_recall_1",
        "memory_2": "memory_recall_2",
        "save_1": "memory_program_1",
        "save_2": "memory_program_2",
        "light_toggle": "lights_toggle",
        "massage_off": "massage_off",
    }
    for key, literal in MALOUF.items():
        frame = bytes.fromhex(literal)
        if key.startswith(("head_", "feet_", "pillow_")):
            assert (
                writes[key] == writes["hold_" + key] == [(at, frame) for at in range(0, 1000, 200)]
            )
        else:
            name = aliases.get(key, "button:personal_comfort_" + key)
            assert writes[name] == [(0, frame)]
    assert {op.payload.hex() for op in stream.operations} == FROZEN_FRAMES["malouf"]
    for axis, motor in (("back", "head"), ("legs", "feet"), ("pillow", "pillow")):
        for action, direction in (("open", "up"), ("close", "down")):
            key = f"{axis}_{direction}"
            assert commands[f"cover:{axis}_{action}"]["as"] == key
            assert writes[key] == writes[f"{motor}_{direction}"]
            assert writes[f"stop:{axis}_{action}"] == writes[key][:2]
        assert not writes[f"{axis}_stop"] and not writes[f"{motor}_stop"]
    for alias, key in (
        ("massage_foot_toggle", "massage_foot"),
        ("massage_head_toggle", "massage_head"),
        ("massage_mode_step", "massage_mode"),
    ):
        assert writes[alias] == writes["button:personal_comfort_" + key]
    assert writes["stop_all"] == []
    assert {key for key, row in commands.items() if row.get("intended")} == {
        "lumbar_up",
        "lumbar_down",
        "lights_on",
        "lights_off",
        "massage_toggle",
        "fault:link_loss",
    }
    head = bytes.fromhex("6e01002493")  # V11
    for end, deadline, count in (("expire", 2000, 11), ("stop", 1375, 7)):
        name = "lease:" + end
        row = commands[name]
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream",
            1200,
            800,
        )
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert writes[name] == [(200 * i, head) for i in range(count)]
    assert writes["fault:link_loss"] == [(0, head)]
    assert commands["fault:link_loss"]["elapsed_ms"] == 200
    assert commands[_RECONNECT]["handles"] == [[258, _BASE_WRITE]]
    assert writes["after_reconnect:feet_down"] == [
        (at, bytes.fromhex("6e01002796")) for at in range(0, 1000, 200)
    ]  # V12


def test_base_rejects_dormant_keys_and_a_changed_held_key() -> None:
    bed, notify = Malouf(), Mock()
    for frame in ("6e010041b0", "6e010042b1", "6e01006edd", "6e01012494", "6e01002492"):
        with pytest.raises(ValueError, match="PF4"):
            bed.respond("write", _BASE_WRITE, bytes.fromhex(frame), 0, notify)
    up = bytes.fromhex("6e01002493")
    bed.respond("write", _BASE_WRITE, up, 0, notify)
    with pytest.raises(ValueError, match="same PF4 key"):
        bed.respond("write", _BASE_WRITE, bytes.fromhex("6e01002594"), 200, notify)
    with pytest.raises(ValueError, match="200 ms"):
        bed.respond("write", _BASE_WRITE, up, 199, notify)
    bed.respond("write", _BASE_WRITE, up, 200, notify)
    notify.assert_not_called()
    reason = "The selected bed does not support discrete light control."
    assert bed.intended("lights_off", "ServiceValidationError", reason, declared=False)
    assert not bed.intended("lights_off", "ServiceValidationError", reason, declared=True)
    assert not bed.intended("lights_off", "ServiceValidationError", "other", declared=False)
    assert not bed.intended("lights_toggle", "ServiceValidationError", reason, declared=False)


@pytest.mark.parametrize("instant", [0, 1])
def test_air_selection_channel_targets_and_finite_stop(instant: int) -> None:
    commands, stream, writes = _capture(_AIR, instant)
    assert [op.command for op in stream.operations if op.kind == "notify"] == [
        "connect",
        _RECONNECT,
    ]
    assert commands[_RECONNECT]["handles"] == [[258, _WRITE], [259, _NOTIFY]]
    assert writes["connect"] == writes[_RECONNECT] == [(0, _SELECT), (207, _SELECT), (414, _QUERY)]
    assert (
        writes["stop_all"]
        == writes["after_reconnect:stop"]
        == [(0, _STOP), (507, _SELECT), (714, _SELECT), (921, _QUERY)]
    )
    # A59 V06–V08 and every main/lumbar endpoint in the app's own vector file.
    assert FROZEN_FRAMES["anm5"] <= {
        op.payload.hex() for op in stream.operations if op.kind is True
    }
    for channel, key in enumerate(_CHANNELS):
        for target, mbar in ((5, 0), (50, 66)):
            assert writes[f"number:{key}={target}"] == [
                (0, f"C>SETP>{channel}>{mbar}\n".encode()),
                (507, _QUERY),
                (1014, _QUERY),
            ]

    # Expiry interrupts polling. The next attempt gets idle, skips the already
    # achieved main target and sends STOP while the lumbar target is in flight.
    for end, deadline in (("expire", 700), ("stop", 200)):
        row = commands["lease:" + end]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, 2)
    assert writes["lease:expire"] == [(0, b"C>SETP>0>22\n"), (507, _QUERY)]
    assert writes["lease:stop"] == [(0, _QUERY), (7, b"C>SETP>1>44\n"), (200, _STOP)]
    for name, main, lumbar in (
        ("both:left", b"C>SETP>0>44\n", b"C>SETP>1>22\n"),
        ("both:right", b"C>SETP>2>36\n", b"C>SETP>3>51\n"),
        ("after_reconnect:right", b"C>SETP>2>66\n", b"C>SETP>3>66\n"),
    ):
        assert writes[name] == [
            (0, main),
            (507, _QUERY),
            (1014, _QUERY),
            (1021, lumbar),
            (1528, _QUERY),
            (2035, _QUERY),
        ]
    assert commands["both:unchanged"]["call"] == commands["both:left"]["call"]
    assert commands["both:unchanged"]["status"] == "no_writes" and not writes["both:unchanged"]
    assert writes["fault:link_loss"] == [(0, b"C>SETP>2>0\n")]
    assert commands["fault:link_loss"]["elapsed_ms"] == 507
    assert {key for key, row in commands.items() if row.get("intended")} == {
        "probe:wrong_layout",
        "fault:link_loss",
    }
    denied = commands["probe:wrong_layout"]
    assert denied["error"] == "ServiceValidationError" and not writes["probe:wrong_layout"]
    assert denied["call"] == commands["after_reconnect:right"]["call"]
    assert commands["after_reconnect:right"]["status"] == "ok"


@pytest.mark.parametrize("instant", [0, 1])
def test_air_only_idle_reports_publish_pressure_and_release_the_next_channel(instant: int) -> None:
    _, stream, _ = _capture(_AIR, instant)
    replies: dict[str, list[bytes]] = {}
    triggers = []
    subscription = 0
    for ordinal, (at, source, kind, uuid, frame, index) in enumerate(stream.device, 1):
        publications = [row for row in stream.published if row[1] == ordinal]
        assert all(row[0] == at and row[2] == "state" for row in publications)
        state = {row[3]: row[4] for row in publications}
        assert len(publications) == len(state)
        if kind == "disconnect":
            assert state == dict.fromkeys((*_CHANNELS, _ADJUSTMENT))
            subscription += 1
            continue
        op = stream.operations[source - 1]
        assert (at, kind, uuid, index) == (op.at_ms + 7, "notify", _NOTIFY, subscription)
        triggers.append(source)
        report = bytes.fromhex(frame)
        replies.setdefault(op.command, []).append(report)
        if op.command == _RECONNECT:
            assert report == b"RET>SP>0000000042"
            assert state == {_CHANNELS[0]: None, _CHANNELS[2]: None, _ADJUSTMENT: "idle"}
            continue
        assert report.startswith(b"RBD>SP>")
        unused, status, reserved, *pressures = bytes.fromhex(report[7:].decode())
        assert (unused, reserved, len(pressures)) == (0, 0, 4)
        if status:
            assert status == 1 and state == {_ADJUSTMENT: "adjusting"}
        else:
            assert state == {
                **{
                    key: 5 + 45 * value // 66
                    for key, value in zip(_CHANNELS, pressures, strict=True)
                },
                _ADJUSTMENT: "idle",
            }
    assert triggers == [i for i, op in enumerate(stream.operations, 1) if op.payload == _QUERY]
    assert replies["connect"] == replies["stop_all"] == [b"RBD>SP>0000000C17212C"]
    # For each slider, preserve three readings and change only the selected one.
    last = bytearray.fromhex("0C17212C")
    for channel in (0, 2, 1, 3):
        for target, mbar in ((5, 0), (50, 66)):
            busy, idle = replies[f"number:{_CHANNELS[channel]}={target}"]
            assert busy == b"RBD>SP>000100" + last.hex().upper().encode()
            last[channel] = mbar
            assert idle == b"RBD>SP>000000" + last.hex().upper().encode()
    assert replies["lease:expire"] == [b"RBD>SP>00010042424242"]
    assert replies["lease:stop"] == [b"RBD>SP>00000016424242"]
    assert replies["both:left"] == [
        b"RBD>SP>00010016424242",
        b"RBD>SP>0000002C424242",
        b"RBD>SP>0001002C424242",
        b"RBD>SP>0000002C164242",
    ]
    assert replies["both:right"] == [
        b"RBD>SP>0001002C164242",
        b"RBD>SP>0000002C162442",
        b"RBD>SP>0001002C162442",
        b"RBD>SP>0000002C162433",
    ]
    assert replies["after_reconnect:stop"] == [b"RBD>SP>0000002C160033"]
    assert replies["after_reconnect:right"][-1] == b"RBD>SP>0000002C164242"


def test_air_rejects_out_of_sequence_and_unrepresentable_targets() -> None:
    bed, notify = FourChannelAir(), Mock()

    def write(payload: bytes, at: int) -> None:
        bed.respond("write", _WRITE, payload, at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_SELECT, 0)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    write(_SELECT, 0)
    with pytest.raises(ValueError, match="two channel selects"):
        write(_QUERY, 207)
    write(_SELECT, 207)
    write(_QUERY, 414)
    notify.assert_called_once_with(_NOTIFY, b"RBD>SP>0000000C17212C")
    for frame in (b"C>SETP>4>0\n", b"C>SETP>1>67\n", b"C>SETP>1>3\n", b"C>SETP>1>0\r\n"):
        with pytest.raises(ValueError, match="pressure"):
            write(frame, 421)
    write(b"C>SETP>0>0\n", 421)
    write(_QUERY, 928)
    notify.assert_called_with(_NOTIFY, b"RBD>SP>0001000C17212C")
    with pytest.raises(ValueError, match="concurrent"):
        write(b"C>SETP>1>66\n", 935)
    write(_STOP, 935)
    write(_QUERY, 1442)
    notify.assert_called_with(_NOTIFY, b"RBD>SP>0000000C17212C")


def test_air_rejection_requires_the_interruption_and_a_short_report() -> None:
    bed, notify = FourChannelAir(two_channel_on_reconnect=True), Mock()
    error = "ServiceValidationError"
    detail = "The received pressure channels do not match the selected layout"
    probe = "probe:wrong_layout"

    def connect(at: int) -> None:
        bed.respond("subscribe", _NOTIFY, b"", at, notify)
        for offset, frame in ((0, _SELECT), (207, _SELECT), (414, _QUERY)):
            bed.respond("write", _WRITE, frame, at + offset, notify)

    connect(0)
    bed.respond("write", _WRITE, b"C>SETP>2>0\n", 421, notify)
    bed.respond("disconnect", "-", b"", 481, notify)
    assert not bed.intended(probe, error, detail, declared=True)
    connect(928)
    notify.assert_called_with(_NOTIFY, b"RET>SP>0000000042")
    assert bed.intended(probe, error, detail, declared=True)
    assert not bed.intended("after_reconnect:right", error, detail, declared=True)
    assert not bed.intended(probe, error, detail, declared=False)
    assert not bed.intended(probe, error, "other", declared=True)
    with pytest.raises(ValueError, match="matching pressure report"):
        bed.respond("write", _WRITE, b"C>SETP>2>66\n", 1349, notify)


def test_build_uses_the_selected_layout_and_characteristic_roles() -> None:
    scenario, layout = wire_inputs.case(_AIR)
    route = Route(_BASE, "anm5", "renamed", layout, scenario.entry_data, scenario.receiver_options)
    recipe = build(route)
    assert recipe and "probe:wrong_layout" in recipe.extra
    assert build(Route(_BASE, "anm5", _AIR, layout, {"product_type": "two"})) is None
    layout["properties"][_NOTIFY] = ["write"]
    assert build(route) is None
    base, layout = wire_inputs.case(_BASE)
    route = Route(_BASE, "malouf", "renamed", layout, base.entry_data)
    assert build(route)
    layout["properties"][_BASE_WRITE] = ["write-without-response"]
    assert build(route) is None


def test_replay_detects_a_changed_refresh_and_a_stale_idle_report() -> None:
    snapshot = wire_store.load(family="instant_comfort")
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, [_BASE, _AIR], require_full=True))
        base = snapshot["scenarios"][_BASE]["commands"]
        base["lease:stop"]["writes"][0][3] = MALOUF["head_down"]
        events = snapshot["scenarios"][_AIR]["info"]["device"]
        # Substitute the preceding idle, before right lumbar reached the target.
        assert events[-1][4] != events[-3][4]
        events[-1][4] = events[-3][4]
        failures = runner.run(wire_snapshot.replay(snapshot, [_BASE, _AIR], require_full=True))
        assert "lease:stop write" in failures[_BASE]
        assert "published" in failures[_AIR]
