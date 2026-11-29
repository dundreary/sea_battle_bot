import random
from functools import lru_cache

from base_game import BaseGame

# Canonical default difficulty. The UI only ever sends 2 (Normal) or 4
# (Expert); 4 is the documented default. Centralised here so every fallback
# default agrees and game.py stays importable by api.py (no circular import).
DEFAULT_DIFFICULTY = 4

SIZE = 10
SHIPS = [4, 3, 3, 2, 2, 2, 1, 1, 1, 1]
STRIP_SHIPS = [4, 4, 3, 3, 2, 2, 1]

EMPTY = 0
SHIP = 1
HIT = 2
MISS = 3
SUNK = 4
DEAD = 5
MINE = 6
MINE_HIT = 7

# Specific ship shapes for strip mode, in placement order:
STRIP_SHIP_SHAPES = [
    [(0,0), (0,1), (1,0), (1,1)],  # 4-deck square
    [(0,1), (0,2), (1,0), (1,1)],  # 4-deck shifted square
    [(0,0), (1,0), (1,1)],          # 3-deck L-shape
    [(0,0), (0,1), (0,2)],          # 3-deck straight
    [(0,0), (0,1)],                 # 2-deck straight
    [(0,0), (1,1)],                 # 2-deck diagonal
    [(0,0)],                        # 1-deck single
]

class Ship:
    def __init__(self, cells):
        self.cells = list(cells)
        self.hits = set()

    @property
    def sunk(self):
        return len(self.hits) >= len(self.cells)

    def is_at(self, r, c):
        return (r, c) in self.cells

    def to_dict(self):
        return {
            'cells': [list(c) for c in self.cells],
            'hits': [list(h) for h in sorted(self.hits)],
        }

    @staticmethod
    def from_dict(data):
        ship = Ship([tuple(c) for c in data['cells']])
        ship.hits = set(tuple(h) for h in data['hits'])
        return ship

class Board:
    def __init__(self):
        self.grid = [[EMPTY for _ in range(SIZE)] for _ in range(SIZE)]
        self.ships = []
        self._ship_by_cell = {}
        self.mines = []

    def rebuild_ship_index(self):
        self._ship_by_cell = {
            cell: ship for ship in self.ships for cell in ship.cells
        }

    def _neighbors_occupied(self, r, c):
        """True if any cell in the 3x3 area around (r, c) holds a ship or mine."""
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                nr, nc = r + dr, c + dc
                if 0 <= nr < SIZE and 0 <= nc < SIZE:
                    if self.grid[nr][nc] in (SHIP, MINE):
                        return True
        return False

    def _fill_dead_zone(self, r, c):
        """Mark every empty cell in the 3x3 area around (r, c) as a dead zone."""
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                nr, nc = r + dr, c + dc
                if 0 <= nr < SIZE and 0 <= nc < SIZE:
                    if self.grid[nr][nc] == EMPTY:
                        self.grid[nr][nc] = DEAD

    def can_place(self, cells):
        for r, c in cells:
            if not (0 <= r < SIZE and 0 <= c < SIZE):
                return False
            if self.grid[r][c] != EMPTY:
                return False
            if self._neighbors_occupied(r, c):
                return False
        return True

    def place_ship(self, cells):
        ship = Ship(cells)
        for r, c in cells:
            self.grid[r][c] = SHIP
            self._ship_by_cell[(r, c)] = ship
        self.ships.append(ship)

    def place_mine(self, r, c):
        if self.grid[r][c] != EMPTY:
            return False
        if self._neighbors_occupied(r, c):
            return False
        self.grid[r][c] = MINE
        self.mines.append((r, c))
        return True

    def _mark_dead_zone(self, ship):
        for sr, sc in ship.cells:
            self._fill_dead_zone(sr, sc)

    def receive_shot(self, r, c):
        if type(r) is not int or type(c) is not int or not (0 <= r < SIZE and 0 <= c < SIZE):
            return "invalid"
        if self.grid[r][c] == SHIP:
            self.grid[r][c] = HIT
            ship = self._ship_by_cell.get((r, c))
            if ship is None:
                # Keep compatibility with callers that replace ``ships`` or
                # restore legacy Boards without rebuilding the derived index.
                ship = next((candidate for candidate in self.ships
                             if candidate.is_at(r, c)), None)
                if ship is not None:
                    for cell in ship.cells:
                        self._ship_by_cell[cell] = ship
            if ship is not None:
                ship.hits.add((r, c))
                if ship.sunk:
                    for sr, sc in ship.cells:
                        self.grid[sr][sc] = SUNK
                    self._mark_dead_zone(ship)
                    return "sunk"
                return "hit"
        elif self.grid[r][c] == MINE:
            # Keep the cell visually distinct from a normal hit so the shooter
            # can see they struck a mine instead of a ship.
            self.grid[r][c] = MINE_HIT
            self._fill_dead_zone(r, c)
            return "mine"
        elif self.grid[r][c] == EMPTY:
            self.grid[r][c] = MISS
            return "miss"
        return "repeat"

    def all_sunk(self):
        if not self.ships:
            return False
        return all(ship.sunk for ship in self.ships)

    def cell_display(self, r, c, hide_ships=False):
        v = self.grid[r][c]
        if v == EMPTY:
            return "·"
        if v == SHIP:
            return "·" if hide_ships else "S"
        if v == MINE:
            return "·" if hide_ships else "*"
        if v == MINE_HIT:
            return "*"
        if v == HIT:
            return "X"
        if v == MISS:
            return "·"
        if v == SUNK:
            return "?"
        if v == DEAD:
            return "·"
        return "·"

    def render(self, hide_ships=True):
        return "\n".join(
            "".join(self.cell_display(i, j, hide_ships) for j in range(SIZE))
            for i in range(SIZE)
        )

    def to_flat_list(self, hide_ships=False):
        if hide_ships:
            return [EMPTY if v in (SHIP, MINE) else v for row in self.grid for v in row]
        return [v for row in self.grid for v in row]

    def to_dict(self):
        return {
            'grid': [row[:] for row in self.grid],
            'ships': [s.to_dict() for s in self.ships],
            'mines': [list(m) for m in self.mines],
        }

    @staticmethod
    def from_dict(data):
        board = Board()
        board.grid = [list(row) for row in data['grid']]
        board.ships = [Ship.from_dict(s) for s in data['ships']]
        board.rebuild_ship_index()
        board.mines = [tuple(m) for m in data.get('mines', [])]
        return board

class Game(BaseGame):
    def __init__(self, code, player1_id, player2_id=None, solo=False, strip=False, difficulty=DEFAULT_DIFFICULTY):
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        self.strip = strip
        self.board1 = Board()
        self.board2 = Board()
        self.bot_ai = BotAI(difficulty=difficulty) if solo else None
        self.turn = 1
        self.phase = "placing1"
        self.finished_at = 0
        self.ready = {1: False, 2: False}
        # Rematch opt-in after a finished game. Both participants must agree
        # before the same game (same code) restarts for another round.
        self.rematch = {1: False, 2: False}
        # Per-player "stake" photo, committed before the game starts
        # (both participants must upload one to confirm placement).
        self.strip_stakes = {1: "", 2: ""}
        # Delivery is persisted before attempting Telegram sendPhoto so a
        # restart can retry a stake photo if SIGTERM interrupts the request.
        self.stake_delivery_pending = None
        # Set in solo when the bot won the opening dice roll: its first shot is
        # deferred until the client has shown the dice-result screen and calls
        # /api/bot_opening_shot. Prevents the human from skipping the result UI.
        self.bot_pending_first = False

    def switch_turn(self):
        self.turn = 3 - self.turn

    def apply_first_roll(self, pnum):
        """Opening-roll wrapper: a decisive roll makes the winner move first."""
        res = self.roll_for_first(pnum)
        if res and res.get("winner"):
            self.turn = res["winner"]
            self.phase = "playing"
        return res

    def current_player(self):
        return self.player1_id if self.turn == 1 else self.player2_id

    def board_for(self, player_id):
        return self.board1 if player_id == self.player1_id else self.board2

    def opponent_board(self, player_id):
        return self.board2 if player_id == self.player1_id else self.board1

    def request_rematch(self, uid):
        """Opt in to a rematch on the same code.

        Returns True if the game has restarted (both players agreed, or a solo
        game which restarts immediately), False if this player's vote was
        recorded but the opponent has not yet agreed, and None if a rematch
        cannot be requested in the current state.
        """
        if self.phase != "finished":
            return None
        if self.solo:
            self.reset_for_rematch()
            return True
        pnum = self.player_num(uid)
        if pnum not in (1, 2):
            return None
        self.rematch[pnum] = True
        if self.rematch[1] and self.rematch[2]:
            self.reset_for_rematch()
            return True
        return False

    def reset_for_rematch(self):
        """Restart the same game (same code) for another round.

        Boards, turn, readiness and rematch votes are cleared. Player ids,
        strip mode, difficulty and code are preserved so participants continue
        without re-entering the code. Strip stakes are cleared so each round
        commits a fresh photo (the previous one may already be revealed).
        """
        self.board1 = Board()
        self.board2 = Board()
        self.turn = 1
        self.phase = "placing"
        self.finished_at = 0
        self.ready = {1: False, 2: False}
        self.rematch = {1: False, 2: False}
        self.notification_events.clear()
        # A finished-round notification must never be delivered after the
        # same game code has entered a new round.
        self.notification_outbox.clear()
        self.bot_pending_first = False
        self.reset_first_roll()
        if self.strip:
            self.strip_stakes = {1: "", 2: ""}
        if self.solo:
            self.bot_ai = BotAI(difficulty=self.difficulty)
            if self.strip:
                auto_place_strip_ships_adversarial(self.board2, self.difficulty)
            else:
                auto_place_ships_adversarial(self.board2, self.difficulty)
            self.ready[2] = True

    def trigger_mine_explosion(self, shooter_uid):
        board = self.board_for(shooter_uid)
        viable = [ship for ship in board.ships if len(ship.hits) < len(ship.cells)]
        if not viable:
            return None
        ship = random.choice(viable)
        unhit = [cell for cell in ship.cells if cell not in ship.hits]
        if not unhit:
            return None
        target = random.choice(unhit)
        board.receive_shot(target[0], target[1])
        return {"r": target[0], "c": target[1]}

    def to_dict(self):
        return {
            'code': self.code,
            'player1_id': self.player1_id,
            'player2_id': self.player2_id,
            'solo': self.solo,
            'strip': self.strip,
            'difficulty': self.difficulty,
            'strip_stakes': {str(k): v for k, v in self.strip_stakes.items()},
            'stake_delivery_pending': dict(self.stake_delivery_pending)
                if isinstance(self.stake_delivery_pending, dict) else None,
            'created_at': self.created_at,
            'finished_at': self.finished_at,
            'notification_events': list(getattr(self, 'notification_events', set()))[-500:],
            'notification_outbox': [dict(item) for item in getattr(self, 'notification_outbox', [])[:500]],
            'last_activity': dict(getattr(self, 'last_activity', {})),
            'last_message_sent': dict(getattr(self, 'last_message_sent', {})),
            'in_game_messages': list(getattr(self, 'in_game_messages', []))[-50:],
            'board1': self.board1.to_dict(),
            'board2': self.board2.to_dict(),
            'turn': self.turn,
            'phase': self.phase,
            'ready': {str(k): v for k, v in self.ready.items()},
        'rematch': {str(k): v for k, v in self.rematch.items()},
        'first_roll': self.first_roll_dict(),
        'bot_pending_first': self.bot_pending_first,
        'bot_ai': self.bot_ai.to_dict() if self.bot_ai else None,
    }

    @staticmethod
    def from_dict(data):
        game = Game.__new__(Game)
        game._from_dict_common(data)
        game.finished_at = data.get('finished_at', 0)
        messages = data.get('in_game_messages', [])
        game.in_game_messages = list(messages)[-50:] if isinstance(messages, list) else []
        game.strip = data.get('strip', False)
        game.strip_stakes = {int(k): v for k, v in data.get('strip_stakes', {1: "", 2: ""}).items()}
        pending_stake = data.get('stake_delivery_pending')
        game.stake_delivery_pending = dict(pending_stake) if isinstance(pending_stake, dict) else None
        game.board1 = Board.from_dict(data['board1'])
        game.board2 = Board.from_dict(data['board2'])
        game.turn = data['turn']
        game.phase = data['phase']
        game.ready = {int(k): v for k, v in data.get('ready', {}).items()}
        game.rematch = {int(k): v for k, v in data.get('rematch', {1: False, 2: False}).items()}
        game.bot_pending_first = data.get('bot_pending_first', False)
        game.restore_first_roll(data)
        if data.get('bot_ai'):
            game.bot_ai = BotAI.from_dict(data['bot_ai'])
        elif game.solo:
            game.bot_ai = BotAI(difficulty=game.difficulty)
        else:
            game.bot_ai = None
        if game.solo and game.player2_id is None:
            game.player2_id = 0
        return game


def auto_place_strip_ships(board: Board) -> None:
    for _ in range(100):
        board.grid = [[EMPTY for _ in range(SIZE)] for _ in range(SIZE)]
        board.ships = []
        board._ship_by_cell = {}
        board.mines = []
        for shape in STRIP_SHIP_SHAPES:
            placed = False
            for _ in range(1000):
                r = random.randint(0, SIZE - 1)
                c = random.randint(0, SIZE - 1)
                cells = [(r + dr, c + dc) for dr, dc in shape]
                if all(0 <= cr < SIZE and 0 <= cc < SIZE for cr, cc in cells):
                    if board.can_place(cells):
                        board.place_ship(cells)
                        placed = True
                        break
            if not placed:
                break
        else:
            for _ in range(1000):
                r = random.randint(0, SIZE - 1)
                c = random.randint(0, SIZE - 1)
                if board.place_mine(r, c):
                    return
            return
    raise RuntimeError("auto_place_strip_ships: failed to place all ships after 100 attempts")


def auto_place_ships(board: Board) -> None:
    occupied = 0
    placements = {
        length: (
            _placement_options(tuple((0, i) for i in range(length))) +
            _placement_options(tuple((i, 0) for i in range(length)))
        )
        for length in set(SHIPS)
    }
    for _ in range(100):
        board.grid = [[EMPTY for _ in range(SIZE)] for _ in range(SIZE)]
        board.ships = []
        board._ship_by_cell = {}
        occupied = 0
        for length in SHIPS:
            placed = False
            for _ in range(1000):
                cells, mask, halo = random.choice(placements[length])
                if halo & occupied:
                    continue
                board.place_ship(cells)
                occupied |= mask
                placed = True
                break
            if not placed:
                break
        else:
            return
    raise RuntimeError("auto_place_ships: failed to place all ships after 100 attempts")


# ---------------------------------------------------------------------------
# Adversarial (hard-to-find) ship placement for the solo bot.
#
# A plain random layout concentrates ships near the centre (edge/corner cells
# are covered by fewer placements), so a probability-density searcher - or a
# thoughtful human - cracks it quickly.  To defend well the bot instead samples
# several random layouts and keeps the one that is *hardest to find*: it scores
# each layout by the "exposure" of its ship cells (how many placements pass
# through each cell on an empty board) and picks the lowest-exposure layout,
# which pushes ships toward edges/corners and spreads them out.
#
# The number of candidates sampled scales with difficulty, giving a defensive
# ladder that mirrors the offensive one (Expert hides hardest, Easy is random).
# ---------------------------------------------------------------------------

def _build_exposure_map(strip):
    """Per-cell count of how many legal ship placements cover it on an empty
    board.  High = central/easy to hit early; low = edge/corner/hard."""
    m = [[0] * SIZE for _ in range(SIZE)]
    if strip:
        for shape in STRIP_SHIP_SHAPES:
            minr = min(r for r, _ in shape)
            maxr = max(r for r, _ in shape)
            minc = min(c for _, c in shape)
            maxc = max(c for _, c in shape)
            for r0 in range(-minr, SIZE - maxr):
                for c0 in range(-minc, SIZE - maxc):
                    for r, c in shape:
                        m[r + r0][c + c0] += 1
    else:
        for length in SHIPS:
            for r in range(SIZE):
                for c in range(SIZE - length + 1):
                    for i in range(length):
                        m[r][c + i] += 1
            for r in range(SIZE - length + 1):
                for c in range(SIZE):
                    for i in range(length):
                        m[r + i][c] += 1
    return m


_EXPOSURE = _build_exposure_map(False)
_STRIP_EXPOSURE = _build_exposure_map(True)

# Candidate layouts sampled per difficulty (1=Easy .. 4=Expert).  Calibrated so
# the average shots an optimal searcher needs to clear the fleet forms an even,
# monotonic ladder (~54.6 / 59.4 / 61.5 / 64.4 for Easy / Medium / Hard /
# Expert in normal mode); Expert takes an optimal searcher ~+8 shots (~+14%)
# longer to crack than a random layout.
_DEFENSE_K = {1: 1, 2: 5, 3: 20, 4: 200}


def _place_hardest(board, base_place_fn, exposure, k):
    """Run ``base_place_fn`` ``k`` times on scratch boards and copy the layout
    with the lowest total ship-cell exposure (hardest to find) into ``board``."""
    if base_place_fn is auto_place_ships:
        # Sample the same uniform legal translations as auto_place_ships, but
        # score candidates directly from their cell tuples. Building 200
        # scratch Boards and Ship objects dominated the Expert placement path.
        options = {
            length: (
                _placement_options(tuple((0, i) for i in range(length))) +
                _placement_options(tuple((i, 0) for i in range(length)))
            )
            for length in set(SHIPS)
        }
        exposure_flat = tuple(value for row in exposure for value in row)
        best_layout = None
        best_score = None
        for _ in range(k):
            candidate = None
            for _ in range(100):
                occupied = 0
                cells_all = []
                score = 0
                for length in SHIPS:
                    for _ in range(1000):
                        cells, mask, halo = random.choice(options[length])
                        if halo & occupied:
                            continue
                        occupied |= mask
                        cells_all.append(cells)
                        score += sum(exposure_flat[r * SIZE + c] for r, c in cells)
                        break
                    else:
                        break
                else:
                    candidate = (cells_all, score)
                    break
            if candidate is None:
                raise RuntimeError("auto_place_ships: failed to place all ships after 100 attempts")
            cells_all, score = candidate
            if best_score is None or score < best_score:
                best_score = score
                best_layout = cells_all
        board.grid = [[EMPTY for _ in range(SIZE)] for _ in range(SIZE)]
        board.ships = []
        board._ship_by_cell = {}
        board.mines = []
        for cells in best_layout:
            board.place_ship(cells)
        return

    best, best_score = None, None
    for _ in range(k):
        tmp = Board()
        base_place_fn(tmp)
        score = sum(exposure[r][c] for s in tmp.ships for r, c in s.cells)
        if best_score is None or score < best_score:
            best_score, best = score, tmp
    board.grid = best.grid
    board.ships = best.ships
    board.rebuild_ship_index()
    board.mines = best.mines


def auto_place_ships_adversarial(board: Board, difficulty: int = 4) -> None:
    k = _DEFENSE_K.get(difficulty, _DEFENSE_K[4])
    if k <= 1:
        auto_place_ships(board)
        return
    _place_hardest(board, auto_place_ships, _EXPOSURE, k)


def auto_place_strip_ships_adversarial(board: Board, difficulty: int = 4) -> None:
    k = _DEFENSE_K.get(difficulty, _DEFENSE_K[4])
    if k <= 1:
        auto_place_strip_ships(board)
        return
    _place_hardest(board, auto_place_strip_ships, _STRIP_EXPOSURE, k)


# Cells a ship is still allowed to occupy when enumerating placements.
# HIT is included: a known hit must belong to a remaining ship, so valid
# placements are required to cover it (this is what makes the density
# concentrate on a found ship instead of spreading randomly).
_BOT_OPEN = (EMPTY, SHIP, MINE, HIT)
# Cells that provably cannot hold a ship.
_BOT_BLOCKED = (MISS, SUNK, DEAD)


@lru_cache(maxsize=64)
def _placement_catalog(shape):
    """Precompute every in-bounds translation of a ship shape and its bitmask."""
    minr = min(r for r, _ in shape)
    minc = min(c for _, c in shape)
    normalized = tuple((r - minr, c - minc) for r, c in shape)
    height = max(r for r, _ in normalized) + 1
    width = max(c for _, c in normalized) + 1
    catalog = []
    for r0 in range(SIZE - height + 1):
        for c0 in range(SIZE - width + 1):
            cells = tuple((r + r0, c + c0) for r, c in normalized)
            mask = sum(1 << (r * SIZE + c) for r, c in cells)
            catalog.append((cells, mask))
    return tuple(catalog)


@lru_cache(maxsize=256)
def _placement_halo_mask(cells):
    """Bitmask of occupied cells and their required one-cell clearance."""
    mask = 0
    for r, c in cells:
        for nr in range(max(0, r - 1), min(SIZE, r + 2)):
            for nc in range(max(0, c - 1), min(SIZE, c + 2)):
                mask |= 1 << (nr * SIZE + nc)
    return mask


@lru_cache(maxsize=256)
def _placement_options(shape):
    """Cached placement cells, occupancy masks and clearance masks."""
    return tuple((cells, mask, _placement_halo_mask(cells))
                 for cells, mask in _placement_catalog(shape))


class BotAI:
    """Difficulty-aware Sea Battle opponent.

    All tiers share one strong engine - a probability-density solver over the
    *remaining* ships that accounts for known hits, sunk ships and mines, fully
    exploits the "ships never touch" rule (see ``_compute_blocked``) and locks
    onto a found ship to finish it quickly.  The difficulty knob is a single
    "skill" probability ``_P_OPT``: on each shot the bot plays that optimal
    move with probability ``p``; otherwise it plays a weaker (random) move.
    This produces a smooth, monotonic ladder with Expert at full strength and
    each lower tier a controlled ~step weaker:

      4 Expert - p = 1.00, always the optimal density move (strongest).
      3 Hard   - p = 0.45.
      2 Medium - p = 0.20.
      1 Easy   - p = 0.05, still competent but clearly the easiest.

    The exact ``p`` values are calibrated (see the benchmark) so the average
    shots-to-clear form an evenly spaced ladder: roughly 54.6 / 57.5 / 61.1 /
    64.4 shots for Expert / Hard / Medium / Easy - about +3 shots (~one player
    turn's edge) per step down, i.e. the "100 / 90 / 80 / 70" gradation.
    """

    # Probability of playing the optimal move at each difficulty (1..4).
    # Calibrated in the accompanying benchmark for an even, monotonic ladder.
    _P_OPT = {1: 0.05, 2: 0.20, 3: 0.45, 4: 1.00}

    def __init__(self, difficulty=DEFAULT_DIFFICULTY):
        self.difficulty = difficulty
        self.shots = set()
        self.hunt_queue = []
        self.ship_mode = False
        self._strip = False
        self._blocked = frozenset()

    def reset_for_board(self, board):
        self.shots = set()
        self.hunt_queue = []
        self.ship_mode = False
        self._strip = False
        self._blocked = frozenset()

    # -- Easy ---------------------------------------------------------------
    def _random_shot(self, enemy_board):
        available = [
            (r, c) for r in range(SIZE) for c in range(SIZE)
            if self._open_unshot(enemy_board, r, c)
        ]
        return random.choice(available) if available else None

    # -- Medium -------------------------------------------------------------
    def _neighbours(self, r, c):
        for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            nr, nc = r + dr, c + dc
            if 0 <= nr < SIZE and 0 <= nc < SIZE:
                yield nr, nc

    def _compute_blocked(self, enemy_board, strip):
        """Cells that provably cannot hold a ship, from the game's rules.

        Two deductions, both exploiting that ships never touch (a 3x3 clearance
        is enforced around every ship and mine at placement time):

        * Mines: the whole 3x3 neighbourhood of a *discovered* mine (MINE_HIT)
          is ship-free.
        * Non-adjacency (normal mode only): any cell diagonally adjacent to a
          HIT is water.  A hit belongs to a straight ship, whose own cells are
          orthogonally contiguous, and no *other* ship may touch it even
          diagonally - so a diagonal neighbour of a hit can never be a ship.
          This is NOT valid in strip mode, where a single ship may itself have
          diagonally-placed cells (e.g. the diagonal 2-decker).
        """
        blocked = set()
        grid = enemy_board.grid
        for r in range(SIZE):
            for c in range(SIZE):
                v = grid[r][c]
                if v == MINE_HIT:
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            nr, nc = r + dr, c + dc
                            if 0 <= nr < SIZE and 0 <= nc < SIZE:
                                blocked.add((nr, nc))
                elif v == HIT and not strip:
                    for dr, dc in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                        nr, nc = r + dr, c + dc
                        if 0 <= nr < SIZE and 0 <= nc < SIZE:
                            blocked.add((nr, nc))
        return blocked

    def _open_unshot(self, enemy_board, r, c):
        if (r, c) in self.shots or not (0 <= r < SIZE and 0 <= c < SIZE):
            return False
        if enemy_board.grid[r][c] not in _BOT_OPEN:
            return False
        # Cells provably water from the "ships never touch" rule (mines +
        # diagonal-of-hit); precomputed once per shot in ``_blocked``.
        if (r, c) in self._blocked:
            return False
        return True

    def _target_shot(self, enemy_board):
        """Orientation-aware hunting for the Medium tier.

        Once a ship is found (one or more HIT cells) we no longer spray the
        four orthogonal neighbours blindly.  Adjacent hits are grouped into
        clusters; when a cluster is a straight line we only fire at its two
        open ends, which finishes a damaged ship in far fewer shots than naive
        neighbour hunting and avoids wasting shots perpendicular to the ship.
        """
        active = [
            (r, c) for r in range(SIZE) for c in range(SIZE)
            if enemy_board.grid[r][c] == HIT
        ]
        if not active:
            return self._random_shot(enemy_board)

        # Group HIT cells into orthogonally-connected clusters.
        active_set = set(active)
        clusters = []
        seen = set()
        for cell in active:
            if cell in seen:
                continue
            stack = [cell]
            cluster = []
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                cluster.append(cur)
                for n in self._neighbours(*cur):
                    if n in active_set and n not in seen:
                        stack.append(n)
            clusters.append(cluster)

        candidates = []
        for cl in clusters:
            if len(cl) == 1:
                r, c = cl[0]
                for n in self._neighbours(r, c):
                    if self._open_unshot(enemy_board, *n):
                        candidates.append(n)
                continue
            rows = {r for r, _ in cl}
            cols = {c for _, c in cl}
            if len(rows) == 1:
                r = next(iter(rows))
                cs = sorted(c for _, c in cl)
                for end in (cs[0] - 1, cs[-1] + 1):
                    if self._open_unshot(enemy_board, r, end):
                        candidates.append((r, end))
            elif len(cols) == 1:
                c = next(iter(cols))
                rs = sorted(r for r, _ in cl)
                for end in (rs[0] - 1, rs[-1] + 1):
                    if self._open_unshot(enemy_board, end, c):
                        candidates.append((end, c))
            else:
                # Non-collinear cluster (e.g. an L-shaped hit pattern): try
                # every open orthogonal neighbour of every hit in the cluster.
                for cell in cl:
                    for n in self._neighbours(*cell):
                        if self._open_unshot(enemy_board, *n) and n not in candidates:
                            candidates.append(n)

        if candidates:
            return random.choice(candidates)
        return self._random_shot(enemy_board)

    # -- Hard / Expert: probability density ---------------------------------
    def _remaining_ship_lengths(self, enemy_board):
        if enemy_board.ships:
            return [len(s.cells) for s in enemy_board.ships if not s.sunk]
        return list(SHIPS)

    def _remaining_ship_shapes(self, enemy_board):
        if enemy_board.ships:
            return [list(s.cells) for s in enemy_board.ships if not s.sunk]
        return [list(s) for s in STRIP_SHIP_SHAPES]

    def _mine_blocked(self, enemy_board):
        """Deprecated: superseded by ``_compute_blocked``.  Kept as a thin
        wrapper so any external caller/tests keep working."""
        return self._compute_blocked(enemy_board, False)

    def _ship_placement_lists(self, enemy_board, strip):
        """One entry per remaining ship; each entry lists every legal placement
        (a list of cells) for that ship on the current board."""
        blocked_mask = 0
        blocked = self._blocked
        for r in range(SIZE):
            for c in range(SIZE):
                if enemy_board.grid[r][c] not in _BOT_OPEN or (r, c) in blocked:
                    blocked_mask |= 1 << (r * SIZE + c)

        def available(shape):
            return [list(cells) for cells, mask in _placement_catalog(tuple(shape))
                    if not (mask & blocked_mask)]

        if strip:
            return [available(shape) for shape in self._remaining_ship_shapes(enemy_board)]
        lists = []
        for length in self._remaining_ship_lengths(enemy_board):
            horizontal = _placement_catalog(tuple((0, i) for i in range(length)))
            vertical = _placement_catalog(tuple((i, 0) for i in range(length)))
            lists.append([list(cells) for cells, mask in horizontal + vertical
                          if not (mask & blocked_mask)])
        return lists

    def _density(self, enemy_board, strip, focus_hits=None):
        """Probability that each open cell belongs to *some* remaining ship.

        We combine the per-ship placement counts with the independence
        approximation ``1 - prod(1 - p_ship(cell))``.  Unlike a naive sum of
        placement counts this correctly accounts for the fact that several
        remaining ships compete for the same space, so it concentrates fire on
        the cells that are genuinely most likely to hide a ship.

        When ``focus_hits`` is given we condition on the event that a ship runs
        through one of those cells, which makes the bot finish a found ship
        before spreading out again.
        """
        ships = self._ship_placement_lists(enemy_board, strip)
        open_cells = [(r, c) for r in range(SIZE) for c in range(SIZE)
                      if self._open_unshot(enemy_board, r, c)]
        survive = [[1.0] * SIZE for _ in range(SIZE)]
        for pls in ships:
            total = 0
            cnt = [[0] * SIZE for _ in range(SIZE)]
            for pl in pls:
                if focus_hits is not None and not any(cell in focus_hits for cell in pl):
                    continue
                total += 1
                for r, c in pl:
                    if (r, c) not in self.shots:
                        cnt[r][c] += 1
            if total == 0:
                continue
            for r, c in open_cells:
                survive[r][c] *= (1.0 - cnt[r][c] / total)
        density = [[0.0] * SIZE for _ in range(SIZE)]
        for r, c in open_cells:
            density[r][c] = 1.0 - survive[r][c]
        return density

    def _best_in(self, density):
        best = -1.0
        for r in range(SIZE):
            for c in range(SIZE):
                if density[r][c] > best:
                    best = density[r][c]
        if best <= 0.0:
            return None
        # Collect every cell that ties for the top score, then pick one at
        # random.  The previous fixed tie-break (central cell + parity) made
        # the bot shoot identically on every identical board ("always shoots
        # the same way"); randomizing among the equally-best cells injects the
        # entropy needed so repeated identical boards yield varied shots.
        eps = 1e-9
        best_cells = [
            (r, c)
            for r in range(SIZE)
            for c in range(SIZE)
            if density[r][c] >= best - eps
        ]
        if not best_cells:
            return None
        return random.choice(best_cells)

    def _smart_shot(self, enemy_board, strip):
        active_hits = {
            (r, c) for r in range(SIZE) for c in range(SIZE)
            if enemy_board.grid[r][c] == HIT
        }
        # Lock onto a found ship (focus on known hits) so the bot finishes
        # damaged ships as fast as possible instead of probing elsewhere.
        focus = active_hits if active_hits else None
        density = self._density(enemy_board, strip, focus_hits=focus)
        best = self._best_in(density)
        if best is not None:
            return best
        return self._target_shot(enemy_board)

    def _weak_shot(self, enemy_board):
        """A deliberately sub-optimal move used to weaken the lower tiers.

        We fall back to a pure random open shot.  This costs the bot the
        density solver's efficient search (and, occasionally, an in-progress
        hunt), which is exactly what makes an easier tier easier - while the
        optimal branch keeps every tier looking competent most of the time.
        """
        return self._random_shot(enemy_board)

    def choose_shot(self, enemy_board, strip=False):
        # Precompute, once per shot, the cells provably water from the rules so
        # every helper (search, hunt and the density solver) shares them.
        self._strip = strip
        self._blocked = self._compute_blocked(enemy_board, strip)
        # Single skill knob: play the optimal density move with probability p,
        # otherwise a weaker random move.  Expert (p = 1.0) is always optimal.
        p = self._P_OPT.get(self.difficulty, 1.0)
        if p >= 1.0 or random.random() < p:
            return self._smart_shot(enemy_board, strip)
        return self._weak_shot(enemy_board)

    def register_shot(self, r, c, result, enemy_board):
        self.shots.add((r, c))
        if result in ("hit", "sunk", "mine"):
            for dr, dc in [(0, 1), (0, -1), (1, 0), (-1, 0)]:
                nr, nc = r + dr, c + dc
                if 0 <= nr < SIZE and 0 <= nc < SIZE:
                    if (nr, nc) not in self.shots and enemy_board.grid[nr][nc] in _BOT_OPEN:
                        if (nr, nc) not in self.hunt_queue:
                            self.hunt_queue.append((nr, nc))
            if result == "sunk":
                self.hunt_queue = [
                    q for q in self.hunt_queue
                    if enemy_board.grid[q[0]][q[1]] not in (SUNK, DEAD)
                ]

    def to_dict(self):
        return {
            'shots': [list(s) for s in self.shots],
            'hunt_queue': [list(q) for q in self.hunt_queue],
            'ship_mode': self.ship_mode,
            'difficulty': self.difficulty,
        }

    @staticmethod
    def from_dict(data):
        ai = BotAI(difficulty=data.get('difficulty', DEFAULT_DIFFICULTY))
        ai.shots = set(tuple(s) for s in data['shots'])
        ai.hunt_queue = [tuple(q) for q in data['hunt_queue']]
        ai.ship_mode = data['ship_mode']
        return ai
