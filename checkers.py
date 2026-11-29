import copy

from base_game import BaseGame

BOARD_SIZE = 8
EMPTY = 0
WHITE = 1
BLACK = 2
WHITE_KING = 3
BLACK_KING = 4

PIECE_NAMES = {EMPTY: '.', WHITE: 'w', BLACK: 'b', WHITE_KING: 'W', BLACK_KING: 'B'}


def _endgame_draw_limit(board):
    pieces = [piece for row in board for piece in row if piece != EMPTY]
    if WHITE_KING not in pieces or BLACK_KING not in pieces:
        return None
    # The rule limits are full moves; this counter advances once per player move.
    return {2: 10, 3: 10, 4: 60, 5: 60, 6: 120, 7: 120}.get(len(pieces))


def initial_board():
    board = [[EMPTY] * BOARD_SIZE for _ in range(BOARD_SIZE)]
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            if (r + c) % 2 == 1:
                if r < 3:
                    board[r][c] = BLACK
                elif r > 4:
                    board[r][c] = WHITE
    return board


def in_bounds(r, c):
    return 0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE


def piece_color(piece):
    if piece in (WHITE, WHITE_KING):
        return WHITE
    if piece in (BLACK, BLACK_KING):
        return BLACK
    return None


def is_king(piece):
    return piece in (WHITE_KING, BLACK_KING)


def opponent(color):
    return BLACK if color == WHITE else WHITE


def get_directions(piece, capture=False):
    if capture or piece in (WHITE_KING, BLACK_KING):
        return [(-1, -1), (-1, 1), (1, -1), (1, 1)]
    if piece == WHITE:
        return [(-1, -1), (-1, 1)]
    if piece == BLACK:
        return [(1, -1), (1, 1)]
    return []


def get_simple_moves(board, r, c):
    piece = board[r][c]
    if piece == EMPTY:
        return []
    moves = []
    for dr, dc in get_directions(piece):
        nr, nc = r + dr, c + dc
        while in_bounds(nr, nc) and board[nr][nc] == EMPTY:
            moves.append(((r, c), [(nr, nc)]))
            if not is_king(piece):
                break
            nr, nc = nr + dr, nc + dc
    return moves


def find_multi_captures(board, r, c, piece=None, path=None, captured=None, start_pos=None):
    if piece is None:
        piece = board[r][c]
    if path is None:
        path = [(r, c)]
    if start_pos is None:
        start_pos = (r, c)
    if captured is None:
        captured = []
    color = piece_color(piece)
    moves = []
    for dr, dc in get_directions(piece, capture=True):
        mr, mc = r + dr, c + dc
        if is_king(piece):
            while in_bounds(mr, mc) and board[mr][mc] == EMPTY:
                mr, mc = mr + dr, mc + dc
        nr, nc = mr + dr, mc + dc
        if in_bounds(mr, mc) and in_bounds(nr, nc):
            mid = board[mr][mc]
            # Russian draughts (§6.1.5.9): you may pass through the same square
            # more than once; only re-jumping the same opponent piece is
            # Remove pieces as they are captured; `captured` separately keeps
            # the same target from being captured twice in one sequence.
            while mid != EMPTY and piece_color(mid) != color and (mr, mc) not in captured and in_bounds(nr, nc) and board[nr][nc] == EMPTY:
                start_piece = board[r][c]
                captured_piece = board[mr][mc]
                new_piece = piece
                if piece == WHITE and nr == 0:
                    new_piece = WHITE_KING
                elif piece == BLACK and nr == BOARD_SIZE - 1:
                    new_piece = BLACK_KING
                board[mr][mc] = EMPTY
                board[r][c] = EMPTY
                board[nr][nc] = new_piece
                # Russian draughts (§6.1.5.15): if a man reaches the back rank
                # during a capture and a further capture is available, it MUST
                # continue the same move as a king. So we never stop on
                # promotion — we simply recurse with the promoted piece. Kings
                # (already kings) recurse as well. The sequence ends only when
                # no further capture is possible (the leaf case below).
                sub = find_multi_captures(
                    board, nr, nc, new_piece,
                    path + [(nr, nc)], captured + [(mr, mc)],
                    start_pos,
                )
                if sub:
                    moves.extend(sub)
                else:
                    moves.append((start_pos, path[1:] + [(nr, nc)], list(captured + [(mr, mc)])))
                board[nr][nc] = EMPTY
                board[r][c] = start_piece
                board[mr][mc] = captured_piece
                if not is_king(piece):
                    break
                nr, nc = nr + dr, nc + dc
    return moves


def get_all_captures(board, color):
    # Russian draughts (§6.1.5.14): capturing is mandatory, but the player may
    # choose ANY capture sequence — there is no forced maximum number of pieces
    # and no forced "capture a king" rule. So we return every legal capture
    # sequence; the mover (human or AI) chooses freely among them.
    all_moves = []
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            p = board[r][c]
            if p != EMPTY and piece_color(p) == color:
                mc = find_multi_captures(board, r, c)
                all_moves.extend(mc)
    return all_moves


def get_all_simple_moves(board, color):
    all_moves = []
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            p = board[r][c]
            if p != EMPTY and piece_color(p) == color:
                all_moves.extend(get_simple_moves(board, r, c))
    return all_moves


def get_legal_moves(board, color):
    captures = get_all_captures(board, color)
    if captures:
        return captures
    return get_all_simple_moves(board, color)


def has_legal_moves(board, color):
    """Fast terminal-position check without building every legal move path."""
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            piece = board[r][c]
            if piece == EMPTY or piece_color(piece) != color:
                continue
            for dr, dc in get_directions(piece, capture=True):
                mr, mc = r + dr, c + dc
                if is_king(piece):
                    while in_bounds(mr, mc) and board[mr][mc] == EMPTY:
                        mr += dr
                        mc += dc
                    if not in_bounds(mr, mc) or piece_color(board[mr][mc]) != opponent(color):
                        continue
                    nr, nc = mr + dr, mc + dc
                    if in_bounds(nr, nc) and board[nr][nc] == EMPTY:
                        return True
                elif (in_bounds(mr, mc) and piece_color(board[mr][mc]) == opponent(color)
                      and in_bounds(mr + dr, mc + dc) and board[mr + dr][mc + dc] == EMPTY):
                    return True
    # Russian draughts mandates a capture whenever any capture is available.
    # Only inspect simple moves once the full capture scan found none.
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            piece = board[r][c]
            if piece != EMPTY and piece_color(piece) == color and get_simple_moves(board, r, c):
                return True
    return False


def apply_move(board, move):
    start, steps, *rest = move
    captures = rest[0] if rest else []
    new_board = [row[:] for row in board]
    sr, sc = start
    piece = new_board[sr][sc]
    new_board[sr][sc] = EMPTY
    for cap in captures:
        new_board[cap[0]][cap[1]] = EMPTY
    current_piece = piece
    for r, c in steps:
        if current_piece == WHITE and r == 0:
            current_piece = WHITE_KING
        elif current_piece == BLACK and r == BOARD_SIZE - 1:
            current_piece = BLACK_KING
    fr, fc = steps[-1]
    new_board[fr][fc] = current_piece
    return new_board


def has_pieces(board, color):
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            if piece_color(board[r][c]) == color:
                return True
    return False


def count_pieces(board, color):
    count = 0
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            if piece_color(board[r][c]) == color:
                count += 1
    return count


def count_both_pieces(board):
    """Count both colors in one board traversal for serialized game state."""
    white = black = 0
    for row in board:
        for piece in row:
            color = piece_color(piece)
            if color == WHITE:
                white += 1
            elif color == BLACK:
                black += 1
    return white, black


def board_to_dict(board):
    return [board[r][c] for r in range(BOARD_SIZE) for c in range(BOARD_SIZE)]


def dict_to_board(d):
    return [[d[r * BOARD_SIZE + c] for c in range(BOARD_SIZE)] for r in range(BOARD_SIZE)]


class CheckersGame(BaseGame):
    def __init__(self, code, player1_id, player2_id=None, solo=False, difficulty=2):
        if solo and player2_id is None:
            player2_id = 0
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        self.board = initial_board()
        self.turn = WHITE
        self.phase = "playing"
        self.winner = None
        self.draw = False
        self.no_progress_plies = 0
        self.last_move = None
        # Draw detection. `_seen` counts how many times each position (board +
        # side to move) has occurred, used for the threefold-repetition rule.
        self._seen = {}
        self._record_position()

    @property
    def current_player(self):
        return self.player1_id if self.turn == WHITE else self.player2_id

    def player_color(self, uid):
        if uid == self.player1_id:
            return WHITE
        if uid == self.player2_id:
            return BLACK
        return None

    def switch_turn(self):
        self.turn = opponent(self.turn)

    def apply_first_roll(self, pnum):
        """Opening-roll wrapper: the roll winner moves first.

        The roll winner ALWAYS becomes WHITE (player1) and moves first; the
        loser becomes BLACK (player2). This holds in both multiplayer and solo.

        In solo the human is player1 and the bot player2. If the bot (player2)
        wins the roll we swap the two player slots so the human becomes BLACK
        (the loser) and the bot WHITE (the winner). The human's black pieces
        then sit at the bottom of the board (rendered by checkers.js via
        `flip = my_color === 2`) and the human moves second -- which is exactly
        the required behaviour. The bot-opening path is triggered because for
        the human `my_turn == (turn == my_color) == (WHITE == BLACK) == false`.
        """
        res = self.roll_for_first(pnum)
        if res and res.get("winner"):
            winner = res["winner"]
            # Winner always becomes WHITE (player1) and moves first; the loser
            # becomes BLACK (player2). In solo, if the bot (player2) wins, swap so
            # the human becomes BLACK (the loser) and the bot WHITE -- then the
            # human's black pieces sit at the bottom and the human moves second.
            if winner == 2:
                self.player1_id, self.player2_id = self.player2_id, self.player1_id
                # dice are keyed by player slot; re-key them so the human's die
                # stays attributed to the human after the slot swap.
                self.first_roll = {1: self.first_roll.get(2), 2: self.first_roll.get(1)}
            self.turn = WHITE
            self.phase = "playing"
            # Clear move cache since phase changed and we now need moves for the playing phase
            if hasattr(self, '_cached_moves'):
                del self._cached_moves
        return res

    def _position_key(self):
        # A position is the board configuration together with the side to move.
        return (tuple(board_to_dict(self.board)), self.turn)

    def _record_position(self):
        key = self._position_key()
        self._seen[key] = self._seen.get(key, 0) + 1
        return self._seen[key]

    def get_moves_for_color(self, color):
        return get_legal_moves(self.board, color)

    def make_move(self, move):
        sr, sc = move[0]
        moved_piece = self.board[sr][sc]
        captures = move[2] if len(move) > 2 else []
        self.board = apply_move(self.board, move)
        self.last_move = move
        # Invalidate cached moves since board changed
        if hasattr(self, '_cached_moves'):
            del self._cached_moves
        # Russian draughts endgame clock: reset when material changes (a
        # capture or promotion), otherwise count moves while both sides have
        # kings. Threshold depends on total material and is checked below.
        landed_piece = self.board[move[1][-1][0]][move[1][-1][1]]
        promoted = moved_piece in (WHITE, BLACK) and landed_piece in (WHITE_KING, BLACK_KING)
        if captures or promoted:
            self.no_progress_plies = 0
        else:
            self.no_progress_plies += 1
        self.switch_turn()
        occurrences = self._record_position()
        if not has_pieces(self.board, self.turn):
            self.winner = opponent(self.turn)
            self.phase = "finished"
            return True
        if not self.get_moves_for_color(self.turn):
            self.winner = opponent(self.turn)
            self.phase = "finished"
            return True
        # Draw: same position (board + side to move) occurred three times.
        if occurrences >= 3:
            self.winner = None
            self.draw = True
            self.phase = "finished"
            return True
        # Official Russian draughts limits: 5 / 30 / 60 moves in 2–3 / 4–5 /
        # 6–7 piece endings where both players have kings and material has not
        # changed. The counter advances once per move (ply).
        draw_limit = _endgame_draw_limit(self.board)
        if draw_limit is not None and self.no_progress_plies >= draw_limit:
            self.winner = None
            self.draw = True
            self.phase = "finished"
            return True
        return False

    def get_player_state(self, uid):
        """Get state before turn switch for immediate UI feedback after player move.
        
        This returns the state where it's still the player's perspective after their
        move but before we switch to the opponent's turn. Used to show the board
        correctly after a player move (before checking for win/lose).
        """
        color = self.player_color(uid)
        my_turn = self.phase != 'waiting' and self.turn == color
        # Use cached moves if available and still valid
        if not hasattr(self, '_cached_moves') or self._cached_turn != self.turn:
            self._cached_moves = self.get_moves_for_color(self.turn) if self.phase == "playing" else []
            self._cached_turn = self.turn
        moves = self._cached_moves if my_turn and self.phase == "playing" else []
        highlighted = set()
        valid_dests = {}
        for m in moves:
            sr, sc = m[0]
            highlighted.add((sr, sc))
            src_key = sr * BOARD_SIZE + sc
            dest_key = m[1][-1][0] * BOARD_SIZE + m[1][-1][1]
            valid_dests.setdefault(src_key, set()).add(dest_key)

        white_count, black_count = count_both_pieces(self.board)

        # roll_resolved is true when both dice are set and different (roll decided),
        # used by frontend to skip the dice popup on resume for playing games.
        roll_resolved = (self.first_roll.get(1) is not None and
                         self.first_roll.get(2) is not None and
                         self.first_roll[1] != self.first_roll[2])

        return {
            "code": self.code,
            "difficulty": self.difficulty,
            "phase": self.phase,
            "board": board_to_dict(self.board),
            "turn": self.turn,
            "my_color": color,
            "my_turn": my_turn,
            "you": uid,
            "solo": self.solo,
            "opponent_joined": not self.solo and self.player2_id is not None,
            "my_roll": self.first_roll.get(self.player_num(uid)),
            "opp_roll": (self.first_roll.get(3 - self.player_num(uid))
                         if (self.first_roll.get(1) is not None and self.first_roll.get(2) is not None)
                         else None),
            "roll_resolved": roll_resolved,
            "winner": self.winner,
            "draw": self.draw,
            "last_move": copy.deepcopy(self.last_move),
            "piece_counts": {
                "white": white_count,
                "black": black_count,
            },
            "highlighted_cells": list(highlighted),
            "valid_dests": {str(k): list(v) for k, v in valid_dests.items()},
        }

    def get_state(self, uid):
        color = self.player_color(uid)
        my_turn = self.phase != 'waiting' and self.turn == color
        # Only calculate moves for a viewer who can act. Opponent polling does
        # not need destinations and should not pay the move-generation cost.
        if my_turn and self.phase == "playing":
            if not hasattr(self, '_cached_moves') or self._cached_turn != self.turn:
                self._cached_moves = self.get_moves_for_color(self.turn)
                self._cached_turn = self.turn
            moves = self._cached_moves
        else:
            moves = []
        highlighted = set()
        valid_dests = {}
        for m in moves:
            sr, sc = m[0]
            highlighted.add((sr, sc))
            src_key = sr * BOARD_SIZE + sc
            dest_key = m[1][-1][0] * BOARD_SIZE + m[1][-1][1]
            valid_dests.setdefault(src_key, set()).add(dest_key)

        white_count, black_count = count_both_pieces(self.board)

        # roll_resolved is true when both dice are set and different (roll decided),
        # used by frontend to skip the dice popup on resume for playing games.
        roll_resolved = (self.first_roll.get(1) is not None and
                         self.first_roll.get(2) is not None and
                         self.first_roll[1] != self.first_roll[2])

        return {
            "code": self.code,
            "difficulty": self.difficulty,
            "phase": self.phase,
            "board": board_to_dict(self.board),
            "turn": self.turn,
            "my_color": color,
            "my_turn": my_turn,
            "you": uid,
            "solo": self.solo,
            "opponent_joined": not self.solo and self.player2_id is not None,
            "my_roll": self.first_roll.get(self.player_num(uid)),
            "opp_roll": (self.first_roll.get(3 - self.player_num(uid))
                         if (self.first_roll.get(1) is not None and self.first_roll.get(2) is not None)
                         else None),
            "roll_resolved": roll_resolved,
            "winner": self.winner,
            "draw": self.draw,
            "last_move": copy.deepcopy(self.last_move),
            "piece_counts": {
                "white": white_count,
                "black": black_count,
            },
            "highlighted_cells": list(highlighted),
            "valid_dests": {str(k): list(v) for k, v in valid_dests.items()},
        }

    def surrender(self, uid):
        color = self.player_color(uid)
        if color is None:
            return None
        self.winner = opponent(color)
        self.phase = "finished"
        return self.get_state(uid)

    def to_dict(self):
        return {
            "code": self.code,
            "player1_id": self.player1_id,
            "player2_id": self.player2_id,
            "solo": self.solo,
            "difficulty": self.difficulty,
            "board": board_to_dict(self.board),
            "turn": self.turn,
            "phase": self.phase,
            "winner": self.winner,
            "draw": self.draw,
            "no_progress_plies": self.no_progress_plies,
            "last_move": copy.deepcopy(self.last_move),
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "notification_events": list(getattr(self, 'notification_events', set()))[-500:],
            "notification_outbox": [dict(item) for item in getattr(self, 'notification_outbox', [])[:500]],
            "last_activity": dict(getattr(self, 'last_activity', {})),
            "last_message_sent": dict(getattr(self, 'last_message_sent', {})),
            "in_game_messages": list(getattr(self, 'in_game_messages', []))[-50:],
            "first_roll": self.first_roll_dict(),
            # Repetition history, so threefold-draw detection survives a
            # restart. Position key is (flattened_board, side_to_move).
            # Each square is a single digit (EMPTY and four piece ids), so a
            # 64-character string preserves the exact position while avoiding
            # a JSON integer and comma for every square.
            "seen": [["".join(map(str, k[0])), k[1], v] for k, v in self._seen.items()],
        }

    @staticmethod
    def from_dict(data):
        game = CheckersGame.__new__(CheckersGame)
        game._from_dict_common(data)
        game.board = dict_to_board(data["board"])
        game.turn = data["turn"]
        game.phase = data.get("phase", "playing")
        game.winner = data.get("winner")
        game.draw = data.get("draw", False)
        game.no_progress_plies = data.get("no_progress_plies", 0)
        raw_last_move = data.get("last_move")
        if isinstance(raw_last_move, (list, tuple)) and len(raw_last_move) >= 2:
            start = tuple(raw_last_move[0])
            path = [tuple(pos) for pos in raw_last_move[1]]
            captures = ([tuple(pos) for pos in raw_last_move[2]]
                        if len(raw_last_move) > 2 else None)
            game.last_move = (start, path, captures) if captures is not None else (start, path)
        else:
            game.last_move = None
        # Restore repetition history so threefold-draw detection survives a
        # restart. Stored as [[flattened_board, side_to_move, count], ...].
        seen_raw = data.get("seen")
        if seen_raw:
            game._seen = {
                ((tuple(int(square) for square in item[0]) if isinstance(item[0], str)
                  else tuple(item[0])), item[1]): item[2]
                for item in seen_raw
            }
        else:
            game._seen = {}
            game._record_position()
        return game
