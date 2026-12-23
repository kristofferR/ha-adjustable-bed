"""Find new builds of audited bed apps and show what changed in their bed code.

    apk_updates.py run                                  the weekly timer's command: check,
                                                        download, compare, start an agent
    apk_updates.py check                                list newer builds, download nothing
    apk_updates.py show [PACKAGE]                       print the updates to judge
    apk_updates.py code PACKAGE CLASS...                decompile classes from both builds
    apk_updates.py verdict PACKAGE CODE skip REASON     drop an update
    apk_updates.py verdict PACKAGE CODE queue DETAILS   add it to the #1670 queue

docs/apk-analysis/APP_UPDATES.md describes the process. Everything here is triage: it
decides whether an update deserves an audit and is never protocol evidence.
Standard library only, so the timer needs no environment.
"""

from __future__ import annotations

import argparse
import fcntl
import html
import io
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from collections.abc import Collection, Generator, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import blake2b
from pathlib import Path

REPO = Path(os.environ.get("APK_UPDATES_REPO") or Path(__file__).resolve().parents[1])
# What the agent's worktree and the "already known" search are based on.
REF = os.environ.get("APK_UPDATES_REF") or "origin/main"
GITHUB = "kristofferR/ha-adjustable-bed"
# apkeep, gpdetails and the Play credentials; see APP_UPDATES.md.
PLAY = Path(os.environ.get("APK_PLAY_TOOLS") or Path.home() / ".local/share/apk-play")
PLAY_INI = PLAY / ".cred/horizon-apkeep.ini"
TRACKERS = (436, 1670)
QUEUE = 1670
# Units that still have to be analyzed pick up the latest build anyway.
OPEN_STATUSES = {"QUEUED", "IN PROGRESS", "IN REVIEW"}
# Play refuses some older apps to a new phone, so an older one is tried next.
DEVICES = ("px_9a", "sm_a13_5g", "hw_mate20")
# Who judges the updates. The second one steps in when a model is retired or refused.
JUDGES = (
    ("codex", "gpt-6.2-sol", "reasoningEffort=medium"),
    ("claudeAgent", "claude-opus-5-6", "effort=medium"),
)
# The weekly check has failed for good once it misses two weeks in a row.
BROKEN_AFTER = timedelta(days=13)
# Play refuses apps for other countries. Mirrors usually get the build within weeks.
RETRY_DOWNLOAD = timedelta(days=28)


def run(*command: str | Path, stdin: str | None = None, timeout: int = 300) -> str:
    result = subprocess.run(
        [str(part) for part in command],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(f"{Path(command[0]).name} failed: {result.stderr.strip()[-400:]}")
    return result.stdout


def library() -> Path:
    """The evidence library in the main checkout, from any linked worktree."""
    common = run("git", "-C", REPO, "rev-parse", "--path-format=absolute", "--git-common-dir")
    found = Path(common.strip()).parent / "disassembly/output"
    if not (found / "phase4-early").is_dir():
        raise RuntimeError(f"no evidence library at {found}")
    return found


# --- State -----------------------------------------------------------------------------


class State:
    """`state.json`: verdicts and waiting updates, one record per package."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.file = folder / "state.json"
        data = json.loads(self.file.read_text()) if self.file.exists() else {}
        # Per package: code, name, verdict, reason and date of the last judged build.
        self.judged: dict[str, dict] = data.get("judged", {})
        # Per package: the build that waits for a verdict.
        self.waiting: dict[str, dict] = data.get("waiting", {})
        # Per package: the update that could not be downloaded, and since when.
        self.missing: dict[str, dict] = data.get("missing", {})
        self.last_success: str = data.get("last_success") or now()
        self.on_play: list[str] = data.get("on_play", [])
        self.reported_broken: bool = data.get("reported_broken", False)

    def save(self) -> None:
        data = {key: value for key, value in vars(self).items() if key not in ("folder", "file")}
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
        temporary.replace(self.file)

    def build_dir(self, package: str, code: int) -> Path:
        return self.folder / "builds" / package / str(code)

    def digest(self, package: str) -> Path:
        return self.folder / "digests" / f"{package}.md"


@contextmanager
def locked_state() -> Generator[State]:
    folder = library() / "app-updates"
    for name in ("builds", "digests"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield State(folder)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- Trackers --------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    order: str
    status: str
    app: str
    iphone: str
    packages: tuple[str, ...]
    version: str
    code: int | None


def tracker_body(issue: int) -> str:
    return run(
        "gh", "issue", "view", str(issue), "--repo", GITHUB,
        "--json", "body", "--jq", ".body",
    )  # fmt: skip


def tracker_rows(body: str) -> dict[str, list[Row]]:
    """Queue rows by package. A cluster row gives one entry per member."""
    rows: dict[str, list[Row]] = {}
    for line in body.splitlines():
        if not re.match(r"\| A?\d+ \|", line):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        packages = tuple(re.findall(r"`([A-Za-z]\w*(?:\.\w+)+)`", cells[2]))
        versions = [part.strip() for part in cells[-2].split(", ")]
        for index, package in enumerate(packages):
            version = versions[index] if len(versions) == len(packages) else ""
            code = re.search(r"\((\d+)\)$", version)
            row = Row(
                order=cells[0],
                status=cells[1],
                app=cells[2],
                iphone=cells[3] if len(cells) == 6 else "",
                packages=packages,
                version=version.partition(" (")[0],
                code=int(code[1]) if code else None,
            )
            rows.setdefault(package, []).append(row)
    return rows


def all_rows() -> dict[str, list[Row]]:
    rows: dict[str, list[Row]] = {}
    for issue in TRACKERS:
        for package, found in tracker_rows(tracker_body(issue)).items():
            rows.setdefault(package, []).extend(found)
    if len(rows) < 100:
        raise RuntimeError(f"only {len(rows)} packages found in the trackers")
    return rows


# --- Google Play -----------------------------------------------------------------------


@dataclass(frozen=True)
class Listing:
    title: str
    code: int
    name: str
    updated: str
    notes: str


def parse_details(text: str) -> dict[str, Listing]:
    """Parse gpdetails' debug output, one `=== package` block per app."""

    def value(key: str, block: str) -> str:
        found = re.search(key + r': Some\(\s*"?((?:[^"\\\n]|\\.)*)', block)
        return found[1].strip().rstrip(",") if found else ""

    listings = {}
    for block in re.split(r"^=== ", text, flags=re.M)[1:]:
        package = block.split("\n", 1)[0].strip()
        code = value("version_code", block)
        if code.isdigit():
            notes = html.unescape(value("recent_changes_html", block).replace("<br>", " / "))
            listings[package] = Listing(
                title=value("title", block),
                code=int(code),
                name=value("version_string", block),
                updated=value("info_updated_on", block),
                notes=re.sub(r"\\(.)", r"\1", notes.replace("\\n", " ")),
            )
    return listings


def play_listings(packages: list[str]) -> dict[str, Listing]:
    def details(chunk: list[str]) -> dict[str, Listing]:
        return parse_details(run(PLAY / "gpdetails/gpdetails", PLAY_INI, *chunk, timeout=120))

    chunks = [packages[start : start + 20] for start in range(0, len(packages), 20)]
    listings: dict[str, Listing] = {}
    with ThreadPoolExecutor(2) as pool:
        for found in pool.map(details, chunks):
            listings |= found
    return listings


def version_code(apk: Path) -> int | None:
    badging = subprocess.run(
        ["aapt", "dump", "badging", str(apk)], capture_output=True, text=True, errors="replace"
    ).stdout
    found = re.search(r"versionCode='(\d+)'", badging)
    return int(found[1]) if found else None


def fetch(package: str, code: int, target: Path) -> bool:
    """Download exactly this build. apkeep exits 0 when Play refuses, so check the files."""
    if target.is_dir():
        return True
    for source in (*DEVICES, "mirror"):
        with tempfile.TemporaryDirectory(dir=target.parents[1]) as folder:
            staging = Path(folder) / "build"
            staging.mkdir()
            try:
                if source == "mirror":
                    from_mirror(package, staging)
                else:
                    run(PLAY / "apkeep", "-a", package, "-d", "google-play", "-i", PLAY_INI,
                        "--accept-tos", "-o", f"split_apk=true,device={source}", staging,
                        timeout=600)  # fmt: skip
            except RuntimeError, OSError, zipfile.BadZipFile, subprocess.TimeoutExpired:
                continue
            apks = sorted(staging.rglob("*.apk"))
            if apks and version_code(apks[0]) == code:
                target.parent.mkdir(exist_ok=True)
                staging.rename(target)
                return True
    return False


def from_mirror(package: str, folder: Path) -> None:
    """APKPure's latest build. It often lags behind Play, which the caller checks."""
    request = urllib.request.Request(
        f"https://d.apkpure.net/b/XAPK/{package}?version=latest",
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"},
    )
    bundle = folder / f"{package}.apk"
    with urllib.request.urlopen(request, timeout=60) as reply, open(bundle, "wb") as file:
        shutil.copyfileobj(reply, file)
    with zipfile.ZipFile(bundle) as archive:
        parts = [name for name in archive.namelist() if re.fullmatch(r"[^/]+\.apk", name)]
        archive.extractall(folder / "parts", parts)
    if parts:
        bundle.unlink()


# --- Builds we already have ------------------------------------------------------------


_CODE = re.compile(r'"version_?code"\s*:\s*"?(\d+)', re.I)


_REPORTS = ("report/analysis.json", "report/final/analysis.json", "final-report/analysis.json")


@dataclass(frozen=True)
class Run:
    code: int
    folder: Path
    # A run can also stop after only collecting its input.
    analyzed: bool


def audit_runs(evidence: Path) -> dict[str, list[Run]]:
    runs: dict[str, list[Run]] = {}
    for folder in (evidence / "phase4-early").iterdir():
        package = folder.name.partition("-")[0]
        if "." not in package:
            continue
        analyzed = any((folder / name).exists() for name in _REPORTS)
        for name in ("input/identity.json", *_REPORTS):
            try:
                with open(folder / name, errors="replace") as file:
                    found = _CODE.search(file.read(300_000))
            except OSError:
                continue
            if found:
                runs.setdefault(package, []).append(Run(int(found[1]), folder, analyzed))
                break
    return runs


def packages_in(folder: Path) -> list[Path]:
    """APK files of one run's input, without its analysis tooling."""
    files = []
    for root, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if name != "tooling"]
        files += [Path(root, n) for n in names if n.endswith((".apk", ".xapk", ".apks", ".apkm"))]
    return files


def old_build(
    package: str, newest: int, state: State, runs: list[Run], evidence: Path
) -> tuple[int, list[Path]] | None:
    """The latest build on disk up to `newest`, the last one analyzed or judged."""
    folders = [(run.code, run.folder / "input") for run in runs if run.code <= newest]
    kept = state.folder / "builds" / package
    if kept.is_dir():
        folders += [(int(p.name), p) for p in kept.iterdir() if int(p.name) <= newest]
    for code, folder in sorted(folders, key=lambda item: -item[0]):
        if files := packages_in(folder):
            return code, files
    archive = evidence.parent / "apk/analyzed"
    for file in sorted(archive.glob(f"*_{package}.*apk"), reverse=True):
        with tempfile.TemporaryDirectory() as folder:
            apk = file
            if file.suffix == ".xapk":
                with zipfile.ZipFile(file) as bundle:
                    names = [name for name in bundle.namelist() if name.endswith(".apk")]
                    apk = Path(bundle.extract(names[0], folder)) if names else file
            code = version_code(apk)
        if code and code <= newest:
            return code, [file]
    return None


# --- Reading a build -------------------------------------------------------------------


@dataclass
class Build:
    """What one build says: its texts and constants, without names or layout."""

    stack: str = "native"
    texts: set[str] = field(default_factory=set)
    arrays: set[str] = field(default_factory=set)
    numbers: set[str] = field(default_factory=set)
    # The app's own methods by what they mention and call, also per class.
    methods: Counter[int] = field(default_factory=Counter)
    classes: set[tuple[str, int]] = field(default_factory=set)
    tables: dict[str, bytes] = field(default_factory=dict)
    # Per native library, its checksum for each processor.
    libraries: dict[str, dict[str, bytes]] = field(default_factory=dict)
    unreadable: str = ""

    def everything(self) -> set[str]:
        return self.texts | self.arrays | self.numbers | self.libraries.keys()


_PACKERS = re.compile(
    r"lib(jiagu|shell|SecShell|DexHelper|secexe|execmain|protectClass|nqshield|chaosvmp|tup|ddog"
    r"|mobisec|NSaferOnly|baiduprotect|x3g|nesec)\w*\.so$"
)
_TABLE = re.compile(r"assets/.*\.(json|csv|xml|db|txt|properties|plist|lua)$")
_SCRIPT = re.compile(r"assets/(index\.android\.bundle|.*\.(js|jsbundle|bundle))$")
_HERMES = b"\xc6\x1f\xbc\x03"


def members(files: Iterable[Path]) -> Iterator[tuple[str, bytes]]:
    """Every distinct file in the APKs, which may sit inside an XAPK."""
    seen: set[tuple[str, int, int]] = set()

    def walk(archive: zipfile.ZipFile) -> Iterator[tuple[str, bytes]]:
        for info in archive.infolist():
            key = (info.filename, info.CRC, info.file_size)
            if key in seen or info.is_dir():
                continue
            seen.add(key)
            if info.filename.endswith(".apk") and "/" not in info.filename:
                with zipfile.ZipFile(io.BytesIO(archive.read(info))) as inner:
                    yield from walk(inner)
            elif info.filename.startswith("lib/") and not info.filename.endswith("/libapp.so"):
                # Other native code is not read, only checked for changes.
                yield info.filename, info.CRC.to_bytes(4)
            elif info.filename.startswith(("classes", "assets/", "lib/", "resources.arsc")):
                yield info.filename, archive.read(info)

    for file in files:
        with zipfile.ZipFile(file) as archive:
            yield from walk(archive)


def read_build(files: Iterable[Path]) -> Build:
    build = Build()
    dart: dict[str, bytes] = {}
    code = False
    for name, data in members(files):
        if re.fullmatch(r"classes\d*\.dex", name):
            read_dex(data, build)
            code = True
        elif name.endswith("libapp.so"):
            dart[name] = data
        elif name == "resources.arsc":
            build.texts |= resource_texts(data)
        elif _SCRIPT.fullmatch(name):
            build.texts |= script_texts(data)
            if name.endswith("index.android.bundle"):
                build.stack = "React Native"
        elif _TABLE.fullmatch(name) and "Manifest" not in name:
            if len(data) > 20_000_000:  # too big to list, but a change must still show
                data = b"\0" + blake2b(data).digest()
            build.tables[name.removeprefix("assets/")] = data
        elif _PACKERS.search(name):
            build.unreadable = f"packed code ({name.rsplit('/', 1)[-1]})"
        elif name.startswith("lib/") and name.endswith(".so"):
            _, processor, library_name = name.split("/", 2)
            build.libraries.setdefault(library_name, {})[processor] = data
    if dart:
        build.stack = "Flutter"
        # Texts do not depend on the processor, so any one library will do.
        texts = dart_texts(dart[min(dart, key=lambda name: "arm64" not in name)])
        build.texts |= texts
        if len(texts) < 1000:
            build.unreadable = "unknown Dart text layout"
    if not code and not build.unreadable:
        build.unreadable = "no code found"
    return build


def script_texts(data: bytes) -> set[str]:
    pattern = rb"[\x20-\x7e]{4,160}" if data[:4] == _HERMES else rb"(?<=[\"'`])[^\"'`\n]{3,120}"
    return {found.decode("utf-8", "replace") for found in re.findall(pattern, data)}


def dart_texts(library_file: bytes) -> set[str]:
    """Texts of a Dart snapshot: the largest read-only data section of the ELF file."""
    wide = library_file[4] == 2
    if wide:
        table = struct.unpack_from("<Q", library_file, 0x28)[0]
        size, count = struct.unpack_from("<2H", library_file, 0x3A)
    else:
        table = struct.unpack_from("<I", library_file, 0x20)[0]
        size, count = struct.unpack_from("<2H", library_file, 0x2E)
    best = (0, 0)
    for index in range(count):
        at = table + index * size
        kind = struct.unpack_from("<I", library_file, at + 4)[0]
        flags, _, offset, length = struct.unpack_from(
            "<4Q" if wide else "<4I", library_file, at + 8
        )
        if kind == 1 and not flags & 4 and length > best[1]:
            best = (offset, length)
    data = library_file[best[0] : sum(best)]
    texts = set()
    for run in re.finditer(rb"[\x20-\x7e]{4,}", data):
        if length := _dart_length(data, run.start()):
            text = data[run.start() : run.start() + length].decode("latin-1")
            # Private names end in a library number that changes with every build.
            texts.add(re.sub(r"@\d+.*$", "", text, flags=re.S)[:200])
    return texts


# A text of one byte per character: ASCII, line breaks and accented letters.
_DART_TEXT = re.compile(rb"[\n\r\t\x20-\x7e\xa0-\xff]+")


def _dart_length(data: bytes, at: int) -> int:
    """The stored length of the text at `at`, or 0 for bytes that only look like one."""
    if at < 4:
        return 0
    # 64-bit: seven bits per byte, the last one marked, and the next text follows at once.
    low = data[at - 1] & 0x7F
    packed = [low, low << 7 | data[at - 2]] if data[at - 2] < 0x80 else [low]
    for value in packed if data[at - 1] >= 0x80 else ():
        end = at + (value >> 1)
        if (
            not value & 1  # set for texts of two bytes per character
            and value >= 8
            and any(byte >= 0x80 for byte in data[end : end + 2])
            and _DART_TEXT.fullmatch(data, at, end)
        ):
            return value >> 1
    # 32-bit: a plain number.
    value = struct.unpack_from("<I", data, at - 4)[0]
    if not value & 1 and 8 <= value < 1 << 16 and _DART_TEXT.fullmatch(data, at, at + value // 2):
        return value >> 1
    return 0


def resource_texts(data: bytes) -> set[str]:
    """The global string pool of resources.arsc: interface texts and resource paths."""
    if len(data) < 40 or struct.unpack_from("<H", data, 12)[0] != 1:
        return set()
    header, _, count, _, flags, start = struct.unpack_from("<HIIIII", data, 14)
    pool, texts = 12, set()
    for offset in struct.unpack_from(f"<{count}I", data, pool + header):
        at = pool + start + offset
        if flags & 0x100:  # UTF-8: character count, then byte count
            at += 2 if data[at] & 0x80 else 1
            length = data[at]
            at += 1
            if length & 0x80:
                length = (length & 0x7F) << 8 | data[at]
                at += 1
            text = data[at : at + length].decode("utf-8", "replace")
        else:
            length = struct.unpack_from("<H", data, at)[0]
            at += 2
            if length & 0x8000:
                length = (length & 0x7FFF) << 16 | struct.unpack_from("<H", data, at)[0]
                at += 2
            text = data[at : at + 2 * length].decode("utf-16-le", "replace")
        # A file keeps its name when a build only moves it to another folder.
        texts.add(Path(text).stem if text.startswith("res/") else text[:200])
    return texts


# Dalvik instruction lengths, in 16-bit units, by opcode.
_WIDTH = [1] * 256
for _width, _opcodes in (
    (2, (0x02, 0x05, 0x08, 0x13, 0x15, 0x16, 0x19, 0x1A, 0x1C, 0x1F, 0x20, 0x22, 0x23, 0x29)),
    (2, (*range(0x2D, 0x3E), *range(0x44, 0x6E), *range(0x90, 0xB0), *range(0xD0, 0xE3))),
    (2, (0xFE, 0xFF)),
    (3, (0x03, 0x06, 0x09, 0x14, 0x17, 0x1B, 0x24, 0x25, 0x26, 0x2A, 0x2B, 0x2C, 0xFC, 0xFD)),
    (3, (*range(0x6E, 0x73), *range(0x74, 0x79))),
    (4, (0xFA, 0xFB)),
    (5, (0x18,)),
):
    for _opcode in _opcodes:
        _WIDTH[_opcode] = _width

# Classes that are never an app's own. Unlisted libraries only add noise.
_LIBRARY = re.compile(
    r"L(android|androidx|kotlin|kotlinx|java|javax|dalvik|okhttp3|okio|retrofit2|rx|dagger"
    r"|org/(apache|json|greenrobot|intellij|jetbrains|bouncycastle|xmlpull|eclipse|joda|slf4j|xml"
    r"|reactivestreams|webrtc|chromium|tensorflow|conscrypt|threeten|jsoup|w3c|koin|litepal|junit|codehaus)"
    r"|net/(sqlcipher|sourceforge|lingala|openid|jpountz|zetetic|danlew|minidev)"
    r"|butterknife|bolts|coil|timber|io/(reactivex|flutter|netty|sentry|realm|grpc|socket|objectbox)"
    r"|com/(google|android|facebook|bumptech|squareup|tencent|alibaba|alipay|huawei|umeng|amazonaws"
    r"|amazon|airbnb|scwang|github|bigkoo|luck|blankj|sina|xiaomi|vivo|meizu|taobao|baidu|amap"
    r"|autonavi|microsoft|swmansion|reactnativecommunity|onesignal|jakewharton|orhanobut|lxj)"
    r"|cn/(jpush|jiguang)|de/greenrobot|j\$)/"
)


# Object identifiers of encryption algorithms.
_CRYPTO = re.compile(r"(06..)?(2a8648|608648|2b81)")


def _uleb(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, at


def read_dex(data: bytes, build: Build) -> None:
    """All strings, plus the constants and methods of the app's own classes."""
    strings, strings_at, types, types_at = struct.unpack_from("<4I", data, 0x38)
    classes, classes_at = struct.unpack_from("<2I", data, 0x60)
    pool = []
    for offset in struct.unpack_from(f"<{strings}I", data, strings_at):
        _, at = _uleb(data, offset)
        pool.append(data[at : data.index(0, at)].decode("utf-8", "replace"))
    build.texts.update(text[:200] for text in pool)
    descriptors = struct.unpack_from(f"<{types}I", data, types_at)
    calls = own_calls(data, pool, descriptors)
    for index in range(classes):
        record = struct.unpack_from("<8I", data, classes_at + 32 * index)
        name = pool[descriptors[record[0]]]
        if not record[6] or _LIBRARY.match(name):
            continue
        values = sorted(_static_values(data, record[7])) if record[7] else []
        # BuildConfig only holds the version.
        if values and not name.endswith("/BuildConfig;"):
            _add_method(set(values), name, build)
        at, counts = record[6], []
        for _ in range(4):
            count, at = _uleb(data, at)
            counts.append(count)
        for _ in range(2 * (counts[0] + counts[1])):
            _, at = _uleb(data, at)
        for _ in range(counts[2] + counts[3]):
            _, at = _uleb(data, at)
            _, at = _uleb(data, at)
            code, at = _uleb(data, at)
            if code:
                _read_method(data, code, pool, calls, name, build)


def _static_values(data: bytes, at: int) -> Iterator[str]:
    """The starting values of a class's fields, such as a delay, without resource numbers."""
    count, at = _uleb(data, at)
    for _ in range(count):
        kind, size = data[at] & 0x1F, (data[at] >> 5) + 1
        if kind in (0x1C, 0x1D):  # arrays and annotations do not occur here in practice
            return
        if kind in (0x1E, 0x1F):  # null, or a boolean kept in the first byte
            size = 0
        raw = data[at + 1 : at + 1 + size]
        if kind < 0x15 and raw.strip(b"\0") and not (size == 4 and raw[3] == 0x7F):
            yield f"{kind}:{raw.hex()}"
        at += 1 + size


def own_calls(data: bytes, pool: list[str], descriptors: tuple[int, ...]) -> list[str]:
    """Per method number, its name if it belongs to the app or to Android's Bluetooth."""
    count, at = struct.unpack_from("<2I", data, 0x58)
    names = []
    for owner, _, name in struct.iter_unpack("<HHI", data[at : at + 8 * count]):
        owner, name = pool[descriptors[owner]], pool[name]
        own = owner.startswith("Landroid/bluetooth/") or not _LIBRARY.match(owner)
        # Shortened and generated names change with every build.
        names.append(name if own and len(name) > 3 and "$" not in name else "")
    return names


def _read_method(
    data: bytes, code: int, pool: list[str], calls: list[str], name: str, build: Build
) -> None:
    length = struct.unpack_from("<I", data, code + 12)[0]
    units = struct.unpack_from(f"<{length}H", data, code + 16)
    # What the method mentions, in no order: a newer compiler moves code around.
    shape: set[int | str] = set()
    called: Counter[str] = Counter()
    cases: set[int] = set()
    at = 0
    while at < length:
        unit = units[at]
        opcode = unit & 0xFF
        if unit == 0x100:  # a switch over a range of values
            first = units[at + 2] | units[at + 3] << 16
            cases.update(range(first, first + units[at + 1]))
            at += units[at + 1] * 2 + 4
        elif unit == 0x200:  # a switch over listed values
            listed = units[at + 2 : at + 2 + 2 * units[at + 1]]
            cases.update(
                low | high << 16 for low, high in zip(listed[::2], listed[1::2], strict=True)
            )
            at += units[at + 1] * 4 + 2
        elif unit == 0x300:  # the contents of an array
            size = units[at + 1] * (units[at + 2] | units[at + 3] << 16)
            start = code + 16 + 2 * (at + 4)
            payload = data[start : start + size].hex()
            if units[at + 1] == 1 and 3 <= size <= 64 and not _CRYPTO.match(payload):
                build.arrays.add(payload)
            shape.add(payload)
            at += (size + 1) // 2 + 4
        else:
            if opcode == 0x1A:
                shape.add(pool[units[at + 1]])
            elif opcode == 0x1B:
                shape.add(pool[units[at + 1] | units[at + 2] << 16])
            elif opcode == 0x12:
                shape.add(unit >> 12)
            elif opcode in (0x14, 0x17):
                shape.add(units[at + 1] | units[at + 2] << 16)
            elif opcode == 0x15:
                shape.add(units[at + 1] << 16)
            elif opcode in (0x13, 0x16) or 0xD0 <= opcode <= 0xD7:
                shape.add(units[at + 1])
            elif 0xD8 <= opcode <= 0xE2:
                shape.add(units[at + 1] >> 8)
            elif 0x6E <= opcode <= 0x72 or 0x74 <= opcode <= 0x78:
                called[calls[units[at + 1]]] += 1
            at += _WIDTH[opcode]
    numbers = {item for item in shape if isinstance(item, int)}
    large = {number for number in numbers if number > 0xFFFF}
    build.numbers |= {f"0x{n:08x}" for n in large if not _is_resource_colour_or_float(n)}
    shape |= cases
    # Every build renumbers its resources, and 0, 1 and -1 are everywhere.
    shape -= {n for n in numbers | cases if n >> 24 == 0x7F or n in (0, 1, 0xF, 0xFF, 0xFFFF)}
    # Counted, because sending a release twice instead of once is a change too.
    shape |= {f"{name} x{times}" for name, times in called.items() if name}
    _add_method(shape, name, build)


def _add_method(shape: Collection[int | str], name: str, build: Build) -> None:
    if shape:
        digest = blake2b(repr(sorted(map(str, shape))).encode(), digest_size=8).digest()
        build.methods[int.from_bytes(digest)] += 1
        build.classes.add((name[1:-1].partition("$")[0], int.from_bytes(digest)))


def _is_resource_colour_or_float(value: int) -> bool:
    top = value >> 24
    return top in (0x7F, 0xFF, 0xFE) or 0x3C <= top <= 0x4F or 0xBC <= top <= 0xCF


# --- Comparing two builds --------------------------------------------------------------


_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_HEX = re.compile(r"(?=.*\d)(0x)?([0-9a-f]{2}[ ,:]?){4,40}", re.I)
_MODEL = re.compile(r"(?=.*[A-Z])(?=(.*\d){2})[A-Z][A-Z0-9]*([-_ ][A-Z0-9]+){0,2}")
_NOT_A_MODEL = re.compile(
    r"(SHA|AES|HMAC|MD\d|UTF|ISO|U?INT|S?FIXED|SINT|ECDSA|ED25|RSA|DSA|[HREP]S\d{3}|A\d{3}|P-\d"
    r"|BASE|HTML|RFC|SDK|ANDROID|API|HTTP|NV\d|YV|HDR|TLS|SSL|X\d{3,5}$|GB\d|ASCII|CP\d|WINDOWS"
    r"|KOI|EUC|BIG5|MPEG|H26|VP\d|AV1|DES|PKCS|TYPE_|ERROR|STATUS_|CODE_"
    r"|LIGHT_SOURCE|MARKER_|EDITION_|METADATA_|HOUR_CYCLE|V0\d\d_|BT\d{3}|WHITE_POINT|WIDTH_|CAM16"
    r"|XYZ|WIRETYPE|IBM\d|MACHINE_|PATTERN_|FINGERPRINT|RATIO_|ARGB|RGBA|AARCH|ARM\d|X86)"
)
# Words that only bed code uses.
_BED = re.compile(
    r"massage|lumbar|zero.?g(ravity)?(?![a-z])|headboard|foot.?rest|anti.?snore|under.?bed|recline"
    r"|mattress|pillow|handset|bed.?(type|model|mode)|(head|foot|feet|leg|waist).?(up|down)"
    r"|back.?down|back[ _]up|(?-i:[bB]ackUp)",
    re.I,
)
# Words that bed code shares with libraries, so the noise filter applies to them.
_MAYBE_BED = re.compile(
    r"memory.?[1-9abm]|motor(?!ola)|snore|preset|remote|flat(?!ten|map)|dock|sofa|desk|lift|light"
    r"|timer|model|gatt|characteristic|(?<![a-z])ble|(?<![a-z])bed|_(up|down)$",
    re.I,
)
_JUNK = re.compile(
    r"\$|^\(?\[*L[\w/]+;|^[gs]et:|[<{]|https?:|androidx|google|exception|PressBack|@\d+L\d|\.(java|kt)\b",
    re.I,
)


@dataclass
class Finds:
    """New since the old build. Codes and bed words are never dropped as noise."""

    codes: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    bed_words: list[str] = field(default_factory=list)
    other_words: list[str] = field(default_factory=list)
    arrays: list[str] = field(default_factory=list)
    numbers: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    full_tables: list[str] = field(default_factory=list)
    libraries: list[str] = field(default_factory=list)
    methods: str = ""
    classes: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)


def is_code(text: str) -> bool:
    if len(set(text)) == 1 or text.lower() in "0123456789abcdef":
        return False
    return bool(_UUID.fullmatch(text) or _HEX.fullmatch(text))


def is_model(text: str) -> bool:
    return bool(4 <= len(text) <= 16 and _MODEL.fullmatch(text) and not _NOT_A_MODEL.match(text))


def compare(old: Build, new: Build, noise: set[str]) -> Finds:
    """List what is new. `noise` holds what unrelated apps also contain."""
    texts = new.texts - old.texts
    codes = {text for text in texts if is_code(text)}
    models = {text for text in texts - codes if is_model(text)}
    words = {t for t in texts - codes - models if 4 < len(t) < 80 and not _JUNK.search(t)}
    bed = {text for text in words if _BED.search(text)}
    other = {t for t in words - bed if _MAYBE_BED.search(t) and t not in noise}
    methods, classes = "", []
    # In other apps the native methods only belong to plugins.
    if new.stack == "native":
        added, removed = new.methods - old.methods, old.methods - new.methods
        methods = f"{added.total()} new and {removed.total()} gone of {new.methods.total()}"
        # A dropped release leaves only an old method behind, so look at both sides.
        changed = Counter(name for name, _ in new.classes ^ old.classes)
        # Shortened names say nothing. Classes of many vendors are mostly libraries, but
        # beds share vendor code too, so those only come last.
        named = [name for name in changed if len(name.rpartition("/")[2]) > 3]
        classes = sorted(named, key=lambda name: (f"L{name};" in noise, -changed[name], name))
    return Finds(
        codes=sorted(codes),
        models=sorted(models, key=lambda text: (text in noise, text)),
        bed_words=sorted(bed, key=lambda text: (len(text), text)),
        other_words=sorted(other, key=lambda text: (len(text), text)),
        arrays=sorted(new.arrays - old.arrays, key=lambda text: (text in noise, text)),
        numbers=sorted(new.numbers - old.numbers - noise),
        tables=table_changes(old.tables, new.tables),
        full_tables=table_changes(old.tables, new.tables, most=100_000, width=1000),
        libraries=sorted(library_changes(old, new), key=lambda name: (name in noise, name)),
        methods=methods,
        classes=classes,
        texts=sorted((texts - noise) | codes | models | bed),
    )


def library_changes(old: Build, new: Build) -> list[str]:
    def same(before: dict[str, bytes], after: dict[str, bytes]) -> bool:
        shared = before.keys() & after.keys()
        return bool(shared) and all(before[key] == after[key] for key in shared)

    return [
        name
        for name in old.libraries.keys() | new.libraries.keys()
        if not same(old.libraries.get(name, {}), new.libraries.get(name, {}))
    ]


def json_entries(value: object, path: str = "") -> Iterator[str]:
    """Each value with its place, so that values swapped between two models show up."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from json_entries(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        # Name a record after its first value, so an inserted one does not move the rest.
        labels = [str(next(iter(v.values()), "")) if isinstance(v, dict) else "" for v in value]
        if len(set(labels)) < len(labels):
            labels = [str(index) for index in range(len(value))]
        for label, item in zip(labels, value, strict=True):
            yield from json_entries(item, f"{path}[{label[:30]}]")
    else:
        yield f"{path}: {json.dumps(value, ensure_ascii=False)}"


def table_entries(data: bytes) -> set[str] | None:
    """The values of a shipped table, or None if it cannot be read."""
    if data.startswith(b"SQLite format 3\0"):
        try:
            with closing(sqlite3.connect(":memory:")) as database:
                database.deserialize(data)
                names = database.execute("select name from sqlite_master where type = 'table'")
                return {
                    f"{name}: {row}"
                    for (name,) in names.fetchall()
                    for row in database.execute(f'select * from "{name}"')
                }
        except sqlite3.Error:
            return None
    if b"\0" in data:
        return None
    text = data.decode("utf-8-sig", "replace")
    try:
        return set(json_entries(json.loads(text)))
    except ValueError:
        return {line.strip() for line in text.splitlines()}


def table_changes(
    old: dict[str, bytes], new: dict[str, bytes], most: int = 25, width: int = 100
) -> list[str]:
    changes = []
    for name in sorted(old.keys() | new.keys()):
        if new.get(name) == old.get(name):
            continue
        state = "gone" if name not in new else "changed" if name in old else "new"
        before, after = table_entries(old.get(name, b"")), table_entries(new.get(name, b""))
        if before is None or after is None:
            changes.append(f"{name} ({state}): **could not be read**")
            continue
        parts = [
            f"{label} {listing(sorted(items), most, width)}"
            for label, items in (("adds", after - before), ("drops", before - after))
            if items
        ]
        changes.append(f"{name} ({state}): {'; '.join(parts) or 'only order or layout'}")
    return changes


def listing(items: list[str], most: int, width: int = 60) -> str:
    shown = "; ".join(item[:width].replace("\n", " ") for item in items[:most])
    return f"{shown}; and {len(items) - most} more" if len(items) > most else shown


class Noise:
    """Which vendors' apps contain a text. Library texts show up at several vendors."""

    def __init__(self, file: Path) -> None:
        self.db = sqlite3.connect(file)
        self.db.execute(
            "create table if not exists seen (text integer, vendor text, "
            "primary key (text, vendor)) without rowid"
        )

    @staticmethod
    def _key(text: str) -> int:
        digest = blake2b(text.encode("utf-8", "replace"), digest_size=8).digest()
        return int.from_bytes(digest, signed=True)

    def learn(self, package: str, texts: set[str]) -> None:
        vendor = ".".join(package.split(".")[:2])
        # Sorted, because scattered inserts are many times slower.
        rows = sorted((self._key(text), vendor) for text in texts)
        self.db.executemany("insert or ignore into seen values (?, ?)", rows)
        self.db.commit()

    def among(self, texts: set[str], vendors: int = 3) -> set[str]:
        query = "select count(*) from seen where text = ?"
        return {
            text
            for text in texts
            if self.db.execute(query, (self._key(text),)).fetchone()[0] >= vendors
        }


def known_here(finds: Finds) -> dict[str, list[str]]:
    """Codes and models that our code or tests already contain, with the files."""
    wanted = {re.sub(r"[ ,:]|^0x", "", c).lower() if not _UUID.fullmatch(c) else c.lower(): c
              for c in finds.codes}  # fmt: skip
    wanted |= {model.lower(): model for model in finds.models}
    if not wanted:
        return {}
    found = subprocess.run(
        ["git", "-C", str(REPO), "grep", "-IioFf", "-", REF, "--",
         "custom_components", "tests/*.py"],
        input="\n".join(wanted), capture_output=True, text=True,
    ).stdout  # fmt: skip
    known: dict[str, list[str]] = {}
    for line in found.splitlines():
        _, path, match = line.split(":", 2)
        files = known.setdefault(wanted.get(match.lower(), match), [])
        if (name := Path(path).name) not in files:
            files.append(name)
    return known


def render(title: str, facts: list[str], finds: Finds, known: dict[str, list[str]]) -> str:
    def tagged(items: list[str]) -> list[str]:
        return [f"{i} [in {', '.join(known[i][:3])}]" if i in known else i for i in items]

    sections = (
        ("Codes and UUIDs", tagged(finds.codes), 60),
        ("Model names", tagged(finds.models), 50),
        ("Bed words", finds.bed_words, 60),
        ("Other possible bed words", finds.other_words, 50),
        ("Byte arrays", finds.arrays, 30),
        ("Numbers", finds.numbers, 30),
        ("Tables", finds.tables, 12),
        ("Changed native libraries, not read", finds.libraries, 20),
        (f"Classes with changed methods, {finds.methods}", finds.classes, 30),
    )
    lines = [f"## {title}", "", *(f"- {fact}" for fact in facts if fact)]
    for name, items, most in sections:
        if items:
            width = 2600 if name == "Tables" else 120
            lines.append(f"- **{name}** ({len(items)}): {listing(items, most, width)}")
    if not any(items for _, items, _ in sections):
        lines.append("- Nothing bed-related is new in the texts and constants.")
    return "\n".join(lines) + "\n"


# --- Commands --------------------------------------------------------------------------


@dataclass(frozen=True)
class Update:
    title: str
    code: int
    name: str
    updated: str
    notes: str
    # The queue row of the finished audit, and the last build analyzed or judged.
    order: str
    known: int


def newer_builds(
    rows: dict[str, list[Row]], runs: dict[str, list[Run]], state: State
) -> dict[str, Update]:
    """Builds on Play that are newer than every build we analyzed or judged."""
    known: dict[str, tuple[int, str]] = {}
    for package in rows.keys() | runs.keys():
        found = rows.get(package, [])
        codes = [(row.code, row.order) for row in found if row.code is not None]
        # An app audited before the queues existed has a report but no row.
        analyzed = [(run.code, "") for run in runs.get(package, []) if run.analyzed]
        if any(row.status in OPEN_STATUSES for row in found) or not (codes or analyzed):
            continue
        if found and not codes:
            continue
        order = max(codes, default=(0, ""))[1]
        judged = state.judged.get(package, {}).get("code", 0)
        known[package] = (max(judged, *(code for code, _ in codes + analyzed)), order)
    listings = play_listings(sorted(known))
    # Play answers "not found" for apps that exist when it gets too many requests.
    expected = known.keys() & set(state.on_play)
    missing = expected - listings.keys()
    if not listings or len(missing) > 0.05 * len(expected):
        raise RuntimeError(f"Play left out {len(missing)} of {len(expected)} apps it had last time")
    state.on_play = sorted(listings)
    return {
        package: Update(**asdict(found), order=known[package][1], known=known[package][0])
        for package, found in listings.items()
        if found.code > known[package][0]
    }


def prepare(package: str, update: Update, state: State, runs: list[Run], noise: Noise) -> None:
    """Download and compare one update, and put its digest in line for a verdict."""
    target = state.build_dir(package, update.code)
    if not fetch(package, update.code, target):
        since = state.missing.get(package, {}).get("since", now())
        if datetime.now(UTC) - datetime.fromisoformat(since) < RETRY_DOWNLOAD:
            state.missing[package] = {"since": since, "update": asdict(update)}
            return
    row = f"Row {update.order}" if update.order else "Audited without a queue row"
    facts = [
        f"{row}, new build {update.name} ({update.code}), {update.updated}",
        f"Release notes: {update.notes[:500]}" if update.notes else "No release notes",
    ]
    finds = Finds()
    try:
        if not target.is_dir():
            raise RuntimeError("the new build could not be downloaded for four weeks")
        new = read_build(packages_in(target))
        before = old_build(package, update.known, state, runs, library())
        old = read_build(before[1]) if before else Build(stack=new.stack)
        fact = f"{new.stack} app"
        if before:
            fact += "" if old.stack == new.stack else f", rewritten: it was {old.stack}"
            fact += f", compared with build {before[0]}"
        facts.append(fact)
        noise.learn(package, new.everything() | old.everything())
        candidates = new.everything() - old.everything()
        candidates |= {f"L{name};" for name, _ in new.classes ^ old.classes}
        finds = compare(old, new, noise.among(candidates))
        problem = new.unreadable or (
            old.unreadable if before else "no old build on disk, so everything in it is listed"
        )
    except Exception as error:
        # One odd file must not stop the others, and must not look like a skip either.
        problem = f"{type(error).__name__}: {error}"
    if problem:
        facts.append(f"**Could not compare**: {problem}")
    text = render(f"{update.title} · {package}", facts, finds, known_here(finds))
    if finds.texts or finds.tables:
        full = state.digest(package).with_suffix(".txt")
        full.write_text("\n".join([*finds.full_tables, *finds.texts]))
        text += f"- Every table change and new text: `{full}`\n"
    state.digest(package).write_text(text)
    state.missing.pop(package, None)
    state.waiting[package] = asdict(update)


THREAD = """\
{count} updates of audited bed apps are waiting for a verdict. Follow
docs/apk-analysis/APP_UPDATES.md in this worktree, from "Judge the updates" on, and give
every one of them a verdict. Start with:

    /usr/bin/python3 -I scripts/apk_updates.py show

This is an automatic weekly run and nobody is watching it, so finish without asking questions.
"""

BROKEN = """\
The weekly check for new builds of audited bed apps has failed for two weeks. Read "When the
check fails" in docs/apk-analysis/APP_UPDATES.md, find the cause and fix it. The last error was:

    {error}
"""


def start_thread(title: str, message: str) -> None:
    project = library().parents[1]
    errors = []
    for provider, model, option in JUDGES:
        try:
            run("t3", "thread", "start", "--worktree", REF, "--title", title,
                "--provider", provider, "--model", model, "--option", option,
                project, "-", stdin=message)  # fmt: skip
            return
        except RuntimeError as error:
            errors.append(str(error))
    raise RuntimeError("; ".join(errors))


def command_run() -> None:
    with locked_state() as state:
        try:
            runs = audit_runs(library())
            # Play may no longer list an update that could not be downloaded.
            updates = {name: Update(**record["update"]) for name, record in state.missing.items()}
            updates |= newer_builds(all_rows(), runs, state)
            noise = Noise(state.folder / "noise.sqlite")
            for package, update in sorted(updates.items()):
                if state.waiting.get(package, {}).get("code") != update.code:
                    print(f"{package} {update.name} ({update.code})", flush=True)
                    prepare(package, update, state, runs.get(package, []), noise)
                    state.save()
            if state.waiting:
                count = len(state.waiting)
                start_thread(f"App updates: {count} to judge", THREAD.format(count=count))
            state.last_success = now()
            state.reported_broken = False
        except Exception as error:
            since = datetime.now(UTC) - datetime.fromisoformat(state.last_success)
            if since > BROKEN_AFTER and not state.reported_broken:
                start_thread("App update check is broken", BROKEN.format(error=str(error)[:600]))
                state.reported_broken = True
            raise
        finally:
            state.save()


def command_check() -> None:
    with locked_state() as state:
        newer = newer_builds(all_rows(), audit_runs(library()), state)
    for package, new in sorted(newer.items()):
        build = f"{new.known} -> {new.name} ({new.code})"
        print(new.order, package, build, new.updated, new.notes[:90], sep="\t")
    print(f"{len(newer)} newer builds")


def command_show(package: str | None) -> None:
    with locked_state() as state:
        for name in [package] if package else sorted(state.waiting):
            print(state.digest(name).read_text())
        if not package and state.missing:
            print("## Not downloadable yet, tried again every week\n")
            for name, record in sorted(state.missing.items()):
                update = record["update"]
                print(f"- {name} {update['name']}, since {record['since'][:10]}: {update['notes']}")


_LITERAL = re.compile(
    r'"(?:[^"\\\n]|\\.)*"|\b\d{2,}L?\b|\b0x[0-9a-f]+\b'
    r"|\.(?:sleep|delay|write\w*|send\w*|post\w*|schedule\w*)\([^;\n]{0,70}"
)


def command_code(package: str, classes: list[str]) -> None:
    """A changed delay or release leaves no new text, so the judge has to see the code."""
    with locked_state() as state:
        update = Update(**state.waiting[package])
        runs = audit_runs(library()).get(package, [])
        before = old_build(package, update.known, state, runs, library())
        if not before:
            raise SystemExit("there is no old build on disk")
        folder = state.folder / "code" / package
        shutil.rmtree(folder, ignore_errors=True)
        sides = {"old": before[1], "new": packages_in(state.build_dir(package, update.code))}
        for side, files in sides.items():
            (folder / side).mkdir(parents=True)
            with zipfile.ZipFile(folder / side / "code.apk", "w") as apk:
                for name, data in members(files):
                    if re.fullmatch(r"classes\d*\.dex", name):
                        apk.writestr(name, data)
    for name in classes:
        name = name.replace("/", ".")
        found = {}
        for side in sides:
            target = folder / side / f"{name}.java"
            # jadx reports an error for one bad method, but still writes the class.
            subprocess.run(
                ["jadx", "-j", "2", "--no-debug-info", "--single-class", name,
                 "--single-class-output", str(target), str(folder / side / "code.apk")],
                capture_output=True, timeout=300, env={**os.environ, "JAVA_OPTS": "-Xmx1500m"},
            )  # fmt: skip
            text = target.read_text() if target.exists() else ""
            found[side] = Counter(_LITERAL.findall(re.sub(r"/\*.*?\*/|//.*", "", text)))
            print(target if text else f"{side} build: {name} not found")
        for label, extra in (
            ("only in new", found["new"] - found["old"]),
            ("only in old", found["old"] - found["new"]),
        ):
            print(f"  {label}: {listing([f'{k} x{n}' for k, n in extra.most_common()], 40, 90)}")


def iphone_cell(package: str) -> str:
    query = urllib.parse.urlencode({"bundleId": package})
    try:
        with urllib.request.urlopen(
            f"https://itunes.apple.com/lookup?{query}", timeout=20
        ) as reply:
            results = json.load(reply)["results"]
    except OSError, ValueError, KeyError:
        return "—"
    if not results:
        return "—"
    name = re.sub(r"[|\[\]]", "", results[0]["trackName"])
    return f"[{name}](https://apps.apple.com/app/id{results[0]['trackId']})"


def with_queue_row(body: str, order: str, cells: list[str]) -> str:
    """Add a row after the last one of the queue table."""
    lines = body.splitlines()
    last = max(index for index, line in enumerate(lines) if re.match(r"\| A?\d+ \|", line))
    lines.insert(last + 1, f"| {' | '.join([order, *cells])} |")
    return "\n".join(lines) + "\n"


def add_to_queue(package: str, update: dict, details: str) -> str:
    bodies = {issue: tracker_body(issue) for issue in TRACKERS}
    orders = re.findall(r"^\| A(\d+) \|", "\n".join(bodies.values()), re.M)
    order = f"A{max(map(int, orders)) + 1}"
    rows = tracker_rows(bodies[QUEUE]).get(package, [])
    if done := [row.order for row in rows if row.code == update["code"]]:
        return done[0]  # an earlier try got this far
    iphone = next((row.iphone for row in rows if len(row.packages) == 1 and row.iphone), "")
    title = re.sub(r"[|\[\]]", "", update["title"]).strip() or package
    link = f"https://play.google.com/store/apps/details?id={package}"
    cells = [
        "QUEUED",
        f"[{title}]({link}) · `{package}`",
        iphone or iphone_cell(package),
        f"{update['name']} ({update['code']})",
        f"Update of {update['order']}: {details}" if update["order"] else f"Update: {details}",
    ]
    draft = with_queue_row(bodies[QUEUE], order, cells)
    guard = REPO / ".github/scripts/apk_tracker_guard.py"
    run(sys.executable, guard, "check", str(QUEUE), "-", stdin=draft)
    if tracker_body(QUEUE) != bodies[QUEUE]:
        raise RuntimeError(f"#{QUEUE} changed while the row was written; run the verdict again")
    run("gh", "issue", "edit", str(QUEUE), "--repo", GITHUB,
        "--body-file", "-", stdin=draft)  # fmt: skip
    return order


def command_verdict(package: str, code: int, verdict: str, reason: str) -> None:
    with locked_state() as state:
        if state.waiting.get(package, {}).get("code") != code:
            raise SystemExit(f"{package} ({code}) is not waiting for a verdict")
        update = state.waiting[package]
        order = add_to_queue(package, update, reason) if verdict == "queue" else ""
        previous = state.judged.get(package)
        state.judged[package] = {
            "code": update["code"],
            "name": update["name"],
            "verdict": f"queued as {order}" if order else "skipped",
            "reason": reason,
            "date": now(),
        }
        del state.waiting[package]
        state.save()
        shutil.rmtree(state.folder / "code" / package, ignore_errors=True)
        # The next comparison needs this build, and a queued audit needs its own.
        keep = {code, previous["code"] if previous and previous["verdict"] != "skipped" else code}
        for folder in state.build_dir(package, code).parent.glob("*"):
            if int(folder.name) not in keep:
                shutil.rmtree(folder)
        print(f"{package}: {state.judged[package]['verdict']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run")
    commands.add_parser("check")
    commands.add_parser("show").add_argument("package", nargs="?")
    code = commands.add_parser("code")
    code.add_argument("package")
    code.add_argument("classes", nargs="+")
    verdict = commands.add_parser("verdict")
    verdict.add_argument("package")
    verdict.add_argument("code", type=int)
    verdict.add_argument("verdict", choices=("skip", "queue"))
    verdict.add_argument("reason")
    arguments = parser.parse_args()
    started = time.monotonic()
    match arguments.command:
        case "run":
            command_run()
            print(f"done in {time.monotonic() - started:.0f} s")
        case "check":
            command_check()
        case "show":
            command_show(arguments.package)
        case "code":
            command_code(arguments.package, arguments.classes)
        case "verdict":
            command_verdict(arguments.package, arguments.code, arguments.verdict, arguments.reason)


if __name__ == "__main__":
    main()
