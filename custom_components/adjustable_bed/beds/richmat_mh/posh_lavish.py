"""Posh+ Lavish policies over the Richmat MH session and wizard catalog."""

from dataclasses import replace
from typing import TYPE_CHECKING, Final

from ...alarm import AlarmCapability
from ...errors import invalid
from ..catalog_buttons import Kind, catalog_button
from . import protocol
from .app_controller import LAST_REPLY, RichmatMHAppController
from .controller import (
    FACTORY_RESET_CODE,
    WAIST_ALARM_KEYS,
    WAIST_FIELDS,
    WAIST_MODE_KEY,
    Control,
    _invoke,
    _waist_setting_key,
)

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..entity_specs import ControllerButtonSpec, ControllerSelectSpec, ControllerStateSensorSpec
    from .controller import Tap

_WAIST_CANCEL_PREFIX: Final = "posh_lavish_cancel_waist_alarm_"
_WAIST_SELECT_KEYS: Final = (
    WAIST_MODE_KEY,
    *(_waist_setting_key(side, field) for side in protocol.WAIST_SIDES for field in WAIST_FIELDS),
)


class PoshLavishController(RichmatMHAppController):
    """Apply only the choices and receiver gates this app's wizard establishes."""

    waist_mattress = True
    subscribe_all_matches = True
    preserve_gesture_mode = True
    excluded_init_frames = (protocol.TX_SPEECH,)

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        app: str,
        protocol_variant: str | None = None,
    ) -> None:
        super().__init__(coordinator, app=app, protocol_variant=protocol_variant)
        self._classifier.report_waist_off = True
        self._group_type = next(iter(self.motor_groups), None)
        if self._group_type != "GROUP_SPLIT":
            self._transmit_mode = 0

    @property
    def _write_with_response(self) -> bool:
        # The legacy Android writer keeps the discovered characteristic's default.
        return self._write_char is None or "write-without-response" not in self._write_char.properties

    def validate_transmit_mode(self, option: str) -> None:
        super().validate_transmit_mode(option)
        if self._group_type != "GROUP_SPLIT" and option != "0":
            raise invalid(
                "feature_not_supported",
                device_name=self._coordinator.name,
                feature="a different transmit mode on this layout",
            )

    def _alarm_page(self) -> bool:
        return bool(self._dev.get("alarm")) and super()._alarm_page()

    def _light_page(self) -> None:
        return None  # The named legacy layouts only establish their light toggle.

    @property
    def motor_mode_options(self) -> tuple[str, ...]:
        return ()  # BT2000's split picker changes the legacy mode byte.

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._alarm_page():
            return None
        bed_alarm = super().alarm_capability
        assert bed_alarm is not None
        # The waist alarm cancel is proven. Its scheduling fields are unresolved.
        return replace(bed_alarm, mattress_sides=(), weekdays=False, massage_intensities=0)

    @property
    def supports_richmat_mh_waist_alarm(self) -> bool:
        return False

    async def cancel_waist_alarm(self, side: str) -> None:
        if not self._waist:
            raise invalid(
                "feature_not_supported", device_name=self._coordinator.name, feature="the waist mattress",
            )
        await self._dispatch(protocol.waist_frame(protocol.WAIST_ALARM, protocol.WAIST_SIDES[side][3]))

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    def validate_control(self, code: int, *, remote_long: bool = False) -> Control:
        control = super().validate_control(code, remote_long=remote_long)
        # Destructive controls are admitted by their confirmed button or the
        # shared memory program action. Generic named presses cannot save/reset.
        if control.kind == "save" or code == FACTORY_RESET_CODE:
            raise invalid("confirmation_required", action="save or reset a bed position")
        return control

    def _taps(self) -> tuple[Tap, ...]:
        # BT2500 labels 5D as All off. Keep that app's label and byte together.
        return tuple(
            replace(tap, name="Massage all off", clear=True)
            if tap.code == 0x5D else tap
            for tap in super()._taps()
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = [
            replace(spec, enforce_confirmation=True)
            if spec.requires_confirmation else spec
            for spec in super().controller_button_specs
        ]
        if self._waist:
            for side in protocol.WAIST_SIDES:
                spec = catalog_button(
                    f"{_WAIST_CANCEL_PREFIX}{side}",
                    "Cancel mattress alarm" if side == "both" else f"Cancel {side} mattress alarm",
                    lambda ctrl, side=side: _invoke(ctrl, "cancel_waist_alarm", side),
                    kind=Kind.EXTRA,
                )
                if spec is not None:
                    specs.append(spec)
        return tuple(specs)

    def controller_button_available(self, key: str) -> bool:
        if key.startswith(_WAIST_CANCEL_PREFIX):
            return self._waist
        return super().controller_button_available(key)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            replace(spec, available_fn=lambda ctrl: isinstance(ctrl, PoshLavishController) and ctrl._waist)
            if spec.state_key in _WAIST_SELECT_KEYS else spec
            for spec in super().controller_select_specs
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        hidden = {LAST_REPLY, *WAIST_ALARM_KEYS.values()}
        return tuple(spec for spec in super().controller_state_sensor_specs if spec.key not in hidden)

    async def _run_session_setup(self) -> None:
        waist_was_available = self._waist
        await super()._run_session_setup()
        self._refresh_waist_selects(waist_was_available)

    def _refresh_waist_selects(self, was_available: bool) -> None:
        if was_available != self._waist:
            self.forward_controller_state_updates(*(key(None) for key in _WAIST_SELECT_KEYS))

    def _apply(self, event: protocol.Event) -> None:
        if event.kind in ("waist_init", "waist_off"):
            available = event.kind == "waist_init"
            if self._pending is not None:
                self._pending.waist = available
            else:
                waist_was_available = self._waist
                self._waist = available
                self._refresh_waist_selects(waist_was_available)
                self._persist_snapshot()
        elif event.kind == "version" and self._pending is None:
            self._version = "0001"
            self._persist_snapshot()
        elif event.kind == "init" and self._pending is None:
            if self._version == "0001":
                # A late VER1 report still lets a later receiver event rebuild the page.
                self._call_page = True
                self._persist_snapshot()
            elif event.data == protocol.RX_ALARM:
                # The countdown alarm reply can arrive after startup or on demand.
                self._dev["alarm"] = True
                self._persist_snapshot()
        else:
            super()._apply(event)
