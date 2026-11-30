"""Telegram notification delivery system.

Game handlers run on a separate HTTP thread and ask to notify a player
(e.g. "it's your turn") by enqueuing a message here. A single background
worker drains the queue so that slow network calls to Telegram never block
the request handlers that mutate game state.
"""
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request

import config
import tg_http
from registry import STATE_LOCK
from base_game import OrderedKeySet
from registry import REGISTRIES

logger = logging.getLogger(__name__)

# The browser polls every two seconds. A recent poll means the player is
# already looking at the game, so a Telegram notification would be noise.
NOTIFY_SKIP_IF_ACTIVE_WITHIN = 5.0

_notification_queue: "queue.Queue" = queue.Queue(maxsize=100)
_queued_notification_keys = set()
_queued_notification_lock = threading.Lock()
_recover_outbox = threading.Event()
_recover_outbox.set()
_pending_outbox_games = {}
_outbox_index_lock = threading.Lock()


def _track_outbox_game(game):
    """Index only games with durable messages so idle retries avoid registry scans."""
    with _outbox_index_lock:
        key = id(game)
        if getattr(game, 'notification_outbox', None):
            _pending_outbox_games[key] = game
        else:
            _pending_outbox_games.pop(key, None)


def rebuild_outbox_index():
    """Rebuild the retry index once after persisted games are restored."""
    with STATE_LOCK:
        games = [game for registry in REGISTRIES.values()
                 for game in registry.games.values()
                 if getattr(game, 'notification_outbox', None)]
    with _outbox_index_lock:
        _pending_outbox_games.clear()
        _pending_outbox_games.update((id(game), game) for game in games)


class _PendingNotification(tuple):
    def __new__(cls, recipient, text, game, event_key):
        item = super().__new__(cls, (recipient, text))
        item.game = game
        item.event_key = event_key
        return item


def _remove_outbox_item(game, event_key, recipient):
    with STATE_LOCK:
        game.notification_outbox = [
            item for item in getattr(game, 'notification_outbox', [])
            if not (item.get('event_key') == event_key and item.get('recipient') == recipient)
        ]
    _track_outbox_game(game)
    try:
        import persist
        # Removal marks a message delivered. Persist synchronously so a
        # restart cannot reload the old outbox entry and send it twice.
        persist.flush()
    except Exception:
        logger.exception('Could not persist notification delivery removal')


def _restored_pending():
    """Yield durable notifications saved with games before a process restart."""
    with _outbox_index_lock:
        indexed_games = list(_pending_outbox_games.values())
    with STATE_LOCK:
        snapshot = [
            (game, [dict(entry) for entry in getattr(game, 'notification_outbox', [])])
            for game in indexed_games
        ]
    for game, entries in snapshot:
        if not entries:
            _track_outbox_game(game)
        for entry in entries:
            yield game, entry


def _notification_key(game, recipient, event_key):
    return id(game), int(recipient), str(event_key)


def _is_stale_turn_notification(pending):
    if not isinstance(pending, _PendingNotification):
        return False
    if getattr(pending.game, 'phase', None) not in ('finished', 'cancelled'):
        return False
    text = str(pending[1]).casefold()
    return any(phrase in text for phrase in ('ваш ход', 'ваш хід', 'your turn'))


def _take_restored_pending():
    """Return one durable item directly, so a busy live queue can't starve it."""
    if not _recover_outbox.is_set():
        return None
    _recover_outbox.clear()
    now = time.time()
    for game, entry in _restored_pending():
        if entry.get('retry_at', 0) > now:
            continue
        key = _notification_key(game, entry['recipient'], entry['event_key'])
        with _queued_notification_lock:
            if key in _queued_notification_keys:
                continue
            _queued_notification_keys.add(key)
        return _PendingNotification(
            entry['recipient'], entry['text'], game, entry['event_key'])
    return None


def signal_outbox_recovery():
    """Ask the worker to retry persisted outbox entries (called after load)."""
    rebuild_outbox_index()
    _recover_outbox.set()


def send_telegram_message(chat_id, text: str) -> bool:
    """Send a text notification; delivery failures never affect a game move."""
    try:
        req = urllib.request.Request(
            f'https://api.telegram.org/bot{config.BOT_TOKEN}/sendMessage',
            data=json.dumps({"chat_id": chat_id, "text": text}).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        return tg_http.telegram_post(req)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.error("Failed to send Telegram notification: %s", exc)
        return False


def _notification_worker():
    while True:
        pending = _take_restored_pending()
        from_queue = pending is None
        if from_queue:
            try:
                pending = _notification_queue.get(timeout=0.5)
            except queue.Empty:
                _recover_outbox.set()
                continue
        chat_id, text = pending
        try:
            try:
                # A queued turn reminder becomes misleading if the game ended
                # before delivery (for example, the opponent surrendered).
                # Remove its durable outbox copy without sending it.
                sent = True if _is_stale_turn_notification(pending) else send_telegram_message(chat_id, text)
            except Exception:
                logger.exception('Unexpected Telegram notification failure')
                sent = False
            if isinstance(pending, _PendingNotification):
                key = _notification_key(pending.game, chat_id, pending.event_key)
                if sent:
                    _remove_outbox_item(pending.game, pending.event_key, chat_id)
                else:
                    with STATE_LOCK:
                        for entry in getattr(pending.game, 'notification_outbox', []):
                            if entry.get('event_key') == pending.event_key and entry.get('recipient') == chat_id:
                                entry['retry_at'] = time.time() + 30
                    try:
                        import persist
                        persist.save()
                    except Exception:
                        logger.exception('Could not persist notification retry')
                with _queued_notification_lock:
                    _queued_notification_keys.discard(key)
                _recover_outbox.set()
        finally:
            if from_queue:
                _notification_queue.task_done()


threading.Thread(target=_notification_worker, name="telegram-notifications", daemon=True).start()


def _enqueue_notifications(pending):
    """Queue pending deliveries without making a Telegram network call.

    Locked API paths may call this while holding STATE_LOCK to preserve event
    order; the worker performs all network delivery asynchronously.
    """
    for item in pending:
        chat_id, text = item
        key = None
        if isinstance(item, _PendingNotification):
            _track_outbox_game(item.game)
            key = _notification_key(item.game, chat_id, item.event_key)
            with _queued_notification_lock:
                if key in _queued_notification_keys:
                    continue
                _queued_notification_keys.add(key)
        try:
            _notification_queue.put_nowait(item)
            if isinstance(item, _PendingNotification):
                import persist
                persist.save()
        except queue.Full:
            if key is not None:
                with _queued_notification_lock:
                    _queued_notification_keys.discard(key)
                _recover_outbox.set()
            logger.warning("Telegram notification queue is full; dropping message for %s", chat_id)
            # The event key and outbox entry were committed before the
            # transient queue insertion. Persist that state even when the
            # first enqueue fails so a restart cannot lose the only copy.
            if isinstance(item, _PendingNotification):
                try:
                    import persist
                    persist.save()
                except Exception:
                    logger.exception('Could not persist notification after queue overflow')


def mark_active(game, uid):
    """Record that ``uid`` has just received and is displaying game state."""
    if uid:
        if not hasattr(game, 'last_activity'):
            game.last_activity = {}
        game.last_activity[str(uid)] = time.time()


def notify_recipient(game, recipient, text, event_key, force=False):
    """Return one deduplicated notification, unless its recipient is active."""
    if getattr(game, 'solo', False) or not recipient:
        return []
    events = getattr(game, 'notification_events', None)
    if events is None:
        events = game.notification_events = OrderedKeySet()
    if event_key in events:
        return []
    if len(events) >= 1000:
        events.discard(next(iter(events)))
    events.add(event_key)
    outbox = getattr(game, 'notification_outbox', None)
    if outbox is None:
        outbox = game.notification_outbox = []
    outbox.append({'recipient': int(recipient), 'text': text, 'event_key': str(event_key)})
    if len(outbox) > 500:
        dropped = outbox[:-500]
        del outbox[:-500]
        retained_keys = {item.get('event_key') for item in outbox}
        for item in dropped:
            dropped_key = item.get('event_key')
            if dropped_key not in retained_keys:
                events.discard(dropped_key)
    if not force:
        last_seen = getattr(game, 'last_activity', {}).get(str(recipient), 0)
        if time.time() - last_seen < NOTIFY_SKIP_IF_ACTIVE_WITHIN:
            outbox.pop()
            return []
    return [_PendingNotification(recipient, text, game, event_key)]


def notify_opponent(game, uid, text, event_key, force=False):
    opponent_id = game.opponent_id(uid) if hasattr(game, 'opponent_id') else (
        game.player2_id if uid == game.player1_id else game.player1_id
    )
    return notify_recipient(game, opponent_id, text, event_key, force=force)
