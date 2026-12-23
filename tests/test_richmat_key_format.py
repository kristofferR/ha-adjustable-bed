"""Richmat apps that know both key formats send the bare code on Nordic UART only.

Their shared key builder is the same function in every app, so a bed that is
wired the other way round receives no key and no Stop at all.
"""

import pytest

from scripts import wire_store


@pytest.mark.parametrize(
    ("family", "nordic", "wilinke"),
    [
        ("richmat", "atlas_lift", "atlas_lift:w1"),
        ("richmat", "topcare", "topcare:w1"),
        ("super_colchones", "super_colchones", "super_colchones:afeg302:w1"),
        ("dreamsense", "dreamsense", "dreamsense:gatt:1"),
        ("dreamsense", "flexx_motion:blue:gatt:0", "flexx_motion:blue:gatt:1"),
    ],
)
def test_movement_and_stop_are_bare_on_nordic_and_framed_elsewhere(
    family: str, nordic: str, wilinke: str
) -> None:
    cases = wire_store.load(family=family)["scenarios"]
    for sid, head_up, stop in ((nordic, "24", "6e"), (wilinke, "6e01002493", "6e01006edd")):
        commands = cases[sid]["commands"]
        assert {row[3] for row in commands["head_up"]["writes"]} == {head_up, stop}, sid
        assert [row[3] for row in commands["stop_all"]["writes"]] == [stop], sid
