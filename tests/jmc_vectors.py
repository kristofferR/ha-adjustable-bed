"""Frozen JMC400 frames, the vectors the codec must reproduce.

``jensen`` holds the Adjustable Sleep frames the pre-v5 controller tests froze:
the 2.0.29 audit's PIN, config, motion and preset frames, the 2.0.37 light-off
vector TV078, and the go-to and massage frames of the #631 JMC400 capture. It
adds the frames the wire snapshot records for the ``jensen`` bed type, including
every light and fan level, massage sweeps, the position query, simulated
targets and PIN, and the 2.0.37 Comfort favourite's frames.

``svane_remote`` holds the JMC400 and lamp frames of the accepted Svane Remote
1.8 vectors (``tests/test_svane_artifact_vectors.py``), and the lamp
levels the wire snapshot records for the ``svane`` bed type.

``FROZEN_REPORTS`` are the reports the controller tests feed back: the Jensen
config example, a flat JMC400 position reply and the Svane old-role record.
"""

from __future__ import annotations


def _frames(text: str) -> frozenset[str]:
    return frozenset(text.split())


FROZEN_FRAMES: dict[str, frozenset[str]] = {
    "jensen": _frames(
        # Session: PIN 3060, config request, position query.
        "1e03000600 0a00000000 10ff00000000"
        # STOP, then head and foot up and down, alone and together.
        " 100000000000 100100000000 100200000000 101000000000 102000000000"
        " 101100000000 102100000000 101200000000 102200000000"
        # Flat, device memory save and recall, and the #631 go-to (head 30771, foot 30000).
        " 108100000000 104000000000 108000000000 100433783075"
        # Synthetic wire scenarios. PIN 2048 and the poses saved in app memory.
        " 1e02000408 100430753075 100435768774 100437768574"
        " 10043a76d773 10049d763075"
        # Half travel on one axis (head 30402 or foot 29684), retaining the other.
        " 1004c2763075 1004c2766874 1004c2766a74 1004c276cc74 1004c276d773"
        " 1004c276f473 10043576f473"
        # Massage: off, the #631 sweep (head 6, wave 6), and the snapshot's levels.
        " 120000000000 120600060000"
        " 120005000000 120105000000 120205000000 120305000000 120405000000 120505000000"
        " 120605000000 120705000000 120805000000 120905000000 120a00000000 120a01000000"
        " 120a02000000 120a03000000 120a04000000 120a05000000 120a06000000 120a07000000"
        " 120a08000000 120a09000000 120a0a000000 120a0a010000 120a0a020000 120a0a030000"
        " 120a0a040000 120a0a050000 120a0a060000 120a0a070000 120a0a080000 120a0a090000"
        " 120a0a0a0000"
        # Light off (TV078) and levels 1-10.
        " 130200000032 130201000000 130202000000 130203000000 130204000000 130205000000"
        " 130206000000 130207000000 130208000000 130209000000 13020a000000"
        # Fan levels 0-10.
        " 140000000050 140100000050 140200000050 140300000050 140400000050 140500000050"
        " 140600000050 140700000050 140800000050 140900000050 140a00000050"
        # The 2.0.37 Comfort favourite on box type 2 (TV020-TV067).
        " 100401000100 10040100ea60 100475ee740e 100475eeea60 100476f70100 100476f7740e"
        " 12000000000a 12010000000a 12010100000a 12010105000a 1201010a000a 12020200000a"
        " 12020205000a 12030305000a 12040405000a 12050500000a 12050501000a 12050505000a"
        " 12050605000a 12050705000a 12050805000a 12050905000a 12050a05000a 12060505000a"
        " 12070505000a 12080505000a 12090505000a 120a0505000a 130200000a02 130204000a02"
        " 130206000a02"
    ),
    "svane_remote": _frames(
        # STOP, then head and feet up and down, alone and together.
        "100000000000 100100000000 100200000000 101000000000 102000000000"
        " 101100000000 102100000000 101200000000 102200000000"
        # Svane position, and the Read and TV defaults' recall.
        " 108100000000 100481388113 100482738204"
        # Lamp off, then levels as Java ints: 5, 10, 90, 95, 100, 256 and -1.
        " 130200000000 130205010064 13020a010064 13025a010064 13025f010064 130264010064"
        " 130200010064 1302ff010064"
        # Lamp levels the snapshot adds: 50 and the held adjustment's 85 down to 60.
        " 130232010064 130255010064 130250010064 13024b010064 130246010064 130241010064"
        " 13023c010064"
    ),
}

FROZEN_REPORTS: frozenset[str] = _frames("0a0503080175 10ff30753075 109981388113")
