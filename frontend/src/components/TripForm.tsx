import { useState } from "react";
import type { Place, TripInput } from "../types";
import PlaceInput from "./PlaceInput";

interface Props { busy: boolean; onSubmit: (t: TripInput) => void; onPlaces: (o: Place | null, d: Place | null) => void }

const pad = (n: number) => String(n).padStart(2, "0");
const localInput = (d: Date) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

export default function TripForm({ busy, onSubmit, onPlaces }: Props) {
  const [origin, setOrigin] = useState<Place | null>(null);
  const [dest, setDest] = useState<Place | null>(null);
  const [departure, setDeparture] = useState(() => localInput(new Date(Date.now() + 3600_000)));
  const [load, setLoad] = useState("35000");
  const [interval, setIntervalMi] = useState<10 | 25 | 50>(25);
  const [breaks, setBreaks] = useState(false);
  const [gusts, setGusts] = useState(false);
  const [error, setError] = useState("");

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!origin || !dest) return setError("Pick origin and destination from the suggestions (or enter lat,lon).");
    const lb = Number(load);
    if (!Number.isFinite(lb) || lb < 0 || lb > 200000) return setError("Load weight must be between 0 and 200,000 lb.");
    const when = new Date(departure);
    if (Number.isNaN(when.getTime())) return setError("Enter a valid departure time.");
    setError("");
    onSubmit({ origin, destination: dest, departure: when.toISOString(), load_weight_lb: lb, interval_miles: interval, include_breaks: breaks, use_gusts: gusts });
  };

  return (
    <form className="card form" onSubmit={submit}>
      <PlaceInput label="Origin" value={origin} onChange={(p) => { setOrigin(p); onPlaces(p, dest); }} />
      <PlaceInput label="Destination" value={dest} onChange={(p) => { setDest(p); onPlaces(origin, p); }} />
      <div className="row">
        <label className="field">
          <span>Departure (your local time)</span>
          <input type="datetime-local" value={departure} onChange={(e) => setDeparture(e.target.value)} required />
        </label>
        <label className="field">
          <span>Load weight (lb)</span>
          <input type="number" min={0} max={200000} step={500} value={load} onChange={(e) => setLoad(e.target.value)} required />
        </label>
      </div>
      <div className="field">
        <span>Weather checkpoint every</span>
        <div className="seg">
          {([10, 25, 50] as const).map((m) => (
            <button type="button" key={m} className={m === interval ? "on" : ""} onClick={() => setIntervalMi(m)}>{m} mi</button>
          ))}
        </div>
      </div>
      <div className="checks">
        <label><input type="checkbox" checked={breaks} onChange={(e) => setBreaks(e.target.checked)} /> Include required rest breaks (30 min / 8 h, 10 h / 11 h driving)</label>
        <label><input type="checkbox" checked={gusts} onChange={(e) => setGusts(e.target.checked)} /> Rate wind by gusts (stricter)</label>
      </div>
      {error && <p className="err" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? "Analyzing routes…" : "Find safest route"}</button>
    </form>
  );
}
