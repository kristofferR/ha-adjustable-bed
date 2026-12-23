"""花花卡莎: one numbered layout, and an air mattress page on UZRM."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Final

from ...card import CARD_PRESET_SAVE
from ...profiles import fafacasa as app
from ..catalog_buttons import SAVE_KEY
from ..ruf_richmat.controller import _mattress_alarm_key
from ..ruf_richmat.protocol import NORMAL_SETTINGS
from . import protocol as wire
from .controller import LIGHT_TIMER_KEY
from .rmbed import RMBedController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..entity_specs import ControllerButtonSpec, ControllerNumberSpec

_QUERIES: Final = (
    wire.TX_EXIT_ONE_MIN, wire.TX_ALARM, wire.TX_LED, wire.TX_AROMA, wire.TX_MATTRESS,
)


def _named_save(spec: ControllerButtonSpec, preset: str) -> ControllerButtonSpec:
    """The save button of the key that shows ``preset``, such as "Save movie"."""
    if not preset[:2].isupper():
        preset = preset[0].lower() + preset[1:]
    return replace(
        spec,
        name=f"Save {preset}",
        translation_key=SAVE_KEY,
        translation_placeholders={"preset": preset},
        card=CARD_PRESET_SAVE,
    )


class FafacasaController(RMBedController):
    """RMBed's gestures and mattress page on a bed that is never asked for its version."""

    button_prefix = app.APP
    weekly_models = frozenset[str]()
    waist_mattress = False
    asks_version = False
    init_delay_s = 0
    hold_release_s = app.HOLD_RELEASE_S
    tap_release_s = app.TAP_RELEASE_S

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, variant: str, name: str | None = None
    ) -> None:
        super().__init__(coordinator, app=app.APP, variant=variant, name=name)
        self._normal_selected = (
            self.model is not None and self.model.model_id == app.AIR_MATTRESS
        )
        self._normal_ready = self._normal_selected and bool(
            self._stored_snapshot.get("normal_ready")
        )
        if self._normal_selected:
            # UZRM's alarm page uses the names its keys show.
            self._alarm_options = {**self._alarm_options, **app.UZRM_ALARM_NAMES}
            self._alarm_option_codes = {
                **self._alarm_option_codes,
                **{name: code for code, name in app.UZRM_ALARM_NAMES.items()},
            }

    def _startup_frames(self, version: str) -> tuple[tuple[bytes, ...], float]:
        return _QUERIES, app.QUERY_INTERVAL_S

    def _massage_options(self, zone: str) -> tuple[str, ...]:
        # The alarm takes one massage zone, never both.
        return () if zone == "both" else super()._massage_options(zone)

    @property
    def normal_settings(self) -> dict[str, tuple[int, dict[str, int]]]:
        return NORMAL_SETTINGS

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # The app keeps its light timer on the phone and never sends it.
        return tuple(s for s in super().controller_number_specs if s.key != LIGHT_TIMER_KEY)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        slots = {
            f"program_memory_{slot}": name
            for slot, name in enumerate(self.memory_slot_names, 1)
            if name
        }
        return tuple(
            _named_save(spec, slots[spec.key])
            if spec.key in slots
            else _named_save(spec, (spec.translation_placeholders or {})["preset"])
            if spec.translation_key == SAVE_KEY
            else spec
            for spec in super().controller_button_specs
        )

    async def write_light_timer(self, seconds: int, shown: int) -> None:
        raise NotImplementedError("This app has no light timer")

    def _apply(self, event: wire.Event) -> None:
        if event.kind in ("version", "waist_init", "waist", "waist_off", "extended", "calendar"):
            # Other builds' pages; this app reads none of them.
            return
        super()._apply(event)

    def _normal_reply(self, raw: bytes) -> None:
        super()._normal_reply(raw)
        if self._normal_ready and len(raw) == 8 and raw[2] == 0x0B and raw[5:7] == b"\0\0":
            # The mattress says 00:00 both for midnight and for no wake-up.
            self.forward_controller_state_update(
                _mattress_alarm_key("left" if raw[1] == 1 else "right"), None
            )
