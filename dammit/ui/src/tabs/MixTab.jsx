/**
 * MixTab — mix a match session and export it (M4).
 *
 * Pick a session and which render to use (or the original effects). Set stem
 * gains and mutes, duck the effects under dialogue, choose a loudness target
 * and a true-peak ceiling, then Export:
 * - mix.wav (24-bit) plus post-fader stems;
 * - the source video with the new track (the picture is copied, not re-encoded);
 * - optionally a copy next to the FUK generation.
 */
import { useCallback, useEffect, useState } from 'react';
import * as api from '../utils/mixApi';
import { exportKey, matchKey } from '../utils/sources';
import { formatDuration } from '../utils/helpers';
import { useLocalStorage } from '../hooks/useLocalStorage';
import { player, useAudition } from '../hooks/useAudition';
import Waveform from '../components/Waveform';
import { Play, Pause, Sparkles, Refresh } from '../components/Icons';

const TARGET_LABELS = {
  off: 'Off — no normalisation',
  streaming: '−14 LUFS — streaming / social',
  web: '−16 LUFS — web / podcast',
  ebu_r128: '−23 LUFS — EBU R128 broadcast',
  atsc_a85: '−24 LUFS — ATSC A/85 broadcast',
  match_source: 'Match the source loudness',
};

const DEFAULTS = {
  gains: { dialogue: 0, effects: 0 }, mutes: [], duck: 0, target: 'streaming', ceiling: -1,
  video: true, codec: 'aac', writeBack: false, aaf: false, edl: false,
};

function Meter({ label, m }) {
  if (!m) return null;
  return (
    <div className="dm-meter">
      <span className="dm-muted">{label}</span>
      <b className="dm-mono">{m.lufs <= -70 ? '—' : `${m.lufs.toFixed(1)} LUFS`}</b>
      <span className="dm-mono dm-muted">{m.true_peak_db <= -100 ? '' : `${m.true_peak_db.toFixed(1)} dBTP`}</span>
    </div>
  );
}

function PlayBtn({ k, t = 0 }) {
  const a = useAudition();
  const playing = a.fileId === k && a.playing;
  return (
    <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={() => (playing ? player.stop() : player.play(k, t))}>
      {playing ? <Pause size={13} /> : <Play size={13} />}
    </button>
  );
}

export default function MixTab({ mixJob, startJob, onError }) {
  const [sessions, setSessions] = useState([]);
  const [sid, setSid] = useLocalStorage('dammit_mix_session', null);
  const [render, setRender] = useState(null);          // null = latest
  const [st, setSt] = useLocalStorage('dammit_mix_settings', DEFAULTS);
  const [meters, setMeters] = useState(null);
  const [exportsList, setExports] = useState([]);
  const set = (patch) => setSt((s) => ({ ...s, ...patch }));

  const session = sessions.find((s) => s.id === sid) || null;
  const refresh = useCallback(() => {
    api.getSessions().then((d) => setSessions(d.sessions)).catch((e) => onError(e.message));
  }, [onError]);
  useEffect(() => { refresh(); }, [refresh]);

  const [full, setFull] = useState(null);
  useEffect(() => {
    if (!sid) { setFull(null); return; }
    fetch(`/api/match/sessions/${sid}`).then((r) => (r.ok ? r.json() : null)).then(setFull).catch(() => setFull(null));
    api.getExports(sid).then((d) => setExports(d.exports)).catch(() => setExports([]));
    setRender(null);
  }, [sid]);

  const renders = full?.renders || [];
  const effRender = render ?? (renders.length ? renders[renders.length - 1].n : 0);
  useEffect(() => {
    if (!sid) return;
    setMeters(null);
    api.analyze(sid, effRender).then(setMeters).catch(() => {});
  }, [sid, effRender]);

  const doneId = mixJob.job?.status === 'complete' ? mixJob.job.id : null;
  useEffect(() => {
    if (!doneId || !sid) return;
    api.getExports(sid).then((d) => setExports(d.exports));
    refresh();
  }, [doneId]); // eslint-disable-line react-hooks/exhaustive-deps

  const runExport = () => startJob(api.startExport(sid, {
    render: effRender,
    target: st.target,
    settings: {
      gains_db: st.gains, mutes: st.mutes, duck_db: Number(st.duck) || 0, ceiling_dbtp: Number(st.ceiling),
    },
    video: !!st.video && !!session?.has_video,
    video_codec: st.codec,
    write_to_source: !!st.writeBack,
    aaf: !!st.aaf && !!effRender,
    edl: !!st.edl && !!effRender,
  }));

  const stems = full?.separated ? ['dialogue', 'effects'] : ['effects'];
  const stemKey = (name) => (name === 'effects'
    ? matchKey(sid, effRender ? `render-${effRender}-fx` : 'effects')
    : matchKey(sid, 'dialogue'));
  const toggleMute = (name) => set({ mutes: st.mutes.includes(name) ? st.mutes.filter((m) => m !== name) : [...st.mutes, name] });

  return (
    <div className="dm-mix">
      <aside className="dm-mix-left">
        <div className="dm-card-header"><h4>Sessions</h4>
          <button className="dm-btn dm-btn-ghost dm-btn-icon" onClick={refresh} title="Refresh"><Refresh size={13} /></button>
        </div>
        {sessions.length === 0 && <div className="dm-muted dm-small">No match sessions yet. Analyse a clip in the Match tab first.</div>}
        {sessions.map((s) => (
          <button key={s.id} className={`dm-match-session ${sid === s.id ? 'dm-match-session--active' : ''}`} onClick={() => setSid(s.id)}>
            <span className="dm-match-source-name">{s.name}</span>
            <span className="dm-muted dm-small">
              {formatDuration(s.duration)} · {s.renders} renders · {s.exports} exports{s.has_video ? ' · video' : ''}
            </span>
          </button>
        ))}
      </aside>

      <section className="dm-mix-main">
        {!full ? (
          <div className="dm-placeholder"><h2>Mix</h2>
            <p className="dm-muted">Pick a match session. Mix its dialogue and (re-sounded) effects, set a loudness target, and export a WAV plus the original video with the new track.</p>
          </div>
        ) : (
          <>
            <div className="dm-row">
              <b>{full.source?.name}</b>
              <span className="dm-muted dm-small">{formatDuration(full.duration)}</span>
              <span className="dm-spacer" />
              <label className="dm-row dm-small"><span className="dm-muted">Effects from</span>
                <select className="dm-input dm-input-sm" value={effRender} onChange={(e) => setRender(Number(e.target.value))}>
                  <option value={0}>original (no render)</option>
                  {renders.map((r) => <option key={r.n} value={r.n}>render {r.n} — {r.placements?.length || 0} swaps{r.bed ? ' + bed' : ''}</option>)}
                </select>
              </label>
            </div>

            <div className="dm-mix-strips">
              <div className="dm-mix-strip">
                <div className="dm-row"><PlayBtn k={matchKey(sid, 'source')} /><b>Source</b><span className="dm-spacer" /><Meter label="" m={meters?.source} /></div>
                <Waveform fileId={matchKey(sid, 'source')} duration={full.duration} buckets={800} height={36} normalize />
              </div>
              {stems.map((name) => (
                <div key={name} className={`dm-mix-strip ${st.mutes.includes(name) ? 'dm-mix-strip--muted' : ''}`}>
                  <div className="dm-row">
                    <PlayBtn k={stemKey(name)} />
                    <b>{name === 'dialogue' ? 'Dialogue' : 'Effects'}</b>
                    <button className={`dm-btn dm-btn-ghost dm-small ${st.mutes.includes(name) ? 'dm-mix-mute--on' : ''}`} onClick={() => toggleMute(name)}>M</button>
                    <span className="dm-spacer" />
                    <Meter label="" m={meters?.[name]} />
                  </div>
                  <Waveform fileId={stemKey(name)} duration={full.duration} buckets={800} height={36} normalize />
                  <label className="dm-field"><span>Gain <b className="dm-mono">{(st.gains?.[name] ?? 0).toFixed(1)} dB</b></span>
                    <input type="range" min={-24} max={12} step={0.5} value={st.gains?.[name] ?? 0}
                           onChange={(e) => set({ gains: { ...st.gains, [name]: Number(e.target.value) } })} />
                  </label>
                </div>
              ))}
            </div>

            <div className="dm-mix-master">
              {full.separated && (
                <label className="dm-field"><span>Duck effects under dialogue <b className="dm-mono">{Number(st.duck) ? `${st.duck} dB` : 'off'}</b></span>
                  <input type="range" min={0} max={18} step={1} value={st.duck} onChange={(e) => set({ duck: Number(e.target.value) })} />
                </label>
              )}
              <label className="dm-field"><span>Loudness target</span>
                <select className="dm-input dm-input-sm" value={st.target} onChange={(e) => set({ target: e.target.value })}>
                  {Object.entries(TARGET_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </label>
              <label className="dm-field"><span>True-peak ceiling <b className="dm-mono">{Number(st.ceiling).toFixed(1)} dBTP</b></span>
                <input type="range" min={-6} max={0} step={0.5} value={st.ceiling} onChange={(e) => set({ ceiling: Number(e.target.value) })} />
              </label>
              <div className="dm-mix-out">
                <label className="dm-row dm-small dm-check" title={session?.has_video ? 'Copy the picture, replace the audio' : 'This source has no video'}>
                  <input type="checkbox" disabled={!session?.has_video} checked={!!st.video && !!session?.has_video} onChange={(e) => set({ video: e.target.checked })} />
                  Export video
                </label>
                <select className="dm-input dm-input-sm" value={st.codec} disabled={!session?.has_video || !st.video} onChange={(e) => set({ codec: e.target.value })}>
                  <option value="aac">MP4 · AAC 256k</option>
                  <option value="pcm">MOV · PCM 16-bit</option>
                </select>
                {full.source?.kind === 'av' && (
                  <label className="dm-row dm-small dm-check" title="Writes <name>_dammit.wav/.mp4 beside the FUK generation (never overwrites FUK's files)">
                    <input type="checkbox" checked={!!st.writeBack} onChange={(e) => set({ writeBack: e.target.checked })} />
                    Also save next to the FUK generation
                  </label>
                )}
                <label className="dm-row dm-small dm-check"
                  title={effRender ? 'edit.aaf: every clip of this render on its own track, audio embedded, at the render\'s levels (before this tab\'s mix). Opens in Pro Tools and Resolve/Fairlight.' : 'Needs a Match render'}>
                  <input type="checkbox" disabled={!effRender} checked={!!st.aaf && !!effRender} onChange={(e) => set({ aaf: e.target.checked })} />
                  AAF for Pro Tools / Resolve
                </label>
                <label className="dm-row dm-small dm-check"
                  title={effRender ? 'edit.edl: CMX 3600 cut list of the library sounds and the bed, pointing at your library files' : 'Needs a Match render'}>
                  <input type="checkbox" disabled={!effRender} checked={!!st.edl && !!effRender} onChange={(e) => set({ edl: e.target.checked })} />
                  EDL cut list
                </label>
              </div>
              <button className="dm-btn dm-btn-primary dm-gen-go" disabled={mixJob.running} onClick={runExport}>
                <Sparkles size={14} /> {mixJob.running ? (mixJob.job?.phase || 'exporting…') : 'Export'}
              </button>
              {mixJob.job?.status === 'failed' && <div className="dm-error-box dm-small">{mixJob.job.error}</div>}
            </div>
          </>
        )}
      </section>

      <aside className="dm-mix-right">
        <div className="dm-card-header"><h4>Exports</h4><span className="dm-muted dm-small">{exportsList.length}</span></div>
        {exportsList.length === 0 && <div className="dm-muted dm-small">Nothing exported yet.</div>}
        {[...exportsList].reverse().map((e) => {
          const r = e.report || {};
          const vfile = e.files.find((f) => f.startsWith('video.'));
          return (
            <div key={e.n} className="dm-mix-export">
              <div className="dm-row">
                <PlayBtn k={exportKey(sid, e.n, 'mix.wav')} />
                <b>Export {e.n}</b>
                <span className="dm-muted dm-small">{e.render ? `render ${e.render}` : 'original'}</span>
                <span className="dm-spacer" />
                <span className="dm-mono dm-small">{r.lufs} LUFS · {r.true_peak_db} dBTP</span>
              </div>
              <Waveform fileId={exportKey(sid, e.n, 'mix.wav')} duration={r.duration} buckets={600} height={30} normalize />
              <div className="dm-small dm-muted">
                {r.target_lufs != null ? `target ${r.target_lufs} LUFS` : 'no normalisation'} · {r.normalise_db >= 0 ? '+' : ''}{r.normalise_db} dB
                {r.limiter_gr_db > 0 ? ` · limiter ${r.limiter_gr_db} dB` : ''}
              </div>
              {vfile && <video className="dm-mix-video" controls preload="metadata" src={api.exportUrl(sid, e.n, vfile)} />}
              <div className="dm-row dm-small dm-mix-files">
                {e.files.map((f) => <a key={f} className="dm-link" draggable href={api.exportUrl(sid, e.n, f)} target="_blank" rel="noreferrer">{f}</a>)}
              </div>
              {e.written_to_source?.length > 0 && <div className="dm-small dm-muted">Saved beside source: {e.written_to_source.join(', ')}</div>}
            </div>
          );
        })}
      </aside>
    </div>
  );
}
