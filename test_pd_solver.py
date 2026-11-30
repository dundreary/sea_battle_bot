import os
import random
import time
import unittest

os.environ.setdefault('BOT_TOKEN', 'test-token')

import poker_dice as P
import pd_solver as S


def empty_card():
    return {c: None for c in P.CATEGORY_IDS}


class OptimalSolverTests(unittest.TestCase):
    def test_table_loads_and_matches_known_optimum(self):
        self.assertTrue(S.table_available())
        # Expected score of optimal play from an empty card (build output).
        self.assertAlmostEqual(S.future_value(0, 0), 305.34, places=1)
        self.assertEqual(S.future_value(S.FULL_MASK, 0), 0.0)

    def test_obvious_decisions(self):
        card = empty_card()
        self.assertEqual(S.best_category([6, 6, 6, 6, 6], card), 'five_of_kind')
        self.assertEqual(S.best_category([2, 3, 4, 5, 6], card), 'large_straight')
        self.assertEqual(S.best_keep_mask([4, 4, 4, 4, 4], 2, card), 0b11111)
        # Four sixes: keep them and roll the odd die.
        self.assertEqual(S.best_keep_mask([6, 1, 6, 6, 6], 2, card), 0b11101)

    def test_full_card_but_one_scores_the_open_category(self):
        card = {c: 0 for c in P.CATEGORY_IDS}
        card['chance'] = None
        self.assertEqual(S.best_category([1, 2, 3, 4, 6], card), 'chance')

    def test_upper_bonus_is_counted(self):
        # 60 points in the upper section: three sixes (18) reach the bonus.
        card = empty_card()
        for c, v in zip(P.CATEGORY_IDS[:5], (3, 6, 9, 12, 30)):
            card[c] = v
        self.assertEqual(S.best_category([6, 6, 6, 1, 2], card), 'sixes')

    def test_expert_bot_uses_solver_and_stays_fast(self):
        self.assertIsNotNone(P._optimal_solver())
        random.seed(7)
        g = P.PokerDiceGame('T', 1, solo=True, difficulty=4)
        slowest = 0.0
        for _ in range(len(P.CATEGORY_IDS)):
            t = time.time()
            p = g.compute_bot_play(g.prepare_bot_play())
            slowest = max(slowest, time.time() - t)
            g.players[2] = p
            p['scored'] = False
        self.assertFalse(P._remaining_categories(g.players[2]['scorecard']))
        self.assertLess(slowest, 1.0)


if __name__ == '__main__':
    unittest.main()
