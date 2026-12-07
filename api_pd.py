"""Handlers for pd (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import api as _api
from game import DEFAULT_DIFFICULTY
from poker_dice import PokerDiceGame as PDGame
from registry import STATE_LOCK as _state_lock


def _handle_pd_new_solo(data, uid, code):
    return _api._with_uid(uid, lambda: _do_pd_new_solo(data, uid))


def _do_pd_new_solo(data, uid):
    # Unlike checkers/backgammon, poker dice accepts any int() difficulty here;
    # handle_api has already limited it to 1..5.
    difficulty = int(data.get('difficulty', DEFAULT_DIFFICULTY))
    return _api._new_solo_game(
        PDGame, _api.pd_games, _api.pd_player_games, uid, difficulty,
        state_fn=lambda g, u: g.get_state(1), bot_as_player2=True)


def _handle_pd_new_multi(data, uid, code):
    return _api._with_uid(uid, lambda: _do_pd_new_multi(data, uid))


def _do_pd_new_multi(data, uid):
    return _api._new_multi_game(
        PDGame, _api.pd_games, _api.pd_player_games, uid, state_fn=lambda g, u: g.get_state(1))


def _handle_pd_join(data, uid, code):
    return _api._join_game(
        _api.pd_games, _api.pd_player_games, code, uid,
        "🎲 Друг подключился! Бросьте кубик — кто больше, тот ходит первым.", "roll",
        lambda g, u: g.get_state(g.player_num(u)),
        start_roll=True,
    )


def _handle_pd_roll_first(data, uid, code):
    return _api._roll_first_game(
        _api.pd_games, code, uid,
        state_fn=lambda g, u: g.get_state(g.player_num(u)),
        first_uid_fn=lambda g: g.player1_id if g.turn == 1 else g.player2_id,
        notify_text="🎲 Ваш ход в игре «Покер в кости».",
        needs_bot_turn_fn=lambda g: bool(g.solo and g.phase == "playing" and g.turn == 2),
    )


def _handle_pd_reroll_first(data, uid, code):
    return _api._reroll_first_game(
        _api.pd_games, code, uid,
        state_fn=lambda g, u: g.get_state(g.player_num(u)),
        first_uid_fn=lambda g: g.player1_id if g.turn == 1 else g.player2_id,
        notify_text="🎲 Ваш ход в игре «Покер в кости».",
        needs_bot_turn_fn=lambda g: bool(g.solo and g.phase == "playing" and g.turn == 2),
    )


def _handle_pd_roll(data, uid, code):
    game, err = _api._get_game(_api.pd_games, code, uid)
    if err:
        return err
    expected_rolls = data.get('expected_rolls_left')
    if expected_rolls is not None:
        pnum = game.player_num(uid)
        current_rolls = game.players[pnum]['rolls'] if pnum in game.players else None
        if type(expected_rolls) is not int or expected_rolls != current_rolls:
            return {"ok": False, "error": "stale_roll",
                    "state": game.get_state(pnum) if pnum in game.players else None}
    keep = data.get("keep", [])
    if (not isinstance(keep, list)
            or any(type(index) is not int or index not in range(5) for index in keep)
            or len(set(keep)) != len(keep)):
        return {"error": "invalid_keep"}
    st = game.roll(uid, keep)
    if st is None:
        return {"error": "invalid_roll"}
    _api._mark_active(game, uid)
    _api.save()
    return {"ok": True, "state": st}


def _handle_pd_score(data, uid, code):
    game, err = _api._get_game(_api.pd_games, code, uid)
    if err:
        return err
    category = data.get("category", "")
    st = game.score(uid, category)
    if st is None:
        return {"error": "invalid_score"}
    _api._mark_active(game, uid)
    if game.phase == 'finished':
        _api._record_match_stats("poker_dice", game)
        pending = _api._notify_opponent(game, uid, "🎲 Игра «Покер в кости» окончена.", "finished", force=True)
    elif game.player_num(uid) != game.turn:
        # In solo, turn==2 here means the bot is up next but hasn't played
        # yet (bot_turn() runs as a separate follow-up request), so there is
        # no opponent to notify yet.
        if not game.solo:
            pending = _api._notify_opponent(game, uid, "🎲 Ваш ход в игре «Покер в кости».", f"score:{uid}:{category}")
        else:
            pending = []
    else:
        pending = []
    _api.save()
    return {"ok": True, "state": st}, pending


def _handle_pd_bot_turn(data, uid, code):
    """Run the AI's poker-dice turn as its own step, separate from the
    request that confirmed the human player's score. Lets the client show
    the player's own result immediately, then fetch the (possibly slow,
    especially at Expert difficulty) AI turn right after.

    The AI computation runs on a private working copy of the bot's turn
    state (see PokerDiceGame.compute_bot_play) WITHOUT holding the global
    state lock, for the same reason as the checkers bot turn above.
    """
    with _state_lock:
        game, err = _api._get_game(_api.pd_games, code, uid)
        if err:
            return err
        if game.player_num(uid) != 1:
            return {"error": "not_in_game"}
        can_play = game.solo and game.phase == 'playing' and game.turn == 2
        if can_play and getattr(game, '_pd_bot_turn_inflight', False):
            return {"ok": True, "state": game.get_state(1), "bot_pending": True}
        if can_play:
            game._pd_bot_turn_inflight = True

    try:
        plan = game.prepare_bot_play() if can_play else None
        if plan is not None:
            plan = game.compute_bot_play(plan)

        with _state_lock:
            current = _api.pd_games.get(code)
            if current is None:
                return {"ok": True, "state": None}
            # Re-validate: nothing else can touch a solo game's bot turn, but the
            # game could have been surrendered/evicted while we were computing.
            finished_now = False
            if can_play and current.solo and current.phase == 'playing' and current.turn == 2:
                was_finished = current.phase == 'finished'
                if plan is not None:
                    current.commit_bot_play(plan)
                else:
                    current._advance_turn(2)
                finished_now = not was_finished and current.phase == 'finished'
            st = current.get_state(1)
            _api._mark_active(current, uid)
            if finished_now:
                _api._record_match_stats("poker_dice", current)
            _api.save()
            return {"ok": True, "state": st}
    finally:
        with _state_lock:
            if 'game' in locals() and _api.pd_games.get(code) is game:
                game._pd_bot_turn_inflight = False


def _handle_pd_bot_score(data, uid, code):
    # Preserve the legacy endpoint, but generate and score the bot's dice on
    # the server: a client-supplied history cannot prove how dice were rolled.
    return _handle_pd_bot_turn({}, uid, code)


def _handle_pd_surrender(data, uid, code):
    return _api._surrender_game(
        _api.pd_games, _api.pd_player_games, code, uid,
        "🎲 Друг сдался в игре «Покер в кости».", "surrender", "poker_dice",
        state_fn=lambda g, u: g.get_state(g.player_num(u)) if g.player_num(u) is not None else None,
    )


def _handle_pd_state(data, uid, code):
    return _api._state_game(
        _api.pd_games, code, uid,
        lambda g, u: g.get_state(g.player_num(u)) if g.player_num(u) is not None else None,
    )
