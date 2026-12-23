"""The frames a user can make a configured bed send.

Builds a controller the way setup does, through a ``scripts/wire_snapshot.py``
scenario, connects it, then builds its entities with the real platform builders
and operates every one of them: each button pressed, each cover moved and
stopped, each light, switch, select, number and climate set to every value it
offers. What reaches the wire, together with the connection's own traffic, is
everything a user can make that bed send.

    uv run --no-sync python -m tests.entity_sends flexispot:eb703
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import importlib.util
import sys
from collections.abc import Awaitable, Callable, Generator, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from homeassistant.components.light.const import DATA_PROFILES
from homeassistant.helpers.entity import Entity

from scripts import wire_inputs
from tests.state_helpers import state_writer

REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = REPO_ROOT / "scripts" / "wire_snapshot.py"
# Numbers with more settable values than this are driven at their bounds and
# midpoint; no command table enumerates a finer range.
_MAX_NUMBER_VALUES = 256


def wire_snapshot() -> ModuleType:
    """The wire snapshot tool, loaded once as a module."""
    if (module := sys.modules.get("wire_snapshot")) is not None:
        return module
    spec = importlib.util.spec_from_file_location("wire_snapshot", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True, slots=True)
class Drive:
    """What a drive put on the wire, the operations that failed, and the controller."""

    sends: list[Send]
    failures: list[str]
    controller: Any
    # The entities operated, by domain.
    entities: tuple[tuple[str, Entity], ...] = ()


@dataclass(frozen=True, slots=True)
class Send:
    """One frame on the wire and the user-facing source that caused it."""

    source: str
    char: str
    payload: bytes


class _Runtime:
    """A connected standalone entry: what entities read and call on their coordinator."""

    def __init__(self, controller: Any, side: str | None = None) -> None:
        from custom_components.adjustable_bed.const import CONF_BED_TYPE, CONF_HAS_MASSAGE

        coordinator = controller._coordinator  # noqa: SLF001
        coordinator.controller = controller
        # The wire snapshot's stub drops state; entities read it as a coordinator keeps it.
        coordinator.handle_controller_state_updates = state_writer(coordinator.controller_state)
        coordinator.handle_controller_state_update = lambda key, value: (
            coordinator.handle_controller_state_updates(key(value))
        )
        self._wire = coordinator
        # Light services apply the user's default light profile; there is none here.
        coordinator.hass.data.setdefault(
            DATA_PROFILES, SimpleNamespace(apply_default=lambda *_: None, apply_profile=lambda *_: None)
        )
        self.capability_controller = controller
        self.controller = controller
        self.hass = coordinator.hass
        data = dict(coordinator.entry.data)
        self.bed_type = data.get(CONF_BED_TYPE) or coordinator.bed_type
        # Massage controls are a setup option every user can turn on.
        data[CONF_HAS_MASSAGE] = True
        self.has_massage = True
        self.disable_angle_sensing = False
        # One side of a single-address pair shares the controller, scoped to it.
        self.entity_side = side
        self.controller_side = side
        self.address = coordinator.address
        self.name = "Bed"
        self.position_data = coordinator.position_data
        self.controller_state = coordinator.controller_state
        self.is_connected = True
        self.is_connecting = False
        self.motor_count = coordinator.motor_count
        self.entry = SimpleNamespace(
            data=data, options={}, entry_id="entity-sends", title="Bed",
            async_on_unload=lambda _: None,
        )
        self.device_info: dict[str, object] = {}

    def entity_unique_id(self, key: str) -> str:
        return f"aa:{key}"

    async def async_execute_controller_command(self, command_fn: Any, *_: Any, **__: Any) -> None:
        with self.controller.side_scope(self.controller_side):
            await command_fn(self.controller)

    async def async_execute_controller_inspection(self, inspect_fn: Any, **_: Any) -> None:
        await self.async_execute_controller_command(inspect_fn)

    async def async_execute_controller_query(self, query_fn: Any, **_: Any) -> Any:
        with self.controller.side_scope(self.controller_side):
            return await query_fn(self.controller)

    async def async_stop_command(self, **_: Any) -> None:
        self._wire.cancel_counter += 1
        self._wire.cancel_command.set()
        await self.async_execute_controller_command(lambda ctrl: ctrl.stop_all())

    async def async_stop_motor(self, stop_fn: Any, *_: Any, **__: Any) -> None:
        self._wire.cancel_counter += 1
        self._wire.cancel_command.set()
        await self.async_execute_controller_command(stop_fn)

    async def async_ensure_connected(self, *_: Any, **__: Any) -> bool:
        return True

    def __getattr__(self, name: str) -> Any:
        if name.startswith("register_"):
            return lambda *_args, **_kwargs: lambda: None
        if name.startswith("async_"):

            async def noop(*_args: object, **_kwargs: object) -> None:
                return None

            return noop
        return getattr(self._wire, name)


def _platforms() -> dict[str, Callable[[Any, Any], Sequence[Entity]]]:
    from custom_components.adjustable_bed import (
        button,
        climate,
        cover,
        light,
        media_player,
        number,
        select,
        switch,
    )

    return {
        "button": button._button_entities_for,
        "climate": climate._climate_entities_for,
        "cover": cover._cover_entities_for,
        "light": light._light_entities_for,
        "media_player": media_player._media_player_entities_for,
        "number": number._number_entities_for,
        "select": select._select_entities_for,
        "switch": switch._switch_entities_for,
    }


def _number_values(entity: Any) -> list[float]:
    low = float(entity.native_min_value)
    high = float(entity.native_max_value)
    step = float(entity.native_step or 1)
    count = int(round((high - low) / step)) + 1 if step > 0 else 1
    if count > _MAX_NUMBER_VALUES:
        return [low, round((low + high) / 2 / step) * step, high]
    return [low + i * step for i in range(count)]


def operations(domain: str, entity: Any) -> Iterator[Operation]:
    """Every user operation an entity offers, by name."""
    key = getattr(getattr(entity, "entity_description", None), "key", None) or getattr(
        getattr(entity, "_spec", None), "key", type(entity).__name__
    )
    label = f"{domain}:{key}"
    if domain == "button":
        spec = getattr(entity, "_spec", None)
        if getattr(spec, "requires_confirmation", False) and hasattr(entity, "async_press_confirmed"):
            yield f"{label}:press", lambda: entity.async_press_confirmed(True)
        else:
            yield f"{label}:press", entity.async_press
    elif domain == "cover":
        yield f"{label}:open", entity.async_open_cover
        yield f"{label}:close", entity.async_close_cover
        yield f"{label}:stop", entity.async_stop_cover
    elif domain in ("light", "switch"):
        yield f"{label}:on", entity.async_turn_on
        yield f"{label}:off", entity.async_turn_off
        yield f"{label}:toggle", entity.async_toggle
        if domain == "light":
            for effect in getattr(entity, "effect_list", None) or ():
                yield f"{label}:effect={effect}", lambda e=effect: entity.async_turn_on(effect=e)
            for brightness in (1, 128, 255):
                yield (
                    f"{label}:brightness={brightness}",
                    lambda b=brightness: entity.async_turn_on(brightness=b),
                )
            modes = {str(mode) for mode in getattr(entity, "supported_color_modes", None) or ()}
            colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255))
            for mode, attribute, white in (
                ("rgb", "rgb_color", ()), ("rgbw", "rgbw_color", (255,)), ("rgbww", "rgbww_color", (255, 255)),
            ):
                if mode in modes or (mode == "rgb" and modes & {"hs", "xy"}):
                    for color in colors:
                        value = (*color, *white)
                        yield (
                            f"{label}:{attribute}={value}",
                            lambda a=attribute, v=value: entity.async_turn_on(**{a: v}),
                        )
    elif domain == "select":
        for option in entity.options or ():
            yield f"{label}={option}", lambda o=option: entity.async_select_option(o)
    elif domain == "number":
        for value in _number_values(entity):
            yield f"{label}={value:g}", lambda v=value: entity.async_set_native_value(v)
    elif domain == "media_player":
        yield from _media_player_operations(label, entity)
    elif domain == "climate":
        for mode in getattr(entity, "hvac_modes", None) or ():
            yield f"{label}:hvac={mode}", lambda m=mode: entity.async_set_hvac_mode(m)
        for preset in getattr(entity, "preset_modes", None) or ():
            yield f"{label}:preset={preset}", lambda p=preset: entity.async_set_preset_mode(p)
        for fan in getattr(entity, "fan_modes", None) or ():
            yield f"{label}:fan={fan}", lambda f=fan: entity.async_set_fan_mode(f)
        for temperature in {entity.min_temp, entity.max_temp}:
            yield (
                f"{label}:temperature={temperature:g}",
                lambda t=temperature: entity.async_set_temperature(temperature=t),
            )


def _media_player_operations(label: str, entity: Any) -> Iterator[Operation]:
    """Each command a speaker's features offer, in its current reported state."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature, RepeatMode

    spec = entity._spec

    features = entity.supported_features
    simple = (
        (MediaPlayerEntityFeature.TURN_ON, "on", entity.async_turn_on),
        (MediaPlayerEntityFeature.TURN_OFF, "off", entity.async_turn_off),
        (MediaPlayerEntityFeature.PLAY, "play", entity.async_media_play),
        (MediaPlayerEntityFeature.PAUSE, "pause", entity.async_media_pause),
        (
            MediaPlayerEntityFeature.PLAY | MediaPlayerEntityFeature.PAUSE,
            "play_pause",
            entity.async_media_play_pause,
        ),
        (MediaPlayerEntityFeature.NEXT_TRACK, "next", entity.async_media_next_track),
        (MediaPlayerEntityFeature.PREVIOUS_TRACK, "previous", entity.async_media_previous_track),
        (MediaPlayerEntityFeature.VOLUME_STEP, "volume_up", entity.async_volume_up),
        (MediaPlayerEntityFeature.VOLUME_STEP, "volume_down", entity.async_volume_down),
    )
    for feature, name, call in simple:
        if feature in features:
            yield f"{label}:{name}", call
    if MediaPlayerEntityFeature.VOLUME_SET in features:
        for level in range(spec.volume_min, spec.volume_max + 1):
            volume = (level - spec.volume_min) / (spec.volume_max - spec.volume_min)
            yield f"{label}:volume={level}", lambda v=volume: entity.async_set_volume_level(v)
    if MediaPlayerEntityFeature.REPEAT_SET in features:
        for mode in RepeatMode:
            yield f"{label}:repeat={mode}", lambda m=mode: entity.async_set_repeat(m)
    for source in entity.source_list or ():
        yield f"{label}:source={source}", lambda s=source: entity.async_select_source(s)
    for mode in entity.sound_mode_list or ():
        yield f"{label}:sound_mode={mode}", lambda m=mode: entity.async_select_sound_mode(m)


def _valid(check: Callable[[], object]) -> bool:
    from homeassistant.exceptions import HomeAssistantError

    try:
        check()
    except (ValueError, HomeAssistantError):
        return False
    return True


def actions(controller: Any) -> Iterator[Operation]:
    """The generic actions' controller calls, for every value their preflight admits.

    Mirrors the checks ``services.py`` runs before ``goto_preset``,
    ``save_preset``, ``hold_control``, ``sync_clock`` and ``stop_all`` reach the
    controller. Hold durations span a tap and a press past any long-press
    threshold.
    """
    slots = range(1, int(controller.memory_slot_count or 0) + 1)
    if controller.supports_memory_presets:
        for slot in slots:
            if not _valid(lambda s=slot: controller.validate_memory_recall(s)):
                continue
            yield f"action:goto_preset={slot}", lambda s=slot: controller.preset_memory(s)
            if controller.supports_memory_recall_duration(slot):
                for ms in (1000, 10000):
                    yield (
                        f"action:goto_preset={slot}:{ms}ms",
                        lambda s=slot, m=ms: controller.recall_memory(s, hold_ms=m),
                    )
    if controller.supports_memory_programming:
        confirm = controller.memory_programming_requires_confirmation is True
        for slot in slots:
            if controller.is_memory_slot_programmable(slot):
                save = controller.program_memory_confirmed if confirm else controller.program_memory
                yield f"action:save_preset={slot}", lambda s=slot, f=save: f(s)
    for control in controller.held_control_options:
        for ms in (1000, 10000):
            if _valid(lambda c=control, m=ms: controller.validate_hold_control(c, m)):
                yield (
                    f"action:hold_control={control}:{ms}ms",
                    lambda c=control, m=ms: controller.hold_control(c, m),
                )
    if controller.supports_clock_sync:
        yield "action:sync_clock", controller.sync_clock
    yield "action:stop_all", controller.stop_all


@contextlib.contextmanager
def _offline_registries() -> Generator[None]:
    registry = MagicMock()
    registry.async_get_entity_id.return_value = None
    registry.async_get.return_value = None
    registry.entities = {}
    with (
        patch("homeassistant.helpers.entity_registry.async_get", return_value=registry),
        patch("homeassistant.helpers.device_registry.async_get", return_value=MagicMock()),
        patch.object(Entity, "async_write_ha_state", lambda self: None),
        patch.object(Entity, "schedule_update_ha_state", lambda self, *_: None),
    ):
        yield


def _sides(controller: Any) -> tuple[str | None, ...]:
    """A standalone entry, plus each side of a single-address pair where one is offered."""
    from custom_components.adjustable_bed.const import SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT

    if not controller.supports_single_address_pairing:
        return (None,)
    return (None, SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH)


def _frames(recorder: Any, source: str) -> list[Send]:
    return [
        Send(source, uuid, bytes(payload))
        for _t, uuid, kind, payload in recorder.events
        if kind in (True, False, None, "advertise")
    ]


Operation = tuple[str, Callable[[], Awaitable[Any]]]


async def _drive(
    scenario: Any,
    layout: dict[str, Any],
    frozen: Any,
    *,
    before: Sequence[bytes],
    family_actions: Callable[[Any], Iterable[Operation]] | None,
    only: Callable[[str, Entity], bool] | None = None,
) -> Drive:
    ws = wire_snapshot()
    clock = ws.FakeClock(frozen)
    recorder = ws.Recorder(clock)
    sends: list[Send] = []
    failures: list[str] = []
    entities: list[tuple[str, Entity]] = []
    with ws.deterministic_process_state(scenario.bcrypt_salt), ws.virtual_time(clock), _offline_registries():
        scenario, client = ws.capture_client(scenario, recorder, layout)
        controller = await ws._build(scenario, client)
        await ws._connect(controller, recorder, clock)
        sends += _frames(recorder, "connect")

        def report() -> None:
            for frame in before:
                for target, callback in controller.client._subscribers:
                    callback(target, bytearray(frame))

        for side in _sides(controller):
            report()
            runtime = _Runtime(controller, side)
            prefix = "" if side is None else f"{side}:"
            ops: list[Operation] = []
            with controller.side_scope(side):
                for domain, build in _platforms().items():
                    for entity in build(runtime.hass, runtime):
                        entity.hass = runtime.hass
                        if only is None or only(domain, entity):
                            entities.append((domain, entity))
                            ops += operations(domain, entity)
                if only is None:
                    ops += actions(controller)
                if family_actions is not None:
                    ops += family_actions(controller)
            for name, op in ops:

                async def scoped(
                    _ctrl: Any, op: Callable[[], Awaitable[Any]] = op, side: str | None = side
                ) -> None:
                    with controller.side_scope(side):
                        await op()

                if scenario.bed_type == "homelink" and controller.session.defer_poll:
                    # Test each control after the previous advertisement expires.
                    from custom_components.adjustable_bed.profiles.homelink import CONTROL_WINDOW_S

                    await asyncio.sleep(CONTROL_WINDOW_S)
                if scenario.bed_type == "cnzxa" and ":button:cnzxa_" in ":" + name:
                    # Legacy air controls share a leading 1.1 s lock.
                    await asyncio.sleep(1.5)
                if scenario.bed_type == "smartlife" and scenario.protocol_variant in ("berex", "iobed"):
                    # The mattress finishes each change before the next control works.
                    client.respond("before", "before", "-")
                report()

                result = await ws._run_command(
                    controller, recorder, clock, scoped, limits=ws.COMMAND_LIMITS.get(prefix + name)
                )
                if result["status"] in ("error", "timeout", "unsupported"):
                    failures.append(f"{prefix}{name}: {result.get('error', result['status'])}")
                sends += _frames(recorder, prefix + name)
        clock.begin_phase()
        await asyncio.sleep(ws.DRAIN_WINDOW_S)
        sends += [
            Send("background", uuid, bytes(payload))
            for _t, uuid, kind, payload in recorder.background
            if kind in (True, False, None, "advertise")
        ]
    return Drive(sends, failures, controller, tuple(entities))


@functools.cache
def layouts() -> dict[str, Any]:
    return wire_inputs.layouts()


async def entity_sends(
    scenario: Any,
    layout: dict[str, Any] | None = None,
    *,
    before: Sequence[bytes] = (),
    family_actions: Callable[[Any], Iterable[Operation]] | None = None,
    only: Callable[[str, Entity], bool] | None = None,
) -> Drive:
    """Every frame a user can make ``scenario``'s bed send, and the operations that failed.

    ``before`` are notifications the bed reports before each operation, for a
    controller that reads its state from a report before it writes.
    ``family_actions`` are the controller calls a family's own actions make.
    ``only`` limits the drive to the entities it accepts, without the generic actions.
    """
    from freezegun import freeze_time

    ws = wire_snapshot()
    if layout is None:
        layout = wire_inputs.effective_layout(scenario, layouts()[scenario.layout_id or scenario.id])
    baseline = asyncio.all_tasks()
    with freeze_time(ws.FROZEN_NOW, real_asyncio=True) as frozen:
        try:
            return await _drive(
                scenario, layout, frozen, before=before,
                family_actions=family_actions, only=only,
            )
        finally:
            await ws._cancel_strays(baseline)


@functools.cache
def _scenarios() -> dict[str, Any]:
    return {s.id: s for s in wire_snapshot().build_scenarios()}


def scenario_ids(prefix: str) -> list[str]:
    """Wire snapshot scenario ids starting with ``prefix``."""
    return [scenario_id for scenario_id in _scenarios() if scenario_id.startswith(prefix)]


def scenario(scenario_id: str, **changes: Any) -> Any:
    """A wire snapshot scenario by id, with fields replaced."""
    found = _scenarios()[scenario_id]
    return replace(found, **changes) if changes else found


def main() -> None:
    for scenario_id in sys.argv[1:]:
        drive = asyncio.run(entity_sends(scenario(scenario_id)))
        print(f"# {scenario_id}")
        for send in drive.sends:
            print(f"{send.source}\t{send.char}\t{send.payload.hex()}")
        for failure in drive.failures:
            print(f"! {failure}")


if __name__ == "__main__":
    main()
