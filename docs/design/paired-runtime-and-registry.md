# Paired runtimes and registry ownership

Ref #525, #523 and #524. These boundaries preserve the existing pairing model and
command behavior; same-device concurrency remains separate work (#516).

## Topology strategies

`PairedBedCoordinator` is the public facade. It resolves the side, captures
pair ownership, preempts overlapping work, and hands the command to one strategy
in `paired_topology.py`. Each strategy owns target admission, locking,
prepare/commit, connection switching and its STOP fan-out:

| Strategy | Pair | Behavior |
| --- | --- | --- |
| `ConcurrentTwoLinkTopology` | Two addresses, concurrent or automatic mode | One lane per side. Linked groups reserve every scheduler before any side starts and stop every started side on failure. Automatic mode adopts sequential switching after proven adapter-slot exhaustion. |
| `SequentialTwoLinkTopology` | Two addresses, sequential mode | One link lane. Each side connects, runs and disconnects before the next; STOP reaches only connected or ready local sides. |
| `SingleLinkSideAwareTopology` | One address | One lane per logical side. A native Both is one physical operation; otherwise the side frames run in turn and STOP cancels the shared scheduler once. |

The static `single_address_native_both` bed trait can require separate side
operations before a live controller exists. Symphony's two split products use
that path, including both captured STOP frames on their one physical link.

A two-link pair holds both two-link strategies, and the current connection mode
selects one. `PairAdmission` holds the cancellation generations and the active
group for all strategies of a pair, so a command queued before automatic
fallback reroutes to the sequential strategy with the STOP ownership it
captured. Child coordinators keep their BLE clients, schedulers,
authentication, disconnect timers and protocol controllers.

`test_paired_topology_trace.py` records every GATT write, link change, call into
a physical coordinator and caller outcome under a virtual clock, for every
strategy (automatic mode included). Its fixture was recorded before the
extraction, so routing changes must reproduce it exactly.

## Entity runtimes

`entity_runtime.py` declares the identity, state, subscriptions, connection
operations, and movement operations consumed by the nine entity platforms.
`entity_runtimes()` constructs the standalone runtime or parent-routed side views
for every platform. Combined entities continue using the paired parent directly.

`PairedSideProxy` reads from its child and routes commands, seeks, and STOP through
the parent. `SingleAddressSideCoordinator` binds logical-side operations to the
shared physical link and retains its own position cache. Neither view forwards
arbitrary attribute access or assignment. Connection operations and queries retain
their existing child routing. Services use the explicit physical-or-logical child
union instead of pretending every view is a physical coordinator. Support capture
uses explicit diagnostic access on the logical view so both physical and logical
position polling remain paused throughout capture.

Side devices carry the side in their name, so no entity adds it to its translation
key. A two-address side keeps its own bed's name. A single-address side is named
`<bed> Left` or `<bed> Right` through the `device` translations, and Home Assistant
keeps a name the user set. Combined controls on the parent reuse the side's key;
the parent device's name keeps them apart. Only keys a bed states for a side it
controls natively, such as Sleep Number's per-side climate, end in `_left`,
`_right` or `_both`. The card reads an entity's side from its `bed_side` or `side`
attribute, never from its key.

`ChildEntryView` explicitly forwards identity and lifecycle methods to the real
parent `ConfigEntry`. Runtime persistence still updates only the matching child
descriptor; background tasks and unload callbacks belong to the real entry.
Coordinators accept the two supported entry forms directly, without a cast.
A single-address side shares the physical controller itself. The runtime binds
its side with `BedController.side_scope()` around commands, queries and state
reads, and `own_sides()` limits per-side capability lists to that side.

## Registry transactions

`paired_registry.py` owns conversion and unpair registry migration. Integration
setup still owns connection probing, controller creation, ordinary device
registration, and platform loading.

The ownership plan snapshots entity rows, original device owners and parent links
before mutation. It validates all transfer targets, moves entity owners before
device owners (as required by Home Assistant), and removes the source config entry
only after successful transfer. Unpair registers both restored entries while
disabled, transfers ownership, then enables them. A side that remains offline is
still a valid restored entry and retains HA's normal setup retries.

Temporary target devices created during paired setup keep their registry IDs until
commit. Their identifiers are temporarily detached to make room for the original
customized device. Deleting them earlier loses the ability to restore their IDs
on current Home Assistant. After source-entry removal commits the transfer, these
empty placeholders are retired.

Rollback restores entity owners before device owners, restores the exact original
parent links, and is safe to retry. A mutation that raises after changing state is
covered by the original snapshots. Rollback errors are logged individually and
never replace the triggering exception. If a row cannot be restored, its device
and owning entry are retained rather than deleted by later cleanup. Recovery can
then be retried without intentionally discarding user data.

Source config-entry removal is the commit point. If it raises after actually
removing the entry, ownership is kept with the surviving destination rather than
rolled back to a missing entry. Empty-placeholder cleanup after commit is
best-effort and reports failures. These are compensating transactions across HA
APIs, not crash-atomic database transactions.

Single-address unpair retains its in-place config restoration and paired-only
entity cleanup. Failures restoring its configuration or reloading it are reported
without hiding the original failure.

## Changing a pair's app in place

Reconfigure changes a combined bed without separating it, through the same
staged transaction as one bed (`profile_migration.py`). The snapshot holds the
whole entry, which the change must still match, and the setup of the receiver
being changed.

A two-address pair changes both sides together, and only while both run the
same profile id. The left side answers the app's questions. A new route then
gives the right side the left side's whole staged setup, so the route's
defaults and answers replace the settings of the route it leaves; a change
within one route sets or removes on the right what it set or removed on the
left. The right side keeps what is its own (address, name, adapter, PIN, bond
state) and is paired and checked the same way. The staged pair must pass the
rules that combine two beds, including a known motor layout on both sides: a
layout known only once connected is never inferred from the same choice on
both sides. `rebuild_pair_entry_data()` writes each side's descriptor
and its `origin_data`, so a later split keeps the applied setup. It folds the
inheritable options into the sides and drops shared parent settings the sides
no longer agree on, so nothing shadows a side's new setup.

A single-address pair keeps its Left, Right and Both controls when the new
setup has them without a check on the connected receiver;
`rebuild_single_address_pair_entry_data()` derives the sides again. Turning
the sides off later keeps every row the standalone setup itself builds, since
the list of original rows describes the app the sides were turned on with.

A change that cannot run combined shows the reason and offers the split. A
standard Octo side is minted from what the connected bed reported, so a pair
cannot change to it in place. `tests/test_reconfigure_changes.py` covers both
pair modes, the refusals, a failed check on the second receiver and switching
back.

## Swapping sides

`async_swap_sides()` exchanges the receivers of a two-address pair. A receiver's
device, entities, app state, calibration and saved positions are all keyed by its
Bluetooth address, so no registry row changes hands: entities follow their
receiver and keep their IDs and history. Moving them to the other receiver
instead would record two beds in one history, make a tested automation move the
other person's bed, and drop the entities only one receiver has. What names a
side follows the side: `side` in actions, the `bed_side` attribute the card
reads, and the match buttons on the parent.

`swap_pair_sides()` moves each descriptor whole, with its bond and provenance,
together with the parent's own by-side records: the physical device metadata, the
migration record and the member order. A previous setup remembered before the
swap is read with its receivers on their current sides, or switching back would
undo the swap. A name changes only when it says the side its receiver leaves.

Confirming a swap closes the entry's other open Configure, Reconfigure and repair
dialogs. They remember a side, so they would save to the wrong receiver.

The whole swap holds the entry's setup lock, so no reload can start in between.
The pair is unloaded first. That stops a running movement on the receiver it was
started for and ends the runtime whose callbacks persist by side. The change is
then one config-entry write. A pair that ends in anything but loaded or
Home Assistant's own setup retry gets its old data and device names back.

`can_swap_sides()` hides the option where left and right are more than names. On
one address the side is in the frames, in the side's unique IDs and in the
descriptors' selectors, so a swap would have to remap every protocol's selector
or break the entity identities. Aeroflex, TrueMotion and the ordered Linak apps
(`SideProfile.ordered_pair`) tie models, controls or saved favorites to the left
receiver, so a swap would change what each bed offers. A Glamour mattress
receiver is built, and named, as the left or the right one. An app that only orders
its frames by side, such as Secret Motion Bed, runs a swapped pair exactly like
one combined in that order.

`tests/test_swap_sides.py` covers the swap from the Configure menu and back, a
running movement, and each failure.

## Stale entity rows

Entity builders only build. Every platform records the unique IDs it creates in
`entity_sweep.py`, and once all forwarded platforms have set up, rows of the entry
that nothing created are removed. Disabled entities are created too, so they stay.
The sweep does nothing while any configured side is missing from the runtime, has
no capability controller, or has not finished entity discovery, so an offline or
retained side never loses the other side's rows. A controller lists entities that
appear only once the bed reports them in `retained_entity_keys`. A dynamic builder
that rebuilds after discovery replaces its own record and triggers the sweep again.

## Validation

`test_entity_runtime.py` covers every platform in all three runtime shapes,
identity conventions, state subscriptions, connection routing, and parent-owned
task lifetime, and support capture hydration ownership. Existing paired command
tests cover movement routing and STOP.

`test_paired_registry.py` injects failures before and after entry creation, entity
and device moves, entry enabling, and source removal. It also checks placeholder
identity recovery, pre-mutation validation, retryable rollback, and single-address
config restoration, including cancellation. Existing paired setup tests cover real HA registry adoption,
conversion, unpair, offline sides, and user customization preservation.

### Physical validation

Deferred for the v5 beta ([#783](https://github.com/kristofferR/ha-adjustable-bed/issues/783)).
Proven offline: `test_paired_topology_trace.py` reproduces, write for write, the
trace recorded before the strategies were extracted, for every strategy and for
automatic mode. Needs real-bed reports: two-address pairs in concurrent,
sequential and automatic mode, including automatic mode's switch to sequential
after a real adapter runs out of connection slots; a STOP that must reach both
sides; and single-address beds running a native Both. Reports through ESPHome
proxies with few free slots are the most useful.

### A receiver with one shared command timer

A controller may declare `commands_share_timer` when each physical receiver
has one command timer. Every explicit BedTech 7.1.3 model declares it: physical
admission replaces any previous axis or action on that receiver. FH models also
share it across logical banks. Their single-link topology uses one scheduler resource,
invalidates queued work on both logical sides when any command replaces it,
and expands a side or motor STOP to both sides. Side scopes still select the
wire bank; this declaration does not enable concurrent movement. Other
single-address profiles retain their independent side resources.

`sides_share_motor_timer` is the narrower case: an app with one motor timer whose light,
massage and preset keys leave it running, such as Moteck Bed Control. Motor commands of both
sides then share one scheduler resource, so a motor key on one side replaces motion on the
other. Everything else keeps its own side's resources.
