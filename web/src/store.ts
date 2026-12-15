/**
 * 클라이언트 상태 저장소 — 서버가 보낸 상태를 보관하고 그리기용 보간 모델을 만든다.
 *
 * 서버는 10 Hz로 델타를 보내고 화면은 60 fps로 그린다. 두 sector 사이를 100 ms 동안
 * 선형 보간하는 것만 여기서 한다(SPEC §7.5). 규칙·판정·사거리는 계산하지 않는다(N-18).
 */

import type {
  ContactView,
  DeltaMessage,
  EventMessage,
  JammerView,
  LockView,
  MapPayload,
  ObjectiveView,
  Phase,
  SectorTuple,
  Side,
  SortieView,
  StateMessage,
  SupplyView,
  ThreatRingView,
  UnitView,
  View,
} from './protocol';
import { lerp } from './geometry';

/** 서버 상태 두 개 사이를 채우는 시간(ms). 10 Hz 상태 반영에 맞춘다. */
export const INTERPOLATION_MS = 100;
/** 이벤트 효과(섬광·포격·재밍 파형)가 화면에 남는 시간(ms). */
export const EFFECT_TTL_MS = 2600;
export const EVENT_FEED_LIMIT = 120;
export const ORDER_LOG_LIMIT = 60;

export interface RenderUnit extends UnitView {
  /** 보간된 sector 좌표(연속값). 그리기에만 쓴다. */
  x: number;
  y: number;
  dead: boolean;
  locked: boolean;
}

export interface ActiveEffect {
  event: EventMessage;
  at: number;
}

export interface OrderLogEntry {
  /** 서버 틱. 접수 응답의 `tick`. */
  tick: number;
  kind: string;
  detail: string;
  status: string;
  reason: string;
  at: number;
}

export interface RenderModel {
  matchId: string;
  tick: number;
  phase: Phase;
  winner: Side | null;
  score: Record<Side, number>;
  timeLimitTicks: number;
  beachheadTicks: number;
  view: View;
  side: Side;
  units: RenderUnit[];
  contacts: ContactView[];
  objectives: ObjectiveView[];
  supply: SupplyView[];
  sorties: SortieView[];
  jammers: JammerView[];
  threatRings: ThreatRingView[];
  locks: LockView[];
  effects: ActiveEffect[];
  selectedUnitId: string | null;
  hovered: SectorTuple | null;
}

interface Frame {
  from: SectorTuple;
  to: SectorTuple;
  movedAt: number;
}

export class MatchStore {
  map: MapPayload | null = null;
  selectedUnitId: string | null = null;
  hovered: SectorTuple | null = null;
  notice = '';
  events: EventMessage[] = [];
  orderLog: OrderLogEntry[] = [];

  private state: StateMessage | null = null;
  private units = new Map<string, UnitView>();
  private frames = new Map<string, Frame>();
  private effects: ActiveEffect[] = [];
  private eventIds = new Set<string>();

  get latest(): StateMessage | null {
    return this.state;
  }

  get tick(): number {
    return this.state?.tick ?? 0;
  }

  get view(): View {
    return this.state?.view ?? 'spectator';
  }

  get side(): Side {
    return this.state?.side ?? 'BLUE';
  }

  setMap(map: MapPayload): void {
    this.map = map;
  }

  applyState(state: StateMessage, now: number): void {
    const previousTick = this.state?.tick ?? -1;
    this.state = state;
    const next = new Map<string, UnitView>();
    for (const unit of state.units) {
      next.set(unit.unit_id, unit);
      this.animate(unit, now);
    }
    for (const unitId of [...this.frames.keys()]) {
      if (!next.has(unitId)) {
        this.frames.delete(unitId);
      }
    }
    if (previousTick > state.tick) {
      // 뒤로 되감기(리플레이 스크러빙)는 보간하지 않는다 — 그 틱의 위치로 바로 그린다.
      this.frames.clear();
    }
    this.units = next;
  }

  applyDelta(delta: DeltaMessage, now: number): void {
    if (this.state === null) {
      return;
    }
    for (const row of delta.units) {
      this.animate(row, now);
      this.units.set(row.unit_id, row);
    }
    this.state = { ...this.state, tick: delta.tick };
  }

  private animate(unit: UnitView, now: number): void {
    const prior = this.units.get(unit.unit_id);
    if (prior === undefined) {
      this.frames.set(unit.unit_id, { from: unit.sector, to: unit.sector, movedAt: now });
      return;
    }
    if (prior.sector[0] !== unit.sector[0] || prior.sector[1] !== unit.sector[1]) {
      this.frames.set(unit.unit_id, { from: prior.sector, to: unit.sector, movedAt: now });
    }
  }

  applyEvent(event: EventMessage, now: number): void {
    if (this.eventIds.has(event.event_id)) {
      return;
    }
    this.eventIds.add(event.event_id);
    this.events = [event, ...this.events].slice(0, EVENT_FEED_LIMIT);
    this.effects = [...this.effects, { event, at: now }].filter(
      (effect) => now - effect.at < EFFECT_TTL_MS,
    );
  }

  addOrderLog(entry: OrderLogEntry): void {
    this.orderLog = [entry, ...this.orderLog].slice(0, ORDER_LOG_LIMIT);
    this.notice =
      entry.status === 'ACCEPT'
        ? `${entry.kind} 접수 (${entry.tick}틱)`
        : `${entry.kind} 거부 — ${entry.reason}`;
  }

  setNotice(text: string): void {
    this.notice = text;
  }

  select(unitId: string | null): void {
    this.selectedUnitId = unitId;
  }

  unit(unitId: string | null): UnitView | null {
    if (unitId === null) {
      return null;
    }
    return this.units.get(unitId) ?? null;
  }

  unitsOnSide(side: Side): UnitView[] {
    return [...this.units.values()].filter((unit) => unit.side === side);
  }

  renderModel(now: number): RenderModel | null {
    if (this.state === null) {
      return null;
    }
    const state = this.state;
    const locked = new Set(state.human_controlled);
    const effects = this.effects.filter((effect) => now - effect.at < EFFECT_TTL_MS);
    this.effects = effects;
    const units: RenderUnit[] = [...this.units.values()]
      .sort((a, b) => (a.unit_id < b.unit_id ? -1 : a.unit_id > b.unit_id ? 1 : 0))
      .map((unit) => {
        const frame = this.frames.get(unit.unit_id);
        const t =
          frame === undefined
            ? 1
            : Math.min(1, Math.max(0, (now - frame.movedAt) / INTERPOLATION_MS));
        const animating =
          frame !== undefined && frame.to[0] === unit.sector[0] && frame.to[1] === unit.sector[1];
        return {
          ...unit,
          x: animating ? lerp(frame.from[0], unit.sector[0], t) : unit.sector[0],
          y: animating ? lerp(frame.from[1], unit.sector[1], t) : unit.sector[1],
          dead: unit.strength <= 0,
          locked: locked.has(unit.unit_id),
        };
      });
    return {
      matchId: state.match_id,
      tick: state.tick,
      phase: state.phase,
      winner: state.winner,
      score: state.score,
      timeLimitTicks: state.time_limit_ticks,
      beachheadTicks: state.beachhead_ticks,
      view: state.view,
      side: state.side,
      units,
      contacts: state.contacts,
      objectives: state.objectives,
      supply: state.supply,
      sorties: state.sorties,
      jammers: state.jammers,
      threatRings: state.threat_rings,
      locks: state.human_locks,
      effects,
      selectedUnitId: this.selectedUnitId,
      hovered: this.hovered,
    };
  }
}
