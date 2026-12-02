/**
 * IndexStatusCard — library roots, index stats, Scan / Embed.
 */
import { useState } from 'react';
import { addRoot, removeRoot } from '../utils/libraryApi';
import { formatHours } from '../utils/helpers';
import { Plus, Trash, Refresh, Sparkles, Offline, Folder } from './Icons';

export default function IndexStatusCard({ status, jobRunning, onScan, onEmbed, onChanged }) {
  const [adding, setAdding] = useState(false);
  const [path, setPath] = useState('');
  const [label, setLabel] = useState('');
  const [err, setErr] = useState(null);

  const stats = status?.stats || {};
  const roots = status?.roots || [];
  const pendingEmbed = Math.max(0, (stats.files || 0) - (stats.embedded || 0) - (stats.embed_errors || 0));

  const submit = async (e) => {
    e.preventDefault();
    setErr(null);
    try {
      const r = await addRoot(path.trim(), label.trim() || null);
      if (!r.exists) setErr('Added — but that path does not exist right now (it will show offline).');
      setPath(''); setLabel(''); setAdding(false);
      onChanged();
    } catch (ex) { setErr(ex.message); }
  };

  const remove = async (p) => {
    try { await removeRoot(p); onChanged(); } catch (ex) { setErr(ex.message); }
  };

  return (
    <div className="dm-card dm-index-card">
      <div className="dm-card-header">
        <h4>Library</h4>
        <button className="dm-btn dm-btn-icon" title="Add library root" onClick={() => setAdding((a) => !a)}><Plus /></button>
      </div>

      {adding && (
        <form className="dm-root-form" onSubmit={submit}>
          <input className="dm-input" placeholder="/path/to/BOOM" value={path} onChange={(e) => setPath(e.target.value)} autoFocus />
          <input className="dm-input" placeholder="Label (optional)" value={label} onChange={(e) => setLabel(e.target.value)} />
          <button className="dm-btn dm-btn-primary" type="submit" disabled={!path.trim()}>Add root</button>
        </form>
      )}
      {err && <div className="dm-error-box dm-small">{err}</div>}

      <ul className="dm-roots">
        {roots.length === 0 && <li className="dm-muted dm-small">No roots yet. Add your BOOM folder with +.</li>}
        {roots.map((r) => (
          <li key={r.id} className={`dm-root ${r.online ? '' : 'dm-root--offline'}`} title={r.path}>
            {r.online ? <Folder size={14} /> : <Offline size={14} />}
            <span className="dm-root-label">{r.label}</span>
            <span className="dm-muted dm-small">{(r.file_count || 0).toLocaleString()}</span>
            <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Remove root (catalog rows are kept, hidden)" onClick={() => remove(r.path)}><Trash size={12} /></button>
          </li>
        ))}
      </ul>

      <dl className="dm-stats">
        <div><dt>Files</dt><dd>{(stats.files || 0).toLocaleString()}</dd></div>
        <div><dt>Duration</dt><dd>{formatHours(stats.total_duration)}</dd></div>
        <div><dt>UCS tagged</dt><dd>{(stats.ucs_tagged || 0).toLocaleString()}</dd></div>
        <div><dt>Embedded</dt><dd>{(stats.embedded || 0).toLocaleString()}</dd></div>
        {stats.missing > 0 && <div><dt>Missing</dt><dd className="dm-warn">{stats.missing.toLocaleString()}</dd></div>}
        {stats.errors > 0 && <div><dt>Unreadable</dt><dd className="dm-warn">{stats.errors.toLocaleString()}</dd></div>}
      </dl>

      <div className="dm-row dm-index-actions">
        <button className="dm-btn" onClick={onScan} disabled={jobRunning || roots.length === 0} title="Find new, changed, moved and missing files">
          <Refresh size={14} /> Scan
        </button>
        <button className="dm-btn dm-btn-primary" onClick={onEmbed} disabled={jobRunning || pendingEmbed === 0} title="CLAP-embed files for search by sound">
          <Sparkles size={14} /> Embed{pendingEmbed > 0 ? ` ${pendingEmbed.toLocaleString()}` : ''}
        </button>
      </div>
    </div>
  );
}
