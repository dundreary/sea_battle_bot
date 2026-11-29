import hashlib
import unittest

from backgammon import BLACK, WHITE, BackgammonGame, legal_moves_for_die


class BackgammonRuleAndPerformanceTests(unittest.TestCase):
    def test_long2_block_requires_made_points_and_bar_entry_is_checked(self):
        board = [0] * 24
        board[19] = -2
        for point in range(20, 24):
            board[point] = -1
        self.assertIn((19, 18), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

        board = [0] * 24
        for point in range(19, 24):
            board[point] = -2
        self.assertIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

        board[18] = -1
        self.assertNotIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

    def test_bar_checker_must_enter_before_board_moves(self):
        board = [0] * 24
        board[20] = -2
        self.assertEqual(legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 1, 'long2'), [(-1, 23)])

    def test_cached_path_solver_preserves_maximal_routes(self):
        game = BackgammonGame('PF01-STRESS', 11, 22, variant='long')
        game.board = [0] * 24
        for point in range(8, 23):
            game.board[point] = WHITE
        game.turn = WHITE
        game.dice = [4, 4, 4, 4]
        game.used_dice = 0
        game.head_moves = 0

        paths = game._compute_turn_paths()
        self.assertEqual(len(paths), 38328)
        self.assertTrue(all(len(path) == 4 for path in paths))
        self.assertEqual(hashlib.sha256(repr(paths).encode()).hexdigest(),
                         'c1e7a3eefea16d8c8d352fc2f802e6625b2a3b1bb08977dcf5f5ddadb0e7fe62')


if __name__ == '__main__':
    unittest.main()
