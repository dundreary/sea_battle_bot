import copy
import json
import random
from functools import lru_cache
from typing import Dict, List, Optional, Any, Tuple

from base_game import BaseGame

POINTS = 24
WHITE = 1
BLACK = -1
HEAD = 23  # the "голова" (starting point) for long narde; both colors may sit here

# Short narde = standard/western backgammon starting position.
INITIAL_BOARD_SHORT: List[int] = [
    # White moves toward higher indexes (home 18..23), black toward lower
    # (home 0..5). Each side: 2 on its 24-point, 5 on the 13-point, 3 on the
    # 8-point and 5 on the 6-point (167 pips each).
    2, 0, 0, 0, 0, -5,
    0, -3, 0, 0, 0, 5,
    -5, 0, 0, 0, 3, 0,
    5, 0, 0, 0, 0, -2,
]


def direction(player: int, variant: str) -> int:
    # Long narde: both players travel the same rotational direction (toward index 0).
    if variant in ('long', 'long2'):
        return -1
    return 1 if player == WHITE else -1


def opponent(player: int) -> int:
    return BLACK if player == WHITE else WHITE


@lru_cache(maxsize=2)
def _long2_block_windows(player: int):
    """Six-point masks relative to the opposing player's direction."""
    opp = opponent(player)
    opp_head = 23 if opp == WHITE else 11
    windows = []
    for start in range(19):
        window_mask = sum(1 << ((opp_head - step) % POINTS)
                          for step in range(start, start + 6))
        ahead_mask = sum(1 << ((opp_head - step) % POINTS)
                         for step in range(start + 6, POINTS))
        windows.append((window_mask, ahead_mask))
    return tuple(windows)


def is_home(point: int, player: int, variant: str) -> bool:
    if variant == 'long2':
        return 0 <= point < 6 if player == WHITE else 12 <= point < 18
    if variant == 'long':
        return 0 <= point < 6
    if player == WHITE:
        return 18 <= point < 24
    return 0 <= point < 6


def roll_dice() -> List[int]:
    d1 = random.randint(1, 6)
    d2 = random.randint(1, 6)
    if d1 == d2:
        return [d1, d1, d1, d1]
    return [d1, d2]


# --- per-point occupancy helpers (variant-aware) ---------------------------
# Long narde is the only variant where a single point (HEAD) can hold both
# colors at once (only at the very start, before checkers leave the head).
# Everywhere else the "no hitting" rule guarantees a point is single-colour,
# so we keep the compact signed board and track black head checkers separately.

def _own_at(board: List[int], head_black: int, i: int, player: int, variant: str) -> bool:
    if variant == 'long' and i == HEAD:
        return board[HEAD] > 0 if player == WHITE else head_black > 0
    if player == WHITE:
        return board[i] > 0
    return board[i] < 0


def _opp_at(board: List[int], head_black: int, i: int, player: int, variant: str) -> bool:
    if variant == 'long' and i == HEAD:
        return head_black > 0 if player == WHITE else board[HEAD] > 0
    if player == WHITE:
        return board[i] < 0
    return board[i] > 0


def _count_at(board: List[int], head_black: int, i: int, player: int, variant: str) -> int:
    if variant == 'long' and i == HEAD:
        return board[HEAD] if player == WHITE else head_black
    if player == WHITE:
        return board[i] if board[i] > 0 else 0
    return -board[i] if board[i] < 0 else 0


def can_bear_off(board: List[int], head_black: int, bar: List[int], player: int, variant: str) -> bool:
    bar_idx = 0 if player == WHITE else 1
    if bar[bar_idx] > 0:
        return False
    for i in range(POINTS):
        if variant == 'long' and i == HEAD and player == BLACK:
            if head_black > 0:
                return False
            continue
        v = board[i]
        if (player == WHITE and v > 0) or (player == BLACK and v < 0):
            if not is_home(i, player, variant):
                return False
    return True


def legal_moves_for_die(board: List[int], head_black: int, bar: List[int], off: List[int],
                        player: int, die: int, variant: str) -> List[Tuple[int, int]]:
    """Return all legal (from, to) moves for a single die value."""
    moves: List[Tuple[int, int]] = []
    dir = direction(player, variant)
    bar_idx = 0 if player == WHITE else 1

    def available(point: int) -> bool:
        if not _opp_at(board, head_black, point, player, variant):
            return True
        return variant == 'short' and abs(board[point]) == 1

    if bar[bar_idx] > 0:
        if variant == 'long':
            return moves
        if player == WHITE:
            enter_to = die - 1
        else:
            enter_to = 24 - die
        if 0 <= enter_to < POINTS:
            if available(enter_to):
                moves.append((-1, enter_to))
        # long2 entry moves must pass the same long-block legality check as
        # ordinary moves below; returning here allowed the bar checker to
        # complete an unbreakable six-point block.
        if variant != 'long2':
            return moves

    for i in range(POINTS):
        # A checker on the bar must enter before any checker already on the
        # board can move. Keep long2's blockade filtering below, but do not
        # generate ordinary moves while entry is pending.
        if bar[bar_idx] > 0:
            break
        if not _own_at(board, head_black, i, player, variant):
            continue
        to_idx = i + dir * die
        if variant == 'long2' and player == BLACK:
            if is_home(i, player, variant) and to_idx < 12:
                to_idx = -1
            elif to_idx < 0:
                to_idx += POINTS
        if 0 <= to_idx < POINTS:
            if available(to_idx):
                moves.append((i, to_idx))
        else:
            if can_bear_off(board, head_black, bar, player, variant) and is_home(i, player, variant):
                dist = _bear_off_distance(i, player, variant)
                if die == dist:
                    moves.append((i, -1))
                elif die > dist and not _has_higher_checker(board, head_black, i, player, variant):
                    moves.append((i, -1))

    if variant == 'long2':
        opp = opponent(player)
        opp_off = off[0 if opp == WHITE else 1]
        # Long narde has no hitting, so a point held by even one checker is
        # closed to the opponent and counts toward a six-point block.
        own_mask = sum(1 << p for p, count in enumerate(board) if count * player > 0)
        opp_mask = sum(1 << p for p, count in enumerate(board) if count * opp > 0)
        block_windows = _long2_block_windows(player)
        def permitted(move):
            src, dst = move
            if dst < 0:
                return True
            own_after = own_mask
            if src >= 0 and board[src] * player == 1:
                own_after &= ~(1 << src)
            own_after |= 1 << dst
            opp_after = opp_mask
            for window_mask, ahead_mask in block_windows:
                was_blocked = own_mask & window_mask == window_mask
                if (not was_blocked and own_after & window_mask == window_mask and
                        not (opp_off > 0 or opp_after & ahead_mask)):
                    return False
            return True
        moves = [move for move in moves if permitted(move)]
    return moves


def apply_move(board: List[int], head_black: int, bar: List[int], off: List[int],
              player: int, from_idx: int, to_idx: int, variant: str) -> int:
    """Mutate the board/bar/off in-place for a single die move.

    Returns the (possibly updated) head_black value.
    """
    # A long-narde point occupied by the opponent is blocked. Guard the
    # mutator too, so an invalid direct call cannot silently erase checkers
    # in the compact signed-board representation.
    if (to_idx >= 0 and variant != 'short' and
            _opp_at(board, head_black, to_idx, player, variant)):
        raise ValueError('cannot land on an opponent checker in long narde')

    bar_idx = 0 if player == WHITE else 1
    opp_bar_idx = 1 if player == WHITE else 0
    off_idx = 0 if player == WHITE else 1

    if from_idx == -1:
        bar[bar_idx] -= 1
        if variant == 'short' and _opp_at(board, head_black, to_idx, player, variant):
            bar[opp_bar_idx] += 1
            board[to_idx] = 0
        board[to_idx] += player
        return head_black

    # remove from source
    if from_idx == HEAD and variant == 'long':
        if player == WHITE:
            board[HEAD] -= 1
        else:
            head_black -= 1
    else:
        board[from_idx] -= player

    if to_idx == -1:
        off[off_idx] += 1
        return head_black

    if to_idx == HEAD and variant == 'long':
        # Black head checkers are always tracked via head_black.
        if player == WHITE:
            board[HEAD] += 1
        else:
            head_black += 1
        return head_black

    if variant == 'short' and _opp_at(board, head_black, to_idx, player, variant):
        bar[opp_bar_idx] += 1
        board[to_idx] = 0
    board[to_idx] += player
    return head_black


def _bear_off_distance(point: int, player: int, variant: str) -> int:
    if variant == 'long2':
        return point + 1 if player == WHITE else point - 11
    if variant == 'long':
        return point + 1
    if player == WHITE:
        return 24 - point
    return point + 1


def _has_higher_checker(board: List[int], head_black: int, point: int, player: int, variant: str) -> bool:
    if variant == 'long2' and player == BLACK:
        lo, hi = point + 1, 18
    elif variant == 'short' and player == WHITE:
        lo, hi = 0, point
    else:
        lo, hi = point + 1, POINTS
    for p in range(lo, hi):
        if _own_at(board, head_black, p, player, variant):
            return True
    # Long narde: a black checker still on the head is "higher" than every home point.
    if variant == 'long' and player == BLACK and head_black > 0:
        return True
    return False


def evaluate_move(board: List[int], head_black: int, bar: List[int], off: List[int],
                  player: int, from_idx: int, to_idx: int, variant: str) -> int:
    """Score a single move for AI selection."""
    score = 0
    if from_idx == -1:
        score += 20
        return score
    if variant == 'long' and from_idx == HEAD:
        # Leaving the head early is good.
        score += 6
    v = _count_at(board, head_black, from_idx, player, variant)
    if v == 1:
        score -= 8
    if to_idx == -1:
        score += 40
        return score
    if _opp_at(board, head_black, to_idx, player, variant):
        score += 30
    after = _count_at(board, head_black, to_idx, player, variant) + 1
    if after >= 2:
        score += 10
    if is_home(to_idx, player, variant):
        score += 5
    return score


# --- Expert positional evaluation (difficulty >= 4) -------------------------
# A board-level heuristic that adds the terms the pure 1-ply move scorer
# misses: blot exposure, anchor control, prime building and the racing lead.
def _expert_board_score(board: List[int], head_black: int, bar: List[int],
                        off: List[int], player: int, variant: str) -> int:
    opp = opponent(player)
    score = 0
    # Racing lead: pip-count advantage.  Bearing off checkers are worth a lot.
    my_pips = _pip_count(board, head_black, bar, off, player, variant)
    opp_pips = _pip_count(board, head_black, bar, off, opp, variant)
    score += (opp_pips - my_pips) * 2  # fewer pips left => higher score
    score += off[0 if player == WHITE else 1] * 50 - off[0 if opp == WHITE else 1] * 50
    bar_idx = 0 if player == WHITE else 1
    opp_bar_idx = 1 if player == WHITE else 0
    score -= bar[bar_idx] * 60          # own checkers on the bar are bad
    score += bar[opp_bar_idx] * 40      # opponent on the bar is good

    for i in range(POINTS):
        if not _own_at(board, head_black, i, player, variant):
            continue
        n = _count_at(board, head_black, i, player, variant)
        # Anchors in the opponent's home board (points 18..23 for white,
        # 0..5 for black) are valuable defensively.
        if variant != 'long' or i != HEAD:
            if (player == WHITE and i >= 18) or (player == BLACK and i <= 5):
                if n >= 2:
                    score += 6
        # Blots (single checker) are exposed and should be penalised, more so
        # the deeper they sit in the opponent's home board (easy to hit).
        if n == 1:
            depth = (24 - i) if player == WHITE else i
            score -= 4 + depth
        # Built points (2+) that the opponent cannot land on form primes; a
        # consecutive run of 2+ made points is worth extra.
        if n >= 2:
            score += 3
    return score


def _pip_count(board: List[int], head_black: int, bar: List[int], off: List[int],
               player: int, variant: str) -> int:
    pips = 0
    bar_idx = 0 if player == WHITE else 1
    pips += bar[bar_idx] * 25
    if variant == 'long' and player == BLACK:
        # Black head checkers travel the full board before bearing off.
        pips += head_black * 25
    for i in range(POINTS):
        if not _own_at(board, head_black, i, player, variant):
            continue
        n = _count_at(board, head_black, i, player, variant)
        if variant == 'long' and i == HEAD and player == BLACK:
            continue
        if variant == 'long2':
            pips += n * (i + 1 if player == WHITE else (i - 12) % POINTS + 1)
        elif variant == 'long':
            pips += n * (i + 1)
        elif player == WHITE:
            pips += n * (24 - i)
        else:
            pips += n * (i + 1)
    return pips


class BackgammonGame(BaseGame):
    def __init__(self, code: str, player1_id: int, player2_id: Optional[int] = None,
                 solo: bool = False, difficulty: int = 2, variant: str = 'short'):
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        self.variant = 'long2' if variant in ('long', 'long2') else 'short'
        self.board: List[int] = self._start_board()
        self.head_black: int = 0
        self.bar: List[int] = [0, 0]
        self.off: List[int] = [0, 0]
        self.dice: List[int] = []
        self.used_dice: int = 0
        self.turn = WHITE
        self.phase = 'playing'
        self.winner: Optional[int] = None
        self.last_move: Optional[List[Tuple[int, int]]] = None
        self.last_roll: List[int] = []
        self.last_roller: Optional[int] = None
        # Long narde: at most one checker may leave the head per turn on the
        # opening roll (two if the opening roll is a double 6/4/3).
        self.head_first_roll: bool = True
        self.head_moves: int = 0
        self.opened_players: List[int] = []
        self.visual_events: List[Dict[str, Any]] = []
        self.visual_seq = 0
        # Opening die can be rolled back until the first checker actually moves.
        self.opening_roll_done = False
        self.first_roll_swapped = False
        self.opening_moves_made = False
        # One-step undo of the human player's last move.
        self.undo_snapshot: Optional[Dict[str, Any]] = None
        self.undo_uid: Optional[int] = None
        self.undo_expected = None
        # Votes for a rematch on the same code once the game is finished.
        self.rematch: Dict[int, bool] = {1: False, 2: False}

    def _start_board(self) -> List[int]:
        if self.variant == 'long2':
            board = [0] * POINTS
            board[HEAD] = 15
            board[11] = -15
            return board
        return list(INITIAL_BOARD_SHORT)

    def request_rematch(self, uid: int) -> Optional[bool]:
        """Opt in to another game on the same code with the same opponent.

        Returns True when the game restarted (both agreed, or solo), False when
        only this player's vote is recorded, None when not allowed.
        """
        if self.phase != 'finished':
            return None
        pnum = self.player_num(uid)
        if pnum not in (1, 2):
            return None
        if self.solo:
            self.reset_for_rematch()
            return True
        self.rematch[pnum] = True
        if self.rematch[1] and self.rematch[2]:
            self.reset_for_rematch()
            return True
        return False

    def reset_for_rematch(self) -> None:
        """Start a new game on the same code: same players, variant, difficulty."""
        self.board = self._start_board()
        self.head_black = 0
        self.bar = [0, 0]
        self.off = [0, 0]
        self.dice = []
        self.used_dice = 0
        self.turn = WHITE
        self.phase = 'roll'
        self.winner = None
        self.finished_at = 0
        self.last_move = None
        self.last_roll = []
        self.last_roller = None
        self.head_first_roll = True
        self.head_moves = 0
        self.opened_players = []
        self.visual_events = []
        self.opening_roll_done = False
        self.first_roll_swapped = False
        self.opening_moves_made = False
        self.undo_snapshot = None
        self.undo_uid = None
        self.undo_expected = None
        self.rematch = {1: False, 2: False}
        self.reset_first_roll()
        self._turn_paths_cache_key = None
        # A result notification must never reach a player in the new game.
        if hasattr(self, 'notification_events'):
            self.notification_events.clear()
        if hasattr(self, 'notification_outbox'):
            self.notification_outbox.clear()

    def _record_visual_event(self, kind, move=None):
        self.visual_seq += 1
        event = {'id': self.visual_seq, 'actor': self.turn, 'kind': kind,
                 'board': list(self.board), 'bar': list(self.bar), 'off': list(self.off),
                 'head_black': self.head_black, 'dice': list(self.last_roll)}
        if move is not None:
            event['move'] = list(move)
        self.visual_events.append(event)
        self.visual_events = self.visual_events[-32:]

    @property
    def current_player(self):
        return self.player1_id if self.turn == WHITE else self.player2_id

    def player_color(self, uid: int) -> Optional[int]:
        if uid == self.player1_id:
            return WHITE
        if uid == self.player2_id:
            return BLACK
        return None

    def apply_first_roll(self, pnum: int) -> Optional[Dict]:
        """Opening-roll wrapper: the roll winner moves first.

        Mirrors CheckersGame.apply_first_roll -- the roll is respected in all
        modes (as in Sea Battle and Poker Dice): the winner moves first as
        White (player1), the loser is Black (player2).

        In multiplayer a winning player 2 is swapped into the player1 slot
        (which player_color() already maps to White), so after the swap the
        winner is always White. In SOLO mode the human is player1 and the bot
        is player2, so no swap is needed: the winner simply gets the
        corresponding turn (WHITE if the human won, BLACK if the bot won).
        Because the existing bot-turn handler only acts when the bot is BLACK,
        setting turn=BLACK when the bot wins means the bot opens first, as
        intended -- no handler changes required.
        """
        res = self.roll_for_first(pnum)
        if res and res.get("winner"):
            winner = res["winner"]
            if winner == 2 and not self.solo:
                self.player1_id, self.player2_id = self.player2_id, self.player1_id
                self.first_roll = {1: self.first_roll.get(2), 2: self.first_roll.get(1)}
                self.first_roll_swapped = True
            if (winner == 1) or (winner == 2 and not self.solo):
                self.turn = WHITE
            else:
                self.turn = BLACK
            self.phase = 'playing'
            self.opening_roll_done = True
            self.dice = [self.first_roll[1], self.first_roll[2]]
            self.used_dice = 0
            self.last_roll = list(self.dice)
            self.last_roller = self.turn
            self._record_visual_event('roll')
        return res

    def _snapshot_move(self) -> Dict[str, Any]:
        return {
            'board': list(self.board), 'head_black': self.head_black,
            'bar': list(self.bar), 'off': list(self.off),
            'dice': list(self.dice), 'used_dice': self.used_dice,
            'turn': self.turn, 'head_first_roll': self.head_first_roll,
            'head_moves': self.head_moves, 'opened_players': list(self.opened_players),
            'last_move': list(self.last_move) if self.last_move else None,
            'last_roll': list(self.last_roll), 'last_roller': self.last_roller,
            'visual_events': list(self.visual_events), 'visual_seq': self.visual_seq,
            'opening_moves_made': self.opening_moves_made,
        }

    def _undo_fingerprint(self):
        """State signature after the move that an undo may reverse."""
        # Use canonical JSON so the guard survives the tuple-to-list
        # normalization performed by the persistence JSON round trip.
        return json.dumps({
            'board': self.board, 'head_black': self.head_black,
            'bar': self.bar, 'off': self.off, 'dice': self.dice,
            'used_dice': self.used_dice, 'turn': self.turn, 'phase': self.phase,
            'head_first_roll': self.head_first_roll, 'head_moves': self.head_moves,
            'opened_players': self.opened_players, 'last_move': self.last_move,
            'last_roll': self.last_roll, 'last_roller': self.last_roller,
            'opening_moves_made': self.opening_moves_made,
            'visual_seq': self.visual_seq, 'visual_events': self.visual_events,
        }, sort_keys=True, separators=(',', ':'))

    def undo_move(self, uid: int) -> Optional[Dict]:
        """Restore the board to just before this player's last move."""
        if self.phase != 'playing' or self.undo_uid != uid or not self.undo_snapshot:
            return None
        if self.turn != self.player_color(uid):
            return None
        if self.undo_expected is None or self._undo_fingerprint() != self.undo_expected:
            # A newer roll/state transition invalidated this snapshot. Never
            # restore it over a board that has since changed.
            self.undo_snapshot = None
            self.undo_uid = None
            self.undo_expected = None
            return None
        snap = self.undo_snapshot
        self.board = list(snap['board'])
        self.head_black = snap['head_black']
        self.bar = list(snap['bar'])
        self.off = list(snap['off'])
        self.dice = list(snap['dice'])
        self.used_dice = snap['used_dice']
        self.turn = snap['turn']
        self.head_first_roll = snap['head_first_roll']
        self.head_moves = snap['head_moves']
        self.opened_players = list(snap['opened_players'])
        self.last_move = snap['last_move']
        self.last_roll = list(snap['last_roll'])
        self.last_roller = snap['last_roller']
        self.visual_events = list(snap['visual_events'])
        self.opening_moves_made = snap.get('opening_moves_made', self.opening_moves_made)
        self.undo_snapshot = None
        self.undo_uid = None
        self.undo_expected = None
        prev = snap.get('prev')
        if isinstance(prev, dict):
            # The board is now exactly where the previous step expects it.
            self.undo_snapshot = prev
            self.undo_uid = uid
            self.undo_expected = self._undo_fingerprint()
        return self.get_state(uid)

    def _undo_depth(self) -> int:
        depth = 0
        snap = self.undo_snapshot
        while isinstance(snap, dict):
            depth += 1
            snap = snap.get('prev')
        return depth

    def undo_first_roll(self, uid: int) -> Optional[Dict]:
        """Disabled: the opening roll is final.

        Letting the winner discard the roll (which re-throws both dice) allowed
        re-rolling until a favourable opening came up.
        """
        return None

    def roll(self, uid: int) -> Optional[Dict]:
        color = self.player_color(uid)
        if color is None or color != self.turn or self.phase != 'playing':
            return None
        if not self.solo and self.player2_id is None:
            return None
        if self.dice:
            return None
        # An undo snapshot is valid only within the roll it was created for.
        # Starting a fresh roll permanently closes the previous undo window.
        self.undo_snapshot = None
        self.undo_uid = None
        self.undo_expected = None
        self.dice = roll_dice()
        self.used_dice = 0
        self.last_roll = list(self.dice)
        self.last_roller = color
        self._record_visual_event('roll')
        return self.get_state(uid)

    def _skip_blocked_dice(self):
        if self.used_dice < len(self.dice) and not self._turn_choices():
            self.used_dice = len(self.dice)

    def _turn_paths(self):
        key = (
            tuple(self.board), self.head_black, tuple(self.bar), tuple(self.off),
            tuple(self.dice), self.used_dice, self.turn, self.variant,
            self.head_moves, self.head_first_roll, tuple(self.opened_players),
        )
        if getattr(self, '_turn_paths_cache_key', None) == key:
            return self._turn_paths_cache_value
        paths = self._compute_turn_paths()
        self._turn_paths_cache_key = key
        self._turn_paths_cache_value = paths
        return paths

    def _compute_turn_paths(self):
        """Legal sequences using the greatest possible number of dice."""
        remaining = self.dice[self.used_dice:]
        head = 11 if self.variant == 'long2' and self.turn == BLACK else HEAD
        initial = (tuple(self.board), self.head_black, tuple(self.bar), tuple(self.off),
                   tuple(remaining), self.head_moves)

        @lru_cache(maxsize=None)
        def transitions(state):
            board, hb, bar, off, dice, head_moves = state
            next_states = []
            for die in set(dice):
                moves = legal_moves_for_die(board, hb, bar, off, self.turn, die, self.variant)
                if self.variant in ('long', 'long2') and head_moves >= self._head_limit():
                    moves = [m for m in moves if m[0] != head]
                for move in moves:
                    b, br, of = list(board), list(bar), list(off)
                    next_hb = apply_move(b, hb, br, of, self.turn, *move, self.variant)
                    rest = list(dice); rest.remove(die)
                    next_state = (tuple(b), next_hb, tuple(br), tuple(of), tuple(rest),
                                  head_moves + int(move[0] == head))
                    next_states.append(((die, move), next_state))
            return tuple(next_states)

        @lru_cache(maxsize=None)
        def max_remaining(state):
            choices = transitions(state)
            if not choices:
                return 0
            return max(1 + max_remaining(next_state) for _, next_state in choices)

        longest = max_remaining(initial)
        if longest == 0:
            return []
        paths = []

        def collect_max_paths(state, prefix):
            state_longest = max_remaining(state)
            for action, next_state in transitions(state):
                if 1 + max_remaining(next_state) != state_longest:
                    continue
                prefix.append(action)
                if max_remaining(next_state) == 0:
                    paths.append(tuple(prefix))
                else:
                    collect_max_paths(next_state, prefix)
                prefix.pop()

        collect_max_paths(initial, [])
        if longest == 1 and len(remaining) == 2 and remaining[0] != remaining[1]:
            largest = max(p[0][0] for p in paths)
            paths = [p for p in paths if p[0][0] == largest]
        return paths

    def _turn_choices(self, paths=None):
        return list(dict.fromkeys(path[0] for path in
                                  (self._turn_paths() if paths is None else paths)))

    def _combined_paths(self, sequences=None):
        """Continuous legal moves of one checker, preferring a route that hits.

        The same checker can sometimes reach the same final point in either
        die order. Keep the order that captures more blots so the compact
        source-to-destination action does not silently discard a legal hit.
        """
        paths = {}
        path_rank = {}
        opp_bar_idx = 0 if self.turn == BLACK else 1
        for sequence in self._turn_paths() if sequences is None else sequences:
            start = sequence[0][1][0]
            previous = sequence[0][1][1]
            board = self.board[:]
            head_black = self.head_black
            bar = self.bar[:]
            off = self.off[:]
            hits = 0
            for end in range(1, len(sequence)):
                _, (src, dst) = sequence[end]
                if previous < 0 or src != previous:
                    break
                before = bar[opp_bar_idx]
                head_black = apply_move(board, head_black, bar, off, self.turn,
                                        src, dst, self.variant)
                hits += bar[opp_bar_idx] - before
                previous = dst
                key = (start, dst)
                rank = (hits, end + 1)
                if key not in path_rank or rank > path_rank[key]:
                    paths[key] = sequence[:end+1]
                    path_rank[key] = rank
        return paths

    def _legal_for_die(self, die_val):
        moves = legal_moves_for_die(self.board, self.head_black, self.bar, self.off,
                                    self.turn, die_val, self.variant)
        if self.variant in ('long', 'long2') and self.head_moves >= self._head_limit():
            head = 11 if self.variant == 'long2' and self.turn == BLACK else HEAD
            moves = [m for m in moves if m[0] != head]
        return moves

    def _head_limit(self) -> int:
        if self.variant == 'long2':
            if self.turn not in self.opened_players and len(set(self.dice)) == 1 and self.dice and self.dice[0] in (3, 4, 6):
                return 2
            return 1
        if self.variant != 'long' or not self.head_first_roll:
            return 999
        is_double = len(set(self.dice)) == 1
        if is_double and self.dice[0] in (6, 4, 3):
            return 2
        return 1

    def _make_single_move(self, from_idx: int, to_idx: int, choices=None) -> bool:
        """Apply one die move. Returns True if the move was valid and applied."""
        if not self.dice or self.used_dice >= len(self.dice):
            return False
        head = (HEAD if self.turn == WHITE else 11) if self.variant == 'long2' else HEAD
        if self.variant in ('long', 'long2') and from_idx == head and self.head_moves >= self._head_limit():
            return False
        choices = self._turn_choices() if choices is None else choices
        for i in range(self.used_dice, len(self.dice)):
            die_val = self.dice[i]
            if (die_val, (from_idx, to_idx)) in choices:
                self.head_black = apply_move(self.board, self.head_black, self.bar, self.off,
                                             self.turn, from_idx, to_idx, self.variant)
                if self.variant in ('long', 'long2') and from_idx == head:
                    self.head_moves += 1
                self.dice[i], self.dice[self.used_dice] = self.dice[self.used_dice], self.dice[i]
                self.used_dice += 1
                self._record_visual_event('move', (from_idx, to_idx))
                self.opening_moves_made = True
                return True
        return False

    def _remaining_dice(self) -> List[int]:
        return self.dice[self.used_dice:]

    def _auto_pass(self):
        """Skip dice that have no legal moves. Returns True if no playable dice remain."""
        self._skip_blocked_dice()
        return self.used_dice >= len(self.dice)

    def move(self, uid: int, from_idx: int, to_idx: int) -> Optional[Dict]:
        color = self.player_color(uid)
        if color is None or color != self.turn or self.phase != 'playing':
            return None
        if (type(from_idx) is not int or type(to_idx) is not int or
                from_idx not in range(-1, POINTS) or to_idx not in range(-1, POINTS)):
            return None
        if not self.solo and self.player2_id is None:
            return None
        if not self.dice:
            return None

        # Keep the previous undo step as a chain, so several moves of one roll
        # can be undone one by one. Only a still-valid step is chained.
        prev = None
        if (self.undo_snapshot is not None and self.undo_uid == uid
                and self.undo_expected is not None
                and self._undo_fingerprint() == self.undo_expected):
            prev = self.undo_snapshot
        before = self._snapshot_move()
        if prev is not None:
            before['prev'] = prev
        self._skip_blocked_dice()
        if self.used_dice >= len(self.dice):
            self._finish_turn(run_bot=False)
            return self.get_state(uid)

        turn_paths = self._turn_paths()
        combined = self._combined_paths(turn_paths).get((from_idx, to_idx))
        choices = self._turn_choices(turn_paths)
        ok = self._make_single_move(from_idx, to_idx, choices)
        made_moves = [(from_idx, to_idx)] if ok else []
        if not ok and combined:
            head = 11 if self.variant == 'long2' and self.turn == BLACK else HEAD
            for die, (src, dst) in combined:
                i = self.dice.index(die, self.used_dice)
                self.head_black = apply_move(self.board, self.head_black, self.bar, self.off,
                                             self.turn, src, dst, self.variant)
                if self.variant in ('long', 'long2') and src == head:
                    self.head_moves += 1
                self.dice[i], self.dice[self.used_dice] = self.dice[self.used_dice], self.dice[i]
                self.used_dice += 1
                self._record_visual_event('move', (src, dst))
                made_moves.append((src, dst))
            ok = True
            self.opening_moves_made = True
        if not ok:
            return None

        self.last_move = made_moves

        self.undo_snapshot = before
        self.undo_uid = uid
        self.undo_expected = None
        self._auto_pass()

        if self.used_dice >= len(self.dice):
            self._finish_turn(run_bot=False)
        if self.undo_snapshot is not None:
            self.undo_expected = self._undo_fingerprint()
        return self.get_state(uid)

    def _finish_turn(self, run_bot: bool = True):
        if self._finalize_if_won():
            return
        if self.solo:
            self._switch_turn()
            if run_bot and self.phase == 'playing' and self.turn == BLACK:
                self._bot_play()
                if self._finalize_if_won():
                    return
                if self.phase == 'playing':
                    self._switch_turn()
        else:
            self._switch_turn()

    def bot_finish_turn(self) -> None:
        """Close the bot's turn: declare a win or hand the move to the human."""
        if self.phase == 'playing' and self.turn == BLACK and not self._finalize_if_won():
            self._switch_turn()

    def bot_turn(self) -> Optional[Dict]:
        """Run the AI's full turn (roll + all die moves) as its own step.

        Called by the API layer in a follow-up request right after move() or
        pass_turn() returns the human player's result, so the AI's thinking
        never blocks the response that confirms the player's own move.
        """
        if not self.solo or self.phase != 'playing' or self.turn != BLACK:
            return None
        self._bot_play()
        if self._finalize_if_won():
            return self.get_state(self.player1_id)
        if self.phase == 'playing':
            self._switch_turn()
        return self.get_state(self.player1_id)

    def _finalize_if_won(self) -> bool:
        if self.off[0] >= 15 or self.off[1] >= 15:
            self.phase = 'finished'
            self.winner = self.player1_id if self.turn == WHITE else self.player2_id
            return True
        return False

    def _switch_turn(self):
        if self.opening_roll_done:
            self.opening_moves_made = True
        if self.variant == 'long2' and self.turn not in self.opened_players:
            self.opened_players.append(self.turn)
        self.dice = []
        self.used_dice = 0
        self.head_moves = 0
        self.head_first_roll = False
        self.undo_snapshot = None
        self.undo_uid = None
        self.undo_expected = None
        self.turn = opponent(self.turn)

    def bot_prepare(self) -> bool:
        """Roll the bot's dice (unless already rolled) and open its turn."""
        if self.phase != 'playing' or self.turn != BLACK:
            return False
        self.undo_snapshot = None
        self.undo_uid = None
        self.undo_expected = None
        if self.dice:
            # Retry after a failed bot request: the dice were already rolled
            # and shown. Keep them and the moves made, and record no second
            # 'roll' event, so the client does not replay the roll again.
            return True
        self.dice = roll_dice()
        self.used_dice = 0
        self.head_moves = 0
        self.last_roll = list(self.dice)
        self.last_roller = BLACK
        self.last_move = []
        self._record_visual_event('roll')
        return True

    def bot_plan(self, search: bool = True) -> List[Tuple[int, int]]:
        """Choose the bot's moves for the rest of its turn without playing them.

        Does not change the game, so it can run on a copy outside the global
        lock (Expert searches take a couple of seconds). Pass search=False
        when the caller holds the lock: it then uses the fast path scorer only.
        """
        if search and self.difficulty >= 4:
            from bg_ai import choose_moves
            moves = choose_moves(self)
            if moves:
                return moves
        paths = self._turn_paths()
        if not paths:
            return []

        def path_score(path):
            board = self.board[:]
            head_black = self.head_black
            bar = self.bar[:]
            off = self.off[:]
            captures = 0
            positional = 0
            for _, (src, dst) in path:
                positional += evaluate_move(board, head_black, bar, off,
                                           BLACK, src, dst, self.variant)
                before = bar[0]  # player 1 is WHITE, the bot's opponent
                head_black = apply_move(board, head_black, bar, off,
                                        BLACK, src, dst, self.variant)
                captures += bar[0] - before
            if self.difficulty >= 4:
                positional += _expert_board_score(board, head_black, bar, off,
                                                  BLACK, self.variant) * 0.1
            return captures * 1000 + positional

        # Difficulty 1 plays a random legal route; higher levels score them.
        best = (random.choice(paths) if self.difficulty <= 1
                else max(paths, key=path_score))
        return [move for _, move in best]

    def bot_commit(self, moves) -> None:
        """Play planned moves; stops at the first one that is not legal."""
        if self.last_move is None:
            self.last_move = []
        for src, dst in moves:
            if not self._make_single_move(src, dst):
                break
            self.last_move.append((src, dst))

    def _bot_play(self):
        if not self.bot_prepare():
            return
        for _ in range(6):
            if self.used_dice >= len(self.dice):
                break
            moves = self.bot_plan()
            if not moves:
                break
            before = self.used_dice
            self.bot_commit(moves)
            if self.used_dice == before:
                break

    def pass_turn(self, uid: int) -> Optional[Dict]:
        color = self.player_color(uid)
        if color is None or color != self.turn or self.phase != 'playing':
            return None
        if not self.solo and self.player2_id is None:
            return None
        if not self.dice:
            return None
        if self.used_dice < len(self.dice):
            if self._turn_choices():
                return None
        self._finish_turn(run_bot=False)
        return self.get_state(uid)

    def surrender(self, uid: int) -> Optional[Dict]:
        color = self.player_color(uid)
        if color is None or self.phase not in ('playing', 'roll') or (not self.solo and self.player2_id is None):
            return None
        self.winner = self.player1_id if color == BLACK else (self.player2_id or 0)
        self.phase = 'finished'
        return self.get_state(uid)

    def win_type(self) -> Optional[str]:
        """Cosmetic size of a finished win: 'gammon', 'backgammon' or 'mars'.

        Only a win by bearing off counts (not surrender), and only when the
        loser has borne off nothing. It is shown as a congratulation and does
        not change scoring or statistics.
        """
        if self.phase != 'finished' or max(self.off) < 15:
            return None
        winner = WHITE if self.off[0] >= 15 else BLACK
        loser = opponent(winner)
        loser_idx = 0 if loser == WHITE else 1
        if self.off[loser_idx] > 0:
            return None
        if self.variant != 'short':
            return 'mars'
        if self.bar[loser_idx] > 0 or any(
                self.board[i] * loser > 0 and is_home(i, winner, 'short')
                for i in range(POINTS)):
            return 'backgammon'
        return 'gammon'

    def get_state(self, uid: int) -> Dict[str, Any]:
        color = self.player_color(uid)
        my_turn = self.phase != 'waiting' and self.turn == color
        remaining = self._remaining_dice()
        moves_for_current: List[Tuple[int, int]] = []
        if my_turn and remaining:
            paths = self._turn_paths()
            moves_for_current = [move for _, move in self._turn_choices(paths)]
            moves_for_current.extend(self._combined_paths(paths))
        return {
            'code': self.code,
            'solo': self.solo,
            'variant': 'long' if self.variant == 'long2' else self.variant,
            'board_version': 2 if self.variant == 'long2' else 1,
            'difficulty': self.difficulty,
            'phase': self.phase,
            'board': list(self.board),
            'head_black': self.head_black,
            'bar': list(self.bar),
            'off': list(self.off),
            'dice': list(self.dice),
            'used_dice': self.used_dice,
            'turn': self.turn,
            'my_color': color,
            'my_turn': my_turn,
            'you': uid,
            'opponent_joined': not self.solo and self.player2_id is not None,
            'winner': self.winner,
            'win_type': self.win_type(),
            'rematch': {'me': bool(self.rematch.get(self.player_num(uid))),
                        'opp': bool(self.rematch.get(3 - self.player_num(uid))) if self.player_num(uid) else False},
            'last_move': list(self.last_move) if self.last_move else None,
            'last_roll': list(self.last_roll),
            'last_roller': self.last_roller,
            # The client replays at most six recent opponent events (a roll plus
            # four moves on doubles, with one spare). Keep the full bounded
            # history on the server for persistence, but avoid resending and
            # JSON-stringifying all 32 snapshots on every poll.
            'visual_events': list(self.visual_events[-6:]),
            'visual_seq': self.visual_seq,
            'can_undo_first_roll': False,
            'can_undo_move': bool(self.undo_snapshot and self.undo_uid == uid
                                  and self.phase == 'playing'),
            'undo_depth': (self._undo_depth() if self.undo_uid == uid and self.phase == 'playing' else 0),
            'legal_moves': [[list(m) for m in [[f, t]]] for f, t in moves_for_current],
            'my_roll': self.first_roll.get(self.player_num(uid)),
            'opp_roll': (self.first_roll.get(3 - self.player_num(uid))
                         if (self.first_roll.get(1) is not None and self.first_roll.get(2) is not None)
                         else None),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'player1_id': self.player1_id,
            'player2_id': self.player2_id,
            'solo': self.solo,
            'variant': self.variant,
            'difficulty': self.difficulty,
            'board': list(self.board),
            'head_black': self.head_black,
            'bar': list(self.bar),
            'off': list(self.off),
            'dice': list(self.dice),
            'used_dice': self.used_dice,
            'turn': self.turn,
            'phase': self.phase,
            'winner': self.winner,
            'last_move': list(self.last_move) if self.last_move else None,
            'last_roll': list(self.last_roll),
            'last_roller': self.last_roller,
            'visual_events': list(self.visual_events),
            'visual_seq': self.visual_seq,
            'opening_roll_done': self.opening_roll_done,
            'first_roll_swapped': self.first_roll_swapped,
            'opening_moves_made': self.opening_moves_made,
            'undo_snapshot': copy.deepcopy(self.undo_snapshot),
            'undo_uid': self.undo_uid,
            'undo_expected': self.undo_expected,
            'first_roll': self.first_roll_dict(),
            'head_first_roll': self.head_first_roll,
            'head_moves': self.head_moves,
            'opened_players': self.opened_players,
            'rematch': {str(k): bool(v) for k, v in self.rematch.items()},
            'created_at': self.created_at,
            'finished_at': self.finished_at,
            'notification_events': list(getattr(self, 'notification_events', set()))[-500:],
            'notification_outbox': [dict(item) for item in getattr(self, 'notification_outbox', [])[:500]],
            'last_activity': dict(getattr(self, 'last_activity', {})),
            'last_message_sent': dict(getattr(self, 'last_message_sent', {})),
            'in_game_messages': list(getattr(self, 'in_game_messages', []))[-50:],
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'BackgammonGame':
        game = BackgammonGame.__new__(BackgammonGame)
        game._from_dict_common(data)
        game.variant = data.get('variant', 'short')
        if game.variant in ('long', 'long2'):
            game.board = list(data.get('board', [0] * POINTS))
            if not game.board:
                game.board = [0] * POINTS
            game.head_black = data.get('head_black', 0)
        else:
            game.board = list(data.get('board', INITIAL_BOARD_SHORT))
            game.head_black = 0
        game.bar = list(data.get('bar', [0, 0]))
        game.off = list(data.get('off', [0, 0]))
        game.dice = list(data.get('dice', []))
        game.used_dice = data.get('used_dice', 0)
        game.turn = data.get('turn', WHITE)
        game.phase = data.get('phase', 'playing')
        game.winner = data.get('winner')
        raw_last_move = data.get('last_move')
        game.last_move = ([tuple(move) for move in raw_last_move]
                          if isinstance(raw_last_move, (list, tuple)) else None)
        game.last_roll = list(data.get('last_roll', []))
        game.last_roller = data.get('last_roller')
        game.visual_events = list(data.get('visual_events', []))[-32:]
        game.visual_seq = data.get('visual_seq', 0)
        game.opening_roll_done = data.get('opening_roll_done', False)
        game.first_roll_swapped = data.get('first_roll_swapped', False)
        game.opening_moves_made = data.get('opening_moves_made', False)
        game.undo_snapshot = data.get('undo_snapshot')
        game.undo_uid = data.get('undo_uid')
        game.undo_expected = data.get('undo_expected')
        if game.undo_snapshot is not None and not isinstance(game.undo_expected, str):
            # Legacy tuple/list guards were changed by JSON serialization and
            # cannot safely be compared to the restored state.
            game.undo_snapshot = None
            game.undo_uid = None
            game.undo_expected = None
        game.head_first_roll = data.get('head_first_roll', True)
        game.head_moves = data.get('head_moves', 0)
        game.opened_players = data.get('opened_players', [])
        raw_rematch = data.get('rematch') or {}
        game.rematch = {1: bool(raw_rematch.get('1', raw_rematch.get(1, False))),
                        2: bool(raw_rematch.get('2', raw_rematch.get(2, False)))}
        return game
