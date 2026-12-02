/**
 * Placeholder for tabs whose milestone hasn't landed yet.
 */
const PLANS = {
  mix: {
    title: 'Mix',
    milestone: 'M4',
    points: [
      'Rebuild the track: replaced events plus dialogue and ambience stems.',
      'Per-event gain and crossfades.',
      'Export stems and mixdown, or mux back into the source video.',
    ],
  },
};

export default function PlaceholderTab({ tab }) {
  const p = PLANS[tab];
  if (!p) return null;
  return (
    <div className="dm-placeholder">
      <h2>{p.title} <span className="dm-badge">{p.milestone}</span></h2>
      <p className="dm-muted">Not built yet. Planned:</p>
      <ul>{p.points.map((x) => <li key={x}>{x}</li>)}</ul>
    </div>
  );
}
