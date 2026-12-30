// Saved positions and the reference dialog through the card's real templates (#601).
import { expect, test } from "bun:test";
import type { TemplateResult } from "lit";
import dauphinMetadata from "../../../../tests/fixtures/dauphin_card_metadata.json";
import { bedEntitiesForDevice } from "./discovery";
import type { AdjustableBedCardConfig, HomeAssistant } from "./types";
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

type Call = { service: string; data: Record<string, unknown> };

function fixture(backState: "tracking" | "unknown", tvLift = false) {
  const calls: Call[] = [];
  const entity = (id: string, key: string) => ({
    entity_id: id, platform: "adjustable_bed", device_id: "bed", translation_key: key,
  });
  const hass = placed({
    entities: {
      "cover.back": entity("cover.back", "back"),
      "cover.legs": entity("cover.legs", "legs"),
      "number.back_est": entity("number.back_est", "back_position_estimated"),
      "number.legs_est": entity("number.legs_est", "legs_position_estimated"),
      "sensor.saved": entity("sensor.saved", "saved_positions"),
    },
    states: {
      "cover.back": { entity_id: "cover.back", state: "open", attributes: {} },
      "cover.legs": { entity_id: "cover.legs", state: "open", attributes: {} },
      "number.back_est": {
        entity_id: "number.back_est",
        state: backState === "tracking" ? "42" : "unknown",
        attributes: { estimate_state: backState, last_estimate: 42, estimate_reason: "remote" },
      },
      "number.legs_est": {
        entity_id: "number.legs_est", state: "20", attributes: { estimate_state: "tracking" },
      },
      "sensor.saved": {
        entity_id: "sensor.saved", state: "1",
        attributes: { positions: [{ id: "p1", name: "Reading", button: true, beds: { bed: { back: 45, legs: 20 } } }] },
      },
    },
    devices: {}, themes: {}, language: "en", locale: { language: "en" },
    formatEntityName: (state: { entity_id: string }) => state.entity_id,
    callService: async (_domain: string, service: string, data: Record<string, unknown>) => {
      calls.push({ service, data });
    },
  } as unknown as HomeAssistant);
  if (tvLift) {
    hass.entities["cover.back"].translation_key = "tv_lift";
    hass.entities["number.back_est"].translation_key = "tv_lift_position_estimated";
    delete hass.entities["cover.legs"];
    delete hass.entities["number.legs_est"];
    hass.states["sensor.saved"].attributes.positions = [
      { id: "p1", name: "TV open", button: true, beds: { bed: { tv_lift: 42 } } },
    ];
  }
  const card = new AdjustableBedCard() as unknown as Record<string, unknown> & {
    hass: HomeAssistant;
    setConfig(config: AdjustableBedCardConfig): void;
    render(): TemplateResult;
    shouldUpdate(changed: Map<string, HomeAssistant>): boolean;
    _estimateDialog?: Record<string, unknown>;
    _savedPositions(ctx: unknown): TemplateResult;
    _estimateDialogTemplate(): TemplateResult;
    _motors(bed: unknown, a?: unknown, b?: unknown, ctx?: unknown): TemplateResult;
  };
  card.hass = hass;
  (card as unknown as { _config: unknown })._config = { type: "custom:adjustable-bed-card", device_id: "bed" };
  const bed = bedEntitiesForDevice(hass, "bed");
  const ctx = {
    deviceId: "bed", paired: false,
    sides: [{ key: "bed", deviceId: "bed", label: "Bed", motors: bed.motors }],
    savedPositions: bed.savedPositions,
  };
  return { card, calls, ctx, bed };
}

function templates(value: unknown, out: TemplateResult[] = []): TemplateResult[] {
  if (Array.isArray(value)) value.forEach((v) => templates(v, out));
  else if (value && typeof value === "object" && "strings" in value && "values" in value) {
    out.push(value as TemplateResult);
    (value as TemplateResult).values.forEach((v) => templates(v, out));
  }
  return out;
}

function text(template: TemplateResult): string {
  return templates(template)
    .flatMap((t) => [...t.strings, ...t.values.filter((v) => typeof v === "string")])
    .join("");
}

function clicks(template: TemplateResult, marker: string): Array<() => void> {
  return templates(template)
    .filter((t) => t.strings.join("").includes(marker))
    .flatMap((t) => t.strings.flatMap((s, i) => (s.endsWith("@click=") ? [t.values[i] as () => void] : [])));
}

test("an unknown estimate disables saved positions and shows the reason", () => {
  const { card, ctx, bed } = fixture("unknown");
  const saved = card._savedPositions(ctx);
  const tile = templates(saved).find((t) => t.strings.join("").includes("tile-sublabel") || t.values.includes("Reading"));
  expect(tile?.values).toContain(true); // ?disabled
  const motors = text(card._motors(bed, undefined, undefined, ctx));
  expect(motors).toContain("Position unknown: you reported using the remote");
  expect(motors).toContain("Unknown");
});

test("tapping a tracking saved position recalls it by id", async () => {
  const { card, ctx, calls } = fixture("tracking");
  const [recall] = clicks(card._savedPositions(ctx), "tile-label")
    .slice(1); // the section template itself owns the Save tile handler
  recall();
  await Promise.resolve();
  expect(calls).toEqual([{ service: "estimate_recall_position", data: { device_id: "bed", position: "p1" } }]);
});

test("TV lift estimated height and saved heights use the lift motor", async () => {
  const { card, ctx, bed, calls } = fixture("tracking", true);
  expect(bed.motors).toHaveLength(1);
  expect(bed.motors[0].key).toBe("tv_lift");
  expect(bed.motors[0].estimate).toBe("number.back_est");
  const controls = card._motors(bed, undefined, undefined, ctx);
  expect(text(controls)).toContain("TV lift");
  expect(text(controls)).toContain("≈ 42%");
  const events: Event[] = [];
  card.dispatchEvent = (event: Event) => { events.push(event); return true; };
  const [openHeight] = clicks(controls, "position-label");
  expect(openHeight).toBeFunction();
  openHeight();
  expect(events[0].type).toBe("hass-more-info");
  expect((events[0] as CustomEvent).detail).toEqual({ entityId: "number.back_est" });
  const [recall] = clicks(card._savedPositions(ctx), "tile-label").slice(1);
  recall();
  await Promise.resolve();
  expect(calls.at(-1)).toEqual({
    service: "estimate_recall_position", data: { device_id: "bed", position: "p1" },
  });
  card._estimateDialog = { kind: "reference", ctx, choice: "flat", phase: "choose" };
  expect(text(card._estimateDialogTemplate())).toContain("Fully lowered now");
  clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!();
  expect(calls.at(-1)).toEqual({
    service: "estimate_set_reference", data: { device_id: "bed", motors: ["tv_lift"] },
  });
});

test("lower to flat moves first, then the user confirms flat", async () => {
  const { card, ctx, calls } = fixture("unknown");
  card._estimateDialog = { kind: "reference", ctx, choice: "lower", phase: "choose" };
  let primary = clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!;
  primary();
  expect(calls.map((c) => c.service)).toEqual(["lower_to_flat"]);
  // Confirming flat waits for the lowering to finish.
  expect(card._estimateDialog?.phase).toBe("lowering");
  clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!();
  expect(calls.map((c) => c.service)).toEqual(["lower_to_flat"]);
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(card._estimateDialog?.phase).toBe("lowered");
  primary = clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!;
  primary();
  expect(calls.at(-1)).toEqual({
    service: "estimate_set_reference", data: { device_id: "bed", motors: ["back", "legs"] },
  });
  expect(card._estimateDialog).toBeUndefined();
});

test("closing the dialog while lowering stops the bed", () => {
  const { card, ctx, calls } = fixture("unknown");
  card._estimateDialog = { kind: "reference", ctx, choice: "lower", phase: "lowering" };
  (card as unknown as { _closeEstimateDialog(): void })._closeEstimateDialog();
  expect(calls).toEqual([{ service: "stop_all", data: { device_id: "bed" } }]);
  expect(card._estimateDialog).toBeUndefined();
});

test("removing the card while lowering stops the bed", () => {
  const { card, ctx, calls } = fixture("unknown");
  card._estimateDialog = { kind: "reference", ctx, choice: "lower", phase: "lowering" };
  // The lifecycle detaches window listeners. Use a window of its own rather
  // than whatever another test file left behind, and restore it afterwards.
  const previous = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "window", { configurable: true, value: new EventTarget() });
  try {
    (card as unknown as { disconnectedCallback(): void }).disconnectedCallback();
  } finally {
    if (previous) Object.defineProperty(globalThis, "window", previous);
    else Reflect.deleteProperty(globalThis, "window");
  }
  expect(calls).toEqual([{ service: "stop_all", data: { device_id: "bed" } }]);
  expect(card._estimateDialog).toBeUndefined();
});

test("a failed lowering never offers to confirm flat", async () => {
  const { card, ctx } = fixture("unknown");
  card.hass.callService = async () => { throw new Error("not connected"); };
  card._estimateDialog = { kind: "reference", ctx, choice: "lower", phase: "choose" };
  clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!();
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(card._estimateDialog?.phase).toBe("choose");
});

test("saving names the current position and keeps the button choice", () => {
  const { card, ctx, calls } = fixture("tracking");
  card._estimateDialog = { kind: "save", ctx, name: " Reading ", button: false };
  clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!();
  expect(calls).toEqual([{
    service: "estimate_save_position", data: { device_id: "bed", name: "Reading", create_button: false },
  }]);
});

test("moving a saved position keeps its edit dialog open at the list's ends", () => {
  const { card, ctx, calls } = fixture("tracking");
  const positions = [
    { id: "p1", name: "Reading", button: true, beds: { bed: { back: 45 } } },
    { id: "p2", name: "Sleep", button: true, beds: { bed: { back: 0 } } },
  ];
  card.hass.states["sensor.saved"].attributes.positions = positions;
  const edit = (position: (typeof positions)[number]) => {
    card._estimateDialog = { kind: "edit", ctx, position, name: position.name, button: true };
    const order = templates(card._estimateDialogTemplate())
      .find((t) => t.strings.join("").includes("dialog-order"))!;
    // ?disabled of Move earlier and Move later, then their click handlers.
    return { disabled: order.values.filter((v) => typeof v === "boolean"), moves: clicks(order, "dialog-order") };
  };
  expect(edit(positions[0]).disabled).toEqual([true, false]);
  const last = edit(positions[1]);
  expect(last.disabled).toEqual([false, true]);
  last.moves[0]();
  expect(calls).toEqual([{
    service: "estimate_move_position", data: { device_id: "bed", position: "p2", direction: "earlier" },
  }]);
  expect(card._estimateDialog?.kind).toBe("edit");
});

test("compact readouts show estimate-only motors as the graphic labels them", () => {
  const entity = (id: string, key: string) => ({
    entity_id: id, platform: "adjustable_bed", device_id: "bed", translation_key: key,
  });
  const estimate = (id: string, state: string, attributes: Record<string, unknown>) =>
    ({ entity_id: id, state, attributes });
  const hass = placed({
    entities: Object.fromEntries(["back_up", "back_down", "legs_up", "legs_down"]
      .map((key) => [`button.bed_${key}`, entity(`button.bed_${key}`, key)])),
    states: {} as Record<string, unknown>,
    devices: {}, themes: {}, language: "en", locale: { language: "en" },
    callService: async () => undefined,
  } as unknown as HomeAssistant);
  for (const motor of ["back", "legs"])
    hass.entities[`number.bed_${motor}_est`] = entity(`number.bed_${motor}_est`, `${motor}_position_estimated`);
  const card = new AdjustableBedCard() as unknown as {
    hass: HomeAssistant; _config: unknown; _compactReadouts(sides: unknown[]): TemplateResult;
  };
  card.hass = hass;
  card._config = { type: "custom:adjustable-bed-card", device_id: "bed", layout: "compact" };
  const readout = (back: unknown, legs: unknown): string => {
    hass.states["number.bed_back_est"] = back as never;
    hass.states["number.bed_legs_est"] = legs as never;
    const bed = bedEntitiesForDevice(hass, "bed");
    expect(bed.motors.every((m) => m.estimate && !m.cover)).toBe(true);
    return text(card._compactReadouts([{ key: "both", label: "Bed", bed }]));
  };
  expect(readout(
    estimate("number.bed_back_est", "42", { estimate_state: "tracking" }),
    estimate("number.bed_legs_est", "unknown", { estimate_state: "unconfirmed", last_estimate: 20 }),
  )).toContain("≈ 42% / Was ≈ 20%");
  // Unknown, and not calibrated (unavailable), read "?" as on the graphic.
  const unknown = readout(
    estimate("number.bed_back_est", "unknown", { estimate_state: "unknown" }),
    estimate("number.bed_legs_est", "unavailable", {}),
  );
  expect(unknown).toContain("? / ?");
  expect(unknown).not.toContain("Position feedback unavailable");
});

test("a preset that overwrites a saved position asks in the card's own dialog", () => {
  const { card, calls } = fixture("tracking");
  card.hass.states["button.save"] = { entity_id: "button.save", state: "unknown",
    attributes: { requires_confirmation: true }, last_changed: "", last_updated: "" };
  const press = (card as unknown as { _press(id: string): void })._press.bind(card);
  press("button.save");
  expect(card._estimateDialog).toMatchObject({ kind: "confirm", entityId: "button.save" });
  (card as unknown as { _closeEstimateDialog(): void })._closeEstimateDialog();
  expect(calls).toEqual([]);
  press("button.save");
  clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!();
  expect(calls).toEqual([{ service: "press_confirmed", data: { entity_id: "button.save", confirmed: true } }]);
  expect(card._estimateDialog).toBeUndefined();
});

function dauphinCard() {
  const { card, calls } = fixture("tracking");
  card.hass.entities = structuredClone(dauphinMetadata.entities) as HomeAssistant["entities"];
  card.hass.states = structuredClone(dauphinMetadata.states) as HomeAssistant["states"];
  const controls = card as typeof card & {
    _memory(bed: ReturnType<typeof bedEntitiesForDevice>): TemplateResult;
    _presets(bed: ReturnType<typeof bedEntitiesForDevice>): TemplateResult;
  };
  const config = { type: "custom:adjustable-bed-card", device_id: "receiver" };
  controls.setConfig(config);
  const bed = bedEntitiesForDevice(card.hass, "receiver");
  return { card: controls, calls, config, bed };
}

test("disabling Save while a slot is armed restores recall on the next tap", () => {
  const { card, calls, config, bed } = dauphinCard();
  clicks(card._memory(bed), "set-btn")[0]();
  const save = clicks(card._memory(bed), "tile-label")[0];
  card.setConfig({ ...config, memory_save: false });
  save();
  expect(card._estimateDialog).toBeUndefined();
  expect(clicks(card._memory(bed), "set-btn")).toHaveLength(0);
  clicks(card._memory(bed), "tile-label")[0]();
  expect(calls).toEqual([{ service: "press", data: { entity_id: "button.dauphin_memory_1" } }]);
});

test("switching receivers dismisses the previous receiver's pending confirmation", () => {
  const { card, calls, config, bed } = dauphinCard();
  clicks(card._memory(bed), "set-btn")[0]();
  clicks(card._memory(bed), "tile-label")[0]();
  const approve = clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!;
  card.setConfig({ ...config, device_id: "other" });
  expect(card._estimateDialog).toBeUndefined();
  approve();
  expect(calls).toEqual([]);
});

for (const hideAll of [false, true]) {
  test(`restoring hidden ${hideAll ? "slots" : "saves"} does not arm Save again`, () => {
    const { card, calls, bed } = dauphinCard();
    card.render();
    clicks(card._memory(bed), "set-btn")[0]();
    const entities = card.hass.entities;
    const hidden = { ...entities };
    for (const slot of bed.memory) {
      for (const id of [slot.save, hideAll && slot.goto]) {
        if (id) hidden[id] = { ...entities[id], hidden: true };
      }
    }
    card.hass = { ...card.hass, entities: hidden };
    card.render();
    card.hass = { ...card.hass, entities };
    card.render();
    clicks(card._memory(bed), "tile-label")[0]();
    expect(calls).toEqual([{ service: "press", data: { entity_id: "button.dauphin_memory_1" } }]);
    expect(card._estimateDialog).toBeUndefined();
  });
}

function pairedPrompt() {
  const { card, calls, bed, config } = dauphinCard();
  const receiver = { id: "receiver", parent_device_id: "pair" };
  card.hass.devices = {
    pair: { id: "pair" }, receiver,
    right: { id: "right", parent_device_id: "pair" },
  };
  const recall = "button.dauphin_memory_1";
  const id = "button.right_memory_1";
  card.hass.entities[id] = { ...card.hass.entities[recall], entity_id: id, device_id: "right" };
  card.hass.states[id] = { ...card.hass.states[recall], entity_id: id };
  card.setConfig({ ...config, device_id: "right", default_target: "receiver" });
  card.render();
  clicks(card._memory(bed), "set-btn")[0]();
  clicks(card._memory(bed), "tile-label")[0]();
  const approve = clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!;
  card.hass = { ...card.hass, devices: { ...card.hass.devices, receiver: { ...receiver, name: "Left" } } };
  card.render();
  expect(card._estimateDialog?.entityId).toBe("button.dauphin_save_memory_1");
  return { card, calls, approve };
}

for (const renderFirst of [false, true]) {
  test(`unpairing cancels the other receiver's prompt ${renderFirst ? "after" : "before"} render`, () => {
    const { card, calls, approve } = pairedPrompt();
    card.hass = { ...card.hass, devices: { receiver: { id: "receiver" }, right: { id: "right" } } };
    if (renderFirst) card.render();
    approve();
    expect(calls).toEqual([]);
    expect(card._estimateDialog).toBeUndefined();
  });
}

for (const change of ["before render", "after render", "first reading", "hidden before render", "hidden after render", "in compact details"]) {
  test(`a changed side selector cancels Save (${change})`, () => {
    const { card, calls } = dauphinCard();
    const id = "select.active_side";
    const base = "button.dauphin_memory_1";
    const hidden = change.startsWith("hidden");
    card.hass.entities[id] = { ...card.hass.entities[base], entity_id: id, hidden };
    const selector = { ...card.hass.states[base], entity_id: id, state: "Left", attributes: { card_section: "motors" } };
    if (change !== "first reading") card.hass.states[id] = selector;
    const bed = bedEntitiesForDevice(card.hass, "receiver");
    expect(bed.controlSide).toBe(hidden || change === "first reading" ? undefined : id);
    card.render();
    clicks(card._memory(bed), "set-btn")[0]();
    clicks(card._memory(bed), "tile-label")[0]();
    const approve = clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!;
    const host = change === "in compact details" ? dauphinCard().card : card;
    if (host !== card) {
      host.hass = card.hass;
      host._detailsCard = card;
    }
    const old = host.hass;
    host.hass = { ...old, states: { ...old.states, [id]: { ...selector, state: "Right" } } };
    if (change.endsWith("after render")) {
      expect(card.shouldUpdate(new Map([["hass", old]]))).toBe(true);
      card.render();
      expect(card._estimateDialog).toBeUndefined();
    }
    approve();
    expect(calls).toEqual([]);
    expect(card._estimateDialog).toBeUndefined();
  });
}

test("a pending Save cannot follow an entity into the other pane", () => {
  const { card, calls, approve } = pairedPrompt();
  const id = "button.dauphin_save_memory_1";
  card.hass = { ...card.hass, entities: {
    ...card.hass.entities, [id]: { ...card.hass.entities[id], device_id: "right" },
  } };
  card.render();
  approve();
  expect(calls).toEqual([]);
  expect(card._estimateDialog).toBeUndefined();
});

test("a tile cannot save to a reassigned entity before the next render", () => {
  const { card, calls, bed } = dauphinCard();
  clicks(card._memory(bed), "set-btn")[0]();
  const save = clicks(card._memory(bed), "tile-label")[0];
  const id = "button.dauphin_save_memory_1";
  card.hass = { ...card.hass, entities: {
    ...card.hass.entities, [id]: { ...card.hass.entities[id], device_id: "other" },
  } };
  save();
  expect(card._estimateDialog).toBeUndefined();
  expect(calls).toEqual([]);
});

test("a side change invalidates confirmation even before the next render", () => {
  const { card, calls, approve } = pairedPrompt();
  const id = "button.dauphin_save_memory_1";
  const save = card.hass.states[id];
  card.hass = { ...card.hass, states: {
    ...card.hass.states, [id]: { ...save, attributes: { ...save.attributes, bed_side: "right" } },
  } };
  approve();
  expect(calls).toEqual([]);
  expect(card._estimateDialog).toBeUndefined();
});

test("an old position editor cannot delete a position after changing devices", () => {
  const { card, calls, ctx } = fixture("tracking");
  const position = { id: "p1", name: "Reading", beds: { bed: { back: 45 } } };
  card._estimateDialog = { kind: "edit", ctx, position, name: position.name, button: true };
  const remove = clicks(card._estimateDialogTemplate(), "dialog-btn danger")[0];
  card.setConfig({ type: "custom:adjustable-bed-card", device_id: "other" });
  remove();
  expect(calls).toEqual([]);
});

test("HA DAUPHIN buttons confirm memory and named preset saves through the card", () => {
  const { card, calls, bed } = dauphinCard();
  expect(bed.memory.map(({ save }) => save)).toEqual([
    "button.dauphin_save_memory_1", "button.dauphin_save_memory_2",
  ]);
  expect(bed.presetSaves).toHaveLength(3);
  const confirm = (entityId: string) => {
    expect(card._estimateDialog).toMatchObject({ kind: "confirm", entityId });
    clicks(card._estimateDialogTemplate(), "dialog-btn primary").at(-1)!();
  };

  clicks(card._memory(bed), "set-btn")[0]();
  clicks(card._memory(bed), "tile-label")[0]();
  expect(calls).toEqual([]);
  confirm("button.dauphin_save_memory_1");

  clicks(card._presets(bed), "tile-label")[0]();
  expect(calls).toHaveLength(1);
  confirm(bed.presetSaves[0]);
  expect(calls).toEqual([
    { service: "press_confirmed", data: { entity_id: "button.dauphin_save_memory_1", confirmed: true } },
    { service: "press_confirmed", data: { entity_id: bed.presetSaves[0], confirmed: true } },
  ]);
});

test("the full card's size follows the sections it shows", () => {
  const { card } = fixture("tracking");
  const size = (config: Record<string, unknown>) => {
    (card as unknown as { _config: unknown })._config = { type: "custom:adjustable-bed-card", device_id: "bed", ...config };
    return (card as unknown as { getCardSize(): number }).getCardSize();
  };
  // Header, two motor rows with their heading, and saved positions.
  expect(size({ show_graphic: false })).toBe(6);
  expect(size({ show_graphic: false, show_saved_positions: false })).toBe(4);
  expect(size({ show_graphic: false, show_motors: false, show_saved_positions: false })).toBe(1);
});

test("only a save's confirmation says it replaces the saved preset", () => {
  const { card } = fixture("tracking");
  const ask = (id: string, role?: string, key?: string): string => {
    card.hass.states[id] = { entity_id: id, state: "unknown", last_changed: "", last_updated: "",
      attributes: { requires_confirmation: true, ...(role ? { card_role: role } : {}),
        ...(key ? { confirmation_key: key } : {}) } };
    return text((card as unknown as { _confirmDialog(id: string): TemplateResult })._confirmDialog(id));
  };
  expect(ask("button.save_tv", "save")).toContain("This replaces the saved preset.");
  expect(ask("button.reset_positions", "save", "logicdata_confirm_reset_memory"))
    .toContain("Reset all saved positions on the bed?");
  const reset = ask("button.factory_reset");
  expect(reset).toContain("Send ");
  expect(reset).toContain(" to the bed?");
  expect(reset).not.toContain("saved preset");
  // An action with its own text says what to know before confirming.
  const remove = ask("button.remove_devices", undefined, "emma_motion_confirm_remove");
  expect(remove).toContain("Home Assistant may have to pair again");
  expect(remove).not.toContain("Send ");
});

test("a card whose bed was removed asks to pick the bed again", () => {
  const { card } = fixture("tracking");
  const render = (): string => text((card as unknown as { render(): TemplateResult }).render());
  card.hass.devices = { other: { id: "other" } } as unknown as HomeAssistant["devices"];
  expect(render()).toContain("Pick the bed again in the card settings.");
  card.hass.devices = { bed: { id: "bed" } } as unknown as HomeAssistant["devices"];
  expect(render()).not.toContain("Pick the bed again");
});

test("the Both pane of a pair offers matching one side to the other", async () => {
  const calls: Array<{ domain: string; service: string; data: Record<string, unknown> }> = [];
  const entity = (id: string, key: string, device: string) => ({
    entity_id: id, platform: "adjustable_bed", device_id: device, translation_key: key,
  });
  const left = "button.pair_move_left_to_match_right";
  const right = "button.pair_move_right_to_match_left";
  const hass = placed({
    entities: {
      "cover.left_back": entity("cover.left_back", "back", "left"),
      "cover.right_back": entity("cover.right_back", "back", "right"),
      "number.left_back_est": entity("number.left_back_est", "back_position_estimated", "left"),
      "number.right_back_est": entity("number.right_back_est", "back_position_estimated", "right"),
      "sensor.saved": entity("sensor.saved", "saved_positions", "pair"),
      [right]: entity(right, "move_right_to_match_left", "pair"),
      [left]: entity(left, "move_left_to_match_right", "pair"),
    },
    states: {
      "cover.left_back": { entity_id: "cover.left_back", state: "open", attributes: {} },
      "cover.right_back": { entity_id: "cover.right_back", state: "open", attributes: {} },
      "number.left_back_est": {
        entity_id: "number.left_back_est", state: "40", attributes: { estimate_state: "tracking" },
      },
      "number.right_back_est": {
        entity_id: "number.right_back_est", state: "10", attributes: { estimate_state: "tracking" },
      },
      "sensor.saved": { entity_id: "sensor.saved", state: "0", attributes: { positions: [] } },
      [left]: { entity_id: left, state: "unknown", attributes: { motors: ["back"] } },
      [right]: { entity_id: right, state: "unknown", attributes: { motors: ["back"] } },
    },
    devices: {
      pair: { id: "pair", name: "Pair" },
      left: { id: "left", name: "Left", via_device_id: "pair" },
      right: { id: "right", name: "Right", via_device_id: "pair" },
    },
    themes: {}, language: "en", locale: { language: "en" },
    formatEntityName: (state: { entity_id: string }) => state.entity_id,
    callService: async (domain: string, service: string, data: Record<string, unknown>) => {
      calls.push({ domain, service, data });
    },
  } as unknown as HomeAssistant);
  const card = new AdjustableBedCard() as unknown as {
    hass: HomeAssistant; _config: unknown; _savedEditFor?: string; _activePairedPane?: string;
    render(): TemplateResult;
  };
  card.hass = hass;
  card._config = { type: "custom:adjustable-bed-card", device_id: "pair" };
  const tile = (id: string) => templates(card.render()).find((t) => t.values.includes(id));
  const disabled = (id: string) => tile(id)?.values.find((v) => typeof v === "boolean");

  expect(disabled(left)).toBe(false);
  expect(disabled(right)).toBe(false);
  const press = tile(left)!.values[tile(left)!.strings.findIndex((s) => s.endsWith("@click="))];
  (press as () => void)();
  await Promise.resolve();
  expect(calls).toEqual([{ domain: "button", service: "press", data: { entity_id: left } }]);

  // A side's own tab never moves the other side.
  card._activePairedPane = "left";
  expect(tile(left)).toBeUndefined();
  card._activePairedPane = undefined;

  // A motor the match moves needs an estimate the card can see on both sides.
  hass.states[left].attributes.motors = ["back", "legs"];
  expect(disabled(left)).toBe(true);
  expect(disabled(right)).toBe(false);

  // Like a saved position, a match waits until both sides are tracking.
  hass.states["number.right_back_est"].attributes.estimate_state = "unknown";
  expect(disabled(right)).toBe(true);

  // Editing is about saved positions only.
  card._savedEditFor = "pair";
  expect(tile(left)).toBeUndefined();
});
