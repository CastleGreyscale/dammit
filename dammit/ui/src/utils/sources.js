/**
 * Audio source keys shared by the audition player and waveforms.
 *
 * A key names a sound the backend can serve:
 *   123            library file (catalog id; plain numbers, as in M1)
 *   'gen:<id>'     a generation
 *   'up:<token>'   an uploaded clip (Generate tab input)
 *   'm:<sid>:<name>' a match session's stem or render (source, effects, render-2-mix, …)
 *   'x:<sid>:<n>:<file>' a Mix export's file (mix.wav, dialogue.wav, effects.wav)
 *
 * The backend resolves every key itself; no client path ever reaches it.
 */
import { API_URL } from './constants';

export const genKey = (id) => `gen:${id}`;
export const uploadKey = (token) => `up:${token}`;
export const matchKey = (sid, name) => `m:${sid}:${name}`;
export const exportKey = (sid, n, file) => `x:${sid}:${n}:${file}`;

function matchParts(key) {
  const [, sid, name] = key.split(':');
  return [sid, name];
}

export function audioSrc(key) {
  if (typeof key === 'string' && key.startsWith('x:')) { const [, sid, n, f] = key.split(':'); return `${API_URL}/mix/sessions/${sid}/exports/${n}/${f}`; }
  if (typeof key === 'string' && key.startsWith('m:')) { const [sid, name] = matchParts(key); return `${API_URL}/match/sessions/${sid}/audio/${name}`; }
  if (typeof key === 'string' && key.startsWith('gen:')) return `${API_URL}/generate/audio/${key.slice(4)}`;
  if (typeof key === 'string' && key.startsWith('up:')) return `${API_URL}/generate/upload/${key.slice(3)}/audio`;
  return `${API_URL}/library/audio/${key}`;
}

export function peaksSrc(key, buckets) {
  if (typeof key === 'string' && key.startsWith('x:')) { const [, sid, n, f] = key.split(':'); return `${API_URL}/mix/sessions/${sid}/exports/${n}/peaks/${f}?buckets=${buckets}`; }
  if (typeof key === 'string' && key.startsWith('m:')) { const [sid, name] = matchParts(key); return `${API_URL}/match/sessions/${sid}/peaks/${name}?buckets=${buckets}`; }
  if (typeof key === 'string' && key.startsWith('gen:')) return `${API_URL}/generate/peaks/${key.slice(4)}?buckets=${buckets}`;
  if (typeof key === 'string' && key.startsWith('up:')) return `${API_URL}/generate/upload/${key.slice(3)}/peaks?buckets=${buckets}`;
  return `${API_URL}/library/peaks/${key}?buckets=${buckets}`;
}

/** The source key for a Generate-tab input ref ({kind, id}). */
export function inputKey(input) {
  if (!input) return null;
  if (input.kind === 'generation') return genKey(input.id);
  if (input.kind === 'upload') return uploadKey(input.id);
  return Number(input.id);
}
