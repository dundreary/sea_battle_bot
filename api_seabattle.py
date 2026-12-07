"""Handlers for seabattle (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import api as _api
from game import DEFAULT_DIFFICULTY
from game import SUNK
import base64
import binascii
import stats as _stats
import time


def _handle_new_solo(data, uid, code):
    return _api._with_uid(uid, lambda: _do_new_solo(data, uid))


def _do_new_solo(data, uid):
    strip = data.get("strip", False)
    if strip:
        return {"error": "strip_requires_opponent"}
    difficulty = data.get("difficulty", DEFAULT_DIFFICULTY)
    game = _api.new_solo(uid, strip=strip, difficulty=difficulty)
    return _api._register_new_game(_api.games, _api.player_games, game, _api.as_dict(game, uid))


def _handle_new_multi(data, uid, code):
    return _api._with_uid(uid, lambda: _do_new_multi(data, uid))


def _do_new_multi(data, uid):
    strip = data.get("strip", False)
    game = _api.new_multi(uid, strip=strip)
    return _api._register_new_game(_api.games, _api.player_games, game, _api.as_dict(game, uid))


def _handle_join(data, uid, code):
    if not uid or not code:
        return {"error": "no uid/code"}
    game = _api.games.get(code)
    if not game:
        return {"ok": False, "error": "not_found"}
    if game.player1_id == uid:
        return {"ok": False, "error": "cannot_join_own_game"}
    if game.player2_id == uid:
        return {"ok": True, "state": _api.as_dict(game, uid), "already_joined": True}
    if game.phase == "finished":
        return {"ok": False, "error": "finished"}
    if game.player2_id is not None:
        return {"ok": False, "error": "full"}
    game.player2_id = uid
    game.phase = "placing"
    _api.player_games[str(uid)] = code
    _api._index_active_game('sea_battle', game)
    _api._mark_active(game, uid)
    _api.save()
    return (
        {"ok": True, "state": _api.as_dict(game, uid)},
        _api._notify_opponent(game, uid, "⚓ Друг подключился к игре. Расставьте корабли, чтобы начать.", "join", force=True),
    )


def _handle_state(data, uid, code):
    state = _api.get_state(uid, code)
    if not state:
        return {"error": "no game"}
    _api._mark_active(_api.games[code], uid)
    return {"ok": True, "state": state}


def _handle_shoot(data, uid, code):
    if not uid or not code:
        return {"error": "no uid/code"}, None, []
    r, c = data.get("r"), data.get("c")
    if r is None or c is None:
        return {"error": "no r/c"}, None, []
    if type(r) is not int or type(c) is not int or not (0 <= r < 10 and 0 <= c < 10):
        return {"error": "invalid shot"}, None, []
    result = _api.shoot(uid, code, r, c)
    if result is None:
        return {"error": "invalid shot"}, None, []
    game = _api.games.get(code)
    state = _api.as_dict(game, uid) if game else None
    pending_notifications = []
    if game:
        _api._mark_active(game, uid)
        if game.phase == 'finished':
            _api._record_match_stats("sea_battle", game)
            pending_notifications = _api._notify_opponent(
                game, uid, "⚓ Игра в Морской бой окончена.", "finished", force=True)
        elif game.current_player() != uid:
            pending_notifications = _api._notify_opponent(
                game, uid, "⚓ Ваш ход в Морском бое.", f"shoot:{uid}:{r}:{c}")
    pending_stake = None
    # When a strip game finishes, deliver the loser's pre-committed stake
    # photo to the winner. Regular finished games are retained for up to a
    # day so both players can retrieve the final board and see the result.
    if game and game.phase == 'finished':
        if game.strip and game.board1.all_sunk() != game.board2.all_sunk():
            loser_id = game.player1_id if game.board1.all_sunk() else game.player2_id
            winner_id = game.player2_id if game.board1.all_sunk() else game.player1_id
            loser_stake = game.strip_stakes.get(game.player_num(loser_id), "")
            if loser_stake and winner_id:
                caption = _api._strip_lose_caption(data.get('lang'))
                pending_stake = _api._queue_stake_delivery(game, winner_id, loser_stake, caption)
    if game and game.phase == 'finished':
        game.bot_pending_first = False
        _api.flush()
    else:
        _api.save()
    return {"ok": True, "result": result, "state": state}, pending_stake, pending_notifications


def _handle_place_auto(data, uid, code):
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    if game.phase not in ("placing", "placing1", "placing2") or game.ready[game.player_num(uid)]:
        return {"error": "invalid_phase"}
    _api.place_auto(uid, code)
    state = _api.as_dict(game, uid)
    _api._mark_active(game, uid)
    _api.save()
    return {"ok": True, "state": state}


def _handle_confirm(data, uid, code):
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    pnum = game.player_num(uid)
    if game.ready[pnum] and game.phase in ("roll", "playing"):
        return {"ok": True, "started": True, "state": _api.as_dict(game, uid)}, []
    if game.phase not in ("placing", "placing1", "placing2") or game.ready[pnum]:
        return {"error": "invalid_phase"}
    started = _api.confirm_placement(uid, code)
    if started is None:
        game = _api.games.get(code)
        if game and game.strip and not game.strip_stakes.get(game.player_num(uid)):
            return {"ok": False, "error": "need_stake"}
        return {"ok": False, "error": "not_all_placed"}
    state = _api.as_dict(game, uid)
    _api._mark_active(game, uid)
    _api.save()
    pending = []
    if started:
        if game.solo:
            pending = _api._notify_recipient(game, game.current_player(), "⚓ Ваш ход в Морском бое.", "started")
        else:
            pending = _api._notify_opponent(
                game, uid, "🎲 Оба флота готовы! Бросьте кубик — кто больше, тот ходит первым.",
                "roll", force=True)
    return {"ok": True, "started": started, "state": state}, pending


def _handle_roll_first(data, uid, code):
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            # Already resolved (a single-click reroll resolved it); return the
            # current result without mutating game state.
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": _api.as_dict(game, uid), "roll": res,
                     "roll_resolved": bool(res.get("winner")), "bot_shots": None}, [])
        return {"ok": False, "error": "not_rolling"}
    res = game.apply_first_roll(game.player_num(uid))
    if res is None:
        return {"ok": False, "error": "invalid_roll"}
    bot_shots = None
    pending = []
    if res.get("winner"):
        # IMPORTANT: keep the dice result visible on the client exactly like
        # multiplayer. The client keeps drawing the roll screen (both dice +
        # who won) as long as my_roll/opp_roll are both present, so we must NOT
        # pre-empt it by taking the bot's opening shot here. The human first
        # sees the result screen (phase is "playing", turn=winner, both dice
        # set), and in solo the bot's first shot is taken only once the client
        # acknowledges the roll via _handle_bot_opening_shot.
        if game.solo and game.turn == 2:
            # Mark that the bot still owes its opening shot; it is performed
            # lazily when the client calls /api/bot_opening_shot after showing
            # the dice result. _bot_shoots is intentionally deferred.
            game.bot_pending_first = True
        pending = _api._notify_recipient(game, game.current_player(), "⚓ Ваш ход в Морском бое.", "started")
    _api._mark_active(game, uid)
    _api.save()
    return {"ok": True, "state": _api.as_dict(game, uid), "roll": res,
            "roll_resolved": bool(res.get("winner")), "bot_shots": bot_shots}, pending


def _handle_reroll_first(data, uid, code):
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        return {"ok": False, "error": "not_rolling"}
    pnum = game.player_num(uid)
    game.reroll_first(pnum)
    # Re-throw the human's die (cleared by reroll_first). In solo the bot can't
    # click reroll, so also throw its die here and RESOLVE immediately, so a
    # single "Перебросить" click re-throws both dice instead of sending the
    # human back to the "Бросить" screen. In friend mode only the human's die
    # is re-thrown; the opponent's die stays None -> the client shows "waiting
    # for opponent" and resolution happens when they roll.
    game.roll_for_first(pnum)
    if game.solo:
        game.roll_for_first(2)
        res = game.apply_first_roll(pnum)
        if res is None:
            return {"ok": False, "error": "invalid_roll"}
        bot_shots = None
        pending = []
        if res.get("winner"):
            if game.turn == 2:
                game.bot_pending_first = True
            pending = _api._notify_recipient(game, game.current_player(), "⚓ Ваш ход в Морском бое.", "started")
        _api._mark_active(game, uid)
        _api.save()
        return ({"ok": True, "state": _api.as_dict(game, uid), "roll": res,
                 "roll_resolved": bool(res.get("winner")), "bot_shots": bot_shots}, pending)
    _api._mark_active(game, uid)
    _api.save()
    return {"ok": True, "state": _api.as_dict(game, uid)}


def _handle_bot_opening_shot(data, uid, code):
    """Solo only: take the bot's opening shot after it won the dice roll.

    The opening-roll screen (both dice + who won) is shown to the human first;
    only once the client acknowledges it do we let the bot fire its first shot.
    Idempotent: once the shot is taken the pending flag is cleared.
    """
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    if not game.solo:
        return {"ok": False, "error": "not_solo"}
    if game.phase != "playing" or game.turn != 2 or not getattr(game, "bot_pending_first", False):
        return {"ok": True, "state": _api.as_dict(game, uid), "bot_shots": None}
    bot_shots = _api._bot_shoots(game, uid)
    game.bot_pending_first = False
    if _api._check_game_over(game):
        _api._record_match_stats("sea_battle", game)
    _api._mark_active(game, uid)
    _api.flush() if game.phase == 'finished' else _api.save()
    return {"ok": True, "state": _api.as_dict(game, uid), "bot_shots": bot_shots}


def _handle_rematch(data, uid, code):
    """Record a player's wish to replay on the same code.

    When both participants (or a solo player) have opted in, the same game
    object is reset for another round so nobody has to re-enter the code.
    """
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    if uid != game.player1_id and uid != game.player2_id:
        return {"error": "not_in_game"}
    if game.phase != "finished":
        return {"ok": False, "error": "not_finished"}
    restarted = game.request_rematch(uid)
    if restarted is None:
        return {"error": "invalid_rematch"}
    _api._mark_active(game, uid)
    state = _api.as_dict(game, uid, include_messages=False)
    if game.solo:
        pending = []
    elif restarted:
        pending = _api._notify_opponent(
            game, uid, "⚓ Реванш начался! Расставьте корабли.", "rematch_start", force=True)
    else:
        pending = _api._notify_opponent(
            game, uid, "⚓ Соперник хочет реванш! Расставьте корабли.", "rematch", force=True)
    _api.save()
    return {"ok": True, "restarted": bool(restarted), "state": state}, pending


def _handle_upload_stake(data, uid, code):
    """Persist a player's strip "stake" photo. Stakes are committed
    before the game starts (during placement) so a participant cannot
    join a strip game and then refuse the forfeit."""
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err
    if uid != game.player1_id and uid != game.player2_id:
        return {"error": "not_in_game"}
    if game.phase not in ("placing", "placing1", "placing2") or game.ready[game.player_num(uid)]:
        return {"error": "invalid_phase"}
    photo = data.get("photo")
    if not photo:
        return {"error": "no photo"}
    # Validate the untrusted client payload before persisting it (errors never
    # echo the payload back). Order: cheapest checks first, decode only if the
    # cheap guards pass. The stored value stays the validated data-URL string so
    # the existing strip.py send path is unchanged.
    if not isinstance(photo, str):
        return {"error": "invalid_photo"}
    # Cheap fail-fast: a base64 blob can't decode to more than
    # MAX_STAKE_PHOTO_BYTES without the raw string being at least this long, so
    # reject it before decoding a multi-megabyte string.
    if len(photo) > _api.MAX_STAKE_PHOTO_BYTES * 4 // 3 + 1024:
        return {"error": "photo_too_large"}
    # Must look like: data:<mime>;base64,<payload>, with an allow-listed image MIME.
    if not photo.startswith("data:") or ";base64," not in photo:
        return {"error": "invalid_photo"}
    _without_prefix = photo[len("data:"):]
    _mime, _, payload = _without_prefix.partition(";base64,")
    if _mime.lower() not in _api.ALLOWED_STAKE_MIME_TYPES:
        return {"error": "invalid_photo"}
    try:
        decoded = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "invalid_photo"}
    if len(decoded) > _api.MAX_STAKE_PHOTO_BYTES:
        return {"error": "photo_too_large"}
    pnum = game.player_num(uid)
    game.strip_stakes[pnum] = photo
    _api.save()
    return {"ok": True}


def _handle_surrender(data, uid, code):
    game, err = _api._get_game(_api.games, code, uid)
    if err:
        return err, None, []
    if uid != game.player1_id and uid != game.player2_id:
        return {"error": "not_in_game"}, None, []
    if game.phase == "finished":
        # Safe for retry when the original response was lost: do not write
        # stats or redeliver a strip stake a second time.
        return {"ok": True, "state": _api.as_dict(game, uid), "already_finished": True}, None, []
    # Sink the surrendering player's ships so the opponent sees a clean result,
    # whether this is an in-progress surrender, a surrender during placement, or
    # a repeat call on an already-finished game. We return a state snapshot
    # (instead of an empty ok) so the client can show the result overlay.
    own = game.board_for(uid)
    for ship in own.ships:
        for r, c in ship.cells:
            own.grid[r][c] = SUNK
        ship.hits = set(ship.cells)
        own._mark_dead_zone(ship)
    game.phase = "finished"
    game.finished_at = time.time()
    game.bot_pending_first = False
    game.rematch = {1: False, 2: False}
    # Record the surrendering player as the loser directly, rather than via
    # _record_match_stats' board-state check: all_sunk() intentionally
    # reports False for a fleet that was never placed (e.g. surrendering
    # during the placement phase, before any ships exist), which would
    # otherwise silently skip recording anything for this match.
    p1_result = "loss" if uid == game.player1_id else "win"
    _stats.record_match("sea_battle", game.code, game.player1_id, game.player2_id, game.solo, p1_result)
    state = _api.as_dict(game, uid)
    _api._mark_active(game, uid)
    pending = _api._notify_opponent(game, uid, "⚓ Друг сдался в Морском бое.", "surrender", force=True)
    pending_stake = None
    if game.strip:
        # The surrendering player (uid) is the loser; deliver their
        # pre-committed stake photo to the winner, same as a normal finish
        # via /api/shoot. The game is evicted by the caller once that
        # delivery attempt (best-effort) completes.
        winner_id = game.opponent_id(uid)
        loser_stake = game.strip_stakes.get(game.player_num(uid), "")
        if loser_stake and winner_id:
            caption = _api._strip_lose_caption(data.get("lang", "ru"))
            pending_stake = _api._queue_stake_delivery(game, winner_id, loser_stake, caption)
    _api.flush()
    return {"ok": True, "state": state}, pending_stake, pending
