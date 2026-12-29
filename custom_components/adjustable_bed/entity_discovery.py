"""Add late-discovered controller entities without reconnecting or reloading HA."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.entity import Entity

from .beds.lifecycle import CapabilitySnapshotPolicy
from .const import BED_TYPE_MEISE_MOTION, BED_TYPE_MOTOSLEEP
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
    """Register initial entities, then add each newly proven capability once.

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
    async_add_entities.publish(record, (entity.unique_id for entity in entities))
    async_add_entities.add_published(entities)

    def discover() -> None:
        candidates = build()
        identities = {entity.unique_id for entity in candidates}
        for runtime in (coordinator, *additional_coordinators):
            with controller_side_scope(runtime):
                controller = runtime.capability_controller
                if controller is None or not controller.controller_entity_discovery_complete:
                    # A queued sweep can outlive this live controller and see
                    # a complete offline cache. Keep previously built rows
                    # until a complete discovery can authoritatively replace them.
                    identities.update(known)
                    break
        async_add_entities.publish(record, identities)
        # Forget added entities whose rows a sweep retired, so they can return.
        for identity, entity in list(known.items()):
            if (
                identity is not None
                and entity.entity_id
                and not async_add_entities.has_row(identity)
            ):
                del known[identity]
        additions = [entity for entity in candidates if entity.unique_id not in known]
        known.update((entity.unique_id, entity) for entity in additions)
        async_add_entities.add_published(additions)

    def discover_on_connect(connected: bool) -> None:
        if connected:
            discover()

    for runtime in (coordinator, *additional_coordinators):
        if runtime.bed_type in (BED_TYPE_MEISE_MOTION, BED_TYPE_MOTOSLEEP):
            # The live receiver determines these entities, even when a side
            # had no controller at platform setup.
            entry.async_on_unload(runtime.register_connection_state_callback(discover_on_connect))
            continue
        controller = runtime.capability_controller
        if controller is None:
            if runtime.bed_type == "linak" and entry_profile_id(runtime.entry.data) in {
                "linak:tempur_relax", "linak:bed_control_6_2",
            }:
                entry.async_on_unload(runtime.register_controller_state_callback(lambda _state: discover()))
            continue
        if reconciles_on_link(controller):
            entry.async_on_unload(runtime.register_capability_entity_callback(discover))
        elif controller.has_dynamic_controller_entities:
            entry.async_on_unload(runtime.register_controller_state_callback(lambda _state: discover()))
    return discover
