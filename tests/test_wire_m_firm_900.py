"""Original M-Firm 900 2.2 P1 transport, cadence and stop vectors."""

import asyncio
from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from custom_components.adjustable_bed.errors import BedNotConnectedError
from scripts import wire_contract, wire_inputs, wire_snapshot, wire_startup, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.m_firm_900 import _Receiver, build

_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_ACTIVATE = "5a0b00a5"
_CLOSE = "5a0d00a5"
_HEAD_UP = "5a0103103000a5"
_STOP = "5a010310300fa5"


def test_receiver_admission_and_release() -> None:
    scenario, layout = wire_inputs.case("m_firm_900")
    recipe = build(Route(scenario.bed_type, None, "renamed", layout, scenario.entry_data))
    assert recipe is not None
    bed, notify = recipe.bed, Mock()
    assert isinstance(bed, _Receiver)

    def write(frame: str, at: int = 0) -> None:
        assert bed.respond("write", _RX, bytes.fromhex(frame), at, notify) == b""

    with pytest.raises(ValueError, match="session open required"):
        write(_HEAD_UP)
    write(_ACTIVATE)
    write(_HEAD_UP)
    # A delayed transport delivery is still a valid request.
    write(_HEAD_UP, 215)
    write(_STOP, 275)
    assert bed.lift is None and bed.refresh is None
    write(_HEAD_UP, 300)
    bed.respond("before", "-", b"", 550, notify)
    assert bed.lift is None and bed.refresh is None

    # E10 puts the held intensity key under selector 40.
    with pytest.raises(ValueError, match="unknown M-Firm 900 key 3062"):
        write("5a0103103062a5", 550)
    write("5a0103103052a5", 550)
    write("5a0103104062a5", 560)
    write("5a0103104062a5", 760)
    assert bed.massage_program == 0x52 and bed.massage_adjustment == 2
    write("5a010310306fa5", 800)
    assert bed.massage_program is None and bed.refresh is None

    write("5a0103103028a5", 805)
    write("5a0103103070a5", 806)
    assert bed.saved_presets == {0x28} and bed.light_cycles == 1
    write("5a0103103074a5", 807)
    assert bed.light_cycles == 0

    with pytest.raises(ValueError, match="unexpected M-Firm 900 GATT operation"):
        bed.respond("subscribe", "6e400003-b5a3-f393-e0a9-e50e24dcca9e", b"", 810, notify)
    write(_CLOSE, 820)
    with pytest.raises(ValueError, match="session open required"):
        write(_HEAD_UP, 830)
    notify.assert_not_called()


async def test_startup_refuses_wrong_case_in_fresh_name() -> None:
    scenario, layout = wire_inputs.case("m_firm_900")
    wrong_name = (b"\x06\x09" + b"iFLEX").hex()
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    scenario, client = wire_snapshot.capture_client(
        replace(scenario, advertisement_hex=wrong_name), recorder, layout
    )
    controller = await wire_snapshot._build(scenario, client)
    assert scenario.startup is not None
    with pytest.raises(BedNotConnectedError) as exc:
        await wire_startup.run(
            controller, scenario.startup, scenario.scanner, recorder.advertisement_hex
        )
    assert exc.value.translation_key == "m_firm_900_receiver"
    assert recorder.operations == 0


@pytest.mark.parametrize("instant", [0, 1])
def test_capture_preserves_literals_and_renews_native_hold(instant: int) -> None:
    snapshot = wire_store.load(wire_store.SNAPSHOT_DIR / "m_firm_900.json")
    case = snapshot["scenarios"]["m_firm_900"]
    commands = case["commands"]
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    assert case["info"]["receiver"] == "model"
    assert case["info"]["time_controls"] == []
    assert not wire.published
    assert all(op.characteristic == _RX and op.kind is True for op in wire.operations)

    # The report's command table has 32 controls plus two session frames.
    keys = (
        "3000",
        "3001",
        "3002",
        "3003",
        "3006",
        "3007",
        "300f",
        "3010",
        "3013",
        "3016",
        "3017",
        "3018",
        "3023",
        "3027",
        "3028",
        "3051",
        "3052",
        "3053",
        "3054",
        "306f",
        "3070",
        "3074",
        "4000",
        "4001",
        "4002",
        "4003",
        "4006",
        "4007",
        "4060",
        "4061",
        "4062",
        "4063",
    )
    expected = {_ACTIVATE, _CLOSE} | {f"5a010310{key}a5" for key in keys}
    assert {op.payload.hex() for op in wire.operations} == expected
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in wire.operations:
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    assert writes["connect"] == [(0, _ACTIVATE)]
    assert writes["disconnect"] == [(0, _CLOSE)]
    assert writes["button:m_firm_900_save_zero_g"] == [(0, "5a0103103023a5")]
    assert writes["button:m_firm_900_save_incline"] == [(0, "5a0103103028a5")]
    assert writes["button:m_firm_900_save_lounge"] == [(0, "5a0103103027a5")]
    assert writes["button:release_held_control"] == []
    assert writes["stop:back_open"] == [(0, _HEAD_UP), (200, _HEAD_UP), (300, _STOP)]
    assert writes["hold_massage_up_held"] == [(ms, "5a0103104062a5") for ms in range(0, 1000, 200)]
    assert writes["hold_massage_down_held"] == [
        (ms, "5a0103104063a5") for ms in range(0, 1000, 200)
    ]
    # The clock rounds the last expiry refresh to the same ms as cancellation.
    for end, elapsed, writes_before_stop in (("expire", 2000, 11), ("stop", 1375, 7)):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["move"] == {
            "method": "hold_control",
            "args": ["head_up", 30000],
            "kwargs": {},
        }
        assert row["call"]["duration_ms"] == 1250
        assert row["call"]["renew_after_ms"] == 750
        assert row["ended_ms"] == elapsed
        assert row["before_release"] == writes_before_stop
        frames = [(ms, _HEAD_UP) for ms in range(0, 200 * writes_before_stop, 200)]
        if end == "stop":
            frames.append((elapsed, _STOP))
        assert writes[name] == frames

    fault = commands["fault:link_loss"]
    assert wire.device == [
        [fault["at_ms"] + 3, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert fault["elapsed_ms"] == snapshot["capture"]["write_ms"] and fault["intended"]
    assert writes["fault:link_loss"] == [(0, _HEAD_UP)]
    reconnect = "reconnect:fault:link_loss"
    assert commands[reconnect]["handles"] == [[258, _RX]]
    assert writes[reconnect] == [(0, _ACTIVATE)]
    assert writes["after_reconnect:hold"] == [(0, _HEAD_UP), (200, _HEAD_UP), (400, _HEAD_UP)]


def test_file_only_replay_rejects_a_changed_session_close(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = wire_store.load(family="m_firm_900")
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    for name in ("plan_commands", "capture_client", "load_inputs"):
        monkeypatch.setattr(wire_snapshot, name, forbidden)

    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        close = snapshot["scenarios"]["m_firm_900"]["commands"]["disconnect"]["writes"][0]
        close[3] = _STOP
        failure = runner.run(wire_snapshot.replay(snapshot, require_full=True))["m_firm_900"]
        assert "disconnect" in failure
    forbidden.assert_not_called()
