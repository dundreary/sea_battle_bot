import random
import time
from checkers import (
    BOARD_SIZE, EMPTY, WHITE, BLACK, WHITE_KING, BLACK_KING,
    get_legal_moves, has_legal_moves, apply_move, has_pieces,
    piece_color, is_king, opponent,
)


def _build_evaluation_table():
    """Precompute each piece's signed positional value for both viewpoints."""
    table = {}
    mid = (BOARD_SIZE - 1) / 2.0
    for color in (WHITE, BLACK):
        by_piece = {}
        for piece in (WHITE, BLACK, WHITE_KING, BLACK_KING):
            pc = piece_color(piece)
            king = is_king(piece)
            cells = []
            for r in range(BOARD_SIZE):
                row = []
                for c in range(BOARD_SIZE):
                    val = 200 if king else 100
                    if not king:
                        adv = (BOARD_SIZE - 1 - r) if pc == WHITE else r
                        val += adv * 4
                    val -= int(abs(r - mid) + abs(c - mid))
                    if not king and ((pc == WHITE and r == BOARD_SIZE - 1) or
                                     (pc == BLACK and r == 0)):
                        val += 12
                    row.append(val if pc == color else -val)
                cells.append(tuple(row))
            by_piece[piece] = tuple(cells)
        table[color] = by_piece
    return table


_EVALUATION_TABLE = _build_evaluation_table()


def evaluate_board(board, color):
    """Static evaluation from `color`'s point of view.

    Combines material (kings are strong in Russian draughts), advancement
    toward promotion, central control and back-row defence (keeping your
    home-row men denies the opponent promotions). The old evaluator only
    counted material and a tiny advancement bonus, which made the bot easy to
    outplay in closed positions. The function stays a single cheap board scan
    so the deeper alpha-beta search below is not slowed down.
    """
    score = 0
    values = _EVALUATION_TABLE[color]
    for r, row in enumerate(board):
        for c, piece in enumerate(row):
            if piece != EMPTY:
                score += values[piece][r][c]
    return score


def _move_key(board, move):
    """Ordering key (higher = search first). Prefer captures, promotions and
    advancement so alpha-beta prunes more effectively without simulating."""
    captured = move[2] if len(move) > 2 and move[2] else []
    cap = len(captured)
    end = move[1][-1]
    r, c = end
    piece = board[move[0][0]][move[0][1]]
    promote = 0
    if piece == WHITE and r == 0:
        promote = 50
    elif piece == BLACK and r == BOARD_SIZE - 1:
        promote = 50
    adv = (BOARD_SIZE - 1 - r) if piece_color(piece) == WHITE else r
    return cap * 1000 + promote + adv


def alpha_beta(board, depth, alpha, beta, maximizing, ai_color, deadline, transposition=None):
    if time.monotonic() > deadline:
        # Hard stop: the search has blown the time budget. Raising lets the
        # iterative-deepening loop in get_ai_move fall back to the last fully
        # searched depth instead of blocking the (single-threaded) server.
        raise _Timeout()
    current_color = ai_color if maximizing else opponent(ai_color)
    key = (tuple(tuple(row) for row in board), current_color)
    alpha_original, beta_original = alpha, beta
    cached = transposition.get(key) if transposition is not None else None
    if cached and cached[0] >= depth:
        _, value, bound, best_move = cached
        if bound == 'exact':
            return value, best_move
        if bound == 'lower':
            alpha = max(alpha, value)
        else:
            beta = min(beta, value)
        if beta <= alpha:
            return value, best_move
    if depth == 0:
        # Preserve horizon terminal detection while avoiding construction of
        # every capture path/simple move at thousands of search leaves.
        if not has_legal_moves(board, current_color):
            value = float("-inf") if maximizing else float("inf")
            if transposition is not None:
                transposition[key] = (depth, value, 'exact', None)
            return value, None
        value = evaluate_board(board, ai_color)
        if transposition is not None:
            transposition[key] = (depth, value, 'exact', None)
        return value, None

    moves = get_legal_moves(board, current_color)
    # A side with no pieces or no legal moves has lost the game.
    if not moves:
        value = float("-inf") if maximizing else float("inf")
        if transposition is not None:
            transposition[key] = (depth, value, 'exact', None)
        return value, None

    moves.sort(key=lambda m: _move_key(board, m), reverse=True)
    if cached and cached[3] is not None:
        moves.sort(key=lambda move: move == cached[3], reverse=True)
    if maximizing:
        max_eval = float("-inf")
        best_move = moves[0]
        for move in moves:
            new_board = apply_move(board, move)
            eval_score, _ = alpha_beta(new_board, depth - 1, alpha, beta, False, ai_color, deadline, transposition)
            if eval_score > max_eval:
                max_eval = eval_score
                best_move = move
            alpha = max(alpha, eval_score)
            if beta <= alpha:
                break
        value = max_eval
    else:
        min_eval = float("inf")
        best_move = moves[0]
        for move in moves:
            new_board = apply_move(board, move)
            eval_score, _ = alpha_beta(new_board, depth - 1, alpha, beta, True, ai_color, deadline, transposition)
            if eval_score < min_eval:
                min_eval = eval_score
                best_move = move
            beta = min(beta, eval_score)
            if beta <= alpha:
                break
        value = min_eval
    if transposition is not None:
        bound = ('upper' if value <= alpha_original else
                 'lower' if value >= beta_original else 'exact')
        transposition[key] = (depth, value, bound, best_move)
    return value, best_move


class _Timeout(Exception):
    pass


def get_ai_move(board, color, difficulty=3, time_budget=1.5):
    moves = get_legal_moves(board, color)
    if not moves:
        return None
    if len(moves) == 1:
        return moves[0]

    # Do not lose a one-move terminal win when the iterative search times out
    # before completing depth 1. This scan is bounded by the legal moves and
    # makes the timeout fallback tactically sound for immediate wins.
    enemy = opponent(color)
    for move in moves:
        child = apply_move(board, move)
        if not has_pieces(child, enemy) or not get_legal_moves(child, enemy):
            return move

    if difficulty <= 1:
        return random.choice(moves)

    max_depth = min(difficulty, 14)
    best = moves[0]
    deadline = time.monotonic() + time_budget
    transposition = {}
    # Iterative deepening: keep the result of the last fully searched depth.
    # The deadline raises _Timeout mid-search so a single AI move can never
    # block the server noticeably longer than time_budget.
    try:
        for depth in range(1, max_depth + 1):
            _, move = alpha_beta(board, depth, float("-inf"), float("inf"), True, color, deadline, transposition)
            if move:
                best = move
    except _Timeout:
        pass
    return best
