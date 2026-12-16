/**
 * Canvas 2D 렌더러 — 서버가 준 상태를 그린다 (SPEC §7.1 L0~L6).
 *
 * 여기에는 판정이 없다. 부대 위치·편성률·탄약·통신·잠금·접촉·목표·MSR·소티·효과는 모두
 * 서버 페이로드에 있고, 이 파일은 배치·색·아이콘만 정한다(N-18). 보간된 위치는
 * `MatchStore`가 이미 계산해 넘긴다.
 */

import type { MapPayload, SectorTuple, Side, SortieRole, UnitKind } from './protocol';
import { gridToPixel, layoutFor, milli, sectorCenter } from './geometry';
import type { Grid, GridLayout } from './geometry';
import type { ActiveEffect, RenderModel } from './store';
import { EFFECT_TTL_MS } from './store';

export interface RenderOptions {
  width: number;
  height: number;
  grid: Grid;
  commandMode: string | null;
  previewTarget: SectorTuple | null;
  /** ROE 제한 구역(설계 §4.4) — 서버가 `approval.restricted_zones`로 준다. */
  restrictedZones?: SectorTuple[];
  /** 근거 참조 id를 눌렀을 때 강조할 대상(설계 §4.8 ②). */
  highlight?: HighlightTarget | null;
}

/** 근거 참조가 가리키는 COP 식별자 — `ref` 문자열 그대로 매칭한다. */
export interface HighlightTarget {
  ref: string;
  at: number;
}

const COLOR = {
  sea: '#0a1622',
  coastal: '#243038',
  valley: '#1f2c22',
  ridge: '#33291f',
  road: '#5a4a2a',
  grid: 'rgba(255,255,255,0.05)',
  blue: '#4da3ff',
  red: '#ff6b6b',
  neutral: '#c9d1d9',
  muted: 'rgba(201,209,217,0.55)',
  panel: 'rgba(13,17,23,0.72)',
  good: '#3fb950',
  warn: '#d29922',
  bad: '#f85149',
  air: '#a5d6ff',
  ew: '#bc8cff',
} as const;

const BAND_FILL: Record<string, string> = {
  COASTAL: COLOR.coastal,
  VALLEY_ROAD: COLOR.valley,
  RIDGE: COLOR.ridge,
};

export class Renderer {
  private readonly ctx: CanvasRenderingContext2D;
  private layout: GridLayout = { cell: 1, offsetX: 0, offsetY: 0, pixelWidth: 1, pixelHeight: 1 };
  private dpr = 1;

  constructor(ctx: CanvasRenderingContext2D) {
    this.ctx = ctx;
  }

  resize(width: number, height: number, dpr: number): void {
    this.dpr = Math.max(1, dpr);
    this.ctx.canvas.width = Math.max(1, Math.round(width * this.dpr));
    this.ctx.canvas.height = Math.max(1, Math.round(height * this.dpr));
    this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
  }

  layoutFor(options: RenderOptions): GridLayout {
    this.layout = layoutFor(options.width, options.height, options.grid);
    return this.layout;
  }

  draw(map: MapPayload, model: RenderModel, now: number, options: RenderOptions): GridLayout {
    const ctx = this.ctx;
    const layout = this.layoutFor(options);
    ctx.clearRect(0, 0, options.width, options.height);
    ctx.fillStyle = COLOR.sea;
    ctx.fillRect(0, 0, options.width, options.height);

    this.drawTerrain(map, layout);
    this.drawAirspace(map, layout);
    this.drawRestrictedZones(options.restrictedZones ?? [], layout);
    this.drawSupply(model, layout);
    this.drawObjectives(model, layout);
    this.drawThreatRings(model, layout);
    this.drawContacts(model, layout);
    this.drawSorties(model, layout);
    this.drawJammers(model, layout);
    this.drawUnits(model, layout, now);
    this.drawEffects(model.effects, layout, now);
    this.drawHighlight(model, layout, options, now);
    this.drawPreview(model, layout, options);
    return layout;
  }

  // ---------- ROE 제한 구역 ----------

  private drawRestrictedZones(zones: SectorTuple[], layout: GridLayout): void {
    if (zones.length === 0) {
      return;
    }
    const ctx = this.ctx;
    ctx.save();
    ctx.strokeStyle = 'rgba(210,153,34,0.85)';
    ctx.fillStyle = 'rgba(210,153,34,0.14)';
    ctx.lineWidth = 1.4;
    ctx.setLineDash([5, 4]);
    for (const zone of zones) {
      const px = layout.offsetX + zone[0] * layout.cell;
      const py = layout.offsetY + zone[1] * layout.cell;
      ctx.fillRect(px, py, layout.cell, layout.cell);
      ctx.strokeRect(px, py, layout.cell, layout.cell);
    }
    ctx.setLineDash([]);
    const first = zones[0];
    if (first !== undefined) {
      ctx.fillStyle = 'rgba(210,153,34,0.95)';
      ctx.font = `700 ${Math.max(8, layout.cell * 0.24)}px ui-monospace, monospace`;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'bottom';
      ctx.fillText(
        'ROE',
        layout.offsetX + first[0] * layout.cell + 1,
        layout.offsetY + first[1] * layout.cell - 1,
      );
    }
    ctx.restore();
  }

  // ---------- 근거 참조 강조 ----------

  private drawHighlight(
    model: RenderModel,
    layout: GridLayout,
    options: RenderOptions,
    now: number,
  ): void {
    const target = options.highlight ?? null;
    if (target === null) {
      return;
    }
    const ref = target.ref;
    let center: { x: number; y: number } | null = null;
    const objective = model.objectives.find(
      (row) => row.objective_id === ref || row.label === ref || `obj:${row.objective_id}` === ref,
    );
    if (objective !== undefined) {
      center = sectorCenter(layout, objective.sector);
    }
    if (center === null) {
      const contact = model.contacts.find((row) => row.track_id === ref);
      if (contact !== undefined) {
        center = sectorCenter(layout, contact.sector);
      }
    }
    if (center === null) {
      const unit = model.units.find(
        (row) => row.unit_id === ref || `unit:${row.unit_id}` === ref,
      );
      if (unit !== undefined) {
        center = gridToPixel(layout, unit.x, unit.y);
      }
    }
    if (center === null) {
      return;
    }
    const ctx = this.ctx;
    const fade = 0.5 + 0.5 * Math.sin(now / 260);
    ctx.save();
    ctx.strokeStyle = `rgba(255,255,255,${0.55 + 0.35 * fade})`;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(center.x, center.y, layout.cell * (0.9 + 0.25 * fade), 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(center.x - layout.cell * 1.4, center.y);
    ctx.lineTo(center.x + layout.cell * 1.4, center.y);
    ctx.moveTo(center.x, center.y - layout.cell * 1.4);
    ctx.lineTo(center.x, center.y + layout.cell * 1.4);
    ctx.stroke();
    ctx.restore();
  }

  // ---------- L0 지형 ----------

  private drawTerrain(map: MapPayload, layout: GridLayout): void {
    const ctx = this.ctx;
    const terrain = map.terrain;
    const maxElevation = Math.max(1, terrain.max_elevation);
    for (let y = 0; y < terrain.height; y += 1) {
      for (let x = 0; x < terrain.width; x += 1) {
        const cell = terrain.cells[y * terrain.width + x];
        if (cell === undefined) {
          continue;
        }
        const px = layout.offsetX + x * layout.cell;
        const py = layout.offsetY + y * layout.cell;
        if (!cell.passable) {
          ctx.fillStyle = COLOR.sea;
          ctx.fillRect(px, py, layout.cell + 0.5, layout.cell + 0.5);
          continue;
        }
        ctx.fillStyle = BAND_FILL[cell.band] ?? COLOR.valley;
        ctx.fillRect(px, py, layout.cell + 0.5, layout.cell + 0.5);
        if (cell.elevation > 0) {
          ctx.fillStyle = `rgba(255,236,200,${0.03 + (cell.elevation / maxElevation) * 0.09})`;
          ctx.fillRect(px, py, layout.cell + 0.5, layout.cell + 0.5);
        }
        if (cell.road) {
          ctx.fillStyle = COLOR.road;
          ctx.globalAlpha = 0.5;
          ctx.fillRect(px, py + layout.cell * 0.32, layout.cell + 0.5, layout.cell * 0.36);
          ctx.globalAlpha = 1;
        }
      }
    }
    // 등고선: 높이가 다른 이웃과의 경계에만 얇게 긋는다.
    ctx.strokeStyle = 'rgba(255,236,200,0.10)';
    ctx.lineWidth = 1;
    for (let y = 0; y < terrain.height; y += 1) {
      for (let x = 0; x < terrain.width; x += 1) {
        const cell = terrain.cells[y * terrain.width + x];
        if (cell === undefined) {
          continue;
        }
        const px = layout.offsetX + x * layout.cell;
        const py = layout.offsetY + y * layout.cell;
        const right = terrain.cells[y * terrain.width + x + 1];
        const down = terrain.cells[(y + 1) * terrain.width + x];
        if (right !== undefined && right.elevation !== cell.elevation) {
          ctx.beginPath();
          ctx.moveTo(px + layout.cell, py);
          ctx.lineTo(px + layout.cell, py + layout.cell);
          ctx.stroke();
        }
        if (down !== undefined && down.elevation !== cell.elevation) {
          ctx.beginPath();
          ctx.moveTo(px, py + layout.cell);
          ctx.lineTo(px + layout.cell, py + layout.cell);
          ctx.stroke();
        }
      }
    }
    // 격자
    ctx.strokeStyle = COLOR.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = 0; x <= terrain.width; x += 1) {
      const px = layout.offsetX + x * layout.cell;
      ctx.moveTo(px, layout.offsetY);
      ctx.lineTo(px, layout.offsetY + layout.pixelHeight);
    }
    for (let y = 0; y <= terrain.height; y += 1) {
      const py = layout.offsetY + y * layout.cell;
      ctx.moveTo(layout.offsetX, py);
      ctx.lineTo(layout.offsetX + layout.pixelWidth, py);
    }
    ctx.stroke();
  }

  private drawAirspace(map: MapPayload, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const cell of map.airspace) {
      const px = layout.offsetX + cell.sector[0] * layout.cell;
      const py = layout.offsetY + cell.sector[1] * layout.cell;
      ctx.fillStyle =
        cell.control === 'OWN'
          ? 'rgba(77,163,255,0.10)'
          : cell.control === 'ENEMY'
            ? 'rgba(255,107,107,0.10)'
            : 'rgba(210,153,34,0.07)';
      ctx.fillRect(px, py, layout.cell, layout.cell);
    }
  }

  // ---------- L1 보급로 ----------

  private drawSupply(model: RenderModel, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const route of model.supply) {
      for (const segment of route.segments) {
        const a = sectorCenter(layout, segment.a);
        const b = sectorCenter(layout, segment.b);
        const status = segment.interdiction >= 800 ? COLOR.bad : segment.interdiction >= 400 ? COLOR.warn : COLOR.good;
        ctx.strokeStyle = status;
        ctx.lineWidth = Math.max(2, layout.cell * 0.16);
        ctx.globalAlpha = 0.85;
        ctx.setLineDash(route.status === 'SEVERED' ? [4, 5] : []);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
      }
      const origin = sectorCenter(layout, route.origin);
      ctx.fillStyle = route.side === 'BLUE' ? COLOR.blue : COLOR.red;
      ctx.globalAlpha = 0.5;
      ctx.beginPath();
      ctx.arc(origin.x, origin.y, Math.max(2, layout.cell * 0.14), 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    }
  }

  // ---------- L2 목표 ----------

  private drawObjectives(model: RenderModel, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const objective of model.objectives) {
      const center = sectorCenter(layout, objective.sector);
      const size = layout.cell * 0.62;
      const holder = objective.holder;
      ctx.beginPath();
      ctx.moveTo(center.x, center.y - size);
      ctx.lineTo(center.x + size, center.y);
      ctx.lineTo(center.x, center.y + size);
      ctx.lineTo(center.x - size, center.y);
      ctx.closePath();
      ctx.fillStyle =
        holder === 'BLUE'
          ? 'rgba(77,163,255,0.22)'
          : holder === 'RED'
            ? 'rgba(255,107,107,0.22)'
            : 'rgba(201,209,217,0.12)';
      ctx.fill();
      ctx.strokeStyle =
        holder === 'BLUE' ? COLOR.blue : holder === 'RED' ? COLOR.red : COLOR.muted;
      ctx.lineWidth = 2;
      ctx.stroke();
      if (objective.required_hold_ticks > 0 && objective.held_ticks > 0) {
        const progress = Math.min(1, objective.held_ticks / objective.required_hold_ticks);
        ctx.strokeStyle = COLOR.good;
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.arc(
          center.x,
          center.y,
          size * 1.25,
          -Math.PI / 2,
          -Math.PI / 2 + Math.PI * 2 * progress,
        );
        ctx.stroke();
      }
      ctx.fillStyle = '#ffffff';
      ctx.font = `700 ${Math.max(9, layout.cell * 0.34)}px system-ui, sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(objective.label, center.x, center.y + 0.5);
      ctx.font = `${Math.max(8, layout.cell * 0.22)}px system-ui, sans-serif`;
      ctx.fillStyle = COLOR.muted;
      ctx.fillText(objective.name, center.x, center.y + size * 1.9);
    }
  }

  // ---------- L4 접촉 ----------

  private drawContacts(model: RenderModel, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const contact of model.contacts) {
      const center = sectorCenter(layout, contact.sector);
      const radius = (contact.uncertainty + 0.45) * layout.cell;
      ctx.strokeStyle = 'rgba(255,176,32,0.85)';
      ctx.setLineDash([3, 3]);
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(center.x, center.y, radius, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(center.x - 4, center.y - 4);
      ctx.lineTo(center.x + 4, center.y + 4);
      ctx.moveTo(center.x + 4, center.y - 4);
      ctx.lineTo(center.x - 4, center.y + 4);
      ctx.strokeStyle = COLOR.warn;
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.fillStyle = 'rgba(255,176,32,0.9)';
      ctx.font = `${Math.max(8, layout.cell * 0.22)}px ui-monospace, monospace`;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'bottom';
      const guess = contact.kind_guess === null ? '?' : contact.kind_guess;
      ctx.fillText(
        `${contact.track_id} ${guess} ${Math.round(contact.confidence / 10)}%`,
        center.x + radius * 0.4,
        center.y - radius * 0.4,
      );
    }
  }

  private drawThreatRings(model: RenderModel, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const ring of model.threatRings) {
      const center = sectorCenter(layout, ring.sector);
      ctx.strokeStyle = ring.side === 'BLUE' ? 'rgba(77,163,255,0.35)' : 'rgba(255,107,107,0.35)';
      ctx.setLineDash([2, 6]);
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(center.x, center.y, ring.radius * layout.cell, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  // ---------- L5 항공 ----------

  private drawSorties(model: RenderModel, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const sortie of model.sorties) {
      if (sortie.state === 'LOST') {
        continue;
      }
      const center = sectorCenter(layout, sortie.sector);
      const size = Math.max(4, layout.cell * 0.2);
      ctx.fillStyle = sortie.side === 'BLUE' ? COLOR.air : '#ffb3b3';
      ctx.beginPath();
      ctx.moveTo(center.x, center.y - size);
      ctx.lineTo(center.x + size, center.y + size * 0.8);
      ctx.lineTo(center.x - size, center.y + size * 0.8);
      ctx.closePath();
      ctx.fill();
      ctx.font = `${Math.max(7, layout.cell * 0.2)}px ui-monospace, monospace`;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = COLOR.muted;
      ctx.fillText(roleLabel(sortie.role), center.x + size * 1.3, center.y);
    }
  }

  private drawJammers(model: RenderModel, layout: GridLayout): void {
    const ctx = this.ctx;
    for (const jammer of model.jammers) {
      const center = sectorCenter(layout, jammer.sector);
      ctx.strokeStyle = 'rgba(188,140,255,0.5)';
      ctx.lineWidth = 1.2;
      for (let i = 1; i <= 3; i += 1) {
        ctx.beginPath();
        ctx.arc(
          center.x,
          center.y,
          (jammer.radius * layout.cell * i) / 3.2,
          -Math.PI / 2.6,
          Math.PI / 2.6,
        );
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(
          center.x,
          center.y,
          (jammer.radius * layout.cell * i) / 3.2,
          Math.PI - Math.PI / 2.6,
          Math.PI + Math.PI / 2.6,
        );
        ctx.stroke();
      }
    }
  }

  // ---------- L3 아군 부대 ----------

  private drawUnits(model: RenderModel, layout: GridLayout, now: number): void {
    const ctx = this.ctx;
    for (const unit of model.units) {
      const center = gridToPixel(layout, unit.x, unit.y);
      const radius = Math.max(7, layout.cell * 0.34);
      if (unit.dead) {
        ctx.strokeStyle = 'rgba(248,81,73,0.85)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(center.x - radius, center.y - radius);
        ctx.lineTo(center.x + radius, center.y + radius);
        ctx.moveTo(center.x + radius, center.y - radius);
        ctx.lineTo(center.x - radius, center.y + radius);
        ctx.stroke();
        continue;
      }
      const color = unit.side === 'BLUE' ? COLOR.blue : COLOR.red;
      if (unit.waypoint !== null) {
        const waypoint = sectorCenter(layout, unit.waypoint);
        ctx.strokeStyle = `${color}66`;
        ctx.setLineDash([2, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(center.x, center.y);
        ctx.lineTo(waypoint.x, waypoint.y);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.fillStyle = 'rgba(6,12,20,0.85)';
      ctx.beginPath();
      ctx.arc(center.x, center.y, radius, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = unit.comms === 'SEVERED' ? COLOR.bad : color;
      ctx.lineWidth = unit.comms === 'SEVERED' ? 2.2 : 1.6;
      ctx.setLineDash(unit.comms === 'DEGRADED' ? [3, 2] : []);
      ctx.stroke();
      ctx.setLineDash([]);
      this.drawKindGlyph(unit.kind, center.x, center.y, radius * 0.72, color);
      if (unit.locked) {
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.4;
        ctx.setLineDash([2, 2]);
        ctx.beginPath();
        ctx.arc(center.x, center.y, radius + 3, 0, Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      const barWidth = radius * 2.1;
      const barTop = center.y + radius + 2;
      drawBar(ctx, center.x - barWidth / 2, barTop, barWidth, 3, milli(unit.strength), strengthColor(unit.strength));
      drawBar(
        ctx,
        center.x - barWidth / 2,
        barTop + 3.5,
        barWidth * 0.62,
        2,
        milli(unit.ammo),
        'rgba(201,209,217,0.8)',
      );
      if (layout.cell >= 24) {
        ctx.font = `${Math.max(8, layout.cell * 0.22)}px system-ui, sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'bottom';
        ctx.fillStyle = color;
        ctx.fillText(unit.name || unit.unit_id, center.x, center.y - radius - 2);
      }
      if (unit.control === 'HUMAN') {
        const blink = Math.floor(now / 400) % 2 === 0;
        ctx.fillStyle = blink ? '#ffffff' : 'rgba(255,255,255,0.35)';
        ctx.font = `700 ${Math.max(8, layout.cell * 0.24)}px system-ui, sans-serif`;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'top';
        ctx.fillText('H', center.x + radius + 2, center.y - radius - 2);
      }
    }
  }

  private drawKindGlyph(
    kind: UnitKind,
    x: number,
    y: number,
    r: number,
    color: string,
  ): void {
    const ctx = this.ctx;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.6;
    switch (kind) {
      case 'INFANTRY':
        ctx.beginPath();
        ctx.moveTo(x - r, y - r);
        ctx.lineTo(x + r, y + r);
        ctx.moveTo(x + r, y - r);
        ctx.lineTo(x - r, y + r);
        ctx.stroke();
        return;
      case 'ARMOR':
        ctx.beginPath();
        ctx.ellipse(x, y, r, r * 0.58, 0, 0, Math.PI * 2);
        ctx.stroke();
        return;
      case 'ARTILLERY':
        ctx.beginPath();
        ctx.arc(x, y, r * 0.42, 0, Math.PI * 2);
        ctx.fill();
        return;
      case 'RECON':
        ctx.beginPath();
        ctx.moveTo(x - r, y + r);
        ctx.lineTo(x + r, y - r);
        ctx.stroke();
        return;
      case 'SAM':
        ctx.beginPath();
        ctx.moveTo(x, y - r);
        ctx.lineTo(x + r, y + r * 0.7);
        ctx.lineTo(x - r, y + r * 0.7);
        ctx.closePath();
        ctx.stroke();
        return;
      case 'ENGINEER':
        ctx.strokeRect(x - r * 0.7, y - r * 0.7, r * 1.4, r * 1.4);
        return;
      case 'SUPPLY':
        ctx.beginPath();
        ctx.moveTo(x - r, y - r * 0.35);
        ctx.lineTo(x + r, y - r * 0.35);
        ctx.moveTo(x - r, y + r * 0.35);
        ctx.lineTo(x + r, y + r * 0.35);
        ctx.stroke();
        return;
      case 'EW':
        ctx.beginPath();
        ctx.moveTo(x - r, y + r * 0.6);
        ctx.lineTo(x - r * 0.3, y - r * 0.6);
        ctx.lineTo(x + r * 0.3, y + r * 0.6);
        ctx.lineTo(x + r, y - r * 0.6);
        ctx.stroke();
        return;
      case 'MARINE':
        ctx.beginPath();
        ctx.arc(x, y, r * 0.7, 0, Math.PI * 2);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(x, y - r);
        ctx.lineTo(x, y + r);
        ctx.moveTo(x - r * 0.4, y - r * 0.55);
        ctx.lineTo(x + r * 0.4, y - r * 0.55);
        ctx.stroke();
        return;
      default:
        ctx.strokeRect(x - r * 0.5, y - r * 0.5, r, r);
    }
  }

  // ---------- L6 효과 ----------

  private drawEffects(effects: ActiveEffect[], layout: GridLayout, now: number): void {
    const ctx = this.ctx;
    for (const effect of effects) {
      const age = (now - effect.at) / EFFECT_TTL_MS;
      if (age < 0 || age > 1) {
        continue;
      }
      const event = effect.event;
      if (event.sector === null) {
        continue;
      }
      const center = sectorCenter(layout, event.sector);
      const fade = 1 - age;
      switch (event.kind) {
        case 'ENGAGEMENT': {
          if (event.summary.startsWith('artillery')) {
            ctx.strokeStyle = `rgba(255,170,60,${0.7 * fade})`;
            ctx.lineWidth = 2;
            for (let i = 0; i < 3; i += 1) {
              const radius = layout.cell * (0.2 + age * (0.55 + i * 0.3));
              ctx.beginPath();
              ctx.arc(center.x, center.y, radius, 0, Math.PI * 2);
              ctx.stroke();
            }
          } else {
            drawBurst(
              ctx,
              center.x,
              center.y,
              layout.cell * (0.25 + age * 0.5),
              `rgba(255,214,102,${fade})`,
            );
          }
          break;
        }
        case 'COMMS_SEVERED': {
          if (event.summary === 'jamming mission') {
            ctx.strokeStyle = `rgba(188,140,255,${0.85 * fade})`;
            ctx.lineWidth = 2;
            for (let i = 1; i <= 3; i += 1) {
              const radius = layout.cell * 0.2 * i * (0.6 + age);
              ctx.beginPath();
              ctx.arc(center.x, center.y, radius, -Math.PI / 2.4, Math.PI / 2.4);
              ctx.stroke();
              ctx.beginPath();
              ctx.arc(center.x, center.y, radius, Math.PI - Math.PI / 2.4, Math.PI + Math.PI / 2.4);
              ctx.stroke();
            }
          } else {
            this.linkPulse(center, layout.cell * 0.4, `rgba(248,81,73,${0.9 * fade})`, true);
          }
          break;
        }
        case 'COMMS_RESTORED': {
          this.linkPulse(center, layout.cell * 0.4, `rgba(63,185,80,${0.9 * fade})`, false);
          break;
        }
        case 'MSR_INTERDICTED': {
          ctx.strokeStyle = `rgba(248,81,73,${0.85 * fade})`;
          ctx.lineWidth = 2.4;
          const size = layout.cell * 0.35;
          ctx.beginPath();
          ctx.moveTo(center.x - size, center.y - size);
          ctx.lineTo(center.x + size, center.y + size);
          ctx.moveTo(center.x + size, center.y - size);
          ctx.lineTo(center.x - size, center.y + size);
          ctx.stroke();
          break;
        }
        case 'MSR_RESTORED': {
          ctx.strokeStyle = `rgba(63,185,80,${0.85 * fade})`;
          ctx.lineWidth = 2.4;
          ctx.beginPath();
          ctx.moveTo(center.x - layout.cell * 0.3, center.y);
          ctx.lineTo(center.x, center.y + layout.cell * 0.25);
          ctx.lineTo(center.x + layout.cell * 0.35, center.y - layout.cell * 0.3);
          ctx.stroke();
          break;
        }
        case 'AIR_CONTACT': {
          ctx.strokeStyle = `rgba(165,214,255,${0.95 * fade})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(center.x - layout.cell * (0.3 + age * 1.4), center.y);
          ctx.lineTo(center.x, center.y - layout.cell * 0.18);
          ctx.lineTo(center.x + layout.cell * (0.3 + age * 1.4), center.y);
          ctx.stroke();
          break;
        }
        case 'SORTIE_LOST': {
          drawBurst(
            ctx,
            center.x,
            center.y,
            layout.cell * (0.4 + age * 0.9),
            `rgba(255,107,107,${fade})`,
          );
          break;
        }
        case 'LOSS': {
          drawBurst(
            ctx,
            center.x,
            center.y,
            layout.cell * (0.3 + age * 0.7),
            `rgba(230,230,230,${0.8 * fade})`,
          );
          break;
        }
        case 'CONTACT': {
          ctx.strokeStyle = `rgba(255,255,255,${0.7 * fade})`;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.arc(center.x, center.y, layout.cell * (0.2 + age * 0.6), 0, Math.PI * 2);
          ctx.stroke();
          break;
        }
        case 'OBJECTIVE_CHANGED': {
          ctx.strokeStyle = `rgba(255,255,255,${0.9 * fade})`;
          ctx.lineWidth = 2;
          const size = layout.cell * (0.45 + age * 0.6);
          ctx.beginPath();
          ctx.moveTo(center.x, center.y - size);
          ctx.lineTo(center.x + size, center.y);
          ctx.lineTo(center.x, center.y + size);
          ctx.lineTo(center.x - size, center.y);
          ctx.closePath();
          ctx.stroke();
          break;
        }
        case 'HUMAN_OVERRIDE': {
          ctx.strokeStyle = `rgba(121,230,214,${0.9 * fade})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(center.x, center.y, layout.cell * (0.35 + age * 0.5), 0, Math.PI * 2);
          ctx.stroke();
          break;
        }
        case 'PHASE_CHANGED': {
          ctx.strokeStyle = `rgba(255,255,255,${0.5 * fade})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(layout.offsetX, center.y);
          ctx.lineTo(layout.offsetX + layout.pixelWidth, center.y);
          ctx.stroke();
          break;
        }
        default:
          break;
      }
    }
  }

  private linkPulse(
    center: { x: number; y: number },
    size: number,
    color: string,
    severed: boolean,
  ): void {
    const ctx = this.ctx;
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(center.x - size, center.y - size * 0.5);
    ctx.lineTo(center.x + size, center.y + size * 0.5);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(center.x, center.y, size * 1.6, 0, Math.PI * 2);
    ctx.stroke();
    if (severed) {
      ctx.beginPath();
      ctx.moveTo(center.x - size * 0.3, center.y - size * 0.6);
      ctx.lineTo(center.x + size * 0.3, center.y + size * 0.6);
      ctx.stroke();
    }
  }

  // ---------- 입력 프리뷰 ----------

  private drawPreview(model: RenderModel, layout: GridLayout, options: RenderOptions): void {
    const ctx = this.ctx;
    if (model.hovered !== null) {
      const px = layout.offsetX + model.hovered[0] * layout.cell;
      const py = layout.offsetY + model.hovered[1] * layout.cell;
      ctx.strokeStyle = 'rgba(255,255,255,0.45)';
      ctx.lineWidth = 1;
      ctx.strokeRect(px, py, layout.cell, layout.cell);
    }
    const selected = model.units.find((unit) => unit.unit_id === model.selectedUnitId);
    const target = options.previewTarget;
    if (selected === undefined || target === null) {
      return;
    }
    const from = gridToPixel(layout, selected.x, selected.y);
    const to = sectorCenter(layout, target);
    ctx.strokeStyle = commandColor(options.commandMode);
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(to.x, to.y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.arc(to.x, to.y, layout.cell * 0.3, 0, Math.PI * 2);
    ctx.stroke();
  }
}

function drawBar(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  ratio: number,
  color: string,
): void {
  ctx.fillStyle = 'rgba(0,0,0,0.55)';
  ctx.fillRect(x, y, width, height);
  ctx.fillStyle = color;
  ctx.fillRect(x, y, width * ratio, height);
}

function strengthColor(strength: number): string {
  if (strength >= 600) {
    return COLOR.good;
  }
  if (strength >= 300) {
    return COLOR.warn;
  }
  return COLOR.bad;
}

function drawBurst(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  radius: number,
  color: string,
): void {
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  for (let i = 0; i < 6; i += 1) {
    const angle = (Math.PI / 3) * i;
    ctx.beginPath();
    ctx.moveTo(x + Math.cos(angle) * radius * 0.4, y + Math.sin(angle) * radius * 0.4);
    ctx.lineTo(x + Math.cos(angle) * radius, y + Math.sin(angle) * radius);
    ctx.stroke();
  }
}

function commandColor(mode: string | null): string {
  switch (mode) {
    case 'attack':
    case 'support_fire':
    case 'jam':
      return 'rgba(255,107,107,0.85)';
    case 'defend':
      return 'rgba(63,185,80,0.85)';
    case 'resupply':
      return 'rgba(210,153,34,0.85)';
    default:
      return 'rgba(255,255,255,0.75)';
  }
}

function roleLabel(role: SortieRole): string {
  return role;
}

export function unitColor(side: Side): string {
  return side === 'BLUE' ? COLOR.blue : COLOR.red;
}
