/**
 * 격자 ↔ 화면 좌표. sector는 정수 격자이고 화면 좌표는 픽셀이다 — 둘을 섞지 않는다.
 * 여기 있는 것은 배치·히트테스트·표기 형식뿐이고 규칙 계산은 없다.
 */

import type { SectorTuple } from './protocol';

export interface Grid {
  width: number;
  height: number;
}

export interface GridLayout {
  /** 한 sector의 픽셀 크기. */
  cell: number;
  /** 격자 왼쪽 위 모서리의 캔버스 좌표. */
  offsetX: number;
  offsetY: number;
  pixelWidth: number;
  pixelHeight: number;
}

export const PADDING_PX = 8;

export function layoutFor(canvasWidth: number, canvasHeight: number, grid: Grid): GridLayout {
  const usableWidth = Math.max(1, canvasWidth - PADDING_PX * 2);
  const usableHeight = Math.max(1, canvasHeight - PADDING_PX * 2);
  const cell = Math.max(1, Math.min(usableWidth / grid.width, usableHeight / grid.height));
  const pixelWidth = cell * grid.width;
  const pixelHeight = cell * grid.height;
  return {
    cell,
    offsetX: (canvasWidth - pixelWidth) / 2,
    offsetY: (canvasHeight - pixelHeight) / 2,
    pixelWidth,
    pixelHeight,
  };
}

export interface Point {
  x: number;
  y: number;
}

export function sectorCenter(layout: GridLayout, sector: SectorTuple): Point {
  return {
    x: layout.offsetX + (sector[0] + 0.5) * layout.cell,
    y: layout.offsetY + (sector[1] + 0.5) * layout.cell,
  };
}

/** 격자 좌표(연속값 허용)를 화면 픽셀로. 보간된 위치를 그릴 때 쓴다. */
export function gridToPixel(layout: GridLayout, x: number, y: number): Point {
  return {
    x: layout.offsetX + (x + 0.5) * layout.cell,
    y: layout.offsetY + (y + 0.5) * layout.cell,
  };
}

/** 화면 좌표 → 정수 sector. 격자 밖이면 null. */
export function pointToSector(
  layout: GridLayout,
  point: Point,
  grid: Grid,
): SectorTuple | null {
  if (
    point.x < layout.offsetX ||
    point.y < layout.offsetY ||
    point.x >= layout.offsetX + layout.pixelWidth ||
    point.y >= layout.offsetY + layout.pixelHeight
  ) {
    return null;
  }
  const x = Math.floor((point.x - layout.offsetX) / layout.cell);
  const y = Math.floor((point.y - layout.offsetY) / layout.cell);
  if (x < 0 || y < 0 || x >= grid.width || y >= grid.height) {
    return null;
  }
  return [x, y];
}

export function chebyshev(a: SectorTuple, b: SectorTuple): number {
  return Math.max(Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1]));
}

export function sameSector(a: SectorTuple | null, b: SectorTuple | null): boolean {
  return a !== null && b !== null && a[0] === b[0] && a[1] === b[1];
}

export function lerp(from: number, to: number, t: number): number {
  return from + (to - from) * t;
}

/** 천분율(0~1000)을 화면 비율(0~1)로. 서버 값은 항상 천분율이다. */
export function milli(milliValue: number): number {
  return Math.min(1, Math.max(0, milliValue / 1000));
}

/** 틱을 `mm:ss`로. 1틱 = 100 ms(기본). */
export function formatSimTime(tick: number, tickMs = 100): string {
  const totalSeconds = Math.floor((tick * tickMs) / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

export function sectorLabel(sector: SectorTuple | null): string {
  return sector === null ? '—' : `${sector[0]},${sector[1]}`;
}
