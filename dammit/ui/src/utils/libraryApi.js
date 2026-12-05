/**
 * Library API client.
 */
import { API_URL } from './constants';
import { apiFetch } from './api';
import { peaksSrc } from './sources';

export const getStatus = () => apiFetch('/library/status');
export const addRoot = (path, label) =>
  apiFetch('/library/roots', { method: 'POST', body: JSON.stringify({ path, label }) });
export const removeRoot = (path) =>
  apiFetch(`/library/roots?path=${encodeURIComponent(path)}`, { method: 'DELETE' });
export const startScan = (rootIds) =>
  apiFetch('/library/scan', { method: 'POST', body: JSON.stringify({ root_ids: rootIds || null }) });
export const startEmbed = (retryErrors = false) =>
  apiFetch('/library/embed', { method: 'POST', body: JSON.stringify({ retry_errors: retryErrors }) });
export const unloadModel = () => apiFetch('/library/unload', { method: 'POST' });

export const search = (text, mode, filters, limit) =>
  apiFetch('/library/search', { method: 'POST', body: JSON.stringify({ text, mode, filters, limit }) });
export const similar = (fileId, filters, limit) =>
  apiFetch('/library/similar', { method: 'POST', body: JSON.stringify({ file_id: fileId, filters, limit }) });
export function searchByAudio(file, filters, limit) {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('filters', JSON.stringify(filters || {}));
  if (limit) fd.append('limit', String(limit));
  return apiFetch('/library/search-by-audio', { method: 'POST', body: fd });
}

export const getFile = (id) => apiFetch(`/library/file/${id}`);
export const getUcsTree = () => apiFetch('/library/ucs-tree');
export const getLibraries = () => apiFetch('/library/libraries');

export const audioUrl = (id) => `${API_URL}/library/audio/${id}`;

// Peaks are cached per (file, buckets) and fetched with limited concurrency:
// each one may read a large file from a network share.
const peakCache = new Map();
const queue = [];
let active = 0;
const MAX_ACTIVE = 4;

function pump() {
  while (active < MAX_ACTIVE && queue.length) {
    const job = queue.shift();
    if (job.cancelled) continue;
    active++;
    fetch(peaksSrc(job.id, job.buckets))
      .then(r => (r.ok ? r.json() : null))
      .then(job.resolve, () => job.resolve(null))
      .finally(() => { active--; pump(); });
  }
}

export function getPeaks(id, buckets = 200) {
  const key = `${id}:${buckets}`;
  if (peakCache.has(key)) return { promise: peakCache.get(key), cancel: () => {} };
  const job = { id, buckets, cancelled: false };
  const promise = new Promise((resolve) => { job.resolve = resolve; });
  peakCache.set(key, promise);
  promise.then((v) => { if (v == null) peakCache.delete(key); });
  queue.push(job);
  pump();
  return {
    promise,
    cancel: () => {
      if (!job.cancelled && queue.includes(job)) {
        job.cancelled = true;
        peakCache.delete(key);
        job.resolve(null);
      }
    },
  };
}

// ---------------------------------------------------------------- playlists
// Liked is a playlist too (kind 'liked'); liked_id comes back with the list.
const post = (path, body) => apiFetch(path, { method: 'POST', body: JSON.stringify(body || {}) });

export const listPlaylists = () => apiFetch('/library/playlists');
export const createPlaylist = (name, fileIds = [], t = null) =>
  post('/library/playlists', { name, file_ids: fileIds, t });
export const renamePlaylist = (id, name) =>
  apiFetch(`/library/playlists/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) });
export const deletePlaylist = (id) => apiFetch(`/library/playlists/${id}`, { method: 'DELETE' });
export const browsePlaylist = (id, filters) => post(`/library/playlists/${id}/browse`, { filters });
export const addToPlaylist = (id, fileIds, t = null) =>
  post(`/library/playlists/${id}/add`, { file_ids: fileIds, t });
export const removeFromPlaylist = (id, fileIds) =>
  post(`/library/playlists/${id}/remove`, { file_ids: fileIds });
export const movePlaylistItem = (id, fileId, beforeId) =>
  post(`/library/playlists/${id}/move`, { file_id: fileId, before_id: beforeId });
export const filePlaylists = (fileId) => apiFetch(`/library/file/${fileId}/playlists`);

// ---------------------------------------------------------------- export
// Copies the original files on the server; the destination is a server path.
export const browseDirs = (path = '', hidden = false) =>
  apiFetch(`/fs/dirs?path=${encodeURIComponent(path)}${hidden ? '&hidden=true' : ''}`);
export const startExport = ({ fileIds = [], playlistId = null, dest, subfolder, layout, conflict }) =>
  post('/library/export', { file_ids: fileIds, playlist_id: playlistId, dest, subfolder, layout, conflict });
