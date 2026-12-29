# DAMMIT website

Static landing page. It's built from fuk-ai.io (`../fuk/web`) with the same structure,
spacing and type, and DAMMIT's teal on slate instead of FUK's purple. There's no build
step and nothing to install.

```bash
python3 -m http.server -d web 8080    # then open http://127.0.0.1:8080
```

| File | What |
|---|---|
| `index.html` | The page. Canonical and `og:url` assume `https://dammit-ai.io/`, so confirm the domain before deploying. |
| `css/header.css` | Header, nav and the **Sisters** menu (links to fuk-ai.io; add new siblings as more `.sister` entries). |
| `css/landing.css` | Everything else. Tokens are at the top. |
| `js/landing.js` | Reveal-on-scroll, copy button, sisters menu, the three demos, and `tieTail`, which keeps the last line of a text block from being one or two words. |
| `images/` | `dammit_mark.svg` (same as the app icon), `og_img.png` (1200x630 share picture for links), `sisters/` (FUK's, WTF's and the CUSS marks, copied from the CUSS site's `web/images/`). |

## The demos

No audio files are shipped. `js/landing.js` synthesises an 8 s, 48 kHz "rain-soaked street at night"
scene (the FUK test clip's prompt) in two versions: the muddy scratch an AV model gives you and
cleaner stand-ins for library sounds. The swaps are level-matched the way `core/match/render.py` does it.

- **Hero / Match:** A/B and per-event Keep/Swap/Mute over that scene. The candidate names are
  UCS-style examples, not a real search.
- **Mix:** a JS port of `core/mix/loudness.py` and the gain/re-measure loop in `core/mix/mixer.py`.
  It reads −3.01 / 0.00 / −20.00 LUFS on the BS.1770 reference tones and limits +6.5 dBTP noise to
  −1.00 dBTP. If the Python changes, port the change here too.
- **Search:** static example rows, ranked per mode (text rank, sound rank, RRF with k = 60).
