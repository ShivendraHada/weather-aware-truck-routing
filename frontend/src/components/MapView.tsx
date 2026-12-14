import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import { RiskSurface } from "../heat";
import { fmtTime, LEVEL_COLORS, LEVELS } from "../risk";
import type { HeatmapResponse, PlanResponse, Place, Route } from "../types";

interface Props {
  plan: PlanResponse | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
  origin: Place | null;
  destination: Place | null;
  heat: HeatmapResponse | null;
  heatHour: number;
  showHeat: boolean;
  focusCheckpoint: { routeId: string; index: number; nonce: number } | null;
}

const pin = (text: string, color: string) =>
  L.divIcon({
    className: "",
    html: `<div class="pin" style="background:${color}">${text}</div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
  });

function popupHtml(route: Route, i: number): string {
  const c = route.checkpoints[i];
  const reasons = c.reasons.length ? `<ul>${c.reasons.map((r) => `<li>${r}</li>`).join("")}</ul>` : "";
  return `<div class="popup"><b>${route.label} · mile ${c.distance_mi.toFixed(0)}</b><br/>
    ETA ${fmtTime(c.eta)}<br/>
    <span class="chip" style="background:${LEVEL_COLORS[c.level]}">${LEVELS[c.level]}</span><br/>
    Wind ${c.wind_mph} mph · Rain ${c.rain_in_hr} in/hr · Snow ${c.snow_in_hr} in/hr${reasons}</div>`;
}

export default function MapView({ plan, selectedId, onSelect, origin, destination, heat, heatHour, showHeat, focusCheckpoint }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const surface = useRef<RiskSurface | null>(null);
  const markers = useRef<Map<string, L.CircleMarker>>(new Map());
  const fitted = useRef<PlanResponse | null>(null);
  const select = useRef(onSelect);
  select.current = onSelect;

  useEffect(() => {
    const m = L.map(el.current!, { preferCanvas: true, zoomControl: true }).setView([39.5, -98.35], 4);
    // openstreetmap.org tiles block shared hosting domains, so default to Esri's keyless street tiles.
    // Override with VITE_TILE_URL / VITE_TILE_ATTRIBUTION at build time (e.g. a MapTiler or Stadia key).
    const tileUrl =
      import.meta.env.VITE_TILE_URL ?? "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}";
    L.tileLayer(tileUrl, {
      attribution: import.meta.env.VITE_TILE_ATTRIBUTION ?? "Tiles &copy; Esri &mdash; Esri, HERE, Garmin, OpenStreetMap contributors",
      maxZoom: 18,
    }).addTo(m);
    map.current = m;
    layer.current = L.layerGroup().addTo(m);
    surface.current = new RiskSurface(m);
    return () => {
      surface.current?.destroy();
      m.remove();
    };
  }, []);

  // Routes, checkpoints and endpoints.
  useEffect(() => {
    const m = map.current!, group = layer.current!;
    group.clearLayers();
    markers.current.clear();
    if (origin) L.marker([origin.lat, origin.lon], { icon: pin("A", "#0f172a"), interactive: false }).addTo(group);
    if (destination) L.marker([destination.lat, destination.lon], { icon: pin("B", "#0f172a"), interactive: false }).addTo(group);
    if (!plan) return;

    const ordered = [...plan.routes].sort((a, b) => Number(a.id === selectedId) - Number(b.id === selectedId));
    for (const route of ordered) {
      const selected = route.id === selectedId;
      if (selected) {
        L.polyline(route.path, { color: "#fff", weight: 11, opacity: 0.95, interactive: false }).addTo(group);
        for (const seg of route.segments) {
          L.polyline(seg.path, { color: LEVEL_COLORS[seg.level], weight: 7, opacity: 1, lineCap: "butt" })
            .on("click", () => select.current(route.id))
            .addTo(group);
        }
      } else {
        L.polyline(route.path, { color: route.color, weight: 5, opacity: 0.6, dashArray: "2 8", lineCap: "round" })
          .bindTooltip(`${route.label} · ${route.via}`, { sticky: true })
          .on("click", () => select.current(route.id))
          .addTo(group);
      }
      for (const [i, cp] of route.checkpoints.entries()) {
        const mk = L.circleMarker([cp.lat, cp.lon], {
          radius: selected ? 6 : 3,
          color: selected ? "#0f172a" : "#fff",
          weight: selected ? 1.5 : 1,
          fillColor: LEVEL_COLORS[cp.level],
          fillOpacity: 1,
        }).addTo(group);
        if (selected) {
          mk.bindPopup(() => popupHtml(route, i));
          markers.current.set(`${route.id}:${i}`, mk);
        } else {
          mk.on("click", () => select.current(route.id));
        }
      }
    }
    if (fitted.current !== plan) {
      fitted.current = plan;
      const all = plan.routes.flatMap((r) => r.path);
      m.fitBounds(L.latLngBounds(all), { padding: [40, 40] });
    }
  }, [plan, selectedId, origin, destination]);

  useEffect(() => {
    if (heat) surface.current?.setData(heat.points, heat.spacing_mi);
    else surface.current?.setData([], 30);
  }, [heat]);
  useEffect(() => surface.current?.setHour(heatHour), [heatHour]);
  useEffect(() => surface.current?.setVisible(showHeat), [showHeat]);

  useEffect(() => {
    if (!focusCheckpoint) return;
    const mk = markers.current.get(`${focusCheckpoint.routeId}:${focusCheckpoint.index}`);
    if (mk) {
      map.current!.panTo(mk.getLatLng());
      mk.openPopup();
    }
  }, [focusCheckpoint]);

  return <div ref={el} className="map" />;
}
