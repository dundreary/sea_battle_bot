"""Notification tests (moved out of test_audit_fixes.py)."""
import unittest
import json
import threading
import time
from unittest.mock import patch


class NotificationTests(unittest.TestCase):
    def test_notification_recovery_indexes_only_games_with_outbox(self):
        import notifications
        from registry import REGISTRIES
        class DummyGame:
            def __init__(self, code, outbox=None):
                self.code = code
                self.notification_outbox = outbox or []
        pending = DummyGame('OUTBOX', [{'recipient': 77, 'event_key': 'evt', 'text': 'retry',
                                        'retry_at': time.time() + 3600}])
        fillers = {f'EMPTY{i}': DummyGame(f'EMPTY{i}') for i in range(1000)}
        try:
            with patch.dict(REGISTRIES['sea_battle'].games, {**fillers, pending.code: pending}):
                notifications.rebuild_outbox_index()
                restored = list(notifications._restored_pending())
                self.assertEqual([(game.code, entry['event_key']) for game, entry in restored],
                                 [('OUTBOX', 'evt')])
                self.assertEqual(set(notifications._pending_outbox_games), {id(pending)})
        finally:
            pending.notification_outbox.clear()
            notifications._track_outbox_game(pending)
            notifications.rebuild_outbox_index()

    def test_rematch_clears_stale_finished_notification_outbox(self):
        from game import Game
        game = Game('REMATCH', 901, solo=True)
        game.phase = 'finished'
        game.notification_outbox = [
            {'recipient': 901, 'text': 'old finished', 'event_key': 'finished'}]
        self.assertTrue(game.request_rematch(901))
        self.assertEqual(game.phase, 'placing')
        self.assertEqual(game.notification_outbox, [])

    def test_notification_recovery_bypasses_continuously_busy_queue(self):
        import os, subprocess, sys
        code = r'''
import queue, threading, time
original_start = threading.Thread.start
threading.Thread.start = lambda self: None
import notifications
threading.Thread.start = original_start
q = queue.Queue(maxsize=100)
notifications._notification_queue = q
for _ in range(100): q.put_nowait((999, 'filler'))
class Game: pass
game = Game()
game.notification_outbox = [{'recipient': 42, 'text': 'restored', 'event_key': 'old'}]
notifications._restored_pending = lambda: iter((game, e) for e in game.notification_outbox)
notifications._remove_outbox_item = lambda g, key, uid: setattr(g, 'notification_outbox', [])
delivered = threading.Event()
def send(uid, text):
    if text == 'restored': delivered.set()
    return True
notifications.send_telegram_message = send
stop = threading.Event()
def fill():
    while not stop.is_set():
        try: q.put_nowait((999, 'filler'))
        except queue.Full: pass
threading.Thread(target=fill, daemon=True).start()
threading.Thread(target=notifications._notification_worker, daemon=True).start()
print('restored_delivered=', delivered.wait(2))
stop.set()
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH='.agent_artifacts/deps:.')
        output = subprocess.check_output([sys.executable, '-c', code],
                                         text=True, env=env, stderr=subprocess.DEVNULL)
        self.assertEqual(output.strip(), 'restored_delivered= True')

    def test_notification_enqueue_deduplicates_concurrent_event(self):
        import os, subprocess, sys
        code = r'''
import queue, threading
original_start = threading.Thread.start
threading.Thread.start = lambda self: None
import notifications
threading.Thread.start = original_start
notifications._notification_queue = queue.Queue(maxsize=10)
import persist
persist.save = lambda: None
class Game: pass
game = Game()
item = notifications._PendingNotification(77, 'turn', game, 'move:1:1')
barrier = threading.Barrier(3)
def enqueue():
    barrier.wait()
    notifications._enqueue_notifications([item])
threads = [threading.Thread(target=enqueue) for _ in range(2)]
for thread in threads: thread.start()
barrier.wait()
for thread in threads: thread.join()
print('queued=', notifications._notification_queue.qsize())
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH='.agent_artifacts/deps:.')
        output = subprocess.check_output([sys.executable, '-c', code],
                                         text=True, env=env, stderr=subprocess.DEVNULL)
        self.assertEqual(output.strip(), 'queued= 1')

    def test_backgammon_move_notifications_use_unique_turn_key(self):
        import api
        class FakeGame:
            code = 'BGNOTIF'
            player1_id, player2_id = 815, 816
            solo = False
            phase = 'playing'
            turn = 1
            visual_seq = 0
            def player_color(self, uid): return 1 if uid == self.player1_id else -1
            def opponent_id(self, uid): return self.player2_id if uid == self.player1_id else self.player1_id
            def get_state(self, uid): return {'turn': self.turn}
            def move(self, uid, _src, _dst):
                self.visual_seq += 1
                self.turn = -1 if uid == self.player1_id else 1
                return self.get_state(uid)
        game = FakeGame()
        events = []
        with patch.dict(api.bg_games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'), \
                patch.object(api, '_notify_opponent', side_effect=lambda g,u,t,e,*a,**k: events.append(e) or []):
            for uid in (game.player1_id, game.player2_id, game.player1_id):
                api._handle_bg_move({'from': 1, 'to': 2}, uid, game.code)
        self.assertEqual(len(events), 3)
        self.assertEqual(len(set(events)), 3)

    def test_notification_event_dedup_state_is_bounded(self):
        import notifications
        class Game:
            solo = False
            notification_events = set()
            notification_outbox = []
            last_activity = {}
        game = Game()
        with patch('notifications.time.time', return_value=10_000):
            for n in range(1_200):
                notifications.notify_recipient(game, 1, 'move', f'e:{n}')
        self.assertLessEqual(len(game.notification_events), 1_000)

    def test_notification_outbox_trim_also_releases_dropped_event_keys(self):
        import notifications
        class Game:
            solo = False
            notification_events = set()
            notification_outbox = []
            last_activity = {}
        game = Game()
        with patch('notifications.time.time', return_value=10_000):
            for n in range(600):
                notifications.notify_recipient(game, 1, 'move', f'evt:{n}', force=True)
        retained = {entry['event_key'] for entry in game.notification_outbox}
        self.assertEqual(len(game.notification_outbox), 500)
        self.assertEqual(game.notification_events, retained)

    def test_notify_queue_order_matches_serialized_state_mutations(self):
        import api
        entered_first_enqueue = threading.Event()
        queued = []
        def handler(data, uid, code):
            return {'ok': True}, [(uid, data['label'])]
        def enqueue(pending):
            label = pending[0][1]
            if label == 'first':
                entered_first_enqueue.set()
                time.sleep(0.05)
            queued.append(label)
        def request(label):
            api.handle_api('/api/join', json.dumps({'code': 'ORDER', 'label': label}))
        with patch.object(api, '_authenticate', return_value=99), \
                patch.dict(api._HANDLERS, {'/api/join': handler}), \
                patch.object(api, '_enqueue_notifications', side_effect=enqueue):
            first = threading.Thread(target=request, args=('first',))
            second = threading.Thread(target=request, args=('second',))
            first.start()
            self.assertTrue(entered_first_enqueue.wait(1))
            second.start()
            first.join(1); second.join(1)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(queued, ['first', 'second'])

    def test_active_notification_event_is_consumed_once(self):
        import notifications
        class Game:
            solo = False
            notification_events = set()
            last_activity = {'7': 100}
        game = Game()
        with patch('notifications.time.time', return_value=102):
            self.assertEqual(notifications.notify_recipient(game, 7, 'move', 'evt:1'), [])
            game.last_activity['7'] = 0
            self.assertEqual(notifications.notify_recipient(game, 7, 'move', 'evt:1'), [])
        self.assertEqual(game.notification_events, {'evt:1'})

    def test_pending_notifications_survive_game_roundtrip(self):
        from game import Game
        import notifications
        game = Game('OUTBOX', 1, 2)
        game.notification_events.add('turn:2')
        game.notification_events.add('active:2')
        game.notification_outbox.append({
            'recipient': 2, 'text': 'your turn', 'event_key': 'turn:2',
            'retry_at': 1e20})
        game.last_activity['2'] = 123.0
        restored = Game.from_dict(game.to_dict())
        self.assertEqual(restored.notification_events, {'turn:2', 'active:2'})
        self.assertEqual(restored.last_activity, {'2': 123.0})
        with patch('notifications.time.time', return_value=124.0):
            self.assertEqual(notifications.notify_recipient(
                restored, 2, 'your turn', 'active:2'), [])
        from types import SimpleNamespace
        isolated = {'test': SimpleNamespace(games={restored.code: restored})}
        # The notification worker runs in the background and shares the live
        # outbox index. Keep this fixture in private index/lock/event objects
        # so rebuilding it cannot race with other tests or mutate global state.
        with patch.object(notifications, 'REGISTRIES', isolated), \
                patch.object(notifications, '_pending_outbox_games', {}), \
                patch.object(notifications, '_outbox_index_lock', threading.Lock()), \
                patch.object(notifications, '_recover_outbox', threading.Event()):
            notifications.rebuild_outbox_index()
            recovered = list(notifications._restored_pending())
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0][1]['recipient'], 2)


if __name__ == '__main__':
    unittest.main()
