/**
 * 화면 골격 계약 — `index.html`의 id가 `Hud`/`ConsoleView`/`main`이 찾는 id와 맞는지.
 *
 * 화면은 DOM을 직접 찾으므로 id 하나가 틀리면 시작하자마자 죽는다. 빌드(tsc)는 그 오타를
 * 잡지 못하므로 여기서 문자열로 고정한다. 점수판 id(`score-blue`/`score-red`)가 **없는** 것도
 * 계약이다 — 콘솔은 점수를 그리지 않는다(설계 §4.8, SD-9).
 */

import { describe, expect, it } from 'vitest';

import html from '../index.html?raw';

const REQUIRED_IDS = [
  // Hud
  'mode-badge',
  'tick-value',
  'time-value',
  'phase-badge',
  'approval-chip',
  'msr-blue',
  'msr-red',
  'comms-chip',
  'conn',
  'controls',
  'selection',
  'order-bar',
  'order-hint',
  'intent',
  'air',
  'events',
  'order-log',
  'decisions-card',
  'decisions',
  'cost',
  'notice',
  'play-toggle',
  'timeline',
  'timeline-label',
  'speed-group',
  // ConsoleView — 오퍼레이터 콘솔 6패널
  'panel-coa',
  'coa-body',
  'panel-approval',
  'approval-count',
  'approval-body',
  'panel-guidance',
  'guidance-body',
  'panel-moe',
  'moe-body',
  'legacy-controls',
  // main
  'stage',
  'map',
  'new-match',
  'new-match-form',
  'new-scenario',
  'new-seed',
  'new-ticks',
  'new-beachhead',
  'new-record',
  'new-approval',
  'new-blue-agent',
  'new-red-agent',
  'agent-selectors',
  'reject-dialog',
  'reject-form',
  'reject-reason',
  'reject-target',
];

const REMOVED_IDS = ['score-blue', 'score-red'];

describe('index.html', () => {
  it('has every element the HUD, console and entry point look up', () => {
    for (const id of REQUIRED_IDS) {
      const matches = html.match(new RegExp(`id="${id}"`, 'g')) ?? [];
      expect(matches.length, `#${id} must appear exactly once`).toBe(1);
    }
  });

  it('drops the scoreboard the console contract removes', () => {
    for (const id of REMOVED_IDS) {
      expect(html.includes(`id="${id}"`), `#${id} must be gone`).toBe(false);
    }
    expect(html.includes('score-blue')).toBe(false);
  });

  it('orders the six panels as the design table does', () => {
    const order = ['panel-coa', 'panel-approval', 'panel-guidance', 'decisions-card', 'panel-moe'];
    const positions = order.map((id) => html.indexOf(`id="${id}"`));
    expect(Math.min(...positions)).toBeGreaterThan(0);
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    // ① COP 지도는 캔버스다.
    expect(html).toContain('<canvas id="map"');
  });

  it('keeps the legacy direct-control panel collapsed behind a details element', () => {
    expect(html).toContain('<details id="legacy-controls"');
    expect(html).toContain('레거시 직접 조종');
  });

  it('wires the canvas and the module entry', () => {
    expect(html).toContain('<canvas id="map"');
    expect(html).toContain('src="./src/main.ts"');
    expect(html).toContain('type="module"');
  });

  it('has the new-match dialog that closes with ok/cancel', () => {
    expect(html).toContain('<dialog id="new-match">');
    expect(html).toContain('method="dialog"');
    expect(html).toContain('value="ok"');
    expect(html).toContain('value="cancel"');
  });

  it('has the reject dialog with a reason select', () => {
    expect(html).toContain('<dialog id="reject-dialog">');
    expect(html).toContain('id="reject-reason"');
  });

  it('declares the timeline as an input range for scrubbing', () => {
    expect(html).toContain('id="timeline" type="range"');
  });
});
