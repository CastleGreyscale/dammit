/**
 * RegionEditor — a waveform with time regions drawn over it.
 *
 * Drag across the waveform to add a region; drag a region's edge to resize;
 * click a region's × to remove it. A plain click (no drag) seeks playback.
 * Regions are [start, end] in seconds and are kept sorted and merged.
 * ``window`` [start, end] dims everything outside the span the model will use.
 */
import { useRef, useState } from 'react';
import Waveform from './Waveform';
import { player } from '../hooks/useAudition';

const MIN_DRAG_PX = 4;

function normalise(regions, duration) {
  const out = regions
    .map(([s, e]) => [Math.max(0, Math.min(s, e)), Math.min(duration, Math.max(s, e))])
    .filter(([s, e]) => e - s > 0.02)
    .sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const r of out) {
    const last = merged[merged.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([...r]);
  }
  return merged.map(([s, e]) => [Math.round(s * 100) / 100, Math.round(e * 100) / 100]);
}

export default function RegionEditor({ sourceKey, duration, regions, onChange, height = 72, tone = 'retake', window: win = null }) {
  const boxRef = useRef(null);
  const [draft, setDraft] = useState(null);   // [s, e] while dragging a new region

  const tAt = (clientX) => {
    const r = boxRef.current.getBoundingClientRect();
    return Math.max(0, Math.min(duration, ((clientX - r.left) / r.width) * duration));
  };

  const onMouseDown = (e) => {
    if (e.button !== 0 || !duration) return;
    e.preventDefault();
    const x0 = e.clientX;
    const t0 = tAt(x0);
    let moved = false;
    const move = (ev) => {
      if (!moved && Math.abs(ev.clientX - x0) < MIN_DRAG_PX) return;
      moved = true;
      setDraft([t0, tAt(ev.clientX)]);
    };
    const up = (ev) => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      setDraft(null);
      if (moved) onChange(normalise([...regions, [t0, tAt(ev.clientX)]], duration));
      else player.seek(sourceKey, t0);
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  const dragEdge = (idx, edge) => (e) => {
    e.preventDefault();
    e.stopPropagation();
    const move = (ev) => {
      const t = tAt(ev.clientX);
      const next = regions.map((r) => [...r]);
      next[idx][edge] = t;
      onChange(normalise(next, duration));
    };
    const up = () => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  const pct = (t) => `${(t / (duration || 1)) * 100}%`;
  const box = (s, e) => ({ left: pct(Math.min(s, e)), width: pct(Math.abs(e - s)) });

  return (
    <div className={`dm-regions dm-regions--${tone}`} ref={boxRef} style={{ height }} onMouseDown={onMouseDown}>
      <Waveform fileId={sourceKey} duration={duration} buckets={800} height={height} interactive={false} />
      {regions.map(([s, e], i) => (
        <div key={`${s}-${e}`} className="dm-region" style={box(s, e)} onMouseDown={(ev) => ev.stopPropagation()}>
          <span className="dm-region-edge dm-region-edge--l" onMouseDown={dragEdge(i, 0)} />
          <span className="dm-region-label">{s.toFixed(2)}–{e.toFixed(2)}s</span>
          <button
            className="dm-region-x"
            title="Remove region"
            onClick={(ev) => { ev.stopPropagation(); onChange(regions.filter((_, j) => j !== i)); }}
          >×</button>
          <span className="dm-region-edge dm-region-edge--r" onMouseDown={dragEdge(i, 1)} />
        </div>
      ))}
      {draft && <div className="dm-region dm-region--draft" style={box(draft[0], draft[1])} />}
      {win && (
        <>
          <div className="dm-region-outside" style={box(0, win[0])} />
          <div className="dm-region-outside" style={box(win[1], duration)} />
        </>
      )}
    </div>
  );
}
