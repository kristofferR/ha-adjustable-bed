"""Frozen iFlex P1 literals, session order, and release across five apps."""

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_beds, wire_contract, wire_inputs, wire_snapshot, wire_store

_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_SETUP = "5a0b00a5"
_TEARDOWN = "5a0d00a5"
_STOP = "5a010310300fa5"
_FOOT_DOWN = "5a0103103003a5"

# Contempo P1-01–P1-35, Clarity E09/E11, Jerome E08/E10, Power Bob P1-01–P1-36,
# iFit Transformer E1.
_ROUTES = (
    pytest.param("rize_contempo_iii", "head", ("lumbar", "06", "07"), "4062 4063", 33, "3066", id="contempo"),
    pytest.param("rize_clarity_ii", "back", None, "3066 3067", 29, "3006", id="clarity"),
    pytest.param("jerome_c3", "head", ("lumbar", "06", "07"), "4062 4063", 34, "3073", id="jerome"),
    pytest.param(
        "power_bob_ultra", "head", None, "3066 3067 3068 3069", 33, "3018", id="power-bob"
    ),
    pytest.param(
        "ifit_transformer", "head", ("legs", "04", "05"), "3066 3067 3068 3069", 40, "3006",
        id="ifit-transformer",
    ),
)


@pytest.mark.parametrize("route,_back,_third,massage,_literal_count,invalid", _ROUTES)
def test_receiver_rejects_wrong_route_bytes_and_early_refresh(
    route: str,
    _back: str,
    _third: tuple[str, str, str] | None,
    massage: str,
    _literal_count: int,
    invalid: str,
) -> None:
    scenario, layout = wire_inputs.case(route)
    recipe = wire_beds.create(
        scenario.bed_type, scenario.protocol_variant, "unused", layout, scenario.entry_data
    )
    assert recipe is not None
    bed, notify = recipe.bed, Mock()

    def write(frame: str, at: int = 0) -> None:
        assert bed.respond("write", _RX, bytes.fromhex(frame), at, notify) == b""

    with pytest.raises(ValueError, match="expected iFlex session setup"):
        write(_FOOT_DOWN)
    write(_SETUP)
    write(_FOOT_DOWN)
    with pytest.raises(ValueError, match="missed its 200 ms cadence"):
        write(_FOOT_DOWN, 100)
    write(_FOOT_DOWN, 200)
    write(_STOP, 300)
    write(f"5a010310{massage.split()[0]}a5", 310)
    bed.respond("before", "-", b"", 550, notify)
    with pytest.raises(ValueError, match="unknown iFlex control"):
        write(f"5a010310{invalid}a5", 550)
    with pytest.raises(ValueError, match="unexpected iFlex GATT operation"):
        bed.respond("subscribe", "6e400003-b5a3-f393-e0a9-e50e24dcca9e", b"", 550, notify)
    write(_TEARDOWN, 600)
    with pytest.raises(ValueError, match="expected iFlex session setup"):
        write(_FOOT_DOWN, 620)
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("route,back,third,massage,literal_count,_invalid", _ROUTES)
def test_capture_lift_massage_and_release(
    instant: int,
    route: str,
    back: str,
    third: tuple[str, str, str] | None,
    massage: str,
    literal_count: int,
    _invalid: str,
) -> None:
    data = wire_store.load(wire_store.SNAPSHOT_DIR / "rize_contempo_iii.json")
    case = data["scenarios"][route]
    wire_store.require_full(case)
    commands = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    stream = wire_contract.timeline(case, data["chars"], instant)
    assert case["info"]["receiver"] == "model"
    assert case["info"]["time_controls"] == []
    fault = commands["fault:link_loss"]
    assert fault["intended"] and (fault["error"], fault["elapsed_ms"]) == (
        "BedNotConnectedError",
        200,
    )
    assert stream.device == [
        [fault["at_ms"] + 95, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert all(op.characteristic == _RX and op.kind is True for op in stream.operations)
    assert len({op.payload for op in stream.operations}) == literal_count
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in stream.operations:
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    assert writes["connect"] == [(0, _SETUP)]
    assert writes["disconnect"] == [(0, _TEARDOWN)]
    assert writes["fault:link_loss"] == [(0, "5a0103103000a5")]
    assert commands["reconnect:fault:link_loss"]["handles"] == [[258, _RX]]
    assert writes["reconnect:fault:link_loss"] == [(0, _SETUP)]
    assert writes["after_reconnect:head_down"] == [(0, "5a0103103001a5"), (200, "5a0103103001a5")]
    assert writes["button:release_held_control"] == []
    assert writes["stop_all"] == [(0, _STOP)]
    for motor, up, down in [(back, "00", "01"), ("feet", "02", "03")] + (
        [third] if third else []
    ):
        axis = "head" if motor == back else motor
        for direction, action, opcode in (("up", "open", up), ("down", "close", down)):
            refresh = f"5a01031030{opcode}a5"
            assert writes[f"hold_{axis}_{direction}"] == [(t, refresh) for t in range(0, 1000, 200)]
            assert writes[f"cover:{motor}_{action}"] == [
                (0, refresh),
                (200, refresh),
                (400, refresh),
            ]
            assert writes[f"stop:{motor}_{action}"] == [(0, refresh), (200, refresh), (300, _STOP)]
            assert writes[f"button:{route}_{axis}_{direction}_max"] == [
                (0, f"5a01031040{opcode}a5")
            ]

    massage_holds = ["up", "down"]
    if route in ("power_bob_ultra", "ifit_transformer"):
        massage_holds = ["head_up", "head_down", "foot_up", "foot_down"]
    for control, key in zip(massage_holds, massage.split(), strict=True):
        name = f"massage_{control}_held"
        frame = f"5a010310{key}a5"
        assert writes[f"hold_{name}"] == [(t, frame) for t in range(0, 1000, 200)]
        assert writes[f"button:{route}_{name}"] == [(0, frame)]
    assert writes["massage_off"] == [(0, "5a010310306fa5")]

    for end, deadline, count in (("expire", 2000, 11), ("stop", 1375, 7)):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["duration_ms"] == 1200
        assert row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline
        assert row["before_release"] == count
        # The last expiry tick falls in the same rounded millisecond as the deadline.
        expected = [(i * 200, _FOOT_DOWN) for i in range(count)]
        if end == "stop":
            expected.append((deadline, _STOP))
        assert writes[name] == expected


async def test_replay_rejects_a_movement_in_place_of_session_setup() -> None:
    snapshot = wire_store.load(family="rize_contempo_iii")
    sid = "rize_contempo_iii"
    reconnect = "reconnect:fault:link_loss"
    snapshot["scenarios"][sid]["commands"][reconnect]["writes"][0][3] = _FOOT_DOWN
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert reconnect in failures[sid]
