"""Reconcile controller-gated entities without reconnecting or reloading Home Assistant."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.entity import Entity

from .beds.lifecycle import CapabilitySnapshotPolicy
from .const import (
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_CISLEEP,
    BED_TYPE_MEISE_MOTION,
    BED_TYPE_MINDCLOUD,
    BED_TYPE_MOTOSLEEP,
    BED_TYPE_WSILVER_PRODUCTS,
)
from .entity import PlacedInCard
from .entity_runtime import EntityRuntime, controller_side_scope
from .entity_sweep import PlatformEntities
from .profile_id import entry_profile_id

if TYPE_CHECKING:
    from .beds.base import BedController


def reconciles_on_link(controller: BedController | None) -> bool:
    """Whether this controller's snapshot updates entities while the link is held."""
    policy = controller.capability_snapshot_policy if controller is not None else None
    return isinstance(policy, CapabilitySnapshotPolicy) and policy.reconcile_on_persistent_link


def async_setup_dynamic_entities(
    entry: ConfigEntry,
    coordinator: EntityRuntime,
    async_add_entities: PlatformEntities,
    build_entities: Callable[[], Iterable[Entity]],
    *,
    additional_coordinators: Iterable[EntityRuntime] = (),
) -> Callable[[], None]:
    """Register initial entities and update them as the controller reports capabilities.

    A single runtime's builder runs with its side bound to a shared controller.
    A builder spanning ``additional_coordinators`` binds each runtime itself.
    Return the refresh callback for platforms that also depend on another entry.
    """
    additional_coordinators = tuple(additional_coordinators)
    record = object()

    def build() -> list[Entity]:
        if additional_coordinators:
            return list(build_entities())
        with controller_side_scope(coordinator):
            return list(build_entities())

    entities = build()
    known = {entity.unique_id: entity for entity in entities}
    current_ids = set(known)
    replacements: set[str] = set()
    changes_layout = any(
        runtime.bed_type == BED_TYPE_WSILVER_PRODUCTS for runtime in (coordinator, *additional_coordinators)
    )
    withdrawing: set[str] = set()
    async_add_entities.publish(record, current_ids)
    async_add_entities.add_published(entities)

    async def withdraw(batch: dict[str, Entity]) -> None:
        try:
            for identity, entity in batch.items():
                if not async_add_entities.active or (identity in current_ids and identity not in replacements):
                    continue
                if (
                    (platform := entity.platform) is not None
                    and platform.entities.get(entity.entity_id) is entity
                ):
                    await platform.async_remove_entity(entity.entity_id)
                known.pop(identity, None)
        finally:
            withdrawing.difference_update(batch)
        if async_add_entities.active:
            discover()

    def discover() -> None:
        nonlocal current_ids
        candidates = build()
        identities = {entity.unique_id for entity in candidates}
        for runtime in (coordinator, *additional_coordinators):
            with controller_side_scope(runtime):
                controller = runtime.capability_controller
                if controller is not None and controller.defer_entity_reconciliation is True:
                    # A temporary fallback cannot establish or withdraw controls.
                    return
                if controller is None or not controller.controller_entity_discovery_complete:
                    # A queued sweep can outlive this live controller and see
                    # a complete offline cache. Keep previously built rows
                    # until a complete discovery can authoritatively replace them.
                    identities.update(known)
        current_ids = identities
        async_add_entities.publish(record, identities)
        # Forget added entities whose rows a sweep retired, so they can return.
        for identity, entity in list(known.items()):
            if (
                identity is not None
                and entity.entity_id
                and identity not in withdrawing
                and not async_add_entities.has_row(identity)
            ):
                del known[identity]
        missing = known.keys() - identities - withdrawing
        if changes_layout:
            # Keep the registry row (and user customizations), replacing only the
            # platform object whose original name or motor directions changed.
            replacements.clear()
            for candidate in candidates:
                key = candidate.unique_id
                if (
                    key is not None
                    and isinstance(candidate, PlacedInCard)
                    and isinstance(previous := known.get(key), PlacedInCard)
                    and previous.capability_layout != candidate.capability_layout
                ):
                    replacements.add(key)
        retiring = replacements - withdrawing
        if missing:
            retiring.update(async_add_entities.live_withdrawal_ids() & missing)
        if retiring:
            # Keep the old object until Home Assistant releases the platform
            # identity, even if another report brings the capability back.
            withdrawing.update(retiring)
            entry.async_create_task(
                async_add_entities.hass,
                withdraw({key: known[key] for key in retiring}),
                "Withdraw adjustable bed entities",
                eager_start=False,
            )
        additions = [
            entity for entity in candidates if entity.unique_id not in known and entity.unique_id not in withdrawing
        ]
        known.update((entity.unique_id, entity) for entity in additions)
        async_add_entities.add_published(additions)

    def discover_on_connect(connected: bool) -> None:
        if connected:
            discover()

    for runtime in (coordinator, *additional_coordinators):
        if runtime.bed_type in (
            BED_TYPE_ADJUSTABLE_BED, BED_TYPE_ADJUSTABLE_LUMBAR, BED_TYPE_CISLEEP,
            BED_TYPE_MEISE_MOTION, BED_TYPE_MINDCLOUD, BED_TYPE_MOTOSLEEP,
        ):
            # A new link can restore controls or identify a different receiver version.
            entry.async_on_unload(runtime.register_connection_state_callback(discover_on_connect))
            continue
        controller = runtime.capability_controller
        if runtime.bed_type == BED_TYPE_WSILVER_PRODUCTS or reconciles_on_link(controller):
            # A W.Silver side can be offline at setup without any saved snapshot.
            entry.async_on_unload(runtime.register_capability_entity_callback(discover))
        elif controller is None:
            if runtime.bed_type == "linak" and entry_profile_id(runtime.entry.data) in {
                "linak:tempur_relax", "linak:bed_control_6_2",
            }:
                entry.async_on_unload(runtime.register_controller_state_callback(lambda _state: discover()))
        elif controller.has_dynamic_controller_entities:
            entry.async_on_unload(runtime.register_controller_state_callback(lambda _state: discover()))
    return discover
