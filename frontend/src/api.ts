import type { HeatmapResponse, Place, PlanResponse, TripInput } from "./types";

export class ApiError extends Error {}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(url, init);
  } catch {
    throw new ApiError("Cannot reach the server. Check your connection.");
  }
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const fieldErrors = Object.entries(body)
      .filter(([k]) => k !== "error")
      .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(" ") : JSON.stringify(v)}`);
    throw new ApiError(body.error ?? (fieldErrors.join("; ") || `Request failed (${resp.status})`));
  }
  return body as T;
}

const post = (body: TripInput, signal?: AbortSignal): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
  signal,
});

export const planTrip = (t: TripInput, signal?: AbortSignal) => request<PlanResponse>("/api/plan/", post(t, signal));
export const fetchHeatmap = (t: TripInput, signal?: AbortSignal) => request<HeatmapResponse>("/api/heatmap/", post(t, signal));
export const searchPlaces = (q: string, signal?: AbortSignal) =>
  request<{ results: Place[] }>(`/api/geocode/?q=${encodeURIComponent(q)}`, { signal }).then((r) => r.results);
