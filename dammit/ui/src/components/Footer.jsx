/**
 * Footer — tabs, the active background job, and system actions (FUK layout).
 */
import { TABS } from '../utils/constants';
import { DammitMark, Terminal, Square, Cpu } from './Icons';

export default function Footer({ activeTab, setActiveTab, job, onCancel, onOpenConsole, onUnload }) {
  const running = job && (job.status === 'queued' || job.status === 'running');
  const pct = job ? Math.round((job.progress || 0) * 100) : 0;
  return (
    <footer className="dm-footer">
      <div className="dm-footer-brand">
        <DammitMark />
        <span>DAMMIT</span>
      </div>

      <nav className="dm-footer-tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            className={`dm-tab ${activeTab === t.id ? 'dm-tab--active' : ''}`}
            onClick={() => setActiveTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <div className="dm-footer-job">
        {job ? (
          <>
            <div className="dm-footer-job-text">
              <span className={`dm-badge dm-badge--${job.status}`}>{job.type}</span>
              <span className="dm-footer-phase" title={job.phase}>
                {running ? job.phase : job.status}
              </span>
              {running && job.total_steps > 0 && (
                <span className="dm-muted">{job.current_step.toLocaleString()}/{job.total_steps.toLocaleString()}</span>
              )}
            </div>
            <div className="dm-progress"><div className="dm-progress-fill" style={{ width: `${running ? pct : 100}%` }} /></div>
            {running && (
              <button className="dm-btn dm-btn-icon" onClick={onCancel} title="Cancel job"><Square size={12} /></button>
            )}
          </>
        ) : <span className="dm-muted">No jobs running</span>}
        <button className="dm-btn dm-btn-icon" onClick={onOpenConsole} title="Job console" disabled={!job}>
          <Terminal size={14} />
        </button>
        <button className="dm-btn dm-btn-icon" onClick={onUnload} title="Unload models (CLAP and diffusion pipelines) from RAM/VRAM">
          <Cpu size={14} />
        </button>
      </div>
    </footer>
  );
}
