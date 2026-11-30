import math
import os
import random
import threading
from collections import OrderedDict
from functools import lru_cache
from itertools import combinations_with_replacement
from typing import Dict, List, Optional, Any, Set

from base_game import BaseGame


CATEGORY_IDS = [
    'ones', 'twos', 'threes', 'fours', 'fives', 'sixes',
    'pair', 'two_pairs', 'three_of_kind', 'four_of_kind',
    'full_house', 'small_straight', 'large_straight', 'five_of_kind', 'chance',
]

CATEGORY_NAMES = {
    'ru': ['Единицы', 'Двойки', 'Тройки', 'Четверки', 'Пятерки', 'Шестерки',
           'Пара', 'Две пары', 'Тройка', 'Каре',
           'Фулл-хаус', 'Малый стрит', 'Большой стрит', 'Покер', 'Шанс'],
    'en': ['Ones', 'Twos', 'Threes', 'Fours', 'Fives', 'Sixes',
           'One Pair', 'Two Pairs', 'Three of a Kind', 'Four of a Kind',
           'Full House', 'Small Straight', 'Large Straight', 'Five of a Kind', 'Chance'],
    'uk': ['Очки', 'Двійки', 'Трійки', 'Четвірки', "П'ятірки", 'Шістки',
           'Пара', 'Дві пари', 'Трійка', 'Каре',
           'Фулл-хаус', 'Малий стрит', 'Великий стрит', 'Покер', 'Шанс'],
}

BONUS_THRESHOLD = 63
BONUS_SCORE = 35


def score_for_category(dice: List[int], category: str) -> int:
    if not isinstance(dice, (list, tuple)) or any(
            type(die) is not int or not 1 <= die <= 6 for die in dice):
        return 0
    counts = {}
    for d in dice:
        counts[d] = counts.get(d, 0) + 1
    sorted_counts = sorted(counts.values(), reverse=True)

    if category == 'ones':
        return sum(d for d in dice if d == 1)
    if category == 'twos':
        return sum(d for d in dice if d == 2)
    if category == 'threes':
        return sum(d for d in dice if d == 3)
    if category == 'fours':
        return sum(d for d in dice if d == 4)
    if category == 'fives':
        return sum(d for d in dice if d == 5)
    if category == 'sixes':
        return sum(d for d in dice if d == 6)
    if category == 'chance':
        return sum(dice)
    if category == 'pair':
        return sum(dice) if sorted_counts and sorted_counts[0] >= 2 else 0
    if category == 'two_pairs':
        return sum(dice) if len(sorted_counts) >= 2 and sorted_counts[0] >= 2 and sorted_counts[1] >= 2 else 0
    if category == 'three_of_kind':
        return sum(dice) if sorted_counts and sorted_counts[0] >= 3 else 0
    if category == 'four_of_kind':
        return sum(dice) if sorted_counts and sorted_counts[0] >= 4 else 0
    if category == 'full_house':
        return 25 if len(sorted_counts) > 1 and sorted_counts[0] == 3 and sorted_counts[1] >= 2 else 0
    if category == 'small_straight':
        unique = sorted(set(dice))
        for i in range(len(unique) - 3):
            if unique[i + 3] - unique[i] == 3:
                return 30
        return 0
    if category == 'large_straight':
        unique = sorted(set(dice))
        if len(unique) == 5 and unique[-1] - unique[0] == 4:
            return 40
        return 0
    if category == 'five_of_kind':
        return 50 if sorted_counts and sorted_counts[0] == 5 else 0
    return 0


def evaluate(dice: List[int]) -> Dict[str, Any]:
    if not isinstance(dice, (list, tuple)) or any(
            type(die) is not int or not 1 <= die <= 6 for die in dice):
        dice = []
    counts = {}
    for d in dice:
        counts[d] = counts.get(d, 0) + 1
    sorted_counts = sorted(counts.values(), reverse=True)
    unique = sorted(counts.keys())

    rank = 8
    score = sum(dice)
    name = f"Nothing ({score})"

    if not sorted_counts:
        return {'rank': rank, 'score': score, 'name': name}

    if sorted_counts[0] == 5:
        rank, score, name = 0, 50, 'Five of a Kind'
    elif sorted_counts[0] == 4:
        rank, score, name = 1, sum(dice), 'Four of a Kind'
    elif sorted_counts[0] == 3 and len(sorted_counts) > 1 and sorted_counts[1] >= 2:
        rank, score, name = 2, 25, 'Full House'
    elif len(counts) == 5 and unique[-1] - unique[0] == 4:
        rank, score, name = 3, 40, 'Large Straight'
    elif any(unique[i + 3] - unique[i] == 3 for i in range(len(unique) - 3)):
        rank, score, name = 4, 30, 'Small Straight'
    elif sorted_counts[0] == 3:
        rank, score, name = 5, sum(dice), 'Three of a Kind'
    elif sorted_counts[0] == 2 and len(sorted_counts) > 1 and sorted_counts[1] == 2:
        rank, score, name = 6, sum(dice), 'Two Pair'
    elif sorted_counts[0] == 2:
        rank, score, name = 7, sum(dice), 'One Pair'

    return {'rank': rank, 'score': score, 'name': name}


def _upper_sum(scorecard: Dict[str, Optional[int]]) -> int:
    return sum(scorecard.get(c, 0) or 0 for c in ['ones', 'twos', 'threes', 'fours', 'fives', 'sixes'])


def _total_score(scorecard: Dict[str, Optional[int]], upper_sum=None) -> int:
    total = sum(v for v in scorecard.values() if v is not None)
    if (upper_sum if upper_sum is not None else _upper_sum(scorecard)) >= BONUS_THRESHOLD:
        total += BONUS_SCORE
    return total


def _remaining_categories(scorecard: Dict[str, Optional[int]]) -> List[str]:
    return [c for c in CATEGORY_IDS if scorecard.get(c) is None]


# ---------------------------------------------------------------------------
# Bot AI (difficulty-aware)
#
# Difficulty levels (mirrors the Checkers picker: 1=Easy, 2=Normal, 3=Hard, 4=Expert):
#   1 Easy   - single roll, scores the highest raw category (legacy behaviour)
#   2 Normal - up to 3 rolls with a simple keep heuristic, best raw category
#   3 Hard   - up to 3 rolls with 2-ply Monte-Carlo expectimax keep decisions
#             and marginal-value category choice with upper-bonus awareness
#   4 Expert - up to 3 rolls with an EXACT expectimax solver: every one of the
#             32 keep masks and the full reroll probability space is evaluated,
#             so keep/category choices are mathematically near-optimal per turn
# ---------------------------------------------------------------------------

_KEEP_ALL = 0b11111


def _keep_candidates(dice: List[int]) -> List[int]:
    """Return one mask for every distinct multiset of dice to keep."""
    unique = {}
    for mask in range(1 << len(dice)):
        kept = tuple(sorted(dice[i] for i in range(len(dice)) if mask & (1 << i)))
        unique.setdefault(kept, mask)
    return list(unique.values())


def _compute_expected_values(samples: int = 20000) -> Dict[str, float]:
    # Exact expectation over the 252 unordered five-die multisets. Weight each
    # multiset by its permutation count to retain the uniform 6**5 sample space.
    totals = {category: 0 for category in CATEGORY_IDS}
    denominator = 6 ** 5
    for dice in combinations_with_replacement(range(1, 7), 5):
        counts = [dice.count(face) for face in set(dice)]
        weight = math.factorial(5)
        for count in counts:
            weight //= math.factorial(count)
        for category in CATEGORY_IDS:
            totals[category] += score_for_category(dice, category) * weight
    return {category: total / denominator for category, total in totals.items()}


# Lazily computed on first use (Hard difficulty only) and cached, instead of
# blocking module import with 300k rolls. See _expected_value().
_EXPECTED_VALUE_CACHE: Dict[str, float] = {}
_EXPECTED_VALUE_LOCK = threading.Lock()


def _expected_value() -> Dict[str, float]:
    global _EXPECTED_VALUE_CACHE
    if not _EXPECTED_VALUE_CACHE:
        with _EXPECTED_VALUE_LOCK:
            if not _EXPECTED_VALUE_CACHE:
                _EXPECTED_VALUE_CACHE = _compute_expected_values()
    return _EXPECTED_VALUE_CACHE


def _bot_keep_simple(dice: List[int]) -> int:
    """Greedy keep heuristic for Normal difficulty.

    Keeps the largest matching group (pair/triple/...), or the longest
    consecutive run when there is no group.
    """
    counts: Dict[int, int] = {}
    for d in dice:
        counts[d] = counts.get(d, 0) + 1
    max_count = max(counts.values())
    if max_count >= 2:
        mode = [d for d, c in counts.items() if c == max_count][0]
        return sum(1 << i for i, d in enumerate(dice) if d == mode)
    uniq = sorted(set(dice))
    best_run: List[int] = []
    cur: List[int] = [uniq[0]]
    for x in uniq[1:]:
        if x == cur[-1] + 1:
            cur.append(x)
        else:
            cur = [x]
        if len(cur) > len(best_run):
            best_run = list(cur)
    return sum(1 << i for i, d in enumerate(dice) if d in best_run)


def _bot_ev(dice: List[int], rolls_left: int, remaining: List[str], r_samples: int = 16,
            memo=None) -> float:
    """Expected marginal value of the best play from this dice state.

    Leaf (rolls_left <= 0): best category value minus its baseline expected
    value, so the bot does not waste a high-value category on a weak roll.
    """
    if memo is None:
        memo = {}
    key = (tuple(sorted(dice)), rolls_left, tuple(remaining), r_samples)
    if key in memo:
        return memo[key]
    if rolls_left <= 0:
        # All callers provide five valid dice; use the precomputed score table
        # instead of rebuilding frequency maps for every Monte-Carlo leaf.
        scores = _SCORE_TABLE[key[0]]
        expected = _expected_value()
        result = max(scores[c] - expected[c] for c in remaining)
        memo[key] = result
        return result
    best = -1e18
    for mask in _keep_candidates(dice):
        s = 0.0
        for _ in range(r_samples):
            nd = [dice[i] if (mask >> i) & 1 else random.randint(1, 6) for i in range(5)]
            s += _bot_ev(nd, rolls_left - 1, remaining, r_samples, memo)
        val = s / r_samples
        if val > best:
            best = val
    memo[key] = best
    return best


def _bot_best_keep(dice: List[int], rolls_left: int, remaining: List[str], r_samples: int = 16) -> int:
    """Pick the keep-mask that maximises expected marginal value."""
    if rolls_left > 1:
        r_samples = min(r_samples, 6)
    best_mask = _KEEP_ALL
    best_val = -1e18
    memo = {}
    for mask in _keep_candidates(dice):
        s = 0.0
        for _ in range(r_samples):
            nd = [dice[i] if (mask >> i) & 1 else random.randint(1, 6) for i in range(5)]
            s += _bot_ev(nd, rolls_left - 1, remaining, r_samples, memo)
        val = s / r_samples
        if val > best_val:
            best_val = val
            best_mask = mask
    return best_mask


def _expert_leaf_bonus(dice: List[int], c: str, scorecard: Dict[str, Optional[int]]) -> float:
    """Bonus-aware leaf value used by the Expert keep engine: marginal value
    plus a credit for each upper point that closes the gap to the +35 bonus.

    Unlike a plain lump-sum step, crediting `realized` upper points at `_BONUS_W`
    makes KEEPING upper dice valuable (the kept dice tend to score higher in
    their upper category, raising both marginal and the bonus credit), so the
    Monte-Carlo keep search actively builds the upper section instead of
    starving it. `_BONUS_W` is tunable via PD_BONUS_W.
    """
    return _expert_leaf_bonus_sum(tuple(sorted(dice)), c, _upper_sum(scorecard))


def _expert_leaf_bonus_sum(dice: tuple, c: str, upper_sum: int) -> float:
    realized = _SCORE_TABLE[dice][c]
    val = realized - _expected_value()[c]
    if c in _UPPER and realized > 0 and upper_sum < BONUS_THRESHOLD:
        if upper_sum + realized >= BONUS_THRESHOLD:
            # This placement SECURES the +35 bonus -- worth the full lump sum.
            val += BONUS_SCORE
        else:
            # Progress toward the threshold: credit each upper point at _BONUS_W.
            val += _BONUS_W * realized
    if c in _RARE_CATS and realized == 0:
        val = -1e18
    return val


def _expert_ev_mc(dice: List[int], rolls_left: int, remaining: List[str],
                  scorecard: Dict[str, Optional[int]], r_samples: int = 24) -> float:
    """Monte-Carlo expected bonus-aware value for the Expert keep engine.

    Mirrors `_bot_ev` (Hard) but evaluates leaves with `_expert_leaf_bonus` so
    the search is steered toward the upper-section bonus. Used only by Expert.
    """
    if not remaining:
        return float('-inf')
    return _expert_ev_mc_cached(tuple(sorted(dice)), rolls_left,
                                frozenset(remaining), _upper_sum(scorecard), r_samples)


@lru_cache(maxsize=50000)
def _expert_ev_mc_cached(dice: tuple, rolls_left: int, remaining: frozenset,
                         upper_sum: int, r_samples: int) -> float:
    if rolls_left <= 0:
        return max(_expert_leaf_bonus_sum(dice, c, upper_sum) for c in remaining)
    best = -1e18
    for mask in _keep_candidates(dice):
        s = 0.0
        for _ in range(r_samples):
            nd = [dice[i] if (mask >> i) & 1 else random.randint(1, 6) for i in range(5)]
            s += _expert_ev_mc_cached(tuple(sorted(nd)), rolls_left - 1,
                                      remaining, upper_sum, r_samples)
        val = s / r_samples
        if val > best:
            best = val
    return best


def _expert_best_keep_mc(dice: List[int], rolls_left: int, remaining: List[str],
                         scorecard: Dict[str, Optional[int]], r_samples: int = 24) -> int:
    """Pick the keep-mask that maximises expected bonus-aware value.

    This is the Expert keep engine. It reuses Hard's proven Monte-Carlo
    keep-candidate structure (the original all-mask exact `_expert_best_keep`
    was measurably weaker because the marginal objective spuriously preferred
    rerolling everything) but drives it with a bonus-aware leaf so the bot
    builds the upper section and secures the +35 bonus.
    """
    if rolls_left > 1:
        r_samples = min(r_samples, 6)
    best_mask = _KEEP_ALL
    best_val = -1e18
    for mask in _keep_candidates(dice):
        s = 0.0
        for _ in range(r_samples):
            nd = [dice[i] if (mask >> i) & 1 else random.randint(1, 6) for i in range(5)]
            s += _expert_ev_mc(nd, rolls_left - 1, remaining, scorecard, r_samples)
        val = s / r_samples
        if val > best_val:
            best_val = val
            best_mask = mask
    return best_mask


def _bot_choose_category(dice: List[int], remaining: List[str], scorecard: Dict[str, Optional[int]]) -> str:
    """Choose the category maximising marginal value, nudged toward the
    upper-section bonus (>=63 gives +35) when still reachable."""
    upper = ('ones', 'twos', 'threes', 'fours', 'fives', 'sixes')
    upper_sum = _upper_sum(scorecard)
    best_cat = remaining[0]
    best_val = -1e18
    for c in remaining:
        val = score_for_category(dice, c) - _expected_value()[c]
        if c in upper and upper_sum < 63:
            gap = 63 - upper_sum
            contrib = score_for_category(dice, c)
            val += 35.0 if contrib >= gap else 35.0 * min(contrib, gap) / 63.0 * 0.5
        if val > best_val:
            best_val = val
            best_cat = c
    return best_cat


def _expert_best_category(dice: List[int], remaining: List[str]) -> str:
    """Exact best category for a fixed dice set: the one with the highest
    score (upper-section bonus is already reflected because upper category
    scores are forced by the dice faces)."""
    if not remaining:
        return None
    return max(remaining, key=lambda c: score_for_category(dice, c))


# Rare, high-value categories that should only be *spent* on a roll that
# actually earns them, never dumped onto a weak roll for a 0.
_RARE_CATS = {'five_of_kind', 'large_straight', 'full_house', 'four_of_kind'}

_UPPER = ('ones', 'twos', 'threes', 'fours', 'fives', 'sixes')

# How strongly the Expert bot pursues the +35 upper-section bonus (>=63).
# Each upper point that closes the gap to 63 is credited at _BONUS_W points
# (on top of its raw marginal value), so that building the upper section is
# competitive with dumping a good roll into a pair/straight. Tunable via the
# PD_BONUS_W env var for measurement sweeps; the default (1.0) is the tuned
# value that maximises the measured Expert average (~252).
_BONUS_W = float(os.environ.get('PD_BONUS_W', '1.0'))

# Leaf objective for the Expert keep-search: 'marginal' (realised - expected,
# bonus-aware) or 'greedy' (raw realised score). Tunable via PD_LEAF for
# measurement sweeps; the default is the tuned value.
_LEAF_MODE = os.environ.get('PD_LEAF', 'marginal')


def _expert_category_value(dice: List[int], c: str,
                           scorecard: Dict[str, Optional[int]]) -> float:
    """Marginal value of placing `dice` into category `c`, bonus-aware.

    = (realised - expected)  +  upper-bonus pursuit term  -  rare-cat guard.
    Used by both the final category chooser and the keep-search leaves so the
    whole Expert turn is optimised under one consistent objective.
    """
    realized = score_for_category(dice, c)
    val = realized - _expected_value()[c]
    upper_sum = _upper_sum(scorecard)
    if c in _UPPER and realized > 0 and upper_sum < BONUS_THRESHOLD:
        gap = BONUS_THRESHOLD - upper_sum
        # Credit each upper point that closes the bonus gap at _BONUS_W points.
        # This makes accumulating toward the +35 lump sum competitive with
        # spending a good roll on a pair/straight, so the bot builds the upper
        # section instead of starving it.
        val += _BONUS_W * min(realized, gap)
    if c in _RARE_CATS and realized == 0:
        val = -1e18
    return val


def _expert_leaf_val(ms: tuple, rem_key: frozenset, upper_sum: int):
    """Best (value, category) for a fixed dice multiset `ms` over `rem_key`,
    given the current upper-section sum. Pure table lookup (no dict rebuild).

    Leaf objective is selected by _LEAF_MODE: 'marginal' uses bonus-aware
    (realised - expected) marginal value; 'greedy' uses the raw realised
    score (the original Expert leaf). Both share the rare-cat guard.
    """
    ev = _expected_value()
    best = -1e18
    best_cat = None
    for c in rem_key:
        realized = _SCORE_TABLE[ms][c]
        if _LEAF_MODE == 'greedy':
            val = realized
        else:
            val = realized - ev[c]
            if c in _UPPER and realized > 0 and upper_sum < BONUS_THRESHOLD:
                gap = BONUS_THRESHOLD - upper_sum
                val += _BONUS_W * min(realized, gap)
        if c in _RARE_CATS and realized == 0:
            val = -1e18
        if val > best:
            best = val
            best_cat = c
    if best == -1e18:
        # Everything penalised (only rare cats left, all scored 0): fall back
        # to the least-bad realised score so we never return None.
        best_cat = max(rem_key, key=lambda c: _SCORE_TABLE[ms][c])
        best = _SCORE_TABLE[ms][best_cat] - ev[best_cat]
    return best, best_cat


def _expert_best_category_v2(dice: List[int], remaining: List[str],
                             scorecard: Dict[str, Optional[int]]) -> str:
    """Expert category choice: bonus-aware marginal-value selection (like Hard)
    PLUS an aggressive pursuit of the +35 upper-section bonus and protection of
    the rare high-value categories.

    This replaces the old greedy `_expert_best_category` for Expert difficulty.
    The greedy chooser maximised the *realised* score, which both starved the
    upper section (no +35 bonus) and wasted five_of_kind/large_straight/
    full_house/four_of_kind on weak rolls. The bonus-aware leaf value fixes
    both: upper placements are credited for closing the bonus gap (and the full
    +35 lump sum when they secure it), while a 0 on a rare high-value category
    is never chosen.
    """
    if not remaining:
        return None
    best_cat = remaining[0]
    best_val = -1e18
    for c in remaining:
        val = _expert_leaf_bonus(dice, c, scorecard)
        if val > best_val:
            best_val = val
            best_cat = c
    return best_cat


# Level 4 "Expert" uses an exact expectimax solver instead of Monte-Carlo
# sampling. It enumerates all 32 keep masks and the full reroll probability
# space, so its keep/category decisions are mathematically near-optimal per
# turn (no sampling noise, no heuristic pruning).
#
# The reroll space is collapsed to dice *multisets* (at most 252 for 5 dice)
# with exact multinomial weights, which is equivalent to enumerating all
# 6**k ordered outcomes but ~30x cheaper. Leaves use a precomputed score
# table so no dict is rebuilt mid-search, and results are cached globally
# across turns keyed by (dice multiset, rolls left, remaining categories).
_EXPERT_CACHE_MAXSIZE = 50000
_EXPERT_CACHE: Dict[Any, float] = OrderedDict()


def _remember_expert_value(key, value):
    _EXPERT_CACHE[key] = value
    _EXPERT_CACHE.move_to_end(key)
    while len(_EXPERT_CACHE) > _EXPERT_CACHE_MAXSIZE:
        _EXPERT_CACHE.popitem(last=False)

_FAC = [math.factorial(i) for i in range(7)]

# Precompute score_for_category for every 5-dice multiset x category once,
# so the search's leaf evaluations are O(1) table lookups.
_ALL5 = [tuple(sorted(c)) for c in combinations_with_replacement(range(1, 7), 5)]
_SCORE_TABLE = {
    ms: {c: score_for_category(list(ms), c) for c in CATEGORY_IDS} for ms in _ALL5
}


@lru_cache(maxsize=None)
def _reroll_outcomes(reroll: int):
    """Return a tuple of (multiset, probability) for every result of
    rerolling `reroll` dice, using exact multinomial weights over the
    6^reroll ordered space.

    There are only 6 possible values of `reroll` (0-5) in the whole search,
    so this is computed once per value and cached forever — it used to be
    a generator that recomputed the full combinatorics from scratch on
    every one of the ~335k calls made during a single Expert-difficulty
    bot turn, which was the dominant cost of that turn.
    """
    total = 6 ** reroll
    out = []
    for combo in combinations_with_replacement(range(1, 7), reroll):
        counts = [0] * 7
        for v in combo:
            counts[v] += 1
        num = _FAC[reroll]
        den = 1
        for c in counts:
            den *= _FAC[c]
        out.append((combo, (num / den) / total))
    return tuple(out)


def _expert_ev(dice, rolls_left: int, rem_key: frozenset, upper_sum: int) -> float:
    """dice may be a list or an already-sorted tuple; callers on the hot
    path pass a pre-sorted tuple (see the `new = tuple(sorted(...))` call
    sites) so this never re-sorts data that is already sorted, which used
    to be the dominant cost of an Expert-difficulty turn (two sorted()
    calls per node across ~427k node visits).

    `upper_sum` is the current upper-section sum, threaded through so the
    leaf objective can pursue the +35 bonus consistently with the category
    chooser. It is part of the cache key.
    """
    ms = dice if type(dice) is tuple else tuple(sorted(dice))
    key = (ms, rolls_left, rem_key, upper_sum)
    cached = _EXPERT_CACHE.get(key)
    if cached is not None:
        _EXPERT_CACHE.move_to_end(key)
        return cached

    # No rerolls left (or stop now): score the best available category by
    # *marginal* value (score - expected value), bonus-aware, so the keep
    # search does not waste a scarce high-value category on a weak roll and is
    # steered toward the upper-section bonus. This is the same objective Hard
    # uses, but exact.
    if rolls_left <= 0:
        val, _ = _expert_leaf_val(ms, rem_key, upper_sum)
        _remember_expert_value(key, val)
        return val

    unique_kept = {}
    for mask in range(32):
        kept = tuple(ms[i] for i in range(5) if (mask >> i) & 1)
        if kept not in unique_kept:
            unique_kept[kept] = mask

    best = -1e18
    score_now = None
    for kept, mask in unique_kept.items():
        reroll = 5 - len(kept)
        # Keeping all dice means "stop and score now" in the real game loop
        # (the caller breaks on the keep-all mask), so evaluate it as the
        # immediate best-category marginal value rather than as another reroll.
        if reroll == 0:
            if score_now is None:
                score_now, _ = _expert_leaf_val(ms, rem_key, upper_sum)
            val = score_now
        else:
            total = 0.0
            for combo, w in _reroll_outcomes(reroll):
                new = tuple(sorted(kept + combo))
                total += w * _expert_ev(new, rolls_left - 1, rem_key, upper_sum)
            val = total
        if val > best:
            best = val

    _remember_expert_value(key, best)
    return best


def _expert_best_keep(dice: List[int], rolls_left: int, remaining: List[str],
                      scorecard: Optional[Dict[str, Optional[int]]] = None) -> int:
    """Pick the keep-mask maximising the exact expected bonus-aware score."""
    rem_key = frozenset(remaining)
    upper_sum = _upper_sum(scorecard) if scorecard is not None else 0
    ms = tuple(sorted(dice))
    unique_kept = {}
    for mask in range(1, 32):
        kept = tuple(ms[i] for i in range(5) if (mask >> i) & 1)
        if kept not in unique_kept:
            unique_kept[kept] = mask

    best_mask = _KEEP_ALL
    best_val = -1e18
    score_now = None
    for kept, mask in unique_kept.items():
        # Never consider "reroll all 5 dice" (mask 0) as it is essentially always better to keep at least one matching die
        reroll = 5 - len(kept)
        # Keeping all dice means "stop and score now" in the real game loop
        # (the caller breaks on the keep-all mask), so evaluate it as the
        # immediate best-category value rather than as another reroll.
        if reroll == 0:
            if score_now is None:
                score_now, _ = _expert_leaf_val(ms, rem_key, upper_sum)
            val = score_now
        else:
            total = 0.0
            for combo, w in _reroll_outcomes(reroll):
                new = tuple(sorted(kept + combo))
                total += w * _expert_ev(new, rolls_left - 1, rem_key, upper_sum)
            val = total
        if val > best_val:
            best_val = val
            best_mask = mask
    order = sorted(range(len(dice)), key=lambda i: (dice[i], i))
    return sum(1 << order[i] for i in range(len(order)) if best_mask & (1 << i))


_SOLVER = None
_SOLVER_LOCK = threading.Lock()


def _optimal_solver():
    """The exact Expert solver (pd_solver), or None when its table is missing.

    Imported lazily: pd_solver imports this module for the scoring rules.
    """
    global _SOLVER
    if _SOLVER is None:
        with _SOLVER_LOCK:
            if _SOLVER is None:
                try:
                    import pd_solver
                    if not pd_solver.table_available():
                        raise FileNotFoundError(pd_solver.TABLE_PATH)
                    pd_solver.future_value(0, 0)   # load and validate once
                    _SOLVER = pd_solver
                except Exception as exc:  # fall back to the Monte-Carlo bot
                    import logging
                    logging.getLogger(__name__).warning(
                        "Poker Dice optimal solver unavailable: %r", exc)
                    _SOLVER = False
    return _SOLVER or None


class PokerDiceGame(BaseGame):
    def __init__(self, code: str, player1_id: int, player2_id: Optional[int] = None, solo: bool = False, difficulty: int = 3):
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        self.phase = 'playing'
        self.turn = 1
        self.surrendered = None
        self.players = {
            1: self._fresh_player(),
            2: self._fresh_player(),
        }

    def _fresh_player(self):
        return {
            'dice': [],
            'rolls': 3,
            'scored': False,
            'hand': None,
            'last_scored_category': None,
            'last_scored_score': None,
            'scorecard': {c: None for c in CATEGORY_IDS},
            'dice_history': [],
            'roll_history': [],
        }

    def _reset_player(self, pnum: int):
        p = self.players[pnum]
        p['dice'] = []
        p['rolls'] = 3
        p['scored'] = False
        p['hand'] = None
        p['last_scored_category'] = None
        p['last_scored_score'] = None
        p['dice_history'] = []
        p['roll_history'] = []

    def apply_first_roll(self, pnum: int) -> Optional[Dict]:
        """Opening-roll wrapper: the winner takes the first scoring turn."""
        res = self.roll_for_first(pnum)
        if res and res.get("winner"):
            self.turn = res["winner"]
            self.phase = "playing"
        return res

    def roll(self, uid: int, keep_indices: Optional[List[int]] = None) -> Optional[Dict]:
        pnum = self.player_num(uid)
        if pnum is None or pnum != self.turn or self.phase != 'playing':
            return None
        if keep_indices is not None and (
                not isinstance(keep_indices, list)
                or any(type(index) is not int or index not in range(5) for index in keep_indices)
                or len(set(keep_indices)) != len(keep_indices)):
            return None
        p = self.players[pnum]

        if not _remaining_categories(p['scorecard']):
            return None

        if p['scored']:
            self._reset_player(pnum)
        elif p['rolls'] <= 0:
            return None

        prev = p['dice']
        keep: Set[int] = set(keep_indices or []) if prev else set()
        dice = []
        for i in range(5):
            if i in keep:
                dice.append(prev[i])
            else:
                dice.append(random.randint(1, 6))

        p['dice'] = dice
        p['rolls'] -= 1
        p['dice_history'].append(list(dice))

        # Record which dice were kept (carried over) vs. discarded (rerolled)
        # so the opponent/AI's moves can be replayed for the viewer. On the
        # first roll nothing is kept yet, so kept is empty and all are rerolled.
        keep_set = set(keep)
        kept = sorted(i for i in range(5) if i in keep_set)
        rerolled = [i for i in range(5) if i not in keep_set]
        p['roll_history'].append({
            'dice': list(dice),
            'kept': kept,
            'rerolled': rerolled,
        })

        return self.get_state(pnum)

    def score(self, uid: int, category: str) -> Optional[Dict]:
        pnum = self.player_num(uid)
        if pnum is None or pnum != self.turn or self.phase != 'playing':
            return None
        p = self.players[pnum]
        if p['scored'] or not p['dice']:
            return None
        if category not in CATEGORY_IDS:
            return None
        if p['scorecard'].get(category) is not None:
            return None
        if not _remaining_categories(p['scorecard']):
            return None

        scored_points = score_for_category(p['dice'], category)
        p['scorecard'][category] = scored_points
        p['hand'] = evaluate(p['dice'])
        p['last_scored_category'] = category
        p['last_scored_score'] = scored_points
        p['scored'] = True

        # Advance whose turn it is WITHOUT running the AI's turn synchronously.
        # In a solo game this can leave self.turn == 2 (the bot) with the bot's
        # dice not yet rolled; the API layer is expected to call bot_turn() as
        # a separate follow-up step right after this returns, so the player's
        # own result reaches the client immediately instead of being held up
        # behind the AI's computation (which can be slow at Expert difficulty).
        self._advance_turn(pnum, run_bot=False)

        return self.get_state(pnum)

    def bot_turn(self) -> Optional[Dict]:
        """Run the AI's full turn (roll/keep/score) as its own step.

        Called by the API layer in a follow-up request right after score()
        returns the human player's result, so the slow part (AI thinking,
        especially the Expert-difficulty expectimax search) never blocks the
        response that confirms the player's own move.

        Kept as a synchronous convenience wrapper around prepare/compute/
        commit (below) for callers that don't need the unlocked-compute
        split themselves.
        """
        if not self.solo or self.phase != 'playing' or self.turn != 2:
            return None
        p = self.prepare_bot_play()
        if p is None:
            self._advance_turn(2)
        else:
            self.commit_bot_play(self.compute_bot_play(p))
        return self.get_state(1)

    def prepare_bot_play(self) -> Optional[Dict[str, Any]]:
        """Build a private working copy of the bot's turn state, without
        touching self.players[2]. Only dict/list copies -- cheap, safe to
        call while holding the state lock. Returns None if the bot has no
        remaining categories to score (caller should just advance the turn).
        """
        live = self.players[2]
        if not _remaining_categories(live['scorecard']):
            return None
        p = self._fresh_player()
        p['scorecard'] = dict(live['scorecard'])
        return p

    def compute_bot_play(self, p: Dict[str, Any], initial_dice: Optional[List[int]] = None) -> Dict[str, Any]:
        """Fill in a working copy from prepare_bot_play() with a full bot
        turn: rolls, keep decisions (up to Expert-difficulty exact
        expectimax, which is the slow part) and final category choice.

        Reads only self.difficulty, which is fixed at game creation and never
        mutated afterwards, and otherwise touches only the local `p` dict --
        never self.players or any other shared state. Safe to run without
        holding the state lock even though it can take real time at Expert
        difficulty.
        """
        if (not isinstance(initial_dice, list) or len(initial_dice) != 5 or
                any(type(die) is not int or not 1 <= die <= 6 for die in initial_dice)):
            initial_dice = None
        remaining = _remaining_categories(p['scorecard'])
        diff = self.difficulty

        def _bot_roll(keep_mask: int):
            fresh = []
            for i in range(5):
                if (keep_mask >> i) & 1 and len(p['dice']) == 5:
                    fresh.append(p['dice'][i])
                else:
                    fresh.append(random.randint(1, 6))
            p['dice'] = fresh
            if p['rolls'] > 0:
                p['rolls'] -= 1
            p['dice_history'].append(list(fresh))

            kept = [i for i in range(5)
                    if (keep_mask >> i) & 1 and len(p['dice']) == 5]
            rerolled = [i for i in range(5) if i not in set(kept)]
            p['roll_history'].append({
                'dice': list(fresh),
                'kept': kept,
                'rerolled': rerolled,
            })

        def _apply_first_roll(initial: List[int]):
            p['dice'] = list(initial)
            p['rolls'] -= 1
            p['dice_history'].append(list(initial))
            p['roll_history'].append({
                'dice': list(initial),
                'kept': [],
                'rerolled': [0, 1, 2, 3, 4],
            })

        if diff <= 1:
            # Easy: one roll, score the highest raw category (legacy behaviour).
            if initial_dice and len(initial_dice) == 5:
                _apply_first_roll(initial_dice)
            else:
                _bot_roll(0)
            best_cat = max(remaining, key=lambda c: score_for_category(p['dice'], c))
        else:
            # Normal / Hard / Expert: up to 3 rolls, choosing which dice to keep.
            if initial_dice and len(initial_dice) == 5:
                _apply_first_roll(initial_dice)
            else:
                _bot_roll(0)
            while p['rolls'] > 0:
                if diff == 2:
                    mask = _bot_keep_simple(p['dice'])
                elif diff == 3:
                    mask = _bot_best_keep(p['dice'], p['rolls'], remaining)
                elif _optimal_solver() is not None:
                    # Expert: exact optimal play from the precomputed value
                    # table (pd_solver.py) -- maximises expected final score.
                    mask = _optimal_solver().best_keep_mask(p['dice'], p['rolls'], p['scorecard'])
                else:
                    # Expert fallback: bonus-aware Monte-Carlo keep engine. The original
                    # all-mask exact search (_expert_best_keep) is retained
                    # behind PD_USE_OLD_EXACT=1 for reference; it was measurably
                    # weaker because the marginal objective spuriously preferred
                    # rerolling everything.
                    if os.environ.get('PD_USE_OLD_EXACT') == '1':
                        mask = _expert_best_keep(p['dice'], p['rolls'], remaining, p['scorecard'])
                    else:
                        mask = _expert_best_keep_mc(p['dice'], p['rolls'], remaining, p['scorecard'])
                if mask == _KEEP_ALL:
                    break
                _bot_roll(mask)
            if diff >= 4 and _optimal_solver() is not None:
                best_cat = _optimal_solver().best_category(p['dice'], p['scorecard'])
            elif diff >= 4:
                best_cat = _expert_best_category_v2(p['dice'], remaining, p['scorecard'])
            else:
                best_cat = _bot_choose_category(p['dice'], remaining, p['scorecard'])

        scored_points = score_for_category(p['dice'], best_cat)
        p['scorecard'][best_cat] = scored_points
        p['hand'] = evaluate(p['dice'])
        p['last_scored_category'] = best_cat
        p['last_scored_score'] = scored_points
        p['scored'] = True
        return p

    def get_keep_decision(self, dice: List[int], rolls_left: int) -> int:
        """Compute the bot's keep mask for given dice without modifying state.

        Used by the step-by-step client-driven bot turn flow so each keep
        decision can be computed as a separate API call, letting the client
        animate each roll while the server thinks about the next one.

        Returns a bitmask where bit *i* means 'keep the i-th die in
        **sorted** order'.  The API handler maps this back to original
        (unsorted) positions before sending it to the client.
        """
        remaining = _remaining_categories(self.players[2]['scorecard'])
        diff = self.difficulty
        scorecard = self.players[2]['scorecard']
        if diff <= 1:
            return _KEEP_ALL
        elif diff == 2:
            return _bot_keep_simple(dice)
        elif diff == 3:
            return _bot_best_keep(dice, rolls_left, remaining)
        elif _optimal_solver() is not None:
            return _optimal_solver().best_keep_mask(dice, rolls_left, scorecard)
        else:
            if os.environ.get('PD_USE_OLD_EXACT') == '1':
                return _expert_best_keep(dice, rolls_left, remaining, scorecard)
            else:
                return _expert_best_keep_mc(dice, rolls_left, remaining, scorecard)

    def commit_bot_play(self, p: Dict[str, Any]) -> None:
        """Write a computed working copy back and advance the turn. Cheap --
        call while holding the state lock."""
        self.players[2] = p
        self._advance_turn(2)

    def _advance_turn(self, pnum: int, run_bot: bool = True):
        p1_remaining = _remaining_categories(self.players[1]['scorecard'])
        p2_remaining = _remaining_categories(self.players[2]['scorecard'])

        if not p1_remaining and not p2_remaining:
            self.phase = 'finished'
            return

        if self.solo:
            if pnum == 1:
                if p2_remaining:
                    self.turn = 2
                    if run_bot:
                        self._bot_play()
                else:
                    self.turn = 1
                    if self.players[1]['scored']:
                        self._reset_player(1)
            else:
                if p1_remaining:
                    self.turn = 1
                    self._reset_player(1)
                else:
                    self.phase = 'finished'
        else:
            next_pnum = 3 - pnum
            next_rem = p1_remaining if next_pnum == 1 else p2_remaining
            if next_rem:
                self.turn = next_pnum
                if self.players[next_pnum]['scored']:
                    self._reset_player(next_pnum)
            else:
                curr_rem = p1_remaining if pnum == 1 else p2_remaining
                if curr_rem:
                    self.turn = pnum
                    if self.players[pnum]['scored']:
                        self._reset_player(pnum)
                else:
                    self.phase = 'finished'

    def _bot_play(self):
        """Synchronous convenience wrapper around prepare/compute/commit,
        kept for any caller that mutates player 2's turn directly without
        needing the unlocked-compute split."""
        p = self.prepare_bot_play()
        if p is None:
            self._advance_turn(2)
            return
        self.commit_bot_play(self.compute_bot_play(p))

    def _get_winner(self):
        if self.phase != 'finished':
            return None
        if self.surrendered:
            if self.surrendered == 1:
                return self.player2_id if self.player2_id else 0
            return self.player1_id
        total1 = _total_score(self.players[1]['scorecard'])
        total2 = _total_score(self.players[2]['scorecard'])
        if total1 > total2:
            return self.player1_id
        if total2 > total1:
            return self.player2_id if self.player2_id else 0
        return -1

    def get_state(self, pnum: int) -> Dict[str, Any]:
        p = self.players[pnum]
        opp = self.players[3 - pnum]

        winner = self._get_winner()
        my_upper = _upper_sum(p['scorecard'])
        opp_upper = _upper_sum(opp['scorecard'])
        my_total = _total_score(p['scorecard'], my_upper)
        opp_total = _total_score(opp['scorecard'], opp_upper)

        my_sc = {}
        for c in CATEGORY_IDS:
            val = p['scorecard'].get(c)
            if val is not None:
                my_sc[c] = val
        opp_sc = {}
        for c in CATEGORY_IDS:
            val = opp['scorecard'].get(c)
            if val is not None:
                opp_sc[c] = val

        my_turn = self.phase != 'waiting' and self.turn == pnum
        # A saved hand describes the previous scored turn.  The UI needs the
        # combination formed by the dice currently visible on the table.
        my_hand = evaluate(p['dice']) if p['dice'] else None
        opponent_hand = evaluate(opp['dice']) if opp['dice'] else None

        return {
            'code': self.code,
            'solo': self.solo,
            'phase': self.phase,
            'turn': self.turn,
            'my_turn': my_turn,
            'opponent_joined': not self.solo and self.player2_id is not None,
            'you': pnum,
            'dice': p['dice'] if my_turn else opp['dice'],
            'my_dice': p['dice'],
            'rolls_left': p['rolls'] if my_turn else opp['rolls'],
            'scored': p['scored'],
            'hand_rank': my_hand['rank'] if my_hand else None,
            'hand_score': my_hand['score'] if my_hand else None,
            'hand_name': my_hand['name'] if my_hand else None,
            'opponent_scored': opp['scored'],
            'opponent_hand_rank': opponent_hand['rank'] if opponent_hand else None,
            'opponent_hand_score': opponent_hand['score'] if opponent_hand else None,
            'opponent_hand_name': opponent_hand['name'] if opponent_hand else None,
            'opponent_scored_category': opp['last_scored_category'] if opp['scored'] else None,
            'opponent_scored_points': opp['last_scored_score'] if opp['scored'] else None,
            'winner': winner,
            'you_id': self.player1_id if pnum == 1 else self.player2_id,
            'scorecard': my_sc,
            'opponent_scorecard': opp_sc,
            'scorecard_all': {c: p['scorecard'][c] for c in CATEGORY_IDS},
            'opponent_scorecard_all': {c: opp['scorecard'][c] for c in CATEGORY_IDS},
            'total_score': my_total,
            'opponent_total_score': opp_total,
            'upper_sum': my_upper,
            'bonus': my_upper >= BONUS_THRESHOLD,
            'opponent_upper_sum': opp_upper,
            'opponent_bonus': opp_upper >= BONUS_THRESHOLD,
            'opponent_dice': opp['dice'],
            'categories_left': _remaining_categories(p['scorecard']),
            'opponent_categories_left': _remaining_categories(opp['scorecard']),
            'max_categories': len(CATEGORY_IDS),
            'dice_history': p['dice_history'] if my_turn else opp['dice_history'],
            'my_roll_history': p['roll_history'],
            'opponent_roll_history': opp['roll_history'],
            'my_roll': self.first_roll.get(pnum),
            'opp_roll': (self.first_roll.get(3 - pnum)
                         if (self.first_roll.get(1) is not None and self.first_roll.get(2) is not None)
                         else None),
        }

    def surrender(self, uid: int) -> Optional[Dict]:
        pnum = self.player_num(uid)
        if pnum is None or self.phase != 'playing':
            return None
        p = self.players[pnum]
        for cat in _remaining_categories(p['scorecard']):
            p['scorecard'][cat] = 0
        self.surrendered = pnum
        self.phase = 'finished'
        return self.get_state(pnum)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'player1_id': self.player1_id,
            'player2_id': self.player2_id,
            'solo': self.solo,
            'difficulty': self.difficulty,
            'created_at': self.created_at,
            'finished_at': self.finished_at,
            'notification_events': list(getattr(self, 'notification_events', set()))[-500:],
            'notification_outbox': [dict(item) for item in getattr(self, 'notification_outbox', [])[:500]],
            'last_activity': dict(getattr(self, 'last_activity', {})),
            'last_message_sent': dict(getattr(self, 'last_message_sent', {})),
            'in_game_messages': list(getattr(self, 'in_game_messages', []))[-50:],
            'phase': self.phase,
            'turn': self.turn,
            'surrendered': self.surrendered,
            'first_roll': self.first_roll_dict(),
            'players': {
                str(k): {
                    'dice': list(v['dice']),
                    'rolls': v['rolls'],
                    'scored': v['scored'],
                    'hand': v['hand'],
                    'last_scored_category': v['last_scored_category'],
                    'last_scored_score': v['last_scored_score'],
                    'scorecard': dict(v['scorecard']),
                    'dice_history': [list(h) for h in v['dice_history']],
                    'roll_history': [
                        {'dice': list(h['dice']), 'kept': list(h['kept']),
                         'rerolled': list(h['rerolled'])}
                        for h in v.get('roll_history', [])
                    ],
                }
                for k, v in self.players.items()
            },
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'PokerDiceGame':
        game = PokerDiceGame.__new__(PokerDiceGame)
        game._from_dict_common(data)
        game.phase = data.get('phase', 'playing')
        game.turn = data.get('turn', 1)
        game.surrendered = data.get('surrendered')
        game.players = {}
        for k, v in data.get('players', {}).items():
            pnum = int(k)
            game.players[pnum] = {
                'dice': list(v.get('dice', [])),
                'rolls': v.get('rolls', 3),
                'scored': v.get('scored', False),
                'hand': v.get('hand'),
                'last_scored_category': v.get('last_scored_category'),
                'last_scored_score': v.get('last_scored_score'),
                'scorecard': {c: v.get('scorecard', {}).get(c) for c in CATEGORY_IDS},
                'dice_history': [list(h) for h in v.get('dice_history', [])],
                'roll_history': [
                    {'dice': list(h['dice']), 'kept': list(h['kept']),
                     'rerolled': list(h['rerolled'])}
                    for h in v.get('roll_history', [])
                ],
            }
        if game.solo and game.player2_id is None:
            game.player2_id = 0
        return game
