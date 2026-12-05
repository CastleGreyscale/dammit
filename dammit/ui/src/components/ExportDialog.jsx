/**
 * ExportDialog — copy sounds (one, a multi-selection, or a whole playlist) to a
 * folder. The copy happens on the server, byte-for-byte, so BEXT/iXML and UCS
 * filenames travel with the files; the folder browser lists the server's disk
 * (the same machine, when DAMMIT runs locally).
 *
 * Remembers the last destination, layout and conflict mode, plus a few recent
 * destinations, in localStorage.
 */
import { useEffect, useRef, useState } from 'react';
import * as lib from '../utils/libraryApi';
import { useLocalStorage } from '../hooks/useLocalStorage';
import { ArrowUp, Download, Folder, Home, X } from './Icons';

const RECENT_MAX = 5;
const DEFAULTS = { dest: '', layout: 'flat', conflict: 'rename', recent: [] };

const CONFLICTS = [
  { id: 'rename', label: 'Keep both (add a number)' },
  { id: 'skip', label: 'Skip it' },
  { id: 'overwrite', label: 'Replace it' },
];

const join = (dir, name) => (dir.endsWith('/') ? dir + name : `${dir}/${name}`);
const tail = (p) => p.replace(/\/+$/, '').split('/').pop() || '/';

export default function ExportDialog({ target, onStart, onClose }) {
  const [saved, setSaved] = useLocalStorage('dammit_export', DEFAULTS);
  const [path, setPath] = useState(saved.dest);
  const [listing, setListing] = useState(null);   // {path, parent, dirs, writable, home}
  const [browseErr, setBrowseErr] = useState(null);
  const [subfolder, setSubfolder] = useState(target.subfolder || '');
  const [layout, setLayout] = useState(saved.layout);
  const [conflict, setConflict] = useState(saved.conflict);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const seq = useRef(0);

  // Browse whatever is typed (debounced). A path that doesn't exist yet lists its
  // nearest existing parent; the export will create the rest.
  useEffect(() => {
    const n = ++seq.current;
    const t = setTimeout(() => {
      lib.browseDirs(path).then((r) => {
        if (n !== seq.current) return;
        setListing(r);
        setBrowseErr(null);
        if (!path) setPath(r.path);
      }).catch((e) => { if (n === seq.current) setBrowseErr(e.message); });
    }, path === listing?.path ? 0 : 200);
    return () => clearTimeout(t);
  }, [path]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') { e.preventDefault(); onClose(); } };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const dest = path.trim();
  const sub = subfolder.trim();
  const finalPath = dest && sub ? join(dest, sub) : dest;
  const exists = listing && listing.path === dest.replace(/\/+$/, '');
  const willCreate = listing && dest && !exists;
  const readOnly = exists && !listing.writable;

  const submit = async () => {
    if (!dest || busy) return;
    setBusy(true);
    setErr(null);
    try {
      await onStart({ fileIds: target.fileIds, playlistId: target.playlistId,
                      dest, subfolder: sub, layout, conflict });
      setSaved((s) => ({
        ...s, dest, layout, conflict,
        recent: [dest, ...(s.recent || []).filter((r) => r !== dest)].slice(0, RECENT_MAX),
      }));
      onClose();
    } catch (e) {
      setErr(e.message);
      setBusy(false);
    }
  };

  const places = [
    listing?.home && { path: listing.home, label: 'Home', icon: <Home size={12} /> },
    ...(saved.recent || []).filter((r) => r !== listing?.home).map((r) => ({ path: r, label: tail(r) })),
  ].filter(Boolean);

  return (
    <div className="dm-modal-backdrop" onMouseDown={onClose}>
      <div className="dm-modal dm-export" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-label="Export">
        <div className="dm-modal-header">
          <div>
            <h3>Export</h3>
            <div className="dm-muted dm-small">
              {target.label} · original files, metadata intact
            </div>
          </div>
          <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={onClose}><X /></button>
        </div>

        <div className="dm-export-places">
          {places.map((p) => (
            <button key={p.path} className={`dm-chip dm-chip--free dm-chip--btn ${dest === p.path ? 'dm-chip--active' : ''}`}
                    title={p.path} onClick={() => setPath(p.path)}>
              {p.icon}{p.label}
            </button>
          ))}
        </div>

        <div className="dm-row dm-export-path">
          <button className="dm-btn dm-btn-icon" title="Up one folder" disabled={!listing?.parent}
                  onClick={() => setPath(listing.parent)}>
            <ArrowUp size={14} />
          </button>
          <input className="dm-input dm-input-sm dm-mono" value={path} spellCheck={false}
                 placeholder="/path/to/folder" onChange={(e) => setPath(e.target.value)}
                 onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } }} />
        </div>

        <div className="dm-export-dirs">
          {browseErr && <div className="dm-error-text dm-small dm-export-note">{browseErr}</div>}
          {willCreate && (
            <div className="dm-muted dm-small dm-export-note">
              New folder — will be created inside <span className="dm-mono">{listing.path}</span>
            </div>
          )}
          {listing?.dirs.map((d) => (
            <button key={d} className="dm-export-dir" onClick={() => setPath(join(listing.path, d))}
                    title={join(listing.path, d)}>
              <Folder size={14} /> <span>{d}</span>
            </button>
          ))}
          {listing && !listing.dirs.length && !willCreate && (
            <div className="dm-muted dm-small dm-export-note">No sub-folders.</div>
          )}
        </div>

        <div className="dm-export-opts">
          <label className="dm-field">
            <span>Into a new folder <span className="dm-muted">(optional)</span></span>
            <input className="dm-input dm-input-sm" value={subfolder} placeholder="e.g. Door hits"
                   onChange={(e) => setSubfolder(e.target.value)}
                   onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } }} />
          </label>
          <label className="dm-field">
            <span>If a file already exists</span>
            <select className="dm-input dm-input-sm" value={conflict} onChange={(e) => setConflict(e.target.value)}>
              {CONFLICTS.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
            </select>
          </label>
          <div className="dm-field">
            <span>Layout</span>
            <div className="dm-segmented">
              <button className={`dm-seg ${layout === 'flat' ? 'dm-seg--active' : ''}`} onClick={() => setLayout('flat')}
                      title="All files side by side in one folder">Flat</button>
              <button className={`dm-seg ${layout === 'folders' ? 'dm-seg--active' : ''}`} onClick={() => setLayout('folders')}
                      title="Recreate each file's folder path from its library">Keep library folders</button>
            </div>
          </div>
        </div>

        {(err || readOnly) && <div className="dm-error-box dm-small">{err || `${listing.path} is not writable`}</div>}

        <div className="dm-export-foot">
          <span className="dm-mono dm-small dm-export-final" title={finalPath}>{finalPath ? `→ ${finalPath}` : ''}</span>
          <button className="dm-btn" onClick={onClose}>Cancel</button>
          <button className="dm-btn dm-btn-primary" onClick={submit} disabled={!dest || busy || readOnly}>
            <Download size={14} /> Export {target.count > 1 ? target.count.toLocaleString() : ''}
          </button>
        </div>
      </div>
    </div>
  );
}
