/**
 * Placeholder for tabs whose milestone hasn't landed yet.
 */
const PLANS = {
  match: {
    title: 'Match',
    milestone: 'M3',
    points: [
      'Load scratch audio or a FUK generation (its generated.wav sidecar).',
      'Separate dialogue / effects / ambience, then detect sound events.',
      'Match each event against the library with CLAP, window by window.',
      'Swap in the BOOM file (onset-aligned, loudness-matched), or use it to condition a diffusion variation.',
    ],
  },
  generate: {
    title: 'Generate',
    milestone: 'M2',
    points: [
      'LTX-2.5 audio-only: text to SFX / ambience.',
      'LTX-2.5 retake: regenerate a region of an existing track.',
      'ACE-Step 1.5: music, cover and repaint.',
      'Outputs can be indexed as a searchable "generated" root.',
    ],
  },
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
