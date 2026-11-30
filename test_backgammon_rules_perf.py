import hashlib
import unittest

from backgammon import BLACK, WHITE, BackgammonGame, legal_moves_for_die


class BackgammonRuleAndPerformanceTests(unittest.TestCase):
    def test_long2_block_counts_single_checkers_and_bar_entry_is_checked(self):
        # Six occupied points in a row (one checker each) are a block even
        # without made points: no hitting exists in long narde.
        board = [0] * 24
        board[19] = -2
        for point in range(20, 24):
            board[point] = -1
        self.assertNotIn((19, 18), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

        # Allowed once a white checker is already ahead of the block.
        board[3] = 1
        self.assertIn((19, 18), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

        board = [0] * 24
        for point in range(19, 24):
            board[point] = -2
        self.assertNotIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

    def test_long2_single_checker_sixth_point_is_forbidden(self):
        board = [0] * 24
        for point in range(5, 10):
            board[point] = 1
        board[13] = 1
        board[23] = 9
        board[11] = -15
        self.assertNotIn((13, 10), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], WHITE, 3, 'long2'))

    def test_short_start_position_is_standard(self):
        from backgammon import _pip_count
        game = BackgammonGame('STD', 1, 2, variant='short')
        self.assertEqual(_pip_count(game.board, 0, game.bar, game.off, WHITE, 'short'), 167)
        self.assertEqual(_pip_count(game.board, 0, game.bar, game.off, BLACK, 'short'), 167)
        self.assertEqual(sum(x for x in game.board if x > 0), 15)
        self.assertEqual(-sum(x for x in game.board if x < 0), 15)

    def test_each_player_gets_two_head_checkers_on_first_double_only(self):
        def head_moves(turn, die, opened):
            g = BackgammonGame('HD', 1, 2, variant='long')
            g.phase = 'playing'; g.turn = turn
            g.dice = [die] * 4; g.used_dice = 0; g.opened_players = list(opened)
            uid = 1 if turn == WHITE else 2
            head = 23 if turn == WHITE else 11
            n = 0
            for _ in range(4):
                mv = [m[0] for m in g.get_state(uid)['legal_moves']
                      if m[0][0] == head and m[0][1] != -1]
                if not mv or g.move(uid, *mv[0]) is None or g.turn != turn:
                    n += 1 if mv else 0
                    break
                n += 1
            return n
        for die in (3, 4, 6):
            self.assertEqual(head_moves(WHITE, die, []), 2)
            self.assertEqual(head_moves(BLACK, die, [WHITE]), 2)
            self.assertEqual(head_moves(BLACK, die, [WHITE, BLACK]), 1)
        for die in (1, 2, 5):
            self.assertEqual(head_moves(WHITE, die, []), 1)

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
        self.assertEqual(len(paths), 34531)
        self.assertTrue(all(len(path) == 4 for path in paths))
        self.assertEqual(hashlib.sha256(repr(paths).encode()).hexdigest(),
                         '6e5f536f7adf5ac65850841db793cec67a7632734962fdac33a20d23d6e196ea')


if __name__ == '__main__':
    unittest.main()
