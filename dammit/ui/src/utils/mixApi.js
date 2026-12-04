/**
 * Mix tab API client (M4).
 */
import { apiFetch } from './api';

export const getSessions = () => apiFetch('/mix/sessions');
export const analyze = (sid, render) => apiFetch(`/mix/sessions/${sid}/analyze${render != null ? `?render=${render}` : ''}`);
export const getExports = (sid) => apiFetch(`/mix/sessions/${sid}/exports`);
export const startExport = (sid, req) =>
  apiFetch(`/mix/sessions/${sid}/export`, { method: 'POST', body: JSON.stringify(req) });
export const exportUrl = (sid, n, file) => `/api/mix/sessions/${sid}/exports/${n}/${file}`;
