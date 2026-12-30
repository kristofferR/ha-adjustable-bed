// Real Lit templates and event handlers, using Lit's existing Node DOM shim.
import { expect, test } from "bun:test";
import type { TemplateResult } from "lit";
import { bedEntitiesForDevice } from "./discovery";
import { heldButtonMotor, type MotorHold } from "./hold";
import type { BedEntities, HomeAssistant, MotorEntity } from "./types";
import vivaMetadata from "../../../../tests/fixtures/vivasleep/card-metadata.json";
import { placed } from "./test-placements";

await import("lit");
const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
const registry = new Map<string, CustomElementConstructor>();
Object.defineProperty(globalThis, "window", { configurable: true, value: { customElements: {
  get: (tag: string) => registry.get(tag),
  define: (tag: string, element: CustomElementConstructor) => registry.set(tag, element),
  whenDefined: () => new Promise<void>(() => {}),
} } });
const { AdjustableBedCard } = await import("./adjustable-bed-card");
if (previousWindow) Object.defineProperty(globalThis, "window", previousWindow);
else Reflect.deleteProperty(globalThis, "window");

interface CardUnderTest {
  _motors(bed: BedEntities): TemplateResult;
  hass: HomeAssistant;
  _hold: MotorHold;
  _massage(bed: BedEntities): TemplateResult;
  _utility(bed: BedEntities): TemplateResult;
  _presets(bed: BedEntities): TemplateResult;
  _actionTile(id: string): TemplateResult;
  disconnectedCallback(): void;
}
function fixture() {
  const calls: Array<{ domain: string; service: string; data: Record<string, unknown> }> = [];
  let finish: (() => void) | undefined;
  const hass = placed({
    entities: {
      "button.mx_memory1": { entity_id: "button.mx_memory1", platform: "adjustable_bed", device_id: "right-child", translation_key: "remote_action" },
      "button.right_stop": { entity_id: "button.right_stop", platform: "adjustable_bed", device_id: "right-child", translation_key: "stop" },
    },
    states: {
      "button.mx_memory1": { entity_id: "button.mx_memory1", state: "unknown", attributes: { held_control: "mx_memory1", hold_start_delay_ms: 0, hold_release_delay_ms: 0, bed_side: "right" } },
      "button.right_stop": { entity_id: "button.right_stop", state: "unknown", attributes: {} },
    },
    devices: {}, themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id, language: "en", locale: { language: "en" },
    callService: async (domain: string, service: string, data: Record<string, unknown>) => {
      calls.push({ domain, service, data });
      if (service === "hold_control") await new Promise<void>((resolve) => { finish = resolve; });
    },
  } as unknown as HomeAssistant);
  const card = new AdjustableBedCard() as unknown as CardUnderTest;
  card.hass = hass;
  return { card, hass, calls, finish: () => finish?.() };
}
function tile(template: TemplateResult): TemplateResult {
  for (const value of template.values) {
    for (const candidate of Array.isArray(value) ? value : [value]) {
      if (candidate && typeof candidate === "object" && "strings" in candidate && "values" in candidate) {
        const result = candidate as TemplateResult;
        if (result.strings.some((s) => s.includes("<button"))) return result;
      }
    }
  }
  throw new Error("No actual card button template");
}
function handler(template: TemplateResult, event: string): (event: Event) => void {
  const index = template.strings.findIndex((s) => s.endsWith(`@${event}=`));
  const value = template.values[index];
  expect(value).toBeFunction();
  return value as (event: Event) => void;
}
class KeyEvent extends Event {
  readonly repeat = false;
  constructor(readonly key: string, type = "keydown") { super(type, { cancelable: true }); }
}
async function withKeyboard(run: () => Promise<void> | void) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
  const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  if (typeof window === "undefined" || typeof window.removeEventListener !== "function") {
    Object.defineProperty(globalThis, "window", { configurable: true, value: new EventTarget() });
  }
  Object.defineProperty(globalThis, "KeyboardEvent", { configurable: true, value: KeyEvent });
  try { await run(); }
  finally {
    if (previous) Object.defineProperty(globalThis, "KeyboardEvent", previous);
    else Reflect.deleteProperty(globalThis, "KeyboardEvent");
    if (previousWindow) Object.defineProperty(globalThis, "window", previousWindow);
    else Reflect.deleteProperty(globalThis, "window");
  }
}

test.each(["keyboard", "pointerup", "pointercancel"])("a real massage tile leases and releases by %s without Stop", async (input) => {
  await withKeyboard(async () => {
    const f = fixture();
    const id = "button.vibra_intensity_up";
    delete f.hass.entities["button.mx_memory1"];
    delete f.hass.entities["button.right_stop"];
    f.hass.entities[id] = {
      entity_id: id, platform: "adjustable_bed", device_id: "mattress",
      translation_key: "massage_all_up",
    };
    f.hass.states[id] = {
      entity_id: id, state: "unknown", attributes: {
        held_control: "vibration_up", hold_start_delay_ms: 0, hold_release_delay_ms: 0,
        hold_lease_mode: "stream",
      },
    };
    try {
      const bed = bedEntitiesForDevice(f.hass, "mattress");
      expect(bed.stop).toBeUndefined();
      expect(bed.massage.buttons).toEqual([id]);
      const section = f.card._massage(bed);
      const tiles = section.values.find((value): value is TemplateResult =>
        value?.strings?.some((part: string) => part.includes('class="tiles"')),
      )!;
      const button = tile(tiles);
      const disabled = button.strings.findIndex((part) => part.endsWith("?disabled="));
      expect(button.values[disabled]).toBe(false);
      if (input === "keyboard") {
        handler(button, "keydown")(new KeyEvent("Enter"));
        handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
      } else {
        const pointer = (type: string) => Object.assign(new Event(type, { cancelable: true }), {
          pointerId: 1, button: 0, isPrimary: true,
        });
        const down = pointer("pointerdown");
        Object.defineProperty(down, "currentTarget", { value: { setPointerCapture() {} } });
        handler(button, "pointerdown")(down);
        handler(button, input)(pointer(input));
      }
      expect(f.calls).toEqual([
        { domain: "adjustable_bed", service: "hold_control", data: {
          device_id: ["mattress"], control: "vibration_up", duration: 0.75,
          hold_owner: expect.any(String), hold_generation: expect.any(Number),
        } },
        { domain: "adjustable_bed", service: "stop_all", data: {
          device_id: "mattress", hold_owner: f.calls[0].data.hold_owner,
          hold_generation: f.calls[0].data.hold_generation,
          ...(input === "pointercancel" ? { hold_cancelled: true } : {}),
        } },
      ]);
    } finally {
      f.finish();
      f.card.disconnectedCallback();
    }
  });
});

test.each(["Enter", " "])("real utility tile retains right STOP for %p keyboard hold", async (key) => {
  await withKeyboard(async () => {
    const f = fixture();
    try {
      const button = tile(f.card._utility(bedEntitiesForDevice(f.hass, "right-child")));
      handler(button, "keydown")(new KeyEvent(key));
      expect(f.calls[0]).toEqual({ domain: "adjustable_bed", service: "hold_control", data: {
        device_id: ["right-child"], control: "mx_memory1", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number), side: "right",
      } });
      handler(button, "keyup")(new KeyEvent(key, "keyup"));
      expect(f.calls[1]).toEqual({ domain: "button", service: "press", data: { entity_id: "button.right_stop" } });
      expect(f.card._hold.heldKey).toBeNull();
      f.finish();
      await Promise.resolve();
    } finally { f.card.disconnectedCallback(); }
  });
});
test("a held button that asks first opens its dialog on pointer and keyboard, never holds", async () => {
  await withKeyboard(async () => {
    const f = fixture();
    // Stale attributes from an older backend: held metadata plus confirmation.
    f.hass.states["button.mx_memory1"].attributes = {
      ...f.hass.states["button.mx_memory1"].attributes, requires_confirmation: true,
    };
    const card = f.card as unknown as CardUnderTest & { _estimateDialog?: unknown };
    const button = tile(card._utility(bedEntitiesForDevice(f.hass, "right-child")));
    // A plain tile: no press-and-hold handlers that could send without asking.
    for (const event of ["pointerdown", "keydown"]) {
      expect(button.strings.some((s) => s.endsWith(`@${event}=`))).toBe(false);
    }
    // Pointer release and Enter/Space both reach the tile as a click.
    handler(button, "click")(new Event("click"));
    expect(f.calls).toEqual([]);
    expect(card._estimateDialog).toMatchObject({ kind: "confirm", entityId: "button.mx_memory1" });
    card.disconnectedCallback();
  });
});

test("a confirming button on a motor arrow is one click through the dialog", () => {
  const f = fixture();
  f.hass.entities["button.lumbar_up"] = {
    entity_id: "button.lumbar_up", platform: "adjustable_bed", device_id: "right-child", translation_key: "lumbar_up",
  };
  f.hass.states["button.lumbar_up"] = { entity_id: "button.lumbar_up", state: "unknown", attributes: {
    card_section: "motors", card_role: "up", card_motor: "lumbar", requires_confirmation: true,
    held_control: "lumbar_up", hold_start_delay_ms: 0, hold_release_delay_ms: 0, bed_side: "right",
  } } as unknown as HomeAssistant["states"][string];
  const card = f.card as unknown as CardUnderTest & {
    _estimateDialog?: unknown;
    _motorDirection(motor: import("./types").MotorEntity, dir: "up" | "down", stop?: string): TemplateResult;
  };
  for (const tapToMove of [false, true]) {
    (card as unknown as { _config: object })._config = { type: "custom:adjustable-bed-card", tap_to_move: tapToMove };
    const lumbar = bedEntitiesForDevice(f.hass, "right-child").motors.find((m) => m.key === "lumbar")!;
    const arrow = card._motorDirection(lumbar, "up", "button.right_stop");
    expect(arrow.strings.some((s) => s.endsWith("@pointerdown="))).toBe(false);
    handler(arrow, "click")(new Event("click"));
    expect(f.calls).toEqual([]);
    expect(card._estimateDialog).toMatchObject({ kind: "confirm", entityId: "button.lumbar_up" });
  }
});

test.each([false, true])("a cover that runs on by itself is pressed once and never released (tap to move %p)", (tapToMove) => {
  const f = fixture();
  const id = "cover.wall_bed";
  f.hass.entities[id] = { entity_id: id, platform: "adjustable_bed", device_id: "wall", translation_key: "wall_bed" };
  f.hass.states[id] = { entity_id: id, state: "unknown", attributes: {
    card_section: "motors", card_motor: "wall_bed", single_press: true, held_stop_scope: "side",
    supported_features: 11,
  } } as unknown as HomeAssistant["states"][string];
  const card = f.card as unknown as CardUnderTest & {
    _config: object;
    _motorDirection(motor: MotorEntity, dir: "up" | "down", stop?: string): TemplateResult;
  };
  card._config = { type: "custom:adjustable-bed-card", tap_to_move: tapToMove };
  const wall = bedEntitiesForDevice(f.hass, "wall").motors.find((m) => m.key === "wall_bed")!;
  for (const direction of ["up", "down"] as const) {
    const arrow = card._motorDirection(wall, direction, "button.wall_stop");
    for (const event of ["pointerdown", "pointerup", "pointercancel", "keyup", "blur"]) {
      expect(arrow.strings.some((s) => s.endsWith(`@${event}=`))).toBe(false);
    }
    // The browser clicks once per keydown, so a repeated one must not get that far.
    for (const repeat of [false, true]) {
      const key = Object.assign(new Event("keydown", { cancelable: true }), { key: "Enter", repeat });
      handler(arrow, "keydown")(key);
      expect(key.defaultPrevented).toBe(repeat);
    }
    handler(arrow, "click")(new Event("click"));
  }
  expect(f.calls).toEqual([
    { domain: "cover", service: "open_cover", data: { entity_id: id } },
    { domain: "cover", service: "close_cover", data: { entity_id: id } },
  ]);
  expect(card._hold.heldKey).toBeNull();
});

test("real card page abandonment cancels a pending utility hold on its owning side", async () => {
  await withKeyboard(async () => {
    const f = fixture();
    const button = tile(f.card._utility(bedEntitiesForDevice(f.hass, "right-child")));
    handler(button, "keydown")(new KeyEvent("Enter"));
    f.card.disconnectedCallback();
    expect(f.calls[1].data).toEqual({ entity_id: "button.right_stop" });
    expect(f.card._hold.heldKey).toBeNull();
    f.finish();
    await Promise.resolve();
  });
});
// Registry IDs are opaque. No entity name or held-control string determines
// scope; native children and legacy same-device explicit sides share behavior.
interface OwnershipCard extends CardUnderTest {
  _motors(bed: BedEntities): TemplateResult;
  _motorRow(motor: import("./types").MotorEntity, stop?: string): TemplateResult;
  _motorDirection(motor: import("./types").MotorEntity, dir: "up" | "down", stop?: string): TemplateResult;
  _stopCompact(bed?: BedEntities): void;
}
function ownershipFixture(mode: "native" | "legacy" | "via") {
  const calls: Array<{ domain: string; service: string; data: Record<string, unknown> }> = [];
  const finishes: Array<() => void> = [];
  const stopFinishes: Array<() => void> = [];
  const root = "opaque-root";
  const devices: HomeAssistant["devices"] = { [root]: { id: root } };
  const entities: HomeAssistant["entities"] = {};
  const states: HomeAssistant["states"] = {};
  const owner = (side: string) => mode === "legacy" || side === "both" ? root : `opaque-${side}`;
  if (mode !== "legacy") for (const side of ["left", "right"]) {
    devices[owner(side)] = { id: owner(side), [mode === "via" ? "via_device_id" : "parent_device_id"]: root };
  }
  function add(id: string, side: "left" | "right" | "both", key: string, attributes = {}) {
    entities[id] = { entity_id: id, device_id: owner(side), platform: "adjustable_bed", translation_key: key };
    states[id] = { entity_id: id, state: "unknown", attributes: { bed_side: side, ...attributes }, last_changed: "", last_updated: "" };
  }
  for (const side of ["left", "right", "both"] as const) {
    add(`button.${side}_stop`, side, side === "both" ? "stop_both" : "stop");
    for (const motor of ["back", "legs"]) add(`cover.${side}_${motor}`, side, motor, {
      held_control_up: motor === "back" ? "head_up" : "foot_up",
      held_control_down: motor === "back" ? "head_down" : "foot_down",
      held_stop_scope: "side",
      hold_start_delay_ms: 0, hold_release_delay_ms: 0,
    });
    // Source-owned opaque MX and Serta local-target actions use utility tiles.
    add(`button.${side}_mx`, side, "remote_action", { held_control: "mx_memory1", hold_start_delay_ms: 0, hold_release_delay_ms: 0 });
    add(`button.${side}_angle`, side, "remote_action", { held_control: "head_target_up", hold_start_delay_ms: 0, hold_release_delay_ms: 0 });
  }
  const hass: HomeAssistant = placed({ entities, states, devices, themes: {}, formatEntityName: (s) => s.entity_id, language: "en", locale: { language: "en" },
    callService: (domain, service, data = {}) => {
      calls.push({ domain, service, data });
      if (service === "hold_control" || service === "timed_move" || service === "open_cover" || data.entity_id === "button.finite_both") {
        return new Promise<void>((resolve) => finishes.push(resolve));
      }
      return new Promise<void>((resolve) => stopFinishes.push(resolve));
    },
  });
  const card = new AdjustableBedCard() as unknown as OwnershipCard;
  card.hass = hass;
  const bed = (side: "left" | "right" | "both") => bedEntitiesForDevice(hass, owner(side), mode === "legacy" ? side : undefined);
  const stop = (side: "left" | "right" | "both") => {
    const template = card._motors(bed(side));
    const result = (template.values.find((value) => isTemplate(value) && value.strings.some((s) => s.includes('class="stop-all"'))) as TemplateResult);
    handler(result, "click")(new Event("click"));
  };
  return { card, hass, calls, finishes, stopFinishes, bed, stop, add };
}
function isTemplate(value: unknown): value is TemplateResult {
  return !!value && typeof value === "object" && "strings" in value && "values" in value;
}
function matchingTile(template: TemplateResult, id: string): TemplateResult {
  const result = matchingTileOrUndefined(template, id);
  if (result) return result;
  throw new Error(`Missing tile ${id}`);
}
function matchingTileOrUndefined(template: TemplateResult, id: string): TemplateResult | undefined {
  if (template.strings.some((s) => s.includes("<button")) && template.values.includes(id)) return template;
  for (const v of template.values) for (const child of Array.isArray(v) ? v : [v]) {
    if (isTemplate(child)) { const found = matchingTileOrUndefined(child, id); if (found) return found; }
  }
  return undefined;
}
function rowStop(template: TemplateResult): TemplateResult {
  const result = template.values.find((v) => isTemplate(v) &&
    v.strings.some((s) => s.includes('class="cg-btn"')) &&
    !v.strings.some((s) => s.endsWith("@pointerdown=")) &&
    v.strings.some((s) => s.endsWith("@click=")));
  if (!isTemplate(result)) throw new Error("Missing actual row STOP");
  return result;
}
async function settle() { for (let i = 0; i < 8; i++) await Promise.resolve(); }

for (const mode of ["native", "legacy", "via"] as const) {
  test(`${mode}: explicit full STOP invalidates old hold completion without forgetting a newer one`, async () => withKeyboard(async () => {
    const f = ownershipFixture(mode);
    const right = f.bed("right");
    const motor = right.motors.find((m) => m.key === "back")!;
    const button = f.card._motorDirection(motor, "up", right.stop);
    handler(button, "keydown")(new KeyEvent("Enter"));
    f.stop("both");
    handler(button, "keydown")(new KeyEvent("Enter"));
    f.finishes[0](); f.stopFinishes[0](); await settle();
    expect(f.card._hold.heldKey).toBe("back");
    handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
    expect(f.calls.map((c) => c.data.entity_id ?? c.data.control)).toEqual(["head_up", "button.both_stop", "head_up", "cover.right_back"]);
    f.finishes[1](); f.stopFinishes.forEach((done) => done()); await settle();
  }));
}

for (const mode of ["native", "legacy", "via"] as const) {
  for (const action of ["mx", "angle"] as const) test(`${mode}: ${action} utility release keeps source timing and exact owner after opposite STOP`, async () => withKeyboard(async () => {
    const f = ownershipFixture(mode);
    const id = `button.right_${action}`;
    const button = matchingTile(f.card._utility(f.bed("right")), id);
    handler(button, "keydown")(new KeyEvent("Enter"));
    f.stop("left");
    handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
    // No extra UI release timer: MX's 300/600/900-ms query schedule is backend-owned.
    expect(f.calls).toEqual([
      { domain: "adjustable_bed", service: "hold_control", data: { device_id: [mode === "legacy" ? "opaque-root" : "opaque-right"], side: "right", control: action === "mx" ? "mx_memory1" : "head_target_up", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number) } },
      { domain: "button", service: "press", data: { entity_id: "button.left_stop" } },
      { domain: "button", service: "press", data: { entity_id: "button.right_stop" } },
    ]);
    f.finishes[0](); f.stopFinishes.forEach((done) => done()); await settle();
  }));
  test(`${mode}: matching row STOP invalidates its hold and later release cannot stop newer work`, async () => withKeyboard(async () => {
    const f = ownershipFixture(mode);
    const right = f.bed("right");
    const back = right.motors.find((m) => m.key === "back")!;
    const legs = right.motors.find((m) => m.key === "legs")!;
    const old = f.card._motorDirection(back, "up", right.stop);
    handler(old, "keydown")(new KeyEvent("Enter"));
    handler(rowStop(f.card._motorRow(back, right.stop)), "click")(new Event("click"));
    const fresh = f.card._motorDirection(legs, "up", right.stop);
    handler(fresh, "keydown")(new KeyEvent("Enter"));
    f.finishes[0](); f.stopFinishes[0](); await settle();
    handler(old, "keyup")(new KeyEvent("Enter", "keyup"));
    expect(f.calls).toHaveLength(3);
    handler(fresh, "keyup")(new KeyEvent("Enter", "keyup"));
    expect(f.calls[3].data.entity_id).toBe("cover.right_legs");
    f.finishes[1](); f.stopFinishes.forEach((done) => done()); await settle();
  }));
  test(`${mode}: partial row STOP blocks finite Both repetition but abandonment cleans remaining side`, async () => withKeyboard(async () => {
    const f = ownershipFixture(mode);
    const both = f.bed("both"), left = f.bed("left");
    const back = both.motors.find((m) => m.key === "back")!;
    back.heldControls = undefined; // Current finite fallback after mode/capability change.
    handler(f.card._motorDirection(back, "up", both.stop), "keydown")(new KeyEvent("Enter"));
    handler(rowStop(f.card._motorRow(left.motors.find((m) => m.key === "back")!, left.stop)), "click")(new Event("click"));
    f.finishes[0](); await settle();
    expect(f.calls).toHaveLength(2);
    f.card.disconnectedCallback();
    expect(f.calls[2]).toEqual({ domain: "cover", service: "stop_cover", data: { entity_id: "cover.both_back" } });
    f.stopFinishes.forEach((done) => done()); await settle();
  }));
}

test("pointer release owns the actual opposite-side callback after STOP", async () => withKeyboard(async () => {
  const f = ownershipFixture("native"), right = f.bed("right");
  const back = right.motors.find((m) => m.key === "back")!;
  const button = f.card._motorDirection(back, "up", right.stop);
  const pointer = (type: string, id = 7) => {
    const event = Object.assign(new Event(type, { cancelable: true }), {
      pointerId: id, button: 0, isPrimary: true,
    });
    Object.defineProperty(event, "currentTarget", { value: { setPointerCapture() {} } });
    return event;
  };
  handler(button, "pointerdown")(pointer("pointerdown"));
  f.stop("left");
  handler(button, "pointerup")(pointer("pointerup", 9));
  expect(f.calls).toHaveLength(2);
  handler(button, "pointerup")(pointer("pointerup"));
  expect(f.calls[2].data.entity_id).toBe("cover.right_back");
  f.finishes[0](); f.stopFinishes.forEach((done) => done()); await settle();
}));

for (const event of ["pagehide", "visibilitychange"] as const) test(`actual connected card ${event} releases owner and detaches listeners`, async () => withKeyboard(async () => {
  const f = ownershipFixture("native"), right = f.bed("right");
  const back = right.motors.find((m) => m.key === "back")!;
  const button = f.card._motorDirection(back, "up", right.stop);
  const doc = Object.assign(new EventTarget(), { visibilityState: "visible" });
  const win = new EventTarget();
  const previousDocument = Object.getOwnPropertyDescriptor(globalThis, "document");
  const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "document", { configurable: true, value: doc });
  Object.defineProperty(globalThis, "window", { configurable: true, value: win });
  // Lit's real Node DOM shim has no renderer. Keep its real lifecycle while
  // preventing this test from scheduling a DOM render after connection.
  Object.defineProperty(f.card, "createRenderRoot", { value: () => ({}) });
  Object.defineProperty(f.card, "shouldUpdate", { value: () => false });
  try {
    (f.card as unknown as { connectedCallback(): void }).connectedCallback();
    handler(button, "keydown")(new KeyEvent("Enter"));
    f.stop("left");
    if (event === "visibilitychange") doc.visibilityState = "hidden";
    (event === "pagehide" ? win : doc).dispatchEvent(new Event(event));
    expect(f.calls[2].data.entity_id).toBe("cover.right_back");
    f.card.disconnectedCallback();
    win.dispatchEvent(new Event("pagehide"));
    expect(f.calls).toHaveLength(3);
    f.finishes[0](); f.stopFinishes.forEach((done) => done()); await settle();
  } finally {
    if (previousDocument) Object.defineProperty(globalThis, "document", previousDocument); else Reflect.deleteProperty(globalThis, "document");
    if (previousWindow) Object.defineProperty(globalThis, "window", previousWindow); else Reflect.deleteProperty(globalThis, "window");
  }
}));

class HoldClock {
  now = 0;
  next = 0;
  tasks = new Map<number, { at: number; run: () => void }>();
  setTimeout = (run: () => void, delay: number) => {
    const id = ++this.next; this.tasks.set(id, { at: this.now + delay, run }); return id;
  };
  clearTimeout = (id: number) => { this.tasks.delete(id); };
  advance(ms: number) {
    this.now += ms;
    for (const [id, task] of [...this.tasks]) if (task.at <= this.now) { this.tasks.delete(id); task.run(); }
  }
}
async function withHoldClock(run: (clock: HoldClock) => Promise<void>) {
  const clock = new HoldClock();
  const set = Object.getOwnPropertyDescriptor(globalThis, "setTimeout")!, clear = Object.getOwnPropertyDescriptor(globalThis, "clearTimeout")!;
  Object.defineProperty(globalThis, "setTimeout", { configurable: true, value: clock.setTimeout });
  Object.defineProperty(globalThis, "clearTimeout", { configurable: true, value: clock.clearTimeout });
  try { await run(clock); }
  finally { Object.defineProperty(globalThis, "setTimeout", set); Object.defineProperty(globalThis, "clearTimeout", clear); }
}

test.each(["tap", "hold", "cancel"] as const)("memory tile handles %s with one gesture", async (gesture) => {
  await withKeyboard(() => withHoldClock(async (clock) => {
    const f = fixture();
    const id = "button.mx_memory1";
    Object.assign(f.hass.states[id].attributes, {
      held_control: "position_1", hold_lease_mode: "stream",
      hold_start_delay_ms: 200, tap_before_hold: true,
    });
    const button = f.card._actionTile(id);
    const pointer = (type: string) => ({
      type, pointerId: 1, button: 0, isPrimary: true,
      currentTarget: { setPointerCapture() {} }, preventDefault() {},
    }) as unknown as PointerEvent;
    try {
      handler(button, "pointerdown")(pointer("pointerdown"));
      clock.advance(199);
      expect(f.calls).toEqual([]);
      if (gesture === "hold") {
        clock.advance(1);
        expect(f.calls[0]?.service).toBe("hold_control");
        clock.advance(450);
      }
      const event = gesture === "cancel" ? "pointercancel" : "pointerup";
      const beforeRelease = f.calls.length;
      handler(button, event)(pointer(event));
      handler(button, "click")(Object.assign(new Event("click"), { detail: 1 }));
      if (gesture === "hold") {
        expect(f.calls).toHaveLength(beforeRelease + 1);
        expect(f.calls.at(-1)).toEqual({
          domain: "adjustable_bed", service: "stop_all",
          data: {
            device_id: "right-child", side: "right",
            hold_owner: f.calls[0].data.hold_owner, hold_generation: f.calls[0].data.hold_generation,
          },
        });
      } else {
        expect(f.calls).toEqual(gesture === "tap" ? [
          { domain: "button", service: "press", data: { entity_id: id } },
        ] : []);
      }
      clock.advance(1000);
      expect(clock.tasks.size).toBe(0);
    } finally {
      f.finish();
      f.card.disconnectedCallback();
    }
  }));
});

test("Dream Motion Flat sends a press on tap and releases only its own hold", async () => {
  await withKeyboard(() => withHoldClock(async (clock) => {
    const f = fixture();
    const id = "button.dream_motion_flat";
    f.hass.entities[id] = {
      entity_id: id, platform: "adjustable_bed", device_id: "bed", translation_key: "preset_flat",
    };
    f.hass.states[id] = {
      entity_id: id, state: "unknown", last_changed: "", last_updated: "",
      attributes: {
        held_control: "flat", hold_start_delay_ms: 200, hold_release_delay_ms: 0,
        hold_lease_mode: "stream", tap_before_hold: true,
      },
    };
    const bed = bedEntitiesForDevice(f.hass, "bed");
    expect(bed.presets).toEqual([id]);
    const button = tile(f.card._presets(bed));
    const pointer = (type: string) => ({
      type, pointerId: 1, button: 0, isPrimary: true,
      currentTarget: { setPointerCapture() {} }, preventDefault() {},
    }) as unknown as PointerEvent;
    try {
      handler(button, "pointerdown")(pointer("pointerdown"));
      clock.advance(199);
      expect(f.calls).toEqual([]);
      handler(button, "pointerup")(pointer("pointerup"));
      handler(button, "click")(Object.assign(new Event("click"), { detail: 1 }));
      expect(f.calls).toEqual([{ domain: "button", service: "press", data: { entity_id: id } }]);

      handler(button, "pointerdown")(pointer("pointerdown"));
      clock.advance(200);
      const hold = f.calls[1];
      expect(hold).toEqual({
        domain: "adjustable_bed", service: "hold_control", data: {
          device_id: ["bed"], control: "flat", duration: 0.75,
          hold_owner: expect.any(String), hold_generation: expect.any(Number),
        },
      });
      handler(button, "pointerup")(pointer("pointerup"));
      handler(button, "click")(Object.assign(new Event("click"), { detail: 1 }));
      expect(f.calls).toHaveLength(3);
      expect(f.calls[2]).toEqual({
        domain: "adjustable_bed", service: "stop_all", data: {
          device_id: "bed", hold_owner: hold.data.hold_owner, hold_generation: hold.data.hold_generation,
        },
      });
      clock.advance(1000);
      expect(clock.tasks.size).toBe(0);
    } finally {
      f.finish();
      f.card.disconnectedCallback();
    }
  }));
});

for (const ending of ["release", "abandon", "stop"] as const) test(`compact ${ending} before deferred start retains no cleanup ownership`, async () => withKeyboard(async () => withHoldClock(async (clock) => {
  const f = ownershipFixture("native"), bed = f.bed("right");
  (f.card as unknown as AdjustableBedCard).setConfig({ type: "custom:adjustable-bed-card", device_id: "opaque-root", layout: "compact" });
  const back = bed.motors.find((m) => m.key === "back")!; back.heldControls!.up!.startDelayMs = 250;
  const button = f.card._motorDirection(back, "up", bed.stop);
  handler(button, "keydown")(new KeyEvent("Enter")); clock.advance(249); expect(f.calls).toEqual([]);
  if (ending === "release") handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
  else if (ending === "stop") f.stop("right"); else f.card.disconnectedCallback();
  clock.advance(1000);
  expect(f.calls).toEqual(ending === "stop" ? [{ domain: "button", service: "press", data: { entity_id: "button.right_stop" } }] : []);
  expect(clock.tasks.size).toBe(0); f.stopFinishes.forEach((done) => done()); await settle();
})));

test.each(["pointerup", "pointercancel", "window-cancel"])("real card %s selects the release or cancellation service", async (ending) => {
  await withKeyboard(async () => {
    const f = fixture();
    f.hass.entities["button.release"] = { entity_id: "button.release", platform: "adjustable_bed", device_id: "right-child", translation_key: "bedgear_release" };
    f.hass.states["button.release"] = { entity_id: "button.release", state: "unknown", attributes: {} } as HomeAssistant["states"][string];
    f.hass.states["button.mx_memory1"].attributes.hold_release_button_key = "bedgear_release";
    f.hass.states["button.mx_memory1"].attributes.held_control = "vivasleep_tilt_down";
    const button = tile(f.card._utility(bedEntitiesForDevice(f.hass, "right-child")));
    const event = (type: string) => ({ type, pointerId: 7, button: 0, isPrimary: true,
      currentTarget: { setPointerCapture() {} }, preventDefault() {} });
    handler(button, "pointerdown")(event("pointerdown"));
    expect(f.calls[0]?.service).toBe("hold_control");
    if (ending === "window-cancel") {
      const card = f.card as unknown as { _windowPointerEnd(e: unknown): void };
      card._windowPointerEnd(event("pointercancel"));
    } else handler(button, ending)(event(ending));
    expect(f.calls[1]).toEqual({
      domain: ending === "pointerup" ? "button" : "adjustable_bed",
      service: ending === "pointerup" ? "press" : "cancel_hold",
      data: { entity_id: "button.release" },
    });
    // Bubbling/window completion cannot send a second release.
    (f.card as unknown as { _windowPointerEnd(e: unknown): void })._windowPointerEnd(event("pointercancel"));
    expect(f.calls).toHaveLength(2);
    f.finish();
    f.card.disconnectedCallback();
  });
});

test.each(["wired", "wireless"])("synchronization %s requires the card acknowledgement", async (mode) => {
  await withKeyboard(() => {
  const f = fixture();
  const entityId = "button." + mode;
  f.hass.entities[entityId] = { ...f.hass.entities["button.mx_memory1"], entity_id: entityId };
  f.hass.states[entityId] = { ...f.hass.states["button.mx_memory1"], entity_id: entityId, attributes: { requires_confirmation: true } };
  delete f.hass.states["button.mx_memory1"];
  delete f.hass.entities["button.mx_memory1"];
  const card = f.card as unknown as CardUnderTest & {
    _confirmDialog(id: string): TemplateResult;
  };
  const button = tile(card._utility(bedEntitiesForDevice(f.hass, "right-child")));
  handler(button, "click")(new Event("click"));
  expect(f.calls).toEqual([]);
  const dialog = card._confirmDialog(entityId);
  const index = dialog.strings.findLastIndex((s) => s.endsWith("@click="));
  (dialog.values[index] as () => void)();
  expect(f.calls).toEqual([{ domain: "adjustable_bed", service: "press_confirmed",
    data: { entity_id: entityId, confirmed: true } }]);
  card.disconnectedCallback();
  });
});

for (const surface of ["motor", "tile"] as const) {
test.each(["pointerup", "pointercancel", "window-cancel", "abandon", "keyup", "blur"])(`actual HA VivaSleep ${surface} metadata routes %s`, async (ending) => {
  await withKeyboard(async () => {
    const calls: Array<{ domain: string; service: string; data: Record<string, unknown> }> = [];
    let finish: (() => void) | undefined;
    const hass = { ...structuredClone(vivaMetadata), devices: { receiver: { id: "receiver" } },
      language: "en", locale: { language: "en" }, themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
      callService: async (domain: string, service: string, data: Record<string, unknown>) => {
        calls.push({ domain, service, data });
        if (service === "hold_control") await new Promise<void>((resolve) => { finish = resolve; });
      },
    } as unknown as HomeAssistant;
    const card = new AdjustableBedCard() as unknown as CardUnderTest & {
      _motorDirection(motor: MotorEntity, dir: "up" | "down", stopId?: string): TemplateResult;
      _actionTile(entityId: string, stopId?: string): TemplateResult;
      _windowPointerEnd(e: unknown): void;
    };
    card.hass = hass;
    const bed = bedEntitiesForDevice(hass, "receiver");
    const motor = surface === "motor"
      ? bed.motors.find((m) => m.key === "tilt")!
      : heldButtonMotor(hass, "button.bedgear_flat")!;
    expect(motor).toBeDefined();
    const control = surface === "motor" ? "vivasleep_tilt_down" : "vivasleep_preset_flat";
    expect(surface === "motor" ? motor.heldControls?.down?.control : motor.heldControl?.control).toBe(control);
    expect(motor.releaseButton).toBe("button.bedgear_release_held_control");
    const button = surface === "motor"
      ? card._motorDirection(motor, "down", bed.stop)
      : card._actionTile("button.bedgear_flat", bed.stop);
    const event = (type: string) => ({ type, pointerId: 3, button: 0, isPrimary: true,
      currentTarget: { setPointerCapture() {} }, preventDefault() {} });
    if (ending === "keyup" || ending === "blur") handler(button, "keydown")(new KeyEvent("Enter"));
    else handler(button, "pointerdown")(event("pointerdown"));
    expect(calls[0]?.service).toBe("hold_control");
    expect(calls[0]?.data.control).toBe(control);
    if (ending === "abandon") card._hold.abandon();
    else if (ending === "window-cancel") card._windowPointerEnd(event("pointercancel"));
    else if (ending === "keyup") handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
    else handler(button, ending)(event(ending));
    const normalRelease = ending === "pointerup" || ending === "keyup";
    expect(calls[0].data.hold_owner).toEqual(expect.any(String));
    expect(calls[1]).toEqual({ domain: "adjustable_bed", service: "stop_all", data: {
      device_id: "receiver", hold_owner: calls[0].data.hold_owner,
      hold_generation: calls[0].data.hold_generation,
      ...(!normalRelease ? { hold_cancelled: true } : {}),
    } });
    finish?.();
    card.disconnectedCallback();
    const attributes = hass.states["cover.bedgear_tilt"].attributes;
    attributes.hold_release_button_key = "missing_release";
    const tilt = () => bedEntitiesForDevice(hass, "receiver").motors.find((m) => m.key === "tilt");
    expect(tilt()?.releaseButton).toBeUndefined();
    expect(tilt()?.heldControls).toBeDefined();
    delete attributes.hold_lease_mode;
    expect(tilt()?.heldControls).toBeUndefined();
  });
});
}

for (const activation of ["keydown", "click"] as const) test(`${activation}: reconfiguring a compact card preserves another card's scoped press`, async () => {
  await withKeyboard(async () => {
    const f = ownershipFixture("native");
    const cfg = { type: "custom:adjustable-bed-card", device_id: "opaque-root", layout: "compact" } as const;
    const first = f.card as unknown as AdjustableBedCard;
    first.setConfig(cfg);
    f.hass.states["cover.right_back"].attributes.hold_scoped_release = true;
    const right = f.bed("right");
    const motor = right.motors.find((m) => m.key === "back")!;
    expect(motor.heldControls?.up?.scopedRelease).toBe(true);
    motor.timedMove = undefined;
    const firstButton = f.card._motorDirection(motor, "up", right.stop);
    handler(firstButton, activation)(activation === "keydown"
      ? new KeyEvent("Enter")
      : Object.assign(new Event("click"), { detail: 0 }));
    f.finishes[0]();
    await settle();

    const second = new AdjustableBedCard();
    second.hass = f.hass;
    second.setConfig(cfg);
    const secondButton = (second as unknown as CardUnderTest)._motorDirection(motor, "up", right.stop);
    handler(secondButton, "keydown")(new KeyEvent("Enter"));
    first.setConfig({ ...cfg, show_header: false });
    expect(f.calls.map((call) => call.service)).toEqual([
      activation === "keydown" ? "hold_control" : "open_cover",
      "hold_control",
    ]);

    handler(secondButton, "keyup")(new KeyEvent("Enter", "keyup"));
    expect(f.calls[2]).toEqual({
      domain: "adjustable_bed", service: "stop_all", data: {
        device_id: "opaque-right",
        hold_owner: f.calls[1].data.hold_owner, hold_generation: f.calls[1].data.hold_generation,
      },
    });
    f.finishes[1]();
    await settle();
    first.disconnectedCallback();
    second.disconnectedCallback();
  });
});

test("held utility tile works with only its dedicated release", async () => {
  await withKeyboard(async () => {
    const f = fixture();
    delete f.hass.entities["button.right_stop"];
    delete f.hass.states["button.right_stop"];
    f.hass.entities["button.release"] = {
      entity_id: "button.release", platform: "adjustable_bed",
      device_id: "right-child", translation_key: "release_held_control",
    };
    f.hass.states["button.release"] = {
      entity_id: "button.release", state: "unknown", attributes: {},
    } as HomeAssistant["states"][string];
    f.hass.states["button.mx_memory1"].attributes.hold_release_button_key = "release_held_control";
    try {
      const bed = bedEntitiesForDevice(f.hass, "right-child");
      expect(bed.stop).toBeUndefined();
      const button = tile(f.card._utility(bed));
      expect(button.values[button.strings.findIndex((part) => part.endsWith("?disabled="))]).toBe(false);
      handler(button, "keydown")(new KeyEvent("Enter"));
      expect(f.calls[0]?.service).toBe("hold_control");
      handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
      expect(f.calls[1]).toEqual({
        domain: "button", service: "press", data: { entity_id: "button.release" },
      });
      expect(f.calls).toHaveLength(2);
      f.finish();
      await Promise.resolve();
    } finally {
      f.card.disconnectedCallback();
    }
  });
});

test("held utility tile can release its own lease without a STOP entity", async () => {
  await withKeyboard(async () => {
    const f = fixture();
    delete f.hass.entities["button.right_stop"];
    delete f.hass.states["button.right_stop"];
    const item = f.hass.states["button.mx_memory1"];
    try {
      const bed = bedEntitiesForDevice(f.hass, "right-child");
      expect(bed.stop).toBeUndefined();
      const disabled = (button: TemplateResult) =>
        button.values[button.strings.findIndex((part) => part.endsWith("?disabled="))];
      expect(disabled(tile(f.card._utility(bed)))).toBe(true);
      item.attributes.hold_lease_mode = "latched";
      const button = tile(f.card._utility(bed));
      expect(disabled(button)).toBe(false);
      handler(button, "keydown")(new KeyEvent("Enter"));
      expect(f.calls[0]?.service).toBe("hold_control");
      const { hold_owner, hold_generation } = f.calls[0].data;
      handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
      expect(f.calls[1]).toEqual({
        domain: "adjustable_bed", service: "stop_all",
        data: { device_id: "right-child", side: "right", hold_owner, hold_generation },
      });
      expect(f.calls).toHaveLength(2);
      f.finish();
      await Promise.resolve();
    } finally {
      f.card.disconnectedCallback();
    }
  });
});

test.each(["absent", "missing-state", "unavailable", "wrong-device", "wrong-side"])(
  "held utility tile uses its scoped lease with a %s dedicated release",
  async (failure) => await withKeyboard(async () => {
    const f = fixture();
    delete f.hass.entities["button.right_stop"];
    delete f.hass.states["button.right_stop"];
    const item = f.hass.states["button.mx_memory1"];
    item.attributes.hold_release_button_key = "release_held_control";
    item.attributes.hold_lease_mode = "latched";
    // Disable the placement fixture's synthetic states for this availability case.
    f.hass.states = { ...f.hass.states };
    if (failure !== "absent") {
      f.hass.entities["button.release"] = {
        entity_id: "button.release", platform: "adjustable_bed",
        device_id: failure === "wrong-device" ? "left-child" : "right-child",
        translation_key: "release_held_control",
      };
      if (failure !== "missing-state") {
        f.hass.states["button.release"] = {
          ...item,
          entity_id: "button.release",
          state: failure === "unavailable" ? "unavailable" : "unknown",
          attributes: { bed_side: failure === "wrong-side" ? "left" : "right" },
        };
      }
    }
    try {
      const bed = bedEntitiesForDevice(f.hass, "right-child");
      expect(bed.stop).toBeUndefined();
      expect(heldButtonMotor(f.hass, item.entity_id)?.releaseButton).toBeUndefined();
      const button = tile(f.card._utility(bed));
      expect(button.values[button.strings.findIndex((part) => part.endsWith("?disabled="))]).toBe(false);
      handler(button, "keydown")(new KeyEvent("Enter"));
      expect(f.calls[0]?.service).toBe("hold_control");
      const { hold_owner, hold_generation } = f.calls[0].data;
      handler(button, "keyup")(new KeyEvent("Enter", "keyup"));
      expect(f.calls[1]).toEqual({
        domain: "adjustable_bed", service: "stop_all",
        data: { device_id: "right-child", side: "right", hold_owner, hold_generation },
      });
      expect(f.calls).toHaveLength(2);
      f.finish();
      await Promise.resolve();
    } finally {
      f.card.disconnectedCallback();
    }
  }),
);

test.each(["tap", "hold", "preempt", "assistive"] as const)("Stop with a distinct held command handles %s", async (gesture) => {
  await withKeyboard(() => withHoldClock(async (clock) => {
    const f = fixture();
    const id = "button.right_stop";
    Object.assign(f.hass.states[id].attributes, {
      held_control: "stop", hold_lease_mode: "stream", hold_start_delay_ms: 1000,
      hold_release_delay_ms: 0, tap_before_hold: true,
    });
    const bed = bedEntitiesForDevice(f.hass, "right-child");
    const stop = tile(f.card._motors(bed));
    try {
      if (gesture === "preempt" || gesture === "assistive") {
        handler(tile(f.card._utility(bed)), "keydown")(new KeyEvent("Enter"));
        expect(f.calls[0]?.service).toBe("hold_control");
        if (gesture === "assistive") {
          handler(stop, "click")(Object.assign(new Event("click"), { detail: 0 }));
        } else {
          handler(stop, "keydown")(new KeyEvent(" "));
        }
        expect(f.calls[1]?.data.entity_id).toBe(id);
        expect(f.card._hold.heldKey).toBeNull();
        clock.advance(1000);
        expect(f.calls).toHaveLength(2);
        return;
      }
      handler(stop, "keydown")(new KeyEvent(" "));
      clock.advance(999);
      expect(f.calls).toEqual([]);
      if (gesture === "hold") clock.advance(1);
      handler(stop, "keyup")(new KeyEvent(" ", "keyup"));
      if (gesture === "hold") {
        expect(f.calls.map((call) => call.service)).toEqual(["hold_control", "stop_all"]);
        expect(f.calls[0].data.control).toBe("stop");
        expect(f.calls[1].data.hold_owner).toBe(f.calls[0].data.hold_owner);
      } else {
        expect(f.calls).toEqual([{ domain: "button", service: "press", data: { entity_id: id } }]);
      }
    } finally { f.finish(); f.card.disconnectedCallback(); }
  }));
});
