/**
 * Generate tab API client (M2).
 */
import { apiFetch } from './api';

export const getModels = () => apiFetch('/generate/models');
export const startGenerate = (req) =>
  apiFetch('/generate', { method: 'POST', body: JSON.stringify(req) });
export const getHistory = (limit = 200) => apiFetch(`/generate/history?limit=${limit}`);
export const deleteGeneration = (id) => apiFetch(`/generate/item/${id}`, { method: 'DELETE' });
export const unloadPipelines = () => apiFetch('/generate/unload', { method: 'POST' });

export function uploadInput(file) {
  const fd = new FormData();
  fd.append('file', file);
  return apiFetch('/generate/upload', { method: 'POST', body: fd });
}
