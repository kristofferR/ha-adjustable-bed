# APK decompilation tooling

<!--
METHOD ONLY. This document must never state a service or characteristic UUID, a command byte,
a packet framing or checksum description, a timing constant, a device-name pattern, a bed brand,
or a protocol-family name. It is written to be safe to hand to a clean-room analyst, who must
recover all of that from the artifact alone. If any such value appears here, that is a repository
defect: fix the document, and treat any run that read it as contaminated.

Protocol knowledge and cross-app comparison material live in a machine-local, gitignored notes
file that is for the post-freeze comparison pass only. This document does not name it, because a
clean-room analyst reads this document and must not be told where the answers are kept.
-->

How to decompile an Android or iPhone bed-controller app and where its logic hides. This is tooling and
method only, by construction: it deliberately contains no protocol values, so it can be given to a
clean-room analyst without contaminating the run.

For the analysis itself, use the canonical prompt in
[`phase4-analyst-prompt.md`](phase4-analyst-prompt.md) and the pinned schema in
[`analysis.schema.json`](analysis.schema.json). See the root `AGENTS.md` section "Mandatory
clean-room analysis" for the rules that govern a run.

Throughout, `<WORKSPACE>` is the run's workspace directory.

## Thoroughness over speed

Reverse engineering is not a summarization task. A missed code path or an unverified constant
produces a broken implementation that costs far more time than the analysis saved.

- Never stop at the first match. One UUID, one protocol class, or one working code path is a
  starting point, not an answer.
- A negative result is not proven by a single failed search. Record what you searched and where
  before concluding that something is absent.
- Treat decompiler output as a hypothesis. Confirm against resources, smali, disassembly, and
  multiple independent references.
- Distinguish app-owned live code from dead code, sample code, third-party SDKs, firmware
  payloads, tests, and unused assets.
- Preserve exact bytes, signed and unsigned conversions, endianness, masks, offsets, encodings,
  and state preconditions. Do not paraphrase a transformation.
- Do not fill a gap with a plausible value. Mark it uncertain, or stop and report the blocker.

## What the APK proves

A complete report can be statically verified with hardware unverified. Never block or
defer APK work to a hardware test or BLE capture. If the app chooses a route at runtime,
trace the selection rule, its inputs and the branches it can take. Leave any physical
effects the app cannot establish unverified. For an unresolved app path, identify the
missing evidence and the next static check.

## Workflow

### 1. Identify the artifact

```bash
# .apk
aapt dump badging <app>.apk | grep package:

# .xapk (a zip of the base APK plus splits)
unzip -p <app>.xapk manifest.json | jq .package_name
```

Record the package ID, version name, version code, and the hash of every file in the delivery set
before decompiling anything.

### 2. Create the workspace

```bash
mkdir -p "<WORKSPACE>"/{input,work,report}
```

Give every run a new directory. Never seed one with an older decompilation or report.

### 3. Decompile with jadx

```bash
jadx --show-bad-code --comments-level info --threads-count 4 \
    -d "<WORKSPACE>"/work/jadx <ALL_RELEVANT_APKS>
```

For an XAPK, unpack the set first and decompile the base APK together with any split that carries
code.

**The flags matter. Do not fall back to a bare `--no-res` one-liner:**

- **`--show-bad-code` (always).** Without it, jadx silently drops methods it cannot fully
  decompile, which are frequently the exact methods doing bit manipulation and checksums. A
  dropped method reads as "no such command exists" and produces a confidently wrong conclusion.
- **Do a resource pass.** `res/values/arrays.xml` and `strings.xml` often carry model tables,
  remote-code lists, name patterns, and sometimes identifiers that never appear in code. Only add
  `--no-res` for a quick code-only smoke pass, never for the real run.
- **If the app is obfuscated** (classes named `a`, `b`, `c`), add `--deobf --deobf-min-length 3`
  so names are stable and greppable and cross-file tracing works.
- **When jadx cannot decompile a class at all**, fall back to smali. Bytecode always disassembles
  even when the Java reconstruction fails:

  ```bash
  apktool d <APK> -o "<WORKSPACE>"/work/smali/<APK_NAME>
  ```

### 4. Flutter apps require Dart analysis

Inspect every APK in the supplied set, including ABI splits. Extract each into its own
directory and inventory every `lib/*/libapp.so` and corresponding `libflutter.so`.
Record the split, library hash, ABI, Dart version when available, snapshot format and
pointer layout. A 32-bit delivery can be complete.

Use a pinned analyzer that supports the observed format and target. Verify it on the
supplied library, record failed or skipped checks and account for undecoded ranges.
Check that object references, function boundaries and code offsets agree with the
artifact. Do not rely on output from a failed verification. Try another compatible
staged reader if available. Keep the inputs frozen and report any missing tool or
delivery to the coordinator.

For Blutter on ARM64, inspect each split's `asm/`, object pool in `pp.txt` and
definitions in `objs.txt`. For Jadart on ARM32, test the actual disassembler offline
before handoff. The function list can survive a call graph failure.

```bash
(
  set -e
  cd "<WORKSPACE>/work/<split>"
  lib="lib/armeabi-v7a/libapp.so"
  jadart verify "$lib" --json > verify.json
  jq -e '.ok and (.failed == [])' verify.json
  jadart functions "$lib" --limit 0 --json > functions.json
  jq -e '.ok and .call_graph == "built" and .call_graph_error == null
         and (.functions | length) == .total' functions.json
  pc=$(jq -er 'first(.functions[] | select(.size > 0)) | .pc_offset | numbers' functions.json)
  jadart disasm "$lib" "$(printf 'isolate+0x%x' "$pc")" --json > sample.json
  jq -e --argjson pc "$pc" '.ok and any(.functions[] | select(.pc_offset == $pc)
    | .instructions[].mnemonic; length > 0 and . != ".word")' sample.json
)
```

Require a decoded instruction at the selected function before using this setup.
Use `classes`, `strings`, `xrefs` and `disasm` to follow references. ARM32 supports
`decompile -t 1` and `-t 2`. Check reconstructed control flow against assembly.

Decoder checks establish that the tool can read the snapshot. Trace the Dart code,
object pool, platform channels and Android plugins to the transport. A jadx-only pass,
string matches or a count of decoded instructions cannot satisfy the audit gates.
Report unresolved Dart logic as PARTIAL or BLOCKED with the precise missing evidence
and next static check.

### 5. Other stacks

Cover every stack that contains app logic, not just the one you found first:

- **React Native / Hermes** — analyse the shipped JS bundle. A Hermes bytecode bundle needs a
  Hermes disassembler; a plain bundle may ship with a source map, which is stronger evidence than
  any decompiler output.
- **Adobe AIR / Flash** — use FFDec on the shipped SWF.
- **Native JNI** — some apps implement transport in C or C++ in `lib*.so`.
- **Cordova / Capacitor** — the logic is in `assets/www`. Check for a shipped source map.

### 6. iPhone apps

An IPA is a zip with one app bundle in `Payload/`. Unpack it into `work/` and read the
identity from the bundle's `Info.plist`:

```bash
unzip -q <app>.ipa -d "<WORKSPACE>/work/ipa"
ipsw plist "<WORKSPACE>/work/ipa/Payload/<App>.app/Info.plist"
```

`CFBundleExecutable` names the main program. Inventory that program and every framework,
app extension and dynamic library in the bundle, with the architectures in each. Check the
load commands first: a program that is still encrypted cannot be read, and a report on
one is BLOCKED.

```bash
app="<WORKSPACE>/work/ipa/Payload/<App>.app/<Executable>"
ipsw macho info --arch arm64 --header --loads --sig "$app"
ipsw macho info --arch arm64 --dump-cert "$app"     # writes <Executable>.pem beside it
ipsw class-dump --arch arm64 "$app"                 # Objective-C classes and methods
ipsw swift-dump --arch arm64 --demangle "$app"      # Swift types
```

A class listing shows what exists, not what it does. Decompile the whole program with
Ghidra and read the methods themselves:

```bash
mkdir -p "<WORKSPACE>/work/ghidra"
llvm-lipo "$app" -thin arm64 -output "<WORKSPACE>/work/app-arm64"   # only if it holds several
/opt/ghidra/support/analyzeHeadless "<WORKSPACE>/work/ghidra" app \
    -import "<WORKSPACE>/work/app-arm64" -max-cpu 2
```

- Account for every architecture. They normally come from the same source, so read the
  64-bit one and check that the class listings of the others agree with it.
- When the decompiler output looks wrong or incomplete, the disassembly decides, as smali
  does for Android. `rizin` and `llvm-objdump` read the same file.
- Objective-C calls go through a message send with the method name as an argument. Follow
  the name to its implementation, and to every class that implements it.
- Swift passes closures and protocol witnesses by reference. Follow the table that holds
  them, because a plain search for callers finds nothing.
- Delegate methods and callbacks have no caller in the app. The system calls them.
- Storyboards and nibs connect buttons to methods. A method without a caller in code may
  still belong to a button, so read those files before calling it dead.
- Look for tables in property lists, `*.lproj` texts, JSON files, databases and the asset
  catalog (`ipsw car`).

The other stacks look the same as on Android, in other places: React Native in
`main.jsbundle`, Cordova in `www/`, Flutter in `Frameworks/App.framework/App`. A Dart
reader must support that file format. The checks in section 4 apply to it too.

### 7. Where to search

```bash
# Characteristic writes: the boundary where a command becomes bytes
grep -ri "writeCharacteristic\|BluetoothGattCharacteristic" "<WORKSPACE>"/work/jadx/

# GATT plumbing and BLE manager classes
grep -ri "BluetoothGatt\|BleManager\|BluetoothLeService" "<WORKSPACE>"/work/jadx/

# Identifier and hex-constant surfaces. Never pipe a search through `head`: every hit has to be
# dispositioned, so redirect the full result set to a file in work/ instead of truncating it.
grep -riE "0x[0-9a-fA-F]{2}" --include="*.java" "<WORKSPACE>"/work/jadx/ > "<WORKSPACE>"/work/hex-constants.txt
grep -ri "uuid" "<WORKSPACE>"/work/jadx/

# Flutter with Blutter. For Jadart, follow the references in section 4.
grep -ri "uuid\|characteristic\|write" "<WORKSPACE>/work/<split>/blutter/asm/"
```

For an iPhone app, search the class listings, the decompiled output and the strings of
every program in the bundle for the CoreBluetooth names: `CBCentralManager`,
`CBPeripheral`, `CBUUID` and their delegate methods. `writeValue:forCharacteristic:type:`
is the write boundary.

File-name patterns worth opening directly: `*Ble*`, `*Bluetooth*`, `*Protocol*`, `*Command*`,
`*Manager*`, and anything named for a transport or a remote.

## Tools reference

### One-shot setup on Ubuntu/WSL

```bash
sudo apt update
sudo apt install -y openjdk-17-jdk unzip jq ripgrep
uv tool install check-jsonschema   # Draft 2020-12 validator, runs offline once installed
# Stage the Android tools and the analyzers for the stacks present before isolation.
```

Install `check-jsonschema` before the workspace is handed over. The completion gates require the
report to validate against the pinned schema, and without a validator in the toolchain that gate
cannot be substantiated from inside the isolated workspace.

### jadx

Java/Kotlin decompiler. Primary tool for JVM-stack apps.

### apktool

Resource and smali decompiler. The authoritative fallback when jadx output is missing or
suspicious, and the way to read resources that jadx skipped.

### Dart analyzers

**Blutter** supports Android ARM64. Run it on the directory containing `libapp.so`.

```bash
blutter "<WORKSPACE>/work/<split>/lib/arm64-v8a" "<WORKSPACE>/work/<split>/blutter"
```

Note: the wrapper changes directory internally, so always pass **absolute, quoted** paths. A
relative path, or one pointing at the library instead of its directory, fails with the same
misleading "cannot find libapp file".

**Jadart** supports multiple targets, including Android ARM32. Before isolation the
coordinator pins the reader and its `disasm` dependencies in the tool manifest.
One verified combination is [this Jadart revision](https://github.com/IR0NBYTE/Jadart/tree/381ce5ee4513886325f5f0d46f86fd98673b13de/framework)
with Capstone 5.0.9. Check [target support](https://github.com/IR0NBYTE/Jadart/blob/381ce5ee4513886325f5f0d46f86fd98673b13de/docs/support.md)
and run the checks in section 4 offline.

### aapt / aapt2

Reads the manifest, package ID, version name and code from an APK.

### ipsw

Reads iPhone programs: headers, signatures, Objective-C and Swift class listings, property
lists and asset catalogs. One static binary that runs offline.

### Ghidra

Decompiler for native code, including iPhone programs. `rizin` and `llvm-objdump` give an
independent disassembly.

### ffdec (JPEXS Free Flash Decompiler)

Decompiles SWF, for Adobe AIR apps.

### check-jsonschema

Validates the finished report against the pinned schema. Run it before declaring a run complete:

```bash
check-jsonschema --schemafile "<WORKSPACE>"/input/analysis.schema.json \
    "<WORKSPACE>"/report/analysis.json
```

A report that does not validate is not finished, whatever its status field says.

## Tips

1. **Follow the writes.** Find the characteristic-write calls and trace backwards. The write
   boundary is where a named constant becomes actual bytes, and only those bytes are the protocol.
2. **Trace transformations to the end.** A constant that looks like a command may be wrapped,
   masked, checksummed, escaped, or reordered before transmission. The value at the write call is
   the only one that counts.
3. **Check for obfuscation.** ProGuard and R8 rename classes; string constants and resource names
   often survive and reveal intent when identifiers do not.
4. **Read the debug logging.** Log calls frequently name the very thing the code obscures.
5. **Check native libraries.** Some apps push the transport into C or C++ via JNI.
6. **Check for variants.** Many apps drive several device models over different code paths. Look
   for switch statements, model checks, and version handling, and document every variant found.
7. **When stuck, widen the search.** Try synonyms, abbreviations, and partial matches. The logic
   may sit in a native library, an obfuscated class, generated code, or a resource file.
8. **Be exhaustive, not fast.** Run multiple search variations, check every code path, and verify
   every value.
