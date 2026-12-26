// Press-and-hold state machine for the motor controls.
//
// Kept free of DOM and Home Assistant dependencies so it can be unit tested:
// the card owns the event wiring and the service calls, this owns the rules
// about who holds what and when a hold ends. Nearly every defect found while
// building press-and-hold lived in these rules rather than in the wiring.
import type { HoldLeaseRoute, HomeAssistant, MotorEntity } from "./types";

export type Direction = "up" | "down";

// A renewable hold (#483) is renewed every 250 ms with a 750 ms lease, so the
// bed stops on its own after two lost renewals.
export const HOLD_LEASE_RENEW_MS = 250;
export const HOLD_LEASE_MS = 750;

// One press: the card instance that holds, and a new, higher generation.
export interface HoldLeaseCall {
  owner: string;
  generation: number;
}

// The renewable hold an entity's controller declares, or undefined. On a
// paired parent the backend advertises it only when both sides agree.
export function holdLeaseRoute(
  hass: HomeAssistant | undefined,
  entityId: string,
  deviceId = hass?.entities[entityId]?.device_id,
): HoldLeaseRoute | undefined {
  const attributes = hass?.states[entityId]?.attributes;
  const mode = attributes?.hold_lease_mode;
  if ((mode !== "stream" && mode !== "latched") || !deviceId) return undefined;
  const motor = attributes?.hold_lease_motor;
  const side = attributes?.bed_side;
  return {
    deviceId,
    ...(typeof motor === "string" && motor ? { motor } : {}),
    ...(side === "left" || side === "right" || side === "both" ? { side } : {}),
  };
}

// Whether a press in this direction can lease a declared hold: a held
// control, the timed route, or the advertised motor.
export function hasHoldLease(motor: MotorEntity, direction: Direction): boolean {
  if (!motor.holdLease) return false;
  if (motor.heldControls?.[direction] ?? motor.heldControl) return !!motor.deviceId;
  return !!(motor.timedMove ?? motor.holdLease.motor);
}

// Whether the press uses the hold service instead of repeating finite pulses.
export function renewsHold(motor: MotorEntity, direction: Direction): boolean {
  return !!(motor.heldControls?.[direction] ?? motor.heldControl) || hasHoldLease(motor, direction);
}

// Tap to move (#609) ends after 30 s, the backend's ceiling for a streamed
// hold. A latched hold's backend ceiling ends it sooner.
export const TAP_MOVE_MAX_MS = 30_000;

// Whether a tap may start this motor: it must stop on its own when the card
// vanishes, and move as a press does. A declared hold lapses within one lease
// and a finite pulse ends by itself. A held control without a declared hold
// keeps press-and-hold: it runs the control's own gesture, which a tap would
// change.
export function canTapMove(motor: MotorEntity, direction: Direction): boolean {
  return !(motor.heldControls?.[direction] ?? motor.heldControl) || hasHoldLease(motor, direction);
}

// Starts or renews this press's hold. The starting call lasts as long as the
// hold; a renewal returns at once.
export function movementLease(
  hass: HomeAssistant | undefined,
  motor: MotorEntity,
  direction: Direction,
  lease: HoldLeaseCall,
): Promise<unknown> | undefined {
  if (motor.heldControls?.[direction] ?? motor.heldControl) {
    return movementHold(hass, motor, direction, lease);
  }
  if (!hasHoldLease(motor, direction) || !motor.holdLease) return undefined;
  const route = motor.timedMove ?? {
    deviceId: motor.holdLease.deviceId,
    motor: motor.holdLease.motor,
    side: motor.holdLease.side,
  };
  return hass?.callService("adjustable_bed", "timed_move", {
    device_id: route.deviceId,
    ...(route.side ? { side: route.side } : {}),
    motor: route.motor,
    direction,
    duration_ms: HOLD_LEASE_MS,
    hold_owner: lease.owner,
    hold_generation: lease.generation,
  });
}

// A pointer release ends exactly its admitted lease, even after expiry/reconnect.
export function movementRelease(
  hass: HomeAssistant | undefined, motor: MotorEntity, direction: Direction, lease: HoldLeaseCall,
  cancelled = false,
): Promise<unknown> | undefined {
  const held = motor.heldControls?.[direction] ?? motor.heldControl;
  const route = motor.timedMove ?? motor.holdLease;
  const deviceId = held ? motor.deviceId : route?.deviceId;
  const side = held ? motor.holdLease?.side : route?.side;
  if (!deviceId) return undefined;
  return hass?.callService("adjustable_bed", "stop_all", {
    device_id: deviceId,
    ...(side === "left" || side === "right" || side === "both" ? { side } : {}),
    hold_owner: lease.owner, hold_generation: lease.generation,
    ...(cancelled ? { hold_cancelled: true } : {}),
  });
}

// Resolve controller-owned gesture release on the same device and side.
export function heldReleaseButton(hass: HomeAssistant | undefined, entityId: string): string | undefined {
  const owner = hass?.entities[entityId];
  const attributes = hass?.states[entityId]?.attributes;
  const key = attributes?.hold_release_button_key;
  if (!owner?.device_id || typeof key !== "string") return undefined;
  return Object.values(hass?.entities ?? {}).find((entry) => {
    const release = hass?.states[entry.entity_id];
    const side = release?.attributes.bed_side;
    return entry.device_id === owner.device_id && entry.entity_id.startsWith("button.") &&
      entry.translation_key === key && release !== undefined && release.state !== "unavailable" &&
      (!side || !attributes?.bed_side || side === attributes.bed_side);
  })?.entity_id;
}

export function heldButtonMotor(
  hass: HomeAssistant | undefined,
  entityId: string,
): MotorEntity | undefined {
  const deviceId = hass?.entities[entityId]?.device_id;
  const attributes = hass?.states[entityId]?.attributes;
  // A button that asks first is never held: a hold would send it unconfirmed.
  if (attributes?.requires_confirmation === true) return undefined;
  const control = attributes?.held_control;
  const startDelayMs = attributes?.hold_start_delay_ms;
  const releaseDelayMs = attributes?.hold_release_delay_ms;
  if (
    !deviceId || typeof control !== "string" ||
    typeof startDelayMs !== "number" || !Number.isFinite(startDelayMs) ||
    startDelayMs < 0 || typeof releaseDelayMs !== "number" ||
    !Number.isFinite(releaseDelayMs) || releaseDelayMs < 0
  ) return undefined;
  const releaseButton = heldReleaseButton(hass, entityId);
  const holdLease = holdLeaseRoute(hass, entityId, deviceId);
  if (typeof attributes?.hold_release_button_key === "string" && !releaseButton && !holdLease) return undefined;
  return {
    ...(releaseButton ? { releaseButton } : {}),
    ...(holdLease ? { holdLease } : {}),
    key: entityId,
    up: entityId,
    deviceId,
    holdEntityId: entityId,
    heldControl: {
      control, startDelayMs, releaseDelayMs,
      ...(attributes?.tap_before_hold === true ? { tapBeforeHold: true } : {}),
      ...(attributes?.press_latches === true ? { pressLatches: true } : {}),
    },
  };
}

export function movementPulse(
  hass: HomeAssistant | undefined,
  motor: MotorEntity,
  direction: Direction,
): Promise<unknown> | undefined {
  if (motor.timedMove) {
    // A shared movement window preserves each receiver's cadence without
    // making the faster side wait out its partner's configured finite pulse.
    return hass?.callService("adjustable_bed", "timed_move", {
      device_id: motor.timedMove.deviceId,
      ...(motor.timedMove.side ? { side: motor.timedMove.side } : {}),
      motor: motor.timedMove.motor,
      direction,
      duration_ms: 1000,
    });
  }
  if (motor.cover) {
    return hass?.callService("cover", direction === "up" ? "open_cover" : "close_cover", {
      entity_id: motor.cover,
    });
  }
  const entityId = direction === "up" ? motor.up : motor.down;
  return entityId ? hass?.callService("button", "press", { entity_id: entityId }) : undefined;
}

// An assistive click lasts one finite window. A held press renews its lease.
export function movementHold(
  hass: HomeAssistant | undefined,
  motor: MotorEntity,
  direction: Direction,
  lease?: HoldLeaseCall,
): Promise<unknown> | undefined {
  const spec = motor.heldControls?.[direction] ?? motor.heldControl;
  if (!spec || !motor.deviceId) return undefined;
  const side = motor.holdLease?.side ?? hass?.states[motor.holdEntityId ?? motor.cover ?? ""]?.attributes.bed_side;
  const serviceData: Record<string, unknown> = {
    device_id: [motor.deviceId],
    control: spec.control,
    duration: HOLD_LEASE_MS / 1000,
    ...(lease ? { hold_owner: lease.owner, hold_generation: lease.generation } : {}),
  };
  if (side === "left" || side === "right" || side === "both") {
    serviceData.side = side;
  }
  return hass?.callService("adjustable_bed", "hold_control", serviceData);
}

export function activateWithoutPointer(
  hass: HomeAssistant | undefined,
  motor: MotorEntity,
  direction: Direction,
): void {
  // A latched button press would leave the actuator running without a release.
  const spec = motor.heldControls?.[direction] ?? motor.heldControl;
  const activate = spec?.pressLatches ? movementHold : movementPulse;
  void activate(hass, motor, direction)?.catch(() => undefined);
}

interface EventListenerTarget {
  addEventListener(type: string, listener: EventListener): void;
  removeEventListener(type: string, listener: EventListener): void;
}

export function registerHoldFocusLoss(
  windowTarget: EventListenerTarget,
  documentTarget: EventListenerTarget,
  isDocumentHidden: () => boolean,
  release: () => void,
): () => void {
  const onWindowBlur: EventListener = () => release();
  const onVisibilityChange: EventListener = () => {
    if (isDocumentHidden()) release();
  };
  windowTarget.addEventListener("blur", onWindowBlur);
  documentTarget.addEventListener("visibilitychange", onVisibilityChange);
  let registered = true;
  return () => {
    if (!registered) return;
    registered = false;
    windowTarget.removeEventListener("blur", onWindowBlur);
    documentTarget.removeEventListener("visibilitychange", onVisibilityChange);
  };
}

export interface HoldActions {
  // Runs one finite movement pulse and resolves when the bed has finished it.
  // Resolving is what paces the repeat loop; rejecting stops it.
  pulse: (motor: MotorEntity, dir: Direction) => Promise<unknown> | undefined;
  // Starts or renews the hold of a motor with renewsHold(). Without it a held
  // control sends nothing and every other motor keeps its finite pulses.
  // Only the initial dispatch passes first=true; a delayed press may never dispatch.
  lease?: (motor: MotorEntity, dir: Direction, lease: HoldLeaseCall, first?: boolean) => Promise<unknown> | undefined;
  releaseLease?: (motor: MotorEntity, direction: Direction, lease: HoldLeaseCall, cancelled: boolean) => void;
  // Native cancellation must not execute a normal gesture's release tail.
  cancelHold?: (releaseEntityId: string) => void;
  // Stops a cover-backed motor, which is the only kind with its own stop. The
  // bed stop identifies the compact target retained when the hold began.
  stopCover: (coverEntityId: string, stopEntityId?: string) => void;
  // The stop that covers the held motor. Cancels the command in flight.
  // `stopEntityId` is the stop belonging to the bed the motor is on, which on a
  // paired bed is the side's own stop rather than the parent's; omitted falls
  // back to the single bed's stop.
  stopBed: (stopEntityId?: string) => void;
  // Called when a tap move starts or ends, so the card can show it.
  changed?: () => void;
}

export interface HoldTimers {
  setTimeout: (callback: () => void, delayMs: number) => ReturnType<typeof setTimeout>;
  clearTimeout: (timer: ReturnType<typeof setTimeout>) => void;
}

export interface HoldLifecycleTarget {
  addEventListener(
    type: "visibilitychange" | "pagehide",
    listener: () => void,
  ): void;
  removeEventListener(
    type: "visibilitychange" | "pagehide",
    listener: () => void,
  ): void;
}

interface PendingRelease {
  lease?: { motor: MotorEntity; direction: Direction; call: HoldLeaseCall };
  releaseButton?: string;
  id: number;
  motorKey: string;
  targetKey: string;
  target?: HoldTarget;
  cover?: string;
  stopEntityId?: string;
  timer?: ReturnType<typeof setTimeout>;
  scopeGenerations: ReadonlyMap<string, number>;
}

export type HoldTargetSide = "left" | "right" | "both";

export interface HoldTarget {
  deviceId: string;
  side?: HoldTargetSide;
  // The registry device that owns the entity, and its paired parent. A
  // two-address child publishes no logical side, so its physical device is
  // what keeps it distinct from its sibling.
  physicalDeviceId?: string;
  parentDeviceId?: string;
  // Capture the graph while it exists so a newer child claim can fence an old
  // Both release even after Home Assistant drops the parent metadata.
  physicalChildIds?: readonly string[];
}

export type CoverStopScope = "motor" | "side";

function deviceParentId(
  deviceId: string,
  devices: HomeAssistant["devices"],
): string | undefined {
  const parentId = devices[deviceId]?.parent_device_id ?? devices[deviceId]?.via_device_id;
  return parentId && devices[parentId] ? parentId : undefined;
}

function deviceHasChildren(deviceId: string, devices: HomeAssistant["devices"]): boolean {
  return Object.values(devices).some(
    (candidate) => (candidate.parent_device_id ?? candidate.via_device_id) === deviceId,
  );
}

// State attributes can be missing while HA restores an entity; the registry's
// combined Stop key still names Both. Conflicting sources are ambiguous and
// claim no side.
function sideForEntity(hass: HomeAssistant, entityId: string): HoldTargetSide | undefined {
  const attributes = hass.states[entityId]?.attributes;
  const declared = attributes?.bed_side ?? attributes?.side;
  const stateSide = declared === "left" || declared === "right" || declared === "both"
    ? declared
    : undefined;
  const registrySide = hass.entities[entityId]?.translation_key === "stop_both" ? "both" : undefined;
  if (stateSide && registrySide && stateSide !== registrySide) return undefined;
  return stateSide ?? registrySide;
}

function isStopEntity(hass: HomeAssistant, entityId: string): boolean {
  const entry = hass.entities[entityId];
  return entry?.platform === "adjustable_bed" &&
    entityId.startsWith("button.") &&
    (entry.translation_key === "stop" || entry.translation_key === "stop_both");
}

export function holdTargetForEntity(
  hass: HomeAssistant | undefined,
  entityId?: string,
): HoldTarget | undefined {
  if (!hass || !entityId) return undefined;
  const deviceId = hass.entities[entityId]?.device_id;
  if (!deviceId) return undefined;

  const devices = hass.devices ?? {};
  const parentId = deviceParentId(deviceId, devices);
  const side = sideForEntity(hass, entityId) ??
    (!parentId && deviceHasChildren(deviceId, devices) ? "both" : undefined);

  return {
    // A side-less child is not proof that its Stop owns the parent and the
    // sibling, so it keeps its own device until HA publishes a logical side.
    deviceId: parentId && side ? parentId : deviceId,
    side,
    physicalDeviceId: deviceId,
    ...(parentId ? { parentDeviceId: parentId } : {}),
    ...(side === "both" ? {
      physicalChildIds: Object.entries(devices)
        .filter(([, device]) => (device.parent_device_id ?? device.via_device_id) === deviceId)
        .map(([id]) => id),
    } : {}),
  };
}

export function holdTargetsOverlap(first: HoldTarget, second: HoldTarget): boolean {
  if ((first.parentDeviceId ?? first.deviceId) !== (second.parentDeviceId ?? second.deviceId)) {
    return false;
  }
  if (first.side === "both" || second.side === "both") return true;
  if (first.side && second.side) return first.side === second.side;
  // A child without a logical side stays distinct from its sibling.
  return !first.physicalDeviceId || !second.physicalDeviceId ||
    first.physicalDeviceId === second.physicalDeviceId;
}

// A side Stop halts only its own receiver. A started held Both operation also
// needs the other side's Stop, or that side keeps moving until the host bound.
export function pairedPeerStopEntityIds(
  hass: HomeAssistant | undefined,
  stopEntityId: string | undefined,
): string[] {
  if (!hass || !stopEntityId) return [];
  const deviceId = hass.entities[stopEntityId]?.device_id;
  if (!deviceId) return [];
  const side = sideForEntity(hass, stopEntityId);
  if (side === "left" || side === "right") {
    // One-address pairs keep both side Stops on one device.
    const peerSide = side === "left" ? "right" : "left";
    const sameDevice = Object.values(hass.entities).filter(
      (entry) =>
        entry.entity_id !== stopEntityId &&
        entry.device_id === deviceId &&
        isStopEntity(hass, entry.entity_id) &&
        sideForEntity(hass, entry.entity_id) === peerSide,
    );
    if (sameDevice.length === 1) return [sameDevice[0].entity_id];
  }
  const devices = hass.devices ?? {};
  const parentId = deviceParentId(deviceId, devices);
  if (!parentId) return [];
  const childIds = Object.entries(devices)
    .filter(([, device]) => (device.parent_device_id ?? device.via_device_id) === parentId)
    .map(([id]) => id);
  // An incomplete pair graph cannot prove which Stop owns the other side.
  if (childIds.length !== 2 || !childIds.includes(deviceId)) return [];
  const peerId = childIds.find((id) => id !== deviceId);
  // The peer's Stop must not claim Both or this Stop's own side.
  const stops = Object.values(hass.entities).filter((entry) => {
    if (entry.device_id !== peerId || !isStopEntity(hass, entry.entity_id)) return false;
    const peerSide = sideForEntity(hass, entry.entity_id);
    return peerSide !== "both" && (peerSide === undefined || peerSide !== side);
  });
  return stops.length === 1 ? [stops[0].entity_id] : [];
}

// Ownership is tracked by the motor's key and the entity it drives rather than
// object identity: the first pulse completing updates that entity, which
// re-renders the card and rebuilds every MotorEntity, so a release handler
// would otherwise hold a different object for the same motor and never stop
// the loop. The key alone is not enough: a paired bed renders one section per
// side, each with its own "back" motor, and a blur on one side's button must
// not end the other side's hold. Stops still match by key: a motor-scoped
// cover stop deliberately reaches the same motor across the Both and side
// sections, and target overlap keeps the two sides apart there.
function motorIdentity(motor: MotorEntity): string {
  const entity = motor.holdEntityId ?? motor.cover ?? motor.up ?? motor.down ?? "";
  return `${motor.key}\u0000${entity}`;
}

export class MotorHold {
  private _key: string | null = null;
  private _motor: MotorEntity | null = null;
  private _scopeStops: string[] = [];
  private _remainingStops: string[] = [];
  private readonly _stopTargetGenerations = new Map<string, number>();
  private _keyboardKey: string | null = null;
  private _pulseInFlight: Promise<unknown> | undefined;
  private _motorId: string | null = null;
  private _cover: string | null = null;
  // The stop entity that covers the held motor. Tracked per hold because a
  // paired bed renders one section per side, each with its own stop, so there
  // is no single bed-wide stop to fall back on.
  private _stop: string | null = null;
  private _target?: HoldTarget;
  // The pointer that owns the hold. Pointer-end events from any other pointer
  // must be ignored: a second touch on the same control would otherwise cancel
  // the primary hold and stop the motor early.
  private _pointerId: number | null = null;
  // Bumping this is what stops an in-flight repeat loop: the loop's next
  // iteration sees a stale value and exits.
  private _generation = 0;
  private _repeatBlocked = false;
  private _startTimer?: ReturnType<typeof setTimeout>;
  private _renewTimer?: ReturnType<typeof setTimeout>;
  // A tap move has no pointer or key to release: a tap, a Stop, the hold
  // ending on its own or the 30 s bound ends it.
  private _tapDirection: Direction | null = null;
  private _tapTimer?: ReturnType<typeof setTimeout>;
  // Names this card instance to the hold service; a press's generation is the
  // hold generation, which only ever increases.
  private readonly _leaseOwner = `card-${Math.random().toString(36).slice(2, 12)}`;
  private _started = false;
  private _releaseButton?: string;
  private _leasedRelease?: PendingRelease["lease"];
  private _heldControl?: MotorEntity["heldControl"];
  private _releaseId = 0;
  private readonly _pendingReleases = new Map<number, PendingRelease>();

  constructor(
    private readonly actions: HoldActions,
    private readonly timers: HoldTimers = {
      setTimeout: (callback, delayMs) => globalThis.setTimeout(callback, delayMs),
      clearTimeout: (timer) => globalThis.clearTimeout(timer),
    },
  ) {}

  get heldKey(): string | null {
    return this._key;
  }

  // Begin a hold. `pointerId` is null for keyboard activation, which has no
  // owning pointer. `stopEntityId` is the stop for the bed this motor belongs
  // to. Ignored when another motor already holds.
  start(
    motor: MotorEntity,
    dir: Direction,
    pointerId: number | null,
    stopEntityId?: string,
    scopeOrTarget: readonly string[] | HoldTarget = stopEntityId ? [stopEntityId] : [],
    remainingStopEntityIds: readonly string[] = [],
    keyboardKey: string | null = null,
    target?: HoldTarget,
  ): void {
    if (this._key !== null) return;
    const scope = Array.isArray(scopeOrTarget) ? scopeOrTarget as readonly string[] : [];
    this._target = Array.isArray(scopeOrTarget) ? target : scopeOrTarget as HoldTarget;
    this._flushPendingForTarget(stopEntityId ?? motor.cover ?? motor.key);
    this._key = motor.key;
    this._motor = Object.freeze({
      ...motor,
      ...(motor.timedMove ? { timedMove: Object.freeze({ ...motor.timedMove }) } : {}),
    });
    this._motorId = motorIdentity(motor);
    this._cover = motor.cover ?? null;
    this._stop = stopEntityId ?? null;
    this._scopeStops = [...new Set([
      ...scope,
      ...(stopEntityId ? [stopEntityId] : []),
      ...(motor.cover ? [motor.cover] : []),
      ...this._targetScope(this._target),
    ])];
    this._remainingStops = [...new Set(remainingStopEntityIds)];
    this.claimStopScope(this._scopeStops);
    this._pointerId = pointerId;
    this._keyboardKey = keyboardKey;
    const generation = ++this._generation;
    this._heldControl = motor.heldControls?.[dir] ?? motor.heldControl;
    this._releaseButton = motor.releaseButton;
    const leased = this.actions.lease !== undefined && renewsHold(motor, dir);
    if (this._heldControl) {
      const delay = this._heldControl.startDelayMs;
      if (delay <= 0) this._startHeldControl(this._motor, dir, generation, leased);
      else this._startTimer = this.timers.setTimeout(
        () => this._startHeldControl(this._motor ?? motor, dir, generation, leased), delay,
      );
      return;
    }
    this._started = true;
    if (leased) this._leaseHold(this._motor, dir, generation);
    else void this._repeat(this._motor, dir, generation);
  }

  get tapMoving(): boolean {
    return this._tapDirection !== null;
  }

  // The direction this motor's tap move runs in, if it has one.
  tapDirection(motor: MotorEntity): Direction | undefined {
    return this._tapDirection !== null && this._motorId === motorIdentity(motor)
      ? this._tapDirection
      : undefined;
  }

  // Tap to move (#609). A tap while a tap move runs stops it, whichever motor
  // control was tapped, and never starts another. Otherwise it starts this
  // motor, if it can stop on its own when the card vanishes.
  tap(
    motor: MotorEntity,
    dir: Direction,
    stopEntityId?: string,
    scope: readonly string[] = stopEntityId ? [stopEntityId] : [],
    remainingStopEntityIds: readonly string[] = [],
    target?: HoldTarget,
  ): void {
    if (this._tapDirection !== null) {
      this.endTap();
      return;
    }
    // A press-and-hold owns the controls until its release.
    if (this._key !== null) return;
    const held = motor.heldControls?.[dir] ?? motor.heldControl;
    if (held && !(this.actions.lease && hasHoldLease(motor, dir))) return;
    // Set first: a pulse the card cannot send ends the move inside start().
    this._tapDirection = dir;
    this.start(motor, dir, null, stopEntityId, scope, remainingStopEntityIds, null, target);
    if (this._tapDirection === null) return;
    const generation = this._generation;
    this._tapTimer = this.timers.setTimeout(() => {
      if (generation === this._generation) this.endTap();
    }, TAP_MOVE_MAX_MS);
    this.actions.changed?.();
  }

  // Ends a running tap move as a release ends a press: with its STOP.
  endTap(): void {
    if (this._tapDirection !== null && this._motor) this.end(this._motor);
  }

  // Ends a tap move without a STOP, when the hold already ended or a command
  // the card sends next replaces it: a STOP could cancel that command. The
  // lease lapses and a finite pulse ends by itself.
  retireTap(): void {
    if (this._tapDirection !== null) this._reset();
  }

  private _targetScope(target: HoldTarget | undefined): string[] {
    if (!target) return [];
    const sides = target.side === "left" || target.side === "right"
      ? [target.side] : ["left", "right"];
    const devices = new Set([
      target.deviceId,
      ...(target.physicalDeviceId ? [target.physicalDeviceId] : []),
      ...(target.physicalChildIds ?? []),
    ]);
    return [...devices].flatMap((device) => sides.map((side) => `target:${device}:${side}`));
  }

  claimStopScope(scopeStopEntityIds: readonly string[], target?: HoldTarget): void {
    for (const key of new Set([...scopeStopEntityIds, ...this._targetScope(target)])) {
      this._stopTargetGenerations.set(key, (this._stopTargetGenerations.get(key) ?? 0) + 1);
    }
  }

  private _startHeldControl(
    motor: MotorEntity,
    dir: Direction,
    generation: number,
    leased: boolean,
  ): void {
    this._startTimer = undefined;
    if (generation !== this._generation || this._motorId !== motorIdentity(motor)) return;
    this._started = true;
    if (leased) this._leaseHold(motor, dir, generation);
  }

  // One leased call holds the motor; renewals keep it moving until release.
  // Release, STOP, unmount and focus loss reset the hold, which stops the
  // renewals, so the bed also stops within one lease if its STOP is lost.
  private _leaseHold(motor: MotorEntity, dir: Direction, generation: number): void {
    const lease = { owner: this._leaseOwner, generation };
    // The starting call settles when the hold ends: the lease expired, a STOP
    // or replacement ended it, or the bed refused it. Keep the originating
    // identity for a scoped release. Finite controls retire when they settle.
    const declared = hasHoldLease(motor, dir);
    const scoped = (motor.heldControls?.[dir] ?? motor.heldControl)?.scopedRelease === true;
    this._leasedRelease = declared || scoped ? { motor, direction: dir, call: lease } : undefined;
    let live = true;
    const ended = (): void => {
      live = false;
      if (generation !== this._generation) return;
      if (this._renewTimer !== undefined) {
        this.timers.clearTimeout(this._renewTimer);
        this._renewTimer = undefined;
      }
      // The backend ended the hold with its own release, or replaced it.
      this.retireTap();
    };
    const settled = (): void => {
      ended();
      if (!declared && generation === this._generation) this._reset();
    };
    const starting = this.actions.lease?.(motor, dir, lease, true);
    if (!starting) return;
    void starting.then(settled, settled);
    if (scoped && !declared) return;
    const renew = (): void => {
      this._renewTimer = undefined;
      // A side Stop of a Both hold blocks repeats but keeps the release owner.
      if (!live || generation !== this._generation || this._repeatBlocked) return;
      void this.actions.lease?.(motor, dir, lease)?.catch(ended);
      this._renewTimer = this.timers.setTimeout(renew, HOLD_LEASE_RENEW_MS);
    };
    this._renewTimer = this.timers.setTimeout(renew, HOLD_LEASE_RENEW_MS);
  }

  // One iteration moves the bed for a single configured pulse and then stops,
  // for cover-backed motors too: cover.py runs open_cover/close_cover as one
  // finite controller command that performs its own STOP/release cleanup rather
  // than running until stop_cover. So both kinds of motor need re-issuing.
  private async _repeat(
    _motor: MotorEntity,
    dir: Direction,
    generation: number,
  ): Promise<void> {
    const motor = this._motor;
    if (!motor) return;
    // Plain controls repeat one finite movement at a time. Controllers with
    // declared start/release timing use the separate held-control path.
    try {
      while (generation === this._generation && !this._repeatBlocked) {
        const pending = this.actions.pulse(motor, dir);
        if (!pending) return;
        this._pulseInFlight = pending;
        try { await pending; } finally {
          if (this._pulseInFlight === pending) this._pulseInFlight = undefined;
        }
      }
    } catch {
      // The bed rejected the command (usually a dropped BLE link). Stop
      // hammering it; the user can press again.
    } finally {
      // A tap move ends with its pulses; the last one stopped by itself.
      if (generation === this._generation) this.retireTap();
    }
  }

  private _targetKey(
    stopEntityId = this._stop ?? undefined,
    cover = this._cover ?? undefined,
  ): string {
    return stopEntityId ?? cover ?? this._key ?? "";
  }

  // Returns the entity whose stop was requested, if any.
  private _release(
    target: Pick<PendingRelease, "cover" | "stopEntityId" | "releaseButton" | "lease">,
    cancelled = false,
  ): string | undefined {
    if (target.lease && this.actions.releaseLease) {
      this.actions.releaseLease(target.lease.motor, target.lease.direction, target.lease.call, cancelled);
      return target.cover ?? target.stopEntityId ?? target.releaseButton;
    }
    if (target.releaseButton) {
      if (cancelled) {
        if (this.actions.cancelHold) this.actions.cancelHold(target.releaseButton);
        else this.actions.stopBed(target.stopEntityId);
        return target.releaseButton;
      }
      this.actions.stopBed(target.releaseButton);
      return target.releaseButton;
    }
    if (target.cover) {
      this.actions.stopCover(target.cover, target.stopEntityId);
      return target.cover;
    }
    this.actions.stopBed(target.stopEntityId);
    return target.stopEntityId;
  }

  private _scheduleRelease(): void {
    const release: PendingRelease = {
      id: ++this._releaseId,
      lease: this._leasedRelease,
      releaseButton: this._releaseButton,
      motorKey: this._key ?? "",
      targetKey: this._targetKey(),
      target: this._target,
      cover: this._cover ?? undefined,
      stopEntityId: this._stop ?? undefined,
      scopeGenerations: new Map(this._scopeStops.map((key) => [key, this._stopTargetGenerations.get(key) ?? 0])),
    };
    this._pendingReleases.set(release.id, release);
    const delay = this._heldControl?.releaseDelayMs ?? 0;
    if (delay <= 0) {
      this._runRelease(release);
      return;
    }
    release.timer = this.timers.setTimeout(() => this._runRelease(release), delay);
  }

  private _runRelease(release: PendingRelease, cancelled = false): string | undefined {
    if (!this._pendingReleases.delete(release.id)) return undefined;
    if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
    if ([...release.scopeGenerations].every(([key, generation]) =>
      this._stopTargetGenerations.get(key) === generation
    )) return this._release(release, cancelled);
  }

  private _flushPendingForTarget(targetKey: string): Set<string> {
    const released = new Set<string>();
    for (const release of [...this._pendingReleases.values()]) {
      const key = release.targetKey;
      if (key !== targetKey) continue;
      this._runRelease(release);
      released.add(key);
    }
    return released;
  }

  private _flushAllReleases(skipTarget?: string): Set<string> {
    const released = new Set<string>();
    for (const release of [...this._pendingReleases.values()]) {
      const key = release.targetKey;
      if (key === skipTarget) {
        this._pendingReleases.delete(release.id);
        if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
      } else {
        this._runRelease(release);
        released.add(key);
      }
    }
    return released;
  }

  private _targetsOverlap(
    targetKey: string,
    target: HoldTarget | undefined,
    stopEntityId: string | undefined,
    stopTarget: HoldTarget | undefined,
  ): boolean {
    if (stopEntityId !== undefined && targetKey === stopEntityId) return true;
    return !!target && !!stopTarget && holdTargetsOverlap(target, stopTarget);
  }

  // Returns whether a discarded release belonged to a Both hold.
  private _discardReleasesOverlapping(
    stopEntityId: string,
    stopTarget: HoldTarget | undefined,
  ): boolean {
    let discardedBoth = false;
    for (const release of [...this._pendingReleases.values()]) {
      if (!release.scopeGenerations.has(stopEntityId) && !this._targetsOverlap(
        release.targetKey,
        release.target,
        stopEntityId,
        stopTarget,
      )) continue;
      this._pendingReleases.delete(release.id);
      if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
      if (release.target?.side === "both" && [...release.scopeGenerations].every(
        ([key, generation]) => this._stopTargetGenerations.get(key) === generation,
      )) discardedBoth = true;
    }
    return discardedBoth;
  }

  private _discardAllReleases(): void {
    for (const release of this._pendingReleases.values()) {
      if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
    }
    this._pendingReleases.clear();
  }

  // A pointer-driven release. Only the pointer that started the hold may end
  // it, and a non-primary button release must not.
  endFromPointer(
    motor: MotorEntity,
    pointerId: number,
    isPrimaryButtonRelease: boolean,
    stopEntityId?: string,
    cancelled = false,
  ): void {
    if (this._pointerId === null || pointerId !== this._pointerId) return;
    if (!isPrimaryButtonRelease) return;
    if (stopEntityId !== undefined && this._stop !== stopEntityId) return;
    this.end(motor, stopEntityId, cancelled);
  }

  endActiveFromPointer(pointerId: number, isPrimaryButtonRelease: boolean, cancelled = false): void {
    if (!this._motor || this._pointerId === null) return;
    this.endFromPointer(this._motor, pointerId, isPrimaryButtonRelease, undefined, cancelled);
  }

  endKeyboard(
    motor?: MotorEntity,
    stopEntityId?: string,
    keyboardKey?: string,
    cancelled = false,
  ): void {
    // A key release cannot end a tap move: Enter and Space are what start it.
    if (this._pointerId !== null || this._tapDirection !== null || !this._motor) return;
    if (motor && !this._ownsRelease(motor, stopEntityId)) return;
    if (stopEntityId !== undefined && this._stop !== stopEntityId) return;
    if (keyboardKey !== undefined && this._keyboardKey !== null &&
        this._keyboardKey !== keyboardKey) return;
    this.end(this._motor, stopEntityId, cancelled);
  }

  // End a hold and stop the motor. Releasing one control must not end a hold
  // another control owns: a blur on some other motor's button would otherwise
  // stop the motor that is running.
  end(motor: MotorEntity, stopEntityId?: string, cancelled = false): void {
    if (!this._ownsRelease(motor, stopEntityId)) return;
    const started = this._started;
    const hasMetadata = this._heldControl !== undefined;
    const tap = !started && !cancelled && this._heldControl?.tapBeforeHold ? this._motor : null;
    const releaseTarget = {
      lease: this._leasedRelease,
      releaseButton: this._releaseButton,
      cover: this._cover ?? undefined,
      stopEntityId: this._stop ?? undefined,
    };
    if (started && hasMetadata) {
      if (cancelled && (releaseTarget.lease || releaseTarget.releaseButton)) this._release(releaseTarget, true);
      else this._scheduleRelease();
    }
    this._reset();
    if (tap) void this.actions.pulse(tap, "up")?.catch(() => undefined);
    if (!started || hasMetadata) return;
    this._release(releaseTarget, cancelled);
  }

  private _ownsRelease(motor: MotorEntity, stopEntityId?: string): boolean {
    if (this._key !== motor.key) return false;
    // A render can change the motor projection, but its retained STOP still
    // proves ownership. Without that proof require the original entity.
    return stopEntityId === undefined
      ? this._motorId === motorIdentity(motor)
      : this._stop === stopEntityId;
  }

  // Stop re-issuing pulses for this motor without sending anything to the bed.
  // Returns whether there was a matching hold to cancel.
  cancel(motor: MotorEntity | null, explicitStopFollows = false): boolean {
    if (!motor) return false;
    const matchedActive = this._key === motor.key;
    if (matchedActive) this._reset();
    let matchedRelease = false;
    if (explicitStopFollows) {
      for (const release of [...this._pendingReleases.values()]) {
        if (release.motorKey !== motor.key) continue;
        this._pendingReleases.delete(release.id);
        if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
        matchedRelease = true;
      }
    }
    return matchedActive || matchedRelease;
  }

  // Cover stop behavior is supplied per motor by the backend. Keep ordinary
  // motor-specific stops on their motor key; a caller with an explicit
  // side-wide stop contract may invalidate any overlapping operation on that
  // physical side. The clicked cover service call remains the card's job.
  //
  // `peerStopEntityIds` are the other side's Stops. A one-side cover stop of a
  // started held Both operation presses them, as a side Stop does in
  // stopAll(): otherwise the other side keeps holding until the host bound.
  stopCover(
    motor: MotorEntity,
    target: HoldTarget | undefined,
    scope: CoverStopScope,
    stopEntityId?: string,
    peerStopEntityIds: readonly string[] = [],
  ): void {
    const coverId = motor.cover;
    if (!coverId) return;
    const stopIsOneSide = target !== undefined && target.side !== "both";
    const remaining = new Set<string>();
    const generations = new Map<string, number>();
    let pending: Promise<unknown> | undefined;
    const retainRemaining = (ids: readonly string[]): void => {
      for (const key of ids) {
        if (key === stopEntityId) continue;
        remaining.add(key);
        generations.set(key, this._stopTargetGenerations.get(key) ?? 0);
      }
    };
    if (
      this._key !== null &&
      (scope === "side" || this._key === motor.key) &&
      (coverId === this._cover ||
        (stopEntityId !== undefined && this._scopeStops.includes(stopEntityId)) ||
        this._targetsOverlap(this._targetKey(), this._target, coverId, target))
    ) {
      const sideOnlyStopOfBoth =
        (this._target?.side === "both" && stopIsOneSide) ||
        (stopEntityId !== undefined && this._remainingStops.includes(stopEntityId));
      if (this._started && sideOnlyStopOfBoth) {
        if (stopEntityId) retainRemaining(this._remainingStops);
        if (this._heldControl) retainRemaining(peerStopEntityIds);
      }
      pending = this._pulseInFlight;
      if (sideOnlyStopOfBoth && !this._heldControl && remaining.size === 0) {
        // A finite combined button can have work left on its other child. Stop
        // reissuing Both commands, but keep its original release owner alive.
        this._repeatBlocked = true;
      } else {
        this._reset();
      }
    }

    for (const release of [...this._pendingReleases.values()]) {
      const partialBothRelease =
        release.target?.side === "both" &&
        release.target.deviceId === target?.deviceId &&
        (target?.side === "left" || target?.side === "right");
      if (
        (scope !== "side" && partialBothRelease) ||
        (scope !== "side" && release.motorKey !== motor.key) ||
        !(release.cover === coverId ||
          (stopEntityId !== undefined && release.scopeGenerations.has(stopEntityId)) ||
          this._targetsOverlap(release.targetKey, release.target, coverId, target))
      ) continue;
      this._pendingReleases.delete(release.id);
      if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
      // A superseded Both release cannot clean up a side now owned by newer work.
      if (stopIsOneSide && release.target?.side === "both" && [...release.scopeGenerations].every(
        ([key, generation]) => this._stopTargetGenerations.get(key) === generation,
      )) retainRemaining(peerStopEntityIds);
    }

    const activeStop = this._key !== null ? this._stop : null;
    const releaseRemaining = (): void => {
      for (const key of remaining) {
        if (key !== activeStop &&
            (this._stopTargetGenerations.get(key) ?? 0) === generations.get(key)) {
          this.actions.stopBed(key);
        }
      }
    };
    if (pending) void pending.then(releaseRemaining, releaseRemaining);
    else releaseRemaining();
  }

  // A stop button. Invalidating first matters: otherwise the in-flight pulse
  // resolves after the stop lands and the loop issues another pulse, so the bed
  // starts moving again right after the user asked it to stop. It also has to
  // invalidate *any* hold, not just one motor's, because this stop halts
  // whatever is moving. `stopEntityId` is the pressed button's own stop; it
  // wins over the held motor's, which may belong to a different side.
  // `peerStopEntityIds` are the other side's Stops, pressed only when this
  // side Stop ends a started held Both operation.
  stopAll(
    stopEntityId?: string,
    scopeOrAll?: readonly string[] | boolean,
    motorOrTarget?: string | HoldTarget,
    peerStopEntityIds: readonly string[] = [],
  ): void {
    const stop = stopEntityId ?? this._stop ?? undefined;
    const active = this._key !== null && this._started
      ? {
        releaseButton: this._releaseButton,
        cover: this._cover ?? undefined,
        stopEntityId: this._stop ?? undefined,
      } : undefined;
    const stopTarget = typeof motorOrTarget === "object" ? motorOrTarget : undefined;
    const motorKey = typeof motorOrTarget === "string" ? motorOrTarget : undefined;
    const scope = [...new Set([
      ...(Array.isArray(scopeOrAll) ? scopeOrAll : stop ? [stop] : this._scopeStops),
      ...this._targetScope(stopTarget),
      ...(stop ? [stop] : []),
    ])];
    const broad = scopeOrAll === true && !stopTarget;
    const matchesAxis = motorKey === undefined || motorKey === this._key || stop === this._cover;
    const overlaps = this._key !== null && matchesAxis && (
      broad || scope.length === 0 || this._scopeStops.some((key) => scope.includes(key)) ||
      this._targetsOverlap(this._targetKey(), this._target, stop, stopTarget)
    );
    let endedHeldBoth = false;
    if (stopEntityId !== undefined) {
      if (broad) this._discardAllReleases();
      else endedHeldBoth = this._discardReleasesOverlapping(stopEntityId, stopTarget);
    }
    endedHeldBoth ||= overlaps && this._started && this._heldControl !== undefined &&
      this._target?.side === "both";
    const remaining = [...new Set([
      ...(overlaps && this._started ? this._remainingStops : []),
      ...(endedHeldBoth ? peerStopEntityIds : []),
    ])].filter((key) => !scope.includes(key) && key !== this._stop);
    const pending = overlaps ? this._pulseInFlight : undefined;
    const generations = new Map(remaining.map((key) => [key, this._stopTargetGenerations.get(key) ?? 0]));
    if (overlaps) this._reset();
    if (stopEntityId === undefined) {
      const released = this._flushAllReleases();
      const activeKey = active?.stopEntityId ?? active?.cover;
      if (active && (activeKey === undefined || !released.has(activeKey))) this._release(active);
      else if (!active && released.size === 0) this.actions.stopBed(stop);
    } else this.actions.stopBed(stopEntityId);
    if (remaining.length > 0) {
      const releaseRemaining = (): void => {
        for (const key of remaining) {
          if ((this._stopTargetGenerations.get(key) ?? 0) === generations.get(key)) this.actions.stopBed(key);
        }
      };
      if (pending) void pending.then(releaseRemaining, releaseRemaining);
      else releaseRemaining();
    }
  }

  // The card left the DOM mid-hold, so no pointer release will ever arrive.
  // Stops the loop and the bed: a cover would otherwise keep running with
  // nothing left to stop it, and the pulse already in flight on a button-backed
  // motor keeps moving the bed for the rest of its duration, which is a second
  // or more and longer still with customised pulse settings. Returns the
  // entities it stopped so the card does not stop them a second time.
  abandon(): string[] {
    const active = this._key === null ? null : {
      lease: this._leasedRelease,
      releaseButton: this._releaseButton,
      cover: this._cover ?? undefined,
      stopEntityId: this._stop ?? undefined,
    };
    const activeStarted = this._started;
    this._reset();
    const stopped = new Set<string>();
    const record = (id: string | undefined): void => {
      if (id !== undefined) stopped.add(id);
    };
    if (active && activeStarted) record(this._release(active, true));
    for (const release of [...this._pendingReleases.values()]) {
      record(this._runRelease(release, true));
    }
    return [...stopped];
  }

  releaseOnFocusLoss(): void { this.abandon(); }

  cancelForStopScope(scopeStopEntityIds: readonly string[]): boolean {
    let matched = false;
    for (const release of [...this._pendingReleases.values()]) {
      if (!scopeStopEntityIds.includes(release.targetKey)) continue;
      this._pendingReleases.delete(release.id);
      if (release.timer !== undefined) this.timers.clearTimeout(release.timer);
      matched = true;
    }
    if (this._key !== null && this._scopeStops.some((key) => scopeStopEntityIds.includes(key))) {
      this._reset();
      matched = true;
    }
    return matched;
  }

  private _reset(): void {
    if (this._startTimer !== undefined) this.timers.clearTimeout(this._startTimer);
    this._startTimer = undefined;
    if (this._renewTimer !== undefined) this.timers.clearTimeout(this._renewTimer);
    this._renewTimer = undefined;
    if (this._tapTimer !== undefined) this.timers.clearTimeout(this._tapTimer);
    this._tapTimer = undefined;
    const tapped = this._tapDirection !== null;
    this._tapDirection = null;
    this._key = null;
    this._motor = null;
    this._scopeStops = [];
    this._remainingStops = [];
    this._keyboardKey = null;
    this._pulseInFlight = undefined;
    this._motorId = null;
    this._cover = null;
    this._stop = null;
    this._target = undefined;
    this._pointerId = null;
    this._repeatBlocked = false;
    this._started = false;
    this._heldControl = undefined;
    this._releaseButton = undefined;
    this._leasedRelease = undefined;
    this._generation++;
    if (tapped) this.actions.changed?.();
  }
}

export function attachHoldLifecycle(
  hold: MotorHold,
  documentTarget: HoldLifecycleTarget & { visibilityState: string },
  windowTarget: HoldLifecycleTarget,
): () => void {
  const abandon = (): void => {
    hold.abandon();
  };
  const onVisibilityChange = (): void => {
    if (documentTarget.visibilityState === "hidden") abandon();
  };
  documentTarget.addEventListener("visibilitychange", onVisibilityChange);
  windowTarget.addEventListener("pagehide", abandon);
  return () => {
    documentTarget.removeEventListener("visibilitychange", onVisibilityChange);
    windowTarget.removeEventListener("pagehide", abandon);
  };
}

export function stopCardMotorHold(
  hold: MotorHold,
  stopEntityId?: string,
  scopeStopEntityIds?: readonly string[],
  motorKey?: string,
  hass?: HomeAssistant,
): void {
  hold.stopAll(
    stopEntityId,
    scopeStopEntityIds ?? (stopEntityId ? [stopEntityId] : undefined),
    motorKey ?? holdTargetForEntity(hass, stopEntityId),
    pairedPeerStopEntityIds(hass, stopEntityId),
  );
}
