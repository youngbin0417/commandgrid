/**
 * 서버 접속 — REST와 WebSocket. 화면은 여기서 받은 것만 그린다.
 *
 * 라이브 매치(`cg match serve`, 기본 8080)와 리플레이(`cg replay serve`, 기본 8081)는
 * 응답 모양이 같도록 만들었다. 그래서 클라이언트는 한 벌이고, 모드만 다르다.
 */

import type {
  ConfigResponse,
  DecisionsResponse,
  MapPayload,
  MatchSummary,
  OrderVerdictResponse,
  ReplayMeta,
  ReplayOrderRow,
  SectorTuple,
  Side,
  SnapshotPayload,
  StateMessage,
  StreamMessage,
  View,
} from './protocol';

export class HttpError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'HttpError';
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { 'content-type': 'application/json', ...(init?.headers ?? {}) },
  });
  const text = await response.text();
  if (!response.ok) {
    throw new HttpError(response.status, text || `${response.status} ${response.statusText}`);
  }
  return (text ? JSON.parse(text) : {}) as T;
}

export interface CreateMatchBody {
  scenario: string;
  seed: number;
  time_limit_ticks: number;
  beachhead_ticks: number;
  speed: number;
  record: boolean;
  auto_start: boolean;
  /** `rulebot` 또는 `llm[:MODEL][@BASE_URL]`. 생략하면 설정 파일의 어댑터를 쓴다. */
  blue_agent?: string;
  red_agent?: string;
  /** 승인 게이트(설계 §4.4). 콘솔 기본값은 A-2 — 고영향만 사전 승인(DQ-10). */
  approval?: {
    enabled: boolean;
    policy?: 'A-0' | 'A-1' | 'A-2';
    timeout_ticks?: number;
  };
}

/** `POST /matches/{id}/approval` 본문 — 승인·기각·수정(설계 §4.5). */
export interface ApprovalBody {
  side: Side;
  coa_id: string;
  action: 'approve' | 'reject' | 'modify';
  /** `modify`는 승인할 항만 고른다(부분 승인). */
  indexes?: number[];
  reject_reason?: string;
}

export interface ApprovalAck {
  coa_id: string;
  side: Side;
  action: string;
  resolved: number;
  tick: number;
  pending: number;
}

export class LiveApi {
  async health(): Promise<{ status: string; web_ui: boolean; protocol_version: number }> {
    return request('/healthz');
  }

  async config(): Promise<ConfigResponse> {
    return request('/config');
  }

  async matches(): Promise<MatchSummary[]> {
    const body = await request<{ matches: MatchSummary[] }>('/matches');
    return body.matches;
  }

  async create(body: CreateMatchBody): Promise<MatchSummary> {
    return request('/matches', { method: 'POST', body: JSON.stringify(body) });
  }

  async summary(matchId: string): Promise<MatchSummary> {
    return request(`/matches/${encodeURIComponent(matchId)}`);
  }

  async start(matchId: string): Promise<MatchSummary> {
    return request(`/matches/${encodeURIComponent(matchId)}/start`, { method: 'POST' });
  }

  async pause(matchId: string): Promise<MatchSummary> {
    return request(`/matches/${encodeURIComponent(matchId)}/pause`, { method: 'POST' });
  }

  async speed(matchId: string, speed: number): Promise<MatchSummary> {
    return request(`/matches/${encodeURIComponent(matchId)}/speed`, {
      method: 'POST',
      body: JSON.stringify({ speed }),
    });
  }

  async stop(matchId: string): Promise<MatchSummary> {
    return request(`/matches/${encodeURIComponent(matchId)}/stop`, { method: 'POST' });
  }

  async map(matchId: string): Promise<MapPayload> {
    return request(`/matches/${encodeURIComponent(matchId)}/map`);
  }

  async snapshot(
    matchId: string,
    side: Side,
    role: 'COMMANDER' | 'BATTALION' | 'SORTIE',
  ): Promise<SnapshotPayload> {
    return request(
      `/matches/${encodeURIComponent(matchId)}/snapshot?side=${side}&role=${role}`,
    );
  }

  async order(matchId: string, draft: { side: Side; order: Record<string, unknown> }): Promise<OrderVerdictResponse> {
    return request(`/matches/${encodeURIComponent(matchId)}/orders`, {
      method: 'POST',
      body: JSON.stringify(draft),
    });
  }

  async override(
    matchId: string,
    unitId: string,
    action: 'CLAIM' | 'RELEASE',
    side: Side,
  ): Promise<{ unit_id: string; until_tick?: number; released?: boolean }> {
    return request(`/matches/${encodeURIComponent(matchId)}/override`, {
      method: 'POST',
      body: JSON.stringify({ side, unit_id: unitId, action }),
    });
  }

  /** ⑤ 결정 감사 추적 — 라우팅 + 신용(설계 §4.8 ⑤). */
  async decisions(matchId: string, side: Side, limit = 40): Promise<DecisionsResponse> {
    return request(
      `/matches/${encodeURIComponent(matchId)}/decisions?side=${side}&limit=${limit}`,
    );
  }

  /** ③ 승인 큐 — 승인·기각·수정(설계 §4.5). */
  async approval(matchId: string, body: ApprovalBody): Promise<ApprovalAck> {
    return request(`/matches/${encodeURIComponent(matchId)}/approval`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  }
}

export class ReplayApi {
  async meta(): Promise<ReplayMeta> {
    return request('/replay');
  }

  async map(): Promise<MapPayload> {
    return request('/replay/map');
  }

  async state(tick: number, side: Side, view: View): Promise<StateMessage> {
    return request(
      `/replay/state?tick=${Math.max(0, Math.floor(tick))}&side=${side}&view=${view}`,
    );
  }

  async events(fromTick: number, toTick: number): Promise<{ events: { tick: number; kind: string; summary: string }[] }> {
    return request(`/replay/events?from_tick=${fromTick}&to_tick=${toTick}`);
  }

  async orders(fromTick: number, toTick: number): Promise<{ orders: ReplayOrderRow[]; count: number }> {
    return request(`/replay/orders?from_tick=${fromTick}&to_tick=${toTick}`);
  }

  async snapshot(
    tick: number,
    side: Side,
    role: 'COMMANDER' | 'BATTALION' | 'SORTIE',
  ): Promise<SnapshotPayload> {
    return request(`/replay/snapshot?tick=${tick}&side=${side}&role=${role}`);
  }
}

export type ConnectionStatus = 'connecting' | 'open' | 'closed';

/** WebSocket 하나. 끊기면 1초 후 다시 붙는다(서버가 새 상태부터 보낸다). */
export class StreamConnection {
  private socket: WebSocket | null = null;
  private closed = false;
  private retry: number | null = null;
  private readonly path: string;
  private readonly onMessage: (message: StreamMessage) => void;
  private readonly onStatus: (status: ConnectionStatus) => void;

  constructor(
    path: string,
    onMessage: (message: StreamMessage) => void,
    onStatus: (status: ConnectionStatus) => void = () => undefined,
  ) {
    this.path = path;
    this.onMessage = onMessage;
    this.onStatus = onStatus;
  }

  open(): void {
    this.closed = false;
    this.connect();
  }

  close(): void {
    this.closed = true;
    if (this.retry !== null) {
      window.clearTimeout(this.retry);
      this.retry = null;
    }
    this.socket?.close();
    this.socket = null;
  }

  private connect(): void {
    this.onStatus('connecting');
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${protocol}//${window.location.host}${this.path}`;
    const socket = new WebSocket(url);
    this.socket = socket;
    socket.addEventListener('open', () => this.onStatus('open'));
    socket.addEventListener('message', (raw: MessageEvent<string>) => {
      try {
        this.onMessage(JSON.parse(raw.data) as StreamMessage);
      } catch {
        this.onStatus('closed');
      }
    });
    socket.addEventListener('close', () => {
      this.socket = null;
      this.onStatus('closed');
      if (!this.closed) {
        this.retry = window.setTimeout(() => this.connect(), 1000);
      }
    });
    socket.addEventListener('error', () => socket.close());
  }
}

export function liveStreamPath(matchId: string, side: Side, view: View): string {
  return `/matches/${encodeURIComponent(matchId)}/stream?side=${side}&view=${view}`;
}

export function replayStreamPath(fromTick: number, speed: number, side: Side, view: View): string {
  return `/replay/stream?from_tick=${Math.max(0, Math.floor(fromTick))}&speed=${speed}&side=${side}&view=${view}`;
}

export function sectorFromOrderTarget(target: SectorTuple | null | undefined): SectorTuple | null {
  return target ?? null;
}
