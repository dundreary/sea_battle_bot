import json
import logging
import time
import threading
import os
import base64
import binascii
from collections import OrderedDict, deque
from typing import Dict, Any, Callable

from game import (
    Game, SIZE, SHIPS, STRIP_SHIPS, SUNK, EMPTY,
    auto_place_ships, auto_place_strip_ships,
    auto_place_ships_adversarial, auto_place_strip_ships_adversarial,
    DEFAULT_DIFFICULTY,
)
from poker_dice import PokerDiceGame as PDGame
from checkers import CheckersGame, BLACK, opponent, get_legal_moves, has_pieces
from backgammon import BackgammonGame as BGGame
from durak import DurakGame, PHASE_FINISHED, PHASE_WAITING
from filler import FillerGame
from checkers_ai import get_ai_move
from persist import save, flush as _persist_flush, MAX_AGE
from auth import validate_init_data, issue_session, validate_session
import config

from registry import REGISTRIES, STATE_LOCK as _state_lock

_flush_scope = threading.local()


def flush():
    """Defer synchronous disk flushes until the API state lock is released."""
    if getattr(_flush_scope, "defer", False):
        _flush_scope.pending = True
        return None
    return _persist_flush()


def _run_locked(handler_call):
    """Run a handler under STATE_LOCK, then perform any requested flush outside it."""
    if getattr(_flush_scope, "defer", False):
        with _state_lock:
            return handler_call()
    _flush_scope.defer = True
    _flush_scope.pending = False
    try:
        with _state_lock:
            result = handler_call()
        should_flush = _flush_scope.pending
    finally:
        _flush_scope.defer = False
        _flush_scope.pending = False
    if should_flush:
        _persist_flush()
    return result

from notifications import (
    _enqueue_notifications,
    mark_active as _mark_active,
    notify_recipient as _notify_recipient,
    notify_opponent as _notify_opponent,
)
from strip import send_strip_photo_to_winner, STRIP_LOSE_CAPTIONS
from tg_http import telegram_call
import stats as _stats

logger = logging.getLogger(__name__)
_stake_delivery_wakeup = threading.Event()
_stake_delivery_worker_started = False
_stake_delivery_worker_lock = threading.Lock()
_message_wall_clock = time.time
_message_monotonic_clock = time.monotonic

# All game sets live in a single registry (see registry.py). These aliases keep
# the existing handler code unchanged while making the registry the sole owner
# of the underlying dicts.
sb = REGISTRIES["sea_battle"]
pd = REGISTRIES["poker_dice"]
ck = REGISTRIES["checkers"]
bg = REGISTRIES["backgammon"]
dk = REGISTRIES["durak"]
fl = REGISTRIES["filler"]

games = sb.games
player_games = sb.player_games
checkers_games = ck.games
checkers_player_games = ck.player_games
pd_games = pd.games
pd_player_games = pd.player_games
bg_games = bg.games
bg_player_games = bg.player_games
durak_games = dk.games
durak_player_games = dk.player_games
filler_games = fl.games
filler_player_games = fl.player_games

_ACTIVE_GAME_REGISTRIES = (
    ('sea_battle', games), ('poker_dice', pd_games), ('checkers', checkers_games),
    ('backgammon', bg_games), ('durak', durak_games), ('filler', filler_games),
)
_ACTIVE_GAME_MAPS = dict(_ACTIVE_GAME_REGISTRIES)
_active_games_by_uid = {}
_active_games_index_ready = False


def _active_game_type(games_dict):
    for game_type, registered_games in _ACTIVE_GAME_REGISTRIES:
        if games_dict is registered_games:
            return game_type
    return None


def _index_active_game(game_type, game):
    if not game_type or not game:
        return
    entry = (game_type, game.code)
    for uid in (getattr(game, 'player1_id', None), getattr(game, 'player2_id', None)):
        if uid:
            _active_games_by_uid.setdefault(str(uid), {}).setdefault(entry, None)


def _unindex_active_game(game_type, game):
    if not game_type or not game:
        return
    entry = (game_type, game.code)
    for uid in (getattr(game, 'player1_id', None), getattr(game, 'player2_id', None)):
        if not uid:
            continue
        indexed = _active_games_by_uid.get(str(uid))
        if indexed is not None:
            indexed.pop(entry, None)
            if not indexed:
                _active_games_by_uid.pop(str(uid), None)


def _rebuild_active_games_index():
    global _active_games_index_ready
    _active_games_by_uid.clear()
    for game_type, registered_games in _ACTIVE_GAME_REGISTRIES:
        for game in registered_games.values():
            _index_active_game(game_type, game)
    _active_games_index_ready = True

# Guards all shared in-memory game dictionaries. The HTTP server thread and
# the bot's asyncio thread both access these, so mutations must be serialized to
# avoid race conditions. Provided by the registry as a re-entrant lock so a
# handler that already holds it can trigger a synchronous flush() safely.


# --- Finished-game runtime eviction (audit #9) ---------------------------
# Mirrors persist's load-time prune (persist.py:59-60): a finished game older
# than MAX_AGE is reaped so long-idle games don't pin memory forever. Reaping
# also bounds persist.json: the load-time prune only helps across restarts, the
# runtime sweep cleans games that finished since the last save() in this
# process. MAX_AGE is 24h; the interval is intentionally coarse (5 min) to keep
# the scan off any latency budget.
FINISHED_GAME_TTL_SECONDS = MAX_AGE
GAME_SWEEP_INTERVAL_SECONDS = 300.0

# Last sweep wall-clock timestamp (0.0 => sweep on first request) and an
# injectable clock so tests can fix "now" deterministically. The sweep clock
# intentionally tracks wall-clock seconds (same unit as Game.created_at, which
# is set via time.time()).
_last_game_sweep = 0.0
_game_sweep_clock = time.time
_last_game_sweep_interval = 0.0
_game_sweep_interval_clock = time.monotonic


def _sweep_finished_games(now=None):
    """Evict finished games older than ``FINISHED_GAME_TTL_SECONDS``.

    The (cheap, pure-Python) scan runs under ``_state_lock`` so the live game
    dicts stay consistent across the HTTP and bot asyncio threads; the persisted
    re-write is scheduled by the package-level ``save()`` -- a no-op stub in the
    smoke harness, a queued write in production -- called *outside* the lock so
    we never persist (or block) while holding it.

    Re-entrancy note: STATE_LOCK is a re-entrant ``threading.RLock`` (see
    registry.py). ``save()``/``flush()`` are persist's own helpers and use a
    separate ``_dirty_lock``, never touching STATE_LOCK, so calling save() here
    -- even though we just exited the `with _state_lock:` block -- is free of
    re-entrancy risk under either an RLock or a plain Lock.
    """
    if now is None:
        now = _game_sweep_clock()
    cut = now - FINISHED_GAME_TTL_SECONDS
    with _state_lock:
        stale = [
            code for code, game in games.items()
            if getattr(game, "phase", None) == "finished"
            and (getattr(game, "finished_at", 0) or getattr(game, "created_at", 0)) <= cut
        ]
        for code in stale:
            _evict_game(code, games, player_games)
        stale_durak = [
            code for code, game in durak_games.items()
            if getattr(game, "phase", None) in ("finished", "cancelled")
            and (getattr(game, "finished_at", 0) or getattr(game, "created_at", 0)) <= cut
        ]
        for code in stale_durak:
            _evict_game(code, durak_games, durak_player_games)
        stale = stale + stale_durak
        for registry, player_map in ((pd_games, pd_player_games), (checkers_games, checkers_player_games), (bg_games, bg_player_games), (filler_games, filler_player_games)):
            old_codes = [code for code, game in registry.items()
                         if getattr(game, 'phase', None) == 'finished'
                         and (getattr(game, 'finished_at', 0) or getattr(game, 'created_at', 0)) <= cut]
            for code in old_codes:
                _evict_game(code, registry, player_map)
            stale.extend(old_codes)
    if stale:
        save()


def _maybe_sweep_finished_games():
    """Throttle ``_sweep_finished_games`` to at most one sweep per
    ``GAME_SWEEP_INTERVAL_SECONDS`` on the hot request path. Returns True when
    a sweep actually ran.
    """
    global _last_game_sweep, _last_game_sweep_interval
    interval_now = _game_sweep_interval_clock()
    if interval_now - _last_game_sweep_interval < GAME_SWEEP_INTERVAL_SECONDS:
        return False
    now = _game_sweep_clock()
    _sweep_finished_games(now=now)
    _last_game_sweep = now
    _last_game_sweep_interval = interval_now
    return True


def generate_unique_code(gen_fn: Callable[[], str], existing) -> str:
    """Return a code not present in ``existing`` (one dict or a list of dicts).

    Codes are resolved globally, so a new game must not collide with any other
    game type's registry.
    """
    dicts = list(existing) if isinstance(existing, (list, tuple)) else [existing]
    dicts.extend([games, pd_games, checkers_games, bg_games, durak_games, filler_games])
    code = gen_fn()
    while any(code in d for d in dicts):
        code = gen_fn()
    return code


def _record_match_stats(game_type, game):
    """Work out each side's outcome for a game that has just finished (this
    call site's transition into 'finished', not a re-read of an
    already-finished game) and record it via stats.record_match().

    Each game type exposes the finished result differently (Sea Battle has
    no explicit winner field; Checkers stores a colour + draw flag; Poker
    Dice and Backgammon resolve directly to a uid), so this maps each one to
    a single player1-relative outcome and lets record_match() mirror it for
    player2. A game type/state that isn't actually resolved is a no-op.
    """
    if game_type == "sea_battle":
        b1_dead = game.board1.all_sunk()
        b2_dead = game.board2.all_sunk()
        if b1_dead and b2_dead:
            p1_result = "draw"
        elif b2_dead:
            p1_result = "win"
        elif b1_dead:
            p1_result = "loss"
        else:
            return
    elif game_type == "checkers":
        if game.draw:
            p1_result = "draw"
        elif game.winner == 1:  # WHITE == player1's colour
            p1_result = "win"
        elif game.winner == 2:  # BLACK
            p1_result = "loss"
        else:
            return
    elif game_type == "poker_dice":
        winner = game._get_winner()
        if winner is None:
            return
        p1_result = "draw" if winner == -1 else ("win" if winner == game.player1_id else "loss")
    elif game_type == "backgammon":
        if game.winner is None:
            return
        p1_result = "win" if game.winner == game.player1_id else "loss"
    elif game_type == "durak":
        if game.draw:
            p1_result = "draw"
        elif game.winner == 1:
            p1_result = "win"
        elif game.winner == 2:
            p1_result = "loss"
        else:
            return
    elif game_type == "filler":
        if game.draw:
            p1_result = "draw"
        elif game.winner == 1:
            p1_result = "win"
        elif game.winner == 2:
            p1_result = "loss"
        else:
            return
    else:
        return
    if not getattr(game, 'finished_at', 0):
        game.finished_at = time.time()
    _stats.record_match(game_type, game.code, game.player1_id, game.player2_id, game.solo, p1_result)


def _get_game(games_dict, code, uid, allow_join=False):
    """Look up a game by code, validate uid. Returns (game, None) or (None, error_dict)."""
    if not uid or not code:
        return None, {"error": "no uid/code"}
    game = games_dict.get(code)
    if not game:
        return None, {"error": "not_found"}
    if not allow_join and uid not in (game.player1_id, game.player2_id):
        return None, {"error": "not_in_game"}
    return game, None


def _register_new_game(games_dict, player_games_dict, game, state):
    """Store a freshly created game, map its creator, persist, and return it."""
    games_dict[game.code] = game
    player_games_dict[str(game.player1_id)] = game.code
    _index_active_game(_active_game_type(games_dict), game)
    save()
    return {"ok": True, "code": game.code, "state": state}


def _join_game(games_dict, player_games_dict, code, uid, text, event, state_fn, start_roll=False):
    """Shared join logic for the method-based games (checkers/poker/backgammon).

    ``state_fn(game, uid)`` produces the state object returned to the joiner,
    because each game exposes its state under a different key (uid vs pnum).
    When ``start_roll`` is set, the game enters the opening dice-roll phase as
    the second player joins (used by checkers/poker to decide who goes first).
    """
    game, err = _get_game(games_dict, code, uid, allow_join=True)
    if err:
        return err
    if game.player1_id == uid:
        return {"ok": False, "error": "cannot_join_own_game"}
    if game.player2_id == uid:
        return {"ok": True, "state": state_fn(game, uid), "already_joined": True}
    if game.solo or game.player2_id is not None:
        return {"ok": False, "error": "full"}
    game.player2_id = uid
    if start_roll:
        game.phase = "roll"
        game.reset_first_roll()
    player_games_dict[str(uid)] = code
    _index_active_game(_active_game_type(games_dict), game)
    _mark_active(game, uid)
    save()
    return (
        {"ok": True, "state": state_fn(game, uid)},
        _notify_opponent(game, uid, text, event, force=True),
    )


def _state_game(games_dict, code, uid, state_fn):
    """Shared state lookup that also delivers queued in-game messages."""
    game, err = _get_game(games_dict, code, uid)
    if err:
        return err
    _mark_active(game, uid)
    state = state_fn(game, uid)
    if state is None:
        return {"error": "not_in_game"}
    state["messages"] = _pop_in_game_messages(game, uid)
    return {"ok": True, "state": state}


def _surrender_game(games_dict, player_games_dict, code, uid, text, event, game_type,
                    state_fn=None):
    """Shared surrender handler; finished games remain available through TTL."""
    game, err = _get_game(games_dict, code, uid)
    if err:
        return err
    if game.phase == 'finished':
        make_state = state_fn or (lambda g, u: g.get_state(u))
        return {"ok": True, "state": make_state(game, uid), "already_finished": True}, []
    st = game.surrender(uid)
    if st is None:
        return {"error": "invalid_surrender"}
    _record_match_stats(game_type, game)
    _mark_active(game, uid)
    pending = _notify_opponent(game, uid, text, event, force=True)
    save()
    return {"ok": True, "state": st}, pending


def _expired_session_for_verified_init_data(token, init_data):
    """Recover an expired signed session only when fresh signed initData
    proves the same Telegram uid. A passed absolute deadline starts a new
    seven-day session on the explicit /api/session renewal path.
    """
    if not init_data:
        return None
    session, _ = validate_session(
        token, config.BOT_TOKEN, allow_expired=True, allow_deadline_expired=True
    )
    verified_uid = validate_init_data(init_data, config.BOT_TOKEN)
    return session if session and verified_uid == session['uid'] else None


def _authenticate(data):
    """Return a verified Telegram user id for this request, or None if it
    can't be authenticated.

    The client-supplied ``uid`` field is NEVER trusted by itself -- it must
    match the user embedded in a Telegram-signed ``init_data`` string (see
    auth.py). Without this, knowing someone's game code and their uid was
    enough to act as them.

    A regular browser has no signed Telegram payload. When browser access is
    enabled, it falls back to the locally generated uid only if ``init_data``
    is entirely absent; malformed Telegram payloads are still rejected.
    """
    if getattr(config, "SKIP_TELEGRAM_AUTH", False):
        uid = data.get("uid")
        try:
            return int(uid) if uid else None
        except (TypeError, ValueError):
            return None
    for field in ("session_token", "init_data"):
        if field in data and not isinstance(data[field], str):
            return None
    if data.get('session_token'):
        session, error = validate_session(data['session_token'], config.BOT_TOKEN)
        if session:
            # When fresh Telegram initData is present it identifies the active
            # Mini App user. Do not let a cached session survive an account switch.
            init_uid = validate_init_data(data.get('init_data', ''), config.BOT_TOKEN)
            if init_uid is not None and init_uid != session['uid']:
                return None
            return session['uid']
        if error == 'session_expired' and data.get('init_data'):
            expired = _expired_session_for_verified_init_data(
                data['session_token'], data['init_data'])
            if expired:
                return expired['uid']
        return None
    init_data = data.get("init_data", "")
    if init_data:
        return validate_init_data(init_data, config.BOT_TOKEN)
    if getattr(config, "ALLOW_BROWSER_AUTH", True):
        try:
            uid = data.get("uid")
            return int(uid) if uid else None
        except (TypeError, ValueError):
            return None
    return None


def _pop_in_game_messages(game, uid):
    """Return and consume messages addressed to a player in a game client."""
    pending = getattr(game, "in_game_messages", [])
    received = [item["text"] for item in pending if item["recipient"] == uid]
    game.in_game_messages = [item for item in pending if item["recipient"] != uid]
    if received:
        save()
    return received


def as_dict(game, uid, include_messages=True):
    pnum = game.player_num(uid) if not game.solo else 1
    own = game.board_for(uid)
    opp = game.opponent_board(uid)
    ships_data = [{"size": len(s.cells), "cells": [list(c) for c in s.cells]} for s in own.ships]
    ships_list = STRIP_SHIPS if game.strip else SHIPS
    return {
        "pnum": pnum,
        "code": game.code,
        "solo": game.solo,
        "strip": game.strip,
        "difficulty": game.difficulty,
        # During polling clients only need to know whether their stake exists.
        # Keep the image bytes out of every active-state response; reveal the
        # opponent's actual image only after that board is sunk below.
        "strip_stake": bool(game.strip_stakes.get(pnum, "")) if game.strip else False,
        "opp_stake": (game.strip_stakes.get(3 - pnum, "") if (game.strip and opp.all_sunk()) else ""),
        "phase": game.phase,
        "turn": game.turn,
        "current_player": game.current_player(),
        "my_turn": game.current_player() == uid,
        "ready": game.ready,
        "rematch": game.rematch,
        # Opening dice roll (multiplayer): each player's die, opponent's shown
        # only once both have rolled.
        "my_roll": game.first_roll.get(pnum),
        "opp_roll": (game.first_roll.get(3 - pnum)
                     if (game.first_roll.get(1) is not None and game.first_roll.get(2) is not None)
                     else None),
        "you": uid,
        "own": own.to_flat_list(),
        "own_ships": ships_data,
        # Once the game is finished, reveal the opponent's full board
        # (ships and mines) so the winner can see the complete result
        # instead of a hidden board that looks incomplete.
        "opp": opp.to_flat_list(hide_ships=(game.phase != "finished")),
        "all_sunk": opp.all_sunk(),
        "my_all_sunk": own.all_sunk(),
        "ships_placed": len(own.ships),
        "ships_list": list(ships_list),
        "own_mines": [list(m) for m in own.mines],
        "mine_placed": len(own.mines) > 0,
        "messages": _pop_in_game_messages(game, uid) if include_messages else [],
    }

def new_solo(uid, strip=False, difficulty=DEFAULT_DIFFICULTY):
    code = generate_unique_code(Game.generate_code, games)
    game = Game(code, uid, solo=True, strip=strip, difficulty=difficulty)
    game.player2_id = 0
    game.phase = "placing"
    if strip:
        auto_place_strip_ships_adversarial(game.board2, difficulty)
    else:
        auto_place_ships_adversarial(game.board2, difficulty)
    game.ready[2] = True
    return game

def get_state(uid, code):
    game = games.get(code)
    if not game:
        return None
    if uid != game.player1_id and uid != game.player2_id:
        return None
    return as_dict(game, uid)

def _bot_shoots(game, uid):
    if not game.bot_ai:
        return []
    own = game.board_for(uid)
    bot_board = game.board_for(game.opponent_id(uid))
    shots = []
    while True:
        shot = game.bot_ai.choose_shot(own, strip=game.strip)
        if shot is None or shot[0] is None:
            game.switch_turn()
            break
        br, bc = shot
        bresult = own.receive_shot(br, bc)
        if bresult == "repeat":
            continue
        if bresult == "mine":
            game.trigger_mine_explosion(game.opponent_id(uid))
        game.bot_ai.register_shot(br, bc, bresult, own)
        shots.append({"r": br, "c": bc, "result": bresult})
        if bresult in ("miss", "mine"):
            game.switch_turn()
            break
        if own.all_sunk() or bot_board.all_sunk():
            break
    return shots

def _check_game_over(game):
    # Finalize the game once a board is completely sunk (a victory or draw).
    if game.board1.all_sunk() or game.board2.all_sunk():
        if game.phase != "finished":
            game.finished_at = time.time()
        game.phase = "finished"
        return True
    return False

def shoot(uid, code, r, c):
    game = games.get(code)
    if not game or game.current_player() != uid or game.phase != "playing":
        return None
    opp = game.opponent_board(uid)
    result = opp.receive_shot(r, c)
    if result == "repeat":
        return None
    mine_damage = None
    if result == "mine":
        mine_damage = game.trigger_mine_explosion(uid)
    bot_shots = None
    # A sunk board ends the game immediately (victory or draw).
    if _check_game_over(game):
        return {"result": result, "bot_shots": None, "mine_damage": mine_damage}
    if result in ("miss", "mine"):
        game.switch_turn()
    if game.solo and result in ("miss", "mine"):
        bot_shots = _bot_shoots(game, uid)
        _check_game_over(game)
    return {"result": result, "bot_shots": bot_shots, "mine_damage": mine_damage}

def place_auto(uid, code):
    game = games.get(code)
    board = game.board_for(uid)
    board.grid = [[EMPTY for _ in range(SIZE)] for _ in range(SIZE)]
    board.ships = []
    board._ship_by_cell = {}
    board.mines = []
    if game.strip:
        auto_place_strip_ships(board)
    else:
        auto_place_ships(board)
    return True

def confirm_placement(uid, code):
    game = games.get(code)
    pnum = game.player_num(uid)
    board = game.board_for(uid)
    ships_list = STRIP_SHIPS if game.strip else SHIPS
    if len(board.ships) < len(ships_list):
        return None
    if game.strip and len(board.mines) < 1:
        return None
    # In strip mode every human participant must commit a stake photo
    # before they can confirm placement.
    if game.strip and not game.strip_stakes.get(pnum):
        return None
    if game.solo:
        if len(game.board2.ships) < len(ships_list):
            return None
        if game.strip and len(game.board2.mines) < 1:
            return None
    game.ready[pnum] = True
    if game.ready[1] and game.ready[2]:
        # Both fleets are ready. Roll a die to decide who shoots first;
        # in solo the bot's die is thrown server-side immediately (the bot
        # has no uid to click the button).
        game.phase = "roll"
        game.reset_first_roll()
        if game.solo:
            game.roll_for_first(2)
        return True
    return False

def new_multi(uid, strip=False):
    code = generate_unique_code(Game.generate_code, games)
    game = Game(code, uid, strip=strip)
    return game

def _with_uid(uid, fn):
    if not uid:
        return {"error": "no uid"}
    return fn()


def _handle_new_solo(data, uid, code):
    return _with_uid(uid, lambda: _do_new_solo(data, uid))


def _do_new_solo(data, uid):
    strip = data.get("strip", False)
    if strip:
        return {"error": "strip_requires_opponent"}
    difficulty = data.get("difficulty", DEFAULT_DIFFICULTY)
    game = new_solo(uid, strip=strip, difficulty=difficulty)
    return _register_new_game(games, player_games, game, as_dict(game, uid))


def _handle_new_multi(data, uid, code):
    return _with_uid(uid, lambda: _do_new_multi(data, uid))


def _do_new_multi(data, uid):
    strip = data.get("strip", False)
    game = new_multi(uid, strip=strip)
    return _register_new_game(games, player_games, game, as_dict(game, uid))


def _handle_join(data, uid, code):
    if not uid or not code:
        return {"error": "no uid/code"}
    game = games.get(code)
    if not game:
        return {"ok": False, "error": "not_found"}
    if game.player1_id == uid:
        return {"ok": False, "error": "cannot_join_own_game"}
    if game.player2_id == uid:
        return {"ok": True, "state": as_dict(game, uid), "already_joined": True}
    if game.phase == "finished":
        return {"ok": False, "error": "finished"}
    if game.player2_id is not None:
        return {"ok": False, "error": "full"}
    game.player2_id = uid
    game.phase = "placing"
    player_games[str(uid)] = code
    _index_active_game('sea_battle', game)
    _mark_active(game, uid)
    save()
    return (
        {"ok": True, "state": as_dict(game, uid)},
        _notify_opponent(game, uid, "⚓ Друг подключился к игре. Расставьте корабли, чтобы начать.", "join", force=True),
    )


def _handle_state(data, uid, code):
    state = get_state(uid, code)
    if not state:
        return {"error": "no game"}
    _mark_active(games[code], uid)
    return {"ok": True, "state": state}


def _handle_shoot(data, uid, code):
    if not uid or not code:
        return {"error": "no uid/code"}, None, []
    r, c = data.get("r"), data.get("c")
    if r is None or c is None:
        return {"error": "no r/c"}, None, []
    if type(r) is not int or type(c) is not int or not (0 <= r < 10 and 0 <= c < 10):
        return {"error": "invalid shot"}, None, []
    result = shoot(uid, code, r, c)
    if result is None:
        return {"error": "invalid shot"}, None, []
    game = games.get(code)
    state = as_dict(game, uid) if game else None
    pending_notifications = []
    if game:
        _mark_active(game, uid)
        if game.phase == 'finished':
            _record_match_stats("sea_battle", game)
            pending_notifications = _notify_opponent(
                game, uid, "⚓ Игра в Морской бой окончена.", "finished", force=True)
        elif game.current_player() != uid:
            pending_notifications = _notify_opponent(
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
                caption = _strip_lose_caption(data.get('lang'))
                pending_stake = _queue_stake_delivery(game, winner_id, loser_stake, caption)
    if game and game.phase == 'finished':
        game.bot_pending_first = False
        flush()
    else:
        save()
    return {"ok": True, "result": result, "state": state}, pending_stake, pending_notifications


def _handle_place_auto(data, uid, code):
    game, err = _get_game(games, code, uid)
    if err:
        return err
    if game.phase not in ("placing", "placing1", "placing2") or game.ready[game.player_num(uid)]:
        return {"error": "invalid_phase"}
    place_auto(uid, code)
    state = as_dict(game, uid)
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": state}


def _handle_confirm(data, uid, code):
    game, err = _get_game(games, code, uid)
    if err:
        return err
    pnum = game.player_num(uid)
    if game.ready[pnum] and game.phase in ("roll", "playing"):
        return {"ok": True, "started": True, "state": as_dict(game, uid)}, []
    if game.phase not in ("placing", "placing1", "placing2") or game.ready[pnum]:
        return {"error": "invalid_phase"}
    started = confirm_placement(uid, code)
    if started is None:
        game = games.get(code)
        if game and game.strip and not game.strip_stakes.get(game.player_num(uid)):
            return {"ok": False, "error": "need_stake"}
        return {"ok": False, "error": "not_all_placed"}
    state = as_dict(game, uid)
    _mark_active(game, uid)
    save()
    pending = []
    if started:
        if game.solo:
            pending = _notify_recipient(game, game.current_player(), "⚓ Ваш ход в Морском бое.", "started")
        else:
            pending = _notify_opponent(
                game, uid, "🎲 Оба флота готовы! Бросьте кубик — кто больше, тот ходит первым.",
                "roll", force=True)
    return {"ok": True, "started": started, "state": state}, pending


def _handle_roll_first(data, uid, code):
    game, err = _get_game(games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            # Already resolved (a single-click reroll resolved it); return the
            # current result without mutating game state.
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": as_dict(game, uid), "roll": res,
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
        pending = _notify_recipient(game, game.current_player(), "⚓ Ваш ход в Морском бое.", "started")
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": as_dict(game, uid), "roll": res,
            "roll_resolved": bool(res.get("winner")), "bot_shots": bot_shots}, pending


def _handle_reroll_first(data, uid, code):
    game, err = _get_game(games, code, uid)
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
            pending = _notify_recipient(game, game.current_player(), "⚓ Ваш ход в Морском бое.", "started")
        _mark_active(game, uid)
        save()
        return ({"ok": True, "state": as_dict(game, uid), "roll": res,
                 "roll_resolved": bool(res.get("winner")), "bot_shots": bot_shots}, pending)
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": as_dict(game, uid)}


def _handle_bot_opening_shot(data, uid, code):
    """Solo only: take the bot's opening shot after it won the dice roll.

    The opening-roll screen (both dice + who won) is shown to the human first;
    only once the client acknowledges it do we let the bot fire its first shot.
    Idempotent: once the shot is taken the pending flag is cleared.
    """
    game, err = _get_game(games, code, uid)
    if err:
        return err
    if not game.solo:
        return {"ok": False, "error": "not_solo"}
    if game.phase != "playing" or game.turn != 2 or not getattr(game, "bot_pending_first", False):
        return {"ok": True, "state": as_dict(game, uid), "bot_shots": None}
    bot_shots = _bot_shoots(game, uid)
    game.bot_pending_first = False
    if _check_game_over(game):
        _record_match_stats("sea_battle", game)
    _mark_active(game, uid)
    flush() if game.phase == 'finished' else save()
    return {"ok": True, "state": as_dict(game, uid), "bot_shots": bot_shots}


def _handle_rematch(data, uid, code):
    """Record a player's wish to replay on the same code.

    When both participants (or a solo player) have opted in, the same game
    object is reset for another round so nobody has to re-enter the code.
    """
    game, err = _get_game(games, code, uid)
    if err:
        return err
    if uid != game.player1_id and uid != game.player2_id:
        return {"error": "not_in_game"}
    if game.phase != "finished":
        return {"ok": False, "error": "not_finished"}
    restarted = game.request_rematch(uid)
    if restarted is None:
        return {"error": "invalid_rematch"}
    _mark_active(game, uid)
    state = as_dict(game, uid, include_messages=False)
    if game.solo:
        pending = []
    elif restarted:
        pending = _notify_opponent(
            game, uid, "⚓ Реванш начался! Расставьте корабли.", "rematch_start", force=True)
    else:
        pending = _notify_opponent(
            game, uid, "⚓ Соперник хочет реванш! Расставьте корабли.", "rematch", force=True)
    save()
    return {"ok": True, "restarted": bool(restarted), "state": state}, pending


def _handle_upload_stake(data, uid, code):
    """Persist a player's strip "stake" photo. Stakes are committed
    before the game starts (during placement) so a participant cannot
    join a strip game and then refuse the forfeit."""
    game, err = _get_game(games, code, uid)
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
    if len(photo) > MAX_STAKE_PHOTO_BYTES * 4 // 3 + 1024:
        return {"error": "photo_too_large"}
    # Must look like: data:<mime>;base64,<payload>, with an allow-listed image MIME.
    if not photo.startswith("data:") or ";base64," not in photo:
        return {"error": "invalid_photo"}
    _without_prefix = photo[len("data:"):]
    _mime, _, payload = _without_prefix.partition(";base64,")
    if _mime.lower() not in ALLOWED_STAKE_MIME_TYPES:
        return {"error": "invalid_photo"}
    try:
        decoded = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "invalid_photo"}
    if len(decoded) > MAX_STAKE_PHOTO_BYTES:
        return {"error": "photo_too_large"}
    pnum = game.player_num(uid)
    game.strip_stakes[pnum] = photo
    save()
    return {"ok": True}


# ---- Poker Dice handlers ----

def _handle_pd_new_solo(data, uid, code):
    return _with_uid(uid, lambda: _do_pd_new_solo(data, uid))


def _do_pd_new_solo(data, uid):
    c = generate_unique_code(PDGame.generate_code, pd_games)
    difficulty = int(data.get('difficulty', DEFAULT_DIFFICULTY))
    game = PDGame(c, uid, solo=True, difficulty=difficulty)
    game.player2_id = 0
    game.phase = "roll"
    game.reset_first_roll()
    return _register_new_game(pd_games, pd_player_games, game, game.get_state(1))


def _handle_pd_new_multi(data, uid, code):
    return _with_uid(uid, lambda: _do_pd_new_multi(data, uid))


def _do_pd_new_multi(data, uid):
    c = generate_unique_code(PDGame.generate_code, pd_games)
    game = PDGame(c, uid)
    game.phase = "waiting"
    return _register_new_game(pd_games, pd_player_games, game, game.get_state(1))


def _handle_surrender(data, uid, code):
    game, err = _get_game(games, code, uid)
    if err:
        return err, None, []
    if uid != game.player1_id and uid != game.player2_id:
        return {"error": "not_in_game"}, None, []
    if game.phase == "finished":
        # Safe for retry when the original response was lost: do not write
        # stats or redeliver a strip stake a second time.
        return {"ok": True, "state": as_dict(game, uid), "already_finished": True}, None, []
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
    state = as_dict(game, uid)
    _mark_active(game, uid)
    pending = _notify_opponent(game, uid, "⚓ Друг сдался в Морском бое.", "surrender", force=True)
    pending_stake = None
    if game.strip:
        # The surrendering player (uid) is the loser; deliver their
        # pre-committed stake photo to the winner, same as a normal finish
        # via /api/shoot. The game is evicted by the caller once that
        # delivery attempt (best-effort) completes.
        winner_id = game.opponent_id(uid)
        loser_stake = game.strip_stakes.get(game.player_num(uid), "")
        if loser_stake and winner_id:
            caption = _strip_lose_caption(data.get("lang", "ru"))
            pending_stake = _queue_stake_delivery(game, winner_id, loser_stake, caption)
    flush()
    return {"ok": True, "state": state}, pending_stake, pending


def _handle_message_opponent(data, uid, code):
    """Send a short Telegram notification to the opponent in a live game."""
    game_type = data.get("game", "sea_battle")
    if not isinstance(game_type, str):
        return {"ok": False, "error": "unknown_game"}
    game_sets = {
        "sea_battle": games,
        "poker_dice": pd_games,
        "checkers": checkers_games,
        "backgammon": bg_games,
        "durak": durak_games,
        "filler": filler_games,
    }
    games_dict = game_sets.get(game_type)
    if games_dict is None:
        return {"error": "unknown_game"}
    game, err = _get_game(games_dict, code, uid)
    if err:
        return err
    if uid not in (game.player1_id, game.player2_id):
        return {"error": "not_in_game"}
    if game.solo or game.phase in (PHASE_WAITING, PHASE_FINISHED):
        return {"error": "message_unavailable"}
    if game_type != "durak" and game.phase != "playing":
        return {"error": "message_unavailable"}

    message = data.get("message", "")
    if not isinstance(message, str):
        return {"error": "invalid_message"}
    message = " ".join(message.split())[:280]
    if not message:
        return {"error": "empty_message"}

    last_sent = getattr(game, "last_message_sent", {})
    now = _message_wall_clock()
    uid_key = str(uid)
    last_sent_mono = getattr(game, 'last_message_sent_mono', {})
    mono_now = _message_monotonic_clock()
    previous_mono = last_sent_mono.get(uid_key) if isinstance(last_sent_mono, dict) else None
    previous_wall = last_sent.get(uid_key, 0)
    if type(previous_mono) in (int, float):
        if mono_now - previous_mono < 3:
            return {"error": "message_rate_limited"}
    else:
        wall_age = now - previous_wall
        # A persisted wall-clock timestamp can be in the future after NTP or
        # manual clock rollback. Treat that old value as stale once; runtime
        # enforcement below uses monotonic time and cannot lock out forever.
        if 0 <= wall_age < 3:
            return {"error": "message_rate_limited"}
    recipient = game.opponent_id(uid) if hasattr(game, "opponent_id") else (
        game.player2_id if uid == game.player1_id else game.player1_id
    )
    game.in_game_messages = getattr(game, "in_game_messages", [])
    if len(game.in_game_messages) >= 50:
        return {"error": "message_queue_full"}
    last_sent[uid_key] = now
    game.last_message_sent = last_sent
    if not isinstance(last_sent_mono, dict):
        last_sent_mono = game.last_message_sent_mono = {}
    else:
        game.last_message_sent_mono = last_sent_mono
    last_sent_mono[uid_key] = mono_now
    game.in_game_messages.append({
        "recipient": recipient,
        "text": message,
    })
    save()
    pending = _notify_recipient(game, recipient, "💬 Соперник отправил сообщение в игре.", f"message:{uid}:{int(now // 3)}")
    return {"ok": True}, pending


# ---- Voice messages (backgammon, multiplayer only) --------------------------
# Audio lives only in memory on the game object (``_voice_inbox``). It is not
# part of to_dict(), so it never reaches the disk snapshot and disappears with
# the game. The recipient's next bg_state poll delivers and removes it.
VOICE_MAX_SECONDS = 30
VOICE_MAX_BYTES = 768 * 1024          # 30 s of AAC/Opus fits well below this
VOICE_MIN_INTERVAL_SECONDS = 3
VOICE_MAX_PENDING_PER_RECIPIENT = 5
ALLOWED_VOICE_MIME_TYPES = {"audio/webm", "audio/ogg", "audio/mp4", "audio/aac", "audio/mpeg"}
VOICE_GAMES = {"backgammon": lambda: bg_games, "durak": lambda: durak_games}


def _handle_voice_opponent(data, uid, code):
    """Queue a short voice recording for the opponent in a live game."""
    game_type = data.get("game", "backgammon")
    games_getter = VOICE_GAMES.get(game_type) if isinstance(game_type, str) else None
    if games_getter is None:
        return {"error": "unknown_game"}
    game, err = _get_game(games_getter(), code, uid)
    if err:
        return err
    if uid not in (game.player1_id, game.player2_id):
        return {"error": "not_in_game"}
    # Durak has its own phases (attack/defend/throw); any of them is a live game.
    live = (game.phase not in (PHASE_WAITING, PHASE_FINISHED, "cancelled")
            if game_type == "durak" else game.phase == "playing")
    if game.solo or not live or not game.player2_id:
        return {"error": "message_unavailable"}

    mime = data.get("mime", "")
    if not isinstance(mime, str):
        return {"error": "invalid_voice"}
    mime = mime.split(";", 1)[0].strip().lower()
    if mime not in ALLOWED_VOICE_MIME_TYPES:
        return {"error": "invalid_voice"}
    duration = data.get("duration")
    if type(duration) not in (int, float) or not (0.3 <= duration <= VOICE_MAX_SECONDS + 1):
        return {"error": "invalid_voice"}
    audio = data.get("audio", "")
    if not isinstance(audio, str) or not audio or len(audio) > (VOICE_MAX_BYTES * 4) // 3 + 4:
        return {"error": "voice_too_large"}
    try:
        raw = base64.b64decode(audio, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "invalid_voice"}
    if not raw or len(raw) > VOICE_MAX_BYTES:
        return {"error": "voice_too_large"}

    uid_key = str(uid)
    last_voice = getattr(game, "_voice_last_sent_mono", None)
    if not isinstance(last_voice, dict):
        last_voice = game._voice_last_sent_mono = {}
    mono_now = _message_monotonic_clock()
    previous = last_voice.get(uid_key)
    if type(previous) in (int, float) and mono_now - previous < VOICE_MIN_INTERVAL_SECONDS:
        return {"error": "message_rate_limited"}

    recipient = game.opponent_id(uid) if hasattr(game, "opponent_id") else (
        game.player2_id if uid == game.player1_id else game.player1_id
    )
    inbox = getattr(game, "_voice_inbox", None)
    if not isinstance(inbox, list):
        inbox = game._voice_inbox = []
    if sum(1 for item in inbox if item["recipient"] == recipient) >= VOICE_MAX_PENDING_PER_RECIPIENT:
        return {"error": "message_queue_full"}
    last_voice[uid_key] = mono_now
    inbox.append({
        "recipient": recipient,
        "mime": mime,
        "duration": round(float(duration), 1),
        "audio": audio,
    })
    now = _message_wall_clock()
    pending = _notify_recipient(game, recipient, "🎤 Соперник отправил голосовое сообщение.",
                                f"voice:{uid}:{int(now // VOICE_MIN_INTERVAL_SECONDS)}")
    return {"ok": True}, pending


def _pop_voice_messages(game, uid):
    """Return and consume voice recordings addressed to a player."""
    inbox = getattr(game, "_voice_inbox", None)
    if not isinstance(inbox, list) or not inbox:
        return []
    received = [{"mime": item["mime"], "duration": item["duration"], "audio": item["audio"]}
                for item in inbox if item["recipient"] == uid]
    if received:
        game._voice_inbox = [item for item in inbox if item["recipient"] != uid]
    return received


def _handle_pd_join(data, uid, code):
    return _join_game(
        pd_games, pd_player_games, code, uid,
        "🎲 Друг подключился! Бросьте кубик — кто больше, тот ходит первым.", "roll",
        lambda g, u: g.get_state(g.player_num(u)),
        start_roll=True,
    )


def _handle_pd_roll_first(data, uid, code):
    game, err = _get_game(pd_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": game.get_state(game.player_num(uid)), "roll": res,
                     "roll_resolved": bool(res.get("winner"))}, [])
        return {"ok": False, "error": "not_rolling"}
    # In solo the bot can't click the roll button, so make sure its die is
    # already on the table before we resolve the winner (otherwise the roll
    # never resolves and the client hangs).
    if game.solo and game.first_roll.get(2) is None:
        game.roll_for_first(2)
    res = game.apply_first_roll(game.player_num(uid))
    if res is None:
        return {"ok": False, "error": "invalid_roll"}
    # In Poker Dice the opening-roll winner takes the first turn. Instead of
    # running the bot's opening turn synchronously here (which would bake its
    # full move into the same response as the "who goes first" result), tell
    # the client it owes a bot turn. The client triggers it later via
    # /api/pd_bot_turn (handler _handle_pd_bot_turn -> game.bot_turn()).
    needs_bot_turn = bool(game.solo and game.phase == "playing" and game.turn == 2)
    _mark_active(game, uid)
    save()
    pending = []
    if res.get("winner"):
        first_uid = game.player1_id if game.turn == 1 else game.player2_id
        pending = _notify_recipient(
            game, first_uid, "🎲 Ваш ход в игре «Покер в кости».", "started")
    return ({"ok": True, "state": game.get_state(game.player_num(uid)), "roll": res,
             "roll_resolved": bool(res.get("winner")),
             "needs_bot_turn": needs_bot_turn}, pending)


def _handle_pd_reroll_first(data, uid, code):
    game, err = _get_game(pd_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        return {"ok": False, "error": "not_rolling"}
    pnum = game.player_num(uid)
    game.reroll_first(pnum)
    # Re-throw the human's die, then the bot's die in solo so the tie resolves
    # on a single reroll click. In friend mode only the human's die is
    # re-thrown; the opponent's die stays None (client waits for them).
    game.roll_for_first(pnum)
    if game.solo:
        if game.first_roll.get(2) is None:
            game.roll_for_first(2)
        res = game.apply_first_roll(pnum)
        if res is None:
            return {"ok": False, "error": "invalid_roll"}
        needs_bot_turn = bool(game.solo and game.phase == "playing" and game.turn == 2)
        _mark_active(game, uid)
        save()
        pending = []
        if res.get("winner"):
            first_uid = game.player1_id if game.turn == 1 else game.player2_id
            pending = _notify_recipient(
                game, first_uid, "🎲 Ваш ход в игре «Покер в кости».", "started")
        return ({"ok": True, "state": game.get_state(pnum), "roll": res,
                 "roll_resolved": bool(res.get("winner")),
                 "needs_bot_turn": needs_bot_turn}, pending)
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": game.get_state(pnum)}


def _handle_pd_roll(data, uid, code):
    game, err = _get_game(pd_games, code, uid)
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
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": st}


def _handle_pd_score(data, uid, code):
    game, err = _get_game(pd_games, code, uid)
    if err:
        return err
    category = data.get("category", "")
    st = game.score(uid, category)
    if st is None:
        return {"error": "invalid_score"}
    _mark_active(game, uid)
    if game.phase == 'finished':
        _record_match_stats("poker_dice", game)
        pending = _notify_opponent(game, uid, "🎲 Игра «Покер в кости» окончена.", "finished", force=True)
    elif game.player_num(uid) != game.turn:
        # In solo, turn==2 here means the bot is up next but hasn't played
        # yet (bot_turn() runs as a separate follow-up request), so there is
        # no opponent to notify yet.
        if not game.solo:
            pending = _notify_opponent(game, uid, "🎲 Ваш ход в игре «Покер в кости».", f"score:{uid}:{category}")
        else:
            pending = []
    else:
        pending = []
    save()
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
        game, err = _get_game(pd_games, code, uid)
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
            current = pd_games.get(code)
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
            _mark_active(current, uid)
            if finished_now:
                _record_match_stats("poker_dice", current)
            save()
            return {"ok": True, "state": st}
    finally:
        with _state_lock:
            if 'game' in locals() and pd_games.get(code) is game:
                game._pd_bot_turn_inflight = False


def _handle_pd_bot_score(data, uid, code):
    # Preserve the legacy endpoint, but generate and score the bot's dice on
    # the server: a client-supplied history cannot prove how dice were rolled.
    return _handle_pd_bot_turn({}, uid, code)


def _handle_pd_surrender(data, uid, code):
    return _surrender_game(
        pd_games, pd_player_games, code, uid,
        "🎲 Друг сдался в игре «Покер в кости».", "surrender", "poker_dice",
        state_fn=lambda g, u: g.get_state(g.player_num(u)) if g.player_num(u) is not None else None,
    )


def _handle_pd_state(data, uid, code):
    return _state_game(
        pd_games, code, uid,
        lambda g, u: g.get_state(g.player_num(u)) if g.player_num(u) is not None else None,
    )


def _add_active_game(games_list, gtype, code, game, my_turn):
    if game.phase in ('finished', 'cancelled'):
        return
    games_list.append({
        'type': gtype,
        'code': code,
        'phase': game.phase,
        'my_turn': my_turn,
    })


def _handle_active_games(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    games_list = []
    if not _active_games_index_ready:
        _rebuild_active_games_index()
    for game_type, game_code in _active_games_by_uid.get(str(uid), {}):
        g = _ACTIVE_GAME_MAPS[game_type].get(game_code)
        if g is None:
            continue
        if game_type == 'sea_battle':
            own = g.board_for(uid)
            opp = g.opponent_board(uid)
            if not own.all_sunk() and not opp.all_sunk():
                _add_active_game(games_list, game_type, game_code, g, g.current_player() == uid)
        elif game_type == 'poker_dice':
            pnum = g.player_num(uid)
            if pnum:
                _add_active_game(games_list, game_type, game_code, g, g.turn == pnum)
        elif game_type == 'checkers':
            color = g.player_color(uid)
            if color is not None:
                _add_active_game(games_list, game_type, game_code, g, g.turn == color)
        elif game_type == 'backgammon':
            color = g.player_color(uid)
            if color is not None:
                _add_active_game(games_list, game_type, game_code, g, g.turn == color)
        elif game_type == 'durak' and g.phase != PHASE_FINISHED:
            pnum = g._member(uid)
            if pnum is not None:
                _add_active_game(games_list, game_type, game_code, g, g.is_action_player(pnum))
        elif game_type == 'filler':
            pnum = g.player_num(uid)
            if pnum is not None:
                _add_active_game(games_list, game_type, game_code, g,
                                 g.phase == 'playing' and g.turn == pnum)

    try:
        offset = max(0, int(data.get('offset', 0)))
    except (TypeError, ValueError):
        offset = 0
    return {"ok": True, "games": games_list[offset:offset+25], "total": len(games_list), "offset": offset}


def _handle_bot_info(data, uid, code):
    return {"ok": True, "bot_username": config.BOT_USERNAME, "webapp_url": config.WEBAPP_URL}


def _handle_stats(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    return {"ok": True, "stats": _stats.get_stats(uid)}


def _handle_reset_stats(data, uid, code):
    if not uid:
        return {"ok": False, "error": "unauthorized"}
    _stats.reset_stats(uid)
    save()
    return {"ok": True, "stats": _stats.get_stats(uid)}


def _strip_lose_caption(lang):
    """Choose a known caption language without hashing untrusted input."""
    return STRIP_LOSE_CAPTIONS.get(lang, STRIP_LOSE_CAPTIONS['ru']) if isinstance(lang, str) else STRIP_LOSE_CAPTIONS['ru']


def _queue_stake_delivery(game, winner_id, photo, caption):
    finished_at = getattr(game, 'finished_at', 0)
    delivery_id = f"{game.code}:{int(finished_at or time.time())}:{winner_id}"
    game.stake_delivery_pending = {
        'id': delivery_id, 'winner_id': int(winner_id),
        'photo': photo, 'caption': caption,
    }
    _stake_delivery_wakeup.set()
    return winner_id, photo, caption


def _deliver_stake_record(game, record):
    try:
        sent = send_strip_photo_to_winner(
            record['winner_id'], record['photo'], record['caption'])
    except Exception:
        logger.exception("Failed to deliver stake photo")
        return False
    if not sent:
        return False
    with _state_lock:
        current = games.get(game.code)
        pending = getattr(current, 'stake_delivery_pending', None) if current else None
        if isinstance(pending, dict) and pending.get('id') == record.get('id'):
            current.stake_delivery_pending = None
            flush()
    return True


def _stake_delivery_worker():
    while True:
        with _state_lock:
            pending = [(game, dict(game.stake_delivery_pending))
                       for game in games.values()
                       if isinstance(getattr(game, 'stake_delivery_pending', None), dict)]
        for game, record in pending:
            _deliver_stake_record(game, record)
        _stake_delivery_wakeup.wait(30)
        _stake_delivery_wakeup.clear()


def start_stake_delivery_worker():
    """Retry durable strip stake deliveries restored from persistence."""
    global _stake_delivery_worker_started
    with _stake_delivery_worker_lock:
        if _stake_delivery_worker_started:
            _stake_delivery_wakeup.set()
            return
        _stake_delivery_worker_started = True
        thread = threading.Thread(target=_stake_delivery_worker,
                                  name='strip-stake-delivery', daemon=True)
        thread.start()


# Invite card: a prepared inline message the creator sends with
# Telegram.WebApp.shareMessage(). Its button opens the Main Mini App with the
# game code as start_param, so the friend joins with one tap.
INVITE_GAME_TITLES = {
    "sea_battle": {"ru": "Морской бой", "uk": "Морський бій", "en": "Sea Battle"},
    "poker_dice": {"ru": "Покер в кости", "uk": "Покер у кості", "en": "Poker Dice"},
    "checkers": {"ru": "Шашки", "uk": "Шашки", "en": "Checkers"},
    "backgammon": {"ru": "Нарды", "uk": "Нарди", "en": "Backgammon"},
    "durak": {"ru": "Дурак", "uk": "Дурак", "en": "Durak"},
    "filler": {"ru": "Filler", "uk": "Filler", "en": "Filler"},
}
INVITE_TEXT = {
    "ru": ("🎮 Приглашаю сыграть: {title}!", "Сыграть со мной: {title}", "▶️ Играть"),
    "uk": ("🎮 Запрошую зіграти: {title}!", "Зіграти зі мною: {title}", "▶️ Грати"),
    "en": ("🎮 Let's play {title}!", "Play {title} with me", "▶️ Play"),
}


def _handle_prepare_invite(data, uid, code):
    """Runs without STATE_LOCK around the Telegram call (see UNLOCKED_PATHS)."""
    if not uid:
        return {"ok": False, "error": "unauthorized"}
    c = (code or "").strip().upper() if isinstance(code, str) else ""
    with _state_lock:
        game_type = None
        for name, reg in REGISTRIES.items():
            game = reg.get(c)
            if game is not None:
                game_type = name
                break
        if game_type is None:
            return {"ok": False, "error": "not_found"}
        if game.player_num(uid) is None:
            return {"ok": False, "error": "not_player"}
    if not config.BOT_USERNAME:
        return {"ok": False, "error": "no_bot_username"}
    lang = data.get("lang") if data.get("lang") in INVITE_TEXT else "ru"
    title = INVITE_GAME_TITLES[game_type][lang]
    text, descr, button = INVITE_TEXT[lang]
    link = f"https://t.me/{config.BOT_USERNAME}?startapp={c}"
    result = {
        "type": "article",
        "id": f"inv_{c}",
        "title": text.format(title=title),
        "description": descr.format(title=title),
        "input_message_content": {"message_text": text.format(title=title)},
        "reply_markup": {"inline_keyboard": [[{"text": button, "url": link}]]},
    }
    prepared = telegram_call("savePreparedInlineMessage", {
        "user_id": int(uid),
        "result": result,
        "allow_user_chats": True,
        "allow_group_chats": True,
    })
    if not isinstance(prepared, dict) or not prepared.get("id"):
        return {"ok": False, "error": "prepare_failed", "link": link}
    return {"ok": True, "id": prepared["id"], "link": link}


def _handle_resolve_code(data, uid, code):
    raw_code = data.get("code", "")
    if not isinstance(raw_code, str):
        return {"error": "invalid_code"}
    c = raw_code.strip().upper()
    if not c:
        return {"error": "no code"}
    if c in games:
        return {"ok": True, "game": "sea_battle", "code": c}
    if c in pd_games:
        return {"ok": True, "game": "poker_dice", "code": c}
    if c in checkers_games:
        return {"ok": True, "game": "checkers", "code": c}
    if c in bg_games:
        return {"ok": True, "game": "backgammon", "code": c}
    if c in durak_games:
        return {"ok": True, "game": "durak", "code": c}
    if c in filler_games:
        return {"ok": True, "game": "filler", "code": c}
    return {"ok": False, "error": "not_found"}


# ---- Checkers handlers ----

def _handle_checkers_new_solo(data, uid, code):
    return _with_uid(uid, lambda: _do_checkers_new_solo(data, uid))


def _do_checkers_new_solo(data, uid):
    difficulty = data.get("difficulty", DEFAULT_DIFFICULTY)
    if type(difficulty) is not int or difficulty not in (1, 2, 3, 4):
        return {"error": "invalid_difficulty"}
    c = generate_unique_code(CheckersGame.generate_code, checkers_games)
    game = CheckersGame(c, uid, solo=True, difficulty=difficulty)
    game.phase = "roll"
    game.reset_first_roll()
    return _register_new_game(checkers_games, checkers_player_games, game, game.get_state(uid))


def _handle_checkers_new_multi(data, uid, code):
    return _with_uid(uid, lambda: _do_checkers_new_multi(data, uid))


def _do_checkers_new_multi(data, uid):
    c = generate_unique_code(CheckersGame.generate_code, checkers_games)
    game = CheckersGame(c, uid)
    game.phase = "waiting"
    return _register_new_game(checkers_games, checkers_player_games, game, game.get_state(uid))


def _evict_game(code, games_dict, player_games_dict):
    game = games_dict.pop(code, None)
    _unindex_active_game(_active_game_type(games_dict), game)
    if game is None:
        for key in [key for key, value in player_games_dict.items() if value == code]:
            player_games_dict.pop(key, None)
        return
    for uid in (getattr(game, 'player1_id', None), getattr(game, 'player2_id', None)):
        if not uid:
            continue
        for key in (str(uid), uid):
            if player_games_dict.get(key) == code:
                player_games_dict.pop(key, None)


def _handle_checkers_join(data, uid, code):
    return _join_game(
        checkers_games, checkers_player_games, code, uid,
        "♟ Друг подключился! Бросьте кубик — кто больше, тот ходит первым.", "roll",
        lambda g, u: g.get_state(u),
        start_roll=True,
    )


def _handle_checkers_roll_first(data, uid, code):
    game, err = _get_game(checkers_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": game.get_state(uid), "roll": res,
                     "roll_resolved": bool(res.get("winner"))}, [])
        return {"ok": False, "error": "not_rolling"}
    # In solo the bot can't click the roll button, so make sure its die is
    # already on the table before we resolve the winner. Without it
    # roll_for_first() never sees both dice, the winner stays None, and the
    # client hangs on "waiting for opponent to roll".
    if game.solo and game.first_roll.get(2) is None:
        game.roll_for_first(2)
    res = game.apply_first_roll(game.player_num(uid))
    if res is None:
        return {"ok": False, "error": "invalid_roll"}
    # In solo, apply_first_roll now respects the opening roll: if the bot wins
    # it moves first (turn=BLACK) and the client triggers the bot opening move
    # via ckRunBotTurn(); if the human wins the human opens. No server-side
    # bot move is triggered here.
    _mark_active(game, uid)
    save()
    pending = []
    # In solo, if the bot won the roll it needs to move first
    needs_bot_turn = _checkers_bot_to_move(game)
    if res.get("winner"):
        pending = _notify_recipient(
            game, game.current_player, "♟ Ваш ход в Шашках.", "started")
    return ({"ok": True, "state": game.get_state(uid), "roll": res,
             "roll_resolved": bool(res.get("winner")), "needs_bot_turn": needs_bot_turn}, pending)


def _handle_checkers_reroll_first(data, uid, code):
    game, err = _get_game(checkers_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        return {"ok": False, "error": "not_rolling"}
    pnum = game.player_num(uid)
    game.reroll_first(pnum)
    # Re-throw the human's die, then the bot's die in solo so the tie resolves
    # on a single reroll click. In friend mode only the human's die is
    # re-thrown; the opponent's die stays None (client waits for them).
    game.roll_for_first(pnum)
    if game.solo:
        if game.first_roll.get(2) is None:
            game.roll_for_first(2)
        res = game.apply_first_roll(pnum)
        if res is None:
            return {"ok": False, "error": "invalid_roll"}
        _mark_active(game, uid)
        save()
        pending = []
        if res.get("winner"):
            pending = _notify_recipient(
                game, game.current_player, "♟ Ваш ход в Шашках.", "started")
        return ({"ok": True, "state": game.get_state(uid), "roll": res,
                 "roll_resolved": bool(res.get("winner")),
                 "needs_bot_turn": _checkers_bot_to_move(game)}, pending)
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": game.get_state(uid)}


def _handle_checkers_state(data, uid, code):
    return _state_game(checkers_games, code, uid, lambda g, u: g.get_state(u))


def _checkers_ai_difficulty(game):
    """Map the player's chosen difficulty to the AI search depth.

    Easy plays random (very beatable), Medium searches shallow, Hard searches
    deep with iterative deepening bounded by the time budget. Expert (4) goes
    deeper still; the effective depth is also capped by the time budget.
    """
    return {1: 1, 2: 4, 3: 9, 4: 12}.get(game.difficulty, 4)


def _checkers_bot_to_move(game):
    """Whether the solo bot owns the current color after the opening roll."""
    bot_color = game.player_color(0) if game.solo else None
    return bool(game.phase == "playing" and bot_color is not None and game.turn == bot_color)


def _handle_checkers_move(data, uid, code):
    game, err = _get_game(checkers_games, code, uid)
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
        _record_match_stats("checkers", game)
        state = game.get_state(uid)
        _mark_active(game, uid)
        pending = _notify_opponent(game, uid, "♟ Игра в Шашки окончена.", "finished", force=True)
        flush()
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
        _record_match_stats("checkers", game)
    _mark_active(game, uid)
    if finished:
        pending = _notify_opponent(game, uid, "♟ Игра в Шашки окончена.", "finished", force=True)
    elif not game.solo and game.current_player != uid:
        pending = _notify_opponent(game, uid, "♟ Ваш ход в Шашках.", f"move:{game.last_move}")
    else:
        pending = []
    flush() if finished else save()
    return ({
        "ok": True,
        "state": state,
        "player_state": player_state,
        "finished": finished,
        # bot_move is no longer computed synchronously here; kept as None for
        # API-shape compatibility with older clients. New clients see
        # needs_bot_turn and call /api/checkers_bot_turn right after this.
        "bot_move": None,
        "needs_bot_turn": bool(not finished and _checkers_bot_to_move(game)),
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
        game, err = _get_game(checkers_games, code, uid)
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
        game = checkers_games.get(code)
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
            _record_match_stats("checkers", game)
        _mark_active(game, uid)
        if finished:
            pending = _notify_opponent(game, uid, "♟ Игра в Шашки окончена.", "finished", force=True)
        else:
            pending = []
        save()
        return ({
            "ok": True,
            "state": game.get_state(uid),
            "finished": finished,
            "bot_move": bot_result,
        }, pending)


def _handle_checkers_surrender(data, uid, code):
    game, err = _get_game(checkers_games, code, uid)
    if err:
        return err
    if data.get("cancel_waiting") is True:
        if game.phase != "waiting":
            return {"error": "cannot_cancel_started_game"}
        if game.solo or game.player1_id != uid or game.player2_id is not None:
            return {"error": "invalid_surrender"}
        _evict_game(code, checkers_games, checkers_player_games)
        flush()
        return {"ok": True, "cancelled": True}
    if not game.solo and game.player2_id is None:
        return {"error": "opponent_not_joined"}
    return _surrender_game(
        checkers_games, checkers_player_games, code, uid,
        "♟ Друг сдался в Шашках.", "surrender", "checkers",
    )


def _handle_checkers_hint(data, uid, code):
    """Compute a hint move for the current player. The AI search runs
    without holding the global state lock -- see _handle_checkers_bot_turn
    for why this is safe. Read-only, so there's no commit/re-validation step.
    """
    with _state_lock:
        game, err = _get_game(checkers_games, code, uid)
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


# ---- Backgammon handlers ----

def _handle_bg_new_solo(data, uid, code):
    return _with_uid(uid, lambda: _do_bg_new_solo(data, uid))

def _do_bg_new_solo(data, uid):
    difficulty = data.get("difficulty", DEFAULT_DIFFICULTY)
    if type(difficulty) is not int or difficulty not in (1, 2, 3, 4):
        return {"error": "invalid_difficulty"}
    variant = data.get("variant", "short")
    c = generate_unique_code(BGGame.generate_code, bg_games)
    game = BGGame(c, uid, solo=True, difficulty=difficulty, variant=variant)
    game.player2_id = 0
    game.phase = "roll"
    game.reset_first_roll()
    return _register_new_game(bg_games, bg_player_games, game, game.get_state(uid))

def _handle_bg_new_multi(data, uid, code):
    return _with_uid(uid, lambda: _do_bg_new_multi(data, uid))

def _do_bg_new_multi(data, uid):
    variant = data.get("variant", "short")
    c = generate_unique_code(BGGame.generate_code, bg_games)
    game = BGGame(c, uid, variant=variant)
    game.phase = "waiting"
    return _register_new_game(bg_games, bg_player_games, game, game.get_state(uid))

def _handle_bg_join(data, uid, code):
    return _join_game(
        bg_games, bg_player_games, code, uid,
        "🎲 Друг подключился! Бросьте кубик — кто больше, тот ходит первым.", "roll",
        lambda g, u: g.get_state(u),
        start_roll=True,
    )

def _handle_bg_roll_first(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": game.get_state(uid), "roll": res,
                     "roll_resolved": bool(res.get("winner"))}, [])
        return {"ok": False, "error": "not_rolling"}
    # In solo the bot can't click the roll button, so make sure its die is
    # already on the table before we resolve the winner (otherwise the roll
    # never resolves and the client hangs on "waiting for opponent to roll").
    if game.solo and game.first_roll.get(2) is None:
        game.roll_for_first(2)
    res = game.apply_first_roll(game.player_num(uid))
    if res is None:
        return {"ok": False, "error": "invalid_roll"}
    # In solo, apply_first_roll now respects the opening roll: if the bot wins
    # it moves first (turn=BLACK) and the client triggers the bot opening move
    # via bgRunBotTurn(); if the human wins the human opens. No server-side
    # bot move is triggered here.
    _mark_active(game, uid)
    save()
    pending = []
    if res.get("winner"):
        pending = _notify_recipient(
            game, game.current_player, "🎲 Ваш ход в Нардах.", "started")
    return ({"ok": True, "state": game.get_state(uid), "roll": res,
             "roll_resolved": bool(res.get("winner"))}, pending)


def _handle_bg_reroll_first(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if game.phase != "roll":
        return {"ok": False, "error": "not_rolling"}
    pnum = game.player_num(uid)
    game.reroll_first(pnum)
    # Re-throw the human's die, then the bot's die in solo so the tie resolves
    # on a single reroll click. In friend mode only the human's die is
    # re-thrown; the opponent's die stays None (client waits for them).
    game.roll_for_first(pnum)
    if game.solo:
        if game.first_roll.get(2) is None:
            game.roll_for_first(2)
        res = game.apply_first_roll(pnum)
        if res is None:
            return {"ok": False, "error": "invalid_roll"}
        _mark_active(game, uid)
        save()
        pending = []
        if res.get("winner"):
            pending = _notify_recipient(
                game, game.current_player, "🎲 Ваш ход в Нардах.", "started")
        return ({"ok": True, "state": game.get_state(uid), "roll": res,
                 "roll_resolved": bool(res.get("winner"))}, pending)
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": game.get_state(uid)}

def _handle_bg_undo_first_roll(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if game.player_color(uid) is None:
        return {"error": "not_in_game"}
    state = game.undo_first_roll(uid)
    if state is None:
        return {"error": "cannot_undo_first_roll"}
    _mark_active(game, uid)
    save()
    pending = _notify_opponent(
        game, uid, "🎲 Соперник отменил первый бросок.", "bg_undo_first_roll")
    return {"ok": True, "state": state}, pending


def _handle_bg_undo_move(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if game.player_color(uid) is None:
        return {"error": "not_in_game"}
    state = game.undo_move(uid)
    if state is None:
        return {"error": "cannot_undo_move"}
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": state}


def _handle_bg_rematch(data, uid, code):
    """Replay on the same code with the same opponent.

    Solo restarts at once. In a game with a friend both players must opt in;
    the first vote is recorded and the opponent is told.
    """
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if game.phase != "finished":
        return {"ok": False, "error": "not_finished"}
    restarted = game.request_rematch(uid)
    if restarted is None:
        return {"error": "invalid_rematch"}
    _mark_active(game, uid)
    if game.solo:
        pending = []
    elif restarted:
        pending = _notify_opponent(
            game, uid, "🎲 Реванш в Нардах начался! Бросьте кубик.", "bg_rematch_start", force=True)
    else:
        pending = _notify_opponent(
            game, uid, "🎲 Соперник хочет реванш в Нардах!", "bg_rematch", force=True)
    save()
    return {"ok": True, "restarted": bool(restarted), "state": game.get_state(uid)}, pending


def _handle_bg_state(data, uid, code):
    result = _state_game(bg_games, code, uid, lambda g, u: g.get_state(u))
    if isinstance(result, dict) and result.get("ok"):
        game = bg_games.get(code)
        result["state"]["voice"] = _pop_voice_messages(game, uid) if game is not None else []
    return result

def _handle_bg_roll(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    st = game.roll(uid)
    if st is None:
        return {"error": "invalid_roll"}
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": st}

def _handle_bg_move(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    from_idx = data.get("from")
    to_idx = data.get("to")
    if from_idx is None and to_idx is None:
        st = game.get_state(uid) if game else None
        if st:
            _mark_active(game, uid)
        return {"ok": True, "state": st}
    if from_idx == -1 and to_idx == -1:
        st = game.pass_turn(uid)
        if st is None:
            return {"error": "invalid_pass"}
    else:
        st = game.move(uid, from_idx, to_idx if to_idx is not None else -1)
        if st is None:
            return {"error": "invalid_move"}
    _mark_active(game, uid)
    # In solo, the bot's turn (turn == -1 / BLACK) is now a separate
    # follow-up step (see _handle_bg_bot_turn) rather than something computed
    # synchronously here. needs_bot_turn tells the client explicitly whether
    # to call it, instead of the client guessing from the dice array.
    needs_bot_turn = bool(game.solo and game.phase == 'playing' and game.turn == -1)
    if game.phase == 'finished':
        _record_match_stats("backgammon", game)
        pending = _notify_opponent(game, uid, "🎲 Игра в Нарды окончена.", "finished", force=True)
    elif not game.solo and game.turn != (1 if uid == game.player1_id else -1):
        pending = _notify_opponent(
            game, uid, "🎲 Ваш ход в Нардах.", f"move:{uid}:{game.visual_seq}")
    else:
        pending = []
    save()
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
        game, err = _get_game(bg_games, code, uid)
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
            current = bg_games.get(code)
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
            _mark_active(current, uid)
            # Record the result only on the transition into 'finished';
            # repeated calls on a finished game must not count it again.
            if current.phase == 'finished' and not was_finished:
                _record_match_stats("backgammon", current)
            save()
            return {"ok": True, "state": st}
    finally:
        with _state_lock:
            if 'game' in locals() and bg_games.get(code) is game:
                game._bg_bot_turn_inflight = False

def _handle_bg_surrender(data, uid, code):
    game, err = _get_game(bg_games, code, uid)
    if err:
        return err
    if data.get("cancel_waiting") is True:
        if game.phase != "waiting":
            return {"error": "cannot_cancel_started_game"}
        if game.solo or game.player1_id != uid or game.player2_id is not None:
            return {"error": "invalid_surrender"}
        _evict_game(code, bg_games, bg_player_games)
        flush()
        return {"ok": True, "cancelled": True}
    return _surrender_game(
        bg_games, bg_player_games, code, uid,
        "🎲 Друг сдался в Нардах.", "surrender", "backgammon",
    )


# ---- Durak handlers -------------------------------------------------------
# Test seam: inject a deterministic RNG for reproducible deals.
_durak_rng_factory = None


def _get_durak_game(code, uid):
    """Look up a Durak game and verify the caller is one of its players.

    ``_get_game`` only checks that the code exists; for Durak every mutating
    route must also reject outsiders.
    """
    game = durak_games.get(code)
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


def _durak_result(game, pnum, extra=None):
    state = game.get_state(pnum, needs_bot_player=2 if game.solo else None)
    result = {
        "ok": True,
        "state": state,
        "needs_bot_turn": bool(game.solo and state.get("needs_bot_turn")),
    }
    if extra:
        result.update(extra)
    return result


def _durak_after_action(game, uid, code, pnum):
    """Shared finish/evict/notify/save tail for every Durak mutation."""
    pending = []
    if game.phase == PHASE_FINISHED:
        if not getattr(game, "_durak_stats_recorded", False):
            _record_match_stats("durak", game)
            game._durak_stats_recorded = True
        pending = _notify_opponent(
            game, uid, "🃏 Игра в Дураке окончена.", "durak_finished", force=True)
    elif not game.solo and game.is_action_player(3 - pnum):
        pending = _notify_opponent(
            game, uid, "🃏 Ваш ход в Дураке.", f"durak_turn:{game.revision}")
    _mark_active(game, uid)
    save()
    return pending


def _handle_durak_new_solo(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    all_codes = [durak_games, games, pd_games, checkers_games, bg_games]
    c = generate_unique_code(DurakGame.generate_code, all_codes)
    try:
        difficulty = int(data.get("difficulty", DEFAULT_DIFFICULTY))
    except (TypeError, ValueError):
        difficulty = DEFAULT_DIFFICULTY
    rng = _durak_rng_factory() if _durak_rng_factory else None
    game = DurakGame(c, uid, solo=True, difficulty=difficulty, rng=rng)
    game.start(uid)
    state = game.get_state(1, needs_bot_player=2)
    result = _register_new_game(durak_games, durak_player_games, game, state)
    result["needs_bot_turn"] = bool(state.get("needs_bot_turn"))
    return result


def _handle_durak_new_multi(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    all_codes = [durak_games, games, pd_games, checkers_games, bg_games]
    c = generate_unique_code(DurakGame.generate_code, all_codes)
    rng = _durak_rng_factory() if _durak_rng_factory else None
    game = DurakGame(c, uid, rng=rng)
    return _register_new_game(durak_games, durak_player_games, game, game.get_state(1))


def _handle_durak_join(data, uid, code):
    game = durak_games.get(code)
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
    durak_player_games[str(uid)] = code
    _index_active_game('durak', game)
    state = game.start(uid)
    _mark_active(game, uid)
    save()
    pending = _notify_opponent(
        game, uid, "🃏 Друг подключился. Игра в Дурака начинается!", "durak_join", force=True)
    return _durak_result(game, 2), pending


def _handle_durak_state(data, uid, code):
    game, pnum, err = _get_durak_game(code, uid)
    if err:
        return err
    _mark_active(game, uid)
    state = game.get_state(pnum, needs_bot_player=2 if game.solo else None)
    state["messages"] = _pop_in_game_messages(game, uid)
    state["voice"] = _pop_voice_messages(game, uid)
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
    if not game.solo:
        return {"error": "not_solo"}
    rev_err = _check_durak_revision(data, game)
    if rev_err:
        return rev_err
    state = game.bot_turn()
    if state is None:
        return {"error": "invalid_move"}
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
        _evict_game(code, durak_games, durak_player_games)
        flush()
        return {"ok": True, "state": state, "cancelled": True}, []
    if not getattr(game, "_durak_stats_recorded", False):
        _record_match_stats("durak", game)
        game._durak_stats_recorded = True
    pending = _notify_opponent(
        game, uid, "🃏 Соперник сдался в Дураке.", "durak_surrender", force=True)
    _mark_active(game, uid)
    flush()
    return {"ok": True, "state": state, "needs_bot_turn": False}, pending


# ---- Filler handlers ------------------------------------------------------
def _handle_filler_new_solo(data, uid, code):
    return _with_uid(uid, lambda: _do_filler_new_solo(uid))


def _do_filler_new_solo(uid):
    game_code = generate_unique_code(FillerGame.generate_code, filler_games)
    game = FillerGame(game_code, uid, solo=True)
    return _register_new_game(filler_games, filler_player_games, game, game.get_state(uid))


def _handle_filler_new_multi(data, uid, code):
    return _with_uid(uid, lambda: _do_filler_new_multi(uid))


def _do_filler_new_multi(uid):
    game_code = generate_unique_code(FillerGame.generate_code, filler_games)
    game = FillerGame(game_code, uid)
    game.phase = "waiting"
    return _register_new_game(filler_games, filler_player_games, game, game.get_state(uid))


def _handle_filler_join(data, uid, code):
    game, err = _get_game(filler_games, code, uid, allow_join=True)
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
    filler_player_games[str(uid)] = code
    _index_active_game("filler", game)
    _mark_active(game, uid)
    save()
    pending = _notify_opponent(game, uid, "🟩 Соперник присоединился к Filler. Ваш ход!", "filler_join", force=True)
    return {"ok": True, "state": game.get_state(uid)}, pending


def _handle_filler_state(data, uid, code):
    return _state_game(filler_games, code, uid, lambda game, viewer: game.get_state(viewer))


def _handle_filler_move(data, uid, code):
    game, err = _get_game(filler_games, code, uid)
    if err:
        return err
    color = data.get("color")
    if not isinstance(color, str):
        return {"error": "invalid_color"}
    state = game.move(uid, color)
    if state is None:
        return {"error": "invalid_move"}
    _mark_active(game, uid)
    if game.solo and game.phase == "playing" and game.turn == 2:
        game.bot_move()
    pending = []
    if game.phase == "finished":
        _record_match_stats("filler", game)
        pending = _notify_opponent(game, uid, "🟩 Игра Filler завершена.", "filler_finished", force=True)
    elif not game.solo:
        pending = _notify_opponent(game, uid, "🟩 Ваш ход в Filler.", f"filler_move:{game.move_count}")
    save()
    result = {"ok": True, "state": game.get_state(uid)}
    return (result, pending) if pending else result


def _handle_filler_surrender(data, uid, code):
    game, err = _get_game(filler_games, code, uid)
    if err:
        return err
    if game.phase == "finished":
        return {"ok": True, "state": game.get_state(uid), "already_finished": True}
    if game.phase == "waiting":
        _evict_game(code, filler_games, filler_player_games)
        flush()
        return {"ok": True, "cancelled": True}
    state = game.surrender(uid)
    if state is None:
        return {"error": "invalid_surrender"}
    _record_match_stats("filler", game)
    _mark_active(game, uid)
    save()
    pending = _notify_opponent(game, uid, "🟩 Соперник сдался в Filler.", "filler_surrender", force=True)
    return {"ok": True, "state": state}, pending


_HANDLERS = {
    "/api/new_solo": _handle_new_solo,
    "/api/new_multi": _handle_new_multi,
    "/api/join": _handle_join,
    "/api/state": _handle_state,
    "/api/shoot": _handle_shoot,
    "/api/place_auto": _handle_place_auto,
    "/api/confirm": _handle_confirm,
    "/api/roll_first": _handle_roll_first,
    "/api/reroll_first": _handle_reroll_first,
    "/api/bot_opening_shot": _handle_bot_opening_shot,
    "/api/upload_stake": _handle_upload_stake,
    "/api/rematch": _handle_rematch,
    "/api/surrender": _handle_surrender,
    "/api/message_opponent": _handle_message_opponent,
    "/api/voice_opponent": _handle_voice_opponent,
    "/api/active_games": _handle_active_games,
    "/api/pd_new_solo": _handle_pd_new_solo,
    "/api/pd_new_multi": _handle_pd_new_multi,
    "/api/pd_join": _handle_pd_join,
    "/api/pd_roll_first": _handle_pd_roll_first,
    "/api/pd_reroll_first": _handle_pd_reroll_first,
    "/api/pd_roll": _handle_pd_roll,
    "/api/pd_score": _handle_pd_score,
    "/api/pd_bot_turn": _handle_pd_bot_turn,
    "/api/pd_bot_score": _handle_pd_bot_score,
    "/api/pd_state": _handle_pd_state,
    "/api/pd_surrender": _handle_pd_surrender,
    "/api/bot_info": _handle_bot_info,
    "/api/stats": _handle_stats,
    "/api/reset_stats": _handle_reset_stats,
    "/api/resolve_code": _handle_resolve_code,
    "/api/prepare_invite": _handle_prepare_invite,
    "/api/checkers_new_solo": _handle_checkers_new_solo,
    "/api/checkers_new_multi": _handle_checkers_new_multi,
    "/api/checkers_join": _handle_checkers_join,
    "/api/checkers_roll_first": _handle_checkers_roll_first,
    "/api/checkers_reroll_first": _handle_checkers_reroll_first,
    "/api/checkers_state": _handle_checkers_state,
    "/api/checkers_move": _handle_checkers_move,
    "/api/checkers_bot_turn": _handle_checkers_bot_turn,
    "/api/checkers_hint": _handle_checkers_hint,
    "/api/checkers_surrender": _handle_checkers_surrender,
    "/api/bg_new_solo": _handle_bg_new_solo,
    "/api/bg_new_multi": _handle_bg_new_multi,
    "/api/bg_join": _handle_bg_join,
    "/api/bg_roll_first": _handle_bg_roll_first,
    "/api/bg_reroll_first": _handle_bg_reroll_first,
    "/api/bg_undo_first_roll": _handle_bg_undo_first_roll,
    "/api/bg_undo_move": _handle_bg_undo_move,
    "/api/bg_state": _handle_bg_state,
    "/api/bg_rematch": _handle_bg_rematch,
    "/api/bg_roll": _handle_bg_roll,
    "/api/bg_move": _handle_bg_move,
    "/api/bg_bot_turn": _handle_bg_bot_turn,
    "/api/bg_surrender": _handle_bg_surrender,
    "/api/durak_new_solo": _handle_durak_new_solo,
    "/api/durak_new_multi": _handle_durak_new_multi,
    "/api/durak_join": _handle_durak_join,
    "/api/durak_state": _handle_durak_state,
    "/api/durak_attack": _handle_durak_attack,
    "/api/durak_defend": _handle_durak_defend,
    "/api/durak_take": _handle_durak_take,
    "/api/durak_end_attack": _handle_durak_end_attack,
    "/api/durak_bot_turn": _handle_durak_bot_turn,
    "/api/durak_surrender": _handle_durak_surrender,
    "/api/filler_new_solo": _handle_filler_new_solo,
    "/api/filler_new_multi": _handle_filler_new_multi,
    "/api/filler_join": _handle_filler_join,
    "/api/filler_state": _handle_filler_state,
    "/api/filler_move": _handle_filler_move,
    "/api/filler_surrender": _handle_filler_surrender,
}

NOTIFY_PATHS = {
    "/api/join", "/api/confirm", "/api/roll_first", "/api/message_opponent", "/api/voice_opponent", "/api/rematch",
    "/api/pd_join", "/api/pd_roll_first", "/api/pd_score", "/api/pd_surrender",
    "/api/checkers_join", "/api/checkers_roll_first", "/api/checkers_move", "/api/checkers_surrender",
    "/api/bg_join", "/api/bg_roll_first", "/api/bg_reroll_first", "/api/bg_move",
    "/api/bg_surrender", "/api/bg_undo_first_roll", "/api/bg_rematch",
    "/api/durak_join", "/api/durak_attack", "/api/durak_defend",
    "/api/durak_take", "/api/durak_end_attack", "/api/durak_bot_turn",
    "/api/durak_surrender",
    "/api/filler_join", "/api/filler_move", "/api/filler_surrender",
}

# Endpoints whose expensive part is a CPU-bound AI search that can take up to
# a few seconds (Hard/Expert difficulty). Wrapping the whole handler call in
# the global STATE_LOCK -- as every other endpoint above is -- would freeze
# every other game on the server for that whole duration; this used to be
# exactly what happened here. These handlers manage their own, much narrower
# locking internally instead: the lock is only held to read/validate/commit
# game state, never while the AI is actually thinking. See their docstrings
# in the Checkers/Poker Dice sections above for the exact mechanism.
#
# checkers_bot_turn still needs the notification envelope (it can end the
# game), so it's split out from the plain default-locked set below rather
# than reusing NOTIFY_PATHS, which always wraps the whole call in the lock.
UNLOCKED_NOTIFY_PATHS = {"/api/checkers_bot_turn"}
UNLOCKED_PATHS = {"/api/prepare_invite", "/api/checkers_hint", "/api/pd_bot_turn", "/api/pd_bot_score",
                  "/api/bg_bot_turn"}

# Handlers on these paths can end a strip game and must deliver the loser's
# pre-committed stake photo to the winner before the game is evicted. They
# return a 3-tuple: (response, pending_stake_or_None, pending_notifications).
STAKE_PATHS = {"/api/shoot", "/api/surrender"}

# Server-side validation bounds for a strip stake photo before it is persisted
# to game.strip_stakes[pnum] and forwarded to Telegram (strip.py). The frontend
# compresses stakes to an 800px JPEG, so legit photos sit well under this cap;
# the cap only bounds abuse (memory/disk exhaustion and junk in the send path).
MAX_STAKE_PHOTO_BYTES = 2 * 1024 * 1024
ALLOWED_STAKE_MIME_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}

# Endpoints that don't act on behalf of a specific authenticated player and
# so don't need init_data verification.
_NO_AUTH_PATHS = {"/api/bot_info", "/api/resolve_code"}


# --- Rate limiting: tiny in-process sliding-window limiter (p3-rate-limit) ---
# Two scopes throttle abuse-prone endpoints:
#   "resolve_code"  -- repeated game-code lookups (brute-force / enumeration)
#   "auth_failed"   -- repeated unauthenticated attempts on player endpoints
# In-process only by design: state resets on deploy and is per-instance in a
# multi-instance deploy (no shared external store). The clock is monkeypatch-
# able via _rate_limit_clock for deterministic tests, and a plain
# threading.Lock guards the state (ThreadingHTTPServer -> concurrent requests).
# See "Runtime risk" in .agent_artifacts/orchestration-scenario.md.
RATE_LIMIT_WINDOW_SECONDS = 60.0
RESOLVE_CODE_MAX_PER_WINDOW = 30
AUTH_FAILURE_MAX_PER_WINDOW = 30
RATE_LIMIT_MAX_TRACKED_KEYS = 10000

# (scope, client_ip) -> list[float] hit timestamps within the sliding window.
_rate_limit_state = OrderedDict()
_rate_limit_lock = threading.Lock()
_rate_limit_clock = time.monotonic


def _rate_limit_exceeded(scope, key, limit):
    """Return True when ``key`` has exceeded ``limit`` hits in the current
    sliding window for ``scope``; otherwise record a hit and return False.

    A falsy ``key`` (e.g. ``client_ip=None``) is never blocked and never
    counted: unattributable requests fail open. Memory is bounded by
    ``RATE_LIMIT_MAX_TRACKED_KEYS`` -- stale keys (no hits in-window) are
    pruned first, and if the dict is still over the cap it is cleared entirely
    (fail-open) with a warning logged.
    """
    if not key:
        return False
    now = _rate_limit_clock()
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    state_key = (scope, key)
    with _rate_limit_lock:
        hits = _rate_limit_state.get(state_key)
        if hits is None:
            hits = deque()
            _rate_limit_state[state_key] = hits
        else:
            _rate_limit_state.move_to_end(state_key)
        while hits and hits[0] <= cutoff:
            hits.popleft()
        # Keep only enough history to distinguish an allowed request from a
        # limited one. This also bounds memory for a single abusive key.
        if len(hits) <= limit:
            hits.append(now)
        while len(_rate_limit_state) > RATE_LIMIT_MAX_TRACKED_KEYS:
            _rate_limit_state.popitem(last=False)
        return len(hits) > limit


def _split_notification_result(out):
    """Handlers with notifications return ``(response, pending_messages)``."""
    if isinstance(out, tuple) and len(out) == 2 and isinstance(out[1], list):
        return out
    return out, []


def handle_api(path, body, client_ip=None):
    # Opportunistic garbage-collection of finished games: runs on the hot
    # request path, throttled to once per GAME_SWEEP_INTERVAL_SECONDS, and
    # placed here -- before any lock is acquired and before body parsing -- so
    # it can't deadlock and never makes a request wait on persistence.
    _maybe_sweep_finished_games()
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        return {"error": "invalid_request"}
    if path in ("/api/new_solo", "/api/new_multi") and "strip" in data and type(data["strip"]) is not bool:
        return {"error": "invalid_strip"}
    code = data.get("code")
    if code is not None and not isinstance(code, str):
        return {"error": "invalid_code"}
    if path in ('/api/new_solo', '/api/pd_new_solo', '/api/checkers_new_solo',
                '/api/bg_new_solo', '/api/durak_new_solo') and 'difficulty' in data:
        value = data['difficulty']
        if isinstance(value, str) and value in ('1', '2', '3', '4', '5'):
            value = int(value)
        if type(value) is not int or value not in range(1, 6):
            return {"error": "invalid_difficulty"}
        data['difficulty'] = value

    if path == '/api/session':
        if (getattr(config, 'SKIP_TELEGRAM_AUTH', False)
                and not data.get('session_token') and not data.get('init_data')):
            # Explicit local-development mode: let a developer mint the same
            # short-lived client session from a supplied test uid. This branch
            # is unreachable with Telegram auth enabled and never accepts an
            # invalid signed initData as a browser fallback.
            uid = data.get('uid')
            result = issue_session(uid, config.BOT_TOKEN) if type(uid) is int and uid > 0 else None
            return {'ok': True, 'session': result} if result else {'error': 'auth_failed'}
        if data.get('session_token'):
            session, error = validate_session(data['session_token'], config.BOT_TOKEN)
            if error == 'session_expired' and data.get('init_data'):
                expired_session = _expired_session_for_verified_init_data(
                    data['session_token'], data['init_data'])
                if expired_session:
                    session, error = expired_session, None
            if error:
                if error == 'auth_failed' and _rate_limit_exceeded('auth_failed', client_ip, AUTH_FAILURE_MAX_PER_WINDOW):
                    return {'error': 'rate_limited'}
                return {'error': error}
            fresh_uid = validate_init_data(data.get('init_data', ''), config.BOT_TOKEN) if data.get('init_data') else None
            if fresh_uid is not None and fresh_uid != session['uid']:
                result = issue_session(fresh_uid, config.BOT_TOKEN)
                return {'ok': True, 'session': result} if result else {'error': 'session_expired'}
            deadline = session['deadline']
            if deadline <= int(time.time()):
                # The old absolute session has expired. Fresh signed initData
                # was checked above, so this is a new authenticated session.
                deadline = None
            result = issue_session(session['uid'], config.BOT_TOKEN, deadline)
        else:
            uid = validate_init_data(data.get('init_data', ''), config.BOT_TOKEN)
            if uid is None:
                if _rate_limit_exceeded('auth_failed', client_ip, AUTH_FAILURE_MAX_PER_WINDOW):
                    return {'error': 'rate_limited'}
                return {'error': 'auth_failed'}
            result = issue_session(uid, config.BOT_TOKEN)
        return {'ok': True, 'session': result} if result else {'error': 'session_expired'}

    handler = _HANDLERS.get(path)
    if not handler:
        return {"error": "unknown path"}

    if path in _NO_AUTH_PATHS:
        # _NO_AUTH_PATHS handlers (bot_info, resolve_code, and the uid probe)
        # never authenticate on behalf of a player, so the body's "uid" is NOT
        # an auth credential and must not be trusted: leave it None so no
        # handler can accidentally gate on it.
        uid = None
    else:
        uid = _authenticate(data)
        if uid is None:
            if data.get('session_token') and not getattr(config, 'SKIP_TELEGRAM_AUTH', False):
                _, auth_error = validate_session(data['session_token'], config.BOT_TOKEN)
                if auth_error == 'session_expired':
                    return {'error': 'session_expired'}
            # Throttle repeated failed-auth attempts per client_ip. A
            # successful auth (uid is not None) NEVER enters this branch, so
            # legitimate players are never rate-limited.
            if _rate_limit_exceeded("auth_failed", client_ip, AUTH_FAILURE_MAX_PER_WINDOW):
                return {"error": "rate_limited"}
            return {"error": "auth_failed"}

    # Throttle repeated game-code lookups per client_ip (brute-force /
    # enumeration of invite codes). Checked after auth so authenticated
    # players aren't penalised, but resolve_code is a _NO_AUTH_PATH so uid
    # here is just the body value -- the limiter is the real gate.
    if path == "/api/resolve_code":
        if _rate_limit_exceeded("resolve_code", client_ip, RESOLVE_CODE_MAX_PER_WINDOW):
            return {"error": "rate_limited"}

    if path in UNLOCKED_NOTIFY_PATHS:
        try:
            result, pending_notifications = _split_notification_result(handler(data, uid, code))
        except Exception as exc:
            logger.exception("Unhandled error in %s: %s", path, exc)
            return {"error": "internal"}
        _enqueue_notifications(pending_notifications)
        return result

    if path in UNLOCKED_PATHS:
        try:
            return handler(data, uid, code)
        except Exception as exc:
            logger.exception("Unhandled error in %s: %s", path, exc)
            return {"error": "internal"}

    if path in STAKE_PATHS:
        # The state mutation runs under the lock; the (slow) network send to
        # Telegram happens outside it so other requests are not blocked. The
        # game is evicted right after that delivery attempt (success or not)
        # instead of being left in memory/persist.json indefinitely.
        try:
            def _run_stake_handler():
                response, pending_stake, pending_notifications = handler(data, uid, code)
                # Commit queue order in the same order as the state mutations.
                # This is non-blocking (put_nowait); Telegram delivery remains
                # in the background worker after this request releases the lock.
                _enqueue_notifications(pending_notifications)
                return response, pending_stake, pending_notifications

            response, pending_stake, pending_notifications = _run_locked(
                _run_stake_handler)
        except Exception as exc:
            logger.exception("Unhandled error in %s: %s", path, exc)
            return {"error": "internal"}
        if pending_stake:
            winner_id, photo, caption = pending_stake
            game = games.get(code)
            record = getattr(game, 'stake_delivery_pending', None) if game else None
            if isinstance(record, dict):
                _deliver_stake_record(game, dict(record))
            else:
                try:
                    send_strip_photo_to_winner(winner_id, photo, caption)
                except Exception:
                    logger.exception("Failed to deliver stake photo")
            # Keep the finished game in memory so both players can opt into a
            # rematch on the same code (the game is still persisted and pruned
            # after 24h like every other finished game).
            flush()
        return response

    if path in NOTIFY_PATHS:
        try:
            def _run_notify_handler():
                result, pending_notifications = _split_notification_result(handler(data, uid, code))
                # Serialize the non-blocking queue insertion with the state
                # transition so a later turn/surrender event cannot overtake.
                _enqueue_notifications(pending_notifications)
                return result

            result = _run_locked(_run_notify_handler)
        except Exception as exc:
            logger.exception("Unhandled error in %s: %s", path, exc)
            return {"error": "internal"}
        return result

    try:
        return _run_locked(lambda: handler(data, uid, code))
    except Exception as exc:  # defensive: never let a handler crash the HTTP handler
        logger.exception("Unhandled error in %s: %s", path, exc)
        return {"error": "internal"}
