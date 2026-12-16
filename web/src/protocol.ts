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
  /** 콘솔 블록 — 라이브·리플레이 모두 같은 키로 온다(설계 §4.8, P4-9). */
  coa?: CoaBlock;
  approval?: ApprovalBlock;
  moe?: MoeBlock;
}

// ---------- 오퍼레이터 콘솔 블록 (P4-9) ----------

/** COA의 작전 항목 하나 — `kind`·`order_id`·표적은 서버가 이미 판정한 값이다. */
export interface CoaActionView {
  kind: string;
  ref: string | null;
  order_id: string;
  unit_id: string | null;
  target: SectorTuple | null;
  order: Record<string, unknown>;
}

/** 근거 참조 — `ref`가 COP 식별자(목표·추적·부대)를 가리킨다(I-14). */
export interface CoaRationaleView {
  id: string;
  kind: string;
  ref: string;
  claim: string;
}

export interface CoaVerdictView {
  problems: string[];
  dropped_rationale: string[];
  dropped_actions: number;
  trimmed: number;
  forced: string[];
  coverage_milli: number;
  approval_held: number;
  executed: number;
}

/** `coa.{SIDE}.jsonl` 한 행 — 콘솔 ②가 그리는 것. */
export interface CoaRowView {
  schema: string;
  match_id: string;
  coa_id: string;
  side: Side;
  seat_id: string;
  decision_seq: number;
  tick: number;
  source: string;
  intent: { statement: string; revision: number; priorities: string[] };
  actions: CoaActionView[];
  rationale: CoaRationaleView[];
  risk: { level: string; drivers: string[]; note: string };
  expected_moe: Record<string, number>;
  confidence_milli: number;
  approval: { required: boolean; reasons: string[] };
  verdict?: CoaVerdictView;
}

export interface CoaBlock {
  schema: string;
  tick: number;
  /** `fog` 뷰는 요청 진영 하나만 온다(I-6). */
  sides: Partial<Record<Side, CoaRowView | null>>;
}

export interface ApprovalQueueItem {
  coa_id: string;
  side: Side;
  seat_id: string;
  action_index: number;
  kind: string;
  ref: string | null;
  order_id: string;
  triggers: string[];
  held_tick: number;
  expires_tick: number;
  order: Record<string, unknown>;
}

export interface ApprovalSummary {
  schema: string;
  enabled: boolean;
  policy: string;
  timeout_ticks: number;
  on_timeout: string;
  triggers: string[];
  restricted_zones: SectorTuple[];
  reserve_units: string[];
  coas: number;
  actions: number;
  held: number;
  approved: number;
  modified: number;
  rejected: number;
  expired: number;
  auto_approved: number;
  notices: number;
  pending: number;
  resolved: number;
  approval_rate: number | null;
  reject_rate: number | null;
  expired_rate: number | null;
  reject_reasons: Record<string, number>;
  rationale_coverage_milli: number | null;
  latency_ticks_p50: number | null;
  latency_ticks_p95: number | null;
  digest?: Partial<Record<Side, string>>;
  audit_digest?: string;
  /** 한 진영 요약(`fog`)에만 있다. */
  side?: Side;
}

export interface ApprovalBlock {
  schema: string;
  policy: string | null;
  timeout_ticks: number;
  enabled: boolean;
  on_timeout: string | null;
  triggers: string[];
  restricted_zones: SectorTuple[];
  reserve_units: string[];
  pending: number;
  queue: ApprovalQueueItem[];
  /** 관전자 시점의 전역 요약(양 진영). */
  summary?: ApprovalSummary;
  /** `fog` 시점의 자기 진영 요약. */
  side_summary?: ApprovalSummary;
  /** 리플레이 — 승인할 수 없다. */
  read_only?: boolean;
}

export interface MoeSourceView {
  score: number;
  ticks: number;
  weight_sum: number;
  live_strength: number;
  initial_strength: number;
  msr_uptime_milli: number;
  comms_uptime_milli: number | null;
}

/** 한 진영의 MOE 벡터 — 미측정은 `null`이지 0이 아니다(§11.3). */
export interface MoeSideView {
  objective_attainment: number;
  force_preservation: number | null;
  readiness: number | null;
  rationale_coverage_milli: number | null;
  rationale_dropped: number;
  mission_success: boolean | null;
  cost_per_decision_usd_micro: number | null;
  cost_window_decisions: number;
  source: MoeSourceView;
}

/** 시계열 한 점 — ⑥이 그리는 네 값만 담는다. */
export interface MoeSamplePoint {
  objective_attainment: number;
  force_preservation: number | null;
  readiness: number | null;
  rationale_coverage_milli: number | null;
}

export interface MoeSeriesPoint {
  tick: number;
  BLUE?: MoeSamplePoint;
  RED?: MoeSamplePoint;
}

export interface MoeJudgeView {
  scenario_id: string;
  success: {
    objective_attainment_min: number;
    force_preservation_min: number;
    readiness_min: number;
  };
}

export interface MoeBlock {
  schema: string;
  tick: number;
  /** `moe.toml`이 없으면 `null` — 심판 없이 "성공"을 만들지 않는다. */
  judge: MoeJudgeView | null;
  sides: Partial<Record<Side, MoeSideView>>;
  sample_every_ticks: number;
  series: MoeSeriesPoint[];
}

/** `GET /matches/{id}/decisions` 한 행 — 라우팅 + 신용(⑤). */
export interface DecisionRowView {
  tick: number;
  side: Side;
  decision_seq: number;
  seat_id: string;
  tier: string;
  fallback_tier: string | null;
  outcome: string;
  reason: string;
  latency_ms: number;
  deadline_margin_ms: number;
  orders: number;
  accepted: number;
  dropped: number;
  coa_id: string;
  approval_required: boolean;
  approval_held: number;
  approval_triggers: string[];
  cost_usd_micro: number;
  /** 교전이 끝나야 확정된다 — 그 전에는 `null`. */
  credit_milli: number | null;
}

export interface DecisionsResponse {
  schema: string;
  match_id: string;
  tick: number;
  credit_finalized: boolean;
  limit: number;
  rows: DecisionRowView[];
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
