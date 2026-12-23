"""What every offline controller variant builds, checked where Home Assistant or the card would break."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from itertools import islice

import pytest

from custom_components.adjustable_bed.entity_retypes import RETYPES
from tests.card_placements import runtime_variants
from tests.entity_surface import shown_devices
from tests.entity_translation_reachability import (
    entity_strings,
    factory_controllers,
    missing_translations,
)

# Building every variant takes minutes, so the parts spread over workers and CI shards.
PARTS = 4


@pytest.mark.parametrize("part", range(PARTS))
async def test_no_device_builds_an_entity_that_breaks(part: int) -> None:
    """Three faults no variant may have.

    - Home Assistant drops the second entity with a unique ID it already has.
    - The card's hold path sends without its dialog, so a confirmed button never holds.
    - A retyped entity's old version is gone: building both, the registry sweep keeps both.
    """
    retyped = {
        (retype.old_domain, retype.old_key)
        for retype in RETYPES
        if not retype.keep_on and not retype.only_on
    }
    duplicated, held, old = set(), set(), set()
    for device in shown_devices(
        islice(runtime_variants(await factory_controllers()), part, None, PARTS)
    ):
        ids = Counter((entity.domain, entity.unique_id) for entity in device.entities)
        duplicated |= {(device.bed, key) for key, count in ids.items() if count > 1}
        held |= {
            (device.bed, entity.name)
            for entity in device.entities
            if entity.requires_confirmation and entity.held
        }
        old |= {
            (device.bed, *key)
            for domain, unique_id in ids
            if (key := (domain, (unique_id or "").removeprefix("aa:"))) in retyped
        }
    assert (duplicated, held, old) == (set(), set(), set())


async def test_v5_builds_every_retyped_entity() -> None:
    """A retype row pointing at nothing loses the settings."""
    wanted = defaultdict(set)
    for retype in RETYPES:
        wanted[retype.new_domain].add(retype.new_key)
    variants = list(runtime_variants(await factory_controllers()))
    # One platform at a time, only until its keys are found: building them all takes minutes.
    for domain, missing in wanted.items():
        with closing(shown_devices(variants, {domain})) as devices:
            for device in devices:
                missing -= {
                    (entity.unique_id or "").removeprefix("aa:") for entity in device.entities
                }
                if not missing:
                    break
    assert {domain: missing for domain, missing in wanted.items() if missing} == {}


async def test_every_key_an_entity_can_be_given_is_translated() -> None:
    """A missing key names the entity after its device alone, such as "Bed Left" (#711)."""
    assert (
        missing_translations(entity_strings(), runtime_variants(await factory_controllers())) == {}
    )
