/**
 * PlaylistsCard — sidebar list of Liked + playlists. Click one to view it; drop a
 * result row on one to add it; double-click (or the pencil) to rename.
 */
import { useEffect, useRef, useState } from 'react';
import { DRAG_FILE_TYPE } from '../utils/constants';
import { formatHours } from '../utils/helpers';
import { Check, HeartFilled, ListMusic, Pencil, Plus, Trash, X } from './Icons';

function NameInput({ initial = '', placeholder, onSubmit, onCancel }) {
  const [v, setV] = useState(initial);
  const ref = useRef(null);
  useEffect(() => { ref.current?.focus(); ref.current?.select(); }, []);
  const submit = () => (v.trim() ? onSubmit(v.trim()) : onCancel());
  return (
    <input ref={ref} className="dm-input dm-input-sm dm-pl-name-input" value={v} placeholder={placeholder}
           onChange={(e) => setV(e.target.value)} onBlur={submit}
           onKeyDown={(e) => {
             if (e.key === 'Enter') { e.preventDefault(); submit(); }
             if (e.key === 'Escape') { e.preventDefault(); onCancel(); }
           }} />
  );
}

export default function PlaylistsCard({
  playlists, likedId, viewId, onView, onCreate, onRename, onDelete, onDropFile,
}) {
  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState(null);
  const [confirmDel, setConfirmDel] = useState(null);
  const [dropOn, setDropOn] = useState(null);

  useEffect(() => {
    if (confirmDel == null) return undefined;
    const t = setTimeout(() => setConfirmDel(null), 3000);
    return () => clearTimeout(t);
  }, [confirmDel]);

  const dragProps = (p) => ({
    onDragOver: (e) => {
      if (!e.dataTransfer.types.includes(DRAG_FILE_TYPE)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      setDropOn(p.id);
    },
    onDragLeave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDropOn(null); },
    onDrop: (e) => {
      const id = Number(e.dataTransfer.getData(DRAG_FILE_TYPE));
      setDropOn(null);
      if (!id) return;
      e.preventDefault();
      onDropFile(p, id);
    },
  });

  return (
    <div className="dm-card dm-pl-card">
      <div className="dm-card-header">
        <h4>Saved</h4>
        <button className="dm-btn dm-btn-icon dm-btn-ghost" title="New playlist" onClick={() => setCreating(true)}>
          <Plus size={14} />
        </button>
      </div>
      <ul className="dm-pl-list">
        {playlists.map((p) => {
          const liked = p.id === likedId;
          const cls = ['dm-pl', viewId === p.id && 'dm-pl--sel', dropOn === p.id && 'dm-pl--drop'].filter(Boolean).join(' ');
          if (renaming === p.id) {
            return (
              <li key={p.id} className={cls}>
                <ListMusic size={14} />
                <NameInput initial={p.name} onCancel={() => setRenaming(null)}
                           onSubmit={(name) => { setRenaming(null); if (name !== p.name) onRename(p, name); }} />
              </li>
            );
          }
          return (
            <li key={p.id} className={cls} {...dragProps(p)}
                onClick={() => onView(viewId === p.id ? null : p)}
                onDoubleClick={() => !liked && setRenaming(p.id)}
                title={liked ? 'Sounds you liked (♥ or L)' : `${p.name} — double-click to rename`}>
              {liked ? <HeartFilled size={14} className="dm-liked" /> : <ListMusic size={14} />}
              <span className="dm-pl-name">{p.name}</span>
              {!liked && confirmDel !== p.id && (
                <span className="dm-pl-tools">
                  <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Rename"
                          onClick={(e) => { e.stopPropagation(); setRenaming(p.id); }}><Pencil size={11} /></button>
                  <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Delete playlist"
                          onClick={(e) => { e.stopPropagation(); setConfirmDel(p.id); }}><Trash size={11} /></button>
                </span>
              )}
              {confirmDel === p.id ? (
                <span className="dm-pl-confirm" onClick={(e) => e.stopPropagation()}>
                  <button className="dm-btn dm-btn-danger dm-btn-xs" onClick={() => { setConfirmDel(null); onDelete(p); }}>
                    <Check size={11} /> Delete
                  </button>
                  <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={() => setConfirmDel(null)}><X size={11} /></button>
                </span>
              ) : (
                <span className="dm-muted dm-small dm-pl-count" title={formatHours(p.duration)}>{p.n.toLocaleString()}</span>
              )}
            </li>
          );
        })}
        {creating && (
          <li className="dm-pl">
            <ListMusic size={14} />
            <NameInput placeholder="Playlist name" onCancel={() => setCreating(false)}
                       onSubmit={(name) => { setCreating(false); onCreate(name); }} />
          </li>
        )}
      </ul>
      {playlists.length <= 1 && !creating && (
        <div className="dm-muted dm-small dm-pl-hint">Drag sounds onto a playlist, or use <b>Save</b> (<kbd>S</kbd>).</div>
      )}
    </div>
  );
}
