"""Receiver-driven startup, command order and clock changes for both registrations."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.smartlife import CHANNEL


@pytest.mark.parametrize("route", ("smartlife", "smartlife:cow", "smartlife:combined"))
@pytest.mark.parametrize("instant", (0, 1))
def test_two_way_sessions(route, instant):
    snapshot = wire_store.load(family="smartlife")
    case = snapshot["scenarios"][route]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert set(info["time_controls"]) == {"alarm", "clock"}
    writes = defaultdict(list)
    at = defaultdict(list)
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        assert op.characteristic == CHANNEL
        if op.kind == "notify":
            continue
        assert op.kind is False
        writes[op.command].append(op.payload)
        at[op.command].append(op.at_ms)
    cow = route != "smartlife"
    combined = route == "smartlife:combined"
    start = [b"<ST26010203046>", b"<ST26071602195>"][instant]
    assert writes["connect"] == [
        start,
        *([b"<OM>"] if cow else []),
        *([b"<CTC0>"] if combined else [b"<CTL0>", b"<CTR0>"]),
        *([b"<DSL>"] if cow else []),
    ]
    if cow:
        assert writes["async_refresh_diagnostics"][:2] == [
            b"<DGL261201261215>",
            b"<DGR261201261215>",
        ]
        assert writes["total:poll"][:4] == [b"<PDL>", b"<PDR>", b"<OM>", b"<RXLS0>"]
        assert writes["alarm:toggle"] == [
            b"<AG>",
            b"<ASC011007051111100>",
            b"<ASC011007051111100>",
            b"<AG>",
        ]
        assert writes["alarm:delete"] == [b"<AG>", b"<ASC010106450000011>", b"<AG>"]
        times = at["alarm:toggle"]
        assert times[2] - times[1] == times[3] - times[2] == 1007
        assert at["alarm:delete"][-1] - at["alarm:delete"][-2] == 2007
    else:
        assert writes["alarm:toggle"] == [
            b"<AG>",
            b"<ASL011007051111100>",
            b"<ASR021007051111100>",
            b"<AG>",
        ]
        assert writes["schedule"] == [b"<LSLEN0705>", b"<LGL>"]
    key = "button:smartlife_" + ("combined" if combined else "left") + "_shoulder_firmness_recall"
    assert writes[key][-1] == writes[key][-2]
    assert at[key][-1] - at[key][-2] == 7
