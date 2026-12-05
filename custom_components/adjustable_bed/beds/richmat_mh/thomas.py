"""Thomas Cole Sleep on one explicitly selected Richmat receiver."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from contextvars import Context
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...bluetooth_transport import client_uses_hci_management
from ...codec import richmat as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles import richmat_thomas as app
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..entity_specs import ControllerButtonSpec
from . import protocol as wire
from .controller import (
    ALARM_STATUS_KEY,
    INTENSITY_KEYS,
    SNORE_KEY,
    SNORE_OFF,
    VER0,
    VER1,
    Control,
    Features,
    Model,
    RichmatMhController,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

VER2: Final = "0002"
INIT: Final = {
    VER0: (*wire.INIT_VER0, app.MUSIC_QUERY),
    VER1: (*wire.INIT_VER1, app.MUSIC_QUERY),
    VER2: wire.INIT_VER2,
}
_WRITE_TIMEOUT: Final = 5.0
_VERSION_HEADER: Final = bytes.fromhex(wire.RX_VERSION_HEAD)
_LOGGER = logging.getLogger(__name__)
_NO_FEATURES: Final = Features(
    led=False,
    btn_led=False,
    aroma=False,
    snore=False,
    music=False,
    sleep=False,
    sleep_type=None,
    speech=False,
    smart_set_lock=False,
    smart_light_lock=False,
    new_alarm=False,
    alarm=(),
    snore_list=(),
    alarm_call=(),
    angles=(),
    intensity=(),
    motor_modes=(),
    call=False,
)
_MOTOR_LABELS: Final = {
    "HEAD": "Head",
    "FOOT": "Foot",
    "HEAD_FOOT_BOTH": "Head and foot",
    "PILLOW": "Pillow",
    "LUMBAR": "Lumbar",
    "MOTOR5": "Lumbar2",
}


def load_model(model_id: str) -> Model | None:
    layout = app.LAYOUTS.get(model_id)
    if layout is None:
        return None
    route = "D" if layout.angles else "L"
    controls = [
        Control(route, direction, "motor", group, _MOTOR_LABELS[group], code, app.KEEP_MS)
        for group, up, down in layout.motors
        for direction, code in (("up", up), ("down", down))
    ]
    if layout.flat is not None:
        controls.append(Control(route, "press", "motor_btn", "FLAT", "Flat", layout.flat, 0))
    memories = [(f"Memory {slot}", pair) for slot, pair in enumerate(layout.memory, start=1)]
    memories.extend((label, (recall, save)) for label, recall, save in layout.presets)
    controls.extend(
        Control(route, kind, "memory", label, label, code, 0)
        for label, (recall, save) in memories
        for kind, code in (("recall", recall), ("save", save))
    )
    controls.extend(
        Control(route, "press", "massage", label, label, code, 0) for label, code in layout.massage
    )
    if layout.light is not None:
        controls.append(
            Control(route, "press", "motor_btn", "UBL", "Under-bed light", layout.light, 0)
        )
    return Model(
        app.APP,
        model_id,
        tuple(controls),
        _NO_FEATURES._replace(
            btn_led=layout.color_page,
            alarm=layout.alarm if route == "L" else (),
            alarm_call=(("Memory 1", 0x2E),) if route == "D" else (),
            snore=layout.snore,
        ),
    )


async def _reject_unconfirmed_reset(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _confirmed_reset(controller: BedController) -> None:
    await require_controller(controller, ThomasController).layout_action("factory_reset")


async def _synchronize(controller: BedController) -> None:
    await require_controller(controller, ThomasController).layout_action("synchronize")


async def _toggle_child_lock(controller: BedController) -> None:
    await require_controller(controller, ThomasController).toggle_child_lock()


async def _raise_head_and_foot(controller: BedController) -> None:
    await require_controller(controller, ThomasController).raise_head_and_foot()


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    response: bool
    classifier: wire.Classifier = field(
        default_factory=lambda: wire.Classifier(
            "legacy",
            report_waist_off=True,
        )
    )
    version: str = VER0
    version_fragment: bytes = b""
    extended_fragment: bytes = b""
    initializing: bool = True
    startup_task: asyncio.Task[None] | None = None
    subscribed: bool = False
    ready: bool = False
    waist_probe_sent: bool = False
    waist: bool = False
    dev: dict[str, bool] = field(default_factory=dict)
    angle_max: dict[int, int] = field(default_factory=dict)

    @property
    def version_pending(self) -> bool:
        return len(self.version_fragment) >= 2


def _roles(client: BleakClient) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Resolve the app's first known service as a complete, unambiguous tuple."""
    table = client.services
    services = tuple(table)
    for service_uuid, write_uuid, notify_uuid in wire.GATT_MAPS:
        matched = [service for service in services if service.uuid.lower() == service_uuid]
        if not matched:
            continue
        if len(matched) != 1:
            break
        writers = [char for char in matched[0].characteristics if char.uuid.lower() == write_uuid]
        notifiers = [
            char for char in matched[0].characteristics if char.uuid.lower() == notify_uuid
        ]
        if len(writers) != 1 or len(notifiers) != 1:
            break
        writer, notifier = writers[0], notifiers[0]
        if (
            {"write", "write-without-response"}.intersection(writer.properties)
            and {"notify", "indicate"}.intersection(notifier.properties)
            and table.get_characteristic(writer.handle) is writer
            and table.get_characteristic(notifier.handle) is notifier
        ):
            return writer, notifier
        break
    raise BedNotConnectedError("richmat_thomas_gatt")


class _StartupBranchChanged(Exception):
    """A firmware reply replaced the current startup branch."""


class ThomasController(RichmatMhController):
    """Legacy and Idea bed gestures on the explicitly selected link."""

    _app_groups = {app.APP: "legacy"}

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, protocol_variant: str | None
    ) -> None:
        super().__init__(coordinator, app=app.APP, protocol_variant=protocol_variant)
        self._link: _Link | None = None
        self._address = coordinator.address.casefold()
        if self._stored_snapshot.get("app") != app.APP:
            self._stored_snapshot.clear()
            self._version = VER0
            self._waist = False
            self._dev.clear()
            self._detection = self._call_page = False
        stored_mode = self._stored_snapshot.get("transmit_mode")
        self._transmit_mode = stored_mode if type(stored_mode) is int and stored_mode in (0, 1, 2) else 0

    def set_transmit_mode(self, option: str) -> None:
        """Set the mode for later ordinary key gestures on this receiver."""
        if option not in ("0", "1", "2") or not (self._layout and self._layout.motors):
            raise invalid("richmat_thomas_control")
        self._transmit_mode = int(option)
        self._persist_snapshot()

    def capability_snapshot(self) -> dict[str, object] | None:
        snapshot = super().capability_snapshot()
        if snapshot is None:
            return None
        snapshot["app"] = app.APP
        if self._transmit_mode:
            snapshot["transmit_mode"] = self._transmit_mode
        if self.route == "D":
            snapshot["angle_max"] = {str(axis): high for axis, _, _, high, _ in self._angles()}
        return snapshot

    @property
    def supports_motor_control(self) -> bool:
        return bool(self._axes())

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def _lock_code(self) -> int | None:
        layout = self._layout
        return layout.child_lock if layout is not None and self.route == "L" else None

    @property
    def _layout(self) -> app.Layout | None:
        return app.LAYOUTS[self.model.model_id] if self.model is not None else None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = super().controller_button_specs
        layout = self._layout
        if layout is None:
            return specs
        if self.route == "D" and layout.combined_up is not None:
            return (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_combined_up",
                    "Raise head and foot",
                    _raise_head_and_foot,
                    translation_key="richmat_thomas_combined_up",
                    icon="mdi:arrow-up",
                ),
            )
        if self.route != "L":
            return specs
        if layout.synchronize is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_synchronize", "Synchronize", _synchronize,
                    translation_key="richmat_thomas_synchronize", icon="mdi:sync",
                ),
            )
        if layout.factory_reset is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_factory_reset", "Factory reset", _reject_unconfirmed_reset,
                    translation_key="factory_reset", icon="mdi:restart-alert",
                    confirmed_press_fn=_confirmed_reset, requires_confirmation=True,
                    enforce_confirmation=True, combine_sides=False,
                    scheduler_resource="configuration",
                ),
            )
        if layout.child_lock is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_child_lock", "Toggle child lock", _toggle_child_lock,
                    translation_key="richmat_thomas_child_lock", icon="mdi:lock",
                ),
            )
        return specs

    async def layout_action(self, action: Literal["factory_reset", "synchronize"]) -> None:
        layout = self._layout
        code = None if layout is None else layout.factory_reset if action == "factory_reset" else layout.synchronize
        if code is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._run_control(Control("L", "press", "motor_btn", action, action, code, 0), repeat_count=1)

    def _light_page(self) -> Literal["btn_led"] | None:
        f = self._features
        return "btn_led" if self.route == "L" and f and f.btn_led and self._dev.get("led") else None

    def _snore_options(self) -> tuple[str, ...]:
        f = self._features
        return (SNORE_OFF, "anti_snore") if self.route == "L" and f and f.snore else ()

    def _alarm_page(self) -> bool:
        if self.route == "D":
            return bool(self._features and self._features.alarm_call and self._dev.get("alarm"))
        return super()._alarm_page()

    async def raise_head_and_foot(self) -> None:
        layout = self._layout
        if self.route != "D" or layout is None or layout.combined_up is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        control = Control(
            "D", "up", "motor", "HEAD_FOOT_BOTH", "Head and foot", layout.combined_up, app.KEEP_MS
        )
        count, _ = self.motor_pulse_settings()
        await self._run_control(control, repeat_count=count)

    @property
    def supports_explicit_light_off_control(self) -> bool:
        # Keep off routed here across reconnects. The write requires a fresh LED reply.
        return bool(self._layout and self._layout.color_page)

    async def lights_off(self) -> None:
        if not self.supports_explicit_light_off_control:
            await super().lights_off()
            return
        await self._run_control(
            Control(
                "L", "press", "motor_btn", "UBL", "Under-bed light off", wire.BTN_LED_OFF_CODE, 0
            ),
            repeat_count=1,
            page="led",
        )

    async def write_light_timer(self, seconds: int, shown: int) -> None:
        if not 0 <= shown <= 15 or seconds != shown * 60:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await super().write_light_timer(seconds, shown)

    async def toggle_child_lock(self) -> None:
        link = self._ready_link()
        code = self._lock_code
        if code is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._write_on(
            link, wire.control_frame(code, self._transmit_mode), admit=lambda: self._require_branch(link, "L")
        )

    async def stop_all(self) -> None:
        # The coordinator cancels the current gesture, which owns its release.
        # This frame has no verified meaning as a free-standing global STOP.
        note_frame_skipped()

    @property
    def route(self) -> str:
        return {VER0: "L", VER2: "D"}.get(self.version, "C")

    def _supports_version(self, version: str) -> bool:
        layout = self._layout
        return layout is not None and (version == VER1 or bool(layout.angles) == (version == VER2))

    def _angles(self) -> tuple[tuple[int, str, int, int, int], ...]:
        layout = self._layout
        if self.route != "D" or layout is None:
            return ()
        if self._link is not None:
            maxima = self._link.angle_max
        else:
            stored = self._stored_snapshot.get("angle_max")
            maxima = {
                axis: value
                for axis, _, _ in layout.angles
                if isinstance(stored, dict)
                and isinstance(value := stored.get(str(axis)), int)
                and 0 < value <= 0xFF
            }
        return tuple(
            (axis, label, 0, maxima.get(axis, default), 0) for axis, label, default in layout.angles
        )

    def _intensities(self) -> tuple[tuple[str, str | None, int, int], ...]:
        layout = self._layout
        return (
            (("head", "Head", 0, 7), ("foot", "Foot", 0, 7))
            if self.route == "D" and layout is not None and layout.intensity
            else ()
        )

    async def set_angle(self, bits: int, angle: int) -> None:
        link = self._ready_link()
        self._check_motion_backend(link)

        def admit() -> None:
            self._require_branch(link, "D")
            if not any(
                axis == bits and low <= angle <= high for axis, _, low, high, _ in self._angles()
            ):
                note_frame_skipped()
                raise invalid("richmat_thomas_control")

        admit()
        await asyncio.sleep(wire.ANGLE_SEND_DELAY_S)
        # The angle slider sends a self-terminating absolute target once.
        await self._write_on(link, codec.record_20_len(1, 3, 1, (bits, 0, abs(angle))), admit=admit)
        await self.follow_autonomous_move()

    async def _ask_move_feedback(self) -> None:
        link = self._ready_link()
        if self.route == "D":
            await self._write_on(
                link,
                wire.EXTENDED_ANGLE_QUERY,
                admit=lambda: self._require_branch(link, "D"),
                count_write=False,
            )

    async def write_massage_intensity(self, zone: str, value: int) -> None:
        link = self._ready_link()
        spec = next((entry for entry in self._intensities() if entry[0] == zone), None)
        if spec is None or not spec[2] <= value <= spec[3]:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        with self.sent_state(INTENSITY_KEYS[zone](value)):
            await self._write_on(
                link,
                codec.record_20_len(2, 1, 1, (1 if zone == "head" else 2, value)),
                admit=lambda: self._require_branch(link, "D"),
            )

    async def set_snore(self, option: str) -> None:
        link = self._ready_link()
        if option not in self._snore_options():
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        with self.sent_state(SNORE_KEY(option)):
            await self._write_on(
                link,
                wire.snore_frame(0 if option == SNORE_OFF else 0x46, self._transmit_mode),
                admit=lambda: self._require_branch(link, "L"),
            )

    @property
    def supports_clock_sync(self) -> bool:
        return self.route == "D" and self._alarm_page()

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise NotImplementedError("The selected Thomas layout has no clock page")
        link = self._ready_link()
        await self._write_alarm_clock(link)

    async def _write_alarm_clock(self, link: _Link, *, count_write: bool = True) -> None:
        now = dt_util.now()
        for frame in wire.clock_frames(now.hour, now.minute, now.second):
            await self._write_on(
                link,
                frame,
                admit=lambda: self._require_alarm(link, "D"),
                count_write=count_write,
            )

    async def richmat_mh_alarm(
        self,
        *,
        enabled: bool,
        minutes: int,
        position: str | None,
        massage: Sequence[str],
        slot: int | None,
    ) -> None:
        link = self._ready_link()
        route = self.route
        action = self._alarm_request(enabled=enabled, position=position, massage=massage, slot=slot)
        frames = wire.TX_ALARM_CANCEL if action is None else wire.alarm_frames(minutes, action)
        if route == "D":
            await self._write_alarm_clock(link, count_write=False)
        for index, frame in enumerate(frames):
            if index:
                await asyncio.sleep(wire.ALARM_TASK_SLEEP_S)
            await self._write_on(link, frame, admit=lambda: self._require_alarm(link, route))

    def _require_alarm(self, link: _Link, route: str) -> None:
        self._require_branch(link, route)
        if not self._alarm_page() or not link.dev.get("alarm"):
            note_frame_skipped()
            raise invalid("richmat_thomas_control")

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
            and self._coordinator.address.casefold()
            == self._address
            == link.client.address.casefold()
        )

    def _require_current(self, link: _Link) -> None:
        if (
            not self._is_current(link)
            or not link.subscribed
            or link.client.services.get_characteristic(link.writer.handle) is not link.writer
            or link.client.services.get_characteristic(link.notifier.handle) is not link.notifier
        ):
            note_frame_skipped()
            raise BedNotConnectedError

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if self.model is None:
            raise BedNotConnectedError("richmat_thomas_layout")
        if client is None or not client.is_connected or client.address.casefold() != self._address:
            raise BedNotConnectedError("richmat_thomas_gatt")
        self._write_char, notifier = _roles(client)
        self._notify_chars = [notifier]

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self.model is None:
            raise BedNotConnectedError("richmat_thomas_layout")
        async with self.ble_lock:
            if self._link is not None and self._is_current(self._link):
                return
            client = self.client
            if (
                client is None
                or not client.is_connected
                or client.address.casefold() != self._address
            ):
                raise BedNotConnectedError("richmat_thomas_gatt")
            writer, notifier = _roles(client)
            self._write_char, self._notify_chars = writer, [notifier]
            link = self._link = _Link(
                client,
                self._coordinator.connection_generation,
                writer,
                notifier,
                "write-without-response" not in writer.properties,
            )

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if sender is link.notifier and self._is_current(link):
                    self._receive(link, data)

            try:
                await client.start_notify(notifier, receive)
            except BaseException:
                if self._link is link:
                    self.on_disconnect()
                raise
            link.subscribed = True
        try:
            await self._initialize(link)
        except BaseException:
            if self._link is link:
                with suppress(BleakError, OSError):
                    await self.stop_notify()
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if link is None:
            return
        async with self.ble_lock:
            try:
                if self._is_current(link) and link.subscribed:
                    link.subscribed = False
                    await link.client.stop_notify(link.notifier)
            finally:
                if self._link is link:
                    self.on_disconnect()

    def on_disconnect(self) -> None:
        if self._link is not None and self._link.startup_task is not None:
            self._link.startup_task.cancel()
        self._link = None

    def _receive(self, link: _Link, data: bytearray) -> None:
        payload = bytes(data)
        if not payload:
            return
        self.forward_raw_notification(link.notifier.uuid, payload)
        payload = self._receive_version(link, payload)
        if not payload:
            return
        if link.version == VER2 and self._receive_extended(link, payload):
            return
        if payload.startswith((b"\x5e\x1b", b"\x6e")):
            link.classifier.buffer = ""
            link.classifier.rx_type = "INIT"
        for event in link.classifier.feed(payload):
            if event.kind == "init" and link.version in (VER0, VER2):
                self._receive_bed_status(link, event.data)
            elif event.kind == "waist_init" and link.waist_probe_sent and link.version != VER2:
                link.waist = True
                self._apply_waist(wire.parse_waist_init(event.data, match_keys=True))
                if link.ready:
                    self._publish(link)
            elif event.kind == "waist_off" and link.waist:
                link.waist = False
                if link.ready:
                    self._publish(link)
            elif event.kind == "waist" and link.waist:
                self._apply_waist(wire.parse_waist_piece(event.data))

    def _receive_bed_status(self, link: _Link, reply: str) -> None:
        if reply == wire.RX_LED and link.version == VER0:
            link.dev["led"] = True
        elif reply == wire.RX_ALARM or (reply == wire.RX_ALARM_MULTI and link.version == VER0):
            link.dev["alarm"] = True
        elif reply == wire.RX_ALARM_SET_SUCCESS and self._alarm_page():
            self.forward_controller_state_update(ALARM_STATUS_KEY, "set")
        elif (
            reply == wire.RX_ALARM_DEL_SUCCESS and self._alarm_page() and not self._snore_options()
        ):
            # GARM also uses this reply to confirm clearing its anti-snore position.
            self.forward_controller_state_update(ALARM_STATUS_KEY, "cancelled")
        elif reply.startswith(wire.RX_CALLBACK_PREFIX):
            self._apply_snore(reply)
        if link.ready:
            self._publish(link)

    def _receive_extended(self, link: _Link, payload: bytes) -> bool:
        if payload.startswith(b"\x6e\x20"):
            link.extended_fragment = b""
        elif not link.extended_fragment or payload.startswith((b"\x6e", b"\x5e")):
            link.extended_fragment = b""
            return False
        frame = link.extended_fragment + payload
        if len(frame) < 3 or (len(frame) < frame[2] <= 17):
            link.extended_fragment = frame
            return True
        link.extended_fragment = b""
        if len(frame) != frame[2] or len(frame) < 8 or not codec.is_valid(frame):
            return True
        if not self._supports_version(VER2):
            return True
        if frame[3:5] == b"\x01\x03" and len(frame) in (10, 13):
            for offset in range(6, len(frame) - 1, 3):
                self._apply_angle(frame[offset], str(frame[offset + 2]))
        elif frame[3:5] == b"\x01\x05" and len(frame) == 17:
            for offset in (6, 11):
                axis, maximum = frame[offset], frame[offset + 4]
                if axis in (1, 2) and maximum > 0:
                    link.angle_max[axis] = maximum
                    if axis in self._measured_angles:
                        self._apply_angle(axis, self._measured_angles[axis])
            if link.ready:
                self._publish(link)
        elif frame[3:5] == b"\x02\x01" and len(frame) in (9, 11) and self._intensities():
            values = dict(self._intensity)
            for offset in range(6, len(frame) - 1, 2):
                zone = {1: "head", 2: "foot"}.get(frame[offset])
                if zone is not None:
                    value = frame[offset + 1]
                    values[zone] = value if value <= 7 else 1
            self._apply_intensity(values)
        return True

    def _receive_version(self, link: _Link, payload: bytes) -> bytes:
        if payload.startswith(_VERSION_HEADER) or (
            len(payload) >= 2 and _VERSION_HEADER.startswith(payload)
        ):
            candidate = payload
            link.classifier.buffer = ""
        elif link.version_fragment and not payload.startswith((b"\x6e", b"\x5e")):
            candidate = link.version_fragment + payload
        elif not link.version_fragment and _VERSION_HEADER.startswith(payload):
            link.version_fragment = payload
            return b""
        else:
            if not link.version_pending:
                link.version_fragment = b""
            return payload
        if not candidate.startswith(_VERSION_HEADER) and not _VERSION_HEADER.startswith(candidate):
            link.version_fragment = b""
            self._queue_startup(link)
            return candidate
        if len(candidate) < 5:
            link.version_fragment = candidate
            return b""
        link.version_fragment = b""
        version = wire.reported_version(candidate.hex())
        if version is not None and version != link.version:
            link.version = version
            link.ready = False
            link.waist_probe_sent = link.waist = False
            link.dev.clear()
            link.angle_max.clear()
            link.extended_fragment = b""
            self._measured_angles.clear()
            self._publish(link)
        self._queue_startup(link)
        return b""

    def _queue_startup(self, link: _Link) -> None:
        if not link.ready and not link.initializing and self._supports_version(link.version):
            link.initializing = True
            link.startup_task = asyncio.create_task(self._resume_startup(link), context=Context())

    async def _resume_startup(self, link: _Link) -> None:
        async def startup(controller: BedController) -> None:
            if controller is self:
                await self._initialize_branch(link)

        try:
            await self._coordinator.async_execute_controller_query(
                startup,
                preemptible=False,
                run_if=lambda: self._is_current(link),
                preserve_idle_deadline=True,
            )
        except BedNotConnectedError, BleakError, TimeoutError, OSError:
            _LOGGER.debug("Thomas Cole Sleep firmware startup failed", exc_info=True)
        finally:
            link.initializing = False
            link.startup_task = None

    def _publish(self, link: _Link) -> None:
        self._version = link.version
        self._dev = dict(link.dev)
        self._waist = link.waist and link.version in INIT
        self._persist_snapshot()

    async def _initialize(self, link: _Link) -> None:
        try:
            await asyncio.sleep(app.VERSION_PROBE_DELAY)
            await self._write_on(link, wire.TX_VERSION, cancel=asyncio.Event(), count_write=False)
            await asyncio.sleep(app.VERSION_WAIT)
            await self._initialize_branch(link)
        finally:
            link.initializing = False

    async def _initialize_branch(self, link: _Link) -> None:
        while not link.version_pending:
            version = link.version
            frames = INIT.get(version)
            if frames is None or not self._supports_version(version):
                raise BedNotConnectedError("richmat_thomas_version")

            def require_branch(version: str = version) -> None:
                if link.version != version or link.version_pending:
                    raise _StartupBranchChanged

            def mark_waist_probe() -> None:
                link.waist_probe_sent = True

            try:
                for frame in frames:
                    await self._write_on(
                        link,
                        frame,
                        cancel=asyncio.Event(),
                        count_write=False,
                        admit=require_branch,
                        on_submit=mark_waist_probe if frame == wire.TX_WAIST_MATTRESS else None,
                    )
                    await asyncio.sleep(app.INIT_INTERVALS[version])
                require_branch()
            except _StartupBranchChanged:
                continue
            self._require_current(link)
            if not link.waist and self.model is not None and self.model.model_id == app.WAIST_ONLY:
                raise BedNotConnectedError("richmat_thomas_waist")
            if not link.waist and version == VER1:
                raise BedNotConnectedError("richmat_thomas_version")
            link.ready = True
            self._publish(link)
            return

    async def _write_on(
        self,
        link: _Link,
        frame: bytes,
        *,
        cancel: asyncio.Event | None = None,
        count_write: bool = True,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.KEEP_MS,
        admit: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        retry_in_progress: bool = False,
    ) -> None:
        event = cancel if cancel is not None else self._coordinator.cancel_command

        def check() -> None:
            self._require_current(link)
            if admit is not None:
                admit()

        backend = native_bluez_backend(link.client)

        async def write_bluez(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client,
                backend,
                link.writer,
                outbound,
                response=link.response,
                admit=check,
                on_submit=on_submit,
                retry_in_progress=retry_in_progress,
            )

        self._require_current(link)
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            characteristic=link.writer,
            response=link.response,
            expected_client=link.client,
            cancel_event=event,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            wall_clock_pacing=True,
            before_write=check,
            on_submit=on_submit if backend is None else None,
            write_operation=write_bluez if backend is not None else None,
            track_command_write=count_write,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT,
        )

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not link.ready or link.version_pending:
            note_frame_skipped()
            raise BedNotConnectedError
        self._require_current(link)
        return link

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.KEEP_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._ready_link()

        def require_page() -> None:
            if command[:2] == bytes((codec.MATTRESS, wire.WAIST)):
                if link.ready and not link.version_pending and link.version in INIT and link.waist:
                    return
                note_frame_skipped()
                raise invalid("richmat_thomas_waist")
            match command[:2]:
                case b"\x6e\x0b" | b"\x6e\x0c" if self._light_page() and link.dev.get("led"):
                    self._require_branch(link, "L")
                    return
            note_frame_skipped()
            raise invalid("richmat_thomas_control")

        if repeat_count != 1:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._write_on(link, command, cancel=cancel_event, admit=require_page)

    async def tap(self, code: int) -> None:
        control = next((item for item in self._controls() if item.code == code), None)
        if control is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._run_control(control, repeat_count=1)

    def _require_branch(self, link: _Link, route: str) -> None:
        version = {"L": VER0, "D": VER2}.get(route)
        if not link.ready or link.version_pending or link.version != version:
            note_frame_skipped()
            raise invalid("richmat_thomas_version")

    def _check_motion_backend(self, link: _Link) -> None:
        if link.response and client_uses_hci_management(link.client):
            note_frame_skipped()
            raise invalid("richmat_thomas_backend")

    async def _run_control(
        self, control: Control, *, repeat_count: int, page: str | None = None
    ) -> None:
        link = self._ready_link()
        moving = control.area == "motor" or control.kind == "recall" or control.group == "FLAT"
        if moving:
            self._check_motion_backend(link)
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        submitted = False
        mode = self._transmit_mode

        def admit() -> None:
            self._require_branch(link, control.route)
            if page is not None and (not self._light_page() or not link.dev.get(page)):
                note_frame_skipped()
                raise invalid("richmat_thomas_control")
            if cancel.is_set() or (
                context is not None
                and (
                    (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                    or (
                        context.hold_deadline is not None
                        and asyncio.get_running_loop().time() >= context.hold_deadline
                    )
                )
            ):
                note_frame_skipped()
                raise asyncio.CancelledError

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if not self._is_current(link):
                return
            await self._write_on(
                link,
                wire.stop_frame(mode),
                cancel=asyncio.Event(),
                count_write=False,
                retry_in_progress=True,
            )
            if context is not None:
                context.cleanup_stop_sent = True

        try:
            await self._write_on(
                link,
                wire.control_frame(control.code, mode),
                cancel=cancel,
                repeat_count=repeat_count,
                repeat_delay_ms=control.keep_ms or app.KEEP_MS,
                admit=admit,
                on_submit=mark_submitted,
            )
        finally:
            if submitted:
                await self._release_after(wire.STOP_DELAY_S, release)
