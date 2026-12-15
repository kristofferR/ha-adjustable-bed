"""Frozen Bryte Balance 3.3.5 (251) literals, including serializer-only boundaries."""

import json
import struct
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import bryte as wire
from custom_components.adjustable_bed.codec.bryte import Command, Request, Side
from custom_components.adjustable_bed.profiles import bryte as app

VECTORS = json.loads((Path(__file__).parent / "fixtures/bryte_vectors.json").read_text())


def _setting(key, kind, value):
    if kind == "time":
        return wire.setting(key, struct.pack(">BH", *value))
    if kind == "offset":
        return wire.wake_offset(value)
    return wire.setting(key, value)


def _request(kind, p):
    side = Side(p.get("side", 0))
    match kind:
        case "channel":
            return wire.channel(p["random"])
        case "start":
            return wire.challenge(p["app"])
        case "proof":
            return wire.authorize(**p)
        case "zone":
            return wire.zones(side, p["zones"])
        case "equalize" | "accentuate":
            return wire.adaptive(side, p["target"], p.get("level"))
        case "quick":
            return wire.quick(side, p["zones"], p["code"], restore=p["save"])
        case "motion":
            return wire.timeline(
                side, p["duration"], p["eid"], p["device"], p["timeline"], compress=p["gzip"]
            )
        case "stop":
            return wire.stop(p["id"], p["operation"])
        case "category":
            return wire.surface_stop(side)
        case "operations":
            return wire.REFRESH
        case "clock":
            return wire.clock(p["ms"] // 1000)
        case "reboot":
            return wire.RESTART
        case "factory":
            return wire.RESET
        case "reset":
            return wire.reset_side(side)
        case "psi":
            return wire.reporting(p["mode"] == 1)
        case "occupancy":
            return wire.occupancy(side, p["status"])
        case "info":
            return wire.information(*p["ids"])
        case "getsys":
            return wire.read_settings(*p["ids"])
        case "setsys":
            return Request(Command.SYSTEM_SETTINGS, b"".join(_setting(*row) for row in p["rows"]))
        case "setside":
            return Request(
                Command.SIDE_SETTINGS,
                b"".join(
                    wire.side_settings(Side(s), [_setting(*row)]).data for s, *row in p["rows"]
                ),
            )
    raise AssertionError(kind)


@pytest.mark.parametrize(
    "case,tx,kind,params,expected", VECTORS["writes"], ids=[row[0] for row in VECTORS["writes"]]
)
def test_requests(case, tx, kind, params, expected):
    request = _request(kind, params)
    assert b"".join(request.frames(tx)).hex() == expected, case


@pytest.mark.parametrize("kind,frames,expected", VECTORS["reads"])
def test_responses(kind, frames, expected):
    data = bytes.fromhex(frames[0])
    receiver = wire.Receiver()
    if len(frames) > 1:
        for frame in frames[:-1]:
            assert receiver.feed(bytes.fromhex(frame)) is None
        result = receiver.feed(bytes.fromhex(frames[-1]))
        assert result and result.status is None
        data = result.data
    match kind:
        case "adv":
            assert app.advertised({app.V4.service: data}) == app.Identity(
                expected[0], expected[1], expected[3]
            )
        case "channel_reply":
            assert wire.channel_index(data, expected[0]) == expected[1]
        case "auth_reply":
            assert list(wire.parse_challenge(data)) == expected
        case "ack":
            assert receiver.feed(data) == wire.Reply(
                expected[0], expected[1], expected[3], bytes([expected[4]])
            )
        case "tlv":
            assert wire.fields(data) == {k: bytes.fromhex(v) for k, v in expected}
        case "op":
            rows = wire.operations(data)
            for op, row in zip(rows, expected, strict=True):
                assert [
                    op.identifier,
                    op.code,
                    op.state,
                    op.side,
                    op.duration,
                    op.remaining,
                ] == row[:6]
                extra = row[6]
                if op.code == wire.TIMELINE:
                    assert [op.content, op.device] == extra
                elif op.code == wire.QUICK:
                    assert op.adjustment == wire.Adjustment(
                        extra["start_ms"] // 1000 if extra["start_ms"] else None,
                        extra["estimate"],
                        extra["end_ms"] // 1000 if extra["end_ms"] else None,
                        extra["save_targets"],
                        tuple(extra["targets"]),
                    )
                else:
                    assert extra == "" and op.adjustment is None
        case "psi":
            assert [data[1], *wire.pressure(data)] == expected
        case "surface":
            assert [data[1], wire.surface(data[2])] == expected
        case "sensor":
            assert wire.sensor_values(data) == [tuple(row) for row in expected]
        case "climate":
            assert list(wire.climate(data)) == expected
        case "validate_settings":
            if expected[0] == "unknown":
                with pytest.raises(ValueError):
                    app.environment(wire.fields(data))
            else:
                assert list(app.environment(wire.fields(data))) == expected
        case "validate_info":
            assert wire.reachability(data) is expected
        case "states" | "firmness":
            # These layouts fail in the app before dispatch. Only test non-publication.
            from unittest.mock import Mock

            from custom_components.adjustable_bed.beds.bryte.controller import BryteController

            controller = Mock()
            BryteController._broadcast(controller, data)
            controller.forward_controller_state_updates.assert_not_called()
        case _:
            raise AssertionError(kind)


def test_reject_invalid_channel_and_corrupt_records():
    for response in [bytes(8), bytes(8) + b"\xff", bytes(8) + b"\x0a", b"A" + bytes(8)]:
        with pytest.raises(ValueError):
            wire.channel_index(response, 0)
    with pytest.raises(ValueError):
        wire.reachability(b"\x01\x00")
    with pytest.raises(ValueError):
        wire.sensor_values(bytes(82))
    with pytest.raises(ValueError):
        wire.operations(bytes.fromhex("092703018001ffff14") + bytes(20))
    with pytest.raises(ValueError):
        wire.operations(bytes.fromhex("07250300012c007803000515"))
    receiver = wire.Receiver()
    assert receiver.feed(bytes.fromhex("14070200000015")) is None
    with pytest.raises(ValueError):
        receiver.feed(bytes.fromhex("14070100"))
