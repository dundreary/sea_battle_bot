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
        p1_result = game.result_for(1)
        if p1_result is None:
            return
        if not game.solo and getattr(game, "num_players", 2) > 2:
            # With bots at the table both people can win (a bot is the durak),
            # so each person's result is recorded on its own, not mirrored.
            if not getattr(game, 'finished_at', 0):
                game.finished_at = time.time()
            _stats._record_one(game_type, game.code, game.player1_id, p1_result,
                               game.player2_id, False)
            _stats._record_one(game_type, game.code, game.player2_id, game.result_for(2),
                               game.player1_id, False)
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


def _parse_difficulty(data, allowed=(1, 2, 3, 4)):
    """Validate ``data["difficulty"]``; returns ``(value, None)`` or ``(None, error_response)``."""
    difficulty = data.get("difficulty", DEFAULT_DIFFICULTY)
    if type(difficulty) is not int or difficulty not in allowed:
        return None, {"error": "invalid_difficulty"}
    return difficulty, None


def _new_solo_game(cls, games_dict, player_games_dict, uid, difficulty, *, state_fn,
                   bot_as_player2=False, **kwargs):
    """Create and register a solo game that starts in the opening-roll phase."""
    code = generate_unique_code(cls.generate_code, games_dict)
    game = cls(code, uid, solo=True, difficulty=difficulty, **kwargs)
    if bot_as_player2:
        game.player2_id = 0
    game.phase = "roll"
    game.reset_first_roll()
    return _register_new_game(games_dict, player_games_dict, game, state_fn(game, uid))


def _new_multi_game(cls, games_dict, player_games_dict, uid, *, state_fn, **kwargs):
    """Create and register a friend game that waits for the second player."""
    code = generate_unique_code(cls.generate_code, games_dict)
    game = cls(code, uid, **kwargs)
    game.phase = "waiting"
    return _register_new_game(games_dict, player_games_dict, game, state_fn(game, uid))


def _cancel_waiting_game(data, game, code, uid, games_dict, player_games_dict):
    """Handle ``cancel_waiting`` for a friend game nobody has joined yet.

    Returns the response, or ``None`` when the request is not a cancellation.
    """
    if data.get("cancel_waiting") is not True:
        return None
    if game.phase != "waiting":
        return {"error": "cannot_cancel_started_game"}
    if game.solo or game.player1_id != uid or game.player2_id is not None:
        return {"error": "invalid_surrender"}
    _evict_game(code, games_dict, player_games_dict)
    flush()
    return {"ok": True, "cancelled": True}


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


def _roll_first_game(games_dict, code, uid, *, state_fn, first_uid_fn, notify_text,
                     needs_bot_turn_fn=None):
    """Shared opening-roll handler for poker dice, checkers and backgammon.

    ``state_fn(game, uid)`` builds the returned state, ``first_uid_fn(game)``
    names the player who moves first once the roll is decided, and
    ``needs_bot_turn_fn(game)`` (optional) adds the ``needs_bot_turn`` flag.
    """
    game, err = _get_game(games_dict, code, uid)
    if err:
        return err
    if game.phase != "roll":
        r1, r2 = game.first_roll.get(1), game.first_roll.get(2)
        if r1 is not None and r2 is not None and r1 != r2:
            res = game.roll_for_first(game.player_num(uid))
            return ({"ok": True, "state": state_fn(game, uid), "roll": res,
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
    # In solo no bot move is made here: if the bot won the roll the client
    # asks for its opening turn through the game's bot-turn endpoint.
    _mark_active(game, uid)
    save()
    pending = []
    if res.get("winner"):
        pending = _notify_recipient(game, first_uid_fn(game), notify_text, "started")
    response = {"ok": True, "state": state_fn(game, uid), "roll": res,
                "roll_resolved": bool(res.get("winner"))}
    if needs_bot_turn_fn is not None:
        response["needs_bot_turn"] = needs_bot_turn_fn(game)
    return response, pending


def _reroll_first_game(games_dict, code, uid, *, state_fn, first_uid_fn, notify_text,
                       needs_bot_turn_fn=None):
    """Shared tie-break reroll handler (see ``_roll_first_game``)."""
    game, err = _get_game(games_dict, code, uid)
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
            pending = _notify_recipient(game, first_uid_fn(game), notify_text, "started")
        response = {"ok": True, "state": state_fn(game, uid), "roll": res,
                    "roll_resolved": bool(res.get("winner"))}
        if needs_bot_turn_fn is not None:
            response["needs_bot_turn"] = needs_bot_turn_fn(game)
        return response, pending
    _mark_active(game, uid)
    save()
    return {"ok": True, "state": state_fn(game, uid)}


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


def _checkers_bot_to_move(game):
    """Whether the solo bot owns the current color after the opening roll."""
    bot_color = game.player_color(0) if game.solo else None
    return bool(game.phase == "playing" and bot_color is not None and game.turn == bot_color)


# Test seam: inject a deterministic RNG for reproducible deals.
_durak_rng_factory = None


# Handlers live in api_<game>.py; they are re-exported here so ``api._handle_*`` keeps
# working for _HANDLERS and for tests.
from api_bg import (  # noqa: E402
    _handle_bg_new_solo, _do_bg_new_solo, _handle_bg_new_multi,
    _do_bg_new_multi, _handle_bg_join, _handle_bg_roll_first,
    _handle_bg_reroll_first, _handle_bg_undo_first_roll, _handle_bg_undo_move,
    _handle_bg_rematch, _handle_bg_state, _handle_bg_roll,
    _handle_bg_move, _handle_bg_bot_turn, _handle_bg_surrender,
)
from api_checkers import (  # noqa: E402
    _handle_checkers_new_solo, _do_checkers_new_solo, _handle_checkers_new_multi,
    _do_checkers_new_multi, _handle_checkers_join, _handle_checkers_roll_first,
    _handle_checkers_reroll_first, _handle_checkers_state, _checkers_ai_difficulty,
    _handle_checkers_move, _handle_checkers_bot_turn, _handle_checkers_surrender,
    _handle_checkers_hint,
)
from api_durak import (  # noqa: E402
    _get_durak_game, _check_durak_revision, _durak_result,
    _durak_after_action, _handle_durak_new_solo, _handle_durak_new_multi,
    _handle_durak_join, _handle_durak_state, _durak_action,
    _handle_durak_attack, _handle_durak_defend, _handle_durak_take,
    _handle_durak_end_attack, _handle_durak_bot_turn, _handle_durak_surrender,
)
from api_filler import (  # noqa: E402
    _handle_filler_new_solo, _do_filler_new_solo, _handle_filler_new_multi,
    _do_filler_new_multi, _handle_filler_join, _handle_filler_state,
    _handle_filler_move, _handle_filler_surrender,
)
from api_pd import (  # noqa: E402
    _handle_pd_new_solo, _do_pd_new_solo, _handle_pd_new_multi,
    _do_pd_new_multi, _handle_pd_join, _handle_pd_roll_first,
    _handle_pd_reroll_first, _handle_pd_roll, _handle_pd_score,
    _handle_pd_bot_turn, _handle_pd_bot_score, _handle_pd_surrender,
    _handle_pd_state,
)
from api_seabattle import (  # noqa: E402
    _handle_new_solo, _do_new_solo, _handle_new_multi,
    _do_new_multi, _handle_join, _handle_state,
    _handle_shoot, _handle_place_auto, _handle_confirm,
    _handle_roll_first, _handle_reroll_first, _handle_bot_opening_shot,
    _handle_rematch, _handle_upload_stake, _handle_surrender,
)
from api_social import (  # noqa: E402
    _handle_message_opponent, _handle_voice_opponent, _pop_voice_messages,
    _add_active_game, _handle_active_games, _handle_bot_info,
    _handle_stats, _handle_reset_stats, _handle_prepare_invite,
    _handle_resolve_code,
)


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


def _parse_body(body):
    """Decode the JSON request body; ``None`` when it is not a JSON object."""
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        data = {}
    return data if isinstance(data, dict) else None


_SOLO_DIFFICULTY_PATHS = ('/api/new_solo', '/api/pd_new_solo', '/api/checkers_new_solo',
                          '/api/bg_new_solo', '/api/durak_new_solo')


def _validate_common_fields(path, data):
    """Check the fields shared by many endpoints; returns an error response or ``None``.

    A valid ``difficulty`` is normalised to an int in ``data``.
    """
    if path in ("/api/new_solo", "/api/new_multi") and "strip" in data and type(data["strip"]) is not bool:
        return {"error": "invalid_strip"}
    code = data.get("code")
    if code is not None and not isinstance(code, str):
        return {"error": "invalid_code"}
    if path in _SOLO_DIFFICULTY_PATHS and 'difficulty' in data:
        value = data['difficulty']
        if isinstance(value, str) and value in ('1', '2', '3', '4', '5'):
            value = int(value)
        if type(value) is not int or value not in range(1, 6):
            return {"error": "invalid_difficulty"}
        data['difficulty'] = value
    return None


def _handle_session_request(data, client_ip):
    """``/api/session``: mint or renew the short-lived client session."""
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


def _resolve_uid(path, data, client_ip):
    """Authenticate the caller; returns ``(uid, error_response)``."""
    if path in _NO_AUTH_PATHS:
        # _NO_AUTH_PATHS handlers (bot_info, resolve_code, and the uid probe)
        # never authenticate on behalf of a player, so the body's "uid" is NOT
        # an auth credential and must not be trusted: leave it None so no
        # handler can accidentally gate on it.
        return None, None
    uid = _authenticate(data)
    if uid is not None:
        return uid, None
    if data.get('session_token') and not getattr(config, 'SKIP_TELEGRAM_AUTH', False):
        _, auth_error = validate_session(data['session_token'], config.BOT_TOKEN)
        if auth_error == 'session_expired':
            return None, {'error': 'session_expired'}
    # Throttle repeated failed-auth attempts per client_ip. A
    # successful auth (uid is not None) NEVER enters this branch, so
    # legitimate players are never rate-limited.
    if _rate_limit_exceeded("auth_failed", client_ip, AUTH_FAILURE_MAX_PER_WINDOW):
        return None, {"error": "rate_limited"}
    return None, {"error": "auth_failed"}


def _run_unlocked_notify(path, handler, data, uid, code):
    try:
        result, pending_notifications = _split_notification_result(handler(data, uid, code))
    except Exception as exc:
        logger.exception("Unhandled error in %s: %s", path, exc)
        return {"error": "internal"}
    _enqueue_notifications(pending_notifications)
    return result


def _run_unlocked(path, handler, data, uid, code):
    try:
        return handler(data, uid, code)
    except Exception as exc:
        logger.exception("Unhandled error in %s: %s", path, exc)
        return {"error": "internal"}


def _run_stake(path, handler, data, uid, code):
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


def _run_notify(path, handler, data, uid, code):
    try:
        def _run_notify_handler():
            result, pending_notifications = _split_notification_result(handler(data, uid, code))
            # Serialize the non-blocking queue insertion with the state
            # transition so a later turn/surrender event cannot overtake.
            _enqueue_notifications(pending_notifications)
            return result

        return _run_locked(_run_notify_handler)
    except Exception as exc:
        logger.exception("Unhandled error in %s: %s", path, exc)
        return {"error": "internal"}


def _run_handler(path, handler, data, uid, code):
    """Run ``handler`` the way its path group requires (locking, notifications, stakes)."""
    if path in UNLOCKED_NOTIFY_PATHS:
        return _run_unlocked_notify(path, handler, data, uid, code)
    if path in UNLOCKED_PATHS:
        return _run_unlocked(path, handler, data, uid, code)
    if path in STAKE_PATHS:
        return _run_stake(path, handler, data, uid, code)
    if path in NOTIFY_PATHS:
        return _run_notify(path, handler, data, uid, code)
    try:
        return _run_locked(lambda: handler(data, uid, code))
    except Exception as exc:  # defensive: never let a handler crash the HTTP handler
        logger.exception("Unhandled error in %s: %s", path, exc)
        return {"error": "internal"}


def handle_api(path, body, client_ip=None):
    # Opportunistic garbage-collection of finished games: runs on the hot
    # request path, throttled to once per GAME_SWEEP_INTERVAL_SECONDS, and
    # placed here -- before any lock is acquired and before body parsing -- so
    # it can't deadlock and never makes a request wait on persistence.
    _maybe_sweep_finished_games()
    data = _parse_body(body)
    if data is None:
        return {"error": "invalid_request"}
    error = _validate_common_fields(path, data)
    if error:
        return error
    if path == '/api/session':
        return _handle_session_request(data, client_ip)
    handler = _HANDLERS.get(path)
    if not handler:
        return {"error": "unknown path"}
    uid, error = _resolve_uid(path, data, client_ip)
    if error:
        return error
    # Throttle repeated game-code lookups per client_ip (brute-force /
    # enumeration of invite codes). Checked after auth so authenticated
    # players aren't penalised, but resolve_code is a _NO_AUTH_PATH so uid
    # here is just the body value -- the limiter is the real gate.
    if path == "/api/resolve_code":
        if _rate_limit_exceeded("resolve_code", client_ip, RESOLVE_CODE_MAX_PER_WINDOW):
            return {"error": "rate_limited"}
    return _run_handler(path, handler, data, uid, data.get("code"))
