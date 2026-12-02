/**
 * UcsTree — UCS categories present in the library, with counts. Click to filter.
 */
import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight } from './Icons';

export default function UcsTree({ tree, selected, onSelect }) {
  const [open, setOpen] = useState({});
  const [q, setQ] = useState('');

  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return tree;
    return tree
      .map((c) => {
        const catHit = c.category.toLowerCase().includes(needle);
        const subs = catHit ? c.subs : c.subs.filter((s) =>
          (s.subcategory || '').toLowerCase().includes(needle) || (s.catid || '').toLowerCase().includes(needle));
        return subs.length ? { ...c, subs } : null;
      })
      .filter(Boolean);
  }, [tree, q]);

  const isSel = (kind, v) => selected && selected.kind === kind && selected.value === v;

  return (
    <div className="dm-card dm-ucs-card">
      <div className="dm-card-header">
        <h4>Categories</h4>
        {selected && <button className="dm-link" onClick={() => onSelect(null)}>clear</button>}
      </div>
      <input className="dm-input dm-input-sm" placeholder="Filter categories" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="dm-ucs-tree">
        {visible.length === 0 && <div className="dm-muted dm-small">No categories yet — scan a library.</div>}
        {visible.map((c) => {
          const expanded = open[c.category] || !!q.trim();
          return (
            <div key={c.category}>
              <div className={`dm-ucs-node ${isSel('category', c.category) ? 'dm-ucs-node--sel' : ''}`}>
                <button className="dm-ucs-toggle" onClick={() => setOpen((o) => ({ ...o, [c.category]: !o[c.category] }))}>
                  {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                </button>
                <button className="dm-ucs-name" onClick={() => onSelect({ kind: 'category', value: c.category, label: c.category })}>
                  {c.category}
                </button>
                <span className="dm-muted dm-small">{c.n.toLocaleString()}</span>
              </div>
              {expanded && c.subs.map((s) => (
                <div key={`${c.category}/${s.subcategory}/${s.catid}`}
                  className={`dm-ucs-node dm-ucs-node--sub ${isSel('catid', s.catid) ? 'dm-ucs-node--sel' : ''}`}>
                  <button className="dm-ucs-name" disabled={!s.catid}
                    onClick={() => onSelect({ kind: 'catid', value: s.catid, label: `${c.category} › ${s.subcategory}` })}
                    title={s.catid || 'free-text category (not UCS)'}>
                    {s.subcategory || '—'}
                  </button>
                  <span className="dm-muted dm-small">{s.n.toLocaleString()}</span>
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}
