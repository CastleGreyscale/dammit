/**
 * DAMMIT UI constants. Static values only — user-configurable defaults come
 * from the backend at /api/config/defaults.
 */

// In dev, Vite proxies /api to the backend on :8001.
export const API_URL = '/api';

export const SEARCH_MODES = [
  { id: 'hybrid', label: 'Hybrid', title: 'Metadata + CLAP, fused by rank' },
  { id: 'metadata', label: 'Metadata', title: 'Filenames, descriptions, UCS, keywords' },
  { id: 'semantic', label: 'Sound', title: 'CLAP: what it sounds like, not what it is called' },
];

export const CHANNEL_FILTERS = [
  { id: '', label: 'Any ch' },
  { id: 'mono', label: 'Mono' },
  { id: 'stereo', label: 'Stereo' },
  { id: 'multi', label: 'Multi' },
];

export const TABS = [
  { id: 'library', label: 'Library' },
  { id: 'match', label: 'Match' },
  { id: 'generate', label: 'Generate' },
  { id: 'mix', label: 'Mix' },
];

// dataTransfer type carried by a dragged result row (value: catalog file id).
// Sidebar playlists accept it; a playlist view uses it to reorder.
export const DRAG_FILE_TYPE = 'application/x-dammit-file';
