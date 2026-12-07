"""Persistence tests (moved out of test_audit_fixes.py)."""
import unittest
from unittest.mock import patch
import persist


class PersistenceTests(unittest.TestCase):
    def test_stats_persist_snapshot_detaches_schema_without_nested_values(self):
        import stats
        key = 'PERSIST_SNAPSHOT_TEST'
        previous = stats._stats.get(key)
        stats._stats[key] = {
            'wins': 2, 'losses': 1, 'draws': 0,
            'by_game': {'durak': {'wins': 2, 'losses': 1, 'draws': 0}},
            'history': [{'game': 'durak', 'code': 'OLD', 'result': 'win', 'extra': {'mutable': True}}],
        }
        try:
            snapshot = stats.snapshot_for_persist()
            snapshot[key]['history'][0]['code'] = 'CHANGED'
            self.assertEqual(stats._stats[key]['history'][0]['code'], 'OLD')
            self.assertNotIn('extra', snapshot[key]['history'][0])
            snapshot[key]['by_game']['durak']['wins'] = 99
            self.assertEqual(stats._stats[key]['by_game']['durak']['wins'], 2)
        finally:
            if previous is None:
                stats._stats.pop(key, None)
            else:
                stats._stats[key] = previous

    def test_persist_skips_expired_terminal_records_before_deserializing(self):
        from types import SimpleNamespace
        import persist
        now = 2_000_000
        source = {
            'expired': {'phase': 'finished', 'finished_at': now - persist.MAX_AGE - 1},
            'active': {'phase': 'playing', 'created_at': now - persist.MAX_AGE * 4},
            'recent': {'phase': 'finished', 'finished_at': now - 10},
        }
        calls = []
        def restore(data):
            calls.append(data['phase'])
            return SimpleNamespace(phase=data['phase'], finished_at=data.get('finished_at'),
                                   created_at=data.get('created_at', now))
        with patch('persist.time.time', return_value=now):
            restored = persist._deserialize_games(source, restore)
        self.assertEqual(calls, ['playing', 'finished'])
        self.assertEqual(set(restored), {'active', 'recent'})

    def test_strip_stake_delivery_is_persisted_and_retried(self):
        import api
        from game import Game
        game = Game('STAKER', 901, 902, strip=True)
        game.stake_delivery_pending = {
            'id': 'STAKER:1:902', 'winner_id': 902,
            'photo': 'data:image/jpeg;base64,eA==', 'caption': 'lost',
        }
        restored = Game.from_dict(game.to_dict())
        self.assertEqual(restored.stake_delivery_pending, game.stake_delivery_pending)
        with patch.dict(api.games, {game.code: game}), patch.object(api, 'flush'), \
                patch.object(api, 'send_strip_photo_to_winner', return_value=True) as send:
            self.assertTrue(api._deliver_stake_record(game, dict(game.stake_delivery_pending)))
            self.assertIsNone(game.stake_delivery_pending)
            send.assert_called_once_with(902, 'data:image/jpeg;base64,eA==', 'lost')

    def test_persist_read_ignores_unreadable_files(self):
        import os, tempfile
        original_path = persist.PERSIST_PATH
        fd, path = tempfile.mkstemp(prefix='codex-persist-bad-')
        os.close(fd)
        try:
            persist.PERSIST_PATH = path
            with open(path, 'wb') as f:
                f.write(b'\xff')
            self.assertIsNone(persist._read())
            os.unlink(path)
            os.mkdir(path)
            self.assertIsNone(persist._read())
        finally:
            persist.PERSIST_PATH = original_path
            if os.path.isdir(path): os.rmdir(path)
            elif os.path.exists(path): os.unlink(path)

    def test_persist_load_skips_malformed_collections(self):
        import os, subprocess, sys
        code = r'''
import persist
persist._read = lambda: {'version': 1, 'api_games': [], 'api_player_games': None}
persist.load()
print('load=ok')
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH='.agent_artifacts/deps:.')
        output = subprocess.check_output([sys.executable, '-c', code],
                                         text=True, env=env, stderr=subprocess.DEVNULL)
        self.assertEqual(output.strip(), 'load=ok')

    def test_notification_delivery_removal_flushes_persisted_outbox(self):
        import notifications
        import persist as persist_module
        class Game:
            notification_outbox = [{'recipient': 77, 'text': 'turn', 'event_key': 'evt'}]
        game = Game()
        with patch.object(persist_module, 'save') as save, \
                patch.object(persist_module, 'flush') as flush:
            notifications._remove_outbox_item(game, 'evt', 77)
        self.assertEqual(game.notification_outbox, [])
        flush.assert_called_once_with()
        save.assert_not_called()

    def test_persist_retries_after_transient_write_failure(self):
        import os, subprocess, sys
        code = r'''
import threading, time, persist
persist.PERSIST_INTERVAL = 0.01
persist.PERSIST_RETRY_DELAY = 0.01
attempts = [0]
done = threading.Event()
def write(_data):
    attempts[0] += 1
    if attempts[0] == 1:
        raise OSError('injected transient failure')
    done.set()
persist._write = write
persist.save()
if not done.wait(2):
    print('timeout', attempts[0], persist._dirty)
else:
    print(attempts[0], persist._dirty)
'''
        env = dict(os.environ, BOT_TOKEN='test')
        output = subprocess.check_output([sys.executable, '-c', code],
                                         text=True, env=env, stderr=subprocess.DEVNULL)
        self.assertEqual(output.strip(), '2 False')

    def test_persist_prunes_future_finished_games(self):
        class Dummy:
            created_at = 2_000_000_000
            finished_at = 2_000_000_001
        with patch('persist.time.time', return_value=1_900_000_000):
            self.assertEqual(persist._deserialize_games(
                {'FUTURE': {'phase': 'finished'}}, lambda _: Dummy()
            ), {})

    def test_persist_keeps_active_game_when_wall_clock_is_behind(self):
        class Dummy:
            created_at = 2_000_000_000
            finished_at = 0
        with patch('persist.time.time', return_value=1_900_000_000):
            restored = persist._deserialize_games(
                {'ACTIVE': {'phase': 'playing'}}, lambda _: Dummy())
        self.assertIn('ACTIVE', restored)

    def test_evict_game_removes_only_its_players(self):
        import api
        from game import Game
        game = Game('EVICT', 31, 32)
        games_dict = {game.code: game}
        player_map = {'31': game.code, 32: game.code, '99': 'OTHER'}
        api._evict_game(game.code, games_dict, player_map)
        self.assertEqual(games_dict, {})
        self.assertEqual(player_map, {'99': 'OTHER'})

    def test_notification_outbox_is_persisted_when_queue_is_full(self):
        import queue
        import notifications
        from game import Game
        game = Game('NQFULL', 501, 502)
        pending = notifications.notify_recipient(
            game, 502, 'Your turn', 'turn:overflow', force=True)
        self.assertEqual(len(pending), 1)
        with patch.object(notifications._notification_queue, 'put_nowait',
                          side_effect=queue.Full), patch('persist.save') as save:
            notifications._enqueue_notifications(pending)
        self.assertEqual(len(game.notification_outbox), 1)
        self.assertIn('turn:overflow', game.notification_events)
        save.assert_called_once_with()

    def test_sweep_uses_monotonic_clock_when_wall_clock_moves_backward(self):
        import api
        from game import Game
        now = [100_000.0]
        interval = [1000.0]
        game = Game('CLOCK01', 701, 702)
        game.phase = 'finished'
        game.finished_at = now[0] - api.FINISHED_GAME_TTL_SECONDS - 1
        api.games[game.code] = game
        api.player_games[str(game.player1_id)] = game.code
        old_last = api._last_game_sweep_interval
        old_wall_last = api._last_game_sweep
        old_wall = api._game_sweep_clock
        old_interval = api._game_sweep_interval_clock
        old_save = api.save
        try:
            api._last_game_sweep_interval = 0
            api._game_sweep_clock = lambda: now[0]
            api._game_sweep_interval_clock = lambda: interval[0]
            api.save = lambda: None
            self.assertTrue(api._maybe_sweep_finished_games())
            self.assertNotIn(game.code, api.games)
            game = Game('CLOCK02', 703, 704)
            game.phase = 'finished'
            game.finished_at = now[0] - api.FINISHED_GAME_TTL_SECONDS - 1
            api.games[game.code] = game
            api.player_games[str(game.player1_id)] = game.code
            now[0] = 90_000.0  # Wall clock moved back; monotonic interval still advances.
            interval[0] += api.GAME_SWEEP_INTERVAL_SECONDS + 1
            self.assertTrue(api._maybe_sweep_finished_games())
        finally:
            api._last_game_sweep_interval = old_last
            api._last_game_sweep = old_wall_last
            api._game_sweep_clock = old_wall
            api._game_sweep_interval_clock = old_interval
            api.save = old_save
            for code in ('CLOCK01', 'CLOCK02'):
                api.games.pop(code, None)
            for uid in ('701', '702', '703', '704'):
                api.player_games.pop(uid, None)


if __name__ == '__main__':
    unittest.main()
