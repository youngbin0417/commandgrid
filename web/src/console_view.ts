/**
 * 오퍼레이터 콘솔 패널 ②~⑥ — DOM만 만진다 (설계 §4.8).
 *
 * 값은 전부 `console.ts`가 만든 모델에서 온다. 여기서는 배치·색·문구만 정한다. 패널은 1초에
 * 한 번(서버 상태 주기) 다시 그리지만, 내용 해시가 같으면 손대지 않는다 — 스크롤과 포커스가
 * 유지된다.
 */

import {
  approvalGroups,
  approvalSummary,
  coaPanel,
  decisionLines,
  formatCredit,
  formatMicroUsd,
  formatMilli,
  guidanceModel,
  missionSuccessLabel,
  moeRows,
  polyline,
  rejectReasonLabel,
  sparkPoints,
  triggerLabel,
} from './console';
import type { ApprovalBlock, CoaBlock, DecisionRowView, LockView, MoeBlock, Side, View } from './protocol';
import { escapeHtml } from './hud';

function el<T extends HTMLElement>(id: string): T | null {
  const found = document.getElementById(id);
  return found as T | null;
}

export interface ConsoleHandlers {
  onApprove: (side: Side, coaId: string) => void;
  onModify: (side: Side, coaId: string, indexes: number[]) => void;
  onReject: (side: Side, coaId: string) => void;
  /** 근거 참조 id를 눌렀다 — 지도에서 그 지물·추적을 강조한다. */
  onRefClick: (ref: string) => void;
  onReleaseLock: (unitId: string) => void;
}

export interface ConsoleRender {
  tick: number;
  side: Side;
  view: View;
  coa?: CoaBlock;
  approval?: ApprovalBlock;
  moe?: MoeBlock;
  decisions?: DecisionRowView[];
  creditFinalized?: boolean;
  locks: LockView[];
  legacy: boolean;
}

function tagRow(text: string, tone = ''): string {
  return `<span class="tag ${tone}">${escapeHtml(text)}</span>`;
}

function bar(width: number, tone: string): string {
  return `<span class="bar"><span style="width:${Math.max(0, Math.min(100, width))}%;background:${tone}"></span></span>`;
}

export class ConsoleView {
  private readonly coa = el('coa-body');
  private readonly approval = el('approval-body');
  private readonly approvalCount = el('approval-count');
  private readonly guidance = el('guidance-body');
  private readonly decisions = el('decisions');
  private readonly moe = el('moe-body');
  private handlers: ConsoleHandlers | null = null;
  private signatures = new Map<string, string>();

  constructor() {
    this.approval?.addEventListener('click', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const action = target.dataset.action;
      const coaId = target.dataset.coa;
      const side = target.dataset.side;
      if (action === undefined || coaId === undefined || side === undefined) {
        return;
      }
      if (action === 'approve') {
        this.handlers?.onApprove(side as Side, coaId);
      } else if (action === 'reject') {
        this.handlers?.onReject(side as Side, coaId);
      } else if (action === 'modify') {
        const indexes = (target.dataset.indexes ?? '')
          .split(',')
          .map((value) => Number(value))
          .filter((value) => Number.isInteger(value));
        this.handlers?.onModify(side as Side, coaId, indexes);
      }
    });
    this.coa?.addEventListener('click', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const ref = target.dataset.ref;
      if (ref !== undefined && ref !== '') {
        this.handlers?.onRefClick(ref);
      }
    });
    this.guidance?.addEventListener('click', (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const unitId = target.dataset.release;
      if (unitId !== undefined) {
        this.handlers?.onReleaseLock(unitId);
      }
    });
  }

  bind(handlers: ConsoleHandlers): void {
    this.handlers = handlers;
  }

  render(model: ConsoleRender): void {
    this.renderCoa(model);
    this.renderApproval(model);
    this.renderGuidance(model);
    this.renderDecisions(model);
    this.renderMoe(model);
  }

  private set(host: HTMLElement | null, key: string, html: string): void {
    if (host === null) {
      return;
    }
    if (this.signatures.get(key) === html) {
      return;
    }
    this.signatures.set(key, html);
    host.innerHTML = html;
  }

  // ---------- ② COA ----------

  private renderCoa(model: ConsoleRender): void {
    const sides: Side[] = model.view === 'fog' ? [model.side] : ['BLUE', 'RED'];
    const blocks = sides.map((side) => {
      const panel = coaPanel(model.coa?.sides[side], side);
      if (panel.empty !== null) {
        return `<div class="coa-empty muted small">${side} · ${escapeHtml(panel.empty)}</div>`;
      }
      const actions = panel.actions
        .slice(0, 12)
        .map(
          (action) =>
            `<div class="action-row">
               <span class="idx">${String(action.index + 1).padStart(2, '0')}</span>
               <span class="kind">${escapeHtml(action.label)}</span>
               <span class="mono">${escapeHtml(action.unitOrRole)}</span>
               <span class="mono muted">${action.target === null ? '—' : escapeHtml(action.target)}</span>
               ${action.ref === null ? '' : `<button class="ref-chip" data-ref="${escapeHtml(action.ref)}">${escapeHtml(action.ref)}</button>`}
             </div>`,
        )
        .join('');
      const rationale =
        panel.rationale.length === 0
          ? '<div class="muted small">근거 없음 — 근거 없는 판단으로 기록됨(I-14)</div>'
          : panel.rationale
              .map(
                (item) =>
                  `<div class="log-row"><button class="ref-chip" data-ref="${escapeHtml(item.ref)}">${escapeHtml(item.ref)}</button><span>${escapeHtml(item.claim)}</span></div>`,
              )
              .join('');
      const risk =
        panel.risk === null
          ? '<span class="muted small">리스크 미신고</span>'
          : `${tagRow(panel.risk.level, panel.risk.level === 'high' ? 'bad' : panel.risk.level === 'medium' ? 'warn' : 'good')}<span class="small">${escapeHtml(panel.risk.note)}</span>`;
      const expected =
        panel.expectedMoe.length === 0
          ? '<span class="muted small">기대 MOE 미신고</span>'
          : panel.expectedMoe
              .map((row) => `<span class="chip">${escapeHtml(row.key)} ${row.value}</span>`)
              .join(' ');
      const verdict =
        panel.verdict === null
          ? ''
          : `<div class="muted small">실행 ${panel.verdict.executed} · 보류 ${panel.verdict.held} · 폐기 ${panel.verdict.droppedActions} · 근거 충실도 ${formatMilli(panel.verdict.coverageMilli)}</div>`;
      return `
        <div class="coa-side">
          <div class="coa-head">
            <span class="chip ${side === 'BLUE' ? 'blue' : 'red'}">${side}</span>
            <span class="mono small">${escapeHtml(panel.coaId ?? '')}</span>
            <span class="muted small">tick ${panel.tick ?? 0} · ${escapeHtml(panel.seatId ?? '')}</span>
            ${panel.approvalRequired ? tagRow(`승인 필요: ${panel.approvalReasons.map(triggerLabel).join(', ')}`, 'warn') : ''}
            ${panel.confidence === null ? '' : `<span class="chip">신뢰 ${formatMilli(panel.confidence)}</span>`}
          </div>
          <div class="coa-intent small">${escapeHtml(panel.statement)}</div>
          <div class="muted small">우선순위 ${panel.priorities.length === 0 ? '—' : panel.priorities.map(escapeHtml).join(' · ')}</div>
          <div class="coa-actions">${actions}</div>
          <div class="coa-sub">근거</div>
          ${rationale}
          <div class="coa-sub">리스크</div>
          <div class="coa-risk">${risk}</div>
          <div class="coa-sub">기대 MOE</div>
          <div>${expected}</div>
          ${verdict}
        </div>`;
    });
    this.set(this.coa, 'coa', blocks.join(''));
  }

  // ---------- ③ 승인 큐 ----------

  private renderApproval(model: ConsoleRender): void {
    const groups = approvalGroups(model.approval, model.tick);
    const summary = approvalSummary(model.approval);
    if (this.approvalCount !== null) {
      this.approvalCount.textContent = groups.length === 0 ? '보류 없음' : `보류 ${groups.length}`;
    }
    if (model.approval?.read_only === true) {
      this.set(this.approval, 'approval', '<div class="muted small">리플레이 — 지나간 판은 승인할 수 없습니다.</div>');
      return;
    }
    if (model.approval === undefined) {
      this.set(
        this.approval,
        'approval',
        '<div class="muted small">승인 큐 블록이 없습니다(이 서버 버전은 콘솔 블록을 보내지 않습니다).</div>',
      );
      return;
    }
    if (model.approval.enabled === false) {
      this.set(
        this.approval,
        'approval',
        '<div class="muted small">승인 게이트가 꺼져 있습니다 — COA는 기록되지만 아무것도 붙잡지 않습니다. 새 매치에서 "오퍼레이터 승인(A-2)"을 켜세요.</div>',
      );
      return;
    }
    const cards = groups
      .map((group) => {
        const items = group.items
          .map(
            (item) =>
              `<div class="action-row"><span class="idx">${String(item.index + 1).padStart(2, '0')}</span><span class="kind">${escapeHtml(item.label)}</span><span class="mono">${escapeHtml(item.unitOrRole)}</span><span class="mono muted">${item.target === null ? '—' : escapeHtml(item.target)}</span></div>`,
          )
          .join('');
        const late = group.remaining <= 0;
        const indexes = group.items.map((item) => item.index).join(',');
        const buttons =
          model.legacy === true
            ? ''
            : `<div class="approval-actions">
                 <button class="btn good" data-action="approve" data-side="${group.side}" data-coa="${escapeHtml(group.coaId)}">승인</button>
                 <button class="btn" data-action="modify" data-side="${group.side}" data-coa="${escapeHtml(group.coaId)}" data-indexes="${indexes}">수정 승인</button>
                 <button class="btn danger" data-action="reject" data-side="${group.side}" data-coa="${escapeHtml(group.coaId)}">기각</button>
               </div>`;
        return `
          <div class="approval-card">
            <div class="approval-head">
              <span class="chip ${group.side === 'BLUE' ? 'blue' : 'red'}">${group.side}</span>
              <span class="mono small">${escapeHtml(group.coaId)}</span>
              <span class="tag ${late ? 'bad' : group.remaining <= 20 ? 'warn' : 'good'}">${late ? '만료' : `${group.remaining}틱 남음`}</span>
            </div>
            <div class="small">${group.triggers.map((trigger) => tagRow(triggerLabel(trigger), 'warn')).join(' ')}</div>
            ${items}
            ${buttons}
            <div class="muted small">보류 ${group.heldTick}틱 · 만료 ${group.expiresTick}틱</div>
          </div>`;
      })
      .join('');
    const counts =
      summary === null
        ? ''
        : `<div class="muted small">승인 ${summary.approved + summary.modified} · 기각 ${summary.rejected} · 만료 ${summary.expired} · p95 ${summary.latency_ticks_p95 ?? '—'}틱${
            Object.keys(summary.reject_reasons).length === 0
              ? ''
              : ` · 사유 ${Object.entries(summary.reject_reasons)
                  .map(([code, count]) => `${rejectReasonLabel(code)} ${count}`)
                  .join(', ')}`
          }</div>`;
    this.set(
      this.approval,
      'approval',
      `${cards || '<div class="muted small">보류 항 없음 — 고영향 작전이 없었습니다.</div>'}${counts}`,
    );
  }

  // ---------- ④ 지침·잠금 ----------

  private renderGuidance(model: ConsoleRender): void {
    const guidance = guidanceModel(model.approval);
    const locks =
      model.locks.length === 0
        ? '<div class="muted small">인간 잠금 없음 — AI가 전 부대를 지휘합니다.</div>'
        : model.locks
            .map(
              (lock) =>
                `<div class="log-row"><span class="chip ${lock.side === 'BLUE' ? 'blue' : 'red'}">${lock.side}</span><span class="mono small">${escapeHtml(lock.unit_id)}</span><span class="muted small">${Math.max(0, lock.until_tick - model.tick)}틱</span><button class="btn tiny" data-release="${escapeHtml(lock.unit_id)}">해제</button></div>`,
            )
            .join('');
    const html = `
      <div class="kv"><span>정책</span><span class="mono">${escapeHtml(guidance.policy)}</span></div>
      <div class="kv"><span>자동 처리</span><span class="mono">${escapeHtml(guidance.onTimeout)} · ${guidance.timeoutTicks}틱</span></div>
      <div class="kv"><span>승인 트리거</span><span>${guidance.triggers.map((trigger) => tagRow(triggerLabel(trigger), 'warn')).join(' ') || '<span class="muted small">없음</span>'}</span></div>
      <div class="kv"><span>ROE 제한 구역</span><span>${guidance.restrictedZones.map((zone) => `<span class="chip">${escapeHtml(zone)}</span>`).join(' ') || '<span class="muted small">없음</span>'}</span></div>
      <div class="kv"><span>예비대</span><span>${guidance.reserveUnits.map((unit) => `<span class="chip">${escapeHtml(unit)}</span>`).join(' ') || '<span class="muted small">없음</span>'}</span></div>
      <div class="coa-sub">유닛 잠금</div>
      ${locks}
      <div class="muted small">${escapeHtml(guidance.note)}</div>`;
    this.set(this.guidance, 'guidance', html);
  }

  // ---------- ⑤ 결정 감사 추적 ----------

  private renderDecisions(model: ConsoleRender): void {
    if (model.decisions === undefined) {
      return;
    }
    const lines = decisionLines(model.decisions);
    if (lines.length === 0) {
      this.set(this.decisions, 'decisions', '<div class="muted small">아직 결정이 없습니다.</div>');
      return;
    }
    const rows = lines
      .map(
        (line) =>
          `<div class="log-row">
             <span class="tick">${line.tick}</span>
             <span class="chip ${line.side === 'BLUE' ? 'blue' : 'red'}">${line.side}</span>
             <span class="kind ${line.outcome === 'OK' ? 'good' : 'warn'}">${escapeHtml(line.tier)}</span>
             <span class="small">${line.accepted}수락${line.held > 0 ? ` · 보류 ${line.held}` : ''}${line.dropped > 0 ? ` · 폐기 ${line.dropped}` : ''}</span>
             <span class="muted small mono">${escapeHtml(line.coaId || '—')}</span>
             <span class="muted small">${line.latencyMs}ms · 신용 ${formatCredit(line.credit)}</span>
           </div>`,
      )
      .join('');
    this.set(
      this.decisions,
      'decisions',
      `${rows}<div class="muted small">신용은 교전이 끝나면 확정됩니다${model.creditFinalized === true ? ' — 확정됨' : ''}.</div>`,
    );
  }

  // ---------- ⑥ 작전 효과 ----------

  private renderMoe(model: ConsoleRender): void {
    if (model.moe === undefined) {
      this.set(this.moe, 'moe', '<div class="muted small">작전 효과 블록이 없습니다.</div>');
      return;
    }
    const block = model.moe;
    const sides: Side[] = model.view === 'fog' ? [model.side] : ['BLUE', 'RED'];
    const cards = sides.map((side) => {
      const values = block.sides[side];
      const rows = moeRows(values, block.judge).map((row) => {
        const tone =
          row.value === null ? 'muted' : row.passes === null ? 'var(--air)' : row.passes ? 'var(--good)' : 'var(--warn)';
        const width = row.value === null ? 0 : row.value / 10;
        const title = row.threshold === null ? '' : ` title="성공 문턱 ${formatMilli(row.threshold)}"`;
        return `<div class="moe-row"${title}>
            <span class="label">${row.label}</span>
            ${bar(width, tone)}
            <span class="value mono">${formatMilli(row.value)}</span>
          </div>`;
      });
      const spark = polyline(sparkPoints(block.series, side, 'objective_attainment', 200, 36));
      const sparkImage =
        spark === ''
          ? '<div class="muted small">시계열 표본 없음</div>'
          : `<svg class="spark" viewBox="0 0 200 36" preserveAspectRatio="none" aria-label="목표 달성 시계열">
               <polyline points="${spark}" fill="none" stroke="${side === 'BLUE' ? '#4da3ff' : '#ff6b6b'}" stroke-width="1.5" />
             </svg>`;
      const cost =
        values === undefined
          ? '—'
          : `결정당 ${formatMicroUsd(values.cost_per_decision_usd_micro)} · 최근 ${values.cost_window_decisions}결정`;
      return `
        <div class="moe-side">
          <div class="moe-head">
            <span class="chip ${side === 'BLUE' ? 'blue' : 'red'}">${side}</span>
            <span class="small">${missionSuccessLabel(values, block.judge)}</span>
          </div>
          ${rows.join('')}
          ${sparkImage}
          <div class="muted small">${escapeHtml(cost)}</div>
          <div class="muted small">근거 ${values?.rationale_coverage_milli === null || values === undefined ? '—' : formatMilli(values.rationale_coverage_milli)} · 폐기 근거 ${values?.rationale_dropped ?? 0}</div>
        </div>`;
    });
    const judge =
      block.judge === null
        ? '<div class="muted small">심판(moe.toml) 없음 — 임무 성공을 판정하지 않습니다.</div>'
        : `<div class="muted small">심판 ${escapeHtml(block.judge.scenario_id)} · 문턱 달성 ${block.judge.success.objective_attainment_min} / 보존 ${block.judge.success.force_preservation_min} / 가동 ${block.judge.success.readiness_min}</div>`;
    this.set(this.moe, 'moe', `${cards.join('')}${judge}`);
  }
}
