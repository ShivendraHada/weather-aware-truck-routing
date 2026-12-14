import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchHeatmap, planTrip } from "./api";
import HeatControls from "./components/HeatControls";
import MapView from "./components/MapView";
import RoutePanel from "./components/RoutePanel";
import TripForm from "./components/TripForm";
import type { HeatmapResponse, Place, PlanResponse, TripInput } from "./types";

export default function App() {
  const [plan, setPlan] = useState<PlanResponse | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [places, setPlaces] = useState<[Place | null, Place | null]>([null, null]);
  const [heat, setHeat] = useState<HeatmapResponse | null>(null);
  const [heatLoading, setHeatLoading] = useState(false);
  const [heatError, setHeatError] = useState("");
  const [hour, setHour] = useState(0);
  const [showHeat, setShowHeat] = useState(true);
  const [focus, setFocus] = useState<{ routeId: string; index: number; nonce: number } | null>(null);
  const [slow, setSlow] = useState(false);
  const abort = useRef<AbortController | null>(null);

  // Free hosting sleeps when idle; tell the user why the first request is slow instead of looking broken.
  useEffect(() => {
    if (!busy) { setSlow(false); return; }
    const t = setTimeout(() => setSlow(true), 8000);
    return () => clearTimeout(t);
  }, [busy]);

  const run = useCallback(async (trip: TripInput) => {
    abort.current?.abort();
    const ctl = (abort.current = new AbortController());
    setBusy(true); setError(""); setHeat(null); setHeatError(""); setHour(0);
    setPlaces([trip.origin, trip.destination]);
    try {
      const result = await planTrip(trip, ctl.signal);
      setPlan(result);
      setSelectedId(result.recommended_route_id);
      setBusy(false);
      setHeatLoading(true);
      // Heatmap loads after the routes are on screen so the first paint is fast.
      fetchHeatmap(trip, ctl.signal)
        .then(setHeat)
        .catch((e) => e.name !== "AbortError" && setHeatError(e instanceof ApiError ? e.message : "Heatmap failed to load."))
        .finally(() => setHeatLoading(false));
    } catch (e) {
      if ((e as Error).name === "AbortError") return;
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
      setBusy(false);
    }
  }, []);

  useEffect(() => () => abort.current?.abort(), []);

  return (
    <div className="app">
      <aside className="side">
        <h1>🚛 Weather-Aware Truck Routing</h1>
        <TripForm busy={busy} onSubmit={run} onPlaces={(o, d) => setPlaces([o, d])} />
        {error && <div className="card warn" role="alert">{error}</div>}
        {busy && (
          <div className="card" role="status">
            Fetching routes and forecasts… this can take several seconds for long trips.
            {slow && <p><b>Still working.</b> If the server was idle it may be waking up (free hosting) — the first request can take up to a minute.</p>}
          </div>
        )}
        {plan && selectedId && !busy && (
          <RoutePanel plan={plan} selectedId={selectedId} onSelect={setSelectedId}
            onFocus={(routeId, index) => setFocus({ routeId, index, nonce: Date.now() })} />
        )}
        <footer>Routing: OSRM · Weather: {plan ? plan.weather_source.replace(" hourly forecast", "") : "Open-Meteo / MET Norway"} · Places: Photon/Open-Meteo. Times shown in your local time zone.</footer>
      </aside>
      <main className="mapwrap">
        <MapView plan={plan} selectedId={selectedId} onSelect={setSelectedId} origin={places[0]} destination={places[1]}
          heat={heat} heatHour={hour} showHeat={showHeat} focusCheckpoint={focus} />
        <HeatControls heat={heat} loading={heatLoading} error={heatError} hour={hour} onHour={setHour} show={showHeat} onShow={setShowHeat} />
      </main>
    </div>
  );
}
