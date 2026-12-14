import { describe, expect, it } from "vitest";
import { fmtDuration, fmtMi, LEVEL_COLORS, levelRgb } from "./risk";

describe("levelRgb", () => {
  it("returns the exact stop colour at whole levels", () => {
    LEVEL_COLORS.forEach((hex, i) => {
      const rgb = [1, 3, 5].map((k) => parseInt(hex.slice(k, k + 2), 16));
      expect(levelRgb(i)).toEqual(rgb);
    });
  });
  it("interpolates halfway between stops and clamps out-of-range input", () => {
    const [a, b] = [levelRgb(0), levelRgb(1)];
    expect(levelRgb(0.5)).toEqual(a.map((v, i) => Math.round((v + b[i]) / 2)));
    expect(levelRgb(-3)).toEqual(levelRgb(0));
    expect(levelRgb(99)).toEqual(levelRgb(4));
  });
});

describe("formatters", () => {
  it("formats durations", () => {
    expect(fmtDuration(0)).toBe("0h 00m");
    expect(fmtDuration(3600 * 19 + 48 * 60)).toBe("19h 48m");
    expect(fmtDuration(59 * 60 + 40)).toBe("1h 00m"); // rounds to the nearest minute
  });
  it("formats miles", () => {
    expect(fmtMi(1086.4)).toBe("1,086 mi");
  });
});
