"""Frozen BLE Adapter and UMEC BLE Adapter vectors."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.codec import avek
from custom_components.adjustable_bed.codec.aminach import adapter_response
from custom_components.adjustable_bed.config_flow import _profile_answers, _profile_question_schema
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profiles import moteck_tba3 as app
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/avek/moteck-tba3-vectors.json").read_text()
)


@pytest.mark.parametrize(
    ("vector_id", "action", "inputs", "literal"),
    [vector for vectors in VECTORS.values() for vector in vectors],
)
def test_avek_codec(vector_id, action, inputs, literal):
    expected = bytes.fromhex(literal)
    if action in ("address_response", "session_address_reply"):
        assert adapter_response(inputs.get("address") or inputs["adapter_address"]) == expected
    elif action in ("address_request", "session_address_request_match"):
        data = bytes.fromhex(inputs.get("notification") or inputs["notification_hex"])
        assert data == expected == avek.IDENTITY_REQUEST
    else:
        assert avek.control(int.from_bytes(expected[5:7], "little")) == expected, vector_id


@pytest.mark.parametrize(
    ("action", "inputs", "literal"),
    [
        (action, inputs, literal)
        for vectors in VECTORS.values()
        for _, action, inputs, literal in vectors
        if "class_id" in inputs
    ],
)
def test_layout_applies_frozen_motor_assignments(action, inputs, literal):
    mapping = inputs.get("mapping", {axis: i + 1 for axis, i in inputs.get("axes", {}).items()})
    reverse = inputs.get("reversed_motors", [i + 1 for i in inputs.get("reverse", ())])
    settings = {
        app.MOTOR_FIELDS["legs" if axis == "foot" else axis]: motor
        for axis, motor in mapping.items()
    }
    settings.update({const.CONF_REVERSE_MOTORS[motor - 1]: True for motor in reverse})
    layout = app.LAYOUTS[str(inputs["class_id"])]
    assert layout.frame(action.replace("foot_", "legs_"), settings) == bytes.fromhex(literal)


@pytest.mark.parametrize("bed_type", const.MOTECK_TBA3_BED_TYPES)
def test_setup_owns_layout_axes_and_preserves_hidden_reversals(bed_type):
    before = {
        const.CONF_BED_TYPE: bed_type, const.CONF_PRODUCT_TYPE: "3",
        app.MOTOR_FIELDS["head"]: 3, const.CONF_REVERSE_MOTORS[0]: True,
    }
    profile = setup_profile_for(before)
    assert profile is not None
    new_layout = profile.staged(before, {const.CONF_PRODUCT_TYPE: "4"})
    assert app.MOTOR_FIELDS["head"] not in new_layout
    assert const.CONF_REVERSE_MOTORS[0] in new_layout
    assert profile.settled(new_layout)[const.CONF_MOTOR_COUNT] == 2
    assert profile.settled(new_layout)[const.CONF_MOTOR_PULSE_DELAY_MS] == 80
    assert profile.settled(before)[const.CONF_MOTOR_PULSE_DELAY_MS] == (
        120 if bed_type == const.BED_TYPE_UMEC_TBA3 else 80
    )


@pytest.mark.parametrize("name", ["TBA3-demo", "TBA4-demo"])
def test_discovery_offers_apps_without_selecting_a_layout(name):
    info = SimpleNamespace(
        name=name, address="AA:BB:CC:DD:EE:FF", service_uuids=[avek.SERVICE_UUID],
        manufacturer_data={},
    )
    result = detect_bed_type_detailed(info)
    assert result.confidence < 0.85
    assert set(const.MOTECK_TBA3_BED_TYPES) <= {result.bed_type, *(result.ambiguous_types or ())}


def test_layout_change_saves_motor_choices_from_the_same_form(hass):
    before = {
        const.CONF_BED_TYPE: const.BED_TYPE_MOTECK_TBA3,
        const.CONF_PRODUCT_TYPE: "2",
        app.MOTOR_FIELDS["back"]: 2,
    }
    profile = setup_profile_for(before)
    assert profile is not None
    context = FlowContext(hass)
    schema = {marker.schema: validator for marker, validator in
              _profile_question_schema(profile, before, context).items()}
    head, back, foot = (f"{app.MOTOR_FIELDS[axis]}_5" for axis in ("head", "back", "legs"))
    assert schema[back]("3") == 3  # The three-motor selection is already available.
    answers = _profile_answers(
        profile,
        {const.CONF_PRODUCT_TYPE: "5", head: "2", back: "3", foot: "1"},
        before,
        context,
    )
    stored = profile.staged(before, answers)
    assert stored[const.CONF_PRODUCT_TYPE] == "5"
    assert [stored[key] for key in app.MOTOR_FIELDS.values()] == [2, 3, 1]
    assert all(key not in stored for key in (head, back, foot))
    assert app.layout_for(stored).frame("back_up", stored) == bytes.fromhex("B0 05 10 00 C0 00 80 05")
