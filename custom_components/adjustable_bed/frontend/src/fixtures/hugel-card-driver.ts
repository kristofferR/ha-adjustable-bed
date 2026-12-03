// Replay the real card's key handlers and capture their service calls on a virtual clock.
import { argv } from "bun";
import type { TemplateResult } from "lit";
import { bedEntitiesForDevice } from "../discovery";
import type { HassEntityAttributes, HomeAssistant, MotorEntity } from "../types";

class KeyEvent extends Event {
  readonly key = "Enter";
  readonly repeat = false;
}

const attributes = JSON.parse(argv[2]) as HassEntityAttributes;
const deviceId = argv[3];
const pressMs = Number(argv[4]);
const cover = "cover.hugel_back";
const calls: Array<{ at: number; domain: string; service: string; data?: Record<string, unknown> }> = [];
const timers = new Map<number, { at: number; run: () => void }>();
let now = 0;
let timerId = 0;
const browser = Object.assign(new EventTarget(), { customElements: {
  get: () => undefined,
  define: () => {},
  whenDefined: () => new Promise<void>(() => {}),
} });
Object.assign(globalThis, { window: browser, KeyboardEvent: KeyEvent });
const { AdjustableBedCard } = await import("../adjustable-bed-card");
Object.defineProperty(globalThis, "setTimeout", { value: (run: () => void, delay: number) => {
  timers.set(++timerId, { at: now + delay, run });
  return timerId;
} });
Object.defineProperty(globalThis, "clearTimeout", { value: (id: number) => timers.delete(id) });

const hass: HomeAssistant = {
  states: { [cover]: { entity_id: cover, state: "open", attributes, last_changed: "", last_updated: "" } },
  entities: { [cover]: { entity_id: cover, device_id: deviceId, platform: "adjustable_bed" } },
  devices: {}, themes: null, locale: { language: "en" }, language: "en",
  formatEntityName: (state) => state.entity_id,
  callService(domain, service, data) {
    calls.push({ at: now, domain, service, data });
    return new Promise<void>(() => {});
  },
};
class CardUnderTest extends AdjustableBedCard {
  protected override scheduleUpdate() {}
}
const card = new CardUnderTest();
card.hass = hass;
card.setConfig({ type: "custom:adjustable-bed-card", device_id: deviceId });
const motor = bedEntitiesForDevice(hass, deviceId).motors[0];
if (!motor) throw new Error("Missing Hugel cover placement");
const template = (card as unknown as {
  _motorDirection(motor: MotorEntity, dir: "up"): TemplateResult;
})._motorDirection(motor, "up");
function key(name: "keydown" | "keyup"): void {
  const handler = template.values[template.strings.findIndex((part) => part.endsWith(`@${name}=`))];
  if (typeof handler !== "function") throw new Error(`Missing ${name} handler`);
  handler(new KeyEvent(name, { cancelable: true }));
}
key("keydown");
while (timers.size > 0) {
  const next = [...timers].reduce((first, candidate) => candidate[1].at < first[1].at ? candidate : first);
  if (next[1].at >= pressMs) break;
  now = next[1].at;
  timers.delete(next[0]);
  next[1].run();
}
now = pressMs;
key("keyup");
console.log(JSON.stringify(calls));
