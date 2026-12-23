"""King Care frames, wrapping, replies and the advertised model rules."""

from datetime import time

import pytest

from custom_components.adjustable_bed.codec import king_care as wire
from custom_components.adjustable_bed.profiles import king_care as app
from tests import king_care_vectors as v


@pytest.mark.parametrize(("name", "request_", "literal"), [*v.SHARED, *v.OWN])
def test_requests(name, request_, literal):
    assert request_.data == literal, name
    assert wire.unwrap(wire.wrap(literal)) == literal


@pytest.mark.parametrize(("payload", "frame"), v.WRAPPED)
def test_wrapped_text(payload, frame):
    assert wire.wrap(payload).hex() == frame


@pytest.mark.parametrize("frame", ["", "fe32", "fe3230", "fe32303078", "fe323030373c4354"])
def test_truncated_wrapping_is_dropped(frame):
    assert wire.unwrap(bytes.fromhex(frame)) is None


@pytest.mark.parametrize(("text", "replies"), v.REPLIES)
def test_replies(text, replies):
    assert wire.parse(text) == replies


def test_all_saved_levels_in_one_reply():
    levels = {(r.op, r.side): r.value for r in wire.parse("<UZ234123496789123>")}
    assert len(levels) == 15
    assert [levels["UM", side] for side in "LRC"] == [2, 3, 4]
    assert [levels["U" + zone, "R"] for zone in "SWHC"] == [9, 6, 7, 8]


def test_alarm_list_accepts_brackets_around_the_whole_list():
    """The app looks for records inside the list, with or without their own brackets."""
    ops = [r.value for r in wire.parse("<ARS><ARL01107001111100><ARE>")]
    assert ops[0] == "S" and ops[2] == "E" and ops[1].at == time(7)
    assert [r.value for r in wire.parse("<ARSARL0110700111><ARE>")] == ["S", None, "E"]


@pytest.mark.parametrize(
    ("name", "model", "wrapped"),
    [
        ("King-IS12345", "s5_single", False),
        ("king-ik12345", "s5_double", False),
        ("COWAY-IK12345", "s5_double", False),
        ("King-WS12345", "s7_single", False),
        ("COWAY-WK12345", "s7_double", False),
        ("COWAY-BS12345", "s5_single", True),
        ("COWAY-BK12345", "s5_double", True),
        ("COWAY-DS12345", "s7_single", True),
        ("COWAY-DK12345", "s7_double", True),
    ],
)
def test_names_select_model_and_route(name, model, wrapped):
    assert app.identify(name, None) == model
    both = {uuid for t in (app.PLAIN, app.WRAPPED) for uuid in (t.write, t.notify)}
    assert app.transport(name, both).wrapped is wrapped


def _payload(code: int) -> bytes:
    digits = ""
    while code:
        code, digit = divmod(code, 36)
        digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[digit] + digits
    return b"\0\0@" + digits.encode()


@pytest.mark.parametrize(
    ("code", "size", "model"),
    [(code, "S" if m.single else "K", key) for key, m in app.MODELS.items() for code in m.materials],
)
def test_product_codes_select_the_model(code, size, model):
    data = {app.COMPANY: _payload(code)}
    assert app.identify(None, data) == model
    assert app.identify(f"Bed-I{size}12345", data) == model
    # The registration's size letter, repeated in the name, decides over the code.
    assert app.identify(f"Bed-I{'K' if size == 'S' else 'S'}12345", data) != model


def test_other_products_are_not_king_care():
    assert app.identify("COWAY-EK12345", None) is None  # S8+ has no setup path.
    assert app.identify("COWAY-EK12345", {app.COMPANY: _payload(4100833)}) is None
    assert app.identify(None, {app.COMPANY: b"\0\0410055"}) is None
    assert app.identify(None, {app.COMPANY: b"\0\0@2FW"}) is None
    assert app.identify("King-Size speaker", {1: _payload(4100551)}) is None


def test_route_follows_the_receiver_when_only_one_exists():
    plain = {app.PLAIN.write}
    wrapped = {app.WRAPPED.write, app.WRAPPED.notify}
    assert app.transport("COWAY-BS12345", plain) is app.PLAIN
    assert app.transport("King-IS12345", wrapped) is app.WRAPPED
    assert app.transport(None, plain | wrapped) is app.PLAIN
    assert app.transport("King-IS12345", {app.WRAPPED.write}) is None
