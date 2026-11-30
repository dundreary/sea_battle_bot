"""Build pd_optimal_values.bin.gz -- the optimal-play value table for the
Poker Dice bot (see pd_solver.py). Needs numpy; the server does not.

    python3 tools/build_pd_table.py

V[mask][upper] = expected points still to come (categories + upper bonus)
from a scorecard state, with optimal play. Computed backwards from the full
scorecard: for each state the three rolls of one turn are solved exactly.
Rebuild it whenever scoring rules or categories change.
"""

import gzip
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('BOT_TOKEN', 'build:table')

import pd_solver as S  # noqa: E402

U = S.UPPER_STATES
ND, NK = len(S.DICE), len(S.KEEPS)

P = np.zeros((NK, ND))
for k, row in enumerate(S.TRANS):
    for d, p in row:
        P[k, d] += p
PT = P.T.copy()
width = max(len(s) for s in S.SUB_KEEPS)
SUB = np.array([s + [s[0]] * (width - len(s)) for s in S.SUB_KEEPS])
SC = np.array(S.SCORES, dtype=np.float64)          # (cats, dice)
u = np.arange(U)[:, None]                            # (U, 1)

V = np.zeros((S.FULL_MASK + 1, U))
masks = sorted(range(S.FULL_MASK), key=lambda m: -bin(m).count('1'))
t0 = time.time()
for n, mask in enumerate(masks):
    F = np.full((U, ND), -1e18)
    for c in range(S.N_CATS):
        if (mask >> c) & 1:
            continue
        s = SC[c][None, :]
        nxt = V[mask | (1 << c)]
        if c in S.UPPER_IDX:
            nu = np.minimum(S.BONUS_THRESHOLD, u + s).astype(int)
            bonus = np.where((u < S.BONUS_THRESHOLD) & (nu >= S.BONUS_THRESHOLD),
                             S.BONUS_SCORE, 0)
            val = s + bonus + nxt[nu]
        else:
            val = s + nxt[:, None]
        np.maximum(F, val, out=F)
    G1 = (F @ PT)[:, SUB].max(axis=2)       # one roll left
    G2 = (G1 @ PT)[:, SUB].max(axis=2)      # two rolls left
    V[mask] = G2 @ P[S.EMPTY_KEEP]          # first roll is random
    if n % 4096 == 0:
        print(f'{n}/{len(masks)} {time.time() - t0:.0f}s', flush=True)

print(f'expected optimal score from an empty card: {V[0, 0]:.2f}')
data = V.astype('<f4').tobytes()
with gzip.open(S.TABLE_PATH, 'wb', compresslevel=9) as fh:
    fh.write(data)
print('wrote', S.TABLE_PATH, os.path.getsize(S.TABLE_PATH), 'bytes')
