/**
 * Match tab API client (M3).
 */
import { apiFetch } from './api';

const j = (method, body) => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export const getSources = () => apiFetch('/match/sources');
export const findSource = (path) => apiFetch(`/match/sources/find?path=${encodeURIComponent(path)}`);
export const analyze = (req) => apiFetch('/match/analyze', j('POST', req));
export const listSessions = () => apiFetch('/match/sessions');
export const getSession = (sid) => apiFetch(`/match/sessions/${sid}`);
export const deleteSession = (sid) => apiFetch(`/match/sessions/${sid}`, { method: 'DELETE' });
export const decide = (sid, eid, d) => apiFetch(`/match/sessions/${sid}/events/${eid}/decision`, j('PUT', d));
export const rematch = (sid, eid, req) => apiFetch(`/match/sessions/${sid}/events/${eid}/rematch`, j('POST', req));
export const addEvent = (sid, start, end) => apiFetch(`/match/sessions/${sid}/events`, j('POST', { start, end }));
export const deleteEvent = (sid, eid) => apiFetch(`/match/sessions/${sid}/events/${eid}`, { method: 'DELETE' });
export const describe = (sid) => apiFetch(`/match/sessions/${sid}/describe`, { method: 'POST' });
export const render = (sid, req = {}) => apiFetch(`/match/sessions/${sid}/render`, j('POST', req));

export function upload(file) {
  const fd = new FormData();
  fd.append('file', file);
  return apiFetch('/match/upload', { method: 'POST', body: fd });
}
