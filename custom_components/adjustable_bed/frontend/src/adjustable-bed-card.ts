// Native Lovelace card for the Adjustable Bed integration. Generic across all
// supported bed types: it discovers a device's entities (by each entity's card
// placement) and renders only the sections that exist. Styling comes entirely from Home
// Assistant theme variables so it inherits the user's theme.
import { defineElement } from "./registration";
import { audioPresent, climateEntities, lightingPresent, massagePresent, motorHasControls, motorsPresent,
  positionOnlyMotors, presentSections, presetsPresent, utilityPresent } from "./sections";
import {
  LitElement,
  type PropertyValues,
  type TemplateResult,
  css,
  html,
  nothing,
} from "lit";
import { property, state } from "lit/decorators.js";
import {
  type BedGraphicPanel,
  type BedGraphicTone,
  type DualBedGraphicSide,
  renderBedGraphic,
  renderDualBedGraphic,
} from "./bed-graphic";
import {
  bedGraphicMotorOrder,
  bedGraphicPanel,
  estimatedGraphicPanel,
  selectBedGraphicMotors,
} from "./bed-graphic-state";
import {
  PLATFORM,
  SECTION_ORDER,
  audioEntityIds,
  bedEntitiesForDevice,
  bedIsEmpty,
  hasLightingControls,
  isSingleAddressPairedDevice,
  nameCombinedMotors,
  pairedChildDeviceIds,
  resolvePairedParentId,
  selectedSides,
} from "./discovery";
import {
  activateWithoutPointer,
  attachHoldLifecycle,
  canTapMove,
  hasHoldLease,
  heldButtonMotor,
  holdTargetForEntity,
  holdTargetsOverlap,
  type HoldTarget,
  pairedPeerStopEntityIds,
  movementLease,
  movementRelease,
  MotorHold,
  movementPulse,
  registerHoldFocusLoss,
  stopCardMotorHold,
} from "./hold";
import { cardNavigationPath, compactActions, compactTargets, compactStopEntities, fullCardDialogConfig } from "./compact";
import {
  type MotorEstimate,
  type SavedPosition,
  allTracking,
  bedEstimates,
  canMatch,
  canRecall,
  estimateAlert,
  estimateChip,
  estimateReadout,
  motorEstimate,
  positionScope,
  positionsForPane,
  savedPositions,
} from "./estimates";
import { localize } from "./localize";
import { deviceName, entityLabel, sideName } from "./names";
import {
  type AdjustableBedCardConfig,
  type BedEntities,
  CARD_VERSION,
  type HassEntity,
  type HomeAssistant,
  type MemorySlot,
  type MotorEntity,
} from "./types";
// Side-effect import: registers <adjustable-bed-card-editor> in the same bundle.
import "./editor";

interface CompactStopTarget {
  target?: HoldTarget;
  pending: number;
}

// The estimated beds a pane covers and where its estimate actions go (#601).
interface EstimateSide {
  key: string; // "bed", "left" or "right"
  deviceId: string;
  label: string;
  motors: MotorEntity[];
}

interface EstimateContext {
  deviceId: string; // service target for this pane
  side?: "both";
  paired: boolean;
  sides: EstimateSide[];
  savedPositions?: string; // sensor.* saved_positions of the whole bed
  matchSides?: string[]; // button.* matching one side of a pair to the other
}

type EstimateDialog =
  // A preset that overwrites a saved position asks first.
  | { kind: "confirm"; entityId: string; target: string }
  // "lowering" only while lower_to_flat runs; "lowered" once it succeeded.
  | { kind: "reference"; ctx: EstimateContext; choice: string; phase: "choose" | "lowering" | "lowered" }
  | { kind: "save"; ctx: EstimateContext; name: string; button: boolean }
  | { kind: "edit"; ctx: EstimateContext; position: SavedPosition; name: string; button: boolean };

interface PairedPane {
  key: string;
  label: string;
  // The side's own part of a name that repeats the parent's, for tight spots.
  shortLabel?: string;
  bed: BedEntities;
  estimate?: EstimateContext;
  graphicTone?: BedGraphicTone;
  stopScope?: string[];
  remainingStopIds?: string[];
  synchronizationTarget?: {
    deviceId: string;
    side?: SynchronizeSide;
  };
}

interface BedGraphicState extends DualBedGraphicSide {
  showLabels?: boolean;
  stackLabels?: boolean;
  upperMotor: MotorEntity;
  lowerMotor: MotorEntity;
  middleMotor?: MotorEntity;
  // Drawn from estimates (#601) rather than measured feedback.
  estimated?: boolean;
}

type ConnectionStatus = "connected" | "connecting" | "idle" | "disconnected";
type SynchronizeSide = "left" | "right";

// Home Assistant's MediaPlayerEntityFeature bits the card offers.
const PLAYER = {
  PAUSE: 1, VOLUME_SET: 4, PREVIOUS_TRACK: 16, NEXT_TRACK: 32, TURN_ON: 128, TURN_OFF: 256,
  VOLUME_STEP: 1024, PLAY: 16384,
} as const;

const SYNCHRONIZABLE_MOTORS = new Set(["back", "legs", "head", "feet"]);

export class AdjustableBedCard extends LitElement {
  private _hass?: HomeAssistant;

  @property({ attribute: false })
  public set hass(value: HomeAssistant | undefined) {
    this._hass = value;
    // A confirmation in Details can land before this card's next render.
    if (this._detailsCard) this._detailsCard.hass = value;
  }

  public get hass(): HomeAssistant | undefined {
    return this._hass;
  }

  @state() private _config?: AdjustableBedCardConfig;
  // Transient UI state: when true, tapping a memory tile saves the current bed
  // position into that slot instead of recalling it.
  // Which memory section (by its stable per-section key) is currently in save
  // mode. Scoped per section so pressing "Save…" on one paired side does NOT flip
  // the other side's / both-sides' tiles into save actions (which risked saving
  // over the wrong preset). undefined = no section in save mode.
  @state() private _saveModeFor?: string;
  // Paired beds expose one focused control surface at a time. This avoids the
  // old three-bed vertical stack while keeping combined actions deliberately
  // separate from commands for an individual side.
  @state() private _activePairedPane = "both";
  @state() private _synchronizingTo?: SynchronizeSide;
  @state() private _synchronizationFailed = false;
  @state() private _estimateDialog?: EstimateDialog;
  // Saved-positions section (by its device) currently in edit mode.
  @state() private _savedEditFor?: string;
  // Bumped when a tap move starts or ends, so its render is never coalesced away.
  @state() private _tapRevision = 0;
  @state() private _detailsOpen = false;
  private _detailsCard?: AdjustableBedCard;

  private _watched: string[] = [];
  private _positionScope?: string;
  // Registered entities whose state, and so card placement, has not arrived.
  private _awaitingState: string[] = [];
  // Retain STOP targets across tab changes, including presets that outlive their
  // service response. A later Stop must still reach movement this card started.
  private readonly _compactStopTargets = new Map<string, CompactStopTarget>();
  // Press-and-hold rules live in MotorHold; this class owns only the event
  // wiring and the service calls it drives.
  private readonly _hold = new MotorHold({
    pulse: (m, dir) => movementPulse(this.hass, m, dir),
    lease: (m, dir, lease, first) => {
      const request = movementLease(this.hass, m, dir, lease);
      if (request && first && hasHoldLease(m, dir)) this._retireCompactTargets(m, dir);
      return request;
    },
    releaseLease: (m, dir, lease, cancelled) => { void movementRelease(this.hass, m, dir, lease, cancelled); },
    cancelHold: (entityId) => this._call("adjustable_bed", "cancel_hold", entityId),
    stopCover: (cover, stopEntityId) =>
      this._stopCompactTarget(cover, stopEntityId ?? cover),
    // Which stop applies depends on the bed the held motor belongs to, so it is
    // threaded in from the row that started the hold rather than read from a
    // single bed-wide stop, which a paired render does not have.
    stopBed: (stopEntityId) => {
      if (stopEntityId) this._stopCompactTarget(stopEntityId);
    },
    changed: () => { this._tapRevision++; },
  });
  private _focusLossCleanup: (() => void) | null = null;
  private _removeHoldLifecycle?: () => void;

  private readonly _windowPointerEnd = (event: PointerEvent): void => {
    this._hold.endActiveFromPointer(
      event.pointerId,
      event.type === "pointercancel" || event.button === 0,
      event.type === "pointercancel",
    );
  };

  private readonly _windowKeyUp = (event: KeyboardEvent): void => {
    if (event.key === "Enter" || event.key === " ") this._hold.endKeyboard(undefined, undefined, event.key);
  };

  public override connectedCallback(): void {
    super.connectedCallback();
    this._removeHoldLifecycle = attachHoldLifecycle(this._hold, document, window);
    window.addEventListener("pointerup", this._windowPointerEnd);
    window.addEventListener("pointercancel", this._windowPointerEnd);
    window.addEventListener("keyup", this._windowKeyUp);
    this._focusLossCleanup = registerHoldFocusLoss(
      window,
      document,
      () => document.visibilityState === "hidden",
      () => this._hold.releaseOnFocusLoss(),
    );
  }

  public static async getConfigElement(): Promise<HTMLElement> {
    return document.createElement("adjustable-bed-card-editor");
  }

  public static getStubConfig(hass?: HomeAssistant): AdjustableBedCardConfig {
    const deviceId = hass
      ? Object.values(hass.entities).find((e) => e.platform === PLATFORM)
          ?.device_id
      : undefined;
    return { type: "custom:adjustable-bed-card", device_id: deviceId };
  }

  public setConfig(config: AdjustableBedCardConfig): void {
    if (!config) throw new Error("Invalid configuration");
    if (this._detailsOpen) this._closeDetails();
    if (this._config) {
      this._hold.abandon();
      if (this._compactStopTargets.size > 0) this._stopCompact();
      this._resetPositionActions();
    }
    if (config.device_id !== this._config?.device_id ||
        config.default_target !== this._config?.default_target) {
      this._activePairedPane = config.default_target ?? "both";
    }
    this._config = config;
  }

  public getCardSize(): number {
    if (this._config?.layout !== "compact") return this._fullCardSize();
    const c = this._config;
    return Math.ceil((24 + (c.show_header !== false ? 36 : 0) +
      (c.show_graphic !== false ? 150 : 0) +
      (c.compact_labels !== "none" ? 40 : 0) +
      (c.compact_actions?.length === 0 ? 0 : 110) +
      (c.show_motors === true ? 180 : 0) +
      (c.show_lighting === true ? 70 : 0) +
      (c.show_connection === true ? 50 : 0)) / 50);
  }

  // One unit is about 50 px: a header or a row of controls.
  private _fullCardSize(): number {
    const c = this._config;
    const hass = this.hass;
    if (!c || !hass) return 8;
    const beds = compactTargets(hass, c.device_id).map((target) => target.bed);
    // A paired card shows one side's tab at a time: size it for the tallest.
    const paneSize = (bed: BedEntities): number => SECTION_ORDER
      .filter((key) => (c as unknown as Record<string, unknown>)[`show_${key}`] !== false &&
        presentSections(bed, hass, c)[key])
      .reduce((size, key) =>
        size + (key === "graphic" ? 3 : key === "motors" ? 1 + bed.motors.length : 2), 0);
    return (beds.length > 1 ? 2 : 1) + Math.max(0, ...beds.map(paneSize));
  }

  public getGridOptions() {
    return { columns: this._config?.layout === "compact" ? 6 : 12,
      min_columns: 6, rows: "auto" };
  }

  public override disconnectedCallback(): void {
    window.removeEventListener("pointerup", this._windowPointerEnd);
    window.removeEventListener("pointercancel", this._windowPointerEnd);
    window.removeEventListener("keyup", this._windowKeyUp);
    this._focusLossCleanup?.();
    this._focusLossCleanup = null;
    this._removeHoldLifecycle?.();
    this._removeHoldLifecycle = undefined;
    super.disconnectedCallback();
    // Navigating away mid-hold never delivers pointerup, which would leave the
    // repeat loop running forever and a cover-backed motor moving with nothing
    // left to stop it.
    this._hold.abandon();
    // Removing the card fires no dialog close event, so a running lower to flat
    // would lose its Stop control. Stop it here too.
    this._resetPositionActions();
    this._closeDetails();
  }

  protected override shouldUpdate(changed: PropertyValues): boolean {
    // Local UI changes can be coalesced with Home Assistant's frequent `hass`
    // assignment. Never let the watched-entity optimization discard a tab or
    // save-mode interaction just because `hass` changed in the same cycle.
    if (
      changed.has("_config") ||
      changed.has("_detailsOpen") ||
      changed.has("_saveModeFor") ||
      changed.has("_activePairedPane") ||
      changed.has("_synchronizingTo") ||
      changed.has("_synchronizationFailed") ||
      changed.has("_estimateDialog") ||
      changed.has("_savedEditFor") ||
      changed.has("_tapRevision")
    )
      return true;
    if (!changed.has("hass") || !this.hass) return true;
    const old = changed.get("hass") as HomeAssistant | undefined;
    if (!old || old.entities !== this.hass.entities) return true;
    // Paired detection (pairedChildDeviceIds) reads the device registry, so a
    // registry change — sides linked/relinked or a device renamed — must
    // re-render even when no entity or watched state changed.
    if (old.devices !== this.hass.devices) return true;
    // HA installs a new name formatter after a rename, a hass update later than
    // the registry change itself.
    if (old.formatEntityName !== this.hass.formatEntityName) return true;
    for (const id of [...this._watched, ...this._awaitingState]) {
      if (old.states[id] !== this.hass.states[id]) return true;
    }
    return false;
  }

  protected override render() {
    if (!this.hass || !this._config) return nothing;
    if (!this._config.device_id) return this._notice("card.no_device");
    // A re-added bed gets a new device, so a card can outlive the one it names.
    const devices = this.hass.devices ?? {};
    if (Object.keys(devices).length > 0 && !devices[this._config.device_id]) {
      return this._notice("card.device_missing");
    }
    const states = this.hass.states;
    this._awaitingState = Object.values(this.hass.entities)
      .filter((entry) => entry.platform === PLATFORM && !states[entry.entity_id])
      .map((entry) => entry.entity_id);

    // A paired "Dual Bed": render the combined "both sides" controls (on the
    // parent device) plus a per-side section for each child device. The config
    // may point at the synthetic parent OR at one side's child device — resolve
    // a side up to its parent so either renders the whole pair. Falls back to
    // single-device rendering for a non-paired bed.
    const parentId = resolvePairedParentId(this.hass, this._config.device_id);
    const childIds = pairedChildDeviceIds(this.hass, parentId);
    if (parentId && childIds.length) return this._renderPaired(parentId, childIds);
    if (
      this._config.device_id &&
      isSingleAddressPairedDevice(this.hass, this._config.device_id)
    )
      return this._renderSingleAddressPaired(this._config.device_id);

    const bed = bedEntitiesForDevice(this.hass, this._config.device_id);
    this._watched = this._collectWatched(bed);

    if (bedIsEmpty(bed)) return this._notice("card.no_entities");
    if (this._config.layout === "compact") {
      return this._renderCompact(this._config.device_id, [{
        key: "both", label: this._title(), bed,
      }], false);
    }

    const deviceId = this._config.device_id;
    this._scopePositionActions(deviceId);
    const estimate: EstimateContext = {
      deviceId,
      paired: false,
      sides: [{ key: "bed", deviceId, label: this._title(), motors: bed.motors }],
      savedPositions: bed.savedPositions,
    };
    return html`
      <ha-card>
        ${this._header(bed)}
        ${this._renderSections(bed, "theme", undefined, undefined, undefined, estimate)}
        ${this._estimateDialogTemplate()}
      </ha-card>
    `;
  }

  // The ordered section templates for a single bed (shared by single-device and
  // each per-side block of a paired bed).
  private _renderSections(
    bed: BedEntities,
    graphicTone: BedGraphicTone = "theme",
    graphicOverride?: typeof nothing | TemplateResult,
    stopScope?: string[],
    remainingStopIds?: string[],
    estimate?: EstimateContext,
  ): (typeof nothing | TemplateResult)[] {
    const c = this._config!;
    const render: Record<string, () => typeof nothing | TemplateResult> = {
      graphic: () =>
        c.show_graphic !== false
          ? (graphicOverride ?? this._graphic(bed, graphicTone))
          : nothing,
      motors: () => (c.show_motors !== false
        ? this._motors(bed, stopScope, remainingStopIds, estimate) : nothing),
      firmness: () => (c.show_firmness !== false ? this._firmness(bed) : nothing),
      presets: () => (c.show_presets !== false ? this._presets(bed) : nothing),
      saved_positions: () =>
        c.show_saved_positions !== false && estimate ? this._savedPositions(estimate) : nothing,
      memory: () => (c.show_memory !== false ? this._memory(bed) : nothing),
      lighting: () => (c.show_lighting !== false ? this._lighting(bed) : nothing),
      massage: () => (c.show_massage !== false ? this._massage(bed) : nothing),
      audio: () => (c.show_audio !== false ? this._audio(bed) : nothing),
      utility: () => (c.show_utility !== false ? this._utility(bed) : nothing),
      climate: () => (c.show_climate !== false ? this._climate(bed) : nothing),
      connection: () =>
        c.show_connection !== false ? this._connection(bed) : nothing,
    };
    return this._orderedSections().map((k) => render[k]?.() ?? nothing);
  }

  // Render a paired parent as a focused side switcher. The combined actions live
  // on the synthetic parent; each physical side remains on its child device.
  private _renderPaired(parentId: string, childIds: string[]): TemplateResult {
    const hass = this.hass!;
    const parentBed = bedEntitiesForDevice(hass, parentId);
    const sides = childIds.map((id, index) => ({
      key: id,
      label: deviceName(hass, id) ?? id,
      shortLabel: sideName(deviceName(hass, id) ?? id, deviceName(hass, parentId)),
      bed: bedEntitiesForDevice(hass, id),
      graphicTone: index === 0 ? ("left" as const) : ("right" as const),
      // Target the selected child device instead of inferring its backend side
      // from display order. A renamed child can appear in either visual pane.
      synchronizationTarget: { deviceId: id },
    }));
    nameCombinedMotors(parentBed, sides.map((side) => side.bed));
    const childStops = sides.flatMap((side) => side.bed.stop ? [side.bed.stop] : []);
    const parentStop = parentBed.stop;
    const bothStopScope = [...new Set([
      ...(parentStop ? [parentStop] : []),
      ...childStops,
    ])];
    const estimateSides: EstimateSide[] = sides.map((side, index) => ({
      key: this._estimateSideKey(side.bed, index),
      deviceId: side.key,
      label: side.label,
      motors: side.bed.motors,
    }));
    const pairedPanes: PairedPane[] = [
      {
        key: "both",
        label: localize(hass, "card.both_sides"),
        bed: parentBed,
        stopScope: bothStopScope,
        remainingStopIds: childStops,
        estimate: {
          deviceId: parentId,
          side: "both",
          paired: true,
          sides: estimateSides,
          savedPositions: parentBed.savedPositions,
          matchSides: parentBed.matchSides,
        },
      },
      ...sides.map((side, index) => ({
        ...side,
        stopScope: side.bed.stop ? [side.bed.stop] : [],
        estimate: {
          deviceId: side.key,
          paired: true,
          sides: [estimateSides[index]],
          savedPositions: parentBed.savedPositions,
        },
      })),
    ];
    this._watched = [parentBed, ...sides.map((s) => s.bed)].flatMap((b) =>
      this._collectWatched(b),
    );

    // Preserve the single-bed fallback: if neither the parent nor any side
    // exposes renderable entities, show the notice instead of a header-only card.
    if (bedIsEmpty(parentBed) && sides.every((s) => bedIsEmpty(s.bed)))
      return this._notice("card.no_entities");

    return this._renderPairedCard(parentId, pairedPanes);
  }

  private _renderSingleAddressPaired(deviceId: string): TemplateResult {
    const hass = this.hass!;
    const beds = {
      both: bedEntitiesForDevice(hass, deviceId, "both"),
      left: bedEntitiesForDevice(hass, deviceId, "left"),
      right: bedEntitiesForDevice(hass, deviceId, "right"),
    };
    nameCombinedMotors(beds.both, [beds.left, beds.right]);
    const childStops = [beds.left.stop, beds.right.stop].filter(
      (id): id is string => id !== undefined,
    );
    this._watched = Object.values(beds).flatMap((bed) =>
      this._collectWatched(bed),
    );
    if (Object.values(beds).every((bed) => bedIsEmpty(bed)))
      return this._notice("card.no_entities");

    return this._renderPairedCard(deviceId, [
      {
        key: "both",
        label: localize(hass, "card.both_sides"),
        bed: beds.both,
        stopScope: [...new Set([beds.both.stop, ...childStops].filter(
          (id): id is string => id !== undefined,
        ))],
        remainingStopIds: childStops,
      },
      {
        key: "left",
        label: localize(hass, "card.left_side"),
        bed: beds.left,
        graphicTone: "left",
        stopScope: beds.left.stop ? [beds.left.stop] : [],
        synchronizationTarget: { deviceId, side: "left" },
      },
      {
        key: "right",
        label: localize(hass, "card.right_side"),
        bed: beds.right,
        graphicTone: "right",
        stopScope: beds.right.stop ? [beds.right.stop] : [],
        synchronizationTarget: { deviceId, side: "right" },
      },
    ]);
  }

  private _renderPairedCard(
    titleDeviceId: string,
    allPanes: PairedPane[],
  ): TemplateResult {
    if (this._config?.layout === "compact") {
      return this._renderCompact(titleDeviceId, allPanes, true);
    }
    const panes = allPanes.filter((pane) => !bedIsEmpty(pane.bed));
    const active =
      panes.find((pane) => pane.key === this._activePairedPane) ?? panes[0];
    this._scopePositionActions(titleDeviceId, active.key, allPanes);
    const sidePanes = panes.filter((pane) => pane.key !== "both");
    const combined = active.key === "both";
    return html`
      <ha-card class="paired-card">
        ${this._header(active.bed, titleDeviceId)}
        <div
          class="pane-tabs"
          role="tablist"
          style=${`--pane-count:${panes.length}`}
          @keydown=${(e: KeyboardEvent) => this._paneTabKey(e, panes, active.key)}
        >
          ${panes.map(
            (pane, index) => html`
              <button
                class="pane-tab side-${pane.graphicTone ?? "theme"} ${pane.key === active.key ? "active" : ""}"
                role="tab"
                id=${`pane-tab-${index}`}
                aria-controls="pane-panel"
                aria-selected=${pane.key === active.key ? "true" : "false"}
                aria-label=${pane.label}
                tabindex=${pane.key === active.key ? "0" : "-1"}
                @click=${() => this._selectPairedPane(pane.key)}
              >
                ${pane.graphicTone ? html`<span class="dual-swatch" aria-hidden="true"></span>` : nothing}
                <span>${this._paneTabLabel(pane)}</span>
              </button>
            `,
          )}
        </div>
        <div class="pane" role="tabpanel" id="pane-panel"
          aria-labelledby=${`pane-tab-${panes.indexOf(active)}`}>
          ${this._renderSections(
            active.bed,
            active.graphicTone,
            combined ? this._pairedOverview(sidePanes) : undefined,
            active.stopScope,
            active.remainingStopIds,
            active.estimate,
          )}
          ${combined && this._config?.show_lighting !== false
            ? this._combinedLighting(active.bed, sidePanes)
            : nothing}
          ${combined && this._config?.show_connection !== false
            ? this._combinedBluetooth(sidePanes)
            : nothing}
        </div>
        ${this._estimateDialogTemplate()}
      </ha-card>
    `;
  }

  private _paneTabLabel(pane: PairedPane): string {
    return pane.key === "both" ? localize(this.hass, "card.both") : pane.shortLabel ?? pane.label;
  }

  // Arrow keys, Home and End move between side tabs, as in any tab list.
  private _paneTabKey(e: KeyboardEvent, panes: PairedPane[], activeKey: string): void {
    const index = panes.findIndex((pane) => pane.key === activeKey);
    const rtl = getComputedStyle(this).direction === "rtl";
    const step = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 }[e.key];
    const next = step !== undefined ? (index + step + panes.length) % panes.length
      : e.key === "Home" ? 0 : e.key === "End" ? panes.length - 1 : undefined;
    if (next === undefined) return;
    e.preventDefault();
    this._selectPairedPane(panes[next].key);
    void this.updateComplete.then(() =>
      this.renderRoot.querySelector<HTMLElement>(`#pane-tab-${next}`)?.focus());
  }

  private _renderCompact(
    titleDeviceId: string,
    panes: PairedPane[],
    paired: boolean,
  ): TemplateResult {
    const c = this._config!;
    const active = panes.find((pane) => pane.key === this._activePairedPane);
    this._scopePositionActions(titleDeviceId, active?.key, panes);
    const bed = active?.bed;
    const actions = bed ? compactActions(this.hass!, bed, c.compact_actions) : [];
    const motors = c.show_motors === true && bed
      ? bed.motors.filter((m) => m.cover || m.up || m.down || m.position) : [];
    const hasControls = actions.length > 0 || motors.length > 0 ||
      c.show_lighting === true;
    const wantsControls = c.compact_actions?.length !== 0 ||
      c.show_motors === true || c.show_lighting === true;
    const sides = paired ? panes.filter((pane) => pane.key !== "both") : panes;
    const canStop = !!bed && compactStopEntities(bed).length > 0;
    const movingControls = actions.length > 0 || motors.length > 0;
    const nav = c.open_dialog || cardNavigationPath(c.navigation_path);
    return html`
      <ha-card class="compact-card ${!wantsControls ? "compact-glance" : ""} ${c.animate === false ? "no-animation" : ""}">
        ${c.show_header !== false ? html`
          <div class="compact-header">
            <span class="title">${this._title(titleDeviceId)}</span>
            ${nav ? html`<button class="compact-open" @click=${this._openDetails}
              aria-label=${localize(this.hass, "compact.open")}>
              <ha-icon icon="mdi:open-in-new"></ha-icon>
            </button>` : nothing}
          </div>` : nothing}
        ${paired && wantsControls ? c.show_side_selector !== false ? html`
          <div class="pane-tabs compact-tabs" role="group"
            style=${`--pane-count:${panes.filter((pane) => !bedIsEmpty(pane.bed)).length}`}
            aria-label=${localize(this.hass, "compact.target")}>
            ${panes.filter((pane) => !bedIsEmpty(pane.bed)).map((pane) => html`
              <button class="pane-tab side-${pane.graphicTone ?? "theme"} ${pane.key === active?.key ? "active" : ""}"
                aria-pressed=${pane.key === active?.key ? "true" : "false"}
                aria-label=${pane.label}
                title=${pane.label}
                @click=${() => this._selectPairedPane(pane.key)}>
                ${pane.graphicTone ? html`<span class="dual-swatch" aria-hidden="true"></span>` : nothing}
                <span class="compact-tab-label">${this._paneTabLabel(pane)}</span>
              </button>`)}
          </div>` : html`<div class="compact-target">
            ${active ? localize(this.hass, "compact.target_fixed", { side: active.label })
              : localize(this.hass, "compact.target_missing")}
          </div>` : nothing}
        ${c.show_graphic !== false ? this._compactGraphic(sides) : nothing}
        ${this._compactReadouts(sides)}
        ${!active && wantsControls ? html`<div class="hint" role="status">
          ${localize(this.hass, "compact.target_missing")}</div>` : nothing}
        ${motors.length ? html`<div class="rows compact-motors">
          ${motors.map((m) => m.cover || m.up || m.down
            ? this._motorRow(m, bed?.stop, true, active?.stopScope, active?.remainingStopIds)
            : this._moreInfoRow(m.position!))}
        </div>` : nothing}
        ${actions.length || movingControls || this._compactStopTargets.size ? html`
          <div class="tiles compact-actions">
            ${actions.map(({ entityId }) => html`<button class="tile"
              ?disabled=${!canStop || !this._available(entityId)}
              @click=${() => this._compactRecall(entityId, bed!)}>
              ${this._icon(entityId)}<span class="tile-label">${entityLabel(this.hass, entityId)}</span>
            </button>`)}
            <button class="tile compact-stop"
              ?disabled=${!canStop && this._compactStopTargets.size === 0}
              @click=${() => this._stopCompact(bed)}>
              <ha-icon icon="mdi:stop"></ha-icon>
              <span class="tile-label">${localize(this.hass, "action.stop")}</span>
            </button>
          </div>` : nothing}
        ${c.show_lighting === true && bed ? html`
          ${this._lighting(bed)}
          ${paired && active?.key === "both" ? this._combinedLighting(bed, sides) : nothing}
        ` : nothing}
        ${c.show_connection === true ? paired && active?.key === "both"
          ? this._combinedBluetooth(sides) : html`<div class="compact-connections">
          ${sides.map((pane) => {
            const status = this._connectionStatus(pane.bed);
            return status ? html`<span>${this._connectionDot(pane.bed)}
              ${pane.label}: ${localize(this.hass, `status.${status}`)}</span>` : nothing;
          })}
        </div>` : nothing}
        ${!hasControls && c.show_graphic === false && c.compact_labels === "none" &&
            c.show_header === false && c.show_connection !== true
          ? html`<div class="hint">${this._title(titleDeviceId)}</div>` : nothing}
        ${this._estimateDialogTemplate()}
      </ha-card>
      ${this._detailsOpen ? html`<dialog class="bed-details-dialog" aria-label=${this._title(titleDeviceId)}
        @close=${this._closeDetails} @click=${this._detailsBackdrop}>
        <div class="bed-details-heading">
          <strong>${this._title(titleDeviceId)}</strong>
          <button class="bed-details-close" @click=${this._closeDetails}
            aria-label=${localize(this.hass, "action.close")}>✕</button>
        </div>
        <div class="bed-details-content">${this._detailsCard}</div>
      </dialog>` : nothing}`;
  }

  private _compactGraphic(sides: PairedPane[]): TemplateResult {
    const graphics = sides.map((pane) => this._graphicState(pane.bed));
    const left = graphics[0];
    const right = graphics[1];
    const allKnown = graphics.length > 0 && graphics.every((graphic) => graphic !== undefined);
    const description = sides.map((pane, i) => `${pane.label}: ${graphics[i]
      ? this._positionSummary(graphics[i]!) : localize(this.hass, "compact.no_position")}`).join(". ");
    const content = allKnown && left
      ? right ? renderDualBedGraphic({ left, right })
        : renderBedGraphic({ ...left, upper: { ...left.upper, label: left.middle ? left.upper.label : undefined }, lower: { ...left.lower, label: left.middle ? left.lower.label : undefined } })
      : html`<div class="compact-no-position"><ha-icon icon="mdi:bed-outline"></ha-icon>
          <span>${localize(this.hass, "compact.no_position")}</span></div>`;
    // Without a Position heading here, the percentage graphic carries the
    // estimate chip itself.
    const chip = this._config?.show_percentage_graphic === true && allKnown &&
      graphics.some((graphic) => graphic?.estimated)
      ? estimateChip(sides.flatMap((pane) => bedEstimates(this.hass, pane.bed.motors)))
      : undefined;
    const marked = html`${content}${chip ? html`<span class="estimate-chip chip-${chip}
      compact-estimate-chip">${this._t(`estimate.chip_${chip}`)}</span>` : nothing}`;
    return this._config?.open_dialog || cardNavigationPath(this._config?.navigation_path)
      ? html`<button class="compact-graphic" @click=${this._openDetails}
          aria-label="${localize(this.hass, "compact.open")}. ${description}">${marked}</button>`
      : html`<div class="compact-graphic" role="img" aria-label=${description}>${marked}</div>`;
  }

  private _compactReadouts(sides: PairedPane[]): TemplateResult | typeof nothing {
    const mode = this._config?.compact_labels ?? "angles";
    // The graphic provides its own unknown-feedback fallback even when these
    // optional text readouts are hidden.
    if (mode === "none") return nothing;
    return html`<div class="compact-readouts ${mode === "names" ? "compact-names" : ""}">
      ${sides.map((pane) => html`<div class="side-${pane.graphicTone ?? "theme"}">
        <span class="compact-side-name" title=${pane.label}>
          <span class="dual-swatch" aria-hidden="true"></span>
          <span class="compact-side-label" aria-hidden="true">${pane.shortLabel ?? pane.label}</span>
          <span class="visually-hidden">${pane.label}</span>
        </span>
        ${mode === "angles" ? html`<span class="compact-position"
          title=${bedGraphicMotorOrder(pane.bed.motors, this._config?.show_lumbar_graphic === true).map((m) => `${this._motorName(m)} ${this._compactReadout(m) ?? "?"}`).join(" · ")}
        >${bedGraphicMotorOrder(pane.bed.motors, this._config?.show_lumbar_graphic === true)
          .filter((m) => m.angle || m.position || m.cover || m.estimate)
          .map((m) => this._compactReadout(m) ?? "?").join(" / ") ||
          localize(this.hass, "compact.no_position")}</span>` : nothing}
      </div>`)}
    </div>`;
  }

  // A compact readout labels an estimate as the percentage graphic does:
  // "≈ 42%", "Was ≈ 42%", or "?" when it is unknown or not calibrated.
  private _compactReadout(m: MotorEntity): string | undefined {
    if (m.angle || m.position || !m.estimate) return this._readout(m);
    return estimatedGraphicPanel(motorEstimate(this.hass, m), true, (k, p) => this._t(k, p))?.readout ?? "?";
  }

  private _available(entityId: string): boolean {
    const state = this._state(entityId)?.state;
    return state !== undefined && state !== "unavailable";
  }

  private _compactRecall(entityId: string, bed: BedEntities): void {
    this._hold.abandon();
    compactStopEntities(bed).forEach((id) => this._retainCompactTarget(id));
    this._press(entityId);
    this.requestUpdate();
  }

  private _stopCompact(bed?: BedEntities): void {
    const targets = [...new Set([
      ...(bed ? compactStopEntities(bed) : []),
      ...this._compactStopTargets.keys(),
    ])];
    this._hold.cancelForStopScope(targets);
    for (const id of targets) {
      if (!this._compactStopTargets.has(id)) this._retainCompactTarget(id);
    }
    for (const id of this._compactStopTargets.keys()) this._stopCompactTarget(id, id, bed !== undefined);
    if (this._compactStopTargets.size) this.requestUpdate();
  }

  private _stopCompactTarget(id: string, retainedTarget = id, explicit = false): void {
    const movement = this._compactStopTargets.get(retainedTarget);
    const hass = this.hass;
    if (!hass || (movement?.pending && !explicit)) return;
    if (movement) movement.pending++;
    const cover = id.startsWith("cover.");
    hass.callService(cover ? "cover" : "button", cover ? "stop_cover" : "press", {
      entity_id: id,
    }).then(() => {
      // A completed STOP must not forget movement started while it was pending.
      if (movement !== undefined &&
          this._compactStopTargets.get(retainedTarget) === movement) {
        this._compactStopTargets.delete(retainedTarget);
        this.requestUpdate();
      }
    }).catch(() => {
      // Keep failed targets available for another Stop, even after switching sides.
    }).finally(() => {
      if (movement) movement.pending--;
    });
  }

  private _retainCompactTarget(id: string): void {
    this._compactStopTargets.set(id, { target: holdTargetForEntity(this.hass, id), pending: 0 });
  }

  private _navigate = (): void => {
    const path = cardNavigationPath(this._config?.navigation_path);
    if (!path) return;
    this._hold.abandon();
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  };

  private _openDetails = async (): Promise<void> => {
    if (!this._config?.open_dialog) {
      this._navigate();
      return;
    }
    this._hold.abandon();
    if (!this._detailsCard) {
      this._detailsCard = document.createElement(this.localName) as AdjustableBedCard;
      this._detailsCard.setConfig(fullCardDialogConfig({ ...this._config, default_target: this._activePairedPane }));
    }
    this._detailsCard.hass = this.hass;
    this._detailsOpen = true;
    await this.updateComplete;
    const dialog = this.renderRoot.querySelector<HTMLDialogElement>(".bed-details-dialog");
    if (dialog && !dialog.open) dialog.showModal();
  };

  private _closeDetails = (): void => {
    if (!this._detailsOpen && !this._detailsCard) return;
    const dialog = this.renderRoot.querySelector<HTMLDialogElement>(".bed-details-dialog");
    if (dialog?.open) dialog.close();
    this._detailsCard?._resetPositionActions();
    this._detailsOpen = false;
    this._detailsCard = undefined;
  };

  private _detailsBackdrop = (event: MouseEvent): void => {
    if (event.target !== event.currentTarget) return;
    const bounds = (event.currentTarget as HTMLDialogElement).getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) this._closeDetails();
  };

  private _selectPairedPane(key: string): void {
    if (this._activePairedPane === key) return;
    // A tap move must stay in view, where a tap can stop it.
    this._hold.endTap();
    this._activePairedPane = key;
    this._resetPositionActions();
    this._synchronizationFailed = false;
  }

  // HA can change which side the card shows without calling setConfig, for
  // example when a pair is split. Ignore registry renames and display order.
  private _scopePositionActions(deviceId: string, pane?: string, panes?: PairedPane[]): void {
    const keys = panes?.map((p) => p.key).sort() ?? [];
    const sides = selectedSides(this.hass!, [deviceId, ...keys]);
    for (const [, id] of sides) {
      if (!this._watched.includes(id)) this._watched.push(id);
    }
    const scope = JSON.stringify([deviceId, pane, keys, sides]);
    const dialog = this._estimateDialog;
    if (scope !== this._positionScope || (dialog?.kind === "confirm" &&
        (!this._watched.includes(dialog.entityId) || this._actionTarget(dialog.entityId) !== dialog.target))) {
      this._positionScope = scope;
      this._resetPositionActions();
    }
  }

  private _resetPositionActions(): void {
    this._saveModeFor = undefined;
    this._savedEditFor = undefined;
    if (this._estimateDialog) this._closeEstimateDialog();
  }

  // Entity IDs can survive a change of receiver, side or memory assignment.
  private _actionAssignment(id: string): string {
    const entry = this.hass?.entities[id];
    const a = this.hass?.states[id]?.attributes;
    return JSON.stringify([entry?.device_id, !!entry?.hidden, a?.bed_side ?? a?.side,
      a?.card_role, a?.card_slot, a?.requires_confirmation]);
  }

  // A click can land after HA replaces the device registry but before Lit
  // renders it. Check the current pair even if this button hasn't moved.
  private _actionTarget(id: string): string {
    const device = this._config?.device_id;
    const hass = this.hass;
    const parent = hass && resolvePairedParentId(hass, device);
    const children = hass ? pairedChildDeviceIds(hass, parent).sort() : [];
    return JSON.stringify([this._actionAssignment(id), device, parent,
      !!(device && hass?.devices?.[device]), children,
      hass && parent && selectedSides(hass, [parent, ...children])]);
  }

  private _connectionStatus(bed: BedEntities): ConnectionStatus | undefined {
    if (!bed.connectivity) return undefined;
    const state = this._state(bed.connectivity);
    if (state?.attributes?.state_detail === "connecting") return "connecting";
    if (state?.state === "on") return "connected";
    return state?.attributes?.state_detail === "idle" ? "idle" : "disconnected";
  }

  private _connectionDot(bed: BedEntities): typeof nothing | TemplateResult {
    const status = this._connectionStatus(bed);
    if (!status) return nothing;
    return html`<span
      class="connection-dot ${status}"
      title=${localize(this.hass, `status.${status}`)}
    ></span>`;
  }

  private _pairedOverview(
    sidePanes: PairedPane[],
  ): typeof nothing | TemplateResult {
    const sides = sidePanes
      .map((pane) => ({ pane, graphic: this._graphicState(pane.bed) }))
      .filter(
        (item): item is { pane: PairedPane; graphic: BedGraphicState } =>
          item.graphic !== undefined,
      );
    if (sides.length < 2) return nothing;
    const [left, right] = sides;
    return html`
      <div class="graphic dual-graphic">
        ${renderDualBedGraphic({
          left: left.graphic,
          right: right.graphic,
        })}
      </div>
      <div class="dual-readouts">
        ${[left, right].map(
          ({ pane, graphic }, index) => html`
            <div class="dual-readout side-${index === 0 ? "left" : "right"}">
              <span class="dual-side-name">
                <span class="dual-swatch"></span>${pane.label}
              </span>
              <span class="dual-position">
                ${this._positionSummary(graphic)}
              </span>
            </div>
          `,
        )}
      </div>
      ${this._synchronizeSelector(left.pane, right.pane)}
    `;
  }

  private _synchronizeSelector(
    left: PairedPane,
    right: PairedPane,
  ): typeof nothing | TemplateResult {
    if (!left.synchronizationTarget || !right.synchronizationTarget)
      return nothing;
    const leftPlan = this._synchronizationPlan(left.bed, right.bed);
    const rightPlan = this._synchronizationPlan(right.bed, left.bed);
    if (leftPlan.length === 0 && rightPlan.length === 0) return nothing;

    const busy = this._synchronizingTo !== undefined;
    return html`
      <div class="dual-sync-row">
        <ha-icon icon="mdi:sync"></ha-icon>
        <span class="dual-sync-label">${localize(this.hass, "sync.label")}</span>
        <div class="dual-sync-actions">
          <button
            class="dual-sync-btn side-left ${
              this._synchronizingTo === "left" ? "is-active" : ""
            }"
            aria-label="${localize(this.hass, "sync.label")} ${left.label}"
            aria-busy=${this._synchronizingTo === "left" ? "true" : "false"}
            ?disabled=${busy || leftPlan.length === 0}
            @click=${() =>
              void this._synchronizePositions(left, right, "left")}
          >
            ${this._synchronizingTo === "left"
              ? html`<ha-icon class="dual-sync-spinner" icon="mdi:loading"></ha-icon>`
              : html`<span class="dual-swatch"></span>`}
            <span>${left.label}</span>
          </button>
          <button
            class="dual-sync-btn side-right ${
              this._synchronizingTo === "right" ? "is-active" : ""
            }"
            aria-label="${localize(this.hass, "sync.label")} ${right.label}"
            aria-busy=${this._synchronizingTo === "right" ? "true" : "false"}
            ?disabled=${busy || rightPlan.length === 0}
            @click=${() =>
              void this._synchronizePositions(left, right, "right")}
          >
            ${this._synchronizingTo === "right"
              ? html`<ha-icon class="dual-sync-spinner" icon="mdi:loading"></ha-icon>`
              : html`<span class="dual-swatch"></span>`}
            <span>${right.label}</span>
          </button>
        </div>
      </div>
      ${this._synchronizationFailed
        ? html`<div class="dual-sync-error" role="status">
            <ha-icon icon="mdi:alert-circle-outline"></ha-icon>
            <span>${localize(this.hass, "sync.incomplete")}</span>
          </div>`
        : nothing}
    `;
  }

  private _synchronizationPlan(
    source: BedEntities,
    target: BedEntities,
  ): { motor: string; position: number }[] {
    const targetMotors = new Map(
      target.motors.map((motor) => [motor.key, motor] as const),
    );
    const shared = source.motors.filter(
      (motor) =>
        SYNCHRONIZABLE_MOTORS.has(motor.key) &&
        targetMotors.has(motor.key) &&
        this._hasPositionFeedback(motor) &&
        this._hasPositionFeedback(targetMotors.get(motor.key)!),
    );
    if (shared.length === 0) return [];

    const plan = shared.map((motor) => ({
      motor: motor.key,
      position: this._angle(motor),
    }));
    // Never perform a partial synchronization. Both sides need live feedback
    // because the target-side seek also depends on its current position.
    if (
      plan.some((item) => item.position === undefined) ||
      shared.some(
        (motor) => this._angle(targetMotors.get(motor.key)!) === undefined,
      )
    )
      return [];
    return plan as { motor: string; position: number }[];
  }

  private _hasPositionFeedback(motor: MotorEntity): boolean {
    return motor.angle !== undefined || motor.position !== undefined;
  }

  private async _synchronizePositions(
    left: PairedPane,
    right: PairedPane,
    sourceSide: SynchronizeSide,
  ): Promise<void> {
    if (this._synchronizingTo || !this.hass) return;
    const source = sourceSide === "left" ? left : right;
    const target = sourceSide === "left" ? right : left;
    const serviceTarget = target.synchronizationTarget;
    if (!serviceTarget) return;
    const plan = this._synchronizationPlan(source.bed, target.bed);
    if (plan.length === 0) return;

    this._synchronizingTo = sourceSide;
    this._synchronizationFailed = false;
    try {
      await this.hass.callService(PLATFORM, "set_positions", {
        device_id: [serviceTarget.deviceId],
        positions: plan,
        ...(serviceTarget.side ? { side: serviceTarget.side } : {}),
      });
    } catch {
      this._synchronizationFailed = true;
    } finally {
      this._synchronizingTo = undefined;
    }
  }

  private _positionSummary(graphic: BedGraphicState): string {
    const motors =
      graphic.upperMotor === graphic.lowerMotor
        ? [graphic.upperMotor]
        : [graphic.upperMotor, ...(graphic.middleMotor ? [graphic.middleMotor] : []), graphic.lowerMotor];
    return motors
      .map((motor) => {
        const value = this._readout(motor);
        return value ? `${this._motorName(motor)} ${value}` : this._motorName(motor);
      })
      .join(" · ");
  }

  private _combinedLighting(
    parentBed: BedEntities,
    sidePanes: PairedPane[],
  ): typeof nothing | TemplateResult {
    // Prefer a native combined light when the protocol exposes one; it already
    // renders in the parent's normal Lighting section.
    if (this._hasLighting(parentBed)) return nothing;
    if (sidePanes.some(({ bed }) => this._usesLightToggleFallback(bed))) return nothing;
    const lights = sidePanes
      .map((pane) => this._mainLight(pane.bed))
      .filter((id): id is string => id !== undefined);
    if (lights.length === 0) return nothing;
    const onCount = lights.filter((id) => this._state(id)?.state === "on").length;
    const allOn = onCount === lights.length;
    const anyOn = onCount > 0;
    const statusKey = allOn
      ? "combined.on"
      : anyOn
        ? "combined.mixed"
        : "combined.off";
    const label = localize(this.hass, "combined.lights");
    // A light the bed cannot confirm reads unknown as off, so a toggle could
    // only ever send On: offer both commands instead.
    const unconfirmed = lights.some((id) => {
      const st = this._state(id);
      return st?.attributes.assumed_state === true || (st?.state !== "on" && st?.state !== "off");
    });
    if (unconfirmed) {
      const off = this._t("action.off");
      const on = this._t("action.on");
      return html`
        ${this._heading("section.lighting")}
        <div class="entity-row combined-entity-row" role="group" aria-label=${label}>
          <ha-icon class="icon" icon="mdi:lightbulb-group-outline"></ha-icon>
          <div class="entity-row-text">
            <span>${label}</span>
          </div>
          <button class="dialog-btn" aria-label=${`${label}: ${off}`}
            @click=${() => this._setEntities(lights, false)}>${off}</button>
          <button class="dialog-btn" aria-label=${`${label}: ${on}`}
            @click=${() => this._setEntities(lights, true)}>${on}</button>
        </div>
      `;
    }
    return html`
      ${this._heading("section.lighting")}
      <div class="entity-row combined-entity-row">
        <ha-icon
          class="icon ${anyOn ? "active" : ""}"
          icon="mdi:lightbulb-group-outline"
        ></ha-icon>
        <div class="entity-row-text">
          <span>${label}</span>
          <span class="secondary">${localize(this.hass, statusKey)}</span>
        </div>
        <button
          class="toggle ${anyOn ? "on" : ""} ${anyOn && !allOn ? "mixed" : ""}"
          role="switch"
          aria-label=${label}
          aria-checked=${allOn ? "true" : "false"}
          @click=${() => this._setEntities(lights, !allOn)}
        >
          <span class="knob"></span>
        </button>
      </div>
    `;
  }

  private _combinedBluetooth(
    sidePanes: PairedPane[],
  ): typeof nothing | TemplateResult {
    const connections = sidePanes
      .filter((pane) => pane.bed.connectivity)
      .map((pane) => ({ pane, entityId: pane.bed.connectivity! }));
    if (connections.length === 0) return nothing;
    return html`
      ${this._heading("section.bluetooth")}
      <div class="bluetooth-grid">
        ${connections.map(({ pane, entityId }) => {
          const status = this._connectionStatus(pane.bed)!;
          const state = this._state(entityId);
          const rssi = state?.attributes.rssi;
          return html`
            <div class="bluetooth-receiver" role="group" aria-label=${pane.label}>
            <button
              class="bluetooth-status ${status}"
              @click=${() => this._moreInfo(entityId)}
            >
              <ha-icon
                icon=${status === "connected"
                  ? "mdi:bluetooth-connect"
                  : status === "connecting"
                    ? "mdi:bluetooth-transfer"
                  : status === "idle"
                    ? "mdi:bluetooth"
                    : "mdi:bluetooth-off"}
              ></ha-icon>
              <span class="bluetooth-copy">
                <span>${pane.label}</span>
                <span class="bluetooth-detail">
                  ${localize(this.hass, `status.${status}`)}${
                    typeof rssi === "number" ? ` · ${rssi} dBm` : ""
                  }
                </span>
              </span>
            </button>
            <div class="tiles">
              ${pane.bed.connect ? this._tile(pane.bed.connect,
                () => this._press(pane.bed.connect!), { icon: "mdi:bluetooth-connect", cls: "success" }) : nothing}
              ${pane.bed.disconnect ? this._tile(pane.bed.disconnect,
                () => this._press(pane.bed.disconnect!), { icon: "mdi:bluetooth-off" }) : nothing}
            </div>
            </div>
          `;
        })}
      </div>
    `;
  }

  private _mainLight(bed: BedEntities): string | undefined {
    return bed.lights.light ?? bed.lights.switch;
  }

  private _usesLightToggleFallback(bed: BedEntities): boolean {
    const toggle = bed.lights.toggle;
    const main = this._mainLight(bed);
    if (!main || !toggle || this._state(toggle)?.attributes.light_toggle_fallback !== true) return false;
    const state = this._state(main)?.state;
    return state !== "on" && state !== "off";
  }

  private _hasLighting(bed: BedEntities): boolean {
    return hasLightingControls(bed.lights);
  }

  // Section keys in render order: the configured order first, then any default
  // sections the config didn't mention (so new sections are never dropped).
  private _orderedSections(): string[] {
    const cfg = this._config?.section_order;
    if (!cfg?.length) return [...SECTION_ORDER];
    const known = new Set<string>(SECTION_ORDER);
    const head = cfg.filter((k) => known.has(k));
    const tail = SECTION_ORDER.filter((k) => !head.includes(k));
    return [...head, ...tail];
  }

  // ---- sections -----------------------------------------------------------

  private _header(bed: BedEntities, titleDeviceId?: string): TemplateResult {
    // Three connectivity states. "idle" means the bed intentionally dropped the
    // BLE link (idle timeout / manual disconnect) and reconnects on demand on the
    // next command — surfaced via the sensor's `state_detail` attribute (issue
    // #385) so an expected disconnect doesn't read as a fault.
    const conn = this._connectionStatus(bed);
    const CONN_META = {
      connected: { cls: "ok", icon: "mdi:bluetooth-connect", key: "status.connected" },
      connecting: { cls: "connecting", icon: "mdi:bluetooth-transfer", key: "status.connecting" },
      idle: { cls: "idle", icon: "mdi:bluetooth", key: "status.idle" },
      disconnected: { cls: "off", icon: "mdi:bluetooth-off", key: "status.disconnected" },
    } as const;
    return html`
      <div class="header">
        <ha-icon class="header-icon" icon="mdi:bed-king-outline"></ha-icon>
        <span class="title">${this._title(titleDeviceId)}</span>
        ${
          conn === undefined
            ? nothing
            : html`
                <button
                  class="conn ${CONN_META[conn].cls}"
                  @click=${() => this._moreInfo(bed.connectivity!)}
                  title=${localize(this.hass, CONN_META[conn].key)}
                  aria-label=${localize(this.hass, CONN_META[conn].key)}
                >
                  <ha-icon icon=${CONN_META[conn].icon}></ha-icon>
                </button>
              `
        }
      </div>
    `;
  }

  private _graphic(
    bed: BedEntities,
    tone: BedGraphicTone = "theme",
  ): typeof nothing | TemplateResult {
    const graphic = this._graphicState(bed);
    if (!graphic) return nothing;
    return html`
      <div class="graphic">
        ${renderBedGraphic(graphic, tone)}
      </div>
    `;
  }

  private _graphicState(bed: BedEntities): BedGraphicState | undefined {
    const hass = this.hass;
    if (!hass) return undefined;
    const percentage = this._config?.show_percentage_graphic === true;
    const withPosition = bed.motors.filter((motor) => {
      const feedbackEntity = motor.angle ?? motor.position;
      const unit = this._state(feedbackEntity ?? "")?.attributes.unit_of_measurement;
      return unit === "°" || (percentage && unit === "%");
    });
    // Measured feedback wins. A bed without any is drawn from its estimates,
    // in an estimate style, never like measured feedback.
    const estimated = withPosition.length === 0;
    const panel = (motor: MotorEntity): BedGraphicPanel | undefined => estimated
      ? estimatedGraphicPanel(motorEstimate(hass, motor), percentage, (k, p) => this._t(k, p))
      : bedGraphicPanel(motor, hass, percentage);
    const graphicMotors = selectBedGraphicMotors(
      estimated ? bed.motors.filter((motor) => panel(motor) !== undefined) : withPosition,
    );
    if (!graphicMotors) return undefined;
    const { upper, lower } = graphicMotors;
    const lumbar = this._config?.show_lumbar_graphic === true;
    const middle = lumbar ? bed.motors.find((motor) => motor.key === "lumbar") : undefined;
    const upperPanel = panel(upper);
    const lowerPanel = panel(lower);
    // Missing data on either required panel must never look like a flat bed.
    // Unrelated motors (such as lumbar or tilt) do not gate the silhouette.
    if (!upperPanel || !lowerPanel) return undefined;
    const moving = !estimated && bed.motors.some((m) => {
      const s = m.cover ? this._state(m.cover)?.state : undefined;
      return s === "opening" || s === "closing";
    });
    return {
      upperMotor: upper,
      showLabels: this._config?.show_graphic_labels !== false,
      stackLabels: percentage || lumbar,
      lowerMotor: lower,
      middleMotor: middle,
      upper: { label: this._motorName(upper), ...upperPanel },
      lower: { label: this._motorName(lower), ...lowerPanel },
      middle: middle ? { label: this._motorName(middle), ...panel(middle) } : undefined,
      moving,
      ...(estimated ? { estimated: true } : {}),
    };
  }

  private _motors(
    bed: BedEntities,
    stopScope?: string[],
    remainingStopIds?: string[],
    estimate?: EstimateContext,
  ): typeof nothing | TemplateResult {
    const routedStopScope = stopScope ?? (bed.stop ? [bed.stop] : []);
    if (!motorsPresent(bed)) return nothing;
    const heldStop = bed.stop && heldButtonMotor(this.hass, bed.stop);
    const motors = bedGraphicMotorOrder(bed.motors, this._config?.show_lumbar_graphic === true).filter(motorHasControls);
    // Motors with movement controls open their position setter from the label.
    const positionRows = positionOnlyMotors(bed);
    const hasRows =
      motors.length > 0 || positionRows.length > 0 || !!bed.synchro || !!bed.controlSide ||
      !!bed.motorExtras?.length;
    const estimates = estimate ? this._contextEstimates(estimate) : [];
    return html`
      ${estimate && estimates.length ? this._estimateAlertTemplate(estimate, estimates) : nothing}
      ${hasRows ? this._positionHeading(estimates) : nothing}
      ${estimate?.side === "both" ? this._estimateOverview(estimate) : nothing}
      ${bed.controlSide ? this._moreInfoRow(bed.controlSide) : nothing}
      ${bed.synchro ? this._toggleRow(bed.synchro) : nothing}
      ${bed.motorExtras?.map((id) => id.startsWith("switch.") ? this._switchRow(id) : this._moreInfoRow(id))}
      ${
        motors.length
          ? html`<div class="rows">
              ${motors.map((m) => this._motorRow(
                m, bed.stop, false, routedStopScope, remainingStopIds,
              ))}
            </div>`
          : nothing
      }
      ${
        positionRows.length
          ? html`<div class="rows">
              ${positionRows.map((m) => this._moreInfoRow(m.position!))}
            </div>`
          : nothing
      }
      ${
        bed.stop && heldStop && heldStop.heldControl?.tapBeforeHold
          ? this._heldActionTile(bed.stop, heldStop, bed.stop, undefined, routedStopScope)
          : bed.stop
          ? html`<button class="stop-all" @click=${() => stopCardMotorHold(
              this._hold, bed.stop, routedStopScope, undefined, this.hass,
            )} ?data-armed=${this._hold.tapMoving}>
              <ha-icon icon="mdi:stop"></ha-icon>
              <span>${localize(this.hass, "action.stop_all")}</span>
            </button>`
          : nothing
      }
      ${bed.extraStops?.map((id) => html`<button class="stop-all" @click=${() => stopCardMotorHold(
        this._hold, id, [...routedStopScope, id], undefined, this.hass,
      )} ?data-armed=${this._hold.tapMoving}>
        <ha-icon icon="mdi:stop"></ha-icon>
        <span>${entityLabel(this.hass, id)}</span>
      </button>`)}
    `;
  }

  private _firmness(bed: BedEntities): typeof nothing | TemplateResult {
    if (bed.firmness.length === 0) return nothing;
    return html`
      ${this._heading("section.firmness")}
      <div class="rows">${bed.firmness.map((id) => this._moreInfoRow(id))}</div>
    `;
  }

  // `stopId` is the STOP entity for the bed this row belongs to (a side's own
  // stop for a paired side, the parent's stop_both for the combined block). It
  // is passed in rather than read from card-wide state, which during a paired
  // render would point at the parent for every side. It also backs the
  // press-and-hold release, so a hold on one side stops that side.
  private _motorRow(
    m: MotorEntity,
    stopId?: string,
    compact = false,
    stopScope?: string[],
    remainingStopIds?: string[],
  ): TemplateResult {
    const tapping = this._hold.tapDirection(m);
    const readout = tapping ? localize(this.hass, `tap.moving_${tapping}`) : this._readout(m);
    const positionEntity = m.position ?? m.estimate;
    const canStop = !!m.cover || !!stopId;
    const label = html`
      <span>${this._motorName(m)}</span>
      ${readout && !compact
        ? html`<span class="readout ${tapping ? "moving" : ""}">${readout}</span>`
        : nothing}
    `;
    return html`
      <div class="row">
        ${positionEntity
          ? html`<button
              class="row-label position-label"
              @click=${() => this._moreInfo(positionEntity)}
            >${label}</button>`
          : html`<div class="row-label">${label}</div>`}
        <div class="control-group">
          ${compact ? this._motorDirection(m, "down", stopId, stopScope, remainingStopIds) : nothing}
          ${this._motorDirection(m, "up", stopId, stopScope, remainingStopIds)}
          ${compact ? nothing : html`<button
            class="cg-btn"
            aria-label=${localize(this.hass, "action.motor_stop", { motor: this._motorName(m) })}
            @click=${() => this._motorStop(m, stopId, stopScope)}
            ?disabled=${!canStop}
          >
            <ha-icon icon="mdi:stop"></ha-icon>
          </button>`}
          ${compact ? nothing : this._motorDirection(m, "down", stopId, stopScope, remainingStopIds)}
        </div>
      </div>
    `;
  }

  private _motorDirection(
    m: MotorEntity,
    direction: "up" | "down",
    stopId?: string,
    stopScope?: string[],
    remainingStopIds?: string[],
  ): TemplateResult {
    const entityId = m.cover ?? m[direction];
    const canStop = !!m.cover || !!stopId;
    const coverFeatures = m.cover ? this.hass?.states[m.cover]?.attributes.supported_features : undefined;
    // Home Assistant CoverEntityFeature.OPEN and CLOSE.
    const directionFeature = direction === "up" ? 1 : 2;
    const coverDirectionDisabled = typeof coverFeatures === "number" &&
      (coverFeatures & directionFeature) === 0;
    // Without a cover, Stop or release control, letting go would send nothing.
    const disabled = !entityId || coverDirectionDisabled || (!canStop && !m.releaseButton) ||
      (this._config?.layout === "compact" && (!canStop || !this._available(entityId)));
    const asksFirst = !m.cover && !!entityId &&
      this.hass?.states[entityId]?.attributes.requires_confirmation === true;
    if (entityId && (m.singlePress || asksFirst)) {
      // One press each: no hold, pulse or tap move. A cover that runs on by
      // itself keeps going until Stop, and a button that asks first is confirmed.
      return html`
        <button class="cg-btn"
          aria-label=${localize(this.hass, `action.motor_${direction}`, { motor: this._motorName(m) })}
          @keydown=${(e: KeyboardEvent) => {
            // A held Enter repeats native clicks; one keypress is one press.
            if (e.repeat && (e.key === "Enter" || e.key === " ")) e.preventDefault();
          }}
          @click=${() => {
            if (!m.cover) return this._press(entityId);
            this._markCompactTarget(m, stopId);
            this._cover(m.cover, direction === "up" ? "open_cover" : "close_cover");
          }}
          ?disabled=${disabled}
        ><ha-icon icon=${`mdi:chevron-${direction}`}></ha-icon></button>`;
    }
    if (this._config?.tap_to_move === true && canTapMove(m, direction)) {
      // A click, not pointerdown, so a scroll that starts on the arrow never
      // starts the bed. Keyboard and assistive activation click too.
      const moving = this._hold.tapDirection(m) === direction;
      return html`
        <button class="cg-btn tap ${moving ? "moving" : ""}"
          aria-label=${localize(this.hass, `action.motor_${direction}`, { motor: this._motorName(m) })}
          aria-pressed=${moving ? "true" : "false"}
          @keydown=${(e: KeyboardEvent) => {
            // A held Enter repeats native clicks; one keypress is one tap.
            if (e.repeat && (e.key === "Enter" || e.key === " ")) e.preventDefault();
          }}
          @click=${() => this._tapMove(m, direction, stopId, stopScope, remainingStopIds)}
          ?disabled=${disabled && !moving}
        ><ha-icon icon=${`mdi:chevron-${direction}`}></ha-icon></button>`;
    }
    return html`
      <button class="cg-btn"
        aria-label=${localize(this.hass, `action.motor_${direction}`, { motor: this._motorName(m) })}
        @pointerdown=${(e: PointerEvent) => this._startHold(
          e, m, direction, stopId, stopScope, remainingStopIds,
        )}
        @pointerup=${(e: PointerEvent) => this._endPointerHold(e, m, stopId)}
        @pointercancel=${(e: PointerEvent) => this._endPointerHold(e, m, stopId)}
        @keydown=${(e: KeyboardEvent) => this._startHold(
          e, m, direction, stopId, stopScope, remainingStopIds,
        )}
        @keyup=${(e: KeyboardEvent) => this._endKeyHold(e, m, stopId)}
        @blur=${() => this._hold.endKeyboard(m, stopId, undefined, true)}
        @click=${(e: MouseEvent) => this._activateWithoutPointer(e, m, direction, stopId, stopScope)}
        ?disabled=${disabled}
      ><ha-icon icon=${`mdi:chevron-${direction}`}></ha-icon></button>`;
  }

  private _presets(bed: BedEntities): typeof nothing | TemplateResult {
    if (!presetsPresent(bed)) return nothing;
    return html`
      ${this._heading("section.presets")}
      <div class="tiles">
        ${bed.presets.map((id) => this._actionTile(id, bed.stop))}
        ${bed.presetSaves.map((id) => this._actionTile(id))}
      </div>
    `;
  }

  private _utility(bed: BedEntities): typeof nothing | TemplateResult {
    if (!utilityPresent(bed)) return nothing;
    return html`
      ${this._heading("section.utility")}
      <div class="tiles">
        ${bed.utility.map((id) => this._actionTile(id, bed.stop))}
      </div>
      ${bed.utilitySwitches?.map((id) => this._switchRow(id))}
      ${bed.utilitySelects?.map((id) => this._moreInfoRow(id))}
      ${bed.utilityNumbers?.map((id) => this._moreInfoRow(id))}
      ${bed.utilityStates?.map((id) => this._moreInfoRow(id))}
    `;
  }

  private _actionTile(
    entityId: string,
    stopId?: string,
    activate: () => void = () => this._press(entityId),
  ): TemplateResult {
    const held = heldButtonMotor(this.hass, entityId);
    return held ? this._heldActionTile(entityId, held, stopId) : this._tile(entityId, activate);
  }

  private _heldActionTile(
    entityId: string,
    motor: MotorEntity,
    stopId?: string,
    icon?: string,
    stopScope?: string[],
  ): TemplateResult {
    const isStop = entityId === stopId;
    const label = isStop ? localize(this.hass, "action.stop_all") : entityLabel(this.hass, entityId);
    // An audio key keeps the media row's icon-only button.
    const content = isStop
      ? html`<ha-icon icon="mdi:stop"></ha-icon><span>${label}</span>`
      : icon
      ? html`<ha-icon class="icon" icon=${icon}></ha-icon>`
      : html`${this._icon(entityId)}<span class="tile-label">${label}</span>`;
    return html`<button class=${isStop ? "stop-all held" : icon ? "tile audio-button held" : "tile held"}
      ?data-armed=${isStop && this._hold.tapMoving}
      aria-label=${label} title=${icon ? label : nothing}
      @pointerdown=${(e: PointerEvent) => this._startHold(e, motor, "up", stopId, stopScope)}
      @pointerup=${(e: PointerEvent) => this._endPointerHold(e, motor, stopId)}
      @pointercancel=${(e: PointerEvent) => this._endPointerHold(e, motor, stopId)}
      @keydown=${(e: KeyboardEvent) => this._startHold(e, motor, "up", stopId, stopScope)}
      @keyup=${(e: KeyboardEvent) => this._endKeyHold(e, motor, stopId)}
      @blur=${() => this._endHold(motor, stopId, true)}
      @click=${(e: MouseEvent) => this._activateWithoutPointer(e, motor, "up", stopId, stopScope)}
      ?disabled=${!(stopId || motor.releaseButton || hasHoldLease(motor, "up")) || !this._available(entityId)}>
      ${content}
    </button>`;
  }

  private _memory(bed: BedEntities): typeof nothing | TemplateResult {
    let slots = bed.memory;
    const selected = this._config?.memory_slots;
    if (selected && selected.length) {
      const want = new Set(selected.map(Number));
      slots = slots.filter((s) => want.has(s.slot));
    }
    const canSave =
      this._config?.memory_save !== false && slots.some((s) => s.save);
    const sectionKey = JSON.stringify(slots.map(({ slot, goto, save }) =>
      [slot, goto, save, save && this._actionAssignment(save)]));
    // Losing the controls must disarm Save even if they later return unchanged.
    if (this._saveModeFor && (!canSave || this._saveModeFor !== sectionKey)) {
      this._saveModeFor = undefined;
    }
    if (slots.length === 0) return nothing;
    const saveMode = this._saveModeFor === sectionKey;
    return html`
      <div class="section-heading heading-row">
        <span>${localize(this.hass, "section.memory")}</span>
        ${
          canSave
            ? html`<button
                class="set-btn ${saveMode ? "active" : ""}"
                @click=${() => this._toggleSaveMode(sectionKey)}
              >
                <ha-icon
                  icon=${saveMode ? "mdi:close" : "mdi:content-save-edit-outline"}
                ></ha-icon>
                <span>${localize(this.hass, saveMode ? "memory.cancel" : "memory.set")}</span>
              </button>`
            : nothing
        }
      </div>
      ${
        saveMode
          ? html`<div class="hint">${localize(this.hass, "memory.set_hint")}</div>`
          : nothing
      }
      <div class="tiles">${slots.map((s) => this._memoryTile(s, saveMode ? sectionKey : undefined, bed.stop))}</div>
    `;
  }

  private _memoryTile(slot: MemorySlot, saveKey?: string, stopId?: string): TemplateResult {
    const labelId = slot.goto ?? slot.save!;
    if (saveKey) {
      const { save } = slot;
      const target = save && this._actionTarget(save);
      return html`
        <button
          class="tile ${save ? "save-mode" : "is-disabled"}"
          ?disabled=${!save}
          @click=${() => {
            if (!save || this._saveModeFor !== saveKey) return;
            this._saveModeFor = undefined;
            if (this._actionTarget(save) === target) this._press(save);
          }}
        >
          <ha-icon class="icon" icon="mdi:content-save"></ha-icon>
          <span class="tile-label">${entityLabel(this.hass, labelId)}</span>
        </button>
      `;
    }
    // Only a real goto recalls; a save-only slot must not be saved by a plain
    // tap (that requires Save mode), so its tile is disabled here.
    const canRecall = !!slot.goto;
    if (canRecall) return this._actionTile(slot.goto!, stopId);
    return html`
      <button
        class="tile ${canRecall ? "" : "is-disabled"}"
        ?disabled=${!canRecall}
        @click=${() => slot.goto && this._press(slot.goto)}
      >
        ${this._icon(labelId)}
        <span class="tile-label">${entityLabel(this.hass, labelId)}</span>
      </button>
    `;
  }

  private _lighting(bed: BedEntities): typeof nothing | TemplateResult {
    const l = bed.lights;
    const main = l.light ?? l.switch;
    if (!lightingPresent(bed)) return nothing;
    const floor = main || l.state || l.level || l.numbers?.length || l.timer || l.toggle || l.cycle || l.timerMinutes || l.timerToggle || l.buttons?.length;
    return html`
      ${this._heading("section.lighting")}
      ${l.mood && floor ? this._subheading("lighting.floor") : nothing}
      ${main ? (this._usesLightToggleFallback(bed) ? this._moreInfoRow(main) : this._switchRow(main)) : nothing}
      ${l.switches?.map((id) => this._switchRow(id))}
      ${l.state ? this._moreInfoRow(l.state) : nothing}
      ${l.states?.map((id) => this._moreInfoRow(id))}
      ${l.level ? this._moreInfoRow(l.level) : nothing}
      ${l.numbers?.map((id) => this._moreInfoRow(id))}
      ${l.timer ? this._moreInfoRow(l.timer) : nothing}
      ${l.timerMinutes ? this._moreInfoRow(l.timerMinutes) : nothing}
      ${!l.timerAppliesImmediately && (l.timerMinutes || l.timerToggle)
        ? html`<div class="hint">${localize(this.hass, "lighting.timer_pending")}</div>`
        : nothing}
      ${
        l.toggle || l.cycle || l.timerToggle || l.buttons?.length
          ? html`<div class="tiles">
              ${l.toggle ? this._tile(l.toggle, () => this._press(l.toggle!)) : nothing}
              ${l.cycle ? this._tile(l.cycle, () => this._press(l.cycle!)) : nothing}
              ${l.timerToggle ? this._tile(l.timerToggle, () => this._press(l.timerToggle!)) : nothing}
              ${l.buttons?.map((id) => this._actionTile(id, bed.stop))}
            </div>`
          : nothing
      }
      ${l.mood ? html`
        ${this._subheading("lighting.mood")}
        ${l.mood.selects.map((id) => this._moreInfoRow(id))}
        ${l.mood.numbers.map((id) => this._moreInfoRow(id))}
        ${l.mood.toggle || l.mood.buttons?.length ? html`<div class="tiles">
          ${l.mood.toggle ? this._tile(l.mood.toggle, () => this._press(l.mood!.toggle!)) : nothing}
          ${l.mood.buttons?.map((id) => this._tile(id, () => this._press(id)))}
        </div>` : nothing}
      ` : nothing}
    `;
  }

  private _massage(bed: BedEntities): typeof nothing | TemplateResult {
    const m = bed.massage;
    if (!massagePresent(bed)) return nothing;
    return html`
      ${this._heading("section.massage")}
      ${
        m.buttons.length
          ? html`<div class="tiles">
              ${m.buttons.map((id) => this._actionTile(id, bed.stop))}
            </div>`
          : nothing
      }
      ${m.switches?.map((id) => this._switchRow(id))}
      ${m.numbers.map((id) => this._moreInfoRow(id))}
      ${m.selects?.map((id) => this._moreInfoRow(id))}
      ${m.states?.map((id) => this._moreInfoRow(id))}
      ${m.timer ? this._moreInfoRow(m.timer) : nothing}
    `;
  }

  private _audio(bed: BedEntities): typeof nothing | TemplateResult {
    if (!audioPresent(bed)) return nothing;
    const a = bed.audio;
    const playback = a.previous || a.play_pause || a.next;
    const volume = a.volume || a.volume_down || a.volume_up;
    return html`
      ${this._heading("section.audio")}
      ${a.player ? this._audioPlayer(a.player) : nothing}
      ${playback || volume ? html`
        <div class="audio-row">
          ${playback ? html`<div class="audio-buttons">
            ${a.previous ? this._audioButton(a.previous, "mdi:skip-previous", bed.stop) : nothing}
            ${a.play_pause ? this._audioButton(a.play_pause, "mdi:play-pause", bed.stop) : nothing}
            ${a.next ? this._audioButton(a.next, "mdi:skip-next", bed.stop) : nothing}
          </div>` : nothing}
          ${a.volume ? this._audioVolume(a.volume) : nothing}
          ${a.volume_down || a.volume_up ? html`<div class="audio-buttons">
            ${a.volume_down ? this._audioButton(a.volume_down, "mdi:minus", bed.stop) : nothing}
            ${a.volume_up ? this._audioButton(a.volume_up, "mdi:plus", bed.stop) : nothing}
          </div>` : nothing}
        </div>
      ` : nothing}
      ${a.switches.map((id) => this._switchRow(id))}
      ${a.selects.map((id) => this._moreInfoRow(id))}
      ${a.numbers.map((id) => this._moreInfoRow(id))}
      ${a.buttons.length ? html`<div class="tiles">
        ${a.buttons.map((id) => this._actionTile(id, bed.stop))}
      </div>` : nothing}
      ${a.states.map((id) => this._moreInfoRow(id))}
    `;
  }

  // The bed speaker: power, playback and volume for what it supports. Its
  // source, sound mode and repeat are in the more-info dialog.
  private _audioPlayer(entityId: string): TemplateResult {
    const st = this._state(entityId);
    const features = Number(st?.attributes.supported_features ?? 0);
    const has = (feature: number): boolean => (features & feature) !== 0;
    const disabled = !this._available(entityId);
    const key = (service: string, icon: string, label: string): TemplateResult => {
      const text = this._t(label);
      return html`<button class="tile audio-button" aria-label=${text} title=${text}
        ?disabled=${disabled} @click=${() => this._call("media_player", service, entityId)}>
        <ha-icon class="icon" icon=${icon}></ha-icon>
      </button>`;
    };
    const state = st?.state ?? "";
    const power = has(PLAYER.TURN_ON) || has(PLAYER.TURN_OFF);
    const known = ["off", "on", "playing", "paused"].includes(state);
    const level = st?.attributes.volume_level;
    // A volume the bed has not reported yet can still be set.
    const slider = has(PLAYER.VOLUME_SET);
    const percent = typeof level === "number" && Number.isFinite(level) ? Math.round(level * 100) : undefined;
    // The slider counts the bed's own volume steps, so every move changes the level.
    const stepSize = st?.attributes.volume_step;
    const ticks = typeof stepSize === "number" && stepSize > 0 && stepSize <= 1
      ? Math.round(1 / stepSize) : 100;
    const tick = typeof level === "number" && Number.isFinite(level) ? Math.round(level * ticks) : 0;
    const playback = has(PLAYER.PREVIOUS_TRACK) || has(PLAYER.PLAY) || has(PLAYER.PAUSE) ||
      has(PLAYER.NEXT_TRACK);
    const steps = !slider && has(PLAYER.VOLUME_STEP);
    const name = entityLabel(this.hass, entityId);
    return html`
      ${!power ? this._moreInfoRow(entityId)
        : known ? this._toggleRow(entityId, state !== "off") : this._switchRow(entityId)}
      ${playback || slider || steps ? html`<div class="audio-row">
        ${playback ? html`<div class="audio-buttons">
          ${has(PLAYER.PREVIOUS_TRACK) ? key("media_previous_track", "mdi:skip-previous", "audio.previous") : nothing}
          ${state !== "playing" && has(PLAYER.PLAY) ? key("media_play", "mdi:play", "audio.play") : nothing}
          ${state !== "paused" && state !== "off" && has(PLAYER.PAUSE)
            ? key("media_pause", "mdi:pause", "audio.pause") : nothing}
          ${has(PLAYER.NEXT_TRACK) ? key("media_next_track", "mdi:skip-next", "audio.next") : nothing}
        </div>` : nothing}
        ${slider ? html`<label class="audio-volume">
          <span class="audio-volume-label">
            <span>${name}</span>
            <span aria-hidden="true">${percent === undefined ? "–" : `${percent}%`}</span>
          </span>
          <input type="range" aria-label=${name} min="0" max=${ticks} step="1"
            .value=${String(tick)} ?disabled=${disabled}
            @change=${(e: Event) => {
              const input = e.currentTarget as HTMLInputElement;
              const requested = input.valueAsNumber / ticks;
              // The thumb shows the reported level; the bed's reply moves it.
              input.value = String(tick);
              this._call("media_player", "volume_set", entityId, { volume_level: requested });
            }} />
        </label>` : nothing}
        ${steps ? html`<div class="audio-buttons">
          ${key("volume_down", "mdi:minus", "audio.volume_down")}
          ${key("volume_up", "mdi:plus", "audio.volume_up")}
        </div>` : nothing}
      </div>` : nothing}
    `;
  }

  private _audioButton(entityId: string, icon: string, stopId?: string): TemplateResult {
    // A key the bed repeats while held keeps its press-and-hold.
    const held = heldButtonMotor(this.hass, entityId);
    if (held) return this._heldActionTile(entityId, held, stopId, icon);
    const label = entityLabel(this.hass, entityId);
    return html`<button class="tile audio-button"
      aria-label=${label} title=${label} ?disabled=${!this._available(entityId)}
      @click=${() => this._press(entityId)}>
      <ha-icon class="icon" icon=${icon}></ha-icon>
    </button>`;
  }

  private _audioVolume(entityId: string): TemplateResult {
    const state = this._state(entityId);
    const { min, max, step } = state?.attributes ?? {};
    if (typeof min !== "number" || typeof max !== "number" || typeof step !== "number" ||
        ![min, max, step].every(Number.isFinite) || min >= max || step <= 0) {
      return this._moreInfoRow(entityId);
    }
    const value = Number(state?.state);
    const name = entityLabel(this.hass, entityId);
    return html`<label class="audio-volume">
      <span class="audio-volume-label">
        <span>${name}</span>
        <span aria-hidden="true">${this._stateText(entityId)}</span>
      </span>
      <input type="range" aria-label=${name} min=${min} max=${max} step=${step}
        .value=${String(Number.isFinite(value) ? value : min)}
        ?disabled=${!this._available(entityId)}
        @change=${(e: Event) => this._call("number", "set_value", entityId, {
          value: (e.currentTarget as HTMLInputElement).valueAsNumber,
        })} />
    </label>`;
  }

  private _climate(bed: BedEntities): typeof nothing | TemplateResult {
    const items = climateEntities(bed);
    if (items.length === 0) return nothing;
    // A fan or cooling key is pressed, not looked at.
    const buttons = items.filter((id) => id.startsWith("button."));
    return html`
      ${this._heading("section.climate")}
      ${buttons.length
        ? html`<div class="tiles">
            ${buttons.map((id) => this._actionTile(id, bed.stop))}
          </div>`
        : nothing}
      ${items.filter((id) => !buttons.includes(id)).map((id) => this._moreInfoRow(id))}
    `;
  }

  private _connection(bed: BedEntities): typeof nothing | TemplateResult {
    if (!bed.connect && !bed.disconnect) return nothing;
    return html`
      ${this._heading("section.connection")}
      <div class="tiles">
        ${bed.connect ? this._tile(bed.connect, () => this._press(bed.connect!), { icon: "mdi:bluetooth-connect", cls: "success" }) : nothing}
        ${bed.disconnect ? this._tile(bed.disconnect, () => this._press(bed.disconnect!), { icon: "mdi:bluetooth-off" }) : nothing}
      </div>
    `;
  }

  // ---- building blocks ----------------------------------------------------

  private _heading(key: string): TemplateResult {
    return html`<div class="section-heading">${localize(this.hass, key)}</div>`;
  }

  private _subheading(key: string): TemplateResult {
    return html`<div class="lighting-heading">${localize(this.hass, key)}</div>`;
  }

  private _tile(
    entityId: string,
    onClick: () => void,
    opts: { cls?: string; icon?: string } = {},
  ): TemplateResult {
    return html`
      <button class="tile ${opts.cls ?? ""}" @click=${onClick}>
        ${this._icon(entityId, opts.icon)}
        <span class="tile-label">${entityLabel(this.hass, entityId)}</span>
      </button>
    `;
  }

  // Activate a row from the keyboard (Enter/Space) for non-pointer users. Only
  // handle events that originate on the row itself, so key presses on the inner
  // toggle button don't also open more-info.
  private _onRowKey(e: KeyboardEvent, action: () => void): void {
    if (e.target !== e.currentTarget) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      action();
    }
  }

  private _toggleRow(entityId: string, on = this._state(entityId)?.state === "on"): TemplateResult {
    const name = entityLabel(this.hass, entityId);
    // The switch sits beside the details button, never inside it, so each
    // control has its own role and name.
    return html`
      <div class="entity-row" @click=${() => this._moreInfo(entityId)}>
        <button class="entity-row-details" @click=${(e: Event) => {
          e.stopPropagation();
          this._moreInfo(entityId);
        }}>
          ${this._icon(entityId)}
          <div class="entity-row-text">
            <span>${name}</span>
            <span class="secondary">${this._stateText(entityId)}</span>
          </div>
        </button>
        <button
          class="toggle ${on ? "on" : ""}"
          role="switch"
          aria-label=${name}
          aria-checked=${on ? "true" : "false"}
          @click=${(e: Event) => {
            e.stopPropagation();
            this._toggle(entityId);
          }}
        >
          <span class="knob"></span>
        </button>
      </div>
    `;
  }

  // A switch whose state the bed cannot confirm gets separate On and Off
  // controls: a toggle would read unknown as off and only ever send On.
  private _switchRow(entityId: string): TemplateResult {
    const st = this._state(entityId);
    if (st?.attributes.assumed_state !== true && (st?.state === "on" || st?.state === "off"))
      return this._toggleRow(entityId);
    // An assumed or unknown state gets explicit On and Off, for a switch or a light.
    const domain = entityId.split(".", 1)[0];
    const name = entityLabel(this.hass, entityId);
    const off = this._t("action.off");
    const on = this._t("action.on");
    return html`
      <div class="entity-row" role="group" aria-label=${name}>
        <button class="entity-row-details" aria-label=${name} @click=${() => this._moreInfo(entityId)}>
          ${this._icon(entityId)}
          <span class="entity-row-text">
            <span>${name}</span>
            <span class="secondary">${this._stateText(entityId)}</span>
          </span>
        </button>
        <button class="dialog-btn" aria-label=${`${name}: ${off}`}
          @click=${() => this._call(domain, "turn_off", entityId)}>${off}</button>
        <button class="dialog-btn" aria-label=${`${name}: ${on}`}
          @click=${() => this._call(domain, "turn_on", entityId)}>${on}</button>
      </div>
    `;
  }

  private _moreInfoRow(entityId: string): TemplateResult {
    const name = entityLabel(this.hass, entityId);
    return html`
      <div
        class="entity-row"
        role="button"
        tabindex="0"
        @click=${() => this._moreInfo(entityId)}
        @keydown=${(e: KeyboardEvent) =>
          this._onRowKey(e, () => this._moreInfo(entityId))}
      >
        ${this._icon(entityId)}
        <div class="entity-row-text">
          <span>${name}</span>
        </div>
        <span class="secondary value">${this._stateText(entityId)}</span>
      </div>
    `;
  }

  private _icon(entityId: string, fallback?: string): TemplateResult {
    const st = this._state(entityId);
    if (st) {
      return html`<ha-state-icon
        class="icon"
        .hass=${this.hass}
        .stateObj=${st}
      ></ha-state-icon>`;
    }
    return html`<ha-icon class="icon" icon=${fallback ?? "mdi:bed"}></ha-icon>`;
  }

  private _notice(key: string): TemplateResult {
    this._resetPositionActions();
    return html`<ha-card><div class="notice">${localize(this.hass, key)}</div></ha-card>`;
  }

  // ---- estimated positions (#601) -------------------------------------------

  private _estimateSideKey(bed: BedEntities, index: number): string {
    const ids = [bed.estimateRemote, bed.stop, ...bed.motors.flatMap((m) => [m.estimate, m.reference])];
    for (const id of ids) {
      const side = id ? this._state(id)?.attributes.bed_side : undefined;
      if (side === "left" || side === "right") return side;
    }
    return index === 0 ? "left" : "right";
  }

  private _t(key: string, params?: Record<string, string>): string {
    return localize(this.hass, key, params);
  }

  private _contextEstimates(ctx: EstimateContext): MotorEstimate[] {
    return ctx.sides.flatMap((side) => bedEstimates(this.hass, side.motors));
  }

  private _estimatesByKey(ctx: EstimateContext): Record<string, MotorEstimate[]> {
    return Object.fromEntries(
      ctx.sides.map((side) => [side.key, bedEstimates(this.hass, side.motors)]),
    );
  }

  private _estimateService(
    service: string,
    ctx: EstimateContext,
    data: Record<string, unknown> = {},
  ): Promise<unknown> {
    return (
      this.hass?.callService(PLATFORM, service, {
        device_id: ctx.deviceId,
        ...(ctx.side ? { side: ctx.side } : {}),
        ...data,
      }) ?? Promise.resolve()
    );
  }

  private _toast(message: string): void {
    this.dispatchEvent(new CustomEvent("hass-notification", {
      detail: { message }, bubbles: true, composed: true,
    }));
  }

  private _positionHeading(estimates: MotorEstimate[]): TemplateResult {
    const chip = estimateChip(estimates);
    if (!chip) return this._heading("section.position");
    return html`<div class="section-heading heading-row">
      <span>${this._t("section.position")}</span>
      <span class="estimate-chip chip-${chip}">${this._t(`estimate.chip_${chip}`)}</span>
    </div>`;
  }

  private _estimateValues(estimates: MotorEstimate[]): string {
    return estimates
      .map((e) => `${this._motorName({ key: e.motor })} ${estimateReadout(
        { ...e, state: e.percent === undefined ? "unknown" : "tracking" },
        (k, p) => this._t(k, p),
      )}`)
      .join(", ");
  }

  private _estimateAlertTemplate(
    ctx: EstimateContext,
    estimates: MotorEstimate[],
  ): typeof nothing | TemplateResult {
    const alert = estimateAlert(estimates);
    if (!alert) return nothing;
    let text: string;
    let actions: TemplateResult;
    const reference = html`<button class="set-btn" @click=${() => this._openReference(ctx)}>
      ${this._t("estimate.set_reference")}</button>`;
    if (alert.kind === "calibrate") {
      text = this._t("estimate.alert_calibrate");
      actions = html`<button class="set-btn" @click=${this._openSettings}>
        ${this._t("estimate.calibrate_now")}</button>`;
    } else if (alert.kind === "unconfirmed") {
      text = this._t("estimate.alert_unconfirmed", {
        values: this._estimateValues(alert.estimates),
      });
      actions = html`<button class="set-btn" @click=${() =>
        void this._estimateService("estimate_confirm_unchanged", ctx).catch(() => undefined)}>
        ${this._t("estimate.unchanged")}</button>${reference}`;
    } else {
      const reasonKey = `estimate.reason_${alert.reason ?? "not_referenced"}`;
      const reason = this._t(reasonKey);
      text = this._t("estimate.alert_unknown", {
        reason: reason === reasonKey ? this._t("estimate.reason_not_referenced") : reason,
      });
      actions = reference;
    }
    return html`<div class="estimate-alert alert-${alert.kind}" role="status">
      <ha-icon icon=${alert.kind === "calibrate" ? "mdi:tune-variant" : "mdi:alert-outline"}></ha-icon>
      <span class="estimate-alert-text">${text}</span>
      <div class="estimate-alert-actions">${actions}</div>
    </div>`;
  }

  // Both tab of a pair: each side's estimate, and a reference action for a side
  // that is not tracking.
  private _estimateOverview(ctx: EstimateContext): typeof nothing | TemplateResult {
    const rows = ctx.sides.flatMap((side) => {
      const estimates = bedEstimates(this.hass, side.motors);
      return estimates.length ? [{ side, estimates }] : [];
    });
    if (rows.length === 0) return nothing;
    return html`<div class="estimate-overview">
      ${rows.map(({ side, estimates }) => html`<div class="estimate-overview-row">
        <span class="estimate-overview-side">${side.label}</span>
        ${allTracking(estimates)
          ? html`<span>${estimates.map((e) => `${this._motorName({ key: e.motor })} ${estimateReadout(e, (k, p) => this._t(k, p))}`).join(" · ")}</span>`
          : html`<span>${this._t("estimate.unknown")} ·
              <button class="link-btn" @click=${() => this._openReference({
                deviceId: side.deviceId, paired: true, sides: [side],
                savedPositions: ctx.savedPositions,
              })}>${this._t("estimate.set_reference")}</button></span>`}
      </div>`)}
    </div>`;
  }

  private _savedPositions(ctx: EstimateContext): typeof nothing | TemplateResult {
    if (!ctx.savedPositions) return nothing;
    const estimates = this._contextEstimates(ctx);
    const positions = positionsForPane(
      savedPositions(this.hass, ctx.savedPositions),
      ctx.sides.map((side) => side.key),
    );
    if (estimates.length === 0 && positions.length === 0) return nothing;
    const byKey = this._estimatesByKey(ctx);
    const editing = this._savedEditFor === ctx.deviceId;
    const canSave = allTracking(estimates);
    const sides = ctx.sides.map((side) => byKey[side.key] ?? []);
    return html`
      <div class="section-heading heading-row">
        <span>${this._t("section.saved_positions")}</span>
        ${positions.length
          ? html`<button class="set-btn ${editing ? "active" : ""}"
              @click=${() => { this._savedEditFor = editing ? undefined : ctx.deviceId; }}>
              <ha-icon icon=${editing ? "mdi:check" : "mdi:pencil-outline"}></ha-icon>
              <span>${this._t(editing ? "estimate.done" : "estimate.edit")}</span>
            </button>`
          : nothing}
      </div>
      ${editing ? html`<div class="hint">${this._t("estimate.edit_hint")}</div>` : nothing}
      <div class="tiles">
        ${positions.map((position) => {
          const recallable = canRecall(position, byKey);
          const scope = ctx.paired ? positionScope(position) : "bed";
          return html`<button
            class="tile ${editing ? "save-mode" : ""} ${!editing && !recallable ? "is-disabled" : ""}"
            ?disabled=${!editing && !recallable}
            @click=${() => editing ? this._openEdit(ctx, position) : this._recall(ctx, position)}>
            <ha-icon class="icon" icon=${editing ? "mdi:pencil-outline" : "mdi:bookmark-outline"}></ha-icon>
            <span class="tile-label">${position.name}</span>
            ${scope !== "bed" ? html`<span class="tile-sublabel">${this._t(`estimate.scope_${scope}`)}</span>` : nothing}
          </button>`;
        })}
        ${editing ? nothing : (ctx.matchSides ?? []).map((id) => this._matchTile(id, sides))}
        <button class="tile ${canSave ? "" : "is-disabled"}" ?disabled=${!canSave}
          @click=${() => { this._estimateDialog = { kind: "save", ctx, name: "", button: true }; }}>
          <ha-icon class="icon" icon="mdi:bookmark-plus-outline"></ha-icon>
          <span class="tile-label">${this._t("estimate.save")}</span>
        </button>
      </div>
      <div class="hint estimate-footer">${this._t("estimate.footer")}</div>
    `;
  }

  // Moves one side of a pair to the other's estimate, like a saved position does.
  private _matchTile(entityId: string, sides: MotorEstimate[][]): TemplateResult {
    // An unavailable button publishes no motors, so it stays disabled too.
    const enabled = canMatch(this._state(entityId)?.attributes.motors, sides);
    return html`<button class="tile ${enabled ? "" : "is-disabled"}" ?disabled=${!enabled}
      @click=${() => { this._hold.abandon(); this._call("button", "press", entityId); }}>
      ${this._icon(entityId)}
      <span class="tile-label">${entityLabel(this.hass, entityId)}</span>
    </button>`;
  }

  private _recall(ctx: EstimateContext, position: SavedPosition): void {
    this._hold.abandon();
    void this._estimateService("estimate_recall_position", { ...ctx, side: undefined }, { position: position.id })
      .then(() => this._toast(this._t("estimate.recalled", { name: position.name })))
      .catch(() => undefined);
  }

  private _openReference(ctx: EstimateContext): void {
    this._estimateDialog = { kind: "reference", ctx, choice: "flat", phase: "choose" };
  }

  private _openEdit(ctx: EstimateContext, position: SavedPosition): void {
    this._estimateDialog = {
      kind: "edit", ctx, position, name: position.name, button: position.button,
    };
  }

  private _openSettings = (): void => {
    this._hold.abandon();
    history.pushState(null, "", "/config/integrations/integration/adjustable_bed");
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  };

  private _closeEstimateDialog = (): void => {
    // Closing the element itself lets the browser return focus to the control
    // that opened it. Its close event comes back here once the state is gone.
    const element = this.renderRoot?.querySelector?.("dialog.estimate-dialog") as
      | HTMLDialogElement | null | undefined;
    if (element?.open) element.close();
    const dialog = this._estimateDialog;
    // Closing never leaves a lowering running: the dialog covers the Stop controls.
    if (dialog?.kind === "reference" && dialog.phase === "lowering") this._stopEstimate(dialog.ctx);
    this._estimateDialog = undefined;
  };

  private _stopEstimate(ctx: EstimateContext): void {
    void this._estimateService("stop_all", ctx).catch(() => undefined);
  }

  protected override updated(changed: PropertyValues): void {
    super.updated(changed);
    const dialog = this.renderRoot?.querySelector?.("dialog.estimate-dialog") as
      | HTMLDialogElement
      | null
      | undefined;
    if (dialog && !dialog.open) dialog.showModal();
  }

  private _estimateDialogTemplate(): typeof nothing | TemplateResult {
    const dialog = this._estimateDialog;
    if (!dialog) return nothing;
    const body =
      dialog.kind === "confirm"
        ? this._confirmDialog(dialog.entityId)
        : dialog.kind === "reference"
        ? this._referenceDialog(dialog)
        : dialog.kind === "save"
          ? this._saveDialog(dialog)
          : this._editDialog(dialog);
    return html`<dialog class="estimate-dialog" @close=${this._closeEstimateDialog}>
      ${body}
    </dialog>`;
  }

  private _confirmDialog(entityId: string): TemplateResult {
    const pending = this._estimateDialog;
    const action = entityLabel(this.hass, entityId);
    // Only a save replaces something; a reset or clear says what it sends.
    const attributes = this.hass?.states[entityId]?.attributes;
    const save = attributes?.card_role === "save";
    // An action with more to know before confirming names its own text.
    const question = attributes?.confirmation_key
      ? `confirm.${attributes.confirmation_key}`
      : save ? "action.confirm" : "action.confirm_send";
    return html`
      <p>${this._t(question, { action })}</p>
      <div class="dialog-actions">
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" @click=${() => {
          if (pending?.kind !== "confirm" || this._estimateDialog !== pending) return;
          this._closeEstimateDialog();
          if (this._actionTarget(entityId) === pending.target) this._sendPress(entityId, true);
        }}>${action}</button>
      </div>`;
  }

  private _dialogMotors(ctx: EstimateContext): string[] {
    const motors = this._contextEstimates(ctx)
      .filter((e) => e.state !== "not_calibrated")
      .map((e) => e.motor);
    return [...new Set(motors)];
  }

  private _updateDialog(current: EstimateDialog, next: EstimateDialog): void {
    if (this._estimateDialog === current) this._estimateDialog = next;
  }

  private _referenceDialog(
    dialog: Extract<EstimateDialog, { kind: "reference" }>,
  ): TemplateResult {
    const motors = this._dialogMotors(dialog.ctx);
    const names = motors.map((m) => this._motorName({ key: m })).join(", ");
    const choices = [
      { value: "flat", title: this._t("estimate.ref_flat"), detail: this._t(motors.length === 1 ? "estimate.ref_flat_detail_one" : "estimate.ref_flat_detail", { motors: names }) },
      { value: "lower", title: this._t("estimate.ref_lower"), detail: this._t("estimate.ref_lower_detail") },
      ...(motors.length > 1 ? motors.map((m) => ({
        value: `only:${m}`,
        title: this._t("estimate.ref_only", { motor: this._motorName({ key: m }) }),
        detail: this._t("estimate.ref_only_detail"),
      })) : []),
    ];
    const startLowering = dialog.choice === "lower" && dialog.phase === "choose";
    const selected = dialog.choice.startsWith("only:") ? [dialog.choice.slice(5)] : motors;
    const confirm = (): void => {
      if (this._estimateDialog !== dialog || dialog.phase === "lowering") return;
      if (startLowering) {
        const lowering = { ...dialog, phase: "lowering" as const };
        this._estimateDialog = lowering;
        // Confirming flat is offered only once the lowering has finished.
        void this._estimateService("lower_to_flat", dialog.ctx).then(
          () => {
            if (this._estimateDialog === lowering) this._estimateDialog = { ...dialog, phase: "lowered" };
          },
          () => {
            if (this._estimateDialog === lowering) this._estimateDialog = { ...dialog, phase: "choose" };
          },
        );
        return;
      }
      void this._estimateService("estimate_set_reference", dialog.ctx, { motors: selected })
        .catch(() => undefined);
      this._estimateDialog = undefined;
    };
    const text = dialog.phase === "lowering"
      ? "estimate.ref_lowering_running"
      : dialog.phase === "lowered" ? "estimate.ref_lowering" : "estimate.ref_text";
    return html`
      <h2>${this._t("estimate.ref_title")}</h2>
      <p class="dialog-text">${this._t(text)}</p>
      ${dialog.phase !== "choose" ? nothing : html`<div class="dialog-choices" role="radiogroup">
        ${choices.map((choice) => html`<label class="dialog-choice">
          <input type="radio" name="reference" .checked=${dialog.choice === choice.value}
            @change=${() => this._updateDialog(dialog, { ...dialog, choice: choice.value })} />
          <span><strong>${choice.title}</strong><span class="dialog-detail">${choice.detail}</span></span>
        </label>`)}
      </div>`}
      <div class="dialog-actions">
        ${dialog.phase === "lowering"
          ? html`<button class="dialog-btn danger" @click=${() => {
              if (this._estimateDialog !== dialog) return;
              this._stopEstimate(dialog.ctx);
              this._estimateDialog = { ...dialog, phase: "choose" };
            }}>${this._t("action.stop")}</button>`
          : nothing}
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" ?disabled=${dialog.phase === "lowering"} @click=${confirm}>
          ${this._t(startLowering ? "estimate.ref_lower_start" : "estimate.ref_confirm")}</button>
      </div>`;
  }

  private _estimateList(ctx: EstimateContext): TemplateResult {
    return html`<div class="dialog-values">
      ${ctx.sides.flatMap((side) => bedEstimates(this.hass, side.motors).map((e) => html`
        <div class="dialog-value"><span>${ctx.paired ? `${side.label} ` : ""}${this._motorName({ key: e.motor })}</span>
          <span>${estimateReadout(e, (k, p) => this._t(k, p))}</span></div>`))}
    </div>`;
  }

  private _saveDialog(dialog: Extract<EstimateDialog, { kind: "save" }>): TemplateResult {
    const name = dialog.name.trim();
    const save = (): void => {
      if (this._estimateDialog !== dialog || !name) return;
      void this._estimateService("estimate_save_position", dialog.ctx, {
        name, create_button: dialog.button,
      }).catch(() => undefined);
      this._estimateDialog = undefined;
    };
    return html`
      <h2>${this._t("estimate.save_title")}</h2>
      <label class="dialog-field"><span>${this._t("estimate.name")}</span>
        <input type="text" maxlength="40" .value=${dialog.name}
          @input=${(e: Event) => this._updateDialog(dialog, { ...dialog, name: (e.target as HTMLInputElement).value })} />
      </label>
      ${this._estimateList(dialog.ctx)}
      <label class="dialog-check">
        <input type="checkbox" .checked=${dialog.button}
          @change=${(e: Event) => this._updateDialog(dialog, { ...dialog, button: (e.target as HTMLInputElement).checked })} />
        <span><strong>${this._t("estimate.create_button")}</strong>
          <span class="dialog-detail">${this._t("estimate.create_button_detail")}</span></span>
      </label>
      <p class="dialog-text">${this._t("estimate.save_note")}</p>
      <div class="dialog-actions">
        <button class="dialog-btn" @click=${this._closeEstimateDialog}>${this._t("memory.cancel")}</button>
        <button class="dialog-btn primary" ?disabled=${!name} @click=${save}>${this._t("estimate.save_confirm")}</button>
      </div>`;
  }

  private _editDialog(dialog: Extract<EstimateDialog, { kind: "edit" }>): TemplateResult {
    const { position, ctx } = dialog;
    const byKey = this._estimatesByKey(ctx);
    const covered = Object.keys(position.beds);
    const canUpdate = covered.every((key) => allTracking(byKey[key] ?? []));
    const name = dialog.name.trim();
    const run = (service: string, data: Record<string, unknown> = {}): void => {
      if (this._estimateDialog !== dialog) return;
      void this._estimateService(service, { ...ctx, side: undefined }, {
        position: position.id, ...data,
      }).catch(() => undefined);
      this._estimateDialog = undefined;
    };
    // Moving keeps the dialog open, so a position can move several places.
    const listed = positionsForPane(
      savedPositions(this.hass, ctx.savedPositions),
      ctx.sides.map((side) => side.key),
    );
    const place = listed.findIndex((item) => item.id === position.id);
    const move = (direction: "earlier" | "later"): void => {
      if (this._estimateDialog !== dialog) return;
      void this._estimateService("estimate_move_position", { ...ctx, side: undefined }, {
        position: position.id, direction,
      }).catch(() => undefined);
    };
    const label = (key: string): string =>
      key === "bed" ? "" : `${this._t(`card.${key}_side`)} `;
    return html`
      <h2>${this._t("estimate.edit_title", { name: position.name })}</h2>
      <label class="dialog-field"><span>${this._t("estimate.name")}</span>
        <input type="text" maxlength="40" .value=${dialog.name}
          @input=${(e: Event) => this._updateDialog(dialog, { ...dialog, name: (e.target as HTMLInputElement).value })} />
      </label>
      <div class="dialog-values">
        <div class="dialog-value dialog-value-head"><span></span>
          <span>${this._t("estimate.saved")}</span><span>${this._t("estimate.now")}</span></div>
        ${Object.entries(position.beds).flatMap(([key, motors]) =>
          Object.entries(motors).map(([motor, value]) => {
            const now = byKey[key]?.find((e) => e.motor === motor);
            return html`<div class="dialog-value">
              <span>${label(key)}${this._motorName({ key: motor })}</span>
              <span>${Math.round(value)}%</span>
              <span>${now ? estimateReadout(now, (k, p) => this._t(k, p)) : "-"}</span>
            </div>`;
          }))}
      </div>
      ${listed.length > 1 ? html`<div class="dialog-order">
        <button class="dialog-btn" ?disabled=${place <= 0}
          @click=${() => move("earlier")}>${this._t("estimate.move_earlier")}</button>
        <button class="dialog-btn" ?disabled=${place < 0 || place >= listed.length - 1}
          @click=${() => move("later")}>${this._t("estimate.move_later")}</button>
      </div>` : nothing}
      <label class="dialog-check">
        <input type="checkbox" .checked=${dialog.button}
          @change=${(e: Event) => this._updateDialog(dialog, { ...dialog, button: (e.target as HTMLInputElement).checked })} />
        <span><strong>${this._t("estimate.create_button")}</strong>
          <span class="dialog-detail">${this._t("estimate.create_button_detail")}</span></span>
      </label>
      ${canUpdate ? nothing : html`<p class="dialog-text">${this._t("estimate.update_blocked")}</p>`}
      <div class="dialog-actions">
        <button class="dialog-btn danger" @click=${() => run("estimate_delete_position")}>${this._t("estimate.delete")}</button>
        <button class="dialog-btn" ?disabled=${!canUpdate} @click=${() => run("estimate_update_position")}>${this._t("estimate.update")}</button>
        <button class="dialog-btn primary" ?disabled=${!name}
          @click=${() => run("estimate_rename_position", { name, create_button: dialog.button })}>${this._t("estimate.save_confirm")}</button>
      </div>`;
  }

  // ---- data helpers -------------------------------------------------------

  private _state(entityId: string): HassEntity | undefined {
    return this.hass?.states[entityId];
  }

  private _title(deviceId = this._config?.device_id): string {
    if (this._config?.name) return this._config.name;
    return deviceName(this.hass, deviceId) ?? localize(this.hass, "card.default_name");
  }

  private _motorName(m: MotorEntity): string {
    const key = `motor.${m.key}`;
    const translated = localize(this.hass, key);
    if (translated !== key) return translated;
    const fallback = m.key
      .split("_")
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ");
    // A bed-specific motor key has no card label; its cover's name is the right one.
    const named = m.cover ?? m.nameFrom;
    return named ? entityLabel(this.hass, named, fallback) : fallback;
  }

  private _angle(m: MotorEntity): number | undefined {
    const id = m.angle ?? m.position;
    if (!id) return undefined;
    const v = Number.parseFloat(this._state(id)?.state ?? "");
    return Number.isFinite(v) ? v : undefined;
  }

  private _readout(m: MotorEntity): string | undefined {
    const feedbackEntity = m.angle ?? m.position;
    if (feedbackEntity) {
      const value = this._angle(m);
      if (value === undefined) return undefined;
      const unit = this._state(feedbackEntity)?.attributes.unit_of_measurement;
      const fallbackUnit = m.angle ? "°" : "%";
      return `${Math.round(value)}${typeof unit === "string" ? unit : fallbackUnit}`;
    }
    const estimate = motorEstimate(this.hass, m);
    if (estimate) return estimateReadout(estimate, (key, params) => localize(this.hass, key, params));
    if (m.cover) {
      const pos = this._state(m.cover)?.attributes.current_position;
      return typeof pos === "number" ? `${Math.round(pos)}%` : undefined;
    }
    return undefined;
  }

  private _stateText(entityId: string): string {
    const st = this._state(entityId);
    if (!st) return "";
    // The frontend localizes this for us when available.
    const fmt = (this.hass as unknown as {
      formatEntityState?: (s: HassEntity) => string;
    })?.formatEntityState;
    if (typeof fmt === "function") return fmt(st);
    return st.state;
  }

  private _collectWatched(bed: BedEntities): string[] {
    const ids = new Set<string>();
    for (const m of bed.motors) {
      [m.cover, m.up, m.down, m.angle, m.position, m.estimate, m.reference].forEach(
        (x) => x && ids.add(x),
      );
    }
    [bed.estimateRemote, bed.savedPositions, ...(bed.matchSides ?? [])].forEach((x) => x && ids.add(x));
    [...bed.presets, ...bed.presetSaves].forEach((x) => ids.add(x));
    for (const s of bed.memory) {
      [s.goto, s.save].forEach((x) => x && ids.add(x));
    }
    [
      bed.stop,
      bed.synchro,
      bed.controlSide,
      bed.connect,
      bed.disconnect,
      bed.connectivity,
      bed.lights.light,
      bed.lights.switch,
      bed.lights.state,
      ...(bed.lights.states ?? []),
      bed.lights.level,
      bed.lights.toggle,
      bed.lights.cycle,
      bed.lights.timer,
      bed.lights.timerMinutes,
      bed.lights.timerToggle,
      bed.lights.mood?.toggle,
      bed.massage.timer,
    ].forEach((x) => x && ids.add(x));
    bed.firmness.forEach((x) => ids.add(x));
    [...(bed.extraStops ?? []), ...(bed.motorExtras ?? [])].forEach((x) => ids.add(x));
    bed.massage.buttons.forEach((x) => ids.add(x));
    bed.lights.buttons?.forEach((x) => ids.add(x));
    bed.lights.numbers?.forEach((x) => ids.add(x));
    bed.massage.numbers.forEach((x) => ids.add(x));
    bed.massage.selects?.forEach((x) => ids.add(x));
    bed.massage.states?.forEach((x) => ids.add(x));
    bed.massage.switches?.forEach((x) => ids.add(x));
    audioEntityIds(bed.audio).forEach((x) => ids.add(x));
    bed.lights.switches?.forEach((x) => ids.add(x));
    bed.lights.mood?.selects.forEach((x) => ids.add(x));
    bed.lights.mood?.numbers.forEach((x) => ids.add(x));
    bed.lights.mood?.buttons?.forEach((x) => ids.add(x));
    bed.utility.forEach((x) => ids.add(x));
    bed.utilityNumbers?.forEach((x) => ids.add(x));
    bed.utilitySelects?.forEach((x) => ids.add(x));
    bed.utilityStates?.forEach((x) => ids.add(x));
    bed.utilitySwitches?.forEach((x) => ids.add(x));
    bed.climate.entities.forEach((x) => ids.add(x));
    bed.climate.selects.forEach((x) => ids.add(x));
    bed.climate.numbers.forEach((x) => ids.add(x));
    return [...ids];
  }

  // ---- actions ------------------------------------------------------------

  // Translates the DOM event into a hold, or ignores it. Everything about who
  // owns the hold and when it ends is MotorHold's business.
  private _startHold(
    e: PointerEvent | KeyboardEvent,
    m: MotorEntity,
    dir: "up" | "down",
    stopId?: string,
    stopScope?: string[],
    remainingStopIds?: string[],
  ): void {
    let ownerPointerId: number | null = null;
    if (e instanceof KeyboardEvent) {
      // Ignore the auto-repeat the OS generates while a key stays down: the
      // repeat loop already keeps the motor moving.
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();
      if (e.repeat) return;
    } else {
      // Only the primary button of the primary pointer moves the bed. Without
      // this a right-click, a stylus barrel button or a secondary touch starts
      // the bed moving, and pointerdown fires before any click the previous
      // @click handler would have filtered out.
      if (e.button !== 0 || !e.isPrimary) return;
      // Keep receiving pointerup even if the finger slides off the button.
      (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
      e.preventDefault();
      ownerPointerId = e.pointerId;
    }
    // Stop preempts a different gesture without waiting for the hold threshold.
    if (stopId && m.holdEntityId === stopId && this._hold.heldKey !== null) {
      stopCardMotorHold(this._hold, stopId, stopScope, undefined, this.hass);
      return;
    }
    // Tap to move: any movement control stops a running tap move (#609).
    if (this._hold.tapMoving) {
      this._hold.endTap();
      return;
    }
    const scopedRelease = (m.heldControls?.[dir] ?? m.heldControl)?.scopedRelease === true;
    if (!scopedRelease && !hasHoldLease(m, dir)) this._markCompactTarget(m, stopId);
    this._hold.start(
      m,
      dir,
      ownerPointerId,
      stopId,
      stopScope ?? (stopId ? [stopId] : []),
      remainingStopIds,
      e instanceof KeyboardEvent ? e.key : null,
      holdTargetForEntity(this.hass, stopId ?? m.holdEntityId ?? m.cover ?? m[dir]),
    );
  }

  // Screen readers, voice control and switch devices activate a native button
  // by dispatching a click alone, with no pointer or key events, so the hold
  // handlers never fire and the bed would not move at all. Such clicks report
  // detail === 0; real pointer clicks report the click count, and keyboard
  // activation is already preventDefault()ed in _startHold so it never gets
  // here. One pulse is the right response: there is no hold to track.
  private _activateWithoutPointer(
    e: MouseEvent,
    m: MotorEntity,
    dir: "up" | "down",
    stopId?: string,
    stopScope?: string[],
  ): void {
    if (e.detail !== 0) return;
    if (stopId && m.holdEntityId === stopId) {
      stopCardMotorHold(this._hold, stopId, stopScope, undefined, this.hass);
      return;
    }
    // Like a press, assistive activation stops a running tap move (#609).
    if (this._hold.tapMoving) {
      this._hold.endTap();
      return;
    }
    if (this._hold.heldKey !== null) return;
    const scopedRelease = (m.heldControls?.[dir] ?? m.heldControl)?.scopedRelease === true;
    if (!scopedRelease) this._markCompactTarget(m, stopId);
    this._hold.claimStopScope([
      ...(stopScope ?? []),
      ...(stopId ? [stopId] : []),
      ...(m.cover ? [m.cover] : []),
    ], holdTargetForEntity(this.hass, stopId ?? m.holdEntityId ?? m.cover ?? m[dir]));
    activateWithoutPointer(this.hass, m, dir);
  }

  // Tap to move (#609): a tap starts the motor, and the next tap on any
  // movement control stops it. MotorHold owns when it ends.
  private _tapMove(
    m: MotorEntity,
    dir: "up" | "down",
    stopId?: string,
    stopScope?: string[],
    remainingStopIds?: string[],
  ): void {
    if (!this._hold.tapMoving && !hasHoldLease(m, dir)) this._markCompactTarget(m, stopId);
    this._hold.tap(
      m,
      dir,
      stopId,
      stopScope ?? (stopId ? [stopId] : []),
      remainingStopIds,
      holdTargetForEntity(this.hass, stopId ?? m.holdEntityId ?? m.cover ?? m[dir]),
    );
  }

  // Only a dispatched lease replaces finite movement; a delayed press may never start.
  private _retireCompactTargets(m: MotorEntity, dir: "up" | "down"): void {
    const entityId = m.cover ?? m.holdEntityId ?? m[dir];
    const target = holdTargetForEntity(this.hass, entityId);
    for (const [id, movement] of [...this._compactStopTargets]) {
      if (id !== entityId &&
          !(target && movement.target && holdTargetsOverlap(target, movement.target))) continue;
      this._compactStopTargets.delete(id);
      if (!movement.pending && movement.target?.side === "both" && target?.side !== "both" && this.hass) {
        for (const { bed } of compactTargets(this.hass, this._config?.device_id)) {
          for (const peerId of compactStopEntities(bed)) {
            const peer = holdTargetForEntity(this.hass, peerId);
            if (target && peer && !holdTargetsOverlap(target, peer) &&
                holdTargetsOverlap(movement.target, peer) && !this._compactStopTargets.has(peerId)) {
              this._retainCompactTarget(peerId);
            }
          }
        }
      }
    }
  }

  // The compact Stop must reach finite movement this card started.
  private _markCompactTarget(m: MotorEntity, stopId?: string): void {
    if (this._config?.layout !== "compact") return;
    if (stopId) this._retainCompactTarget(stopId);
    else if (m.cover) this._retainCompactTarget(m.cover);
    this.requestUpdate();
  }

  private _endPointerHold(e: PointerEvent, m: MotorEntity, stopId?: string): void {
    // pointercancel carries no meaningful button, so only pointerup can be a
    // non-primary release.
    this._hold.endFromPointer(
      m,
      e.pointerId,
      e.type !== "pointerup" || e.button === 0,
      stopId,
      e.type === "pointercancel",
    );
  }

  private _endKeyHold(e: KeyboardEvent, m: MotorEntity, stopId?: string): void {
    if (e.key !== "Enter" && e.key !== " ") return;
    // A rejected stale row event must not reach the unscoped window fallback.
    e.stopPropagation();
    this._hold.endKeyboard(m, stopId, e.key);
  }

  private _endHold(motor: MotorEntity, stopId?: string, cancelled = false): void {
    this._hold.end(motor, stopId, cancelled);
  }

  private _motorStop(
    m: MotorEntity,
    stopId?: string,
    stopScope?: string[],
  ): void {
    // Any Stop ends a tap move (#609). This row's own Stop already reaches
    // its motor below; another row's Stop may be scoped to its own motor.
    if (this._hold.tapMoving && this._hold.tapDirection(m) === undefined) this._hold.endTap();
    if (m.cover) {
      if (stopScope?.length) {
        stopCardMotorHold(this._hold, m.cover, [
          ...stopScope,
          m.cover,
        ], m.coverStopScope === "side" ? undefined : m.key, this.hass);
      } else {
        this._hold.stopCover(
          m,
          holdTargetForEntity(this.hass, m.cover),
          m.coverStopScope ?? "motor",
          stopId,
          pairedPeerStopEntityIds(this.hass, m.cover),
        );
        this._cover(m.cover, "stop_cover");
      }
      return;
    }
    // A button-backed row has no stop of its own and falls through to the stop
    // of the bed it belongs to, which halts whatever is moving on that bed. So
    // it has to invalidate any active hold, not just this row's.
    stopCardMotorHold(this._hold, stopId, stopScope, undefined, this.hass);
  }

  // Toggle save mode for ONE section: entering it on a section cancels any other
  // section's save mode (only one section is ever savable at a time).
  private _toggleSaveMode(sectionKey: string): void {
    this._saveModeFor = this._saveModeFor === sectionKey ? undefined : sectionKey;
  }

  // Home Assistant already surfaces service failures to the user via its own
  // notification layer; we just swallow the rejection so a failed BLE command
  // doesn't bubble up as an unhandled promise rejection.
  private _call(
    domain: string,
    service: string,
    entityId: string,
    data?: Record<string, unknown>,
  ): void {
    this.hass
      ?.callService(domain, service, { ...data, entity_id: entityId })
      ?.catch(() => undefined);
  }

  private _press(entityId: string): void {
    if (this.hass?.states[entityId]?.attributes.requires_confirmation === true) {
      this._estimateDialog = { kind: "confirm", entityId, target: this._actionTarget(entityId) };
      return;
    }
    this._sendPress(entityId);
  }

  private _sendPress(entityId: string, confirmed = false): void {
    // A preset or other command replaces a tap move; a STOP could cancel it.
    this._hold.retireTap();
    if (confirmed) {
      this.hass?.callService("adjustable_bed", "press_confirmed", {
        entity_id: entityId, confirmed: true,
      })?.catch(() => undefined);
    } else this._call("button", "press", entityId);
  }

  private _cover(entityId: string, service: string): void {
    this._call("cover", service, entityId);
  }

  private _toggle(entityId: string): void {
    this._call("homeassistant", "toggle", entityId);
  }

  private _setEntities(entityIds: string[], on: boolean): void {
    this.hass
      ?.callService("homeassistant", on ? "turn_on" : "turn_off", {
        entity_id: entityIds,
      })
      ?.catch(() => undefined);
  }

  private _moreInfo(entityId: string): void {
    this.dispatchEvent(
      new CustomEvent("hass-more-info", {
        detail: { entityId },
        bubbles: true,
        composed: true,
      }),
    );
  }

  static override styles = css`
    .bed-details-dialog {
      box-sizing: border-box;
      width: min(560px, calc(100vw - 24px));
      max-height: calc(100dvh - 32px);
      padding: 0;
      overflow: auto;
      color: var(--primary-text-color);
      background: var(--card-background-color, #fff);
      border: 1px solid var(--divider-color);
      border-radius: 16px;
      box-shadow: 0 16px 60px #0006;
    }
    .bed-details-dialog::backdrop { background: #0009; }
    .bed-details-heading {
      position: sticky; top: 0; z-index: 1;
      display: flex; align-items: center; justify-content: space-between;
      gap: 12px; padding: 8px 16px;
      background: var(--card-background-color, #fff);
      border-bottom: 1px solid var(--divider-color);
    }
    .bed-details-close {
      border: 0; background: transparent; color: inherit;
      width: 44px; height: 44px; font-size: 20px; cursor: pointer;
    }
    .bed-details-content { padding: 8px; }
    .compact-card { padding: 13px; }
    .compact-header { display: grid; grid-template-columns: minmax(0, 1fr) 24px;
      align-items: center; gap: 8px; min-height: 22px; padding: 0 2px 9px; }
    .compact-header .title { font-size: 14px; line-height: 22px; font-weight: 700; }
    .compact-open { display: grid; place-items: center; padding: 0; border: 0;
      background: none; color: var(--secondary-text-color); cursor: pointer;
      width: 24px; height: 22px; }
    .compact-open ha-icon { --mdc-icon-size: 16px; }
    .compact-card .compact-tabs { margin: 0; }
    .compact-tabs .pane-tab {
      min-height: 38px; height: auto; padding: 4px 5px; gap: 4px;
      font-size: 11px;
    }
    .compact-tabs .dual-swatch, .compact-readouts .dual-swatch { width: 6px; height: 6px; }
    .compact-tabs .compact-tab-label { min-width: 0; }
    .compact-target { color: var(--secondary-text-color); font-size: .8rem; padding: 6px 0; }
    .compact-graphic { position: relative; display: block; box-sizing: border-box; width: 100%; padding: 0;
      border: 0; border-radius: 8px; background: none; color: var(--primary-text-color); }
    button.compact-graphic { cursor: pointer; }
    .compact-estimate-chip { position: absolute; top: 0; right: 0; }
    .compact-graphic .bed-graphic { display: block; width: 100%; height: 132px; max-width: 300px; margin: auto; }
    .compact-glance .compact-graphic .bed-graphic { height: 112px; }
    .compact-no-position { min-height: 90px; display: flex; flex-direction: column;
      align-items: center; justify-content: center; gap: 8px; font-size: .75rem;
      color: var(--secondary-text-color); }
    .compact-no-position ha-icon { --mdc-icon-size: 36px; }
    .compact-readouts { display: flex; justify-content: space-between; gap: 8px;
      padding: 0 2px 12px; font-size: 11px; line-height: 17px; color: var(--secondary-text-color); }
    .compact-readouts > div { min-width: 0; display: flex; align-items: center; gap: 5px; }
    .compact-side-name { display: inline-flex; align-items: center; gap: 5px; min-width: 0; }
    .compact-side-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden;
      clip-path: inset(50%); white-space: nowrap; }
    .compact-names { justify-content: center; flex-wrap: wrap; gap: 19px; padding: 4px 0 3px; }
    .compact-position { font-weight: 500; overflow-wrap: anywhere; }
    .side-theme .dual-swatch { background: var(--primary-color); }
    .compact-card .compact-actions { grid-template-columns: repeat(auto-fit, minmax(64px, 1fr)); gap: 7px; }
    .compact-actions .tile { min-height: 54px; padding: 5px 4px; gap: 2px;
      justify-content: center; }
    .compact-actions .tile .icon, .compact-actions .tile ha-icon { --mdc-icon-size: 22px; }
    .compact-actions .tile-label { font-size: 11px; line-height: 17px;
      white-space: normal; overflow-wrap: anywhere; }
    .compact-stop ha-icon { color: var(--error-color); }
    .compact-actions .tile:disabled { opacity: .45; cursor: default; }
    .compact-card .compact-motors { gap: 6px; margin: 0 0 10px; }
    .compact-motors .row { padding: 0; border: 0; border-radius: 0; gap: 6px; }
    .compact-motors .row-label { font-size: 12px; }
    .compact-connections { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px;
      font-size: .72rem; color: var(--secondary-text-color); }
    .compact-connections > span { display: inline-flex; align-items: center; gap: 5px; }
    .no-animation .bed-panel, .no-animation .dual-bed-panel { transition: none; }
    button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
    @container bed-card (max-width: 258px) {
      .compact-card { padding: 10px; }
      .compact-header { min-height: 19px; }
      .compact-header .title { font-size: 12px; line-height: 19px; }
      .compact-open { height: 19px; }
      .compact-graphic .bed-graphic { height: 96px; }
      .compact-readouts { font-size: 9px; line-height: 14px; gap: 3px; padding-bottom: 10px; }
      .compact-tabs .pane-tab { min-height: 34px; font-size: 10px; }
      .compact-actions .tile { min-height: 44px; padding: 2px 3px; }
      .compact-actions .tile-label { font-size: 10px; line-height: 15px; }
      .compact-actions .tile .icon, .compact-actions .tile ha-icon { --mdc-icon-size: 20px; }
    }
    @media (prefers-reduced-motion: reduce) {
      :host .bed-panel, :host .dual-bed-panel { transition: none; }
      :host .pane { animation: none; }
    }

    :host {
      display: block;
      container: bed-card / inline-size;
      --ab-gap: 10px;
      --ab-control-surface: color-mix(in srgb, var(--card-background-color) 94%, var(--primary-text-color));
      --ab-control-border: color-mix(in srgb, var(--card-background-color) 85%, var(--primary-text-color));
      --ab-side-left-rgb: 115, 182, 237;
      --ab-side-right-rgb: 237, 144, 158;
    }
    ha-card {
      padding: 12px 12px 16px;
      overflow: hidden;
    }
    .header {
      /* Reserve the optional Bluetooth action across paired tab changes. */
      display: grid;
      grid-template-columns: 22px minmax(0, 1fr) 32px;
      min-height: 32px;
      align-items: center;
      gap: 10px;
      padding: 4px 4px 8px;
    }
    .header-icon {
      color: var(--state-icon-color, var(--primary-text-color));
      --mdc-icon-size: 22px;
    }
    .title {
      font-size: 1rem;
      font-weight: 700;
      color: var(--primary-text-color);
      flex: 1;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .conn {
      box-sizing: border-box;
      width: 32px;
      height: 32px;
      align-items: center;
      justify-content: center;
      border: none;
      background: none;
      cursor: pointer;
      padding: 4px;
      border-radius: 50%;
      display: inline-flex;
      --mdc-icon-size: 20px;
    }
    .conn.ok {
      color: var(--success-color, var(--state-active-color, #43a047));
    }
    .conn.connecting {
      color: var(--warning-color, var(--state-active-color, #ff9800));
    }
    .conn.idle {
      color: var(--info-color, var(--secondary-text-color));
    }
    .conn.off {
      color: var(--secondary-text-color);
    }
    .section-heading {
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--secondary-text-color);
      padding: 14px 4px 8px;
    }
    .lighting-heading {
      font-size: 0.85rem;
      font-weight: 600;
      color: var(--secondary-text-color);
      padding: 12px 4px 4px;
    }
    .pane-tabs {
      display: grid;
      grid-template-columns: repeat(var(--pane-count, 3), minmax(0, 1fr));
      gap: 3px;
      padding: 3px;
      margin: 0 0 6px;
      border-radius: 9px;
      background: color-mix(in srgb, var(--card-background-color) 45%,
        var(--primary-background-color, var(--card-background-color)));
    }
    .pane-tab {
      min-width: 0;
      min-height: 44px;
      padding: 4px 8px;
      border: 0;
      border-radius: 6px;
      background: transparent;
      color: var(--primary-text-color);
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      font: inherit;
      font-size: .8rem;
      font-weight: 400;
      transition: background .15s ease;
      user-select: none;
      touch-action: manipulation;
    }
    .pane-tab .dual-swatch { width: 6px; height: 6px; }
    .pane-tab span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .pane-tab:hover { background: var(--ab-control-surface); }
    .pane-tab.active {
      background: color-mix(in srgb, var(--secondary-background-color), var(--primary-color) 12%);
    }
    .connection-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--disabled-text-color);
      flex: none;
    }
    .connection-dot.connected {
      background: var(--success-color, var(--state-active-color, #43a047));
    }
    .connection-dot.connecting {
      background: var(--warning-color, var(--state-active-color, #ff9800));
    }
    .connection-dot.idle {
      background: var(--info-color, var(--secondary-text-color));
    }
    .connection-dot.disconnected {
      background: var(--error-color);
    }
    .pane {
      animation: ab-pane-in 0.16s ease-out;
    }
    @keyframes ab-pane-in {
      from {
        opacity: 0;
        transform: translateY(2px);
      }
      to {
        opacity: 1;
        transform: translateY(0);
      }
    }
    .heading-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .set-btn {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      border: 1px solid var(--ab-control-border);
      background: var(--ab-control-surface);
      color: var(--primary-color);
      border-radius: 999px;
      padding: 4px 12px 4px 9px;
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: 0.02em;
      text-transform: none;
      cursor: pointer;
      --mdc-icon-size: 16px;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .set-btn:hover {
      background: var(--secondary-background-color);
    }
    .set-btn.active {
      background: var(--primary-color);
      border-color: var(--primary-color);
      color: var(--text-primary-color, #fff);
    }
    .hint {
      font-size: 0.8rem;
      color: var(--secondary-text-color);
      padding: 0 6px 8px;
    }
    .tile.save-mode {
      border-color: var(--primary-color);
      border-style: dashed;
    }
    .tile.save-mode .icon {
      color: var(--primary-color);
    }
    .tile.is-disabled {
      opacity: 0.4;
      cursor: default;
    }
    .graphic {
      display: flex;
      justify-content: center;
      padding: 4px 8px 0;
    }
    .bed-graphic {
      width: 100%;
      max-width: 350px;
      height: auto;
      overflow: visible;
    }
    .bed-graphic-theme {
      --ab-graphic-rgb: var(--rgb-primary-color, 33, 150, 243);
    }
    .bed-graphic-left {
      --ab-graphic-rgb: var(--ab-side-left-rgb);
    }
    .bed-graphic-right {
      --ab-graphic-rgb: var(--ab-side-right-rgb);
    }
    .bed-graphic.is-moving {
      opacity: 0.95;
    }
    /* How a panel's position is known (#601). Only measured feedback is solid.
       Set per panel, so a lumbar section follows the same rule. */
    .bed-panel.is-estimated .bed-surface,
    .dual-bed-panel.is-estimated .dual-bed-surface {
      fill-opacity: 0.45;
      stroke-width: 1.5;
      stroke-dasharray: 5 4;
    }
    .bed-panel.is-estimated .bed-surface { stroke: rgb(var(--ab-graphic-rgb)); }
    .dual-bed-panel.is-estimated .dual-bed-surface { stroke: currentColor; }
    .is-unconfirmed .bed-surface,
    .is-unconfirmed .dual-bed-surface {
      fill: var(--secondary-text-color);
      fill-opacity: 0.3;
      stroke: var(--secondary-text-color);
      stroke-width: 1.5;
      stroke-dasharray: 5 4;
    }
    .is-unknown .bed-surface,
    .is-unknown .dual-bed-surface {
      fill-opacity: 0.08;
      stroke: var(--secondary-text-color);
      stroke-width: 1.5;
      stroke-dasharray: 1 3;
      stroke-linecap: round;
    }
    .estimate-chip {
      border-radius: 999px;
      padding: 2px 8px;
      font-size: 0.66rem;
      letter-spacing: 0.06em;
      background: color-mix(in srgb, var(--primary-color) 16%, transparent);
      color: var(--primary-color);
    }
    .estimate-chip.chip-unconfirmed,
    .estimate-chip.chip-unknown {
      background: color-mix(in srgb, var(--warning-color, #ffa600) 18%, transparent);
      color: var(--warning-color, #ffa600);
    }
    .estimate-alert {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: 6px 10px;
      align-items: start;
      margin: 10px 2px 2px;
      padding: 10px 12px;
      border-radius: 9px;
      background: color-mix(in srgb, var(--warning-color, #ffa600) 12%, transparent);
      color: var(--primary-text-color);
      font-size: 0.82rem;
      --mdc-icon-size: 20px;
    }
    .estimate-alert.alert-calibrate {
      background: color-mix(in srgb, var(--primary-color) 12%, transparent);
    }
    .estimate-alert > ha-icon {
      color: var(--warning-color, #ffa600);
    }
    .estimate-alert.alert-calibrate > ha-icon {
      color: var(--primary-color);
    }
    .estimate-alert-actions {
      grid-column: 2;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .estimate-overview {
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding: 0 6px 8px;
      font-size: 0.82rem;
    }
    .estimate-overview-row {
      display: flex;
      gap: 10px;
    }
    .estimate-overview-side {
      font-weight: 600;
      min-width: 3.5em;
    }
    .link-btn {
      border: none;
      background: none;
      padding: 0;
      color: var(--primary-color);
      font: inherit;
      cursor: pointer;
      text-decoration: underline;
    }
    .tile-sublabel {
      font-size: 0.68rem;
      color: var(--secondary-text-color);
    }
    .estimate-dialog {
      box-sizing: border-box;
      width: min(92vw, 420px);
      border: none;
      border-radius: 16px;
      padding: 20px;
      background: var(--card-background-color, var(--primary-background-color));
      color: var(--primary-text-color);
      font-size: 0.9rem;
    }
    .estimate-dialog::backdrop {
      background: rgba(0, 0, 0, 0.5);
    }
    .estimate-dialog h2 {
      margin: 0 0 8px;
      font-size: 1.15rem;
      font-weight: 500;
    }
    .dialog-text,
    .dialog-detail {
      color: var(--secondary-text-color);
    }
    .dialog-detail {
      display: block;
      font-size: 0.8rem;
    }
    .dialog-choices {
      display: flex;
      flex-direction: column;
      gap: 8px;
      margin: 10px 0;
    }
    .dialog-choice,
    .dialog-check {
      display: flex;
      gap: 10px;
      align-items: flex-start;
      cursor: pointer;
    }
    .dialog-check {
      margin: 12px 0 4px;
    }
    .dialog-field {
      display: flex;
      flex-direction: column;
      gap: 4px;
      margin: 8px 0;
    }
    .dialog-field input {
      font: inherit;
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid var(--divider-color);
      background: var(--secondary-background-color);
      color: var(--primary-text-color);
    }
    .dialog-values {
      display: flex;
      flex-direction: column;
      gap: 4px;
      margin: 10px 0;
    }
    .dialog-value {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      gap: 12px;
    }
    .dialog-value-head {
      color: var(--secondary-text-color);
      font-size: 0.78rem;
    }
    .dialog-actions {
      display: flex;
      justify-content: flex-end;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 16px;
    }
    .dialog-order {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
    }
    .dialog-btn {
      font: inherit;
      padding: 8px 14px;
      border-radius: 999px;
      border: 1px solid var(--divider-color);
      background: none;
      color: var(--primary-color);
      cursor: pointer;
    }
    .dialog-btn.primary {
      background: var(--primary-color);
      border-color: var(--primary-color);
      color: var(--text-primary-color, #fff);
    }
    .dialog-btn.danger {
      color: var(--error-color);
      margin-right: auto;
    }
    .dialog-btn:disabled {
      opacity: 0.4;
      cursor: default;
    }
    .bed-frame-stop {
      stop-color: var(--secondary-text-color);
    }
    .bed-graphic-theme .bed-mattress-stop {
      stop-color: rgb(var(--rgb-primary-color, 33, 150, 243));
    }
    .bed-graphic-left .bed-mattress-stop,
    .dual-bed-left-stop {
      stop-color: rgb(var(--ab-side-left-rgb));
    }
    .bed-graphic-right .bed-mattress-stop,
    .dual-bed-right-stop {
      stop-color: rgb(var(--ab-side-right-rgb));
    }
    .bed-frame,
    .dual-bed-frame {
      fill: var(--secondary-text-color);
      opacity: .55;
      stroke: none;
    }
    .bed-side-layer {
      opacity: 0.86;
    }
    .bed-graphic-left .bed-side-layer,
    .bed-graphic-right .bed-side-layer {
      opacity: 0.66;
    }
    .bed-surface,
    .dual-bed-surface {
      stroke: var(--primary-text-color);
      stroke-opacity: .65;
      stroke-width: .7px;
      vector-effect: non-scaling-stroke;
    }
    .dual-bed-left-stop, .dual-bed-right-stop { stop-opacity: 1; }
    .bed-pillow,
    .dual-bed-pillow {
      opacity: 0.9;
    }
    .bed-panel {
      transition: transform 0.55s cubic-bezier(0.2, 0.7, 0.2, 1);
    }
    .bed-graphic-label {
      fill: var(--secondary-text-color);
      font-size: 11px;
      font-family: var(--ha-font-family-body, var(--primary-font-family, sans-serif));
    }
    .dual-graphic {
      padding-top: 8px;
    }
    .dual-bed-graphic {
      isolation: isolate;
    }
    .dual-bed-side {
      opacity: 0.66;
    }
    .dual-bed-panel {
      transition: transform 0.55s cubic-bezier(0.2, 0.7, 0.2, 1);
    }
    .dual-bed-side.is-moving {
      stroke-width: 1.5;
    }
    .dual-readouts {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      width: min(100%, 350px);
      margin: -2px auto 2px;
    }
    .dual-readout {
      min-width: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 3px;
      padding: 8px 10px;
      text-align: center;
    }
    .dual-side-name {
      display: flex;
      align-items: center;
      gap: 6px;
      color: var(--primary-text-color);
      font-size: 0.8rem;
      font-weight: 600;
    }
    .dual-swatch {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      flex: none;
    }
    .side-left .dual-swatch {
      background: rgb(var(--ab-side-left-rgb));
    }
    .side-right .dual-swatch {
      background: rgb(var(--ab-side-right-rgb));
    }
    .dual-position {
      overflow: hidden;
      color: var(--secondary-text-color);
      font-size: 0.72rem;
      line-height: 1.25;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dual-sync-row {
      box-sizing: border-box;
      width: min(100%, 350px);
      min-height: 52px;
      margin: 4px auto 2px;
      padding: 7px 9px;
      display: flex;
      align-items: center;
      gap: 8px;

      border-radius: 11px;

    }
    .dual-sync-row > ha-icon {
      flex: none;
      color: var(--secondary-text-color);
      --mdc-icon-size: 19px;
    }
    .dual-sync-label {
      min-width: 0;
      flex: 1;
      color: var(--primary-text-color);
      font-size: 0.78rem;
      font-weight: 600;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dual-sync-actions {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 4px;
      min-width: 148px;
      max-width: 52%;
      flex: none;
    }
    .dual-sync-btn {
      min-width: 0;
      height: 34px;
      padding: 0 9px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      background: var(--ab-control-surface);
      color: var(--primary-text-color);
      font: inherit;
      font-size: 0.74rem;
      font-weight: 500;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease, opacity 0.15s ease;
    }
    .dual-sync-btn:hover:not(:disabled),
    .dual-sync-btn:focus-visible {
      border-color: var(--primary-color);
    }
    .dual-sync-btn:disabled {
      cursor: default;
      opacity: 0.42;
    }
    .dual-sync-btn.is-active {
      opacity: 1;
      border-color: var(--primary-color);
      background: var(--secondary-background-color);
    }
    .dual-sync-btn span:last-child {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dual-sync-spinner {
      flex: none;
      color: var(--primary-color);
      --mdc-icon-size: 15px;
    }
    .dual-sync-error {
      box-sizing: border-box;
      width: min(100%, 350px);
      margin: 5px auto 2px;
      padding: 6px 9px;
      display: flex;
      align-items: center;
      gap: 6px;
      border-radius: 9px;
      background: color-mix(in srgb, var(--error-color) 12%, transparent);
      color: var(--error-color);
      font-size: 0.72rem;
    }
    .dual-sync-error ha-icon {
      flex: none;
      --mdc-icon-size: 16px;
    }



    .rows {
      display: flex;
      flex-direction: column;
      gap: var(--ab-gap);
    }
    .row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      padding: 6px 0;
    }
    .row-label {
      display: flex;
      flex-direction: column;
      flex: 1;
      min-width: 90px;
    }
    .row-label .readout {
      color: var(--secondary-text-color);
      font-size: 0.82rem;
    }
    .position-label {
      border: 0;
      border-radius: 4px;
      padding: 0;
      background: transparent;
      color: inherit;
      font: inherit;
      text-align: start;
      cursor: pointer;
    }
    .position-label .readout {
      color: var(--primary-color);
      text-decoration: underline dotted;
      text-underline-offset: 3px;
    }
    .control-group { display: inline-flex; gap: 6px; }
    .cg-btn {
      box-sizing: border-box;
      width: 44px;
      height: 44px;
      border: 1px solid var(--ab-control-border);
      border-radius: 8px;
      background: var(--ab-control-surface);
      color: var(--primary-color);
      cursor: pointer;
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      --mdc-icon-size: 22px;
      transition: background 0.15s ease;
      /* Press-and-hold has to survive a slightly unsteady finger. Pointer
         capture and preventDefault() do not override the browser's touch
         gesture arbitration, so without this a small vertical drag starts
         scrolling the page, fires pointercancel and cuts the hold short. */
      touch-action: none;
    }
    .cg-btn:hover {
      background: var(--secondary-background-color);
    }
    .cg-btn:active {
      background: rgba(var(--rgb-primary-color, 33, 150, 243), 0.18);
    }
    .cg-btn[disabled] {
      color: var(--disabled-text-color);
      cursor: default;
    }
    /* A tap move starts on click, so a drag that begins on the arrow may
       scroll the page instead. */
    .cg-btn.tap {
      touch-action: manipulation;
    }
    .cg-btn.moving,
    .cg-btn.moving:hover {
      background: var(--primary-color);
      border-color: var(--primary-color);
      color: var(--text-primary-color, #fff);
    }
    .row-label .readout.moving {
      color: var(--primary-color);
    }
    .stop-all {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      width: 100%;
      margin-top: var(--ab-gap);
      padding: 10px;
      border-radius: 9px;
      cursor: pointer;
      background: var(--ab-control-surface);
      border: 1px solid var(--ab-control-border);
      color: var(--error-color);
      font-size: 0.9rem;
      font-weight: 500;
      --mdc-icon-size: 20px;
      transition: background 0.15s ease, border-color 0.15s ease;
    }
    .stop-all:hover {
      background: var(--secondary-background-color);
    }
    .stop-all:active,
    .stop-all[data-armed] {
      border-color: var(--error-color);
    }
    /* A tap move is running and waits for a tap to stop it. */
    .stop-all[data-armed] {
      background: color-mix(in srgb, var(--error-color) 12%, var(--ab-control-surface));
    }
    .tiles {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(80px, 1fr));
      gap: var(--ab-gap);
    }
    .tile {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 4px;
      justify-content: center;
      min-height: 64px;
      padding: 8px 6px;
      background: var(--ab-control-surface);
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      cursor: pointer;
      color: var(--primary-text-color);
      transition: background 0.15s ease, border-color 0.15s ease;
      -webkit-user-select: none;
      user-select: none;
      touch-action: manipulation;
    }
    /* A held tile is press-and-hold like the motor arrows: a small drag must
       not scroll the page and cancel the hold. */
    .stop-all.held,
    .tile.held {
      touch-action: none;
    }
    .tile:hover {
      background: var(--secondary-background-color);
    }
    .tile:active {
      border-color: var(--primary-color);
    }
    .tile .icon {
      color: var(--primary-color);
      --mdc-icon-size: 22px;
    }
    .tile.danger .icon {
      color: var(--error-color);
    }
    .tile.success .icon {
      color: var(--success-color, var(--state-active-color, #43a047));
    }
    .tile-label {
      font-size: 0.78rem;
      text-align: center;
      line-height: 1.2;
    }
    .audio-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--ab-gap);
      margin-bottom: var(--ab-gap);
    }
    .audio-buttons {
      display: flex;
      gap: 6px;
    }
    .tile.audio-button {
      width: 44px;
      min-height: 44px;
      padding: 0;
    }
    .audio-button:disabled {
      opacity: .45;
      cursor: default;
    }
    .audio-volume {
      flex: 1 1 8rem;
      min-width: 0;
      color: var(--primary-text-color);
    }
    .audio-volume-label {
      display: flex;
      justify-content: space-between;
      gap: 6px;
      font-size: 0.78rem;
    }
    .audio-volume-label [aria-hidden] {
      color: var(--secondary-text-color);
    }
    .audio-volume input {
      display: block;
      width: 100%;
      height: 24px;
      margin: 0;
      accent-color: var(--primary-color);
    }
    .audio-volume input:focus-visible {
      outline: 2px solid var(--primary-color);
      outline-offset: 2px;
    }
    .entity-row {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 8px 12px;
      background: var(--ab-control-surface);
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      cursor: pointer;
      margin-bottom: var(--ab-gap);
    }
    .entity-row .icon {
      color: var(--state-icon-color, var(--primary-color));
      --mdc-icon-size: 24px;
    }
    .combined-entity-row {
      cursor: default;
    }
    .combined-entity-row .icon.active {
      color: var(--state-light-active-color, var(--state-active-color, #ffc107));
    }
    .entity-row-text {
      display: flex;
      flex-direction: column;
      flex: 1;
    }
    .entity-row-details {
      display: flex;
      align-items: center;
      gap: 12px;
      flex: 1;
      min-width: 0;
      padding: 0;
      border: none;
      background: none;
      color: inherit;
      font: inherit;
      text-align: start;
      cursor: pointer;
    }
    .entity-row-text .secondary,
    .value {
      color: var(--secondary-text-color);
      font-size: 0.82rem;
    }
    .toggle {
      width: 42px;
      height: 24px;
      border-radius: 12px;
      border: none;
      background: var(--switch-unchecked-track-color, rgba(120, 120, 120, 0.4));
      position: relative;
      cursor: pointer;
      padding: 0;
      transition: background 0.2s ease;
      flex: none;
    }
    .toggle.on {
      background: var(--primary-color);
    }
    .toggle.mixed {
      background: rgba(var(--rgb-primary-color, 33, 150, 243), 0.55);
    }
    .toggle .knob {
      position: absolute;
      top: 2px;
      left: 2px;
      width: 20px;
      height: 20px;
      border-radius: 50%;
      background: var(--switch-unchecked-button-color, #fff);
      transition: transform 0.2s ease;
    }
    .toggle.on .knob {
      transform: translateX(18px);
    }
    .bluetooth-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--ab-gap);
    }
    .bluetooth-receiver {
      min-width: 0;
      display: grid;
      gap: var(--ab-gap);
    }
    .bluetooth-status {
      min-width: 0;
      width: 100%;
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 10px 12px;
      border: 1px solid var(--ab-control-border);
      border-radius: 9px;
      background: var(--ab-control-surface);
      color: var(--primary-text-color);
      cursor: pointer;
      font: inherit;
      text-align: left;
    }
    .bluetooth-status ha-icon {
      --mdc-icon-size: 22px;
      flex: none;
    }
    .bluetooth-status.connected ha-icon {
      color: var(--success-color, var(--state-active-color, #43a047));
    }
    .bluetooth-status.connecting ha-icon {
      color: var(--warning-color, var(--state-active-color, #ff9800));
    }
    .bluetooth-status.idle ha-icon {
      color: var(--info-color, var(--secondary-text-color));
    }
    .bluetooth-status.disconnected ha-icon {
      color: var(--secondary-text-color);
    }
    .bluetooth-copy {
      min-width: 0;
      display: flex;
      flex-direction: column;
    }
    .bluetooth-detail {
      overflow: hidden;
      color: var(--secondary-text-color);
      font-size: 0.72rem;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .notice {
      padding: 24px 16px;
      text-align: center;
      color: var(--secondary-text-color);
    }
  `;
}

defineElement("adjustable-bed-card", AdjustableBedCard);

// eslint-disable-next-line no-console
console.info(
  `%c adjustable-bed-card %c ${CARD_VERSION} `,
  "color:white;background:#3f51b5;border-radius:3px 0 0 3px;padding:2px",
  "color:#3f51b5;background:#e8eaf6;border-radius:0 3px 3px 0;padding:2px",
);

declare global {
  interface HTMLElementTagNameMap {
    "adjustable-bed-card": AdjustableBedCard;
  }
}
