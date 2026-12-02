/**
 * Core API client: config, jobs, SSE progress.
 */
import { API_URL } from './constants';

export async function apiFetch(path, options = {}) {
  const res = await fetch(`${API_URL}${path}`, {
    headers: options.body && !(options.body instanceof FormData)
      ? { 'Content-Type': 'application/json' } : undefined,
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === 'string' ? j.detail : (j.detail?.message || JSON.stringify(j.detail));
    } catch (_) { /* not JSON */ }
    const err = new Error(detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const fetchDefaults = () => apiFetch('/config/defaults');
export const getJob = (id) => apiFetch(`/status/${id}`);
export const cancelJob = (id) => apiFetch(`/cancel/${id}`, { method: 'POST' });
export const listJobs = (type) => apiFetch(`/jobs${type ? `?type=${type}` : ''}`);

/**
 * Open an SSE stream for a job. Same contract as FUK's createProgressStream.
 */
export function createProgressStream(jobId, onProgress, onDone, onError) {
  const es = new EventSource(`${API_URL}/progress/${jobId}`);
  es.onmessage = (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (_) { return; }
    if (data.status === 'complete' || data.status === 'failed' || data.status === 'cancelled') {
      onDone(data);
      es.close();
    } else {
      onProgress(data);
    }
  };
  es.onerror = () => {
    if (es.readyState === EventSource.CLOSED) onError('Connection lost');
  };
  return es;
}
