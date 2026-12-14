import { fmtDuration, fmtMi, fmtTime, LEVEL_COLORS, LEVEL_KEYS, LEVELS } from "../risk";
import type { PlanResponse, Route } from "../types";

interface Props {
  plan: PlanResponse;
  selectedId: string;
  onSelect: (id: string) => void;
  onFocus: (routeId: string, index: number) => void;
}

function MixBar({ route }: { route: Route }) {
  const total = route.distance_mi || 1;
  return (
    <div className="mix" role="img" aria-label="Miles by risk level">
      {LEVEL_KEYS.map((k, i) =>
        route.miles_by_level[k] > 0 ? (
          <i key={k} style={{ width: `${(route.miles_by_level[k] / total) * 100}%`, background: LEVEL_COLORS[i] }} title={`${LEVELS[i]}: ${fmtMi(route.miles_by_level[k])}`} />
        ) : null,
      )}
    </div>
  );
}

export default function RoutePanel({ plan, selectedId, onSelect, onFocus }: Props) {
  const routes = [...plan.routes].sort((a, b) => a.rank - b.rank);
  const selected = plan.routes.find((r) => r.id === selectedId)!;
  return (
    <>
      <div className="card reco">
        <b>Recommended: {plan.routes.find((r) => r.recommended)?.label}</b>
        <p>{plan.recommendation.reason}</p>
        <small>Ranked by: fewest No Travel / Severe / High miles, lowest average risk, then shortest time.</small>
      </div>
      {plan.warnings.map((w) => <div key={w} className="card warn">{w}</div>)}

      {routes.map((r) => (
        <button key={r.id} className={`card route ${r.id === selectedId ? "sel" : ""}`} onClick={() => onSelect(r.id)} style={{ borderLeftColor: r.color }}>
          <div className="head">
            <b>{r.label}</b>
            {r.recommended && <span className="badge good">Recommended</span>}
            {r.is_fastest && <span className="badge">Fastest</span>}
            {r.blocked && <span className="badge bad">No Travel zone</span>}
          </div>
          <div className="via">via {r.via}</div>
          <div className="stats">
            <span>{fmtMi(r.distance_mi)}</span><span>{fmtDuration(r.duration_s)}</span>{r.duration_s - r.driving_s > 60 && <span className="rest">incl. {fmtDuration(r.duration_s - r.driving_s)} rest</span>}<span>Arrive {fmtTime(r.arrival)}</span>
          </div>
          <MixBar route={r} />
          <div className="mixlegend">
            {[["No Travel", r.miles_by_level.no_travel], ["Severe", r.miles_by_level.severe], ["High", r.miles_by_level.high]]
              .filter(([, v]) => (v as number) > 0)
              .map(([k, v]) => `${k} ${fmtMi(v as number)}`)
              .join(" · ") || "No High or worse weather"}
            {" · "}Avg risk {r.avg_risk.toFixed(2)}/4
          </div>
        </button>
      ))}

      <div className="card">
        <b>{selected.label} checkpoints</b>
        <div className="cptable">
          {selected.checkpoints.map((c) => (
            <button key={c.index} onClick={() => onFocus(selected.id, c.index)} className="cp">
              <i style={{ background: LEVEL_COLORS[c.level] }} />
              <span className="mi">mi {c.distance_mi.toFixed(0)}</span>
              <span className="eta">{fmtTime(c.eta)}</span>
              <span className="wx">{c.wind_mph.toFixed(0)} mph · {c.rain_in_hr.toFixed(2)}" rain · {c.snow_in_hr.toFixed(2)}" snow</span>
              <span className="lv">{LEVELS[c.level]}</span>
            </button>
          ))}
        </div>
      </div>
    </>
  );
}
