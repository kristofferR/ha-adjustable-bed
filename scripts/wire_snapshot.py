#!/usr/bin/env python3
"""Capture the BLE traffic every bed controller produces for a fixed command plan.

Purpose: refactors of a protocol family (v5 protocol split, #742) must keep the
wire output unchanged. This tool builds each bed type and route through the real
``create_controller`` factory, drives a command plan against a recording BLE
client and writes the result as a deterministic JSON snapshot.
``tests/test_wire_snapshot.py`` fails when a fresh capture differs from it.

Recorded per event: characteristic UUID, kind, payload (hex), order and virtual
time. The kind is the ``response`` flag (``true``/``false``/``null``) for a GATT
write, or ``notify``, ``unnotify``, ``read``, ``pair`` or ``disconnect``. Consecutive identical
events with a constant spacing collapse into one run:
``[t_ms, char, kind, hex, count, interval_ms]``.

Schema 4 adds these replay inputs and outputs:

- ``capture`` holds frozen UTC instants and IANA zones, the random seed, transport
  defaults, write latency, drain, hold and command limits (ms) and clock settling
  counts. Reject incompatible harness settings. Overlay each ``info.setup.entry_data``
  on ``capture.entry_defaults``. Manufacturer data maps decimal IDs to hex payloads.
  GATT service pairs retain handle order. A pool expands to one service per UUID,
  each with the whole pool as characteristics. Properties use the UUID override,
  then "*", then the capture default. ``pulse`` is [count, delay_ms].
  With ``setup.cache_feedback``, retain the latest position and state per
  key for the controller to read back, including single-key publications.
  Older plans have only ``cache_updates``, which retains batched state when
  true. Both record every publication independently of the cache.
- ``info.entropy`` (when used) records [operation, size, value] in draw order.
  bits, below and index give unsigned hex integers with the bit count
  or exclusive limit. index selects an element of an ordered collection.
  bytes and hex carry a byte count and exact hex bytes. fraction gives a
  hex floating point value with 53 bits of precision. Restart at each instant.
  Values are synthetic. Replay needs no matching pseudo-random generator.
- ``commands`` retain execution order. Offsets are relative to the command's
  ``at_ms``, except background writes, which use scenario time. Expand ``same``
  from an earlier command named in ``as`` at the new start time. Always run
  the alias's own call, comparing its outcome to the referenced run.
  Interleave background writes at their 1-based ``operation_ids`` in the expanded sequence. A timestamp
  alone cannot order simultaneous operations. Omit unsupported probes with
  no wire effects unless they were previously represented by an alias.
- ``info.device`` lists [absolute_ms, trigger, kind, UUID, hex, subscription?].
  Trigger is the 1-based operation in the expanded GATT stream (including reads
  and subscriptions), or "before:<command>". Subscription indices start at 0.
  Read values include empty reads. Subscription and read notifications use
  call_soon, write replies arrive on completion, boundary inputs arrive inline.
  The settle_notifications startup step drains subscription callbacks
  before the first command. A disconnect ends the link. An extra "link_loss"
  means an unsolicited drop, which also invalidates the controller immediately.
  Reconnect records the preceding command and the fresh controller's startup
  hooks. Handles start at 1 and advance for each service then its characteristics.
  A read_error has an empty value and the BleakError detail as a final field.
  first_handle changes the base for the new link. entry_u64 overlays persisted
  config values as unsigned hex integers.
  Operation and subscription ordinals continue across links. Synthetic bcrypt
  sessions use the salt in setup. Replay checks delivery times and order.
- ``info.published`` lists [absolute_ms, device_events_so_far, position|state,
  key, value]. Publications include commanded state as well as parsed reports.
  A value can be null. Binary and date-like values use hex and iso objects.
  A third kind, diagnostic, samples the public protocol_diagnostics fields
  named by the connect call's observe_after_notify list, in order, immediately
  after each notification callback. These snapshots are distinct from state
  callbacks and may include an unchanged or partially assembled record.
  A call can also name fields under ``observe_after`` to sample once the
  operation has finished, including any deferred state commit.
  If ``position_pairs`` is present, two consecutive axis pairs from the same
  instant and input may arrive in either side order. Store them in the listed
  order. Preserve each pair's internal order and every other publication.
- A pilot row's zero-based ``step`` preserves order even in unordered JSON maps.
  Repeated labels use distinct row IDs (the second occurrence gets #2,
  then #3 and so on). A suffixed row records its original label in ``name``.
  Reserve ``connect``, ``background``, ``lease:expire`` and ``lease:stop``.
  The label (``name`` if present, otherwise the row ID) selects overrides
  from ``capture.exceptions``. A null hold cap disables automatic release.
  All other operations come from the call, including each reconnect.
  Its ``call`` describes a method with args and kwargs, an entity
  with a key and action/value, ordered startup hooks, or background traffic.
  A climate entity supplies one of power (boolean) or temperature (degrees
  Celsius). Pass null for the unselected argument.
  A ``steps`` list executes in order within that same command, sharing
  the budget, cancellation signal and start time. Stop at the first error.
  Each attempted step appends [offset_ms, foreground_operations_so_far]
  to ``step_starts`` in the result. Both counts are relative to this command.
  Alarm reference ``local_start`` is the frozen UTC instant converted to the
  indicated Home Assistant zone. A STOP wraps a move with a delay and scheduler
  flag. A lease wraps a move with its mode, ceiling, duration and end offset.
  Its resource defaults to motor:back. An optional ``renew_after_ms`` resets
  the live deadline to this offset plus duration. Expiry signals cancellation. STOP also
  cancels the task and calls stop_all.
  ``ended_ms`` is the observed offset, ``before_release`` the number of expanded
  operations preceding cancellation. ``no_lease`` identifies finite-only
  routes or an explicitly refused connection. A ``refusal`` on the connect
  call pins the expected exception type and message. A refused selection
  may retain downstream probes without traffic. A connect_only refusal
  records exactly the stated number of rejected reads at the given UUID.
  When present, scanner records a connectable proxy's backend, source and
  RSSI. setup.advertisement_hex holds the raw advertising structures.
  async_on_connect runs the controller's session hook, including any requested
  subscription. A {"wait_ms": n} step advances virtual time by n ms, allowing
  asynchronous setup writes and their callbacks to finish.
  The hold_probe mode runs an explicit timed method under a
  test lease when the controller advertises no renewable execution mode.
  The ``finite_probe`` mode exercises the lease cancellation paths during a short
  tap without claiming renewable movement. A tuple argument uses {"tuple": [...]}.
  ``intended`` explains a specific rejected probe. Its outcome still has to match.
- ``info.second`` overlays instant 1 on the first capture. Run the same ordered
  plan on a fresh connection. Replace only the listed commands (full UUIDs)
  and any changed device or publication stream. For equal-length streams,
  ``device_changes`` and ``published_changes`` are [zero-based index, new row]
  patches. An empty delta records a completed run with the same events.
- The replay client never reads the scenario catalog, layouts or fake replies.
  This pilot still uses the Python plan for scenarios without stored calls.

Usage::

    uv run --no-sync python scripts/wire_snapshot.py             # rewrite snapshot
    uv run --no-sync python scripts/wire_snapshot.py --check     # diff against it
    uv run --no-sync python scripts/wire_snapshot.py --replay   # replay only
    uv run --no-sync python scripts/wire_snapshot.py --list      # list scenarios

A deliberate wire change (a bug fix) regenerates the snapshot in the same PR so
the diff is reviewed. A pure refactor must leave it untouched.

How it works, and where it stops:

- The coordinator is a stub owned by this script. Pulse count and delay come from
  ``get_motor_pulse_defaults(bed_type, variant)``, as the real coordinator does.
  Controllers are driven directly, so cover-level hold loops are not exercised.
  Every command ends by itself within ``HOLD_CAP_S`` of virtual time or is
  released then, like a STOP request. Leased commands share the expiry and STOP
  paths of ``tests/hold_lease_wire.py`` instead.
- Time is virtual: ``asyncio.sleep``/``wait``/``wait_for``/``timeout``/
  ``timeout_at``, the loop clock and ``call_later`` run on a fake clock that only
  advances once runnable work has gone quiet. Wall-clock time is frozen to follow
  it. A command still running after ``COMMAND_BUDGET_S`` of virtual time is
  recorded as ``timeout``. Nothing depends on real time or CPU speed.
- The command plan: every motor axis, the standard presets, every memory slot up
  to ``memory_slot_count``, lights and massage, then one representative call of
  every other implemented ``BedController`` action (each option of option-taking
  ones), every controller-declared button, select option, switch state and number bound, and a
  STOP pressed partway through each cover movement. See ``plan_commands``.
- Capture reads each family's independent scenario and GATT inputs from
  ``tests/fixtures/wire_inputs/<family>.json``. A layout is keyed by scenario
  ID or its explicit ``layout_id``. Layouts used across families belong in
  ``_shared.json``. Replay uses the saved setup directly.
- A command the controller declares (through its capability properties, motor
  specs or entity specs) that does not succeed is listed in the scenario's
  ``gaps`` unless the rejection is intended. Every event it did record stays in
  the snapshot, whatever its status.
- Run ``uv run --no-sync python -I -S scripts/wire_contract.py FILE`` to
  decode both timelines with the standard library alone. On a mixed export
  use ``--planned-only`` to count and skip unconverted cases. No input
  is inferred from application code. Use --replay to test the controller.
- Pass ``--require-full`` with --check or --replay to reject incomplete
  scenarios before replay can fall back to the original plan. It checks the
  tracker level, steps, aliases and command selection at both instants.
- Use ``--only ID ... --check`` or ``--family NAME --check`` for a focused
  check with the same replay and seed requirements. Update only one family
  with ``--family NAME --update-family``. The committed files under
  ``tests/fixtures/wire_snapshot/`` are independent snapshots. Export one
  canonical file with ``python -m scripts.wire_store join tests/fixtures/wire_snapshot /tmp/export.json``.
- ``--check`` runs capture under two hash seeds and replays the committed file
  in a separate process. Hash differences outside ``SEED_DEPENDENT`` fail.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import copy
import datetime
import difflib
import faulthandler
import functools
import inspect
import json
import logging
import math
import os
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Generator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace, coroutine
from typing import Any, cast
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = 4

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import wire_beds, wire_calls, wire_contract, wire_store  # noqa: E402
from scripts.wire_contract import same_json  # noqa: E402
from scripts.wire_inputs import Scenario, build_scenarios, decode_factory, load_inputs  # noqa: E402
from scripts.wire_store import SNAPSHOT_DIR, render, visible  # noqa: E402

# Held in a tuple so freezegun, which patches module attributes, leaves it real.
_REAL_CLOCK = (time.perf_counter,)

# A held command (one that repeats until STOP) is stopped after this much virtual time.
# Long enough for every bounded preset and recall to finish on its own.
HOLD_CAP_S = 50.0
# Virtual time a command or the connect hooks may take before counting as stuck.
COMMAND_BUDGET_S = 60.0
# Finite scenes with their own waits: (release time or no cap, completion limit).
COMMAND_LIMITS: dict[str, tuple[float | None, float]] = {
    "button:stareep_fi_flexible_help_stand": (190.0, 195.0),
    "button:softide_335_start_waist_care": (None, 910.0),
}
RANDOM_SEED = 0
# Consecutive yields without activity (a task created, an event recorded, a sleeper
# registered) before a sleeper may advance virtual time, and the same for a timeout.
SETTLE_YIELDS = 20
TIMEOUT_SETTLE_YIELDS = 200
# Hard cap on yields per settle, so a body that never goes quiet cannot hang a capture.
MAX_SETTLE_YIELDS = 20000
# Every stubbed GATT write takes this long, so pacing that absorbs write latency and
# pacing that adds to it land at different offsets.
WRITE_DURATION_S = 0.007
# Virtual time a scenario keeps running after its last command, so delayed work the
# final command scheduled (a follow-up write, a retry) is captured before cleanup.
DRAIN_WINDOW_S = 2.0
# Tasks inherit the phase that created them, so an event caused later by a task from
# an earlier phase (a delayed retry, a keepalive) is recorded as background.
PHASE: contextvars.ContextVar[int] = contextvars.ContextVar("wire_snapshot_phase", default=0)

FROZEN_NOW = "2026-01-02 03:04:05"
FROZEN_BASE = datetime.datetime.fromisoformat(FROZEN_NOW)
SECOND_UTC = "2026-07-15 20:34:56"
SECOND_ZONE = "Asia/Kathmandu"

MOTORS: tuple[str, ...] = (
    "head",
    "back",
    "legs",
    "feet",
    "lumbar",
    "neck",
    "pillow",
    "tilt",
    "hip",
    "bed_height",
)

# ---------------------------------------------------------------------------
# Command plan
# ---------------------------------------------------------------------------

# Capability flag declaring a no-argument action, where the integration has one.
ACTION_FLAGS: dict[str, str] = {
    "stop_all": "supports_stop_all",
    "preset_flat": "supports_preset_flat",
    "preset_zero_g": "supports_preset_zero_g",
    "preset_anti_snore": "supports_preset_anti_snore",
    "preset_tv": "supports_preset_tv",
    "preset_reading": "supports_preset_reading",
    "preset_yoga": "supports_preset_yoga",
    "preset_both_up": "supports_preset_both_up",
    "preset_relaxing_bedtime": "supports_relaxing_bedtime",
    "lights_toggle": "supports_light_toggle_control",
    "lights_on": "supports_discrete_light_control",
    "lights_off": "supports_explicit_light_off_control",
    "underbed_lights_on": "supports_under_bed_lights",
    "underbed_lights_off": "supports_under_bed_lights",
    "underbed_lights_toggle": "supports_under_bed_lights",
    "massage_off": "supports_massage_off_control",
    "massage_toggle": "supports_massage_toggle_control",
    "massage_head_toggle": "supports_head_massage_toggle_control",
    "massage_foot_toggle": "supports_foot_massage_toggle_control",
    "massage_intensity_up": "supports_massage_intensity_up_control",
    "massage_head_up": "supports_head_massage_intensity_step_control",
    "massage_head_down": "supports_head_massage_intensity_step_control",
    "massage_foot_up": "supports_foot_massage_intensity_step_control",
    "massage_foot_down": "supports_foot_massage_intensity_step_control",
    "massage_mode_step": "supports_massage_mode_step_control",
    "massage_wave_next": "supports_massage_wave_direction_control",
    "massage_wave_previous": "supports_massage_wave_direction_control",
    "massage_wave_frequency_up": "supports_massage_wave_frequency_control",
    "massage_wave_frequency_down": "supports_massage_wave_frequency_control",
    "massage_circulation_full_body": "supports_circulation_massage",
    "massage_circulation_head": "supports_circulation_massage",
    "massage_circulation_hip": "supports_hip_circulation_massage",
    "massage_circulation_lumbar": "supports_lumbar_circulation_massage",
    "massage_circulation_leg": "supports_circulation_massage",
    "child_lock_toggle": "supports_child_lock",
    "impulse_toggle": "supports_impulse_control",
    "sync_clock": "supports_clock_sync",
    "set_control_mode_press_and_hold": "supports_control_mode_configuration",
    "set_control_mode_press_and_release": "supports_control_mode_configuration",
    "cancel_sleep_timer": "supports_sleep_timer",
    "cancel_alarm_timer": "supports_alarm_timer",
    "wake": "supports_wake_control",
    "stop_wake_routine": "supports_wake_routine",
    "reset_defaults": "supports_reset_defaults",
    "factory_reset": "supports_factory_reset",
    "solace_music_toggle": "supports_solace_audio",
    "solace_music_off": "supports_solace_audio",
    "rmcontrol_query_alarms": "supports_rmcontrol_alarm",
    "rmcontrol_query_anti_snore": "supports_rmcontrol_anti_snore",
}

# No-argument base methods that are connection plumbing, not user actions.
NOT_ACTIONS = frozenset(
    {
        "async_discover_capabilities",
        "start_notify",
        "stop_notify",
        "read_bed_presence_cached",
        "async_validate_linked_readiness",
        "async_refresh_auth",
        "async_resume_session",
        "stop_keepalive",
    }
)

# Actions declared on BedController after this plan was frozen. They run last,
# after every other command, so the rows before them keep their virtual timing.
LATE_ACTIONS = frozenset(
    {
        "auxiliary_action",
        "massage_circulation_lumbar",
        "preset_incline",
        "preset_lounge",
        "preset_swing",
        "turn_footwarming_off",
        "turn_footwarming_on",
        "turn_thermal_off",
        "turn_thermal_on",
    }
)

# No-argument actions that moved from BedController to their family's controller
# after this plan was frozen. They keep their place in the name-ordered plan.
FAMILY_ACTIONS = frozenset(
    {
        "cancel_alarm_timer",
        "cancel_sleep_timer",
        "preset_yoga",
        "rmcontrol_query_alarms",
        "rmcontrol_query_anti_snore",
        "solace_music_off",
        "solace_music_toggle",
    }
)

# Controllers whose clock moved to ``sync_clock`` after this plan was frozen. It
# runs last for them, so the rows before it keep their virtual timing and sequence.
LATE_CLOCK_SYNC = frozenset(
    {
        "DoubleSleepController",
        "GmmotorController",
        "GoodVibeController",
        "HJBedController",
        "LuunaController",
        "MajesticHomeController",
        "MlilyRemoteController",
        "MotionBedController",
        "OkimikiController",
        "RichmatAppController",
        "SleepController",
        "SonicSleepController",
        "SutaController",
    }
)

Call = Callable[[Any], Awaitable[Any]]


@dataclass(frozen=True)
class Command:
    name: str
    call: Call
    # Whether the controller declares the command (a capability property or a
    # motor spec says the integration exposes it). A declared command that fails,
    # or a declared movement that writes nothing, is a coverage gap.
    declared: bool = False
    movement: bool = False

    def is_gap(self, status: str) -> bool:
        if not self.declared:
            return False
        return status != "ok" if self.movement else status not in {"ok", "no_writes"}


def _index_plan(plan: list[Command]) -> dict[str, Command]:
    """Keep every occurrence. Names can describe more than one actual command."""
    seen: dict[str, int] = {}
    indexed = {}
    for command in plan:
        label = command.name
        seen[label] = number = seen.get(label, 0) + 1
        key = label if number == 1 else f"{label}#{number}"
        if key in indexed or key in {"connect", "disconnect", "background"} or key.startswith(("lease:", "reconnect:")):
            raise ValueError(f"wire row ID collision: {key}")
        indexed[key] = command
    return indexed


def _overrides(controller: Any, method: str) -> bool:
    from custom_components.adjustable_bed.beds.base import BedController

    impl = getattr(type(controller), method, None)
    return impl is not None and impl is not getattr(BedController, method, None)


def _flag(controller: Any, name: str | None) -> bool:
    if name is None:
        return False
    try:
        return bool(getattr(controller, name))
    except Exception:  # noqa: BLE001 - a property that cannot answer declares nothing
        return False


def _value(controller: Any, name: str, default: Any) -> Any:
    try:
        return getattr(controller, name)
    except Exception:  # noqa: BLE001
        return default


def _method(name: str, *args: Any, **kwargs: Any) -> Call:
    return lambda ctrl: getattr(ctrl, name)(*args, **kwargs)


# Virtual time into a movement at which the user presses STOP.
STOP_AFTER_S = 0.3


def _stopped(call: Call, *, scheduled: bool = False, after_s: float = STOP_AFTER_S) -> Call:
    """Run a movement and STOP it after a delay, as ``async_stop_command`` does.

    The coordinator bumps the cancel counter, sets ``cancel_command``, waits for the
    running command's cleanup to release the wire, then sends ``stop_all``.
    """

    async def run_scheduled(ctrl: Any) -> None:
        from custom_components.adjustable_bed.command_scheduler import (
            CommandIntent,
            DeviceCommandScheduler,
        )

        coordinator = ctrl._coordinator  # noqa: SLF001
        scheduler = DeviceCommandScheduler("wire-snapshot")

        async def move(context: Any) -> None:
            async with coordinator._command_lock:
                coordinator.cancel_command = context.cancel_event
                await call(ctrl)

        async def stop(_context: Any) -> None:
            async with coordinator._command_lock:
                await ctrl.stop_all()

        previous_cancel = coordinator.cancel_command
        try:
            handle = await scheduler.enqueue(CommandIntent(move))
            await asyncio.sleep(after_s)
            await scheduler.admit_stop(stop)
            await handle.future
        finally:
            coordinator.cancel_command = previous_cancel

    async def run(ctrl: Any) -> None:
        coordinator = ctrl._coordinator  # noqa: SLF001
        movement = asyncio.ensure_future(call(ctrl))
        await asyncio.sleep(after_s)
        coordinator.cancel_counter += 1
        coordinator.cancel_command.set()
        await asyncio.gather(movement, return_exceptions=True)
        await ctrl.stop_all()

    return run_scheduled if scheduled else run


async def _flex_overlapping_motors(controller: Any) -> None:
    """Record Flex Remote's back + legs stream and its partial release."""
    from custom_components.adjustable_bed.command_scheduler import (
        DeviceCommandScheduler,
        StreamMember,
        current_command_context,
    )

    coordinator = controller._coordinator
    scheduler = DeviceCommandScheduler("flex-remote-wire")
    resources = controller.execution.concurrent

    async def run(body: Any) -> None:
        context = current_command_context()
        assert context is not None
        original_cancel = coordinator.cancel_command
        coordinator.cancel_command = context.cancel_event
        try:
            await body(controller)
        finally:
            coordinator.cancel_command = original_cancel

    async def press(motor: str, duration: float) -> None:
        await scheduler.execute_stream_member(
            StreamMember(
                motor=motor, resource=f"motor:{motor}", action="up",
                deadline=math.inf, duration_s=duration,
            ),
            resources,
            run,
        )

    back = asyncio.create_task(press("back", 0.3))
    await asyncio.sleep(0.12)
    await asyncio.gather(back, press("legs", 0.4))


def _base_actions() -> list[str]:
    """Public no-argument actions of ``BedController``, in name order."""
    from custom_components.adjustable_bed.beds.base import BedController

    names = []
    for name, fn in inspect.getmembers(BedController, inspect.iscoroutinefunction):
        params = list(inspect.signature(fn).parameters.values())[1:]
        if name.startswith("_") or name in NOT_ACTIONS | LATE_ACTIONS:
            continue
        if all(p.default is not inspect.Parameter.empty for p in params):
            names.append(name)
    return sorted({*names, *FAMILY_ACTIONS})


def plan_commands(
    controller: Any, *, stop_during_timed_move: bool = False,
    local_time: datetime.datetime | None = None,
) -> list[Command]:
    """The command plan for one controller.

    The first block keeps the order of the original plan so earlier captures stay
    comparable; everything after it only adds coverage.
    """
    from custom_components.adjustable_bed.beds.casper_base.controller import CasperBaseController

    slots = max(int(_value(controller, "memory_slot_count", 0) or 0), 1)
    mlily_classic = controller._coordinator.bed_type == "mlily_classic"
    svenson = type(controller).__name__ == "SvenSonController"
    save = (
        "program_memory_confirmed" if controller.memory_programming_requires_confirmation
        else "program_memory"
    )
    specs: tuple[Any, ...] = ()
    if _flag(controller, "supports_motor_control") and not _flag(
        controller, "has_discrete_motor_control"
    ):
        specs = tuple(_value(controller, "motor_control_specs", ()))

    plan: list[Command] = []
    mattress1st_without_release = (
        controller._coordinator.bed_type == "mattress1st" and not controller.supports_held_control
    )
    if not mattress1st_without_release:
        for motor in MOTORS:
            for action in ("up", "down", "stop"):
                plan.append(Command(f"{motor}_{action}", _method(f"move_{motor}_{action}")))
    if controller._coordinator.bed_type in {"flex_remote", "aireloom_remote"}:
        plan.append(Command("overlap:back_and_legs", _flex_overlapping_motors, True, movement=True))
    for name in ("stop_all", "preset_flat", "preset_zero_g", "preset_anti_snore", "preset_tv"):
        if mattress1st_without_release and name in {"stop_all", "preset_zero_g"}:
            continue
        plan.append(Command(name, _method(name), _flag(controller, ACTION_FLAGS[name])))
    plan.append(
        Command(
            "memory_recall_1",
            _method("preset_memory", 1),
            controller.is_memory_slot_recallable(1),
        )
    )
    plan.append(
        Command(
            "memory_program_1",
            _method(save, 1),
            controller.is_memory_slot_programmable(1) if mlily_classic or svenson
            else _flag(controller, "supports_memory_programming"),
        )
    )
    for name in ("lights_toggle", "lights_on", "lights_off", "massage_toggle", "massage_off"):
        # These relative light commands can honor an explicit power request
        # after the receiver reports its current state.
        feedback_power = (
            name in {"lights_on", "lights_off"}
            and controller._coordinator.bed_type in {"beyosa", "duroflex_wave"}
            and controller.supports_light_state_feedback
        )
        plan.append(Command(name, _method(name), feedback_power or _flag(controller, ACTION_FLAGS.get(name))))

    if controller._coordinator.bed_type == "taly":
        from custom_components.adjustable_bed.beds.taly.airbag import AirbagAction
        from custom_components.adjustable_bed.beds.taly.temperature import TemperatureAction

        variant = controller.profile.key
        if variant == "sealy-trial":
            plan.append(Command("taly:target_pressure", AirbagAction(
                "target_pressure", chamber=11, pressure=50,
            ).execute, True))
        if variant in ("mono-v2", "stereo-v2"):
            plan.append(Command("taly:save_schedule", TemperatureAction(
                "save_schedule", hour=21, minute=45,
            ).execute, True))
            plan.append(Command("taly:super_cool", TemperatureAction("super_cool").execute, True))
        if variant == "mono-v1":
            plan.append(Command("taly:cool", TemperatureAction("run", gear=10).execute, True))
        if variant in ("mono-v1", "mono-v2", "stereo-v2", "hub-a3"):
            side = "right" if variant == "hub-a3" else ""
            plan.append(Command("taly:refresh", TemperatureAction("refresh", side=side).execute, True))

    if controller._coordinator.bed_type == "ergosportive":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        alarm = AlarmRequest(
            enabled=True, slot=1, hour=7, minute=30, weekdays=(0,),
            wake_action="none" if controller.profile.secondary_release else "zero_g",
            light_effect="fade_on" if controller.profile.secondary_release else None,
            light_duration=20 if controller.profile.secondary_release else None,
            reference_time=FROZEN_BASE,
        )

        async def set_ergosportive_alarm(ctrl: Any) -> None:
            await ctrl.async_prepare_alarm_capability()
            await ctrl.configure_alarm(alarm)

        plan.append(Command("ergosportive:alarm", set_ergosportive_alarm, True))
        plan.append(Command("ergosportive:timed_flat", _method("set_timed_flat", 20), True))

    # Added coverage: further memory slots, other actions and controller specs.
    for slot in range(2, slots + 1):
        plan.append(
            Command(
                f"memory_program_{slot}",
                _method(save, slot),
                _flag(controller, "supports_memory_programming") and (
                    (not svenson and controller._coordinator.bed_type not in {"ar_connect", "mlily_classic"})
                    or controller.is_memory_slot_programmable(slot)
                ),
            )
        )
        plan.append(
            Command(
                f"memory_recall_{slot}",
                _method("preset_memory", slot),
                controller.is_memory_slot_recallable(slot) if mlily_classic or svenson
                else _flag(controller, "supports_memory_presets"),
            )
        )
    if _flag(controller, "supports_held_memory_recall"):
        for slot in range(1, slots + 1):
            if not controller.supports_memory_recall_duration(slot):
                continue
            plan.append(
                Command(f"recall_memory_{slot}", _method("recall_memory", slot, hold_ms=1000), True)
            )
    if mattress1st_without_release:
        specs = ()
    # The cover entities the integration creates, through their own callables.
    for spec in specs:
        plan.append(Command(f"cover:{spec.key}_open", spec.open_fn, True, movement=True))
        plan.append(Command(f"cover:{spec.key}_close", spec.close_fn, True, movement=True))
        plan.append(Command(f"cover:{spec.key}_stop", spec.stop_fn, True))
        if controller._coordinator.bed_type == "aeroflex" and spec.timed_move_fn is not None:
            for up in (True, False):
                timed_move = spec.timed_move_fn

                async def timed(ctrl, move=timed_move, direction=up):
                    await move(ctrl, direction, 220)

                direction = "up" if up else "down"
                plan.append(Command(f"timed:{spec.key}_{direction}", timed, True, movement=True))
    done = {c.name for c in plan} | {
        f"move_{m}_{a}" for m in MOTORS for a in ("up", "down", "stop")
    }
    done |= {"preset_memory", "program_memory", "program_memory_confirmed"}
    if type(controller).prepare_for_movement is CasperBaseController.prepare_for_movement:
        # Casper's preparation only spaces movement from light traffic.
        done.add("prepare_for_movement")
    late_clock = type(controller).__name__ in LATE_CLOCK_SYNC
    if late_clock:
        done.add("sync_clock")
    if mattress1st_without_release:
        done |= {
            "stop_all", "preset_zero_g",
            "massage_head_up", "massage_head_down", "massage_foot_up", "massage_foot_down",
        }
    for name in _base_actions():
        if name not in done and _overrides(controller, name):
            plan.append(Command(name, _method(name), _flag(controller, ACTION_FLAGS.get(name))))
    plan.extend(_argument_commands(controller))
    if controller._coordinator.bed_type == "linx":
        from custom_components.adjustable_bed.profiles.linx import ALARM_POSITIONS

        plan.extend(
            Command(f"alarm_recall:{position}", _method("recall_alarm_position", position), True)
            for position in ALARM_POSITIONS[controller.profile.key]
        )
    # The user presses STOP while each cover moves.
    for spec in specs:
        # These STOP paths consume the interrupted command's release receipt.
        # Keep older synthetic STOP rows stable.
        bed_type = controller._coordinator.bed_type
        scheduled = bed_type in {
            "atlas_lift", "bedtech_bed_control", "calma", "comfort_bed", "easy_rest",
            "ergoguest", "gardaflex", "hugel", "mattress1st", "mlily_classic", "purely_sleep", "richmat_easy_rest", "shuda",
            "sherwood", "smart_base", "smartrest", "titan_enso", "topcare", "zinus",
        } or (bed_type == "stareep" and spec.hold is not None and spec.hold.stop_scope == "motor")
        # Stop between refresh ticks, during each profile's bounded tap.
        after_s = {
            "easy_rest": 0.15, "gardaflex": 0.05, "hugel": 0.35, "mattress1st": 0.05,
            "mlily_classic": 0.1, "okimattmotion": 0.35, "sherwood": 0.05, "smartrest": 0.05, "titan_enso": 0.05,
            "zinus": 0.05,
        }.get(bed_type, STOP_AFTER_S)
        if svenson:
            scheduled, after_s = True, 0.22
        if bed_type == "yuanfang_luna":
            scheduled, after_s = True, controller.profile.queue_ms / 1000 + 0.05
        if stop_during_timed_move and spec.timed_move_fn is not None:
            for direction, up in (("open", True), ("close", False)):
                call = functools.partial(spec.timed_move_fn, up=up, duration_ms=1000)
                plan.append(Command(
                    f"stop:{spec.key}_{direction}", _stopped(call, scheduled=True, after_s=0.125),
                    True, movement=True,
                ))
            continue
        plan.append(Command(
            f"stop:{spec.key}_open", _stopped(spec.open_fn, scheduled=scheduled, after_s=after_s), True, movement=True
        ))
        plan.append(Command(
            f"stop:{spec.key}_close", _stopped(spec.close_fn, scheduled=scheduled, after_s=after_s), True, movement=True
        ))
    for spec in _value(controller, "controller_button_specs", ()):
        # These gesture buttons only cancel a hold. The movement and
        # STOP phases already capture that hold's real release writes.
        if spec.key in {"leva_release", "tempur_release"} and spec.release_only:
            continue
        if getattr(controller, "app", None) == "tss_remote" and not controller.controller_button_available(spec.key):
            # Dedicated saves are real entities gated by the app's Hold mode.
            # Reach them through that selector, without inventing startup state.
            async def hold_mode_save(ctrl: Any, button=spec) -> None:
                selector = next(s for s in ctrl.controller_select_specs if s.key == "dreamlab_press_mode")
                await selector.select_fn(ctrl, "hold")
                await button.press_fn(ctrl)

            plan.append(Command(f"hold_mode:button:{spec.key}", hold_mode_save, True))
            continue
        if (
            spec.requires_live_connection or spec.key == "mlily0_reapply_alarm"
        ) and not controller.controller_button_available(spec.key):
            continue
        press = spec.confirmed_press_fn if spec.enforce_confirmation else None
        plan.append(Command(f"button:{spec.key}", press or spec.press_fn, True))
    for spec in _value(controller, "controller_select_specs", ()):
        for option in spec.options:
            plan.append(
                Command(
                    f"select:{spec.key}={option}",
                    lambda ctrl, fn=spec.select_fn, o=option: fn(ctrl, o),
                    True,
                )
            )
    for spec in _value(controller, "controller_switch_specs", ()):
        for on in (True, False):
            plan.append(
                Command(
                    f"switch:{spec.key}={'on' if on else 'off'}",
                    lambda ctrl, fn=spec.set_fn, v=on: fn(ctrl, v),
                    True,
                )
            )
    for spec in _value(controller, "controller_number_specs", ()):
        if spec.key == "stareep_lullaby_maximum_brightness":
            # The connect reply contains a 25% minimum. Use it before any
            # settings write replaces the cached values.
            plan.insert(0, Command(
                f"number:{spec.key}=80", lambda ctrl, fn=spec.set_fn, v=80: fn(ctrl, v), True,
            ))
        for bound in dict.fromkeys((spec.native_min_value, spec.native_max_value)):
            plan.append(
                Command(
                    f"number:{spec.key}={bound:g}",
                    lambda ctrl, fn=spec.set_fn, v=bound: fn(ctrl, v),
                    True,
                )
            )
    for spec in _value(controller, "controller_temperature_specs", ()):
        for value in (True, False):
            plan.append(
                Command(
                    f"climate:{spec.key}={'on' if value else 'off'}",
                    lambda ctrl, fn=spec.set_fn, power=value: fn(ctrl, power, None),
                    True,
                )
            )
        for target in (spec.min_temperature, spec.max_temperature):
            plan.append(
                Command(
                    f"climate:{spec.key}={target:g}",
                    lambda ctrl, fn=spec.set_fn, temp=target: fn(ctrl, None, temp),
                    True,
                )
            )
    if _value(_value(controller, "_coordinator", None), "bed_type", None) == "betterliving2":
        plan = _betterliving2_historical_actions(plan, _value(controller, "wire", ""))
    if controller._coordinator.bed_type == "ai_bed":
        from custom_components.adjustable_bed.beds.ai_bed.requests import Request

        async def ai_bed_request(ctrl, request):
            await ctrl.execute_request(request, await ctrl.prepare_request(request))

        if controller.profile.key in ("305", "209"):
            plan.append(Command(
                "sleep_aid:save", lambda ctrl: ai_bed_request(
                    ctrl, Request("sleep_aid", head=2, foot=3, duration=15),
                ), True,
            ))
        if controller.profile.key == "209":
            plan.append(Command(
                "settings_query", lambda ctrl: ai_bed_request(ctrl, Request("settings_query")), True,
            ))
    if controller._coordinator.bed_type == "nordic_ergo" and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled, wake in ((True, "memory_1"), (False, "none")):
            alarm = AlarmRequest(enabled=enabled, hour=8, minute=4, wake_action=wake,
                                 reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))
            plan.append(Command(f"set_alarm:{enabled}:{wake}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "stareep" and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled, sound in ((True, "alarm"), (True, "none"), (False, "alarm")):
            request = AlarmRequest(
                enabled=enabled, hour=7, minute=30, sound=sound, reference_time=local_time or FROZEN_BASE,
            )
            plan.append(Command(f"set_alarm:{enabled}:{sound}", _method("configure_alarm", request), True))
    if controller._coordinator.bed_type == "konfurt":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled, wake in ((False, "none"), (True, "none"), (True, "massage"), (True, "memory_1")):
            alarm = AlarmRequest(enabled=enabled, hour=7, minute=30, wake_action=wake,
                                 reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))
            plan.append(Command(f"set_alarm:{enabled}:{wake}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "shus":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=6, minute=30, weekdays=(0, 1, 2, 3, 4) if enabled else (),
                reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
        plan.extend((
            Command("inflation:on", _method("set_inflation", enabled=True, hour=8, minute=15,
                                             weekdays=(0,)), True),
            Command("inflation:off", _method("set_inflation", enabled=False, hour=None, minute=None,
                                              weekdays=()), True),
        ))
    if controller._coordinator.bed_type == "mlily_classic" and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        capability = controller.alarm_capability
        preferred = "memory_1" if "memory_1" in capability.wake_actions else capability.wake_actions[0]
        for enabled, wake in ((False, "none"), (True, preferred)):
            request = AlarmRequest(
                enabled=enabled, hour=7, minute=30, wake_action=wake,
                massage=enabled and wake == "none",
                massage_zone=capability.massage_zones[0] if enabled and wake == "none" else None,
                reference_time=local_time or FROZEN_BASE,
            )
            plan.append(Command(f"set_alarm:{enabled}:{wake}", _method("configure_alarm", request), True))
    if mlily_classic and controller.faceplate == "Y6RM":
        plan.extend((
            Command("led_color", _method("set_led_color", (1, 221, 255)), True),
            Command("aroma_timers", _method("set_aroma_timers", (60, 60, 60)), True),
        ))
    if controller._coordinator.bed_type == "richmat_easy_rest" and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        wake = controller.alarm_capability.wake_actions[0]
        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, wake_action=wake, time_provided=False,
                reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "suta_king_koil":
        # A mode requires an active zone. Keep both writes in this one command.
        for index, command in enumerate(plan):
            if command.name.startswith("select:suta_king_koil_massage_mode="):
                mode = command.name.split("=", 1)[1]
                plan[index] = replace(command, call=wire_calls.Steps((
                    _method("set_step", "HEAD", 1), _method("set_mode", mode),
                )))
        for operation in ("SA", "CA", "DA"):
            plan.append(Command(f"alarm:{operation}", _method("alarm_operation", operation, [0, 6], 7, 30), True))
    if controller._coordinator.bed_type == "powersbedding":
        from custom_components.adjustable_bed.alarm import AlarmRequest
        for enabled, wake in ((True, "memory_1"), (True, "massage"), (False, "none")):
            alarm = AlarmRequest(enabled=enabled, hour=7, minute=30, weekdays=(0, 1, 2, 3, 4),
                                 wake_action=wake, reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))
            plan.append(Command(f"set_alarm:{enabled}:{wake}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "mattresspoint":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for action, weekdays in (("memory_1", ()), ("massage", (0, 3))):
            alarm = AlarmRequest(
                enabled=True, hour=6, minute=45, wake_action=action, weekdays=weekdays,
                confirm_custom_position=True, reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{action}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "movita":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        alarm = AlarmRequest(enabled=True, hour=6, minute=30, weekdays=(0, 1, 2, 3, 4),
                             wake_action="zero_g", reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))
        plan.append(Command("set_alarm:weekdays", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "ronco_motion":
        from custom_components.adjustable_bed.alarm import AlarmRequest
        for enabled, wake_action in ((True, "zero_g"), (True, "anti_snore"), (True, "memory_1"), (False, "none")):
            alarm = AlarmRequest(enabled=enabled, hour=7, minute=15, wake_action=wake_action, reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))
            plan.append(Command(f"set_alarm:{enabled}:{wake_action}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "okimattmotion":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=7, minute=45, wake_action="wake_mode_1",
                sleep_timer=20, reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type in {"adjustable_lift_bed", "ergobed", "moodbase", "vivasleep"} and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for intensity in (0, 1, 2):
            alarm = AlarmRequest(
                enabled=bool(intensity), hour=6, minute=45, massage_intensity=intensity or 1,
                reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{intensity}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "progressive_sleep" and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, slot=1, hour=7, minute=30, weekdays=(0, 2, 6),
                wake_action="zero_g", head_massage_level=3, foot_massage_level=2, light=True,
                time_provided=enabled, reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    from custom_components.adjustable_bed.beds.richmat_app.garvee import GarveeController

    if isinstance(controller, GarveeController) and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, slot=2, hour=7, minute=45, weekdays=(0, 6),
                wake_action="anti_snore", reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    if (
        controller._coordinator.bed_type == "linak"
        and _value(controller, "protocol_diagnostics", {}).get("profile") == "aa_control_my_bed"
        and controller.alarm_capability
    ):
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=6, minute=30, wake_action="memory_1", massage=True,
                weekdays=tuple(range(7)), reference_time=local_time or FROZEN_BASE.replace(tzinfo=datetime.UTC),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "morpheus":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        async def set_morpheus_alarm(ctrl: Any, request: AlarmRequest) -> None:
            await ctrl.check_alarm(request)
            await ctrl.configure_alarm(replace(request, record_identity=ctrl.alarm_record_identity(request)))

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=7, minute=30, weekdays=(0, 1, 2, 3, 4),
                wake_action="zero_g", reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", lambda c, r=alarm: set_morpheus_alarm(c, r), True))
    if (
        controller._coordinator.bed_type == "harlequin"
        and controller.profile.split_sleep
    ):
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=7, minute=30, weekdays=tuple(range(7)),
                wake_action="zero_g", reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    if controller._coordinator.bed_type == "motionflex" and controller.alarm_capability and controller.alarm_capability.live_slots:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        async def save_motionflex_alarm(ctrl: Any, request: AlarmRequest) -> None:
            await ctrl.check_alarm(request)
            await ctrl.configure_alarm(replace(request, record_identity=ctrl.alarm_record_identity(request)))

        add = AlarmRequest(
            enabled=True, hour=6, minute=30, weekdays=(0, 1, 2, 3, 4), wake_action="zero_g",
            slot_provided=False, reference_time=FROZEN_BASE.replace(tzinfo=datetime.UTC),
        )
        edit = replace(add, slot_provided=True, slot=3, hour=7, minute=45, weekdays=(), wake_action="anti_snore")
        for name, request in (("repeat_alarm:add", add), ("repeat_alarm:edit", edit)):
            plan.append(Command(name, lambda c, r=request: save_motionflex_alarm(c, r), True))
        plan.append(Command("repeat_alarm:delete", _method("delete_repeat_alarm", 3), True))
    if controller._coordinator.bed_type == "flexx_link" and controller.alarm_capability:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=7, minute=30, wake_action="zero_g",
                reference_time=datetime.datetime.fromisoformat(FROZEN_NOW),
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    for name in sorted(LATE_ACTIONS):
        if _overrides(controller, name):
            plan.append(Command(name, _method(name), _flag(controller, ACTION_FLAGS.get(name))))
    if controller._coordinator.bed_type == "ultramatic_smart_bed":
        from custom_components.adjustable_bed.beds.ultramatic.state import AlarmSettings

        for wake_type in (1, 2, 3):

            async def set_ultramatic_alarm(ctrl: Any, wake_type: int = wake_type) -> None:
                await ctrl.set_alarm(ctrl.prepare_alarm(AlarmSettings(6, 30, 127, wake_type, True)))

            plan.append(Command(f"ultramatic_alarm_type_{wake_type}", set_ultramatic_alarm, True))

        async def disable_ultramatic_alarm(ctrl: Any) -> None:
            from custom_components.adjustable_bed.alarm import AlarmError

            if ctrl._side() == "AB":
                # These frozen replies contain unequal A/B alarm records.
                # A display fallback must never authorize a combined overwrite.
                try:
                    ctrl.prepare_alarm(None, disable=True)
                except AlarmError as error:
                    if error.translation_key == "alarm_refresh_needed":
                        return
                    raise
                raise AssertionError("Unequal Ultramatic records authorized a combined disable")
            try:
                plan = ctrl.prepare_alarm(None, disable=True)
            except AlarmError as error:
                if error.translation_key == "alarm_already_off":
                    return  # Nothing is sent for an alarm that is already off.
                raise
            await ctrl.set_alarm(plan)

        plan.append(Command("ultramatic_alarm_disable", disable_ultramatic_alarm, True))
    if controller._coordinator.bed_type == "shuda":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        plan.extend((
            Command("shuda_alarm_weekdays", _method("configure_alarm", AlarmRequest(
                enabled=True, slot=1, hour=7, minute=30, weekdays=(0, 1, 2, 3, 4),
                wake_action="memory_1", confirm_custom_position=True, reference_time=FROZEN_BASE,
            )), True),
            Command("shuda_alarm_disable", _method("configure_alarm", AlarmRequest(
                enabled=False, slot=2, reference_time=FROZEN_BASE,
            )), True),
        ))
    if controller._coordinator.bed_type == "sleeptime":
        from custom_components.adjustable_bed.alarm import AlarmRequest

        plan.extend((
            Command("sleeptime_alarm_weekdays", _method("configure_alarm", AlarmRequest(
                enabled=True, hour=7, minute=30, weekdays=(0, 1, 2, 3, 4),
                wake_action="memory_1", reference_time=FROZEN_BASE,
            )), True),
            Command("sleeptime_alarm_disable", _method("configure_alarm", AlarmRequest(
                enabled=False, reference_time=FROZEN_BASE,
            )), True),
        ))
    if late_clock and _overrides(controller, "sync_clock"):
        plan.append(
            Command("sync_clock", _method("sync_clock"), _flag(controller, "supports_clock_sync"))
        )
    if controller._coordinator.bed_type == "richmat_thomas" and controller.supports_richmat_mh_alarm:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        capability = controller.alarm_capability
        actions = capability.wake_actions if capability is not None else ()
        wake_action = "memory_1" if "memory_1" in actions else next(
            (action for action in actions if action != "none"), None
        )
        for enabled in (True, False) if wake_action is not None else (False,):
            request = AlarmRequest(
                enabled=enabled, hour=7, minute=30,
                weekdays=(0,) if enabled and capability is not None and capability.weekdays else (),
                reference_time=FROZEN_BASE.replace(tzinfo=datetime.UTC),
                wake_action=wake_action if enabled and wake_action is not None else "none",
            )
            plan.append(Command(
                "thomas_bed_alarm_set" if enabled else "thomas_bed_alarm_cancel",
                _method("configure_alarm", request), True,
            ))
    if controller._coordinator.bed_type == "thrivesleep":
        from custom_components.adjustable_bed.alarm import AlarmRequest
        alarm = AlarmRequest(enabled=True, hour=7, minute=30, slot=1, wake_action="zero_g",
            weekdays=(0, 1, 2, 3, 4), reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))
        plan.extend((Command("light_rgb", _method("light_rgb", (1, 2, 3)), True),
                     Command("repeat_alarm", _method("configure_alarm", alarm), True),
                     Command("delete_alarm", _method("delete_alarm", 1), True)))
    if (controller._coordinator.bed_type == "linak"
            and getattr(controller, "_profile", None) == "tempur_relax"):
        from custom_components.adjustable_bed.alarm import AlarmRequest

        for label, request in (
            ("tempur_alarm_daily", AlarmRequest(
                enabled=True, weekdays=tuple(range(7)), hour=7, minute=30, wake_action="memory_4", massage=True,
                confirm_custom_position=True, reference_time=local_time or FROZEN_BASE,
            )),
            ("tempur_alarm_clear", AlarmRequest(enabled=False, reference_time=local_time or FROZEN_BASE)),
            ("tempur_alarm_signed_today", AlarmRequest(
                enabled=True, weekdays=tuple(range(7)), hour=0, minute=0, massage=True, reference_time=local_time or FROZEN_BASE,
            )),
        ):
            plan.append(Command(label, _method("configure_alarm", request), True))
        plan.append(Command("tempur_name_favorite", _method("name_memory", 2, "Reading"), True))
    if controller._coordinator.bed_type == "ar_connect":
        if type(controller).__name__ == "HeadboardController":
            from custom_components.adjustable_bed.alarm import AlarmRequest
            from custom_components.adjustable_bed.codec.ar_connect import Routine
            plan.extend([
                Command("routine:create_wake", _method("configure_alarm", AlarmRequest(enabled=True, hour=7, minute=30, duration=10, reference_time=datetime.datetime.fromisoformat(FROZEN_NOW))), True),
                Command("routine:create_sleep", _method("put_routine", Routine(True, "sleep", 22, 45, 5)), True),
                Command("routine:update_12", _method("put_routine", Routine(False, "wake", 8, 0, 20), "12"), True),
                Command("routine:delete_12", _method("delete_routine", "12"), True),
            ])
            if controller.supports_light_color_control:
                plan.append(Command("mood:five_steps", _method("set_mood", True, 2, ((255, 0, 0, 0),) * 5), True))
        else:
            plan.extend([
                Command("sections:back_head_up", _method("move_sections", {"back": True, "head": True}, 1000), True, True),
                Command("sections:all_down", _method("move_sections", dict.fromkeys(("back", "legs", "head", "feet"), False), 1000), True, True),
            ])
    if controller._coordinator.bed_type == "yuanfang_luna" and controller.route == "jinyatu":
        duration_controls = [command for command in plan if command.name.startswith("number:luna_")]
        plan = [command for command in plan if command not in duration_controls]
        first_preset = next(i for i, command in enumerate(plan) if command.name.startswith("preset_"))
        plan[first_preset:first_preset] = duration_controls
    if type(controller).__module__.endswith(".ore_ultramatic.controller"):
        from custom_components.adjustable_bed.alarm import AlarmRequest

        wake = "memory_1" if "memory_1" in controller.alarm_capability.wake_actions else "tv"
        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=6, minute=45, weekdays=(0, 3, 6) if enabled else (),
                wake_action=wake if enabled else "none", reference_time=local_time or FROZEN_BASE,
            )
            plan.append(Command(f"set_alarm:{enabled}", _method("configure_alarm", alarm), True))
    return plan


def _betterliving2_historical_actions(plan: list[Command], protocol: str) -> list[Command]:
    """Preserve function-wire contract IDs after UI entities become fixed actions.

    The button:/number: names below are historical snapshot row IDs, NOT current
    HA entities. Queries use the current diagnostic action; raw timer rows only
    exercise their frozen encodings, with no duration or effect claimed. Do not
    reconstruct removed entities or actions to satisfy the snapshot.
    """
    from custom_components.adjustable_bed.beds.keeson.betterliving2 import require
    from custom_components.adjustable_bed.beds.keeson.betterliving2_services import (
        DiagnosticAction,
        execute_diagnostic_action,
    )

    if protocol not in {"P1", "P2", "P3"}:
        raise ValueError("Unknown BetterLiving2 snapshot route")
    historical = {
        "button:betterliving2_refresh_alarm",
        "button:betterliving2_sync_clock",
        "button:betterliving2_refresh_massage",
        "number:betterliving2_massage_timer=-1",
        "number:betterliving2_massage_timer=2",
    }
    if any(command.name in historical for command in plan):
        raise ValueError("Historical actions already registered")
    anchors = [
        index
        for index, command in enumerate(plan)
        if command.name == "button:betterliving2_program_zero_g"
    ]
    if len(anchors) != 1:
        raise ValueError("Missing or duplicate BetterLiving2 action anchor")
    query_and_clock = [
        Command(
            "button:betterliving2_refresh_alarm",
            lambda ctrl: execute_diagnostic_action(require(ctrl), DiagnosticAction.REFRESH_ALARM),
            True,
        ),
        Command("button:betterliving2_sync_clock", lambda ctrl: require(ctrl).sync_clock(), True),
    ]
    result = list(plan)
    result[anchors[0] + 1 : anchors[0] + 1] = query_and_clock
    if protocol == "P1":
        result.extend(
            Command(
                f"number:betterliving2_massage_timer={value}",
                lambda ctrl, value=value: require(ctrl).set_level("timer", value),
                True,
            )
            for value in (-1, 2)
        )
    else:
        result.append(
            Command(
                "button:betterliving2_refresh_massage",
                lambda ctrl: execute_diagnostic_action(
                    require(ctrl), DiagnosticAction.REFRESH_MASSAGE
                ),
                True,
            )
        )
    return result


def _argument_commands(controller: Any) -> list[Command]:
    """One representative call of each implemented action that takes arguments."""
    c = controller
    out: list[Command] = []

    def add(
        flag: str | bool | None, method: str, name: str, *args: Any, **kwargs: Any
    ) -> None:
        if not _overrides(c, method):
            return
        declared = flag if isinstance(flag, bool) else _flag(c, flag) if flag else False
        out.append(Command(name, _method(method, *args, **kwargs), declared))

    if _flag(c, "supports_light_level_control"):
        if c._coordinator.bed_type == "sleep_assistant":
            # Brightness carries RGB too. Prepare an explicit color, as the
            # native light caller does, instead of guessing one after reconnect.
            add(True, "set_light_color", "light_color_before_brightness", (255, 128, 0))
        low, high = int(_value(c, "light_level_min", 0)), int(_value(c, "light_level_max", 10))
        mid = (low + high) // 2
        levels = (
            range(low, high + 1)
            if high - low <= 20
            else sorted({low, low + 1, mid - 1, mid, mid + 1, high - 1, high})
        )
        for level in levels:
            add("supports_light_level_control", "set_light_level", f"light_level_{level}", level)
    add("supports_light_color_control", "set_light_color", "light_color", (255, 128, 0))
    add(
        "supports_light_color_control",
        "set_light_color_rgbw",
        "light_color_rgbw",
        (255, 128, 0, 64),
    )
    timer_options = _value(c, "light_timer_options", []) if _flag(c, "supports_light_timer") else []
    if c._coordinator.bed_type == "vivasleep":
        # The picker admits every minute. Bound the wire fixture to off, on and
        # both edges; artifact vectors and HA tests cover its parameter domain.
        timer_options = [option for option in ("Off", "1 min", "10 min", "1439 min") if option in timer_options]
    elif c._coordinator.bed_type in {"mattress1st", "reverie_remote"}:
        timer_options = [option for option in ("Off", "5 min", "1093 min") if option in timer_options]
    elif c._coordinator.bed_type == "cheers_smart_butler":
        # The picker covers every 10-second step. Capture the two ends and a midpoint.
        timer_options = [option for option in ("10 s", "3000 s", "6000 s") if option in timer_options]
    for option in timer_options:
        add("supports_light_timer", "set_light_timer", f"light_timer_{option}", option)
    if _flag(c, "supports_massage_intensity_control"):
        top = int(_value(c, "massage_intensity_max", 10))
        for zone in _value(c, "massage_intensity_zones", []):
            bottom = (
                c.massage_intensity_min(zone)
                if c._coordinator.bed_type in {"mattress1st", "okimattmotion", "progressive_sleep", "reverie_remote"}
                else 0
            )
            for level in range(bottom, top + 1):
                add(
                    "supports_massage_intensity_control",
                    "set_massage_intensity",
                    f"massage_{zone}_{level}",
                    zone,
                    level,
                )
    if _flag(c, "supports_massage_intensity_preset_control"):
        for level in (1, 2, 3):
            add(
                "supports_massage_intensity_preset_control",
                "set_massage_intensity_preset",
                f"massage_preset_{level}",
                level,
            )
    for minutes in (
        _value(c, "massage_timer_options", []) if _flag(c, "supports_massage_timer") else []
    ):
        add("supports_massage_timer", "set_massage_timer", f"massage_timer_{minutes}", minutes)
    if _flag(c, "supports_fan_level_control"):
        for level in range(int(_value(c, "fan_level_max", 0)) + 1):
            add("supports_fan_level_control", "set_fan_level", f"fan_level_{level}", level)
    if _flag(c, "supports_sleep_timer"):
        durations = _value(c, "sleep_timer_duration_options", ()) or (30,)
        memories = _value(c, "sleep_timer_memory_options", ()) or (1,)
        add("supports_sleep_timer", "set_sleep_timer", "sleep_timer", durations[0], memories[0])
    add("supports_alarm_timer", "set_alarm_timer", "alarm_timer_30", 30)
    for spec in (
        _value(c, "position_number_specs", ())
        if _flag(c, "supports_direct_position_control")
        else ()
    ):
        target = round(spec.native_max_value / 2)
        add(
            "supports_direct_position_control",
            "set_motor_position",
            f"position_{spec.position_key}_{target}",
            spec.position_key,
            target,
        )
    add(
        "supports_simultaneous_movement",
        "move_simultaneously",
        "move_back_legs_up",
        "back",
        True,
        "legs",
        True,
    )
    if c._coordinator.bed_type == "dunlopillo_offline":
        add(
            "supports_simultaneous_movement",
            "move_simultaneously",
            "move_back_legs_down",
            "back",
            False,
            "legs",
            False,
        )
    for control in (
        _value(c, "held_control_options", ()) if _flag(c, "supports_held_control") else ()
    ):
        add("supports_held_control", "hold_control", f"hold_{control}", control, 1000)
    for preset in _value(c, "held_preset_options", ()) if _flag(c, "supports_preset_hold") else ():
        add("supports_preset_hold", "hold_preset", f"hold_preset_{preset}", preset, 1000)
    if _flag(c, "supports_wake_routine"):
        presets = _value(c, "clock_alarm_preset_options", ()) or ("flat",)
        add("supports_wake_routine", "execute_wake_routine", "wake_routine", preset=presets[0])
    for flag, method in (
        ("supports_sync", "set_synchro"),
        ("supports_remote_control_lock", "set_remote_control_lock"),
        ("supports_automatic_drive", "set_automatic_drive"),
        ("supports_automatic_light", "set_automatic_light"),
        ("supports_rmcontrol_anti_snore", "rmcontrol_anti_snore_switch"),
    ):
        if method == "set_synchro" and c._coordinator.bed_type == "electrobed":
            flag = "supports_synchro"
        add(flag, method, f"{method}_on", True)
        add(flag, method, f"{method}_off", False)
    add(
        "supports_rmcontrol_anti_snore",
        "rmcontrol_anti_snore_config",
        "anti_snore_count",
        "count",
        3,
    )
    add("supports_rmcontrol_single_alarm", "rmcontrol_single_alarm", "rmcontrol_alarm_30", 30, None)
    add("supports_rmcontrol_alarm", "rmcontrol_delete_alarm", "rmcontrol_delete_alarm_1", 1)
    add(
        "supports_rmcontrol_alarm_time_sync",
        "rmcontrol_sync_alarm_time",
        "rmcontrol_sync_alarm_time",
        FROZEN_BASE,
    )
    add("supports_solace_audio", "solace_select_music", "solace_music_1", 1)
    add("supports_solace_audio", "solace_set_audio_volume", "solace_volume_5", 5)
    # Only the FSM Relax family implements confirmed calibration.
    add(True, "calibrate", "calibrate", confirmed=True)
    add("supports_device_rename", "rename_device", "rename_device", "Bed")
    if c._coordinator.bed_type in {"smart_comfort_synargy", "smart_comfort_synergy"}:
        add("supports_device_rename", "rename_device", "rename_device_utf8", "Sofa ø")
    add(None, "set_furnimove_massage_program", "furnimove_massage_program_1", 1)
    return out


# ---------------------------------------------------------------------------
# Virtual time
# ---------------------------------------------------------------------------


class FakeClock:
    """Virtual time, advanced only to the earliest pending sleep deadline.

    Wall-clock time (``datetime``, ``time.monotonic``) is frozen by freezegun and
    moved to ``base + now`` whenever the virtual clock advances, so
    controllers that compute deadlines from either clock see the same elapsed time.
    """

    def __init__(self, frozen: Any = None, *, second: bool = False) -> None:
        self.zone = SECOND_ZONE if second else "UTC"
        self.base = datetime.datetime.fromisoformat(SECOND_UTC if second else FROZEN_NOW)
        self.local_start = self.base.replace(tzinfo=datetime.UTC).astimezone(ZoneInfo(self.zone))
        self.now = 0.0
        self.origin = 0.0
        self.sleepers: list[float] = []
        self.phase = 0
        # Bumped by every observable step of runnable work; see ``virtual_time``.
        self.activity = 0
        self._frozen = frozen
        if frozen is not None:
            frozen.move_to(self.base)

    def begin_phase(self) -> None:
        """Start a capture phase: event offsets count from here."""
        self.origin = self.now
        self.phase += 1
        PHASE.set(self.phase)

    @property
    def elapsed(self) -> float:
        return self.now - self.origin

    def advance_to(self, deadline: float) -> None:
        # Advancing is activity: other waiters must let the woken task run first.
        self.activity += 1
        self.now = max(self.now, deadline)
        if self._frozen is not None:
            self._frozen.move_to(self.base + datetime.timedelta(seconds=self.now))

    def time(self) -> float:
        return self.now


class _VirtualHandle:
    """``TimerHandle`` stand-in for a virtual ``call_later``."""

    def __init__(self, task: asyncio.Task[None], when: float) -> None:
        self._task = task
        self._when = when

    def cancel(self) -> None:
        self._task.cancel()

    def cancelled(self) -> bool:
        return self._task.cancelled()

    def when(self) -> float:
        return self._when


class _LoopProxy:
    """Real running loop with its clock and timers answered by the fake clock."""

    def __init__(self, loop: asyncio.AbstractEventLoop, clock: FakeClock) -> None:
        self._loop = loop
        self._clock = clock

    def time(self) -> float:
        return self._clock.time()

    def call_at(self, when: float, callback: Callable[..., Any], *args: Any, **_: Any) -> Any:
        async def fire() -> None:
            await asyncio.sleep(when - self._clock.now)
            callback(*args)

        return _VirtualHandle(asyncio.ensure_future(fire()), when)

    def call_later(self, delay: float, callback: Callable[..., Any], *args: Any, **_: Any) -> Any:
        return self.call_at(self._clock.now + delay, callback, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._loop, name)


@coroutine
def _yield_loop() -> Generator[None]:
    """Yield one event-loop turn without allocating an asyncio.sleep coroutine."""
    yield


@contextlib.contextmanager
def virtual_time(clock: FakeClock) -> Generator[None]:
    """Run ``asyncio`` timing on the fake clock for the duration of the block."""
    real = {
        name: getattr(asyncio, name)
        for name in ("sleep", "wait", "wait_for", "timeout", "timeout_at", "get_running_loop")
    }
    real_wait = real["wait"]

    async def wait_until(deadline: float, quiet: int, stop: Callable[[], bool]) -> bool:
        """Wait until ``deadline`` is the earliest pending one; False if ``stop()`` first."""
        clock.sleepers.append(deadline)
        clock.activity += 1
        try:
            while not stop():
                seen, still = -1, 0
                for _ in range(MAX_SETTLE_YIELDS):
                    await _yield_loop()
                    if stop():
                        break
                    if clock.activity == seen:
                        still += 1
                        if still >= quiet:
                            break
                    else:
                        seen, still = clock.activity, 0
                if not stop() and deadline <= min(clock.sleepers):
                    clock.advance_to(deadline)
                    return True
            return False
        finally:
            clock.sleepers.remove(deadline)
            clock.activity += 1

    async def fake_sleep(delay: float, result: Any = None) -> Any:
        await wait_until(clock.now + max(delay, 0), SETTLE_YIELDS, lambda: False)
        return result

    class FakeTimeout:
        """``asyncio.timeout_at`` that fires once its virtual deadline is the earliest."""

        def __init__(self, when: float | None) -> None:
            self._when = when
            self._task: asyncio.Task[Any] | None = None
            self._guard: asyncio.Task[None] | None = None
            self._expired = False

        def expired(self) -> bool:
            return self._expired

        def when(self) -> float | None:
            return self._when

        def reschedule(self, when: float | None) -> None:
            """Move the virtual deadline, as ``asyncio.Timeout.reschedule`` does."""
            if self._guard is not None:
                self._guard.cancel()
                self._guard = None
            self._when = when
            if when is not None and self._task is not None:
                self._guard = asyncio.ensure_future(self._expire(when))

        async def _expire(self, deadline: float) -> None:
            await wait_until(deadline, TIMEOUT_SETTLE_YIELDS, lambda: False)
            self._expired = True
            assert self._task is not None
            self._task.cancel()

        async def __aenter__(self) -> FakeTimeout:
            # Captured even without a deadline, so a later reschedule can expire it.
            self._task = asyncio.current_task()
            if self._when is not None:
                self._guard = asyncio.ensure_future(self._expire(self._when))
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool | None:
            if self._guard is not None:
                self._guard.cancel()
            if self._expired and exc_type is asyncio.CancelledError:
                if self._task is not None:
                    self._task.uncancel()
                raise TimeoutError from exc
            return None

    def fake_timeout(delay: float | None) -> FakeTimeout:
        return FakeTimeout(None if delay is None else clock.now + delay)

    async def fake_wait_for(awaitable: Any, timeout: float | None) -> Any:
        # The wait ends at its virtual deadline once no earlier sleeper is pending, and
        # only after the cancelled awaitable finished its cleanup.
        if timeout is None:
            return await awaitable
        task = asyncio.ensure_future(awaitable)
        try:
            expired = await wait_until(clock.now + timeout, TIMEOUT_SETTLE_YIELDS, task.done)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if not expired:
            return task.result()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise TimeoutError

    async def fake_wait(
        fs: Any, *, timeout: float | None = None, return_when: str = asyncio.ALL_COMPLETED
    ) -> tuple[set[Any], set[Any]]:
        futures = set(fs)
        if timeout is None:
            return await real_wait(futures, return_when=return_when)

        def finished() -> bool:
            done = [f for f in futures if f.done()]
            if return_when == asyncio.FIRST_COMPLETED:
                return bool(done)
            if return_when == asyncio.FIRST_EXCEPTION and any(
                not f.cancelled() and f.exception() is not None for f in done
            ):
                return True
            return len(done) == len(futures)

        await wait_until(clock.now + timeout, TIMEOUT_SETTLE_YIELDS, finished)
        return {f for f in futures if f.done()}, {f for f in futures if not f.done()}

    loop = real["get_running_loop"]()
    previous_factory = loop.get_task_factory()

    def counting_factory(loop: asyncio.AbstractEventLoop, coro: Any, **kwargs: Any) -> Any:
        clock.activity += 1
        if previous_factory is not None:
            return previous_factory(loop, coro, **kwargs)
        return asyncio.Task(coro, loop=loop, **kwargs)

    proxy = _LoopProxy(loop, clock)
    loop.set_task_factory(counting_factory)
    # The fakes match how integration code calls these, not their full signatures.
    asyncio.sleep = fake_sleep  # ty: ignore[invalid-assignment]
    asyncio.wait = fake_wait  # ty: ignore[invalid-assignment]
    asyncio.wait_for = fake_wait_for  # ty: ignore[invalid-assignment]
    asyncio.timeout = fake_timeout  # ty: ignore[invalid-assignment]
    asyncio.timeout_at = FakeTimeout  # ty: ignore[invalid-assignment]
    asyncio.get_running_loop = lambda: proxy  # ty: ignore[invalid-assignment]
    try:
        yield
    finally:
        loop.set_task_factory(previous_factory)
        for name, value in real.items():
            setattr(asyncio, name, value)


# ---------------------------------------------------------------------------
# Recording client and GATT
# ---------------------------------------------------------------------------

Event = tuple[float, str, Any, bytes]


def _state_value(value: Any) -> Any:
    """Freeze mutable values at publication, without stringifying unknown objects."""
    if isinstance(value, (bytes, bytearray)):
        return {"hex": value.hex()}
    if isinstance(value, (datetime.date, datetime.time)):
        return {"iso": value.isoformat()}
    if isinstance(value, Mapping):
        return {str(k): _state_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_state_value(item) for item in value]
    return value


class Recorder:
    """Keep absolute device and publication clocks alongside per-command write runs."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.events: list[Event] = []
        self.background: list[Event] = []
        self.background_ids: list[int] = []
        self.device: list[list[Any]] = []
        self.published: list[list[Any]] = []
        self.operations = 0
        self.lease_end: tuple[int, int] | None = None
        self.save_errors = False
        self.advertisement_hex: str | None = None

    def advertised(self, raw: bytes) -> bytes:
        if self.advertisement_hex is None:
            self.advertisement_hex = raw.hex()
        return bytes.fromhex(self.advertisement_hex)

    @property
    def now_ms(self) -> int:
        return round(self._clock.now * 1000)

    def add(self, char: Any, kind: Any, data: Any = b"") -> int:
        self.operations += 1
        self._clock.activity += 1
        if PHASE.get() != self._clock.phase:
            self.background_ids.append(self.operations)
            self.background.append((self._clock.now, _uuid(char), kind, bytes(data)))
        else:
            self.events.append((self._clock.elapsed, _uuid(char), kind, bytes(data)))
        return self.operations

    def input(self, trigger: int | str, kind: str, uuid: str, data: bytes, *args: int | str) -> None:
        self.device.append([self.now_ms, trigger, kind, uuid, data.hex(), *args])

    def publish(self, kind: str, key: str, value: object) -> None:
        self.published.append([self.now_ms, len(self.device), kind, str(key), _state_value(value)])


ALL_PROPERTIES = ["read", "write", "write-without-response", "notify", "indicate"]


def _normalize(specifier: Any) -> Any:
    return specifier.lower() if isinstance(specifier, str) else specifier


class FakeChar:
    def __init__(self, uuid: str, handle: int, service: FakeService, properties: list[str]) -> None:
        self.uuid = uuid
        self.handle = handle
        self.properties = list(properties)
        self.descriptors: list[Any] = []
        self.description = ""
        self.service_uuid = service.uuid
        self.service_handle = service.handle
        self.max_write_without_response_size = 180

    def __repr__(self) -> str:
        return f"<FakeChar {self.uuid}>"


class FakeService:
    def __init__(self, uuid: str, handle: int) -> None:
        self.uuid = uuid
        self.handle = handle
        self.characteristics: list[FakeChar] = []
        self.description = ""

    def get_characteristic(self, specifier: Any) -> FakeChar | None:
        specifier = _normalize(specifier)
        return next((c for c in self.characteristics if specifier in (c.uuid, c.handle)), None)


class FakeServices:
    """Minimal ``BleakGATTServiceCollection`` stand-in built from a stored layout."""

    def __init__(self, layout: dict[str, Any]) -> None:
        services: dict[str, list[str]] = layout.get("services") or {
            # A pool: every listed UUID as a service holding every listed UUID.
            uuid: list(layout["pool"])
            for uuid in layout["pool"]
        }
        properties = layout.get("properties", {})
        descriptors = layout.get("descriptors", {})
        default = properties.get("*", ALL_PROPERTIES)
        self._services: list[FakeService] = []
        self.characteristics: dict[int, FakeChar] = {}
        handle = layout.get("first_handle", 1)
        for service_uuid, chars in services.items():
            service = FakeService(service_uuid, handle)
            handle += 1
            for char_uuid in chars:
                props = properties.get(char_uuid, default)
                char = FakeChar(char_uuid, handle, service, props)
                char.descriptors = [SimpleNamespace(uuid=uuid) for uuid in descriptors.get(char_uuid, ())]
                handle += 1
                service.characteristics.append(char)
                self.characteristics[char.handle] = char
            self._services.append(service)
        self.services = {s.handle: s for s in self._services}

    def __iter__(self) -> Any:
        return iter(self._services)

    def __len__(self) -> int:
        return len(self._services)

    def get_service(self, specifier: Any) -> FakeService | None:
        specifier = _normalize(specifier)
        return next((s for s in self._services if specifier in (s.uuid, s.handle)), None)

    def get_characteristic(self, specifier: Any) -> FakeChar | None:
        specifier = _normalize(specifier)
        for char in self.characteristics.values():
            if specifier in (char.uuid, char.handle):
                return char
        return None


def _uuid(char: Any) -> str:
    return str(getattr(char, "uuid", char)).lower()


class WireClient:
    """Bleak surface shared by capture and replay. Only the source of inputs differs."""

    is_connected = True
    address = "AA:BB:CC:DD:EE:FF"
    mtu_size = 185

    def __init__(self, recorder: Recorder, layout: dict[str, Any]) -> None:
        self._recorder = recorder
        self._subscribers: list[tuple[Any, Callable[..., Any]]] = []
        self.after_notify: Callable[[], None] | None = None
        self.services = FakeServices(layout)
        self.lost = False
        self.rebound = False
        self.link_lost: Callable[[], None] | None = None
        self.entry_u64: dict[str, str] = {}

    def _live(self, char: Any) -> Any:
        if self.lost:
            raise ConnectionError("GATT link lost")
        if not self.rebound:
            return char
        if isinstance(char, FakeChar) and self.services.characteristics.get(char.handle) is not char:
            raise ValueError("stale GATT characteristic")
        if isinstance(char, int):
            return self.services.characteristics[char]
        return char

    def deliver(self, trigger: int | str, index: int, data: bytes) -> None:
        target, callback = self._subscribers[index]
        self._recorder.input(trigger, "notify", _uuid(target), data, index)
        callback(target, bytearray(data))
        if self.after_notify is not None:
            self.after_notify()

    def respond(self, trigger: int | str, action: str, uuid: str, data: bytes = b"") -> bytes:
        raise NotImplementedError

    async def write_gatt_char(self, char: Any, data: Any, response: bool | None = None) -> None:
        char = self._live(char)
        trigger = self._recorder.add(char, response, data)
        await asyncio.sleep(WRITE_DURATION_S)
        self.respond(trigger, "write", _uuid(char), bytes(data))

    async def start_notify(self, char: Any, callback: Callable[..., Any], **_: Any) -> None:
        char = self._live(char)
        trigger = self._recorder.add(char, "notify")
        uuid = _uuid(char)
        target = self.services.get_characteristic(uuid) or char
        self._subscribers.append((target, callback))
        self.respond(trigger, "subscribe", uuid)

    async def stop_notify(self, char: Any) -> None:
        char = self._live(char)
        self._recorder.add(char, "unnotify")

    async def read_gatt_char(self, char: Any, **_: Any) -> bytearray:
        char = self._live(char)
        trigger = self._recorder.add(char, "read")
        uuid = _uuid(char)
        try:
            value = self.respond(trigger, "read", uuid)
        except wire_beds.ReadDenied as exc:
            from bleak.exc import BleakError

            self._recorder.input(trigger, "read_error", uuid, b"", str(exc))
            raise BleakError(str(exc)) from exc
        self._recorder.input(trigger, "value", uuid, value)
        return bytearray(value)

    async def pair(self, *_: Any, **__: Any) -> bool:
        self._recorder.add("-", "pair")
        return True

    def drop(self, trigger: int | str) -> None:
        self._recorder.input(trigger, "disconnect", "-", b"")
        self.is_connected = False

    def lose_link(self, trigger: int | str) -> None:
        self._recorder.input(trigger, "disconnect", "-", b"", "link_loss")
        self.is_connected = False
        self.lost = True
        if self.link_lost is not None:
            self.link_lost()

    async def disconnect(self) -> bool:
        trigger = self._recorder.add("-", "disconnect")
        self.respond(trigger, "disconnect", "-")
        return True


class ModelClient(WireClient):
    """Route model reports to the current subscription, including resubscriptions."""

    def __init__(self, recorder: Recorder, layout: dict[str, Any], recipe: wire_beds.Recipe) -> None:
        super().__init__(recorder, layout)
        self.recipe = recipe
        self.bed = recipe.bed
        self.active: dict[str, int] = {}
        self.model_error: Exception | None = None

    def lose_link(self, trigger: int | str) -> None:
        self.active.clear()
        self.bed.respond("disconnect", "-", b"", self._recorder.now_ms, lambda *_: None)
        super().lose_link(trigger)

    def check_model(self) -> None:
        if self.model_error is not None:
            raise ValueError(f"invalid device exchange: {self.model_error}") from self.model_error

    async def stop_notify(self, char: Any) -> None:
        self.active.pop(_uuid(char), None)
        await super().stop_notify(char)

    def respond(self, trigger: int | str, action: str, uuid: str, data: bytes = b"") -> bytes:
        if action == "subscribe":
            self.active[uuid] = len(self._subscribers) - 1
        if action == "disconnect":
            self.active.clear()
            self.drop(trigger)

        def notify(target: str, frame: bytes) -> None:
            if (index := self.active.get(target)) is None:
                return
            if action in {"subscribe", "read"}:
                asyncio.get_running_loop().call_soon(self.deliver, trigger, index, frame)
            else:
                self.deliver(trigger, index, frame)

        try:
            return self.bed.respond(action, uuid, data, self._recorder.now_ms, notify)
        except wire_beds.ReadDenied:
            raise
        except Exception as err:
            # A controller may suppress failures of optional probes. Never
            # accept a broken simulation as a successful capture.
            self.model_error = self.model_error or err
            raise


class ReplayClient(WireClient):
    """Consume the input stream only. Never use expected writes or state to drive the bed."""

    def __init__(self, recorder: Recorder, layout: dict[str, Any], events: list[list[Any]]) -> None:
        super().__init__(recorder, layout)
        self._events: dict[int | str, list[list[Any]]] = {}
        for event in events:
            self._events.setdefault(event[1], []).append(event)

    def respond(self, trigger: int | str, action: str, uuid: str, data: bytes = b"") -> bytes:
        value = b""
        for at, _, kind, target, payload, *args in self._events.pop(trigger, ()):
            frame = bytes.fromhex(payload)
            delay_ms = at - self._recorder.now_ms
            if kind == "read_error":
                if action != "read" or target != uuid or delay_ms or frame:
                    raise ValueError(f"unexpected read error for {target}")
                detail, = args
                raise wire_beds.ReadDenied(detail)
            if kind == "value":
                if action != "read" or target != uuid:
                    raise ValueError(f"unexpected read response for {target}")
                value = frame
            elif kind == "disconnect":
                lose = self.lose_link if args == ["link_loss"] else self.drop
                if delay_ms > 0:
                    asyncio.get_running_loop().call_later(delay_ms / 1000, lose, trigger)
                else:
                    lose(trigger)
            elif kind == "notify":
                (index,) = args
                if delay_ms > 0:
                    asyncio.get_running_loop().call_later(
                        delay_ms / 1000, self.deliver, trigger, index, frame
                    )
                elif action in {"subscribe", "read"}:
                    asyncio.get_running_loop().call_soon(self.deliver, trigger, index, frame)
                else:
                    self.deliver(trigger, index, frame)
            else:
                raise ValueError(f"unknown device event {kind} at {at} ms")
        return value


class FakeClient(WireClient):
    """Legacy replies by subscription, write prefix, read UUID or command boundary."""

    def __init__(self, recorder: Recorder, layout: dict[str, Any], replies: dict[str, str]) -> None:
        super().__init__(recorder, layout)
        self._replies = replies
        self.answer: Callable[[bytes], bytes | None] | None = None

    def publish(self, trigger: int | str, frame: bytes, uuid: str | None = None) -> None:
        for index, (target, _) in enumerate(self._subscribers):
            if uuid is None or _uuid(target) == uuid:
                self.deliver(trigger, index, frame)

    def respond(self, trigger: int | str, action: str, uuid: str, data: bytes = b"") -> bytes:
        if action == "write":
            for key, reply in self._replies.items():
                if key.startswith("write:") and data.hex().startswith(key[6:]):
                    for frame in reply.split(","):
                        self.publish(trigger, bytes.fromhex(frame))
            if self.answer is not None and (answer := self.answer(data)) is not None:
                self.publish(trigger, answer)
        elif action == "subscribe":
            if (reply := self._replies.get(uuid, self._replies.get("*"))) is not None:
                asyncio.get_running_loop().call_soon(
                    self.deliver, trigger, len(self._subscribers) - 1, bytes.fromhex(reply)
                )
        elif action == "read":
            if reply := self._replies.get(f"read-notify:{uuid}"):
                for frame in reply.split(","):
                    asyncio.get_running_loop().call_soon(
                        self.publish, trigger, bytes.fromhex(frame), uuid
                    )
            return bytes.fromhex(self._replies.get(f"read:{uuid}", ""))
        elif action == "disconnect":
            self.drop(trigger)
        return b""


def capture_client(
    scenario: Scenario, recorder: Recorder, layout: dict[str, Any],
) -> ModelClient | FakeClient:
    """Use the same receiver for snapshot, lease and entity test sessions."""
    recipe = wire_beds.create(
        scenario.bed_type, scenario.protocol_variant, scenario.id, layout,
    )
    if recipe is not None:
        return ModelClient(recorder, layout, recipe)
    return FakeClient(recorder, layout, scenario.replies)


class ShusFeedback:
    """Synthetic SHUS reports for recording independent comfort writes."""

    def __init__(self) -> None:
        self.points = bytearray((40, 60, 20, 15))
        self.positions = bytes((3, 7, 9, 10))
        self.mode = 1
        self.inflation = b"\x08\x0f\x01"

    def publish(self, client: FakeClient, trigger: str) -> None:
        body = b"\xbb\x12\x31\x01\x03" + self.points[:2] + bytes.fromhex("19 23 13 1d 00 00 00 00 00 00 ff")
        waist = b"\xbb\x0b\x31\x06" + self.points[2:] + bytes.fromhex("14 19 15 16 7e")
        settings = bytes.fromhex("bb 12 31 05") + self.positions + bytes((self.mode,)) + self.inflation + bytes.fromhex("00 77 06 1e 1f aa")
        client.publish(trigger, body + waist + settings)

    def accept(self, events: list[Event]) -> None:
        for _, _, kind, frame in events:
            if kind is not False or len(frame) < 3:
                continue
            if frame[2] == 0xC5:
                self.points[:len(frame) - 3] = frame[3:]
            elif frame[2] == 0xC7:
                head, foot, right, shared = frame[3:7]
                self.positions = bytes((head, right, foot, shared))
            elif frame[2] == 0xD8:
                self.mode = frame[3]
            elif frame[2] == 0xC8:
                self.inflation = frame[3:6]


def _collapse(events: list[Event]) -> list[list[Any]]:
    """Collapse constant-interval repeats of one event into ``[t, char, kind, hex, n, dt]``."""
    runs: list[list[Any]] = []
    for at, char, kind, data in events:
        t_ms = round(at * 1000)
        hex_data = data.hex()
        if runs:
            last = runs[-1]
            same = last[1] == char and last[2] == kind and last[3] == hex_data
            if same and last[4] == 1:
                last[4], last[5] = 2, t_ms - last[0]
                continue
            if same and t_ms - (last[0] + last[5] * (last[4] - 1)) == last[5]:
                last[4] += 1
                continue
        runs.append([t_ms, char, kind, hex_data, 1, 0])
    return runs


# ---------------------------------------------------------------------------
# Coordinator stub
# ---------------------------------------------------------------------------


async def _run_inline(func: Callable[..., Any], *args: Any) -> Any:
    return func(*args)


def _spawn(coro: Any, *_: Any, **__: Any) -> asyncio.Task[Any]:
    return asyncio.ensure_future(coro)


class Coordinator:
    """The coordinator surface controllers use, with the real pulse defaults.

    Attributes a controller reads that this stub lacks raise ``AttributeError``,
    which the capture records, rather than returning a silent mock.
    """

    def __init__(
        self, bed_type: str, variant: str | None, data: dict[str, Any],
        pulse: tuple[int, int] | None = None,
    ) -> None:
        from custom_components.adjustable_bed.const import (
            MALOUF_LAYOUT_AUTO,
            MALOUF_MEMORY_SLOTS_AUTO,
            VARIANT_AUTO,
            get_motor_pulse_defaults,
        )

        self.bed_type = bed_type
        self.entry = SimpleNamespace(
            data=data,
            options={},
            entry_id="wire-snapshot",
            title="Wire Snapshot Bed",
            async_on_unload=lambda callback: None,
            unique_id="AA:BB:CC:DD:EE:FF",
            async_create_background_task=lambda _hass, coro, *_, **__: _spawn(coro),
        )
        self.hass = SimpleNamespace(
            data={},
            bluetooth_scanners={},
            loop=asyncio.get_running_loop(),
            async_add_import_executor_job=_run_inline,
            async_add_executor_job=_run_inline,
            async_create_task=_spawn,
            async_create_background_task=_spawn,
            states=SimpleNamespace(get=lambda _entity_id: None),
            config=SimpleNamespace(
                time_zone="UTC",
                config_dir="/nonexistent/wire-snapshot",
                path=lambda *parts: "/".join(("/nonexistent/wire-snapshot", *parts)),
            ),
            config_entries=SimpleNamespace(
                async_get_entry=lambda entry_id: (
                    self.entry if entry_id == "wire-snapshot" else None
                ),
                async_entries=lambda *_: [self.entry],
                async_update_entry=self._update_entry,
            ),
        )
        self.motor_pulse_count, self.motor_pulse_delay_ms = pulse or get_motor_pulse_defaults(
            bed_type, variant or VARIANT_AUTO
        )
        self.cancel_command = asyncio.Event()
        self.stop_epoch = 0
        self.cancel_counter = 0
        self.connection_generation = 0
        self.has_failed_hold_release = False
        # A scripted bed never moves: a queued command ends a followed move at once.
        self.command_scheduler = SimpleNamespace(token=object(), stop_epoch=0, has_pending=True, active=None)
        self.register_position_callback = lambda _callback: lambda: None
        self._command_lock = asyncio.Lock()
        self.address = "AA:BB:CC:DD:EE:FF"
        # Some protocols embed the device name; kept from the first capture.
        self.name = "Contract Test Bed"
        self.ble_device_name = "Contract Test Bed"
        self.observed_ble_device_name = None
        self.ble_model = None
        self.motor_count = 2
        self.has_massage = True
        self.is_shutting_down = False
        self.disable_angle_sensing = True
        self.malouf_layout = MALOUF_LAYOUT_AUTO
        self.malouf_memory_slots = MALOUF_MEMORY_SLOTS_AUTO
        self.head_max_angle = self.back_max_angle = 68.0
        self.legs_max_angle = self.feet_max_angle = 45.0
        self.position_data: dict[str, float] = {}
        self.controller_state: dict[str, Any] = {}
        self.cache_updates = False
        self.cache_feedback = False
        self.capability_controller = None
        self.starcode_app_retained_state = None
        self.furnimove_widget_state = (False, None, None)
        self.rize_home_source = "button"
        self.okin_cb = None
        self.client: Any = None
        self.controller: Any = None
        self._offline_controller = None
        self._pairlink_runtime = None
        self._pending_capability_reload = False
        self._pending_internal_bond_marker = None

    def _update_entry(self, entry: Any, *, data: Any = None, options: Any = None, **_: Any) -> bool:
        if data is not None:
            entry.data = dict(data)
        if options is not None:
            entry.options = dict(options)
        return True

    def get_max_angle(self, position_key: str) -> float:
        return 45.0 if position_key in {"legs", "feet"} else 68.0

    def cache_capability_controller(self) -> None:
        """No offline capability controller to keep here."""

    async def async_execute_controller_command(self, command_fn: Any, *_: Any, **__: Any) -> None:
        await command_fn(self.controller)

    async def async_execute_controller_query(self, query_fn: Any, **kwargs: Any) -> Any:
        run_if = kwargs.get("run_if")
        if run_if is not None and not run_if():
            return None
        return await query_fn(self.controller)

    async def async_stop_command(self) -> None:
        self.cancel_command.set()

    async def async_disconnect(self, *_: Any, **__: Any) -> None:
        return None

    async def async_recover_unresponsive_session(self, _expected_session: Callable[[], bool]) -> None:
        """Wire capture keeps the same simulated client throughout the scenario."""

    @contextlib.asynccontextmanager
    async def async_connection_operation_guard(self):
        yield self.async_disconnect

    async def async_start_notify(self) -> None:
        return None

    async def async_write_app_state(self, *_: Any) -> None:
        return None

    async def async_update_app_state(
        self, controller: Any, update: Callable[[dict[str, Any]], Mapping[str, Any]],
    ) -> dict[str, Any]:
        return dict(update(dict(controller.persisted_app_state)))

    async def async_note_control_access_succeeded(self) -> None:
        return None

    @contextlib.contextmanager
    def hold_command_connection(self) -> Generator[None]:
        yield

    def _uses_persistent_connection(self) -> bool:
        return False

    def request_command_cancel(self, *_: Any, **__: Any) -> None:
        self.cancel_command.set()

    def _ignore(self, *_: Any, **__: Any) -> None:
        return None

    def position(self, key: str, angle: float) -> None:
        self.client._recorder.publish("position", key, angle)
        if self.cache_feedback:
            self.position_data[key] = angle

    def handle_controller_state_update(self, key: str, value: object) -> None:
        self.client._recorder.publish("state", key, value)
        if self.cache_feedback:
            self.controller_state[key] = value

    def handle_controller_state_updates(self, *updates: Any) -> None:
        for update in updates:
            self.handle_controller_state_update(update.key, update.value)
            if self.cache_updates:
                self.controller_state[update.key] = update.value

    record_command_trace = _ignore
    save_app_state = clear_position_feedback = resume_disconnect_timer = _ignore
    remember_limoss_remote_capabilities = remember_limoss_remote_features = _ignore
    remember_fsm_relax_capabilities = remember_limoss_keyboard_capabilities = _ignore
    remember_vibradorm_app_metadata = _ignore
    remember_vibradorm_app_floor_default = remember_remacro_led_level = _ignore
    remember_richmat_mh_snapshot = _ignore

    def remember_sleep_number_mcr_client_id(self, identifier: int) -> None:
        self.client.entry_u64["sleep_number_mcr_client_id"] = format(identifier, "x")

    _ble_bond_established = False
    require_persistent_command_connection = _ignore
    save_app_state = _ignore
    remember_vmatbasic_settings = _begin_internal_entry_update = _ignore
    _async_persist_config = _schedule_pending_capability_reload = _ignore


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def capture_settings() -> dict[str, Any]:
    """Inputs shared across all scenarios. Time intervals are milliseconds."""
    return {
        "write_ms": round(WRITE_DURATION_S * 1000),
        "hold_cap_ms": round(HOLD_CAP_S * 1000),
        "stop_after_ms": round(STOP_AFTER_S * 1000),
        "budget_ms": round(COMMAND_BUDGET_S * 1000),
        "drain_ms": round(DRAIN_WINDOW_S * 1000),
        "exceptions": {
            name: {"hold_cap_ms": None if cap is None else round(cap * 1000),
                   "budget_ms": round(budget * 1000)}
            for name, (cap, budget) in COMMAND_LIMITS.items()
        },
        "settle_yields": [SETTLE_YIELDS, TIMEOUT_SETTLE_YIELDS, MAX_SETTLE_YIELDS],
        "instants": [
            {"utc": FROZEN_NOW, "zone": "UTC"},
            {"utc": SECOND_UTC, "zone": SECOND_ZONE},
        ],
        "seed": RANDOM_SEED,
        "address": WireClient.address,
        "mtu": WireClient.mtu_size,
        "default_properties": ALL_PROPERTIES,
    }


def _setup(scenario: Scenario, layout: dict[str, Any]) -> dict[str, Any]:
    """Capture inputs before a controller can mutate them. Service order defines handles."""
    kwargs = dict(scenario.factory_kwargs)
    if "manufacturer_data" in kwargs:
        kwargs["manufacturer_data"] = {str(k): v.hex() for k, v in kwargs["manufacturer_data"].items()}
    gatt = dict(layout)
    if "services" in gatt:
        gatt["services"] = list(gatt["services"].items())
    return {
        "protocol_variant": scenario.protocol_variant,
        "entry_data": copy.deepcopy(scenario.entry_data),
        "factory_kwargs": kwargs,
        "gatt": gatt,
        "layout_id": scenario.layout_id,
        "properties": scenario.properties,
        "pair_primary": scenario.pair_primary,
        "stop_during_timed_move": scenario.stop_during_timed_move,
        **({"cache_feedback": True} if scenario.cache_feedback else {"cache_updates": scenario.cache_updates}),
        **({"bcrypt_salt": scenario.bcrypt_salt} if scenario.bcrypt_salt else {}),
    }


def _restore(sid: str, info: dict[str, Any]) -> tuple[Scenario, dict[str, Any]]:
    setup = dict(info["setup"])
    gatt = dict(setup.pop("gatt"))
    if "services" in gatt:
        gatt["services"] = dict(gatt["services"])
    kwargs = decode_factory(setup.pop("factory_kwargs"))
    return Scenario(
        sid, info["bed_type"], **setup, factory_kwargs=kwargs, pulse=tuple(info["pulse"])
    ), gatt



def _base_entry_data() -> dict[str, Any]:
    from custom_components.adjustable_bed import const

    return {
        const.CONF_FURNIMOVE_REMOTE: "00000",
        const.CONF_LOGICDATA_APP_PROFILE: "phone",
        const.CONF_LOGICDATA_APP_FAMILY: "p1",
        const.CONF_LOGICDATA_APP_LAYOUT: "standard_2",
        const.CONF_LOGICDATA_APP_TRANSPORT: "t1",
        const.CONF_JIECANG_APP_PROFILE: "dreamask",
        const.CONF_JIECANG_APP_LAYOUT: "standard_2",
        const.CONF_JIECANG_APP_TRANSPORT: "g1",
        const.CONF_MALOUF_APP_PROFILE: "malouf",
        const.CONF_MALOUF_APP_MODEL: "L600",
        const.CONF_MALOUF_APP_TRANSPORT: "okin_new",
        const.CONF_STARCODE_M5X5_PROFILE: "cb25",
        const.CONF_STARCODE_M1X12_PROFILE: "cb25",
        const.CONF_BLE_DEVICE_NAME: "STAR252201123456",
        const.CONF_PRODUCT_TYPE: "bed",
        const.CONF_VIBRADORM_APP_PROFILE: "caresse",
        const.CONF_VIBRADORM_CONTROL_TYPE: "2",
        const.CONF_VMATBASIC_PROFILE: "basic",
        const.CONF_REMACRO_MODEL: 50,
        const.CONF_STARCODE_COMMAND_SELECTOR: "none",
        const.CONF_STARCODE_UI_SELECTOR: "none",
        const.CONF_STARCODE_TRANSPORT_SELECTOR: "BOX3633",
    }


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def deterministic_process_state(
    bcrypt_salt: str | None = None, *, saved: list[list[Any]] | None = None,
    recorded: list[list[Any]] | None = None,
) -> Generator[None]:
    """Seed randomness, reset app-global counters and empty HA's Bluetooth history.

    Nonces, session ids and process-wide sequence numbers then repeat, whatever
    ran earlier in the process.
    """
    from itertools import count
    from unittest.mock import patch

    from custom_components.adjustable_bed.beds.fsm_relax import caresse
    from custom_components.adjustable_bed.beds.limoss.remote_protocol import APP_SEQUENCE
    from scripts.wire_entropy import draw_inputs

    with contextlib.ExitStack() as stack:
        if bcrypt_salt:
            import bcrypt

            def salt(rounds: int = 12, prefix: bytes = b"2b") -> bytes:
                if not bcrypt_salt.startswith(f"${prefix.decode()}${rounds:02}$"):
                    raise ValueError("unexpected bcrypt settings for snapshot")
                return bcrypt_salt.encode()

            stack.enter_context(patch.object(bcrypt, "gensalt", salt))
        stack.enter_context(draw_inputs(
            RANDOM_SEED, saved=saved, recorded=recorded if recorded is not None else [],
        ))
        stack.enter_context(patch.object(APP_SEQUENCE, "value", 0))
        stack.enter_context(patch.object(caresse, "_COUNTER", count()))
        # Start with an empty Bluetooth view. Scenarios can register their
        # simulated scanner for the lifetime of a connected receiver.
        from homeassistant.components import bluetooth

        stack.enter_context(
            patch.object(bluetooth, "async_last_service_info", lambda *_, **__: None)
        )
        stack.enter_context(patch.object(bluetooth, "async_current_scanners", lambda *_: []))
        stack.enter_context(patch.object(
            bluetooth, "async_scanner_by_source",
            lambda hass, source: getattr(hass, "bluetooth_scanners", {}).get(source),
        ))
        yield


def _attach_legacy_remote_bluez(client: Any) -> None:
    from unittest.mock import Mock

    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast import MessageType

    from custom_components.adjustable_bed.codec.okin_nframe import WRITE_UUID
    from custom_components.adjustable_bed.profiles.okin_legacy_remotes import AUX_WRITE

    writers = {}
    for uuid in (WRITE_UUID, AUX_WRITE):
        if (char := client.services.get_characteristic(uuid)) is not None:
            path = f"/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/char{char.handle:04x}"
            char.obj = (path,)
            writers[path] = char

    async def call(message: Any) -> Any:
        char = writers[message.path]
        response = message.body[1]["type"].value == "request"
        await client.write_gatt_char(char, message.body[0], response=response)
        return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN, body=[])

    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=call))


async def _build(scenario: Scenario, client: Any, *, zone: str = "UTC") -> Any:
    from custom_components.adjustable_bed.controller_factory import create_controller

    coordinator = Coordinator(
        scenario.bed_type,
        scenario.protocol_variant,
        {**(_base_entry_data() if scenario.entry_defaults is None else scenario.entry_defaults),
         **scenario.entry_data},
        scenario.pulse,
    )
    coordinator.hass.config.time_zone = zone
    coordinator.client = client
    coordinator.cache_feedback = scenario.cache_feedback
    coordinator.cache_updates = not scenario.cache_feedback and scenario.cache_updates
    if scenario.bed_type == "axis":
        from bleak.backends.device import BLEDevice

        from custom_components.adjustable_bed.profiles.axis import selected

        client._connected_device = BLEDevice(
            client.address, scenario.factory_kwargs.get("device_name"), {}
        )
        model = selected(coordinator.entry.data)
        coordinator.motor_pulse_delay_ms = model.repeat_ms
        coordinator.motor_count = len(model.motors)
    if scenario.bed_type == "shus":
        coordinator.command_scheduler = SimpleNamespace(
            token=object(), stop_epoch=0, has_pending=False, active=None, has_pending_stop=False
        )
    if scenario.bed_type in {"hugel", "lattoflex"}:
        from unittest.mock import Mock

        from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
        from dbus_fast import MessageType

        from custom_components.adjustable_bed.codec.keeson import JALON_WRITE
        from custom_components.adjustable_bed.codec.vibradorm import CBI_CHAR_UUID

        response = scenario.bed_type == "hugel"
        tx = client.services.get_characteristic(JALON_WRITE if response else CBI_CHAR_UUID)
        tx.obj = ("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0001/char0002",)

        async def call(message: Any) -> Any:
            assert message.path == tx.obj[0]
            assert message.body[1]["type"].value == ("request" if response else "command")
            await client.write_gatt_char(tx, message.body[0], response=response)
            return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN, body=[])

        client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=call))
    from custom_components.adjustable_bed.const import OKIN_LEGACY_REMOTE_BED_TYPES

    if scenario.bed_type in OKIN_LEGACY_REMOTE_BED_TYPES:
        _attach_legacy_remote_bluez(client)
        coordinator.motor_count = scenario.entry_data["motor_count"]
    if scenario.bed_type == "zinus":
        coordinator.motor_count = scenario.entry_data["motor_count"]
    if scenario.bed_type == "ar_connect":
        coordinator.motor_count = int(scenario.entry_data.get("motor_count", 2))
    if scenario.bed_type in {"dynasty_base_a", "movita"}:
        coordinator.motor_count = scenario.entry_data["motor_count"]
    if scenario.bed_type in {"aminach", "aminach_basic"}:
        coordinator.motor_count = scenario.entry_data.get("motor_count", 2)
    if scenario.bed_type in {"moteck_tba5", "moteck_tba3", "umec_tba3"}:
        coordinator.motor_count = scenario.entry_data.get("motor_count", 2)
    if scenario.bed_type == "junasleep":
        coordinator.ble_device_name = scenario.entry_data["ble_device_name"]
    if scenario.bed_type == "solace" and scenario.protocol_variant in {"sleep_sophie", "homekobo"}:
        coordinator.ble_device_name = scenario.entry_data["ble_device_name"]
    if scenario.bed_type == "mpe_v2" or scenario.bed_type == "ai_bed" and scenario.layout_id in {
        "mpe_v2", "mpe_v2:adaptive",
    }:
        from bleak.backends.device import BLEDevice

        client._connected_device = BLEDevice(
            client.address, scenario.entry_data["ble_device_name"], {}
        )
    if scenario.bed_type == "sealy_smart_life":
        from bleak.backends.device import BLEDevice

        client._connected_device = BLEDevice(client.address, "KSSLBED00DEMO", {})
    if scenario.pair_primary is not None:
        from custom_components.adjustable_bed.const import CONF_BED_TYPE, CONF_BLE_DEVICE_NAME
        from custom_components.adjustable_bed.coordinator import ChildEntryView
        from custom_components.adjustable_bed.pairing import (
            build_pair_entry_data,
            effective_child_data,
        )

        right = {**coordinator.entry.data, CONF_BED_TYPE: scenario.bed_type,
                 "address": coordinator.address}
        left = {**right, CONF_BLE_DEVICE_NAME: scenario.pair_primary, "address": "AA:BB:CC:DD:EE:01"}
        coordinator.entry.data = build_pair_entry_data(left, right, name="Wire Snapshot Pair")
        parent = cast(Any, coordinator.entry)
        cast(Any, coordinator).entry = ChildEntryView(
            parent, effective_child_data(parent.data, "right"), lambda _data: None,
        )
    if scenario.bed_type == "powersbedding":
        coordinator.ble_device_name = coordinator.entry.data["ble_device_name"]
    controller = await create_controller(
        cast(Any, coordinator),
        scenario.bed_type,
        scenario.protocol_variant,
        client,
        **scenario.factory_kwargs,
    )
    coordinator.controller = controller
    client.link_lost = controller.on_disconnect
    if scenario.restored_state is not None:
        controller.restore_persisted_app_state(copy.deepcopy(scenario.restored_state))
    elif scenario.bed_type == "avek" and scenario.entry_defaults is None:
        controller.restore_persisted_app_state({"app_id": "001122334455"})
    return controller


async def _timed(
    awaitable: Awaitable[Any], recorder: Recorder, clock: FakeClock,
    *, budget: float = COMMAND_BUDGET_S,
) -> dict[str, Any]:
    """Run one phase on the virtual budget and summarise what it put on the wire."""
    try:
        await asyncio.wait_for(awaitable, budget)
    except NotImplementedError:
        if recorder.events:
            return {"status": "not_implemented", "writes": _collapse(recorder.events)}
        return {"status": "unsupported"}
    except TimeoutError:
        return {"status": "timeout", "writes": _collapse(recorder.events)}
    except Exception as err:  # noqa: BLE001 - recorded, not hidden
        if os.environ.get("WIRE_SNAPSHOT_VERBOSE"):
            print(f"  {type(err).__name__}: {str(err)[:200]}", file=sys.stderr)
        return {
            "status": "error",
            "error": type(err).__name__,
            **({"detail": str(err)} if recorder.save_errors else {}),
            "writes": _collapse(recorder.events),
        }
    if not recorder.events:
        return {"status": "no_writes"}
    return {"status": "ok", "writes": _collapse(recorder.events)}


async def _connect_moteck_adapter(controller: Any) -> None:
    from unittest.mock import AsyncMock, Mock, patch

    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast import MessageType

    from custom_components.adjustable_bed import bluetooth_bond
    from custom_components.adjustable_bed.profiles.moteck_tba5 import CCCD, RX, TX

    coordinator = controller._coordinator
    client = controller.client
    source = "02:11:22:33:44:55"
    adapter_path = "/org/bluez/hci0"
    device_path = f"{adapter_path}/dev_AA_BB_CC_DD_EE_FF"
    client._connected_scanner = SimpleNamespace(source=source)
    coordinator.hass.bluetooth_scanners[source] = SimpleNamespace(
        source=source, adapter="hci0", details=SimpleNamespace(scanner_type="usb"),
    )
    objects = {
        adapter_path: {"org.bluez.Adapter1": {"Address": source}},
        device_path: {"org.bluez.Device1": {
            "Address": client.address, "Adapter": adapter_path, "Connected": True,
        }},
    }
    rx, tx = client.services.get_characteristic(RX), client.services.get_characteristic(TX)
    rx.obj = (f"{device_path}/service0001/char0002",)
    tx.descriptors.append(SimpleNamespace(uuid=CCCD))

    async def call(message: Any) -> Any:
        assert message.path == rx.obj[0]
        response = message.body[1]["type"].value == "request"
        await client.write_gatt_char(rx, message.body[0], response=response)
        return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN, body=[])

    client._backend = Mock(
        spec=BleakClientBlueZDBus, _device_path=device_path, _bus=SimpleNamespace(call=call),
    )
    coordinator.connection_generation += 1
    with patch.object(bluetooth_bond, "_async_managed_objects", AsyncMock(return_value=objects)):
        await controller.async_on_connect(SimpleNamespace(async_start_notify=functools.partial(controller.start_notify, controller._coordinator.position)))


async def _connect_caresse_limoss(controller: Any) -> None:
    from custom_components.adjustable_bed.codec import limoss

    client = controller.client
    if isinstance(client, FakeClient):
        answers = {
            0x02: bytes.fromhex("02 08 01 00 02"), 0x00: bytes.fromhex("00 01 02 03 04"),
            0x01: bytes.fromhex("01 02 03 04 05"), 0x05: limoss.body(0x05),
            **{op: limoss.body(op, (op * 3).to_bytes(4, "big")) for op in limoss.POSITION_OPCODES},
        }

        def answer(frame: bytes) -> bytes | None:
            body = limoss.decode(frame)
            if body is not None and (payload := answers.get(body[0])) is not None:
                return limoss.frame(payload, 0)
            return None

        client.answer = answer
    controller._coordinator.entry.state = None
    controller.restore_persisted_app_state({"slots": {"1": {"0": 48, "1": 96, "2": 144, "3": 192}}})
    await controller.async_discover_capabilities()
    if controller._optional_task is not None:
        await controller._optional_task


async def _session_connect(
    controller: Any, recorder: Recorder, start_notify: Callable[[], Awaitable[None]],
    scanner: dict[str, Any] | None,
) -> None:
    coordinator = controller._coordinator
    client = controller.client
    session = SimpleNamespace(
        client=client, is_current=lambda: coordinator.client is client and client.is_connected,
        address=coordinator.address, hass=coordinator.hass, async_start_notify=start_notify,
    )
    if scanner is None:
        await controller.async_on_connect(session)
        return

    from unittest.mock import Mock, patch

    from bleak_esphome.backend.client import ESPHomeClient

    from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker

    if scanner["backend"] != "esphome" or recorder.advertisement_hex is None:
        raise ValueError("missing proxy advertisement")
    advertisement = bytes.fromhex(recorder.advertisement_hex)
    client._backend = Mock(spec=ESPHomeClient)
    client._connected_scanner = SimpleNamespace(source=scanner["source"])
    proxy = SimpleNamespace(
        source=scanner["source"], connectable=scanner["connectable"],
        serialize_discovered_devices=lambda: SimpleNamespace(
            discovered_device_advertisement_datas={
                session.address: (client, SimpleNamespace(rssi=scanner["rssi"])),
            },
            discovered_device_timestamps={session.address: advertisement_time_marker()},
            discovered_device_raw={session.address: advertisement},
        ),
    )
    with patch("homeassistant.components.bluetooth.async_scanner_by_source", return_value=proxy):
        await controller.async_on_connect(session)


async def _connect(
    controller: Any, recorder: Recorder, clock: FakeClock, steps: list[str | dict[str, int]] | None = None,
    scanner_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replay the coordinator's post-connect hooks and record any handshake traffic."""
    from custom_components.adjustable_bed.const import (
        BED_TYPE_M_FIRM_900,
        BED_TYPE_POWER_BOB_ULTRA,
        IFLEX_RECEIVER_KEYS,
        KEESON_VARIANT_SIALIY,
        ORTHO_APP_BED_TYPES,
    )
    from custom_components.adjustable_bed.profiles.smart_base import VERIFIED_APPS

    async def start_notify() -> None:
        await controller.start_notify(controller._coordinator.position)

    async def hooks() -> None:
        if steps is not None:
            for step in steps:
                if isinstance(step, dict):
                    if set(step) != {"wait_ms"} or type(step["wait_ms"]) is not int or step["wait_ms"] <= 0:
                        raise ValueError("invalid virtual startup wait")
                    await asyncio.sleep(step["wait_ms"] / 1000)
                elif step == "start_notify":
                    await start_notify()
                elif step == "async_on_connect":
                    await _session_connect(controller, recorder, start_notify, scanner_settings)
                elif step == "settle_notifications":
                    # Allow reports queued by start_notify to reach the parser
                    # before the first unrelated control is attempted.
                    await asyncio.sleep(0)
                elif step in {"async_discover_capabilities", "discover_features", "send_pin", "start_keepalive", "query_config"}:
                    result = getattr(controller, step)()
                    if inspect.isawaitable(result):
                        result = await result
                    if step == "discover_features" and result is False:
                        raise ConnectionError("receiver discovery did not complete")
                else:
                    raise ValueError(f"unknown startup hook {step!r}")
            return
        # The coordinator's startup order, with notifications always started.
        if controller._coordinator.bed_type == "aeroflex_bed":
            from unittest.mock import patch

            name = controller._coordinator.entry.data["product_type"].encode()
            advertising = SimpleNamespace(raw=recorder.advertised(bytes((len(name) + 1, 0x09)) + name))
            with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertising):
                await start_notify()
            return
        if getattr(getattr(controller, "profile", None), "key", None) == KEESON_VARIANT_SIALIY:
            coordinator = controller._coordinator
            coordinator.connection_generation += 1
            await controller.async_on_connect(SimpleNamespace(
                client=controller.client, address=coordinator.address, is_current=lambda: True,
            ))
            return
        if controller._coordinator.bed_type == "okin_remote_bts":
            client = controller.client
            await controller.async_on_connect(SimpleNamespace(
                client=client, is_current=lambda: client.is_connected,
                address=client.address, store_device_info=lambda *_: None,
            ))
            return
        if controller._coordinator.bed_type == "adjustable_lift_bed":
            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )

            client = controller.client
            name = controller.profile.name.encode()
            address = client.address
            scanner = SimpleNamespace(
                source="mock-adapter", connectable=True,
                serialize_discovered_devices=lambda: SimpleNamespace(
                    discovered_device_advertisement_datas={
                        address: (SimpleNamespace(address=address), SimpleNamespace(rssi=-60)),
                    },
                    discovered_device_raw={address: recorder.advertised(bytes((len(name) + 1, 9)) + name)},
                    discovered_device_timestamps={address: advertisement_time_marker()},
                ),
            )
            client._connected_scanner = scanner
            session = SimpleNamespace(
                hass=controller._coordinator.hass, is_current=lambda: client.is_connected,
                async_start_notify=start_notify,
            )
            session.hass.bluetooth_scanners[scanner.source] = scanner
            await controller.async_on_connect(session)
            await controller.async_after_connect(session)
            if (startup_task := controller._startup_task) is not None:
                await startup_task
            return
        if controller._coordinator.bed_type in {"moteck_tba5", "moteck_tba3", "umec_tba3"}:
            await _connect_moteck_adapter(controller)
            return
        if controller._coordinator.bed_type == "caresse_limoss":
            await _connect_caresse_limoss(controller)
            return
        if controller._coordinator.bed_type == "cheers_smart_bed":
            await controller.async_on_connect(SimpleNamespace(
                client=controller.client, address=controller._coordinator.address,
                is_current=lambda: True,
            ))
            return
        if controller._coordinator.bed_type == "taly":
            await controller.async_discover_capabilities()
            await controller.async_on_connect(SimpleNamespace(
                hass=controller._coordinator.hass, async_start_notify=start_notify,
            ))
            return
        if controller._coordinator.bed_type == "emons":
            from unittest.mock import patch

            from homeassistant.components import bluetooth

            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )
            coordinator = controller._coordinator
            address = coordinator.address
            advertisement = SimpleNamespace(
                address=address, device=SimpleNamespace(address=address),
                raw=recorder.advertised(bytes.fromhex("11 07 e8 e5 a7 f8 ad 00 14 02 10 97 41 7e e5 ff 8e 51")),
                rssi=-60, time=advertisement_time_marker(),
            )
            coordinator.connection_generation += 1
            with patch.object(bluetooth, "async_last_service_info", return_value=advertisement):
                await controller.async_on_connect(SimpleNamespace(
                    client=controller.client, address=address, is_current=lambda: True,
                ))
            return
        from custom_components.adjustable_bed.const import APP_PROFILE_DR_OZ

        if getattr(controller, "app_profile", None) == APP_PROFILE_DR_OZ:
            from unittest.mock import patch

            from homeassistant.components import bluetooth

            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )
            from custom_components.adjustable_bed.codec.malouf import TRANSPORTS

            coordinator = controller._coordinator
            okin = controller.client.services.get_service(TRANSPORTS["okin_legacy"].command_service)
            raw = b"\x05\x09OKIN" if okin else b"\x05\x09QRRM\x03\x03\xe9\xfe"
            source = "dr-oz-wire"
            controller.client._connected_scanner = SimpleNamespace(source=source)
            address = coordinator.address
            snapshot = SimpleNamespace(
                discovered_device_advertisement_datas={
                    address: (SimpleNamespace(address=address), SimpleNamespace(rssi=-50)),
                },
                discovered_device_timestamps={address: advertisement_time_marker()},
                discovered_device_raw={address: recorder.advertised(raw)},
            )
            scanner = SimpleNamespace(
                source=source, connectable=True, serialize_discovered_devices=lambda: snapshot,
            )
            with patch.object(bluetooth, "async_scanner_by_source", return_value=scanner):
                await controller.async_discover_capabilities()
            coordinator.connection_generation += 1
            await controller.async_on_connect(SimpleNamespace(async_start_notify=start_notify))
            return
        if controller._coordinator.bed_type == "easy_rest":
            from unittest.mock import patch

            from homeassistant.components import bluetooth

            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )

            address = controller._coordinator.address
            name = controller._coordinator.entry.data.get("ble_device_name", "SMARTBED0").encode()
            advertisement = SimpleNamespace(
                address=address,
                device=SimpleNamespace(address=address),
                raw=recorder.advertised(bytes((len(name) + 1, 9)) + name),
                manufacturer_data={},
                rssi=-60,
                time=advertisement_time_marker(),
            )
            with patch.object(bluetooth, "async_last_service_info", return_value=advertisement):
                await controller.async_discover_capabilities()
            controller._coordinator.connection_generation += 1
            await controller.async_on_connect(SimpleNamespace(async_start_notify=start_notify))
            return
        discovery = controller.async_discover_capabilities()
        if inspect.isawaitable(discovery):
            await discovery
        if controller._coordinator.bed_type == "lattoflex":
            coordinator = controller._coordinator
            coordinator.connection_generation += 1
            await controller.async_on_connect(SimpleNamespace(
                address=coordinator.address, is_current=lambda: True,
                persist_capability_snapshot=lambda: None,
            ))
            return
        if controller._coordinator.bed_type == "ar_connect":
            await controller.async_on_connect(SimpleNamespace(
                async_require_native_bond=controller.client.pair,
                async_start_notify=start_notify,
                persist_capability_snapshot=lambda: None,
            ))
            return
        if controller._coordinator.bed_type == "softide_335":
            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )

            coordinator = controller._coordinator
            client = controller.client
            address = coordinator.address
            name = coordinator.entry.data["ble_device_name"].encode()
            scanner = SimpleNamespace(
                source="wire-snapshot", connectable=True,
                serialize_discovered_devices=lambda: SimpleNamespace(
                    discovered_device_advertisement_datas={address: (client, SimpleNamespace(rssi=-53))},
                    discovered_device_timestamps={address: advertisement_time_marker()},
                    discovered_device_raw={address: recorder.advertised(bytes((len(name) + 1, 0x09)) + name)},
                ),
            )
            client._connected_scanner = scanner
            coordinator.hass.bluetooth_scanners[scanner.source] = scanner
            session = SimpleNamespace(
                hass=coordinator.hass, client=client, address=address, is_current=lambda: True,
                async_start_notify=start_notify,
            )
            await controller.async_on_connect(session)
            await controller.async_after_connect(session)
            return
        if controller._coordinator.bed_type in (
            "softide", "soflier", "gardaflex", "hugel", "sherwood", "smartrest",
            "luffabenzpro3",
            "cheers_smart_butler",
            *ORTHO_APP_BED_TYPES,
        ):
            controller._coordinator.connection_generation += 1
            session = SimpleNamespace(client=controller.client, is_current=lambda: True,
                                      address=controller._coordinator.address,
                                      async_start_notify=start_notify)
            await controller.async_on_connect(session)
            return
        if controller._coordinator.bed_type in {"powersbedding", "active_sleep"}:
            await controller.async_on_connect(SimpleNamespace(
                async_start_notify=start_notify,
                persist_capability_snapshot=lambda: None,
            ))
            return
        if controller._coordinator.bed_type == "sealy_posturematic":
            controller._coordinator.connection_generation += 1
            session = SimpleNamespace(async_start_notify=start_notify)
            await controller.async_on_connect(session)
            await controller.async_after_connect(session)
            return
        if controller._coordinator.bed_type in {"dandy_home", "easyctrl", "smart_sleep", "cheerssleep", "enso2", "relax_motion", "comfortbase_ore", "electrobed"}:
            # These v5 profiles own startup in their hook, without session helpers.
            await controller.async_on_connect(None)
            return
        from custom_components.adjustable_bed.const import (
            BED_TYPE_SWISSFLEX,
            OKIN_GATEWAY_APP_TYPES,
            OKIN_LEGACY_REMOTE_BED_TYPES,
        )

        if controller._coordinator.bed_type == "yuanfang_luna":
            session = SimpleNamespace(
                is_current=lambda: True, client=controller.client,
                address=controller._coordinator.address, async_start_notify=start_notify,
            )
            await controller.async_on_connect(session)
            return

        if controller._coordinator.bed_type in {
            "customatic_demo", "askona", "roewa", "hastens", "hilding_anders", "dewert_smart_remote", "flex_remote", "aireloom_remote", "vispring",
            *OKIN_GATEWAY_APP_TYPES, *OKIN_LEGACY_REMOTE_BED_TYPES,
        }:
            session = SimpleNamespace(
                async_start_notify=start_notify, store_device_info=lambda *_, **__: None,
                is_current=lambda: True, client=controller.client,
                address=controller._coordinator.address,
            )
            await controller.async_on_connect(session)
            await controller.async_read_device_info(session)
            if controller._coordinator.bed_type == BED_TYPE_SWISSFLEX:
                await controller.async_after_connect(session)
            return
        if controller._coordinator.bed_type == "neomotion":
            session = SimpleNamespace(async_start_notify=start_notify)
            await controller.async_on_connect(session)
            await controller.async_after_connect(session)
            return
        if controller._coordinator.bed_type in {"banville", "beyosa", "dauphin", "duroflex_wave", "jd_jingzao", "calma", "harlequin", "shuda", "sleeptime", "mattresspoint", "morpheus", "dreamotion_smart", "progressive_sleep"}:
            await controller.async_on_connect(SimpleNamespace(async_start_notify=start_notify))
            return
        if controller._coordinator.bed_type in {"amada", "meisemobell", "rize_home", "superior_sleep", "okin_64bit", "betterliving2", "ultramatic_smart_bed", "smart_comfort_synargy", "smart_comfort_synergy", "simmons_blue", "ifit", "beyond_sleep", "vibra_sonic"}:
            session = SimpleNamespace(async_start_notify=start_notify, is_current=lambda: True)
            if controller._coordinator.bed_type == "betterliving2":
                session.store_device_info = lambda *_: None
            await controller.async_on_connect(session)
            return
        bed_type = controller._coordinator.bed_type
        if bed_type == "tempur_china":
            from unittest.mock import Mock

            from bleak_esphome.backend.client import ESPHomeClient

            client = controller.client
            client._backend = Mock(spec=ESPHomeClient)
            controller._coordinator.connection_generation += 1
            await controller.async_on_connect(SimpleNamespace(client=client, is_current=lambda: True))
            return
        if bed_type in {"luxury_20_remote", "softide_ble_h", "softide_ble_m"}:
            await controller.async_on_connect(SimpleNamespace(
                client=controller.client, is_current=lambda: controller.client.is_connected,
                async_start_notify=start_notify,
            ))
            return
        if bed_type == "qms_trimix":
            await controller.async_on_connect(SimpleNamespace(
                client=controller.client, is_current=lambda: True,
                async_start_notify=start_notify,
                address=controller._coordinator.address,
            ))
            return
        if bed_type == "mattress1st":
            recorder.advertised(b"\x08\x09Reverie")
            await _session_connect(controller, recorder, start_notify, {
                "backend": "esphome", "source": "wire-snapshot", "rssi": -53, "connectable": True,
            })
            return
        if bed_type == "reverie_remote":
            await _session_connect(controller, recorder, start_notify, None)
            return
        if bed_type == "titan_enso":
            from unittest.mock import patch

            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )

            coordinator = controller._coordinator
            info = SimpleNamespace(
                address=coordinator.address, connectable=True, rssi=-53,
                time=advertisement_time_marker(),
            )
            with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info):
                await controller.async_on_connect(SimpleNamespace(
                    client=controller.client, is_current=lambda: True,
                ))
            return
        if bed_type == "rize_aviada":
            from unittest.mock import patch

            coordinator = controller._coordinator
            client = controller.client
            client._connected_scanner = SimpleNamespace(source="wire-snapshot")
            client._backend = object()
            session = SimpleNamespace(
                client=client, is_current=lambda: True,
                address=coordinator.address, hass=coordinator.hass,
            )
            raw = bytes.fromhex("11 07 9e ca dc 24 0e e5 a9 e0 93 f3 a3 b5 01 00 40 6e")
            with (
                patch(
                    "custom_components.adjustable_bed.beds.rize_aviada.fresh_raw_advertisement_from_source",
                    return_value=recorder.advertised(raw),
                ),
                patch("custom_components.adjustable_bed.beds.rize_aviada.client_uses_esphome_proxy", return_value=True),
            ):
                await controller.async_on_connect(session)
            return
        if bed_type in IFLEX_RECEIVER_KEYS or bed_type in VERIFIED_APPS:
            from unittest.mock import patch

            from custom_components.adjustable_bed.bluetooth_freshness import (
                advertisement_time_marker,
            )

            coordinator = controller._coordinator
            app = VERIFIED_APPS.get(bed_type)
            name = b"iFlex"
            if app is not None:
                product = coordinator.entry.data.get("product_type")
                name = (app.receiver_name if product == app.product else str(product)).encode()
            session = SimpleNamespace(
                client=controller.client, is_current=lambda: True,
                async_start_notify=start_notify,
                address=coordinator.address, hass=coordinator.hass,
            )
            info = SimpleNamespace(
                address=session.address, source="wire-snapshot", rssi=-53,
                time=advertisement_time_marker(),
                raw=recorder.advertised(bytes((len(name) + 1, 9)) + name),
            )
            with contextlib.ExitStack() as stack:
                if bed_type in (BED_TYPE_M_FIRM_900, BED_TYPE_POWER_BOB_ULTRA):
                    scanner = SimpleNamespace(
                        source=info.source,
                        connectable=True,
                        serialize_discovered_devices=lambda: SimpleNamespace(
                            discovered_device_advertisement_datas={info.address: (info, info)},
                            discovered_device_raw={info.address: info.raw},
                            discovered_device_timestamps={info.address: info.time},
                        ),
                    )
                    session.client._connected_scanner = scanner
                    coordinator.hass.bluetooth_scanners[scanner.source] = scanner
                else:
                    stack.enter_context(patch(
                        "homeassistant.components.bluetooth.async_last_service_info", return_value=info,
                    ))
                await controller.async_on_connect(session)
            return
        if controller._coordinator.bed_type == "axis":
            await start_notify()
            await controller.async_refresh_diagnostics()
            return
        if controller._coordinator.entry.data.get("protocol_variant") == "svenson":
            await controller.async_on_connect(SimpleNamespace(
                client=controller.client, address=controller._coordinator.address,
                is_current=lambda: True, async_start_notify=start_notify,
            ))
            return
        if controller._coordinator.bed_type in {
            "sven", "symphony", "linx", "lp_comfort", "agingplace", "ergo_wellness", "sleep_assistant",
            "ergoguest", "smart_life_base", "wellness_retreat",
            "sinca_comfort", "meise_motion", "leva", "sleep_assist_pro",
            "atlas_lift", "purely_sleep", "topcare", "comfort_bed", "smart_base", "ambient",
            "ergobq", "ronco_motion", "aminach_control",
        }:
            session = SimpleNamespace(
                client=controller.client, is_current=lambda: True,
                async_start_notify=start_notify,
                persist_capability_snapshot=lambda: None,
            )
            await controller.async_on_connect(session)
            await controller.async_after_connect(session)
            return
        if controller._coordinator.bed_type in {"mline", "nerum", "berun"}:
            await controller.async_on_connect(None)
            await controller.async_after_connect(None)
            return
        if getattr(getattr(controller, "profile", None), "motion_light", False):
            # Purple Premium Plus answering the firmware query with version 121,
            # which offers the motion light, and each status query with the
            # motion light on for 2.5 minutes.
            client = controller.client
            if isinstance(client, FakeClient):
                client.answer = {
                    b"\x01\xc0\x00": bytes.fromhex("a50c" + "00" * 9 + "79"),
                    b"\x00\xb0": bytes.fromhex("a50b" + "00" * 12 + "0105"),
                }.get
            await controller.async_on_connect(SimpleNamespace(
                async_start_notify=start_notify,
            ))
            return
        await start_notify()
        if bed_type == "richmat_sleep_receiver" and controller.app == "thomas":
            # Allow the first heartbeat, split attributes reply and its ACK to
            # finish before capturing controls that require receiver attributes.
            await asyncio.sleep(0.3 + WRITE_DURATION_S * 2)
        if controller._coordinator.bed_type == "shus":
            from custom_components.adjustable_bed.profiles.shus import CLOCK_DELAY

            await asyncio.sleep(CLOCK_DELAY + WRITE_DURATION_S * 2)
        if controller._coordinator.bed_type == "ergobed":
            session = SimpleNamespace(hass=controller._coordinator.hass, is_current=lambda: True)
            await controller.async_after_connect(session)
            if (startup_task := controller._startup_task) is not None:
                await startup_task
        if controller._coordinator.bed_type == "richmat_classic_apps" and getattr(controller, "app", None) == "maxprime":
            await controller.async_after_connect(SimpleNamespace(is_current=lambda: True))
        if controller._coordinator.bed_type in {"komfyd", "comfyds", "suta", "ai_bed", "movita"}:
            await controller.async_after_connect(None)
            if controller._coordinator.bed_type == "ai_bed" and controller.profile.key == "201":
                await asyncio.sleep(0.5 + WRITE_DURATION_S * 2)
        if controller._coordinator.bed_type == "solace" and controller.profile.key in ("sophie", "flexirest", "sleep_sophie"):
            session = SimpleNamespace(is_current=lambda: True, persist_capability_snapshot=lambda: None)
            await controller.async_after_connect(session)
            solace_startup = controller._startup_task
            assert solace_startup is not None, "Solace startup task was not scheduled"
            await solace_startup
        if controller._coordinator.bed_type == "n32_motion_bed":
            # The helper already subscribed; run the app-owned startup on this
            # captured controller without changing older snapshot scenarios.
            async def subscribed() -> None:
                return None

            session = SimpleNamespace(async_start_notify=subscribed)
            await controller.async_on_connect(session)
        for hook in STARTUP_HOOKS.get(controller._coordinator.bed_type, ()):  # noqa: SLF001
            if hasattr(controller, hook):
                await getattr(controller, hook)()

    recorder.events.clear()
    clock.begin_phase()
    return await _timed(hooks(), recorder, clock)


# Bed-specific startup the coordinator runs after notifications, in its order.
STARTUP_HOOKS: dict[str, tuple[str, ...]] = {
    "yamada": ("sync_clock",),
    "ormatek": ("sync_clock", "query_alarm"),
    "octo": ("discover_features", "send_pin", "start_keepalive"),
    "cosyworld": ("discover_features", "send_pin"),
    "jensen": ("query_config",),
    "sleep_number": ("query_config",),
    "sleep_number_mcr": ("query_config",),
}


def _operation(
    controller: Any, recorder: Recorder, clock: FakeClock, call: wire_calls.Description,
) -> Call:
    if "move" not in call:
        return wire_calls.resolve(controller, call, clock.local_start)
    move = wire_calls.resolve(controller, call["move"], clock.local_start)
    if "stop_after_ms" in call:
        return _stopped(move, scheduled=call["scheduled"], after_s=call["stop_after_ms"] / 1000)

    async def leased(ctrl: Any) -> None:
        from tests.hold_lease_wire import run_lease

        ended, split = await run_lease(
            ctrl, recorder, clock, move, require_active=True,
            end=call["lease"], lease_s=call["duration_ms"] / 1000, action=call["action"],
            end_after_s=call["end_after_ms"] / 1000, drain_s=DRAIN_WINDOW_S,
            resource=call.get("resource", "motor:back"),
            renew_after_s=call.get("renew_after_ms", 0) / 1000,
        )
        recorder.lease_end = round(ended * 1000), split

    return leased


async def _run_command(
    controller: Any, recorder: Recorder, clock: FakeClock, command: Command
) -> dict[str, Any]:
    recorder.events.clear()
    cancel = controller._coordinator.cancel_command  # noqa: SLF001
    cancel.clear()
    clock.begin_phase()
    cap, budget = COMMAND_LIMITS.get(command.name, (HOLD_CAP_S, COMMAND_BUDGET_S))

    async def release(delay: float) -> None:
        await asyncio.sleep(delay)
        cancel.set()

    hold_cap = None if cap is None else asyncio.ensure_future(release(cap))
    try:
        try:
            step_starts: list[list[int]] = []
            call = command.call
            if isinstance(call, wire_calls.Steps):
                def mark() -> None:
                    step_starts.append([round(clock.elapsed * 1000), len(recorder.events)])

                call = replace(call, boundary=mark)
            awaitable = call(controller)
        except NotImplementedError:
            return {"status": "unsupported"}
        except Exception as err:  # noqa: BLE001
            return {"status": "error", "error": type(err).__name__}
        result = await _timed(awaitable, recorder, clock, budget=budget)
        if step_starts:
            result["step_starts"] = step_starts
        if recorder.lease_end is not None:
            result["ended_ms"], result["before_release"] = recorder.lease_end
            recorder.lease_end = None
        return result
    finally:
        if hold_cap is not None:
            hold_cap.cancel()


async def _cancel_strays(baseline: set[asyncio.Task[Any]]) -> None:
    """Cancel tasks a controller left running (keepalives, retries) since ``baseline``."""
    strays = [
        t for t in asyncio.all_tasks() if t not in baseline and t is not asyncio.current_task()
    ]
    for task in strays:
        task.cancel()
    await asyncio.gather(*strays, return_exceptions=True)


def _before(
    client: FakeClient, scenario: Scenario, command: Command, trigger: str,
    shus_feedback: ShusFeedback | None,
) -> None:
    """Unsolicited inputs for legacy scenarios, always delivered via subscriptions."""
    if command.name.startswith((
        "select:moodbase_sync_mode=", "switch:moodbase_sync_enabled=", "switch:vivasleep_sync_enabled=",
    )):
        fields = ["0"] * 39
        fields[27] = ("00000" if command.name.startswith("select:") else
                      "00066" if command.name.endswith("=on") else "00065")
        client.publish(trigger, b"$" + " ".join(fields).encode())
        client.publish(trigger, b"R\r")
    if replies := scenario.replies.get(f"before:{command.name}"):
        for frame in replies.split(","):
            client.publish(trigger, bytes.fromhex(frame))
    if shus_feedback is not None:
        shus_feedback.publish(client, trigger)
    if scenario.bed_type == "lp_comfort":
        # Replay a fresh .103 report for each independent action. Wave
        # speed changes start in Wave with an active head and foot.
        from custom_components.adjustable_bed.profiles.lp_comfort import CATALOG, STATE

        mode = "22"
        if command.name.startswith("select:massage_wave_speed="):
            catalog = CATALOG[scenario.entry_data.get("product_type", 10000)]
            mode = "00" if "wave" in catalog.modes else "10"
        client.publish(trigger, bytes.fromhex(f"{mode}0080820000a411223340000000"), STATE)
        if command.name.startswith("switch:control_lock="):
            locked = "80" if command.name.endswith("=on") else "00"
            client._replies = {
                **scenario.replies,
                "write:474554205354415445": f"220080820000a41122334000{locked}00",
            }
    if scenario.bed_type == "ar_connect" and scenario.protocol_variant == "headboard":
        # Replay the frozen source-derived FD01 chunk literals through
        # the actual notification callback before independent actions.
        from custom_components.adjustable_bed.profiles.ar_headboard import TRANSPORTS
        rows = json.loads((REPO_ROOT / "tests/fixtures/ar_connect/parser-vectors.json").read_text())
        for row in rows:
            if row["id"] in {"FD01.length", "FD01.first_chunk", "FD01.completed_chunks"}:
                client.publish(trigger, bytes.fromhex(row["input_hex"]), TRANSPORTS["routine"][1])
    if scenario.bed_type == "axis" and command.name in {"lights_on", "lights_off"}:
        packet = bytes(12) + bytes((int(command.name == "lights_off"),))
        client.publish(trigger, packet)
    if scenario.bed_type == "konfurt":
        # Source-derived status16 admits the app's report-backed toggles.
        # A new report is supplied for each independent action.
        status = ("edfe0000000000000000000000000000" if command.name.endswith("=on")
                  or command.name == "lights_on" else "edfe0000000000050400000000023200")
        client.publish(trigger, bytes.fromhex(status))
    if scenario.bed_type == "ergoguest" and command.name in {"lights_on", "lights_off"}:
        # Each action starts with the opposite state from a frozen DD report.
        status = (
            "dd0000000000000000000000000000c0ff0000000000"
            if command.name == "lights_on"
            else "dd000000000000000000000000004002000000"
        )
        client.publish(trigger, bytes.fromhex(status))
    if scenario.bed_type == "flexispot":
        # An unsolicited, source-derived complete settings report before
        # each action admits read/modify/write without guessing state.
        client.publish(trigger, bytes.fromhex("9b002701651e02061eff01072d8002239500009d"))
    if scenario.bed_type == "ghostbed":
        from custom_components.adjustable_bed.codec import flexispot as ghost_codec
        # Two banked unsolicited records admit exact read/modify/write.
        # Empty alarms avoid imposing a schedule on every captured action.
        for bank in (0, 0x80):
            status = ghost_codec.frame(0x27, bank | 1, {4: 0x65, 5: 30, 6: 2, 15: 3, 16: 0x95})
            client.publish(trigger, bytes(status))


async def capture_scenario(
    scenario: Scenario, layout: dict[str, Any], frozen: Any = None,
    *, saved: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Use a fresh connection for each instant. Store only the second pass's deltas."""
    from homeassistant.util import dt as dt_util

    async def session(second: bool, entry: dict[str, Any] | None) -> dict[str, Any]:
        baseline = asyncio.all_tasks()
        try:
            return await _capture(scenario, layout, frozen, entry, second)
        finally:
            await _cancel_strays(baseline)

    first = await session(False, saved)
    if "call" not in first["commands"].get("connect", {}):
        return first
    other = None
    if saved is not None:
        delta = saved["info"]["second"]
        if delta["instant"] != 1:
            raise ValueError("expected a second capture at instant 1")
        events = list(delta.get("device", saved["info"]["device"]))
        for index, event in delta.get("device_changes", []):
            events[index] = event
        other = {
            "info": {"device": events, "entropy": delta.get("entropy", saved["info"].get("entropy", []))},
            "commands": {**saved["commands"], **delta["commands"]},
        }
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(ZoneInfo(SECOND_ZONE))
    try:
        later = await session(True, other)
    finally:
        dt_util.set_default_time_zone(previous)
    if list(first["commands"]) != list(later["commands"]):
        raise ValueError("clock changed command selection")
    delta = {
        "instant": 1,
        "commands": {k: v for k, v in later["commands"].items() if not same_json(v, first["commands"][k])},
    }
    for key in ("device", "published"):
        if len(first[key]) != len(later[key]):
            delta[key] = later[key]
        elif not same_json(first[key], later[key]):
            delta[key + "_changes"] = [
                [index, row] for index, row in enumerate(later[key]) if not same_json(row, first[key][index])
            ]
    if not same_json(first.get("entropy", []), later.get("entropy", [])):
        delta["entropy"] = later.get("entropy", [])
    first["second"] = delta
    return first


def _order_position_pairs(rows: list[list[Any]], pairs: list[list[str]]) -> None:
    """MCR emits simultaneous left/right pairs via a set. Only those commute."""
    reverse = pairs[1] + pairs[0]
    index = 0
    while index + 4 <= len(rows):
        if rows[index][2] == "position":
            batch = rows[index:index + 4]
            if all(row[:3] == batch[0][:3] for row in batch):
                keys = [row[3] for row in batch]
                if keys == reverse:
                    rows[index:index + 4] = batch[2:] + batch[:2]
                if keys == reverse or keys == pairs[0] + pairs[1]:
                    index += 4
                    continue
        index += 1


async def _capture(
    scenario: Scenario, layout: dict[str, Any], frozen: Any,
    saved: dict[str, Any] | None, second: bool,
) -> dict[str, Any]:
    from custom_components.adjustable_bed.const import IFLEX_RECEIVER_KEYS
    from custom_components.adjustable_bed.profiles.langjue import (
        QUICK_TAP_COOLDOWN_MS,
        REST_ASSIST_VARIANT,
    )

    clock = FakeClock(frozen, second=second)
    recorder = Recorder(clock)
    recorded = None
    if saved is not None and "call" in saved["commands"].get("connect", {}):
        recorded = dict(sorted(saved["commands"].items(), key=lambda item: item[1]["step"]))
    draws: list[list[Any]] = []
    with deterministic_process_state(
        scenario.bcrypt_salt, recorded=draws,
        saved=saved["info"].get("entropy", []) if saved is not None else None,
    ), virtual_time(clock):
        client = (ReplayClient(recorder, layout, saved["info"]["device"]) if saved is not None
                  else capture_client(scenario, recorder, layout))
        recipe = client.recipe if isinstance(client, ModelClient) else None
        model = recipe.bed if recipe else None
        recorder.save_errors = model is not None or recorded is not None
        if recipe and recipe.variant and not scenario.protocol_variant:
            scenario = replace(scenario, protocol_variant=recipe.variant)
        if recipe:
            scenario = replace(scenario, cache_feedback=True)
        setup = _setup(scenario, layout)
        if scenario.restored_state is not None:
            setup["restored_state"] = scenario.restored_state
        recorder.advertisement_hex = scenario.advertisement_hex
        try:
            controller = await _build(scenario, client, zone=clock.zone)
        except Exception as err:  # noqa: BLE001 - three deliberately incomplete selections
            if isinstance(client, ModelClient):
                client.check_model()
            from custom_components.adjustable_bed.const import (
                VARIANT_AUTO,
                get_motor_pulse_defaults,
            )

            return {
                "bed_type": scenario.bed_type, "setup": setup,
                **({"entropy": draws} if draws else {}),
                "pulse": list(scenario.pulse or get_motor_pulse_defaults(
                    scenario.bed_type, scenario.protocol_variant or VARIANT_AUTO
                )),
                "build_error": f"{type(err).__name__}: {err}",
                "device": recorder.device, "published": recorder.published, "commands": {},
            }
        starts = {"connect": recorder.now_ms}
        hooks: list[str | dict[str, int]] | None = None
        scanner = None
        if recorded is not None:
            hooks = recorded["connect"]["call"]["start"]
            scanner = recorded["connect"]["call"].get("scanner")
        elif recipe is not None:
            hooks = ["async_discover_capabilities", "start_notify"] + [
                name for name in STARTUP_HOOKS.get(scenario.bed_type, ()) if hasattr(controller, name)
            ]
            if recipe.connect is not None:
                hooks = list(recipe.connect)
            hooks.extend(recipe.startup)
            if recipe.scanner is not None:
                scanner = dict(recipe.scanner)
                recorder.advertisement_hex = scanner.pop("advertisement_hex")
        observed = (recorded["connect"]["call"].get("observe_after_notify", []) if recorded is not None
                    else list(recipe.observe_after_notify) if recipe else [])

        def sample(fields: list[str]) -> None:
            diagnostics = controller.protocol_diagnostics
            for key in fields:
                recorder.publish("diagnostic", key, diagnostics[key])

        if observed:
            client.after_notify = functools.partial(sample, observed)
        commands: dict[str, dict[str, Any]] = {
            "connect": await _connect(controller, recorder, clock, hooks, scanner)
        }
        refusal = (recorded["connect"]["call"].get("refusal") if recorded is not None
                   else getattr(model, "refusal", None))
        if recorder.advertisement_hex is not None:
            setup["advertisement_hex"] = recorder.advertisement_hex
        startup_state = None
        if scenario.bed_type == "electrobed":
            from custom_components.adjustable_bed.state_keys import LIGHT_LEVEL, SYNCHRO_MODE

            state = controller._coordinator.controller_state
            startup_state = {"light_level": state.get(LIGHT_LEVEL), "synchro_mode": state.get(SYNCHRO_MODE)}
        calls: dict[str, wire_calls.Description] = {}
        if recorded is None:
            plan = [] if refusal and refusal.get("connect_only") else plan_commands(
                controller, stop_during_timed_move=scenario.stop_during_timed_move,
                local_time=clock.local_start if model is not None else None,
            )
            indexed = _index_plan(plan)
            if recipe is not None:
                calls = {
                    key: wire_calls.describe(c.name, c.call, clock.local_start) for key, c in indexed.items()
                }
                if recipe.blocked_hold and (
                    controller.execution.hold is not None or controller.held_control_options
                    or controller.supports_held_control
                ):
                    raise ValueError("cannot omit a supported hold")
                leases = {} if refusal or recipe.blocked_hold else wire_calls.leases(controller, recipe.finite)
                if recipe.renew:
                    duration, renewal = recipe.renew
                    for call in leases.values():
                        call.update(duration_ms=duration, renew_after_ms=renewal)
                for name, call in [*leases.items(), *recipe.extra.items()]:
                    if name in indexed:
                        raise ValueError(f"duplicate recipe call {name}")
                    calls[name] = call
                    operation = _operation(controller, recorder, clock, call)
                    indexed[name] = Command(name, operation, True, name in leases)
                for name, diagnostics in recipe.observe_after.items():
                    calls[name] = {**calls[name], "observe_after": list(diagnostics)}
        else:
            calls = {name: row["call"] for name, row in recorded.items()
                     if name not in {"connect", "background"}}
            indexed = {
                key: Command(recorded[key].get("name", key), _operation(controller, recorder, clock, call))
                for key, call in calls.items() if "reconnect" not in call
            }
        reconnects = {call["after"]: name for name, call in calls.items() if "reconnect" in call}
        shus_feedback = None
        if saved is None and scenario.bed_type == "shus":
            shus_feedback = ShusFeedback()
        if scenario.bed_type == "suta" and controller.light_state_is_assumed:
            # Capture the new light bursts after the existing commands so the
            # virtual clock reaches their movement deadlines at the same times.
            indexed = dict(sorted(indexed.items(), key=lambda item: item[0] in {"lights_on", "lights_off"}))
        press_mode = getattr(getattr(controller, "_selection", None), "hold", None)
        for row_id, command in indexed.items():
            if scenario.bed_type == "langjue" and scenario.protocol_variant == REST_ASSIST_VARIANT:
                # These are independent actions, separated by the quick-control cooldown.
                await asyncio.sleep(QUICK_TAP_COOLDOWN_MS / 1000)
            if scenario.id == "casper_base:caspermax":
                # The frames below are independent actions, after any recall settled.
                controller._end_preset_hold()
            if scenario.protocol_variant == "innova2":
                # Innova's Release and Hold buttons also switch the press mode.
                # Every action below starts from the connection's press mode.
                controller._selection = replace(controller._selection, hold=press_mode)
            if scenario.bed_type == "sven":
                # Independent cases start after an explicit user reconciliation.
                # Off/pattern cases represent prior locally commanded active zones.
                controller.confirm_massage_off(True)
                if command.name in {"massage_off", "massage_mode_step"} or command.name.startswith("massage_timer_"):
                    controller._levels = [1, 1]
            previous_inputs = len(recorder.device)
            trigger = f"before:{row_id}"
            if isinstance(client, FakeClient):
                _before(client, scenario, command, trigger, shus_feedback)
            else:
                client.respond(trigger, "before", "-")
            if row_id == "fault:link_loss" and recipe and recipe.loss_after_ms:
                asyncio.get_running_loop().call_later(
                    recipe.loss_after_ms / 1000, client.lose_link, trigger,
                )
            starts[row_id] = recorder.now_ms
            result = await _run_command(controller, recorder, clock, command)
            if fields := calls.get(row_id, {}).get("observe_after"):
                sample(fields)
            if client.lost:
                result["elapsed_ms"] = recorder.now_ms - starts[row_id]
            if result["status"] == "unsupported" and len(recorder.device) != previous_inputs:
                result["inputs"] = True
            if shus_feedback is not None:
                shus_feedback.accept(recorder.events)
            # Capture compresses matching cover and move output. On replay the
            # file supplies the reference. Execute both actions independently.
            twin = None
            if recorded is not None:
                if recorded[row_id]["status"] == "same":
                    twin = recorded[row_id]["as"]
            elif command.name.startswith("cover:"):
                twin = command.name.removeprefix("cover:").replace("_open", "_up").replace("_close", "_down")
            if twin is not None and same_json(commands.get(twin), result):
                if result["status"] == "unsupported":
                    result["declared"] = command.declared
                else:
                    result = {"status": "same", "as": twin, "ok": result["status"]}
            if row_id != command.name:
                result["name"] = command.name
            commands[row_id] = result
            # A cancelled, uncorrelated request may require the controller to
            # close its link. Keep the next command independent and observable.
            if model is not None and not client.is_connected and row_id != next(reversed(indexed)):
                key = f"reconnect:{row_id}"
                calls[key] = {"reconnect": hooks, "after": row_id}
                if client.lost:
                    calls[key]["first_handle"] = 257
                if client.entry_u64:
                    calls[key]["entry_u64"] = dict(client.entry_u64)
                reconnects[row_id] = key
            if row_id in reconnects:
                key = reconnects[row_id]
                if client.is_connected:
                    raise ValueError(f"{key} requires a disconnected client")
                reconnect = calls[key]
                if not client.lost:
                    controller.on_disconnect()
                client.lost = False
                client.is_connected = True
                starts[key] = recorder.now_ms
                if "first_handle" in reconnect:
                    client.services = FakeServices({**layout, "first_handle": reconnect["first_handle"]})
                    client.rebound = True
                persisted = reconnect.get("entry_u64", {})
                if client.entry_u64 != persisted:
                    raise ValueError("wrong persisted identifier")
                entry = {**scenario.entry_data, **{k: int(v, 16) for k, v in persisted.items()}}
                controller = await _build(replace(scenario, entry_data=entry), client, zone=clock.zone)
                commands[key] = await _connect(controller, recorder, clock, reconnect["reconnect"], scanner)
                if "first_handle" in reconnect:
                    commands[key]["handles"] = [[k, c.uuid] for k, c in client.services.characteristics.items()]
        # Let delayed work from the final command run before cleanup cancels it.
        clock.begin_phase()
        await asyncio.sleep(DRAIN_WINDOW_S)
        if recorder.background:
            # Events from tasks of an earlier phase, at absolute virtual time.
            commands["background"] = {
                "status": "background",
                "operation_ids": recorder.background_ids,
                "writes": _collapse(recorder.background),
            }

        if scenario.bed_type == "rize_aviada" or scenario.bed_type in IFLEX_RECEIVER_KEYS:
            clock.begin_phase()
            recorder.events.clear()
            starts["disconnect"] = recorder.now_ms
            commands["disconnect"] = await _timed(
                controller.async_prepare_disconnect(controller.client), recorder, clock
            )

    if isinstance(client, ModelClient):
        client.check_model()
    for name, at in starts.items():
        commands[name]["at_ms"] = at
    gaps = [
        key for key, c in indexed.items() if c.is_gap(commands[key].get("ok", commands[key]["status"]))
    ]
    info: dict[str, Any] = {
        "bed_type": scenario.bed_type,
        "setup": setup,
        "device": recorder.device,
        "published": recorder.published,
        **({"entropy": draws} if draws else {}),
        "controller": type(controller).__name__,
        "module": type(controller).__module__.removeprefix("custom_components.adjustable_bed.beds."),
        "pulse": [
            controller._coordinator.motor_pulse_count,
            controller._coordinator.motor_pulse_delay_ms,
        ],  # noqa: SLF001
    }
    if scenario.bed_type == "sleep_number_mcr":
        info["position_pairs"] = [["right_back", "right_legs"], ["left_back", "left_legs"]]
        _order_position_pairs(recorder.published, info["position_pairs"])
    if hooks is not None:
        calls["connect"] = {"start": hooks}
        if scanner is not None:
            calls["connect"]["scanner"] = scanner
        if observed:
            calls["connect"]["observe_after_notify"] = observed
        calls["background"] = {"background": True}
        if refusal:
            calls["connect"]["refusal"] = refusal
            info["no_lease"] = "Connection refused before any control was available"
        elif calls.get("lease:expire", {}).get("mode") == "finite_probe" and controller.execution.hold:
            info["no_lease"] = "This layout only has one-shot buttons"
        elif controller.execution.hold is None:
            info["no_lease"] = "Controller declares no renewable hold"
        declared = {key for key, c in indexed.items() if c.declared}
        rows = ((name, result) for name, result in commands.items() if visible(result))
        for step, (name, result) in enumerate(rows):
            result["step"] = step
            result["call"] = calls[name]
            if model is not None and ("error" in result or result["status"] == "timeout"):
                reason = model.intended(
                    name, result.get("error", result["status"]), result.get("detail", ""), declared=name in declared
                )
                if name == "fault:link_loss":
                    if (result.get("elapsed_ms") != getattr(model, "loss_deadline_ms", None)
                            or len(result.get("writes", [])) != 1):
                        reason = None
                if reason:
                    result["intended"] = reason
            if recorded is not None and name in recorded and "intended" in recorded[name]:
                result["intended"] = recorded[name]["intended"]
        gaps = [name for name in gaps if not commands[name].get("intended")]
    if commands["connect"]["status"] in {"error", "timeout"}:
        info["connect_error"] = commands["connect"].get("error", "timeout")
    if startup_state is not None:
        info["startup_state"] = startup_state
    if gaps:
        info["gaps"] = gaps
    return {**info, "commands": commands}


async def capture_all(only: list[str] | None = None, *, family: str | None = None) -> dict[str, Any]:
    """Capture every scenario with wall-clock time frozen (clock-sync frames carry it)."""
    from freezegun import freeze_time

    # HA compiles datetime decoders on import, before the clock is frozen.
    import custom_components.adjustable_bed.controller_factory  # noqa: F401

    inputs = load_inputs(family)
    layouts = inputs.layouts
    scenarios = [s for s in inputs.scenarios.values() if not only or s.id in only]
    if unknown := set(only or ()) - {s.id for s in scenarios}:
        raise SystemExit(f"unknown wire scenario(s): {sorted(unknown)}")
    result: dict[str, Any] = {}
    with freeze_time(FROZEN_NOW, real_asyncio=True) as frozen:
        for scenario in scenarios:
            started = _REAL_CLOCK[0]()
            if os.environ.get("WIRE_SNAPSHOT_VERBOSE"):
                print(
                    f"seed={os.environ.get('PYTHONHASHSEED', 'unset')} starting {scenario.id}",
                    file=sys.stderr, flush=True,
                )
            try:
                layout = layouts[scenario.layout_id or scenario.id]
                if scenario.properties is not None:
                    if scenario.bed_type in ("konfurt", "softide"):
                        from custom_components.adjustable_bed.profiles import konfurt, softide

                        write_uuid = konfurt.WRITE if scenario.bed_type == "konfurt" else softide.WRITE

                        # These layouts have explicit per-characteristic roles, which
                        # take precedence over a default. Keep the notify role.
                        properties = {**layout.get("properties", {}), write_uuid: [
                            prop for prop in scenario.properties
                            if prop in ("write", "write-without-response")
                        ]}
                    else:
                        properties = {**layout.get("properties", {}), "*": list(scenario.properties)}
                    layout = {**layout, "properties": properties}
                result[scenario.id] = await capture_scenario(scenario, layout, frozen)
            except Exception as err:
                raise RuntimeError(f"capture failed for {scenario.id}") from err
            if os.environ.get("WIRE_SNAPSHOT_VERBOSE"):
                elapsed = _REAL_CLOCK[0]() - started
                print(
                    f"seed={os.environ.get('PYTHONHASHSEED', 'unset')} {scenario.id} {elapsed:.1f}s",
                    file=sys.stderr, flush=True,
                )
    return {
        "schema": SCHEMA_VERSION,
        "capture": {**capture_settings(), "entry_defaults": _base_entry_data()},
        "scenarios": result,
    }


# Commands whose output may follow set iteration order, as (bed type, command),
# which a second hash seed is allowed to change. Empty: every controller now
# writes in a fixed order, so any difference between seeds fails the check.
SEED_DEPENDENT: frozenset[tuple[str, str]] = frozenset()


def seed_differences(first: str, second: str) -> list[str]:
    """``scenario/command`` entries that differ between two rendered captures."""
    a, b = json.loads(first)["scenarios"], json.loads(second)["scenarios"]
    return [
        f"{sid}/{name}"
        for sid in sorted(set(a) | set(b))
        for name in sorted(
            set(a.get(sid, {}).get("commands", {})) | set(b.get(sid, {}).get("commands", {}))
        )
        if not same_json(
            a.get(sid, {}).get("commands", {}).get(name), b.get(sid, {}).get("commands", {}).get(name),
        )
        and (a.get(sid, b.get(sid, {})).get("info", {}).get("bed_type"), name) not in SEED_DEPENDENT
    ] + [f"{sid}/info" for sid in a if not same_json(a[sid].get("info"), b.get(sid, {}).get("info"))]


def _compare_replay(
    expected: dict[str, Any], actual: dict[str, Any], chars: dict[str, str],
) -> str | None:
    """Compare exact input consumption, outputs and outcome. Return the first divergence."""
    commands = {
        k: v for k, v in actual["commands"].items() if visible(v)
    }
    if actual.get("build_error") != expected["info"].get("build_error"):
        return f"build: {actual.get('build_error')}"
    for attribute in ("controller", "module", "pulse", "startup_state", "connect_error", "no_lease", "entropy", "position_pairs"):
        if not same_json(actual.get(attribute), expected["info"].get(attribute)):
            return f"{attribute}: {actual.get(attribute)!r} != {expected['info'].get(attribute)!r}"
    order = list(expected["commands"])
    if "call" in expected["commands"].get("connect", {}):
        order.sort(key=lambda key: expected["commands"][key]["step"])
    if order != list(commands):
        diff = set(expected["commands"]) ^ set(commands)
        return f"command order or selection: {sorted(diff)[:3]}"
    for name, stored in expected["commands"].items():
        result = commands[name]
        if "writes" in stored:
            stored = {**stored, "writes": [[w[0], chars[w[1]], *w[2:]] for w in stored["writes"]]}
        if not same_json(result, stored):
            for attribute in sorted(result.keys() | stored.keys()):
                if not same_json(result.get(attribute), stored.get(attribute)):
                    got, want = result.get(attribute), stored.get(attribute)
                    if attribute == "writes" and got and want:
                        for index, (write, before) in enumerate(zip(got, want, strict=False)):
                            if not same_json(write, before):
                                return f"command {name} write {index}: {str(write)[:180]} != {str(before)[:180]}"
                        return f"command {name} write count: {len(got)} != {len(want)}"
                    return f"command {name} {attribute}: {str(got)[:160]} != {str(want)[:160]}"
            return f"command {name}: fields differ"
    if not same_json(actual.get("second"), expected["info"].get("second")):
        return "second clock capture differs"
    for stream in ("device", "published"):
        rows, wanted = actual[stream], expected["info"][stream]
        for index, (got, want) in enumerate(zip(rows, wanted, strict=False)):
            if not same_json(got, want):
                return f"{stream} at {index}: {str(got)[:160]} != {str(want)[:160]}"
        if len(rows) != len(wanted):
            return f"{stream} length: {len(rows)} != {len(wanted)}"
    return None


async def replay(
    snapshot: dict[str, Any], only: list[str] | None = None, *, require_full: bool = False,
) -> dict[str, str]:
    """Rebuild solely from saved setup. No scenario catalog, GATT file or simulated bed."""
    from freezegun import freeze_time

    # HA compiles datetime decoders on import. Do that before freezegun replaces datetime.
    import custom_components.adjustable_bed.controller_factory  # noqa: F401

    settings = dict(snapshot["capture"])
    defaults = settings.pop("entry_defaults")
    if snapshot["schema"] != SCHEMA_VERSION or not same_json(settings, capture_settings()):
        raise ValueError("unsupported snapshot schema or capture constants")
    failures: dict[str, str] = {}
    selected = only or list(snapshot["scenarios"])
    with freeze_time(settings["instants"][0]["utc"], real_asyncio=True) as frozen:
        for sid in selected:
            entry = snapshot["scenarios"][sid]
            info = entry["info"]
            try:
                if require_full:
                    wire_store.require_full(entry)
                if "second" in info or "call" in entry["commands"].get("connect", {}):
                    for instant in (0, 1):
                        wire_contract.timeline(entry, snapshot["chars"], instant)
                scenario, layout = _restore(sid, info)
                actual = await capture_scenario(
                    replace(scenario, entry_defaults=defaults), layout, frozen, saved=entry
                )
                if reason := _compare_replay(entry, actual, snapshot["chars"]):
                    failures[sid] = reason
            except Exception as err:  # noqa: BLE001 - report all failures, including bad inputs
                failures[sid] = f"{type(err).__name__}: {err}"
            if os.environ.get("WIRE_SNAPSHOT_VERBOSE"):
                print(f"replay {sid}: {failures.get(sid, 'ok')}", file=sys.stderr, flush=True)
    return failures


def _replay_file(path: Path, only: list[str] | None, *, require_full: bool) -> int:
    snapshot = wire_store.load(path)
    failures = asyncio.run(replay(snapshot, only, require_full=require_full))
    total = len(only or snapshot["scenarios"])
    print(f"Replayed {total - len(failures)}/{total} scenarios identically")
    for sid, reason in failures.items():
        print(f"  {sid}: {reason}")
    return int(bool(failures))


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if the snapshot is stale")
    parser.add_argument(
        "--replay", type=Path, nargs="?", const=SNAPSHOT_DIR, help="replay a recorded file alone"
    )
    parser.add_argument("--require-full", action="store_true", help="require file-only replay and Full evidence")
    parser.add_argument("--list", action="store_true", help="list scenario ids")
    selected = parser.add_mutually_exclusive_group()
    selected.add_argument("--only", nargs="+", help="limit to these scenario ids (no write)")
    selected.add_argument("--family", help="limit to a tracker family (no write by default)")
    parser.add_argument("--shards", type=Path, help="read the family from this split snapshot")
    parser.add_argument("--update-family", action="store_true", help="replace only this family's file")
    parser.add_argument("--probe", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.require_full and not (args.check or args.replay):
        parser.error("--require-full requires --check or --replay")
    if args.shards and not args.family:
        parser.error("--shards requires --family")
    if args.update_family and not args.family:
        parser.error("--update-family requires --family")
    if (sum(map(bool, (args.check, args.replay, args.list, args.update_family))) > 1
            or args.probe and (args.check or args.update_family)):
        parser.error("choose one of --check, --replay, --list or --update-family")
    if args.replay and args.family:
        parser.error("replay an individual shard directly with --replay PATH")
    # The snapshot is taken with set iteration order fixed (see SEED_DEPENDENT), in a
    # fresh process, so it is also free of whatever state a test session left behind.
    if not args.probe and os.environ.get("PYTHONHASHSEED") != "0":
        os.execve(
            sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"}
        )
    logging.disable(logging.CRITICAL)

    if args.replay:
        return _replay_file(args.replay, args.only, require_full=args.require_full)
    if args.list:
        if args.family:
            try:
                ids = load_inputs(args.family).families[args.family]
            except FileNotFoundError:
                parser.error(f"unknown family: {args.family}")
            print("\n".join(ids))
        else:
            for scenario in build_scenarios():
                if not args.only or scenario.id in args.only:
                    print(scenario.id)
        return 0
    root = args.shards or SNAPSHOT_DIR
    path = root
    catalog = wire_store.read_index(root)
    selection = ["--only", *args.only] if args.only else []
    subset = args.only
    if args.family:
        path = wire_store.family_path(root, args.family)
        selection = ["--shards", str(root), "--family", args.family]
        if args.family not in catalog["families"]:
            parser.error(f"unknown family: {args.family}")
        subset = load_inputs(args.family).families[args.family]
    verbose = bool(os.environ.get("WIRE_SNAPSHOT_VERBOSE"))
    if verbose:
        faulthandler.dump_traceback_later(120, repeat=True)
    try:
        probe = playback = None
        if args.check:
            playback = subprocess.Popen([
                sys.executable, __file__, "--replay", str(path),
                *(["--require-full"] if args.require_full else []),
                *(["--only", *subset] if subset else []),
            ])
            # A second hash seed, captured in parallel: new set-order dependence fails.
            probe = subprocess.Popen(
                [sys.executable, __file__, "--probe", *selection],
                env={**os.environ, "PYTHONHASHSEED": "1"},
                stdout=subprocess.PIPE,
                text=True,
            )
        text = render(
            asyncio.run(capture_all(subset, family=args.family)), previous=catalog["chars"], isolated=True,
        )
        if args.update_family:
            part = json.loads(text)
            wire_store.validate(part, catalog, args.family)
            wire_store.preserve_rows(wire_store.load(path), part)
            wire_store.write_file(path, text)
            print(f"wrote {path}")
            return 0
        if args.probe or subset and not args.check:
            print(text, end="")
            return 0
        if args.check:
            assert probe is not None and playback is not None
            probed, _ = probe.communicate()
            playback.wait()
            if args.family:
                committed = path.read_text(encoding="utf-8")
                wire_store.validate(json.loads(committed), catalog, args.family)
            elif subset:
                stored = wire_store.load(root)
                committed = render(wire_store.expand(stored, subset), previous=stored["chars"])
            else:
                committed = wire_store.join(root)
            if committed != text:
                diff = difflib.unified_diff(
                    committed.splitlines(), text.splitlines(), "committed", "fresh", n=0, lineterm=""
                )
                print(f"{path} is stale:")
                print("\n".join(line[:240] for _, line in zip(range(20), diff, strict=False)))
                return 1
            if probe.returncode:
                print("the second-seed capture failed")
                return 1
            if text != probed and (differing := seed_differences(text, probed)):
                print("output depends on the hash seed (set iteration order):")
                print("\n".join(differing[:20]))
                return 1
            return int(bool(playback.returncode))
        wire_store.split(json.loads(text), root, update=True)
        print(f"updated {root.relative_to(REPO_ROOT)}")
        return 0
    finally:
        for process in (probe, playback):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait()
        if verbose:
            faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    raise SystemExit(main())
