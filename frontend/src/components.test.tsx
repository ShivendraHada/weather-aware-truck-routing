// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import HeatControls from "./components/HeatControls";
import RoutePanel from "./components/RoutePanel";
import TripForm from "./components/TripForm";
import type { HeatmapResponse, PlanResponse, Route } from "./types";

afterEach(cleanup);

const cp = (index: number, level: number) => ({
  index, distance_mi: index * 25, lat: 40, lon: -100 + index, eta: "2026-12-15T10:00:00Z",
  wind_mph: 12, rain_in_hr: 0, snow_in_hr: 0, wind_level: 0, rain_level: 0, snow_level: 0, level, reasons: [], segment_miles: 25,
});
const route = (id: string, label: string, over: Partial<Route> = {}): Route => ({
  id, label, via: "I-80", color: "#2563eb", distance_mi: 300, duration_s: 18000, driving_s: 18000,
  departure: "2026-12-15T10:00:00Z", arrival: "2026-12-15T15:00:00Z", path: [[40, -100], [40, -97]], segments: [],
  miles_by_level: { low: 250, moderate: 0, high: 20, severe: 30, no_travel: 0 }, avg_risk: 0.4, max_level: 3,
  worst_checkpoint: 1, blocked: false, forecast_clamped: false, checkpoints: [cp(0, 0), cp(1, 3)],
  is_fastest: false, is_shortest: false, rank: 1, recommended: false, ...over,
});
const plan: PlanResponse = {
  routes: [route("route-1", "Route A", { rank: 2, is_fastest: true }), route("route-2", "Route B", { rank: 1, recommended: true })],
  recommended_route_id: "route-2",
  recommendation: { route_id: "route-2", reason: "Route B has the lowest Severe miles (30 mi vs 80 mi on Route A).", criteria: [], ranking: ["route-2", "route-1"] },
  checkpoint_interval_mi: 25, options: { hos: false, use_gusts: false }, warnings: ["Heads up"], weather_source: "x", generated_at: "x",
};

describe("TripForm", () => {
  it("refuses to submit without chosen places", () => {
    const onSubmit = vi.fn();
    const { container } = render(<TripForm busy={false} onSubmit={onSubmit} onPlaces={() => {}} />);
    fireEvent.change(screen.getAllByPlaceholderText(/City, address/)[0], { target: { value: "Denver" } });
    fireEvent.submit(container.querySelector("form")!); // typed text alone is not a chosen place
    expect(screen.getByRole("alert").textContent).toMatch(/Pick origin and destination/);
    expect(onSubmit).not.toHaveBeenCalled();
  });
  it("disables the button while busy", () => {
    render(<TripForm busy onSubmit={() => {}} onPlaces={() => {}} />);
    expect((screen.getByRole("button", { name: /analyzing/i }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("offers the three checkpoint spacings and the option toggles", () => {
    render(<TripForm busy={false} onSubmit={() => {}} onPlaces={() => {}} />);
    ["10 mi", "25 mi", "50 mi"].forEach((t) => expect(screen.getByText(t)).toBeTruthy());
    expect(screen.getByLabelText(/rest breaks/i)).toBeTruthy();
    expect(screen.getByLabelText(/gusts/i)).toBeTruthy();
  });
});

describe("RoutePanel", () => {
  it("shows the recommendation, its reason, warnings and ranks routes best-first", () => {
    render(<RoutePanel plan={plan} selectedId="route-2" onSelect={() => {}} onFocus={() => {}} />);
    expect(screen.getByText(/Recommended: Route B/)).toBeTruthy();
    expect(screen.getByText(/lowest Severe miles/)).toBeTruthy();
    expect(screen.getByText("Heads up")).toBeTruthy();
    const cards = screen.getAllByText(/^Route [AB]$/).map((n) => n.textContent);
    expect(cards.slice(0, 2)).toEqual(["Route B", "Route A"]);
    expect(screen.getByText("Fastest")).toBeTruthy();
  });
  it("selects a route and focuses a checkpoint on click", () => {
    const onSelect = vi.fn(), onFocus = vi.fn();
    render(<RoutePanel plan={plan} selectedId="route-2" onSelect={onSelect} onFocus={onFocus} />);
    fireEvent.click(screen.getAllByText("Route A")[0]);
    expect(onSelect).toHaveBeenCalledWith("route-1");
    fireEvent.click(screen.getAllByText("Severe")[0]);
    expect(onFocus).toHaveBeenCalledWith("route-2", 1);
  });
  it("labels No Travel routes and rest time", () => {
    const p = { ...plan, routes: [route("route-1", "Route A", { blocked: true, duration_s: 36000, driving_s: 18000 })] };
    render(<RoutePanel plan={p} selectedId="route-1" onSelect={() => {}} onFocus={() => {}} />);
    expect(screen.getByText("No Travel zone")).toBeTruthy();
    expect(screen.getByText(/incl\. 5h 00m rest/)).toBeTruthy();
  });
  it("lists No Travel, Severe and High miles separately", () => {
    const m = { low: 200, moderate: 0, high: 20, severe: 30, no_travel: 50 };
    render(<RoutePanel plan={{ ...plan, routes: [route("route-1", "Route A", { miles_by_level: m })] }} selectedId="route-1" onSelect={() => {}} onFocus={() => {}} />);
    expect(screen.getByText(/No Travel 50 mi · Severe 30 mi · High 20 mi/)).toBeTruthy();
  });
});

describe("HeatControls", () => {
  const heat: HeatmapResponse = { start: "2026-12-15T10:00:00Z", hours: 48, spacing_mi: 20, points: [] };
  it("is disabled until the heatmap has loaded", () => {
    render(<HeatControls heat={null} loading hour={0} onHour={() => {}} show onShow={() => {}} error="" />);
    expect((screen.getByLabelText("Forecast hour") as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText("Loading forecast…")).toBeTruthy();
  });
  it("drives the hour through a 0..48 slider", () => {
    const onHour = vi.fn();
    render(<HeatControls heat={heat} loading={false} hour={5} onHour={onHour} show onShow={() => {}} error="" />);
    const slider = screen.getByLabelText("Forecast hour") as HTMLInputElement;
    expect([slider.min, slider.max]).toEqual(["0", "48"]);
    fireEvent.change(slider, { target: { value: "30" } });
    expect(onHour).toHaveBeenCalledWith(30);
    expect(screen.getByText(/\+5h/)).toBeTruthy();
  });
  it("says what to do when idle instead of claiming to load", () => {
    render(<HeatControls heat={null} loading={false} hour={0} onHour={() => {}} show onShow={() => {}} error="" />);
    expect(screen.getByText("Run a trip to load the forecast")).toBeTruthy();
  });
  it("shows an error instead of the slider when the heatmap fails", () => {
    render(<HeatControls heat={null} loading={false} hour={0} onHour={() => {}} show onShow={() => {}} error="Weather service unavailable" />);
    expect(screen.getByText("Weather service unavailable")).toBeTruthy();
    expect(screen.queryByLabelText("Forecast hour")).toBeNull();
  });
});
