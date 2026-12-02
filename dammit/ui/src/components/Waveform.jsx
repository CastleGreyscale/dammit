/**
 * Waveform — canvas min/max envelope with playhead, match marker and click-to-seek.
 */
import { useEffect, useRef, useState } from 'react';
import { getPeaks } from '../utils/libraryApi';
import { player, useAudition } from '../hooks/useAudition';

export default function Waveform({
  fileId, duration, buckets = 200, height = 32, matchT = null, interactive = true, className = '',
  normalize = false,
}) {
  const canvasRef = useRef(null);
  const [peaks, setPeaks] = useState(null);
  const [failed, setFailed] = useState(false);
  const audition = useAudition();
  const isCurrent = audition.fileId === fileId;
  const progress = isCurrent && duration ? Math.min(1, audition.time / duration) : null;

  useEffect(() => {
    let alive = true;
    setPeaks(null);
    setFailed(false);
    const req = getPeaks(fileId, buckets);
    req.promise.then((d) => {
      if (!alive) return;
      if (d?.peaks) setPeaks(d.peaks); else setFailed(true);
    });
    return () => { alive = false; req.cancel(); };
  }, [fileId, buckets]);

  useEffect(() => {
    const c = canvasRef.current;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth;
    const h = c.clientHeight;
    c.width = Math.max(1, Math.floor(w * dpr));
    c.height = Math.max(1, Math.floor(h * dpr));
    const ctx = c.getContext('2d');
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);
    const style = getComputedStyle(c);
    const played = style.getPropertyValue('--wave-played').trim() || '#2dd4bf';
    const idle = style.getPropertyValue('--wave-idle').trim() || '#64748b';
    const mid = h / 2;
    if (!peaks) {
      ctx.fillStyle = idle;
      ctx.globalAlpha = 0.35;
      ctx.fillRect(0, mid - 0.5, w, 1);
      return;
    }
    const n = peaks.length;
    const barW = w / n;
    // normalize: scale to the file's own peak, for quiet material (a -35 dB
    // scratch track is a flat line at absolute scale). Capped at +30 dB so
    // silence stays silence.
    let scale = 1;
    if (normalize) {
      let m = 0;
      for (const [lo, hi] of peaks) m = Math.max(m, Math.abs(lo), Math.abs(hi));
      scale = m > 0 ? Math.min(1 / m, 31.6) : 1;
    }
    const split = progress == null ? -1 : progress * w;
    for (let i = 0; i < n; i++) {
      const [lo, hi] = peaks[i];
      const x = i * barW;
      const top = mid - Math.max(hi * scale, 0.004) * mid;
      const bot = mid - Math.min(lo * scale, -0.004) * mid;
      ctx.fillStyle = x < split ? played : idle;
      ctx.fillRect(x, top, Math.max(1, barW - (barW > 2 ? 0.5 : 0)), Math.max(1, bot - top));
    }
    // Only mark a match that's inside the file; t=0 is the default, not news.
    if (matchT != null && matchT > 0 && duration) {
      ctx.fillStyle = style.getPropertyValue('--wave-match').trim() || '#f59e0b';
      ctx.fillRect((matchT / duration) * w, 0, 2, h);
    }
    if (split >= 0) {
      ctx.fillStyle = '#fff';
      ctx.fillRect(split, 0, 1, h);
    }
  }, [peaks, progress, matchT, duration, height, normalize]);

  const onClick = (e) => {
    if (!interactive || !duration) return;
    e.stopPropagation();
    const r = e.currentTarget.getBoundingClientRect();
    player.seek(fileId, ((e.clientX - r.left) / r.width) * duration);
  };

  return (
    <canvas
      ref={canvasRef}
      className={`dm-waveform ${failed ? 'dm-waveform--failed' : ''} ${className}`}
      style={{ height }}
      onClick={onClick}
      title={failed ? 'Waveform unavailable (file offline?)' : undefined}
    />
  );
}
