"""Exact optimal-play solver for Poker Dice (Yahtzee-style, 15 categories).

The bot maximises its expected final score (category points + upper bonus).
A precomputed table holds V[filled_mask][upper] -- the expected points still
to come from a scorecard state when playing optimally:

  * filled_mask: 15-bit set of categories already used (CATEGORY_IDS order);
  * upper: upper-section sum so far, capped at BONUS_THRESHOLD (63).

The table is built offline by tools/build_pd_table.py (numpy, ~2 minutes) and
loaded here with the standard library only. With it, each turn decision is an
exact expectimax over the three rolls of the current turn (a few ms in pure
Python):

  first roll -> keep (2 rolls left) -> roll -> keep (1 left) -> roll -> category

The state of the turn is the multiset of dice, so only 252 dice outcomes and
462 keep choices exist; that keeps both the table build and the lookups small.
"""

import array
import gzip
import math
import os
import sys
from functools import lru_cache
from itertools import combinations_with_replacement
from typing import Dict, List, Optional, Sequence, Tuple

from poker_dice import (CATEGORY_IDS, BONUS_THRESHOLD, BONUS_SCORE,
                        score_for_category)

N_CATS = len(CATEGORY_IDS)
UPPER_IDX = tuple(range(6))           # ones..sixes are the first six ids
UPPER_STATES = BONUS_THRESHOLD + 1    # 0..63, 63 means "bonus reached"
FULL_MASK = (1 << N_CATS) - 1
TABLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'pd_optimal_values.bin.gz')

# --- dice multisets ---------------------------------------------------------

DICE: List[Tuple[int, ...]] = list(combinations_with_replacement(range(1, 7), 5))
DICE_INDEX: Dict[Tuple[int, ...], int] = {d: i for i, d in enumerate(DICE)}
KEEPS: List[Tuple[int, ...]] = [k for n in range(6)
                                for k in combinations_with_replacement(range(1, 7), n)]
KEEP_INDEX: Dict[Tuple[int, ...], int] = {k: i for i, k in enumerate(KEEPS)}


def _multiset_prob(roll: Tuple[int, ...]) -> float:
    counts: Dict[int, int] = {}
    for v in roll:
        counts[v] = counts.get(v, 0) + 1
    ways = math.factorial(len(roll))
    for c in counts.values():
        ways //= math.factorial(c)
    return ways / 6 ** len(roll)


def _build_transitions() -> List[List[Tuple[int, float]]]:
    """TRANS[k] = [(dice_index, probability)] after keeping KEEPS[k]."""
    trans = []
    for keep in KEEPS:
        n = 5 - len(keep)
        row = []
        for roll in combinations_with_replacement(range(1, 7), n):
            final = tuple(sorted(keep + roll))
            row.append((DICE_INDEX[final], _multiset_prob(roll)))
        trans.append(row)
    return trans


def _sub_multisets(dice: Tuple[int, ...]) -> List[Tuple[int, ...]]:
    subs = set()
    for bits in range(32):
        subs.add(tuple(sorted(dice[i] for i in range(5) if (bits >> i) & 1)))
    return sorted(subs, key=lambda k: (-len(k), k))   # keep-all first


TRANS = _build_transitions()
SUB_KEEPS: List[List[int]] = [[KEEP_INDEX[k] for k in _sub_multisets(d)] for d in DICE]
EMPTY_KEEP = KEEP_INDEX[()]
SCORES: List[List[int]] = [[score_for_category(list(d), c) for d in DICE]
                           for c in CATEGORY_IDS]

# --- value table --------------------------------------------------------------

_TABLE: Optional[array.array] = None


def table_available() -> bool:
    return os.path.exists(TABLE_PATH)


def _table() -> array.array:
    global _TABLE
    if _TABLE is None:
        with gzip.open(TABLE_PATH, 'rb') as fh:
            data = fh.read()
        arr = array.array('f')
        arr.frombytes(data)
        if sys.byteorder != 'little':
            arr.byteswap()
        if len(arr) != (FULL_MASK + 1) * UPPER_STATES:
            raise ValueError('pd_optimal_values table has the wrong size')
        _TABLE = arr
    return _TABLE


def future_value(mask: int, upper: int) -> float:
    return _table()[mask * UPPER_STATES + upper]


def state_of(scorecard: Dict[str, Optional[int]]) -> Tuple[int, int]:
    mask = 0
    upper = 0
    for i, c in enumerate(CATEGORY_IDS):
        v = scorecard.get(c)
        if v is not None:
            mask |= 1 << i
            if i in UPPER_IDX:
                upper += v
    return mask, min(upper, BONUS_THRESHOLD)


def category_value(d_idx: int, cat_idx: int, mask: int, upper: int) -> float:
    """Points now + bonus gained now + optimal expected points afterwards."""
    s = SCORES[cat_idx][d_idx]
    nmask = mask | (1 << cat_idx)
    if cat_idx in UPPER_IDX:
        nu = min(BONUS_THRESHOLD, upper + s)
        bonus = BONUS_SCORE if upper < BONUS_THRESHOLD <= nu else 0
        return s + bonus + future_value(nmask, nu)
    return s + future_value(nmask, upper)


@lru_cache(maxsize=256)
def _turn_tables(mask: int, upper: int):
    """Per-state values of the current turn (cached: one state per turn).

    final[d]  - best value when the dice are final;
    e1[k]     - expected value of keeping k with one roll left;
    g1[d]     - best value holding dice d with one roll left;
    e2[k]     - expected value of keeping k with two rolls left.
    """
    open_cats = [c for c in range(N_CATS) if not (mask >> c) & 1]
    final = [max(category_value(d, c, mask, upper) for c in open_cats)
             for d in range(len(DICE))]
    e1 = [sum(p * final[d] for d, p in row) for row in TRANS]
    g1 = [max(e1[k] for k in SUB_KEEPS[d]) for d in range(len(DICE))]
    e2 = [sum(p * g1[d] for d, p in row) for row in TRANS]
    return final, e1, e2


def best_keep_multiset(dice: Sequence[int], rolls_left: int,
                       scorecard: Dict[str, Optional[int]]) -> Tuple[int, ...]:
    mask, upper = state_of(scorecard)
    _, e1, e2 = _turn_tables(mask, upper)
    values = e1 if rolls_left <= 1 else e2
    d_idx = DICE_INDEX[tuple(sorted(dice))]
    best_k, best_v = None, -1e18
    for k in SUB_KEEPS[d_idx]:            # keep-all first: ties never reroll
        if values[k] > best_v + 1e-9:
            best_k, best_v = k, values[k]
    return KEEPS[best_k]


def best_keep_mask(dice: Sequence[int], rolls_left: int,
                   scorecard: Dict[str, Optional[int]]) -> int:
    """Keep decision as a bit mask over dice positions (bit i = keep die i)."""
    want = list(best_keep_multiset(dice, rolls_left, scorecard))
    mask = 0
    for i, v in enumerate(dice):
        if v in want:
            want.remove(v)
            mask |= 1 << i
    return mask


def best_category(dice: Sequence[int], scorecard: Dict[str, Optional[int]]) -> str:
    mask, upper = state_of(scorecard)
    d_idx = DICE_INDEX[tuple(sorted(dice))]
    open_cats = [c for c in range(N_CATS) if not (mask >> c) & 1]
    best = max(open_cats, key=lambda c: category_value(d_idx, c, mask, upper))
    return CATEGORY_IDS[best]
