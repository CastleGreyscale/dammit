/**
 * SaveMenu — "Save in…" popover: tick Liked or any playlist to add the sound,
 * untick to remove it. Each tick is saved immediately, as in music apps; there's no
 * Done step. Recently-touched playlists sort first. Type to filter; Enter
 * toggles the single match or creates a playlist with that name.
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import * as lib from '../utils/libraryApi';
import { displayName } from '../utils/helpers';
import { Check, HeartFilled, ListMusic, Plus } from './Icons';

const W = 280;

export default function SaveMenu({ file, anchor, playlists, likedId, onChanged, onClose, onError }) {
  const [inSet, setInSet] = useState(null);   // Set of playlist ids, null while loading
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const [pos, setPos] = useState({ left: anchor.left, top: anchor.bottom + 4 });
  const boxRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    let alive = true;
    lib.filePlaylists(file.id)
      .then((r) => alive && setInSet(new Set(r.playlist_ids)))
      .catch((e) => { if (alive) { setInSet(new Set()); onError?.(e.message); } });
    return () => { alive = false; };
  }, [file.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep inside the viewport: flip above the anchor when there's no room below.
  useLayoutEffect(() => {
    const h = boxRef.current?.offsetHeight || 320;
    const left = Math.max(8, Math.min(anchor.left, window.innerWidth - W - 8));
    const below = anchor.bottom + 4;
    const top = below + h > window.innerHeight - 8 ? Math.max(8, anchor.top - h - 4) : below;
    setPos({ left, top });
  }, [anchor, inSet, q]);

  // The parent re-renders on every audition tick; a ref keeps these listeners
  // (and the input focus) from being re-attached each time.
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const onDown = (e) => { if (!boxRef.current?.contains(e.target)) closeRef.current(); };
    const onKey = (e) => { if (e.key === 'Escape') { e.preventDefault(); closeRef.current(); } };
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    inputRef.current?.focus();
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, []);

  const list = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const liked = playlists.filter((p) => p.id === likedId);
    const user = playlists.filter((p) => p.id !== likedId)
      .sort((a, b) => (b.updated || 0) - (a.updated || 0));
    return [...liked, ...user].filter((p) => !needle || p.name.toLowerCase().includes(needle));
  }, [playlists, likedId, q]);

  const toggle = async (p) => {
    if (!inSet || busy) return;
    const was = inSet.has(p.id);
    const next = new Set(inSet);
    if (was) next.delete(p.id); else next.add(p.id);
    setInSet(next);
    try {
      if (was) await lib.removeFromPlaylist(p.id, [file.id]);
      else await lib.addToPlaylist(p.id, [file.id], file.match_t ?? null);
      onChanged(p, !was);
    } catch (e) {
      setInSet(inSet);
      onError?.(e.message);
    }
  };

  const create = async () => {
    if (busy) return;
    const name = q.trim() || `Playlist ${playlists.filter((p) => p.id !== likedId).length + 1}`;
    setBusy(true);
    try {
      const p = await lib.createPlaylist(name, [file.id], file.match_t ?? null);
      setInSet((s) => new Set([...(s || []), p.id]));
      setQ('');
      onChanged(p, true, { created: true });
    } catch (e) {
      onError?.(e.message);
    } finally {
      setBusy(false);
    }
  };

  const onInputKey = (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const exact = list.find((p) => p.name.toLowerCase() === q.trim().toLowerCase());
    if (exact) toggle(exact);
    else if (list.length === 1 && q.trim()) toggle(list[0]);
    else create();
  };

  return (
    <div ref={boxRef} className="dm-savemenu" style={{ left: pos.left, top: pos.top, width: W }}
         role="dialog" aria-label="Save in">
      <div className="dm-savemenu-head">
        <span className="dm-muted dm-small">Save in</span>
        <span className="dm-savemenu-file" title={file.filename}>{displayName(file)}</span>
      </div>
      <input ref={inputRef} className="dm-input dm-input-sm" placeholder="Find or name a playlist"
             value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onInputKey} />
      <button className="dm-savemenu-item dm-savemenu-new" onClick={create} disabled={busy}>
        <Plus size={14} />
        <span className="dm-savemenu-name">{q.trim() ? `New playlist “${q.trim()}”` : 'New playlist'}</span>
      </button>
      <div className="dm-savemenu-list">
        {list.map((p) => {
          const on = inSet?.has(p.id);
          return (
            <button key={p.id} className={`dm-savemenu-item ${on ? 'dm-savemenu-item--on' : ''}`}
                    onClick={() => toggle(p)} disabled={!inSet} role="menuitemcheckbox" aria-checked={!!on}>
              {p.id === likedId ? <HeartFilled size={14} className="dm-liked" /> : <ListMusic size={14} />}
              <span className="dm-savemenu-name">{p.name}</span>
              <span className="dm-muted dm-small">{p.n}</span>
              <span className="dm-savemenu-check">{on && <Check size={12} />}</span>
            </button>
          );
        })}
        {list.length === 0 && <div className="dm-muted dm-small dm-savemenu-empty">No playlist matches — Enter creates it.</div>}
      </div>
    </div>
  );
}
