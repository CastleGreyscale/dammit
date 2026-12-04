/**
 * DAMMIT — Diffusion Audio Matching, Mixing & Indexing Toolkit
 *
 * One tab rendered at a time (FUK pattern). The app owns the long-running
 * jobs: the index job (scan / embed) and the generation job. So the footer
 * can show them from any tab, and reattaches to either when the page reloads.
 * It also carries "Send to Generate" from the Library to the Generate tab.
 */
import { useCallback, useEffect, useState } from 'react';
import LibraryTab from './tabs/LibraryTab';
import GenerateTab from './tabs/GenerateTab';
import MatchTab from './tabs/MatchTab';
import MixTab from './tabs/MixTab';
import Footer from './components/Footer';
import JobModal from './components/JobModal';
import { useJob } from './hooks/useJob';
import { useLocalStorage } from './hooks/useLocalStorage';
import * as lib from './utils/libraryApi';
import * as gen from './utils/generateApi';
import * as match from './utils/matchApi';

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
  const genJob = useJob();
  const matchJob = useJob();
  const mixJob = useJob();
  const [pendingInput, setPendingInput] = useState(null);

  // Initial load; reattach to jobs left running by a previous page.
  useEffect(() => {
    lib.getStatus().then((s) => {
      setStatus(s);
      if (s.running_job) indexJob.attach(s.running_job);
    }).catch((e) => setServerError(e.message));
    gen.getModels().then((m) => { if (m.running_job) genJob.attach(m.running_job); }).catch(() => {});
    match.getSources().then((m) => {
      const running = Object.values(m.running || {});
      if (running.length) matchJob.attach(running[0]);
    }).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const startGenerate = useCallback(async (req) => {
    try {
      const r = await gen.startGenerate(req);
      genJob.attach(r.job_id);
    } catch (e) {
      setServerError(e.message);
    }
  }, [genJob]);

  const startMatchJob = useCallback(async (promise) => {
    try {
      const r = await promise;
      matchJob.attach(r.job_id);
    } catch (e) {
      setServerError(e.message);
    }
  }, [matchJob]);

  const startMixJob = useCallback(async (promise) => {
    try {
      const r = await promise;
      mixJob.attach(r.job_id);
    } catch (e) {
      setServerError(e.message);
    }
  }, [mixJob]);

  const sendToGenerate = useCallback((file) => {
    setPendingInput({ kind: 'library', id: file.id, name: file.filename, duration: file.duration });
    setActiveTab('generate');
  }, [setActiveTab]);

  // The footer follows whichever job is running, else whichever finished last.
  const all = [genJob, matchJob, mixJob, indexJob];
  const footer = all.find((j) => j.running)
    || all.reduce((a, b) => ((b.job?.updated_at || 0) > (a.job?.updated_at || 0) ? b : a));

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
            onSendToGenerate={sendToGenerate}
          />
        ) : activeTab === 'match' ? (
          <MatchTab matchJob={matchJob} startJob={startMatchJob} onError={setServerError} />
        ) : activeTab === 'mix' ? (
          <MixTab mixJob={mixJob} startJob={startMixJob} onError={setServerError} />
        ) : activeTab === 'generate' ? (
          <GenerateTab
            genJob={genJob}
            startGenerate={startGenerate}
            pendingInput={pendingInput}
            clearPendingInput={() => setPendingInput(null)}
            onError={setServerError}
          />
        ) : (
          null
        )}
      </main>
      <Footer
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        job={footer.job}
        onCancel={footer.cancel}
        onOpenConsole={() => setConsoleOpen(true)}
        onUnload={() => Promise.all([lib.unloadModel(), gen.unloadPipelines()]).then(refreshStatus)}
      />
      <JobModal isOpen={consoleOpen} job={footer.job} onClose={() => setConsoleOpen(false)} onCancel={footer.cancel} />
    </div>
  );
}
