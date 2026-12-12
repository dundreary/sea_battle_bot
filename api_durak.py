"""Handlers for durak (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import time

import api as _api
from durak import DurakGame
from durak import PHASE_FINISHED
from durak import PHASE_WAITING
from durak import MAX_PLAYERS
from game import DEFAULT_DIFFICULTY


def _get_durak_game(code, uid):
    """Look up a Durak game and verify the caller is one of its players.

    ``_get_game`` only checks that the code exists; for Durak every mutating
    route must also reject outsiders.
    """
    game = _api.durak_games.get(code)
    if game is None:
        return None, None, {"error": "not_found"}
    pnum = game._member(uid)
    if pnum is None:
        return None, None, {"error": "not_in_game"}
    return game, pnum, None


def _check_durak_revision(data, game):
    revision = data.get("revision")
    if type(revision) is not int or revision != game.revision:
        return {"error": "stale_revision"}
    return None


def _parse_bots(data, low, high, default):
    """Number of bot seats asked for; out-of-range values are clamped."""
    bots = data.get("bots", default)
    if type(bots) is not int:
        return default
    return max(low, min(high, bots))


# A player whose client has not polled for this long hands bot driving over.
BOT_DRIVER_IDLE = 10.0


def _is_bot_driver(game, pnum, now=None):
    """Exactly one client asks for bot moves (AGENTS.md: one bot request at a
    time). It is the creator's; the friend takes over while the creator's
    client has not been seen for ``BOT_DRIVER_IDLE`` seconds."""
    if game.solo:
        return pnum == 1
    now = time.time() if now is None else now
    seen = getattr(game, "last_activity", {}) or {}
    p1_seen = seen.get(str(game.player1_id), 0)
    p1_idle = now - p1_seen > BOT_DRIVER_IDLE
    return pnum == (2 if p1_idle else 1)


def _durak_state(game, pnum):
    state = game.get_state(pnum)
    state["needs_bot_turn"] = bool(
        game.has_bots and state.get("needs_bot_turn") and _is_bot_driver(game, pnum))
    return state


def _durak_result(game, pnum, extra=None):
    state = _durak_state(game, pnum)
    result = {
        "ok": True,
        "state": state,
        "needs_bot_turn": state["needs_bot_turn"],
    }
    if extra:
        result.update(extra)
    return result


def _durak_after_action(game, uid, code, pnum):
    """Shared finish/evict/notify/save tail for every Durak mutation."""
    pending = []
    if game.phase == PHASE_FINISHED:
        if not getattr(game, "_durak_stats_recorded", False):
            _api._record_match_stats("durak", game)
            game._durak_stats_recorded = True
        pending = _api._notify_opponent(
            game, uid, "🃏 Игра в Дураке окончена.", "durak_finished", force=True)
    elif not game.solo and game.is_action_player(3 - pnum):
        pending = _api._notify_opponent(
            game, uid, "🃏 Ваш ход в Дураке.", f"durak_turn:{game.revision}")
    _api._mark_active(game, uid)
    _api.save()
    return pending


def _handle_durak_new_solo(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    all_codes = [_api.durak_games, _api.games, _api.pd_games, _api.checkers_games, _api.bg_games]
    c = _api.generate_unique_code(DurakGame.generate_code, all_codes)
    try:
        difficulty = int(data.get("difficulty", DEFAULT_DIFFICULTY))
    except (TypeError, ValueError, OverflowError):
        difficulty = DEFAULT_DIFFICULTY
    rng = _api._durak_rng_factory() if _api._durak_rng_factory else None
    bots = _parse_bots(data, 1, MAX_PLAYERS - 1, 1)
    game = DurakGame(c, uid, solo=True, difficulty=difficulty, rng=rng, bots=bots)
    game.start(uid)
    state = game.get_state(1)
    result = _api._register_new_game(_api.durak_games, _api.durak_player_games, game, state)
    result["needs_bot_turn"] = bool(state.get("needs_bot_turn"))
    return result


def _handle_durak_new_multi(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    all_codes = [_api.durak_games, _api.games, _api.pd_games, _api.checkers_games, _api.bg_games]
    c = _api.generate_unique_code(DurakGame.generate_code, all_codes)
    rng = _api._durak_rng_factory() if _api._durak_rng_factory else None
    try:
        difficulty = int(data.get("difficulty", DEFAULT_DIFFICULTY))
    except (TypeError, ValueError, OverflowError):
        difficulty = DEFAULT_DIFFICULTY
    bots = _parse_bots(data, 0, MAX_PLAYERS - 2, 0)
    game = DurakGame(c, uid, difficulty=difficulty, rng=rng, bots=bots)
    return _api._register_new_game(_api.durak_games, _api.durak_player_games, game, game.get_state(1))


def _handle_durak_join(data, uid, code):
    game = _api.durak_games.get(code)
    if game is None:
        return {"error": "not_found"}
    if game.solo:
        return {"error": "not_found"}
    if game.player1_id == uid:
        return {"error": "cannot_join_own_game"}
    if game.player2_id == uid:
        return _durak_result(game, 2)
    if game.player2_id is not None:
        return {"error": "full"}
    game.player2_id = uid
    _api.durak_player_games[str(uid)] = code
    _api._index_active_game('durak', game)
    state = game.start(uid)
    _api._mark_active(game, uid)
    _api.save()
    pending = _api._notify_opponent(
        game, uid, "🃏 Друг подключился. Игра в Дурака начинается!", "durak_join", force=True)
    return _durak_result(game, 2), pending


def _handle_durak_state(data, uid, code):
    game, pnum, err = _get_durak_game(code, uid)
    if err:
        return err
    _api._mark_active(game, uid)
    state = _durak_state(game, pnum)
    state["messages"] = _api._pop_in_game_messages(game, uid)
    state["voice"] = _api._pop_voice_messages(game, uid)
    return {"ok": True, "state": state}


def _durak_action(data, uid, code, apply):
    game, pnum, err = _get_durak_game(code, uid)
    if err:
        return err
    rev_err = _check_durak_revision(data, game)
    if rev_err:
        return rev_err
    state = apply(game, uid, pnum, data)
    if state is None:
        return {"error": "invalid_move"}
    pending = _durak_after_action(game, uid, code, pnum)
    return _durak_result(game, pnum), pending


def _handle_durak_attack(data, uid, code):
    def apply(g, u, p, d):
        card_id = d.get("card_id")
        if type(card_id) is not int:
            return None
        return g.attack(u, card_id)
    return _durak_action(data, uid, code, apply)


def _handle_durak_defend(data, uid, code):
    def apply(g, u, p, d):
        attack_id, card_id = d.get("attack_id"), d.get("card_id")
        if type(attack_id) is not int or type(card_id) is not int:
            return None
        return g.defend(u, attack_id, card_id)
    return _durak_action(data, uid, code, apply)


def _handle_durak_take(data, uid, code):
    return _durak_action(data, uid, code, lambda g, u, p, d: g.take(u))


def _handle_durak_end_attack(data, uid, code):
    return _durak_action(data, uid, code, lambda g, u, p, d: g.end_attack(u))


def _handle_durak_bot_turn(data, uid, code):
    game, pnum, err = _get_durak_game(code, uid)
    if err:
        return err
    if not game.has_bots:
        return {"error": "not_solo"}
    rev_err = _check_durak_revision(data, game)
    if rev_err:
        return rev_err
    if not _is_bot_driver(game, pnum):
        # Bots are driven by the other client right now: no move from here.
        return _durak_result(game, pnum)
    state = game.bot_turn()
    if state is None:
        # Nothing for a bot to do (the other person's client already moved
        # it): answer with the fresh state instead of an error.
        return _durak_result(game, pnum)
    pending = _durak_after_action(game, uid, code, pnum)
    return _durak_result(game, pnum), pending


def _handle_durak_surrender(data, uid, code):
    game, pnum, err = _get_durak_game(code, uid)
    if err:
        return err
    if game.phase == PHASE_FINISHED:
        return _durak_result(game, pnum) | {"already_finished": True}
    rev_err = _check_durak_revision(data, game)
    if rev_err:
        return rev_err
    was_waiting = game.phase == PHASE_WAITING
    state = game.surrender(uid)
    if state is None:
        return {"error": "invalid_surrender"}
    if was_waiting:
        # Cancelled before anyone joined: no winner, no stats, no notification.
        _api._evict_game(code, _api.durak_games, _api.durak_player_games)
        _api.flush()
        return {"ok": True, "state": state, "cancelled": True}, []
    if not getattr(game, "_durak_stats_recorded", False):
        _api._record_match_stats("durak", game)
        game._durak_stats_recorded = True
    pending = _api._notify_opponent(
        game, uid, "🃏 Соперник сдался в Дураке.", "durak_surrender", force=True)
    _api._mark_active(game, uid)
    _api.flush()
    return {"ok": True, "state": state, "needs_bot_turn": False}, pending
