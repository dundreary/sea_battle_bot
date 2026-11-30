"""Strong backgammon / long narde AI (Expert level).

The bot enumerates every distinct position it can reach with the current dice
(respecting the maximum-dice and larger-die rules), ranks them with a static
evaluation, then runs a 2-ply expectimax over the best candidates: for each of
the opponent's 21 distinct rolls it assumes the reply that is worst for the bot.
The search is bounded by a time budget so a bot turn never stalls the server.
"""
import random
import time
from typing import Dict, List, Optional, Tuple

from backgammon import (BLACK, POINTS, WHITE, apply_move, legal_moves_for_die,
                        opponent)

Position = Tuple[tuple, int, tuple, tuple]  # board, head_black, bar, off

# All 21 distinct opening rolls with their probability weight out of 36.
ROLLS: List[Tuple[Tuple[int, ...], int]] = []
for _a in range(1, 7):
    for _b in range(_a, 7):
        ROLLS.append((((_a,) * 4, 1) if _a == _b else ((_a, _b), 2)))

# Probability (out of 36) that a checker `d` pips away can be hit directly or
# with a combined roll. Blocked points are ignored; this is only a heuristic.
_SHOT = [0, 11, 12, 13, 14, 15, 17, 6, 6, 5, 3, 2, 3]

_POINT_VALUE = {
    1: 0.5, 2: 1.0, 3: 2.0, 4: 3.0, 5: 3.5, 6: 3.0, 7: 3.0, 8: 2.5, 9: 2.0,
    10: 1.5, 11: 1.0, 12: 1.0, 13: 1.5, 14: 1.0, 15: 1.0, 16: 1.0, 17: 1.0,
    18: 1.0, 19: 3.0, 20: 4.0, 21: 3.5, 22: 2.0, 23: 1.5, 24: 1.5,
}


def _head_of(player: int, variant: str) -> Optional[int]:
    if variant == 'short':
        return None
    return 23 if player == WHITE else 11


def final_positions(board, head_black, bar, off, player, dice, variant,
                    head_moves=0, head_limit=999) -> Dict[Position, tuple]:
    """Distinct positions reachable by playing as many dice as the rules force.

    Returns {position: path}, path being ((die, (src, dst)), ...). When no die
    can be played the result is empty.
    """
    head = _head_of(player, variant)
    start = (tuple(board), head_black, tuple(bar), tuple(off),
             tuple(sorted(dice)), head_moves)
    layers = []
    layer = {start: ()}
    while True:
        nxt = {}
        for state, path in layer.items():
            b, hb, br, of, rem, hm = state
            bl, brl, ofl = list(b), list(br), list(of)
            for die in set(rem):
                moves = legal_moves_for_die(bl, hb, brl, ofl, player, die, variant)
                if head is not None and hm >= head_limit:
                    moves = [m for m in moves if m[0] != head]
                for mv in moves:
                    nb, nbr, nof = list(b), list(br), list(of)
                    nh = apply_move(nb, hb, nbr, nof, player, mv[0], mv[1], variant)
                    rest = list(rem)
                    rest.remove(die)
                    ns = (tuple(nb), nh, tuple(nbr), tuple(nof), tuple(rest),
                          hm + (1 if head is not None and mv[0] == head else 0))
                    if ns not in nxt:
                        nxt[ns] = path + ((die, mv),)
        if not nxt:
            break
        layers.append(nxt)
        layer = nxt
    if not layers:
        return {}
    last = layers[-1]
    if len(layers) == 1 and len(dice) == 2 and dice[0] != dice[1]:
        big = max(dice)
        kept = {s: p for s, p in last.items() if p[0][0] == big}
        if kept:
            last = kept
    result: Dict[Position, tuple] = {}
    for state, path in last.items():
        result.setdefault(state[:4], path)
    return result


# --- static evaluation -----------------------------------------------------

def _dist_table(player: int, variant: str):
    """idx -> pip distance to bear-off for `player` (1 = last point)."""
    if variant == 'short':
        return [24 - i if player == WHITE else i + 1 for i in range(POINTS)]
    if player == WHITE:
        return [i + 1 for i in range(POINTS)]
    return [(i - 12) % POINTS + 1 for i in range(POINTS)]


_DIST = {(p, v): _dist_table(p, v) for p in (WHITE, BLACK) for v in ('short', 'long2')}
_IDX_OF = {}
for _key, _tbl in _DIST.items():
    _IDX_OF[_key] = {d: i for i, d in enumerate(_tbl)}


def _shot_prob(distance: int) -> float:
    if distance < 1 or distance > 12:
        return 0.0
    return _SHOT[distance] / 36.0


def evaluate(position: Position, player: int, variant: str) -> float:
    """Static score of `position` for `player` with `player` to move next."""
    board, head_black, bar, off = position
    if variant == 'short':
        return _eval_short(board, bar, off, player)
    return _eval_long(board, off, player)


def _eval_short(board, bar, off, player) -> float:
    opp = opponent(player)
    dist = _DIST[(player, 'short')]
    mine = [0] * 26   # my pip distance -> checker count (25 = bar)
    theirs = [0] * 26  # same frame (distance measured for me); 0 = their bar
    bi, obi = (0, 1) if player == WHITE else (1, 0)
    for i in range(POINTS):
        v = board[i] * player
        if v > 0:
            mine[dist[i]] = v
        elif v < 0:
            theirs[dist[i]] = -v
    mine[25] = bar[bi]
    theirs[0] = bar[obi]
    my_pips = sum(k * mine[k] for k in range(1, 26))
    opp_pips = sum((25 - k) * theirs[k] for k in range(0, 25))
    lead = opp_pips - my_pips

    max_mine = max((k for k in range(1, 26) if mine[k]), default=0)
    min_theirs = min((k for k in range(0, 25) if theirs[k]), default=25)
    if max_mine == 0:
        return 10000.0 + lead
    contact = min_theirs < max_mine
    if not contact:
        # Pure race: pip lead plus a small bonus for having borne off.
        return lead * 1.2 + (off[bi] - off[obi]) * 0.5

    score = lead * 0.35
    opp_home_made = sum(1 for k in range(19, 25) if theirs[k] >= 2)
    my_home_made = sum(1 for k in range(1, 7) if mine[k] >= 2)

    run = best_run = 0
    for k in range(1, 25):
        n = mine[k]
        if n >= 2:
            score += _POINT_VALUE[k]
            run += 1
            best_run = max(best_run, run)
        else:
            run = 0
        if n > 4:
            score -= (n - 4) * 1.5
        if n == 1:
            hit = 0.0
            for kb in range(0, k):
                if theirs[kb]:
                    hit += _shot_prob(k - kb) * min(theirs[kb], 2)
            hit = min(hit, 0.95)
            loss = (25 - k) + 8 + 4 * opp_home_made
            score -= 0.5 * hit * loss
    score += 2.0 * best_run * best_run

    run = best_run = 0
    for k in range(1, 25):
        if theirs[k] >= 2:
            run += 1
            best_run = max(best_run, run)
        else:
            run = 0
    score -= 1.5 * best_run * best_run

    for k in range(1, 25):
        if theirs[k] == 1:
            hit = 0.0
            for ka in range(k + 1, 26):
                if mine[ka]:
                    hit += _shot_prob(ka - k) * min(mine[ka], 2)
            hit = min(hit, 0.95)
            score += 0.8 * hit * (k + 8 + 4 * my_home_made)
    if mine[25]:
        score -= mine[25] * (20 + 5 * opp_home_made)
    if theirs[0]:
        score += theirs[0] * (15 + 3 * my_home_made)
    # Checkers still back in the opponent's home are a liability when the
    # opponent has a strong board, an asset (anchor) when they are made points.
    for k in range(19, 25):
        if mine[k] == 1:
            score -= 1.0
    return score


def _eval_long(board, off, player) -> float:
    opp = opponent(player)
    dist = _DIST[(player, 'long2')]
    odist = _DIST[(opp, 'long2')]
    idx_of_opp = _IDX_OF[(opp, 'long2')]
    idx_of_me = _IDX_OF[(player, 'long2')]
    bi, obi = (0, 1) if player == WHITE else (1, 0)
    my_pips = opp_pips = 0
    my_occ = [False] * POINTS
    opp_occ = [False] * POINTS
    head_me = 0
    for i in range(POINTS):
        v = board[i] * player
        if v > 0:
            my_pips += v * dist[i]
            my_occ[i] = True
            if dist[i] == 24:
                head_me = v
        elif v < 0:
            opp_pips += -v * odist[i]
            opp_occ[i] = True
    score = (opp_pips - my_pips) * 1.0
    score -= 0.8 * head_me

    # Obstruction: how many closed points stand in the next six steps of
    # each enemy checker (and mine).
    block_on_opp = 0
    for i in range(POINTS):
        v = board[i] * player
        if v < 0:
            d = odist[i]
            c = sum(1 for j in range(d - 6, d) if j >= 1 and my_occ[idx_of_opp[j]])
            block_on_opp += c * -v
        elif v > 0:
            d = dist[i]
            c = sum(1 for j in range(d - 6, d) if j >= 1 and opp_occ[idx_of_me[j]])
            block_on_opp -= c * v
    score += 0.35 * block_on_opp

    def prime(occ, idx_of, who_dist_of_enemy_max):
        best = run = 0
        top = 0
        for j in range(1, 25):
            if occ[idx_of[j]]:
                run += 1
                if run > best:
                    best, top = run, j
            else:
                run = 0
        return best, top

    # A prime only matters while an enemy checker is still behind it.
    my_run, my_top = prime(my_occ, idx_of_opp, 0)
    enemy_behind = any(board[i] * player < 0 and odist[i] > my_top for i in range(POINTS))
    if enemy_behind:
        score += 1.4 * min(my_run, 5) ** 1.5
    opp_run, opp_top = prime(opp_occ, idx_of_me, 0)
    me_behind = any(board[i] * player > 0 and dist[i] > opp_top for i in range(POINTS))
    if me_behind:
        score -= 1.4 * min(opp_run, 5) ** 1.5
    return score


# --- search ----------------------------------------------------------------

def _opp_reply_value(position: Position, me: int, variant: str, roll,
                     opp_head_limit: int, cap: int) -> float:
    """Worst static value for `me` after the opponent plays `roll` best."""
    board, head_black, bar, off = position
    opp = opponent(me)
    finals = final_positions(board, head_black, bar, off, opp, roll, variant,
                             0, opp_head_limit)
    if not finals:
        return evaluate(position, me, variant)
    if len(finals) > cap:
        keys = random.sample(list(finals), cap)
    else:
        keys = list(finals)
    return min(evaluate(k, me, variant) for k in keys)


def choose_moves(game, time_budget: float = 2.5, candidates: int = 16,
                 reply_cap: int = 150) -> List[Tuple[int, int]]:
    """Pick the bot's moves (list of (src, dst) in play order) for `game`.

    `game.turn` is the bot's colour, `game.dice[game.used_dice:]` the dice to
    play. Falls back to the first legal route if the search finds nothing.
    """
    me = game.turn
    opp = opponent(me)
    variant = game.variant
    dice = list(game.dice[game.used_dice:])
    head_limit = game._head_limit() if variant != 'short' else 999
    finals = final_positions(game.board, game.head_black, game.bar, game.off,
                             me, dice, variant, game.head_moves, head_limit)
    if not finals:
        return []
    deadline = time.monotonic() + time_budget
    scored = sorted(((evaluate(pos, me, variant), pos) for pos in finals),
                    key=lambda t: t[0], reverse=True)
    best_pos, best_val = scored[0][1], None
    if len(scored) > 1:
        # Opponent's head allowance: long narde gives two head checkers on a
        # first double 3/4/6; assume the standard single-checker limit unless
        # the opponent has not yet had a turn.
        opp_first = variant != 'short' and opp not in game.opened_players
        for pos_score, pos in scored[:candidates]:
            if best_val is not None and time.monotonic() > deadline:
                break
            total = 0.0
            for roll, weight in ROLLS:
                limit = 2 if (opp_first and len(set(roll)) == 1 and roll[0] in (3, 4, 6)) else 1
                if variant == 'short':
                    limit = 999
                total += weight * _opp_reply_value(pos, me, variant, roll, limit, reply_cap)
            value = total / 36.0
            if best_val is None or value > best_val:
                best_val, best_pos = value, pos
    return [mv for _, mv in finals[best_pos]]
