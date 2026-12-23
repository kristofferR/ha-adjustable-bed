"""One lost STOP write must not cost the other motors, sides or repeats theirs.

A STOP that takes several writes has them for a reason: each covers another
motor or side, or repeats the frame in case one gets lost.
"""

import asyncio

import pytest
from bleak.exc import BleakError
from freezegun import freeze_time

from scripts import wire_inputs, wire_snapshot

OWN_FRAMES = {
    "ahb_mybed_pump": "left and right pump",
    "comfort_enhancements": "motors, then a running preset",
    "flexispot:eb703": "one per motor",
    "jiecang_app:dreamotion:standard_2:g1": "both receiver formats",
    "kingsdown": "left and right pump",
    "richmat_classic_apps:baseremote:BURM": "one per base",
    "symphony:13:4": "the elevation motor's format, then the page's",
    "taly:hub-a3": "one per base",
    "truemotion:B202": "motors, then head and foot massage",
}
REPEATS = (
    "air_pedic:ras",
    "bedgear",
    "furnimove:83126",
    "ifit",
    "jalon_bed",
    "leggett_okin:prodigy2l_r0",
    "motomotion",
    "motosleep",
    "nerum",
    "okin_cst",
    "restonic",
    "suta:SUTA-B201*",
    "timotion_ahf",
    "zinus",
)


async def stop(
    scenario_id: str, *, lost: int | None = None, drop: bool = False
) -> tuple[list[str], str]:
    """Press Stop on a bed whose ``lost``-th write fails, or whose link drops after the first."""
    scenario, layout = wire_inputs.case(scenario_id)
    with freeze_time(wire_snapshot.FROZEN_NOW, real_asyncio=True) as frozen:
        clock = wire_snapshot.FakeClock(frozen)
        recorder = wire_snapshot.Recorder(clock)
        with (
            wire_snapshot.deterministic_process_state(scenario.bcrypt_salt, memory_store=False),
            wire_snapshot.virtual_time(clock),
        ):
            running = set(asyncio.all_tasks())
            scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
            controller = await wire_snapshot._build(scenario, client)
            await wire_snapshot._connect(controller, recorder, clock)
            await asyncio.sleep(1)
            attempts: list[str] = []
            deliver = client.write_gatt_char

            async def write(char, data, response=None):
                attempts.append(bytes(data).hex())
                if len(attempts) - 1 == lost:
                    raise BleakError("lost")
                await deliver(char, data, response)
                if drop:
                    client.is_connected = False
                    asyncio.get_running_loop().call_soon(controller.on_disconnect)

            client.write_gatt_char = write
            result = await wire_snapshot._run_command(
                controller, recorder, clock, lambda ctrl: ctrl.stop_all()
            )
            await wire_snapshot._cancel_strays(running)
            return attempts, result["status"]


@pytest.mark.parametrize("scenario_id", [*OWN_FRAMES, *REPEATS])
async def test_a_lost_stop_write_never_skips_the_rest(scenario_id: str) -> None:
    complete, status = await stop(scenario_id)
    assert status == "ok"
    assert len(complete) > 1
    assert (len(set(complete)) > 1) is (scenario_id in OWN_FRAMES)
    assert await stop(scenario_id, lost=0) == (complete, "error")


@pytest.mark.parametrize("scenario_id", OWN_FRAMES)
async def test_a_stop_cut_off_by_a_lost_link_is_reported(scenario_id: str) -> None:
    attempts, status = await stop(scenario_id, drop=True)
    assert (len(attempts), status) == (1, "error")
