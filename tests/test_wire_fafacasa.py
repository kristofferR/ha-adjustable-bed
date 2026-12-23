"""花花卡莎: its synthetic control box, and what the captured layouts sent it."""

from __future__ import annotations

import pytest

from scripts import wire_store
from scripts.wire_beds._fafacasa import Fafacasa
from tests.fafacasa_vectors import FROZEN_FRAMES, QUERIES

TX, RX, END = "tx", "rx", "6e01006edd"
_IDS = (
    "fafacasa", "fafacasa:aroma", "fafacasa:light", "fafacasa:model_6brm", "fafacasa:model_tzrm",
    "fafacasa:named",
)


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="richmat_mh")


def box(layout: str):
    model, replies = Fafacasa(layout, TX, RX), []

    def send(frame: str, at: int = 0) -> None:
        model.respond("write", TX, bytes.fromhex(frame), at, lambda _uuid, d: replies.append(d.hex()))

    model.respond("subscribe", RX, b"", 0, lambda *_: None)
    return model, send, replies


def test_the_box_wants_the_five_questions_and_the_apps_rhythm() -> None:
    model, send, replies = box("uzrm")
    with pytest.raises(ValueError, match="expected question 0"):
        send("6e01002493")
    for question in QUERIES:
        send(question)
    assert replies[0] == "6e09010078" and replies[1].startswith("5e1a0001") and len(replies) == 2
    send("6e01002493", 1000)
    with pytest.raises(ValueError, match="80 ms after"):
        send("6e01002493", 1080)
    send("6e01002493", 1120)
    send(END, 1120)
    assert model.key is None
    for wrong, why in (("6e01003cab", "not on this layout"), ("6e01002494", "checksum"), ("6e9a000008", "unexpected")):
        with pytest.raises(ValueError, match=why):
            send(wrong, 2000)


@pytest.mark.parametrize("sid", _IDS)
def test_every_scenario_is_a_full_two_way_capture(snapshot, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case, snapshot)
    writes = [w for w in case["commands"]["connect"]["writes"] if w[2] != "notify"]
    assert [w[3] for w in writes] == list(QUERIES)
    # Held for two seconds under a lease, then one END at once.
    assert [w[2:] for w in case["commands"]["lease:expire"]["writes"]] == [
        [w[2], frame, *rest]
        for w, (frame, *rest) in zip(
            case["commands"]["lease:expire"]["writes"], (("6e01002493", 17, 120), (END, 1, 0)), strict=True
        )
    ]


def test_keys_and_mattress_settings_are_the_reports_frames(snapshot) -> None:
    for sid in _IDS:
        for name, command in snapshot["scenarios"][sid]["commands"].items():
            for write in command.get("writes", ()):
                frame = write[3]
                if write[2] == "notify" or name.startswith(("alarm:", "mattress_alarm:", "light_color")):
                    continue  # Times and colours have their own vectors.
                assert frame in FROZEN_FRAMES or name.startswith(("aroma", "number:")), (sid, name, frame)
