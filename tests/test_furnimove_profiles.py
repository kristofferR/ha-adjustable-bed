"""Pinned production tables and the artifact's generic JSON parser contract."""

import hashlib
import json

import pytest

from custom_components.adjustable_bed.beds.furnimove.controller import build_furnimove_command
from custom_components.adjustable_bed.beds.furnimove.profiles import (
    FURNIMOVE_PRODUCTION_IDS,
    FURNIMOVE_PROFILES,
    get_furnimove_profile,
)


def test_all_production_rows_match_frozen_encoder_vectors() -> None:
    assert len(FURNIMOVE_PRODUCTION_IDS) == 130
    assert len({FURNIMOVE_PROFILES[key].actions for key in FURNIMOVE_PRODUCTION_IDS}) == 75
    vectors = [
        [
            key,
            index,
            build_furnimove_command(row.keycode).hex(),
            build_furnimove_command(row.keycode, old=True, dot=True).hex(),
            build_furnimove_command(row.keycode, dot=True).hex(),
        ]
        for key in sorted(FURNIMOVE_PRODUCTION_IDS)
        for index, row in enumerate(FURNIMOVE_PROFILES[key].actions)
    ]
    assert len(vectors) == 1636
    # Every row of the 2026-12-06 production capture, through all three frame formats.
    assert (
        hashlib.sha256(json.dumps(vectors, separators=(",", ":")).encode()).hexdigest()
        == "8276df4ce2765244bced8b2f6631208129581e86b4fb616cdb43bbf8f1dcec01"
    )
    semantic = [
        [
            key,
            index,
            row.action,
            row.type,
            row.keycode,
            row.duration_ms,
            row.frequency_ms,
            row.intensity,
        ]
        for key in sorted(FURNIMOVE_PRODUCTION_IDS)
        for index, row in enumerate(FURNIMOVE_PROFILES[key].actions)
    ]
    # Frozen raw-table replay also pins timing, type and intensity carry.
    assert (
        hashlib.sha256(json.dumps(semantic, separators=(",", ":")).encode()).hexdigest()
        == "75e4ca9995219e76126a7179cd2d23f5bbcf3dcf9b34003947309e4cbf0c4bd3"
    )
    for key in FURNIMOVE_PRODUCTION_IDS:
        profile = FURNIMOVE_PROFILES[key]
        assert profile.source == "production"
        assert len(profile.object_sha256) == len(profile.button_sha256) == 64


def test_refreshed_handsets_keep_their_own_bits_and_timing() -> None:
    """Handsets added on 2026-12-06 use their own channel bits, holds and frames."""
    free_elec = get_furnimove_profile("85281")
    assert free_elec.motor_count == 4
    assert build_furnimove_command(free_elec.first("M2Out").keycode).hex() == "040200000004"
    save = get_furnimove_profile("94500").first("MemoSave")
    assert (save.keycode, save.duration_ms, save.frequency_ms) == ("0x00010000", 5000, 200)
    rf34 = get_furnimove_profile("97450").first("Flat")
    assert build_furnimove_command(rf34.keycode, dot=True).hex() == "05020800000000"


def test_local_tables_and_no_unknown_id_fallback() -> None:
    assert len(FURNIMOVE_PROFILES) == 133
    offline = get_furnimove_profile("00000")
    assert len(offline.actions) == 5
    assert offline.first("DisobeyStandbyTime") is None
    assert offline.first("Flat").keycode == "0x10000000"
    first = get_furnimove_profile("280702")
    alias = get_furnimove_profile("280703")
    assert first.actions is alias.actions
    assert len(first.actions) == 9
    assert first.first("Flat").keycode == "0x08000000"
    for key in ("unknown", "82417 ", "01", "9898989898989898"):
        with pytest.raises(ValueError):
            get_furnimove_profile(key)
