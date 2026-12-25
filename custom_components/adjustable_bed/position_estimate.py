"""Calibrated travel-time position estimates and saved positions (#601).

Beds without position feedback can opt in per motor. The integration times each
movement it starts and turns that time into an estimated percentage of full
travel, using separately calibrated raising and lowering times. Flat is the only
reference. An estimate is trusted only while every movement since the reference
went through the integration and finished as expected:

- ``tracking``: calibrated and referenced, with every move accounted for.
- ``unconfirmed``: an estimate restored after a restart; the user confirms it.
- ``unknown``: a failed or untracked movement, a hardware preset or memory
  recall, a lost connection mid-move, or the user reported using the remote.
- ``not_calibrated``: enabled without both travel times.

The estimator sits above the controller layer. Movement still runs through the
coordinator's scheduler with each protocol's own cadence, cancellation and STOP.
The estimator only wraps the controller command an entry point already sends,
times it and never sends a frame of its own. Wrappers resolve the physical bed
from the controller they are called with, so a paired fan-out updates each side.

Calibration, estimates and saved positions are stored per Bluetooth address,
like app state, so they follow a bed when it is combined into a pair or
separated from one. Each address stores its own part of every saved position.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import math
import time
from collections.abc import Callable, Collection, Coroutine, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any, Final, TypedDict
from uuid import uuid4

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .command_scheduler import (
    Delivery,
    current_command_context,
    delivered,
    fail_on_lost_release,
)
from .const import CONF_SIDE, DOMAIN, SIDE_BOTH
from .errors import failed, invalid
from .pairing import iter_children
from .runtime_data import DomainKey, domain_registry, domain_value, loaded_runtime

if TYPE_CHECKING:
    from .beds.base import BedController
    from .beds.entity_specs import ControllerMotorHoldSpec

type MotorCommand = Callable[[BedController], Coroutine[Any, Any, None]]

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION: Final = 1
_REGISTRY_KEY: Final[DomainKey[dict[str, PositionEstimates]]] = DomainKey("position_estimates")
# Confirmations survive an entry reload, combining and separating, but never a
# restart. Keyed by address, then motor.
_SESSION_KEY: Final[DomainKey[dict[str, dict[str, float]]]] = DomainKey(
    "position_estimate_session"
)
STANDALONE_KEY: Final = "bed"

MIN_TRAVEL_S: Final = 1.0
MAX_TRAVEL_S: Final = 60.0
MIN_MOVE_MS: Final = 100
# "Lower to flat" runs past the calibrated time so a slow run still bottoms out.
LOWER_TO_FLAT_FACTOR: Final = 1.2
LOWER_TO_FLAT_EXTRA_S: Final = 1.0
# A recalled motor further than this from its target did not arrive.
ARRIVAL_TOLERANCE: Final = 2.0
MAX_POSITION_NAME_LENGTH: Final = 40


class EstimateState(StrEnum):
    """How far an estimated motor position can be trusted."""

    TRACKING = "tracking"
    UNCONFIRMED = "unconfirmed"
    UNKNOWN = "unknown"
    NOT_CALIBRATED = "not_calibrated"


class EstimateReason(StrEnum):
    """Why an estimate is not tracking."""

    NOT_REFERENCED = "not_referenced"
    RESTART = "restart"
    FAILED_MOVE = "failed_move"
    UNTRACKED_MOVE = "untracked_move"
    HARDWARE_PRESET = "hardware_preset"
    REMOTE = "remote"
    CONNECTION_LOST = "connection_lost"


def _clamp(value: float) -> float:
    return min(100.0, max(0.0, value))


class StoredMotor(TypedDict, total=False):
    up_s: float | None
    down_s: float | None
    percent: float | None
    reference_at: str | None
    moves_since_reference: int


@dataclass(slots=True)
class MotorEstimate:
    """Calibration and current estimate of one motor."""

    up_s: float | None = None
    down_s: float | None = None
    percent: float | None = None
    confirmed: bool = False
    reason: EstimateReason | None = EstimateReason.NOT_REFERENCED
    reference_at: datetime | None = None
    moves_since_reference: int = 0
    # Bumped by every discontinuous change, so a move that started before a
    # new reference or an invalidation never adds its travel afterwards.
    generation: int = 0

    @property
    def calibrated(self) -> bool:
        return self.up_s is not None and self.down_s is not None

    @property
    def state(self) -> EstimateState:
        if not self.calibrated:
            return EstimateState.NOT_CALIBRATED
        if self.percent is None:
            return EstimateState.UNKNOWN
        return EstimateState.TRACKING if self.confirmed else EstimateState.UNCONFIRMED

    def travel(self, direction: str, seconds: float) -> None:
        """Add a finished movement of ``seconds`` in ``direction``."""
        if self.up_s is None or self.down_s is None or self.percent is None or seconds <= 0:
            return
        full = self.up_s if direction == "up" else self.down_s
        delta = seconds / full * 100
        self.percent = _clamp(self.percent + delta if direction == "up" else self.percent - delta)
        self.moves_since_reference += 1

    def plan(self, target: float) -> tuple[str, float] | None:
        """Return the direction and seconds that move this motor to ``target``."""
        if self.up_s is None or self.down_s is None or self.percent is None:
            return None
        delta = _clamp(target) - self.percent
        if delta == 0:
            return None
        if delta > 0:
            return "up", delta / 100 * self.up_s
        return "down", -delta / 100 * self.down_s

    def invalidate(self, reason: EstimateReason) -> None:
        self.percent = None
        self.confirmed = False
        self.reason = reason
        self.generation += 1

    def set_reference(self, now: datetime) -> None:
        self.percent = 0.0
        self.confirmed = True
        self.reason = None
        self.reference_at = now
        self.moves_since_reference = 0
        self.generation += 1

    def stored(self) -> StoredMotor:
        return {
            "up_s": self.up_s,
            "down_s": self.down_s,
            "percent": self.percent,
            "reference_at": self.reference_at.isoformat() if self.reference_at else None,
            "moves_since_reference": self.moves_since_reference,
        }

    @classmethod
    def restored(cls, stored: Mapping[str, Any]) -> MotorEstimate:
        """Restore a stored motor; a restored estimate is never confirmed."""

        def seconds(value: object) -> float | None:
            if isinstance(value, bool) or not isinstance(value, int | float):
                return None
            return float(value) if MIN_TRAVEL_S <= value <= MAX_TRAVEL_S else None

        percent = stored.get("percent")
        reference = stored.get("reference_at")
        moves = stored.get("moves_since_reference")
        restored_percent = (
            _clamp(float(percent))
            if isinstance(percent, int | float) and not isinstance(percent, bool)
            else None
        )
        return cls(
            up_s=seconds(stored.get("up_s")),
            down_s=seconds(stored.get("down_s")),
            percent=restored_percent,
            confirmed=False,
            reason=(
                EstimateReason.RESTART
                if restored_percent is not None
                else EstimateReason.NOT_REFERENCED
            ),
            reference_at=dt_util.parse_datetime(reference) if isinstance(reference, str) else None,
            moves_since_reference=moves if isinstance(moves, int) and moves >= 0 else 0,
        )


@dataclass(slots=True)
class _Move:
    motors: tuple[str, ...]
    generations: dict[str, int]
    started: float
    failed: bool = False


class BedEstimate:
    """Calibration and estimates of one physical bed, or one side of a pair."""

    def __init__(self, owner: PositionEstimates, address: str, side: str | None) -> None:
        self._owner = owner
        self.address = address
        self.side = side
        self.motors: dict[str, MotorEstimate] = {}
        self._moves: dict[int, _Move] = {}
        self._next_move = 0
        # Bumped per motor by every tracked move, invalidation and reference,
        # calibrated or not, so a caller can tell whether anything touched it.
        self._revision: dict[str, int] = {}
        # Tracked moves that failed, by token.
        self._failed_moves: set[int] = set()

    @property
    def key(self) -> str:
        """Saved positions refer to a bed by this key."""
        return self.side or STANDALONE_KEY

    @property
    def target_side(self) -> str:
        """Side argument for the paired or standalone movement services."""
        return self.side or SIDE_BOTH

    def state(self, motor: str) -> EstimateState:
        estimate = self.motors.get(motor)
        return EstimateState.NOT_CALIBRATED if estimate is None else estimate.state

    @property
    def calibrated_motors(self) -> list[str]:
        return [motor for motor, estimate in self.motors.items() if estimate.calibrated]

    def tracking(self, motors: Iterable[str]) -> bool:
        return all(self.state(motor) is EstimateState.TRACKING for motor in motors)

    def configure(self, calibration: Mapping[str, tuple[float | None, float | None]]) -> None:
        """Replace the enabled motors and their travel times."""
        motors: dict[str, MotorEstimate] = {}
        for motor, (up_s, down_s) in calibration.items():
            estimate = self.motors.get(motor) or MotorEstimate()
            estimate.up_s = up_s
            estimate.down_s = down_s
            motors[motor] = estimate
        self.motors = motors
        self._owner.changed()

    def set_reference(self, motors: Iterable[str] | None = None) -> None:
        """Record that the selected motors are flat now."""
        now = dt_util.utcnow()
        self._bump(self._selected(motors))
        for motor in self._selected(motors):
            if self.motors[motor].calibrated:
                self.motors[motor].set_reference(now)
        self._owner.changed()

    def confirm_unchanged(self) -> None:
        """Trust restored estimates after the user confirms the bed has not moved."""
        for estimate in self.motors.values():
            if estimate.state is EstimateState.UNCONFIRMED:
                estimate.confirmed = True
                estimate.reason = None
        self._owner.changed()

    def invalidate(self, reason: EstimateReason, motors: Iterable[str] | None = None) -> None:
        """Mark the selected motors unknown."""
        selected = self._selected(motors)
        self._bump(selected)
        for motor in selected:
            if self.motors[motor].calibrated:
                self.motors[motor].invalidate(reason)
        if selected:
            _LOGGER.debug("Estimated %s of %s is unknown: %s", selected, self.address, reason)
            self._owner.changed()

    def begin_move(self, motors: tuple[str, ...]) -> int:
        self._next_move += 1
        self._moves[self._next_move] = _Move(
            motors, {motor: self.motors[motor].generation for motor in motors}, _clock()
        )
        self._bump(motors)
        return self._next_move

    def _bump(self, motors: Iterable[str]) -> None:
        for motor in motors:
            self._revision[motor] = self._revision.get(motor, 0) + 1

    @property
    def move_counter(self) -> int:
        """Token of the latest tracked move; later moves have larger tokens."""
        return self._next_move

    def revision(self, motor: str) -> int:
        return self._revision.get(motor, 0)

    def running_move(self, motor: str, *, after: int) -> tuple[int, float] | None:
        """Token and elapsed seconds of a running, unfailed move newer than ``after``."""
        running = [
            (token, move.started)
            for token, move in self._moves.items()
            if token > after and motor in move.motors and not move.failed
        ]
        if not running:
            return None
        token, started = max(running)
        return token, _clock() - started

    def move_failed(self, token: int) -> bool:
        return token in self._failed_moves

    def end_move(self, token: int, direction: str, seconds: float | None) -> None:
        """Apply a finished move, or mark its motors unknown when it failed."""
        move = self._moves.pop(token, None)
        if move is None or move.failed:
            return
        if seconds is None:
            self._failed_moves.add(token)
            self.invalidate(EstimateReason.FAILED_MOVE, move.motors)
            return
        for motor in move.motors:
            estimate = self.motors.get(motor)
            if estimate is not None and estimate.generation == move.generations[motor]:
                estimate.travel(direction, max(0.0, seconds))
        self._owner.changed()

    @property
    def moving(self) -> bool:
        return bool(self._moves)

    def abandon_moves(self, reason: EstimateReason) -> None:
        """A running tracked move ended in a way that cannot prove where it stopped."""
        motors: set[str] = set()
        for token, move in self._moves.items():
            move.failed = True
            self._failed_moves.add(token)
            motors.update(move.motors)
        if motors:
            self.invalidate(reason, motors)

    def _selected(self, motors: Iterable[str] | None) -> list[str]:
        if motors is None:
            return list(self.motors)
        return [motor for motor in motors if motor in self.motors]

    def stored(self) -> dict[str, StoredMotor]:
        return {motor: estimate.stored() for motor, estimate in self.motors.items()}


@dataclass(slots=True)
class SavedPosition:
    """A named software preset of estimated percentages, per bed key."""

    id: str
    name: str
    button: bool
    targets: dict[str, dict[str, float]] = field(default_factory=dict)

    @classmethod
    def restored(cls, stored: Mapping[str, Any]) -> SavedPosition | None:
        position_id, name = stored.get("id"), stored.get("name")
        targets = stored.get("targets")
        if not isinstance(position_id, str) or not isinstance(name, str):
            return None
        if not isinstance(targets, dict):
            return None
        clean: dict[str, dict[str, float]] = {}
        for key, motors in targets.items():
            if isinstance(key, str) and isinstance(motors, dict):
                clean[key] = {
                    motor: _clamp(float(value))
                    for motor, value in motors.items()
                    if isinstance(motor, str)
                    and isinstance(value, int | float)
                    and not isinstance(value, bool)
                }
        return cls(position_id, name, stored.get("button") is not False, clean)


class PositionEstimates:
    """Every estimated bed and saved position of one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        beds: Iterable[tuple[str, str | None]],
    ) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.beds: dict[str, BedEstimate] = {
            address.upper(): BedEstimate(self, address.upper(), side) for address, side in beds
        }
        self._stores: dict[str, Store[dict[str, Any]]] = {
            address: Store(hass, STORAGE_VERSION, storage_key(address)) for address in self.beds
        }
        self.positions: list[SavedPosition] = []
        # Positions given a new id at load, by new id: the address and id their
        # button was stored under, so the button can follow.
        self.renamed_ids: dict[str, tuple[str, str]] = {}
        # The place each loaded position was stored at, by id.
        self._stored_places: dict[str, int] = {}
        self._listeners: list[Callable[[], None]] = []

    @property
    def active(self) -> bool:
        return any(bed.motors for bed in self.beds.values())

    def bed_for_address(self, address: str) -> BedEstimate | None:
        return self.beds.get(address.upper())

    def bed_for_key(self, key: str) -> BedEstimate | None:
        return next((bed for bed in self.beds.values() if bed.key == key), None)

    async def async_load(self) -> None:
        await async_migrate_entry_store(
            self.hass, self.entry_id, {bed.key: bed.address for bed in self.beds.values()}
        )
        session = domain_value(self.hass, _SESSION_KEY) or {}
        for bed in self.beds.values():
            stored = await self._stores[bed.address].async_load() or {}
            trusted = session.pop(bed.address, {})
            stored_motors = stored.get("motors")
            if isinstance(stored_motors, dict):
                for motor, data in stored_motors.items():
                    if isinstance(motor, str) and isinstance(data, dict):
                        estimate = MotorEstimate.restored(data)
                        if estimate.percent is not None and trusted.get(motor) == estimate.percent:
                            # A reload, combine or separate within one Home
                            # Assistant run keeps trust.
                            estimate.confirmed = True
                            estimate.reason = None
                        bed.motors[motor] = estimate
            self._load_positions(bed, stored)

    def _load_positions(self, bed: BedEstimate, stored: Mapping[str, Any]) -> None:
        stored_positions = stored.get("positions")
        if isinstance(stored_positions, list):
            for item in stored_positions:
                # Each address stores its own motors' targets of a position.
                part = (
                    SavedPosition.restored({**item, "targets": {bed.key: item.get("targets")}})
                    if isinstance(item, dict)
                    else None
                )
                if part is not None and part.targets:
                    position = self._add_position_part(part, bed.address)
                    place = item.get("place")
                    if isinstance(place, int) and not isinstance(place, bool):
                        # Moving a position only ever raises places, so when
                        # separated beds disagree, the higher place is the newer.
                        self._stored_places[position.id] = max(
                            place, self._stored_places.get(position.id, place)
                        )
        # Each address stores only its own positions, so a list read address by
        # address loses their order; the stored places restore it. Positions
        # stored without a place keep their order after the rest.
        self.positions.sort(key=lambda item: self._stored_places.get(item.id, math.inf))

    def _add_position_part(self, part: SavedPosition, address: str) -> SavedPosition:
        """Add one bed's part of a saved position.

        Parts with the same id, name and button are one position stored by each
        side of a pair. Every other part stays a position of its own bed, so
        combining and separating keep each position's id and button. A part
        whose id another position already uses gets one derived from its bed
        and old id: until a change saves it, every load derives the same id, so
        its button can follow from the old one even after a failed setup.
        Returns the position the part belongs to.
        """
        same = next((item for item in self.positions if item.id == part.id), None)
        if same is None:
            self.positions.append(part)
            return part
        if (
            (same.name, same.button) == (part.name, part.button)
            and not same.targets.keys() & part.targets.keys()
        ):
            same.targets.update(part.targets)
            return same
        new_id = hashlib.sha256(f"{address}:{part.id}".encode()).hexdigest()[:12]
        self.renamed_ids[new_id] = (address, part.id)
        part.id = new_id
        self.positions.append(part)
        return part

    def _places(self) -> dict[str, int]:
        """Rising places along the list, keeping each loaded place that still fits.

        A bed separated from its pair keeps the places its positions had there,
        so combining the beds again restores the order across both sides.
        """
        places: dict[str, int] = {}
        last = -1
        for item in self.positions:
            last = max(self._stored_places.get(item.id, last + 1), last + 1)
            places[item.id] = last
        return places

    def _stored(self, bed: BedEstimate) -> dict[str, Any]:
        places = self._places()
        return {
            "motors": bed.stored(),
            "positions": [
                {
                    "id": position.id,
                    "name": position.name,
                    "button": position.button,
                    "targets": position.targets[bed.key],
                    "place": places[position.id],
                }
                for position in self.positions
                if bed.key in position.targets
            ],
        }

    def _save(self) -> None:
        for bed in self.beds.values():
            self._stores[bed.address].async_delay_save(partial(self._stored, bed), 1)

    def changed(self) -> None:
        """Persist and publish a change."""
        self._save()
        for listener in list(self._listeners):
            listener()

    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    async def async_unload(self) -> None:
        """Flush, and keep confirmations for a reload in this Home Assistant run."""
        session = domain_registry(self.hass, _SESSION_KEY, dict)
        for bed in self.beds.values():
            session[bed.address] = {
                motor: estimate.percent
                for motor, estimate in bed.motors.items()
                if estimate.state is EstimateState.TRACKING and estimate.percent is not None
            }
            await self._stores[bed.address].async_save(self._stored(bed))

    # ------------------------------------------------------------- saved positions
    def position(self, reference: str, keys: Collection[str] | None = None) -> SavedPosition:
        """Find a saved position by id, then by case-insensitive name.

        Combined beds can each bring a position of the same name; ``keys``, the
        selected beds, tells them apart, and a name that stays ambiguous is
        refused rather than guessed.
        """
        found = next((item for item in self.positions if item.id == reference), None)
        if found is not None:
            return found
        folded = reference.strip().casefold()
        named = [item for item in self.positions if item.name.casefold() == folded]
        within = [item for item in named if keys is not None and set(item.targets) <= set(keys)]
        named = within or named
        if len(named) > 1:
            raise invalid("saved_position_ambiguous", position=reference.strip())
        if not named:
            raise invalid("saved_position_not_found", position=reference)
        return named[0]

    def current_targets(self, beds: Iterable[BedEstimate]) -> dict[str, dict[str, float]]:
        """Capture the current estimates; every motor must be tracking."""
        targets: dict[str, dict[str, float]] = {}
        for bed in beds:
            motors = bed.calibrated_motors
            if not motors:
                continue
            _require_tracking(bed, motors)
            targets[bed.key] = {
                motor: round(bed.motors[motor].percent or 0.0, 1) for motor in motors
            }
        if not targets:
            raise invalid("position_estimate_not_enabled")
        return targets

    def save_position(
        self, name: str, beds: Iterable[BedEstimate], *, button: bool
    ) -> SavedPosition:
        clean = _position_name(name)
        if any(item.name.casefold() == clean.casefold() for item in self.positions):
            raise invalid("saved_position_exists", position=clean)
        position = SavedPosition(uuid4().hex[:12], clean, button, self.current_targets(beds))
        self.positions.append(position)
        self.changed()
        return position

    def rename_position(
        self, position: SavedPosition, name: str, *, button: bool | None = None
    ) -> None:
        clean = _position_name(name)
        # Combined beds may already share a name; keeping it is no clash.
        if clean.casefold() != position.name.casefold() and any(
            item is not position and item.name.casefold() == clean.casefold()
            for item in self.positions
        ):
            raise invalid("saved_position_exists", position=clean)
        position.name = clean
        if button is not None:
            position.button = button
        self.changed()

    def update_position(self, position: SavedPosition) -> None:
        """Store the current estimates for the beds this position covers."""
        beds = [bed for key in position.targets if (bed := self.bed_for_key(key)) is not None]
        position.targets = self.current_targets(beds)
        self.changed()

    def delete_position(self, position: SavedPosition) -> None:
        self.positions.remove(position)
        self.changed()

    def move_position(self, position: SavedPosition, keys: Collection[str], *, later: bool) -> None:
        """Swap a position with its neighbour among the positions within ``keys``.

        ``keys`` are the selected beds, so a side's list changes only where the
        user moved it; positions of the other side keep their places. The first
        or last position stays where it is.
        """
        places = [
            place for place, item in enumerate(self.positions) if set(item.targets) <= set(keys)
        ]
        index = places.index(self.positions.index(position)) + (1 if later else -1)
        if not 0 <= index < len(places):
            return
        here, there = self.positions.index(position), places[index]
        self.positions[here], self.positions[there] = self.positions[there], self.positions[here]
        self.changed()


def storage_key(address: str) -> str:
    """Store of one physical bed: calibration, estimates and its part of saved positions."""
    return f"{DOMAIN}.position_estimates_bed_{address.replace(':', '_').lower()}"


def entry_storage_key(entry_id: str) -> str:
    """Store of the first v5 betas, one per config entry; split per bed on first use."""
    return f"{DOMAIN}.position_estimates_{entry_id}"


def estimate_bed_keys(entry_data: Mapping[str, Any]) -> dict[str, str]:
    """Map each saved-position bed key of a config entry to its address."""
    keys = {
        side: address
        for child in iter_children(entry_data)
        if isinstance(side := child.get(CONF_SIDE), str)
        and isinstance(address := child.get(CONF_ADDRESS), str)
    }
    address = entry_data.get(CONF_ADDRESS)
    if isinstance(address, str):
        keys[STANDALONE_KEY] = address
    return keys


async def async_migrate_entry_store(
    hass: HomeAssistant, entry_id: str, addresses: Mapping[str, str]
) -> bool:
    """Move a first-beta per-entry store into the stores of its beds, then remove it.

    ``addresses`` maps the bed keys saved positions use to addresses. Values
    already in a bed's store win, so a repeated migration never loses data. The
    old store stays until every bed's store reads back as written; False
    means it is still there.
    """
    legacy: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, entry_storage_key(entry_id))
    data = await legacy.async_load()
    if data is None:
        return True
    parts: dict[str, dict[str, Any]] = {}
    stored_beds = data.get("beds") if isinstance(data, dict) else None
    if isinstance(stored_beds, dict):
        for address, motors in stored_beds.items():
            if isinstance(address, str) and isinstance(motors, dict):
                parts.setdefault(address.upper(), {"motors": {}, "positions": []})["motors"] = motors
    stored_positions = data.get("positions") if isinstance(data, dict) else None
    for item in stored_positions if isinstance(stored_positions, list) else ():
        targets = item.get("targets") if isinstance(item, dict) else None
        if not isinstance(targets, dict):
            continue
        for key, motors in targets.items():
            if (address := addresses.get(key)) is not None:
                part = parts.setdefault(address.upper(), {"motors": {}, "positions": []})
                part["positions"].append({**item, "targets": motors})
    for address, part in parts.items():
        store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, storage_key(address))
        current = await store.async_load() or {}
        current_motors = current.get("motors")
        current_positions = current.get("positions")
        motors = {**part["motors"], **(current_motors if isinstance(current_motors, dict) else {})}
        positions = current_positions if isinstance(current_positions, list) else []
        known = {item.get("id") for item in positions if isinstance(item, dict)}
        positions = [*positions, *(item for item in part["positions"] if item.get("id") not in known)]
        written = {"motors": motors, "positions": positions}
        await store.async_save(written)
        # Home Assistant logs a failed write without raising.
        if await Store(hass, STORAGE_VERSION, storage_key(address)).async_load() != written:
            _LOGGER.warning("Could not move estimated positions of %s; will retry", address)
            return False
    await legacy.async_remove()
    return True


def _position_name(name: str) -> str:
    clean = " ".join(name.split())
    if not clean or len(clean) > MAX_POSITION_NAME_LENGTH:
        raise invalid("saved_position_name_invalid")
    return clean


def _require_tracking(bed: BedEstimate, motors: Iterable[str]) -> None:
    if not bed.tracking(motors):
        raise invalid("position_estimate_not_tracking")


# ----------------------------------------------------------------- registry
def _registry(hass: HomeAssistant) -> dict[str, PositionEstimates]:
    return domain_registry(hass, _REGISTRY_KEY, dict)


def position_estimates(hass: HomeAssistant, entry_id: str) -> PositionEstimates | None:
    return _registry(hass).get(entry_id)


async def async_setup_position_estimates(
    hass: HomeAssistant, entry_id: str, beds: Iterable[tuple[str, str | None]]
) -> PositionEstimates:
    """Load one entry's estimates before its platforms set up."""
    manager = PositionEstimates(hass, entry_id, beds)
    await manager.async_load()
    _registry(hass)[entry_id] = manager
    return manager


async def async_unload_position_estimates(hass: HomeAssistant, entry_id: str) -> None:
    manager = _registry(hass).pop(entry_id, None)
    if manager is not None:
        await manager.async_unload()


async def async_suspend_position_estimates(hass: HomeAssistant, entry_id: str, address: str) -> None:
    """Keep stored calibration, but drop trust before untracked use of a profile."""
    await async_unload_position_estimates(hass, entry_id)
    if (session := domain_value(hass, _SESSION_KEY)) is not None:
        session.pop(address.upper(), None)


async def async_one_side_positions(
    hass: HomeAssistant, entry_id: str, beds: Iterable[tuple[str, str | None]]
) -> dict[str, tuple[str, str]]:
    """Saved positions of one bed or side: their address and the id that bed stores.

    Keyed by the id a load of these beds gives the position. Reads the beds'
    stores as a load would, so it needs no loaded entry; the entry must be
    unloaded, which saves its positions.
    """
    manager = PositionEstimates(hass, entry_id, beds)
    for bed in manager.beds.values():
        manager._load_positions(bed, await manager._stores[bed.address].async_load() or {})
    return {
        position.id: manager.renamed_ids.get(position.id, (bed.address, position.id))
        for position in manager.positions
        if len(position.targets) == 1
        and (bed := manager.bed_for_key(next(iter(position.targets)))) is not None
    }


async def async_remove_position_estimates(
    hass: HomeAssistant, entry_id: str, entry_data: Mapping[str, Any], unowned: Iterable[str]
) -> None:
    """Forget the stores of beds that no config entry owns any more.

    Combining and separating remove entries whose beds another entry takes
    over, so those beds keep their calibration and saved positions.
    """
    await async_migrate_entry_store(hass, entry_id, estimate_bed_keys(entry_data))
    session = domain_value(hass, _SESSION_KEY) or {}
    for address in unowned:
        session.pop(address.upper(), None)
        await Store(hass, STORAGE_VERSION, storage_key(address)).async_remove()


def _estimates_active(hass: HomeAssistant | None) -> bool:
    # Entities built outside Home Assistant (unit tests) have no hass yet.
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return False
    registry = data.get(DOMAIN, {}).get(_REGISTRY_KEY, {})
    return any(manager.active for manager in registry.values())


def _bed_for_coordinator(coordinator: object) -> BedEstimate | None:
    """Resolve the estimate of a physical coordinator by its entry and address."""
    hass = getattr(coordinator, "hass", None)
    entry_id = getattr(getattr(coordinator, "entry", None), "entry_id", None)
    address = getattr(coordinator, "address", None)
    if not isinstance(hass, HomeAssistant) or not isinstance(entry_id, str):
        return None
    if not isinstance(address, str):
        return None
    manager = _registry(hass).get(entry_id)
    return None if manager is None else manager.bed_for_address(address)


def _bed_for_controller(controller: object) -> BedEstimate | None:
    """Resolve the physical bed a controller command runs on."""
    from .beds.base import BedController

    # Single-address pairs share one address for two sides and are not eligible.
    if isinstance(controller, BedController) and controller.command_side is not None:
        return None
    return _bed_for_coordinator(getattr(controller, "_coordinator", None))


def notify_connection_lost(coordinator: object) -> None:
    """Coordinator hook: the link of a physical bed dropped."""
    bed = _bed_for_coordinator(coordinator)
    if bed is not None:
        bed.abandon_moves(EstimateReason.CONNECTION_LOST)


def notify_release_failed(coordinator: object) -> None:
    """Controller hook: a movement cleanup STOP failed without raising."""
    bed = _bed_for_coordinator(coordinator)
    if bed is not None:
        bed.abandon_moves(EstimateReason.FAILED_MOVE)


def notify_untracked_preset(coordinator: object) -> None:
    """Controller hook: the bed starts a recall the integration cannot time."""
    bed = _bed_for_coordinator(coordinator)
    if bed is not None:
        bed.invalidate(EstimateReason.HARDWARE_PRESET)


# ------------------------------------------------------------ command wrappers
def _clock() -> float:
    return time.monotonic()


def _estimated_motors(controller: BedController, motor_key: str) -> tuple[str, ...] | None:
    groups: Mapping[str, tuple[str, ...]] = controller.estimated_position_motor_groups
    return groups.get(motor_key)


async def _run_tracked(
    bed: BedEstimate,
    motors: tuple[str, ...],
    direction: str,
    command: MotorCommand,
    controller: BedController,
) -> None:
    token = bed.begin_move(motors)
    started = _clock()
    result = Delivery.SENT
    check_delivery = (
        controller.estimated_movement_requires_delivery
        and current_command_context() is not None
    )

    def record(delivery: Delivery) -> None:
        nonlocal result
        result = delivery

    def elapsed() -> float:
        return 0.0 if result is Delivery.NONE else _clock() - started

    try:
        with delivered(record) if check_delivery else contextlib.nullcontext():
            await command(controller)
    except asyncio.CancelledError:
        # STOP or a replacing command ended the move; the stop time is known,
        # unless the bed was never told to stop.
        context = current_command_context()
        lost = context is not None and context.release_error is not None
        bed.end_move(token, direction, None if lost else elapsed())
        raise
    except BaseException:
        bed.end_move(token, direction, None)
        raise
    bed.end_move(token, direction, elapsed())


def track_motor_command(
    hass: HomeAssistant | None,
    motor_key: str,
    direction: str,
    command: MotorCommand,
) -> MotorCommand:
    """Time a motor control command, keyed like ``MotorControlSpec.key``.

    Wrap only the movement itself, so delays around it are not counted.
    """
    command = fail_on_lost_release(command)
    if not _estimates_active(hass):
        return command

    async def tracked(controller: BedController) -> None:
        bed = _bed_for_controller(controller)
        if bed is None or not bed.motors:
            await command(controller)
            return
        motors = _estimated_motors(controller, motor_key)
        if motors is None:
            bed.invalidate(EstimateReason.UNTRACKED_MOVE)
            await command(controller)
            return
        selected = tuple(motor for motor in motors if motor in bed.motors)
        if not selected:
            await command(controller)
            return
        await _run_tracked(bed, selected, direction, command, controller)

    return tracked


@dataclass(slots=True)
class StreamMoveTracker:
    """Times one merged-stream member like a serial move (#516).

    ``started`` runs as the member's first write starts and ``finished`` when
    it settles, with its seconds on the wire or None when it failed. A member
    that never reached the wire is not a move.
    """

    bed: BedEstimate
    motors: tuple[str, ...]
    direction: str
    token: int | None = None

    def started(self) -> None:
        self.token = self.bed.begin_move(self.motors)

    def finished(self, seconds: float | None) -> None:
        if self.token is not None:
            self.bed.end_move(self.token, self.direction, seconds)
            self.token = None


def track_stream_member(
    hass: HomeAssistant | None,
    controller: BedController | None,
    motor_key: str,
    direction: str,
) -> StreamMoveTracker | None:
    """Return the tracker for a streamed move, keyed like ``track_motor_command``."""
    if controller is None or not _estimates_active(hass):
        return None
    bed = _bed_for_controller(controller)
    if bed is None or not bed.motors:
        return None
    motors = _estimated_motors(controller, motor_key)
    if motors is None:
        bed.invalidate(EstimateReason.UNTRACKED_MOVE)
        return None
    selected = tuple(motor for motor in motors if motor in bed.motors)
    return StreamMoveTracker(bed, selected, direction) if selected else None


def shown_motor(controller: BedController | None, motor: str) -> str:
    """The name of a motor on this bed's remote, where that is not its usual one."""
    if controller is None or controller.key_names is None:
        return motor
    return next(
        (spec.translation_key for spec in controller.shown_motor_control_specs if spec.key == motor),
        motor,
    )


def track_held_control(
    hass: HomeAssistant | None, control: str, command: MotorCommand
) -> MotorCommand:
    """Time a held control that a motor spec declares; others make estimates unknown."""
    command = fail_on_lost_release(command)
    if not _estimates_active(hass):
        return command

    async def tracked(controller: BedController) -> None:
        bed = _bed_for_controller(controller)
        if bed is None or not bed.motors:
            await command(controller)
            return
        for spec in controller.motor_control_specs:
            hold = spec.hold
            if hold is None or control not in (hold.up_control, hold.down_control):
                continue
            motors = _estimated_motors(controller, spec.key)
            if motors is None:
                break
            selected = tuple(motor for motor in motors if motor in bed.motors)
            if not selected:
                await command(controller)
                return
            direction = "up" if control == hold.up_control else "down"
            await _run_tracked(bed, selected, direction, command, controller)
            return
        bed.invalidate(
            EstimateReason.HARDWARE_PRESET
            if control.startswith("memory_")
            else EstimateReason.UNTRACKED_MOVE
        )
        await command(controller)

    return tracked


def invalidate_on_command(
    hass: HomeAssistant | None,
    command: MotorCommand,
    reason: EstimateReason = EstimateReason.HARDWARE_PRESET,
    *,
    held: bool = False,
) -> MotorCommand:
    """Mark estimates unknown before an untimed movement such as a hardware preset.

    A ``held`` one ends with a release, a preset the bed finishes on its own.
    """
    if held:
        command = fail_on_lost_release(command)
    if not _estimates_active(hass):
        return command

    async def invalidating(controller: BedController) -> None:
        bed = _bed_for_controller(controller)
        if bed is not None:
            bed.invalidate(reason)
        await command(controller)

    return invalidating


# ------------------------------------------------------------------ movement
def _parent(hass: HomeAssistant, manager: PositionEstimates) -> Any:
    parent = loaded_runtime(hass, manager.entry_id)
    if parent is None:
        raise failed("bed_not_loaded")
    if position_estimates(hass, manager.entry_id) is not manager:
        raise invalid("position_estimate_not_enabled")
    return parent


def _physical_bed(parent: Any, bed: BedEstimate) -> Any:
    """The coordinator of the bed itself: the pair's child for a side."""
    from .paired_coordinator import PairedBedCoordinator

    if isinstance(parent, PairedBedCoordinator) and bed.side is not None:
        return parent.child_for_side(bed.side)
    return parent


def _stop_epoch(parent: Any, bed: BedEstimate) -> int | None:
    """A number that changes with every STOP of the bed.

    A pair also counts the STOPs it recorded for the side, the only trace of
    one sent while a sequential side had no link.
    """
    from .paired_coordinator import PairedBedCoordinator

    scheduler = getattr(_physical_bed(parent, bed), "command_scheduler", None)
    epoch = getattr(scheduler, "stop_epoch", None)
    if not isinstance(epoch, int):
        return None
    if isinstance(parent, PairedBedCoordinator) and bed.side is not None:
        epoch += parent.stop_count(bed.side)
    return epoch


async def _async_timed_move(
    parent: Any, bed: BedEstimate, motor: str, direction: str, seconds: float
) -> None:
    from .services import _async_timed_move as timed_move

    await timed_move([(parent, bed.target_side)], motor, direction, round(seconds * 1000))


def _combined_steps(
    parent: Any, bed: BedEstimate
) -> list[tuple[tuple[str, ...], ControllerMotorHoldSpec]]:
    """The bed's own steps that move several estimated motors at once, and their hold."""
    controller = getattr(_physical_bed(parent, bed), "capability_controller", None)
    if controller is None:
        return []
    groups: Mapping[str, tuple[str, ...]] = controller.estimated_position_motor_groups
    return [
        (groups[spec.key], spec.hold)
        for spec in controller.motor_control_specs
        if spec.hold is not None and len(groups.get(spec.key, ())) > 1
    ]


async def _async_move_together(
    parent: Any, bed: BedEstimate, targets: Mapping[str, float], epoch: int | None
) -> set[str] | None:
    """Run a combined step for the time its motors share on the way to ``targets``.

    Motors heading the same way then move at once instead of one after the
    other. The motor with further to go finishes alone afterwards, planned from
    the estimate this leaves. Returns the motors this brought to their target,
    or None when a step did not run its time.
    """
    settled: set[str] = set()
    for group, hold in _combined_steps(parent, bed):
        if any(motor not in targets or motor not in bed.motors for motor in group):
            continue
        plans = {motor: bed.motors[motor].plan(targets[motor]) for motor in group}
        directions = {plan[0] for plan in plans.values() if plan is not None}
        if None in plans.values() or len(directions) != 1:
            continue
        first, shared = min(
            ((motor, plan[1]) for motor, plan in plans.items() if plan is not None),
            key=lambda item: item[1],
        )
        if shared * 1000 < MIN_MOVE_MS:
            continue
        if _stop_epoch(parent, bed) != epoch:
            return None
        from .services import _hold_targets

        (direction,) = directions
        control = hold.up_control if direction == "up" else hold.down_control
        await _hold_targets([(parent, bed.target_side)], control, round(shared * 1000))
        if not bed.tracking(group):
            raise failed("position_estimate_move_failed")
        # A hold that ran its time leaves this motor at or just past its target.
        # One still short was stopped or replaced, which ends the request.
        reached = {motor for motor in group if _reached(bed, motor, targets[motor], direction)}
        if first not in reached or not all(
            _arrived(bed, motor, targets[motor]) for motor in reached
        ):
            return None
        settled |= reached
    return settled


def _reached(bed: BedEstimate, motor: str, target: float, direction: str) -> bool:
    """At or past ``target`` going ``direction``, or closer than the shortest move."""
    rest = bed.motors[motor].plan(target)
    return rest is None or rest[0] != direction or rest[1] * 1000 < MIN_MOVE_MS


async def async_stop_bed(hass: HomeAssistant, manager: PositionEstimates, bed: BedEstimate) -> None:
    """STOP one estimated bed, or only its side of a pair."""
    from .paired_coordinator import PairedBedCoordinator

    parent = _parent(hass, manager)
    if isinstance(parent, PairedBedCoordinator):
        await parent.async_stop_command(side=bed.target_side)
    else:
        await parent.async_stop_command()


def _require_idle(beds: Iterable[BedEstimate]) -> None:
    """Plan only from a settled estimate; a running move would add travel later."""
    if any(bed.moving for bed in beds):
        raise invalid("position_estimate_moving")


def _epochs(
    hass: HomeAssistant, manager: PositionEstimates, beds: Iterable[BedEstimate]
) -> dict[str, int | None]:
    """STOP ownership of a request, captured before it awaits anything."""
    parent = _parent(hass, manager)
    return {bed.address: _stop_epoch(parent, bed) for bed in beds}


async def async_move_bed(
    hass: HomeAssistant,
    manager: PositionEstimates,
    bed: BedEstimate,
    targets: Mapping[str, float],
    *,
    epoch: int | None = None,
    owned: bool = False,
) -> bool:
    """Move tracking motors to estimated targets.

    Motors the bed can move with one combined step share it while they head
    the same way; the rest of each move runs one motor at a time. Returns False
    when STOP left a motor short of its target, and raises when a movement left
    an estimate unknown. Movements are ordinary timed moves and holds through
    the coordinator, so each protocol keeps its cadence and STOP.
    """
    motors = [motor for motor in targets if motor in bed.motors]
    if not owned:
        _require_tracking(bed, motors)
        _require_idle([bed])
        epoch = _epochs(hass, manager, [bed])[bed.address]
    parent = _parent(hass, manager)
    settled: set[str] | None = set()
    if len(motors) > 1:
        wanted = {motor: targets[motor] for motor in motors}
        settled = await _async_move_together(parent, bed, wanted, epoch)
        if settled is None:
            return False
    for motor in motors:
        if motor in settled:
            # Timing overhead may have carried it a little past; never nudge it back.
            continue
        if _stop_epoch(parent, bed) != epoch:
            return False
        estimate = bed.motors[motor]
        plan = estimate.plan(targets[motor])
        if plan is not None and plan[1] * 1000 < MIN_MOVE_MS:
            # A motor closer than the shortest move is as close as it gets.
            plan = None
        if plan is not None:
            await _async_timed_move(parent, bed, motor, plan[0], plan[1])
        if estimate.state is not EstimateState.TRACKING:
            raise failed("position_estimate_move_failed")
        if plan is not None and not _arrived(bed, motor, targets[motor]):
            return False
    return True


def _arrived(bed: BedEstimate, motor: str, target: float) -> bool:
    estimate = bed.motors[motor]
    return (
        estimate.state is EstimateState.TRACKING
        and estimate.percent is not None
        and abs(estimate.percent - _clamp(target)) <= ARRIVAL_TOLERANCE
    )


async def async_recall_position(
    hass: HomeAssistant, manager: PositionEstimates, position: SavedPosition
) -> None:
    """Move every bed a saved position covers; a bed that is not tracking blocks it.

    Sides move together. A side that fails stops the others, like any paired
    command; a side stopped by the user just reports the position not reached.
    """
    plans: list[tuple[BedEstimate, dict[str, float]]] = []
    for key, targets in position.targets.items():
        bed = manager.bed_for_key(key)
        # Every saved side and motor must still be estimated: recalling only
        # part of a position would report a position that was never reached.
        if bed is None or not targets or any(motor not in bed.motors for motor in targets):
            raise invalid("saved_position_unavailable", position=position.name)
        _require_tracking(bed, targets)
        plans.append((bed, dict(targets)))
    if not plans:
        raise invalid("position_estimate_not_enabled")
    _require_idle(bed for bed, _targets in plans)
    epochs = _epochs(hass, manager, (bed for bed, _targets in plans))
    tasks = {
        asyncio.create_task(
            async_move_bed(hass, manager, bed, targets, epoch=epochs[bed.address], owned=True)
        ): bed
        for bed, targets in plans
    }
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        failure = next((task for task in done if task.exception() is not None), None)
        if failure is not None:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in pending:
                with contextlib.suppress(Exception):
                    await async_stop_bed(hass, manager, tasks[task])
            exception = failure.exception()
            assert exception is not None
            raise exception
    finally:
        # Cancelling the recall must not leave a side's cleanup running behind it.
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if not all(task.result() for task in tasks):
        raise failed("saved_position_not_reached", position=position.name)


def match_motors(bed: BedEstimate, other: BedEstimate) -> list[str]:
    """Motors a match moves: those calibrated on both sides."""
    return [motor for motor in other.calibrated_motors if motor in bed.calibrated_motors]


async def async_match_side(
    hass: HomeAssistant, manager: PositionEstimates, bed: BedEstimate, other: BedEstimate
) -> None:
    """Move one side of a pair to the other side's estimate; the other side stays still.

    Covers the motors calibrated on both sides, like a saved position would.
    """
    motors = match_motors(bed, other)
    if not motors:
        raise invalid("position_estimate_not_enabled")
    _require_tracking(other, motors)
    _require_idle([other])
    targets = {motor: other.motors[motor].percent or 0.0 for motor in motors}
    if not await async_move_bed(hass, manager, bed, targets):
        raise failed("estimated_position_not_reached")


def lower_to_flat_seconds(estimate: MotorEstimate) -> float:
    """Full lowering time plus a margin, bounded like any movement."""
    if estimate.down_s is None:
        return 0.0
    return min(MAX_TRAVEL_S, estimate.down_s * LOWER_TO_FLAT_FACTOR + LOWER_TO_FLAT_EXTRA_S)


async def async_measure_move(
    hass: HomeAssistant, manager: PositionEstimates, bed: BedEstimate, motor: str, direction: str
) -> None:
    """Move one motor until STOP, bounded by the longest calibratable travel."""
    await _async_timed_move(_parent(hass, manager), bed, motor, direction, MAX_TRAVEL_S)


async def async_lower_to_flat(
    hass: HomeAssistant,
    manager: PositionEstimates,
    beds: Iterable[BedEstimate],
    motors: Iterable[str] | None = None,
) -> None:
    """Lower the selected motors past their full travel; the user then confirms flat.

    Only an explicit user request starts this. It never sets the reference. A
    STOP during any part of the request ends the whole request.
    """
    wanted = None if motors is None else list(motors)
    plans = [
        (bed, selected)
        for bed in beds
        if (
            selected := [
                motor
                for motor in (bed.motors if wanted is None else wanted)
                if motor in bed.motors and bed.motors[motor].calibrated
            ]
        )
    ]
    if not plans:
        raise invalid("position_estimate_not_enabled")
    _require_idle(bed for bed, _motors in plans)
    epochs = _epochs(hass, manager, (bed for bed, _motors in plans))
    parent = _parent(hass, manager)

    def stopped() -> bool:
        return any(_stop_epoch(parent, bed) != epochs[bed.address] for bed, _motors in plans)

    for bed, selected in plans:
        for motor in selected:
            if stopped():
                return
            await _async_timed_move(
                parent, bed, motor, "down", lower_to_flat_seconds(bed.motors[motor])
            )
