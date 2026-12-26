"""LowRider lift gestures, fixed presets and massage on a selected C002 writer.

``KeyFrameController`` is the press and release gesture every app on this codec
shares. ``key_remote.py`` builds the other apps' controllers on it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from weakref import WeakKeyDictionary

from ..card import CARD_MASSAGE
from ..codec import lowrider as codec
from ..codec.lowrider import Key
from ..command_scheduler import CommandOutcome, current_command_context, note_frame_skipped
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import lowrider as app
from ..profiles.lowrider import Press
from ..state_keys import MASSAGE_ACTIVE, massage_intensity
from .entity_specs import (
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

# The local preset guard outlives a Bluetooth connection, but belongs to one bed.
# When its timers run out, the first one first.
_FLAT_UNBLOCKS: WeakKeyDictionary[AdjustableBedCoordinator, list[float]] = WeakKeyDictionary()
_INTENSITY: Final = massage_intensity("all")


def require_peer(client: BleakClient, address: str, error: str) -> None:
    """Accept only a live link to the chosen receiver."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(error)


def require_writable(
    selected: BleakGATTCharacteristic | None, error: str
) -> BleakGATTCharacteristic:
    if selected is None or not {"write", "write-without-response"}.intersection(
        selected.properties
    ):
        raise BedNotConnectedError(error)
    return selected


def resolve_writer(
    client: BleakClient, address: str, error: str = "lowrider_receiver"
) -> BleakGATTCharacteristic:
    """The last matching C002 wins, even when an earlier one was writable."""
    require_peer(client, address, error)
    selected = None
    for service in client.services:
        if codec.SERVICE_FRAGMENT in service.uuid.lower():
            for char in service.characteristics:
                if char.uuid.lower() == codec.WRITE:
                    selected = char
    return require_writable(selected, error)


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    is_current: Callable[[], bool]


class KeyFrameController(RunningPosition):
    """One press, no refresh, then the control's own release."""

    axes: tuple[str, ...]
    # Every key that can be held, with the frames that let it go.
    holds: Mapping[str, Press]
    write_gap_ms = 0

    _link: _Link | None = None
    _next_write_at = 0.0

    def _resolve_writer(self, client: BleakClient, address: str) -> BleakGATTCharacteristic:
        raise NotImplementedError

    def _releases(self, control: str, *, replaced: bool) -> tuple[int, ...]:
        """The frames that end a hold, by whether another command replaced it."""
        return self.holds[control].releases

    def _moves(self, control: str) -> bool:
        """Whether a lost release may leave the bed moving."""
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return bool(self.position_frames)

    def _supersedes_position(self, frame: bytes) -> bool:
        return any(
            frame == codec.frame(self.holds[f"{axis}_{direction}"].press)
            for axis in self.axes
            for direction in ("up", "down")
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        self._next_write_at = 0.0
        self._link = _Link(
            client, self._resolve_writer(client, session.address), session.is_current
        )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # This app performs no reads.

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.is_current():
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        link: _Link,
        key: int,
        cancel: asyncio.Event,
        *,
        cleanup: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        if (gap := self._next_write_at - loop.time()) > 0:
            try:
                async with asyncio.timeout(gap):
                    await cancel.wait()
            except TimeoutError:
                pass

        def check_link() -> None:
            if self._live() is not link:
                raise BedNotConnectedError

        def submitted() -> None:
            self._next_write_at = loop.time() + self.write_gap_ms / 1000
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            link.writer.uuid,
            codec.frame(key),
            cancel_event=cancel,
            response="write-without-response" not in link.writer.properties,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=check_link,
            on_submit=submitted,
            settle_write=True,
            write_timeout=1.0,
            track_command_write=not cleanup,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                lambda ctrl, k=axis: ctrl.hold_control(f"{k}_up", app.TAP_MS),
                lambda ctrl, k=axis: ctrl.hold_control(f"{k}_down", app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up",
                    f"{axis}_down",
                    stop_scope="side",
                    press_hold_ms=app.TAP_MS,
                ),
                timed_move_fn=lambda ctrl, up, ms, k=axis: ctrl.hold_control(
                    f"{k}_{'up' if up else 'down'}", ms
                ),
            )
            for axis in self.axes
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.holds)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.holds:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)
        if self._moves(control):
            self._require_released()

    def _require_released(self) -> None:
        """Refuse new movement while an earlier release is unconfirmed."""
        if self._coordinator.has_failed_hold_release:
            raise failed("bed_stop_unconfirmed")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        press = self.holds[control].press
        link = self._live()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        hold_seconds = self.leased_hold_ms(duration_ms) / 1000
        release_at: float | None = None

        def mark_submitted() -> None:
            nonlocal release_at
            release_at = asyncio.get_running_loop().time() + hold_seconds
            if context is not None:
                context.hold_owns_release = True

        async def release() -> None:
            if release_at is None:
                return
            replaced = context is not None and context.cancel_reason == CommandOutcome.REPLACED
            keys = self._releases(control, replaced=replaced)

            async def send_release() -> None:
                try:
                    await self._send_releases(link, keys)
                except Exception as err:
                    if not self._moves(control):
                        raise
                    raise BedNotConnectedError("bed_stop_unconfirmed") from err

            try:
                await send_release()
            except Exception as err:
                if self._moves(control):
                    self._coordinator.retain_failed_hold_release(send_release)
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            await self._send(link, press, cancel, on_submit=mark_submitted)
            if release_at is not None:
                try:
                    async with asyncio.timeout_at(release_at):
                        await cancel.wait()
                except TimeoutError:
                    pass

    async def _send_releases(self, link: _Link, keys: tuple[int, ...]) -> None:
        # Each release gets its attempt. A successful duplicate also lets go.
        delivered: set[int] = set()
        error: Exception | None = None
        for key in keys:
            try:
                await self._send(link, key, asyncio.Event(), cleanup=True)
                delivered.add(key)
            except Exception as err:
                error = err
        if error is not None and not delivered.issuperset(keys):
            raise error

    async def stop_all(self) -> None:
        if not self._position_may_run:
            return
        self._require_released()
        link = self._live()
        press = self.holds["head_up"]
        released = False

        async def release() -> None:
            nonlocal released
            await self._send_releases(link, self._releases("head_up", replaced=False))
            released = True

        try:
            await self._press_then_stop(
                lambda: self._send(link, press.press, asyncio.Event()),
                release,
                repeat=False,
                interval_s=max(200, self.write_gap_ms) / 1000,
            )
        except (Exception, asyncio.CancelledError):
            if not released and link.is_current():
                self._coordinator.retain_failed_hold_release(release)
            raise

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        await self.hold_control("feet_up", app.TAP_MS)

    async def move_feet_down(self) -> None:
        await self.hold_control("feet_down", app.TAP_MS)

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory

    @property
    def supports_massage(self) -> bool:
        return True


class LowRiderController(KeyFrameController):
    """LowRider's lift page, its Flat guard and one massage zone."""

    axes = ("head", "feet")
    holds = app.MOTIONS
    position_frames = frozenset(
        codec.frame(key) for key in (Key.FLAT, Key.ANTI_SNORE, Key.ZERO_GRAVITY, Key.LOUNGE)
    )

    def _resolve_writer(self, client: BleakClient, address: str) -> BleakGATTCharacteristic:
        return resolve_writer(client, address)

    def _releases(self, control: str, *, replaced: bool) -> tuple[int, ...]:
        # A replacement Lift press/click explicitly clears a prior hold with C2.
        return (Key.RELEASE,) if replaced else super()._releases(control, replaced=replaced)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    async def _preset(self, key: Key) -> None:
        self._require_released()
        loop = asyncio.get_running_loop()
        unblocks = _FLAT_UNBLOCKS.setdefault(self._coordinator, [])
        if key == Key.FLAT and unblocks and loop.time() < unblocks[0]:
            note_frame_skipped()
            raise invalid("lowrider_flat_busy")

        def start_guard() -> None:
            if delay := app.FLAT_GUARD_MS.get(key):
                # The app has one flag, and the first timer that runs out clears it.
                now = loop.time()
                unblocks[:] = sorted([*(at for at in unblocks if at > now), now + delay / 1000])

        await self._send(self._live(), key, self._coordinator.cancel_command, on_submit=start_guard)

    async def preset_flat(self) -> None:
        await self._preset(Key.FLAT)

    async def preset_anti_snore(self) -> None:
        await self._preset(Key.ANTI_SNORE)

    async def preset_zero_g(self) -> None:
        await self._preset(Key.ZERO_GRAVITY)

    async def preset_lounge(self) -> None:
        await self._preset(Key.LOUNGE)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "massage",
                "massage",
                lambda ctrl, on: ctrl.set_massage_intensity("all", int(on)),
                state_key=MASSAGE_ACTIVE,
                assumed_state=True,
                card=CARD_MASSAGE,
                cancel_running=False,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # Massage clicks have no lift-release side effect.
        return (
            ControllerNumberSpec(
                "massage_intensity",
                "massage_intensity",
                _INTENSITY,
                0,
                len(app.MASSAGE) - 1,
                1,
                lambda ctrl, value: ctrl.set_massage_intensity("all", int(value)),
                assumed_state=True,
                cancel_running=False,
                card=CARD_MASSAGE,
            ),
        )

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone != "all" or type(level) is not int or not 0 <= level < len(app.MASSAGE):
            raise invalid("option_unavailable")
        link = self._live()
        with self.sent_state(
            MASSAGE_ACTIVE(level > 0),
            _INTENSITY(level),
            is_current=lambda: self._link is link and link.is_current(),
        ):
            await self._send(link, app.MASSAGE[level], self._coordinator.cancel_command)
