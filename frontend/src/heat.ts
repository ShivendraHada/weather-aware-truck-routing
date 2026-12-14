import L from "leaflet";
import type { HeatPoint } from "./types";
import { levelRgb } from "./risk";

const CELL_PX = 8; // render resolution; the browser smooths the upscale
const MILES_TO_M = 1609.344;

export interface Splat { x: number; y: number; sigma: number; level: number } // grid-cell units

/**
 * Gaussian-kernel regression of risk level onto a w x h grid. Returns the summed weights and the
 * weight-times-level sums; value = sumWL / sumW, coverage = sumW. Using an average (not a sum)
 * means many Low samples can never add up to look like High.
 */
export function riskField(splats: Splat[], w: number, h: number) {
  const sumW = new Float32Array(w * h);
  const sumWL = new Float32Array(w * h);
  for (const { x: cx, y: cy, sigma, level } of splats) {
    const reach = Math.ceil(sigma * 2.5);
    if (cx + reach < 0 || cy + reach < 0 || cx - reach > w || cy - reach > h) continue;
    const inv = 1 / (2 * sigma * sigma);
    const x0 = Math.max(0, Math.floor(cx - reach)), x1 = Math.min(w - 1, Math.ceil(cx + reach));
    const y0 = Math.max(0, Math.floor(cy - reach)), y1 = Math.min(h - 1, Math.ceil(cy + reach));
    for (let y = y0; y <= y1; y++) {
      const dy = y + 0.5 - cy;
      for (let x = x0; x <= x1; x++) {
        const dx = x + 0.5 - cx;
        const wgt = Math.exp(-(dx * dx + dy * dy) * inv);
        const i = y * w + x;
        sumW[i] += wgt;
        sumWL[i] += wgt * level;
      }
    }
  }
  return { sumW, sumWL };
}

/**
 * Canvas weather-risk surface. Unlike a density heatmap, each pixel is a
 * Gaussian-kernel *average* of the risk level of nearby samples, so several
 * low-risk samples never add up to look dangerous. Fades out away from the corridor.
 * Changing the forecast hour only re-splats ~300 points, which keeps the slider smooth.
 */
export class RiskSurface {
  private canvas = document.createElement("canvas");
  private points: HeatPoint[] = [];
  private spacingMi = 30;
  private hour = 0;
  private raf = 0;
  private visible = true;

  constructor(private map: L.Map) {
    const c = this.canvas;
    // Own pane between tiles (200) and vector overlays (400) so routes/markers stay on top.
    const pane = map.createPane("riskSurface");
    pane.style.zIndex = "350";
    pane.style.pointerEvents = "none";
    c.style.cssText = "position:absolute;pointer-events:none;opacity:.8";
    pane.appendChild(c);
    map.on("move zoom moveend zoomend resize viewreset", this.schedule, this);
    this.schedule();
  }

  setData(points: HeatPoint[], spacingMi: number) {
    this.points = points;
    this.spacingMi = spacingMi;
    this.schedule();
  }

  setHour(hour: number) {
    this.hour = hour;
    this.schedule();
  }

  setVisible(v: boolean) {
    this.visible = v;
    this.canvas.style.display = v ? "block" : "none";
    this.map.getPane("riskSurface")!.style.display = v ? "" : "none";
    if (v) this.schedule();
  }

  destroy() {
    cancelAnimationFrame(this.raf);
    this.map.off("move zoom moveend zoomend resize viewreset", this.schedule, this);
    this.canvas.remove();
  }

  private schedule() {
    if (this.raf || !this.visible) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = 0;
      this.draw();
    });
  }

  private draw() {
    const size = this.map.getSize();
    const w = Math.max(1, Math.ceil(size.x / CELL_PX));
    const h = Math.max(1, Math.ceil(size.y / CELL_PX));
    const c = this.canvas;
    if (c.width !== w || c.height !== h) {
      c.width = w;
      c.height = h;
    }
    c.style.width = `${size.x}px`;
    c.style.height = `${size.y}px`;
    L.DomUtil.setPosition(c, this.map.containerPointToLayerPoint([0, 0]));
    const ctx = c.getContext("2d")!;
    const img = ctx.createImageData(w, h);
    if (!this.points.length) {
      ctx.putImageData(img, 0, 0);
      return;
    }

    const zoom = this.map.getZoom();
    const splats: Splat[] = [];
    for (const p of this.points) {
      const pt = this.map.latLngToContainerPoint([p.lat, p.lon]);
      const mpp = (40075016.686 * Math.cos((p.lat * Math.PI) / 180)) / (256 * 2 ** zoom);
      const sigma = Math.max(10, (this.spacingMi * MILES_TO_M * 0.75) / mpp) / CELL_PX; // in cells
      splats.push({ x: pt.x / CELL_PX, y: pt.y / CELL_PX, sigma, level: p.level[this.hour] ?? 0 });
    }
    const { sumW, sumWL } = riskField(splats, w, h);

    const data = img.data;
    for (let i = 0; i < sumW.length; i++) {
      const sw = sumW[i];
      if (sw < 0.02) continue;
      const [r, g, b] = levelRgb(sumWL[i] / sw);
      data[i * 4] = r;
      data[i * 4 + 1] = g;
      data[i * 4 + 2] = b;
      data[i * 4 + 3] = Math.round(255 * Math.min(1, 1 - Math.exp(-sw * 1.6)));
    }
    ctx.putImageData(img, 0, 0);
  }
}
