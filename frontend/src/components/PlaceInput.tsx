import { useEffect, useRef, useState } from "react";
import { searchPlaces } from "../api";
import type { Place } from "../types";

interface Props { label: string; value: Place | null; onChange: (p: Place | null) => void }

export default function PlaceInput({ label, value, onChange }: Props) {
  const [text, setText] = useState(value?.label ?? "");
  const [options, setOptions] = useState<Place[]>([]);
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const ctl = useRef<AbortController | null>(null);

  useEffect(() => {
    if (value && text === value.label) return; // already chosen
    const q = text.trim();
    if (q.length < 3) { setOptions([]); return; }
    const t = setTimeout(() => {
      ctl.current?.abort();
      ctl.current = new AbortController();
      searchPlaces(q, ctl.current.signal)
        .then((r) => { setOptions(r); setOpen(true); setFailed(false); })
        .catch((e) => { if (e.name !== "AbortError") setFailed(true); });
    }, 350);
    return () => clearTimeout(t);
  }, [text, value]);

  return (
    <label className="field place">
      <span>{label}</span>
      <input
        value={text}
        placeholder="City, address or lat,lon"
        onChange={(e) => { setText(e.target.value); if (value) onChange(null); }}
        onFocus={() => options.length && setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        autoComplete="off"
        required
      />
      {failed && <small className="err">Place search unavailable</small>}
      {open && options.length > 0 && (
        <ul className="suggest">
          {options.map((o) => (
            <li key={`${o.lat},${o.lon},${o.label}`} onMouseDown={() => { setText(o.label); onChange(o); setOpen(false); }}>
              {o.label}
            </li>
          ))}
        </ul>
      )}
    </label>
  );
}
