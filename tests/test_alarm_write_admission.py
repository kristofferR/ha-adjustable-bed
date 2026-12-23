"""A stopped ``set_alarm`` call writes no further alarm, on every bed that has one.

``services._write_checked_alarms`` checks the whole selection right before each
bed's first alarm frame. The shared write path runs that check, so every bed
gets it. The table here takes its beds from the committed wire snapshot: a new
bed type with an alarm is covered once it has a wire scenario.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import (
    ALARM_WRITE_ADMISSION,
    AlarmCapability,
    AlarmRequest,
)
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    admit_frame,
    check_first_frame,
    command_frames_counted,
    command_frames_not_counted,
    recheck_next_frame,
)
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.import_executor import async_import_modules
from custom_components.adjustable_bed.profiles import taly
from custom_components.adjustable_bed.services import async_register_services
from scripts import wire_calls, wire_inputs, wire_store
from tests import test_motionflex as motionflex
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_taly import transport
from tests.test_tempur_relax import runtime as tempur_runtime

# ``set_alarm`` hands these families the whole call: they check every selected
# bed in their own write plans.
OWN_ACTION = {"betterliving2", "symphony", "ultramatic_smart_bed"}
# These can only turn an alarm off, so the wire scenarios list no alarm for them.
TURN_OFF_ONLY = {"linx"}
# Beds whose alarm starts with a frame that does not carry its time. That frame
# is part of the alarm: a stop after it would leave the alarm half changed.
ALARM_STARTS_EARLIER = {
    # Editing deletes the stored alarm first.
    "comfort_enhancement3",
    # The alarm's own setting that lets the bed move by itself.
    "linak",
}


class Stopped(Exception):
    """The check's own error, as the service raises it."""


@dataclass
class Run:
    request: AlarmRequest | None = None
    writes: list[tuple[int, str]] = field(default_factory=list)
    counted: list[bool] = field(default_factory=list)
    """Whether each write counts as the command's own frame."""
    error: BaseException | None = None
    skipped: int = 0
    live_check: bool = False


def _recorded(value: Any, now: datetime) -> Iterator[AlarmRequest]:
    """The alarms in a scenario's recorded calls, which its fake bed accepts."""
    if isinstance(value, dict) and value.keys() == {"alarm"}:
        yield wire_calls._decode(value, now)
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _recorded(item, now)


def _requests(capability: AlarmCapability, now: datetime) -> Iterator[AlarmRequest]:
    """Requests to try, until the bed accepts one."""
    options: dict[str, Any] = {}
    if capability.massage_durations:
        options["massage_duration"] = capability.massage_durations[0]
    if capability.durations:
        options["duration"] = capability.durations[0]
    if capability.sounds:
        options["sound"] = capability.sounds[0]
    if capability.massage_zones and capability.default_massage_zone:
        options["massage_zone"] = capability.massage_zones[0]
    extras = [
        {},
        options,
        *([{**options, "massage": True}] if capability.massage else []),
        *({**options, "sound": sound} for sound in capability.sounds),
        *({**options, "mattress_side": side} for side in capability.mattress_sides),
    ]
    alarm = AlarmRequest(
        enabled=True, hour=7, minute=30, reference_time=now, slot=capability.first_slot,
        confirm_custom_position=True, confirm_slot_overwrite=capability.allows_slot_overwrite,
    )
    for wake_action in capability.wake_actions or ("none",):
        for weekdays in ((0, 1), ()) if capability.weekdays else ((),):
            for extra in extras:
                yield replace(alarm, wake_action=wake_action, weekdays=weekdays, **extra)
    yield replace(alarm, enabled=False)


async def _set_alarm(
    sid: str,
    request: AlarmRequest | None = None,
    *,
    calls: Sequence[Any] = (),
    before: Sequence[dict[str, Any]] = (),
    refuse: Callable[[Run], bool] | None = None,
    busy: bool = False,
    cold: bool = False,
) -> Run | None:
    """Set the bed up as setup does and send one alarm; ``None`` when it has none.

    ``calls`` holds the alarms to try first, and ``before`` runs first where the
    bed has to report something before it takes an alarm. ``refuse`` is asked before the first alarm frame. ``busy`` makes the bed
    wait for its write slot, and refuses only what is sent after that wait.
    ``cold`` leaves out the live check, as after a reconnect, so the bed has to
    read its alarms while it writes.
    """
    tool = _tool()
    scenario, layout = wire_inputs.case(sid)
    baseline = asyncio.all_tasks()
    try:
        with freeze_time(tool.FROZEN_NOW, real_asyncio=True) as frozen:
            clock = tool.FakeClock(frozen)
            recorder = tool.Recorder(clock)
            with tool.deterministic_process_state(
                scenario.bcrypt_salt, memory_store=scenario.environment.get("memory_store", False)
            ), tool.virtual_time(clock):
                scenario, client = tool.capture_client(scenario, recorder, layout)
                controller = await tool._build(scenario, client)
                await tool._connect(controller, recorder, clock)
                for call in before:
                    await tool._run_command(
                        controller, recorder, clock,
                        tool._operation(controller, recorder, clock, call),
                    )
                clock.begin_phase()
                cancel = controller._coordinator.cancel_command
                cancel.clear()
                capability = controller.alarm_capability
                if capability is None:
                    return None
                context = CommandContext(
                    scheduler_token=controller._coordinator.command_scheduler.token,
                    cancel_event=cancel, admitted_stop_epoch=0, intent_id="alarm",
                    kind=CommandKind.COMMAND, group_id=None, resources=frozenset({"*"}),
                )
                run = Run(live_check=capability.live_check)
                stopped = False
                frames_before: list[int] = []
                write_gatt_char = client.write_gatt_char

                async def write(char: Any, data: Any, response: bool | None = None) -> None:
                    run.writes.append((round(clock.elapsed * 1000), bytes(data).hex()))
                    frames_before.append(context.frames_written)
                    await write_gatt_char(char, data, response)

                client.write_gatt_char = write

                def check() -> None:
                    if stopped or (refuse is not None and refuse(run)):
                        raise Stopped

                async def configure(alarm: AlarmRequest) -> None:
                    if refuse is None and not busy:
                        await controller.configure_alarm(alarm)
                        return
                    with check_first_frame(check) as admit, ALARM_WRITE_ADMISSION.set(admit):
                        await controller.configure_alarm(alarm)

                token = _CURRENT_COMMAND_CONTEXT.set(context)
                try:
                    recorded = sorted(
                        _recorded(calls, clock.local_start), key=lambda alarm: not alarm.enabled
                    )
                    for alarm in (
                        # The first try may only read what the bed supports.
                        [request, request]
                        if request is not None
                        else (*recorded, *_requests(capability, clock.local_start))
                    ):
                        run.request, run.error = alarm, None
                        run.writes.clear()
                        try:
                            if isinstance(client, tool.ModelClient):
                                client.respond("before:alarm", "before", "-")
                            if request is None and alarm not in recorded:
                                controller.validate_alarm(alarm)
                            await controller.prepare_alarm_capability(alarm)
                            if capability.live_check and not cold:
                                await controller.check_alarm(alarm)
                            alarm = replace(
                                alarm, record_identity=controller.alarm_record_identity(alarm)
                            )
                            run.writes.clear()
                            frames_before.clear()
                            clock.begin_phase()
                            context.frames_skipped = 0
                            if busy:
                                async with controller._ble_lock:
                                    task = asyncio.ensure_future(configure(alarm))
                                    await asyncio.sleep(1)
                                    stopped = True
                                await task
                            else:
                                await configure(alarm)
                        except Exception as err:  # noqa: BLE001 - a bed may refuse this request
                            run.error = err
                        if isinstance(run.error, Stopped) or (
                            run.writes and (request is not None or run.error is None)
                        ):
                            break
                    await asyncio.sleep(5)
                finally:
                    _CURRENT_COMMAND_CONTEXT.reset(token)
                run.skipped = context.frames_skipped
                frames_before.append(context.frames_written)
                run.counted = [
                    after > before for before, after in zip(frames_before, frames_before[1:], strict=False)
                ]
                return run
    finally:
        await tool._cancel_strays(baseline)


def _scenarios(family: str) -> dict[str, dict[str, Any]]:
    """One scenario per bed type, protocol variant and controller with an alarm."""
    chosen: dict[tuple[Any, ...], tuple[str, dict[str, Any]]] = {}
    for sid, row in wire_store.load(family=family)["scenarios"].items():
        info = row["info"]
        has_alarm = "alarm" in info.get("time_controls", ()) or info["bed_type"] in TURN_OFF_ONLY
        if has_alarm and info["bed_type"] not in OWN_ACTION:
            variant = info["setup"].get("protocol_variant")
            chosen.setdefault((info["bed_type"], variant, info["module"], info["controller"]), (sid, row))
    return dict(chosen.values())


async def check_scenario(sid: str, row: dict[str, Any]) -> str | None:
    """Return what is wrong with this bed's alarm write, if anything."""
    calls = [command["call"] for command in row["commands"].values() if "call" in command]
    before: list[dict[str, Any]] = []
    plain = await _set_alarm(sid, calls=calls)
    if plain is not None and plain.error is not None:
        # This bed first has to report what an earlier recorded call asks for.
        now = datetime(2026, 1, 1)
        for call in sorted(row["commands"].values(), key=lambda command: command["step"])[1:]:
            call = call["call"]
            if next(_recorded(call, now), None) is not None:
                break
            before.append(call)
        plain = await _set_alarm(sid, calls=calls, before=before)
    if plain is None:
        return None  # Its own alarm action, not ``set_alarm``.
    if plain.error is not None or not plain.writes:
        return f"no working alarm request: {plain.error!r}"
    assert plain.request is not None

    # An alarm frame is one that carries the time, or the frame that turns it off.
    later = await _set_alarm(sid, replace(plain.request, hour=9, minute=41), before=before)
    assert later is not None
    frames = [data for _, data in plain.writes]
    timed = [
        index for index, frame in enumerate(frames)
        if plain.counted[index] and frame not in [data for _, data in later.writes]
    ]
    own = [index for index, counted in enumerate(plain.counted) if counted]
    alarm = own if row["info"]["bed_type"] in ALARM_STARTS_EARLIER else timed or own
    if not alarm:
        return f"no alarm frame counts as the command's own: {plain.writes}"
    setting = {frames[index] for index in alarm}

    passed = await _set_alarm(sid, plain.request, before=before, refuse=lambda _run: False)
    assert passed is not None
    if (passed.writes, passed.error) != (plain.writes, None):
        return f"a passing check changed the frames: {passed.error!r} {passed.writes}"

    runs = [
        ("while it waited for its write slot", await _set_alarm(
            sid, plain.request, before=before, busy=True
        )),
        ("before its alarm frame", await _set_alarm(
            sid, plain.request, before=before, refuse=lambda run: len(run.writes) >= alarm[0]
        )),
    ]
    if plain.live_check:
        cold = await _set_alarm(sid, plain.request, before=before, cold=True)
        assert cold is not None
        sent = [data for _, data in cold.writes]
        first = next((index for index, data in enumerate(sent) if data in setting), None)
        if cold.error is None and first is not None:
            runs.append(("after it read its alarms again", await _set_alarm(
                sid, plain.request, before=before, cold=True,
                refuse=lambda run: len(run.writes) >= first,
            )))
    for name, held in runs:
        assert held is not None
        if kept := setting.intersection(data for _, data in held.writes):
            return f"stopped {name}, it still sent {kept} in {held.writes}"
        if not isinstance(held.error, Stopped):
            return f"stopped {name}, it raised {held.error!r}"
        if not held.skipped:
            return f"stopped {name}, it did not mark the frame skipped"
    return None


@pytest.mark.parametrize("family", sorted(wire_inputs.load_inputs().families))
async def test_a_stopped_call_holds_back_every_beds_alarm(family: str) -> None:
    failures = {
        sid: failure
        for sid, row in _scenarios(family).items()
        if (failure := await check_scenario(sid, row))
    }
    assert not failures, "\n".join(f"{sid}: {failure}" for sid, failure in failures.items())


def _command(kind: CommandKind) -> CommandContext:
    return CommandContext(
        scheduler_token=object(), cancel_event=asyncio.Event(), admitted_stop_epoch=0,
        intent_id=kind, kind=kind, group_id=None, resources=frozenset({"*"}),
    )


@pytest.fixture
def command() -> Iterator[CommandContext]:
    """A running command, bound to this task as the scheduler binds it."""
    context = _command(CommandKind.COMMAND)
    with _CURRENT_COMMAND_CONTEXT.set(context):
        yield context


def _refuse() -> None:
    raise Stopped


async def test_only_the_commands_own_frame_is_held_back(command: CommandContext) -> None:
    with check_first_frame(_refuse):
        admit_frame(asyncio.Event())  # A STOP or a release sends with an event of its own.
        admit_frame(None)  # A query or a keep-alive.
        with command_frames_not_counted():
            admit_frame(command.cancel_event)  # Link preparation.
        # A STOP command started from the alarm's own task, for any bed.
        stop = _command(CommandKind.STOP)
        with _CURRENT_COMMAND_CONTEXT.set(stop):
            admit_frame(stop.cancel_event)
        assert command.frames_skipped == stop.frames_skipped == 0
        with command_frames_counted(), pytest.raises(Stopped):
            admit_frame(asyncio.Event())  # A setting that a movement STOP does not cut off.
        with pytest.raises(Stopped):
            admit_frame(command.cancel_event)
        assert command.frames_skipped == 2
    admit_frame(command.cancel_event)


async def test_the_rest_of_a_started_alarm_is_never_held_back(command: CommandContext) -> None:
    checks: list[None] = []

    def check() -> None:
        checks.append(None)
        if len(checks) > 1:
            raise Stopped

    async def later_frame() -> None:
        admit_frame(command.cancel_event)

    with check_first_frame(check):
        admit_frame(command.cancel_event)
        admit_frame(command.cancel_event)
        await asyncio.create_task(later_frame())
        assert len(checks) == 1
        recheck_next_frame()
        with pytest.raises(Stopped):
            admit_frame(command.cancel_event)


async def test_a_long_frame_is_checked_before_its_first_chunk(command: CommandContext) -> None:
    """Taly finishes a started frame with an event of its own, which a check does not see."""
    controller, coordinator, client = await transport(taly.BEDSTEAD, chunk_limit=18)
    coordinator.cancel_command = command.cancel_event
    refused = True

    def check() -> None:
        if refused:
            raise Stopped

    with virtual_clock(), check_first_frame(check):
        with pytest.raises(Stopped):
            await controller.send(controller.live(), bytes(19))
        client.write_gatt_char.assert_not_called()
        refused = False
        await controller.send(controller.live(), bytes(19))
    assert [len(call.args[1]) for call in client.write_gatt_char.await_args_list] == [18, 1]


async def test_a_held_back_countdown_keeps_the_alarm_shown(command: CommandContext) -> None:
    controller, coordinator = await motionflex.ready()
    coordinator.cancel_command = command.cancel_event
    request = motionflex.alarm()
    with patch(
        "custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now",
        return_value=request.reference_time,
    ):
        await controller.configure_alarm(request)
        motionflex.notify(coordinator, "6e07010177")
        shown = coordinator.controller_state[motionflex.ALARM]
        assert shown["enabled"]
        with check_first_frame(_refuse), pytest.raises(Stopped):
            await controller.configure_alarm(replace(request, minute=59))
    assert coordinator.controller_state[motionflex.ALARM] == shown


@pytest.mark.parametrize("wake_action", ["none", "memory_1"])
async def test_a_held_back_tempur_alarm_is_not_saved(
    hass: HomeAssistant, command: CommandContext, wake_action: str
) -> None:
    bed = tempur_runtime(hass)
    controller = bed.controller
    controller._capabilities = replace(controller._capabilities, timer_supported=True)
    request = AlarmRequest(
        enabled=True, hour=10, weekdays=tuple(range(7)), massage=True, wake_action=wake_action,
        confirm_custom_position=True, reference_time=datetime(2026, 11, 28, 9, 0),
    )
    before = dict(controller._settings)
    try:
        with (
            patch.object(type(bed), "cancel_command", command.cancel_event),
            check_first_frame(_refuse),
            pytest.raises(Stopped),
        ):
            await controller.configure_alarm(request)
        assert controller._settings == before
        # The saved state still loads after a restart.
        controller.restore_persisted_app_state(controller.persisted_app_state)
        assert controller._settings == before
        await controller.configure_alarm(request)
        assert controller._settings["alarm_enabled"] and controller._settings["alarm_hour"] == 10
    finally:
        await bed.async_shutdown()


async def _beds(hass: HomeAssistant, sid: str) -> tuple[list[Any], list[str]]:
    """Two configured and connected beds of one scenario, and their device ids."""
    scenario, layout = wire_inputs.case(sid)
    beds, devices = [], []
    for suffix in ("01", "02"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **scenario.entry_data,
                "bed_type": scenario.bed_type,
                "protocol_variant": scenario.protocol_variant or "auto",
                "address": f"AA:BB:CC:DD:EE:{suffix}",
            },
        )
        entry.add_to_hass(hass)
        bed = AdjustableBedCoordinator(hass, entry)
        client = MagicMock(is_connected=True, services=_tool().FakeServices(layout))
        client.write_gatt_char = AsyncMock()
        client.start_notify = client.stop_notify = client.disconnect = AsyncMock()
        bed._client = client
        bed._controller = await create_controller(
            bed, scenario.bed_type, scenario.protocol_variant, client
        )
        bed.cache_capability_controller()
        entry.mock_state(hass, ConfigEntryState.LOADED)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = bed
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, bed.address)}
        )
        devices.append(device.id)
        beds.append(bed)
    await async_register_services(hass)
    return beds, devices


def _sent(bed: Any) -> list[str]:
    return [call.args[1].hex() for call in bed._client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("stop_after", ["nothing", "clock"])
@pytest.mark.parametrize("sid", ["glideaway_motion", "customatic_zseries:z280"])
async def test_stopping_the_first_bed_keeps_the_second_beds_alarm(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, sid: str, stop_after: str
) -> None:
    """The second bed waits for its write slot, or has only its clock, when the first is stopped."""
    # Load this in real time: the virtual clock does not wait for an import.
    await async_import_modules(hass, "beds.serenity.services")
    beds, devices = await _beds(hass, sid)
    first, second = beds
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_: ([(bed, "both") for bed in beds], []),
    )
    for bed in beds:
        if sid.startswith("customatic"):
            bed.controller._alarm_available = True
    data = {
        "device_id": devices, "enabled": True, "time": "07:30",
        "wake_action": first.controller.alarm_capability.wake_actions[0],
    }
    stopped = False

    async def write(_char: Any, _frame: bytes, **_: Any) -> None:
        nonlocal stopped
        if stop_after == "clock" and not stopped:
            stopped = True
            await first.async_stop_command()

    try:
        with (
            virtual_clock(),
            patch.object(first, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(second, "async_ensure_connected", AsyncMock(return_value=True)),
        ):
            second._client.write_gatt_char.side_effect = write
            async with second.controller.ble_lock:
                call = asyncio.create_task(
                    hass.services.async_call(DOMAIN, "set_alarm", data, blocking=True)
                )
                await asyncio.sleep(5)
                alarm = _sent(first)
                assert len(alarm) >= 2
                assert not _sent(second)
                if stop_after == "nothing":
                    await first.async_stop_command()
            await call
        # Only the second bed's clock may have gone out.
        clock = [alarm[0][:4]]
        assert clock != [alarm[1][:4]]
        assert [frame[:4] for frame in _sent(second)] == ([] if stop_after == "nothing" else clock)
    finally:
        for bed in beds:
            await bed.async_shutdown()


@pytest.mark.parametrize("stop_during", ["import", "first alarm"])
async def test_a_stopped_z_series_call_leaves_the_beds_after_it_alone(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, stop_during: str
) -> None:
    from custom_components.adjustable_bed import services

    beds, devices = await _beds(hass, "customatic_zseries:z280")
    first, second = beds
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *_: ([(bed, "both") for bed in beds], [])
    )
    load = services.async_import_modules

    async def importing(*args: Any) -> None:
        await load(*args)
        await second.async_stop_command()

    async def write(_char: Any, frame: bytes, **_: Any) -> None:
        if frame.startswith(b"\x07\x05"):
            await second.async_stop_command()

    if stop_during == "import":
        monkeypatch.setattr(services, "async_import_modules", importing)
    else:
        first._client.write_gatt_char.side_effect = write
    for bed in beds:
        bed.controller._alarm_available = True
    try:
        with (
            virtual_clock(),
            patch.object(first, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(second, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(
                second, "async_execute_controller_command",
                wraps=second.async_execute_controller_command,
            ) as commands,
        ):
            await hass.services.async_call(
                DOMAIN, "set_alarm",
                {
                    "device_id": devices, "enabled": True, "time": "07:30",
                    "wake_action": first.controller.alarm_capability.wake_actions[0],
                },
                blocking=True,
            )
        commands.assert_not_called()
        alarms = [frame for frame in _sent(first) if frame.startswith("0705")]
        assert len(alarms) == (stop_during == "first alarm")
        assert not any(frame.startswith("0705") for frame in _sent(second))
    finally:
        for bed in beds:
            await bed.async_shutdown()
