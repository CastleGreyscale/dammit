/**
 * DAMMIT — Diffusion Audio Matching, Mixing & Indexing Toolkit
 *
 * One tab rendered at a time (FUK pattern). The app owns the index job
 * (scan / embed) so the footer can show it from any tab, and reattaches to a
 * job that's already running when the page is reloaded.
 */
import { useCallback, useEffect, useState } from 'react';
import LibraryTab from './tabs/LibraryTab';
import PlaceholderTab from './tabs/PlaceholderTab';
import Footer from './components/Footer';
import JobModal from './components/JobModal';
import { useJob } from './hooks/useJob';
import { useLocalStorage } from './hooks/useLocalStorage';
import * as lib from './utils/libraryApi';

export default function App() {
  const [activeTab, setActiveTab] = useLocalStorage('dammit_active_tab', 'library');
  const [status, setStatus] = useState(null);
  const [serverError, setServerError] = useState(null);
  const [consoleOpen, setConsoleOpen] = useState(false);

  const refreshStatus = useCallback(async () => {
    try {
      setStatus(await lib.getStatus());
      setServerError(null);
    } catch (e) {
      setServerError(e.message);
    }
  }, []);

  const indexJob = useJob({ onDone: refreshStatus });

  // Initial load; reattach to an index job left running by a previous page.
  useEffect(() => {
    lib.getStatus().then((s) => {
      setStatus(s);
      if (s.running_job) indexJob.attach(s.running_job);
    }).catch((e) => setServerError(e.message));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep counts fresh while a job runs.
  useEffect(() => {
    if (!indexJob.running) return undefined;
    const t = setInterval(refreshStatus, 3000);
    return () => clearInterval(t);
  }, [indexJob.running, refreshStatus]);

  const startIndexJob = useCallback(async (kind) => {
    try {
      const r = kind === 'scan' ? await lib.startScan() : await lib.startEmbed();
      indexJob.attach(r.job_id);
    } catch (e) {
      if (e.status === 409) refreshStatus();
      setServerError(e.message);
    }
  }, [indexJob, refreshStatus]);

  return (
    <div className="dm-app">
      {serverError && (
        <div className="dm-banner">
          {serverError}
          <button className="dm-link" onClick={() => setServerError(null)}>dismiss</button>
        </div>
      )}
      <main className="dm-content">
        {activeTab === 'library' ? (
          <LibraryTab
            status={status}
            refreshStatus={refreshStatus}
            indexJob={indexJob.job}
            startIndexJob={startIndexJob}
          />
        ) : (
          <PlaceholderTab tab={activeTab} />
        )}
      </main>
      <Footer
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        job={indexJob.job}
        onCancel={indexJob.cancel}
        onOpenConsole={() => setConsoleOpen(true)}
        onUnload={() => lib.unloadModel().then(refreshStatus)}
      />
      <JobModal isOpen={consoleOpen} job={indexJob.job} onClose={() => setConsoleOpen(false)} onCancel={indexJob.cancel} />
    </div>
  );
}
