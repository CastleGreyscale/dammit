/**
 * MatchTab — upgrade an AV generation's scratch audio from the library (M3).
 *
 * Left:   new analysis (FUK generations, a dropped file, or a Generate take)
 *         and earlier sessions.
 * Centre: the session. Stems and renders to A/B, the effects timeline with its
 *         events (drag to add one), the event list, and Render.
 * Right:  the selected event or the bed: its library candidates, a text
 *         re-match, and the decision (keep / swap / generate / mute) with gain,
 *         blend, prompt and strength. The bed also shows what Qwen-VL spotted
 *         in the picture (scene + short ambience queries) and can re-describe.
 *
 * Silent videos are sources too: a bed-only session, spotted from the picture.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import * as api from '../utils/matchApi';
import { matchKey } from '../utils/sources';
import { formatDuration, formatTime } from '../utils/helpers';
import { useLocalStorage } from '../hooks/useLocalStorage';
import { player, useAudition } from '../hooks/useAudition';
import Waveform from '../components/Waveform';
import EventTimeline from '../components/EventTimeline';
import { Play, Pause, Sparkles, Trash, Upload, Refresh, Search, Similar, Eye, X } from '../components/Icons';

const MODES = [
  { id: 'keep', label: 'Keep', help: 'Leave the original sound.' },
  { id: 'swap', label: 'Swap', help: 'Replace it with the chosen library sound: onset-aligned, level-matched.' },
  { id: 'generate', label: 'Generate', help: 'Swap, then let LTX-2.5 make a variation of the library sound in context.' },
  { id: 'mute', label: 'Mute', help: 'Remove the sound.' },
];

function Stem({ sid, name, label, duration }) {
  const audition = useAudition();
  const key = matchKey(sid, name);
  const playing = audition.fileId === key && audition.playing;
  return (
    <div className="dm-stem">
      <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={() => {
        // A/B: switching stems keeps the playhead where it was.
        const t = audition.fileId && audition.fileId.toString().startsWith(`m:${sid}:`) ? audition.time : 0;
        if (playing) player.stop(); else player.play(key, t);
      }}>
        {playing ? <Pause size={13} /> : <Play size={13} />}
      </button>
      <span className="dm-stem-label">{label}</span>
      <Waveform fileId={key} duration={duration} buckets={800} height={30} normalize />
    </div>
  );
}

export default function MatchTab({ matchJob, startJob, onError, incoming, onIncomingDone }) {
  const [sources, setSources] = useState({ sources: [], separator: false, describer: null });
  const [sessions, setSessions] = useState([]);
  const [sid, setSid] = useLocalStorage('dammit_match_session', null);
  const [session, setSession] = useState(null);
  const [selected, setSelected] = useState(null);       // event id, -1 = bed
  const [opts, setOpts] = useLocalStorage('dammit_match_opts', { separate: true, margin_db: 12, describe: true });
  const [query, setQuery] = useState('');
  // A clip sent from FUK ("Send to DAMMIT"): {source} when found, {error} when not.
  const [sent, setSent] = useState(null);
  useEffect(() => {
    if (!incoming) return;
    api.findSource(incoming)
      .then((s) => setSent({ source: s }))
      .catch((e) => setSent({ error: e.message }))
      .finally(() => onIncomingDone?.());
  }, [incoming]); // eslint-disable-line react-hooks/exhaustive-deps
  const [busy, setBusy] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const audition = useAudition();
  useEffect(() => { setQuery(''); }, [selected, sid]);

  const refreshLists = useCallback(() => {
    api.getSources().then(setSources).catch((e) => onError(e.message));
    api.listSessions().then((d) => setSessions(d.sessions)).catch(() => {});
  }, [onError]);
  useEffect(() => { refreshLists(); }, [refreshLists]);

  const loadSession = useCallback((id) => {
    if (!id) { setSession(null); return; }
    api.getSession(id).then(setSession).catch(() => { setSession(null); setSid(null); });
  }, [setSid]);
  useEffect(() => { loadSession(sid); }, [sid, loadSession]);

  // Jobs finishing: a new session from analysis, or a fresh render.
  const doneId = matchJob.job?.status === 'complete' ? matchJob.job.id : null;
  useEffect(() => {
    if (!doneId) return;
    const out = matchJob.job.outputs || {};
    if (out.session && matchJob.job.type === 'match-analyze') { setSid(out.session); setSelected(null); }
    else if (out.session) loadSession(out.session);
    refreshLists();
  }, [doneId]); // eslint-disable-line react-hooks/exhaustive-deps

  // describe: unset = the server's rule (silent source, or no FUK prompt); false = never.
  const runAnalyze = (source) => startJob(api.analyze({
    source, separate: opts.separate, margin_db: Number(opts.margin_db) || undefined,
    describe: opts.describe === false ? false : undefined,
  }));
  const vl = sources.describer;
  const vlTitle = vl?.available ? `${vl.model} via Ollama` : `Unavailable: ${vl?.error || 'Ollama not reachable'}`;

  const onDrop = async (e) => {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer.files?.[0];
    if (!f) return;
    try { runAnalyze(await api.upload(f)); } catch (err) { onError(err.message); }
  };

  const events = session?.events || [];
  const ev = selected === -1 ? session?.bed : events.find((x) => x.id === selected);
  const isBed = selected === -1;
  const latest = session?.renders?.[session.renders.length - 1];
  const decided = events.filter((x) => ['swap', 'generate', 'mute'].includes(x.decision?.mode)).length
    + (session?.bed?.decision?.mode === 'swap' ? 1 : 0);

  const mutate = async (fn) => {
    setBusy(true);
    try { setSession(await fn()); } catch (e) { onError(e.message); } finally { setBusy(false); }
  };
  const decide = (patch) => {
    const cur = ev.decision || { mode: 'keep' };
    const next = { ...cur, ...patch };
    if ((next.mode === 'swap' || next.mode === 'generate') && next.file_id == null && ev.candidates?.length) {
      next.file_id = ev.candidates[0].file_id;
      next.match_t = ev.candidates[0].match_t;
    }
    mutate(() => api.decide(session.id, ev.id, next));
  };
  const choose = (c) => {
    const mode = ['swap', 'generate'].includes(ev.decision?.mode) ? ev.decision.mode : 'swap';
    mutate(() => api.decide(session.id, ev.id, { ...(ev.decision || {}), mode, file_id: c.file_id, match_t: c.match_t }));
  };

  const running = matchJob.running;
  const job = matchJob.job;
  const sessionDur = session?.duration || 0;
  const evKey = session ? matchKey(session.id, 'effects') : null;

  const list = useMemo(() => events, [events]);

  return (
    <div className="dm-match">
      {/* ------------------------------------------------------------ left */}
      <aside className="dm-match-left">
        <div className="dm-card">
          <div className="dm-card-header"><h4>New match</h4>
            <button className="dm-btn dm-btn-ghost dm-btn-icon" title="Rescan sources" onClick={refreshLists}><Refresh size={13} /></button>
          </div>
          {sent && (
            <div className={`dm-match-sent ${sent.error ? 'dm-match-sent--error' : ''}`}>
              <div className="dm-match-sent-head">
                <span className="dm-small dm-muted">Sent from FUK</span>
                <button className="dm-btn dm-btn-ghost dm-btn-icon" title="Dismiss" onClick={() => setSent(null)}><X size={12} /></button>
              </div>
              {sent.error ? (
                <div className="dm-small">{sent.error}</div>
              ) : (
                <div className="dm-match-source">
                  <div className="dm-match-source-name" title={sent.source.prompt || sent.source.name}>
                    <span>{sent.source.silent && <span className="dm-chip dm-chip--free dm-match-silent">silent</span>}{sent.source.name}</span>
                    {sent.source.prompt && <span className="dm-muted dm-small">{sent.source.prompt}</span>}
                  </div>
                  <button className="dm-btn dm-btn-primary" disabled={running}
                    onClick={() => { runAnalyze({ kind: 'av', id: sent.source.id, name: sent.source.name }); setSent(null); }}>
                    Analyse
                  </button>
                </div>
              )}
            </div>
          )}
          <div
            className={`dm-gen-input ${dragOver ? 'dm-gen-input--over' : ''}`}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
            onDragLeave={() => setDragOver(false)}
            onDrop={onDrop}
          >
            <div className="dm-gen-input-empty"><Upload size={16} /><div>Drop a video or audio file to analyse it</div></div>
          </div>
          <label className="dm-row dm-small dm-check" title={sources.separator ? 'HTDemucs: vocals → dialogue, the rest → effects' : 'Demucs weights not found'}>
            <input type="checkbox" checked={opts.separate && sources.separator} disabled={!sources.separator}
                   onChange={(e) => setOpts({ ...opts, separate: e.target.checked })} />
            Separate dialogue first
          </label>
          <label className="dm-field">
            <span>Sensitivity <b className="dm-mono">{opts.margin_db} dB</b> above floor</span>
            <input type="range" min={4} max={24} step={1} value={opts.margin_db}
                   onChange={(e) => setOpts({ ...opts, margin_db: Number(e.target.value) })} />
          </label>
          <label className="dm-row dm-small dm-check" title={`Spot the bed from the picture when the clip is silent or has no FUK prompt. ${vlTitle}`}>
            <input type="checkbox" checked={opts.describe !== false && !!vl?.available} disabled={!vl?.available}
                   onChange={(e) => setOpts({ ...opts, describe: e.target.checked })} />
            Describe the shot (Qwen-VL)
          </label>
          <div className="dm-match-sources">
            {sources.sources.length === 0 && <div className="dm-muted dm-small">No AV generations found in match.source_roots.</div>}
            {sources.sources.map((s) => (
              <div key={s.id} className="dm-match-source">
                <div className="dm-match-source-name" title={s.prompt || s.name}>
                  <span>{s.silent && <span className="dm-chip dm-chip--free dm-match-silent" title="No audio track: bed only, spotted from the picture">silent</span>}{s.name}</span>
                  {s.prompt && <span className="dm-muted dm-small">{s.prompt}</span>}
                </div>
                <button className="dm-btn" disabled={running} onClick={() => runAnalyze({ kind: 'av', id: s.id, name: s.name })}>Analyse</button>
              </div>
            ))}
          </div>
        </div>
        <div className="dm-card dm-match-sessions">
          <div className="dm-card-header"><h4>Sessions</h4><span className="dm-muted dm-small">{sessions.length}</span></div>
          {sessions.map((s) => (
            <button key={s.id} className={`dm-match-session ${sid === s.id ? 'dm-match-session--active' : ''}`} onClick={() => { setSid(s.id); setSelected(null); }}>
              <span className="dm-match-source-name">{s.name}</span>
              <span className="dm-muted dm-small">{s.events} ev · {s.decided} set · {s.renders} renders</span>
            </button>
          ))}
        </div>
      </aside>

      {/* ------------------------------------------------------------ centre */}
      <section className="dm-match-main">
        {running && (
          <div className="dm-match-job">
            <span className="dm-badge dm-badge--running">{job?.type}</span>
            <span className="dm-small">{job?.phase}</span>
            <div className="dm-progress"><div className="dm-progress-fill" style={{ width: `${Math.round((job?.progress || 0) * 100)}%` }} /></div>
            <button className="dm-btn dm-btn-danger" onClick={matchJob.cancel}>Cancel</button>
          </div>
        )}
        {job?.status === 'failed' && <div className="dm-error-box dm-small">{job.error}</div>}
        {!session ? (
          <div className="dm-placeholder">
            <h2><Similar size={20} /> Match</h2>
            <p className="dm-muted">Pick a FUK generation (or drop a clip) to analyse its scratch audio. DAMMIT separates dialogue, finds the sound events and the bed, and matches each one against the library. You then keep, swap or regenerate each one, and render. A silent clip gets a bed alone, spotted from the picture.</p>
          </div>
        ) : (
          <>
            <div className="dm-row dm-match-head">
              <div className="dm-match-title">
                <b>{session.source?.name}</b>
                <span className="dm-muted dm-small">{formatDuration(session.duration)} · {session.silent ? 'silent picture · bed only' : `${events.length} events · ${session.separated ? 'separated' : 'full mix'}`}</span>
                {session.prompt && <span className="dm-muted dm-small dm-match-prompt" title={session.prompt}>“{session.prompt}”</span>}
                {session.description?.scene && (
                  <span className="dm-muted dm-small dm-match-prompt" title={`Spotted by ${session.description.model}: ${session.description.scene}`}>
                    <Eye size={11} /> {session.description.scene}
                  </span>
                )}
              </div>
              <span className="dm-spacer" />
              <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Delete session" onClick={async () => {
                await api.deleteSession(session.id); setSid(null); refreshLists();
              }}><Trash size={13} /></button>
            </div>

            <div className="dm-stems">
              <Stem sid={session.id} name="source" label="Source" duration={sessionDur} />
              {session.separated && <Stem sid={session.id} name="dialogue" label="Dialogue" duration={sessionDur} />}
              {latest && <Stem sid={session.id} name={latest.mix} label={`Render ${latest.n}`} duration={sessionDur} />}
            </div>

            <div className="dm-row dm-small dm-muted">
              <span>Effects — click an event to edit it; drag to add one</span>
              <span className="dm-spacer" />
              <span className="dm-mono">{audition.fileId === evKey ? formatTime(audition.time) : ''}</span>
            </div>
            <EventTimeline
              sourceKey={evKey}
              duration={sessionDur}
              events={events}
              selectedId={selected}
              onSelect={setSelected}
              onAdd={(a, b) => mutate(() => api.addEvent(session.id, a, b))}
            />

            <div className="dm-match-events">
              <button className={`dm-match-ev ${selected === -1 ? 'dm-match-ev--sel' : ''}`} onClick={() => setSelected(-1)}>
                <span className="dm-mono">bed</span>
                <span className="dm-mono">0.00–{sessionDur.toFixed(2)}</span>
                <span className={`dm-chip dm-match-mode--${session.bed?.decision?.mode || 'keep'}`}>{session.bed?.decision?.mode || 'keep'}</span>
                <span className="dm-match-ev-cand">{candName(session.bed)}</span>
              </button>
              {list.map((x) => (
                <button key={x.id} className={`dm-match-ev ${selected === x.id ? 'dm-match-ev--sel' : ''}`} onClick={() => setSelected(x.id)}>
                  <span className="dm-mono">#{x.id}</span>
                  <span className="dm-mono">{x.start.toFixed(2)}–{x.end.toFixed(2)}</span>
                  <span className={`dm-chip dm-match-mode--${x.decision?.mode || 'keep'}`}>{x.decision?.mode || 'keep'}</span>
                  <span className="dm-match-ev-cand">{candName(x) || <span className="dm-muted">{x.ucs?.[0]?.catid}</span>}</span>
                </button>
              ))}
            </div>

            <div className="dm-row dm-match-render">
              <button className="dm-btn dm-btn-primary" disabled={running} onClick={() => startJob(api.render(session.id))}>
                <Sparkles size={14} /> Render ({decided} change{decided === 1 ? '' : 's'})
              </button>
              {latest && (
                <span className="dm-muted dm-small">
                  Render {latest.n}: {latest.placements?.length || 0} swapped, {latest.generated?.length || 0} generated
                  {latest.bed ? ', bed swapped' : ''} · peak {latest.peak}
                </span>
              )}
              <span className="dm-spacer" />
              {latest && (
                <span className="dm-small dm-muted" title="Drag into a DAW">
                  <a className="dm-link" draggable href={`/api/match/sessions/${session.id}/audio/${latest.mix}`}>mix.wav</a>
                  {' · '}
                  <a className="dm-link" draggable href={`/api/match/sessions/${session.id}/audio/${latest.fx}`}>fx.wav</a>
                </span>
              )}
            </div>
          </>
        )}
      </section>

      {/* ------------------------------------------------------------ right */}
      <aside className="dm-match-right">
        {!ev ? (
          <div className="dm-muted dm-small">Select an event or the bed.</div>
        ) : (
          <>
            <div className="dm-row">
              <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={() => player.play(evKey, ev.start)}><Play size={13} /></button>
              <b>{isBed ? 'Bed (whole clip)' : `Event #${ev.id}`}</b>
              <span className="dm-muted dm-small dm-mono">{ev.start.toFixed(2)}–{ev.end.toFixed(2)}s</span>
              <span className="dm-spacer" />
              {!isBed && (
                <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Delete event" onClick={() => {
                  mutate(() => api.deleteEvent(session.id, ev.id)); setSelected(null);
                }}><Trash size={13} /></button>
              )}
            </div>
            {ev.ucs?.length > 0 && (
              <div className="dm-row dm-match-ucs">
                {ev.ucs.map((u) => (
                  <button key={u.catid} className="dm-chip dm-chip--btn" title={`${u.category} › ${u.subcategory} (${u.score})`}
                          onClick={() => mutate(() => api.rematch(session.id, ev.id, { filters: { catids: [u.catid] } }))}>
                    {u.catid}
                  </button>
                ))}
              </div>
            )}

            <div className="dm-segmented">
              {MODES.filter((m) => !isBed || m.id === 'keep' || m.id === 'swap').map((m) => (
                <button key={m.id} title={m.help} disabled={busy}
                        className={`dm-seg ${(ev.decision?.mode || 'keep') === m.id ? 'dm-seg--active' : ''}`}
                        onClick={() => decide({ mode: m.id })}>{m.label}</button>
              ))}
            </div>

            {['swap', 'generate'].includes(ev.decision?.mode) && (
              <div className="dm-match-params" key={`${session.id}:${ev.id}`}>
                <label className="dm-field"><span>Gain <b className="dm-mono">{Number(ev.decision.gain_db || 0).toFixed(1)} dB</b> (on top of auto level)</span>
                  <input type="range" min={-18} max={18} step={0.5} defaultValue={ev.decision.gain_db || 0}
                         onMouseUp={(e) => decide({ gain_db: Number(e.target.value) })} />
                </label>
                <label className="dm-row dm-small">
                  <span className="dm-muted">Blend</span>
                  <select className="dm-input dm-input-sm" value={ev.decision.blend || 'replace'} onChange={(e) => decide({ blend: e.target.value })}>
                    <option value="replace">replace original</option>
                    <option value="layer">layer over original</option>
                  </select>
                </label>
                {ev.decision.mode === 'generate' && (
                  <>
                    <label className="dm-field"><span>Prompt (empty = from the library sound's description)</span>
                      <input className="dm-input dm-input-sm" defaultValue={ev.decision.prompt || ''} placeholder={candDesc(ev)}
                             onBlur={(e) => decide({ prompt: e.target.value || null })} />
                    </label>
                    <label className="dm-field"><span>Strength <b className="dm-mono">{Number(ev.decision.strength || 0.45).toFixed(2)}</b></span>
                      <input type="range" min={0.1} max={0.9} step={0.05} defaultValue={ev.decision.strength || 0.45}
                             onMouseUp={(e) => decide({ strength: Number(e.target.value) })} />
                    </label>
                  </>
                )}
              </div>
            )}

            {isBed && (
              <div className="dm-match-spotted">
                <div className="dm-row dm-small">
                  <span className="dm-muted">{session.description ? 'Spotted from the picture' : 'Not described yet'}</span>
                  <span className="dm-spacer" />
                  <button className="dm-btn dm-btn-xs" disabled={running || !vl?.available} title={vlTitle}
                          onClick={() => startJob(api.describe(session.id))}>
                    <Eye size={12} /> {session.description ? 'Re-describe' : 'Describe shot'}
                  </button>
                </div>
                {session.description?.bed?.length > 0 && (
                  <div className="dm-row dm-match-ucs">
                    {session.description.bed.map((q) => (
                      <button key={q} className="dm-chip dm-chip--btn" title={`Search the library for “${q}”`}
                              onClick={() => mutate(() => api.rematch(session.id, -1, { text: q }))}>{q}</button>
                    ))}
                  </div>
                )}
              </div>
            )}

            <form className="dm-row dm-match-rematch" onSubmit={(e) => {
              e.preventDefault();
              mutate(() => api.rematch(session.id, ev.id, { text: query.trim() || null }));
            }}>
              <input className="dm-input dm-input-sm" placeholder={isBed ? (session.prompt ? 'Describe the bed…' : 'e.g. rain on a city street at night') : 'Describe it, e.g. footsteps wet'}
                     value={query} onChange={(e) => setQuery(e.target.value)} />
              <button className="dm-btn" disabled={busy || (session.silent && !query.trim())} title={query.trim() ? 'Match by description (re-ranked by sound)' : session.silent ? 'Silent source: describe the bed to search' : 'Match by sound again'}>
                {query.trim() ? <Search size={13} /> : <Similar size={13} />}
              </button>
            </form>
            {ev.query && <div className="dm-small dm-muted">Matched by text: “{ev.query}”</div>}

            <div className="dm-match-cands">
              {(ev.candidates || []).map((c) => {
                const chosen = ev.decision?.file_id === c.file_id;
                const playing = audition.fileId === c.file_id && audition.playing;
                return (
                  <div key={c.file_id} className={`dm-match-cand ${chosen ? 'dm-match-cand--chosen' : ''}`} onClick={() => choose(c)}>
                    <div className="dm-row">
                      <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={(e) => { e.stopPropagation(); player.toggle(c.file_id, c.match_t || 0); }}>
                        {playing ? <Pause size={12} /> : <Play size={12} />}
                      </button>
                      <span className="dm-match-cand-name" title={c.filename}>{c.fx_name || c.filename}</span>
                      {c.via && c.via !== 'audio' && <span className="dm-chip dm-chip--free" title={c.spotted ? `Spotted: “${c.spotted}”` : undefined}>{c.via}</span>}
                      <span className="dm-muted dm-small dm-mono">{c.ucs_catid}</span>
                    </div>
                    <Waveform fileId={c.file_id} duration={c.duration} buckets={300} height={22} matchT={c.match_t} normalize />
                    <div className="dm-small dm-muted dm-match-cand-desc" title={c.description}>{c.description}</div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </aside>
    </div>
  );
}

function candName(ev) {
  const d = ev?.decision;
  if (!d || !['swap', 'generate'].includes(d.mode)) return '';
  const c = (ev.candidates || []).find((x) => x.file_id === d.file_id);
  return c ? (c.fx_name || c.filename) : `file ${d.file_id}`;
}

function candDesc(ev) {
  const c = (ev.candidates || []).find((x) => x.file_id === ev.decision?.file_id);
  return (c?.description || '').split('. ')[0];
}
