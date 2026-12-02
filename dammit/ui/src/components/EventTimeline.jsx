/**
 * EventTimeline — a waveform with the session's events drawn over it.
 *
 * Click an event to select it. Drag across empty space to add an event there.
 * A plain click on empty space seeks playback. Boxes are coloured by decision:
 * keep (grey), swap (teal), generate (violet), mute (red).
 */
import { useRef, useState } from 'react';
import Waveform from './Waveform';
import { player } from '../hooks/useAudition';

export default function EventTimeline({ sourceKey, duration, events, selectedId, onSelect, onAdd, height = 96 }) {
  const ref = useRef(null);
  const [draft, setDraft] = useState(null);
  const tAt = (x) => {
    const r = ref.current.getBoundingClientRect();
    return Math.max(0, Math.min(duration, ((x - r.left) / r.width) * duration));
  };
  const onMouseDown = (e) => {
    if (e.button !== 0 || !duration) return;
    e.preventDefault();
    const x0 = e.clientX;
    const t0 = tAt(x0);
    let moved = false;
    const move = (ev) => {
      if (!moved && Math.abs(ev.clientX - x0) < 4) return;
      moved = true;
      setDraft([t0, tAt(ev.clientX)]);
    };
    const up = (ev) => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      setDraft(null);
      if (moved) {
        const a = Math.min(t0, tAt(ev.clientX));
        const b = Math.max(t0, tAt(ev.clientX));
        if (b - a > 0.03) onAdd?.(a, b);
      } else {
        player.seek(sourceKey, t0);
      }
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };
  const pct = (t) => `${(t / (duration || 1)) * 100}%`;
  return (
    <div className="dm-timeline" ref={ref} style={{ height }} onMouseDown={onMouseDown}>
      <Waveform fileId={sourceKey} duration={duration} buckets={1200} height={height} interactive={false} normalize />
      {events.map((ev) => {
        const mode = ev.decision?.mode || 'keep';
        return (
          <div
            key={ev.id}
            className={`dm-tl-event dm-tl-event--${mode} ${selectedId === ev.id ? 'dm-tl-event--sel' : ''}`}
            style={{ left: pct(ev.start), width: pct(Math.max(ev.end - ev.start, duration / 400)) }}
            title={`#${ev.id} ${ev.start.toFixed(2)}–${ev.end.toFixed(2)}s · ${mode}`}
            onMouseDown={(e) => e.stopPropagation()}
            onClick={(e) => { e.stopPropagation(); onSelect(ev.id); }}
          >
            <span>{ev.id}</span>
          </div>
        );
      })}
      {draft && (
        <div className="dm-tl-event dm-tl-event--draft"
             style={{ left: pct(Math.min(...draft)), width: pct(Math.abs(draft[1] - draft[0])) }} />
      )}
    </div>
  );
}
