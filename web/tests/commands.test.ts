import { describe, expect, it } from 'vitest';

import { buildCommand, buildSortie, nearestOfKind } from '../src/commands';
import type { UnitView } from '../src/protocol';
import { makeUnit } from './fixtures';

const units: UnitView[] = [
  makeUnit('BLU-INF-101', 'BLUE', 'INFANTRY', [4, 8]),
  makeUnit('BLU-ARM-101', 'BLUE', 'ARMOR', [3, 9]),
  makeUnit('BLU-ART-101', 'BLUE', 'ARTILLERY', [5, 9]),
  makeUnit('BLU-EW-101', 'BLUE', 'EW', [5, 11]),
  makeUnit('BLU-SUP-101', 'BLUE', 'SUPPLY', [3, 7]),
  makeUnit('RED-INF-201', 'RED', 'INFANTRY', [20, 8]),
];

function orderOf(result: ReturnType<typeof buildCommand>): Record<string, unknown> {
  if (!result.ok) {
    throw new Error(`expected an order, got: ${result.error}`);
  }
  return result.draft.order;
}

describe('buildCommand', () => {
  it('sends a move order with the march mode of the unit kind', () => {
    const infantry = units[0];
    const armor = units[1];
    if (infantry === undefined || armor === undefined) {
      throw new Error('fixtures missing');
    }
    expect(orderOf(buildCommand({ mode: 'move', unit: infantry, target: [6, 8] }, units))).toMatchObject({
      kind: 'move',
      unit_id: 'BLU-INF-101',
      to: { x: 6, y: 8 },
      mode: 'FOOT',
    });
    expect(orderOf(buildCommand({ mode: 'move', unit: armor, target: [6, 8] }, units))).toMatchObject({
      mode: 'TRACK',
    });
  });

  it('sends attack and defend orders against a sector', () => {
    const infantry = units[0];
    if (infantry === undefined) {
      throw new Error('fixtures missing');
    }
    expect(orderOf(buildCommand({ mode: 'attack', unit: infantry, target: [20, 8] }, units))).toEqual({
      kind: 'attack',
      unit_id: 'BLU-INF-101',
      target: { x: 20, y: 8 },
      fire: 'DIRECT',
    });
    expect(orderOf(buildCommand({ mode: 'defend', unit: infantry, target: [5, 8] }, units))).toMatchObject({
      kind: 'defend',
      sector: { x: 5, y: 8 },
      posture: 'HASTY',
    });
  });

  it('uses the selected battery for support fire, or the nearest one', () => {
    const artillery = units[2];
    const infantry = units[0];
    if (artillery === undefined || infantry === undefined) {
      throw new Error('fixtures missing');
    }
    expect(
      orderOf(buildCommand({ mode: 'support_fire', unit: artillery, target: [20, 9] }, units)),
    ).toMatchObject({ kind: 'support_fire', battery_id: 'BLU-ART-101', target: { x: 20, y: 9 } });
    expect(
      orderOf(buildCommand({ mode: 'support_fire', unit: infantry, target: [20, 9] }, units)),
    ).toMatchObject({ battery_id: 'BLU-ART-101' });
  });

  it('pairs the receiver with the nearest supply unit for resupply', () => {
    const infantry = units[0];
    if (infantry === undefined) {
      throw new Error('fixtures missing');
    }
    expect(orderOf(buildCommand({ mode: 'resupply', unit: infantry, target: null }, units))).toMatchObject({
      kind: 'resupply',
      supplier_id: 'BLU-SUP-101',
      receiver_id: 'BLU-INF-101',
    });
  });

  it('requires an EW unit for jamming', () => {
    const infantry = units[0];
    const ew = units[3];
    if (infantry === undefined || ew === undefined) {
      throw new Error('fixtures missing');
    }
    expect(buildCommand({ mode: 'jam', unit: infantry, target: [18, 9] }, units)).toEqual({
      ok: false,
      error: '재밍은 전자전(EW) 부대만 할 수 있습니다',
    });
    expect(orderOf(buildCommand({ mode: 'jam', unit: ew, target: [18, 9] }, units))).toMatchObject({
      kind: 'jam',
      unit_id: 'BLU-EW-101',
      target: { x: 18, y: 9 },
    });
  });

  it('asks for a target sector when the order needs one', () => {
    const infantry = units[0];
    if (infantry === undefined) {
      throw new Error('fixtures missing');
    }
    const result = buildCommand({ mode: 'move', unit: infantry, target: null }, units);
    expect(result.ok).toBe(false);
  });

  it('builds a hold order without a target', () => {
    const infantry = units[0];
    if (infantry === undefined) {
      throw new Error('fixtures missing');
    }
    expect(orderOf(buildCommand({ mode: 'hold', unit: infantry, target: null }, units))).toEqual({
      kind: 'hold',
      unit_id: 'BLU-INF-101',
    });
  });
});

describe('buildSortie', () => {
  it('maps roles to missions', () => {
    expect(buildSortie('BLUE', 'ISR', [18, 9]).order).toMatchObject({
      kind: 'sortie',
      role: 'ISR',
      mission: 'RECON',
      sector: { x: 18, y: 9 },
    });
    expect(buildSortie('BLUE', 'CAP', [18, 9]).order['mission']).toBe('INTERCEPT');
    expect(buildSortie('BLUE', 'CAS', [18, 9]).order['mission']).toBe('CAS');
    expect(buildSortie('BLUE', 'AEW', [18, 9]).order['mission']).toBe('STATION');
  });
});

describe('nearestOfKind', () => {
  it('picks the closest live unit of a kind on the given side', () => {
    const nearest = nearestOfKind(units, 'BLUE', 'ARTILLERY', [4, 8]);
    expect(nearest?.unit_id).toBe('BLU-ART-101');
    expect(nearestOfKind(units, 'RED', 'ARTILLERY', [4, 8])).toBeNull();
  });
});
