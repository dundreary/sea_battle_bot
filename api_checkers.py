"""Handlers for checkers (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import api as _api
from checkers import CheckersGame
from checkers import get_legal_moves
from checkers import has_pieces
from checkers import opponent
from checkers_ai import get_ai_move
from registry import STATE_LOCK as _state_lock


def _handle_checkers_new_solo(data, uid, code):
    return _api._with_uid(uid, lambda: _do_checkers_new_solo(data, uid))


def _do_checkers_new_solo(data, uid):
    difficulty, err = _api._parse_difficulty(data)
    if err:
        return err
    return _api._new_solo_game(
        CheckersGame, _api.checkers_games, _api.checkers_player_games, uid, difficulty,
        state_fn=lambda g, u: g.get_state(u))


def _handle_checkers_new_multi(data, uid, code):
    return _api._with_uid(uid, lambda: _do_checkers_new_multi(data, uid))


def _do_checkers_new_multi(data, uid):
    return _api._new_multi_game(
        CheckersGame, _api.checkers_games, _api.checkers_player_games, uid,
        state_fn=lambda g, u: g.get_state(u))


def _handle_checkers_join(data, uid, code):
    return _api._join_game(
        _api.checkers_games, _api.checkers_player_games, code, uid,
        "♟ Друг подключился! Бросьте кубик — кто больше, тот ходит первым.", "roll",
        lambda g, u: g.get_state(u),
        start_roll=True,
    )


def _handle_checkers_roll_first(data, uid, code):
    return _api._roll_first_game(
        _api.checkers_games, code, uid,
        state_fn=lambda g, u: g.get_state(u),
        first_uid_fn=lambda g: g.current_player,
        notify_text="♟ Ваш ход в Шашках.",
        needs_bot_turn_fn=_api._checkers_bot_to_move,
    )


def _handle_checkers_reroll_first(data, uid, code):
    return _api._reroll_first_game(
        _api.checkers_games, code, uid,
        state_fn=lambda g, u: g.get_state(u),
        first_uid_fn=lambda g: g.current_player,
        notify_text="♟ Ваш ход в Шашках.",
        needs_bot_turn_fn=_api._checkers_bot_to_move,
    )


def _handle_checkers_state(data, uid, code):
    return _api._state_game(_api.checkers_games, code, uid, lambda g, u: g.get_state(u))


def _checkers_ai_difficulty(game):
    """Map the player's chosen difficulty to the AI search depth.

    Easy plays random (very beatable), Medium searches shallow, Hard searches
    deep with iterative deepening bounded by the time budget. Expert (4) goes
    deeper still; the effective depth is also capped by the time budget.
    """
    return {1: 1, 2: 4, 3: 9, 4: 12}.get(game.difficulty, 4)


def _handle_checkers_move(data, uid, code):
    game, err = _api._get_game(_api.checkers_games, code, uid)
    if err:
        return err
    if game.phase != "playing":
        return {"error": "not_playing"}

    color = game.player_color(uid)
    if color is None or game.turn != color:
        return {"error": "not_your_turn"}

    start_r = data.get("start_r")
    start_c = data.get("start_c")
    end_r = data.get("end_r")
    end_c = data.get("end_c")
    if None in (start_r, start_c, end_r, end_c):
        return {"error": "missing_coords"}

    moves = get_legal_moves(game.board, color)
    if not moves:
        opp_color = opponent(color)
        if not has_pieces(game.board, opp_color):
            game.winner = None
            game.draw = True
        else:
            game.winner = opp_color
        game.phase = "finished"
        _api._record_match_stats("checkers", game)
        state = game.get_state(uid)
        _api._mark_active(game, uid)
        pending = _api._notify_opponent(game, uid, "♟ Игра в Шашки окончена.", "finished", force=True)
        _api.flush()
        return {"ok": True, "state": state, "finished": True}, pending

    winning_move = None
    start = (start_r, start_c)
    end = (end_r, end_c)
    # If the client supplies the full landing path, prefer an exact match so
    # that with free capture choice the intended sequence is played (two legal
    # captures can share the same start/end but differ in between).
    client_path = data.get("path") or None
    if client_path:
        client_path = [tuple(p) for p in client_path]
        if client_path and tuple(client_path[0]) == start:
            client_path = client_path[1:]
    for m in moves:
        if m[0] != start or m[1][-1] != end:
            continue
        if client_path is not None:
            if m[1] == client_path:
                winning_move = m
                break
        else:
            winning_move = m
            break

    if not winning_move:
        return {"error": "illegal_move"}

    finished = game.make_move(winning_move)

    # Both response fields describe the same post-move board: the client uses
    # player_state for immediate feedback and state for the normal refresh.
    # Build it once; when finished, player_state remains None so the client
    # doesn't render the intermediate board before showing the result.
    state = game.get_state(uid)
    player_state = state if not finished else None

    if finished:
        _api._record_match_stats("checkers", game)
    _api._mark_active(game, uid)
    if finished:
        pending = _api._notify_opponent(game, uid, "♟ Игра в Шашки окончена.", "finished", force=True)
    elif not game.solo and game.current_player != uid:
        pending = _api._notify_opponent(game, uid, "♟ Ваш ход в Шашках.", f"move:{game.last_move}")
    else:
        pending = []
    _api.flush() if finished else _api.save()
    return ({
        "ok": True,
        "state": state,
        "player_state": player_state,
        "finished": finished,
        # bot_move is no longer computed synchronously here; kept as None for
        # API-shape compatibility with older clients. New clients see
        # needs_bot_turn and call /api/checkers_bot_turn right after this.
        "bot_move": None,
        "needs_bot_turn": bool(not finished and _api._checkers_bot_to_move(game)),
    }, pending)


def _handle_checkers_bot_turn(data, uid, code):
    """Run the AI's checkers move as its own step, separate from the request
    that confirmed the human player's move. Lets the client render the
    player's own move immediately, then fetch the AI's move right after.

    The AI search itself (up to a few seconds at Hard/Expert) runs WITHOUT
    holding the global state lock: get_ai_move() only reads the plain board
    list it's given and never touches any shared game dict, so it's safe to
    run unlocked. The lock is only held for the cheap read-validate step
    (where a defensive copy of the board is taken) and the cheap commit step
    afterwards, so a slow bot move here no longer freezes every other game on
    the server for its whole duration -- see UNLOCKED_NOTIFY_PATHS below.
    """
    with _state_lock:
        game, err = _api._get_game(_api.checkers_games, code, uid)
        if err:
            return err
        if game.phase != "playing":
            return {"ok": True, "state": game.get_state(uid), "finished": game.phase == "finished", "bot_move": None}
        color = game.player_color(uid)
        if color is None or not game.solo:
            return {"ok": True, "state": game.get_state(uid), "finished": False, "bot_move": None}
        # In solo the bot is the other participant; work out its actual colour.
        # After the opening roll the winner is always WHITE, so the bot may be
        # WHITE (it won) or BLACK (the human won). The bot only plays when it's
        # the bot's turn, i.e. when `turn` matches the bot's colour.
        # Slot identities may swap when the bot wins the opening roll.
        bot_color = game.player_color(0)
        if bot_color is None:
            return {"ok": True, "state": game.get_state(uid), "finished": False, "bot_move": None}
        if game.turn != bot_color:
            return {"ok": True, "state": game.get_state(uid), "finished": False, "bot_move": None}
        # Defensive copy: cheap for an 8x8 board, and guarantees the search
        # below never sees a board mutated by a concurrent request on this
        # same game while it's running unlocked.
        board_snapshot = [row[:] for row in game.board]
        ai_diff = _checkers_ai_difficulty(game)
        tb = 3.0 if game.difficulty >= 4 else 1.5

    # The expensive part: no lock held, and get_ai_move() touches nothing but
    # the board_snapshot passed in.
    ai_mv = get_ai_move(board_snapshot, bot_color, difficulty=ai_diff, time_budget=tb)

    with _state_lock:
        # Re-fetch: the game may have been surrendered/evicted by the other
        # side while the AI was thinking.
        game = _api.checkers_games.get(code)
        if not game or game.phase != "playing" or game.player_color(uid) is None or game.turn != opponent(game.player_color(uid)):
            state = game.get_state(uid) if game else None
            return {"ok": True, "state": state, "finished": bool(game and game.phase == "finished"), "bot_move": None}

        finished = False
        bot_result = None
        if ai_mv:
            finished = game.make_move(ai_mv)
            ai_captures = ai_mv[2] if len(ai_mv) > 2 else []
            bot_result = {
                "move": {
                    "start": list(ai_mv[0]),
                    "end": list(ai_mv[1][-1]),
                    "path": [list(s) for s in ai_mv[1]],
                    "captures": [list(c) for c in ai_captures],
                }
            }

        if finished:
            _api._record_match_stats("checkers", game)
        _api._mark_active(game, uid)
        if finished:
            pending = _api._notify_opponent(game, uid, "♟ Игра в Шашки окончена.", "finished", force=True)
        else:
            pending = []
        _api.save()
        return ({
            "ok": True,
            "state": game.get_state(uid),
            "finished": finished,
            "bot_move": bot_result,
        }, pending)


def _handle_checkers_surrender(data, uid, code):
    game, err = _api._get_game(_api.checkers_games, code, uid)
    if err:
        return err
    cancelled = _api._cancel_waiting_game(data, game, code, uid, _api.checkers_games, _api.checkers_player_games)
    if cancelled is not None:
        return cancelled
    if not game.solo and game.player2_id is None:
        return {"error": "opponent_not_joined"}
    return _api._surrender_game(
        _api.checkers_games, _api.checkers_player_games, code, uid,
        "♟ Друг сдался в Шашках.", "surrender", "checkers",
    )


def _handle_checkers_hint(data, uid, code):
    """Compute a hint move for the current player. The AI search runs
    without holding the global state lock -- see _handle_checkers_bot_turn
    for why this is safe. Read-only, so there's no commit/re-validation step.
    """
    with _state_lock:
        game, err = _api._get_game(_api.checkers_games, code, uid)
        if err:
            return err
        if game.phase != "playing":
            return {"error": "not_playing"}
        color = game.player_color(uid)
        if color is None or game.turn != color:
            return {"error": "not_your_turn"}
        board_snapshot = [row[:] for row in game.board]
        ai_diff = _checkers_ai_difficulty(game)
        tb = 3.0 if game.difficulty >= 4 else 1.5

    move = get_ai_move(board_snapshot, color, difficulty=ai_diff, time_budget=tb)
    if not move:
        return {"error": "no_move"}
    return {"ok": True, "hint": {"start": list(move[0]), "end": list(move[1][-1]),
                                  "path": [list(pos) for pos in move[1]]}}
