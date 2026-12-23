"""Dream Sense Bed: product-owned controls on one captured BLE session."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, ClassVar, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.const import STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...app_session import app_session
from ...card import CARD_HIDDEN, CARD_LIGHTING
from ...codec import richmat as codec
from ...command_scheduler import (
    Delivery,
    admit_frame,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...const import (
    BED_TYPE_DREAMSENSE,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles.dreamsense import (
    ALARM_NAMES,
    ALARM_REFRESH_MS,
    BLUE_LIGHT_TIMERS,
    EXPIRY_MS,
    LIGHT_CLOSE_CODE,
    MUSIC_BLUETOOTH,
    MUSIC_PAGE,
    MUSIC_SOURCE,
    MUSIC_SOURCE_DELAY_S,
    MUSIC_SOURCE_GUARD_S,
    PROBE_MS,
    PROFILES,
    TICK_MS,
    Action,
    DreamSenseProfile,
)
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_RGB
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..lifecycle import CapabilitySnapshotPolicy, ControllerSession
from ..richmat.alarms import alarm_list_settled, next_repeat_alarm_slot
from ..richmat_stop import RichmatStop, ends_position, release_held_key
from . import protocol as p
from .receive import Alarm, Receive
from .transport import ROUTES, GattRoute, Session, select

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator

_SCOPE: ContextVar[tuple[BedController, Session] | None] = ContextVar(
    "dreamsense_session", default=None
)
LIGHT_SECONDS: Final = StateKey[int | None]("dreamsense_light_seconds")
SPLIT: Final = StateKey[bool | None]("dreamsense_split")
SYNC: Final = StateKey[bool | None]("dreamsense_sync")
SELECTED_SIDE: Final = StateKey[str | None]("dreamsense_selected_side")
ALARMS: Final = StateKey[dict[str, object] | None]("dreamsense_alarms")
ACK: Final = StateKey[str | None]("dreamsense_alarm_ack")
BLUETOOTH_MUSIC: Final = StateKey[bool | None]("dreamsense_music_bluetooth")
ALARM_LIST_TIMEOUT_MS: Final = 5000
# How long a music page press waits for this connection's music reply.
MUSIC_REPLY_WAIT_S: Final = 1.0


async def build_controller(ctx: BuildContext) -> BedController:
    return DreamSenseController(
        ctx.coordinator,
        product=ctx.variant
        if ctx.variant in PROFILES
        else str(ctx.data.get(CONF_PRODUCT_TYPE, "blue")),
        product_known=ctx.variant in PROFILES or CONF_PRODUCT_TYPE in ctx.data,
        capability_snapshot=ctx.stored_capabilities("dreamsense"),
    )


async def _press(controller: BedController, action: str, save: bool = False) -> None:
    await require_controller(controller, DreamSenseController).press(action, save=save)


# The music page keys the speaker sends when the bed reports Bluetooth audio.
SPEAKER_KEYS: Final = frozenset(
    ("music_bluetooth", "music_next", "music_previous", "music_volume_up", "music_volume_down")
)


class _AlreadyThere(Exception):
    """The bed reports the state a page toggle is for: sending it would undo it."""


@dataclass(slots=True)
class Selection:
    side: str = SIDE_LEFT
    single: bool | None = None
    # The bed speaker's last known Bluetooth audio, kept between connections.
    music_bluetooth: bool | None = None
    # Bed reports of it, from any connection. Without one the state is the
    # page's assumption that unknown is off.
    music_bluetooth_reports: int = 0


class DreamSenseController(RichmatStop):
    """No retained FIFO intent can cross a connection or product change."""

    _selection_namespace: ClassVar[str] = "dreamsense_selection"
    _receive_type: ClassVar[type[Receive]] = Receive
    _requires_notify: ClassVar[bool] = True
    _routes: ClassVar[tuple[GattRoute, ...]] = ROUTES
    _menu_queries: ClassVar[tuple[str, ...]] = ("CheckClock", "CheckLight", "CheckMusic")
    _cleanup_after_attempt: ClassVar[bool] = False
    _pace_all_writes: ClassVar[bool] = True
    # Whether the app sends 47 to end a movement (profiles/richmat_stop.py).
    sends_all_off: ClassVar[bool] = False
    _held_release_button_key: ClassVar[str] = "dreamsense_release"
    # The app's music page buttons beside vibration mode: key -> (label, opcode).
    _music_page: ClassVar[Mapping[str, tuple[str, int]]] = MUSIC_PAGE
    # The bed reports its Bluetooth audio, so the page is a speaker that turns on and off.
    _reports_music_bluetooth: ClassVar[bool] = True

    @property
    def _has_light_close(self) -> bool:
        return True

    @property
    def _io_timeout_s(self) -> float | None:
        return None

    @property
    def _tick_ms(self) -> int:
        return TICK_MS

    @property
    def _probe_ms(self) -> int:
        return PROBE_MS

    @property
    def _expiry_ms(self) -> int:
        return EXPIRY_MS

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        product: str | DreamSenseProfile = "blue",
        product_known: bool = True,
        capability_snapshot: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(coordinator)
        if isinstance(product, str):
            if product not in PROFILES:
                raise invalid("dreamsense_product")
            product = PROFILES[product]
        self.profile = product
        product = product.product
        # Blue's light duration is its own slider; an entry that stores no
        # product keeps the plain seconds until it does.
        self._blue_light = product == "blue" and product_known
        # The other products' slider reaches 900; an entry with no stored
        # product keeps the older 300.
        self._light_seconds_max = 900 if product_known and product != "blue" else 300
        self._session: Session | None = None
        self._notify_session: Session | None = None
        # Commands outside the startup transaction wait for the selected link to be ready.
        self._ready: Session | None = None
        self._last_write: float | None = None
        self._receive = self._receive_type()
        self._expiry: asyncio.TimerHandle | None = None
        # Set by this connection's music reply, which the music page waits for.
        self._music_reply = asyncio.Event()
        self._music_source_after = 0.0
        self._alarm_event = asyncio.Event()
        self._alarm_allocation: tuple[Session, int, int] | None = None
        self._selection = app_session(
            coordinator.hass, coordinator.address, (self._selection_namespace, product), Selection
        )
        self.forward_controller_state_updates(
            SELECTED_SIDE(self._selection.side), BLUETOOTH_MUSIC(self._reported_music_bluetooth)
        )
        self._active_action = False
        self._local_stop = asyncio.Event()
        saved = capability_snapshot or {}
        # Dream Sense stored the opposite under "single" before its routes were corrected.
        single = saved.get("bare_keys")
        if (
            self._selection.single is None
            and saved.get("product") == product
            and isinstance(single, bool)
        ):
            self._selection.single = single
        self._known = {
            name
            for name in ("clock", "light", "music")
            if saved.get("product") == product and saved.get(name) is True
        }

    @property
    def control_characteristic_uuid(self) -> str:
        return self._session.write.uuid if self._session else self._routes[0][1]

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # The product's named direction buttons own the motor surface.
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def auto_enable_massage(self) -> bool:
        return any(a.action.startswith("Massage") for a in self.profile.controls)

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.profile.side and self._session is not None and not self._session.single

    def _side(self) -> int:
        side = self.command_side or self._selection.side
        if side == SIDE_RIGHT and (not self.profile.side or self._live().single):
            raise invalid("dreamsense_side")
        return int(side == SIDE_RIGHT)

    @contextmanager
    def _transaction(self, startup: Session | None = None) -> Generator[Session]:
        token = _SCOPE.set((self, startup or self._live()))
        try:
            yield self._live()
        finally:
            _SCOPE.reset(token)

    def _owns(self, session: Session) -> bool:
        return (
            self._session is session
            and self.client is session.client
            and self._coordinator.controller is self
            and session.client.is_connected
            and session.generation == self._coordinator.connection_generation
        )

    def _current(self, session: Session) -> bool:
        return self._owns(session) and self._matches_product(session.product)

    def _matches_product(self, product: str) -> bool:
        return (
            self._coordinator.entry.data.get(CONF_PROTOCOL_VARIANT, product)
            in (product, "auto")
            and self._coordinator.entry.data.get(
                CONF_PRODUCT_TYPE, self._coordinator.entry.data.get(CONF_PROTOCOL_VARIANT, "blue")
            )
            == product
        )

    def _live(self) -> Session:
        scope = _SCOPE.get()
        session = scope[1] if scope and scope[0] is self else self._ready
        if session is None or not self._current(session):
            raise invalid("dreamsense_session")
        return session

    @contextmanager
    def sent_state(
        self, *updates: StateUpdate, is_current: Callable[[], bool] | None = None
    ) -> Generator[None]:
        session = self._live()

        def show(delivery: Delivery) -> None:
            if (
                not updates
                or not self._current(session)
                or is_current is not None
                and not is_current()
            ):
                return
            if delivery is Delivery.SENT:
                self.forward_controller_state_updates(*updates)
            elif delivery is Delivery.PARTIAL:
                self.forward_controller_state_updates(
                    *(
                        StateUpdate(
                            update.key,
                            STATE_UNKNOWN if update.key == MASSAGE_TIMER_MINUTES else None,
                        )
                        for update in updates
                    )
                )

        with delivered(show):
            yield

    async def _send(
        self,
        packet: bytes | Callable[[], bytes],
        cancel: asyncio.Event | None = None,
        *,
        own: bool = True,
        on_write: Callable[[], None] | None = None,
        on_attempt: Callable[[], None] | None = None,
        validate: Callable[[], object] | None = None,
        release_session: Session | None = None,
        not_after: float | None = None,
    ) -> bool:
        session = release_session if release_session is not None else self._live()

        def admitted() -> bool:
            return self._owns(session) if release_session is not None else self._current(session)

        async with self.ble_lock:

            async def write() -> bool:
                # This check is inside the actual writer task, not its waiting parent.
                if not admitted():
                    raise invalid("dreamsense_session")
                if cancel is not None and cancel.is_set():
                    if own:
                        note_frame_skipped()
                    return False
                if self._pace_all_writes and self._last_write is not None:
                    delay = max(0, self._tick_ms - (monotonic() - self._last_write) * 1000)
                    if delay:
                        try:
                            await self._wait(round(delay), cancel)
                        except asyncio.CancelledError:
                            if own:
                                note_frame_skipped()
                            raise
                if not admitted():
                    raise invalid("dreamsense_session")
                if cancel is not None and cancel.is_set():
                    if own:
                        note_frame_skipped()
                    return False
                if not_after is not None and monotonic() >= not_after:
                    if own:
                        note_frame_skipped()
                    return False
                if validate is not None:
                    validate()
                if own:
                    admit_frame(cancel)
                frame = packet if isinstance(packet, bytes) else packet()
                self._last_write = monotonic()
                self._record_command_trace(
                    session.write.uuid,
                    frame,
                    response=session.response,
                    characteristic=session.write,
                )
                if on_attempt is not None:
                    on_attempt()
                self._frame_submitted(frame)
                async with asyncio.timeout(self._io_timeout_s):
                    await session.client.write_gatt_char(
                        session.write, frame, response=session.response
                    )
                self._frame_written(frame)
                if on_write is not None:
                    on_write()
                if own:
                    note_frame_written(cancel)
                else:
                    note_write_not_counted()
                return True

            return await settled(write())

    async def _wait(self, milliseconds: int, event: asyncio.Event | None = None) -> None:
        await cancellable(asyncio.sleep(milliseconds / 1000), event)

    async def async_on_connect(self, session: ControllerSession) -> None:
        # These notifications carry capabilities even when position sensing is disabled.
        await self.start_notify()
        session.persist_capability_snapshot()

    @classmethod
    def select_link(cls, client: BleakClient, generation: int, product: str) -> Session:
        """Select the runtime endpoints without subscribing or writing."""
        return select(
            client, generation, product, routes=cls._routes, requires_notify=cls._requires_notify
        )

    def _select_session(self, client: BleakClient, generation: int) -> Session:
        return self.select_link(client, generation, self.profile.product)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise invalid("dreamsense_session")
        generation = self._coordinator.connection_generation
        if self._session is not None:
            if self._ready is self._session and self._current(self._session):
                return
            previous = self._session
            await self.stop_notify()
            if self._session is previous and self._owns(previous):
                self.on_disconnect()
        if (self.client is not client or self._coordinator.controller is not self
                or self._coordinator.connection_generation != generation):
            raise invalid("dreamsense_session")
        selected = self._select_session(client, generation)
        self._session = selected
        self._selection.single = selected.single
        self._last_write = None
        self._receive = self._receive_type()
        self.forward_controller_state_updates(SELECTED_SIDE(self._selection.side))
        try:
            with self._transaction(startup=selected):
                if selected.notify is not None:
                    self._notify_session = selected
                    async def subscribe() -> object:
                        assert selected.notify is not None
                        async with asyncio.timeout(self._io_timeout_s):
                            return await client.start_notify(
                                selected.notify, partial(self._notification, selected)
                            )

                    subscribed = await settled(subscribe())
                    if subscribed is False:
                        raise invalid("dreamsense_transport")
                await self._start_session(selected)
                self._ready = self._live()
        except BaseException:
            try:
                await self._stop_notifications(selected)
            finally:
                # An obsolete startup must not clear a successor's state.
                if self._session is selected and self._owns(selected):
                    self.on_disconnect()
            raise

    async def _start_session(self, selected: Session) -> None:
        await self._send(
            self.profile.frame(
                0, single=selected.single, action="deviceFunctionItemExitLimit"
            ),
            own=False,
        )
        menu_started = monotonic()
        # Clock sync is independent of capability replies and the menu timer.
        if self.supports_clock_sync:
            await self._clock(own=False)
        # Product menu probes are unconditional and ordered. Their replies gate UI only.
        for index, action in enumerate(self._menu_queries, 1):
            deadline = menu_started + index * self._probe_ms / 1000
            await self._wait(max(0, round((deadline - monotonic()) * 1000)))
            await self._send(
                self.profile.frame(
                    1, single=selected.single, action="deviceFunctionItem" + action
                ),
                own=False,
            )
        if self.profile.split:
            await self._send(p.split_query(), own=False)

    def _notification(
        self, session: Session, _sender: BleakGATTCharacteristic, data: bytearray, /
    ) -> None:
        if not self._current(session):
            return
        if session.notify is not None:
            self.forward_raw_notification(session.notify.uuid, bytes(data))
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        revision = self._receive.alarm_revision
        self._feed(bytes(data))
        if self._receive.pending:
            self._expiry = asyncio.get_running_loop().call_later(
                self._expiry_ms / 1000, self._receive.expire
            )
        if revision != self._receive.alarm_revision:
            self._alarm_event.set()
        self.forward_controller_state_updates(
            SPLIT(self._receive.split),
            ACK(self._receive.last_ack),
            ALARMS({str(k): asdict(v) for k, v in self._receive.alarms.items()}),
        )

    def _feed(self, data: bytes) -> None:
        """Feed one notification and keep the music page's view of the bed current."""
        reports = self._receive.music_bluetooth_reports
        self._receive.feed(data)
        if self._receive.music_bluetooth_reports != reports:
            self._selection.music_bluetooth = self._receive.music_bluetooth
            self._selection.music_bluetooth_reports += 1
            self.forward_controller_state_updates(BLUETOOTH_MUSIC(self._receive.music_bluetooth))
        self._known.update(self._receive.capabilities)
        if "music" in self._receive.capabilities:
            self._music_reply.set()

    def on_disconnect(self) -> None:
        self._notify_session = None
        self._session = None
        self._ready = None
        self._local_stop.set()
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self._receive = self._receive_type()
        self._music_reply.clear()
        self._alarm_allocation = None
        self._alarm_event.set()
        self.forward_controller_state_updates(
            SPLIT(None),
            SYNC(None),
            LIGHT_SECONDS(None),
            LIGHT_TIMER_OPTION(None),
            StateUpdate(MASSAGE_TIMER_MINUTES, STATE_UNKNOWN),
            UNDER_BED_LIGHTS_RGB(None),
            ALARMS(None),
            ACK(None),
        )

    async def _stop_notifications(self, session: Session) -> None:
        async def unsubscribe() -> None:
            if self._notify_session is session and self._owns(session):
                self._notify_session = None
                if session.notify is not None:
                    async with asyncio.timeout(self._io_timeout_s):
                        await session.client.stop_notify(session.notify)

        await settled(unsubscribe())

    async def stop_notify(self) -> None:
        # Suspending notifications does not retire a physical link that the OS
        # may retain. A restored subscription gets a fresh callback identity.
        session = self._session
        self._ready = None
        if session is not None:
            await self._stop_notifications(session)

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        return CapabilitySnapshotPolicy(deferred_reload=True, after_operations=True)

    def capability_snapshot(self) -> dict[str, object]:
        return {
            "product": self.profile.product,
            "bare_keys": self._selection.single,
            **{k: k in self._known for k in ("clock", "light", "music")},
        }

    def _gate(self, name: str) -> bool:
        allowed = {
            "clock": self.profile.clock,
            "light": self.profile.light,
            "music": self.profile.vibration,
        }[name]
        return allowed and name in self._receive.capabilities

    def _physical(self) -> None:
        if self.command_side in (SIDE_LEFT, SIDE_RIGHT):
            raise invalid("dreamsense_physical")

    def _action(self, name: str, save: bool = False) -> Action:
        action = next((a for a in self.profile.controls if a.action == name), None)
        if action is None or save and action.save is None:
            raise invalid("dreamsense_action")
        return action

    async def press(
        self,
        name: str,
        *,
        save: bool = False,
        duration_ms: int = 1000,
        updates: tuple[StateUpdate, ...] = (),
    ) -> None:
        action = self._action(name, save)
        if not 1 <= duration_ms <= 60000:
            raise invalid("dreamsense_action")
        cancel = self._coordinator.cancel_command
        with self._transaction() as session:
            side = self._side()
            code = action.save if save else action.code
            assert code is not None
            packet = self.profile.frame(code, single=session.single, side=side)
            local = self._local_stop = asyncio.Event()
            held = action.held and not save
            context = current_command_context()
            leased = context is not None and context.lease is not None
            self._active_action = True
            deadline = monotonic() + duration_ms / 1000
            sent = False
            attempted = False
            frame_sent = False
            elapsed = 0

            def wrote() -> None:
                nonlocal sent, frame_sent
                sent = frame_sent = True

            def admitted() -> None:
                nonlocal attempted
                attempted = True

            try:
                with self.sent_state(*updates):
                    try:
                        if save and action.save_delay_ms:
                            await self._wait(action.save_delay_ms, cancel)
                        elapsed = 0
                        if held and not leased and duration_ms < self._tick_ms:
                            await self._wait(duration_ms, cancel)
                            note_frame_skipped()
                            return
                        while True:
                            if cancel.is_set() or local.is_set():
                                note_frame_skipped()
                                break
                            if held:
                                if elapsed and not leased and monotonic() >= deadline:
                                    note_frame_skipped()
                                    break
                                delay = (
                                    self._tick_ms
                                    if not elapsed or self._last_write is None
                                    else max(
                                        0,
                                        self._tick_ms - (monotonic() - self._last_write) * 1000,
                                    )
                                )
                                if sent and not leased:
                                    delay = min(
                                        delay,
                                        max(0, (deadline - monotonic()) * 1000),
                                    )
                                await self._wait(round(delay), cancel)
                                elapsed += self._tick_ms
                                if local.is_set():
                                    note_frame_skipped()
                                    break
                            frame_sent = False
                            written = await self._send(
                                packet,
                                cancel,
                                on_write=wrote,
                                on_attempt=admitted,
                                # The first source tick waits 100 ms, including
                                # timer jitter. The deadline suppresses repeats.
                                not_after=deadline if held and not leased and sent else None,
                            )
                            if not written:
                                break
                            if not held or not leased and elapsed >= duration_ms:
                                break
                    except asyncio.CancelledError:
                        if not frame_sent or held and (leased or elapsed < duration_ms):
                            note_frame_skipped()
                        raise
            finally:
                try:
                    if (sent or self._cleanup_after_attempt and attempted) and action.release and not save:
                        await self._release(session, side)
                finally:
                    self._active_action = False

    async def _release(self, session: Session, side: int) -> None:
        async def cleanup() -> None:
            # Configuration may change before reload. Only ownership of the
            # original physical link, never the new product, gates its release.
            if self._owns(session):
                await self._send(
                    codec.function(codec.STOP, single=session.single, side=side),
                    asyncio.Event(),
                    own=False,
                    release_session=session,
                )

        await settled(cleanup())

    @property
    def stop_keys(self) -> StopKeys | None:
        codes = (action.code for action in self.profile.controls)
        return stop_keys(codes, sends_all_off=self.sends_all_off)

    @property
    def _stopped_side(self) -> int | None:
        return None if self._session is None or self._session.single else self._side()

    async def _write_stop_key(self, code: int) -> None:
        if self._active_action:
            return
        with self._transaction() as session:
            side = 0 if session.single else self._side()
            await self._send(
                codec.function(code, single=session.single, side=side),
                asyncio.Event(),
                own=False,
                release_session=session,
            )

    @ends_position
    async def stop_all(self) -> None:
        self._local_stop.set()
        if not self._active_action and not CONTROLLER_GESTURE_RELEASE.get():
            with self._transaction() as session:
                await self._release(session, 0 if session.single else self._side())

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        result: list[ControllerButtonSpec | None] = []
        for action in self.profile.controls:
            if (
                "MinuteTimer" in action.action
                or action.action in ("SyncOn", "SyncOff")
                and self._has_sync_pair
            ):
                continue
            hold = (
                ControllerHoldSpec(action.action, release_button_key=self._held_release_button_key)
                if action.held
                else None
            )
            result.append(
                catalog_button(
                    action.action, action.label, partial(_press, action=action.action), hold=hold
                )
            )
            if action.save is not None:
                result.append(
                    catalog_button(
                        "save_" + action.action,
                        "Save " + action.label,
                        partial(_press, action=action.action, save=True),
                    )
                )
        if self._has_light_close and self.profile.light and "light" in self._known | self._receive.capabilities:
            result.append(
                catalog_button("dreamsense_light_close", "Underbed light off", _close_light)
            )
        if self.profile.vibration and "music" in self._known | self._receive.capabilities:
            result.append(
                catalog_button(
                    "dreamsense_vibration", "Vibration mode", _vibration, kind=Kind.MASSAGE
                )
            )
            result.extend(
                catalog_button(
                    key, label, partial(_music, key=key), kind=Kind.EXTRA,
                    cancel_movement=False,
                )
                for key, (label, _) in self._music_page.items()
                if key not in SPEAKER_KEYS or not self._reports_music_bluetooth
            )
        if self.profile.repeat:
            result.append(
                catalog_button(
                    "dreamsense_refresh_alarms",
                    "Refresh alarms",
                    _refresh_alarms,
                    kind=Kind.EXTRA,
                    diagnostic=True,
                )
            )
        result.append(
            ControllerButtonSpec(
                "dreamsense_release",
                "Release",
                release_held_key,
                translation_key="richmat_classic_release",
                release_only=True,
                card=CARD_HIDDEN,
            )
        )
        return unique_buttons(result)

    def controller_button_available(self, key: str) -> bool:
        if key == "dreamsense_light_close":
            return self._has_light_close and self._gate("light") and self.command_side is None
        if key == "dreamsense_vibration" or key in self._music_page:
            # The music page stays available once the bed has answered; a press
            # waits for the current connection's answer.
            return (
                self.profile.vibration and "music" in self._known | self._receive.capabilities
                and self.command_side is None
            )
        return any(s.key == key for s in self.controller_button_specs)

    @property
    def execution(self) -> ExecutionCapabilities:
        controls = frozenset(a.action for a in self.profile.controls if a.held)
        return (
            ExecutionCapabilities(hold="stream", hold_controls=controls)
            if controls
            else NO_EXECUTION_CAPABILITIES
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(a.action for a in self.profile.controls if a.held)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= 60000:
            raise invalid("dreamsense_action")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self.press(control, duration_ms=duration_ms)

    @property
    def _has_sync_pair(self) -> bool:
        return {"SyncOn", "SyncOff"} <= {a.action for a in self.profile.controls}

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not (
            self._reports_music_bluetooth
            and self.profile.vibration
            and "music" in self._known | self._receive.capabilities
        ):
            return ()
        return (
            ControllerMediaPlayerSpec(
                "dreamsense_speaker",
                # Bluetooth audio is the speaker's power. Play/pause and the
                # source only toggle and are never reported, so they stay buttons.
                power_key=BLUETOOTH_MUSIC,
                set_power_fn=_music_bluetooth,
                next_fn=partial(_music, key="music_next"),
                previous_fn=partial(_music, key="music_previous"),
                volume_up_fn=partial(_music, key="music_volume_up"),
                volume_down_fn=partial(_music, key="music_volume_down"),
                # Offered with the rest of the page once the bed has reported
                # Bluetooth audio: the key toggles, so a change needs the state.
                available_fn=lambda c: (
                    isinstance(c, DreamSenseController)
                    and c.controller_button_available("dreamsense_vibration")
                    and c._reported_music_bluetooth is not None
                ),
                # Off by default, like the page's other music controls.
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        result = []
        if self._has_sync_pair:
            result.append(
                ControllerSwitchSpec(
                    "dreamsense_sync",
                    "synchronization",
                    _sync,
                    SYNC,
                    assumed_state=True,
                    # A setting, as on the other beds with Sync on and Sync off.
                    entity_registry_enabled_default=False,
                )
            )
        if self.profile.split:
            result.append(
                ControllerSwitchSpec(
                    "dreamsense_split",
                    "dreamsense_split",
                    _split,
                    SPLIT,
                    assumed_state=True,
                    available_fn=lambda c: (
                        isinstance(c, DreamSenseController) and c.command_side is None
                    ),
                )
            )
        return tuple(result)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.profile.side:
            return ()
        return (
            ControllerSelectSpec(
                "dreamsense_selected_side",
                "dreamsense_selected_side",
                SELECTED_SIDE,
                (SIDE_LEFT,) if self._selection.single is True else (SIDE_LEFT, SIDE_RIGHT),
                _side_select,
                local_select_fn=self.select_side,
            ),
        )

    def select_side(self, value: str) -> None:
        if value not in (SIDE_LEFT, SIDE_RIGHT) or not self.profile.side:
            raise invalid("dreamsense_side")
        if self._selection.single is True and value == SIDE_RIGHT:
            raise invalid("dreamsense_side")
        self._selection.side = value
        self.forward_controller_state_updates(SELECTED_SIDE(value))

    @property
    def supports_massage_timer(self) -> bool:
        return any("MinuteTimer" in a.action for a in self.profile.controls)

    @property
    def massage_timer_options(self) -> list[int]:
        return [
            n
            for n in (10, 20, 30)
            if any(a.action == f"Massage{n}MinuteTimer" for a in self.profile.controls)
        ]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options:
            raise invalid("dreamsense_action")
        await self.press(f"Massage{minutes}MinuteTimer", updates=(MASSAGE_TIMER_MINUTES(minutes),))

    @property
    def _has_light(self) -> bool:
        return self.profile.light and "light" in self._known | self._receive.capabilities

    @property
    def supports_light_timer(self) -> bool:
        return self._blue_light and self._has_light

    @property
    def light_timer_options(self) -> list[str]:
        if not self.supports_light_timer:
            return []
        return [timer.option for timer in BLUE_LIGHT_TIMERS]

    async def set_light_timer(self, timer_option: str) -> None:
        timer = next((t for t in BLUE_LIGHT_TIMERS if t.option == timer_option), None)
        if timer is None or not self._blue_light:
            raise invalid("dreamsense_action")
        await self.light_settings(seconds=timer.seconds)

    def _light_wire(self, seconds: int) -> tuple[int, str | None]:
        """What a duration sends, and Blue's slider stop it is, if any."""
        if type(seconds) is int:
            if self._blue_light:
                for timer in BLUE_LIGHT_TIMERS:
                    if timer.seconds == seconds:
                        return timer.wire, timer.option
            # Seconds as given: the slider's range, and on Blue the action's older one.
            if 0 <= seconds <= self._light_seconds_max:
                return seconds, None
        raise invalid("dreamsense_action")

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self._blue_light or not self._has_light:
            return ()
        return (
            ControllerNumberSpec(
                "dreamsense_light_seconds",
                "dreamsense_light_seconds",
                LIGHT_SECONDS,
                0,
                self._light_seconds_max,
                1,
                _light_time,
                "s",
                card=CARD_LIGHTING,
            ),
        )

    def validate_light(
        self, color: tuple[int, int, int] | None = None, seconds: int | None = None
    ) -> None:
        self._physical()
        if not self.profile.light or color is None and seconds is None:
            raise invalid("dreamsense_action")
        if color is not None and (
            len(color) != 3 or any(type(n) is not int or not 0 <= n <= 255 for n in color)
        ):
            raise invalid("dreamsense_action")
        if seconds is not None:
            self._light_wire(seconds)

    async def light_settings(
        self, *, color: tuple[int, int, int] | None = None, seconds: int | None = None
    ) -> None:
        self.validate_light(color, seconds)
        if not self._gate("light"):
            raise invalid("dreamsense_capability")
        with self._transaction():
            if seconds is not None:
                wire, option = self._light_wire(seconds)
                # On Blue a duration between the slider's stops is none of its options.
                state = (
                    LIGHT_TIMER_OPTION(option)
                    if self._blue_light or option is not None
                    else LIGHT_SECONDS(seconds)
                )
                with self.sent_state(state):
                    await self._send(p.light_seconds(wire), self._coordinator.cancel_command)
            if color is not None:
                with self.sent_state(*self._light_color_updates(color)):
                    await self._send(codec.rgb(*color), self._coordinator.cancel_command)

    def _light_color_updates(self, color: tuple[int, int, int]) -> tuple[StateUpdate, ...]:
        return (UNDER_BED_LIGHTS_RGB(color),)

    async def close_light(self) -> None:
        self._physical()
        if not self._has_light_close or not self._gate("light"):
            raise invalid("dreamsense_capability")
        with self._transaction() as session:
            await self._send(
                self.profile.frame(LIGHT_CLOSE_CODE, single=session.single),
                self._coordinator.cancel_command,
            )

    async def _require_music(self) -> None:
        if self.profile.vibration and not self._gate("music"):
            with suppress(TimeoutError):
                await asyncio.wait_for(self._music_reply.wait(), MUSIC_REPLY_WAIT_S)
        if not self._gate("music"):
            raise invalid("dreamsense_capability")

    async def vibration(self) -> None:
        self._physical()
        await self._require_music()
        with self._transaction() as session:
            await self._send(
                self.profile.frame(0xD6, single=session.single), self._coordinator.cancel_command
            )

    async def music(self, key: str) -> None:
        """Send one of the music page's speaker controls, as its callbacks do."""
        self._physical()
        if key not in self._music_page:
            raise invalid("dreamsense_capability")
        await self._require_music()
        opcode = self._music_page[key][1]
        loop = asyncio.get_running_loop()
        with self._transaction() as session:
            cancel = self._coordinator.cancel_command
            if opcode == MUSIC_SOURCE:
                now = loop.time()
                if now < self._music_source_after:
                    return
                self._music_source_after = now + MUSIC_SOURCE_GUARD_S
                # The page turns Bluetooth audio on before it switches the source.
                if not self._selection.music_bluetooth:

                    def bluetooth_off() -> None:
                        # A report since the press shows it on: the key would turn it off.
                        if self._selection.music_bluetooth:
                            raise _AlreadyThere

                    attempt, show = self._music_bluetooth_sent(True)
                    with suppress(_AlreadyThere), delivered(show):
                        await self._send(
                            self.profile.frame(MUSIC_BLUETOOTH, single=session.single),
                            cancel,
                            validate=bluetooth_off,
                            on_attempt=attempt,
                        )
                await asyncio.sleep(max(0.0, now + MUSIC_SOURCE_DELAY_S - loop.time()))
            elif opcode == MUSIC_BLUETOOTH:
                attempt, show = self._music_bluetooth_sent(not self._selection.music_bluetooth)
                with delivered(show):
                    await self._send(
                        self.profile.frame(opcode, single=session.single), cancel, on_attempt=attempt
                    )
                return
            await self._send(self.profile.frame(opcode, single=session.single), cancel)

    async def set_music_bluetooth(self, on: bool) -> None:
        """The page's Bluetooth audio key toggles, so it is sent only to change the state."""
        self._physical()
        await self._require_music()
        if self._reported_music_bluetooth is None:
            raise invalid("dreamsense_music_bluetooth_unknown")
        if self._selection.music_bluetooth is on:
            return

        def check() -> None:
            # A report since the request already shows the requested state.
            if self._selection.music_bluetooth is on:
                raise _AlreadyThere

        attempt, show = self._music_bluetooth_sent(on)
        with self._transaction() as session, suppress(_AlreadyThere), delivered(show):
            await self._send(
                self.profile.frame(MUSIC_BLUETOOTH, single=session.single),
                self._coordinator.cancel_command,
                validate=check,
                on_attempt=attempt,
            )

    @property
    def _reported_music_bluetooth(self) -> bool | None:
        """Bluetooth audio as the bed reported it, or None before its first report."""
        selection = self._selection
        return selection.music_bluetooth if selection.music_bluetooth_reports else None

    def _music_bluetooth_sent(
        self, enabled: bool
    ) -> tuple[Callable[[], None], Callable[[Delivery], None]]:
        """Mark the Bluetooth key's submission, then show ``enabled`` once it was sent.

        A report after the submission wins.
        """
        # Shared with a replacement controller, so its reports count too.
        selection = self._selection
        reports: int | None = None

        def attempt() -> None:
            nonlocal reports
            reports = selection.music_bluetooth_reports

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and reports == selection.music_bluetooth_reports:
                selection.music_bluetooth = enabled
                # A toggle from a reported state; one from an assumed state stays a guess.
                if selection.music_bluetooth_reports:
                    self.forward_controller_state_updates(BLUETOOTH_MUSIC(enabled))

        return attempt, show

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.clock

    async def _clock(self, *, own: bool = True) -> None:
        frames = codec.time_sync(dt_util.now(), build=codec.record_20_len)
        for i, frame in enumerate(frames):
            await self._send(frame, self._coordinator.cancel_command if own else None, own=own)
            if i + 1 < len(frames):
                try:
                    await self._wait(self._tick_ms, self._coordinator.cancel_command if own else None)
                except asyncio.CancelledError:
                    if own:
                        note_frame_skipped()
                    raise

    async def sync_clock(self) -> None:
        self._physical()
        if not self.supports_clock_sync:
            raise invalid("dreamsense_action")
        with self._transaction():
            await self._clock()

    @property
    def _allocates_repeat_alarms(self) -> bool:
        return self._coordinator.bed_type == BED_TYPE_DREAMSENSE and self.profile.repeat

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.profile.clock or not self.profile.alarm or self.command_side is not None:
            return None
        return AlarmCapability(
            wake_actions=tuple(ALARM_NAMES[k] for k in self.profile.alarm),
            weekdays=self.profile.repeat,
            live_check=True,
            live_slots=self.profile.repeat,
            requires_wake_action=True,
            requires_slot=self.profile.repeat and not self._allocates_repeat_alarms,
            confirm_actions=frozenset(
                ALARM_NAMES[k] for k in self.profile.alarm if k.startswith("Memory")
            ),
        )

    def _alarm_code(self, alarm: AlarmRequest) -> int:
        result = next(
            (
                code
                for key, code in self.profile.alarm.items()
                if ALARM_NAMES[key] == alarm.wake_action
            ),
            None,
        )
        if alarm.enabled and result is None:
            raise invalid("dreamsense_action")
        return result or 0

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._physical()
        if self.alarm_capability is None or alarm.weekdays and not self.profile.repeat:
            raise invalid("dreamsense_action")
        if self.profile.repeat and not alarm.slot_provided and not alarm.enabled:
            raise invalid("alarm_slot_required", device_name=self._coordinator.name)
        self._alarm_code(alarm)
        if (
            not 0 <= alarm.hour <= 23
            or not 0 <= alarm.minute <= 59
            or any(type(day) is not int or not 0 <= day <= 6 for day in alarm.weekdays)
        ):
            raise invalid("dreamsense_action")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if not self._gate("clock"):
            raise invalid("dreamsense_capability")
        if self.profile.repeat:
            if self._allocates_repeat_alarms and not alarm.slot_provided:
                session = self._live()
                if not self._receive.alarm_list_read:
                    # The app adds from its alarm page, which has read the list.
                    with self._transaction():
                        await self._request_alarm_list(own=False)
                        await alarm_list_settled(
                            lambda: self._receive.alarm_revision, self._coordinator.cancel_command
                        )
                        self._live()
                    self._receive.alarm_list_read = True
                number = next_repeat_alarm_slot(self._receive.occupied_alarm_slots)
                if number is None:
                    raise invalid("richmat_repeat_alarm_full")
                self._alarm_allocation = (session, number, self._receive.alarm_revision)
                return
            await self.query_alarms(own=False, number=alarm.slot)
            if alarm.slot not in self._receive.alarms:
                raise invalid("dreamsense_alarm_record")

    async def _request_alarm_list(self, *, own: bool) -> None:
        def begin() -> None:
            self._alarm_event.clear()
            self._alarm_allocation = None
            self._receive.alarms.clear()
            self._receive.alarm_record_revisions.clear()
            self._receive.alarm_revision += 1

        if not await self._send(
            p.alarm_list(), self._coordinator.cancel_command, own=own, on_attempt=begin,
        ):
            raise asyncio.CancelledError

    async def query_alarms(self, *, own: bool = True, number: int | None = None) -> None:
        self._physical()
        if not self.profile.repeat or not self._gate("clock"):
            raise invalid("dreamsense_capability")
        with self._transaction():
            await self._request_alarm_list(own=own)
            try:
                async with asyncio.timeout(ALARM_LIST_TIMEOUT_MS / 1000):
                    while (
                        not self._receive.alarms if number is None
                        else number not in self._receive.alarms
                    ):
                        await cancellable(
                            self._alarm_event.wait(), self._coordinator.cancel_command
                        )
                        self._alarm_event.clear()
                        self._live()
            except TimeoutError as err:
                raise invalid("dreamsense_alarm_list") from err
            self._live()

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if self._allocates_repeat_alarms and not alarm.slot_provided:
            if self._alarm_allocation is not None:
                session, slot, revision = self._alarm_allocation
                if self._current(session) and self._receive.alarm_revision == revision:
                    return slot, revision
            return None
        return (
            (alarm.slot, self._receive.alarm_record_revisions[alarm.slot])
            if alarm.slot in self._receive.alarms
            else None
        )

    def _repeat_alarm_add(self, alarm: AlarmRequest, number: int) -> bytes:
        mask = 1 | sum(1 << (7 - day) for day in set(alarm.weekdays))
        return p.alarm_add(number, alarm.hour, alarm.minute, self._alarm_code(alarm), mask)

    def _repeat_alarm_update(self, alarm: AlarmRequest, previous: Alarm) -> bytes:
        if alarm.enabled:
            return self._repeat_alarm_add(alarm, previous.number)
        return p.alarm_add(
            previous.number, previous.hour, previous.minute, previous.mode,
            previous.repeat & 0xFE, previous.reserved,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if not self._gate("clock"):
            raise invalid("dreamsense_capability")
        with self._transaction() as session:
            if self.profile.repeat:
                await self._save_repeat_alarm(alarm, session)
                return
            frames = codec.countdown(
                alarm.minutes_until(dt_util.now()) if alarm.enabled else 0,
                self._alarm_code(alarm) if alarm.enabled else 0,
            )
            for i, frame in enumerate(frames):
                await self._send(frame, self._coordinator.cancel_command)
                if i + 1 < len(frames):
                    try:
                        await self._wait(self._tick_ms, self._coordinator.cancel_command)
                    except asyncio.CancelledError:
                        note_frame_skipped()
                        raise

    async def _save_repeat_alarm(self, alarm: AlarmRequest, session: Session) -> None:
        identity = self.alarm_record_identity(alarm)
        if identity is None or alarm.record_identity is not None and identity != alarm.record_identity:
            raise invalid("dreamsense_alarm_record")
        number = identity[0]
        adding = self._allocates_repeat_alarms and not alarm.slot_provided

        def admit() -> None:
            if self.alarm_record_identity(alarm) != identity:
                raise invalid("dreamsense_alarm_record")

        def reserve() -> None:
            self._receive.alarm_revision += 1
            self._receive.occupied_alarm_slots[number] = self._receive.alarm_revision

        frame = (
            self._repeat_alarm_add(alarm, number)
            if adding
            else self._repeat_alarm_update(alarm, self._receive.alarms[number])
        )
        cancel = self._coordinator.cancel_command
        with delivered(partial(self._retire_alarms, session)):
            sent = await self._send(frame, cancel, validate=admit, on_attempt=reserve if adding else None)
        if sent and self._allocates_repeat_alarms:
            await self._wait(ALARM_REFRESH_MS, cancel)
            await self._request_alarm_list(own=False)

    def _retire_alarms(self, session: Session, delivery: Delivery) -> None:
        if self._current(session) and self.profile.repeat and delivery is not Delivery.NONE:
            # A modifying command is not a readback, including on interruption.
            self._receive.alarms.clear()
            self._receive.alarm_record_revisions.clear()
            self._receive.alarm_revision += 1
            self._alarm_allocation = None
            self.forward_controller_state_updates(ALARMS({}))

    def validate_record(
        self, number: int, identity: tuple[int, int] | None = None
    ) -> tuple[int, int]:
        self._physical()
        self._live()
        if not self.profile.repeat or not self._gate("clock") or number not in self._receive.alarms:
            raise invalid("dreamsense_alarm_record")
        current = (number, self._receive.alarm_record_revisions[number])
        if identity is not None and identity != current:
            raise invalid("dreamsense_alarm_record")
        return current

    async def delete_alarm(self, number: int, identity: tuple[int, int]) -> None:
        self.validate_record(number, identity)
        observed = self._receive.occupied_alarm_slots.get(number)
        with self._transaction() as session, delivered(partial(self._retire_alarms, session)):
            sent = await self._send(
                p.alarm_delete(number),
                self._coordinator.cancel_command,
                validate=partial(self.validate_record, number, identity),
            )
            if (
                sent and self._allocates_repeat_alarms and self._current(session)
                and self._receive.occupied_alarm_slots.get(number) == observed
            ):
                self._receive.occupied_alarm_slots.pop(number, None)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "dreamsense_alarm_ack",
                "dreamsense_alarm_ack",
                ACK,
                "mdi:alarm",
                attribute_keys=(ALARMS,),
            ),
        )

    async def move_head_up(self) -> None:
        await self.press("HeadUp")

    async def move_head_down(self) -> None:
        await self.press("HeadDown")

    move_back_up = move_head_up
    move_back_down = move_head_down
    async def move_back_stop(self) -> None:
        """A class that extends Stop extends this one too."""
        await self.stop_all()

    move_head_stop = move_legs_stop = move_feet_stop = move_back_stop

    async def move_feet_up(self) -> None:
        await self.press("FootUp")

    async def move_feet_down(self) -> None:
        await self.press("FootDown")

    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def preset_flat(self) -> None:
        await self.press("MotorReset")

    async def preset_memory(self, memory_num: int) -> None:
        await self.press(f"MemoryPosition{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        await self.press(f"MemoryPosition{memory_num}", save=True)


async def _close_light(controller: BedController) -> None:
    await require_controller(controller, DreamSenseController).close_light()


async def _vibration(controller: BedController) -> None:
    await require_controller(controller, DreamSenseController).vibration()


async def _music(controller: BedController, key: str) -> None:
    await require_controller(controller, DreamSenseController).music(key)


async def _music_bluetooth(controller: BedController, on: bool) -> None:
    await require_controller(controller, DreamSenseController).set_music_bluetooth(on)


async def _sync(controller: BedController, enabled: bool) -> None:
    ctrl = require_controller(controller, DreamSenseController)
    await ctrl.press("SyncOn" if enabled else "SyncOff", updates=(SYNC(enabled),))


async def _split(controller: BedController, enabled: bool) -> None:
    ctrl = require_controller(controller, DreamSenseController)
    ctrl._physical()
    if not ctrl.profile.split:
        raise invalid("dreamsense_action")
    with ctrl._transaction(), ctrl.sent_state(SPLIT(enabled)):
        await ctrl._send(p.split_mode(0 if enabled else 2), ctrl._coordinator.cancel_command)


async def _side_select(controller: BedController, value: str) -> None:
    require_controller(controller, DreamSenseController).select_side(value)


async def _light_time(controller: BedController, value: float) -> None:
    if not float(value).is_integer():
        raise invalid("dreamsense_action")
    await require_controller(controller, DreamSenseController).light_settings(seconds=int(value))


async def _refresh_alarms(controller: BedController) -> None:
    await require_controller(controller, DreamSenseController).query_alarms()
