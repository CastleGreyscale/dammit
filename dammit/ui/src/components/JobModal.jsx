/**
 * JobModal — live console for the active background job (cf. FUK's GenerationModal).
 */
import { useEffect, useRef } from 'react';
import { X, Square } from './Icons';

export default function JobModal({ isOpen, job, onClose, onCancel }) {
  const endRef = useRef(null);
  const boxRef = useRef(null);
  const log = job?.console_log || [];

  useEffect(() => {
    const box = boxRef.current;
    if (box && box.scrollHeight - box.scrollTop - box.clientHeight < 120) {
      endRef.current?.scrollIntoView({ block: 'end' });
    }
  }, [log.length]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isOpen, onClose]);

  if (!isOpen || !job) return null;
  const running = job.status === 'queued' || job.status === 'running';
  const pct = Math.round((job.progress || 0) * 100);

  return (
    <div className="dm-modal-backdrop" onClick={onClose}>
      <div className="dm-modal" onClick={(e) => e.stopPropagation()}>
        <div className="dm-modal-header">
          <div>
            <h3>{job.type} <span className={`dm-badge dm-badge--${job.status}`}>{job.status}</span></h3>
            <div className="dm-muted">{job.phase}{job.total_steps > 0 && ` — ${job.current_step.toLocaleString()} / ${job.total_steps.toLocaleString()}`}</div>
          </div>
          <div className="dm-row">
            {running && <button className="dm-btn dm-btn-danger" onClick={onCancel}><Square size={12} /> Cancel</button>}
            <button className="dm-btn dm-btn-icon" onClick={onClose}><X /></button>
          </div>
        </div>
        <div className="dm-progress dm-progress--lg"><div className="dm-progress-fill" style={{ width: `${running ? pct : 100}%` }} /></div>
        {job.error && <div className="dm-error-box">{job.error}</div>}
        <div className="dm-console" ref={boxRef}>
          {log.map((l, i) => (
            <div key={i} className={`dm-console-line dm-console-line--${l.level}`}>{l.line}</div>
          ))}
          <div ref={endRef} />
        </div>
      </div>
    </div>
  );
}
