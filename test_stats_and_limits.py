"""StatsAndLimit tests (moved out of test_audit_fixes.py)."""
import unittest
from unittest.mock import patch


class StatsAndLimitTests(unittest.TestCase):
    def test_stats_fresh_record_only_created_for_new_uid(self):
        import stats
        previous = dict(stats._stats)
        stats._stats.clear()
        try:
            with patch.object(stats, '_fresh_record', wraps=stats._fresh_record) as fresh:
                for i in range(20):
                    stats._record_one('checkers', f'G{i}', 123, 'win', 456, False)
                self.assertEqual(fresh.call_count, 1)
                self.assertEqual(stats._stats['123']['wins'], 20)
        finally:
            stats._stats.clear()
            stats._stats.update(previous)

    def test_stats_response_shallow_copies_nested_records(self):
        import stats
        key = '987654321'
        previous = stats._stats.pop(key, None)
        try:
            stats.record_match('checkers', 'COPY1', int(key), 0, True, 'win')
            result = stats.get_stats(key)
            result['by_game']['checkers']['wins'] = 99
            result['history'][0]['code'] = 'MUTATED'
            self.assertEqual(stats._stats[key]['by_game']['checkers']['wins'], 1)
            self.assertEqual(stats._stats[key]['history'][0]['code'], 'COPY1')
        finally:
            stats._stats.pop(key, None)
            if previous is not None:
                stats._stats[key] = previous

    def test_checkers_surrender_before_opponent_joins_does_not_finish_or_record_stats(self):
        import api
        from checkers import CheckersGame
        code, uid = 'CKWAIT', 123456
        game = CheckersGame(code, uid, solo=False)
        with patch.dict(api.checkers_games, {code: game}), \
             patch.object(api, 'save'), \
             patch.object(api, '_record_match_stats') as record, \
             patch.object(api, '_notify_opponent') as notify:
            result = api._handle_checkers_surrender({'code': code}, uid, code)
        self.assertEqual(result, {'error': 'opponent_not_joined'})
        self.assertEqual(game.phase, 'playing')
        self.assertIsNone(game.winner)
        record.assert_not_called()
        notify.assert_not_called()

    def test_message_rate_limit_recovers_from_wall_clock_rollback(self):
        import api
        class Game:
            code = 'CLOCK'
            player1_id, player2_id = 1, 2
            solo = False
            phase = 'playing'
            def __init__(self):
                self.last_message_sent = {}
                self.in_game_messages = []
            def opponent_id(self, uid): return 2
            def player_num(self, uid): return 1
        game = Game()
        with patch.object(api, '_get_game', return_value=(game, None)), \
                patch.object(api, '_notify_recipient', return_value=[]), patch.object(api, 'save'), \
                patch.object(api, '_message_wall_clock', side_effect=[100, 90, 90]), \
                patch.object(api, '_message_monotonic_clock', side_effect=[10, 10.5, 13.1]):
            first = api._handle_message_opponent({'message': 'one'}, 1, 'CLOCK')
            blocked = api._handle_message_opponent({'message': 'two'}, 1, 'CLOCK')
            allowed = api._handle_message_opponent({'message': 'three'}, 1, 'CLOCK')
        self.assertEqual(first[0]['ok'], True)
        self.assertEqual(blocked['error'], 'message_rate_limited')
        self.assertEqual(allowed[0]['ok'], True)

        # A process restart drops monotonic values; a future wall timestamp
        # from before rollback is stale, not a permanent lockout.
        restored = Game()
        restored.last_message_sent = {'1': 100}
        with patch.object(api, '_get_game', return_value=(restored, None)), \
                patch.object(api, '_notify_recipient', return_value=[]), patch.object(api, 'save'), \
                patch.object(api, '_message_wall_clock', return_value=90), \
                patch.object(api, '_message_monotonic_clock', return_value=1):
            after_restart = api._handle_message_opponent({'message': 'after restart'}, 1, 'CLOCK')
        self.assertEqual(after_restart[0]['ok'], True)

    def test_message_rate_limit_survives_game_restart(self):
        import api
        from game import Game
        game = Game('MSGRL', 810, 811)
        game.phase = 'playing'
        with patch.dict(api.games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api, '_notify_recipient', return_value=[]), \
                patch('api.time.time', return_value=1000):
            first = api._handle_message_opponent(
                {'game': 'sea_battle', 'code': game.code, 'message': 'hi'}, 810, game.code)
            self.assertTrue(first[0]['ok'])
            restored = Game.from_dict(game.to_dict())
            api.games[game.code] = restored
            second = api._handle_message_opponent(
                {'game': 'sea_battle', 'code': game.code, 'message': 'again'}, 810, game.code)
            self.assertEqual(second['error'], 'message_rate_limited')
        api.games.pop(game.code, None)

    def test_rate_limiter_history_is_bounded(self):
        import api
        with patch.object(api, '_rate_limit_clock', return_value=10.0):
            with api._rate_limit_lock:
                api._rate_limit_state.clear()
            for _ in range(20_000):
                api._rate_limit_exceeded('probe', 'one-client', 30)
            history = api._rate_limit_state[('probe', 'one-client')]
            self.assertEqual(len(history), 31)
            self.assertEqual(type(history).__name__, 'deque')
        with api._rate_limit_lock:
            api._rate_limit_state.clear()


if __name__ == '__main__':
    unittest.main()
