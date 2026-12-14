import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, planTrip, searchPlaces } from "./api";
import type { TripInput } from "./types";

const trip: TripInput = {
  origin: { label: "A", lat: 1, lon: 2 }, destination: { label: "B", lat: 3, lon: 4 },
  departure: "2026-12-15T10:00:00Z", load_weight_lb: 30000, interval_miles: 25, include_breaks: false, use_gusts: false,
};
const respond = (status: number, body: unknown) =>
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: status < 400, status, json: async () => body }));

afterEach(() => vi.unstubAllGlobals());

describe("api", () => {
  it("posts the trip as JSON and returns the body", async () => {
    respond(200, { routes: [] });
    await expect(planTrip(trip)).resolves.toEqual({ routes: [] });
    const [url, init] = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/plan/");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toMatchObject({ include_breaks: false, interval_miles: 25 });
  });
  it("surfaces the server's error message", async () => {
    respond(422, { error: "No drivable route exists between those locations." });
    await expect(planTrip(trip)).rejects.toThrow("No drivable route");
  });
  it("turns DRF field errors into readable text", async () => {
    respond(400, { departure: ["Departure is beyond the 15-day forecast horizon."], load_weight_lb: ["Too big"] });
    await expect(planTrip(trip)).rejects.toThrow(/departure: Departure is beyond.*load_weight_lb: Too big/);
  });
  it("reports network failures as ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    await expect(planTrip(trip)).rejects.toBeInstanceOf(ApiError);
  });
  it("url-encodes place queries", async () => {
    respond(200, { results: [{ label: "x", lat: 1, lon: 2 }] });
    await searchPlaces("New York, NY");
    expect((fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0][0]).toBe("/api/geocode/?q=New%20York%2C%20NY");
  });
});
