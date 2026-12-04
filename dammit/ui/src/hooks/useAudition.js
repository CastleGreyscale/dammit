/**
 * useAudition — one shared <audio> element for the whole app.
 *
 * A module-level player so every row, waveform and keyboard shortcut drives
 * the same playback, and starting one sound always stops the last.
 */
import { useEffect, useState } from 'react';
import { audioSrc } from '../utils/sources';

const audio = typeof Audio !== 'undefined' ? new Audio() : null;
const listeners = new Set();
const endedListeners = new Set();
let state = { fileId: null, playing: false, time: 0, duration: 0, error: null };

function emit(patch) {
  state = { ...state, ...patch };
  listeners.forEach((l) => l(state));
}

if (audio) {
  audio.preload = 'auto';
  audio.addEventListener('timeupdate', () => emit({ time: audio.currentTime }));
  audio.addEventListener('durationchange', () => emit({ duration: audio.duration || 0 }));
  audio.addEventListener('play', () => emit({ playing: true, error: null }));
  audio.addEventListener('pause', () => emit({ playing: false }));
  audio.addEventListener('ended', () => {
    emit({ playing: false, time: 0 });
    endedListeners.forEach((l) => l(state.fileId));
  });
  audio.addEventListener('error', () => emit({ playing: false, error: 'Cannot play this file (offline?)' }));
}

export const player = {
  play(fileId, startAt = 0) {
    if (!audio) return;
    if (state.fileId !== fileId) {
      audio.src = audioSrc(fileId);
      emit({ fileId, time: startAt, duration: 0, error: null });
    }
    const go = () => {
      try { audio.currentTime = startAt || 0; } catch (_) { /* not seekable yet */ }
      audio.play().catch(() => {});
    };
    if (audio.readyState >= 1) go();
    else audio.addEventListener('loadedmetadata', go, { once: true });
  },
  toggle(fileId, startAt = 0) {
    if (!audio) return;
    if (state.fileId === fileId && state.playing) audio.pause();
    else if (state.fileId === fileId && audio.src) audio.play().catch(() => {});
    else player.play(fileId, startAt);
  },
  seek(fileId, t) {
    if (state.fileId !== fileId) { player.play(fileId, t); return; }
    try { audio.currentTime = t; } catch (_) { /* ignore */ }
    if (!state.playing) audio.play().catch(() => {});
  },
  /** Subscribe to natural end-of-file (not pause/stop). Returns an unsubscribe. */
  onEnded(fn) {
    endedListeners.add(fn);
    return () => endedListeners.delete(fn);
  },
  stop() {
    if (!audio) return;
    audio.pause();
    try { audio.currentTime = 0; } catch (_) { /* ignore */ }
  },
};

export function useAudition() {
  const [s, setS] = useState(state);
  useEffect(() => {
    listeners.add(setS);
    return () => listeners.delete(setS);
  }, []);
  return s;
}
