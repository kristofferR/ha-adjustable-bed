"""Leva Bed Remote 1.0.3. Frozen Nordic and OKIN controls with independent Home and Remote routes."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_startup, wire_store
from scripts.wire_beds.leva import Leva

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_LOCAL = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))
_VECTORS = json.loads((Path(__file__).parent / "fixtures/leva_vectors.json").read_text())
_ROUTES = {
    "leva": "ascent",
    "leva:ascent:dual": "ascent",
    "leva:elite250:nordic": "ascent",
    "leva:elite250:dual": "ascent",
    "leva:elite500:nordic": "ascent",
    "leva:elite500:okin": "okin",
    "leva:elite500:dual": "okin",
    "leva:evolutionlx:nordic": "evolution",
    "leva:evolutionlx:okin": None,
    "leva:questelite:nordic": "evolution",
    "leva:questelite:dual": "evolution",
}


@pytest.mark.parametrize(
    ("sid", "target", "bad_mode"),
    [
        ("leva", _TX, "write"),
        ("leva:evolutionlx:nordic", _TX, "write-without-response"),
        ("leva:elite500:dual", _FFE9, "write-without-response"),
    ],
)
async def test_setup_refuses_wrong_remote_write_mode(sid: str, target: str, bad_mode: str) -> None:
    scenario, layout = wire_inputs.case(sid)
    layout["properties"][target] = [bad_mode]
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
    controller = await wire_snapshot._build(scenario, client)
    with pytest.raises(ConnectionError, match="did not provide an unambiguous"):
        await wire_startup.run(controller, scenario.startup, None, None)
    assert recorder.operations == 0


def test_no_cross_route_controls_and_no_partial_release() -> None:
    bed, notify = Leva("questelite", "dual"), Mock()

    def send(uuid: str, frame: str) -> None:
        bed.respond("write", uuid, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("write", _UART, _FFE9, bytes.fromhex("e5fe1600000008fe"), 0, notify)
    with pytest.raises(ValueError, match="complement"):
        send(_FFE9, "e5fe1600000008ff")
    with pytest.raises(ValueError, match="Home"):
        send(_FFE9, "e5fe160100000005")  # OKIN head-up is not a Home quick preset.
    with pytest.raises(ValueError, match="frame format"):
        send(_TX, "05020000000700")
    send(_TX, "040200000004")
    with pytest.raises(ValueError, match="incomplete release"):
        bed.respond("before", "-", b"", 100, notify)
    with pytest.raises(ValueError, match="wrong Leva release"):
        send(_FFE9, "e5fe160000000006")
    send(_TX, "040200000000")
    with pytest.raises(ValueError, match="incomplete release"):
        bed.respond("before", "-", b"", 100, notify)
    with pytest.raises(ValueError, match="STOP copies"):
        send(_TX, "040208000000")
    send(_TX, "040200000000")
    send(_TX, "040200000000")
    bed.respond("before", "-", b"", 200, notify)
    send(_FFE9, "e5fe1600000008fe")
    notify.assert_not_called()


def test_ascent_clock_barrier_and_elite250_limits() -> None:
    bed, notify = Leva("elite250", "nordic"), Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)

    def send(ms: int, frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), ms, notify)

    for ms in (7, 64, 121):
        send(ms, "070426112402235859")
    with pytest.raises(ValueError, match="settle"):
        send(620, "05020000000700")
    with pytest.raises(ValueError, match="unsupported"):
        send(628, "05020000000400")  # Evolution foot-up does not carry over.
    with pytest.raises(ValueError, match="unsupported"):
        send(628, "05020000005000")  # No pillow control on this model.
    send(628, "05020000000700")
    send(728, "05020000000000")
    with pytest.raises(ValueError, match="clock"):
        send(828, "05020000000700")
    notify.assert_not_called()

    detail = "Contract Test Bed does not support TV."
    assert bed.intended("preset_tv", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("preset_tv", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("preset_tv", "ServiceValidationError", detail + "?", declared=False)
    assert not Leva("ascent", "nordic").intended(
        "preset_tv", "ServiceValidationError", detail, declared=False
    )


def _clock(start: int, instant: int) -> list[tuple[int, str]]:
    return [
        (ms, (_LOCAL[instant] + timedelta(milliseconds=start + ms)).strftime("0704%y%m%d0%w%H%M%S"))
        for ms in (0, 57, 114)
    ]


def _release(route: str, start: int) -> list[tuple[int, str]]:
    offsets = {"evolution": (0, 57, 114), "ascent": (0,), "okin": (0, 50, 100)}
    return [(start + ms, _VECTORS[route]["stop"]) for ms in offsets[route]]


def _captures(instant: int):
    snapshot = wire_store.load(family="leva")
    assert set(_ROUTES) <= snapshot["scenarios"].keys()
    for sid, route in _ROUTES.items():
        case = snapshot["scenarios"][sid]
        info = case["info"]
        setup = info["setup"]
        model = setup["entry_data"]["product_type"]
        receiver = setup["protocol_variant"]
        assert (model, receiver) == (
            ("ascent", "nordic") if sid == "leva" else tuple(sid.split(":")[1:])
        )
        gatt = setup["gatt"]
        services = dict(gatt["services"])
        if receiver != "okin":
            assert services[_UART] == [_TX, _RX] and gatt["properties"][_RX] == ["notify"]
            assert gatt["properties"][_TX] == ["write", "write-without-response"]
        if receiver != "nordic":
            assert services[_FFE5] == [_FFE9] and gatt["properties"][_FFE9] == ["write"]
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        assert not info.get("interrupted_writes")
        assert not stream.published and all(event[2] == "disconnect" for event in stream.device)
        assert info["time_controls"] == (["clock"] if route == "ascent" else [])
        writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for op in stream.operations:
            if op.kind == "notify":
                assert op.characteristic == _RX and receiver == "nordic"
            elif op.payload.startswith(b"\xe5"):
                assert receiver in ("okin", "dual")
                assert op.kind is True and op.characteristic == _FFE9
                assert sum(op.payload) % 256 == 255
            else:
                assert route in ("ascent", "evolution")
                assert op.characteristic == _TX and op.kind is (route == "evolution")
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        assert writes["connect"] == ([(0, "")] if receiver == "nordic" else [])
        assert rows["connect"]["status"] == ("ok" if receiver == "nordic" else "no_writes")
        assert rows["head_up"]["at_ms"] == 200
        yield sid, route, model, receiver, rows, stream, writes


@pytest.mark.parametrize("instant", [0, 1])
def test_frozen_controls_clock_and_remote_home_split(instant: int) -> None:
    seen = set()
    for _, route, model, receiver, rows, _, writes in _captures(instant):
        controls = _VECTORS[route or "okin"]
        expanded = model != "elite250"
        for name, row in rows.items():
            if row.get("intended") and name != "fault:link_loss":
                assert row["status"] == "error" and not writes[name] and "expect" not in row["call"]
            clocks = [entry for entry in writes[name] if entry[1].startswith("0704")]
            if clocks:
                offset = 7 if name == "stop_after_home_flat" else 0
                assert route == "ascent" and clocks == [
                    (ms + offset, frame) for ms, frame in _clock(row["at_ms"] + offset, instant)
                ]
            seen.update(
                frame for _, frame in writes[name] if frame and not frame.startswith("0704")
            )
        if route == "ascent":
            assert writes["sync_clock"] == _clock(rows["sync_clock"]["at_ms"], instant)
        else:
            assert rows["sync_clock"]["intended"]
        assert rows["memory_program_1"]["intended"]
        if route == "evolution":
            assert rows["memory_program_2"]["intended"]
            for slot in (1, 2):
                assert writes[f"memory_recall_{slot}"] == [(0, controls[f"memory{slot}"])]
        else:
            assert rows["memory_recall_1"]["intended"]
        for preset, key in (
            ("flat", "flat"),
            ("zero_g", "zeroG"),
            ("anti_snore", "antiSnore"),
            ("tv", "tv"),
        ):
            name = f"preset_{preset}"
            home = f"button:leva_home_{preset}"
            if not expanded and key in ("tv", "antiSnore"):
                assert rows[name]["intended"] and home not in rows
                continue
            clock = (
                _clock(rows[name]["at_ms"], instant) if route == "ascent" and key == "flat" else []
            )
            assert writes[name] == [*clock, (621 if clock else 0, controls[key])]
            if receiver == "dual" and route != "okin":
                assert writes[home] == [(0, _VECTORS["okin"][key])]
            else:
                assert home not in rows
        if expanded and route:
            light = "underBedLight" if route == "evolution" else "light"
            assert writes["lights_toggle"] == [(0, controls[light])]
            for key, action in (
                ("head", "massageHeadPlus"),
                ("foot", "massageFeetPlus"),
                ("timer", "massageTimer"),
            ):
                name = "button:leva_massage_" + key
                clock = (
                    _clock(rows[name]["at_ms"], instant)
                    if route == "ascent" and key == "head"
                    else []
                )
                assert writes[name] == [*clock, (621 if clock else 0, controls[action])]
        else:
            assert rows["lights_toggle"]["intended"]
            assert not any(name.startswith("button:leva_massage_") for name in rows)
        if expanded and route in ("ascent", "okin"):
            assert writes["massage_mode_step"][-1][1] == controls["massageMode"]
        else:
            assert rows["massage_mode_step"]["intended"]
    assert seen == {
        frame for route in ("evolution", "ascent", "okin") for frame in _VECTORS[route].values()
    }


@pytest.mark.parametrize("instant", [0, 1])
def test_held_axes_renewal_and_release_copies(instant: int) -> None:
    for _, route, model, receiver, rows, _, writes in _captures(instant):
        stop_all = _release(route or "okin", 0)
        if receiver == "dual" and route != "okin":
            assert route in ("ascent", "evolution")
            stop_all += _release("okin", stop_all[-1][0] + 7)
            name = "stop_after_home_flat"
            clocks = (
                [(ms + 7, frame) for ms, frame in _clock(rows[name]["at_ms"] + 7, instant)]
                if route == "ascent" else []
            )
            first_tap = 628 if route == "ascent" else 7
            remote_release = _release(route, first_tap + 107)
            assert writes[name] == [
                (0, _VECTORS["okin"]["flat"]),
                *clocks,
                (first_tap, _VECTORS[route]["headUp"]),
                (first_tap + 100, _VECTORS[route]["headUp"]),
                *remote_release,
                *_release("okin", remote_release[-1][0] + 7),
            ]
        assert writes["stop_all"] == stop_all
        if not route:
            assert not any(name.startswith("hold_") for name in rows)
            assert rows["head_up"]["intended"] and rows["feet_down"]["intended"]
            for name, end in (("lease:expire", 5), ("lease:stop", 3)):
                row = rows[name]
                assert row["call"]["mode"] == "finite_probe" and row["ended_ms"] == end
                assert writes[name] == [(0, _VECTORS["okin"]["flat"])]
            assert rows["lease:stop"]["call"]["cancel_only"]
            continue
        controls = _VECTORS[route]
        axes = {"back": "head", "legs": "foot"}
        if model in ("ascent", "evolutionlx", "questelite"):
            axes.update(pillow="pillowTilt", lumbar="lumbar")
        else:
            assert rows["pillow_up"]["intended"] and rows["lumbar_down"]["intended"]
        assert {name for name in rows if name.startswith("hold_")} == {
            f"hold_{axis}_{direction}" for axis in axes for direction in ("up", "down")
        }
        for axis, key in axes.items():
            for suffix in ("Up", "Down"):
                name = f"hold_{axis}_{suffix.lower()}"
                cold = route == "ascent" and name != "hold_back_up"
                start = 621 if cold else 0
                assert writes[name] == [
                    *(_clock(rows[name]["at_ms"], instant) if cold else []),
                    *((start + ms, controls[key + suffix]) for ms in range(0, 1000, 100)),
                    *_release(route, start + 1000),
                ]
        for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = rows[name]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            cold = route == "ascent" and (model == "elite250" or name == "lease:stop")
            active = [
                *(_clock(row["at_ms"], instant) if cold else []),
                *((ms, controls["headUp"]) for ms in range(621 if cold else 0, end, 100)),
            ]
            assert (row["ended_ms"], row["before_release"]) == (end, len(active))
            release = _release(route, end)
            # The interrupted command owns its cleanup. Only a distinct Home route follows.
            if name == "lease:stop" and receiver == "dual" and route != "okin":
                release += _release("okin", release[-1][0] + 7)
            assert writes[name] == active + release


@pytest.mark.parametrize("instant", [0, 1])
def test_loss_during_movement_and_reconnect(instant: int) -> None:
    for sid, route, _, _, rows, stream, writes in _captures(instant):
        if sid not in ("leva", "leva:evolutionlx:nordic", "leva:elite500:dual"):
            continue
        assert route
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 100
        assert writes["fault:link_loss"] == [(0, _VECTORS[route]["headUp"])]
        assert stream.device == [
            [fault["at_ms"] + 50, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        reconnect = "reconnect:fault:link_loss"
        assert rows[reconnect]["handles"] == [
            [258, _TX],
            [259, _RX],
            *([[261, _FFE9]] if route == "okin" else []),
        ]
        assert writes[reconnect] == writes["connect"]
        name = "after_reconnect:back"
        start = 621 if route == "ascent" else 0
        assert writes[name] == [
            *(_clock(rows[name]["at_ms"], instant) if start else []),
            *((start + ms, _VECTORS[route]["headDown"]) for ms in range(0, 1000, 100)),
            *_release(route, start + 1000),
        ]


def test_replay_detects_lost_home_stop_after_nordic_cleanup() -> None:
    snapshot = wire_store.load(family="leva")
    sid = "leva:questelite:dual"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        commands = snapshot["scenarios"][sid]["commands"]
        assert commands["lease:stop"]["writes"].pop()[3] == _VECTORS["okin"]["stop"]
        assert (
            "command lease:stop write count"
            in runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
        )
