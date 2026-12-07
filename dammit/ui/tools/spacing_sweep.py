"""Snap hard-coded padding/margin/gap values in the UI's CSS to the spacing scale.

    python dammit/ui/tools/spacing_sweep.py dammit/ui/src/styles           # report
    python dammit/ui/tools/spacing_sweep.py dammit/ui/src/styles --write   # rewrite
    python dammit/ui/tools/spacing_sweep.py dammit/ui/src/styles --check   # exit 1 if any

Every value from 2px to 48px becomes the nearest step of the scale in
variables.css (ties go to the smaller step). Left alone: 0, auto, negatives,
em/%, hairlines under 2px, and anything already using var() or calc().
Same tool as FUK's (fuk/ui/tools/spacing_sweep.py), but it matches
declarations anywhere on a line: DAMMIT writes one-line rules.
"""
import collections
import re
import sys
from pathlib import Path

SCALE = {2: '--spacing-2xs', 4: '--spacing-xs', 6: '--spacing-xs-sm', 8: '--spacing-sm',
         12: '--spacing-md', 16: '--spacing-lg', 24: '--spacing-xl', 32: '--spacing-2xl',
         48: '--spacing-3xl'}
STEPS = sorted(SCALE)
DECL = re.compile(r'(?<![\w-])((?:padding|margin|gap|row-gap|column-gap)(?:-[a-z]+)*)(\s*:\s*)'
                  r'([^;{}]+?)(\s*[;}])')
NUM = re.compile(r'^(\d*\.?\d+)(rem|px)$')


def snap(tok, stats):
    m = NUM.match(tok)
    if not m:
        return tok
    px = float(m.group(1)) * (16 if m.group(2) == 'rem' else 1)
    if px < 1.5 or px > 48:
        return tok
    best = min(STEPS, key=lambda s: (abs(s - px), s))   # nearest; ties go to the smaller step
    stats[(tok, best)] += 1
    return f'var({SCALE[best]})'


def sweep(text, stats):
    changed = 0

    def fix(m):
        nonlocal changed
        value = m.group(3)
        if 'var(' in value or 'calc(' in value:
            return m.group(0)
        new = ' '.join(snap(t, stats) for t in value.split())
        if new == value:
            return m.group(0)
        changed += 1
        return f'{m.group(1)}{m.group(2)}{new}{m.group(4)}'

    return DECL.sub(fix, text), changed


def main() -> int:
    root = Path(sys.argv[1])
    write, check = '--write' in sys.argv, '--check' in sys.argv
    stats, total = collections.Counter(), 0
    for f in sorted(root.rglob('*.css')):
        text, n = sweep(f.read_text(), stats)
        total += n
        if write and n:
            f.write_text(text)
    print('declarations changed:', total)
    for (tok, px), n in sorted(stats.items(), key=lambda x: -x[1])[:30]:
        print(f'{n:4} {tok:>8} -> {px}px')
    return 1 if check and total else 0


if __name__ == '__main__':
    sys.exit(main())
