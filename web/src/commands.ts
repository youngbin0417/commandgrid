/**
 * 인간 지휘관 명령 — 화면 입력을 `POST /matches/{id}/orders` 본문으로 바꾼다 (SPEC §6.4, §7.2).
 *
 * 봉투(`issuer=HUMAN`, `priority=0`, 틱, 만료)는 **서버가 채운다**. 화면은 `kind`와 대상만
 * 정한다. 판정(통신 두절·잠금·사거리)도 서버가 하고, 거부 사유를 그대로 보여 준다 —
 * 여기서 미리 판정하지 않는다(N-18).
 */

import type { SectorTuple, Side, SortieRole, UnitKind, UnitView } from './protocol';
import { chebyshev } from './geometry';

export type CommandMode =
  | 'move'
  | 'attack'
  | 'defend'
  | 'support_fire'
  | 'resupply'
  | 'jam'
  | 'recon'
  | 'withdraw'
  | 'hold';

export interface CommandRequest {
  mode: CommandMode;
  unit: UnitView;
  target: SectorTuple | null;
}

export interface OrderDraft {
  side: Side;
  order: Record<string, unknown>;
}

export type CommandResult = { ok: true; draft: OrderDraft } | { ok: false; error: string };

/** 이동 방식은 병과에서 고른다(규칙이 아니라 표기 선택 — 판정은 서버가 한다). */
export const MARCH_MODE: Record<UnitKind, 'FOOT' | 'TRACK' | 'ROAD'> = {
  INFANTRY: 'FOOT',
  ARMOR: 'TRACK',
  ARTILLERY: 'ROAD',
  RECON: 'TRACK',
  SAM: 'TRACK',
  ENGINEER: 'TRACK',
  SUPPLY: 'TRACK',
  EW: 'TRACK',
  MARINE: 'FOOT',
};

const MISSION: Record<SortieRole, 'STATION' | 'RECON' | 'INTERCEPT' | 'CAS'> = {
  ISR: 'RECON',
  AEW: 'STATION',
  CAP: 'INTERCEPT',
  CAS: 'CAS',
};

export function nearestOfKind(
  units: UnitView[],
  side: Side,
  kind: UnitKind,
  from: SectorTuple,
): UnitView | null {
  const candidates = units
    .filter((unit) => unit.side === side && unit.kind === kind && unit.strength > 0)
    .sort((a, b) => {
      const da = chebyshev(a.sector, from);
      const db = chebyshev(b.sector, from);
      return da === db ? (a.unit_id < b.unit_id ? -1 : 1) : da - db;
    });
  return candidates[0] ?? null;
}

export function buildCommand(request: CommandRequest, units: UnitView[]): CommandResult {
  const { mode, unit, target } = request;
  const side = unit.side;
  const needTarget = mode !== 'hold' && mode !== 'resupply';
  if (needTarget && target === null) {
    return { ok: false, error: '지도를 클릭해 대상 sector를 고르세요' };
  }
  switch (mode) {
    case 'move':
      return ok(side, {
        kind: 'move',
        unit_id: unit.unit_id,
        to: point(target),
        mode: MARCH_MODE[unit.kind],
        dispersion: 'SPREAD',
      });
    case 'attack':
      return ok(side, {
        kind: 'attack',
        unit_id: unit.unit_id,
        target: point(target),
        fire: 'DIRECT',
      });
    case 'defend':
      return ok(side, {
        kind: 'defend',
        unit_id: unit.unit_id,
        sector: point(target),
        posture: 'HASTY',
      });
    case 'withdraw':
      return ok(side, { kind: 'withdraw', unit_id: unit.unit_id, to: point(target) });
    case 'recon':
      return ok(side, {
        kind: 'recon',
        unit_id: unit.unit_id,
        area: point(target),
        radius: 2,
      });
    case 'hold':
      return ok(side, { kind: 'hold', unit_id: unit.unit_id });
    case 'jam': {
      if (unit.kind !== 'EW') {
        return { ok: false, error: '재밍은 전자전(EW) 부대만 할 수 있습니다' };
      }
      return ok(side, {
        kind: 'jam',
        unit_id: unit.unit_id,
        target: point(target),
        band: 'VHF',
        duration_ticks: 300,
      });
    }
    case 'support_fire': {
      const battery =
        unit.kind === 'ARTILLERY' ? unit : nearestOfKind(units, side, 'ARTILLERY', unit.sector);
      if (battery === null) {
        return { ok: false, error: '아군 포병이 없습니다' };
      }
      return ok(side, {
        kind: 'support_fire',
        battery_id: battery.unit_id,
        target: point(target),
        rounds: 6,
        duration_ticks: 100,
      });
    }
    case 'resupply': {
      const supplier = nearestOfKind(units, side, 'SUPPLY', unit.sector);
      if (supplier === null) {
        return { ok: false, error: '아군 보급부대가 없습니다' };
      }
      return ok(side, {
        kind: 'resupply',
        supplier_id: supplier.unit_id,
        receiver_id: unit.unit_id,
        urgency: 'PRIORITY',
      });
    }
  }
}

export function buildSortie(side: Side, role: SortieRole, target: SectorTuple): OrderDraft {
  return {
    side,
    order: {
      kind: 'sortie',
      role,
      sector: point(target),
      mission: MISSION[role],
      duration_ticks: 300,
    },
  };
}

export function isCommandMode(value: string): value is CommandMode {
  return (
    value === 'move' ||
    value === 'attack' ||
    value === 'defend' ||
    value === 'support_fire' ||
    value === 'resupply' ||
    value === 'jam' ||
    value === 'recon' ||
    value === 'withdraw' ||
    value === 'hold'
  );
}

function ok(side: Side, order: Record<string, unknown>): CommandResult {
  return { ok: true, draft: { side, order } };
}

function point(target: SectorTuple | null): { x: number; y: number } {
  if (target === null) {
    throw new Error('target required');
  }
  return { x: target[0], y: target[1] };
}
