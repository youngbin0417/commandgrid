/**
 * HUD — 틱·국면·MSR·통신·승인 배지·부대 상세·작전 일지·명령·타임라인. DOM만 만진다.
 *
 * 숫자는 전부 서버 페이로드에서 온다. 표기(한국어 이름, 색)만 여기서 정한다.
 * 점수판은 없다 — 콘솔은 점수가 아니라 COP·COA·MOE로 판단한다(설계 §4.8, SD-9).
 */

import type {
  CommsState,
  EventMessage,
  LockView,
  Phase,
  ReplayOrderRow,
  Side,
  SortieRole,
  SortieView,
  SupplyView,
  UnitKind,
  UnitView,
  View,
} from './protocol';
import type { ConnectionStatus } from './api';
import type { CommandMode } from './commands';
import type { OrderLogEntry } from './store';
import { formatSimTime, sectorLabel } from './geometry';

const KIND_LABEL: Record<UnitKind, string> = {
  INFANTRY: '보병',
  ARMOR: '기갑',
  ARTILLERY: '포병',
  RECON: '수색',
  SAM: '방공',
  ENGINEER: '공병',
  SUPPLY: '보급',
  EW: '전자전',
  MARINE: '해병',
};

const TASK_LABEL: Record<string, string> = {
  HOLD: '사수',
  MOVE: '이동',
  ATTACK: '공격',
  DEFEND: '방어',
  WITHDRAW: '철수',
  SUPPORT: '지원',
  RESUPPLY: '보급',
  RECON: '정찰',
  JAM: '재밍',
};

const COMMS_LABEL: Record<CommsState, string> = {
  LINKED: '정상',
  DEGRADED: '저하',
  SEVERED: '두절',
};

const PHASE_LABEL: Record<Phase, string> = {
  H_HOUR: 'H-HOUR',
  INLAND: 'INLAND',
  ENDED: '종료',
};

export const MODE_LABEL: Record<CommandMode, string> = {
  move: '이동',
  attack: '공격',
  defend: '방어',
  support_fire: '포격',
  resupply: '보급',
  jam: '재밍',
  recon: '정찰',
  withdraw: '철수',
  hold: '사수',
};

const COMMAND_MODES: CommandMode[] = [
  'move',
  'attack',
  'defend',
  'support_fire',
  'resupply',
  'jam',
  'recon',
  'withdraw',
  'hold',
];

export interface HeaderModel {
  mode: 'live' | 'replay';
  tick: number;
  phase: Phase;
  supply: SupplyView[];
  units: UnitView[];
  timeLimitTicks: number;
  view: View;
  side: Side;
}
function el<T extends HTMLElement>(id: string): T {
  const found = document.getElementById(id);
  if (found === null) {
    throw new Error(`missing element #${id}`);
  }
  return found as T;
}

export class Hud {
  private readonly modeBadge = el('mode-badge');
  private readonly tickValue = el('tick-value');
  private readonly timeValue = el('time-value');
  private readonly phaseBadge = el('phase-badge');
  private readonly approvalChip = el('approval-chip');
  private readonly msrBlue = el('msr-blue');
  private readonly msrRed = el('msr-red');
  private readonly commsChip = el('comms-chip');
  private readonly conn = el('conn');
  private readonly controls = el('controls');
  private readonly selection = el('selection');
  private readonly orderBar = el('order-bar');
  private readonly orderHint = el('order-hint');
  private readonly intent = el('intent');
  private readonly air = el('air');
  private readonly events = el('events');
  private readonly orderLog = el('order-log');
  private readonly decisions = el('decisions');
  private readonly cost = el('cost');
  private readonly noticeBox = el('notice');
  private readonly playToggle = el<HTMLButtonElement>('play-toggle');
  private readonly timeline = el<HTMLInputElement>('timeline');
  private readonly timelineLabel = el('timeline-label');
  private readonly speedGroup = el('speed-group');
  private readonly controlsHost = this.controls;

  private activeMode: CommandMode | null = null;
  private viewButton: HTMLButtonElement | null = null;
  private sideButton: HTMLButtonElement | null = null;
  private modeButtons = new Map<CommandMode, HTMLButtonElement>();
  private speedButtons = new Map<number, HTMLButtonElement>();
  private lastEventsKey = '';
  private lastLogKey = '';
  private noticeTimer: number | null = null;
  private seekBound = false;
  private mode: 'live' | 'replay' = 'live';

  constructor() {
    this.buildOrderBar();
  }

  setMode(mode: 'live' | 'replay'): void {
    this.mode = mode;
    this.modeBadge.textContent = mode === 'replay' ? 'REPLAY' : 'LIVE';
    this.modeBadge.className = `badge ${mode}`;
    this.orderHint.textContent =
      mode === 'replay'
        ? '리플레이에서는 명령을 보낼 수 없습니다.'
        : '명령을 고른 뒤 지도를 우클릭하면 전송합니다(레거시 직접 조종).';
  }

  /** 상단 승인 배지 — 보류 항과 게이트 상태만 말한다(점수는 표시하지 않는다). */
  setApproval(pending: number, enabled: boolean, readOnly: boolean): void {
    if (readOnly) {
      this.approvalChip.textContent = '승인 — (리플레이)';
      this.approvalChip.className = 'chip';
      return;
    }
    this.approvalChip.textContent = enabled ? `승인 보류 ${pending}` : '승인 꺼짐';
    this.approvalChip.className = `chip ${!enabled ? '' : pending > 0 ? 'severed' : 'open'}`;
  }

  setHeader(model: HeaderModel): void {
    this.tickValue.textContent = `tick ${model.tick}`;
    this.timeValue.textContent = `${formatSimTime(model.tick)} / ${formatSimTime(model.timeLimitTicks)}`;
    this.phaseBadge.textContent = PHASE_LABEL[model.phase];

    const blue = model.supply.find((route) => route.side === 'BLUE');
    const red = model.supply.find((route) => route.side === 'RED');
    this.msrBlue.textContent = msrLabel('BLUE', blue);
    this.msrRed.textContent = msrLabel('RED', red);
    this.msrBlue.className = `chip ${statusClass(blue?.status)}`;
    this.msrRed.className = `chip ${statusClass(red?.status)}`;

    const counts = { LINKED: 0, DEGRADED: 0, SEVERED: 0 };
    for (const unit of model.units) {
      if (unit.side === model.side && unit.strength > 0) {
        counts[unit.comms] += 1;
      }
    }
    this.commsChip.textContent = `통신 정상 ${counts.LINKED} · 저하 ${counts.DEGRADED} · 두절 ${counts.SEVERED}`;
    this.commsChip.className = `chip ${counts.SEVERED > 0 ? 'severed' : counts.DEGRADED > 0 ? 'degraded' : 'open'}`;
  }

  setConnection(status: ConnectionStatus): void {
    this.conn.textContent =
      status === 'open' ? '연결됨' : status === 'connecting' ? '연결 중…' : '연결 끊김';
    this.conn.className = `conn ${status}`;
  }

  /** 상단 매치 컨트롤. 라이브에서만 버튼이 붙는다. */
  buildLiveControls(handlers: {
    onStart: () => void;
    onPause: () => void;
    onStop: () => void;
    onNewMatch: () => void;
  }): void {
    this.controlsHost.replaceChildren();
    const newButton = this.button('새 매치', handlers.onNewMatch);
    const start = this.button('시작', handlers.onStart);
    const pause = this.button('일시정지', handlers.onPause);
    const stop = this.button('종료', handlers.onStop, 'danger');
    this.controlsHost.append(newButton, start, pause, stop);
    this.buildSpeedButtons((speed) => {
      this.onSpeed?.(speed);
    });
  }

  buildReplayControls(handlers: {
    onPlayToggle: () => void;
    onViewToggle: () => void;
    onSideToggle: () => void;
  }): void {
    this.controlsHost.replaceChildren();
    this.viewButton = this.button('시점: 전체', handlers.onViewToggle);
    this.sideButton = this.button('진영: BLUE', handlers.onSideToggle);
    this.controlsHost.append(this.viewButton, this.sideButton);
    this.playToggle.onclick = handlers.onPlayToggle;
    this.buildSpeedButtons((speed) => this.onSpeed?.(speed));
  }

  setReplayView(view: View, side: Side): void {
    if (this.viewButton !== null) {
      this.viewButton.textContent = `시점: ${view === 'fog' ? '아군' : '전체'}`;
    }
    if (this.sideButton !== null) {
      this.sideButton.textContent = `진영: ${side}`;
      this.sideButton.disabled = view !== 'fog';
    }
  }

  onSpeed: ((speed: number) => void) | null = null;
  onCommandMode: ((mode: CommandMode | null) => void) | null = null;
  onSortie: ((role: SortieRole) => void) | null = null;

  setSpeed(speed: number): void {
    for (const [value, button] of this.speedButtons) {
      button.classList.toggle('active', value === speed);
    }
  }

  setPlaying(playing: boolean): void {
    this.playToggle.textContent = playing ? '❚❚' : '▶';
  }

  setTimeline(value: number, max: number): void {
    this.timeline.max = String(Math.max(0, max));
    this.timeline.value = String(Math.min(value, Math.max(0, max)));
    this.timelineLabel.textContent = `${value} / ${max} · ${formatSimTime(value)}`;
  }

  onSeek: ((tick: number) => void) | null = null;

  enableSeek(enabled: boolean): void {
    this.timeline.disabled = !enabled;
    if (!this.seekBound) {
      this.seekBound = true;
      this.timeline.addEventListener('input', () => {
        this.onSeek?.(Number(this.timeline.value));
      });
    }
  }

  setSelection(unit: UnitView | null, lock: LockView | null, tick: number): void {
    if (unit === null) {
      this.selection.innerHTML = '<span class="muted">부대를 클릭하세요</span>';
      return;
    }
    const rows: [string, number][] = [
      ['편성', unit.strength],
      ['사기', unit.morale],
      ['탄약', unit.ammo],
      ['연료', unit.fuel],
      ['억제', 1000 - unit.suppression],
    ];
    const bars = rows
      .map(([label, value]) => {
        const width = Math.round((Math.max(0, Math.min(1000, value)) / 1000) * 100);
        const color =
          label === '억제'
            ? 'var(--warn)'
            : value >= 600
              ? 'var(--good)'
              : value >= 300
                ? 'var(--warn)'
                : 'var(--bad)';
        return `<div class="stat"><span>${label}</span><span class="bar"><span style="width:${width}%;background:${color}"></span></span><span class="value">${Math.round(value / 10)}%</span></div>`;
      })
      .join('');
    const lockTag =
      lock === null
        ? ''
        : `<span class="tag good">인간 잠금 ${Math.max(0, lock.until_tick - tick)}틱</span>`;
    const commsTag = `<span class="tag ${unit.comms === 'SEVERED' ? 'bad' : unit.comms === 'DEGRADED' ? 'warn' : 'good'}">통신 ${COMMS_LABEL[unit.comms]}</span>`;
    const deadTag = unit.strength <= 0 ? '<span class="tag bad">전투 불능</span>' : '';
    this.selection.innerHTML = `
      <div class="unit-head">
        <span class="unit-name">${escapeHtml(unit.name || unit.unit_id)}</span>
        <span class="unit-id">${unit.unit_id}</span>
      </div>
      <div class="tag-row">
        <span class="tag">${KIND_LABEL[unit.kind]}</span>
        <span class="tag">${TASK_LABEL[unit.task] ?? unit.task}</span>
        <span class="tag">${unit.formation_id}</span>
        <span class="tag">위치 ${sectorLabel(unit.sector)}</span>
        ${commsTag}${lockTag}${deadTag}
      </div>
      ${bars}
    `;
  }

  setActiveMode(mode: CommandMode | null): void {
    this.activeMode = mode;
    for (const [value, button] of this.modeButtons) {
      button.classList.toggle('active', value === mode);
    }
    if (mode !== null) {
      this.orderHint.textContent = `${MODE_LABEL[mode]}: 지도를 우클릭해 대상을 지정하세요.`;
    }
  }

  getCommandMode(): CommandMode | null {
    return this.activeMode;
  }

  setIntent(text: string | null): void {
    this.intent.textContent = text === null || text.length === 0 ? '—' : text;
  }

  setAir(sorties: SortieView[], side: Side): void {
    const mine = sorties.filter((sortie) => sortie.side === side);
    const rows = mine
      .map(
        (sortie) =>
          `<div class="log-row"><span class="tick">${sortie.role}</span><span class="kind">${sortie.state}</span><span>${sectorLabel(sortie.sector)} · 연료 ${Math.round(sortie.fuel / 10)}%</span></div>`,
      )
      .join('');
    const buttons = (['ISR', 'AEW', 'CAP', 'CAS'] as SortieRole[])
      .map(
        (role) =>
          `<button class="btn" data-sortie="${role}" title="${role} 소티">${role}</button>`,
      )
      .join('');
    this.air.innerHTML = `${rows || '<div class="muted">체공 중인 소티 없음</div>'}<div class="order-bar" style="margin-top:6px">${buttons}</div>`;
    for (const button of this.air.querySelectorAll<HTMLButtonElement>('[data-sortie]')) {
      button.onclick = () => {
        const role = button.dataset.sortie;
        if (role === 'ISR' || role === 'AEW' || role === 'CAP' || role === 'CAS') {
          this.onSortie?.(role);
        }
      };
    }
  }

  setEvents(events: EventMessage[], tick: number): void {
    const recent = events.filter((event) => event.tick >= tick - 300).slice(0, 40);
    const key = `${recent.length}:${recent[0]?.event_id ?? ''}:${recent.at(-1)?.event_id ?? ''}`;
    if (key === this.lastEventsKey) {
      return;
    }
    this.lastEventsKey = key;
    if (recent.length === 0) {
      this.events.innerHTML = '<div class="muted">최근 30초 이벤트 없음</div>';
      return;
    }
    this.events.innerHTML = recent
      .map(
        (event) =>
          `<div class="log-row"><span class="tick">${formatSimTime(event.tick)}</span><span class="kind ${eventClass(event.kind)}">${event.kind}</span><span>${escapeHtml(event.summary)}</span></div>`,
      )
      .join('');
  }

  setOrderLog(entries: OrderLogEntry[]): void {
    const key = entries.map((entry) => `${entry.at}:${entry.status}`).join('|');
    if (key === this.lastLogKey) {
      return;
    }
    this.lastLogKey = key;
    if (entries.length === 0) {
      this.orderLog.innerHTML =
        '<div class="muted">인간 명령 없음 — 부대를 클릭하고 명령을 고른 뒤 우클릭하세요</div>';
      return;
    }
    this.orderLog.innerHTML = entries
      .map(
        (entry) =>
          `<div class="log-row"><span class="tick">${entry.tick}</span><span class="kind ${entry.status === 'ACCEPT' ? 'good' : 'bad'}">${entry.status}</span><span>${MODE_LABEL[entry.kind as CommandMode] ?? entry.kind} ${escapeHtml(entry.detail)}${entry.reason ? ` · ${entry.reason}` : ''}</span></div>`,
      )
      .join('');
  }

  setDecisions(rows: ReplayOrderRow[]): void {
    if (rows.length === 0) {
      this.decisions.innerHTML = '<div class="muted">이 구간에 기록된 명령이 없습니다</div>';
      return;
    }
    this.decisions.innerHTML = rows
      .slice()
      .reverse()
      .map((row) => {
        const order = row.order;
        const target = order.unit_id ?? order.battery_id ?? order.role ?? '';
        return `<div class="log-row"><span class="tick">${row.tick}</span><span class="kind ${row.status === 'ACCEPT' ? 'good' : 'bad'}">${order.kind}</span><span>${escapeHtml(target)} ${escapeHtml(row.status)}${row.reason && row.reason !== 'OK' ? ` · ${row.reason}` : ''}${order.rationale ? ` — ${escapeHtml(order.rationale)}` : ''}</span></div>`;
      })
      .join('');
  }

  setCost(metrics: Record<string, unknown>): void {
    const orders = metrics['orders'] as
      | { accepted?: number; rejected?: number; by_reason?: Record<string, number> }
      | undefined;
    const human = metrics['human'] as { orders?: number; overrides?: number } | undefined;
    const budget = metrics['budget'] as
      | { side: string; calls: number; tokens_in: number; tokens_out: number; cost_usd: number }[]
      | undefined;
    const validity = metrics['order_validity'];
    const lines: string[] = [];
    if (validity !== undefined) {
      lines.push(`<div>order_validity <span class="mono">${String(validity)}</span></div>`);
    }
    if (orders !== undefined) {
      lines.push(
        `<div>명령 수락 <span class="mono">${orders.accepted ?? 0}</span> · 거부 <span class="mono">${orders.rejected ?? 0}</span></div>`,
      );
    }
    if (human !== undefined) {
      lines.push(
        `<div>인간 명령 <span class="mono">${human.orders ?? 0}</span> · 개입 <span class="mono">${human.overrides ?? 0}</span></div>`,
      );
    }
    for (const usage of budget ?? []) {
      lines.push(
        `<div>${usage.side} 호출 <span class="mono">${usage.calls}</span> · 토큰 <span class="mono">${usage.tokens_in}/${usage.tokens_out}</span> · ${usage.cost_usd.toFixed(4)} USD</div>`,
      );
    }
    this.cost.innerHTML = lines.join('') || '<div class="muted">기록된 지표 없음</div>';
  }

  showNotice(text: string, kind: 'info' | 'ok' | 'error' = 'info'): void {
    this.noticeBox.textContent = text;
    this.noticeBox.className = `notice ${kind === 'info' ? '' : kind}`;
    this.noticeBox.hidden = false;
    if (this.noticeTimer !== null) {
      window.clearTimeout(this.noticeTimer);
    }
    this.noticeTimer = window.setTimeout(() => {
      this.noticeBox.hidden = true;
    }, kind === 'error' ? 6000 : 3500);
  }

  private buildOrderBar(): void {
    this.orderBar.replaceChildren();
    for (const mode of COMMAND_MODES) {
      const button = this.button(MODE_LABEL[mode], () => {
        const next = this.activeMode === mode ? null : mode;
        this.setActiveMode(next);
        this.onCommandMode?.(next);
      });
      this.modeButtons.set(mode, button);
      this.orderBar.append(button);
    }
    const lock = this.button('잠금 해제', () => this.onRelease?.());
    lock.title = 'Esc — AI에게 돌려준다';
    this.orderBar.append(lock);
  }

  onRelease: (() => void) | null = null;

  private buildSpeedButtons(handler: (speed: number) => void): void {
    this.speedGroup.replaceChildren();
    this.speedButtons.clear();
    for (const speed of [0.5, 1, 2, 4, 8]) {
      const button = this.button(`${speed}x`, () => handler(speed));
      this.speedButtons.set(speed, button);
      this.speedGroup.append(button);
    }
  }

  private button(label: string, handler: () => void, extra = ''): HTMLButtonElement {
    const button = document.createElement('button');
    button.className = `btn ${extra}`.trim();
    button.textContent = label;
    button.onclick = handler;
    return button;
  }

  get isReplay(): boolean {
    return this.mode === 'replay';
  }
}

function msrLabel(side: Side, route: SupplyView | undefined): string {
  if (route === undefined) {
    return `MSR ${side} —`;
  }
  return `MSR ${side} ${route.status} ${Math.round(route.throughput / 10)}%`;
}

function statusClass(status: string | undefined): string {
  if (status === 'OPEN') {
    return 'open';
  }
  if (status === 'DEGRADED') {
    return 'degraded';
  }
  if (status === 'SEVERED') {
    return 'severed';
  }
  return '';
}

function eventClass(kind: string): string {
  if (kind === 'LOSS' || kind === 'COMMS_SEVERED' || kind === 'MSR_INTERDICTED' || kind === 'SORTIE_LOST') {
    return 'bad';
  }
  if (kind === 'COMMS_RESTORED' || kind === 'MSR_RESTORED' || kind === 'OBJECTIVE_CHANGED') {
    return 'good';
  }
  if (kind === 'ENGAGEMENT' || kind === 'CONTACT') {
    return 'warn';
  }
  return '';
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}
