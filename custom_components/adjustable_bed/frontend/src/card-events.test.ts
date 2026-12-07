import { expect, test } from "bun:test";
import type { TemplateResult } from "lit";
import { bedEntitiesForDevice } from "./discovery";
import type { BedEntities, HomeAssistant, MemorySlot } from "./types";
import { placed } from "./test-placements";

const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
const customElements = {
  get: () => undefined,
  define: () => undefined,
  whenDefined: () => new Promise<void>(() => undefined),
};
Object.defineProperty(globalThis, "window", {
  configurable: true,
  value: { customElements },
});
const { AdjustableBedCard } = await import("./adjustable-bed-card");
if (previousWindow) {
  Object.defineProperty(globalThis, "window", previousWindow);
} else {
  Reflect.deleteProperty(globalThis, "window");
}

interface PendingTimer {
  id: number;
  delay: number;
  callback: () => void;
  cancelled: boolean;
}

class TestKeyboardEvent {
  readonly repeat = false;
  defaultPrevented = false;

  constructor(readonly key: string) {}

  preventDefault(): void {
    this.defaultPrevented = true;
  }

  stopPropagation(): void {}
}

function invoke(handler: unknown, thisArg: unknown, args: unknown[] = []): void {
  if (typeof handler !== "function") throw new Error("Expected an event handler");
  Reflect.apply(handler, thisArg, args);
}

function eventHandler(template: TemplateResult, eventName: string): unknown {
  const index = template.strings.findIndex((source) => source.includes(`@${eventName}=`));
  if (index < 0) throw new Error(`Missing @${eventName} handler`);
  return template.values[index];
}

function isTemplateResult(value: unknown): value is TemplateResult {
  return (
    typeof value === "object" &&
    value !== null &&
    "strings" in value &&
    "values" in value
  );
}

function nestedTemplateWithText(
  template: TemplateResult,
  text: string,
): TemplateResult | undefined {
  if (template.strings.some((part) => part.includes(text))) return template;
  for (const value of template.values) {
    if (isTemplateResult(value)) {
      const found = nestedTemplateWithText(value, text);
      if (found) return found;
    }
    if (Array.isArray(value)) {
      for (const item of value) {
        if (!isTemplateResult(item)) continue;
        const found = nestedTemplateWithText(item, text);
        if (found) return found;
      }
    }
  }
  return undefined;
}

function nestedTemplateMatching(
  template: TemplateResult,
  predicate: (candidate: TemplateResult) => boolean,
): TemplateResult | undefined {
  if (predicate(template)) return template;
  for (const value of template.values) {
    if (isTemplateResult(value)) {
      const found = nestedTemplateMatching(value, predicate);
      if (found) return found;
    }
    if (Array.isArray(value)) {
      for (const item of value) {
        if (!isTemplateResult(item)) continue;
        const found = nestedTemplateMatching(item, predicate);
        if (found) return found;
      }
    }
  }
  return undefined;
}

test.each([
  ["unknown", true], ["unavailable", true], ["on", true], ["off", true], ["unknown", false],
] as const)(
  "lighting with reported state %s and native fallback %s",
  (state, fallback) => {
    const calls: unknown[] = [];
    const light = "light.bed";
    const toggle = "button.bed_lights_toggle";
    const hass: HomeAssistant = placed({
      entities: {
        [light]: { entity_id: light, device_id: "bed", platform: "adjustable_bed", translation_key: "under_bed_lights" },
        [toggle]: { entity_id: toggle, device_id: "bed", platform: "adjustable_bed", translation_key: "toggle_light" },
      },
      states: {
        [light]: { entity_id: light, state, attributes: {}, last_changed: "", last_updated: "" },
        [toggle]: { entity_id: toggle, state: "unknown", attributes: { light_toggle_fallback: fallback },
          last_changed: "", last_updated: "" },
      },
      devices: { bed: { id: "bed" } },
      locale: { language: "en" },
      language: "en",
      themes: {},
      formatEntityName: (s) => s.entity_id,
      callService: async (domain, service, data) => { calls.push({ domain, service, data }); },
    });
    const card = new AdjustableBedCard();
    card.hass = hass;
    const bed = bedEntitiesForDevice(hass, "bed");
    const section = Reflect.apply(Reflect.get(AdjustableBedCard.prototype, "_lighting"), card, [bed]);
    if (!isTemplateResult(section)) throw new Error("Missing lighting section");
    const known = state === "on" || state === "off";
    expect(!!nestedTemplateWithText(section, 'role="switch"')).toBe(known);
    expect(!!nestedTemplateWithText(section, 'class="dialog-btn"')).toBe(!known && !fallback);
    const combined = Reflect.apply(Reflect.get(AdjustableBedCard.prototype, "_combinedLighting"), card, [
      bedEntitiesForDevice(hass, "parent"), [{ bed }],
    ]);
    expect(isTemplateResult(combined)).toBe(known || !fallback);
    const tile = nestedTemplateWithText(section, '<button class="tile ');
    if (!tile) throw new Error("Missing native light toggle");
    invoke(eventHandler(tile, "click"), card);
    expect(calls).toEqual([{ domain: "button", service: "press", data: { entity_id: toggle } }]);
  },
);

function memoryTile(
  bed: BedEntities,
  hass: HomeAssistant,
): { card: InstanceType<typeof AdjustableBedCard>; tile: TemplateResult } {
  const card = new AdjustableBedCard();
  card.hass = hass;
  const createSection: unknown = Reflect.get(AdjustableBedCard.prototype, "_memory");
  if (typeof createSection !== "function") throw new Error("Missing card memory section");
  const section: unknown = Reflect.apply(createSection, card, [bed]);
  if (!isTemplateResult(section)) throw new Error("Expected a rendered memory section");
  const tiles = section.values.find(Array.isArray);
  if (!Array.isArray(tiles)) throw new Error("Missing rendered memory tiles");
  const tile = tiles.find(isTemplateResult);
  if (!tile) throw new Error("Missing rendered memory tile");
  return { card, tile };
}

function fakeTimers(): {
  timers: PendingTimer[];
  restore: () => void;
} {
  const originalSetTimeout = globalThis.setTimeout;
  const originalClearTimeout = globalThis.clearTimeout;
  const timers: PendingTimer[] = [];
  let nextId = 1;
  globalThis.setTimeout = ((handler: TimerHandler, delay?: number) => {
    if (typeof handler !== "function") throw new Error("Expected a timer callback");
    const timer: PendingTimer = {
      id: nextId++,
      delay: delay ?? 0,
      callback: handler as () => void,
      cancelled: false,
    };
    timers.push(timer);
    return timer.id as ReturnType<typeof setTimeout>;
  }) as typeof setTimeout;
  globalThis.clearTimeout = ((handle: ReturnType<typeof setTimeout>) => {
    const timer = timers.find((candidate) => candidate.id === Number(handle));
    if (timer) timer.cancelled = true;
  }) as typeof clearTimeout;
  return {
    timers,
    restore: () => {
      globalThis.setTimeout = originalSetTimeout;
      globalThis.clearTimeout = originalClearTimeout;
    },
  };
}

function bedForMemory(slot: MemorySlot, stop: string): BedEntities {
  return {
    motors: [],
    firmness: [],
    presets: [],
    presetSaves: [],
    memory: [slot],
    stop,
    presence: [],
    lights: {},
    massage: { buttons: [], numbers: [] },
    audio: { buttons: [], switches: [], selects: [], numbers: [], states: [] },
    climate: { entities: [], selects: [], numbers: [] },
    utility: [],
  };
}

interface RecordedServiceCall {
  domain: string;
  service: string;
  data?: Record<string, unknown>;
}

function nativePairCardFixture(
  calls: RecordedServiceCall[],
  parentRelation: "parent_device_id" | "via_device_id" = "parent_device_id",
): {
  card: InstanceType<typeof AdjustableBedCard>;
  hass: HomeAssistant;
  leftBed: BedEntities;
  rightBed: BedEntities;
  bothBed: BedEntities;
  finishHold: () => void;
} {
  let finishHold = (): void => undefined;
  const card = new AdjustableBedCard();
  const hass: HomeAssistant = placed({
    states: {},
    entities: {},
    devices: {
      parent: { id: "parent" },
      left: { id: "left", [parentRelation]: "parent" },
      right: { id: "right", [parentRelation]: "parent" },
    },
    locale: { language: "en" },
    language: "en",
    themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
    callService: (domain, service, data) => {
      calls.push({ domain, service, data });
      if (service === "hold_control") {
        return new Promise<void>((resolve) => { finishHold = resolve; });
      }
      return Promise.resolve();
    },
  });
  card.hass = hass;

  const add = (
    entityId: string,
    deviceId: string,
    translationKey: string,
    attributes: Record<string, unknown> = {},
  ): void => {
    hass.entities[entityId] = {
      entity_id: entityId,
      device_id: deviceId,
      platform: "adjustable_bed",
      translation_key: translationKey,
    };
    hass.states[entityId] = {
      entity_id: entityId,
      state: "unknown",
      last_changed: "",
      last_updated: "",
      attributes,
    };
  };

  add("button.parent_stop_both", "parent", "stop_both");
  add("button.parent_back_up", "parent", "back_up", {
    paired_hold_motor: "back",
    paired_hold_side: "both",
    held_control: "back_up",
    hold_start_delay_ms: 100,
    hold_release_delay_ms: 100,
  });
  for (const side of ["left", "right"] as const) {
    add(`button.${side}_stop`, side, "stop", { bed_side: side });
    add(`cover.${side}_back`, side, "back", {
      bed_side: side,
      held_control_up: "back_up",
      held_stop_scope: "side",
      held_control_down: "back_down",
      hold_start_delay_ms: 100,
      hold_release_delay_ms: 100,
    });
  }

  return {
    card,
    hass,
    leftBed: bedEntitiesForDevice(hass, "left"),
    rightBed: bedEntitiesForDevice(hass, "right"),
    bothBed: bedEntitiesForDevice(hass, "parent"),
    finishHold: () => finishHold(),
  };
}

function singleAddressOctoCardFixture(calls: RecordedServiceCall[]): {
  card: InstanceType<typeof AdjustableBedCard>;
  bothBed: BedEntities;
  leftBed: BedEntities;
  rightBed: BedEntities;
  finishHold: () => void;
} {
  let finishHold = (): void => undefined;
  const card = new AdjustableBedCard();
  const hass: HomeAssistant = placed({
    states: {},
    entities: {},
    devices: { bed: { id: "bed" } },
    locale: { language: "en" },
    language: "en",
    themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
    callService: (domain, service, data) => {
      calls.push({ domain, service, data });
      if (service === "hold_control") {
        return new Promise<void>((resolve) => { finishHold = resolve; });
      }
      return Promise.resolve();
    },
  });
  card.hass = hass;
  const add = (
    entityId: string,
    translationKey: string,
    side: "left" | "right" | "both",
    attributes: Record<string, unknown> = {},
  ): void => {
    hass.entities[entityId] = {
      entity_id: entityId,
      device_id: "bed",
      platform: "adjustable_bed",
      translation_key: translationKey,
    };
    hass.states[entityId] = {
      entity_id: entityId,
      state: "unknown",
      last_changed: "",
      last_updated: "",
      attributes: { bed_side: side, ...attributes },
    };
  };

  add("button.both_stop", "stop_both", "both");
  add("button.back_up_both", "back_up", "both", {
    held_control: "back_up",
    hold_start_delay_ms: 100,
    hold_release_delay_ms: 100,
  });
  add("button.left_stop", "stop", "left");
  add("button.right_stop", "stop", "right");

  return {
    card,
    bothBed: bedEntitiesForDevice(hass, "bed", "both"),
    leftBed: bedEntitiesForDevice(hass, "bed", "left"),
    rightBed: bedEntitiesForDevice(hass, "bed", "right"),
    finishHold: () => finishHold(),
  };
}

for (const scenario of [
  { key: "Enter", release: "keyup", stop: "button.left_stop" },
  { key: "Enter", release: "blur", stop: "button.right_stop" },
  { key: " ", release: "keyup", stop: "button.left_stop" },
  { key: " ", release: "blur", stop: "button.right_stop" },
] as const) {
  test(`memory tile ${JSON.stringify(scenario.key)} ${scenario.release} stops its paired side`, async () => {
    const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
    Object.defineProperty(globalThis, "KeyboardEvent", {
      configurable: true,
      value: TestKeyboardEvent,
    });
    const scheduled = fakeTimers();
    const calls: Array<{ domain: string; service: string; data?: Record<string, unknown> }> = [];
    const slot: MemorySlot = {
      slot: 1,
      goto: "button.preset_memory_1",
      save: "button.program_memory_1",
    };
    const hass: HomeAssistant = placed({
      states: {
        [slot.goto]: {
          entity_id: slot.goto,
          state: "unknown",
          last_changed: "",
          last_updated: "",
          // OCTO memory recall is held for as long as the user holds the tile.
          attributes: {
            held_control: "memory_1",
            hold_start_delay_ms: 100,
            hold_release_delay_ms: 200,
          },
        },
      },
      entities: {
        [slot.goto]: {
          entity_id: slot.goto,
          device_id: "right-bed",
          translation_key: "preset_memory_1",
          platform: "adjustable_bed",
        },
      },
      devices: {},
      locale: { language: "en" },
      language: "en",
      themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
      callService: (domain, service, data) => {
        calls.push({ domain, service, data });
        // The bounded hold service stays in flight while the tile is held.
        return service === "hold_control" ? new Promise<void>(() => undefined) : Promise.resolve();
      },
    });
    const { card, tile } = memoryTile(bedForMemory(slot, scenario.stop), hass);

    try {
      const keydown = new TestKeyboardEvent(scenario.key);
      invoke(eventHandler(tile, "keydown"), card, [keydown]);
      expect(keydown.defaultPrevented).toBe(true);
      expect(scheduled.timers.map((timer) => timer.delay)).toEqual([100]);
      scheduled.timers[0].callback();
      await Promise.resolve();

      if (scenario.release === "keyup") {
        invoke(eventHandler(tile, "keyup"), card, [keydown]);
      } else {
        invoke(eventHandler(tile, "blur"), card);
      }

      const release = scheduled.timers.filter((timer) => !timer.cancelled && timer.delay === 200);
      expect(release).toHaveLength(1);
      expect(calls).toHaveLength(1);
      release[0].callback();

      expect(calls).toEqual([
        {
          domain: "adjustable_bed",
          service: "hold_control",
          data: { device_id: ["right-bed"], control: "memory_1", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number) },
        },
        { domain: "button", service: "press", data: { entity_id: scenario.stop } },
      ]);
    } finally {
      scheduled.restore();
      if (previousKeyboardEvent) {
        Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
      } else {
        Reflect.deleteProperty(globalThis, "KeyboardEvent");
      }
    }
  });
}

for (const shape of ["native", "single-address", "legacy-via-device"] as const) {
  test(`the rendered left Stop preserves the right release target for ${shape} discovery`, async () => {
    const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
    Object.defineProperty(globalThis, "KeyboardEvent", {
      configurable: true,
      value: TestKeyboardEvent,
    });
    const scheduled = fakeTimers();
    const calls: Array<{ domain: string; service: string; data?: Record<string, unknown> }> = [];
    let finishHold!: () => void;
    const card = new AdjustableBedCard();
    const hass: HomeAssistant = placed({
      states: {},
      entities: {},
      devices: {},
      locale: { language: "en" },
      language: "en",
      themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
      callService: (domain, service, data) => {
        calls.push({ domain, service, data });
        if (service === "hold_control") {
          return new Promise<void>((resolve) => { finishHold = resolve; });
        }
        return Promise.resolve();
      },
    });
    card.hass = hass;

    const parentId = "paired-bed";
    const leftDevice = shape === "single-address" ? parentId : "left-device";
    const rightDevice = shape === "single-address" ? parentId : "right-device";
    if (shape === "single-address") {
      hass.devices[parentId] = { id: parentId };
    } else if (shape === "legacy-via-device") {
      hass.devices[parentId] = { id: parentId };
      hass.devices[leftDevice] = { id: leftDevice, via_device_id: parentId };
      hass.devices[rightDevice] = { id: rightDevice, via_device_id: parentId };
    } else {
      hass.devices[parentId] = { id: parentId };
      hass.devices[leftDevice] = { id: leftDevice, parent_device_id: parentId };
      hass.devices[rightDevice] = { id: rightDevice, parent_device_id: parentId };
    }

    for (const [side, deviceId] of [["left", leftDevice], ["right", rightDevice]] as const) {
      const entries = [
        [`button.${side}_stop`, "stop", { bed_side: side }],
        [
          `cover.${side}_back`,
          "back",
          {
            bed_side: side,
            held_control_up: "back_up",
            held_stop_scope: "side",
            held_control_down: "back_down",
            hold_start_delay_ms: 100,
            hold_release_delay_ms: 100,
          },
        ],
      ] as const;
      for (const [id, baseKey, attributes] of entries) {
        hass.entities[id] = {
          entity_id: id,
          device_id: deviceId,
          platform: "adjustable_bed",
          translation_key: baseKey,
        };
        hass.states[id] = {
          entity_id: id,
          state: "unknown",
          last_changed: "",
          last_updated: "",
          attributes,
        };
      }
    }

    try {
      const leftBed = bedEntitiesForDevice(
        hass,
        leftDevice,
        shape === "single-address" ? "left" : undefined,
      );
      const rightBed = bedEntitiesForDevice(
        hass,
        rightDevice,
        shape === "single-address" ? "right" : undefined,
      );
      const motor = rightBed.motors.find((candidate) => candidate.cover === "cover.right_back");
      if (!motor) throw new Error("Missing discovered right motor");
      expect(motor?.heldControls?.up).toEqual({
        control: "back_up",
        startDelayMs: 100,
        releaseDelayMs: 100,
      });
      expect(leftBed.stop).toBe("button.left_stop");
      expect(rightBed.stop).toBe("button.right_stop");

      const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
      if (typeof createDirection !== "function") throw new Error("Missing motor direction renderer");
      const rightUp = Reflect.apply(createDirection, card, [motor, "up", rightBed.stop]);
      const keydown = new TestKeyboardEvent("Enter");
      invoke(eventHandler(rightUp, "keydown"), card, [keydown]);
      expect(keydown.defaultPrevented).toBe(true);
      scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
      await Promise.resolve();

      const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
      if (typeof createMotors !== "function") throw new Error("Missing motor section renderer");
      const leftSection = Reflect.apply(createMotors, card, [leftBed]);
      if (!isTemplateResult(leftSection)) throw new Error("Expected the left motor section");
      const leftStop = nestedTemplateWithText(leftSection, 'class="stop-all"');
      if (!leftStop) throw new Error("Missing the rendered side Stop button");
      invoke(eventHandler(leftStop, "click"), card);
      expect(calls).toEqual([
        {
          domain: "adjustable_bed",
          service: "hold_control",
          data: {
            device_id: [rightDevice],
            control: "back_up",
            duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number),
            side: "right",
          },
        },
        { domain: "button", service: "press", data: { entity_id: leftBed.stop } },
      ]);

      invoke(eventHandler(rightUp, "keyup"), card, [new TestKeyboardEvent("Enter")]);
      [...scheduled.timers]
        .reverse()
        .find((timer) => timer.delay === 100 && !timer.cancelled)
        ?.callback();
      expect(calls.at(-1)).toEqual({
        // A held cover releases through its own side-wide cover stop.
        domain: "cover", service: "stop_cover", data: { entity_id: "cover.right_back" },
      });
      finishHold();
      await Promise.resolve();

      calls.length = 0;
      const nextKeydown = new TestKeyboardEvent("Enter");
      invoke(eventHandler(rightUp, "keydown"), card, [nextKeydown]);
      scheduled.timers
        .filter((timer) => timer.delay === 100 && !timer.cancelled)
        .at(-1)
        ?.callback();
      await Promise.resolve();

      const leftMotor = leftBed.motors.find(
        (candidate) => candidate.cover === "cover.left_back",
      );
      if (!leftMotor) throw new Error("Missing discovered left motor");
      const createRow: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorRow");
      if (typeof createRow !== "function") throw new Error("Missing motor row renderer");
      const leftRow = Reflect.apply(createRow, card, [leftMotor, leftBed.stop]);
      if (!isTemplateResult(leftRow)) throw new Error("Expected a rendered left motor row");
      const leftMotorStop = nestedTemplateMatching(
        leftRow,
        (candidate) =>
          candidate.strings.some((part) => part.includes("@click=")) &&
          !candidate.strings.some((part) => part.includes("@pointerdown=")),
      );
      if (!leftMotorStop) throw new Error("Missing the rendered motor-specific Stop button");
      invoke(eventHandler(leftMotorStop, "click"), card);
      expect(calls.slice(-2)).toEqual([
        {
          domain: "adjustable_bed",
          service: "hold_control",
          data: {
            device_id: [rightDevice],
            control: "back_up",
            duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number),
            side: "right",
          },
        },
        { domain: "cover", service: "stop_cover", data: { entity_id: "cover.left_back" } },
      ]);

      invoke(eventHandler(rightUp, "keyup"), card, [new TestKeyboardEvent("Enter")]);
      [...scheduled.timers]
        .reverse()
        .find((timer) => timer.delay === 100 && !timer.cancelled)
        ?.callback();
      expect(calls.at(-1)).toEqual({
        // A held cover releases through its own side-wide cover stop.
        domain: "cover", service: "stop_cover", data: { entity_id: "cover.right_back" },
      });
      finishHold();
    } finally {
      scheduled.restore();
      if (previousKeyboardEvent) {
        Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
      } else {
        Reflect.deleteProperty(globalThis, "KeyboardEvent");
      }
    }
  });
}

for (const stopSide of ["left", "right"] as const) {
  const activeSide = stopSide === "left" ? "right" : "left";
  for (const phase of ["active", "pending-release"] as const) {
    test(`a state-less native ${stopSide} Stop preserves the ${activeSide} ${phase}`, async () => {
      const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
      Object.defineProperty(globalThis, "KeyboardEvent", {
        configurable: true,
        value: TestKeyboardEvent,
      });
      const scheduled = fakeTimers();
      const calls: RecordedServiceCall[] = [];
      const fixture = nativePairCardFixture(calls);
      const clickedStop = `button.${stopSide}_stop`;
      const activeBed = activeSide === "left" ? fixture.leftBed : fixture.rightBed;
      const activeMotor = activeBed.motors.find(
        (candidate) => candidate.cover === `cover.${activeSide}_back`,
      );
      if (!activeMotor || !activeBed.stop) throw new Error("Missing discovered side motor/Stop");
      const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
      if (typeof createDirection !== "function") throw new Error("Missing motor direction renderer");
      const activeUp = Reflect.apply(createDirection, fixture.card, [
        activeMotor,
        "up",
        activeBed.stop,
      ]);

      try {
        // The state can be absent while HA keeps the registered Stop entity and
        // its native child device link.
        delete fixture.hass.states[clickedStop];
        const keydown = new TestKeyboardEvent("Enter");
        invoke(eventHandler(activeUp, "keydown"), fixture.card, [keydown]);
        scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
        await Promise.resolve();
        await Promise.resolve();
        expect(calls[0]).toEqual({
          domain: "adjustable_bed",
          service: "hold_control",
          data: {
            device_id: [`${activeSide}`],
            control: "back_up",
            duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number),
            side: activeSide,
          },
        });

        if (phase === "pending-release") {
          invoke(eventHandler(activeUp, "keyup"), fixture.card, [keydown]);
        }

        const clickedBed = stopSide === "left" ? fixture.leftBed : fixture.rightBed;
        expect(clickedBed.stop).toBe(clickedStop);
        const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
        if (typeof createMotors !== "function") throw new Error("Missing motor section renderer");
        const section = Reflect.apply(createMotors, fixture.card, [clickedBed]);
        if (!isTemplateResult(section)) throw new Error("Expected the clicked side motor section");
        const stopButton = nestedTemplateWithText(section, 'class="stop-all"');
        if (!stopButton) throw new Error("Missing the registry-backed side Stop button");
        invoke(eventHandler(stopButton, "click"), fixture.card);

        if (phase === "active") {
          invoke(eventHandler(activeUp, "keyup"), fixture.card, [keydown]);
        }
        [...scheduled.timers]
          .reverse()
          .find((timer) => timer.delay === 100 && !timer.cancelled)
          ?.callback();
        // The active side's held cover still releases through its own cover stop.
        expect(calls.filter((call) => call.domain !== "adjustable_bed")).toEqual([
          { domain: "button", service: "press", data: { entity_id: clickedStop } },
          {
            domain: "cover",
            service: "stop_cover",
            data: { entity_id: `cover.${activeSide}_back` },
          },
        ]);
        fixture.finishHold();
      } finally {
        scheduled.restore();
        if (previousKeyboardEvent) {
          Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
        } else {
          Reflect.deleteProperty(globalThis, "KeyboardEvent");
        }
      }
    });
  }
}

for (const parentRelation of ["parent_device_id", "via_device_id"] as const) {
  for (const phase of ["active", "pending-release", "before-start"] as const) {
    for (const stopSide of ["left", "right"] as const) {
      test(`a child ${stopSide} Stop settles the discovered OCTO Both hold during ${phase} (${parentRelation})`, async () => {
      const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
      Object.defineProperty(globalThis, "KeyboardEvent", {
        configurable: true,
        value: TestKeyboardEvent,
      });
      const scheduled = fakeTimers();
      const calls: RecordedServiceCall[] = [];
      const fixture = nativePairCardFixture(calls, parentRelation);
      const activeMotor = fixture.bothBed.motors.find(
        (candidate) => candidate.up === "button.parent_back_up",
      );
      if (!activeMotor || !fixture.bothBed.stop)
        throw new Error("Missing discovered paired OCTO Both action/Stop");
      expect(activeMotor.timedMove).toEqual({ deviceId: "parent", motor: "back", side: "both" });
      expect(activeMotor.heldControls?.up).toEqual({
        control: "back_up",
        startDelayMs: 100,
        releaseDelayMs: 100,
      });

      const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
      if (typeof createDirection !== "function") throw new Error("Missing motor direction renderer");
      const bothUp = Reflect.apply(createDirection, fixture.card, [
        activeMotor,
        "up",
        fixture.bothBed.stop,
      ]);

      try {
        const keydown = new TestKeyboardEvent("Enter");
        invoke(eventHandler(bothUp, "keydown"), fixture.card, [keydown]);
        if (phase !== "before-start") {
          scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
          await Promise.resolve();
          await Promise.resolve();
          expect(calls[0]).toEqual({
            domain: "adjustable_bed",
            service: "hold_control",
            data: { device_id: ["parent"], control: "back_up", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number) },
          });
          if (phase === "pending-release") {
            invoke(eventHandler(bothUp, "keyup"), fixture.card, [keydown]);
          }
        }
        const pendingRelease = phase === "pending-release"
          ? [...scheduled.timers].reverse().find((timer) => timer.delay === 100)?.callback
          : undefined;

        const clickedBed = stopSide === "left" ? fixture.leftBed : fixture.rightBed;
        const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
        if (typeof createMotors !== "function") throw new Error("Missing motor section renderer");
        const section = Reflect.apply(createMotors, fixture.card, [clickedBed]);
        if (!isTemplateResult(section)) throw new Error("Expected the clicked side motor section");
        const stopButton = nestedTemplateWithText(section, 'class="stop-all"');
        if (!stopButton) throw new Error("Missing the side Stop button");
        invoke(eventHandler(stopButton, "click"), fixture.card);

        if (phase !== "pending-release") invoke(eventHandler(bothUp, "keyup"), fixture.card, [keydown]);
        pendingRelease?.();
        const expectedStops = phase === "before-start"
          ? [`button.${stopSide}_stop`]
          : [`button.${stopSide}_stop`, `button.${stopSide === "left" ? "right" : "left"}_stop`];
        expect(calls.filter((call) => call.domain === "button")).toEqual(
          expectedStops.map((entity_id) => ({
            domain: "button",
            service: "press",
            data: { entity_id },
          })),
        );
        expect(calls.some((call) => call.data?.entity_id === fixture.bothBed.stop)).toBe(false);
        if (phase === "before-start") {
          expect(calls.some((call) => call.service === "hold_control")).toBe(false);
        }
        fixture.finishHold();
      } finally {
        scheduled.restore();
        if (previousKeyboardEvent) {
          Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
        } else {
          Reflect.deleteProperty(globalThis, "KeyboardEvent");
        }
      }
      });
    }
  }
}

for (const parentRelation of ["parent_device_id", "via_device_id"] as const) {
  for (const phase of ["active", "pending-release"] as const) {
    for (const stopSide of ["left", "right"] as const) {
      test(`a state-less child ${stopSide} Stop settles a started OCTO Both hold during ${phase} (${parentRelation})`, async () => {
        const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
        Object.defineProperty(globalThis, "KeyboardEvent", {
          configurable: true,
          value: TestKeyboardEvent,
        });
        const scheduled = fakeTimers();
        const calls: RecordedServiceCall[] = [];
        const fixture = nativePairCardFixture(calls, parentRelation);
        const clickedStop = `button.${stopSide}_stop`;
        delete fixture.hass.states[clickedStop];
        const activeMotor = fixture.bothBed.motors.find(
          (candidate) => candidate.up === "button.parent_back_up",
        );
        if (!activeMotor || !fixture.bothBed.stop) {
          throw new Error("Missing discovered OCTO Both action/Stop");
        }
        const createDirection: unknown = Reflect.get(
          AdjustableBedCard.prototype,
          "_motorDirection",
        );
        if (typeof createDirection !== "function") {
          throw new Error("Missing motor direction renderer");
        }
        const bothUp = Reflect.apply(createDirection, fixture.card, [
          activeMotor,
          "up",
          fixture.bothBed.stop,
        ]);

        try {
          const keydown = new TestKeyboardEvent("Enter");
          invoke(eventHandler(bothUp, "keydown"), fixture.card, [keydown]);
          scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
          await Promise.resolve();
          await Promise.resolve();
          expect(calls[0]).toEqual({
            domain: "adjustable_bed",
            service: "hold_control",
            data: { device_id: ["parent"], control: "back_up", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number) },
          });

          if (phase === "pending-release") {
            invoke(eventHandler(bothUp, "keyup"), fixture.card, [keydown]);
          }
          const pendingRelease = phase === "pending-release"
            ? [...scheduled.timers].reverse().find((timer) => timer.delay === 100)?.callback
            : undefined;
          const clickedBed = stopSide === "left" ? fixture.leftBed : fixture.rightBed;
          expect(clickedBed.stop).toBe(clickedStop);
          const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
          if (typeof createMotors !== "function") throw new Error("Missing motor section renderer");
          const section = Reflect.apply(createMotors, fixture.card, [clickedBed]);
          if (!isTemplateResult(section)) throw new Error("Expected the clicked side motor section");
          const stopButton = nestedTemplateWithText(section, 'class="stop-all"');
          if (!stopButton) throw new Error("Missing registry-backed child Stop button");
          invoke(eventHandler(stopButton, "click"), fixture.card);

          if (phase === "active") invoke(eventHandler(bothUp, "keyup"), fixture.card, [keydown]);
          pendingRelease?.();
          const otherSide = stopSide === "left" ? "right" : "left";
          expect(calls.filter((call) => call.domain === "button")).toEqual([
            { domain: "button", service: "press", data: { entity_id: clickedStop } },
            {
              domain: "button",
              service: "press",
              data: { entity_id: `button.${otherSide}_stop` },
            },
          ]);
          expect(calls.some((call) => call.data?.entity_id === fixture.bothBed.stop)).toBe(false);
          fixture.finishHold();
        } finally {
          scheduled.restore();
          if (previousKeyboardEvent) {
            Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
          } else {
            Reflect.deleteProperty(globalThis, "KeyboardEvent");
          }
        }
      });
    }
  }
}

for (const phase of ["active", "pending-release"] as const) {
  for (const stopSide of ["left", "right"] as const) {
    test(`a single-address ${stopSide} Stop settles the discovered OCTO Both hold during ${phase}`, async () => {
      const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
      Object.defineProperty(globalThis, "KeyboardEvent", {
        configurable: true,
        value: TestKeyboardEvent,
      });
      const scheduled = fakeTimers();
      const calls: RecordedServiceCall[] = [];
      const fixture = singleAddressOctoCardFixture(calls);
      const activeMotor = fixture.bothBed.motors.find(
        (candidate) => candidate.up === "button.back_up_both",
      );
      if (!activeMotor || !fixture.bothBed.stop)
        throw new Error("Missing discovered single-address OCTO Both action/Stop");
      expect(activeMotor.timedMove).toEqual({ deviceId: "bed", motor: "back", side: "both" });
      expect(activeMotor.heldControls?.up).toEqual({
        control: "back_up",
        startDelayMs: 100,
        releaseDelayMs: 100,
      });
      const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
      if (typeof createDirection !== "function") throw new Error("Missing motor direction renderer");
      const bothUp = Reflect.apply(createDirection, fixture.card, [
        activeMotor,
        "up",
        fixture.bothBed.stop,
      ]);

      try {
        const keydown = new TestKeyboardEvent("Enter");
        invoke(eventHandler(bothUp, "keydown"), fixture.card, [keydown]);
        scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
        await Promise.resolve();
        await Promise.resolve();
        expect(calls[0]).toEqual({
          domain: "adjustable_bed",
          service: "hold_control",
          data: { device_id: ["bed"], control: "back_up", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number), side: "both" },
        });
        if (phase === "pending-release") {
          invoke(eventHandler(bothUp, "keyup"), fixture.card, [keydown]);
        }
        const pendingRelease = phase === "pending-release"
          ? [...scheduled.timers].reverse().find((timer) => timer.delay === 100)?.callback
          : undefined;

        const clickedBed = stopSide === "left" ? fixture.leftBed : fixture.rightBed;
        const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
        if (typeof createMotors !== "function") throw new Error("Missing motor section renderer");
        const section = Reflect.apply(createMotors, fixture.card, [clickedBed]);
        if (!isTemplateResult(section)) throw new Error("Expected the selected side motor section");
        const stopButton = nestedTemplateWithText(section, 'class="stop-all"');
        if (!stopButton) throw new Error("Missing the selected side Stop button");
        invoke(eventHandler(stopButton, "click"), fixture.card);
        if (phase === "active") invoke(eventHandler(bothUp, "keyup"), fixture.card, [keydown]);
        pendingRelease?.();

        expect(calls.filter((call) => call.domain === "button")).toEqual([
          { domain: "button", service: "press", data: { entity_id: `button.${stopSide}_stop` } },
          {
            domain: "button",
            service: "press",
            data: { entity_id: `button.${stopSide === "left" ? "right" : "left"}_stop` },
          },
        ]);
        expect(calls.some((call) => call.data?.entity_id === fixture.bothBed.stop)).toBe(false);
        fixture.finishHold();
      } finally {
        scheduled.restore();
        if (previousKeyboardEvent) {
          Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
        } else {
          Reflect.deleteProperty(globalThis, "KeyboardEvent");
        }
      }
    });
  }
}

test("a side STOP prevents the registered finite Both action from repeating", async () => {
  const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
  Object.defineProperty(globalThis, "KeyboardEvent", {
    configurable: true,
    value: TestKeyboardEvent,
  });
  const scheduled = fakeTimers();
  const calls: Array<{ domain: string; service: string; data?: Record<string, unknown> }> = [];
  let finishMove!: () => void;
  const card = new AdjustableBedCard();
  const hass: HomeAssistant = placed({
    states: {},
    entities: {},
    devices: {
      parent: { id: "parent" },
      left: { id: "left", parent_device_id: "parent" },
      right: { id: "right", parent_device_id: "parent" },
    },
    locale: { language: "en" },
    language: "en",
    themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
    callService: (domain, service, data) => {
      calls.push({ domain, service, data });
      if (service === "timed_move") {
        return new Promise<void>((resolve) => { finishMove = resolve; });
      }
      return Promise.resolve();
    },
  });
  card.hass = hass;

  const add = (
    entityId: string,
    deviceId: string,
    translationKey: string,
    attributes: Record<string, unknown> = {},
  ): void => {
    hass.entities[entityId] = {
      entity_id: entityId,
      device_id: deviceId,
      platform: "adjustable_bed",
      translation_key: translationKey,
    };
    hass.states[entityId] = {
      entity_id: entityId,
      state: "unknown",
      last_changed: "",
      last_updated: "",
      attributes,
    };
  };
  add("button.parent_stop", "parent", "stop_both");
  add("button.left_stop", "left", "stop", { bed_side: "left" });
  add("button.right_stop", "right", "stop", { bed_side: "right" });
  add("button.parent_back_up", "parent", "back_up", { paired_hold_motor: "back", paired_hold_side: "both" });

  try {
    const bothBed = bedEntitiesForDevice(hass, "parent");
    const leftBed = bedEntitiesForDevice(hass, "left");
    const motor = bothBed.motors.find((candidate) => candidate.up === "button.parent_back_up");
    if (!motor) throw new Error("Missing discovered paired Both motor");
    expect(motor.timedMove).toEqual({ deviceId: "parent", motor: "back", side: "both" });

    const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
    if (typeof createDirection !== "function") throw new Error("Missing motor direction renderer");
    const bothUp = Reflect.apply(createDirection, card, [motor, "up", bothBed.stop]);
    invoke(eventHandler(bothUp, "keydown"), card, [new TestKeyboardEvent("Enter")]);
    expect(calls).toEqual([
      {
        domain: "adjustable_bed",
        service: "timed_move",
        data: {
          device_id: "parent",
          side: "both",
          motor: "back",
          direction: "up",
          duration_ms: 1000,
        },
      },
    ]);

    const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
    if (typeof createMotors !== "function") throw new Error("Missing motor section renderer");
    const leftSection = Reflect.apply(createMotors, card, [leftBed]);
    if (!isTemplateResult(leftSection)) throw new Error("Expected the left motor section");
    const leftStop = nestedTemplateWithText(leftSection, 'class="stop-all"');
    if (!leftStop) throw new Error("Missing the rendered side Stop button");
    invoke(eventHandler(leftStop, "click"), card);
    invoke(eventHandler(bothUp, "keyup"), card, [new TestKeyboardEvent("Enter")]);
    expect(calls.at(-1)).toEqual({
      domain: "button",
      service: "press",
      data: { entity_id: leftBed.stop },
    });

    finishMove();
    await Promise.resolve();
    expect(calls.filter((call) => call.service === "timed_move")).toHaveLength(1);
  } finally {
    scheduled.restore();
    if (previousKeyboardEvent) {
      Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
    } else {
      Reflect.deleteProperty(globalThis, "KeyboardEvent");
    }
  }
});

for (const relation of ["parent_device_id", "via_device_id"] as const) {
  for (const side of ["left", "right"] as const) {
    for (const drift of ["none", "missing-parent", "missing-graph"] as const) {
      for (const phase of ["active", "pending-release"] as const) {
        test(`retained ${side} STOP after ${drift} settles ${phase} work (${relation})`, async () => {
          const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
          Object.defineProperty(globalThis, "KeyboardEvent", {
            configurable: true,
            value: TestKeyboardEvent,
          });
          const scheduled = fakeTimers();
          const calls: RecordedServiceCall[] = [];
          const fixture = nativePairCardFixture(calls, relation);
          const bed = side === "left" ? fixture.leftBed : fixture.rightBed;
          const motor = bed.motors.find((candidate) => candidate.cover === `cover.${side}_back`);
          if (!motor || !bed.stop) throw new Error(`Missing discovered ${side} motor or Stop`);
          const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
          const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
          if (typeof createDirection !== "function" || typeof createMotors !== "function") {
            throw new Error("Missing production card motor handlers");
          }
          const up = Reflect.apply(createDirection, fixture.card, [motor, "up", bed.stop]);
          const section: unknown = Reflect.apply(createMotors, fixture.card, [bed]);
          if (!isTemplateResult(section)) throw new Error(`Missing ${side} motor section`);
          const stopButton = nestedTemplateWithText(section, 'class="stop-all"');
          if (!stopButton) throw new Error(`Missing rendered ${side} Stop`);

          try {
            const keydown = new TestKeyboardEvent("Enter");
            invoke(eventHandler(up, "keydown"), fixture.card, [keydown]);
            const firstStart = [...scheduled.timers].reverse().find(
              (timer) => timer.delay === 100 && !timer.cancelled,
            );
            if (!firstStart) throw new Error("Missing first held-operation start guard");
            firstStart.callback();
            await Promise.resolve();
            await Promise.resolve();
            expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(1);

            let oldRelease: PendingTimer | undefined;
            if (phase === "pending-release") {
              invoke(eventHandler(up, "keyup"), fixture.card, [keydown]);
              oldRelease = [...scheduled.timers].reverse().find(
                (timer) => timer.delay === 100 && !timer.cancelled,
              );
              if (!oldRelease) throw new Error("Missing delayed release timer");
            }

            if (drift === "missing-parent") delete fixture.hass.devices.parent;
            if (drift === "missing-graph") fixture.hass.devices = {};
            invoke(eventHandler(stopButton, "click"), fixture.card);
            expect(calls.some(
              (call) => call.domain === "button" && call.data?.entity_id === bed.stop,
            )).toBe(true);

            if (phase === "active") {
              fixture.finishHold();
              await Promise.resolve();
              await Promise.resolve();
              expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(1);
            } else {
              fixture.finishHold();
              await Promise.resolve();
              await Promise.resolve();

              const nextKeydown = new TestKeyboardEvent("Enter");
              invoke(eventHandler(up, "keydown"), fixture.card, [nextKeydown]);
              const nextStart = [...scheduled.timers].reverse().find(
                (timer) => timer.delay === 100 && !timer.cancelled,
              );
              if (!nextStart) throw new Error("Missing newer held-operation start guard");
              nextStart.callback();
              await Promise.resolve();
              await Promise.resolve();
              expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(2);

              const stopsBeforeStaleCallback = calls.filter((call) => call.domain === "button").length;
              oldRelease.callback();
              expect(calls.filter((call) => call.domain === "button")).toHaveLength(
                stopsBeforeStaleCallback,
              );

              invoke(eventHandler(up, "keyup"), fixture.card, [nextKeydown]);
              const newRelease = [...scheduled.timers].reverse().find(
                (timer) => timer.delay === 100 && !timer.cancelled,
              );
              if (!newRelease) throw new Error("Missing newer release timer");
              newRelease.callback();
              fixture.finishHold();
              await Promise.resolve();
              await Promise.resolve();
            }
          } finally {
            scheduled.restore();
            if (previousKeyboardEvent) {
              Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
            } else {
              Reflect.deleteProperty(globalThis, "KeyboardEvent");
            }
          }
        });
      }
    }
  }
}

for (const relation of ["parent_device_id", "via_device_id"] as const) {
  for (const side of ["left", "right"] as const) {
    test(`same-side ${side} re-entry flushes its retained release after graph loss (${relation})`, async () => {
      const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
      Object.defineProperty(globalThis, "KeyboardEvent", {
        configurable: true,
        value: TestKeyboardEvent,
      });
      const scheduled = fakeTimers();
      const calls: RecordedServiceCall[] = [];
      const fixture = nativePairCardFixture(calls, relation);
      const bed = side === "left" ? fixture.leftBed : fixture.rightBed;
      const motor = bed.motors.find((candidate) => candidate.cover === `cover.${side}_back`);
      if (!motor || !bed.stop) throw new Error(`Missing discovered ${side} motor or Stop`);
      const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
      if (typeof createDirection !== "function") throw new Error("Missing motor direction renderer");
      const up = Reflect.apply(createDirection, fixture.card, [motor, "up", bed.stop]);

      try {
        const firstKeydown = new TestKeyboardEvent("Enter");
        invoke(eventHandler(up, "keydown"), fixture.card, [firstKeydown]);
        const firstStart = scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled);
        if (!firstStart) throw new Error("Missing first held-operation start guard");
        firstStart.callback();
        await Promise.resolve();
        await Promise.resolve();
        expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(1);

        invoke(eventHandler(up, "keyup"), fixture.card, [firstKeydown]);
        const oldRelease = [...scheduled.timers].reverse().find(
          (timer) => timer.delay === 100 && !timer.cancelled,
        );
        if (!oldRelease) throw new Error("Missing original release timer");
        fixture.finishHold();
        await Promise.resolve();
        await Promise.resolve();
        fixture.hass.devices = {};

        const nextKeydown = new TestKeyboardEvent("Enter");
        invoke(eventHandler(up, "keydown"), fixture.card, [nextKeydown]);
        const releases = (): RecordedServiceCall[] =>
          calls.filter((call) => call.domain !== "adjustable_bed");
        expect(releases()).toEqual([
          { domain: "cover", service: "stop_cover", data: { entity_id: `cover.${side}_back` } },
        ]);
        const nextStart = [...scheduled.timers].reverse().find(
          (timer) => timer.delay === 100 && !timer.cancelled,
        );
        if (!nextStart) throw new Error("Missing newer held-operation start guard");
        nextStart.callback();
        await Promise.resolve();
        await Promise.resolve();
        expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(2);

        oldRelease.callback();
        expect(releases()).toHaveLength(1);
        invoke(eventHandler(up, "keyup"), fixture.card, [nextKeydown]);
        const nextRelease = [...scheduled.timers].reverse().find(
          (timer) => timer.delay === 100 && !timer.cancelled,
        );
        if (!nextRelease) throw new Error("Missing newer release timer");
        nextRelease.callback();
        fixture.finishHold();
        await Promise.resolve();
        await Promise.resolve();
      } finally {
        scheduled.restore();
        if (previousKeyboardEvent) {
          Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
        } else {
          Reflect.deleteProperty(globalThis, "KeyboardEvent");
        }
      }
    });
  }
}

test("metadata loss does not let a different side Stop cancel the retained hold", async () => {
  const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
  Object.defineProperty(globalThis, "KeyboardEvent", {
    configurable: true,
    value: TestKeyboardEvent,
  });
  const scheduled = fakeTimers();
  const calls: RecordedServiceCall[] = [];
  const fixture = nativePairCardFixture(calls);
  const rightBed = fixture.rightBed;
  const rightMotor = rightBed.motors.find((candidate) => candidate.cover === "cover.right_back");
  if (!rightMotor || !rightBed.stop) throw new Error("Missing discovered right motor or Stop");
  const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
  const createMotors: unknown = Reflect.get(AdjustableBedCard.prototype, "_motors");
  if (typeof createDirection !== "function" || typeof createMotors !== "function") {
    throw new Error("Missing production card motor handlers");
  }
  const rightUp = Reflect.apply(createDirection, fixture.card, [rightMotor, "up", rightBed.stop]);
  const leftSection: unknown = Reflect.apply(createMotors, fixture.card, [fixture.leftBed]);
  if (!isTemplateResult(leftSection)) throw new Error("Missing left motor section");
  const leftStop = nestedTemplateWithText(leftSection, 'class="stop-all"');
  const rightSection: unknown = Reflect.apply(createMotors, fixture.card, [rightBed]);
  if (!isTemplateResult(rightSection)) throw new Error("Missing right motor section");
  const rightStop = nestedTemplateWithText(rightSection, 'class="stop-all"');
  if (!leftStop || !rightStop) throw new Error("Missing rendered side Stop");

  try {
    const keydown = new TestKeyboardEvent("Enter");
    invoke(eventHandler(rightUp, "keydown"), fixture.card, [keydown]);
    const start = scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled);
    if (!start) throw new Error("Missing held-operation start guard");
    start.callback();
    await Promise.resolve();
    await Promise.resolve();
    expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(1);

    const heldKey = (): unknown => Reflect.get(Reflect.get(fixture.card, "_hold"), "heldKey");
    fixture.hass.devices = {};
    invoke(eventHandler(leftStop, "click"), fixture.card);
    expect(heldKey()).toBe(rightMotor.key);

    invoke(eventHandler(rightStop, "click"), fixture.card);
    expect(heldKey()).toBeNull();
    expect(calls.filter((call) => call.domain === "button")).toEqual([
      { domain: "button", service: "press", data: { entity_id: "button.left_stop" } },
      { domain: "button", service: "press", data: { entity_id: "button.right_stop" } },
    ]);
    fixture.finishHold();
    await Promise.resolve();
    await Promise.resolve();
    expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(1);
  } finally {
    scheduled.restore();
    if (previousKeyboardEvent) {
      Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
    } else {
      Reflect.deleteProperty(globalThis, "KeyboardEvent");
    }
  }
});

for (const key of ["Enter", " "] as const) {
  test(`live OCTO concurrent-to-sequential metadata preserves bounded ${JSON.stringify(key)} and assistive routes`, async () => {
    const previousKeyboardEvent = Object.getOwnPropertyDescriptor(globalThis, "KeyboardEvent");
    Object.defineProperty(globalThis, "KeyboardEvent", { configurable: true, value: TestKeyboardEvent });
    const scheduled = fakeTimers();
    const calls: RecordedServiceCall[] = [];
    const fixture = nativePairCardFixture(calls);
    let finishMove = (): void => undefined;
    const originalCall = fixture.hass.callService;
    fixture.hass.callService = (domain, service, data) => {
      if (service !== "timed_move") return originalCall(domain, service, data);
      calls.push({ domain, service, data });
      return new Promise<void>((resolve) => { finishMove = resolve; });
    };
    const render: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
    if (typeof render !== "function") throw new Error("Missing production motor direction renderer");
    const discover = (): { motor: NonNullable<BedEntities["motors"][number]>; tile: TemplateResult } => {
      const bed = bedEntitiesForDevice(fixture.hass, "parent");
      const motor = bed.motors.find((candidate) => candidate.up === "button.parent_back_up");
      if (!motor) throw new Error("Missing current OCTO Both motor");
      const tile: unknown = Reflect.apply(render, fixture.card, [motor, "up", bed.stop]);
      if (!isTemplateResult(tile)) throw new Error("Missing current OCTO Both row");
      return { motor, tile };
    };
    try {
      const current = discover();
      expect(current.motor.heldControls?.up).toEqual({ control: "back_up", startDelayMs: 100, releaseDelayMs: 100 });
      expect(current.motor.timedMove).toEqual({ deviceId: "parent", motor: "back", side: "both" });
      invoke(eventHandler(current.tile, "keydown"), fixture.card, [new TestKeyboardEvent(key)]);
      scheduled.timers.find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
      await Promise.resolve();
      expect(calls[0]).toEqual({ domain: "adjustable_bed", service: "hold_control",
        data: { device_id: ["parent"], control: "back_up", duration: 0.75, hold_owner: expect.any(String), hold_generation: expect.any(Number) } });
      invoke(eventHandler(current.tile, "keyup"), fixture.card, [new TestKeyboardEvent(key)]);
      [...scheduled.timers].reverse().find((timer) => timer.delay === 100 && !timer.cancelled)?.callback();
      expect(calls.at(-1)).toEqual({ domain: "button", service: "press", data: { entity_id: "button.parent_stop_both" } });
      fixture.finishHold();
      await Promise.resolve();

      // The backend drops the rich contract on a live sequential fallback.
      fixture.hass.states["button.parent_back_up"].attributes = {
        paired_hold_motor: "back", paired_hold_side: "both",
      };
      const sequential = discover();
      expect(sequential.motor.heldControls).toBeUndefined();
      expect(sequential.motor.timedMove).toEqual({ deviceId: "parent", motor: "back", side: "both" });
      const finite = { domain: "adjustable_bed", service: "timed_move", data: {
        device_id: "parent", side: "both", motor: "back", direction: "up", duration_ms: 1000,
      } };
      invoke(eventHandler(sequential.tile, "keydown"), fixture.card, [new TestKeyboardEvent(key)]);
      expect(calls.at(-1)).toEqual(finite);
      invoke(eventHandler(sequential.tile, "keyup"), fixture.card, [new TestKeyboardEvent(key)]);
      expect(calls.at(-1)).toEqual({ domain: "button", service: "press", data: { entity_id: "button.parent_stop_both" } });
      finishMove();
      await Promise.resolve();
      invoke(eventHandler(sequential.tile, "click"), fixture.card, [{ detail: 0 }]);
      expect(calls.at(-1)).toEqual(finite);
      finishMove();
      expect(calls.filter((call) => call.service === "hold_control")).toHaveLength(1);
    } finally {
      scheduled.restore();
      if (previousKeyboardEvent) Object.defineProperty(globalThis, "KeyboardEvent", previousKeyboardEvent);
      else Reflect.deleteProperty(globalThis, "KeyboardEvent");
    }
  });
}

test("an arrow with no cover, Stop or release is disabled, and a hidden Stop still counts", () => {
  const card = new AdjustableBedCard();
  const hass: HomeAssistant = placed({
    states: {},
    entities: {},
    devices: { bed: { id: "bed" } },
    locale: { language: "en" },
    language: "en",
    themes: {}, formatEntityName: (s: { entity_id: string }) => s.entity_id,
    callService: () => Promise.resolve(),
  });
  for (const [id, key] of [["button.back_up", "back_up"], ["button.back_down", "back_down"]]) {
    hass.entities[id] = { entity_id: id, device_id: "bed", platform: "adjustable_bed", translation_key: key };
  }
  card.hass = hass;
  const createDirection: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
  if (typeof createDirection !== "function") throw new Error("Missing production arrow");
  const disabled = (bed: BedEntities): unknown => {
    const motor = bed.motors.find((m) => m.key === "back");
    if (!motor) throw new Error("Missing discovered back motor");
    const arrow: unknown = Reflect.apply(createDirection, card, [motor, "up", bed.stop]);
    if (!isTemplateResult(arrow)) throw new Error("Missing arrow template");
    return arrow.values[arrow.strings.findIndex((part) => part.includes("?disabled="))];
  };
  for (const layout of ["full", "compact"] as const) {
    card.setConfig({ type: "custom:adjustable-bed-card", device_id: "bed", layout });
    // A disabled Stop is absent from the registry: releasing would send nothing.
    expect(disabled(bedEntitiesForDevice(hass, "bed"))).toBe(true);
  }
  hass.entities["button.stop"] = {
    entity_id: "button.stop", device_id: "bed", platform: "adjustable_bed", translation_key: "stop", hidden: true,
  };
  const bed = bedEntitiesForDevice(hass, "bed");
  expect(bed.stop).toBe("button.stop");
  card.setConfig({ type: "custom:adjustable-bed-card", device_id: "bed" });
  expect(disabled(bed)).toBe(false);
});

test("a cover advertising only Stop disables both directions", () => {
  const card = new AdjustableBedCard();
  const cover = "cover.back";
  const state = { entity_id: cover, state: "unknown", attributes: { supported_features: 8 } };
  card.hass = placed({
    states: { [cover]: state },
    entities: {},
    devices: { bed: { id: "bed" } },
    locale: { language: "en" },
    language: "en",
    themes: {},
    formatEntityName: (entity: { entity_id: string }) => entity.entity_id,
    callService: () => Promise.resolve(),
  });
  const render: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
  if (typeof render !== "function") throw new Error("Missing production arrow");
  for (const layout of ["full", "compact"] as const) {
    card.setConfig({ type: "custom:adjustable-bed-card", device_id: "bed", layout });
    for (const direction of ["up", "down"] as const) {
      for (const features of [8, 11]) {
        state.attributes.supported_features = features;
        const arrow: unknown = Reflect.apply(render, card, [{ key: "back", cover }, direction]);
        if (!isTemplateResult(arrow)) throw new Error("Missing arrow template");
        expect(arrow.values[arrow.strings.findIndex((part) => part.includes("?disabled="))])
          .toBe(features === 8);
      }
    }
  }
});

test("idle cover arrows use the registered direction services without live hold metadata", () => {
  const card = new AdjustableBedCard();
  const cover = "cover.back";
  const calls: RecordedServiceCall[] = [];
  card.hass = placed({
    states: { [cover]: { entity_id: cover, state: "unknown", attributes: { supported_features: 11 } } },
    entities: { [cover]: { entity_id: cover, platform: "adjustable_bed", device_id: "bed", translation_key: "back" } },
    devices: { bed: { id: "bed" } },
    locale: { language: "en" },
    language: "en",
    themes: {},
    formatEntityName: (entity: { entity_id: string }) => entity.entity_id,
    callService: (domain, service, data) => {
      calls.push({ domain, service, data });
      return Promise.resolve();
    },
  });
  const bed = bedEntitiesForDevice(card.hass, "bed");
  const motor = bed.motors.find((candidate) => candidate.cover === cover);
  const render: unknown = Reflect.get(AdjustableBedCard.prototype, "_motorDirection");
  if (!motor || typeof render !== "function") throw new Error("Missing production cover arrow");
  for (const layout of ["full", "compact"] as const) {
    card.setConfig({ type: "custom:adjustable-bed-card", device_id: "bed", layout });
    for (const direction of ["up", "down"] as const) {
      const arrow: unknown = Reflect.apply(render, card, [motor, direction]);
      if (!isTemplateResult(arrow)) throw new Error("Missing arrow template");
      expect(arrow.values[arrow.strings.findIndex((part) => part.includes("?disabled="))]).toBe(false);
      invoke(eventHandler(arrow, "click"), card, [{ detail: 0 }]);
    }
  }
  expect(calls.map((call) => call.service)).toEqual(["open_cover", "close_cover", "open_cover", "close_cover"]);
  expect(calls.every((call) => call.domain === "cover" && call.data?.entity_id === cover)).toBe(true);
});
