import { useEffect, useState } from 'react';
import { fetchDefaults } from '../utils/api';

/**
 * defaults.json's `ui` section (served by /api/config/defaults; the backend
 * fills in built-in values for anything a config lacks). Fetched once per page
 * load and shared; components re-render when it arrives.
 */
const FALLBACK = { prompt_font_px: 14 };
let cached = null;
let pending = null;

export function useUiDefaults() {
  const [ui, setUi] = useState(cached || FALLBACK);
  useEffect(() => {
    if (cached) return undefined;
    let alive = true;
    pending ??= fetchDefaults()
      .then((d) => { cached = { ...FALLBACK, ...(d?.ui || {}) }; return cached; })
      .catch(() => { pending = null; return FALLBACK; });
    pending.then((v) => { if (alive) setUi(v); });
    return () => { alive = false; };
  }, []);
  return ui;
}
