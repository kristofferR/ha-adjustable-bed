"""MOTECK and UMEC TBA3. Check each class against its own app's frozen vectors."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.moteck_tba3 import build
from tests.test_wire_moteck_tba5 import (
    ADDRESS,
    LOSS,
    LOST_DETAIL,
    NO_MOTOR,
    RECOVERY,
    RX,
    TX,
    check_adapter,
)

_VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/avek/moteck-tba3-vectors.json").read_bytes()
)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("app", "report"), [("moteck_tba3", "A150"), ("umec_tba3", "A151")])
@pytest.mark.parametrize("product", [2, 3, 4, 5])
def test_tba3_independent_class_tables(app: str, report: str, product: int, instant: int) -> None:
    frames = {
        action.replace("foot_", "legs_"): bytes.fromhex(frame).hex()
        for _, action, inputs, frame in _VECTORS[report]
        if inputs == {"class_id": product}
        or (inputs.get("kind") == "default_control" and inputs["class_id"] == product)
    }
    sid = app if product == 3 else f"{app}:class:{product}"
    absent = {"head_up", "head_down"} if product in (2, 4) else set()
    if product != 4:
        absent.add("memory_recall_1")
    gap = 120 if report == "A151" and product in (2, 3) else 80
    check_adapter("moteck_tba3", sid, instant, frames, gap, absent, taps=1, response=False)


@pytest.mark.parametrize("instant", [0, 1])
def test_reversed_shared_head_and_back_only_contribute_once(instant: int) -> None:
    # A150 c3-remapped-duplicate-all. Head and back both reverse physical motor 3.
    sid = "moteck_tba3:class:3:remapped"
    literals = {name: bytes.fromhex(frame).hex() for name, _, _, frame in _VECTORS["A150"]}
    frames = {
        "head_up": "b0051000c02000a5",
        "head_down": "b0051000c0100095",
        "back_up": "b0051000c02000a5",
        "back_down": "b0051000c0100095",
        "legs_up": "b0051000c0010086",
        "legs_down": "b0051000c0020087",
        "all_up": literals["c3-remapped-duplicate-all"],
        "all_down": "b0051000c0120097",
    }
    check_adapter(
        "moteck_tba3",
        sid,
        instant,
        frames,
        80,
        {"memory_recall_1"},
        taps=1,
        response=True,
        address=literals["address-1"],
    )


def test_umec_reverses_the_physical_motor_and_fences_the_lost_key() -> None:
    # A151 class-3-configured-3-all_down uses a different pair from A150.
    _, layout = wire_inputs.case("umec_tba3")
    settings = {
        "product_type": "3",
        "moteck_head_motor": 3,
        "moteck_back_motor": 3,
        "moteck_foot_motor": 2,
        "reverse_motor_3": True,
    }
    recipe = build(Route("umec_tba3", None, "independent", layout, settings))
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", TX, b"", 0, notify)
    bed.respond("write", RX, bytes.fromhex(ADDRESS), 7, notify)
    with pytest.raises(ValueError, match="layout"):
        bed.respond("write", RX, bytes.fromhex("b0051000c02a00af"), 14, notify)
    bed.respond("write", RX, bytes.fromhex("b0051000c018009d"), 14, notify)
    bed.respond("before", "-", b"", 150, notify)
    for t in (150, 270):
        bed.respond("write", RX, bytes.fromhex("b0051000c0100095"), t, notify)
    bed.respond("disconnect", "-", b"", 305, notify)
    assert bed.intended(LOSS, "BedNotConnectedError", LOST_DETAIL, declared=True)
    assert not bed.intended(LOSS, "BedNotConnectedError", LOST_DETAIL, declared=False)
    assert not bed.intended(LOSS, "BedNotConnectedError", "different", declared=True)
    assert not bed.intended(RECOVERY, "BedNotConnectedError", LOST_DETAIL, declared=True)


@pytest.mark.parametrize("app", ["moteck_tba3", "umec_tba3"])
def test_high_word_class_five_has_no_memory_despite_its_label(app: str) -> None:
    _, layout = wire_inputs.case(app)
    assert not build(Route(app, None, "any", layout, {"product_type": "6"}))
    assert not build(Route(app, None, "any", layout, {"moteck_head_motor": 0}))
    for product in ("4", "5"):
        recipe = build(Route(app, None, "any", layout, {"product_type": product}))
        assert recipe
        bed, notify = recipe.bed, Mock()
        bed.respond("subscribe", TX, b"", 0, notify)
        bed.respond("write", RX, bytes.fromhex(ADDRESS), 7, notify)
        recall = bytes.fromhex("b0051000c0020087")
        if product == "5":
            with pytest.raises(ValueError, match="layout"):
                bed.respond("write", RX, recall, 14, notify)
            bed.respond("write", RX, bytes.fromhex("b0051000c0008005"), 14, notify)
        else:
            bed.respond("write", RX, recall, 14, notify)
        reason = bed.intended("memory_recall_1", "ServiceValidationError", NO_MOTOR, declared=False)
        assert bool(reason) == (product == "5")
        assert not bed.intended("memory_recall_1", "ValueError", NO_MOTOR, declared=False)


@pytest.mark.parametrize("sid", ["moteck_tba3", "umec_tba3"])
async def test_only_the_exact_address_request_reopens_the_adapter(sid: str) -> None:
    snapshot = wire_store.load(family="moteck_tba3")
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    snapshot["scenarios"][sid]["info"]["device"][-1][4] = "b0020101b400"
    assert RECOVERY in (await wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
