/**
 * CommandGrid 웹 — 진입점.
 *
 * 두 모드가 같은 번들을 쓴다.
 * - **live**: `cg match serve`. 매치를 골라 관전하고, 부대를 클릭해 인간 지휘관으로 개입한다.
 * - **replay**: `cg replay serve runs/{id}`. 저장된 매치를 스크러빙하며 AI 의사결정·이벤트·비용을 본다.
 *
 * 모드는 `GET /replay`가 있는지로 판별한다. 화면은 서버 상태를 그리기만 한다(N-18).
 */

import './style.css';

import { LiveApi, ReplayApi, StreamConnection, liveStreamPath, replayStreamPath } from './api';
import type { ConnectionStatus } from './api';
import { buildCommand, buildSortie } from './commands';
import type { CommandMode } from './commands';
import { isolateBlocks, pendingBySide, REJECT_REASONS } from './console';
import { ConsoleView } from './console_view';
import { pointToSector, sectorLabel } from './geometry';
import type { GridLayout } from './geometry';
import { Hud } from './hud';
import type {
  ApprovalBlock,
  CoaBlock,
  ConfigResponse,
  DecisionRowView,
  MapPayload,
  MatchSummary,
  MoeBlock,
  ReplayMeta,
  ReplayOrderRow,
  SectorTuple,
  Side,
  SortieRole,
  StreamMessage,
  View,
} from './protocol';
import { Renderer } from './render';
import type { HighlightTarget } from './render';
import { MatchStore } from './store';
import type { OrderLogEntry } from './store';

type Mode = 'live' | 'replay';

const store = new MatchStore();
const hud = new Hud();
const consoleView = new ConsoleView();

const canvasElement = document.getElementById('map');
const stageElement = document.getElementById('stage');
if (!(canvasElement instanceof HTMLCanvasElement) || stageElement === null) {
  throw new Error('지도 캔버스를 찾을 수 없습니다');
}
const canvas: HTMLCanvasElement = canvasElement;
const stage: HTMLElement = stageElement;
const context = canvas.getContext('2d');
if (context === null) {
  throw new Error('2d context unavailable');
}
const renderer = new Renderer(context);

let map: MapPayload | null = null;
let layout: GridLayout | null = null;
let mode: Mode = 'live';
let live: LiveApi | null = null;
let replay: ReplayApi | null = null;
let stream: StreamConnection | null = null;
let playing = false;
let speed = 1;
let view: View = 'spectator';
let side: Side = 'BLUE';
let matchId: string | null = null;
let replayMeta: ReplayMeta | null = null;
let pendingSortie: SortieRole | null = null;
let config: ConfigResponse | null = null;
let lastHudAt = 0;
let lastPanelAt = 0;
let rafId: number | null = null;
// 콘솔 블록 — 서버 `state`에서 온 것을 격리해 보관한다(설계 §4.8, P4-9).
let coaBlock: CoaBlock | undefined;
let approvalBlock: ApprovalBlock | undefined;
let moeBlock: MoeBlock | undefined;
let decisionRows: DecisionRowView[] = [];
let creditFinalized = false;
let highlight: HighlightTarget | null = null;
//: 레거시 직접 조종(부대 잠금·명령)은 기본 꺼짐 — C2 콘솔은 승인·지침으로 개입한다.
let legacyMode = false;
const HIGHLIGHT_MS = 9000;

// ---------- 그리기 ----------

function stageSize(): { width: number; height: number } {
  const rect = stage.getBoundingClientRect();
  return { width: Math.max(1, rect.width), height: Math.max(1, rect.height) };
}

function schedule(): void {
  if (rafId === null) {
    rafId = window.requestAnimationFrame(loop);
  }
}

function loop(): void {
  rafId = null;
  const now = performance.now();
  const { width, height } = stageSize();
  const model = store.renderModel(now);
  if (map !== null) {
    layout = renderer.draw(
      map,
      model ?? emptyModel(width, height),
      now,
      {
        width,
        height,
        grid: map.grid,
        commandMode: hud.getCommandMode(),
        previewTarget: store.hovered,
        restrictedZones: approvalBlock?.restricted_zones ?? [],
        highlight: highlight !== null && now - highlight.at < HIGHLIGHT_MS ? highlight : null,
      },
    );
  }
  if (model !== null) {
    updateHud(model, now);
  }
}

function emptyModel(width: number, height: number) {
  void width;
  void height;
  return {
    matchId: '',
    tick: 0,
    phase: 'H_HOUR' as const,
    winner: null,
    score: { BLUE: 0, RED: 0 },
    timeLimitTicks: 0,
    beachheadTicks: 0,
    view,
    side,
    units: [],
    contacts: [],
    objectives: [],
    supply: [],
    sorties: [],
    jammers: [],
    threatRings: [],
    locks: [],
    effects: [],
    selectedUnitId: null,
    hovered: null,
  };
}

function resize(): void {
  const { width, height } = stageSize();
  renderer.resize(width, height, window.devicePixelRatio || 1);
  schedule();
}

function updateHud(model: NonNullable<ReturnType<MatchStore['renderModel']>>, now: number): void {
  if (now - lastHudAt >= 180) {
    lastHudAt = now;
    hud.setHeader({
      mode,
      tick: model.tick,
      phase: model.phase,
      supply: model.supply,
      units: model.units,
      timeLimitTicks: model.timeLimitTicks,
      view: model.view,
      side: model.side,
    });
    const selected = model.units.find((unit) => unit.unit_id === model.selectedUnitId) ?? null;
    const lock = model.locks.find((row) => row.unit_id === model.selectedUnitId) ?? null;
    hud.setSelection(selected, lock, model.tick);
    hud.setEvents(store.events, model.tick);
    hud.setOrderLog(store.orderLog);
    hud.setAir(model.sorties, model.side);
    hud.setTimeline(
      model.tick,
      mode === 'replay' ? (replayMeta?.ticks ?? 0) : model.timeLimitTicks,
    );
    const pending = pendingBySide(approvalBlock);
    hud.setApproval(
      pending[model.side],
      approvalBlock?.enabled ?? false,
      mode === 'replay' || approvalBlock?.read_only === true,
    );
    consoleView.render({
      tick: model.tick,
      side: model.side,
      view: model.view,
      coa: coaBlock,
      approval: approvalBlock,
      moe: moeBlock,
      decisions: mode === 'live' ? decisionRows : undefined,
      creditFinalized,
      locks: model.locks,
      legacy: legacyMode,
    });
  }
  if (mode === 'replay' && now - lastPanelAt >= 900) {
    lastPanelAt = now;
    void refreshReplayPanels(model.tick);
  }
}

// ---------- 스트림 ----------

function apply(message: StreamMessage): void {
  const now = performance.now();
  if (message.type === 'state') {
    store.applyState(message, now);
    const isolated = isolateBlocks(message, view, side);
    coaBlock = isolated.coa;
    approvalBlock = isolated.approval;
    moeBlock = isolated.moe;
    if (mode === 'replay' && replayMeta !== null) {
      hud.setTimeline(message.tick, replayMeta.ticks);
    }
  } else if (message.type === 'delta') {
    store.applyDelta(message, now);
  } else if (message.type === 'event') {
    store.applyEvent(message, now);
  } else if (message.type === 'replay_end') {
    playing = false;
    hud.setPlaying(false);
    store.setNotice(`리플레이 끝 (${message.tick}틱)`);
  }
  schedule();
}

function onStatus(status: ConnectionStatus): void {
  hud.setConnection(status);
}

function closeStream(): void {
  stream?.close();
  stream = null;
}

function connectLive(): void {
  if (matchId === null) {
    return;
  }
  closeStream();
  stream = new StreamConnection(liveStreamPath(matchId, side, view), apply, onStatus);
  stream.open();
}

function connectReplay(fromTick: number): void {
  closeStream();
  stream = new StreamConnection(replayStreamPath(fromTick, speed, side, view), apply, onStatus);
  stream.open();
}

// ---------- 라이브 ----------

async function bootLive(): Promise<void> {
  hud.setMode('live');
  hud.enableSeek(false);
  hud.setPlaying(false);
  live = new LiveApi();
  hud.buildLiveControls({
    onStart: () => void withMatch(async (id) => live?.start(id)),
    onPause: () => void withMatch(async (id) => live?.pause(id)),
    onStop: () => void withMatch(async (id) => live?.stop(id)),
    onNewMatch: () => openNewMatch(),
  });
  hud.onSpeed = (value) => {
    speed = value;
    hud.setSpeed(value);
    void withMatch(async (id) => live?.speed(id, value));
  };
  hud.onRelease = () => void releaseLock();
  hud.setSpeed(1);
  config = await live.config().catch(() => null);
  const matches = await live.matches().catch(() => [] as MatchSummary[]);
  const latest = matches[matches.length - 1];
  if (latest !== undefined) {
    await attachMatch(latest.match_id);
  } else {
    openNewMatch();
  }
  window.setInterval(() => void pollSummary(), 1000);
  window.setInterval(() => void refreshLivePanels(), 2000);
  window.setInterval(() => void refreshDecisions(), 2000);
}

async function attachMatch(id: string): Promise<void> {
  if (live === null) {
    return;
  }
  matchId = id;
  const summary = await live.summary(id);
  speed = summary.speed;
  hud.setSpeed(speed);
  map = await live.map(id);
  store.setMap(map);
  connectLive();
  void refreshDecisions();
  schedule();
}

async function pollSummary(): Promise<void> {
  if (live === null || matchId === null) {
    return;
  }
  try {
    const summary = await live.summary(matchId);
    hud.setSpeed(summary.speed);
    if (summary.status === 'finished' || summary.status === 'stopped') {
      store.setNotice(
        `매치 종료 — ${summary.winner ?? '무승부'} · ${summary.score.BLUE} : ${summary.score.RED}`,
      );
    }
  } catch {
    hud.setConnection('closed');
  }
}

async function refreshLivePanels(): Promise<void> {
  if (live === null || matchId === null) {
    return;
  }
  try {
    const snapshot = await live.snapshot(matchId, side, 'COMMANDER');
    hud.setIntent(intentText(snapshot.intent));
  } catch {
    hud.setIntent(null);
  }
}

// ---------- 콘솔 (P4-9) ----------

async function refreshDecisions(): Promise<void> {
  if (live === null || matchId === null) {
    return;
  }
  try {
    const body = await live.decisions(matchId, side, 40);
    decisionRows = body.rows;
    creditFinalized = body.credit_finalized;
    schedule();
  } catch {
    decisionRows = [];
  }
}

async function resolveApproval(
  targetSide: Side,
  coaId: string,
  action: 'approve' | 'reject' | 'modify',
  indexes?: number[],
  rejectReason?: string,
): Promise<void> {
  if (live === null || matchId === null) {
    return;
  }
  try {
    const ack = await live.approval(matchId, {
      side: targetSide,
      coa_id: coaId,
      action,
      ...(indexes === undefined || indexes.length === 0 ? {} : { indexes }),
      ...(rejectReason === undefined ? {} : { reject_reason: rejectReason }),
    });
    const label = action === 'approve' ? '승인' : action === 'modify' ? '수정 승인' : '기각';
    hud.showNotice(`${label} — ${coaId} ${ack.resolved}항`, action === 'reject' ? 'error' : 'ok');
    void refreshDecisions();
  } catch (error) {
    hud.showNotice(describeError(error), 'error');
  }
}

function openRejectDialog(targetSide: Side, coaId: string): void {
  const dialog = document.getElementById('reject-dialog');
  const form = document.getElementById('reject-form');
  const reason = document.getElementById('reject-reason');
  const label = document.getElementById('reject-target');
  if (
    !(dialog instanceof HTMLDialogElement) ||
    !(form instanceof HTMLFormElement) ||
    !(reason instanceof HTMLSelectElement)
  ) {
    return;
  }
  reason.replaceChildren();
  for (const item of REJECT_REASONS) {
    const option = document.createElement('option');
    option.value = item.code;
    option.textContent = `${item.label} (${item.code})`;
    reason.append(option);
  }
  if (label !== null) {
    label.textContent = `${targetSide} · ${coaId} — 사유 코드가 operator.jsonl에 남습니다.`;
  }
  dialog.returnValue = '';
  dialog.onclose = () => {
    if (dialog.returnValue !== 'ok') {
      return;
    }
    void resolveApproval(targetSide, coaId, 'reject', undefined, reason.value);
  };
  dialog.showModal();
}

async function withMatch(action: (id: string) => Promise<unknown>): Promise<void> {
  if (matchId === null) {
    return;
  }
  try {
    await action(matchId);
  } catch (error) {
    hud.showNotice(describeError(error), 'error');
  }
}

async function releaseLock(): Promise<void> {
  if (mode !== 'live' || matchId === null || live === null || store.selectedUnitId === null) {
    store.select(null);
    hud.setActiveMode(null);
    return;
  }
  const unitId = store.selectedUnitId;
  store.select(null);
  hud.setActiveMode(null);
  await releaseLockById(unitId);
}

async function releaseLockById(unitId: string): Promise<void> {
  if (mode !== 'live' || matchId === null || live === null) {
    return;
  }
  try {
    await live.override(matchId, unitId, 'RELEASE', side);
    hud.showNotice(`${unitId} 잠금 해제 — AI 복귀`, 'ok');
  } catch (error) {
    hud.showNotice(describeError(error), 'error');
  }
}

function openNewMatch(): void {
  const dialog = document.getElementById('new-match');
  const form = document.getElementById('new-match-form');
  const scenario = document.getElementById('new-scenario');
  const seed = document.getElementById('new-seed');
  const ticks = document.getElementById('new-ticks');
  const beachhead = document.getElementById('new-beachhead');
  const record = document.getElementById('new-record');
  const blueAgent = document.getElementById('new-blue-agent');
  const redAgent = document.getElementById('new-red-agent');
  const approvalEnabled = document.getElementById('new-approval');
  const agentHints = document.getElementById('agent-selectors');
  if (
    !(dialog instanceof HTMLDialogElement) ||
    !(form instanceof HTMLFormElement) ||
    !(scenario instanceof HTMLSelectElement) ||
    !(seed instanceof HTMLInputElement) ||
    !(ticks instanceof HTMLInputElement) ||
    !(beachhead instanceof HTMLInputElement) ||
    !(record instanceof HTMLInputElement) ||
    !(blueAgent instanceof HTMLInputElement) ||
    !(redAgent instanceof HTMLInputElement)
  ) {
    return;
  }
  if (agentHints !== null) {
    agentHints.replaceChildren();
    for (const selector of config?.agents.selectors ?? ['rulebot']) {
      const option = document.createElement('option');
      option.value = selector;
      agentHints.append(option);
    }
  }
  blueAgent.value = 'rulebot';
  redAgent.value = 'rulebot';
  scenario.replaceChildren();
  for (const id of config?.scenarios ?? ['sc-east-coast-01']) {
    const option = document.createElement('option');
    option.value = id;
    option.textContent = id;
    scenario.append(option);
  }
  if (config !== null) {
    seed.value = String(config.defaults.seed);
    ticks.value = String(config.defaults.time_limit_ticks);
    beachhead.value = String(config.defaults.beachhead_ticks);
  }
  if (approvalEnabled instanceof HTMLInputElement) {
    approvalEnabled.checked = true;
  }
  form.onsubmit = () => undefined;
  dialog.returnValue = '';
  dialog.showModal();
  dialog.onclose = () => {
    if (dialog.returnValue !== 'ok' || live === null) {
      return;
    }
    void (async () => {
      try {
        const created = await live.create({
          scenario: scenario.value,
          seed: Number(seed.value) || 0,
          time_limit_ticks: Number(ticks.value) || 27_000,
          beachhead_ticks: Number(beachhead.value) || 0,
          speed,
          record: record.checked,
          auto_start: true,
          blue_agent: blueAgent.value.trim() || 'rulebot',
          red_agent: redAgent.value.trim() || 'rulebot',
          // 콘솔은 A-2를 **매치별로** 켜고, `[approval] enabled`의 기본값(꺼짐)은 건드리지 않는다.
          approval: {
            enabled: approvalEnabled instanceof HTMLInputElement && approvalEnabled.checked,
            policy: 'A-2',
          },
        });
        await attachMatch(created.match_id);
        hud.showNotice(`매치 시작: ${created.match_id}`, 'ok');
      } catch (error) {
        hud.showNotice(describeError(error), 'error');
      }
    })();
  };
}

// ---------- 리플레이 ----------

async function bootReplay(): Promise<void> {
  hud.setMode('replay');
  replay = new ReplayApi();
  hud.buildReplayControls({
    onPlayToggle: () => togglePlay(),
    onViewToggle: () => void switchView(),
    onSideToggle: () => void switchSide(),
  });
  hud.enableSeek(true);
  hud.onSeek = (tick) => void seek(tick);
  hud.onSpeed = (value) => {
    speed = value;
    hud.setSpeed(value);
    if (playing) {
      connectReplay(store.tick);
    }
  };
  hud.onRelease = () => {
    store.select(null);
  };
  hud.setSpeed(1);
  hud.setReplayView(view, side);
  replayMeta = await replay.meta();
  map = await replay.map();
  store.setMap(map);
  const first = await replay.state(0, side, view);
  store.applyState(first, performance.now());
  hud.setCost(replayMeta.metrics);
  hud.setPlaying(false);
  hud.setTimeline(0, replayMeta.ticks);
  hud.showNotice(
    `리플레이 ${replayMeta.match_id} · ${replayMeta.ticks}틱 · 해시 ${replayMeta.final_hash?.slice(0, 8) ?? '—'}`,
    'ok',
  );
  schedule();
  void refreshReplayPanels(0);
}

function togglePlay(): void {
  if (mode !== 'replay') {
    return;
  }
  playing = !playing;
  hud.setPlaying(playing);
  if (playing) {
    connectReplay(store.tick);
  } else {
    closeStream();
  }
}

async function switchView(): Promise<void> {
  if (mode !== 'replay' || replay === null) {
    return;
  }
  view = view === 'spectator' ? 'fog' : 'spectator';
  hud.setReplayView(view, side);
  await reloadReplayState();
}

async function switchSide(): Promise<void> {
  if (mode !== 'replay' || replay === null) {
    return;
  }
  side = side === 'BLUE' ? 'RED' : 'BLUE';
  hud.setReplayView(view, side);
  if (view === 'fog') {
    await reloadReplayState();
  }
}

async function reloadReplayState(): Promise<void> {
  if (replay === null) {
    return;
  }
  const tick = store.tick;
  closeStream();
  const state = await replay.state(tick, side, view);
  store.applyState(state, performance.now());
  if (playing) {
    connectReplay(tick);
  }
  schedule();
}

async function seek(tick: number): Promise<void> {
  if (replay === null) {
    return;
  }
  if (playing) {
    closeStream();
  }
  const state = await replay.state(tick, side, view);
  store.applyState(state, performance.now());
  hud.setTimeline(state.tick, replayMeta?.ticks ?? 0);
  void refreshReplayPanels(state.tick);
  if (playing) {
    connectReplay(state.tick);
  }
  schedule();
}

async function refreshReplayPanels(tick: number): Promise<void> {
  if (replay === null) {
    return;
  }
  try {
    const window = await replay.orders(Math.max(0, tick - 400), tick + 200);
    const rows: ReplayOrderRow[] = window.orders;
    hud.setDecisions(rows.slice(-40));
  } catch {
    hud.setDecisions([]);
  }
  try {
    const snapshot = await replay.snapshot(tick, side, 'COMMANDER');
    hud.setIntent(intentText(snapshot.intent));
  } catch {
    hud.setIntent(null);
  }
}

// ---------- 입력 ----------

function pointerSector(event: MouseEvent): SectorTuple | null {
  if (layout === null || map === null) {
    return null;
  }
  const rect = canvas.getBoundingClientRect();
  return pointToSector(
    layout,
    { x: event.clientX - rect.left, y: event.clientY - rect.top },
    map.grid,
  );
}

function unitAt(sector: SectorTuple): string | null {
  const model = store.renderModel(performance.now());
  if (model === null) {
    return null;
  }
  const inSector = model.units.filter(
    (unit) => Math.round(unit.x) === sector[0] && Math.round(unit.y) === sector[1],
  );
  const own = inSector.find((unit) => unit.side === model.side && !unit.dead);
  if (own !== undefined) {
    return own.unit_id;
  }
  const any = inSector.find((unit) => !unit.dead) ?? inSector[0];
  return any?.unit_id ?? null;
}

async function onClick(event: MouseEvent): Promise<void> {
  const sector = pointerSector(event);
  if (sector === null) {
    return;
  }
  const unitId = unitAt(sector);
  if (unitId === null) {
    store.select(null);
    hud.setSelection(null, null, store.tick);
    schedule();
    return;
  }
  store.select(unitId);
  if (mode === 'live' && live !== null && matchId !== null && legacyMode) {
    const unit = store.unit(unitId);
    if (unit !== null && unit.side === side) {
      try {
        await live.override(matchId, unitId, 'CLAIM', side);
        hud.showNotice(`${unitId} 직접 조종 (30초 잠금)`, 'ok');
      } catch (error) {
        hud.showNotice(describeError(error), 'error');
      }
    }
  }
  schedule();
}

async function onContextMenu(event: MouseEvent): Promise<void> {
  event.preventDefault();
  const sector = pointerSector(event);
  if (sector === null) {
    return;
  }
  if (mode === 'replay' || live === null || matchId === null) {
    hud.showNotice('리플레이에서는 명령을 보낼 수 없습니다', 'error');
    return;
  }
  if (!legacyMode) {
    hud.showNotice(
      '기본 C2 모드에서는 부대를 직접 조종하지 않습니다 — 승인 큐로 개입하고, 직권 지휘는 레거시 패널에서 켜세요.',
      'error',
    );
    return;
  }
  if (pendingSortie !== null) {
    const draft = buildSortie(side, pendingSortie, sector);
    pendingSortie = null;
    await sendOrder(draft, 'sortie', sector);
    return;
  }
  const unit = store.unit(store.selectedUnitId);
  if (unit === null) {
    hud.showNotice('먼저 부대를 클릭해 선택하세요', 'error');
    return;
  }
  const commandMode: CommandMode = event.shiftKey
    ? 'defend'
    : (hud.getCommandMode() ?? 'move');
  const result = buildCommand(
    { mode: commandMode, unit, target: sector },
    store.unitsOnSide(unit.side),
  );
  if (!result.ok) {
    hud.showNotice(result.error, 'error');
    return;
  }
  await sendOrder(result.draft, commandMode, sector);
}

async function sendOrder(
  draft: { side: Side; order: Record<string, unknown> },
  kind: CommandMode | 'sortie',
  target: SectorTuple,
): Promise<void> {
  if (live === null || matchId === null) {
    return;
  }
  try {
    const verdict = await live.order(matchId, draft);
    const entry: OrderLogEntry = {
      tick: verdict.tick,
      kind,
      detail: `${sectorLabel(target)} ${verdict.order_id}`,
      status: verdict.status,
      reason: verdict.reason,
      at: performance.now(),
    };
    store.addOrderLog(entry);
    hud.showNotice(
      verdict.status === 'ACCEPT'
        ? `${kind} 접수 — ${verdict.deliver_ticks ?? 0}틱 뒤 집행`
        : `${kind} 거부 — ${verdict.reason}`,
      verdict.status === 'ACCEPT' ? 'ok' : 'error',
    );
    schedule();
  } catch (error) {
    hud.showNotice(describeError(error), 'error');
  }
}

async function withdraw(): Promise<void> {
  if (mode !== 'live' || live === null || matchId === null) {
    return;
  }
  if (!legacyMode) {
    hud.showNotice('철수 명령은 레거시 직접 조종 패널에서 쓸 수 있습니다', 'error');
    return;
  }
  const unit = store.unit(store.selectedUnitId);
  if (unit === null) {
    hud.showNotice('먼저 부대를 선택하세요', 'error');
    return;
  }
  const model = store.renderModel(performance.now());
  const route = model?.supply.find((row) => row.side === unit.side);
  if (route === undefined) {
    hud.showNotice('보급로가 없습니다', 'error');
    return;
  }
  const result = buildCommand(
    { mode: 'withdraw', unit, target: route.origin },
    store.unitsOnSide(unit.side),
  );
  if (!result.ok) {
    hud.showNotice(result.error, 'error');
    return;
  }
  await sendOrder(result.draft, 'withdraw', route.origin);
}

function onKeyDown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    pendingSortie = null;
    void releaseLock();
    return;
  }
  if (event.key === 'r' || event.key === 'R') {
    void withdraw();
  }
}

hud.onCommandMode = (commandMode) => {
  if (commandMode !== null) {
    pendingSortie = null;
  }
};
hud.onSortie = (role) => {
  if (!legacyMode) {
    hud.showNotice('소티 직권 발진은 레거시 패널에서 켤 수 있습니다 — 기본은 AI 지휘입니다', 'error');
    return;
  }
  pendingSortie = role;
  hud.setActiveMode(null);
  hud.showNotice(`${role} 소티: 지도를 우클릭해 sector를 지정하세요`);
};

consoleView.bind({
  onApprove: (targetSide, coaId) => void resolveApproval(targetSide, coaId, 'approve'),
  onModify: (targetSide, coaId, indexes) =>
    void resolveApproval(targetSide, coaId, 'modify', indexes),
  onReject: (targetSide, coaId) => openRejectDialog(targetSide, coaId),
  onRefClick: (ref) => {
    highlight = { ref, at: performance.now() };
    hud.showNotice(`근거 ${ref} — 지도에서 강조`);
    schedule();
  },
  onReleaseLock: (unitId) => void releaseLockById(unitId),
});

// ---------- 문구 ----------

interface IntentPayload {
  main_effort?: { x: number; y: number };
  objectives?: { objective_id: string; weight: number; hold_ticks: number }[];
  msr_priority?: string;
  air_priority?: string;
  constraints?: string[];
  fallback_policy?: string;
}

function intentText(intent: IntentPayload | null | undefined): string | null {
  if (intent === null || intent === undefined) {
    return null;
  }
  const effort =
    intent.main_effort === undefined
      ? '—'
      : `(${intent.main_effort.x},${intent.main_effort.y})`;
  const objectives = (intent.objectives ?? [])
    .map((row) => `${row.objective_id}(가중 ${row.weight}, ${row.hold_ticks}틱)`)
    .join(' · ');
  const constraints = (intent.constraints ?? []).join(' / ');
  const parts = [
    `주 노력 ${effort}`,
    objectives === '' ? null : `목표 ${objectives}`,
    intent.msr_priority === undefined ? null : `MSR ${intent.msr_priority}`,
    intent.air_priority === undefined ? null : `항공 ${intent.air_priority}`,
    constraints === '' ? null : `제약 ${constraints}`,
    intent.fallback_policy === undefined ? null : `통신 두절 시 ${intent.fallback_policy}`,
  ];
  return parts.filter((part): part is string => part !== null).join(' · ');
}

function describeError(error: unknown): string {
  if (error instanceof Error) {
    return error.message.slice(0, 200);
  }
  return String(error).slice(0, 200);
}

async function detectMode(): Promise<Mode> {
  try {
    const response = await fetch('/replay', { method: 'GET' });
    if (response.ok) {
      return 'replay';
    }
  } catch {
    // 라이브 서버에는 /replay가 없다.
  }
  return 'live';
}

async function boot(): Promise<void> {
  window.addEventListener('resize', resize);
  canvas.addEventListener('click', (event) => void onClick(event));
  canvas.addEventListener('contextmenu', (event) => void onContextMenu(event));
  canvas.addEventListener('pointermove', (event) => {
    store.hovered = pointerSector(event);
    schedule();
  });
  window.addEventListener('keydown', onKeyDown);
  new ResizeObserver(() => resize()).observe(stage);
  const legacy = document.getElementById('legacy-controls');
  if (legacy instanceof HTMLDetailsElement) {
    legacy.addEventListener('toggle', () => {
      legacyMode = legacy.open;
    });
  }

  mode = await detectMode();
  resize();
  if (mode === 'replay') {
    await bootReplay();
  } else {
    await bootLive();
  }
  schedule();
}

void boot().catch((error: unknown) => {
  hud.showNotice(`시작 실패: ${describeError(error)}`, 'error');
});
