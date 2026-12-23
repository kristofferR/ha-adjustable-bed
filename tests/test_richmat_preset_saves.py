"""A preset's button recalls it and its save button saves it, on every app and layout."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.adjustable_bed.beds.dorsal.controller import DorsalController
from custom_components.adjustable_bed.beds.galaxy.catalog import CATALOG as GALAXY
from custom_components.adjustable_bed.beds.goodvibe.catalog import (
    PRODUCTS,
)
from custom_components.adjustable_bed.beds.goodvibe.controller import (
    GOODVIBE_CATALOG,
    GoodVibeController,
    Link,
)
from custom_components.adjustable_bed.beds.rmcontrol.apps import _controls
from custom_components.adjustable_bed.beds.rmcontrol.controller import RmcontrolController
from custom_components.adjustable_bed.card import CardRole
from custom_components.adjustable_bed.profiles import mlily
from custom_components.adjustable_bed.profiles.richmat_remote_apps import products
from tests.hold_lease_wire import virtual_clock
from tests.richmat_remote_apps_vectors import FROZEN
from tests.test_gmmotor import controller as gm_controller
from tests.test_goodvibe import coordinator as coordinator

STOP = 0x6E
GOODVIBE_IDS = {product.label: key for key, product in reversed(PRODUCTS.items())}


def _build(app: str, layout: str, coordinator: Any) -> tuple[Any, Callable[[], list[int]]]:
    """The app's controller for one layout, and the operands it has sent."""
    write = coordinator.client.write_gatt_char
    write.reset_mock()

    def sent() -> list[int]:
        frames = [call.args[1] for call in write.await_args_list]
        return [frame[3] for frame in frames if frame[3] != STOP]

    link = Link(
        coordinator.client,
        SimpleNamespace(uuid="tx", properties=["write"], handle=1),
        SimpleNamespace(uuid="rx", properties=["notify"], handle=2),
        False,
    )
    if app in ("goodvibe", "galaxy", "mlily"):
        catalog = {"goodvibe": GOODVIBE_CATALOG, "galaxy": GALAXY}.get(app) or mlily.catalog()
        key = {"goodvibe": GOODVIBE_IDS[layout], "galaxy": layout}.get(app, layout.lower())
        shared = GoodVibeController(coordinator, profile=key, catalog=catalog)
        shared._link = link
        return shared, sent
    if app == "dorsal":
        dorsal = DorsalController(coordinator, "cprn", layout)
        dorsal._live = lambda: link
        dorsal._send = AsyncMock()
        dorsal._wire = lambda opcode, _link, fixed=False: bytes((opcode[1],))
        return dorsal, lambda: [
            c.args[1][0] for c in dorsal._send.await_args_list if c.args[1][0] != STOP
        ]
    other: Any = (
        gm_controller(layout)
        if app == "gmmotor"
        else RmcontrolController(coordinator, layout, is_wilinke=True)
    )
    other.write_command = AsyncMock()
    return other, lambda: [
        c.args[0][3] for c in other.write_command.await_args_list if c.args[0][3] != STOP
    ]


def _button(controller: Any, name: str, *, save: bool) -> Callable[[Any], Awaitable[None]]:
    """The one button shown for ``name`` with the wanted role."""
    found = [
        spec.press_fn
        for spec in controller.controller_button_specs
        if spec.card is not None
        and (spec.card.role is CardRole.SAVE) is save
        and spec.name.lower() == ("save " + name if save else name).lower()
    ]
    assert len(found) == 1, (name, save, [s.name for s in controller.controller_button_specs])
    return found[0]


@pytest.mark.parametrize("app", ["goodvibe", "galaxy", "mlily", "gmmotor", "rmcontrol", "dorsal"])
@pytest.mark.parametrize(
    ("layout", "name", "recall", "store"),
    [
        # The layout lists the save as a second control under the preset's name.
        ("HCRM", "Memory position 1", 0x2E, 0x2B),
        ("VXRM", "Memory position 3", 0x30, 0x2D),
        ("MMRM", "Memory position 2", 0x2F, 0x2C),
        # A tap saves and a long press recalls.
        ("FIRM", "Reading position", 0xF2, 0xF3),
        ("FRRM", "Deep sleep position", 0xF6, 0xF7),
    ],
)
async def test_the_button_does_what_its_name_says(coordinator, app, layout, name, recall, store):
    for save, operand in ((False, recall), (True, store)):
        controller, sent = _build(app, layout, coordinator)
        press = _button(controller, name, save=save)
        with virtual_clock():
            await press(controller)
        assert sent() == [operand]


@pytest.mark.parametrize("layout", ["HCRM", "OMRM", "VXRM"])
async def test_a_dorsal_memory_recall_never_saves(coordinator, layout):
    controller, sent = _build("dorsal", layout, coordinator)
    await controller.preset_memory(1)
    assert sent() == [0x2E]
    await controller.program_memory(1)
    assert sent() == [0x2E, 0x2B]


@pytest.mark.parametrize(("layout", "other"), [("FIRM", "Recline"), ("FRRM", "Relax")])
def test_the_remote_apps_recall_with_a_buttons_own_key(layout, other):
    remote = next(p[layout] for a in FROZEN["products"] if layout in (p := products(a)))
    controls = _controls(remote)
    assert (controls["ReadingPosition"].code, controls["ReadingPosition"].save) == (0xF2, 0xF3)
    assert (controls[other + "Position"].code, controls[other + "Position"].save) == (0xF6, 0xF7)


async def test_gm_control_saves_once_while_memory_is_armed(coordinator):
    controller, sent = _build("gmmotor", "E3RM", coordinator)
    controls = {a.material.name: f"gm_{i}" for i, a in enumerate(controller.profile.controls)}
    with virtual_clock():
        await controller.hold_control(controls["deviceFunctionItemMemory"], 0)
        await controller.hold_control(controls["deviceFunctionItemMemoryPosition1"], 1000)
        # Repeating the recall straight after the save is not what the app does.
        assert sent()[1:] == [0x2B]
        await controller.hold_control(controls["deviceFunctionItemMemoryPosition1"], 300)
    assert sent()[2:] == [0x2E] * 3


@pytest.mark.parametrize("layout", ["BRRM", "YFRM", "YGRM"])
async def test_a_gm_control_save_that_sends_nothing_yet_is_unavailable(coordinator, layout):
    controller, sent = _build("gmmotor", layout, coordinator)
    save = next(
        s for s in controller.controller_button_specs if s.name == "Save Memory position 1"
    )
    arm = next(
        s for s in controller.controller_button_specs if s.name == "Foot up and head down"
    )
    with virtual_clock():
        assert not controller.controller_button_available(save.key)
        await arm.press_fn(controller)
        assert controller.controller_button_available(save.key)
        await save.press_fn(controller)
    assert sent()[1:] == [0x2B]


@pytest.mark.parametrize("layout", ["HCRM", "OMRM", "VXRM", "MMRM", "R2RM"])
def test_an_existing_rmcontrol_owner_gets_the_recall_and_the_save(coordinator, layout):
    """Earlier releases created the second of the two as a disabled extra."""
    controller, _ = _build("rmcontrol", layout, coordinator)
    keys = {
        name: next(s.key for s in controller.controller_button_specs if s.name == name)
        for name in ("Memory position 1", "Save Memory position 1")
    }
    assert {("button", key) for key in keys.values()} <= controller.newly_enabled_entities


def test_a_zero_gravity_key_that_saves_memory_2_says_so(coordinator):
    """R2RM sends 0x45 for both on a single-byte receiver; the released button stays, disabled."""
    controller = RmcontrolController(coordinator, "R2RM", is_wilinke=False)
    spec = next(s for s in controller.controller_button_specs if "memorylist_itemzerogravity" in s.key)
    assert (spec.name, spec.entity_registry_enabled_default) == ("Save Memory position 2", False)
