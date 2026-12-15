/**
 * 서버 프로토콜 타입 — `server/ws.py`·`server/map_api.py`·`server/replay_app.py`가 보내는 모양.
 *
 * 웹은 이 값들을 그리기만 한다. 규칙·판정·사거리 계산은 서버(`core`)가 하고, 여기에는
 * 서버가 이미 계산해 준 값만 들어온다(N-18).
 */

export type Side = 'BLUE' | 'RED';
export type Phase = 'H_HOUR' | 'INLAND' | 'ENDED';
export type View = 'spectator' | 'fog';
export type CommsState = 'LINKED' | 'DEGRADED' | 'SEVERED';
export type RouteStatus = 'OPEN' | 'DEGRADED' | 'SEVERED';
export type UnitKind =
  | 'INFANTRY'
  | 'ARMOR'
  | 'ARTILLERY'
  | 'RECON'
  | 'SAM'
  | 'ENGINEER'
  | 'SUPPLY'
  | 'EW'
  | 'MARINE';
export type SortieRole = 'ISR' | 'AEW' | 'CAP' | 'CAS';
export type AirControl = 'OWN' | 'CONTESTED' | 'ENEMY';
export type Band = 'COASTAL' | 'VALLEY_ROAD' | 'RIDGE';
export type EventKind =
  | 'CONTACT'
  | 'ENGAGEMENT'
  | 'LOSS'
  | 'COMMS_SEVERED'
  | 'COMMS_RESTORED'
  | 'MSR_INTERDICTED'
  | 'MSR_RESTORED'
  | 'AIR_CONTACT'
  | 'SORTIE_LOST'
  | 'OBJECTIVE_CHANGED'
  | 'HUMAN_OVERRIDE'
  | 'PHASE_CHANGED';

/** 서버는 좌표를 `[x, y]` sector로 보낸다(1 sector = 500 m). */
export type SectorTuple = [number, number];

export interface UnitView {
  unit_id: string;
  name: string;
  side: Side;
  kind: UnitKind;
  formation_id: string;
  sector: SectorTuple;
  waypoint: SectorTuple | null;
  strength: number;
  morale: number;
  ammo: number;
  fuel: number;
  suppression: number;
  comms: CommsState;
  task: string;
  posture: string;
  control: 'AI' | 'HUMAN';
  rounds_fired: number;
}

export interface ContactView {
  owner: Side;
  track_id: string;
  kind_guess: UnitKind | null;
  sector: SectorTuple;
  uncertainty: number;
  confidence: number;
  age_ticks: number;
}

export interface ObjectiveView {
  objective_id: string;
  label: string;
  name: string;
  sector: SectorTuple;
  weight: number;
  holder: Side | null;
  held_ticks: number;
  required_hold_ticks: number;
  hold_victory: boolean;
  ever_contested: boolean;
}

export interface SupplySegmentView {
  segment_id: string;
  a: SectorTuple;
  b: SectorTuple;
  capacity: number;
  interdiction: number;
  throughput: number;
}

export interface SupplyView {
  side: Side;
  route_id: string;
  mode: 'SEALIFT' | 'ROAD';
  status: RouteStatus;
  throughput: number;
  uptime_ratio_milli: number;
  origin: SectorTuple;
  destination: SectorTuple;
  severed_since: number | null;
  segments: SupplySegmentView[];
}

export interface SortieView {
  sortie_id: string;
  side: Side;
  role: SortieRole;
  sector: SectorTuple;
  state: 'READY' | 'ON_STATION' | 'RTB' | 'LOST';
  fuel: number;
  station_ticks: number;
  kills: number;
  mission: string;
}

export interface JammerView {
  side: Side;
  sector: SectorTuple;
  radius: number;
  strength: number;
}

export interface ThreatRingView {
  side: Side;
  sector: SectorTuple;
  radius: number;
  source: 'unit' | 'contact';
}

export interface LockView {
  unit_id: string;
  side: Side;
  since_tick: number;
  until_tick: number;
}

export interface StateMessage {
  type: 'state';
  match_id: string;
  tick: number;
  phase: Phase;
  winner: Side | null;
  score: Record<Side, number>;
  time_limit_ticks: number;
  beachhead_ticks: number;
  view: View;
  side: Side;
  units: UnitView[];
  contacts: ContactView[];
  objectives: ObjectiveView[];
  supply: SupplyView[];
  sorties: SortieView[];
  jammers: JammerView[];
  threat_rings: ThreatRingView[];
  human_controlled: string[];
  human_locks: LockView[];
}

export interface DeltaMessage {
  type: 'delta';
  tick: number;
  units: UnitView[];
}

export interface EventMessage {
  type: 'event';
  tick: number;
  event_id: string;
  kind: EventKind;
  side: Side | null;
  sector: SectorTuple | null;
  summary: string;
  magnitude: number;
}

export interface ReplayEndMessage {
  type: 'replay_end';
  tick: number;
}

export type StreamMessage = StateMessage | DeltaMessage | EventMessage | ReplayEndMessage;

export interface TerrainCell {
  band: Band;
  elevation: number;
  road: boolean;
  passable: boolean;
  supply_node: string | null;
}

export interface TerrainPayload {
  width: number;
  height: number;
  cells: TerrainCell[];
  bands: Band[];
  max_elevation: number;
  hash: string;
}

export interface MapObjective {
  objective_id: string;
  label: string;
  name: string;
  sector: SectorTuple;
  weight: number;
}

export interface MapSupplySegment {
  segment_id: string;
  a: SectorTuple;
  b: SectorTuple;
  capacity: number;
}

export interface MapSupplyRoute {
  route_id: string;
  side: Side;
  mode: 'SEALIFT' | 'ROAD';
  origin: SectorTuple;
  destination: SectorTuple;
  segments: MapSupplySegment[];
}

export interface AirspaceCellView {
  sector: SectorTuple;
  control: AirControl;
}

/** `GET /matches/{id}/map` · `GET /replay/map` — 틱이 바뀌어도 같은 정적 지도. */
export interface MapPayload {
  match_id: string;
  scenario_id: string;
  seed: number;
  protocol_version: number;
  static_context_id: string;
  grid: { width: number; height: number; sector_m: number };
  tick_ms: number;
  time_limit_ticks: number;
  beachhead_ticks: number;
  terrain: TerrainPayload;
  objectives: MapObjective[];
  supply: MapSupplyRoute[];
  airspace: AirspaceCellView[];
}

/** `GET /matches/{id}` — 매치 요약(수명주기·배속·해시). */
export interface MatchSummary {
  match_id: string;
  status: 'created' | 'running' | 'paused' | 'finished' | 'stopped';
  scenario_id: string;
  seed: number;
  tick: number;
  phase: Phase;
  winner: Side | null;
  score: Record<Side, number>;
  alive: Record<Side, number>;
  speed: number;
  paused: boolean;
  record: boolean;
  state_hash: string;
  artifacts: string | null;
}

export interface ConfigResponse {
  scenarios: string[];
  defaults: {
    scenario: string;
    seed: number;
    time_limit_ticks: number;
    beachhead_ticks: number;
    speed: number;
    pacing_ms: number;
    record: boolean;
    auto_start: boolean;
  };
  speed_range: { min: number; max: number; accelerated: number };
  /** 어댑터 선택자 힌트. 선택자는 `rulebot` 또는 `llm[:MODEL][@BASE_URL]` 하나다(D-4). */
  agents: {
    adapters: string[];
    selectors: string[];
    /** 채워야 하는 환경변수 **이름** — 값이 아니다(N-13). */
    env_names: { base_url: string[]; api_key: string[]; model: string[] };
    /** 환경변수가 채워졌는지(진영별). 키 보유 여부나 값이 아니다. */
    ready: Record<string, boolean>;
  };
  web_ui: boolean;
}

/** `POST /matches/{id}/orders` 응답 — 접수 판정(집행 판정은 엔진이 다시 한다). */
export interface OrderVerdictResponse {
  status: 'ACCEPT' | 'REJECT';
  reason: string;
  detail: string;
  order_id: string;
  tick: number;
  due_tick?: number;
  deliver_ticks?: number;
}

export interface ReplayMeta {
  match_id: string;
  ticks: number;
  final_hash: string | null;
  scenario_id: string;
  seed: number;
  time_limit_ticks: number;
  beachhead_ticks: number;
  manifest: Record<string, unknown>;
  counts: { orders: number; events: number; lock_updates: number };
  hashes: { interval_ticks: number; entries: { tick: number; hash: string }[]; final?: unknown };
  metrics: Record<string, unknown>;
  speeds: number[];
  verification?: { ok: boolean; reason: string; first_mismatch_tick: number | null };
}

export interface CommanderIntentView {
  intent_id: string;
  side: Side;
  issued_at_tick: number;
  valid_until_tick: number;
  main_effort: { x: number; y: number };
  objectives: { objective_id: string; weight: number; hold_ticks: number }[];
  msr_priority: string;
  air_priority: string;
  constraints: string[];
  fallback_policy: string;
}

/** `GET /matches/{id}/snapshot` · `GET /replay/snapshot` — 지휘관이 보는 것. */
export interface SnapshotPayload {
  side: Side;
  role: 'COMMANDER' | 'BATTALION' | 'SORTIE';
  tick: number;
  phase: Phase;
  intent: CommanderIntentView | null;
  intent_age_ticks: number;
  allowed_orders: string[];
  human_controlled: string[];
  max_orders: number;
}

export interface ReplayOrderRow {
  tick: number;
  status: string;
  reason: string;
  detail: string;
  source: string;
  order: {
    kind: string;
    order_id?: string;
    side?: Side;
    unit_id?: string;
    battery_id?: string;
    supplier_id?: string;
    receiver_id?: string;
    role?: SortieRole;
    rationale?: string;
    issuer?: string;
    priority?: number;
    target?: SectorTuple | null;
    to?: SectorTuple | null;
    sector?: SectorTuple | null;
  };
}

export const SIDES: readonly Side[] = ['BLUE', 'RED'];

export function isState(value: StreamMessage): value is StateMessage {
  return value.type === 'state';
}

export function isDelta(value: StreamMessage): value is DeltaMessage {
  return value.type === 'delta';
}

export function isEvent(value: StreamMessage): value is EventMessage {
  return value.type === 'event';
}
