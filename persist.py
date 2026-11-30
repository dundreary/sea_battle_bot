import os
import json
import time
import logging
import threading
import tempfile

from registry import REGISTRIES, STATE_LOCK

logger = logging.getLogger(__name__)

# The registry is the single owner of every game set; reach the same dict
# objects here so persistence never depends on the API layer.
sb = REGISTRIES["sea_battle"]
pd = REGISTRIES["poker_dice"]
ck = REGISTRIES["checkers"]
bg = REGISTRIES["backgammon"]
dk = REGISTRIES["durak"]
fl = REGISTRIES["filler"]

PERSIST_PATH = os.path.join(os.path.dirname(__file__), 'data', 'persist.json')
_commit_lock = threading.Lock()
_snapshot_seq = 0
_committed_seq = 0


def _write(data):
    os.makedirs(os.path.dirname(PERSIST_PATH), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.persist-', suffix='.tmp', dir=os.path.dirname(PERSIST_PATH))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            # Compact JSON avoids spending time emitting whitespace in the
            # frequent full-state snapshot; the schema is unchanged.
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'), default=str)
        os.replace(tmp, PERSIST_PATH)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read():
    try:
        with open(PERSIST_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        logger.warning("Could not read persisted state: %s", exc)
        return None


MAX_AGE = 86400  # 24 hours


def _serialize_games(games_dict, to_dict_fn):
    result = {}
    for code, game in games_dict.items():
        try:
            result[code] = to_dict_fn(game)
        except Exception:
            logger.exception("Failed to serialize game %s", code)
    return result


def _deserialize_games(data_dict, from_dict_fn, check_age=True):
    if not isinstance(data_dict, dict):
        logger.warning("Ignoring malformed persisted game collection")
        return {}
    now = time.time()
    games = {}
    for code, gdata in data_dict.items():
        try:
            # Expired terminal records can be discarded from their compact
            # persisted envelope without constructing a full game object.
            # Missing/invalid timestamps fall through to the legacy object
            # path so older save formats retain their existing semantics.
            if check_age and isinstance(gdata, dict) and gdata.get('phase') in ('finished', 'cancelled'):
                saved_at = gdata.get('finished_at') or gdata.get('created_at')
                if type(saved_at) in (int, float) and now - saved_at >= MAX_AGE:
                    continue
            game = from_dict_fn(gdata)
            if not check_age:
                games[code] = game
            else:
                created = (getattr(game, 'finished_at', 0) or 0) or getattr(game, 'created_at', 0)
                age = now - created
                if (0 <= age < MAX_AGE or
                        gdata.get('phase') not in ('finished', 'cancelled')):
                    games[code] = game
        except Exception:
            logger.exception("Failed to deserialize game %s", code)
    return games


def _cleanup_stale_player_games(player_games, valid_codes):
    for uid, code in list(player_games.items()):
        if code not in valid_codes:
            del player_games[uid]


def save():
    """Mark state dirty; a background thread persists it shortly.

    Keeping the serialization + disk write off the request path means a single
    HTTP handler never blocks on dumping every active game.
    """
    global _dirty
    with _dirty_lock:
        _dirty = True
        _flush_event.set()


def flush():
    """Synchronously persist current state.

    Use before evicting a game or shutting down, where the on-disk state must
    be up to date immediately (e.g. so a surrendered game does not reappear).
    """
    global _dirty
    with _dirty_lock:
        _dirty = False
    try:
        _dump()
    except Exception:
        with _dirty_lock:
            _dirty = True
        raise


def _dump():
    global _snapshot_seq, _committed_seq
    with STATE_LOCK:
        import stats
        data = {
            'version': 1,
            'saved_at': time.time(),
            'api_games': _serialize_games(sb.games, lambda g: g.to_dict()),
            'api_player_games': {str(k): v for k, v in sb.player_games.items()},
            'checkers_games': _serialize_games(ck.games, lambda g: g.to_dict()),
            'checkers_player_games': {str(k): v for k, v in ck.player_games.items()},
            'poker_dice_games': _serialize_games(pd.games, lambda g: g.to_dict()),
            'poker_dice_player_games': {str(k): v for k, v in pd.player_games.items()},
            'backgammon_games': _serialize_games(bg.games, lambda g: g.to_dict()),
            'backgammon_player_games': {str(k): v for k, v in bg.player_games.items()},
            'durak_games': _serialize_games(dk.games, lambda g: g.to_dict()),
            'durak_player_games': {str(k): v for k, v in dk.player_games.items()},
            'filler_games': _serialize_games(fl.games, lambda g: g.to_dict()),
            'filler_player_games': {str(k): v for k, v in fl.player_games.items()},
            'stats': stats.snapshot_for_persist(),
        }
        # Game serializers already materialize detached JSON-ready lists/maps,
        # and stats was copied above while STATE_LOCK is held. A second deep
        # copy here duplicated the entire live snapshot before every write.
        _snapshot_seq += 1
        snapshot_seq = _snapshot_seq
    with _commit_lock:
        if snapshot_seq <= _committed_seq:
            return
        _write(data)
        _committed_seq = snapshot_seq


_dirty = False
_dirty_lock = threading.Lock()
_flush_event = threading.Event()
PERSIST_INTERVAL = 1.5
PERSIST_RETRY_DELAY = 1.0


def _persistence_worker():
    global _dirty
    while True:
        _flush_event.wait()
        # Coalesce a burst of save() calls into one full snapshot. The fixed
        # window starts at the first save, so a continuous stream cannot
        # postpone persistence forever.
        deadline = time.monotonic() + PERSIST_INTERVAL
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _flush_event.wait(remaining)
            _flush_event.clear()
        with _dirty_lock:
            if not _dirty:
                continue
            _dirty = False
        try:
            _dump()
        except Exception:
            with _dirty_lock:
                _dirty = True
            logger.exception("Failed to persist state; retrying")
            # The event was cleared before this attempt. Re-signal after a
            # short backoff so a transient disk failure retries even when no
            # later game action calls save().
            time.sleep(PERSIST_RETRY_DELAY)
            _flush_event.set()


threading.Thread(target=_persistence_worker, name="persistence", daemon=True).start()


def load():
    from game import Game
    from checkers import CheckersGame
    from poker_dice import PokerDiceGame
    from backgammon import BackgammonGame
    from durak import DurakGame
    from filler import FillerGame
    import stats

    data = _read()
    if not data:
        return
    if not isinstance(data, dict) or data.get('version', 1) != 1:
        logger.error("Unsupported or invalid persistence format")
        return

    def mapping(key):
        value = data.get(key, {})
        if not isinstance(value, dict):
            logger.warning("Ignoring malformed persisted field %s", key)
            return {}
        return value

    stats.load_from_dict(data.get('stats'))

    sb.games.clear()
    sb.games.update(_deserialize_games(mapping('api_games'), Game.from_dict))
    sb.player_games.clear()
    sb.player_games.update(mapping('api_player_games'))
    _cleanup_stale_player_games(sb.player_games, set(sb.games.keys()))

    ck.games.clear()
    ck.games.update(_deserialize_games(mapping('checkers_games'), CheckersGame.from_dict))
    ck.player_games.clear()
    ck.player_games.update(mapping('checkers_player_games'))
    _cleanup_stale_player_games(ck.player_games, set(ck.games.keys()))

    pd.games.clear()
    pd.games.update(_deserialize_games(
        mapping('poker_dice_games'),
        PokerDiceGame.from_dict,
    ))
    pd.player_games.clear()
    pd.player_games.update(mapping('poker_dice_player_games'))
    _cleanup_stale_player_games(pd.player_games, set(pd.games.keys()))

    bg.games.clear()
    bg.games.update(_deserialize_games(
        mapping('backgammon_games'),
        BackgammonGame.from_dict,
    ))
    bg.player_games.clear()
    bg.player_games.update(mapping('backgammon_player_games'))
    _cleanup_stale_player_games(bg.player_games, set(bg.games.keys()))

    dk.games.clear()
    dk.games.update(_deserialize_games(mapping('durak_games'), DurakGame.from_dict))
    dk.player_games.clear()
    dk.player_games.update(mapping('durak_player_games'))
    _cleanup_stale_player_games(dk.player_games, set(dk.games.keys()))

    fl.games.clear()
    fl.games.update(_deserialize_games(mapping('filler_games'), FillerGame.from_dict))
    fl.player_games.clear()
    fl.player_games.update(mapping('filler_player_games'))
    _cleanup_stale_player_games(fl.player_games, set(fl.games.keys()))


