"""One owner per scenario, independent replay files and lossless joins."""

from __future__ import annotations

import json

import pytest

from scripts import wire_snapshot as wire
from scripts import wire_store as store


def _row(family: str, uuid: str) -> dict:
    return {
        "module": f"{family}.controller", "bed_type": family, "published": [], "device": [],
        "commands": {"probe": {"status": "ok", "writes": [[0, uuid, True, "01", 1, 0]]}},
    }


@pytest.fixture
def parts(tmp_path):
    original = wire.render({
        "schema": 4, "capture": {"latency_ms": 7},
        "scenarios": {"one": _row("a", "12345678-abcd"), "two": _row("b", "abcdef12-cdef")},
    }, previous={})
    store.split(json.loads(original), tmp_path)
    return tmp_path, original


def test_split_join_and_new_uuid_collisions_preserve_other_families(parts) -> None:
    root, original = parts
    assert store.join(root) == original
    with pytest.raises(ValueError, match="empty"):
        store.split(json.loads(original), root)
    untouched = (root / "a.json").read_bytes()
    part = root / "b.json"
    raw = store.expand(json.loads(part.read_text()))
    raw["scenarios"]["two"]["commands"]["probe"]["writes"][0][1] = "12345678-eeee"
    part.write_text(wire.render(raw, previous=json.loads(original)["chars"], isolated=True))
    combined = json.loads(store.join(root))
    assert combined["chars"] == {"12345678": "12345678-abcd", "12345678-eeee": "12345678-eeee"}
    assert (root / "a.json").read_bytes() == untouched
    assert combined["scenarios"]["one"] == json.loads(original)["scenarios"]["one"]


def test_incomplete_or_contaminated_exports_fail_closed(parts) -> None:
    root, _ = parts
    shard = root / "b.json"
    raw = shard.read_text()
    shard.unlink()
    with pytest.raises(ValueError, match="missing"):
        store.join(root)
    for field, value, message in (
        ("capture", {}, "settings"), ("scenarios", {}, "scenario list"),
        ("chars", {"abcdef12": "different"}, "UUID alias"),
    ):
        data = json.loads(raw)
        data[field] = value
        shard.write_text(json.dumps(data))
        with pytest.raises(ValueError, match=message):
            store.join(root)
    data = json.loads(raw)
    data["scenarios"]["two"]["info"]["module"] = "a.controller"
    shard.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="wrong controller"):
        store.join(root)


def test_receiver_registration_rejects_ambiguous_routes(monkeypatch) -> None:
    from scripts import wire_beds

    registry = wire_beds._factories()
    assert wire_beds.create("keeson", "unrelated", "unrelated", {}) is None
    monkeypatch.setitem(registry, "linak", registry["linak"] * 2)
    with pytest.raises(ValueError, match="multiple wire models"):
        wire_beds.create("linak", None, "linak", {})
