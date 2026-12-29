/* DAMMIT landing page: Match player, search demo, loudness demo, small UI bits.
   No audio files are shipped. The scene (a rain-soaked street at night, like
   FUK's test clips) is synthesised here at 48 kHz in two versions: the muddy
   "scratch" an AV model gives you, and crisp stand-ins for library sounds.
   The Mix demo runs a JS port of dammit/core/mix/loudness.py, so its LUFS and
   dBTP readouts are real measurements of what you hear. */
(function () {
    'use strict';

    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    /* ---------------- header + reveal ---------------- */
    const header = document.querySelector('.site-header');
    const onScroll = () => header && header.classList.toggle('scrolled', window.scrollY > 8);
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    if ('IntersectionObserver' in window && !reduceMotion) {
        const io = new IntersectionObserver((entries) => {
            for (const e of entries) if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
        }, { rootMargin: '0px 0px -8% 0px' });
        document.querySelectorAll('.reveal').forEach((el) => io.observe(el));
    } else {
        document.querySelectorAll('.reveal').forEach((el) => el.classList.add('in'));
    }

    /* ---------------- no short last lines ----------------
       Ties the last few words of each text block together, so no line is left
       holding just one or two. It reads the copy as written, so edit it freely. */
    const tieTail = (el, minWords = 3, maxChars = 30) => {
        const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        const nodes = [];
        while (walk.nextNode()) nodes.push(walk.currentNode);
        const text = nodes.map((n) => n.data).join('').trimEnd();
        let cut = text.length, words = 0;
        for (const t of [...text.matchAll(/\S+/g)].reverse()) {
            if (words >= minWords || (words && text.length - t.index > maxChars)) break;
            cut = t.index;
            if (/[\p{L}\p{N}]/u.test(t[0])) words++;   // an arrow isn't a word
        }
        let at = 0;
        for (const n of nodes) {
            const from = Math.max(0, cut - at);
            at += n.data.length;
            // Commands stay as they are: a no-break space would break them when pasted.
            if (from >= n.data.length || n.parentElement.closest('code')) continue;
            n.data = n.data.slice(0, from)
                + n.data.slice(from).replace(/\s+/g, '\u00a0').replace(/-(?=\w)/g, '-\u2060');
        }
    };
    document.querySelectorAll('main p, .ticks li > span, .roadmap li, .reqs small, .foot-brand p, .foot-base span, .sister em, .transport-note, .lane li span')
        .forEach((el) => tieTail(el));

    /* ---------------- sisters menu ----------------
       Hover opens it on pointer devices (CSS). Click/keyboard toggles .open. */
    const sis = document.querySelector('.sisters');
    if (sis) {
        const btn = sis.querySelector('.sisters-btn');
        const set = (on) => { sis.classList.toggle('open', on); btn.setAttribute('aria-expanded', on); };
        btn.addEventListener('click', () => set(!sis.classList.contains('open')));
        document.addEventListener('click', (e) => { if (!sis.contains(e.target)) set(false); });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && sis.classList.contains('open')) { set(false); btn.focus(); }
        });
    }

    /* ---------------- copy buttons ---------------- */
    document.querySelectorAll('[data-copy]').forEach((btn) => {
        btn.addEventListener('click', async () => {
            const src = document.getElementById(btn.dataset.copy);
            const text = [...src.querySelectorAll('[data-cmd]')].map((n) => n.textContent).join('\n');
            try {
                await navigator.clipboard.writeText(text);
                btn.textContent = 'Copied';
            } catch (_) {
                btn.textContent = 'Select & copy';
            }
            setTimeout(() => { btn.textContent = 'Copy'; }, 1600);
        });
    });

    const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
    const db = (lin) => (lin > 0 ? 20 * Math.log10(lin) : -120);
    const undb = (d) => Math.pow(10, d / 20);
    const minus = (s) => String(s).replace('-', '−');
    const signed = (v, n = 1) => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(n);

    /* =====================================================================
       Synthesis
       ===================================================================== */
    const SR = 48000, DUR = 8, N = SR * DUR;

    function mulberry32(seed) {
        let s = seed >>> 0;
        return () => {
            s = (s + 0x6D2B79F5) >>> 0;
            let t = s;
            t = Math.imul(t ^ (t >>> 15), t | 1);
            t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
            return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        };
    }
    const noise = (r, n) => { const a = new Float32Array(n); for (let i = 0; i < n; i++) a[i] = r() * 2 - 1; return a; };

    // RBJ cookbook biquads, normalised [b0, b1, b2, a1, a2].
    function coef(type, f, q = Math.SQRT1_2) {
        const w = 2 * Math.PI * f / SR, cw = Math.cos(w), al = Math.sin(w) / (2 * q);
        let b0, b1, b2;
        if (type === 'lp') { b0 = (1 - cw) / 2; b1 = 1 - cw; b2 = b0; }
        else if (type === 'hp') { b0 = (1 + cw) / 2; b1 = -(1 + cw); b2 = b0; }
        else { b0 = al; b1 = 0; b2 = -al; }                    // band-pass, 0 dB peak
        const a0 = 1 + al;
        return [b0 / a0, b1 / a0, b2 / a0, -2 * cw / a0, (1 - al) / a0];
    }
    function biquad(x, c) {
        const [b0, b1, b2, a1, a2] = c;
        let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
        for (let i = 0; i < x.length; i++) {
            const xi = x[i], y = b0 * xi + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
            x2 = x1; x1 = xi; y2 = y1; y1 = y; x[i] = y;
        }
        return x;
    }
    const lp = (x, f, q) => biquad(x, coef('lp', f, q));
    const hp = (x, f, q) => biquad(x, coef('hp', f, q));
    const bp = (x, f, q) => biquad(x, coef('bp', f, q));

    const stereo = () => ({ L: new Float32Array(N), R: new Float32Array(N) });

    // Mix a mono grain into a stereo buffer at t0 (s), equal-power pan in [-1, 1].
    function add(st, sig, t0, gain = 1, pan = 0) {
        const o = Math.round(t0 * SR), a = (pan + 1) * Math.PI / 4;
        const gl = Math.cos(a) * Math.SQRT2 * gain, gr = Math.sin(a) * Math.SQRT2 * gain;
        for (let i = 0; i < sig.length; i++) {
            const j = o + i;
            if (j < 0) continue;
            if (j >= N) break;
            st.L[j] += sig[i] * gl; st.R[j] += sig[i] * gr;
        }
    }
    // Noise grain: linear attack, exponential decay (tau seconds).
    function burst(r, dur, attack, tau) {
        const n = Math.round(dur * SR), x = noise(r, n), na = Math.max(1, Math.round(attack * SR));
        for (let i = 0; i < n; i++) x[i] *= i < na ? i / na : Math.exp(-(i - na) / (tau * SR));
        return x;
    }
    // Sine with an exponential pitch glide f0 → f1.
    function tone(dur, f0, f1, attack, tau) {
        const n = Math.round(dur * SR), x = new Float32Array(n), na = Math.max(1, Math.round(attack * SR));
        let ph = 0;
        for (let i = 0; i < n; i++) {
            const f = f0 * Math.pow(f1 / f0, i / n);
            ph += 2 * Math.PI * f / SR;
            x[i] = Math.sin(ph) * (i < na ? i / na : Math.exp(-(i - na) / (tau * SR)));
        }
        return x;
    }
    function fadeEnds(st, s) {
        const n = Math.round(s * SR);
        for (let i = 0; i < n; i++) { const g = i / n; st.L[i] *= g; st.R[i] *= g; st.L[N - 1 - i] *= g; st.R[N - 1 - i] *= g; }
    }
    // What an AV model's scratch track sounds like: dull, smeared, band-limited.
    function scratchify(st) { lp(st.L, 4200); lp(st.R, 4200); return st; }

    const EVENTS = [
        { id: -1, key: 'bed', name: 'Bed', span: [0, DUR], heard: 'soft piano, suspense chords', cands: [
            ['AMBTown', 'City Street Night Rain Light', 0.92, 'prompt'],
            ['RAINConc', 'Rain Concrete Steady Medium', 0.84, 'audio'],
            ['AMBUrbn', 'Urban Night Distant Traffic Wet', 0.77, 'audio'],
        ] },
        { id: 1, key: 'steps', name: 'Footsteps', span: [0.62, 3.2], heard: 'dull thuds', cands: [
            ['FEETHmn', 'Footsteps Sneaker Wet Concrete Walk', 0.88],
            ['FEETHmn', 'Footsteps Boots Puddle Splash Slow', 0.81],
            ['WATRSplsh', 'Water Splash Small Puddle Step', 0.66],
        ] },
        { id: 2, key: 'door', name: 'Door slam', span: [4.08, 4.9], heard: 'muffled impact', cands: [
            ['DOORWood', 'Door Wood Heavy Slam Close 01', 0.9],
            ['DOORWood', 'Door Interior Slam Latch', 0.86],
            ['WOODImpt', 'Wood Impact Heavy Thud Plank', 0.7],
        ] },
        { id: 3, key: 'car', name: 'Car pass', span: [5.0, 7.8], heard: 'low rumble', cands: [
            ['VEHCar', 'Car Pass By Wet Road Medium Speed', 0.91],
            ['AMBTraf', 'Traffic Single Car Pass Wet Night', 0.83],
            ['VEHCar', 'Car Pass By Distant Rain', 0.74],
        ] },
    ];
    const KEYS = EVENTS.map((e) => e.key);

    function synthScene() {
        const r = mulberry32(408);
        const src = {}, lib = {};

        /* ---- bed ---- */
        // Scratch: CLAP hears FUK's LTX beds as soft piano and suspense chords, so: a pad.
        let st = stereo();
        const chord = [[110, .5], [164.81, .3], [220, .35], [261.63, .3], [329.63, .22]];
        for (let i = 0; i < N; i++) {
            const t = i / SR, trem = 1 + 0.15 * Math.sin(2 * Math.PI * 0.35 * t);
            let l = 0, rr = 0;
            for (const [f, g] of chord) { l += g * Math.sin(2 * Math.PI * f * 1.0015 * t); rr += g * Math.sin(2 * Math.PI * f * 0.9985 * t); }
            const env = Math.min(1, t / 1.2);
            st.L[i] = l * trem * env * 0.05; st.R[i] = rr * trem * env * 0.05;
        }
        const hiss = lp(noise(r, N), 1800);
        for (let i = 0; i < N; i++) { st.L[i] += hiss[i] * 0.03; st.R[i] += hiss[i] * 0.03; }
        fadeEnds(st, 0.3); src.bed = scratchify(st);

        // Library: steady rain, droplets, low city rumble.
        st = stereo();
        for (const ch of ['L', 'R']) {
            const rain = lp(hp(noise(r, N), 900), 7000), rum = lp(lp(noise(r, N), 140), 140);
            for (let i = 0; i < N; i++) st[ch][i] = rain[i] * 0.06 + rum[i] * 0.35;
        }
        for (let k = 0; k < DUR * 45; k++) {
            const d = bp(burst(r, 0.012, 0.0003, 0.0025), 2500 + r() * 4500, 2);
            add(st, d, r() * DUR, 0.25 * r() * r(), r() * 2 - 1);
        }
        fadeEnds(st, 0.3); lib.bed = st;

        /* ---- footsteps ---- */
        const steps = [0.70, 1.24, 1.79, 2.33, 2.88].map((t) => t + (r() - 0.5) * 0.04);
        st = stereo();
        for (const t of steps) {
            const x = lp(lp(burst(r, 0.2, 0.004, 0.035), 380), 380);
            add(st, x, t, 0.9); add(st, x, t + 0.022, 0.4);          // smeared double
        }
        src.steps = scratchify(st);
        st = stereo();
        steps.forEach((t, k) => {
            const pan = k % 2 ? 0.12 : -0.12;
            add(st, lp(burst(r, 0.12, 0.001, 0.014), 1100), t, 1.1, pan);
            add(st, tone(0.12, 110, 70, 0.001, 0.02), t, 0.35, pan);
            add(st, hp(burst(r, 0.25, 0.006, 0.05), 2200), t + 0.012, 0.35, pan * 1.5);
        });
        lib.steps = st;

        /* ---- door slam ---- */
        const td = 4.15;
        st = stereo();
        add(st, lp(lp(burst(r, 0.6, 0.003, 0.11), 260), 260), td, 1.6);
        add(st, tone(0.4, 75, 60, 0.002, 0.12), td, 0.25);
        src.door = scratchify(st);
        st = stereo();
        add(st, tone(0.7, 62, 44, 0.001, 0.17), td, 0.9);
        add(st, bp(burst(r, 0.08, 0.0005, 0.009), 1400, 0.9), td, 2.2);
        [0.045, 0.07, 0.105, 0.15, 0.2].forEach((dt, k) => {
            add(st, bp(burst(r, 0.02, 0.0003, 0.003), 3200, 4), td + dt, 1.2 * Math.pow(0.7, k), (r() - 0.5) * 0.4);
        });
        add(st, lp(burst(r, 1.0, 0.01, 0.28), 1600), td + 0.01, 0.12, -0.6);
        add(st, lp(burst(r, 1.0, 0.01, 0.28), 1600), td + 0.01, 0.12, 0.6);
        lib.door = st;

        /* ---- car pass ---- */
        const tc = 6.4, carEnv = (t) => Math.exp(-Math.pow((t - tc) / 0.62, 2));
        const c0 = Math.round(4.6 * SR);
        st = stereo();
        {
            const x = lp(lp(noise(r, N - c0), 450), 450);
            for (let i = 0; i < x.length; i++) { const v = x[i] * carEnv((c0 + i) / SR) * 0.5; st.L[c0 + i] += v; st.R[c0 + i] += v; }
        }
        src.car = scratchify(st);
        st = stereo();
        {
            const n = N - c0, road = noise(r, n), hiss = hp(noise(r, n), 3500);
            let y1 = 0, y2 = 0, ph = 0;
            for (let i = 0; i < n; i++) {
                const t = (c0 + i) / SR, e = carEnv(t);
                const a = 1 - Math.exp(-2 * Math.PI * (300 + 3200 * e) / SR);    // swept 2-pole low-pass
                y1 += a * (road[i] - y1); y2 += a * (y1 - y2);
                const f = 58 * (1 + 0.05 * Math.tanh((tc - t) * 2.5));            // doppler drop
                ph += 2 * Math.PI * f / SR;
                let eng = 0;
                for (let k = 1; k <= 5; k++) eng += Math.sin(k * ph) / k;
                const v = y2 * e * 0.9 + hiss[i] * Math.pow(e, 1.6) * 0.25 + eng * 0.08 * Math.pow(e, 1.2);
                const pa = (0.85 * Math.tanh((t - tc) * 1.6) + 1) * Math.PI / 4;
                st.L[c0 + i] += v * Math.cos(pa) * Math.SQRT2; st.R[c0 + i] += v * Math.sin(pa) * Math.SQRT2;
            }
        }
        lib.car = st;

        /* ---- level-match the swaps, as render.py does ----
           Events by RMS over their span; the bed by its floor (RMS outside every event). */
        const inEvent = (i) => EVENTS.some((e) => e.id >= 0 && i >= e.span[0] * SR && i < e.span[1] * SR);
        const rms = (s, test) => {
            let acc = 0, n = 0;
            for (let i = 0; i < N; i++) if (test(i)) { acc += s.L[i] * s.L[i] + s.R[i] * s.R[i]; n += 2; }
            return Math.sqrt(acc / Math.max(1, n));
        };
        for (const e of EVENTS) {
            const test = e.id < 0 ? (i) => !inEvent(i) : (i) => i >= e.span[0] * SR && i < e.span[1] * SR;
            const g = clamp(rms(src[e.key], test) / Math.max(1e-9, rms(lib[e.key], test)), undb(-24), undb(24));
            scale(lib[e.key], g);
        }

        // One common gain so the scratch sits at −20 LUFS. Swaps keep their relative level.
        const g = undb(-20 - lufs(sum(KEYS.map((k) => src[k]))));
        KEYS.forEach((k) => { scale(src[k], g); scale(lib[k], g); });
        return { src, lib };
    }

    function scale(st, g) { for (let i = 0; i < N; i++) { st.L[i] *= g; st.R[i] *= g; } return st; }
    function sum(list) {
        const out = stereo();
        for (const s of list) for (let i = 0; i < N; i++) { out.L[i] += s.L[i]; out.R[i] += s.R[i]; }
        return out;
    }

    /* =====================================================================
       Loudness: port of dammit/core/mix/loudness.py (BS.1770-4, 48 kHz)
       ===================================================================== */
    const SHELF = [1.53512485958697, -2.69169618940638, 1.19839281085285, -1.69065929318241, 0.73248077421585];
    const HPF = [1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621];

    function kweight(x) {
        const y = Float64Array.from(x);
        biquad(y, SHELF); biquad(y, HPF);
        return y;
    }
    function lufs(st) {
        const yl = kweight(st.L), yr = kweight(st.R), n = yl.length;
        const block = 0.4 * SR, hop = 0.1 * SR;
        const cs = new Float64Array(n + 1);
        for (let i = 0; i < n; i++) cs[i + 1] = cs[i] + yl[i] * yl[i] + yr[i] * yr[i];
        const nb = 1 + Math.floor((n - block) / hop), z = new Float64Array(nb), lk = new Float64Array(nb);
        for (let b = 0; b < nb; b++) {
            const s = b * hop;
            z[b] = (cs[s + block] - cs[s]) / block;
            lk[b] = -0.691 + 10 * Math.log10(Math.max(z[b], 1e-30));
        }
        let acc = 0, cnt = 0;
        for (let b = 0; b < nb; b++) if (lk[b] > -70) { acc += z[b]; cnt++; }
        if (!cnt) return -120;
        const rel = -0.691 + 10 * Math.log10(acc / cnt) - 10;
        acc = 0; cnt = 0;
        for (let b = 0; b < nb; b++) if (lk[b] > -70 && lk[b] > rel) { acc += z[b]; cnt++; }
        return cnt ? -0.691 + 10 * Math.log10(acc / cnt) : -120;
    }

    // 4× oversampled peak. Windowed-sinc interpolation at the three in-between
    // phases, only where a sample is within 6 dB of the sample peak: an
    // inter-sample overshoot can't come from anywhere quieter.
    const TP_TAPS = (() => {
        const out = [];
        for (let p = 1; p < 4; p++) {
            const fr = p / 4, h = [];
            for (let k = -5; k <= 6; k++) {
                const d = (fr - k) * 0.99;
                const w = Math.abs(fr - k) < 6 ? Math.pow(Math.cos(Math.PI * (fr - k) / 12), 2) : 0;
                h.push((d === 0 ? 1 : Math.sin(Math.PI * d) / (Math.PI * d)) * 0.99 * w);
            }
            out.push(h);
        }
        return out;
    })();
    function truePeak(st) {
        let sp = 0;
        for (const x of [st.L, st.R]) for (let i = 0; i < x.length; i++) { const a = Math.abs(x[i]); if (a > sp) sp = a; }
        let peak = sp;
        const thr = sp * 0.5;
        for (const x of [st.L, st.R]) {
            for (let i = 5; i < x.length - 7; i++) {
                if (Math.abs(x[i]) < thr && Math.abs(x[i + 1]) < thr) continue;
                for (const h of TP_TAPS) {
                    let v = 0;
                    for (let k = 0; k < 12; k++) v += x[i - 5 + k] * h[k];
                    v = Math.abs(v);
                    if (v > peak) peak = v;
                }
            }
        }
        return peak;
    }

    // Sliding minimum over [i - la, i + la] (the max_pool1d of the negated gain).
    function slidingMin(a, la) {
        const n = a.length, out = new Float32Array(n), dq = new Int32Array(n);
        let h = 0, t = 0, j = 0;
        for (let i = 0; i < n; i++) {
            const hi = Math.min(n - 1, i + la);
            while (j <= hi) { while (t > h && a[dq[t - 1]] >= a[j]) t--; dq[t++] = j++; }
            while (dq[h] < i - la) h++;
            out[i] = a[dq[h]];
        }
        return out;
    }

    // limit(): gain each sample needs → min over 2·lookahead → box over one lookahead
    // (replicate-padded) → final true-peak trim. Returns the gain curve for drawing.
    function limit(st, ceilingDb) {
        const c = undb(ceilingDb), n = N;
        const need = new Float32Array(n);
        let mn = 1;
        for (let i = 0; i < n; i++) {
            const p = Math.max(Math.abs(st.L[i]), Math.abs(st.R[i]));
            need[i] = p > c ? c / p : 1;
            if (need[i] < mn) mn = need[i];
        }
        let g = null, gr = 0, out = st;
        if (mn < 1) {
            const la = Math.round(0.003 * SR), left = la >> 1;
            const m = slidingMin(need, la);
            const cs = new Float64Array(n + la + 2);
            for (let j = 0; j < n + la + 1; j++) cs[j + 1] = cs[j] + m[clamp(j - left, 0, n - 1)];
            g = new Float32Array(n);
            let gmin = 1;
            for (let i = 0; i < n; i++) { g[i] = (cs[i + la + 1] - cs[i]) / (la + 1); if (g[i] < gmin) gmin = g[i]; }
            out = { L: new Float32Array(n), R: new Float32Array(n) };
            for (let i = 0; i < n; i++) { out.L[i] = st.L[i] * g[i]; out.R[i] = st.R[i] * g[i]; }
            gr = -db(gmin);
        }
        const tp = db(truePeak(out));
        if (tp > ceilingDb) {
            const k = undb(ceilingDb - tp);
            if (out === st) out = { L: Float32Array.from(st.L), R: Float32Array.from(st.R) };
            scale(out, k);
            if (g) for (let i = 0; i < n; i++) g[i] *= k;
            else g = new Float32Array(n).fill(k);
            gr += tp - ceilingDb;
        }
        return { st: out, g, gr };
    }

    // mixer.mix(): loudness gain → limit → re-measure and top up (≤3 passes, 0.2 LU).
    function master(pre, preLufs, target, ceilingDb) {
        let norm = clamp(target - preLufs, -40, 24);
        let res = limit(scale({ L: Float32Array.from(pre.L), R: Float32Array.from(pre.R) }, undb(norm)), ceilingDb);
        for (let pass = 0; pass < 3; pass++) {
            const miss = target - lufs(res.st);
            if (Math.abs(miss) <= 0.2 || norm + miss > 24) break;
            norm += miss;
            res = limit(scale({ L: Float32Array.from(pre.L), R: Float32Array.from(pre.R) }, undb(norm)), ceilingDb);
        }
        return { ...res, norm, lufs: lufs(res.st), tp: db(truePeak(res.st)) };
    }

    /* =====================================================================
       Playback
       ===================================================================== */
    let actx = null;
    function audio() {
        if (!actx) {
            const AC = window.AudioContext || window.webkitAudioContext;
            if (!AC) return null;
            try { actx = new AC({ sampleRate: SR }); } catch (_) { actx = new AC(); }
        }
        if (actx.state === 'suspended') actx.resume();
        return actx;
    }
    const players = [];
    const fmtT = (t) => `0:${t.toFixed(1).padStart(4, '0')}`;

    function makePlayer({ root, timeline, playBtn, timeEl, getStereo }) {
        const ph = timeline.querySelector('.playhead');
        const cache = new WeakMap();
        let voice = null, startedAt = 0, offset = 0, playing = false, raf = 0;

        const bufferFor = (st) => {
            let b = cache.get(st);
            if (!b) {
                b = actx.createBuffer(2, N, SR);
                b.copyToChannel(st.L, 0); b.copyToChannel(st.R, 1);
                cache.set(st, b);
            }
            return b;
        };
        const pos = () => (playing ? Math.min(DUR, offset + actx.currentTime - startedAt) : offset);

        function startVoice(at) {
            const src = actx.createBufferSource(), g = actx.createGain(), t = actx.currentTime;
            src.buffer = bufferFor(getStereo());
            src.connect(g).connect(actx.destination);
            g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(1, t + 0.025);   // click-free switch
            src.start(t, at);
            src.onended = () => { if (voice && voice.src === src) ended(); };
            return { src, g };
        }
        function stopVoice(v) {
            if (!v) return;
            const t = actx.currentTime;
            v.src.onended = null;
            v.g.gain.cancelScheduledValues(t);
            v.g.gain.setValueAtTime(v.g.gain.value, t);
            v.g.gain.linearRampToValueAtTime(0, t + 0.025);
            v.src.stop(t + 0.03);
        }
        function play() {
            if (!getStereo() || !audio()) return;
            players.forEach((p) => p !== api && p.pause());
            if (offset >= DUR - 0.05) offset = 0;
            voice = startVoice(offset);
            startedAt = actx.currentTime; playing = true;
            root.classList.add('playing'); playBtn.setAttribute('aria-label', 'Pause');
            tick();
        }
        function pause() {
            if (!playing) return;
            offset = pos(); stopVoice(voice); voice = null; playing = false;
            root.classList.remove('playing'); playBtn.setAttribute('aria-label', 'Play');
            cancelAnimationFrame(raf); update();
        }
        function ended() {
            voice = null; playing = false; offset = 0;
            root.classList.remove('playing'); playBtn.setAttribute('aria-label', 'Play');
            cancelAnimationFrame(raf); update();
        }
        // The buffer behind getStereo() changed: crossfade to it at the same position.
        function refresh() {
            if (!playing) return;
            const p = pos(), old = voice;
            offset = p; voice = startVoice(p); startedAt = actx.currentTime;
            stopVoice(old);
        }
        function seek(t) {
            offset = clamp(t, 0, DUR - 0.01);
            if (playing) { const old = voice; voice = startVoice(offset); startedAt = actx.currentTime; stopVoice(old); }
            update();
        }
        function update() {
            const p = pos();
            ph.style.left = (p / DUR * 100) + '%';
            ph.classList.toggle('parked', p > 0.001);
            if (timeEl) timeEl.textContent = `${fmtT(p)} / ${fmtT(DUR)}`;
            timeline.setAttribute('aria-valuenow', p.toFixed(1));
        }
        function tick() { update(); if (playing) raf = requestAnimationFrame(tick); }

        if (!(window.AudioContext || window.webkitAudioContext)) playBtn.disabled = true;
        playBtn.addEventListener('click', () => (playing ? pause() : play()));
        timeline.addEventListener('pointerdown', (e) => {
            const r = timeline.getBoundingClientRect();
            seek((e.clientX - r.left) / r.width * DUR);
        });
        timeline.addEventListener('keydown', (e) => {
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); seek(pos() + (e.key === 'ArrowRight' ? 0.5 : -0.5)); }
            else if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); playing ? pause() : play(); }
        });

        const api = { play, pause, refresh };
        players.push(api);
        return api;
    }

    /* =====================================================================
       Drawing
       ===================================================================== */
    const RGB = { swap: '45,212,191', keep: '148,163,184', mute: '248,113,113', amber: '245,158,11' };

    function fit(canvas) {
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const w = Math.max(1, Math.round(canvas.clientWidth * dpr)), h = Math.max(1, Math.round(canvas.clientHeight * dpr));
        if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
        const ctx = canvas.getContext('2d');
        ctx.clearRect(0, 0, w, h);
        return { ctx, w, h, dpr };
    }

    // Min/max per column across both channels; colour per column from colorAt(t).
    function wave(ctx, st, x0, w, mid, half, colorAt) {
        const spc = N / w;
        for (let x = 0; x < w; x++) {
            const a = Math.floor(x * spc), b = Math.min(N, Math.floor((x + 1) * spc));
            let lo = 0, hi = 0;
            for (let i = a; i < b; i++) {
                const l = st.L[i], r = st.R[i];
                if (l > hi) hi = l; if (r > hi) hi = r;
                if (l < lo) lo = l; if (r < lo) lo = r;
            }
            ctx.fillStyle = colorAt((x + 0.5) / w * DUR);
            const top = mid - Math.min(1, hi) * half, bot = mid - Math.max(-1, lo) * half;
            ctx.fillRect(x0 + x, top, 1, Math.max(1, bot - top));
        }
    }

    // Event lanes over a waveform, coloured by each event's decision.
    function drawSession(canvas, st, decisions, ampScale, selected, plain) {
        const { ctx, w, h, dpr } = fit(canvas);
        const pad = 8 * dpr, laneH = 22 * dpr, bedH = 15 * dpr, gap = 6 * dpr;
        const waveTop = pad + laneH + gap + bedH + gap, waveBot = h - pad;
        const mid = (waveTop + waveBot) / 2, half = (waveBot - waveTop) / 2;
        const X = (t) => t / DUR * w;
        ctx.font = `600 ${10.5 * dpr}px ui-monospace, "JetBrains Mono", Menlo, Consolas, monospace`;
        ctx.textBaseline = 'middle';

        // grid seconds
        ctx.fillStyle = 'rgba(255,255,255,.04)';
        for (let s = 1; s < DUR; s++) ctx.fillRect(Math.round(X(s)), waveTop, 1, waveBot - waveTop);

        const box = (x0, x1, y, hh, mode, label, sel) => {
            const c = RGB[mode];
            ctx.fillStyle = `rgba(${c},${mode === 'mute' ? 0.06 : 0.16})`;
            ctx.fillRect(x0, y, x1 - x0, hh);
            ctx.strokeStyle = `rgba(${c},${sel ? 1 : 0.55})`;
            ctx.lineWidth = (sel ? 1.5 : 1) * dpr;
            ctx.setLineDash(mode === 'mute' ? [3 * dpr, 3 * dpr] : []);
            ctx.strokeRect(x0 + 0.5 * dpr, y + 0.5 * dpr, x1 - x0 - dpr, hh - dpr);
            ctx.setLineDash([]);
            ctx.fillStyle = `rgba(${c},1)`;
            ctx.save(); ctx.beginPath(); ctx.rect(x0, y, x1 - x0, hh); ctx.clip();
            ctx.fillText(label, x0 + 6 * dpr, y + hh / 2 + 0.5);
            ctx.restore();
        };

        for (const e of EVENTS) {
            const mode = decisions[e.key], sel = selected === e.key;
            if (e.id < 0) { box(0, w, pad + laneH + gap, bedH, mode, plain ? 'bed' : `bed · ${mode}`, sel); continue; }
            const x0 = X(e.span[0]), x1 = X(e.span[1]);
            ctx.fillStyle = `rgba(${RGB[mode]},${sel ? 0.07 : 0.035})`;
            ctx.fillRect(x0, waveTop, x1 - x0, waveBot - waveTop);
            box(x0, x1, pad, laneH, mode, plain ? e.name : `${e.name} · ${mode}`, sel);
        }

        const colorAt = (t) => {
            const e = EVENTS.find((ev) => ev.id >= 0 && t >= ev.span[0] && t < ev.span[1]) || EVENTS[0];
            const m = decisions[e.key];
            return m === 'swap' ? 'rgb(45,212,191)' : m === 'mute' ? 'rgba(248,113,113,.5)' : 'rgb(100,116,139)';
        };
        wave(ctx, st, 0, w, mid, half * ampScale, colorAt);
    }

    function drawMaster(canvas, res, ceilingDb) {
        const { ctx, w, h, dpr } = fit(canvas);
        const pad = 10 * dpr, mid = h / 2, half = h / 2 - pad;
        const c = undb(ceilingDb);
        // 0 dBFS and the ceiling
        ctx.fillStyle = 'rgba(255,255,255,.06)';
        ctx.fillRect(0, mid - half, w, 1); ctx.fillRect(0, mid + half, w, 1); ctx.fillRect(0, mid, w, 1);
        wave(ctx, res.st, 0, w, mid, half, () => 'rgb(45,212,191)');
        ctx.strokeStyle = `rgba(${RGB.amber},.85)`; ctx.lineWidth = dpr; ctx.setLineDash([5 * dpr, 4 * dpr]);
        for (const y of [mid - c * half, mid + c * half]) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
        ctx.setLineDash([]);
        // gain reduction, hanging from the top: full lane = 12 dB
        if (res.g) {
            const lane = h * 0.28, spc = N / w;
            ctx.fillStyle = `rgba(${RGB.amber},.35)`;
            for (let x = 0; x < w; x++) {
                let gmin = 1;
                for (let i = Math.floor(x * spc), e = Math.floor((x + 1) * spc); i < e; i++) if (res.g[i] < gmin) gmin = res.g[i];
                const d = Math.min(12, -db(gmin));
                if (d > 0.05) ctx.fillRect(x, 0, 1, d / 12 * lane);
            }
        }
        ctx.font = `600 ${10 * dpr}px ui-monospace, Menlo, Consolas, monospace`;
        ctx.textBaseline = 'top';
        ctx.fillStyle = `rgba(${RGB.amber},.9)`;
        ctx.fillText(`ceiling ${minus(ceilingDb.toFixed(1))} dBTP`, 8 * dpr, mid - c * half + 4 * dpr);
        ctx.fillStyle = 'rgba(255,255,255,.35)';
        ctx.textAlign = 'right';
        ctx.fillText('0 dBFS', w - 8 * dpr, mid - half + 4 * dpr);
        ctx.textAlign = 'left';
    }

    // Redraw on resize without thrashing.
    function onResize(el, fn) {
        if (!('ResizeObserver' in window)) { window.addEventListener('resize', fn); return; }
        let t = 0;
        new ResizeObserver(() => { cancelAnimationFrame(t); t = requestAnimationFrame(fn); }).observe(el);
    }

    /* =====================================================================
       Scene (built once, lazily) and the demos that share it
       ===================================================================== */
    let scene = null;
    function getScene() {
        if (scene) return scene;
        const { src, lib } = synthScene();
        const source = sum(KEYS.map((k) => src[k]));
        const render = sum(KEYS.map((k) => lib[k]));
        let pk = 0;
        for (const s of [source, render]) for (const x of [s.L, s.R]) for (let i = 0; i < N; i++) pk = Math.max(pk, Math.abs(x[i]));
        scene = { src, lib, source, render, amp: 0.92 / pk };
        return scene;
    }

    /* ---------------- hero: A/B ---------------- */
    const hero = document.getElementById('hero-player');
    if (hero) {
        const timeline = hero.querySelector('.timeline'), canvas = timeline.querySelector('canvas');
        const buttons = hero.querySelectorAll('[data-ab]');
        let ab = 'render';
        const allTo = (m) => Object.fromEntries(KEYS.map((k) => [k, m]));
        const draw = () => {
            const s = getScene();
            drawSession(canvas, ab === 'render' ? s.render : s.source, allTo(ab === 'render' ? 'swap' : 'keep'), s.amp, null, true);
        };
        const player = makePlayer({
            root: hero, timeline, playBtn: hero.querySelector('.play'), timeEl: hero.querySelector('.time'),
            getStereo: () => (ab === 'render' ? getScene().render : getScene().source),
        });
        buttons.forEach((b) => b.addEventListener('click', () => {
            ab = b.dataset.ab;
            buttons.forEach((o) => o.setAttribute('aria-pressed', o === b));
            draw(); player.refresh();
        }));
        // Let the page paint first; synthesis takes a moment.
        setTimeout(() => { draw(); onResize(canvas, draw); }, 30);
    }

    /* ---------------- 02 match: per-event decisions ---------------- */
    const matchEl = document.getElementById('match-demo');
    if (matchEl) {
        const timeline = matchEl.querySelector('.timeline'), canvas = timeline.querySelector('canvas');
        const list = matchEl.querySelector('.events'), out = matchEl.querySelector('.readout');
        const decisions = { bed: 'swap', steps: 'swap', door: 'swap', car: 'keep' };
        let selected = 'door', rendered = null;

        const render = () => {
            const s = getScene();
            rendered = sum(KEYS.filter((k) => decisions[k] !== 'mute').map((k) => (decisions[k] === 'swap' ? s.lib[k] : s.src[k])));
        };
        const draw = () => drawSession(canvas, rendered, decisions, getScene().amp, selected);
        const player = makePlayer({
            root: matchEl, timeline, playBtn: matchEl.querySelector('.play'), timeEl: null, getStereo: () => rendered,
        });

        function readout() {
            const e = EVENTS.find((x) => x.key === selected);
            const top = e.cands[0][2];
            out.innerHTML =
                `<div class="cands-head"><span><b>${e.name}</b> · scratch heard as ${e.heard}</span><span>${e.id < 0 ? 'audio + prompt' : 'CLAP, window-level'}</span></div>` +
                `<ul class="cands">${e.cands.map(([cat, name, s, via], i) =>
                    `<li class="${i ? '' : 'top'}"><span class="ucs">${cat}</span><span>${name}${via === 'prompt' ? ' <span class="ok">· from the prompt</span>' : ''}</span>` +
                    `<span class="bar"><i style="width:${Math.round(100 * Math.pow(s / top, 3))}%"></i></span></li>`).join('')}</ul>`;
        }

        list.innerHTML = EVENTS.map((e) => {
            const modes = e.id < 0 ? ['keep', 'swap'] : ['keep', 'swap', 'mute'];
            const span = e.id < 0 ? 'whole clip' : `${e.span[0].toFixed(2)}–${e.span[1].toFixed(2)} s`;
            return `<li class="event" data-key="${e.key}">` +
                `<span class="event-dot"></span>` +
                `<div class="event-main"><b>${e.name}</b><span class="span">${span}</span>` +
                `<div class="event-cand"><span class="ucs">${e.cands[0][0]}</span><span>${e.cands[0][1]}</span></div></div>` +
                `<div class="seg sm" role="group" aria-label="${e.name} decision">` +
                modes.map((m) => `<button type="button" data-m="${m}" class="${m === 'swap' ? 'hot' : m === 'mute' ? 'warm' : ''}">${m[0].toUpperCase() + m.slice(1)}</button>`).join('') +
                `</div></li>`;
        }).join('');

        function sync() {
            list.querySelectorAll('.event').forEach((li) => {
                const k = li.dataset.key, m = decisions[k];
                li.className = `event mode-${m}`;
                li.setAttribute('aria-current', k === selected);
                li.querySelector('.event-dot').style.background = m === 'swap' ? 'var(--accent)' : m === 'mute' ? 'var(--red)' : 'var(--dim)';
                li.querySelectorAll('[data-m]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.m === m));
            });
            readout();
        }

        list.addEventListener('click', (e) => {
            const li = e.target.closest('.event');
            if (!li) return;
            selected = li.dataset.key;
            const b = e.target.closest('[data-m]');
            if (b && decisions[selected] !== b.dataset.m) {
                decisions[selected] = b.dataset.m;
                render(); player.refresh();
            }
            sync(); draw();
        });

        sync();
        whenNear(matchEl, () => { render(); draw(); onResize(canvas, draw); });
    }

    /* ---------------- 03 mix: loudness target + limiter ---------------- */
    const mixEl = document.getElementById('mix-demo');
    if (mixEl) {
        const timeline = mixEl.querySelector('.timeline'), canvas = timeline.querySelector('canvas');
        const slider = mixEl.querySelector('#ceiling'), outCeil = mixEl.querySelector('output');
        const out = mixEl.querySelector('.readout'), buttons = mixEl.querySelectorAll('[data-lufs]');
        const fill = mixEl.querySelector('.lufs-fill'), mkT = mixEl.querySelector('.lufs-mk.target'), mkS = mixEl.querySelector('.lufs-mk.src');
        const scaleEl = mixEl.querySelector('.lufs-scale');
        const LO = -40, HI = 0, P = (v) => `${clamp((v - LO) / (HI - LO), 0, 1) * 100}%`;
        scaleEl.innerHTML = [-40, -30, -20, -10, 0].map((v) => `<span style="left:${P(v)}">${minus(v)}</span>`).join('');
        const lblS = mixEl.querySelector('.lufs-lbl.src'), lblT = mixEl.querySelector('.lufs-lbl.target');
        let target = -14, pre = null, preLufs = 0, res = null, busy = false, again = false;

        const player = makePlayer({
            root: mixEl, timeline, playBtn: mixEl.querySelector('.play'), timeEl: null, getStereo: () => res && res.st,
        });

        function run() {
            if (busy) { again = true; return; }
            busy = true;
            requestAnimationFrame(() => {
                const ceil = parseFloat(slider.value);
                res = master(pre, preLufs, target, ceil);
                outCeil.textContent = `${minus(ceil.toFixed(1))} dBTP`;
                drawMaster(canvas, res, ceil);
                fill.style.width = P(res.lufs); mkT.style.left = P(target); mkS.style.left = P(preLufs);
                lblS.style.left = P(preLufs); lblT.style.left = P(target);
                out.innerHTML =
                    `<span>integrated <b>${minus(res.lufs.toFixed(1))} LUFS</b></span>` +
                    `<span>gain <b>${signed(res.norm)} dB</b></span>` +
                    (res.gr > 0.05 ? `<span class="warn">limiter ${minus((-res.gr).toFixed(1))} dB on peaks</span>` : '<span class="ok">limiter idle</span>') +
                    `<span>true peak <b>${minus(res.tp.toFixed(1))} dBTP</b></span>`;
                player.refresh();
                busy = false;
                if (again) { again = false; run(); }
            });
        }

        buttons.forEach((b) => b.addEventListener('click', () => {
            target = parseFloat(b.dataset.lufs);
            buttons.forEach((o) => o.setAttribute('aria-pressed', o === b));
            run();
        }));
        slider.addEventListener('input', run);

        whenNear(mixEl, () => {
            // The all-swap render at a quiet, scratch-like level, as an LTX clip arrives.
            const s = getScene();
            pre = { L: Float32Array.from(s.render.L), R: Float32Array.from(s.render.R) };
            scale(pre, undb(-31 - lufs(pre)));
            preLufs = lufs(pre);
            run();
            onResize(canvas, () => res && drawMaster(canvas, res, parseFloat(slider.value)));
        });
    }

    /* ---------------- 01 search ---------------- */
    const searchEl = document.getElementById('search-demo');
    if (searchEl) {
        // t = metadata (FTS) rank, a = CLAP rank, 0 = not returned; w = best window (fraction of file).
        const QUERIES = [
            { q: 'heavy wooden door slam', ex: 'door_slam_event.wav', rows: [
                ['Door Wood Heavy Slam Close 01', 'DOORWood', '2.4 s', 1, 2, [0.04, 0.42], 'hit'],
                ['Door Barn Wood Slam Hard Rattle', 'DOORWood', '3.1 s', 2, 4, [0.08, 0.4], 'hit'],
                ['Door Interior Slam Latch', 'DOORWood', '1.9 s', 3, 1, [0.02, 0.5], 'hit'],
                ['Wood Impact Heavy Thud Plank', 'WOODImpt', '1.2 s', 0, 3, [0, 0.6], 'hit'],
                ['Door Antique Heavy Close Creak', 'DOORAntq', '5.2 s', 4, 0, [0.5, 0.8], 'creak'],
                ['Gate Wooden Slam Chain Rattle', 'DOORGate', '4.6 s', 5, 6, [0.18, 0.45], 'hit'],
                ['Cabinet Door Slam Small', 'DOORCab', '1.1 s', 6, 5, [0, 0.5], 'hit'],
            ], note: { text: 'all four words matched in name, description or keywords' } },
            { q: 'footsteps on wet pavement', ex: 'steps_event.wav', rows: [
                ['Footsteps Sneaker Wet Concrete Walk', 'FEETHmn', '38.0 s', 1, 1, [0.3, 0.42], 'steps'],
                ['Footsteps Boots Puddle Splash Slow', 'FEETHmn', '24.5 s', 2, 3, [0.55, 0.7], 'steps'],
                ['Footsteps Heels Wet Street Walk Away', 'FEETHmn', '19.2 s', 4, 2, [0.1, 0.3], 'steps'],
                ['Footsteps Leather Wet Asphalt Run', 'FEETHmn', '12.8 s', 3, 5, [0.6, 0.85], 'steps'],
                ['Water Splash Small Puddle Step', 'WATRSplsh', '2.2 s', 0, 4, [0, 0.55], 'hit'],
                ['Rain Concrete Light Steady', 'RAINConc', '2:00', 0, 6, [0.4, 0.48], 'steady'],
            ], note: { text: '"pavement" is in no file, so any-word matches fill in' } },
            { q: 'rain on a car roof', ex: 'bed.wav', rows: [
                ['Rain Car Roof Interior Heavy', 'RAINMetl', '1:30', 1, 2, [0.2, 0.3], 'steady'],
                ['Rain Metal Roof Light Drips', 'RAINMetl', '1:04', 2, 1, [0.6, 0.72], 'steady'],
                ['Rain Interior Car Windshield Wipers', 'RAINInt', '58.0 s', 3, 3, [0.35, 0.5], 'steady'],
                ['Rain Glass Window Close Steady', 'RAINGlas', '2:10', 0, 4, [0.1, 0.18], 'steady'],
                ['Car Roof Tap Knuckle', 'VEHCar', '3.0 s', 4, 0, [0.1, 0.5], 'hit'],
                ['Rain Concrete Street Night', 'RAINConc', '3:20', 5, 5, [0.7, 0.76], 'steady'],
            ], note: { text: '"a" and "on" dropped as stopwords' } },
        ];
        const STOP = new Set(['on', 'a', 'the', 'of', 'in']);
        const qbox = searchEl.querySelector('.search-q'), list = searchEl.querySelector('.results');
        const out = searchEl.querySelector('.readout');
        const modeBtns = searchEl.querySelectorAll('[data-mode]'), chipBtns = searchEl.querySelectorAll('[data-q]');
        let qi = 0, mode = 'hybrid', shown = [];

        const terms = (q) => q.toLowerCase().split(/\s+/).filter((w) => !STOP.has(w)).map((w) => w.replace(/s$/, ''));
        const highlight = (name, q) => {
            const ts = terms(q);
            return name.split(' ').map((w) => {
                const lw = w.toLowerCase();
                return ts.some((t) => lw.startsWith(t) || (t.startsWith(lw) && lw.length > 3)) ? `<mark>${w}</mark>` : w;
            }).join(' ');
        };

        // Tiny deterministic waveform per row, shaped by its kind.
        function miniWave(canvas, seed, kind, win, showWin) {
            const { ctx, w, h, dpr } = fit(canvas);
            const r = mulberry32(seed), mid = h / 2;
            if (showWin) {
                ctx.fillStyle = `rgba(${RGB.amber},.18)`;
                ctx.fillRect(win[0] * w, 0, (win[1] - win[0]) * w, h);
                ctx.fillStyle = `rgba(${RGB.amber},.9)`;
                ctx.fillRect(win[0] * w, h - 2 * dpr, (win[1] - win[0]) * w, 2 * dpr);
            }
            for (let x = 0; x < w; x += 2 * dpr) {
                const f = x / w;
                let a;
                if (kind === 'hit') a = f < 0.03 ? f / 0.03 : Math.exp(-(f - 0.03) * 6);
                else if (kind === 'creak') a = 0.25 + 0.5 * Math.abs(Math.sin(f * 9)) * (f > 0.5 ? 1.6 : 0.6);
                else if (kind === 'steps') a = 0.12 + 0.85 * Math.exp(-((f * 9) % 1) * 7);
                else a = 0.45 + 0.15 * Math.sin(f * 17);
                a = Math.min(1, a * (0.7 + 0.3 * r()));
                const inWin = showWin && f >= win[0] && f <= win[1];
                ctx.fillStyle = inWin ? `rgba(${RGB.amber},1)` : 'rgba(148,163,184,.55)';
                ctx.fillRect(x, mid - a * (h / 2 - 2 * dpr), dpr * 1.2, Math.max(dpr, 2 * a * (h / 2 - 2 * dpr)));
            }
        }

        function drawMinis() {
            list.querySelectorAll('canvas').forEach((c, k) => {
                const r = shown[k].r;
                miniWave(c, (qi + 1) * 97 + shown[k].i * 13, r[6], r[5], mode !== 'text');
            });
        }

        function render() {
            const Q = QUERIES[qi];
            qbox.innerHTML = mode === 'sound' ? `<span class="by-example">▸ by example: ${Q.ex}</span>` : Q.q;
            const rrf = (rk) => (rk ? 1 / (60 + rk) : 0);
            let rows = Q.rows.map((r, i) => ({ r, i }));
            if (mode === 'text') rows = rows.filter((x) => x.r[3]).sort((a, b) => a.r[3] - b.r[3]);
            else if (mode === 'sound') rows = rows.filter((x) => x.r[4]).sort((a, b) => a.r[4] - b.r[4]);
            else rows.sort((a, b) => (rrf(b.r[3]) + rrf(b.r[4])) - (rrf(a.r[3]) + rrf(a.r[4])));

            list.innerHTML = rows.map(({ r }, k) => {
                const [name, cat, dur, t, a] = r;
                const why = mode === 'text' ? `<span class="t">text ${t}</span>`
                    : mode === 'sound' ? `<span class="a">sound ${a}</span>`
                    : `${t ? `<span class="t">T${t}</span>` : ''}${t && a ? ' · ' : ''}${a ? `<span class="a">S${a}</span>` : ''}`;
                return `<li class="result" style="animation-delay:${k * 35}ms">` +
                    `<div class="result-name"><b>${mode === 'sound' ? name : highlight(name, Q.q)}</b>` +
                    `<span><span class="ucs">${cat}</span>${dur}</span></div>` +
                    `<canvas class="mini-wave" aria-hidden="true"></canvas><span class="why">${why}</span></li>`;
            }).join('');
            shown = rows;
            drawMinis();
            out.innerHTML = mode === 'text'
                ? `<span>metadata full-text</span><span>${Q.note.text}</span>`
                : mode === 'sound'
                    ? '<span>CLAP, window-level</span><span class="warn">amber = best-matching window</span><span>Enter plays from there</span>'
                    : '<span>reciprocal rank fusion of text and sound</span><span class="ok">T = text rank</span><span class="warn">S = sound rank</span>';
        }

        modeBtns.forEach((b) => b.addEventListener('click', () => {
            mode = b.dataset.mode;
            modeBtns.forEach((o) => o.setAttribute('aria-pressed', o === b));
            render();
        }));
        chipBtns.forEach((b) => b.addEventListener('click', () => {
            qi = +b.dataset.q;
            chipBtns.forEach((o) => o.setAttribute('aria-pressed', o === b));
            render();
        }));
        whenNear(searchEl, render);
        onResize(list, drawMinis);
    }

    // Build a demo lazily when it first nears the viewport.
    function whenNear(el, fn) {
        if (!('IntersectionObserver' in window)) { fn(); return; }
        const io = new IntersectionObserver((es) => {
            if (es.some((e) => e.isIntersecting)) { io.disconnect(); fn(); }
        }, { rootMargin: '400px 0px' });
        io.observe(el);
    }
})();
