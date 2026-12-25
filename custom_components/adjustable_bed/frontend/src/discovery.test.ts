// Unit tests for entity discovery across different bed shapes.
// Run with: bun test
import { expect, test } from "bun:test";
import {
  type BedSide,
  bedEntitiesForDevice,
  bedIsEmpty,
  hasLightingControls,
  isSingleAddressPairedDevice,
  nameCombinedMotors,
  pairedChildDeviceIds,
  resolvePairedParentId,
} from "./discovery";
import { activateWithoutPointer, heldButtonMotor, MotorHold } from "./hold";
import { placed, publish } from "./test-placements";
import type { EntityRegistryDisplayEntry, HomeAssistant } from "./types";

function entry(
  entity_id: string,
  translation_key: string,
  device_id = "dev1",
  platform = "adjustable_bed",
): EntityRegistryDisplayEntry {
  return { entity_id, translation_key, device_id, platform };
}

function hassWith(entries: EntityRegistryDisplayEntry[]): HomeAssistant {
  const entities: Record<string, EntityRegistryDisplayEntry> = {};
  for (const e of entries) entities[e.entity_id] = e;
  return placed({
    entities,
    states: {},
    devices: {},
    locale: { language: "en" },
    language: "en",
    themes: {},
    callService: async () => undefined,
  });
}

test.each([
  { name: "Rotobed", motors: ["head", "langjue_foot", "stand", "lift", "rotate"] },
  { name: "5517", motors: ["head", "langjue_foot", "langjue_head_tilt", "lumbar_upper", "lumbar_lower"] },
])("Langjue $name shows motors in layout order", ({ motors }) => {
  const hass = hassWith([...motors].reverse().map((motor) => entry(`cover.${motor}`, motor)));
  expect(bedEntitiesForDevice(hass, "dev1").motors.map((motor) => motor.key)).toEqual(motors);
});

test("ErgoBQ groups each target with its motor and keeps independent native timers", () => {
  const hass = hassWith([
    ...[1, 2, 3, 4].flatMap((motor) => [
      entry(`cover.motor_${motor}`, `ergobq_motor_${motor}`),
      entry(`number.target_${motor}`, `ergobq_target_${motor}`),
    ]),
    entry("select.light_timer", "light_timer"),
    entry("select.head_timer", "ergobq_head_timer"),
    entry("select.legs_timer", "ergobq_legs_timer"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors).toHaveLength(4);
  for (const motor of [1, 2, 3, 4]) {
    expect(bed.motors.find((row) => row.key === `ergobq_motor_${motor}`)).toMatchObject({
      cover: `cover.motor_${motor}`, position: `number.target_${motor}`,
    });
  }
  expect(bed.lights.timer).toBe("select.light_timer");
  expect(bed.massage.timer).toBe("select.head_timer");
  expect(bed.massage.selects).toEqual(["select.legs_timer"]);
  expect(bed.massage.numbers).toEqual([]);
});

test("Majestic Home groups literal actions and retains the native child's motor lease", () => {
  const hass = hassWith([
    entry("cover.majestic_head", "head", "left"),
    entry("button.majestic_flat", "preset_flat", "left"),
    entry("button.majestic_light", "catalog_light", "left"),
    entry("button.majestic_massage", "catalog_massage", "left"),
    entry("button.majestic_memory", "preset_memory_1", "left"),
    entry("button.majestic_save", "program_memory_1", "left"),
    entry("sensor.majestic", "majestichome", "left"),
    entry("button.other_light", "catalog_light", "right"),
  ]);
  hass.states["cover.majestic_head"] = {
    entity_id: "cover.majestic_head", state: "unknown", last_changed: "", last_updated: "",
    attributes: { hold_lease_mode: "latched", hold_lease_motor: "back" },
  };
  const bed = bedEntitiesForDevice(hass, "left");
  expect(bed.motors[0].holdLease).toEqual({ deviceId: "left", motor: "back" });
  expect(bed.presets).toEqual(["button.majestic_flat"]);
  expect(bed.lights.buttons).toEqual(["button.majestic_light"]);
  expect(bed.massage.buttons).toEqual(["button.majestic_massage"]);
  expect(bed.memory).toEqual([{ slot: 1, goto: "button.majestic_memory", save: "button.majestic_save" }]);
  expect(bed.utilityStates).toEqual([]);
});

test("a combined leased motor releases through its hidden gesture action", () => {
  const hass = hassWith([
    entry("button.back", "back_up"),
    entry("button.stop", "stop_both"),
    { ...entry("button.release", "release_held_control"), hidden: true },
  ]);
  publish(hass, "button.back", {
    hold_lease_mode: "stream", hold_lease_motor: "back",
    hold_release_button_key: "release_held_control",
  });
  const bed = bedEntitiesForDevice(hass, "dev1");
  const motor = bed.motors.find((motor) => motor.key === "back")!;
  const stops: (string | undefined)[] = [];
  const hold = new MotorHold({
    pulse: () => undefined, lease: () => new Promise(() => {}),
    stopCover: () => {}, stopBed: (entity) => { stops.push(entity); },
  });
  hold.start(motor, "up", 1, bed.stop);
  hold.end(motor);
  expect(stops).toEqual(["button.release"]);
});

test("Ultramatic SmartBed publishes five neutral motors and its app controls", () => {
  const motors = ["head", "foot", "headtilt", "lumbar", "hips"];
  const hass = hassWith([
    ...motors.map((motor) => entry(`cover.${motor}`, `ultramatic_${motor}`)),
    entry("button.light", "ultramatic_light"),
    entry("button.massage", "massage_all_toggle"),
    entry("button.timer", "ultramatic_timerswitch"),
    entry("button.save", "catalog_save"),
    entry("button.reset", "ultramatic_reset_memory"),
    entry("button.query", "ultramatic_query_alarm"),
    // Release plumbing is hidden by default; held controls still find it.
    { ...entry("button.release", "ultramatic_release"), hidden: true },
    entry("sensor.alarm", "ultramatic_ab_alarm"),
    entry("sensor.timer", "ultramatic_ab_timer"),
  ]);
  for (const motor of motors) {
    hass.states[`cover.${motor}`] = {
      entity_id: `cover.${motor}`, state: "unknown", last_changed: "", last_updated: "",
      attributes: {
        held_control_up: `${motor.toUpperCase()}UP`, held_control_down: `${motor.toUpperCase()}DOWN`,
        held_stop_scope: "side",
        hold_start_delay_ms: 0, hold_release_delay_ms: 0,
        hold_release_button_key: "ultramatic_release",
      },
    };
  }
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors.map((motor) => motor.key).sort())
    .toEqual(motors.map((motor) => `ultramatic_${motor}`).sort());
  for (const motor of bed.motors) {
    expect(motor.releaseButton).toBe("button.release");
    expect(motor.heldControls?.up?.releaseDelayMs).toBe(0);
  }
  expect(bed.lights.buttons).toEqual(["button.light"]);
  expect(bed.presets).toEqual([]);
  // Saves are never quick presets; they sit in the save role.
  expect(bed.presetSaves).toEqual(["button.save", "button.reset"]);
  expect(bed.utility).toEqual(["button.query"]);
  expect(bed.utilityStates).toEqual(["sensor.alarm"]);
  expect(bed.massage.buttons).toEqual(["button.massage", "button.timer"]);
  expect(bed.massage.states).toEqual(["sensor.timer"]);
});

test("OKIN Motion Bed keeps neutral middle holds and its bed light switch reachable", () => {
  const hass = hassWith([
    entry("cover.middle", "motionbed_middle"),
    entry("switch.light", "motionbed_light"),
    entry("button.preset_stop", "motionbed_preset_stop"),
    entry("button.release", "motionbed_release"),
    entry("button.recall_a", "preset_memory_1"),
    entry("button.save_a", "program_memory_1"),
  ]);
  hass.states["cover.middle"] = {
    entity_id: "cover.middle", state: "unknown", last_changed: "", last_updated: "",
    attributes: {
      held_control_up: "middle_up", held_control_down: "middle_down",
      held_stop_scope: "side", hold_start_delay_ms: 0, hold_release_delay_ms: 0,
      hold_release_button_key: "motionbed_release",
    },
  };
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors[0]).toMatchObject({
    key: "motionbed_middle", cover: "cover.middle", coverStopScope: "side",
    releaseButton: "button.release",
    heldControls: {
      up: { control: "middle_up", startDelayMs: 0, releaseDelayMs: 0 },
      down: { control: "middle_down", startDelayMs: 0, releaseDelayMs: 0 },
    },
  });
  expect(bed.presets).toEqual(["button.preset_stop"]);
  expect(bed.memory).toEqual([{ slot: 1, goto: "button.recall_a", save: "button.save_a" }]);
  // Without a floor light, the app light switch is the main light.
  expect(bed.lights.switch).toBe("switch.light");
  expect(bed.lights.switches).toBeUndefined();
});

test("Snore Monitor keeps presets, massage cycles and bed settings reachable", () => {
  const hass = hassWith([
    entry("cover.snore_back", "smart_sleep_head"),
    entry("button.snore_reading", "preset_reading"),
    entry("button.snore_save", "catalog_save"),
    entry("button.snore_wave", "massage_mode_step"),
    entry("button.snore_timer", "onlysnore_massage_timer_next"),
    entry("select.snore_intervention", "onlysnore_intervention"),
    entry("button.snore_memory", "preset_memory_1"),
    entry("button.snore_program", "program_memory_1"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors).toHaveLength(1);
  expect(bed.presets).toContain("button.snore_reading");
  expect(bed.presetSaves).toContain("button.snore_save");
  expect(bed.memory).toEqual([{ slot: 1, goto: "button.snore_memory", save: "button.snore_program" }]);
  expect(bed.massage.buttons).toContain("button.snore_wave");
  expect(bed.utilitySelects).toContain("select.snore_intervention");
});

test("GM product controls and raw session state stay with their physical device", () => {
  const hass = hassWith([
    entry("button.gm_head", "remote_action", "bed"),
    entry("sensor.gm_state", "gmmotor_state", "bed"),
    entry("sensor.gm_sleep", "gmmotor_sleep_state", "module"),
  ]);
  hass.states["button.gm_head"] = {
    entity_id: "button.gm_head", state: "unknown", last_changed: "", last_updated: "",
    attributes: { held_control: "gm_0", hold_start_delay_ms: 100, hold_release_delay_ms: 0 },
  };
  const bed = bedEntitiesForDevice(hass, "bed");
  expect(bed.utility).toEqual(["button.gm_head"]);
  expect(bed.utilityStates).toEqual(["sensor.gm_state"]);
  expect(bed.motors).toEqual([]);
  expect(heldButtonMotor(hass, bed.utility[0])?.heldControl?.control).toBe("gm_0");
  expect(bedEntitiesForDevice(hass, "module").utilityStates).toEqual(["sensor.gm_sleep"]);
});

test("paired hold routing comes from backend metadata, not translated motor names", () => {
  const hass = hassWith([entry("button.pair_head_up", "head_up", "pair")]);
  hass.states["button.pair_head_up"] = {
    entity_id: "button.pair_head_up", state: "unknown", last_changed: "", last_updated: "",
    attributes: { paired_hold_motor: "back", paired_hold_side: "both" },
  };
  expect(bedEntitiesForDevice(hass, "pair").motors[0].timedMove)
    .toEqual({ deviceId: "pair", motor: "back", side: "both" });
  delete hass.states["button.pair_head_up"].attributes.paired_hold_motor;
  expect(bedEntitiesForDevice(hass, "pair").motors[0].timedMove).toBeUndefined();
});

test("standalone held motor metadata selects the bounded timed action", () => {
  const hass = hassWith([entry("button.back_up", "back_up")]);
  hass.states["button.back_up"] = {
    entity_id: "button.back_up", state: "unknown", last_changed: "", last_updated: "",
    attributes: { held_control: "back_up", hold_start_delay_ms: 250, hold_release_delay_ms: 100 },
  };
  expect(bedEntitiesForDevice(hass, "dev1").motors[0].timedMove)
    .toEqual({ deviceId: "dev1", motor: "back" });
});

test("a cover's timed move follows its motor, not the row it sits in", () => {
  const cover = (row: string, motor: string) => {
    const hass = hassWith([entry("cover.motor", row)]);
    hass.states["cover.motor"] = {
      entity_id: "cover.motor", state: "unknown", last_changed: "", last_updated: "",
      attributes: {
        held_control_up: "up", held_control_down: "down", held_stop_scope: "side",
        hold_start_delay_ms: 0, hold_release_delay_ms: 0,
        hold_lease_mode: "stream", hold_lease_motor: motor,
      },
    };
    return bedEntitiesForDevice(hass, "dev1").motors[0];
  };
  // On a Richmat DARM remote the lumbar motor moves the feet.
  expect(cover("feet", "lumbar")).toMatchObject({
    key: "feet", timedMove: { deviceId: "dev1", motor: "lumbar" },
  });
  // These beds have no motor called back or lumbar to move.
  expect(cover("back", "head").timedMove).toBeUndefined();
  expect(cover("lumbar", "richmat_app_lumbar").timedMove).toBeUndefined();
});

test("cover hold metadata stays attached to the selected raw Part motor", () => {
  const hass = hassWith([entry("cover.part_1", "starcode_m1x12_part_1", "m1x12")]);
  hass.states["cover.part_1"] = {
    entity_id: "cover.part_1", state: "unknown", last_changed: "", last_updated: "",
    attributes: {
      held_control_up: "part_1_up",
      held_control_down: "part_1_down",
      held_stop_scope: "side",
      hold_start_delay_ms: 100,
      hold_release_delay_ms: 100,
    },
  };

  expect(bedEntitiesForDevice(hass, "m1x12").motors).toEqual([{
    key: "starcode_m1x12_part_1",
    cover: "cover.part_1",
    coverStopScope: "side",
    holdEntityId: "cover.part_1",
    deviceId: "m1x12",
    heldControls: {
      up: { control: "part_1_up", startDelayMs: 100, releaseDelayMs: 100 },
      down: { control: "part_1_down", startDelayMs: 100, releaseDelayMs: 100 },
    },
  }]);
});

test("paired M1X12 and explicit ELEVATE motor buttons expose directional holds", () => {
  const rows = [
    ["button.part_1_up", "starcode_m1x12_part_1_up", "part_1_up"],
    ["button.part_1_down", "starcode_m1x12_part_1_down", "part_1_down"],
    ["button.actuator_1_up", "elevate_actuator_1_up", "actuator_1_up"],
    ["button.actuator_1_down", "elevate_actuator_1_down", "actuator_1_down"],
  ] as const;
  const hass = hassWith(rows.map(([id, key]) => entry(id, key, "pair")));
  for (const [id, _key, control] of rows) {
    hass.states[id] = {
      entity_id: id,
      state: "unknown",
      last_changed: "",
      last_updated: "",
      attributes: {
        held_control: control,
        hold_start_delay_ms: 100,
        hold_release_delay_ms: 100,
      },
    };
  }

  const bed = bedEntitiesForDevice(hass, "pair");
  expect(bed.utility).toEqual([]);
  expect(bed.motors).toHaveLength(2);
  expect(bed.motors.find((item) => item.key === "starcode_m1x12_part_1")).toMatchObject({
    up: "button.part_1_up",
    down: "button.part_1_down",
    deviceId: "pair",
    heldControls: {
      up: { control: "part_1_up", startDelayMs: 100, releaseDelayMs: 100 },
      down: { control: "part_1_down", startDelayMs: 100, releaseDelayMs: 100 },
    },
  });
  expect(bed.motors.find((item) => item.key === "elevate_actuator_1")).toMatchObject({
    up: "button.actuator_1_up",
    down: "button.actuator_1_down",
    deviceId: "pair",
    heldControls: {
      up: { control: "actuator_1_up", startDelayMs: 100, releaseDelayMs: 100 },
      down: { control: "actuator_1_down", startDelayMs: 100, releaseDelayMs: 100 },
    },
  });
});

test("legacy paired motor buttons remain finite without hold metadata", () => {
  const hass = hassWith([
    entry("button.back_up", "back_up", "pair"),
    entry("button.back_down", "back_down", "pair"),
  ]);

  expect(bedEntitiesForDevice(hass, "pair").motors).toEqual([
    { key: "back", up: "button.back_up", down: "button.back_down" },
  ]);
});

test("combined ELEVATE buttons without a shared hold stay in finite motor slots", () => {
  const hass = hassWith([
    entry("button.elevate_actuator_1_up", "elevate_actuator_1_up", "pair"),
    entry("button.elevate_actuator_1_down", "elevate_actuator_1_down", "pair"),
  ]);

  expect(bedEntitiesForDevice(hass, "pair").motors).toEqual([{
    key: "elevate_actuator_1",
    up: "button.elevate_actuator_1_up",
    down: "button.elevate_actuator_1_down",
  }]);
});

test("M1X12 telemetry and controls stay in side-owned existing card rows", () => {
  const entries = [
    entry("cover.part_1_left", "starcode_m1x12_part_1", "m1-side"),
    entry("sensor.part_1_position_left", "starcode_m1x12_part_1_position", "m1-side"),
    entry("number.brightness_left", "starcode_m1x12_brightness", "m1-side"),
    entry("sensor.alarm_0_left", "starcode_m1x12_alarm_0", "m1-side"),
    entry("sensor.light_color_left", "starcode_m1x12_light_color_index", "m1-side"),
    entry("sensor.sonic_mode_left", "starcode_m1x12_sonic_mode", "m1-side"),
    entry("binary_sensor.sonic_active_left", "starcode_m1x12_sonic_active", "m1-side"),
    entry("button.wave_up_left", "starcode_m1x12_hold_massage_wave_up", "m1-side"),
  ];
  const hass = hassWith(entries);
  for (const e of entries) {
    hass.states[e.entity_id] = {
      entity_id: e.entity_id, state: "unknown", last_changed: "", last_updated: "",
      attributes: { bed_side: "left" },
    };
  }
  Object.assign(hass.states["cover.part_1_left"].attributes, {
    held_control_up: "part_1_up",
    held_control_down: "part_1_down",
    held_stop_scope: "side",
    hold_start_delay_ms: 100,
    hold_release_delay_ms: 100,
  });

  const left = bedEntitiesForDevice(hass, "m1-side", "left");
  expect(left.motors).toEqual([{
    key: "starcode_m1x12_part_1",
    cover: "cover.part_1_left",
    coverStopScope: "side",
    holdEntityId: "cover.part_1_left",
    deviceId: "m1-side",
    heldControls: {
      up: { control: "part_1_up", startDelayMs: 100, releaseDelayMs: 100 },
      down: { control: "part_1_down", startDelayMs: 100, releaseDelayMs: 100 },
    },
    position: "sensor.part_1_position_left",
  }]);
  expect(left.lights.level).toBe("number.brightness_left");
  expect(left.lights.states).toEqual(["sensor.light_color_left"]);
  expect(left.massage.states).toEqual([
    "sensor.sonic_mode_left", "binary_sensor.sonic_active_left",
  ]);
  expect(left.massage.buttons).toEqual(["button.wave_up_left"]);
  expect(left.utilityStates).toEqual(["sensor.alarm_0_left"]);
  expect(bedEntitiesForDevice(hass, "m1-side", "right").motors).toEqual([]);
});

test("M1X12 held massage actions and setup controls land in their card sections", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.wave_up", "starcode_m1x12_hold_massage_wave_up", "m1x12"),
    entry("button.head_down", "starcode_m1x12_hold_massage_head_down", "m1x12"),
    entry("button.save_tv", "catalog_save", "m1x12"),
    entry("button.query", "starcode_m1x12_query", "m1x12"),
  ]), "m1x12");
  expect(bed.massage.buttons).toEqual(["button.wave_up", "button.head_down"]);
  expect(bed.presetSaves).toEqual(["button.save_tv"]);
  expect(bed.utility).toEqual(["button.query"]);
});

test("Octo backend motor and dynamic memory metadata is retained for the card", () => {
  const hass = hassWith([
    entry("cover.octo_back", "back", "octo"),
    entry("button.octo_memory_9", "preset_memory_9", "octo"),
    entry("button.octo_save_memory_9", "program_memory_9", "octo"),
  ]);
  hass.states["cover.octo_back"] = {
    entity_id: "cover.octo_back", state: "closed", last_changed: "", last_updated: "",
    attributes: {
      held_control_up: "back_up", held_control_down: "back_down",
      held_stop_scope: "side", hold_start_delay_ms: 100, hold_release_delay_ms: 100,
    },
  };
  hass.states["button.octo_memory_9"] = {
    entity_id: "button.octo_memory_9", state: "unknown", last_changed: "", last_updated: "",
    attributes: {
      held_control: "memory_9", hold_start_delay_ms: 100, hold_release_delay_ms: 200,
    },
  };
  hass.states["button.octo_save_memory_9"] = {
    entity_id: "button.octo_save_memory_9", state: "unknown", last_changed: "", last_updated: "",
    attributes: {},
  };
  // Octo reports how many memory slots it has once connected.
  publish(hass, "button.octo_memory_9", { card_section: "memory", card_role: "recall", card_slot: 9 });
  publish(hass, "button.octo_save_memory_9", { card_section: "memory", card_role: "save", card_slot: 9 });
  const bed = bedEntitiesForDevice(hass, "octo");
  expect(bed.motors[0].heldControls).toEqual({
    up: { control: "back_up", startDelayMs: 100, releaseDelayMs: 100 },
    down: { control: "back_down", startDelayMs: 100, releaseDelayMs: 100 },
  });
  expect(bed.memory[0]).toMatchObject({
    slot: 9,
    goto: "button.octo_memory_9",
    save: "button.octo_save_memory_9",
  });
  // The card renders the recall tile from the button's own hold metadata.
  expect(heldButtonMotor(hass, bed.memory[0].goto!)?.heldControl).toEqual({
    control: "memory_9", startDelayMs: 100, releaseDelayMs: 200,
  });
});

test("OCTO all-down and remote lock are utility controls", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.octo_all_down", "octo_all_down", "octo"),
    entry("switch.octo_remote_lock", "remote_control_lock", "octo"),
  ]), "octo");
  expect(bed.utility).toEqual(["button.octo_all_down"]);
  expect(bed.utilitySwitches).toEqual(["switch.octo_remote_lock"]);
  expect(bed.presets).toEqual([]);
});

test("Motion hub module selector is a nonempty utility control", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("select.hub_module", "motion_bed_active_module"),
  ]), "dev1");
  expect(bed.utilitySelects).toEqual(["select.hub_module"]);
  expect(bed.utility).toEqual([]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Motion hub selector follows native child and single-address side scoping", () => {
  const hass = hassWith([
    entry("select.left_module", "motion_bed_active_module"),
    entry("select.right_module", "motion_bed_active_module"),
  ]);
  for (const side of ["left", "right"] as const)
    hass.states[`select.${side}_module`] = {
      entity_id: `select.${side}_module`, state: "motor", attributes: { bed_side: side },
      last_changed: "", last_updated: "",
    };
  expect(bedEntitiesForDevice(hass, "dev1", "left").utilitySelects).toEqual(["select.left_module"]);
  expect(bedEntitiesForDevice(hass, "dev1", "right").utilitySelects).toEqual(["select.right_module"]);
  hass.devices.dev1 = { id: "dev1", parent_device_id: "parent" };
  hass.entities["select.right_module"].device_id = "dev2";
  expect(bedEntitiesForDevice(hass, "dev1").utilitySelects).toEqual(["select.left_module"]);
});

test("2-motor bed with light switch and no massage/climate", () => {
  const hass = hassWith([
    entry("cover.seng_back", "back"),
    entry("cover.seng_legs", "legs"),
    entry("number.seng_back_position", "back_position"),
    entry("number.seng_legs_position", "legs_position"),
    entry("button.seng_flat", "preset_flat"),
    entry("button.seng_zero_g", "preset_zero_g"),
    entry("button.seng_save_1", "program_memory_1"),
    entry("button.seng_stop", "stop"),
    entry("button.seng_connect", "connect"),
    entry("button.seng_disconnect", "disconnect"),
    entry("switch.seng_under_bed_lights", "under_bed_lights"),
    entry("binary_sensor.seng_ble", "ble_connection"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.motors.map((m) => m.key)).toEqual(["back", "legs"]);
  expect(bed.motors[0].cover).toBe("cover.seng_back");
  expect(bed.motors[0].position).toBe("number.seng_back_position");
  expect(bed.presets).toEqual(["button.seng_flat", "button.seng_zero_g"]);
  expect(bed.stop).toBe("button.seng_stop");
  expect(bed.connect).toBe("button.seng_connect");
  expect(bed.disconnect).toBe("button.seng_disconnect");
  expect(bed.lights.switch).toBe("switch.seng_under_bed_lights");
  expect(bed.lights.light).toBeUndefined();
  expect(bed.connectivity).toBe("binary_sensor.seng_ble");
  expect(bed.massage.buttons).toHaveLength(0);
  expect(bed.climate.entities).toHaveLength(0);
  expect(bed.memory).toEqual([{ slot: 1, save: "button.seng_save_1" }]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Nectar Move Reading and save-response state are discoverable in their own sections", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.preset_flat", "preset_flat"),
    entry("button.preset_lounge", "preset_lounge"),
    entry("button.preset_reading", "preset_reading"),
    entry("binary_sensor.save_response", "memory_save_response_observed"),
  ]), "dev1");

  expect(bed.presets).toEqual([
    "button.preset_flat",
    "button.preset_lounge",
    "button.preset_reading",
  ]);
  expect(bed.utilityStates).toEqual(["binary_sensor.save_response"]);
  expect(bed.utility).toEqual([]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("read-only light state is visible independently of light controls", () => {
  // Sleeptracker keeps its safety light reading beside its toggle button.
  const hass = hassWith([
    entry("binary_sensor.bed_light", "sleeptracker_light_on"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.lights.state).toBe("binary_sensor.bed_light");
  expect(bed.lights.switch).toBeUndefined();
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Sleepy's brightness steps appear with its lighting controls", () => {
  const bed = bedEntitiesForDevice(
    hassWith([
      entry("button.sleepys_brightness_down", "sleepys_app_light_brightness_down"),
      entry("button.sleepys_brightness_up", "sleepys_app_light_brightness_up"),
    ]),
    "dev1",
  );
  expect(bed.lights.buttons).toEqual([
    "button.sleepys_brightness_down",
    "button.sleepys_brightness_up",
  ]);
  expect(bed.utility).toEqual([]);
});

test("a lamp whose state the bed reports is one light in the lighting section", () => {
  // Adjustable Lite, INNOVA and the other reporting beds: no toggle or reading beside it.
  const hass = hassWith([entry("light.lite_under_bed_lights", "under_bed_lights")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.lights.light).toBe("light.lite_under_bed_lights");
  expect(bed.lights.toggle).toBeUndefined();
  expect(bed.lights.state).toBeUndefined();
  expect(hasLightingControls(bed.lights)).toBe(true);
});

test("INNOVA massage level and memory-page timer buttons join the massage section", () => {
  const hass = hassWith([
    entry("button.innova_level", "innova_massage_level"),
    entry("button.innova_timer_hold", "innova_massage_timer_hold"),
    entry("sensor.innova_timer", "innova_massage_timer"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.massage.buttons).toEqual(["button.innova_level", "button.innova_timer_hold"]);
  expect(bed.massage.timer).toBe("sensor.innova_timer");
});

test("Sleepy's shared massage timer sits beside Pairlink selectors", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("select.sleepys_timer", "massage_timer"),
    entry("select.pairlink_mode", "reverie_pairlink_massage_mode"),
  ]), "dev1");
  expect(bed.massage.timer).toBe("select.sleepys_timer");
  expect(bed.massage.selects).toEqual(["select.pairlink_mode"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Pairlink massage controls and state join the massage section", () => {
  const hass = hassWith([
    entry("select.pairlink_timer", "massage_timer"),
    entry("select.pairlink_mode", "reverie_pairlink_massage_mode"),
    entry("switch.pairlink_rhythm", "reverie_pairlink_massage_rhythm"),
    entry("binary_sensor.pairlink_low_battery", "reverie_pairlink_low_battery"),
  ]);

  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.massage.timer).toBe("select.pairlink_timer");
  expect(bed.massage.switches).toEqual(["switch.pairlink_rhythm"]);
  expect(bed.massage.selects).toEqual(["select.pairlink_mode"]);
  // A reading, not a button: it sits with the other utility states.
  expect(bed.utilityStates).toEqual(["binary_sensor.pairlink_low_battery"]);
});

test("exact app controls separate floor, bounded mood and massage surfaces", () => {
  const hass = hassWith([
    entry("light.floor", "under_bed_lights"),
    entry("number.floor_level", "light_level"),
    entry("select.floor_timer", "light_timer"),
    entry("number.floor_minutes", "vibradorm_app_floor_timer_minutes"),
    entry("button.floor_timer", "vibradorm_app_floor_timer_toggle"),
    entry("select.palette", "vibradorm_app_mood_palette"),
    entry("select.effect", "vibradorm_app_mood_effect"),
    entry("number.mood_speed", "vibradorm_app_mood_speed"),
    entry("button.mood_toggle", "vibradorm_app_mood_toggle"),
    entry("button.automatic", "vibradorm_app_massage_automatic"),
    entry("button.individual", "vibradorm_app_massage_individual"),
    entry("select.wave", "vibradorm_app_massage_wave"),
    entry("number.massage_speed", "vibradorm_app_massage_speed"),
    entry("number.head_intensity", "massage_head_intensity"),
    entry("button.refresh", "vibradorm_app_refresh_info"),
    entry("button.all_up", "all_motors_up"),
    entry("button.all_down", "all_motors_down"),
    entry("button.sync", "vibradorm_app_sync"),
  ]);
  publish(hass, "button.sync", { card_section: "utility" });
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.lights.light).toBe("light.floor");
  expect(bed.lights.level).toBe("number.floor_level");
  expect(bed.lights.timer).toBe("select.floor_timer");
  expect(bed.lights.timerMinutes).toBe("number.floor_minutes");
  expect(bed.lights.timerToggle).toBe("button.floor_timer");
  expect(bed.lights.mood).toEqual({
    selects: ["select.palette", "select.effect"],
    numbers: ["number.mood_speed"],
    toggle: "button.mood_toggle",
  });
  expect(bed.massage.buttons).toEqual(["button.automatic", "button.individual"]);
  expect(bed.massage.selects).toEqual(["select.wave"]);
  expect(bed.massage.numbers).toEqual(["number.massage_speed", "number.head_intensity"]);
  expect(bed.massage.timer).toBeUndefined();
  expect(bed.utility).toEqual(["button.refresh", "button.sync"]);
  // All motors together is the shared all-motors row.
  expect(bed.motors).toEqual([{ key: "all_motors", up: "button.all_up", down: "button.all_down" }]);
});

test("bounded mood or massage selectors alone are renderable controls", () => {
  for (const [id, key] of [
    ["select.palette", "vibradorm_app_mood_palette"],
    ["number.mood_speed", "vibradorm_app_mood_speed"],
    ["button.mood", "vibradorm_app_mood_toggle"],
    ["select.wave", "vibradorm_app_massage_wave"],
    ["number.massage_speed", "vibradorm_app_massage_speed"],
    ["number.floor_minutes", "vibradorm_app_floor_timer_minutes"],
  ]) {
    const bed = bedEntitiesForDevice(hassWith([entry(id, key)]), "dev1");
    expect(bedIsEmpty(bed)).toBe(false);
    expect(bed.lights.light).toBeUndefined();
    expect(bed.lights.level).toBeUndefined();
  }
});

test("V-MAT Basic keeps immediate floor settings, mood and literal massage actions separate", () => {
  const hass = hassWith([
    entry("number.floor", "vmatbasic_floor_level"),
    entry("number.timer", "vmatbasic_floor_minutes"),
    entry("button.floor", "vmatbasic_floor_hold"),
    entry("select.palette", "vmatbasic_mood_palette"),
    entry("select.effect", "vmatbasic_mood_effect"),
    entry("number.brightness", "vmatbasic_mood_brightness"),
    entry("number.speed", "vmatbasic_mood_speed"),
    entry("button.toggle", "vmatbasic_mood_toggle"),
    entry("button.nightlight", "vmatbasic_mood_nightlight"),
    ...["back", "legs", "off", "program_1", "program_2", "program_3"].map((action) =>
      entry(`button.${action}`, `vmatbasic_massage_${action}`)),
    entry("button.refresh", "vmatbasic_refresh_info"),
    entry("button.all_up", "all_motors_up"),
    entry("button.all_down", "all_motors_down"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.lights.level).toBe("number.floor");
  expect(bed.lights.timerMinutes).toBe("number.timer");
  expect(bed.lights.timerAppliesImmediately).toBe(true);
  expect(bed.lights.toggle).toBe("button.floor");
  expect(bed.lights.mood).toEqual({
    selects: ["select.palette", "select.effect"],
    numbers: ["number.brightness", "number.speed"],
    toggle: "button.toggle",
    buttons: ["button.nightlight"],
  });
  expect(bed.massage.buttons).toHaveLength(6);
  expect(bed.utility).toEqual(["button.refresh"]);
  expect(bed.motors).toEqual([{ key: "all_motors", up: "button.all_up", down: "button.all_down" }]);
  expect(bed.memory).toEqual([]);
});

test("two-address profile controls keep independent child state and parent actions", () => {
  const hass = hassWith([
    entry("select.left_palette", "vibradorm_app_mood_palette", "left"),
    entry("number.left_speed", "vibradorm_app_mood_speed", "left"),
    entry("button.left_mood", "vibradorm_app_mood_toggle", "left"),
    entry("select.right_wave", "vibradorm_app_massage_wave", "right"),
    entry("number.right_timer", "vibradorm_app_floor_timer_minutes", "right"),
    entry("light.right_floor", "under_bed_lights", "right"),
    entry("button.stop", "stop_both", "parent"),
    entry("button.flat", "preset_flat", "parent"),
  ]);
  hass.devices = {
    parent: { id: "parent", name: "Pair" },
    // Names that sort the wrong way round: order comes from each side.
    left: { id: "left", name: "Zed", parent_device_id: "parent" },
    right: { id: "right", name: "Amy", parent_device_id: "parent" },
  };
  for (const [id, state, attributes] of [
    ["select.left_palette", "palette_3", { bed_side: "left", options: ["palette_3", "palette_4"] }],
    ["number.left_speed", "2", { bed_side: "left", min: 0, max: 8 }],
    ["select.right_wave", "wave_2", { bed_side: "right", options: ["wave_1", "wave_2"] }],
    ["number.right_timer", "45", { bed_side: "right", min: 1, max: 60 }],
  ] as const) {
    hass.states[id] = { entity_id: id, state, attributes: { ...attributes }, last_changed: "", last_updated: "" };
  }
  expect(pairedChildDeviceIds(hass, "parent")).toEqual(["left", "right"]);
  const left = bedEntitiesForDevice(hass, "left");
  const right = bedEntitiesForDevice(hass, "right");
  const parent = bedEntitiesForDevice(hass, "parent");
  expect(left.lights.mood?.selects).toEqual(["select.left_palette"]);
  expect(left.lights.mood?.numbers).toEqual(["number.left_speed"]);
  expect(left.lights.timerMinutes).toBeUndefined();
  expect(right.lights.mood).toBeUndefined();
  expect(right.massage.selects).toEqual(["select.right_wave"]);
  expect(right.lights.timerMinutes).toBe("number.right_timer");
  expect(hass.states[left.lights.mood!.selects[0]].state).toBe("palette_3");
  expect(hass.states[right.lights.timerMinutes!].state).toBe("45");
  expect(parent.stop).toBe("button.stop");
  expect(parent.presets).toEqual(["button.flat"]);
  expect(parent.lights).toEqual({});
  expect(parent.massage.selects).toBeUndefined();
});

test("standalone MCR sides keep percentage sliders with their motor covers", () => {
  const hass = hassWith([
    entry("cover.b_back_left", "back_left"),
    entry("cover.b_back_right", "back_right"),
    entry("number.b_back_left", "back_position_left"),
    entry("number.b_back_right", "back_position_right"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors).toEqual([
    { key: "back_left", cover: "cover.b_back_left", position: "number.b_back_left" },
    { key: "back_right", cover: "cover.b_back_right", position: "number.b_back_right" },
  ]);
});

test("paired parent's stop_both maps to the stop slot", () => {
  const hass = hassWith([entry("button.master_bed_stop_both", "stop_both")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.stop).toBe("button.master_bed_stop_both");
});

test("single-address paired entities split by bed_side on one device", () => {
  const hass = hassWith([
    entry("cover.b_back_left", "back"),
    entry("cover.b_back_right", "back"),
    entry("button.b_flat_both", "preset_flat"),
  ]);
  const sideState = (entity_id: string, bed_side: "left" | "right" | "both") => {
    hass.states[entity_id] = {
      entity_id,
      state: "unknown",
      attributes: { bed_side },
      last_changed: "",
      last_updated: "",
    };
  };
  sideState("cover.b_back_left", "left");
  sideState("cover.b_back_right", "right");
  sideState("button.b_flat_both", "both");

  expect(isSingleAddressPairedDevice(hass, "dev1")).toBe(true);
  expect(bedEntitiesForDevice(hass, "dev1", "left").motors[0].cover).toBe(
    "cover.b_back_left",
  );
  expect(bedEntitiesForDevice(hass, "dev1", "right").motors[0].cover).toBe(
    "cover.b_back_right",
  );
  expect(bedEntitiesForDevice(hass, "dev1", "both").presets).toEqual([
    "button.b_flat_both",
  ]);
});

test("a side word in a key names the control, not the side it is on", () => {
  const hass = hassWith([
    entry("cover.b_head_left", "head_left"),
    entry("cover.b_head_right", "head_right"),
    entry("button.b_stop_both", "stop_both"),
  ]);

  expect(bedEntitiesForDevice(hass, "dev1", "left").motors).toEqual([]);
  expect(isSingleAddressPairedDevice(hass, "dev1")).toBe(false);
  expect(bedEntitiesForDevice(hass, "dev1").motors.map((m) => m.key)).toEqual([
    "head_left",
    "head_right",
  ]);
});

test("Okin utility buttons (sync / child lock) bucket into utility", () => {
  const hass = hassWith([
    entry("cover.seng_back", "back"),
    entry("button.seng_sync", "sync_positions"),
    entry("button.seng_lock", "child_lock_toggle"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.utility).toEqual(["button.seng_sync", "button.seng_lock"]);
  // Utility buttons must not leak into presets or massage.
  expect(bed.presets).toHaveLength(0);
  expect(bed.massage.buttons).toHaveLength(0);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Linak configuration controls bucket into utility", () => {
  const hass = hassWith([
    entry("button.b_wake", "wake_controller"),
    entry("button.b_reset", "reset_defaults"),
    entry("button.b_factory", "factory_reset"),
    entry("switch.b_drive", "linak_automatic_drive"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.utility).toEqual(["button.b_wake", "button.b_reset", "button.b_factory"]);
  expect(bed.utilitySwitches).toEqual(["switch.b_drive"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("MotionFlex music controls bucket into utility", () => {
  const hass = hassWith([
    entry("button.b_music", "solace_music_toggle"),
    entry("button.b_music_off", "solace_music_off"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.utility).toEqual([
    "button.b_music",
    "button.b_music_off",
  ]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Octo combined back and legs cover is a motor, not a preset", () => {
  const hass = hassWith([
    entry("cover.octo_back", "back"),
    entry("cover.octo_legs", "legs"),
    entry("cover.octo_back_legs", "back_legs"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.motors.map((motor) => motor.key)).toEqual([
    "back",
    "legs",
    "back_legs",
  ]);
  expect(bed.motors[2].cover).toBe("cover.octo_back_legs");
  expect(bed.presets).toHaveLength(0);
});

test("bed with only utility buttons is not empty", () => {
  const hass = hassWith([entry("button.b_sync", "sync_positions")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.utility).toEqual(["button.b_sync"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("tentatively labelled bed action buckets into utility", () => {
  const hass = hassWith([entry("button.b_aux", "auxiliary_action")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.utility).toEqual(["button.b_aux"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("memory asymmetry: goto for some slots, save for all", () => {
  const hass = hassWith([
    entry("button.b_save1", "program_memory_1"),
    entry("button.b_save2", "program_memory_2"),
    entry("button.b_goto3", "preset_memory_3"),
    entry("button.b_save3", "program_memory_3"),
    entry("button.b_goto4", "preset_memory_4"),
    entry("button.b_save4", "program_memory_4"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.memory).toEqual([
    { slot: 1, save: "button.b_save1" },
    { slot: 2, save: "button.b_save2" },
    { slot: 3, goto: "button.b_goto3", save: "button.b_save3" },
    { slot: 4, goto: "button.b_goto4", save: "button.b_save4" },
  ]);
});

test("4-motor bed with massage, climate, and colour light", () => {
  const hass = hassWith([
    entry("cover.b_back", "back"),
    entry("cover.b_legs", "legs"),
    entry("cover.b_head", "head"),
    entry("cover.b_feet", "feet"),
    entry("button.b_mhead", "massage_head_toggle"),
    entry("button.b_mfoot", "massage_foot_toggle"),
    entry("number.b_mhi", "massage_head_intensity"),
    entry("select.b_mtimer", "massage_timer"),
    entry("climate.b_thermal", "sleep_number_thermal_climate"),
    entry("select.b_ttimer", "thermal_timer"),
    entry("light.b_light", "under_bed_lights"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.motors.map((m) => m.key)).toEqual(["back", "legs", "head", "feet"]);
  expect(bed.massage.buttons).toHaveLength(2);
  expect(bed.massage.numbers).toEqual(["number.b_mhi"]);
  expect(bed.massage.timer).toBe("select.b_mtimer");
  expect(bed.climate.entities).toEqual(["climate.b_thermal"]);
  expect(bed.climate.selects).toEqual(["select.b_ttimer"]);
  expect(bed.lights.light).toBe("light.b_light");
  expect(bed.lights.switch).toBeUndefined();
});

test("discrete up/down motor buttons without covers", () => {
  const hass = hassWith([
    entry("button.b_head_up", "head_up"),
    entry("button.b_head_down", "head_down"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors).toHaveLength(1);
  expect(bed.motors[0]).toMatchObject({
    key: "head",
    up: "button.b_head_up",
    down: "button.b_head_down",
  });
});

test("filters out other devices and platforms", () => {
  const hass = hassWith([
    entry("cover.mine_back", "back", "dev1"),
    entry("cover.other_back", "back", "dev2"),
    entry("cover.alien_back", "back", "dev1", "some_other_platform"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors).toHaveLength(1);
  expect(bed.motors[0].cover).toBe("cover.mine_back");
});

test("buckets light level, light timer, and firmness numbers", () => {
  const hass = hassWith([
    entry("number.b_light", "light_level"),
    entry("select.b_ltimer", "light_timer"),
    entry("number.b_firm", "sleep_number_setting"),
    entry("number.b_firm_l", "sleep_number_setting_left"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.lights.level).toBe("number.b_light");
  expect(bed.lights.timer).toBe("select.b_ltimer");
  expect(bed.firmness).toEqual(["number.b_firm", "number.b_firm_l"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("position-only motor (number, no cover) is discovered", () => {
  const hass = hassWith([entry("number.b_back_pos", "back_position")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors).toHaveLength(1);
  expect(bed.motors[0]).toMatchObject({
    key: "back",
    position: "number.b_back_pos",
  });
  expect(bedIsEmpty(bed)).toBe(false);
});

test("synchro switch is bucketed and not empty", () => {
  const hass = hassWith([entry("switch.b_sync", "synchro_mode")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.synchro).toBe("switch.b_sync");
  expect(bed.lights.switch).toBeUndefined();
  expect(bedIsEmpty(bed)).toBe(false);
});

test("timer-only massage is not empty", () => {
  const hass = hassWith([entry("select.b_mtimer", "massage_timer")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.massage.timer).toBe("select.b_mtimer");
  expect(bed.massage.buttons).toHaveLength(0);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("not empty when only climate select controls exist", () => {
  const hass = hassWith([entry("select.b_thermal_timer", "thermal_timer")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.climate.selects).toEqual(["select.b_thermal_timer"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("fan level renders in the climate section", () => {
  const hass = hassWith([entry("number.b_fan", "fan_level")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.climate.numbers).toEqual(["number.b_fan"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("bed presence is a dashboard state in utility", () => {
  const hass = hassWith([entry("binary_sensor.b_pres", "bed_presence")]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bedIsEmpty(bed)).toBe(false);
  expect(bed.utilityStates).toEqual(["binary_sensor.b_pres"]);
});

test("empty for unknown device", () => {
  const hass = hassWith([entry("cover.b_back", "back", "dev1")]);
  expect(bedIsEmpty(bedEntitiesForDevice(hass, "nope"))).toBe(true);
});

test("pairedChildDeviceIds returns sided children ordered by name", () => {
  const hass = hassWith([]);
  hass.devices = {
    parent: { id: "parent", name: "Master Bed" },
    right: { id: "right", name: "Master Bed Right", via_device_id: "parent" },
    left: { id: "left", name: "Master Bed Left", via_device_id: "parent" },
    other: { id: "other", name: "Unrelated" },
  };
  // Both sides, ordered Left before Right; unrelated devices excluded.
  expect(pairedChildDeviceIds(hass, "parent")).toEqual(["left", "right"]);
  // A single (non-parent) device has no children -> single-device rendering.
  expect(pairedChildDeviceIds(hass, "left")).toEqual([]);
  expect(pairedChildDeviceIds(hass, undefined)).toEqual([]);
});

test("resolvePairedParentId resolves a side device up to its parent", () => {
  const hass = hassWith([]);
  hass.devices = {
    parent: { id: "parent", name: "Master Bed" },
    left: { id: "left", name: "Master Bed Left", via_device_id: "parent" },
    right: { id: "right", name: "Master Bed Right", via_device_id: "parent" },
    single: { id: "single", name: "Guest Bed" },
    stale: { id: "stale", name: "Orphan", via_device_id: "ghost" },
  };
  // A side device resolves to the parent; the parent and a single device stay.
  expect(resolvePairedParentId(hass, "left")).toBe("parent");
  expect(resolvePairedParentId(hass, "parent")).toBe("parent");
  expect(resolvePairedParentId(hass, "single")).toBe("single");
  expect(resolvePairedParentId(hass, undefined)).toBeUndefined();
  // A stale via_device_id (parent gone from the registry) stays on the device.
  expect(resolvePairedParentId(hass, "stale")).toBe("stale");
});

test("native children order by their published side, whatever their names", () => {
  const hass = hassWith([
    entry("cover.left", "back", "left"),
    entry("cover.right", "back", "right"),
    entry("cover.both", "back", "parent"),
    entry("button.memory_left", "preset_memory_1", "left"),
  ]);
  hass.devices = {
    parent: { id: "parent", name: "Bed" },
    left: { id: "left", name_by_user: "Zed", parent_device_id: "parent" },
    right: { id: "right", name_by_user: "Amy", parent_device_id: "parent" },
  };
  for (const [id, bed_side] of [["cover.left", "left"], ["cover.right", "right"], ["cover.both", "both"]])
    hass.states[id] = { entity_id: id, state: "open", attributes: { bed_side }, last_changed: "", last_updated: "" };
  expect(pairedChildDeviceIds(hass, "parent")).toEqual(["left", "right"]);
  expect(resolvePairedParentId(hass, "left")).toBe("parent");
  for (const id of ["left", "right", "parent"]) {
    const bed = bedEntitiesForDevice(hass, id);
    expect(bed.motors[0]?.key).toBe("back");
    expect(bed.motors).toHaveLength(1);
  }
  expect(bedEntitiesForDevice(hass, "left").memory[0]?.goto).toBe("button.memory_left");
});

function pairedHass(entries: [string, string, string, BedSide][]): HomeAssistant {
  const hass = hassWith(entries.map(([id, key, device]) => entry(id, key, device)));
  hass.devices = {
    parent: { id: "parent", name: "Bed" },
    left: { id: "left", name: "Left", parent_device_id: "parent" },
    right: { id: "right", name: "Right", parent_device_id: "parent" },
  };
  for (const [id, , , bed_side] of entries)
    hass.states[id] = { entity_id: id, state: "unknown", attributes: { bed_side }, last_changed: "", last_updated: "" };
  return hass;
}

test("separate-address children keep side words that name the control", () => {
  const hass = pairedHass(["left", "right"].flatMap((side) => [
    [`binary_sensor.${side}_ble`, "ble_connection", side, side],
    [`button.${side}_inclined_left`, "simmons_inclined_left", side, side],
    [`button.${side}_inclined_right`, "simmons_inclined_right", side, side],
    [`cover.${side}_split_left`, "split_back_left", side, side],
    [`cover.${side}_split_right`, "split_back_right", side, side],
  ] as [string, string, string, BedSide][]));
  for (const side of ["left", "right"]) {
    const bed = bedEntitiesForDevice(hass, side);
    expect(bed.presets).toEqual([`button.${side}_inclined_left`, `button.${side}_inclined_right`]);
    expect(bed.motors.map((m) => [m.key, m.cover])).toEqual([
      ["split_back_left", `cover.${side}_split_left`],
      ["split_back_right", `cover.${side}_split_right`],
    ]);
  }
});

test("single-address children keep keys verbatim, side words included", () => {
  const hass = pairedHass(["left", "right"].flatMap((side) => [
    [`binary_sensor.${side}_ble`, "ble_connection", side, side],
    [`cover.${side}_back`, "back", side, side],
    [`button.${side}_inclined_left`, "simmons_inclined_left", side, side],
    [`button.${side}_inclined_right`, "simmons_inclined_right", side, side],
  ] as [string, string, string, BedSide][]));
  for (const side of ["left", "right"]) {
    const bed = bedEntitiesForDevice(hass, side);
    expect(bed.motors.map((m) => [m.key, m.cover])).toEqual([["back", `cover.${side}_back`]]);
    expect(bed.connectivity).toBe(`binary_sensor.${side}_ble`);
    expect([...bed.presets].sort()).toEqual([`button.${side}_inclined_left`, `button.${side}_inclined_right`]);
  }
});

test("AdjustableM5X4 exact bounded controls remain on their physical child", () => {
  const entries = ["left", "right"].flatMap((side) => [
    entry(`light.${side}_floor`, "under_bed_lights", side),
    entry(`number.${side}_level`, "starcode_abm5_4_light_level", side),
    entry(`select.${side}_timer`, "massage_timer", side),
    entry(`button.${side}_plus`, "starcode_abm5_4_light_plus", side),
    entry(`button.${side}_minus`, "starcode_abm5_4_light_minus", side),
    entry(`button.${side}_union`, "starcode_abm5_4_union_up", side),
    entry(`button.${side}_adopt`, "starcode_abm5_4_use_detected_profile", side),
    entry(`button.${side}_save_tv`, "catalog_save", side),
  ]);
  const hass = hassWith(entries);
  hass.devices = {
    parent: { id: "parent" },
    left: { id: "left", parent_device_id: "parent" },
    right: { id: "right", parent_device_id: "parent" },
  };
  for (const side of ["left", "right"]) {
    const bed = bedEntitiesForDevice(hass, side);
    expect(bed.lights.level).toBe(`number.${side}_level`);
    expect(bed.lights.buttons).toEqual([`button.${side}_plus`, `button.${side}_minus`]);
    expect(bed.massage.timer).toBe(`select.${side}_timer`);
    expect(bed.presetSaves).toEqual([`button.${side}_save_tv`]);
    expect(bed.utility).toEqual([`button.${side}_union`, `button.${side}_adopt`]);
    expect(bed.motors).toEqual([]);
    expect(bedIsEmpty(bed)).toBe(false);
  }
  expect(bedIsEmpty(bedEntitiesForDevice(hass, "parent"))).toBe(true);
});


test("each physical child's floor light stays in its own lighting section", () => {
  // StarCode ABM5-4 native on and off frames: one on/off light per child.
  const hass = hassWith([
    entry("light.left_floor", "under_bed_lights", "left"),
    entry("light.right_floor", "under_bed_lights", "right"),
  ]);
  const left = bedEntitiesForDevice(hass, "left");
  expect(left.lights.light).toBe("light.left_floor");
  expect(left.lights.buttons ?? []).toEqual([]);
  expect(left.lights.toggle).toBeUndefined();
  expect(left.utility).toEqual([]);
  const right = bedEntitiesForDevice(hass, "right");
  expect(right.lights.light).toBe("light.right_floor");
  expect(right.utility).toEqual([]);
  expect(bedIsEmpty(left)).toBe(false);
});

test("Limoss Remote literal channels and local slots seven/eight are visible", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("cover.channel1", "limoss_remote_motor_1"),
    entry("cover.channel2", "limoss_remote_motor_2"),
    entry("button.app_light", "remote_action"),
    entry("button.memory7", "preset_memory_7"),
    entry("button.save7", "program_memory_7"),
    entry("button.memory8", "preset_memory_8"),
    entry("button.save8", "program_memory_8"),
    entry("sensor.raw1", "limoss_remote_motor_1_position_raw"),
  ]), "dev1");
  expect(bed.motors.map((motor) => motor.key)).toEqual([
    "limoss_remote_motor_1", "limoss_remote_motor_2",
  ]);
  expect(bed.motors.every((motor) => motor.position === undefined)).toBe(true);
  expect(bed.memory).toEqual([
    { slot: 7, goto: "button.memory7", save: "button.save7" },
    { slot: 8, goto: "button.memory8", save: "button.save8" },
  ]);
  expect(bed.utility).toContain("button.app_light");
});

test("Remacro split screen buckets its side selector and light save", () => {
  const hass = hassWith([
    entry("cover.bed_head", "head"),
    entry("cover.bed_feet", "feet"),
    entry("cover.bed_all", "all_motors"),
    entry("select.bed_side", "remacro_control_side"),
    entry("number.bed_light_level", "light_level"),
    entry("button.bed_light_save", "remacro_led_brightness_save"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");

  expect(bed.controlSide).toBe("select.bed_side");
  expect(bed.motors.map((m) => m.key)).toEqual(["head", "feet", "all_motors"]);
  expect(bed.lights.level).toBe("number.bed_light_level");
  expect(bed.lights.buttons).toEqual(["button.bed_light_save"]);
  expect(bedIsEmpty({ ...bed, motors: [], lights: {} })).toBe(false);
});

test("AdjustableM5X5 exposes palette, brightness, distinct cycle/mode and named saves", () => {
  const hass = hassWith([
    entry("cover.union", "starcode_union"),
    entry("number.brightness", "starcode_brightness"),
    entry("select.palette", "starcode_color"),
    entry("button.cycle", "starcode_light_cycle"),
    entry("button.mode", "starcode_light_mode"),
    entry("button.save_tv", "catalog_save"),
    entry("button.save_zg", "catalog_save"),
    entry("button.save_lounge", "catalog_save"),
    entry("button.reset", "starcode_reset"),
    entry("button.query", "starcode_query"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors.map((m) => m.key)).toEqual(["starcode_union"]);
  expect(bed.lights.level).toBe("number.brightness");
  expect(bed.lights.mood?.selects).toEqual(["select.palette"]);
  expect(bed.lights.cycle).toBe("button.cycle");
  expect(bed.presetSaves).toEqual(["button.save_lounge", "button.save_tv", "button.save_zg"]);
  expect(bed.utility).toEqual(["button.mode", "button.reset", "button.query"]);
});

test("Cool Base app-labelled controls land in massage and utility sections", () => {
  const hass = hassWith([
    entry("button.cb_left_fan", "coolbase_left_fan"),
    entry("button.cb_right_fan", "coolbase_right_fan"),
    entry("button.cb_fan_sync", "coolbase_fan_sync"),
    entry("button.cb_head", "coolbase_head_massage"),
    entry("button.cb_foot", "coolbase_foot_massage"),
    entry("button.cb_mode", "coolbase_massage_mode"),
    entry("button.cb_star", "coolbase_star"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.massage.buttons).toEqual(["button.cb_head", "button.cb_foot", "button.cb_mode"]);
  expect(bed.utility).toEqual(["button.cb_left_fan", "button.cb_right_fan", "button.cb_fan_sync", "button.cb_star"]);
  expect(bed.memory).toEqual([]);
});

test("MaxCoil Una / Dynasty Bases controls land in motor, massage and utility sections", () => {
  const hass = hassWith([
    entry("cover.back", "back"),
    entry("cover.feet", "feet"),
    entry("cover.waist", "waist"),
    entry("cover.lumbar", "lumbar"),
    entry("number.head", "massage_head_intensity"),
    entry("number.foot", "massage_foot_intensity"),
    entry("number.wave", "massage_wave_intensity"),
    entry("select.timer", "massage_timer"),
    entry("button.start", "ore_comfort_massage_start"),
    entry("button.save_flat", "catalog_save"),
    entry("button.save_zg", "catalog_save"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors.map((m) => m.key)).toEqual(["back", "feet", "lumbar", "waist"]);
  expect(bed.massage.numbers).toEqual(["number.head", "number.foot", "number.wave"]);
  expect(bed.massage.timer).toBe("select.timer");
  expect(bed.massage.buttons).toEqual(["button.start"]);
  expect(bed.presetSaves).toEqual(["button.save_flat", "button.save_zg"]);
  expect(bed.utility).toEqual([]);
  expect(bed.memory).toEqual([]);
});

test("Restonic BT remote B maps its combined cover, light and ZZZ button", () => {
  const hass = hassWith([
    entry("cover.r_back", "head"),
    entry("cover.r_legs", "feet"),
    entry("cover.r_both", "back_legs"),
    entry("button.r_flat", "preset_flat"),
    entry("button.r_zero_g", "preset_zero_g"),
    entry("button.r_light", "toggle_light"),
    entry("button.r_zzz", "restonic_zzz"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors.map((m) => m.key)).toEqual(["back_legs", "head", "feet"]);
  expect(bed.presets).toEqual(["button.r_flat", "button.r_zero_g"]);
  expect(bed.lights.toggle).toBe("button.r_light");
  expect(bed.utility).toEqual(["button.r_zzz"]);
  expect(bed.memory).toEqual([]);
});

test("SIMMONS inclined controls join presets and diagnostic alarm refresh stays hidden", () => {
  const hass = hassWith([
    entry("button.s_flat", "preset_flat"),
    entry("button.s_right", "simmons_inclined_right"),
    entry("button.s_left", "simmons_inclined_left"),
    entry("button.s_middle", "simmons_inclined_middle"),
    entry("button.s_alarms", "simmons_refresh_alarms"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.presets).toEqual(["button.s_flat", "button.s_left", "button.s_middle", "button.s_right"]);
  expect(bed.utility).toEqual([]);
});

test("Svane lamp intensity is exposed with its under-bed-light switch", () => {
  const hass = hassWith([
    entry("switch.svane_lamp", "under_bed_lights"),
    entry("number.svane_intensity", "light_level"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.lights.switch).toBe("switch.svane_lamp");
  expect(bed.lights.level).toBe("number.svane_intensity");
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Sleep Smart pump taps land in utility and its pressure with firmness", () => {
  const hass = hassWith([
    entry("button.p_inflate", "logicdata_air_pump_inflate"),
    entry("button.p_save", "logicdata_air_pump_save_memory"),
    entry("sensor.p_pressure", "logicdata_air_pump_pressure"),
    entry("button.b_query", "logicdata_app_query_massage"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.utility).toEqual(["button.p_inflate"]);
  expect(bed.presetSaves).toEqual(["button.p_save"]);
  expect(bed.firmness).toEqual(["sensor.p_pressure"]);
  expect(bed.massage.buttons).toEqual(["button.b_query"]);
  expect(bed.memory).toEqual([]);
});

test("Adjustable Lumbar waves join massage; preset saves join presets, the query utility", () => {
  const hass = hassWith([
    entry("button.l_wave", "adjustable_lumbar_wave_1"),
    entry("button.l_on", "adjustable_lumbar_massage_on"),
    entry("button.l_save", "catalog_save"),
    entry("button.l_check", "adjustable_lumbar_check_massage"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.massage.buttons).toEqual(["button.l_wave", "button.l_on"]);
  expect(bed.presetSaves).toEqual(["button.l_save"]);
  expect(bed.utility).toEqual(["button.l_check"]);
  expect(bed.memory).toEqual([]);
});

test("Richmat MH app-labelled buttons, sliders and selectors land in their sections", () => {
  const hass = hassWith([
    entry("cover.back", "back"),
    entry("button.flat", "preset_flat"),
    entry("button.read", "catalog_preset"),
    entry("button.relax", "catalog_preset"),
    entry("button.wave", "catalog_massage"),
    entry("button.save_read", "catalog_save"),
    entry("button.reset", "catalog_action"),
    entry("button.lock", "richmat_mh_toggle_smart_set_lock"),
    entry("binary_sensor.lock", "richmat_mh_smart_set_lock"),
    entry("number.head", "richmat_mh_head_massage_intensity"),
    entry("number.back_angle", "richmat_mh_back_angle"),
    entry("number.timer", "richmat_mh_light_timer_minutes"),
    entry("select.mode", "richmat_mh_motor_mode"),
    entry("select.snore", "richmat_mh_snore"),
    entry("select.waist", "richmat_mh_waist_mode"),
    entry("select.waist_left_heat", "richmat_mh_waist_left_heat"),
    entry("light.led", "light"),
  ]);
  // These controls exist only once the bed reports its model's pages.
  publish(hass, "number.head", { card_section: "massage" });
  publish(hass, "number.back_angle", { card_section: "motors", card_motor: "back" });
  publish(hass, "select.mode", { card_section: "utility" });
  publish(hass, "select.waist", { card_section: "massage" });
  publish(hass, "select.waist_left_heat", { card_section: "massage" });
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.presets).toEqual(["button.flat", "button.read", "button.relax"]);
  expect(bed.massage.buttons).toEqual(["button.wave"]);
  expect(bed.massage.numbers).toEqual(["number.head"]);
  expect(bed.massage.selects).toEqual(["select.waist", "select.waist_left_heat"]);
  expect(bed.utilitySelects).toEqual(["select.mode", "select.snore"]);
  expect(bed.lights.timerMinutes).toBe("number.timer");
  expect(bed.lights.light).toBe("light.led");
  // Utility tiles press buttons; sliders, selectors and state stay as HA
  // entities. A preset save sits with the presets.
  expect(bed.presetSaves).toEqual(["button.save_read"]);
  expect(bed.utility).toEqual(["button.reset", "button.lock"]);
  expect(bed.motors.find((m) => m.key === "back")?.position).toBe("number.back_angle");
});

test("Richmat MH VER1 angle targets join their motors and the LED timeout is lighting", () => {
  const hass = hassWith([
    entry("cover.back", "back"),
    entry("cover.feet", "feet"),
    entry("cover.pillow", "pillow"),
    entry("number.back_angle", "richmat_mh_back_angle"),
    entry("number.foot_angle", "richmat_mh_foot_angle"),
    entry("number.pillow_angle", "richmat_mh_pillow_angle"),
    entry("number.led_timer", "richmat_mh_light_timer"),
  ]);
  // VER1 reports these angle targets once connected.
  publish(hass, "number.back_angle", { card_section: "motors", card_motor: "back" });
  publish(hass, "number.foot_angle", { card_section: "motors", card_motor: "feet" });
  publish(hass, "number.pillow_angle", { card_section: "motors", card_motor: "pillow" });
  const bed = bedEntitiesForDevice(hass, "dev1");
  const position = Object.fromEntries(bed.motors.map((m) => [m.key, m.position]));
  expect(position).toEqual({
    back: "number.back_angle",
    feet: "number.foot_angle",
    pillow: "number.pillow_angle",
  });
  expect(bed.motors.every((m) => m.cover)).toBe(true);
  expect(bed.lights.timer).toBe("number.led_timer");
});

test("Okin app Home joins presets and Heal Every Night settings are utility switches", () => {
  const hass = hassWith([
    entry("cover.seat_back", "back"),
    entry("button.seat_home", "okin_app_home"),
    entry("button.seat_memory_1", "preset_memory_1"),
    entry("button.seat_save_1", "program_memory_1"),
    entry("switch.heal_install", "okin_app_installation"),
    entry("switch.heal_act_1", "okin_app_actuator_1"),
    entry("switch.heal_act_2", "okin_app_actuator_2"),
    entry("number.heal_wave", "massage_wave_intensity"),
    entry("select.heal_timer", "massage_timer"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.presets).toEqual(["button.seat_home"]);
  expect(bed.utilitySwitches).toEqual(["switch.heal_install", "switch.heal_act_1", "switch.heal_act_2"]);
  expect(bed.massage.numbers).toEqual(["number.heal_wave"]);
  expect(bed.massage.timer).toBe("select.heal_timer");
  expect(bed.utility).toEqual([]);
});

test("Sleeptracker local controls appear in their existing card sections", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.hz", "sleeptracker_massage_28hz"),
    entry("button.wave", "sleeptracker_wave_start"),
    entry("select.hz", "sleeptracker_wave_frequency"),
    entry("select.head_level", "sleeptracker_massage_head_level"),
    entry("select.pattern", "sleeptracker_massage_pattern_option"),
    entry("number.minutes", "sleeptracker_wave_minutes"),
    entry("select.heat", "sleeptracker_left_mode"),
    entry("select.curve", "sleeptracker_left_curve"),
    entry("number.level", "sleeptracker_right_level"),
    entry("button.light", "sleeptracker_light_toggle"),
    entry("binary_sensor.light", "sleeptracker_light_on"),
    entry("binary_sensor.wind_down", "sleeptracker_wind_down_running"),
    entry("button.refresh", "sleeptracker_refresh"),
  ]), "dev1");
  expect(bed.massage.buttons).toEqual(["button.hz", "button.wave"]);
  expect(bed.massage.selects).toEqual(["select.hz", "select.head_level", "select.pattern"]);
  expect(bed.massage.numbers).toEqual(["number.minutes"]);
  expect(bed.massage.states).toEqual(["binary_sensor.wind_down"]);
  expect(bed.climate.selects).toEqual(["select.heat", "select.curve"]);
  expect(bed.climate.numbers).toEqual(["number.level"]);
  expect(bed.lights.toggle).toBe("button.light");
  expect(bed.lights.state).toBe("binary_sensor.light");
  expect(bed.utility).toEqual([]);
});

test("a Sleeptracker reported-state-only registry surface is not empty", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("binary_sensor.wind_down", "sleeptracker_wind_down_running"),
  ]), "dev1");
  expect(bed.massage.states).toEqual(["binary_sensor.wind_down"]);
  expect(bedIsEmpty(bed)).toBe(false);
  expect(bedIsEmpty(bedEntitiesForDevice(hassWith([]), "dev1"))).toBe(true);
});

test("explicit app timer state and opaque MX Memory 1 keep their own card buckets", () => {
  const hass = hassWith([
    entry("sensor.app_timer", "app_timer_status"),
    entry("button.mx_memory1", "remote_action"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.massage.timer).toBe("sensor.app_timer");
  expect(bed.utility).toContain("button.mx_memory1");
  expect(bed.presets).toEqual([]);
});

test("flat cover and combined-button holds project native ownership and direction-specific fallback", () => {
  const hass = hassWith([
    entry("cover.left_back", "back", "left-child"),
    entry("button.pair_up", "back_up", "pair"),
    entry("button.pair_down", "back_down", "pair"),
  ]);
  hass.states["cover.left_back"] = {
    entity_id: "cover.left_back", state: "open", last_changed: "", last_updated: "",
    attributes: { held_control_up: "head_up", held_control_down: "head_down", held_stop_scope: "side", hold_start_delay_ms: 0, hold_release_delay_ms: 300 },
  };
  hass.states["button.pair_down"] = {
    entity_id: "button.pair_down", state: "unknown", last_changed: "", last_updated: "",
    attributes: { held_control: "head_down", hold_start_delay_ms: 0, hold_release_delay_ms: 0 },
  };
  const left = bedEntitiesForDevice(hass, "left-child").motors[0];
  expect(left.deviceId).toBe("left-child");
  expect(left.heldControls).toEqual({
    up: { control: "head_up", startDelayMs: 0, releaseDelayMs: 300 },
    down: { control: "head_down", startDelayMs: 0, releaseDelayMs: 300 },
  });
  const both = bedEntitiesForDevice(hass, "pair").motors[0];
  expect(both.up).toBe("button.pair_up");
  expect(both.heldControls?.up).toBeUndefined();
  expect(both.heldControls?.down?.control).toBe("head_down");
  expect(both.deviceId).toBe("pair");
});

test("Comfort Enhancements keeps Quiet sleep in presets and app massage clicks in massage", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.quiet", "comfort_enhancements_quiet_sleep"),
    entry("button.head_cycle", "comfort_enhancements_head_cycle"),
    entry("button.foot_cycle", "comfort_enhancements_foot_cycle"),
    entry("select.timer", "massage_timer"),
    entry("cover.lift", "bed_height"),
  ]), "dev1");
  expect(bed.presets).toEqual(["button.quiet"]);
  expect(bed.massage.buttons).toEqual(["button.head_cycle", "button.foot_cycle"]);
  expect(bed.massage.timer).toBe("select.timer");
  expect(bed.motors[0].key).toBe("bed_height");
});

test("Eshine named saves and literal massage controls join their card sections", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.save", "catalog_save"),
    entry("button.strength", "eshine_massage_head_strength"),
    entry("select.timer", "massage_timer"),
    entry("button.mode", "massage_mode_step"),
    entry("button.light", "toggle_light"),
    entry("cover.pillow", "pillow"),
  ]), "dev1");
  expect(bed.presetSaves).toEqual(["button.save"]);
  expect(bed.utility).toEqual([]);
  expect(bed.massage.buttons).toEqual(["button.strength", "button.mode"]);
  expect(bed.massage.timer).toBe("select.timer");
  expect(bed.lights.toggle).toBe("button.light");
  expect(bed.motors.map((motor) => motor.key)).toEqual(["pillow"]);
});

test("Glideaway exposes its reported massage timer and keeps diagnostic alarm refresh hidden", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("sensor.motion_timer", "glideaway_motion_massage_timer"),
    entry("button.motion_alarm", "glideaway_motion_query_alarm"),
    entry("cover.motion_tilt", "tilt"),
    entry("cover.motion_height", "bed_height"),
  ]), "dev1");
  expect(bed.massage.timer).toBe("sensor.motion_timer");
  expect(bed.utility).toEqual([]);
  expect(bed.motors.map(m => m.key)).toEqual(["tilt", "bed_height"]);
});

test("ISleep controls retain each pattern and keep enrollment outside the everyday card", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.all_up", "all_motors_up"),
    entry("button.all_down", "all_motors_down"),
    entry("button.pattern_1", "isleep_pattern"),
    entry("button.pattern_cancel", "isleep_pattern"),
    entry("button.enroll", "isleep_enroll"),
  ]), "dev1");
  expect(bed.utility).toEqual([]);
  expect(bed.motors.find((m) => m.key === "all_motors"))
    .toMatchObject({ up: "button.all_up", down: "button.all_down" });
  expect(bed.massage.buttons).toEqual(["button.pattern_1", "button.pattern_cancel"]);
});

test("BedSense app actions retain distinct entities and app indicators", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("cover.bed_hip", "bedsense_hip"),
    entry("select.bed_light_timer", "light_timer"),
    entry("button.bed_head_up", "catalog_massage"),
    entry("select.bed_timer", "massage_timer"),
    entry("button.bed_cycle", "catalog_action"),
    entry("button.bed_clear", "catalog_action"),
    entry("sensor.bed_steps", "bedsense_foot_steps"),
  ]), "dev1");
  expect(bed.motors[0].cover).toBe("cover.bed_hip");
  expect(bed.lights.timer).toBe("select.bed_light_timer");
  expect(bed.massage.buttons).toEqual(["button.bed_head_up"]);
  expect(bed.massage.states).toEqual(["sensor.bed_steps"]);
  expect(bed.massage.timer).toBe("select.bed_timer");
  expect(bed.utility).toEqual(["button.bed_cycle", "button.bed_clear"]);
});


test("AdjustaMattress model-gated controls and neutral reported fields stay visible", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.light", "adjustamattress_underbed_lighting"),
    entry("button.head_step", "adjustamattress_head_strength_add"),
    entry("select.timer", "massage_timer"),
    entry("button.m1", "adjustamattress_m1"),
    entry("switch.sleep", "adjustamattress_sleep"),
    entry("switch.alarm", "adjustamattress_alarm"),
    entry("number.hour", "adjustamattress_alarm_draft_hour"),
    entry("sensor.head", "adjustamattress_head_intensity"),
  ]), "dev1");
  expect(bed.lights.buttons).toEqual(["button.light"]);
  expect(bed.massage.buttons).toEqual(["button.head_step"]);
  expect(bed.massage.timer).toBe("select.timer");
  expect(bed.massage.states).toEqual(["sensor.head"]);
  expect(bed.presets).toEqual(["button.m1"]);
  // Sleep mode and the alarm are utility switches.
  expect(bed.utilitySwitches).toEqual(["switch.sleep", "switch.alarm"]);
  expect(bed.utility).toEqual([]);
  expect(bed.utilityNumbers).toEqual(["number.hour"]);
});

test("BF and Cherish expose their exact app controls in the native card", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("number.cherish_intensity", "bf_cherish_intensity"),
    entry("number.cherish_wave", "bf_cherish_wave"),
    entry("select.cherish_timer", "massage_timer"),
    entry("button.bf_query", "bf_query_alarm"),
    entry("button.cherish_both_up", "bf_cherish_both_up"),
    entry("button.cherish_both_down", "bf_cherish_both_down"),
  ]), "dev1");
  expect(bed.massage.numbers).toEqual(["number.cherish_intensity", "number.cherish_wave"]);
  expect(bed.massage.timer).toBe("select.cherish_timer");
  expect(bed.utility).toEqual([]);
  expect(bed.motors.map((motor) => [motor.key, motor.up, motor.down])).toEqual([
    ["back_legs", "button.cherish_both_up", "button.cherish_both_down"],
  ]);
});

test("App catalog saves sit with the presets and extras in the utility section", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("button.casper_save_tv", "catalog_save"),
    entry("button.casper_fan", "catalog_action"),
    entry("button.casper_head_up", "head_up"),
    entry("button.casper_sleep_aid", "catalog_preset"),
  ]), "dev1");
  expect(bed.presetSaves).toEqual(["button.casper_save_tv"]);
  expect(bed.presets).toEqual(["button.casper_sleep_aid"]);
  expect(bed.motors.map((motor) => [motor.key, motor.up])).toEqual([["head", "button.casper_head_up"]]);
  expect(bed.utility).toEqual(["button.casper_fan"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Keyboard activation of an app-only motor without a release button presses it", async () => {
  // TEMPUR AU D1/E1 lumbar: an app action on a motor the bed declares no cover for.
  const calls: unknown[][] = [];
  const hass = hassWith([entry("button.lumbar_up", "lumbar_up"), entry("cover.back", "back")]);
  hass.callService = async (...args: unknown[]) => { calls.push(args); };
  hass.states["button.lumbar_up"] = {
    entity_id: "button.lumbar_up", state: "unknown", last_changed: "", last_updated: "",
    attributes: {
      card_section: "motors", card_role: "up", card_motor: "lumbar", timed_move: false,
      held_control: "lumbarup", hold_start_delay_ms: 0, hold_release_delay_ms: 400,
    },
  };
  const lumbar = bedEntitiesForDevice(hass, "dev1").motors.find((m) => m.key === "lumbar")!;
  expect(lumbar.heldControls?.up?.control).toBe("lumbarup");
  expect(lumbar.timedMove).toBeUndefined();
  activateWithoutPointer(hass, lumbar, "up");
  await Promise.resolve();
  expect(calls).toEqual([["button", "press", { entity_id: "button.lumbar_up" }]]);
});

test("A held app motor button releases through its own button and is never timed", () => {
  const hass = hassWith([
    entry("button.lumbar_up", "lumbar_up"),
    entry("button.release", "goodvibe_release"),
  ]);
  hass.states["button.lumbar_up"] = {
    entity_id: "button.lumbar_up", state: "unknown", last_changed: "", last_updated: "",
    attributes: {
      card_section: "motors", card_role: "up", card_motor: "lumbar",
      held_control: "goodvibe_lumbar_up", hold_start_delay_ms: 0, hold_release_delay_ms: 0,
      hold_release_button_key: "goodvibe_release",
    },
  };
  const [lumbar] = bedEntitiesForDevice(hass, "dev1").motors;
  expect(lumbar.up).toBe("button.lumbar_up");
  expect(lumbar.releaseButton).toBe("button.release");
  expect(lumbar.heldControls?.up?.control).toBe("goodvibe_lumbar_up");
  expect(lumbar.timedMove).toBeUndefined();
});

test("HJBed gestures release through their same-side cancellation button", () => {
  const hass = hassWith([
    entry("button.memory", "catalog_preset", "right"),
    entry("button.release", "hjbed_release", "right"),
    entry("button.other_release", "hjbed_release", "left"),
  ]);
  hass.states["button.memory"] = {
    entity_id: "button.memory", state: "unknown", last_changed: "", last_updated: "",
    attributes: { bed_side: "right", held_control: "hjbed_memory_position1",
      hold_start_delay_ms: 0, hold_release_delay_ms: 0, hold_release_button_key: "hjbed_release" },
  };
  expect(heldButtonMotor(hass, "button.memory")?.releaseButton).toBe("button.release");
  delete hass.entities["button.release"];
  expect(heldButtonMotor(hass, "button.memory")).toBeUndefined();
});

test("SleepEase exposes held motors, massage, lights, sensors and the local child gate", () => {
  const hass = hassWith([
    entry("cover.head", "head"),
    entry("button.flat", "preset_flat"),
    entry("button.massage", "catalog_massage"),
    entry("button.light", "catalog_light"),
    entry("button.refresh", "catalog_action"),
    entry("sensor.hr", "heart_rate_left"),
    entry("sensor.mode", "doublesleep_massage_mode"),
    entry("sensor.light", "doublesleep_light"),
    entry("switch.child", "doublesleep_child_lock"),
  ]);
  hass.states["cover.head"] = {
    entity_id: "cover.head", state: "open", last_changed: "", last_updated: "",
    attributes: { held_control_up: "doublesleep_2", held_control_down: "doublesleep_3",
                  held_stop_scope: "side",
                  hold_start_delay_ms: 0, hold_release_delay_ms: 0 },
  };
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors[0].heldControls?.up.control).toBe("doublesleep_2");
  expect(bed.motors[0].coverStopScope).toBe("side");
  expect(bed.presets).toEqual(["button.flat"]);
  expect(bed.massage.buttons).toEqual(["button.massage"]);
  expect(bed.massage.states).toEqual(["sensor.mode"]);
  expect(bed.lights.buttons).toEqual(["button.light"]);
  expect(bed.lights.states).toEqual(["sensor.light"]);
  expect(bed.utility).toEqual(["button.refresh"]);
  expect(bed.utilitySwitches).toEqual(["switch.child"]);
  expect(bed.utilityStates).toEqual(["sensor.hr"]);
});

test("Good Vibe Sleep exposes app controls, side selection and independent sleep state", () => {
  const hass = hassWith([
    entry("button.app_action", "catalog_action"),
    entry("button.monitor", "catalog_action"),
    entry("select.side", "goodvibe_side"),
    entry("select.light_duration", "light_timer"),
    entry("select.countdown", "massage_timer"),
    entry("number.snore", "goodvibe_snore_count"),
    entry("sensor.status", "goodvibe_status"),
    entry("sensor.live", "heart_rate_left"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.utility).toEqual(["button.app_action", "button.monitor"]);
  // The status sensor is hidden diagnostics.
  expect(bed.utilityStates).toEqual(["sensor.live"]);
  expect(bed.controlSide).toBe("select.side");
  // The shared light and massage timers sit with the light and the massage.
  expect(bed.utilitySelects).toBeUndefined();
  expect(bed.lights.timer).toBe("select.light_duration");
  expect(bed.massage.timer).toBe("select.countdown");
  expect(bed.utilityNumbers).toEqual(["number.snore"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("Classic Richmat app presets, selectors and state reach the card", () => {
  const hass = hassWith([
    entry("button.lounge", "catalog_preset"),
    entry("button.release", "richmat_classic_release"),
    entry("select.mode", "richmat_classic_mode"),
    entry("select.hold", "richmat_classic_hold"),
    entry("sensor.status", "richmat_classic_status"),
  ]);
  // The app's selectors appear once its session starts.
  publish(hass, "select.mode", { card_section: "utility" });
  publish(hass, "select.hold", { card_section: "utility" });
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.presets).toEqual(["button.lounge"]);
  // The release button is hidden: the held control finds it.
  expect(bed.utility).toEqual([]);
  expect(bed.utilitySelects).toEqual(["select.mode", "select.hold"]);
  expect(bed.utilityStates).toEqual(["sensor.status"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("RUF and Richmat app mattress, alarm and sleep receiver entities reach the card", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("select.pressure", "ruf_richmat_mattress_left_pressure"),
    entry("select.heat", "ruf_richmat_mattress_right_heat_level"),
    entry("select.sleep_mode", "ruf_richmat_sleep_mode"),
    entry("switch.intervention", "ruf_richmat_sleep_left_intervention"),
    entry("sensor.alarm", "ruf_richmat_mattress_left_alarm"),
    entry("sensor.calendar", "ruf_richmat_calendar_alarms"),
    entry("sensor.heart_rate", "heart_rate_right"),
  ]), "dev1");
  expect(bed.massage.selects).toEqual(["select.pressure", "select.heat"]);
  expect(bed.utilitySelects).toEqual(["select.sleep_mode"]);
  expect(bed.utilitySwitches).toEqual(["switch.intervention"]);
  expect(bed.utilityStates).toEqual(["sensor.alarm", "sensor.calendar", "sensor.heart_rate"]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("eShine product actions and feedback appear on the card and retain side routing", () => {
  const hass = hassWith([
    entry("button.chord", "catalog_action", "left"),
    entry("button.strength", "eshine_okin_massage_head_strength", "left"),
    entry("sensor.massage", "eshine_okin_massage", "left"),
    entry("sensor.alarm", "eshine_okin_alarm", "left"),
    entry("button.other", "eshine_okin_query_state", "right"),
  ]);
  const bed = bedEntitiesForDevice(hass, "left");
  expect(bed.utility).toEqual(["button.chord"]);
  expect(bed.utilityStates).toEqual(["sensor.alarm"]);
  expect(bed.massage.buttons).toEqual(["button.strength"]);
  expect(bed.massage.states).toEqual(["sensor.massage"]);
  expect(bedEntitiesForDevice(hass, "right").utility).toEqual(["button.other"]);
});


test("eShine motor hold metadata uses one bounded controller stream per physical side", () => {
  const hass = hassWith([
    entry("cover.left_head", "head", "left"),
    entry("cover.left_feet", "feet", "left"),
    entry("cover.left_pillow", "pillow", "left"),
    entry("cover.right_head", "head", "right"),
  ]);
  for (const axis of ["head", "feet", "pillow"]) {
    const id = `cover.left_${axis}`;
    hass.states[id] = {
      entity_id: id, state: "open", last_changed: "", last_updated: "",
      attributes: {
        held_control_up: `${axis}_up`, held_control_down: `${axis}_down`,
        held_stop_scope: "motor", hold_start_delay_ms: 0, hold_release_delay_ms: 0,
      },
    };
  }
  const bed = bedEntitiesForDevice(hass, "left");
  expect(bed.motors).toHaveLength(3);
  for (const motor of bed.motors) {
    expect(motor.deviceId).toBe("left");
    expect(motor.heldControls).toEqual({
      up: { control: `${motor.key}_up`, startDelayMs: 0, releaseDelayMs: 0 },
      down: { control: `${motor.key}_down`, startDelayMs: 0, releaseDelayMs: 0 },
    });
  }
  expect(bedEntitiesForDevice(hass, "right").motors[0].heldControls).toBeUndefined();
});


test("MotoMotion controls retain device ownership and held metadata", () => {
  const hass = hassWith([
    entry("button.mm_head", "catalog_action", "chair"),
    entry("sensor.mm_state", "motomotion_status", "chair"),
    entry("number.mm_volume", "motomotion_volume", "chair"),
    entry("select.mm_mode", "motomotion_music_mode", "chair"),
    entry("button.other", "catalog_action", "other"),
  ]);
  hass.states["button.mm_head"] = {
    entity_id: "button.mm_head", state: "unknown", last_changed: "", last_updated: "",
    attributes: { held_control: "motomotion_headrest_up", hold_start_delay_ms: 0, hold_release_delay_ms: 0 },
  };
  const chair = bedEntitiesForDevice(hass, "chair");
  expect(chair.utility).toEqual(["button.mm_head"]);
  // The music volume is the audio row's slider; the sound mode stays a setting.
  expect(chair.audio.volume).toBe("number.mm_volume");
  expect(chair.utilityNumbers ?? []).toEqual([]);
  expect(chair.utilitySelects).toEqual(["select.mm_mode"]);
  // The status sensor is hidden diagnostics.
  expect(chair.utilityStates ?? []).toEqual([]);
  expect(heldButtonMotor(hass, chair.utility[0])?.heldControl?.control).toBe("motomotion_headrest_up");
});


test("MotoMotion Home hold resolves its source-specific release on the same device", () => {
  const hass = hassWith([
    entry("button.mm_home", "catalog_preset", "chair"),
    entry("button.other_release", "motomotion_release", "other"),
    entry("button.mm_release", "motomotion_release", "chair"),
  ]);
  hass.states["button.mm_home"] = {
    entity_id: "button.mm_home", state: "unknown", last_changed: "", last_updated: "",
    attributes: { held_control: "motomotion_home", hold_start_delay_ms: 0, hold_release_delay_ms: 0, hold_release_button_key: "motomotion_release" },
  };
  const control = heldButtonMotor(hass, "button.mm_home");
  expect(control?.heldControl).toEqual({ control: "motomotion_home", startDelayMs: 0, releaseDelayMs: 0 });
  expect(control?.releaseButton).toBe("button.mm_release");
  delete hass.entities["button.mm_release"];
  expect(heldButtonMotor(hass, "button.mm_home")).toBeUndefined();
});

test("Hush product actions remain scoped to their physical device", () => {
  const hass = hassWith([
    entry("button.hush_sleep_aid", "catalog_preset", "bed"),
    entry("button.other_sleep_aid", "catalog_preset", "other"),
  ]);
  expect(bedEntitiesForDevice(hass, "bed").presets).toEqual(["button.hush_sleep_aid"]);
});

test("KomfyD/ComfyDS source labels keep motor leases separate from H/F steps", () => {
  const hass = hassWith([
    entry("cover.app_head", "comfy_head"),
    entry("button.app_h", "comfy_h_increase"),
    entry("button.app_zero", "comfy_zero"),
    entry("select.app_timer", "comfy_timer_selection"),
  ]);
  hass.states["cover.app_head"] = {
    entity_id: "cover.app_head", state: "unknown", last_changed: "", last_updated: "",
    attributes: { hold_lease_mode: "latched", hold_lease_motor: "back", bed_side: "right" },
  };
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect(bed.motors[0].holdLease).toEqual({ deviceId: "dev1", motor: "back", side: "right" });
  expect(bed.presets).toContain("button.app_zero");
  expect(bed.utility).toContain("button.app_h");
  expect(bed.utilitySelects).toContain("select.app_timer");
  expect(bed.massage.buttons).toEqual([]);
});

test("accessory light switches sit beside the floor light instead of replacing it", () => {
  const bed = bedEntitiesForDevice(hassWith([
    entry("light.base", "under_bed_lights"),
    entry("switch.cup", "smart_comfort_cup"),
    entry("switch.read", "smart_comfort_read"),
  ]), "dev1");
  expect(bed.lights.light).toBe("light.base");
  expect(bed.lights.switch).toBeUndefined();
  expect(bed.lights.switches).toEqual(["switch.cup", "switch.read"]);
});

test("a second entity in a single-slot role is shown, never dropped", () => {
  // Linx publishes a massage timer button and a remaining-time sensor, and
  // OKIN Smart Sleep P2 a timer select and a timer button, all as the timer.
  const hass = hassWith([
    entry("button.linx_timer", "linx_massage_timer"),
    entry("sensor.linx_minutes", "linx_massage_minutes"),
    entry("button.floor_hold", "vmatbasic_floor_hold"),
    entry("button.floor_toggle", "vmatbasic_floor_toggle"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  const timers = [bed.massage.timer, ...bed.massage.buttons, ...(bed.massage.states ?? [])];
  expect(timers.sort()).toEqual(["button.linx_timer", "sensor.linx_minutes"]);
  const toggles = [bed.lights.toggle, ...(bed.lights.buttons ?? [])];
  expect(toggles.sort()).toEqual(["button.floor_hold", "button.floor_toggle"]);
});

test("a combined pane names a bed-specific motor after a side's cover", () => {
  const hass = hassWith([
    entry("button.pair_lumbar_up", "ultramatic_lumbar_up", "pair"),
    entry("cover.left_lumbar", "ultramatic_lumbar", "left"),
  ]);
  const both = bedEntitiesForDevice(hass, "pair");
  const left = bedEntitiesForDevice(hass, "left");
  const key = left.motors[0].key;
  expect(both.motors.map((m) => m.key)).toEqual([key]);
  nameCombinedMotors(both, [left]);
  expect(both.motors[0].nameFrom).toBe("cover.left_lumbar");
});

test.each([false, true])("a timer button stays a tile in either registry order (reversed: %p)", (reversed) => {
  const entries = [
    entry("select.p2_timer", "smart_sleep_timer"),
    entry("button.p2_timer", "smart_sleep_massage_timer"),
  ];
  const bed = bedEntitiesForDevice(hassWith(reversed ? entries.reverse() : entries), "dev1");
  expect(bed.massage.timer).toBe("select.p2_timer");
  expect(bed.massage.buttons).toEqual(["button.p2_timer"]);
});

test("further motors-section controls stay with the motors", () => {
  const hass = hassWith([
    entry("button.stop", "stop"),
    entry("button.stop_both", "stop_both"),
    entry("select.side", "goodvibe_side"),
    entry("select.side_2", "remacro_control_side"),
  ]);
  const bed = bedEntitiesForDevice(hass, "dev1");
  expect([bed.stop, ...(bed.extraStops ?? [])].sort()).toEqual(["button.stop", "button.stop_both"]);
  expect([bed.controlSide, ...(bed.motorExtras ?? [])].sort()).toEqual(["select.side", "select.side_2"]);
  expect(bed.utilitySelects).toBeUndefined();
});

test.each([false, true])("contested slots pick the same control in any registry order (reversed: %p)", (reversed) => {
  const entries = [
    entry("button.stop", "stop"),
    entry("button.stop_both", "stop_both"),
    entry("button.mood_a", "vibradorm_app_mood_toggle"),
    entry("button.mood_b", "vmatbasic_mood_toggle"),
  ];
  const bed = bedEntitiesForDevice(hassWith(reversed ? entries.reverse() : entries), "dev1");
  expect(bed.stop).toBe("button.stop");
  expect(bed.extraStops).toEqual(["button.stop_both"]);
  expect(bed.lights.mood?.toggle).toBe("button.mood_a");
  expect(bed.lights.mood?.buttons).toEqual(["button.mood_b"]);
});
