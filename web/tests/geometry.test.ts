import { describe, expect, it } from 'vitest';

import {
  chebyshev,
  formatSimTime,
  gridToPixel,
  layoutFor,
  milli,
  pointToSector,
  sectorCenter,
  sectorLabel,
} from '../src/geometry';

const GRID = { width: 32, height: 20 };

describe('layoutFor', () => {
  it('keeps the 32x20 grid inside the canvas and centers it', () => {
    const layout = layoutFor(800, 500, GRID);
    expect(layout.cell * GRID.width).toBeLessThanOrEqual(800);
    expect(layout.cell * GRID.height).toBeLessThanOrEqual(500);
    expect(layout.offsetX + layout.pixelWidth / 2).toBeCloseTo(400, 5);
    expect(layout.offsetY + layout.pixelHeight / 2).toBeCloseTo(250, 5);
  });

  it('uses the limiting axis', () => {
    const wide = layoutFor(1600, 500, GRID);
    const tall = layoutFor(500, 1000, GRID);
    expect(wide.cell).toBeCloseTo((500 - 16) / 20, 5);
    expect(tall.cell).toBeCloseTo((500 - 16) / 32, 5);
  });
});

describe('sector ↔ pixel', () => {
  it('maps a sector center back to the same sector', () => {
    const layout = layoutFor(800, 500, GRID);
    for (const sector of [
      [0, 0],
      [4, 8],
      [31, 19],
    ] as [number, number][]) {
      const center = sectorCenter(layout, sector);
      expect(pointToSector(layout, center, GRID)).toEqual(sector);
    }
  });

  it('returns null outside the grid', () => {
    const layout = layoutFor(800, 500, GRID);
    expect(pointToSector(layout, { x: 0, y: 0 }, GRID)).toBeNull();
    expect(
      pointToSector(
        layout,
        { x: layout.offsetX + layout.pixelWidth + 1, y: layout.offsetY + 1 },
        GRID,
      ),
    ).toBeNull();
  });

  it('accepts fractional unit positions for interpolation', () => {
    const layout = layoutFor(800, 500, GRID);
    const a = sectorCenter(layout, [4, 8]);
    const b = gridToPixel(layout, 4.5, 8);
    expect(b.x - a.x).toBeCloseTo(layout.cell * 0.5, 6);
  });
});

describe('helpers', () => {
  it('measures distance with chebyshev', () => {
    expect(chebyshev([4, 8], [6, 8])).toBe(2);
    expect(chebyshev([4, 8], [5, 11])).toBe(3);
  });

  it('formats tile time as mm:ss', () => {
    expect(formatSimTime(0)).toBe('00:00');
    expect(formatSimTime(1234)).toBe('02:03');
    expect(formatSimTime(27_000)).toBe('45:00');
  });

  it('converts thousandths to a ratio', () => {
    expect(milli(0)).toBe(0);
    expect(milli(500)).toBe(0.5);
    expect(milli(1500)).toBe(1);
  });

  it('labels sectors', () => {
    expect(sectorLabel([4, 8])).toBe('4,8');
    expect(sectorLabel(null)).toBe('—');
  });
});
