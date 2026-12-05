/**
 * LibraryTab — browse and search the sound library.
 *
 * Search modes: Hybrid (default), Metadata, Sound (CLAP). Results are files;
 * semantic matches carry match_t, the start of the best-matching window,
 * which is where audition starts and where the amber marker sits.
 *
 * Keys (when not typing): ↑/↓ select, Space play/pause, Enter play from match,
 * L like, S save in…, E export, Delete remove from the playlist being viewed.
 * Ctrl/⌘-click toggles a row into a multi-selection, Shift-click (or Shift+↑/↓)
 * extends it, Ctrl/⌘+A takes every result, Esc clears it. Export copies the
 * multi-selection (else the selected sound) to a folder; a playlist's header
 * exports the whole playlist.
 * Drop an audio file on the results to search by example. Drag a result out
 * to a DAW or the desktop (Chromium browsers) to use the original file, onto a
 * sidebar playlist to save it, or within a playlist view to reorder.
 *
 * Saved sounds work like a music library: ♥ toggles Liked, "Save in…" ticks
 * playlists. Viewing a playlist lists it in its own order. Typing then searches
 * inside it, and with "Play through" on, playback continues to the next sound.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as lib from '../utils/libraryApi';
import { CHANNEL_FILTERS, DRAG_FILE_TYPE, SEARCH_MODES } from '../utils/constants';
import { displayName, formatChannels, formatDuration, formatHours, formatSr } from '../utils/helpers';
import { useLocalStorage } from '../hooks/useLocalStorage';
import { player, useAudition } from '../hooks/useAudition';
import IndexStatusCard from '../components/IndexStatusCard';
import UcsTree from '../components/UcsTree';
import FileDetail from '../components/FileDetail';
import VirtualList from '../components/VirtualList';
import Waveform from '../components/Waveform';
import PlaylistsCard from '../components/PlaylistsCard';
import SaveMenu from '../components/SaveMenu';
import ExportDialog from '../components/ExportDialog';
import {
  Play, Pause, Search, X, Upload, Offline, Similar, Heart, HeartFilled, BookmarkPlus, ListMusic, Repeat, Download,
} from '../components/Icons';

const ROW_H = 58;

const DEFAULT_SETTINGS = {
  mode: 'hybrid',
  channels: '',
  minDuration: '',
  maxDuration: '',
  onlineOnly: false,
  autoplay: true,
  continuous: true,   // playlist views: play through to the next sound
  limit: 300,
};

const available = (f) => f && f.status === 'ok' && f.root_online;

export default function LibraryTab({
  status, refreshStatus, indexJob, startIndexJob, onSendToGenerate, exportJob, startExport,
}) {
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
  const [playlists, setPlaylists] = useState([]);
  const [likedId, setLikedId] = useState(null);
  const [viewId, setViewId] = useState(null);          // playlist being viewed
  const [saveMenu, setSaveMenu] = useState(null);      // {file, anchor: DOMRect}
  const [dropAt, setDropAt] = useState(null);          // {i, after} while reordering
  const [toast, setToast] = useState(null);
  const [picked, setPicked] = useState(() => new Set());  // multi-selection (file ids)
  const [exportTarget, setExportTarget] = useState(null); // what ExportDialog will copy
  const anchor = useRef(-1);                              // where Shift-extend starts
  const dragId = useRef(null);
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
    if (viewId != null) f.playlist_id = viewId;
    return f;
  }, [category, settings.channels, settings.minDuration, settings.maxDuration, settings.onlineOnly, viewId]);

  const view = viewId != null ? playlists.find((p) => p.id === viewId) || null : null;
  // Empty text in a playlist = the playlist in its own order (not a search).
  const ordered = viewId != null && query.kind === 'text' && !text.trim();
  const canReorder = ordered && view?.kind === 'user';

  // ------------------------------------------------------------------ search
  const run = useCallback(async (q, f) => {
    const seq = ++reqSeq.current;
    setLoading(true);
    setError(null);
    try {
      let res;
      if (f.playlist_id != null && q.kind === 'text' && !(q.text || '').trim()) {
        res = await lib.browsePlaylist(f.playlist_id, f);
      } else if (q.kind === 'similar') res = await lib.similar(q.file.id, f, settings.limit);
      else if (q.kind === 'audio') res = await lib.searchByAudio(q.file, f, settings.limit);
      else res = await lib.search(q.text || '', settings.mode, f, settings.limit);
      if (seq !== reqSeq.current) return;
      setResults(res.results || []);
      setMeta({ mode: res.mode, notes: res.notes || [], suggestions: res.suggestions || [] });
      setSel(res.results?.length ? 0 : -1);
      anchor.current = res.results?.length ? 0 : -1;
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

  const rerun = useCallback(
    () => run(query.kind === 'text' ? { kind: 'text', text } : query, filters),
    [run, query, text, filters],
  );

  // ------------------------------------------------------------------ playlists
  const refreshPlaylists = useCallback(() => lib.listPlaylists().then((r) => {
    setPlaylists(r.playlists);
    setLikedId(r.liked_id);
  }).catch(() => {}), []);
  useEffect(() => { refreshPlaylists(); }, [refreshPlaylists]);
  useEffect(() => { if (viewId != null && playlists.length && !view) setViewId(null); }, [playlists]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(null), 2200);
    return () => clearTimeout(t);
  }, [toast]);

  const patchFile = (id, patch) => setResults((rs) => rs.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  // Called after awaits, so read the latest results, not a render's closure.
  const resultsRef = useRef(results);
  resultsRef.current = results;
  const dropFromResults = (id) => {
    const rs = resultsRef.current;
    const i = rs.findIndex((r) => r.id === id);
    if (i < 0) return;
    const next = rs.filter((r) => r.id !== id);
    setResults(next);
    setSel((s) => (i < s ? s - 1 : Math.min(s, next.length - 1)));
  };

  // A sound joined or left playlist p (from any entry point): keep rows in sync.
  const savedChanged = useCallback((p, added, { created } = {}, fileId) => {
    if (p.id === likedId) patchFile(fileId, { liked: added ? 1 : 0 });
    if (!added && p.id === viewId) dropFromResults(fileId);
    setToast(created ? `Created “${p.name}”` : `${added ? 'Added to' : 'Removed from'} ${p.name}`);
    refreshPlaylists();
  }, [likedId, viewId, refreshPlaylists]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggleLike = useCallback(async (f) => {
    if (!f || likedId == null) return;
    const liked = playlists.find((p) => p.id === likedId);
    const was = !!f.liked;
    patchFile(f.id, { liked: was ? 0 : 1 });
    try {
      if (was) await lib.removeFromPlaylist(likedId, [f.id]);
      else await lib.addToPlaylist(likedId, [f.id], f.match_t ?? null);
      savedChanged(liked || { id: likedId, name: 'Liked' }, !was, {}, f.id);
    } catch (e) {
      patchFile(f.id, { liked: was ? 1 : 0 });
      setError(e.message);
    }
  }, [likedId, playlists, savedChanged]);

  const removeFromView = useCallback(async (f) => {
    if (!f || !view) return;
    if (view.kind === 'liked') { toggleLike(f); return; }
    try {
      await lib.removeFromPlaylist(view.id, [f.id]);
      savedChanged(view, false, {}, f.id);
    } catch (e) { setError(e.message); }
  }, [view, toggleLike, savedChanged]);

  const openSave = (f, el) => {
    if (!f) return;
    const r = el?.getBoundingClientRect?.()
      || { left: window.innerWidth / 2 - 140, top: window.innerHeight / 3, bottom: window.innerHeight / 3 };
    setSaveMenu({ file: f, anchor: { left: r.left, top: r.top, bottom: r.bottom } });
  };

  const onDropOnPlaylist = async (p, fileId) => {
    try {
      const r = await lib.addToPlaylist(p.id, [fileId]);
      if (!r.added) { setToast(`Already in ${p.name}`); return; }
      if (p.id === likedId) patchFile(fileId, { liked: 1 });
      setToast(`Added to ${p.name}`);
      refreshPlaylists();
      if (p.id === viewId) rerun();
    } catch (e) { setError(e.message); }
  };

  const createPlaylist = async (name) => {
    try {
      const p = await lib.createPlaylist(name);
      await refreshPlaylists();
      setViewId(p.id);
      setToast(`Created “${p.name}”`);
    } catch (e) { setError(e.message); }
  };
  const renamePlaylist = async (p, name) => {
    try { await lib.renamePlaylist(p.id, name); refreshPlaylists(); } catch (e) { setError(e.message); }
  };
  const deletePlaylist = async (p) => {
    try {
      await lib.deletePlaylist(p.id);
      if (viewId === p.id) setViewId(null);
      setToast(`Deleted “${p.name}”`);
      refreshPlaylists();
    } catch (e) { setError(e.message); }
  };

  const viewPlaylist = (p) => {
    setViewId(p ? p.id : null);
    setQuery({ kind: 'text' });
    setText('');
  };

  // Reorder: drop the dragged row before results[target] (or at the end).
  const moveTo = async (target) => {
    const from = dragId.current;
    if (from == null || !view) return;
    const beforeId = results[target]?.id ?? null;
    const fromIdx = results.findIndex((r) => r.id === from);
    if (fromIdx < 0 || beforeId === from || fromIdx === target - 1) return;
    const moving = results[fromIdx];
    const next = results.filter((r) => r.id !== from);
    const at = beforeId == null ? next.length : next.findIndex((r) => r.id === beforeId);
    next.splice(at, 0, moving);
    setResults(next);
    setSel(at);
    try { await lib.movePlaylistItem(view.id, from, beforeId); } catch (e) { setError(e.message); rerun(); }
  };

  // Re-run the current search when an index job finishes.
  const lastJobDone = useRef(null);
  useEffect(() => {
    if (indexJob && indexJob.status === 'complete' && lastJobDone.current !== indexJob.id) {
      lastJobDone.current = indexJob.id;
      refreshTree();
      rerun();
    }
  }, [indexJob?.status, indexJob?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // ------------------------------------------------------------------ selection / audition
  const selected = sel >= 0 ? results[sel] : null;

  // The multi-selection follows the results: ids that left them (a new search,
  // removed from the playlist being viewed) drop out.
  useEffect(() => {
    setPicked((p) => {
      if (!p.size) return p;
      const ids = new Set(results.map((r) => r.id));
      const next = new Set([...p].filter((id) => ids.has(id)));
      return next.size === p.size ? p : next;
    });
  }, [results]);

  const range = (a, b) => results.slice(Math.min(a, b), Math.max(a, b) + 1).map((r) => r.id);

  const onRowClick = (e, i) => {
    const f = results[i];
    if (e.shiftKey) {
      const from = anchor.current >= 0 ? anchor.current : Math.max(sel, 0);
      const ids = range(from, i);
      setPicked((p) => new Set(e.ctrlKey || e.metaKey ? [...p, ...ids] : ids));
      setSel(i);
    } else if (e.ctrlKey || e.metaKey) {
      setPicked((p) => {
        // Starting a multi-selection keeps the row that was already selected.
        const next = new Set(p.size || sel < 0 || sel === i ? p : [results[sel].id]);
        if (next.has(f.id)) next.delete(f.id); else next.add(f.id);
        return next;
      });
      anchor.current = i;
      setSel(i);
    } else {
      if (picked.size) setPicked(new Set());
      anchor.current = i;
      select(i);
    }
  };

  // ------------------------------------------------------------------ export
  const pickedFiles = picked.size ? results.filter((r) => picked.has(r.id)) : [];
  const exportFiles = useCallback((files) => {
    if (!files.length) return;
    setExportTarget({
      fileIds: files.map((f) => f.id),
      count: files.length,
      label: files.length === 1 ? `“${displayName(files[0])}”` : `${files.length.toLocaleString()} sounds`,
      subfolder: '',
    });
  }, []);
  const exportPlaylist = (p) => setExportTarget({
    playlistId: p.id,
    count: p.n,
    label: `“${p.name}” — ${p.n.toLocaleString()} sound${p.n === 1 ? '' : 's'}`,
    subfolder: p.name,
  });
  const exportCurrent = () => exportFiles(pickedFiles.length ? pickedFiles : selected ? [selected] : []);

  // Report the export when it finishes (one that was already done at mount isn't news).
  const exportSeen = useRef(exportJob?.status === 'complete' || exportJob?.status === 'failed' ? exportJob.id : null);
  useEffect(() => {
    if (!exportJob || exportSeen.current === exportJob.id) return;
    if (exportJob.status === 'complete') {
      exportSeen.current = exportJob.id;
      const o = exportJob.outputs || {};
      const extra = [o.skipped && `${o.skipped} skipped`, o.missing && `${o.missing} missing`,
        o.failed && `${o.failed} failed`].filter(Boolean).join(', ');
      setToast(`Exported ${o.copied ?? 0} to ${o.dest}${extra ? ` (${extra})` : ''}`);
    } else if (exportJob.status === 'failed') {
      exportSeen.current = exportJob.id;
      setError(`Export failed: ${exportJob.error}`);
    }
  }, [exportJob?.status, exportJob?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const select = useCallback((i, { play } = {}) => {
    if (i < 0 || i >= results.length) return;
    setSel(i);
    listRef.current?.scrollToIndex(i);
    const f = results[i];
    if (play ?? settings.autoplay) player.play(f.id, f.match_t || 0);
  }, [results, settings.autoplay]);

  // Play through a playlist: when a sound ends, start the next available one.
  useEffect(() => player.onEnded((fid) => {
    if (viewId == null || !settings.continuous) return;
    const i = results.findIndex((r) => r.id === fid);
    if (i < 0) return;
    for (let j = i + 1; j < results.length; j++) {
      if (available(results[j])) { select(j, { play: true }); return; }
    }
  }), [viewId, settings.continuous, results, select]);

  const playAll = () => {
    const i = results.findIndex(available);
    if (i >= 0) { if (!settings.continuous) set({ continuous: true }); select(i, { play: true }); }
  };
  useEffect(() => {
    const onKey = (e) => {
      if (saveMenu || exportTarget) return;   // an open menu/dialog owns the keyboard
      const tag = e.target?.tagName;
      const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
      const plain = !typing && !e.ctrlKey && !e.metaKey && !e.altKey;
      if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && e.shiftKey && !typing && results.length) {
        e.preventDefault();
        const next = Math.max(0, Math.min(results.length - 1, sel + (e.key === 'ArrowDown' ? 1 : -1)));
        if (anchor.current < 0) anchor.current = Math.max(sel, 0);
        setPicked(new Set(range(anchor.current, next)));
        setSel(next);
        listRef.current?.scrollToIndex(next);
      } else if (e.key === 'ArrowDown' && (!typing || e.target === inputRef.current)) {
        e.preventDefault();
        if (e.target === inputRef.current) inputRef.current.blur();
        anchor.current = Math.min(results.length - 1, sel + 1);
        select(Math.min(results.length - 1, sel + 1));
      } else if (e.key === 'ArrowUp' && !typing) {
        e.preventDefault();
        if (sel <= 0) inputRef.current?.focus();
        else { anchor.current = sel - 1; select(sel - 1); }
      } else if ((e.key === 'a' || e.key === 'A') && (e.ctrlKey || e.metaKey) && !typing && results.length) {
        e.preventDefault();
        setPicked(new Set(results.map((r) => r.id)));
      } else if (e.key === ' ' && !typing && selected) {
        e.preventDefault();
        player.toggle(selected.id, selected.match_t || 0);
      } else if (e.key === 'Enter' && !typing && selected) {
        player.play(selected.id, selected.match_t || 0);
      } else if (e.key === '/' && !typing) {
        e.preventDefault();
        inputRef.current?.focus();
      } else if (e.key === 'Escape' && !typing) {
        if (picked.size) setPicked(new Set());
        else player.stop();
      } else if (plain && (e.key === 'l' || e.key === 'L') && selected) {
        e.preventDefault();
        toggleLike(selected);
      } else if (plain && (e.key === 's' || e.key === 'S') && selected) {
        e.preventDefault();
        openSave(selected, document.querySelector('.dm-result--sel .dm-result-save')
          || document.querySelector('.dm-detail-save-btn'));
      } else if (plain && (e.key === 'e' || e.key === 'E') && (selected || picked.size)) {
        e.preventDefault();
        exportCurrent();
      } else if (plain && (e.key === 'Delete' || e.key === 'Backspace') && selected && view) {
        e.preventDefault();
        removeFromView(selected);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [results, sel, selected, select, saveMenu, exportTarget, picked, toggleLike, removeFromView, view]); // eslint-disable-line react-hooks/exhaustive-deps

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
    e.dataTransfer.setData(DRAG_FILE_TYPE, String(f.id));
    e.dataTransfer.effectAllowed = 'copyMove';
    dragId.current = f.id;
  };
  const onDragEndRow = () => { dragId.current = null; setDropAt(null); };

  // ------------------------------------------------------------------ render
  const renderRow = (f, i) => {
    const isSel = i === sel;
    const playing = audition.fileId === f.id && audition.playing;
    const missing = f.status && f.status !== 'ok';
    const drop = dropAt?.i === i ? (dropAt.after ? 'dm-result--drop-after' : 'dm-result--drop-before') : '';
    return (
      <div
        key={f.id}
        className={`dm-result ${isSel ? 'dm-result--sel' : ''} ${picked.has(f.id) ? 'dm-result--picked' : ''} ${f.root_online && !missing ? '' : 'dm-result--offline'} ${drop}`}
        style={{ height: ROW_H }}
        onMouseDown={(e) => { if (e.shiftKey) e.preventDefault(); /* no text selection */ }}
        onClick={(e) => onRowClick(e, i)}
        onDoubleClick={() => player.play(f.id, f.match_t || 0)}
        draggable
        onDragStart={(e) => onDragStartRow(e, f)}
        onDragEnd={onDragEndRow}
        onDragOver={canReorder ? (e) => {
          if (dragId.current == null || !e.dataTransfer.types.includes(DRAG_FILE_TYPE)) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          const r = e.currentTarget.getBoundingClientRect();
          const after = e.clientY > r.top + r.height / 2;
          if (dropAt?.i !== i || dropAt?.after !== after) setDropAt({ i, after });
        } : undefined}
        onDrop={canReorder ? (e) => {
          if (dragId.current == null) return;
          e.preventDefault();
          e.stopPropagation();
          const after = dropAt?.i === i ? dropAt.after : false;
          setDropAt(null);
          moveTo(after ? i + 1 : i);
        } : undefined}
      >
        <button className="dm-result-play" onClick={(e) => { e.stopPropagation(); setSel(i); player.toggle(f.id, f.match_t || 0); }}>
          {playing ? <Pause size={14} /> : <Play size={14} />}
        </button>
        <div className="dm-result-text">
          <div className="dm-result-name" title={missing ? `${f.filename} — missing from disk` : f.filename}>
            {(!f.root_online || missing) && <Offline size={12} className="dm-warn" />} {displayName(f)}
          </div>
          <div className="dm-result-desc" title={f.description || f.rel_path}>{f.description || f.rel_path}</div>
        </div>
        <div className="dm-result-cat">
          {f.ucs_catid ? <span className="dm-chip" title={`${f.ucs_category} › ${f.ucs_subcategory}`}>{f.ucs_catid}</span>
            : f.ucs_category ? <span className="dm-chip dm-chip--free">{f.ucs_category}</span> : null}
          <span className="dm-muted dm-small">{f.library}</span>
        </div>
        <div className={`dm-result-actions ${f.liked ? 'dm-result-actions--liked' : ''}`}>
          <button className={`dm-icon-btn ${f.liked ? 'dm-liked' : ''}`} title={f.liked ? 'Remove from Liked (L)' : 'Like (L)'}
                  onClick={(e) => { e.stopPropagation(); toggleLike(f); }}>
            {f.liked ? <HeartFilled size={14} /> : <Heart size={14} />}
          </button>
          <button className="dm-icon-btn dm-result-save dm-hover-only" title="Save in… (S)"
                  onClick={(e) => { e.stopPropagation(); setSel(i); openSave(f, e.currentTarget); }}>
            <BookmarkPlus size={14} />
          </button>
          {view?.kind === 'user' && (
            <button className="dm-icon-btn dm-hover-only" title={`Remove from ${view.name} (Del)`}
                    onClick={(e) => { e.stopPropagation(); removeFromView(f); }}>
              <X size={14} />
            </button>
          )}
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
        <PlaylistsCard
          playlists={playlists}
          likedId={likedId}
          viewId={viewId}
          onView={viewPlaylist}
          onCreate={createPlaylist}
          onRename={renamePlaylist}
          onDelete={deletePlaylist}
          onDropFile={onDropOnPlaylist}
        />
        <UcsTree tree={tree} selected={category} onSelect={setCategory} />
      </aside>

      <section
        className={`dm-main ${dragOver ? 'dm-main--drop' : ''}`}
        onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragOver(true); } }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDragOver(false); }}
        onDrop={onDrop}
      >
        {view && (
          <div className="dm-pl-header">
            <div className={`dm-pl-art ${view.kind === 'liked' ? 'dm-pl-art--liked' : ''}`}>
              {view.kind === 'liked' ? <HeartFilled size={22} /> : <ListMusic size={22} />}
            </div>
            <div className="dm-pl-header-text">
              <div className="dm-muted dm-small">{view.kind === 'liked' ? 'Collection' : 'Playlist'}</div>
              <h2 title={view.name}>{view.name}</h2>
              <div className="dm-muted dm-small">
                {view.n.toLocaleString()} sound{view.n === 1 ? '' : 's'} · {formatHours(view.duration)}
                {canReorder && view.n > 1 && ' · drag to reorder'}
              </div>
            </div>
            <button className="dm-btn dm-btn-primary dm-pl-play" onClick={playAll} disabled={!results.some(available)}>
              <Play size={14} /> Play
            </button>
            <button className="dm-btn" onClick={() => exportPlaylist(view)} disabled={!view.n}
                    title="Copy every sound in this playlist to a folder">
              <Download size={14} /> Export
            </button>
            <button className={`dm-btn dm-btn-icon ${settings.continuous ? 'dm-btn-toggled' : 'dm-btn-ghost'}`}
                    title={settings.continuous ? 'Play through: on' : 'Play through: off'}
                    onClick={() => set({ continuous: !settings.continuous })}>
              <Repeat size={14} />
            </button>
            <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Back to the whole library" onClick={() => viewPlaylist(null)}>
              <X size={14} />
            </button>
          </div>
        )}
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
                placeholder={view ? `Search in “${view.name}”…  ( / )`
                  : settings.mode === 'semantic' ? 'Describe the sound… “heavy wooden door slam”'
                    : 'Search filenames, descriptions, UCS, keywords…  ( / )'}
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

        {picked.size > 0 && (
          <div className="dm-selbar">
            <b>{picked.size.toLocaleString()}</b> selected
            <span className="dm-muted dm-small">
              {formatDuration(pickedFiles.reduce((t, f) => t + (f.duration || 0), 0))}
            </span>
            <span className="dm-spacer" />
            {picked.size < results.length && (
              <button className="dm-btn dm-btn-xs dm-btn-ghost" onClick={() => setPicked(new Set(results.map((r) => r.id)))}
                      title="Select every result (Ctrl+A)">
                Select all {results.length.toLocaleString()}
              </button>
            )}
            <button className="dm-btn dm-btn-xs dm-btn-primary" onClick={exportCurrent} title="Copy the selected sounds to a folder (E)">
              <Download size={12} /> Export…
            </button>
            <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Clear selection (Esc)" onClick={() => setPicked(new Set())}>
              <X size={12} />
            </button>
          </div>
        )}

        {results.length === 0 && !loading ? (
          <div className="dm-empty">
            {view && ordered ? (
              <>
                <p>{view.kind === 'liked' ? 'No liked sounds yet.' : 'This playlist is empty.'}</p>
                <p className="dm-muted">
                  {view.kind === 'liked' ? <>Press <b>♥</b> (or <kbd>L</kbd>) on any sound.</>
                    : <>Drag sounds onto it in the sidebar, or use <b>Save</b> (<kbd>S</kbd>).</>}
                </p>
              </>
            ) : status?.stats?.files ? (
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
        {toast && <div className="dm-toast" role="status">{toast}</div>}
      </section>

      <FileDetail
        file={selected}
        onSimilar={onSimilar}
        semanticReady={semanticReady}
        onSendToGenerate={onSendToGenerate}
        playlists={playlists}
        likedId={likedId}
        onToggleLike={toggleLike}
        onOpenSave={openSave}
        onViewPlaylist={viewPlaylist}
        onExport={startExport ? (f) => exportFiles([f]) : null}
      />
      {saveMenu && (
        <SaveMenu
          file={saveMenu.file}
          anchor={saveMenu.anchor}
          playlists={playlists}
          likedId={likedId}
          onChanged={(p, added, opts) => savedChanged(p, added, opts, saveMenu.file.id)}
          onClose={() => setSaveMenu(null)}
          onError={setError}
        />
      )}
      {exportTarget && (
        <ExportDialog target={exportTarget} onStart={startExport} onClose={() => setExportTarget(null)} />
      )}
    </div>
  );
}
