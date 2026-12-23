"""Pin complete sessions of the Fangchuibo mattress for every layout."""

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.fangchuibo import NOTIFY, WRITE, seal
from tests import fangchuibo_vectors as v

ROUTES = ("fangchuibo", "fangchuibo:fixed", "fangchuibo:single")


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("instant", (0, 1))
def test_sessions(route, instant):
    snapshot = wire_store.load(family="fangchuibo")
    assert set(snapshot["scenarios"]) == set(ROUTES)
    entry = snapshot["scenarios"][route]
    wire_store.require_full(entry)
    writes: dict[str, list[tuple[int, bytes]]] = {}
    session = wire_contract.timeline(entry, snapshot["chars"], instant)
    for op in session.operations:
        if op.kind == "notify":
            assert op.characteristic == NOTIFY
            continue
        assert op.characteristic == WRITE and op.kind is False
        assert op.payload == seal(op.payload[:-2]) and op.payload[0] == 1
        # Reading, one register or both sides. Never Wi-Fi setup or a firmware update.
        assert op.payload[1] in (3, 6, 16)
        writes.setdefault(op.command, []).append((op.at_ms, op.payload))
    # Every frame is answered, and the reports reach the entities.
    replies = [row for row in session.device if row[2] == "notify"]
    assert len(replies) == sum(map(len, writes.values()))
    key = "fangchuibo_left_firmness" if route == "fangchuibo" else "fangchuibo_firmness"
    assert set(range(-9, 6)) <= {value for *_, name, value in session.published if name == key}
    read = bytes.fromhex(v.READ)
    assert [data for _, data in writes["connect"]] == [read]
    for name, rows in writes.items():
        frames = [data for _, data in rows]
        changes = [data for data in frames if data != read]
        # Every change starts from a fresh report.
        assert frames[0] == read, name
        if entry["commands"][name]["status"] == "error":
            assert not changes, name
        if len(rows) == 3:
            (_, _), (at, _), (after, last) = rows
            assert last == read and after - at >= 150, name
    firmest = v.FIRMNESS[6 if route == "fangchuibo" else 8][-1]
    for hold in ("lease:expire", "lease:stop"):
        assert [data.hex() for _, data in writes[hold]] == [v.READ, firmest]
