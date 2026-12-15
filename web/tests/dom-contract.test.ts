/**
 * 화면 골격 계약 — `index.html`의 id가 `Hud`/`main`이 찾는 id와 맞는지.
 *
 * HUD는 DOM을 직접 찾으므로 id 하나가 틀리면 화면이 시작하자마자 죽는다. 빌드(tsc)는
 * 그 오타를 잡지 못하므로 여기서 문자열로 고정한다.
 */

import { describe, expect, it } from 'vitest';

import html from '../index.html?raw';

const REQUIRED_IDS = [
  // Hud
  'mode-badge',
  'tick-value',
  'time-value',
  'phase-badge',
  'score-blue',
  'score-red',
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
  'cost-card',
  'cost',
  'notice',
  'play-toggle',
  'timeline',
  'timeline-label',
  'speed-group',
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
  'new-blue-agent',
  'new-red-agent',
  'agent-selectors',
];

describe('index.html', () => {
  it('has every element the HUD and entry point look up', () => {
    for (const id of REQUIRED_IDS) {
      const matches = html.match(new RegExp(`id="${id}"`, 'g')) ?? [];
      expect(matches.length, `#${id} must appear exactly once`).toBe(1);
    }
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

  it('declares the timeline as an input range for scrubbing', () => {
    expect(html).toContain('id="timeline" type="range"');
  });
});
