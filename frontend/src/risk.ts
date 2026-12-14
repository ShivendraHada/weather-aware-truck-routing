export const LEVELS = ["Low", "Moderate", "High", "Severe", "No Travel"] as const;
export const LEVEL_COLORS = ["#16a34a", "#eab308", "#f97316", "#dc2626", "#581c87"] as const;
export const LEVEL_KEYS = ["low", "moderate", "high", "severe", "no_travel"] as const;

export const fmtDuration = (s: number) => {
  const m = Math.round(s / 60);
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
};
export const fmtTime = (iso: string) =>
  new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
export const fmtMi = (n: number) => `${n.toLocaleString(undefined, { maximumFractionDigits: 0 })} mi`;

/** Continuous green->yellow->orange->red->purple colour for a (fractional) level 0..4. */
export function levelRgb(level: number): [number, number, number] {
  const stops = LEVEL_COLORS.map((c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)) as [number, number, number]);
  const x = Math.max(0, Math.min(4, level));
  const i = Math.min(3, Math.floor(x));
  const t = x - i;
  return [0, 1, 2].map((k) => Math.round(stops[i][k] + (stops[i + 1][k] - stops[i][k]) * t)) as [number, number, number];
}
