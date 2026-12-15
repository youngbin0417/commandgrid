import { describe, expect, it } from 'vitest';

import { MatchStore } from '../src/store';
import { Renderer } from '../src/render';
import { makeEvent, makeMap, makeState } from './fixtures';

interface Recorder {
  calls: Map<string, number>;
  ctx: CanvasRenderingContext2D;
}

/** 캔버스 없이 렌더러를 돌리기 위한 기록용 2D 컨텍스트. */
function recorder(): Recorder {
  const calls = new Map<string, number>();
  const bump = (name: string): void => {
    calls.set(name, (calls.get(name) ?? 0) + 1);
  };
  const gradient = { addColorStop: () => undefined };
  const ctx = {
    canvas: { width: 800, height: 500 },
    fillStyle: '',
    strokeStyle: '',
    lineWidth: 1,
    globalAlpha: 1,
    font: '',
    textAlign: 'left',
    textBaseline: 'alphabetic',
    setTransform: () => bump('setTransform'),
    clearRect: () => bump('clearRect'),
    fillRect: () => bump('fillRect'),
    strokeRect: () => bump('strokeRect'),
    beginPath: () => bump('beginPath'),
    closePath: () => bump('closePath'),
    moveTo: () => bump('moveTo'),
    lineTo: () => bump('lineTo'),
    arc: () => bump('arc'),
    ellipse: () => bump('ellipse'),
    fill: () => bump('fill'),
    stroke: () => bump('stroke'),
    fillText: () => bump('fillText'),
    setLineDash: () => bump('setLineDash'),
    measureText: () => ({ width: 10 }),
    createLinearGradient: () => gradient,
    save: () => bump('save'),
    restore: () => bump('restore'),
    translate: () => bump('translate'),
    rotate: () => bump('rotate'),
  };
  return { calls, ctx: ctx as unknown as CanvasRenderingContext2D };
}

const options = {
  width: 800,
  height: 500,
  grid: { width: 32, height: 20 },
  commandMode: null,
  previewTarget: null,
};

describe('Renderer', () => {
  it('draws terrain, units, objectives and the MSR without throwing', () => {
    const { calls, ctx } = recorder();
    const renderer = new Renderer(ctx);
    const map = makeMap();
    const store = new MatchStore();
    store.applyState(makeState(), 1000);
    const model = store.renderModel(1000);
    if (model === null) {
      throw new Error('model missing');
    }
    const layout = renderer.draw(map, model, 1000, options);

    expect(layout.cell).toBeGreaterThan(0);
    expect(calls.get('clearRect')).toBe(1);
    // 지형 640칸 + 강조가 fillRect를 여러 번 부른다.
    expect(calls.get('fillRect') ?? 0).toBeGreaterThanOrEqual(32 * 20);
    // 부대 6개 + 목표 2개 + 소티 + 재머 + 연락선이 모두 path/arc를 쓴다.
    expect(calls.get('arc') ?? 0).toBeGreaterThan(6);
    expect(calls.get('fillText') ?? 0).toBeGreaterThan(0);
    expect(calls.get('stroke')).toBeGreaterThan(0);
  });

  it('draws an event effect only while it is fresh', () => {
    const { calls, ctx } = recorder();
    const renderer = new Renderer(ctx);
    const map = makeMap();
    const store = new MatchStore();
    store.applyState(makeState(), 0);
    store.applyEvent(makeEvent('ENGAGEMENT', 5, [12, 9], 'artillery 6 rounds'), 1000);
    const fresh = store.renderModel(1050);
    if (fresh === null) {
      throw new Error('model missing');
    }
    const before = calls.get('arc') ?? 0;
    renderer.draw(map, fresh, 1050, options);
    const withEffect = (calls.get('arc') ?? 0) - before;
    expect(withEffect).toBeGreaterThan(0);

    const stale = store.renderModel(1000 + 3000);
    if (stale === null) {
      throw new Error('model missing');
    }
    expect(stale.effects).toHaveLength(0);
  });

  it('draws a selection preview toward the hovered sector', () => {
    const { calls, ctx } = recorder();
    const renderer = new Renderer(ctx);
    const map = makeMap();
    const store = new MatchStore();
    store.applyState(makeState(), 0);
    store.select('BLU-INF-101');
    const model = store.renderModel(0);
    if (model === null) {
      throw new Error('model missing');
    }
    const before = calls.get('setLineDash') ?? 0;
    renderer.draw(map, model, 0, { ...options, commandMode: 'move', previewTarget: [9, 8] });
    expect((calls.get('setLineDash') ?? 0) - before).toBeGreaterThan(0);
    expect(calls.get('stroke') ?? 0).toBeGreaterThan(0);
  });
});
