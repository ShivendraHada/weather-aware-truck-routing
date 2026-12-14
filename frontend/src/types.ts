export interface Place { label: string; lat: number; lon: number }

export interface TripInput {
  origin: Place;
  destination: Place;
  departure: string; // ISO UTC
  load_weight_lb: number;
  interval_miles: 10 | 25 | 50;
  include_breaks: boolean; // add required rest breaks (hours-of-service) to ETAs
  use_gusts: boolean; // rate wind by gusts instead of sustained speed
}

export interface Checkpoint {
  index: number; distance_mi: number; lat: number; lon: number; eta: string;
  wind_mph: number; rain_in_hr: number; snow_in_hr: number;
  wind_level: number; rain_level: number; snow_level: number; level: number;
  reasons: string[]; segment_miles: number;
}

export interface Segment { level: number; start_mi: number; end_mi: number; path: [number, number][] }

export interface Route {
  id: string; label: string; via: string; color: string;
  distance_mi: number; duration_s: number; driving_s: number; departure: string; arrival: string;
  path: [number, number][]; segments: Segment[];
  miles_by_level: Record<"low" | "moderate" | "high" | "severe" | "no_travel", number>;
  avg_risk: number; max_level: number; worst_checkpoint: number; blocked: boolean;
  forecast_clamped: boolean; checkpoints: Checkpoint[];
  is_fastest: boolean; is_shortest: boolean; rank: number; recommended: boolean;
}

export interface PlanResponse {
  routes: Route[];
  recommended_route_id: string;
  recommendation: { route_id: string; reason: string; criteria: string[]; ranking: string[] };
  checkpoint_interval_mi: number;
  options: { hos: boolean; use_gusts: boolean };
  warnings: string[];
  weather_source: string;
  generated_at: string;
}

export interface HeatPoint {
  lat: number; lon: number;
  wind_mph: number[]; rain_in_hr: number[]; snow_in_hr: number[]; level: number[];
}
export interface HeatmapResponse { start: string; hours: number; spacing_mi: number; points: HeatPoint[] }
