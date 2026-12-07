"""Handlers for bg (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import api as _api
from backgammon import BackgammonGame as BGGame
from registry import STATE_LOCK as _state_lock


def _handle_bg_new_solo(data, uid, code):
    return _api._with_uid(uid, lambda: _do_bg_new_solo(data, uid))


def _do_bg_new_solo(data, uid):
    difficulty, err = _api._parse_difficulty(data)
    if err:
        return err
    variant = data.get("variant", "short")
    return _api._new_solo_game(
        BGGame, _api.bg_games, _api.bg_player_games, uid, difficulty,
        state_fn=lambda g, u: g.get_state(u), bot_as_player2=True, variant=variant)


def _handle_bg_new_multi(data, uid, code):
    return _api._with_uid(uid, lambda: _do_bg_new_multi(data, uid))


def _do_bg_new_multi(data, uid):
    variant = data.get("variant", "short")
    return _api._new_multi_game(
        BGGame, _api.bg_games, _api.bg_player_games, uid,
        state_fn=lambda g, u: g.get_state(u), variant=variant)


def _handle_bg_join(data, uid, code):
    return _api._join_game(
        _api.bg_games, _api.bg_player_games, code, uid,
        "🎲 Друг подключился! Бросьте кубик — кто больше, тот ходит первым.", "roll",
        lambda g, u: g.get_state(u),
        start_roll=True,
    )


def _handle_bg_roll_first(data, uid, code):
    return _api._roll_first_game(
        _api.bg_games, code, uid,
        state_fn=lambda g, u: g.get_state(u),
        first_uid_fn=lambda g: g.current_player,
        notify_text="🎲 Ваш ход в Нардах.",
    )


def _handle_bg_reroll_first(data, uid, code):
    return _api._reroll_first_game(
        _api.bg_games, code, uid,
        state_fn=lambda g, u: g.get_state(u),
        first_uid_fn=lambda g: g.current_player,
        notify_text="🎲 Ваш ход в Нардах.",
    )


def _handle_bg_undo_first_roll(data, uid, code):
    game, err = _api._get_game(_api.bg_games, code, uid)
    if err:
        return err
    if game.player_color(uid) is None:
        return {"error": "not_in_game"}
    state = game.undo_first_roll(uid)
    if state is None:
        return {"error": "cannot_undo_first_roll"}
    _api._mark_active(game, uid)
    _api.save()
    pending = _api._notify_opponent(
        game, uid, "🎲 Соперник отменил первый бросок.", "bg_undo_first_roll")
    return {"ok": True, "state": state}, pending


def _handle_bg_undo_move(data, uid, code):
    game, err = _api._get_game(_api.bg_games, code, uid)
    if err:
        return err
    if game.player_color(uid) is None:
        return {"error": "not_in_game"}
    state = game.undo_move(uid)
    if state is None:
        return {"error": "cannot_undo_move"}
    _api._mark_active(game, uid)
    _api.save()
    return {"ok": True, "state": state}


def _handle_bg_rematch(data, uid, code):
    """Replay on the same code with the same opponent.

    Solo restarts at once. In a game with a friend both players must opt in;
    the first vote is recorded and the opponent is told.
    """
    game, err = _api._get_game(_api.bg_games, code, uid)
    if err:
        return err
    if game.phase != "finished":
        return {"ok": False, "error": "not_finished"}
    restarted = game.request_rematch(uid)
    if restarted is None:
        return {"error": "invalid_rematch"}
    _api._mark_active(game, uid)
    if game.solo:
        pending = []
    elif restarted:
        pending = _api._notify_opponent(
            game, uid, "🎲 Реванш в Нардах начался! Бросьте кубик.", "bg_rematch_start", force=True)
    else:
        pending = _api._notify_opponent(
            game, uid, "🎲 Соперник хочет реванш в Нардах!", "bg_rematch", force=True)
    _api.save()
    return {"ok": True, "restarted": bool(restarted), "state": game.get_state(uid)}, pending


def _handle_bg_state(data, uid, code):
    result = _api._state_game(_api.bg_games, code, uid, lambda g, u: g.get_state(u))
    if isinstance(result, dict) and result.get("ok"):
        game = _api.bg_games.get(code)
        result["state"]["voice"] = _api._pop_voice_messages(game, uid) if game is not None else []
    return result


def _handle_bg_roll(data, uid, code):
    game, err = _api._get_game(_api.bg_games, code, uid)
    if err:
        return err
    st = game.roll(uid)
    if st is None:
        return {"error": "invalid_roll"}
    _api._mark_active(game, uid)
    _api.save()
    return {"ok": True, "state": st}


def _handle_bg_move(data, uid, code):
    game, err = _api._get_game(_api.bg_games, code, uid)
    if err:
        return err
    from_idx = data.get("from")
    to_idx = data.get("to")
    if from_idx is None and to_idx is None:
        st = game.get_state(uid) if game else None
        if st:
            _api._mark_active(game, uid)
        return {"ok": True, "state": st}
    if from_idx == -1 and to_idx == -1:
        st = game.pass_turn(uid)
        if st is None:
            return {"error": "invalid_pass"}
    else:
        st = game.move(uid, from_idx, to_idx if to_idx is not None else -1)
        if st is None:
            return {"error": "invalid_move"}
    _api._mark_active(game, uid)
    # In solo, the bot's turn (turn == -1 / BLACK) is now a separate
    # follow-up step (see _handle_bg_bot_turn) rather than something computed
    # synchronously here. needs_bot_turn tells the client explicitly whether
    # to call it, instead of the client guessing from the dice array.
    needs_bot_turn = bool(game.solo and game.phase == 'playing' and game.turn == -1)
    if game.phase == 'finished':
        _api._record_match_stats("backgammon", game)
        pending = _api._notify_opponent(game, uid, "🎲 Игра в Нарды окончена.", "finished", force=True)
    elif not game.solo and game.turn != (1 if uid == game.player1_id else -1):
        pending = _api._notify_opponent(
            game, uid, "🎲 Ваш ход в Нардах.", f"move:{uid}:{game.visual_seq}")
    else:
        pending = []
    _api.save()
    return {"ok": True, "state": st, "needs_bot_turn": needs_bot_turn}, pending


def _handle_bg_bot_turn(data, uid, code):
    """Run the AI's backgammon turn as its own step, separate from the
    request that confirmed the human player's move.

    The Expert search can take a couple of seconds, so it runs on a private
    copy of the game WITHOUT the global state lock (same pattern as the
    checkers and poker-dice bots); the lock is only held to roll the dice and
    to commit the chosen moves.
    """
    with _state_lock:
        game, err = _api._get_game(_api.bg_games, code, uid)
        if err:
            return err
        if game.player_color(uid) != 1:
            return {"error": "not_in_game"}
        can_play = game.solo and game.phase == 'playing' and game.turn == -1
        if can_play and getattr(game, '_bg_bot_turn_inflight', False):
            return {"ok": True, "state": game.get_state(uid), "bot_pending": True}
        working = None
        if can_play:
            game._bg_bot_turn_inflight = True
            game.bot_prepare()
            working = BGGame.from_dict(game.to_dict())
            token = (game.visual_seq, game.used_dice, tuple(game.dice))

    try:
        plan = working.bot_plan() if working is not None else None

        with _state_lock:
            current = _api.bg_games.get(code)
            if current is None:
                return {"ok": True, "state": None}
            was_finished = current.phase == 'finished'
            if (working is not None and current is game and current.solo
                    and current.phase == 'playing' and current.turn == -1
                    and token == (current.visual_seq, current.used_dice, tuple(current.dice))):
                current.bot_commit(plan or [])
                for _ in range(6):
                    if current.used_dice >= len(current.dice):
                        break
                    # Rare re-plan under STATE_LOCK: use the fast scorer, never
                    # the multi-second Expert search, so other games keep moving.
                    more = current.bot_plan(search=False)
                    if not more:
                        break
                    before = current.used_dice
                    current.bot_commit(more)
                    if current.used_dice == before:
                        break
                current.bot_finish_turn()
            st = current.get_state(uid)
            _api._mark_active(current, uid)
            # Record the result only on the transition into 'finished';
            # repeated calls on a finished game must not count it again.
            if current.phase == 'finished' and not was_finished:
                _api._record_match_stats("backgammon", current)
            _api.save()
            return {"ok": True, "state": st}
    finally:
        with _state_lock:
            if 'game' in locals() and _api.bg_games.get(code) is game:
                game._bg_bot_turn_inflight = False


def _handle_bg_surrender(data, uid, code):
    game, err = _api._get_game(_api.bg_games, code, uid)
    if err:
        return err
    cancelled = _api._cancel_waiting_game(data, game, code, uid, _api.bg_games, _api.bg_player_games)
    if cancelled is not None:
        return cancelled
    return _api._surrender_game(
        _api.bg_games, _api.bg_player_games, code, uid,
        "🎲 Друг сдался в Нардах.", "surrender", "backgammon",
    )
