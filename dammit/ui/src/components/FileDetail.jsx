/**
 * FileDetail — big waveform, transport, and every piece of metadata for one file.
 */
import { useEffect, useState } from 'react';
import { filePlaylists, getFile } from '../utils/libraryApi';
import { formatBytes, formatChannels, formatDuration, formatSr, formatTime } from '../utils/helpers';
import { player, useAudition } from '../hooks/useAudition';
import Waveform from './Waveform';
import { BookmarkPlus, Download, Heart, HeartFilled, Play, Pause, Similar, Sparkles } from './Icons';

function Field({ k, v }) {
  if (v == null || v === '') return null;
  return <><dt>{k}</dt><dd>{String(v)}</dd></>;
}

export default function FileDetail({
  file, onSimilar, semanticReady, onSendToGenerate,
  playlists = [], likedId, onToggleLike, onOpenSave, onViewPlaylist, onExport,
}) {
  const [detail, setDetail] = useState(null);
  const [err, setErr] = useState(null);
  const [savedIn, setSavedIn] = useState([]);
  const audition = useAudition();

  // Re-read memberships whenever the playlist list changes: every save/remove
  // refreshes it, wherever it came from.
  useEffect(() => {
    if (!file) { setSavedIn([]); return undefined; }
    let alive = true;
    filePlaylists(file.id).then((r) => alive && setSavedIn(r.playlist_ids)).catch(() => {});
    return () => { alive = false; };
  }, [file?.id, playlists]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!file) { setDetail(null); return undefined; }
    let alive = true;
    setErr(null);
    getFile(file.id).then((d) => alive && setDetail(d)).catch((e) => alive && setErr(e.message));
    return () => { alive = false; };
  }, [file?.id]);

  if (!file) {
    return (
      <aside className="dm-detail dm-detail--empty">
        <div className="dm-muted">Select a sound. <kbd>↑</kbd><kbd>↓</kbd> to move, <kbd>Space</kbd> to play.</div>
      </aside>
    );
  }
  const d = detail || file;
  const playing = audition.fileId === file.id && audition.playing;
  const ixml = detail?.ixml || {};
  const tags = detail?.tags || {};

  return (
    <aside className="dm-detail">
      <div className="dm-detail-title" title={d.filename}>{d.fx_name || d.filename}</div>
      <div className="dm-detail-sub dm-muted" title={`${d.root_path}/${d.rel_path}`}>{d.rel_path}</div>

      <Waveform fileId={file.id} duration={d.duration} buckets={600} height={84} matchT={file.match_t} className="dm-detail-wave" />
      <div className="dm-row dm-detail-transport">
        <button className="dm-btn dm-btn-primary" onClick={() => player.toggle(file.id, file.match_t || 0)}>
          {playing ? <Pause size={14} /> : <Play size={14} />} {playing ? 'Pause' : 'Play'}
        </button>
        <span className="dm-muted dm-mono">
          {audition.fileId === file.id ? formatTime(audition.time) : '0:00'} / {formatDuration(d.duration)}
        </span>
        <button className="dm-btn" onClick={() => onSimilar(file)} disabled={!semanticReady} title={semanticReady ? 'Find sounds like this' : 'Embed the library first'}>
          <Similar size={14} /> Similar
        </button>
        {onSendToGenerate && (
          <button className="dm-btn" onClick={() => onSendToGenerate(d)} disabled={d.root_online === 0}
                  title="Use this sound as the input for a retake or variation">
            <Sparkles size={14} /> Generate
          </button>
        )}
      </div>
      {onToggleLike && (
        <div className="dm-row dm-detail-save">
          <button className={`dm-btn ${file.liked ? 'dm-btn-toggled' : ''}`} onClick={() => onToggleLike(file)}
                  title={file.liked ? 'Remove from Liked (L)' : 'Like (L)'}>
            {file.liked ? <HeartFilled size={14} className="dm-liked" /> : <Heart size={14} />}
            {file.liked ? 'Liked' : 'Like'}
          </button>
          <button className="dm-btn dm-detail-save-btn" onClick={(e) => onOpenSave(file, e.currentTarget)} title="Save in a playlist (S)">
            <BookmarkPlus size={14} /> Save in…
          </button>
          {onExport && (
            <button className="dm-btn" onClick={() => onExport(file)} title="Copy this file to a folder (E)">
              <Download size={14} /> Export…
            </button>
          )}
        </div>
      )}
      {savedIn.some((id) => id !== likedId) && (
        <div className="dm-detail-savedin">
          <span className="dm-muted dm-small">In</span>
          {playlists.filter((p) => p.id !== likedId && savedIn.includes(p.id)).map((p) => (
            <button key={p.id} className="dm-chip dm-chip--free dm-chip--btn" onClick={() => onViewPlaylist(p)}
                    title={`Open “${p.name}”`}>{p.name}</button>
          ))}
        </div>
      )}
      {audition.error && audition.fileId === file.id && <div className="dm-error-box dm-small">{audition.error}</div>}
      {err && <div className="dm-error-box dm-small">{err}</div>}

      {d.description && <p className="dm-detail-desc">{d.description}</p>}

      <h5>Format</h5>
      <dl className="dm-kv">
        <Field k="Format" v={`${(d.container || '').toUpperCase()} ${d.codec || ''}`} />
        <Field k="Rate / bits" v={`${formatSr(d.sr)} / ${d.bits || '—'}-bit`} />
        <Field k="Channels" v={formatChannels(d.channels)} />
        <Field k="Duration" v={formatDuration(d.duration)} />
        <Field k="Size" v={formatBytes(d.size)} />
        {!d.root_online && <Field k="Status" v="root offline" />}
      </dl>

      <h5>UCS</h5>
      <dl className="dm-kv">
        <Field k="CatID" v={d.ucs_catid} />
        <Field k="Category" v={[d.ucs_category, d.ucs_subcategory].filter(Boolean).join(' › ')} />
        <Field k="From" v={d.ucs_source} />
        <Field k="User cat." v={d.user_category} />
        <Field k="Creator" v={d.creator_id} />
        <Field k="Source" v={d.source_id} />
      </dl>
      {detail?.ucs_explanation && <p className="dm-small dm-muted">{detail.ucs_explanation}</p>}

      <h5>Library</h5>
      <dl className="dm-kv">
        <Field k="Library" v={d.library} />
        <Field k="Manufacturer" v={d.manufacturer} />
        <Field k="Keywords" v={d.keywords} />
        <Field k="Originator" v={detail?.originator} />
        <Field k="Date" v={detail?.origination_date} />
      </dl>

      {Object.keys(ixml).length > 0 && (
        <details className="dm-detail-raw">
          <summary>iXML ({Object.keys(ixml).length})</summary>
          <dl className="dm-kv">{Object.entries(ixml).map(([k, v]) => <Field key={k} k={k} v={v} />)}</dl>
        </details>
      )}
      {Object.keys(tags).length > 0 && (
        <details className="dm-detail-raw">
          <summary>Tags ({Object.keys(tags).length})</summary>
          <dl className="dm-kv">{Object.entries(tags).map(([k, v]) => <Field key={k} k={k} v={v} />)}</dl>
        </details>
      )}
      {detail?.coding_history && (
        <details className="dm-detail-raw">
          <summary>Coding history</summary>
          <pre className="dm-small">{detail.coding_history}</pre>
        </details>
      )}
    </aside>
  );
}
