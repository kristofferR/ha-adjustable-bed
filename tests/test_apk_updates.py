"""The app update check keeps what matters and never drops what it could not read."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import struct
import sys
import zipfile
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "apk_updates.py"
_SPEC = importlib.util.spec_from_file_location("apk_updates", _PATH)
assert _SPEC and _SPEC.loader
updates = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = updates
_SPEC.loader.exec_module(updates)

Build = updates.Build


def elf(texts: bytes, *, align: int) -> bytes:
    """A 64-bit library whose read-only data starts at a page boundary."""
    data_at = align
    table_at = data_at + len(texts)
    header = bytearray(64)
    header[:5] = b"\x7fELF\x02"
    struct.pack_into("<Q", header, 0x28, table_at)
    struct.pack_into("<2H", header, 0x3A, 64, 2)
    code = struct.pack("<IIQQQQ", 0, 1, 4, 0, 0, 999_999) + bytes(24)
    data = struct.pack("<IIQQQQ", 0, 1, 2, 0, data_at, len(texts)) + bytes(24)
    return bytes(header).ljust(data_at, b"\0") + texts + code + data


def dex(texts: list[str]) -> bytes:
    """A dex file with strings and no classes."""
    offsets, pool = [], b""
    start = 0x70 + 4 * len(texts)
    for text in texts:
        offsets.append(start + len(pool))
        pool += bytes([len(text)]) + text.encode() + b"\0"
    header = bytearray(0x70)
    struct.pack_into("<2I", header, 0x38, len(texts), 0x70)
    return bytes(header) + struct.pack(f"<{len(texts)}I", *offsets) + pool


def apk(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def test_codes_models_and_bed_words_survive_the_noise_filter() -> None:
    fresh = {"QX4417702", "0a1b2c3d4e", "footMassageUp", "blinkTimer"}
    finds = updates.compare(Build(), Build(texts=fresh), noise=fresh)
    assert finds.models == ["QX4417702"]
    assert finds.codes == ["0a1b2c3d4e"]
    assert finds.bed_words == ["footMassageUp"]
    assert finds.other_words == []


def test_backup_and_repeated_digits_are_not_finds() -> None:
    texts = {
        "removeBackupDev",
        "maxbackup",
        "mLongPressBackDown",
        "00000000",
        "0123456789abcdef",
        "SHA-256",
    }
    finds = updates.compare(Build(), Build(texts=texts), noise=set())
    assert not finds.bed_words
    assert not finds.codes
    assert not finds.models


def packed(*texts: str) -> bytes:
    """Texts as a 64-bit Dart snapshot stores them: each behind its length."""
    data = bytes(4)
    for text in texts:
        value = len(text) << 1
        data += bytes([value | 0x80]) if value < 0x80 else bytes([value & 0x7F, value >> 7 | 0x80])
        data += text.encode("latin-1")
    return data + b"\x80"


def test_reads_a_page_aligned_flutter_library_inside_an_xapk(tmp_path: Path) -> None:
    long = "Please open the head or foot massage first, then try again. " * 2
    texts = ["Zero gravity", "_state@123456", long, "Mode détente\nactif", "Lumbar"]
    # Bytes that look like a text, but have no length in front.
    data = packed(*texts, *(f"text number {n}" for n in range(1000))) + b"\x07\x0cQX08-L08\xae\x01"
    apk(tmp_path / "base.apk", {"classes.dex": dex(["hello"])})
    apk(tmp_path / "config.apk", {"lib/arm64-v8a/libapp.so": elf(data, align=16384)})
    bundle = apk(
        tmp_path / "app.xapk",
        {name: (tmp_path / name).read_bytes() for name in ("base.apk", "config.apk")},
    )
    build = updates.read_build([bundle])
    assert build.stack == "Flutter"
    assert not build.unreadable
    assert {"hello", "Zero gravity", "_state", long, "Mode détente\nactif", "Lumbar"} <= build.texts
    assert not any("L08" in text for text in build.texts)


def test_reads_texts_of_a_32_bit_dart_snapshot() -> None:
    data = b"\x32\xe5\x05\x00" + struct.pack("<II", 0x43B29814, 24) + b"Zero Gravity" + b"\x72\xe6"
    assert updates._dart_length(data, 12) == 12


def test_an_unknown_dart_layout_is_reported(tmp_path: Path) -> None:
    library = elf(b"\0Massage on\0" * 2000, align=4096)
    files = {"classes.dex": dex(["hello"]), "lib/arm64-v8a/libapp.so": library}
    assert updates.read_build([apk(tmp_path / "base.apk", files)]).unreadable


@pytest.mark.parametrize(
    "files",
    [
        {"classes.dex": dex(["stub"]), "lib/arm64-v8a/libjiagu.so": b"x"},
        {"assets/readme.txt": b"no code"},
    ],
)
def test_packed_or_missing_code_is_reported(tmp_path: Path, files: dict[str, bytes]) -> None:
    assert updates.read_build([apk(tmp_path / "base.apk", files)]).unreadable


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (b'{"on":  "7", "flat": "2"}', '(changed): adds on: "7"; drops on: "1"'),
        (b'{"on": "1"}', '(changed): drops flat: "2"'),
        (b'{"flat": "2", "on": "1"}', "(changed): only order or layout"),
        (None, '(gone): drops flat: "2"; on: "1"'),
    ],
)
def test_every_table_change_is_listed(new: bytes | None, expected: str) -> None:
    after = {} if new is None else {"a.json": new}
    changes = updates.table_changes({"a.json": b'{"on": "1", "flat": "2"}'}, after)
    assert changes == [f"a.json {expected}"]


def test_values_swapped_between_models_are_listed() -> None:
    old = {
        "a.json": b'{"A": {"cmd": "01"}, "B": {"cmd": "02"}}',
        "b.json": b'[{"id": 1, "cmd": 5}]',
    }
    new = {
        "a.json": b'{"A": {"cmd": "02"}, "B": {"cmd": "01"}}',
        "b.json": b'[{"id": 7, "cmd": 9}, {"id": 1, "cmd": 5}]',
    }
    first, second = updates.table_changes(old, new)
    assert 'adds A.cmd: "02"; B.cmd: "01"' in first
    assert second == "b.json (changed): adds [7].cmd: 9; [7].id: 7"


def test_shipped_databases_are_read_and_other_binaries_reported() -> None:
    def database(command: str) -> bytes:
        with sqlite3.connect(":memory:") as connection:
            connection.execute("create table models (name text, command blob)")
            connection.execute("insert into models values ('A1', ?)", (bytes.fromhex(command),))
            connection.commit()
            return connection.serialize()

    old = {"beds.db": database("0100ff"), "beds.dat.txt": b"\0\x80"}
    new = {"beds.db": database("0100fe"), "beds.dat.txt": b"\0\x81"}
    unread, read = updates.table_changes(old, new)
    assert unread == "beds.dat.txt (changed): **could not be read**"
    assert "adds models: ('A1', b'\\x01\\x00\\xfe')" in read


def test_the_full_text_list_holds_every_table_change() -> None:
    table = {f"model {number}": number for number in range(60)}
    new = Build(tables={"models.json": json.dumps(table).encode()})
    finds = updates.compare(Build(), new, noise=set())
    assert "35 more" in finds.tables[0]
    assert all(f"model {number}: {number}" in finds.full_tables[0] for number in range(60))


def test_a_changed_native_library_is_listed(tmp_path: Path) -> None:
    def build(name: str, command_library: bytes) -> updates.Build:
        files = {"classes.dex": dex(["hello"]), "lib/arm64-v8a/libsame.so": b"same"}
        files["lib/arm64-v8a/libcommands.so"] = command_library
        return updates.read_build([apk(tmp_path / name, files)])

    finds = updates.compare(build("old.apk", b"one"), build("new.apk", b"two"), noise=set())
    assert finds.libraries == ["libcommands.so"]


MERGED = "| 024 | MERGED | Bed · `com.a.bed` | 1.0 (10) | [PR #1](x) |"
CLUSTER = "| 061 | MERGED | `cluster-003` · `com.b.one`, `com.b.two` | 1.1 (3), 2.0 (7) | x |"


def listing(code: int) -> updates.Listing:
    return updates.Listing(title="Bed", code=code, name="9", updated="Dec 1, 2026", notes="")


def newer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str, runs=(), judged=None):
    monkeypatch.setattr(
        updates, "play_listings", lambda packages: {name: listing(20) for name in packages}
    )
    state = updates.State(tmp_path)
    state.judged = judged or {}
    found = updates.newer_builds(updates.tracker_rows(body), dict(runs), state)
    return {package: update.known for package, update in found.items()}


def test_cluster_members_keep_their_own_versions(monkeypatch, tmp_path) -> None:
    assert newer(monkeypatch, tmp_path, f"{MERGED}\n{CLUSTER}") == {
        "com.a.bed": 10,
        "com.b.one": 3,
        "com.b.two": 7,
    }


def test_audited_judged_and_open_builds_are_not_new(monkeypatch, tmp_path) -> None:
    body = f"{MERGED}\n{CLUSTER}"
    others = {"com.b.one": 3, "com.b.two": 7}
    runs = {"com.a.bed": [updates.Run(20, tmp_path, analyzed=True)]}
    assert newer(monkeypatch, tmp_path, body, runs) == others
    assert newer(monkeypatch, tmp_path, body, judged={"com.a.bed": {"code": 20}}) == others
    runs = {"com.c.early": [updates.Run(5, tmp_path, analyzed=True)]}
    assert newer(monkeypatch, tmp_path, body, runs) == {**others, "com.a.bed": 10, "com.c.early": 5}
    # Input that was only collected says nothing about what we know.
    runs = {
        package: [updates.Run(20, tmp_path, analyzed=False)]
        for package in ("com.a.bed", "com.d.new")
    }
    assert newer(monkeypatch, tmp_path, body, runs) == {**others, "com.a.bed": 10}
    queued = "| A9 | QUEUED | Bed · `com.a.bed` | — | 1.5 (15) | Update of 024: x |"
    assert newer(monkeypatch, tmp_path, f"{body}\n{queued}") == others


def test_a_partial_play_answer_stops_the_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(updates, "play_listings", lambda packages: {"com.a.bed": listing(10)})
    state = updates.State(tmp_path)
    state.on_play = ["com.a.bed", "com.b.one", "com.b.two"]
    with pytest.raises(RuntimeError, match="left out 2 of 3"):
        updates.newer_builds(updates.tracker_rows(f"{MERGED}\n{CLUSTER}"), {}, state)
    # Apps that wait in the queue are not asked for, so they are not missing.
    updates.newer_builds(updates.tracker_rows(MERGED), {}, state)
    assert state.on_play == ["com.a.bed"]


def update(code: int, known: int) -> updates.Update:
    return updates.Update("Bed", code, "9", "Dec 1, 2026", "", order="024", known=known)


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> updates.State:
    monkeypatch.setattr(updates, "library", lambda: tmp_path)
    monkeypatch.setattr(updates, "fetch", lambda package, code, target: target.is_dir())
    monkeypatch.setattr(updates, "known_here", lambda finds: {})
    (tmp_path / "digests").mkdir()
    return updates.State(tmp_path)


def add_build(state: updates.State, code: int, texts: list[str]) -> None:
    folder = state.build_dir("com.a.bed", code)
    folder.mkdir(parents=True)
    apk(folder / "base.apk", {"classes.dex": dex(texts)})


def prepare(state: updates.State, new: updates.Update) -> str:
    updates.prepare("com.a.bed", new, state, [], updates.Noise(state.folder / "noise.sqlite"))
    digest = state.digest("com.a.bed")
    return digest.read_text() if digest.exists() else ""


def test_a_newer_build_does_not_hide_an_unjudged_one(state: updates.State) -> None:
    add_build(state, 10, ["footUpLeft"])
    add_build(state, 11, ["footUpLeft", "lumbarNew"])
    add_build(state, 12, ["footUpLeft", "lumbarNew", "pillowNew"])
    assert "lumbarNew" in prepare(state, update(11, known=10))
    digest = prepare(state, update(12, known=10))
    assert "lumbarNew" in digest and "pillowNew" in digest and "footUpLeft" not in digest


def test_an_unreadable_build_is_reported_and_does_not_stop_the_run(state: updates.State) -> None:
    folder = state.build_dir("com.a.bed", 11)
    folder.mkdir(parents=True)
    (folder / "base.apk").write_bytes(b"not a zip")
    assert "**Could not compare**: BadZipFile" in prepare(state, update(11, known=10))
    assert state.waiting["com.a.bed"]["code"] == 11


def test_a_refused_download_is_retried_before_it_is_reported(state: updates.State) -> None:
    assert prepare(state, update(11, known=10)) == ""
    assert not state.waiting
    state.missing["com.a.bed"]["since"] = "2026-01-01T00:00:00+00:00"
    assert "**Could not compare**" in prepare(state, update(11, known=10))
    assert state.waiting["com.a.bed"]["code"] == 11
    assert not state.missing


def test_a_missing_old_build_is_not_a_clean_comparison(state: updates.State) -> None:
    add_build(state, 11, ["lumbarNew"])
    digest = prepare(state, update(11, known=10))
    assert "**Could not compare**: no old build" in digest and "lumbarNew" in digest


def test_a_dropped_release_call_shows_its_class() -> None:
    def build(*shapes: tuple[str, int]) -> updates.Build:
        methods = updates.Counter(shape for _, shape in shapes)
        return Build(methods=methods, classes=set(shapes))

    # The same shape in another class must not hide the change.
    old = build(("a/Remote", 1), ("a/Other", 2))
    new = build(("a/Remote", 2), ("a/Other", 2))
    assert updates.compare(old, new, noise=set()).classes == ["a/Remote"]
    # Nothing replaces a deleted method.
    gone = build(("a/Other", 2))
    assert updates.compare(old, gone, noise=set()).classes == ["a/Remote"]


def method_shape(units: list[int]) -> set[tuple[str, int]]:
    code = struct.pack("<4H2I", 1, 1, 1, 0, 0, len(units)) + struct.pack(f"<{len(units)}H", *units)
    build = Build()
    updates._read_method(code, 0, [], ["sendStop"], "La/Remote;", build)
    return build.classes


def test_a_repeated_call_changes_the_method() -> None:
    def calls(times: int) -> list[int]:
        return [0x106E, 0, 0] * times + [0x0E]  # invoke-virtual method 0, then return

    assert method_shape(calls(1)) == method_shape(calls(1)) != method_shape(calls(2))


def test_changed_switch_cases_change_the_method() -> None:
    def listed(first: int, second: int) -> list[int]:
        return [0x0E, 0x200, 2, first, 0, second, 0, 4, 0, 8, 0]

    def ranged(first: int) -> list[int]:
        return [0x0E, 0x100, 2, first, 0, 4, 0, 8, 0]

    assert method_shape(listed(5, 9)) != method_shape(listed(5, 12))
    assert method_shape(ranged(5)) == method_shape(listed(5, 6)) != method_shape(ranged(7))


def test_a_changed_starting_value_of_a_field_shows_its_class() -> None:
    def build(name: str, delay: int) -> updates.Build:
        header = bytearray(0x70)
        struct.pack_into("<4I", header, 0x38, 1, 0x70, 1, 0x74)  # one string, one type
        struct.pack_into("<2I", header, 0x60, 1, 0x78)  # one class
        record = struct.pack("<8I", 0, 1, 0, 0, 0, 0, 0x98, 0x9C)
        no_methods, one_integer = bytes(4), bytes([1, 0x04, delay, 0])
        text = bytes([len(name)]) + name.encode() + b"\0"
        data = (
            bytes(header) + struct.pack("<2I", 0xA0, 0) + record + no_methods + one_integer + text
        )
        result = Build()
        updates.read_dex(data, result)
        return result

    # An app may keep its own code below net/ or org/.
    for package in ("com/bed", "net/bed", "org/bed"):
        name = f"{package}/Timing"
        finds = updates.compare(build(f"L{name};", 50), build(f"L{name};", 100), noise=set())
        assert finds.classes == [name]


def test_classes_shared_by_vendors_come_last() -> None:
    new = Build(classes={("lib/Shared", 1), ("lib/Shared", 2), ("a/Remote", 3)})
    finds = updates.compare(Build(), new, noise={"Llib/Shared;"})
    assert finds.classes == ["a/Remote", "lib/Shared"]


def test_a_repeated_verdict_reuses_the_queue_row(monkeypatch: pytest.MonkeyPatch) -> None:
    row = "| A9 | QUEUED | Bed · `com.a.bed` | — | 9 (11) | Update of 024: pillow |"
    monkeypatch.setattr(updates, "tracker_body", lambda issue: f"{MERGED}\n{row}")
    monkeypatch.setattr(updates, "run", lambda *_, **__: pytest.fail("edited the tracker"))
    assert updates.add_to_queue("com.a.bed", {"code": 11}, "pillow") == "A9"


def test_queue_row_goes_after_the_last_row_only() -> None:
    body = f"## Queue\n\n{MERGED}\n{CLUSTER}\n<!-- end -->\n\n## Definition of done\n"
    result = updates.with_queue_row(body, "A9", ["QUEUED", "Bed"]).splitlines()
    assert result.index("| A9 | QUEUED | Bed |") == result.index(CLUSTER) + 1
    assert len(result) == len(body.splitlines()) + 1


def test_parses_a_play_details_block() -> None:
    text = """=== com.a.bed
title: Some(
    "Bed",
),
version_code: Some(
    24,
),
version_string: Some(
    "1.2.0",
),
recent_changes_html: Some(
    "New bed type<br>It\\'s faster &amp; better",
),
=== com.gone.app
NONE
"""
    assert updates.parse_details(text) == {
        "com.a.bed": updates.Listing("Bed", 24, "1.2.0", "", "New bed type / It's faster & better")
    }
