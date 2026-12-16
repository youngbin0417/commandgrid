/**
 * 오퍼레이터 콘솔 모델 — 서버가 준 `coa`·`approval`·`moe`·`decisions`를 화면이 그릴 수 있는
 * 모양으로만 바꾼다. 판정·계산은 없다(N-18).
 *
 * 여기 있는 것은 전부 순수 함수다. 그래서 DOM 없이 테스트할 수 있고, 화면(DOM)과 값(모델)이
 * 섞이지 않는다. `fog` 뷰 격리는 서버가 이미 했지만(`console_api`), 클라이언트도 한 번 더
 * 좁힌다 — 두 겹이면 한쪽이 틀려도 상대 진영이 화면에 남지 않는다(I-6).
 */

import type {
  ApprovalBlock,
  ApprovalQueueItem,
  ApprovalSummary,
  CoaBlock,
  CoaRowView,
  DecisionRowView,
  MoeBlock,
  MoeJudgeView,
  MoeSamplePoint,
  MoeSeriesPoint,
  MoeSideView,
  Side,
  StateMessage,
  View,
} from './protocol';

// ---------- 격리 ----------

/** 지금 화면이 보여 줄 진영. `fog`는 한 진영뿐이다. */
export function visibleSides(view: View, side: Side): Side[] {
  return view === 'fog' ? [side] : ['BLUE', 'RED'];
}

export function isVisible(view: View, side: Side, candidate: Side): boolean {
  return view === 'spectator' || candidate === side;
}

/** 콘솔 블록에서 보이지 않는 진영을 지운 사본. 서버 격리가 뚫렸을 때의 마지막 문이다. */
export function isolateBlocks(
  source: Pick<StateMessage, 'coa' | 'approval' | 'moe'>,
  view: View,
  side: Side,
): { coa?: CoaBlock; approval?: ApprovalBlock; moe?: MoeBlock } {
  const allowed = new Set(visibleSides(view, side));
  const result: { coa?: CoaBlock; approval?: ApprovalBlock; moe?: MoeBlock } = {};
  if (source.coa !== undefined) {
    const sides: CoaBlock['sides'] = {};
    for (const candidate of allowed) {
      const row = source.coa.sides[candidate];
      if (row !== undefined) {
        sides[candidate] = row;
      }
    }
    result.coa = { ...source.coa, sides };
  }
  if (source.approval !== undefined) {
    const queue = source.approval.queue.filter((item) => allowed.has(item.side));
    const summary = source.approval.summary;
    const sideSummary = source.approval.side_summary;
    result.approval = {
      ...source.approval,
      queue,
      ...(summary === undefined || view === 'spectator' ? {} : { summary: undefined }),
      side_summary:
        sideSummary !== undefined && allowed.has(sideSummary.side ?? side) ? sideSummary : undefined,
    };
  }
  if (source.moe !== undefined) {
    const sides: MoeBlock['sides'] = {};
    for (const candidate of allowed) {
      const values = source.moe.sides[candidate];
      if (values !== undefined) {
        sides[candidate] = values;
      }
    }
    const series: MoeSeriesPoint[] = source.moe.series.map((point) => {
      const next: MoeSeriesPoint = { tick: point.tick };
      for (const candidate of allowed) {
        const values = point[candidate];
        if (values !== undefined) {
          next[candidate] = values;
        }
      }
      return next;
    });
    result.moe = { ...source.moe, sides, series };
  }
  return result;
}

// ---------- ② COA ----------

export interface CoaActionLine {
  index: number;
  kind: string;
  label: string;
  unitOrRole: string;
  target: string | null;
  ref: string | null;
  orderId: string;
}

export interface CoaPanelModel {
  side: Side;
  coaId: string | null;
  tick: number | null;
  seatId: string | null;
  statement: string;
  priorities: string[];
  actions: CoaActionLine[];
  rationale: { id: string; ref: string; claim: string }[];
  risk: { level: string; drivers: string[]; note: string } | null;
  expectedMoe: { key: string; value: number }[];
  confidence: number | null;
  approvalRequired: boolean;
  approvalReasons: string[];
  verdict: {
    executed: number;
    held: number;
    droppedActions: number;
    droppedRationale: number;
    coverageMilli: number;
  } | null;
  empty: string | null;
}

const KIND_LABEL: Record<string, string> = {
  move: '이동',
  attack: '공격',
  support_fire: '포격',
  naval_gunfire: '함포',
  defend: '방어',
  withdraw: '철수',
  hold: '사수',
  resupply: '보급',
  jam: '재밍',
  recon: '정찰',
  sortie: '소티',
};

export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind;
}

function orderField(order: Record<string, unknown>, key: string): unknown {
  return order[key];
}

function actionTarget(order: Record<string, unknown>): string | null {
  const keys = ['to', 'target', 'sector'];
  for (const key of keys) {
    const value = orderField(order, key);
    if (typeof value === 'object' && value !== null) {
      const row = value as { x?: unknown; y?: unknown };
      if (typeof row.x === 'number' && typeof row.y === 'number') {
        return `${row.x},${row.y}`;
      }
    }
  }
  return null;
}

export function coaPanel(row: CoaRowView | null | undefined, side: Side): CoaPanelModel {
  const base: CoaPanelModel = {
    side,
    coaId: null,
    tick: null,
    seatId: null,
    statement: '',
    priorities: [],
    actions: [],
    rationale: [],
    risk: null,
    expectedMoe: [],
    confidence: null,
    approvalRequired: false,
    approvalReasons: [],
    verdict: null,
    empty: '아직 기록된 COA가 없습니다 — 지휘 주기가 오면 채워집니다.',
  };
  if (row === null || row === undefined) {
    return base;
  }
  const actions: CoaActionLine[] = row.actions.map((action, index) => {
    const unitId = action.unit_id ?? (typeof action.order['role'] === 'string' ? action.order['role'] : null);
    return {
      index,
      kind: action.kind,
      label: kindLabel(action.kind),
      unitOrRole: unitId ?? '—',
      target: action.target === null ? actionTarget(action.order) : `${action.target[0]},${action.target[1]}`,
      ref: action.ref,
      orderId: action.order_id,
    };
  });
  return {
    side,
    coaId: row.coa_id,
    tick: row.tick,
    seatId: row.seat_id,
    statement: row.intent.statement === '' ? '(의도 문장 없음 — 명령 배열로 접힌 COA)' : row.intent.statement,
    priorities: row.intent.priorities,
    actions,
    rationale: row.rationale.map((item) => ({ id: item.id, ref: item.ref, claim: item.claim })),
    risk: row.risk.note === '' && row.risk.drivers.length === 0 ? null : row.risk,
    expectedMoe: Object.entries(row.expected_moe)
      .map(([key, value]) => ({ key, value }))
      .sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0)),
    confidence: row.confidence_milli > 0 ? row.confidence_milli : null,
    approvalRequired: row.approval.required,
    approvalReasons: row.approval.reasons,
    verdict:
      row.verdict === undefined
        ? null
        : {
            executed: row.verdict.executed,
            held: row.verdict.approval_held,
            droppedActions: row.verdict.dropped_actions,
            droppedRationale: row.verdict.dropped_rationale.length,
            coverageMilli: row.verdict.coverage_milli,
          },
    empty: null,
  };
}

// ---------- ③ 승인 큐 ----------

export const REJECT_REASONS: { code: string; label: string }[] = [
  { code: 'bad_intel', label: '근거가 틀렸다' },
  { code: 'roe_violation', label: 'ROE 위반' },
  { code: 'wrong_priority', label: '우선순위 오판' },
  { code: 'excessive_risk', label: '위험 과다' },
  { code: 'stale', label: '시효 지남' },
  { code: 'other', label: '기타' },
];

export const TRIGGER_LABEL: Record<string, string> = {
  fires_in_restricted_zone: '제한 구역 화력',
  sortie_commit: '소티 발진',
  ew_jamming: '전자전 재밍',
  formation_withdraw: '제대 철수',
  reserve_commit: '예비대 투입',
  objective_priority_change: '목표 우선순위 변경',
};

export function triggerLabel(trigger: string): string {
  return TRIGGER_LABEL[trigger] ?? trigger;
}

export interface ApprovalGroup {
  coaId: string;
  side: Side;
  triggers: string[];
  heldTick: number;
  expiresTick: number;
  /** 만료까지 남은 틱. 지났으면 0 이하. */
  remaining: number;
  items: { index: number; kind: string; label: string; unitOrRole: string; target: string | null }[];
}

/** 같은 COA의 보류 항을 한 묶음으로 — 승인·기각은 `(coa_id, indexes)` 단위다. */
export function approvalGroups(block: ApprovalBlock | undefined, tick: number): ApprovalGroup[] {
  if (block === undefined) {
    return [];
  }
  const byCoa = new Map<string, ApprovalGroup>();
  for (const item of block.queue) {
    const group = byCoa.get(item.coa_id);
    const line = {
      index: item.action_index,
      kind: item.kind,
      label: kindLabel(item.kind),
      unitOrRole:
        typeof item.order['unit_id'] === 'string'
          ? String(item.order['unit_id'])
          : typeof item.order['role'] === 'string'
            ? String(item.order['role'])
            : '—',
      target: actionTarget(item.order),
    };
    if (group === undefined) {
      byCoa.set(item.coa_id, {
        coaId: item.coa_id,
        side: item.side,
        triggers: [...item.triggers],
        heldTick: item.held_tick,
        expiresTick: item.expires_tick,
        remaining: item.expires_tick - tick,
        items: [line],
      });
      continue;
    }
    group.items.push(line);
    group.triggers = Array.from(new Set([...group.triggers, ...item.triggers])).sort();
    group.expiresTick = Math.min(group.expiresTick, item.expires_tick);
    group.remaining = group.expiresTick - tick;
  }
  return [...byCoa.values()].sort((a, b) => a.expiresTick - b.expiresTick);
}

export function approvalSummary(block: ApprovalBlock | undefined): ApprovalSummary | null {
  if (block === undefined) {
    return null;
  }
  return block.summary ?? block.side_summary ?? null;
}

export function rejectReasonLabel(code: string): string {
  return REJECT_REASONS.find((item) => item.code === code)?.label ?? code;
}

// ---------- ④ 지침·잠금 ----------

export interface GuidanceModel {
  policy: string;
  enabled: boolean;
  timeoutTicks: number;
  onTimeout: string;
  triggers: string[];
  restrictedZones: string[];
  reserveUnits: string[];
  readOnly: boolean;
  /** 지침(우선 목표·금지 구역·교전 제한)를 지금 바꿀 수 있는가. */
  editable: false;
  note: string;
}

export function guidanceModel(block: ApprovalBlock | undefined): GuidanceModel {
  if (block === undefined) {
    return {
      policy: '—',
      enabled: false,
      timeoutTicks: 0,
      onTimeout: '—',
      triggers: [],
      restrictedZones: [],
      reserveUnits: [],
      readOnly: true,
      editable: false,
      note: '이 매치는 승인 게이트가 기록되지 않았습니다(구버전 아티팩트).',
    };
  }
  return {
    policy: block.policy ?? '—',
    enabled: block.enabled,
    timeoutTicks: block.timeout_ticks,
    onTimeout: block.on_timeout ?? '—',
    triggers: block.triggers,
    restrictedZones: block.restricted_zones.map((zone) => `${zone[0]},${zone[1]}`),
    reserveUnits: block.reserve_units,
    readOnly: block.read_only === true,
    editable: false,
    note:
      block.enabled === false
        ? '승인 게이트가 꺼져 있습니다 — 새 매치에서 "오퍼레이터 승인(A-2)"을 켜면 고영향 항이 보류됩니다.'
        : block.read_only === true
          ? '리플레이 — 지침·잠금을 바꿀 수 없습니다.'
          : '지침(우선 목표·금지 구역·교전 제한)은 매치 설정([approval])에서 정해집니다. 실행 중 변경은 아직 계약에 없습니다.',
  };
}

// ---------- ⑤ 결정 감사 추적 ----------

export interface DecisionLine {
  tick: number;
  side: Side;
  seq: number;
  tier: string;
  outcome: string;
  reason: string;
  latencyMs: number;
  coaId: string;
  held: number;
  accepted: number;
  dropped: number;
  costUsdMicro: number;
  credit: number | null;
}

export function decisionLines(rows: DecisionRowView[], limit = 40): DecisionLine[] {
  return rows
    .slice(-limit)
    .slice()
    .reverse()
    .map((row) => ({
      tick: row.tick,
      side: row.side,
      seq: row.decision_seq,
      tier: row.tier,
      outcome: row.outcome,
      reason: row.reason,
      latencyMs: row.latency_ms,
      coaId: row.coa_id,
      held: row.approval_held,
      accepted: row.accepted,
      dropped: row.dropped,
      costUsdMicro: row.cost_usd_micro,
      credit: row.credit_milli,
    }));
}

// ---------- ⑥ 작전 효과 ----------

export interface MoeMetricRow {
  key: 'objective_attainment' | 'force_preservation' | 'readiness' | 'rationale_coverage_milli';
  label: string;
  value: number | null;
  /** `moe.toml`의 성공 문턱(0..1000). 없으면 `null`. */
  threshold: number | null;
  passes: boolean | null;
}

export const MOE_LABEL: Record<MoeMetricRow['key'], string> = {
  objective_attainment: '목표 달성',
  force_preservation: '전력 보존',
  readiness: '보급·통신 가동',
  rationale_coverage_milli: '근거 충실도',
};

export function moeRows(values: MoeSideView | undefined, judge: MoeJudgeView | null): MoeMetricRow[] {
  const thresholdOf = (key: MoeMetricRow['key']): number | null => {
    if (judge === null) {
      return null;
    }
    if (key === 'objective_attainment') {
      return judge.success.objective_attainment_min;
    }
    if (key === 'force_preservation') {
      return judge.success.force_preservation_min;
    }
    if (key === 'readiness') {
      return judge.success.readiness_min;
    }
    return null;
  };
  const keys: MoeMetricRow['key'][] = [
    'objective_attainment',
    'force_preservation',
    'readiness',
    'rationale_coverage_milli',
  ];
  return keys.map((key) => {
    const value = values === undefined ? null : values[key];
    const threshold = thresholdOf(key);
    return {
      key,
      label: MOE_LABEL[key],
      value,
      threshold,
      passes: value === null || threshold === null ? null : value >= threshold,
    };
  });
}

/** 시계열 한 진영·한 값의 폴리라인 점 목록(0..1000 → 0..height, y는 위가 1000). */
export function sparkPoints(
  series: MoeSeriesPoint[],
  side: Side,
  key: MoeMetricRow['key'],
  width: number,
  height: number,
): { x: number; y: number }[] {
  const points: { tick: number; value: number }[] = [];
  for (const point of series) {
    const sample = point[side];
    if (sample === undefined) {
      continue;
    }
    const value = sampleValue(sample, key);
    if (value === null) {
      continue;
    }
    points.push({ tick: point.tick, value });
  }
  if (points.length === 0) {
    return [];
  }
  const first = points[0]?.tick ?? 0;
  const last = points[points.length - 1]?.tick ?? first;
  const span = Math.max(1, last - first);
  return points.map((point) => ({
    x: ((point.tick - first) / span) * width,
    y: height - (Math.max(0, Math.min(1000, point.value)) / 1000) * height,
  }));
}

function sampleValue(sample: MoeSamplePoint, key: MoeMetricRow['key']): number | null {
  return sample[key];
}

export function polyline(points: { x: number; y: number }[]): string {
  return points.map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(' ');
}

export function formatMilli(value: number | null): string {
  return value === null ? '—' : `${Math.round(value / 10)}%`;
}

export function formatMicroUsd(value: number | null): string {
  if (value === null) {
    return '—';
  }
  return `${(value / 1000).toFixed(2)} mUSD`;
}

export function formatCredit(value: number | null): string {
  return value === null ? '미확정' : `${value}`;
}

export function missionSuccessLabel(values: MoeSideView | undefined, judge: MoeJudgeView | null): string {
  if (judge === null) {
    return '심판 없음(moe.toml)';
  }
  if (values === undefined || values.mission_success === null) {
    return '판정 보류(가동률 미측정)';
  }
  return values.mission_success ? '임무 성공' : '임무 미달';
}

/** 큐에 남은 진영별 보류 수 — 상단 배지용. */
export function pendingBySide(block: ApprovalBlock | undefined): Record<Side, number> {
  const counts: Record<Side, number> = { BLUE: 0, RED: 0 };
  for (const item of block?.queue ?? []) {
    counts[item.side] += 1;
  }
  return counts;
}

export function queueItemLabel(item: ApprovalQueueItem): string {
  const unit =
    typeof item.order['unit_id'] === 'string'
      ? item.order['unit_id']
      : typeof item.order['role'] === 'string'
        ? item.order['role']
        : '—';
  return `${kindLabel(item.kind)} ${unit}`;
}
