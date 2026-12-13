"""Session and report checks for the three Reverie transports."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_inputs, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds import _pairlink as pairlink
from scripts.wire_beds.reverie import Service108


def test_pairlink_allows_only_the_undeclared_dashboard_probes() -> None:
    bed = pairlink.Pairlink()
    for name in ("neck_up", "preset_tv", "massage_toggle"):
        assert bed.intended(name, "unsupported", "", declared=False)
        assert not bed.intended(name, "unsupported", "", declared=True)
        assert not bed.intended(name, "timeout", "", declared=False)
    assert not bed.intended("lumbar_up", "unsupported", "", declared=False)


def test_fixed_mesh_login_and_native_vector() -> None:
    # Frozen Nightstand union 005 native vectors RVA010 and RVA012.
    bed = pairlink.Pairlink()
    clear = bytes.fromhex("03ffffffff20112233440101ff00")
    encrypted = bytes.fromhex("06ffffffff20b8abb7ebe90ad638109bf63bb25df787")
    assert pairlink._wrap(clear) == encrypted
    assert pairlink._unwrap(encrypted) == clear
    received = Mock()
    bed.respond("subscribe", pairlink._NOTIFY, b"", 0, received)
    received.assert_called_once_with(pairlink._NOTIFY, bytes.fromhex("011911fc0c91bf2b3592f6c8d40c905c2023"))
    with pytest.raises(ValueError, match="before login"):
        bed.respond("write", pairlink._WRITE, encrypted, 7, received)
    answer = bytes.fromhex("021968fccf83d25e0e70c9f4e3ac2fb729b4")
    bed.respond("write", pairlink._WRITE, answer, 7, received)
    received.assert_called_with(pairlink._NOTIFY, bytes.fromhex("023108"))
    with pytest.raises(ValueError, match="joined"):
        bed.respond("write", pairlink._WRITE, encrypted, 14, received)
    bed.respond("write", pairlink._WRITE, bytes.fromhex("0120"), 14, received)
    assert bed.joined
    bed.respond("disconnect", "-", b"", 21, received)
    assert not bed.joined and not bed.logged_in


def test_remote_word_replaces_checksum_but_nightstand_checks_xor() -> None:
    char = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
    remote = Service108("reverie_remote")
    remote.respond("write", char, bytes.fromhex("555a7cfe"), 0, Mock())
    assert remote.light == 0x7CFE
    bed = Service108("reverie")
    with pytest.raises(ValueError, match="XOR"):
        bed.respond("write", char, bytes.fromhex("555a7cfe"), 0, Mock())
    notify = Mock()
    bed.respond("write", char, bytes.fromhex("55512226"), 0, notify)
    assert notify.call_args.args[1][2] == 34


@pytest.mark.parametrize("sid", ["reverie_pairlink", "mattress1st:without-response"])
async def test_helper_connection_uses_the_recorded_receiver_setup(sid: str) -> None:
    raw, layout = wire_inputs.case(sid)
    clock = wire.FakeClock()
    recorder = wire.Recorder(clock)
    scenario, client = wire.capture_client(raw, recorder, layout)
    saved = wire_store.load(family="reverie")["scenarios"][sid]
    setup = saved["info"]["setup"]
    connect = saved["commands"]["connect"]["call"]
    controller = await wire._build(scenario, client)
    coordinator = controller._coordinator
    assert coordinator.cache_feedback
    assert scenario.protocol_variant == setup["protocol_variant"]
    assert coordinator.wire_startup == connect["start"]
    assert coordinator.wire_scanner == connect.get("scanner")
    assert recorder.advertisement_hex == setup.get("advertisement_hex")


def test_remote_selection_timed_probes_and_mesh_replay(monkeypatch) -> None:
    data = wire_store.load(family="reverie")
    scenarios = data["scenarios"] = {
        k: v for k, v in data["scenarios"].items() if v["info"].get("module", "").startswith("reverie.")
    }
    assert len(scenarios) == 6
    assert not scenarios["mattress1st"]["commands"]["probe:blocked_hold"]["writes"]
    assert scenarios["mattress1st:without-response"]["commands"]["lease:expire"]["call"]["mode"] == "latched"
    for key in ("reverie_pairlink", "reverie_nightstand"):
        commands = scenarios[key]["commands"]
        # Fixed-duration operations ignore event-only cancellation. Task STOP interrupts them.
        expiry = commands["lease:expire"]
        assert expiry["call"]["mode"] == "hold_probe" and expiry["ended_ms"] == 2000
        assert expiry["writes"][1][0] == 10007
        assert commands["lease:stop"]["writes"][1][0] == 1375
    sid = "reverie_pairlink"
    case = scenarios[sid]
    assert len(case["commands"]["probe:all_selectors"]["writes"]) == 14
    for key in ("massage_head_intensity", "massage_foot_intensity"):
        levels = [v for _, _, kind, k, v in case["info"]["published"] if kind == "state" and k == key]
        assert levels[-13:] == [*range(11), 10, 9]
    forbidden = Mock(side_effect=AssertionError("used capture code"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    assert asyncio.run(wire.replay(data, require_full=True)) == {}
    case["info"]["device"][1][4] = "02310900"
    assert sid in asyncio.run(wire.replay(data, [sid], require_full=True))
    forbidden.assert_not_called()
