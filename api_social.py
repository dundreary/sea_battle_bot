"""Handlers for social (split out of api.py).

Shared helpers and state are read through ``_api`` at call time, so code that
patches ``api.save``, ``api._notify_opponent`` and friends keeps working.
Import ``api`` first (it imports this module at the end of its own import).
"""
import api as _api
from durak import PHASE_FINISHED
from durak import PHASE_WAITING
from registry import REGISTRIES
from registry import STATE_LOCK as _state_lock
import base64
import binascii
import config
import stats as _stats


def _handle_message_opponent(data, uid, code):
    """Send a short Telegram notification to the opponent in a live game."""
    game_type = data.get("game", "sea_battle")
    if not isinstance(game_type, str):
        return {"ok": False, "error": "unknown_game"}
    game_sets = {
        "sea_battle": _api.games,
        "poker_dice": _api.pd_games,
        "checkers": _api.checkers_games,
        "backgammon": _api.bg_games,
        "durak": _api.durak_games,
        "filler": _api.filler_games,
    }
    games_dict = game_sets.get(game_type)
    if games_dict is None:
        return {"error": "unknown_game"}
    game, err = _api._get_game(games_dict, code, uid)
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
    now = _api._message_wall_clock()
    uid_key = str(uid)
    last_sent_mono = getattr(game, 'last_message_sent_mono', {})
    mono_now = _api._message_monotonic_clock()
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
    _api.save()
    pending = _api._notify_recipient(game, recipient, "💬 Соперник отправил сообщение в игре.", f"message:{uid}:{int(now // 3)}")
    return {"ok": True}, pending


def _handle_voice_opponent(data, uid, code):
    """Queue a short voice recording for the opponent in a live game."""
    game_type = data.get("game", "backgammon")
    games_getter = _api.VOICE_GAMES.get(game_type) if isinstance(game_type, str) else None
    if games_getter is None:
        return {"error": "unknown_game"}
    game, err = _api._get_game(games_getter(), code, uid)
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
    if mime not in _api.ALLOWED_VOICE_MIME_TYPES:
        return {"error": "invalid_voice"}
    duration = data.get("duration")
    if type(duration) not in (int, float) or not (0.3 <= duration <= _api.VOICE_MAX_SECONDS + 1):
        return {"error": "invalid_voice"}
    audio = data.get("audio", "")
    if not isinstance(audio, str) or not audio or len(audio) > (_api.VOICE_MAX_BYTES * 4) // 3 + 4:
        return {"error": "voice_too_large"}
    try:
        raw = base64.b64decode(audio, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "invalid_voice"}
    if not raw or len(raw) > _api.VOICE_MAX_BYTES:
        return {"error": "voice_too_large"}

    uid_key = str(uid)
    last_voice = getattr(game, "_voice_last_sent_mono", None)
    if not isinstance(last_voice, dict):
        last_voice = game._voice_last_sent_mono = {}
    mono_now = _api._message_monotonic_clock()
    previous = last_voice.get(uid_key)
    if type(previous) in (int, float) and mono_now - previous < _api.VOICE_MIN_INTERVAL_SECONDS:
        return {"error": "message_rate_limited"}

    recipient = game.opponent_id(uid) if hasattr(game, "opponent_id") else (
        game.player2_id if uid == game.player1_id else game.player1_id
    )
    inbox = getattr(game, "_voice_inbox", None)
    if not isinstance(inbox, list):
        inbox = game._voice_inbox = []
    if sum(1 for item in inbox if item["recipient"] == recipient) >= _api.VOICE_MAX_PENDING_PER_RECIPIENT:
        return {"error": "message_queue_full"}
    last_voice[uid_key] = mono_now
    inbox.append({
        "recipient": recipient,
        "mime": mime,
        "duration": round(float(duration), 1),
        "audio": audio,
    })
    now = _api._message_wall_clock()
    pending = _api._notify_recipient(game, recipient, "🎤 Соперник отправил голосовое сообщение.",
                                f"voice:{uid}:{int(now // _api.VOICE_MIN_INTERVAL_SECONDS)}")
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


def _add_active_game(games_list, gtype, code, game, my_turn, can_surrender=True):
    if game.phase in ('finished', 'cancelled'):
        return
    games_list.append({
        'type': gtype,
        'code': code,
        'phase': game.phase,
        'my_turn': my_turn,
        'can_surrender': can_surrender,
    })


def _handle_active_games(data, uid, code):
    if not uid:
        return {"error": "no uid"}
    games_list = []
    if not _api._active_games_index_ready:
        _api._rebuild_active_games_index()
    for game_type, game_code in _api._active_games_by_uid.get(str(uid), {}):
        g = _api._ACTIVE_GAME_MAPS[game_type].get(game_code)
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
                _add_active_game(games_list, game_type, game_code, g, g.is_action_player(pnum),
                                 g.can_surrender(pnum))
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
    _api.save()
    return {"ok": True, "stats": _stats.get_stats(uid)}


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
    lang = data.get("lang") if data.get("lang") in _api.INVITE_TEXT else "ru"
    title = _api.INVITE_GAME_TITLES[game_type][lang]
    text, descr, button = _api.INVITE_TEXT[lang]
    link = f"https://t.me/{config.BOT_USERNAME}?startapp={c}"
    result = {
        "type": "article",
        "id": f"inv_{c}",
        "title": text.format(title=title),
        "description": descr.format(title=title),
        "input_message_content": {"message_text": text.format(title=title)},
        "reply_markup": {"inline_keyboard": [[{"text": button, "url": link}]]},
    }
    prepared = _api.telegram_call("savePreparedInlineMessage", {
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
    if c in _api.games:
        return {"ok": True, "game": "sea_battle", "code": c}
    if c in _api.pd_games:
        return {"ok": True, "game": "poker_dice", "code": c}
    if c in _api.checkers_games:
        return {"ok": True, "game": "checkers", "code": c}
    if c in _api.bg_games:
        return {"ok": True, "game": "backgammon", "code": c}
    if c in _api.durak_games:
        return {"ok": True, "game": "durak", "code": c}
    if c in _api.filler_games:
        return {"ok": True, "game": "filler", "code": c}
    return {"ok": False, "error": "not_found"}
