import { describe, expect, it } from "vitest";
import { riskField } from "./heat";

const W = 40, H = 40;
const at = (f: ReturnType<typeof riskField>, x: number, y: number) => ({ w: f.sumW[y * W + x], v: f.sumWL[y * W + x] / f.sumW[y * W + x] });

describe("riskField", () => {
  it("a single sample reproduces its level at the centre and fades out", () => {
    const f = riskField([{ x: 20, y: 20, sigma: 4, level: 3 }], W, H);
    expect(at(f, 20, 20).v).toBeCloseTo(3);
    expect(at(f, 20, 20).w).toBeGreaterThan(0.9);
    expect(at(f, 20, 28).w).toBeLessThan(at(f, 20, 22).w); // coverage drops with distance
    expect(f.sumW[0]).toBe(0); // far corner untouched
  });
  it("averages overlapping samples instead of adding them", () => {
    const many = Array.from({ length: 8 }, (_, i) => ({ x: 18 + i * 0.5, y: 20, sigma: 5, level: 0 }));
    const f = riskField(many, W, H);
    expect(at(f, 20, 20).v).toBe(0); // eight Low samples never become Moderate
    const mixed = riskField([{ x: 19, y: 20, sigma: 5, level: 0 }, { x: 22, y: 20, sigma: 5, level: 4 }], W, H);
    expect(at(mixed, 20, 20).v).toBeCloseTo(2, 5); // symmetric midpoint
    expect(at(mixed, 23, 20).v).toBeGreaterThan(2);
  });
  it("skips samples entirely outside the viewport and clips edges safely", () => {
    const f = riskField([{ x: -100, y: 5, sigma: 3, level: 4 }, { x: 0, y: 0, sigma: 6, level: 2 }], W, H);
    expect(at(f, 0, 0).v).toBeCloseTo(2);
    expect(f.sumW.every((v) => Number.isFinite(v))).toBe(true);
  });
});
