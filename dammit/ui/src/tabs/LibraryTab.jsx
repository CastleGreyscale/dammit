/**
 * LibraryTab — browse and search the sound library.
 *
 * Search modes: Hybrid (default), Metadata, Sound (CLAP). Results are files;
 * semantic matches carry match_t, the start of the best-matching window,
 * which is where audition starts and where the amber marker sits.
 *
 * Keys (when not typing): ↑/↓ select, Space play/pause, Enter play from match.
 * Drop an audio file on the results to search by example. Drag a result out
 * to a DAW or the desktop (Chromium browsers) to use the original file.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as lib from '../utils/libraryApi';
import { CHANNEL_FILTERS, SEARCH_MODES } from '../utils/constants';
import { displayName, formatChannels, formatDuration, formatSr } from '../utils/helpers';
import { useLocalStorage } from '../hooks/useLocalStorage';
import { player, useAudition } from '../hooks/useAudition';
import IndexStatusCard from '../components/IndexStatusCard';
import UcsTree from '../components/UcsTree';
import FileDetail from '../components/FileDetail';
import VirtualList from '../components/VirtualList';
import Waveform from '../components/Waveform';
import { Play, Pause, Search, X, Upload, Offline, Similar } from '../components/Icons';

const ROW_H = 58;

const DEFAULT_SETTINGS = {
  mode: 'hybrid',
  channels: '',
  minDuration: '',
  maxDuration: '',
  onlineOnly: false,
  autoplay: true,
  limit: 300,
};

export default function LibraryTab({ status, refreshStatus, indexJob, startIndexJob, onSendToGenerate }) {
  const [settings, setSettings] = useLocalStorage('dammit_library_settings', DEFAULT_SETTINGS);
  const [text, setText] = useState('');
  const [category, setCategory] = useState(null);       // {kind, value, label}
  const [query, setQuery] = useState({ kind: 'text' }); // text | similar | audio
  const [results, setResults] = useState([]);
  const [meta, setMeta] = useState({ mode: null, notes: [], suggestions: [] });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [sel, setSel] = useState(-1);
  const [tree, setTree] = useState([]);
  const [dragOver, setDragOver] = useState(false);
  const listRef = useRef(null);
  const inputRef = useRef(null);
  const reqSeq = useRef(0);
  const audition = useAudition();

  const semanticReady = (status?.stats?.embedded || 0) > 0;
  const set = (patch) => setSettings((s) => ({ ...s, ...patch }));

  const filters = useMemo(() => {
    const f = {};
    if (category?.kind === 'catid') f.catids = [category.value];
    if (category?.kind === 'category') f.category = category.value;
    if (settings.channels) f.channels = settings.channels;
    if (settings.minDuration !== '' && !isNaN(+settings.minDuration)) f.min_duration = +settings.minDuration;
    if (settings.maxDuration !== '' && !isNaN(+settings.maxDuration)) f.max_duration = +settings.maxDuration;
    if (settings.onlineOnly) f.online_only = true;
    return f;
  }, [category, settings.channels, settings.minDuration, settings.maxDuration, settings.onlineOnly]);

  // ------------------------------------------------------------------ search
  const run = useCallback(async (q, f) => {
    const seq = ++reqSeq.current;
    setLoading(true);
    setError(null);
    try {
      let res;
      if (q.kind === 'similar') res = await lib.similar(q.file.id, f, settings.limit);
      else if (q.kind === 'audio') res = await lib.searchByAudio(q.file, f, settings.limit);
      else res = await lib.search(q.text || '', settings.mode, f, settings.limit);
      if (seq !== reqSeq.current) return;
      setResults(res.results || []);
      setMeta({ mode: res.mode, notes: res.notes || [], suggestions: res.suggestions || [] });
      setSel(res.results?.length ? 0 : -1);
      listRef.current?.scrollToTop();
    } catch (e) {
      if (seq === reqSeq.current) setError(e.message);
    } finally {
      if (seq === reqSeq.current) setLoading(false);
    }
  }, [settings.mode, settings.limit]);

  // Debounced text search; immediate for everything else.
  useEffect(() => {
    if (query.kind !== 'text') { run(query, filters); return undefined; }
    const t = setTimeout(() => run({ kind: 'text', text }, filters), 250);
    return () => clearTimeout(t);
  }, [text, query, filters, run]);

  const refreshTree = useCallback(() => { lib.getUcsTree().then(setTree).catch(() => {}); }, []);
  useEffect(refreshTree, [refreshTree, status?.stats?.files]);

  // Re-run the current search when an index job finishes.
  const lastJobDone = useRef(null);
  useEffect(() => {
    if (indexJob && indexJob.status === 'complete' && lastJobDone.current !== indexJob.id) {
      lastJobDone.current = indexJob.id;
      refreshTree();
      run(query.kind === 'text' ? { kind: 'text', text } : query, filters);
    }
  }, [indexJob?.status, indexJob?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // ------------------------------------------------------------------ selection / audition
  const selected = sel >= 0 ? results[sel] : null;

  const select = useCallback((i, { play } = {}) => {
    if (i < 0 || i >= results.length) return;
    setSel(i);
    listRef.current?.scrollToIndex(i);
    const f = results[i];
    if (play ?? settings.autoplay) player.play(f.id, f.match_t || 0);
  }, [results, settings.autoplay]);

  useEffect(() => {
    const onKey = (e) => {
      const tag = e.target?.tagName;
      const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
      if (e.key === 'ArrowDown' && (!typing || e.target === inputRef.current)) {
        e.preventDefault();
        if (e.target === inputRef.current) inputRef.current.blur();
        select(Math.min(results.length - 1, sel + 1));
      } else if (e.key === 'ArrowUp' && !typing) {
        e.preventDefault();
        if (sel <= 0) inputRef.current?.focus();
        else select(sel - 1);
      } else if (e.key === ' ' && !typing && selected) {
        e.preventDefault();
        player.toggle(selected.id, selected.match_t || 0);
      } else if (e.key === 'Enter' && !typing && selected) {
        player.play(selected.id, selected.match_t || 0);
      } else if (e.key === '/' && !typing) {
        e.preventDefault();
        inputRef.current?.focus();
      } else if (e.key === 'Escape' && !typing) {
        player.stop();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [results.length, sel, selected, select]);

  // ------------------------------------------------------------------ actions
  const onSimilar = (file) => setQuery({ kind: 'similar', file });
  const clearQuery = () => { setQuery({ kind: 'text' }); setText(''); inputRef.current?.focus(); };

  const onDrop = (e) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (!file) return;
    if (!semanticReady) { setError('Search by sound needs embeddings — run Embed first.'); return; }
    setQuery({ kind: 'audio', file });
  };

  const onDragStartRow = (e, f) => {
    // Chromium: drop onto the desktop / a DAW fetches the original file.
    const url = new URL(lib.audioUrl(f.id), window.location.origin).href;
    e.dataTransfer.setData('DownloadURL', `application/octet-stream:${f.filename}:${url}`);
    e.dataTransfer.setData('text/uri-list', url);
    e.dataTransfer.setData('text/plain', `${f.root_path}/${f.rel_path}`);
  };

  // ------------------------------------------------------------------ render
  const renderRow = (f, i) => {
    const isSel = i === sel;
    const playing = audition.fileId === f.id && audition.playing;
    return (
      <div
        key={f.id}
        className={`dm-result ${isSel ? 'dm-result--sel' : ''} ${f.root_online ? '' : 'dm-result--offline'}`}
        style={{ height: ROW_H }}
        onClick={() => select(i)}
        onDoubleClick={() => player.play(f.id, f.match_t || 0)}
        draggable
        onDragStart={(e) => onDragStartRow(e, f)}
      >
        <button className="dm-result-play" onClick={(e) => { e.stopPropagation(); setSel(i); player.toggle(f.id, f.match_t || 0); }}>
          {playing ? <Pause size={14} /> : <Play size={14} />}
        </button>
        <div className="dm-result-text">
          <div className="dm-result-name" title={f.filename}>
            {!f.root_online && <Offline size={12} className="dm-warn" />} {displayName(f)}
          </div>
          <div className="dm-result-desc" title={f.description || f.rel_path}>{f.description || f.rel_path}</div>
        </div>
        <div className="dm-result-cat">
          {f.ucs_catid ? <span className="dm-chip" title={`${f.ucs_category} › ${f.ucs_subcategory}`}>{f.ucs_catid}</span>
            : f.ucs_category ? <span className="dm-chip dm-chip--free">{f.ucs_category}</span> : null}
          <span className="dm-muted dm-small">{f.library}</span>
        </div>
        <div className="dm-result-tech dm-mono dm-small">
          <span>{formatDuration(f.duration)}</span>
          <span className="dm-muted">{formatSr(f.sr)} {formatChannels(f.channels)}</span>
        </div>
        <Waveform fileId={f.id} duration={f.duration} buckets={160} height={36} matchT={f.match_t} className="dm-result-wave" />
      </div>
    );
  };

  const queryLabel = query.kind === 'similar' ? `Similar to “${displayName(query.file)}”`
    : query.kind === 'audio' ? `Sounds like “${query.file.name}”` : null;

  return (
    <div className="dm-library">
      <aside className="dm-sidebar">
        <IndexStatusCard
          status={status}
          jobRunning={!!status?.running_job || (indexJob && (indexJob.status === 'running' || indexJob.status === 'queued'))}
          onScan={() => startIndexJob('scan')}
          onEmbed={() => startIndexJob('embed')}
          onChanged={refreshStatus}
        />
        <UcsTree tree={tree} selected={category} onSelect={setCategory} />
      </aside>

      <section
        className={`dm-main ${dragOver ? 'dm-main--drop' : ''}`}
        onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragOver(true); } }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDragOver(false); }}
        onDrop={onDrop}
      >
        <div className="dm-searchbar">
          {queryLabel ? (
            <div className="dm-query-pill">
              {query.kind === 'similar' ? <Similar size={14} /> : <Upload size={14} />}
              <span>{queryLabel}</span>
              <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={clearQuery}><X size={12} /></button>
            </div>
          ) : (
            <div className="dm-search-input">
              <Search size={16} />
              <input
                ref={inputRef}
                className="dm-input dm-input-search"
                placeholder={settings.mode === 'semantic' ? 'Describe the sound… “heavy wooden door slam”' : 'Search filenames, descriptions, UCS, keywords…  ( / )'}
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') run({ kind: 'text', text }, filters); }}
                autoFocus
              />
              {text && <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={() => setText('')}><X size={12} /></button>}
            </div>
          )}
          <div className="dm-segmented" role="tablist">
            {SEARCH_MODES.map((m) => (
              <button key={m.id} title={m.title}
                className={`dm-seg ${settings.mode === m.id ? 'dm-seg--active' : ''}`}
                disabled={query.kind !== 'text' || (m.id !== 'metadata' && !semanticReady)}
                onClick={() => set({ mode: m.id })}>
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <div className="dm-filterbar">
          {category && (
            <span className="dm-chip dm-chip--active">
              {category.label}
              <button onClick={() => setCategory(null)}><X size={10} /></button>
            </span>
          )}
          <select className="dm-input dm-input-sm" value={settings.channels} onChange={(e) => set({ channels: e.target.value })}>
            {CHANNEL_FILTERS.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
          </select>
          <label className="dm-inline">
            <span className="dm-muted">Dur</span>
            <input className="dm-input dm-input-sm dm-input-num" placeholder="min" value={settings.minDuration} onChange={(e) => set({ minDuration: e.target.value })} />
            <span className="dm-muted">–</span>
            <input className="dm-input dm-input-sm dm-input-num" placeholder="max" value={settings.maxDuration} onChange={(e) => set({ maxDuration: e.target.value })} />
            <span className="dm-muted">s</span>
          </label>
          <label className="dm-inline dm-check">
            <input type="checkbox" checked={settings.onlineOnly} onChange={(e) => set({ onlineOnly: e.target.checked })} /> Online only
          </label>
          <label className="dm-inline dm-check">
            <input type="checkbox" checked={settings.autoplay} onChange={(e) => set({ autoplay: e.target.checked })} /> Autoplay
          </label>
          <span className="dm-spacer" />
          <span className="dm-muted dm-small">
            {loading ? 'Searching…' : `${results.length.toLocaleString()} result${results.length === 1 ? '' : 's'}`}
            {meta.mode && !loading && ` · ${meta.mode}`}
          </span>
        </div>

        {(meta.suggestions.length > 0 || meta.notes.length > 0 || error) && (
          <div className="dm-hints">
            {error && <span className="dm-error-text">{error}</span>}
            {meta.notes.map((n) => <span key={n} className="dm-muted dm-small">{n}</span>)}
            {meta.suggestions.length > 0 && <span className="dm-muted dm-small">UCS:</span>}
            {meta.suggestions.map((s) => (
              <button key={s.catid} className="dm-chip dm-chip--btn" title={`${s.category} › ${s.subcategory}`}
                onClick={() => setCategory({ kind: 'catid', value: s.catid, label: `${s.category} › ${s.subcategory}` })}>
                {s.catid}
              </button>
            ))}
          </div>
        )}

        {results.length === 0 && !loading ? (
          <div className="dm-empty">
            {status?.stats?.files ? (
              <>
                <p>No matches.</p>
                <p className="dm-muted">Drop an audio file here to find sounds like it{semanticReady ? '' : ' (after Embed)'}.</p>
              </>
            ) : (
              <>
                <p>Your library is empty.</p>
                <p className="dm-muted">Add a root (e.g. your BOOM folder) with <b>+</b> in the Library card, then <b>Scan</b> and <b>Embed</b>.</p>
              </>
            )}
          </div>
        ) : (
          <VirtualList ref={listRef} items={results} rowHeight={ROW_H} renderRow={renderRow} className="dm-results" />
        )}
        {dragOver && <div className="dm-drop-overlay"><Upload size={28} /> Drop audio to search by sound</div>}
      </section>

      <FileDetail file={selected} onSimilar={onSimilar} semanticReady={semanticReady} onSendToGenerate={onSendToGenerate} />
    </div>
  );
}
