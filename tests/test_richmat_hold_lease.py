"""Renewable holds (#483) on the Richmat 6E codec's stream-evidence profiles.

Each case drives the scenario's real controller the way ``timed_move`` does
under a lease, on virtual time. While the lease lives the controller refreshes
its held code at its own interval, past the entry's pulse count; when the lease
expires it sends its STOP; STOP preempts it and motion never resumes. Every
frame is a frozen vector. BedTech, GM Motor and Casper Base declare nothing.
"""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.adjustable_bed.execution import HOLD_CEILING_MS
from custom_components.adjustable_bed.profiles import richmat as profiles
from tests.hold_lease_wire import intervals, leased_hold
from tests.richmat_vectors import FROZEN_FRAMES

WILINKE_STOP = "6e01006edd"
# The wire-snapshot client takes this long per write; loops that wait after
# each write add it to their interval.
WRITE_MS = 7
END_AFTER_S = 5

# Scenario -> (refresh interval in ms, the STOP that follows the hold).
CASES: dict[str, tuple[int, str]] = {
    # The fixed-table routes refresh at the entry's pulse delay, as they always have.
    "richmat:wilinke": (150, WILINKE_STOP),
    "richmat:nordic": (150, "6e"),
    "richmat:prefix55": (150, "5501006ec4"),
    "richmat:prefixaa": (150, "aa01006e19"),
    # The automatic remote code of this scenario selects the compatibility STOP.
    "richmat": (150, "6e01005ecd"),
    "richmat_revive:model_vorm": (100, WILINKE_STOP),
    "richmat_best_mattress:model_bfrm": (100, WILINKE_STOP),
    "richmat_blvd_home:model_eorm": (100, WILINKE_STOP),
    "richmat_harmony:model_t3rm": (100, WILINKE_STOP),
    "richmat_idealbed:model_p6rm": (100, WILINKE_STOP),
    "richmat_thomas:model_6brm": (100, WILINKE_STOP),
    "doctor_sleep": (100, WILINKE_STOP),
    "rmbed": (80, WILINKE_STOP),
    "rm_smart_bed": (80, WILINKE_STOP),
    "fafacasa": (120, WILINKE_STOP),
    "leggett_wilinke": (110, WILINKE_STOP),
    "hjbed": (100, WILINKE_STOP),
    # Eshine's N1 scenario refreshes the bare code at its fixed 100 ms.
    "eshine": (100, "6e"),
}


def test_only_the_stream_rows_declare_a_hold() -> None:
    declared = {
        profile.key
        for profile in (
            *profiles.RICHMAT.values(),
            *profiles.RICHMAT_MH.values(),
            profiles.BEDTECH,
            profiles.LEGGETT_WILINKE,
            profiles.HJBED,
        )
        if profile.execution.hold == "stream"
    }
    assert profiles.BEDTECH.key not in declared
    assert {"richmat_mh_nisco", "richmat_mh_mlily_supreme"} <= declared
    assert {"richmat_mh_thomas", "richmat_mh_posh_lavish"} <= declared
    assert {"richmat_mh_doctor_sleep", "richmat_mh_rmbed", "richmat_mh_rm_smart_bed"} <= declared
    assert "richmat_mh_fafacasa" in declared
    assert len(declared) == 25


async def _timed_move(controller: Any) -> None:
    """The first motor, as ``timed_move`` runs it under a lease."""
    spec = controller.motor_control_specs[0]
    if spec.hold is not None:
        await controller.hold_control(spec.hold.up_control, HOLD_CEILING_MS)
    else:
        await spec.open_fn(controller)


@pytest.mark.parametrize("scenario", sorted(CASES))
async def test_lease_streams_at_the_profile_interval_then_expiry_stops(scenario: str) -> None:
    interval, stop = CASES[scenario]
    wire = await leased_hold(scenario, _timed_move, end_after_s=END_AFTER_S, end="expire")

    held = {write.data.hex() for write in wire.held}
    assert len(held) == 1, held
    # Open-ended: the refresh outlives the entry's finite pulses and spans the lease.
    assert wire.pulse_count * interval < END_AFTER_S * 1000
    assert len(wire.held) >= END_AFTER_S * 1000 // (interval + WRITE_MS)
    assert intervals(wire.held) <= {interval, interval + WRITE_MS}
    assert [write.data.hex() for write in wire.after] == [stop]
    assert held | {stop} <= FROZEN_FRAMES[wire.profile_key]


@pytest.mark.parametrize("scenario", sorted(CASES))
async def test_stop_preempts_the_lease_without_resuming_motion(scenario: str) -> None:
    _interval, stop = CASES[scenario]
    wire = await leased_hold(scenario, _timed_move, end_after_s=1, end="stop")
    (held,) = {write.data.hex() for write in wire.held}
    after = [write.data.hex() for write in wire.after]
    assert held not in after
    # Explicit Stop also presses the all-off key of an app that has one.
    assert after[-1] == stop and set(after) - {stop} <= {"6e010047b6"}


@pytest.mark.parametrize("scenario", ["richmat:wilinke", "richmat_revive:model_vorm"])
async def test_without_a_lease_the_move_stays_finite(scenario: str) -> None:
    wire = await leased_hold(
        scenario, _timed_move, end_after_s=END_AFTER_S, end="expire", leased=False
    )
    assert len(wire.held) <= wire.pulse_count + 1
    assert not wire.after


@pytest.mark.parametrize("end_after_s", (0.05, 0.15))
async def test_motionflex_lease_release_depends_on_the_first_tick(end_after_s: float) -> None:
    wire = await leased_hold(
        "motionflex:series_1:w1", _timed_move, end_after_s=end_after_s, end="expire"
    )
    if end_after_s < 0.1:
        assert not wire.held and not wire.after
    else:
        assert [(write.at_ms, write.data.hex()) for write in wire.held] == [(100, "6e01002493")]
        assert [write.data.hex() for write in wire.after] == [WILINKE_STOP]


@pytest.mark.parametrize("leased", [True, False])
async def test_rmcontrol_sustain_press_refreshes_until_the_lease_ends(leased: bool) -> None:
    """RMControl (rmc2) holds its catalog motion at the app's 100 ms cadence."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.adjustable_bed.beds.rmcontrol.controller import RmcontrolController
    from custom_components.adjustable_bed.command_scheduler import (
        _CURRENT_COMMAND_CONTEXT,
        CommandContext,
        CommandKind,
        HoldLease,
    )

    coordinator = MagicMock()
    coordinator.motor_pulse_count = 2
    coordinator.cancel_command = asyncio.Event()
    controller = RmcontrolController(coordinator, "A0RM", is_wilinke=True)
    assert controller.execution.hold == "stream"
    controller.write_command = AsyncMock()
    context = CommandContext(
        scheduler_token=object(),
        cancel_event=coordinator.cancel_command,
        admitted_stop_epoch=0,
        intent_id="lease",
        kind=CommandKind.HOLD if leased else CommandKind.COMMAND,
        group_id=None,
        resources=frozenset({"motor:feet"}),
        lease=HoldLease(owner="card", generation=1, action="up", duration_s=1) if leased else None,
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        await controller.move_feet_up()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    held, release = controller.write_command.call_args_list
    expected = HOLD_CEILING_MS // 100 + 1 if leased else 2
    assert held.kwargs == {"repeat_count": expected, "repeat_delay_ms": 100}
    assert release.args == (bytes.fromhex("6e 01 00 6e dd"),)
    assert {held.args[0].hex(), release.args[0].hex()} <= FROZEN_FRAMES["richmat_wilinke"]


@pytest.mark.parametrize(("product", "hold"), [("A0RM", "stream"), ("OWRM", None), ("OVRM", None)])
def test_rmcontrol_declares_a_hold_only_for_sustain_press_motors(
    product: str, hold: str | None
) -> None:
    """Short-press products send one frame and STOP, so a lease could not sustain them."""
    import asyncio
    from unittest.mock import MagicMock

    from custom_components.adjustable_bed.beds.rmcontrol.controller import RmcontrolController

    coordinator = MagicMock()
    coordinator.cancel_command = asyncio.Event()
    controller = RmcontrolController(coordinator, product, is_wilinke=True)
    assert controller.motor_control_specs
    assert controller.execution.hold == hold
