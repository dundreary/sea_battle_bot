"""Handlers for filler (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import api as _api
from filler import FillerGame


# ---- Filler handlers ------------------------------------------------------
def _handle_filler_new_solo(data, uid, code):
    return _api._with_uid(uid, lambda: _do_filler_new_solo(uid))


def _do_filler_new_solo(uid):
    game_code = _api.generate_unique_code(FillerGame.generate_code, _api.filler_games)
    game = FillerGame(game_code, uid, solo=True)
    return _api._register_new_game(_api.filler_games, _api.filler_player_games, game, game.get_state(uid))


def _handle_filler_new_multi(data, uid, code):
    return _api._with_uid(uid, lambda: _do_filler_new_multi(uid))


def _do_filler_new_multi(uid):
    game_code = _api.generate_unique_code(FillerGame.generate_code, _api.filler_games)
    game = FillerGame(game_code, uid)
    game.phase = "waiting"
    return _api._register_new_game(_api.filler_games, _api.filler_player_games, game, game.get_state(uid))


def _handle_filler_join(data, uid, code):
    game, err = _api._get_game(_api.filler_games, code, uid, allow_join=True)
    if err:
        return err
    if game.player1_id == uid:
        return {"ok": False, "error": "cannot_join_own_game"}
    if game.player2_id == uid:
        return {"ok": True, "state": game.get_state(uid), "already_joined": True}
    if game.solo or game.player2_id is not None or game.phase != "waiting":
        return {"ok": False, "error": "full"}
    game.player2_id = uid
    game.phase = "playing"
    _api.filler_player_games[str(uid)] = code
    _api._index_active_game("filler", game)
    _api._mark_active(game, uid)
    _api.save()
    pending = _api._notify_opponent(game, uid, "🟩 Соперник присоединился к Filler. Ваш ход!", "filler_join", force=True)
    return {"ok": True, "state": game.get_state(uid)}, pending


def _handle_filler_state(data, uid, code):
    return _api._state_game(_api.filler_games, code, uid, lambda game, viewer: game.get_state(viewer))


def _handle_filler_move(data, uid, code):
    game, err = _api._get_game(_api.filler_games, code, uid)
    if err:
        return err
    color = data.get("color")
    if not isinstance(color, str):
        return {"error": "invalid_color"}
    state = game.move(uid, color)
    if state is None:
        return {"error": "invalid_move"}
    _api._mark_active(game, uid)
    if game.solo and game.phase == "playing" and game.turn == 2:
        game.bot_move()
    pending = []
    if game.phase == "finished":
        _api._record_match_stats("filler", game)
        pending = _api._notify_opponent(game, uid, "🟩 Игра Filler завершена.", "filler_finished", force=True)
    elif not game.solo:
        pending = _api._notify_opponent(game, uid, "🟩 Ваш ход в Filler.", f"filler_move:{game.move_count}")
    _api.save()
    result = {"ok": True, "state": game.get_state(uid)}
    return (result, pending) if pending else result


def _handle_filler_surrender(data, uid, code):
    game, err = _api._get_game(_api.filler_games, code, uid)
    if err:
        return err
    if game.phase == "finished":
        return {"ok": True, "state": game.get_state(uid), "already_finished": True}
    if game.phase == "waiting":
        _api._evict_game(code, _api.filler_games, _api.filler_player_games)
        _api.flush()
        return {"ok": True, "cancelled": True}
    state = game.surrender(uid)
    if state is None:
        return {"error": "invalid_surrender"}
    _api._record_match_stats("filler", game)
    _api._mark_active(game, uid)
    _api.save()
    pending = _api._notify_opponent(game, uid, "🟩 Соперник сдался в Filler.", "filler_surrender", force=True)
    return {"ok": True, "state": state}, pending
