/**
 * useJob — follow one background job over SSE.
 *
 * Adapted from FUK's useGeneration: attach(jobId) opens the progress stream,
 * the hook exposes the live job record, and onDone fires once with the final
 * record. Long index jobs don't auto-open a modal; the console is opened on
 * demand.
 */
import { useState, useEffect, useRef, useCallback } from 'react';
import { createProgressStream, cancelJob, getJob } from '../utils/api';

export function useJob({ onDone } = {}) {
  const [jobId, setJobId] = useState(null);
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  useEffect(() => {
    if (!jobId) return undefined;
    let closed = false;
    const es = createProgressStream(
      jobId,
      (data) => { if (!closed) setJob(data); },
      (data) => {
        if (closed) return;
        setJob(data);
        if (data.status === 'failed') setError(data.error || 'Job failed');
        onDoneRef.current?.(data);
      },
      async (msg) => {
        // The stream dropped (server restart, idle timeout): fall back to one status read.
        try {
          const data = await getJob(jobId);
          if (!closed) setJob(data);
        } catch (_) {
          if (!closed) setError(msg);
        }
      },
    );
    return () => { closed = true; es.close(); };
  }, [jobId]);

  const attach = useCallback((id) => {
    setError(null);
    setJob(null);
    setJobId(id);
  }, []);

  const cancel = useCallback(async () => {
    if (jobId) {
      try { await cancelJob(jobId); } catch (e) { setError(e.message); }
    }
  }, [jobId]);

  const running = !!job && (job.status === 'queued' || job.status === 'running');
  return { jobId, job, running, error, attach, cancel };
}
