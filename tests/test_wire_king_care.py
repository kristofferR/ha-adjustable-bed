"""Pin both directions, both clocks and an interrupted lift for every mattress."""

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.king_care import PLAIN, WRAPPED
from tests.king_care_vectors import UNKNOWN

ROUTES = (
    "king_care",
    "king_care:combined",
    "king_care:s5_double",
    "king_care:s5_single",
    "king_care:s7_single",
    "king_care:wrapped",
    "king_care:wrapped_s5",
)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("instant", (0, 1))
def test_sessions(route, instant):
    snapshot = wire_store.load(family="king_care")
    assert set(snapshot["scenarios"]) == set(ROUTES)
    case = snapshot["scenarios"][route]
    wire_store.require_full(case)
    wrapped = ":wrapped" in route
    channel = WRAPPED[0] if wrapped else PLAIN
    writes: dict[str, list[tuple[int, bytes]]] = {}
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        if op.kind == "notify":
            continue
        assert op.characteristic == channel and op.kind is wrapped
        text = op.payload
        if wrapped:
            assert text[:2] == b"\xfe\x32" and text[-1:] == b"\xfd"
            assert int(text[2:5]) == len(text) - 5
            text = text[5:-1]
        writes.setdefault(op.command, []).append((op.at_ms, text))
    single = "single" in route or route.endswith("_s5")
    clock = (b"<ST26010203", b"<ST26071602")[instant]
    start = [text for _, text in writes["connect"]]
    assert start[0].startswith(clock) and start[1:] == ([] if single else [b"<OM>"])
    assert start[0][13:14] == (b"5" if instant == 0 else b"4")  # Friday, then Thursday in Nepal.
    assert writes["sync_clock"][0][1].startswith(clock)
    # Erasing is one deliberate press. The clock follows it and never carries it.
    everything = [text for rows in writes.values() for _, text in rows]
    assert UNKNOWN not in everything
    for name, rows in writes.items():
        texts = [text for _, text in rows]
        if b"<TTA>" in texts:
            assert name in ("button:king_care_delete_sleep_data", "erase")
            assert texts[0] == b"<TTA>" and texts[1].startswith(b"<ST")
            assert rows[1][0] - rows[0][0] == 507
        gaps = [later - earlier for (earlier, _), (later, _) in zip(rows, rows[1:], strict=False)]
        assert all(gap >= 200 for gap in gaps), name
    if route in ("king_care", "king_care:s7_single", "king_care:wrapped"):
        for command in ("lease:expire", "lease:stop"):
            texts = [text for _, text in writes[command]]
            assert texts.index(b"<SHLU>") < texts.index(b"<SHLS>") < texts.index(b"<SHLP>")
        reported = [
            value
            for *_, key, value in wire_contract.timeline(case, snapshot["chars"], instant).published
            if key == "king_care_left_head_level"
        ]
        assert max(reported) == 9 and min(reported) == 0 and len(set(reported)) > 5
    else:
        assert not any(text.startswith((b"<SH", b"<SF")) for text in everything) or (
            route == "king_care:combined"
        )
