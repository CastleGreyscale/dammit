/**
 * GenerateTab — DiffSynth audio models (M2).
 *
 * Left: the request form. Modes come from the model's registry entry:
 *   t2a        prompt → new sound of N seconds
 *   retake     regenerate the marked regions of an input, keep the rest
 *   variation  re-noise an input part-way and denoise it again (a related, new take)
 * Right: every generation on disk, newest first. Play, reuse its settings,
 * use it as the next input, drag it out to a DAW, or delete it.
 *
 * Inputs come from a dropped file, a Library selection ("Send to Generate")
 * or an earlier generation. The backend only ever sees an id for them.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import * as gen from '../utils/generateApi';
import { genKey, inputKey } from '../utils/sources';
import { formatDuration, formatTime } from '../utils/helpers';
import { useLocalStorage } from '../hooks/useLocalStorage';
import { useUiDefaults } from '../hooks/useUiDefaults';

// Prompt text size (px). The rest of the UI is deliberately small; prompts are
// what you read and edit closely, so they get their own size. Default comes
// from defaults.json `ui.prompt_font_px`; moving the slider keeps a size in
// this browser (null = follow the config), double-click resets it. Same
// control as FUK's prompt panel.
const PROMPT_FONT_MIN = 11;
const PROMPT_FONT_MAX = 22;
import { player, useAudition } from '../hooks/useAudition';
import Waveform from '../components/Waveform';
import RegionEditor from '../components/RegionEditor';
import { Play, Pause, Sparkles, Trash, Upload, X, Refresh } from '../components/Icons';

const MODE_INFO = {
  t2a: { label: 'Text → Audio', help: 'Describe a sound; get a new one.' },
  retake: { label: 'Retake', help: 'Drag over the input to mark regions to regenerate. Everything else is kept.' },
  t2m: { label: 'Text → Music', help: 'Describe the music (genre, instruments, mood). Lyrics with [Verse]/[Chorus] tags, or [Instrumental].' },
  cover: { label: 'Cover', help: 'Restyle the input from the prompt while keeping its structure. Cover strength = how many steps follow the input.' },
  repaint: { label: 'Repaint', help: 'Drag over the input to mark ranges to regenerate; the rest is kept (level-matched).' },
  variation: { label: 'Variation', help: 'Mix noise into the input and denoise it again: a new take on the same sound. Strength is the share of noise: about 0.2 stays close, 0.8 and up is mostly new.' },
};

const DEFAULT_FORM = {
  model: '',
  mode: 't2a',
  prompt: '',
  negative: null,          // null = model default
  duration: 5,
  strength: 0.6,
  steps: '',
  cfg: '',
  seed: '',
  batch: 1,
  vramPreset: '',
  keepOriginal: true,
  lyrics: '',
  bpm: '',
  keyscale: '',
  timesignature: '',
  language: '',
  coverStrength: 0.5,
  musicDuration: 30,
};

const INPUT_MODES = new Set(['retake', 'variation', 'cover', 'repaint']);
const REGION_MODES = new Set(['retake', 'variation', 'repaint']);

function seedText(s) { return s === '' || s == null ? 'random' : s; }

export default function GenerateTab({ genJob, startGenerate, pendingInput, clearPendingInput, onError }) {
  const [form, setForm] = useLocalStorage('dammit_generate_form', DEFAULT_FORM);
  const [input, setInput] = useLocalStorage('dammit_generate_input', null);  // {kind,id,name,duration,start}
  const uiDefaults = useUiDefaults();
  const [storedFontPx, setPromptFontPx] = useLocalStorage('dammit_prompt_font_px', null);
  const promptFontPx = Math.min(PROMPT_FONT_MAX, Math.max(PROMPT_FONT_MIN,
    Number(storedFontPx) || Number(uiDefaults.prompt_font_px) || 14));
  const [regions, setRegions] = useState([]);
  const [models, setModels] = useState(null);
  const [history, setHistory] = useState([]);
  const [selected, setSelected] = useState(null);
  const [dragOver, setDragOver] = useState(false);
  const audition = useAudition();
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));

  const loadModels = useCallback(() => gen.getModels().then(setModels).catch((e) => onError(e.message)), [onError]);
  const loadHistory = useCallback(() => gen.getHistory().then((d) => setHistory(d.generations)).catch(() => {}), []);
  useEffect(() => { loadModels(); loadHistory(); }, [loadModels, loadHistory]);

  // A finished job adds to the history; select the newest take.
  const lastJobDone = genJob.job && genJob.job.status === 'complete' ? genJob.job.id : null;
  useEffect(() => {
    if (!lastJobDone) return;
    loadHistory().then(() => {
      const g = genJob.job?.outputs?.generation;
      if (g) setSelected(g.id);
    });
  }, [lastJobDone]); // eslint-disable-line react-hooks/exhaustive-deps

  // Library → "Send to Generate".
  useEffect(() => {
    if (!pendingInput) return;
    setInput({ ...pendingInput, start: 0 });
    setRegions([]);
    if (!INPUT_MODES.has(mode)) set({ mode: modes.find((m) => INPUT_MODES.has(m)) || mode });
    clearPendingInput();
  }, [pendingInput]); // eslint-disable-line react-hooks/exhaustive-deps

  const model = useMemo(() => {
    const list = models?.models || [];
    return list.find((m) => m.key === form.model) || list.find((m) => m.installed && m.enabled) || list[0] || null;
  }, [models, form.model]);
  const maxS = model?.max_seconds || 20;
  const defaults = model?.defaults || {};
  const modes = model?.modes || ['t2a'];
  const mode = modes.includes(form.mode) ? form.mode : modes[0];
  const needsInput = INPUT_MODES.has(mode);
  const fields = new Set(model?.fields || []);
  const inputStart = Number(input?.start || 0);
  const inputLen = input ? Math.max(0, Math.min(maxS, (input.duration || 0) - inputStart)) : 0;
  const running = genJob.running;

  const problems = [];
  if (!model) problems.push('No models in models.json');
  else if (!model.installed) problems.push(`Weights missing: ${model.missing.join(', ')}`);
  if (!form.prompt.trim()) problems.push('Write a prompt');
  if (needsInput && !input) problems.push('Choose an input sound');
  const inWindow = regions.some(([a, b]) => Math.min(b, inputStart + inputLen) - Math.max(a, inputStart) > 0.02);
  if ((mode === 'retake' || mode === 'repaint') && !inWindow) problems.push(regions.length ? 'No region inside the used window' : 'Mark at least one region to retake');

  const submit = async () => {
    if (problems.length || running) return;
    const req = {
      model: model.key,
      mode,
      prompt: form.prompt,
      negative_prompt: form.negative == null ? undefined : form.negative,
      seed: form.seed === '' ? undefined : Number(form.seed),
      steps: form.steps === '' ? undefined : Number(form.steps),
      cfg_scale: form.cfg === '' ? undefined : Number(form.cfg),
      vram_preset: form.vramPreset || undefined,
      batch: Number(form.batch) || 1,
    };
    if (mode === 't2a') req.duration = Number(form.duration);
    if (mode === 't2m') req.duration = Number(form.musicDuration);
    if (fields.has('lyrics') && form.lyrics.trim()) req.lyrics = form.lyrics;
    if (fields.has('bpm') && form.bpm !== '') req.bpm = Number(form.bpm);
    if (fields.has('keyscale') && form.keyscale) req.keyscale = form.keyscale;
    if (fields.has('timesignature') && form.timesignature) req.timesignature = form.timesignature;
    if (fields.has('vocal_language') && form.language) req.vocal_language = form.language;
    if (needsInput) {
      req.input = { kind: input.kind, id: input.id, start: inputStart, end: inputStart + inputLen, name: input.name };
      // Regions are drawn in file time; the model sees only the crop window.
      const rel = regions
        .map(([a, b]) => [Math.max(a, inputStart) - inputStart, Math.min(b, inputStart + inputLen) - inputStart])
        .filter(([a, b]) => b - a > 0.02);
      if (rel.length && REGION_MODES.has(mode)) req.regions = rel;
      if (mode === 'variation') req.strength = Number(form.strength);
      if (mode === 'cover') { req.cover_strength = Number(form.coverStrength); req.strength = Number(form.strength); }
      if (rel.length) req.keep_original = form.keepOriginal !== false;
    }
    await startGenerate(req);
  };

  const reuse = (g) => {
    const p = g.params || {};
    set({
      model: g.model, mode: p.mode || 't2a', prompt: p.prompt || '',
      negative: p.negative_prompt ?? null, duration: p.duration || form.duration,
      strength: p.strength ?? form.strength, steps: p.steps ?? '', cfg: p.cfg_scale ?? '',
      seed: p.seed ?? '',
      lyrics: p.lyrics && p.lyrics !== '[Instrumental]' ? p.lyrics : '',
      bpm: p.bpm ?? '', keyscale: p.keyscale ?? '', timesignature: p.timesignature ?? '',
      language: p.vocal_language && p.vocal_language !== 'unknown' ? p.vocal_language : '',
      musicDuration: p.mode === 't2m' ? (p.duration || form.musicDuration) : form.musicDuration,
      coverStrength: p.cover_strength ?? form.coverStrength,
    });
    if (g.input) {
      setInput({ kind: g.input.kind, id: g.input.id, name: g.input.label, duration: g.input.file_duration, start: g.input.start || 0 });
      const off = g.input.start || 0;
      setRegions((p.regions || []).map(([a, b]) => [a + off, b + off]));
    }
  };

  const useAsInput = (g) => {
    setInput({ kind: 'generation', id: g.id, name: g.params?.prompt?.slice(0, 60) || g.id, duration: g.duration, start: 0 });
    setRegions([]);
    if (!INPUT_MODES.has(mode)) set({ mode: modes.find((m) => INPUT_MODES.has(m)) || mode });
  };

  const remove = async (g) => {
    try {
      await gen.deleteGeneration(g.id);
      if (audition.fileId === genKey(g.id)) player.stop();
      if (input?.kind === 'generation' && input.id === g.id) setInput(null);
      setHistory((h) => h.filter((x) => x.id !== g.id));
    } catch (e) { onError(e.message); }
  };

  const onDrop = async (e) => {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer.files?.[0];
    if (!f) return;
    try {
      const up = await gen.uploadInput(f);
      setInput({ kind: 'upload', id: up.id, name: up.name, duration: up.duration, start: 0 });
      setRegions([]);
      if (!INPUT_MODES.has(mode)) set({ mode: modes.find((m) => INPUT_MODES.has(m)) || mode });
    } catch (err) { onError(err.message); }
  };

  const onDragStartGen = (e, g) => {
    const url = new URL(`/api/generate/audio/${g.id}`, window.location.origin).href;
    e.dataTransfer.setData('DownloadURL', `audio/wav:dammit_${g.id}.wav:${url}`);
    e.dataTransfer.setData('text/uri-list', url);
  };

  const job = genJob.job;
  const pct = job ? Math.round((job.progress || 0) * 100) : 0;

  return (
    <div className="dm-generate" style={{ '--prompt-font-size': `${promptFontPx}px` }}>
      {/* ------------------------------------------------------------ form */}
      <section className="dm-gen-form">
        <div className="dm-row">
          <select className="dm-input dm-input-sm" value={model?.key || ''} onChange={(e) => set({ model: e.target.value })}>
            {(models?.models || []).map((m) => (
              <option key={m.key} value={m.key} disabled={!m.installed || !m.enabled}>
                {m.label}{m.installed ? '' : ' (weights missing)'}
              </option>
            ))}
          </select>
          <span className="dm-spacer" />
          {models?.loaded?.length > 0 && <span className="dm-chip dm-chip--free" title={models.loaded.join(', ')}>loaded</span>}
          <button className="dm-btn dm-btn-ghost dm-btn-icon" title="Reload models.json" onClick={loadModels}><Refresh size={13} /></button>
        </div>
        {model?.description && <p className="dm-small dm-muted dm-gen-desc">{model.description}</p>}

        <div className="dm-segmented dm-gen-modes">
          {modes.map((m) => (
            <button key={m} className={`dm-seg ${mode === m ? 'dm-seg--active' : ''}`} onClick={() => set({ mode: m })}>
              {MODE_INFO[m]?.label || m}
            </button>
          ))}
        </div>
        <p className="dm-small dm-muted">{MODE_INFO[mode]?.help}</p>

        <div className="dm-field">
          <span className="dm-row">Prompt
            <span className="dm-spacer" />
            <label
              className="dm-prompt-size"
              title={`Prompt text size: ${promptFontPx}px${storedFontPx == null ? ' (config default)' : ''} · double-click to reset`}
              onDoubleClick={() => setPromptFontPx(null)}
            >
              <span aria-hidden="true">A</span>
              <input
                type="range" min={PROMPT_FONT_MIN} max={PROMPT_FONT_MAX} step={1} value={promptFontPx}
                onChange={(e) => setPromptFontPx(Number(e.target.value))}
                aria-label="Prompt text size"
              />
              <span className="dm-prompt-size-big" aria-hidden="true">A</span>
            </label>
          </span>
          <textarea
            aria-label="Prompt"
            className="dm-input dm-gen-prompt"
            rows={4}
            placeholder={mode === 't2m' ? 'Tense cinematic underscore, low strings ostinato, distant taiko hits, no vocals.' : mode === 't2a'
              ? 'A heavy wooden door slams shut in a stone stairwell, short natural reverb.'
              : 'Describe the sound you want the result to be.'}
            value={form.prompt}
            onChange={(e) => set({ prompt: e.target.value })}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit(); }}
          />
        </div>

        {needsInput && (
          <div
            className={`dm-gen-input ${dragOver ? 'dm-gen-input--over' : ''}`}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
            onDragLeave={() => setDragOver(false)}
            onDrop={onDrop}
          >
            {input ? (
              <>
                <div className="dm-row">
                  <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={() => player.toggle(inputKey(input), inputStart)}>
                    {audition.fileId === inputKey(input) && audition.playing ? <Pause size={13} /> : <Play size={13} />}
                  </button>
                  <span className="dm-gen-input-name" title={input.name}>{input.name}</span>
                  <span className="dm-chip dm-chip--free">{input.kind}</span>
                  <span className="dm-spacer" />
                  <span className="dm-muted dm-small dm-mono">{formatDuration(input.duration)}</span>
                  <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Clear input" onClick={() => { setInput(null); setRegions([]); }}><X size={13} /></button>
                </div>
                {input.duration > maxS && (
                  <label className="dm-row dm-small">
                    <span className="dm-muted">Use {maxS}s from</span>
                    <input
                      className="dm-input dm-input-sm dm-input-num"
                      type="number" min={0} step={0.5} max={Math.max(0, input.duration - 1)}
                      value={inputStart}
                      onChange={(e) => setInput({ ...input, start: Math.max(0, Number(e.target.value) || 0) })}
                    />
                    <span className="dm-muted">s (model limit {maxS}s)</span>
                  </label>
                )}
                <RegionEditor
                  sourceKey={inputKey(input)}
                  duration={input.duration}
                  regions={regions}
                  onChange={setRegions}
                  tone={mode}
                  window={input.duration > maxS ? [inputStart, inputStart + inputLen] : null}
                />
                <div className="dm-row dm-small dm-muted">
                  {(mode === 'retake' || mode === 'repaint')
                    ? (regions.length ? `${regions.length} region(s) will be regenerated` : 'Drag over the waveform to mark what to regenerate')
                    : (regions.length ? `Variation only inside ${regions.length} region(s)` : 'Whole clip (drag to limit it to regions)')}
                  <span className="dm-spacer" />
                  {regions.length > 0 && <button className="dm-link" onClick={() => setRegions([])}>clear regions</button>}
                </div>
                {regions.length > 0 && (
                  <label className="dm-row dm-small dm-check" title="Splice the original samples back outside the regions (equal-power crossfades). Off: the model's own re-synthesis of the whole clip.">
                    <input type="checkbox" checked={form.keepOriginal !== false} onChange={(e) => set({ keepOriginal: e.target.checked })} />
                    Keep original audio outside regions
                  </label>
                )}
              </>
            ) : (
              <div className="dm-gen-input-empty">
                <Upload size={18} />
                <div>Drop an audio file here,<br />use <b>Send to Generate</b> on a Library sound,<br />or <b>Use as input</b> on a generation.</div>
              </div>
            )}
          </div>
        )}

        <div className="dm-gen-params">
          {mode === 't2m' && (
            <label className="dm-field">
              <span>Duration <b className="dm-mono">{Number(form.musicDuration).toFixed(0)}s</b></span>
              <input type="range" min={5} max={maxS} step={1} value={form.musicDuration} onChange={(e) => set({ musicDuration: Number(e.target.value) })} />
            </label>
          )}
          {mode === 't2a' && (
            <label className="dm-field">
              <span>Duration <b className="dm-mono">{Number(form.duration).toFixed(1)}s</b></span>
              <input type="range" min={0.5} max={maxS} step={0.5} value={form.duration} onChange={(e) => set({ duration: Number(e.target.value) })} />
            </label>
          )}
          {(mode === 'variation' || mode === 'cover') && (
            <label className="dm-field">
              <span>{mode === 'cover' ? 'Noise' : 'Strength (noise)'} <b className="dm-mono">{Number(form.strength).toFixed(2)}</b></span>
              <input type="range" min={0.05} max={1} step={0.05} value={form.strength} onChange={(e) => set({ strength: Number(e.target.value) })} />
            </label>
          )}
          {mode === 'cover' && (
            <label className="dm-field">
              <span>Cover strength <b className="dm-mono">{Number(form.coverStrength).toFixed(2)}</b></span>
              <input type="range" min={0} max={1} step={0.05} value={form.coverStrength} onChange={(e) => set({ coverStrength: Number(e.target.value) })} />
            </label>
          )}
          {fields.has('lyrics') && (
            <label className="dm-field"><span>Lyrics</span>
              <textarea className="dm-input dm-small dm-prompt-sized" rows={3} placeholder={defaults.lyrics || '[Instrumental]'} value={form.lyrics} onChange={(e) => set({ lyrics: e.target.value })} />
            </label>
          )}
          {(fields.has('bpm') || fields.has('keyscale')) && (
            <div className="dm-gen-grid">
              {fields.has('bpm') && <label className="dm-field"><span>BPM</span>
                <input className="dm-input dm-input-sm" type="number" min={30} max={300} placeholder="auto" value={form.bpm} onChange={(e) => set({ bpm: e.target.value })} /></label>}
              {fields.has('keyscale') && <label className="dm-field"><span>Key</span>
                <input className="dm-input dm-input-sm" placeholder="D minor" value={form.keyscale} onChange={(e) => set({ keyscale: e.target.value })} /></label>}
              {fields.has('timesignature') && <label className="dm-field"><span>Time sig</span>
                <input className="dm-input dm-input-sm" placeholder={defaults.timesignature || '4'} value={form.timesignature} onChange={(e) => set({ timesignature: e.target.value })} /></label>}
              {fields.has('vocal_language') && <label className="dm-field"><span>Vocal lang</span>
                <input className="dm-input dm-input-sm" placeholder="en / zh / …" value={form.language} onChange={(e) => set({ language: e.target.value })} /></label>}
            </div>
          )}
          <div className="dm-gen-grid">
            <label className="dm-field"><span>Steps</span>
              <input className="dm-input dm-input-sm" type="number" min={1} max={100} placeholder={String(defaults.steps ?? 30)} value={form.steps} onChange={(e) => set({ steps: e.target.value })} />
            </label>
            <label className="dm-field"><span>CFG</span>
              <input className="dm-input dm-input-sm" type="number" min={1} max={10} step={0.5} placeholder={String(defaults.cfg_scale ?? 3)} value={form.cfg} onChange={(e) => set({ cfg: e.target.value })} />
            </label>
            <label className="dm-field"><span>Seed</span>
              <input className="dm-input dm-input-sm" type="number" min={0} placeholder="random" value={form.seed} onChange={(e) => set({ seed: e.target.value })} />
            </label>
            <label className="dm-field"><span>Takes</span>
              <input className="dm-input dm-input-sm" type="number" min={1} max={8} value={form.batch} onChange={(e) => set({ batch: e.target.value })} />
            </label>
          </div>
          <details className="dm-gen-adv">
            <summary>Negative prompt &amp; memory</summary>
            <label className="dm-field">
              <span className="dm-row">Negative prompt
                <span className="dm-spacer" />
                {form.negative != null && <button className="dm-link" onClick={() => set({ negative: null })}>use default</button>}
              </span>
              <textarea
                className="dm-input dm-small dm-prompt-sized" rows={3}
                value={form.negative ?? defaults.negative_prompt ?? ''}
                onChange={(e) => set({ negative: e.target.value })}
              />
            </label>
            <label className="dm-field"><span>VRAM preset</span>
              <select className="dm-input dm-input-sm" value={form.vramPreset} onChange={(e) => set({ vramPreset: e.target.value })}>
                <option value="">default ({models?.vram_preset || 'low'})</option>
                {Object.entries(models?.vram_presets || {}).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </select>
            </label>
          </details>
        </div>

        <div className="dm-gen-submit">
          {running ? (
            <>
              <div className="dm-row dm-small">
                <span className="dm-badge dm-badge--running">{job?.phase || 'running'}</span>
                <span className="dm-spacer" />
                <button className="dm-btn dm-btn-danger" onClick={genJob.cancel}>Cancel</button>
              </div>
              <div className="dm-progress dm-progress--lg"><div className="dm-progress-fill" style={{ width: `${pct}%` }} /></div>
            </>
          ) : (
            <>
              <button className="dm-btn dm-btn-primary dm-gen-go" disabled={problems.length > 0} onClick={submit} title="Ctrl+Enter">
                <Sparkles size={15} /> Generate{Number(form.batch) > 1 ? ` ×${form.batch}` : ''}
              </button>
              {problems.length > 0 && <div className="dm-small dm-muted">{problems[0]}</div>}
              {job?.status === 'failed' && <div className="dm-error-box dm-small">{job.error}</div>}
            </>
          )}
        </div>
      </section>

      {/* ------------------------------------------------------------ history */}
      <section className="dm-gen-history">
        <div className="dm-row dm-gen-history-head">
          <h4>Generations</h4>
          <span className="dm-muted dm-small">{history.length}</span>
          <span className="dm-spacer" />
          <button className="dm-btn dm-btn-ghost dm-btn-icon" title="Refresh" onClick={loadHistory}><Refresh size={13} /></button>
        </div>
        {history.length === 0 && <div className="dm-muted dm-gen-empty">Nothing generated yet.</div>}
        <div className="dm-gen-list">
          {history.map((g) => {
            const key = genKey(g.id);
            const p = g.params || {};
            const playing = audition.fileId === key && audition.playing;
            return (
              <div
                key={g.id}
                className={`dm-gen-item ${selected === g.id ? 'dm-gen-item--selected' : ''}`}
                onClick={() => setSelected(g.id)}
                draggable
                onDragStart={(e) => onDragStartGen(e, g)}
              >
                <div className="dm-row">
                  <button className="dm-btn dm-btn-icon dm-btn-ghost" onClick={(e) => { e.stopPropagation(); player.toggle(key); }}>
                    {playing ? <Pause size={13} /> : <Play size={13} />}
                  </button>
                  <span className={`dm-chip dm-gen-mode dm-gen-mode--${p.mode}`}>{MODE_INFO[p.mode]?.label || p.mode}</span>
                  <span className="dm-gen-prompt-text" title={p.prompt}>{p.prompt}</span>
                </div>
                <Waveform fileId={key} duration={g.duration} buckets={400} height={40} />
                <div className="dm-row dm-small dm-muted dm-gen-meta">
                  <span className="dm-mono">{audition.fileId === key ? `${formatTime(audition.time)} / ` : ''}{formatDuration(g.duration)}</span>
                  <span>seed {seedText(p.seed)}</span>
                  {p.strength != null && <span>str {p.strength}</span>}
                  {p.regions && <span>{p.regions.length} region(s)</span>}
                  {g.input && <span title={g.input.label}>← {g.input.label}</span>}
                  {g.peak > 1 && <span className="dm-warn" title="Samples above 0 dBFS (kept unclipped in the WAV)">peak {g.peak}</span>}
                  <span className="dm-spacer" />
                  <span>{g.elapsed ? `${Math.round(g.elapsed)}s` : ''}</span>
                </div>
                {selected === g.id && (
                  <div className="dm-row dm-gen-actions" onClick={(e) => e.stopPropagation()}>
                    <button className="dm-btn" onClick={() => reuse(g)}>Reuse settings</button>
                    <button className="dm-btn" onClick={() => useAsInput(g)}>Use as input</button>
                    <span className="dm-spacer" />
                    <span className="dm-muted dm-small dm-mono" title={new Date(g.created_at * 1000).toLocaleString()}>{g.id}</span>
                    <button className="dm-btn dm-btn-icon dm-btn-ghost" title="Delete" onClick={() => remove(g)}><Trash size={13} /></button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
