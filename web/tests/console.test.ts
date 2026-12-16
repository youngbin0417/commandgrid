/**
 * 콘솔 모델 테스트 — `fog` 격리·COA·승인 큐·MOE·결정 추적 (설계 §4.8, P4-9).
 *
 * 화면(DOM)이 아니라 값만 검사한다. 여기서 잡히지 않으면 화면이 틀린 값을 예쁘게 그린다.
 */

import { describe, expect, it } from 'vitest';

import {
  approvalGroups,
  approvalSummary,
  coaPanel,
  decisionLines,
  formatMicroUsd,
  formatMilli,
  guidanceModel,
  isolateBlocks,
  missionSuccessLabel,
  moeRows,
  pendingBySide,
  polyline,
  rejectReasonLabel,
  REJECT_REASONS,
  sparkPoints,
  triggerLabel,
  visibleSides,
} from '../src/console';
import type {
  ApprovalBlock,
  CoaBlock,
  DecisionRowView,
  MoeBlock,
  MoeSideView,
  StateMessage,
} from '../src/protocol';

function coaRow(side: 'BLUE' | 'RED', coaId: string) {
  return {
    schema: 'coa-v1',
    match_id: 'm-1',
    coa_id: coaId,
    side,
    seat_id: `${side}:TOC-C2`,
    decision_seq: 1,
    tick: 200,
    source: 'orders',
    intent: { statement: '', revision: 0, priorities: ['obj:OBJ-RG-02'] },
    actions: [
      {
        kind: 'sortie',
        ref: null,
        order_id: 'ord-1',
        unit_id: null,
        target: [4, 9] as [number, number],
        order: { role: 'ISR' },
      },
      {
        kind: 'move',
        ref: 'r1',
        order_id: 'ord-2',
        unit_id: 'BLU-ARM-101',
        target: [22, 9] as [number, number],
        order: {},
      },
    ],
    rationale: [{ id: 'r1', kind: 'obj', ref: 'OBJ-RG-02', claim: 'ridge is open' }],
    risk: { level: 'high', drivers: ['obj:OBJ-RG-02'], note: 'thin line' },
    expected_moe: { objective: 120, preservation: -30 },
    confidence_milli: 640,
    approval: { required: true, reasons: ['sortie_commit'] },
    verdict: {
      problems: [],
      dropped_rationale: [],
      dropped_actions: 0,
      trimmed: 0,
      forced: ['sortie_commit'],
      coverage_milli: 1000,
      approval_held: 1,
      executed: 1,
    },
  };
}

function coaBlock(): CoaBlock {
  return {
    schema: 'coa-v1',
    tick: 200,
    sides: { BLUE: coaRow('BLUE', 'coa-000200-02'), RED: coaRow('RED', 'coa-000200-07') },
  };
}

function approvalBlock(): ApprovalBlock {
  return {
    schema: 'approval-v1',
    policy: 'A-2',
    timeout_ticks: 60,
    enabled: true,
    on_timeout: 'expire',
    triggers: ['sortie_commit', 'fires_in_restricted_zone'],
    restricted_zones: [[9, 7]],
    reserve_units: [],
    pending: 3,
    queue: [
      {
        coa_id: 'coa-000200-02',
        side: 'BLUE',
        seat_id: 'BLUE:TOC-C2',
        action_index: 0,
        kind: 'sortie',
        ref: null,
        order_id: 'ord-1',
        triggers: ['sortie_commit'],
        held_tick: 200,
        expires_tick: 260,
        order: { role: 'ISR' },
      },
      {
        coa_id: 'coa-000200-02',
        side: 'BLUE',
        seat_id: 'BLUE:TOC-C2',
        action_index: 4,
        kind: 'attack',
        ref: null,
        order_id: 'ord-4',
        triggers: ['fires_in_restricted_zone'],
        held_tick: 200,
        expires_tick: 250,
        order: { unit_id: 'BLU-ART-101', target: { x: 9, y: 7 } },
      },
      {
        coa_id: 'coa-000200-07',
        side: 'RED',
        seat_id: 'RED:TOC-C2',
        action_index: 1,
        kind: 'move',
        ref: null,
        order_id: 'ord-9',
        triggers: ['formation_withdraw'],
        held_tick: 205,
        expires_tick: 265,
        order: { unit_id: 'RED-INF-101' },
      },
    ],
    summary: {
      schema: 'approval-v1',
      enabled: true,
      policy: 'A-2',
      timeout_ticks: 60,
      on_timeout: 'expire',
      triggers: ['sortie_commit'],
      restricted_zones: [[9, 7]],
      reserve_units: [],
      coas: 6,
      actions: 40,
      held: 9,
      approved: 3,
      modified: 1,
      rejected: 2,
      expired: 3,
      auto_approved: 0,
      notices: 0,
      pending: 3,
      resolved: 9,
      approval_rate: 0.4444,
      reject_rate: 0.2222,
      expired_rate: 0.3333,
      reject_reasons: { roe_violation: 2 },
      rationale_coverage_milli: 1000,
      latency_ticks_p50: 20,
      latency_ticks_p95: 60,
      digest: { BLUE: 'aa', RED: 'bb' },
    },
  };
}

function moeSide(overrides: Partial<MoeSideView> = {}): MoeSideView {
  return {
    objective_attainment: 720,
    force_preservation: 660,
    readiness: null,
    rationale_coverage_milli: 1000,
    rationale_dropped: 0,
    mission_success: null,
    cost_per_decision_usd_micro: 454,
    cost_window_decisions: 12,
    source: {
      score: 500,
      ticks: 300,
      weight_sum: 7,
      live_strength: 9000,
      initial_strength: 10000,
      msr_uptime_milli: 900,
      comms_uptime_milli: null,
    },
    ...overrides,
  };
}

function moeBlock(): MoeBlock {
  return {
    schema: 'moe-v1',
    tick: 300,
    judge: {
      scenario_id: 'sc-east-coast-01',
      success: {
        objective_attainment_min: 600,
        force_preservation_min: 600,
        readiness_min: 700,
      },
    },
    sides: { BLUE: moeSide(), RED: moeSide({ objective_attainment: 300 }) },
    sample_every_ticks: 100,
    series: [
      {
        tick: 100,
        BLUE: {
          objective_attainment: 500,
          force_preservation: 900,
          readiness: 800,
          rationale_coverage_milli: 1000,
        },
        RED: {
          objective_attainment: 200,
          force_preservation: 900,
          readiness: 800,
          rationale_coverage_milli: 1000,
        },
      },
      {
        tick: 200,
        BLUE: {
          objective_attainment: 700,
          force_preservation: 800,
          readiness: 800,
          rationale_coverage_milli: 1000,
        },
        RED: {
          objective_attainment: 300,
          force_preservation: 800,
          readiness: 800,
          rationale_coverage_milli: 1000,
        },
      },
    ],
  };
}

describe('fog 격리', () => {
  it('spectator는 두 진영, fog는 한 진영만 보여 준다', () => {
    expect(visibleSides('spectator', 'BLUE')).toEqual(['BLUE', 'RED']);
    expect(visibleSides('fog', 'RED')).toEqual(['RED']);
  });

  it('fog에서 상대 진영의 COA·큐·MOE·시계열을 지운다', () => {
    const blocks: Pick<StateMessage, 'coa' | 'approval' | 'moe'> = {
      coa: coaBlock(),
      approval: approvalBlock(),
      moe: moeBlock(),
    };
    const isolated = isolateBlocks(blocks, 'fog', 'BLUE');
    expect(Object.keys(isolated.coa?.sides ?? {})).toEqual(['BLUE']);
    expect(Object.keys(isolated.moe?.sides ?? {})).toEqual(['BLUE']);
    expect(isolated.approval?.queue.map((item) => item.side)).toEqual(['BLUE', 'BLUE']);
    expect(isolated.approval?.summary).toBeUndefined();
    expect(isolated.moe?.series.every((point) => point.RED === undefined)).toBe(true);
    expect(JSON.stringify({ coa: isolated.coa, approval: isolated.approval, moe: isolated.moe })).not.toContain(
      '"RED"',
    );
  });

  it('spectator는 그대로 둔다', () => {
    const blocks = { coa: coaBlock(), approval: approvalBlock(), moe: moeBlock() };
    const isolated = isolateBlocks(blocks, 'spectator', 'BLUE');
    expect(Object.keys(isolated.coa?.sides ?? {})).toEqual(['BLUE', 'RED']);
    expect(isolated.approval?.queue).toHaveLength(3);
    expect(isolated.approval?.summary).toBeDefined();
  });
});

describe('② COA', () => {
  it('의도·작전 항목·근거·리스크·기대 MOE를 줄로 만든다', () => {
    const panel = coaPanel(coaRow('BLUE', 'coa-1'), 'BLUE');
    expect(panel.empty).toBeNull();
    expect(panel.coaId).toBe('coa-1');
    expect(panel.statement).toContain('명령 배열');
    expect(panel.priorities).toEqual(['obj:OBJ-RG-02']);
    expect(panel.actions).toHaveLength(2);
    expect(panel.actions[0]?.unitOrRole).toBe('ISR');
    expect(panel.actions[1]?.unitOrRole).toBe('BLU-ARM-101');
    expect(panel.actions[1]?.ref).toBe('r1');
    expect(panel.actions[1]?.target).toBe('22,9');
    expect(panel.rationale[0]?.ref).toBe('OBJ-RG-02');
    expect(panel.risk?.level).toBe('high');
    expect(panel.expectedMoe).toEqual([
      { key: 'objective', value: 120 },
      { key: 'preservation', value: -30 },
    ]);
    expect(panel.verdict?.coverageMilli).toBe(1000);
  });

  it('기록이 없으면 빈 상태를 말한다', () => {
    const panel = coaPanel(null, 'BLUE');
    expect(panel.empty).not.toBeNull();
    expect(panel.actions).toHaveLength(0);
  });
});

describe('③ 승인 큐', () => {
  it('같은 COA의 보류 항을 한 묶음으로 묶고 만료가 이른 순서로 정렬한다', () => {
    const groups = approvalGroups(approvalBlock(), 205);
    expect(groups.map((group) => group.coaId)).toEqual(['coa-000200-02', 'coa-000200-07']);
    const first = groups[0];
    expect(first?.items.map((item) => item.index)).toEqual([0, 4]);
    expect(first?.items[1]?.target).toBe('9,7');
    expect(first?.triggers).toEqual(['fires_in_restricted_zone', 'sortie_commit']);
    // 가장 이른 만료(250)를 묶음의 만료로 쓴다.
    expect(first?.expiresTick).toBe(250);
    expect(first?.remaining).toBe(45);
  });

  it('큐가 없으면 빈 목록이다', () => {
    expect(approvalGroups(undefined, 0)).toEqual([]);
    expect(approvalGroups({ ...approvalBlock(), queue: [] }, 0)).toEqual([]);
  });

  it('요약은 관전자 summary, fog는 side_summary를 쓴다', () => {
    const block = approvalBlock();
    expect(approvalSummary(block)?.held).toBe(9);
    const fog: ApprovalBlock = {
      ...block,
      summary: undefined,
      side_summary: { ...block.summary!, side: 'BLUE', held: 4 },
    };
    expect(approvalSummary(fog)?.held).toBe(4);
  });

  it('진영별 보류 수를 센다', () => {
    expect(pendingBySide(approvalBlock())).toEqual({ BLUE: 2, RED: 1 });
    expect(pendingBySide(undefined)).toEqual({ BLUE: 0, RED: 0 });
  });

  it('기각 사유 코드 6종과 한국어 라벨이 계약과 같다', () => {
    expect(REJECT_REASONS.map((item) => item.code)).toEqual([
      'bad_intel',
      'roe_violation',
      'wrong_priority',
      'excessive_risk',
      'stale',
      'other',
    ]);
    expect(rejectReasonLabel('roe_violation')).toBe('ROE 위반');
    expect(rejectReasonLabel('unknown')).toBe('unknown');
  });

  it('트리거 라벨을 사람 말로 바꾼다', () => {
    expect(triggerLabel('sortie_commit')).toBe('소티 발진');
    expect(triggerLabel('something_new')).toBe('something_new');
  });
});

describe('④ 지침·잠금', () => {
  it('정책·트리거·제한 구역을 그대로 보여 주고 편집은 계약 밖이라고 말한다', () => {
    const guidance = guidanceModel(approvalBlock());
    expect(guidance.policy).toBe('A-2');
    expect(guidance.triggers).toContain('sortie_commit');
    expect(guidance.restrictedZones).toEqual(['9,7']);
    expect(guidance.editable).toBe(false);
    expect(guidance.note).toContain('[approval]');
  });

  it('게이트가 꺼져 있으면 켜는 법을 말한다', () => {
    const guidance = guidanceModel({ ...approvalBlock(), enabled: false });
    expect(guidance.note).toContain('A-2');
  });

  it('리플레이는 읽기 전용이다', () => {
    const guidance = guidanceModel({ ...approvalBlock(), read_only: true });
    expect(guidance.readOnly).toBe(true);
    expect(guidance.note).toContain('리플레이');
  });
});

describe('⑤ 결정 감사 추적', () => {
  const row = (seq: number, credit: number | null): DecisionRowView => ({
    tick: 100 + seq,
    side: 'BLUE',
    decision_seq: seq,
    seat_id: 'BLUE:TOC-C2',
    tier: 'fast',
    fallback_tier: null,
    outcome: 'OK',
    reason: 'fast_prior_fits',
    latency_ms: 120,
    deadline_margin_ms: 900,
    orders: 4,
    accepted: 3,
    dropped: 1,
    coa_id: `coa-${100 + seq}`,
    approval_required: true,
    approval_held: 1,
    approval_triggers: ['sortie_commit'],
    cost_usd_micro: 454,
    credit_milli: credit,
  });

  it('최근 결정부터 뒤집어 보여 주고 미확정 신용을 그대로 둔다', () => {
    const lines = decisionLines([row(1, null), row(2, null)], 40);
    expect(lines.map((line) => line.seq)).toEqual([2, 1]);
    expect(lines[0]?.credit).toBeNull();
    expect(lines[0]?.held).toBe(1);
  });

  it('확정된 신용은 숫자로 남는다', () => {
    const lines = decisionLines([row(1, 42)], 40);
    expect(lines[0]?.credit).toBe(42);
  });
});

describe('⑥ 작전 효과', () => {
  it('심판 문턱과 값을 나란히 놓고 통과 여부를 표시한다', () => {
    const rows = moeRows(moeSide(), moeBlock().judge);
    expect(rows.map((row) => row.key)).toEqual([
      'objective_attainment',
      'force_preservation',
      'readiness',
      'rationale_coverage_milli',
    ]);
    const attainment = rows[0];
    expect(attainment?.value).toBe(720);
    expect(attainment?.threshold).toBe(600);
    expect(attainment?.passes).toBe(true);
    // 미측정(준비도)은 값도 판정도 없다.
    const readiness = rows[2];
    expect(readiness?.value).toBeNull();
    expect(readiness?.passes).toBeNull();
    // 근거 충실도는 심판 문턱이 없다.
    expect(rows[3]?.threshold).toBeNull();
  });

  it('심판이 없으면 문턱을 만들지 않는다', () => {
    const rows = moeRows(moeSide(), null);
    expect(rows.every((row) => row.threshold === null && row.passes === null)).toBe(true);
    expect(missionSuccessLabel(moeSide(), null)).toContain('심판 없음');
  });

  it('임무 성공 표시는 판정이 없으면 보류라고 말한다', () => {
    expect(missionSuccessLabel(moeSide(), moeBlock().judge)).toContain('판정 보류');
    expect(
      missionSuccessLabel(moeSide({ readiness: 800, mission_success: true }), moeBlock().judge),
    ).toBe('임무 성공');
    expect(
      missionSuccessLabel(moeSide({ readiness: 800, mission_success: false }), moeBlock().judge),
    ).toBe('임무 미달');
  });

  it('시계열 폴리라인은 0..1000을 위가 1000으로 뒤집어 그린다', () => {
    const points = sparkPoints(moeBlock().series, 'BLUE', 'objective_attainment', 200, 40);
    expect(points).toHaveLength(2);
    expect(points[0]).toEqual({ x: 0, y: 20 });
    expect(points[1]?.x).toBe(200);
    expect(points[1]?.y).toBeCloseTo(40 - (700 / 1000) * 40);
    expect(polyline(points)).toBe('0.0,20.0 200.0,12.0');
  });

  it('표본이 없으면 빈 폴리라인이다', () => {
    expect(sparkPoints([], 'BLUE', 'readiness', 100, 30)).toEqual([]);
    const missing = sparkPoints(moeBlock().series, 'RED', 'objective_attainment', 100, 30);
    expect(missing).toHaveLength(2);
  });

  it('표기 헬퍼 — 미측정은 0이 아니라 —다', () => {
    expect(formatMilli(720)).toBe('72%');
    expect(formatMilli(null)).toBe('—');
    expect(formatMicroUsd(454)).toBe('0.45 mUSD');
    expect(formatMicroUsd(null)).toBe('—');
  });
});
