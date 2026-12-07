"""PokerDiceAudit tests (moved out of test_audit_fixes.py)."""
import unittest
import threading
import time
from unittest.mock import patch
from game import Board


class PokerDiceAuditTests(unittest.TestCase):
    def test_precomputed_ship_placements_match_reference_enumeration(self):
        from game import (Board, BotAI, EMPTY, MISS, SHIP, MINE, HIT, SUNK,
                          SIZE, SHIPS, STRIP_SHIP_SHAPES)
        for strip in (False, True):
            board = Board()
            board.grid[0][0] = MISS
            board.grid[3][4] = SUNK
            board.grid[7][8] = HIT
            bot = BotAI(4)
            bot._blocked = frozenset({(1, 1), (5, 6)})
            actual = bot._ship_placement_lists(board, strip)
            blocked = bot._blocked

            def open_ok(r, c):
                return board.grid[r][c] in (EMPTY, SHIP, MINE, HIT) and (r, c) not in blocked

            expected = []
            if strip:
                shapes = STRIP_SHIP_SHAPES
                for shape in shapes:
                    minr = min(r for r, _ in shape); maxr = max(r for r, _ in shape)
                    minc = min(c for _, c in shape); maxc = max(c for _, c in shape)
                    placements = []
                    for r0 in range(-minr, SIZE - maxr):
                        for c0 in range(-minc, SIZE - maxc):
                            cells = [(r + r0, c + c0) for r, c in shape]
                            if all(open_ok(r, c) for r, c in cells):
                                placements.append(cells)
                    expected.append(placements)
            else:
                for length in SHIPS:
                    placements = []
                    for r in range(SIZE):
                        for c in range(SIZE - length + 1):
                            cells = [(r, c + i) for i in range(length)]
                            if all(open_ok(nr, nc) for nr, nc in cells): placements.append(cells)
                    for r in range(SIZE - length + 1):
                        for c in range(SIZE):
                            cells = [(r + i, c) for i in range(length)]
                            if all(open_ok(nr, nc) for nr, nc in cells): placements.append(cells)
                    expected.append(placements)
            self.assertEqual(actual, expected)

    def test_poker_state_computes_each_upper_sum_once(self):
        import poker_dice
        game = poker_dice.PokerDiceGame('UPPER', 11, 22, solo=False)
        with patch.object(poker_dice, '_upper_sum', wraps=poker_dice._upper_sum) as upper_sum:
            game.get_state(1)
        self.assertEqual(upper_sum.call_count, 2)

    def test_poker_expected_values_cache_is_single_flight(self):
        import poker_dice
        entered, release, start = threading.Event(), threading.Event(), threading.Barrier(3)
        calls, results = [], []
        old_cache = poker_dice._EXPECTED_VALUE_CACHE
        poker_dice._EXPECTED_VALUE_CACHE = {}
        def compute():
            calls.append(1)
            entered.set()
            self.assertTrue(release.wait(2))
            return {'test': 1.0}
        def run():
            start.wait(2)
            results.append(poker_dice._expected_value())
        try:
            with patch.object(poker_dice, '_compute_expected_values', side_effect=compute):
                threads = [threading.Thread(target=run) for _ in range(2)]
                for thread in threads:
                    thread.start()
                start.wait(2)
                self.assertTrue(entered.wait(2))
                time.sleep(0.03)
                self.assertEqual(len(calls), 1)
                release.set()
                for thread in threads:
                    thread.join(2)
                    self.assertFalse(thread.is_alive())
            self.assertEqual(len(results), 2)
            self.assertEqual(results, [{'test': 1.0}, {'test': 1.0}])
        finally:
            poker_dice._EXPECTED_VALUE_CACHE = old_cache

    def test_concurrent_poker_bot_turn_computes_once(self):
        import api
        from poker_dice import PokerDiceGame
        code, uid = 'PDBOTONCE', 7654321
        game = PokerDiceGame(code, uid, solo=True)
        game.phase = 'playing'
        game.turn = 2
        entered, release = threading.Event(), threading.Event()
        calls, first_result = [], []
        def compute(plan):
            calls.append(1)
            entered.set()
            self.assertTrue(release.wait(2))
            return plan
        def first_call():
            first_result.append(api._handle_pd_bot_turn({}, uid, code))
        with patch.dict(api.pd_games, {code: game}), patch.object(api, 'save'), \
             patch.object(game, 'prepare_bot_play', return_value={'plan': True}), \
             patch.object(game, 'compute_bot_play', side_effect=compute), \
             patch.object(game, 'commit_bot_play'):
            thread = threading.Thread(target=first_call)
            thread.start()
            self.assertTrue(entered.wait(2))
            duplicate = api._handle_pd_bot_turn({}, uid, code)
            release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(calls), 1)
        self.assertTrue(duplicate.get('bot_pending'))
        self.assertEqual(len(first_result), 1)

    def test_finished_poker_dice_game_remains_available(self):
        import api
        from poker_dice import PokerDiceGame, CATEGORY_IDS
        game = PokerDiceGame('PDFINAL', 921, 922)
        for pnum in (1, 2):
            game.players[pnum]['scorecard'] = {cat: 0 for cat in CATEGORY_IDS}
            game.players[pnum]['scorecard']['ones'] = None
            game.players[pnum]['dice'] = [1, 1, 1, 1, 1]
            game.players[pnum]['scored'] = False
        game.turn = 1
        with patch.dict(api.pd_games, {game.code: game}), \
                patch.object(api, '_record_match_stats'), patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api, '_mark_active'), patch.object(api, 'save'):
            api._handle_pd_score({'category': 'ones'}, 921, game.code)
            response, _ = api._handle_pd_score({'category': 'ones'}, 922, game.code)
            self.assertEqual(response['state']['phase'], 'finished')
            self.assertIs(api.pd_games[game.code], game)
            self.assertTrue(api._handle_pd_state({'code': game.code}, 921, game.code)['ok'])

    def test_poker_roll_rejects_invalid_keep_types(self):
        import api
        from poker_dice import PokerDiceGame
        game = PokerDiceGame('KEEP02', 812, solo=True)
        game.players[1]['dice'] = [1, 2, 3, 4, 5]
        with patch.dict(api.pd_games, {game.code: game}):
            for bad_keep in (True, 1, -3, 1.5, [1, {}], [1, 1], [5]):
                with self.subTest(keep=bad_keep):
                    self.assertEqual(api._handle_pd_roll({'keep': bad_keep}, 812, game.code),
                                     {'error': 'invalid_keep'})

    def test_poker_surrender_then_bot_turn_does_not_record_twice(self):
        import api
        from poker_dice import PokerDiceGame
        game = PokerDiceGame('PDONCE', 813, 0, solo=True)
        game.phase = 'playing'
        with patch.dict(api.pd_games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'), patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api, '_record_match_stats') as record:
            api._handle_pd_surrender({'code': game.code}, 813, game.code)
            result = api._handle_pd_bot_turn({'code': game.code}, 813, game.code)
            self.assertTrue(result['ok'])
            self.assertEqual(record.call_count, 1)
            self.assertIn(game.code, api.pd_games)

    def test_poker_roll_version_rejects_duplicate_request(self):
        import api
        from poker_dice import PokerDiceGame
        game = PokerDiceGame('ROLLVR', 814, solo=True)
        game.players[1]['dice'] = [1, 2, 3, 4, 5]
        with patch.dict(api.pd_games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'):
            first = api._handle_pd_roll({'keep': [], 'expected_rolls_left': 3}, 814, game.code)
            duplicate = api._handle_pd_roll({'keep': [], 'expected_rolls_left': 3}, 814, game.code)
        self.assertTrue(first['ok'])
        self.assertEqual(duplicate['error'], 'stale_roll')
        self.assertEqual(duplicate['state']['rolls_left'], 2)
        self.assertEqual(game.players[1]['rolls'], 2)

    def test_poker_dice_surrender_retry_uses_player_number_state(self):
        import api
        from poker_dice import PokerDiceGame
        game = PokerDiceGame('PDSURR', 983, 984)
        game.phase = 'finished'
        with patch.dict(api.pd_games, {game.code: game}):
            response = api._handle_pd_surrender({'code': game.code}, 984, game.code)
        self.assertTrue(response[0]['already_finished'])
        self.assertEqual(response[0]['state']['you'], 2)

    def test_expert_cache_has_a_fixed_capacity(self):
        import poker_dice
        old_cache = poker_dice._EXPERT_CACHE
        old_limit = poker_dice._EXPERT_CACHE_MAXSIZE
        try:
            poker_dice._EXPERT_CACHE = poker_dice.OrderedDict()
            poker_dice._EXPERT_CACHE_MAXSIZE = 3
            for n in range(10):
                poker_dice._remember_expert_value((n,), float(n))
            self.assertEqual(list(poker_dice._EXPERT_CACHE), [(7,), (8,), (9,)])
        finally:
            poker_dice._EXPERT_CACHE = old_cache
            poker_dice._EXPERT_CACHE_MAXSIZE = old_limit

    def test_expert_mc_reuses_memoized_states(self):
        import poker_dice
        poker_dice._expert_ev_mc_cached.cache_clear()
        calls = []
        with patch('poker_dice.random.randint', side_effect=lambda a, b: calls.append(1) or 4):
            first = poker_dice._expert_ev_mc(
                [1, 2, 3, 4, 5], 1, ['ones', 'twos'],
                {'ones': None, 'twos': None}, r_samples=2)
            count = len(calls)
            second = poker_dice._expert_ev_mc(
                [1, 2, 3, 4, 5], 1, ['ones', 'twos'],
                {'ones': None, 'twos': None}, r_samples=2)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), count)
        self.assertLessEqual(poker_dice._expert_ev_mc_cached.cache_info().currsize, 50_000)

    def test_hard_poker_keep_uses_fast_bounded_search(self):
        import random
        import time
        from poker_dice import CATEGORY_IDS, _bot_best_keep
        random.seed(1903)
        start = time.perf_counter()
        mask = _bot_best_keep([1, 2, 3, 4, 5], 2, list(CATEGORY_IDS))
        elapsed = time.perf_counter() - start
        self.assertIsInstance(mask, int)
        self.assertGreaterEqual(mask, 0)
        self.assertLess(mask, 32)
        self.assertLess(elapsed, 0.2, f'Hard keep search took {elapsed:.3f}s')

    def test_poker_bot_ignores_client_roll_history(self):
        import api
        from poker_dice import PokerDiceGame
        game = PokerDiceGame('BOTTEST', 711, solo=True, difficulty=1)
        game.player2_id = 0
        game.phase = 'playing'
        game.turn = 2
        fake_history = [{'dice': [6] * 5, 'kept': [], 'rerolled': list(range(5))}]
        with patch.dict(api.pd_games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'), patch('poker_dice.random.randint', return_value=3):
            response = api._handle_pd_bot_score({'roll_history': fake_history}, 711, game.code)
        self.assertTrue(response['ok'])
        self.assertEqual(game.players[2]['dice'], [3] * 5)


if __name__ == '__main__':
    unittest.main()
