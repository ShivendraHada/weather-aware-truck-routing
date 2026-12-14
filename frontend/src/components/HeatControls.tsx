import { useEffect, useState } from "react";
import { LEVEL_COLORS, LEVELS } from "../risk";
import type { HeatmapResponse } from "../types";

interface Props {
  heat: HeatmapResponse | null;
  loading: boolean;
  error: string;
  hour: number;
  onHour: (h: number) => void;
  show: boolean;
  onShow: (s: boolean) => void;
}

export default function HeatControls({ heat, loading, error, hour, onHour, show, onShow }: Props) {
  const [playing, setPlaying] = useState(false);
  const max = heat?.hours ?? 48;

  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => onHour(hour >= max ? 0 : hour + 1), 350);
    return () => clearInterval(t);
  }, [playing, hour, max, onHour]);

  const when = heat ? new Date(new Date(heat.start).getTime() + hour * 3600_000) : null;
  return (
    <div className="heatbar">
      <div className="top">
        <label className="toggle"><input type="checkbox" checked={show} onChange={(e) => onShow(e.target.checked)} /> Weather risk heatmap</label>
        <span className="legend">
          {LEVELS.map((l, i) => <span key={l}><i style={{ background: LEVEL_COLORS[i] }} />{l}</span>)}
        </span>
      </div>
      {error ? <p className="err">{error}</p> : (
        <div className="slider">
          <button type="button" disabled={!heat} onClick={() => setPlaying((p) => !p)} aria-label={playing ? "Pause" : "Play"}>{playing ? "❚❚" : "▶"}</button>
          <input type="range" min={0} max={max} value={hour} disabled={!heat} onChange={(e) => onHour(Number(e.target.value))} aria-label="Forecast hour" />
          <span className="when">
            {!heat ? (loading ? "Loading forecast…" : "Run a trip to load the forecast") : !when ? "" : `+${hour}h · ${when.toLocaleString([], { weekday: "short", hour: "numeric", month: "short", day: "numeric" })}`}
          </span>
        </div>
      )}
    </div>
  );
}
