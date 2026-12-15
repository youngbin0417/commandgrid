import { describe, expect, it } from 'vitest';

import type { UnitView } from '../src/protocol';
import { EFFECT_TTL_MS, INTERPOLATION_MS, MatchStore } from '../src/store';
import { makeEvent, makeState, makeUnit } from './fixtures';

function deltaUnit(unit: UnitView, sector: [number, number]): UnitView {
  return { ...unit, sector };
}

describe('MatchStore', () => {
  it('turns a state message into a render model', () => {
    const store = new MatchStore();
    store.applyState(makeState(), 1000);
    const model = store.renderModel(1000);
    expect(model).not.toBeNull();
    expect(model?.units).toHaveLength(6);
    expect(model?.objectives.map((row) => row.label)).toEqual(['A', 'B']);
    expect(model?.score).toEqual({ BLUE: 0, RED: 0 });
    expect(model?.side).toBe('BLUE');
    expect(model?.units[0]?.dead).toBe(false);
  });

  it('interpolates movement over 100 ms', () => {
    const store = new MatchStore();
    const state = makeState();
    store.applyState(state, 1000);
    const unit = state.units[0];
    if (unit === undefined) {
      throw new Error('fixture unit missing');
    }
    store.applyDelta({ type: 'delta', tick: 1, units: [deltaUnit(unit, [10, 8])] }, 1100);

    const halfway = store.renderModel(1100 + INTERPOLATION_MS / 2);
    const from = unit.sector;
    const moving = halfway?.units.find((row) => row.unit_id === unit.unit_id);
    expect(moving?.x).toBeCloseTo((from[0] + 10) / 2, 5);
    const settled = store.renderModel(1100 + INTERPOLATION_MS + 1);
    expect(settled?.units.find((row) => row.unit_id === unit.unit_id)?.x).toBe(10);
  });

  it('jumps straight to the tick when scrubbing backwards', () => {
    const store = new MatchStore();
    store.applyState(makeState({ tick: 400 }), 1000);
    store.applyState(makeState({ tick: 100, units: [makeUnit('BLU-INF-101', 'BLUE', 'INFANTRY', [7, 9])] }), 1200);
    const model = store.renderModel(1200);
    const unit = model?.units.find((row) => row.unit_id === 'BLU-INF-101');
    expect(unit?.x).toBe(7);
    expect(model?.tick).toBe(100);
  });

  it('keeps events once and expires their effects', () => {
    const store = new MatchStore();
    store.applyState(makeState(), 0);
    const event = makeEvent('ENGAGEMENT', 12, [10, 10], 'direct fire');
    store.applyEvent(event, 1000);
    store.applyEvent(event, 1005);
    expect(store.events.length).toBe(1);
    expect(store.renderModel(1000)?.effects).toHaveLength(1);
    expect(store.renderModel(1000 + EFFECT_TTL_MS + 1)?.effects).toHaveLength(0);
  });

  it('shows the last verdict as a notice and keeps an order log', () => {
    const store = new MatchStore();
    store.addOrderLog({
      tick: 120,
      kind: 'move',
      detail: '6,8 ord-000120-900',
      status: 'ACCEPT',
      reason: 'OK',
      at: 0,
    });
    expect(store.notice).toContain('move');
    store.addOrderLog({
      tick: 130,
      kind: 'support_fire',
      detail: '20,9 ord-000130-901',
      status: 'REJECT',
      reason: 'OUT_OF_RANGE',
      at: 1,
    });
    expect(store.orderLog).toHaveLength(2);
    expect(store.orderLog[0]?.reason).toBe('OUT_OF_RANGE');
    expect(store.notice).toContain('OUT_OF_RANGE');
  });

  it('marks human-locked and destroyed units', () => {
    const store = new MatchStore();
    const state = makeState({
      human_controlled: ['BLU-INF-101'],
      units: [
        makeUnit('BLU-INF-101', 'BLUE', 'INFANTRY', [4, 8]),
        makeUnit('RED-INF-201', 'RED', 'INFANTRY', [20, 8], { strength: 0 }),
      ],
    });
    store.applyState(state, 0);
    const model = store.renderModel(0);
    expect(model?.units.find((row) => row.unit_id === 'BLU-INF-101')?.locked).toBe(true);
    expect(model?.units.find((row) => row.unit_id === 'RED-INF-201')?.dead).toBe(true);
    expect(model?.units.find((row) => row.unit_id === 'BLU-INF-101')?.dead).toBe(false);
  });

  it('ignores deltas before the first full state', () => {
    const store = new MatchStore();
    store.applyDelta({ type: 'delta', tick: 5, units: [] }, 0);
    expect(store.renderModel(0)).toBeNull();
  });
});
