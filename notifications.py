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
from registry import REGISTRIES

logger = logging.getLogger(__name__)

# The browser polls every two seconds. A recent poll means the player is
# already looking at the game, so a Telegram notification would be noise.
NOTIFY_SKIP_IF_ACTIVE_WITHIN = 5.0

_notification_queue: "queue.Queue" = queue.Queue(maxsize=100)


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
    try:
        import persist
        persist.save()
    except Exception:
        logger.exception('Could not persist notification delivery')


def _restored_pending():
    """Yield durable notifications saved with games before a process restart."""
    with STATE_LOCK:
        snapshot = [
            (game, [dict(entry) for entry in getattr(game, 'notification_outbox', [])])
            for registry in REGISTRIES.values()
            for game in registry.games.values()
        ]
    for game, entries in snapshot:
        for entry in entries:
            yield game, entry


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
    queued = set()
    while True:
        try:
            pending = _notification_queue.get(timeout=0.5)
        except queue.Empty:
            # Recover jobs persisted before a restart. Queue capacity remains
            # bounded; the next scan will pick up any entries left behind.
            for game, entry in _restored_pending():
                key = (id(game), entry['recipient'], entry['event_key'])
                if key not in queued and entry.get('retry_at', 0) <= time.time():
                    try:
                        _notification_queue.put_nowait(_PendingNotification(
                            entry['recipient'], entry['text'], game, entry['event_key']))
                        queued.add(key)
                    except queue.Full:
                        break
            continue
        chat_id, text = pending
        try:
            try:
                sent = send_telegram_message(chat_id, text)
            except Exception:
                logger.exception('Unexpected Telegram notification failure')
                sent = False
            if isinstance(pending, _PendingNotification):
                key = (id(pending.game), chat_id, pending.event_key)
                queued.discard(key)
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
        finally:
            _notification_queue.task_done()


threading.Thread(target=_notification_worker, name="telegram-notifications", daemon=True).start()


def _enqueue_notifications(pending):
    """Queue delivery only after releasing the state lock."""
    for item in pending:
        chat_id, text = item
        try:
            _notification_queue.put_nowait(item)
            if isinstance(item, _PendingNotification):
                import persist
                persist.save()
        except queue.Full:
            logger.warning("Telegram notification queue is full; dropping message for %s", chat_id)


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
        events = game.notification_events = set()
    if event_key in events:
        return []
    if len(events) >= 1000:
        events.discard(next(iter(events)))
    events.add(event_key)
    outbox = getattr(game, 'notification_outbox', None)
    if outbox is None:
        outbox = game.notification_outbox = []
    outbox.append({'recipient': int(recipient), 'text': text, 'event_key': str(event_key)})
    del outbox[:-500]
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
