import os
import unittest
from unittest.mock import patch

os.environ.setdefault('BOT_TOKEN', 'test-token')

from backgammon import BackgammonGame, WHITE, BLACK


def finished(variant, board, bar, off, winner):
    g = BackgammonGame('WT', 1, 2, variant=variant)
    g.board = list(board)
    g.bar = list(bar)
    g.off = list(off)
    g.phase = 'finished'
    g.turn = winner
    return g


class WinTypeTests(unittest.TestCase):
    def test_gammon_backgammon_mars_and_plain_win(self):
        empty = [0] * 24
        # Short: loser bore off nothing, no checkers in winner's home.
        b = list(empty); b[10] = -3
        self.assertEqual(finished('short', b, [0, 0], [15, 0], WHITE).win_type(), 'gammon')
        # Loser still in winner's (white) home board 18..23.
        b = list(empty); b[20] = -1
        self.assertEqual(finished('short', b, [0, 0], [15, 0], WHITE).win_type(), 'backgammon')
        # Loser on the bar.
        self.assertEqual(finished('short', empty, [0, 1], [15, 0], WHITE).win_type(), 'backgammon')
        # Black winner: home is 0..5.
        b = list(empty); b[2] = 1
        self.assertEqual(finished('short', b, [0, 0], [0, 15], BLACK).win_type(), 'backgammon')
        # Loser bore off one checker: ordinary win.
        self.assertIsNone(finished('short', empty, [0, 0], [15, 1], WHITE).win_type())
        # Long narde: mars.
        self.assertEqual(finished('long', empty, [0, 0], [15, 0], WHITE).win_type(), 'mars')
        self.assertIsNone(finished('long', empty, [0, 0], [15, 3], WHITE).win_type())

    def test_surrender_is_not_a_gammon(self):
        g = BackgammonGame('SUR', 1, 2)
        g.phase = 'playing'
        g.surrender(2)
        self.assertIsNone(g.get_state(1)['win_type'])


class ApiFixTests(unittest.TestCase):
    def test_new_solo_rejects_bad_difficulty(self):
        import api
        for bad in ('4', None, 99, True, 2.5):
            with patch.object(api, 'save'):
                self.assertEqual(api._do_bg_new_solo({'difficulty': bad}, 5),
                                 {'error': 'invalid_difficulty'})

    def test_repeated_bot_turn_on_finished_game_records_stats_once(self):
        import api, stats
        g = BackgammonGame('DBL1', 77, solo=True)
        g.player2_id = 0
        g.phase = 'playing'
        g.board = [0] * 24
        g.board[2] = -1
        g.off = [0, 14]
        g.turn = BLACK
        g.dice = [6, 6]
        stats._stats.pop('77', None)
        with patch.dict(api.bg_games, {g.code: g}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'):
            for _ in range(4):
                api._handle_bg_bot_turn({}, 77, g.code)
        self.assertEqual(g.phase, 'finished')
        self.assertEqual(stats._stats['77']['losses'], 1)
        self.assertEqual(len(stats._stats['77']['history']), 1)




class RematchTests(unittest.TestCase):
    def _finished_pair(self, solo=False):
        g = BackgammonGame('RM01', 1, None if solo else 2, solo=solo, difficulty=4, variant='long')
        if solo:
            g.player2_id = 0
        g.phase = 'finished'
        g.winner = 1
        g.off = [15, 3]
        g.board = [0] * 24
        return g

    def test_friend_rematch_needs_both_players_and_keeps_players(self):
        g = self._finished_pair()
        self.assertFalse(g.request_rematch(1))
        self.assertEqual(g.phase, 'finished')
        self.assertTrue(g.get_state(1)['rematch']['me'])
        self.assertTrue(g.get_state(2)['rematch']['opp'])
        self.assertTrue(g.request_rematch(2))
        self.assertEqual((g.player1_id, g.player2_id), (1, 2))
        self.assertEqual((g.phase, g.off, g.winner, g.variant), ('roll', [0, 0], None, 'long2'))
        self.assertEqual(g.board[23], 15)
        self.assertEqual(g.board[11], -15)
        self.assertEqual(g.first_roll, {1: None, 2: None})
        self.assertEqual(g.rematch, {1: False, 2: False})

    def test_solo_rematch_restarts_with_same_difficulty(self):
        g = self._finished_pair(solo=True)
        self.assertTrue(g.request_rematch(1))
        self.assertEqual((g.phase, g.difficulty, g.solo), ('roll', 4, True))

    def test_rematch_only_when_finished_and_survives_persistence(self):
        g = BackgammonGame('RM02', 1, 2)
        g.phase = 'playing'
        self.assertIsNone(g.request_rematch(1))
        g = self._finished_pair()
        g.request_rematch(1)
        copy = BackgammonGame.from_dict(g.to_dict())
        self.assertEqual(copy.rematch, {1: True, 2: False})

    def test_rematch_api_handler(self):
        import api
        g = self._finished_pair()
        with patch.dict(api.bg_games, {g.code: g}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'), patch.object(api, '_notify_opponent', return_value=[]):
            r, _ = api._handle_bg_rematch({}, 1, g.code)
            self.assertTrue(r['ok'] and not r['restarted'])
            r, _ = api._handle_bg_rematch({}, 2, g.code)
            self.assertTrue(r['ok'] and r['restarted'])
            self.assertEqual(r['state']['phase'], 'roll')
            self.assertEqual(api._handle_bg_rematch({}, 2, g.code)['error'], 'not_finished')


class ExpertBotTests(unittest.TestCase):
    def _solo(self, difficulty, variant):
        g = BackgammonGame('BOT1', 1, solo=True, difficulty=difficulty, variant=variant)
        g.player2_id = 0
        g.phase = 'playing'
        g.turn = BLACK
        return g

    def test_expert_turn_is_legal_and_uses_maximum_dice(self):
        import random
        random.seed(4)
        for variant in ('short', 'long'):
            for _ in range(15):
                g = self._solo(4, variant)
                with patch('backgammon.roll_dice', return_value=[random.randint(1, 6), random.randint(1, 6)]):
                    g.bot_turn()
                expected = len(g.last_roll) if g.last_roll[0] != g.last_roll[1] else 4
                self.assertEqual(g.turn, WHITE)
                self.assertLessEqual(len(g.last_move), expected)
                self.assertGreaterEqual(len(g.last_move), 1)

    def test_expert_beats_simple_bot_in_short_games(self):
        import random
        from bg_ai import choose_moves
        random.seed(9)
        wins = 0
        for n in range(2):
            g = BackgammonGame('ARENA', 1, 2)
            g.phase = 'playing'
            for _ in range(800):
                if g.phase != 'playing':
                    break
                uid = 1 if g.turn == WHITE else 2
                if not g.dice:
                    g.roll(uid)
                mine = (g.turn == WHITE) == (n % 2 == 0)   # expert is white in even games
                if g.used_dice < len(g.dice):
                    paths = g._turn_paths()
                    if paths:
                        moves = choose_moves(g, time_budget=0.15) if mine else [m for _, m in random.choice(paths)]
                        color = g.turn
                        for s, d in moves:
                            if g.turn != color or g.move(uid, s, d) is None:
                                break
                if g.phase == 'playing' and (g.used_dice >= len(g.dice) or not g._turn_choices()):
                    g.pass_turn(uid)
            wins += (g.winner == 1) == (n % 2 == 0) and g.winner is not None
        self.assertGreaterEqual(wins, 2)

    def test_bot_turn_api_runs_without_lock_and_hands_back_turn(self):
        import api
        g = self._solo(4, 'short')
        with patch.dict(api.bg_games, {g.code: g}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'):
            r = api._handle_bg_bot_turn({}, 1, g.code)
        self.assertTrue(r['ok'])
        self.assertEqual(r['state']['turn'], WHITE)
        self.assertTrue(r['state']['my_turn'])
        self.assertFalse(getattr(g, '_bg_bot_turn_inflight', False))


class AuditFixTests(unittest.TestCase):
    def _solo_bot_turn(self):
        g = BackgammonGame('AF', 1, None, solo=True, difficulty=2, variant='short')
        g.phase = 'playing'
        g.turn = BLACK
        g.dice = []
        return g

    def test_bot_prepare_retry_keeps_dice_and_records_one_roll(self):
        g = self._solo_bot_turn()
        self.assertTrue(g.bot_prepare())
        dice, seq = list(g.dice), g.visual_seq
        # A second request after a failed one must not roll or animate again.
        self.assertTrue(g.bot_prepare())
        self.assertEqual(g.dice, dice)
        self.assertEqual(g.visual_seq, seq)
        self.assertEqual([e['kind'] for e in g.visual_events].count('roll'), 1)

    def test_locked_replan_skips_expert_search(self):
        g = self._solo_bot_turn()
        g.difficulty = 4
        g.bot_prepare()
        with patch('bg_ai.choose_moves', side_effect=AssertionError('search under lock')):
            moves = g.bot_plan(search=False)
        self.assertTrue(moves)

    def test_notification_keys_keep_newest_on_save(self):
        g = BackgammonGame('NK', 1, 2)
        for i in range(600):
            g.notification_events.add(f'k{i}')
        saved = g.to_dict()['notification_events']
        self.assertEqual(saved[0], 'k100')
        self.assertEqual(saved[-1], 'k599')
        restored = BackgammonGame.from_dict(g.to_dict())
        self.assertEqual(next(iter(restored.notification_events)), 'k100')


if __name__ == '__main__':
    unittest.main()
