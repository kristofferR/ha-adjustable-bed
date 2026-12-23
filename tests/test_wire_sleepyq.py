"""Pin both directions, both clocks and an interrupted target for every SleepyQ route."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.sleepyq import ACCOUNT, ENCRYPTED, PLAIN, decrypt

ROUTES = {
    "sleepyq": True,
    "sleepyq:none": False,
    "sleepyq:other_name": False,
    "sleepyq:plain_none": False,
    "sleepyq:plain_split": True,
    "sleepyq:plain_whole": False,
    "sleepyq:whole": False,
}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("instant", (0, 1))
def test_sessions(route, instant):
    snapshot = wire_store.load(family="sleepyq")
    assert set(snapshot["scenarios"]) == set(ROUTES)
    case = snapshot["scenarios"][route]
    wire_store.require_full(case)
    plain = ":plain" in route
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = [op for op in trace.operations if op.kind != "notify"]
    assert {op.characteristic for op in writes} == {(PLAIN if plain else ENCRYPTED)[0]}
    assert all(op.kind is plain for op in writes)

    anchor = snapshot["capture"]["instants"][instant]
    start = datetime.fromisoformat(anchor["utc"]).replace(tzinfo=ZoneInfo("UTC"))
    account = b"\xf1" + ACCOUNT.to_bytes(5, "big")
    if plain:
        clocks = [op.payload for op in writes if op.payload[2] == 0xC3]
        local = start.astimezone(ZoneInfo(anchor["zone"]))
        date = bytes((local.year - 2000, local.month, local.day, local.hour, local.minute))
        assert all(frame[3:8] == date and frame[9:15] == account for frame in clocks)
        # The schedule follows its clock, which needs a number.
        assert bool(clocks) is ROUTES[route]
    else:
        commands: list[tuple[str, int, bytes]] = []
        for first, second in zip(writes, writes[1:], strict=False):
            if not first.payload.startswith(b"\xaa\x10"):
                continue
            if second.payload.startswith(b"\xaa\x10"):
                # Stop came between the two parts, so the second was never sent.
                assert first.command == "lease:stop"
                continue
            text = decrypt(first.payload + second.payload)
            query = text == b"\x03\x02\x4c"
            assert second.at_ms - first.at_ms == (1500 if query else 400)
            commands.append((first.command, first.at_ms, text))
        clocks = [text for _, _, text in commands if text[:3] == b"\x0f\x06\x12"]
        for text in clocks:
            late = int.from_bytes(text[3:7], "big") - int(start.timestamp())
            assert 0 <= late < 120 and text[9:] == account
        assert bool(clocks) is ROUTES[route]
        # The app asks for the automatic modes 1.5 s after changing one.
        for (name, at, text), (_, later, follow) in zip(commands, commands[1:], strict=False):
            if name.startswith(("automatic:", "reset:", "pressure:")):
                assert text == b"\x03\x02\x4c" or follow == b"\x03\x02\x4c"
                assert text == b"\x03\x02\x4c" or later - at == 1500
        assert any(name == "lease:expire" for name, _, _ in commands)
    if not route.endswith("none"):
        moved = [value for *_, kind, key, value in trace.published if (kind, key) == ("position", "legs")]
        assert min(moved) == 0 and max(moved) == 100 and len(set(moved)) > (3 if plain else 5)
    else:
        assert not any(kind == "position" for *_, kind, _key, _value in trace.published)
