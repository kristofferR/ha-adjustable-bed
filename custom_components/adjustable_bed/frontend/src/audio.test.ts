import { expect, test } from "bun:test";
import type { TemplateResult } from "lit";
import { bedEntitiesForDevice, bedIsEmpty } from "./discovery";
import type { AdjustableBedCardConfig, HomeAssistant } from "./types";

const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
Object.defineProperty(globalThis, "window", {
  configurable: true,
  value: { customElements: { get: () => undefined, define: () => undefined } },
});
const { AdjustableBedCard } = await import("./adjustable-bed-card");
const { AdjustableBedCardEditor } = await import("./editor");
if (previousWindow) Object.defineProperty(globalThis, "window", previousWindow);
else Reflect.deleteProperty(globalThis, "window");

const config: AdjustableBedCardConfig = { type: "custom:adjustable-bed-card", device_id: "bed" };
const volumeSteps = { min: 2, max: 12, step: 0.5 };

function fixture() {
  const calls: unknown[][] = [];
  const hass: HomeAssistant = {
    states: {}, entities: {}, devices: { bed: { id: "bed", name: "Bed" } },
    locale: { language: "en" }, language: "en", themes: {},
    formatEntityName: (state) => hass.entities[state.entity_id]?.name ?? "",
    callService: async (...args) => { calls.push(args); },
  };
  const add = (id: string, name: string, attributes: Record<string, unknown> = {}, state = "unknown") => {
    hass.entities[id] = { entity_id: id, device_id: "bed", platform: "adjustable_bed", name };
    hass.states[id] = {
      entity_id: id, state, last_changed: "", last_updated: "",
      attributes: { card_section: "audio", ...attributes },
    };
  };
  return { hass, calls, add };
}

function templates(value: unknown): TemplateResult[] {
  if (Array.isArray(value)) return value.flatMap(templates);
  if (value && typeof value === "object" && "strings" in value && "values" in value) {
    const template = value as TemplateResult;
    return [template, ...template.values.flatMap(templates)];
  }
  return [];
}

function render(hass: HomeAssistant, options: Partial<AdjustableBedCardConfig> = {}): TemplateResult[] {
  const card = new AdjustableBedCard();
  card.setConfig({ ...config, ...options });
  card.hass = hass;
  return templates((card as unknown as { render(): TemplateResult }).render());
}

const hasMarkup = (template: TemplateResult, markup: string): boolean =>
  template.strings.some((part) => part.includes(markup));

function binding(template: TemplateResult, name: string): unknown {
  return template.values[template.strings.findIndex((part) => part.endsWith(` ${name}=`))];
}

test("audio slots use published roles and other audio entities use their domains", () => {
  const { hass, add } = fixture();
  add("button.usb_next", "Next USB track", { card_role: "next" });
  add("button.next", "Next track", { card_role: "next" });
  add("button.previous", "Previous track", { card_role: "previous" });
  add("button.play_pause", "Play or pause", { card_role: "play_pause" });
  add("button.louder", "Volume up", { card_role: "volume_up" });
  add("button.quieter", "Volume down", { card_role: "volume_down" });
  add("number.speaker", "Volume", { card_role: "volume", ...volumeSteps }, "5.5");
  add("number.white_noise", "White noise volume");
  add("switch.speaker", "Speaker");
  add("select.source", "Source");
  add("button.stop", "Music off");
  add("sensor.track", "Playing track");
  add("binary_sensor.playing", "Playing");
  add("button.hidden", "Hidden");
  hass.entities["button.hidden"].hidden = true;

  const bed = bedEntitiesForDevice(hass, "bed");
  expect(bed.audio).toEqual({
    previous: "button.previous", play_pause: "button.play_pause", next: "button.next",
    volume_up: "button.louder", volume_down: "button.quieter", volume: "number.speaker",
    switches: ["switch.speaker"], selects: ["select.source"], numbers: ["number.white_noise"],
    buttons: ["button.usb_next", "button.stop"], states: ["sensor.track", "binary_sensor.playing"],
  });
  expect(bed.utility).toEqual([]);
  expect(bedIsEmpty(bed)).toBe(false);
});

test("the Audio row presses playback buttons and sets the volume number on change", () => {
  const { hass, calls, add } = fixture();
  add("button.next", "Next favourite", { card_role: "next" });
  add("button.previous", "Previous favourite", { card_role: "previous" });
  add("button.play_pause", "Play or pause", { card_role: "play_pause" });
  add("button.louder", "Volume up", { card_role: "volume_up" });
  add("button.quieter", "Volume down", { card_role: "volume_down" });
  add("number.speaker", "Speaker volume", { card_role: "volume", ...volumeSteps }, "5.5");
  add("switch.white_noise", "White noise", {}, "on");
  add("select.source", "Source", {}, "Bluetooth");
  add("number.white_noise", "White noise volume", {}, "3");
  add("button.stop", "Music off");
  add("sensor.track", "Playing track", {}, "Track 1");

  const markup = render(hass);
  const media = markup.find((template) => hasMarkup(template, 'class="audio-row"'))!;
  const buttons = templates(media).filter((template) => hasMarkup(template, 'class="tile audio-button"'));
  // The volume buttons stay beside the slider.
  expect(buttons.map((button) => binding(button, "aria-label"))).toEqual([
    "Previous favourite", "Play or pause", "Next favourite", "Volume down", "Volume up",
  ]);
  const next = binding(buttons[2], "@click") as () => void;
  next();
  const slider = templates(media).find((template) => hasMarkup(template, 'type="range"'))!;
  expect(["aria-label", "min", "max", "step", ".value"].map((key) => binding(slider, key)))
    .toEqual(["Speaker volume", 2, 12, 0.5, "5.5"]);
  const change = binding(slider, "@change") as (event: unknown) => void;
  change({ currentTarget: { valueAsNumber: 6.5 } });
  expect(calls).toEqual([
    ["button", "press", { entity_id: "button.next" }],
    ["number", "set_value", { entity_id: "number.speaker", value: 6.5 }],
  ]);
  const labels = markup.flatMap((template) => template.values);
  for (const name of ["White noise", "Source", "White noise volume", "Music off", "Playing track"]) {
    expect(labels).toContain(name);
  }
});

test("audio without a volume number uses the available volume buttons", () => {
  const { hass, add } = fixture();
  add("button.louder", "Volume up", { card_role: "volume_up" });
  add("button.quieter", "Volume down", { card_role: "volume_down" });
  const markup = render(hass);
  const buttons = markup.filter((template) => hasMarkup(template, 'class="tile audio-button"'));
  expect(buttons.map((button) => [binding(button, "aria-label"), binding(button, "icon")])).toEqual([
    ["Volume down", "mdi:minus"], ["Volume up", "mdi:plus"],
  ]);
  expect(markup.some((template) => hasMarkup(template, 'type="range"'))).toBe(false);
});

test("a volume key the bed repeats while held keeps its press-and-hold", () => {
  const { hass, add } = fixture();
  add("button.louder", "Volume up", {
    card_role: "volume_up", held_control: "volume_increase",
    hold_start_delay_ms: 0, hold_release_delay_ms: 0,
  });
  const markup = render(hass);
  const held = markup.filter((template) => hasMarkup(template, "@pointerdown="));
  expect(held.map((tile) => [binding(tile, "aria-label"), binding(tile, "class")])).toEqual([
    ["Volume up", "tile audio-button held"],
  ]);
  // It keeps the media row's plus icon.
  expect(templates(held[0]).some((part) => part.values.includes("mdi:plus"))).toBe(true);
  expect(markup.some((template) => hasMarkup(template, 'class="tile audio-button"'))).toBe(false);
});

test("the Audio section and its editor toggle follow entity presence and configuration", () => {
  const { hass, add } = fixture();
  add("button.massage", "Massage", { card_section: "massage" });
  add("button.utility", "Wake", { card_section: "utility" });
  const editor = new AdjustableBedCardEditor();
  const emitted: AdjustableBedCardConfig[] = [];
  editor.dispatchEvent = (event) => {
    const { config } = (event as CustomEvent<{ config: AdjustableBedCardConfig }>).detail;
    emitted.push(config);
    editor.setConfig(config);
    return true;
  };
  editor.setConfig(config);
  editor.hass = hass;
  const toggle = () => templates((editor as unknown as { render(): TemplateResult }).render())
    .find((template) => hasMarkup(template, "<ha-switch") && template.values.includes("Audio"));
  const headings = (options?: Partial<AdjustableBedCardConfig>) => render(hass, options)
    .filter((template) => hasMarkup(template, 'class="section-heading"'))
    .flatMap((template) => template.values);

  expect(toggle()).toBeUndefined();
  expect(headings()).toEqual(["Massage", "Utility"]);
  add("sensor.track", "Playing track", {}, "Track 1");
  expect(headings()).toEqual(["Massage", "Audio", "Utility"]);
  expect(render(hass).some((template) => hasMarkup(template, 'class="audio-row"'))).toBe(false);
  const audioToggle = toggle()!;
  expect(binding(audioToggle, ".checked")).toBe(true);
  const change = binding(audioToggle, "@change") as (event: unknown) => void;
  change({ target: { checked: false } });
  expect(emitted[0].show_audio).toBe(false);
  expect(binding(toggle()!, ".checked")).toBe(false);
  expect(headings(emitted[0])).toEqual(["Massage", "Utility"]);
  change({ target: { checked: true } });
  expect(emitted[1].show_audio).toBeUndefined();
  expect(headings(emitted[1])).toEqual(["Massage", "Audio", "Utility"]);
});

// TURN_ON | TURN_OFF | PLAY | PAUSE | NEXT_TRACK | PREVIOUS_TRACK | VOLUME_SET | VOLUME_STEP
const speakerFeatures = 128 | 256 | 16384 | 1 | 32 | 16 | 4 | 1024;

test("the bed speaker is the Audio section's player and a second one is listed", () => {
  const { hass, add } = fixture();
  add("media_player.speaker", "Speaker", { supported_features: speakerFeatures }, "playing");
  add("media_player.speaker_2", "Speaker", { supported_features: speakerFeatures }, "off");
  const bed = bedEntitiesForDevice(hass, "bed");
  expect(bed.audio.player).toBe("media_player.speaker");
  expect(bed.audio.states).toEqual(["media_player.speaker_2"]);
});

test("the player row offers only the speaker's features and calls media_player actions", () => {
  const { hass, calls, add } = fixture();
  add("media_player.speaker", "Speaker", { supported_features: speakerFeatures, volume_level: 0.4 }, "playing");
  const markup = render(hass);
  const row = markup.find((template) => hasMarkup(template, 'class="audio-row"'))!;
  const buttons = templates(row).filter((template) => hasMarkup(template, 'class="tile audio-button"'));
  // Playing shows Pause; a volume level gives a slider instead of the volume keys.
  expect(buttons.map((button) => binding(button, "aria-label"))).toEqual(["Previous track", "Pause", "Next track"]);
  (binding(buttons[1], "@click") as () => void)();
  const slider = templates(row).find((template) => hasMarkup(template, 'type="range"'))!;
  expect(binding(slider, ".value")).toBe("40");
  const input = { valueAsNumber: 75, value: "75" };
  (binding(slider, "@change") as (event: unknown) => void)({ currentTarget: input });
  // The thumb returns to the reported level until the bed reports the new one.
  expect(input.value).toBe("40");
  expect(calls).toEqual([
    ["media_player", "media_pause", { entity_id: "media_player.speaker" }],
    ["media_player", "volume_set", { entity_id: "media_player.speaker", volume_level: 0.75 }],
  ]);
  // Power is a toggle while the state is known.
  expect(markup.some((template) => hasMarkup(template, 'role="switch"'))).toBe(true);
});

test("a speaker with volume keys only and no power shows keys and its state row", () => {
  const { hass, add } = fixture();
  add("media_player.speaker", "Speaker", { supported_features: 1024 | 1 | 16384 }, "paused");
  const markup = render(hass);
  const buttons = markup.filter((template) => hasMarkup(template, 'class="tile audio-button"'));
  expect(buttons.map((button) => binding(button, "aria-label"))).toEqual(["Play", "Volume down", "Volume up"]);
  expect(markup.some((template) => hasMarkup(template, 'type="range"'))).toBe(false);
  expect(markup.some((template) => hasMarkup(template, 'role="switch"'))).toBe(false);
});

test("an unknown speaker state offers explicit On and Off", () => {
  const { hass, add } = fixture();
  add("media_player.speaker", "Speaker", { supported_features: 128 | 256 });
  const markup = render(hass);
  expect(markup.some((template) => hasMarkup(template, 'role="switch"'))).toBe(false);
  const row = markup.find((template) => hasMarkup(template, 'class="dialog-btn"'))!;
  expect(row.strings.join("").split('class="dialog-btn"')).toHaveLength(3);
});

test("the playback key shows only an action the speaker supports", () => {
  const { hass, add } = fixture();
  // PAUSE only: paused offers no Play, playing offers Pause.
  add("media_player.speaker", "Speaker", { supported_features: 1 }, "paused");
  const labels = () => render(hass)
    .filter((template) => hasMarkup(template, 'class="tile audio-button"'))
    .map((button) => binding(button, "aria-label"));
  expect(labels()).toEqual([]);
  hass.states["media_player.speaker"].state = "playing";
  expect(labels()).toEqual(["Pause"]);
});

test("the volume slider moves in the speaker's own steps", () => {
  const { hass, calls, add } = fixture();
  // Fifteen steps: the top one is reachable, and each tick is one level.
  add("media_player.speaker", "Speaker", { supported_features: 4, volume_level: 1, volume_step: 1 / 15 }, "on");
  const slider = render(hass).find((template) => hasMarkup(template, 'type="range"'))!;
  expect(binding(slider, "max")).toBe(15);
  expect(binding(slider, ".value")).toBe("15");
  (binding(slider, "@change") as (event: unknown) => void)({ currentTarget: { valueAsNumber: 3, value: "3" } });
  expect(calls).toEqual([["media_player", "volume_set", { entity_id: "media_player.speaker", volume_level: 0.2 }]]);
});

test("a settable volume the bed has not reported yet still gets its slider", () => {
  const { hass, calls, add } = fixture();
  add("media_player.speaker", "Speaker", { supported_features: 4 });
  const slider = render(hass).find((template) => hasMarkup(template, 'type="range"'))!;
  expect(binding(slider, ".value")).toBe("0");
  (binding(slider, "@change") as (event: unknown) => void)({ currentTarget: { valueAsNumber: 50 } });
  expect(calls).toEqual([["media_player", "volume_set", { entity_id: "media_player.speaker", volume_level: 0.5 }]]);
});

test("unknown playback offers both Play and Pause", () => {
  const { hass, add } = fixture();
  add("media_player.speaker", "Speaker", { supported_features: 1 | 16384 });
  const labels = render(hass)
    .filter((template) => hasMarkup(template, 'class="tile audio-button"'))
    .map((button) => binding(button, "aria-label"));
  expect(labels).toEqual(["Play", "Pause"]);
});
