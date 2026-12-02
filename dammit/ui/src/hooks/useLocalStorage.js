import { useState, useEffect } from 'react';

/** useState persisted to localStorage (keys are prefixed dammit_ by callers). */
export function useLocalStorage(key, initial) {
  const [value, setValue] = useState(() => {
    try {
      const raw = localStorage.getItem(key);
      if (raw == null) return initial;
      const parsed = JSON.parse(raw);
      // Merge objects so settings added in an update get their defaults.
      if (initial && typeof initial === 'object' && !Array.isArray(initial)) {
        return { ...initial, ...parsed };
      }
      return parsed;
    } catch (_) {
      return initial;
    }
  });
  useEffect(() => {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* quota / private */ }
  }, [key, value]);
  return [value, setValue];
}
