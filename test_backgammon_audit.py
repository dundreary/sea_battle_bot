"""BackgammonAudit tests (moved out of test_audit_fixes.py)."""
import unittest
import json
from unittest.mock import patch
from checkers import BLACK, WHITE, apply_move
from game import Board
from backgammon import BackgammonGame


class BackgammonAuditTests(unittest.TestCase):
    def test_board_restore_detaches_grid_from_serialized_snapshot(self):
        from game import Board, SHIP
        board = Board()
        saved = board.to_dict()
        restored = Board.from_dict(saved)
        restored.grid[0][0] = SHIP
        self.assertEqual(saved['grid'][0][0], 0)
        self.assertEqual(board.grid[0][0], 0)

    def test_board_shot_uses_cell_to_ship_index(self):
        from game import Board, Ship
        board = Board()
        for c in range(10):
            board.place_ship([(0, c)])
        with patch.object(Ship, 'is_at', side_effect=AssertionError('linear lookup used')):
            self.assertEqual(board.receive_shot(0, 9), 'sunk')

    def test_backgammon_turn_paths_are_memoized_for_unchanged_position(self):
        from backgammon import BackgammonGame
        game = BackgammonGame('PATHCACHE', 11, 22, solo=False)
        game.dice = [4, 4, 4, 4]
        game.used_dice = 0
        with patch.object(game, '_compute_turn_paths', wraps=game._compute_turn_paths) as compute:
            first = game._turn_paths()
            second = game._turn_paths()
            move = game._turn_choices()[0][1]
            moved = game.move(11, move[0], move[1])
        self.assertEqual(first, second)
        self.assertIsNotNone(moved)
        self.assertEqual(compute.call_count, 2)

    def test_backgammon_stress_paths_keep_only_legal_maximal_routes(self):
        import hashlib
        from backgammon import BackgammonGame, WHITE
        game = BackgammonGame('PF01-STRESS', 11, 22, variant='long')
        game.board = [0] * 24
        for point in range(8, 23):
            game.board[point] = 1
        game.turn = WHITE
        game.dice = [4, 4, 4, 4]
        game.used_dice = 0
        game.head_moves = 0
        paths = game._compute_turn_paths()
        self.assertEqual(len(paths), 34531)
        self.assertTrue(all(len(path) == 4 for path in paths))
        self.assertEqual(hashlib.sha256(repr(paths).encode()).hexdigest(),
                         '6e5f536f7adf5ac65850841db793cec67a7632734962fdac33a20d23d6e196ea')

    def test_finished_backgammon_game_remains_available(self):
        import api
        from backgammon import BackgammonGame
        game = BackgammonGame('BGFINAL', 931, 932)
        game.phase = 'playing'
        def finish_move(uid, from_idx, to_idx):
            game.phase = 'finished'
            game.winner = uid
            return game.get_state(uid)
        with patch.dict(api.bg_games, {game.code: game}), \
                patch.object(game, 'move', side_effect=finish_move), \
                patch.object(api, '_record_match_stats'), patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api, '_mark_active'), patch.object(api, 'save'):
            response, _ = api._handle_bg_move({'from': 0, 'to': 1}, 931, game.code)
            self.assertEqual(response['state']['phase'], 'finished')
            self.assertIs(api.bg_games[game.code], game)
            for uid in (931, 932):
                self.assertTrue(api._handle_bg_state({'code': game.code}, uid, game.code)['ok'])

    def test_backgammon_multiplayer_starts_waiting(self):
        import api
        uid = 982
        with patch.object(api, 'save'):
            created = api._do_bg_new_multi({'variant': 'short'}, uid)
        self.assertEqual(api.bg_games[created['code']].phase, 'waiting')
        api._evict_game(created['code'], api.bg_games, api.bg_player_games)

    def test_board_serialization_is_detached(self):
        from game import Board
        board = Board()
        serialized = board.to_dict()
        serialized['grid'][0][0] = 99
        self.assertNotEqual(board.grid[0][0], 99)

    def test_invalid_shots_do_not_mutate_board(self):
        board = Board()
        for row, col in [(-1, 0), (0, -1), (10, 0), ('1', 0), (True, 0)]:
            self.assertEqual(board.receive_shot(row, col), 'invalid')
        self.assertTrue(all(cell == 0 for row in board.grid for cell in row))

    def test_backgammon_undo_and_event_ids(self):
        game = BackgammonGame('TEST', 101, 202, variant='short')
        game.phase = 'roll'
        game.first_roll = {1: 6, 2: 3}
        game.apply_first_roll(1)
        game.board = [0] * 24
        game.board[10] = 1
        game.dice = [1, 1, 1, 1]
        game.used_dice = 0
        self.assertIsNotNone(game.move(101, 10, 11))
        event_id = game.visual_seq
        self.assertIsNotNone(game.undo_move(101))
        self.assertFalse(game.opening_moves_made)
        self.assertIsNotNone(game.move(101, 10, 11))
        self.assertGreater(game.visual_seq, event_id)

    def test_backgammon_last_move_only_describes_latest_action(self):
        game = BackgammonGame('LASTMV', 101, 202, variant='short')
        game.phase = 'playing'
        game.turn = 1
        game.dice = [1, 1, 1, 1]
        game.board = [0] * 24
        game.board[10] = 1
        game.board[11] = 1
        self.assertIsNotNone(game.move(101, 10, 11))
        self.assertEqual(game.last_move, [(10, 11)])
        self.assertIsNotNone(game.move(101, 11, 12))
        self.assertEqual(game.last_move, [(11, 12)])

    def test_long2_direct_move_cannot_hit_opponent_checker(self):
        from backgammon import apply_move, WHITE
        board = [0] * 24
        board[15] = 1
        board[14] = -1
        bar = [0, 0]
        off = [0, 0]
        with self.assertRaises(ValueError):
            apply_move(board, 0, bar, off, WHITE, 15, 14, 'long2')
        self.assertEqual(board[15], 1)
        self.assertEqual(board[14], -1)
        self.assertEqual(bar, [0, 0])

    def test_long_variants_use_opening_roll_as_first_dice(self):
        from backgammon import BackgammonGame
        for variant in ('long', 'long2'):
            with self.subTest(variant=variant):
                game = BackgammonGame('OPEN-' + variant, 1, 2, variant=variant)
                game.phase = 'roll'
                game.first_roll = {1: 3, 2: 6}
                game.apply_first_roll(1)
                self.assertEqual(game.dice, [game.first_roll[1], game.first_roll[2]])
                self.assertEqual(game.last_roll, game.dice)

    def test_long2_bar_entry_onto_existing_block_forms_no_new_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        # Point 18 is already occupied, so the six-point block exists before
        # the entry and the entering checker does not create a new one.
        board[18] = -1
        for point in range(19, 24):
            board[point] = -2
        self.assertIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

    def test_long2_bar_entry_single_completes_a_six_point_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        for point in range(19, 24):
            board[point] = -2
        self.assertNotIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

    def test_long2_singletons_complete_a_six_point_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        board[19] = -2
        for point in range(20, 24):
            board[point] = -1
        self.assertNotIn((19, 18), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

    def test_long2_bar_checker_must_enter_before_board_moves(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        board[20] = -2
        moves = legal_moves_for_die(board, 0, [0, 1], [0, 0], BLACK, 1, 'long2')
        self.assertEqual(moves, [(-1, 23)])

    def test_long2_existing_block_may_shift_without_forming_a_new_one(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        for point in range(14, 21):
            board[point] = -1
        self.assertIn((20, 19), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

    def test_long2_single_opponent_checker_cannot_be_hit(self):
        from backgammon import legal_moves_for_die, WHITE
        board = [0] * 24
        board[19] = -1
        board[20] = 1
        self.assertNotIn((20, 19), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], WHITE, 1, 'long2'))

    def test_fresh_backgammon_roll_clears_old_undo_snapshot(self):
        game = BackgammonGame('UNDO04', 1, 2)
        game.phase = 'playing'
        game.turn = 1
        game.undo_snapshot = {'board': [0] * 24}
        game.undo_uid = 1
        with patch('backgammon.roll_dice', return_value=[2, 5]):
            self.assertIsNotNone(game.roll(1))
        self.assertIsNone(game.undo_snapshot)
        self.assertIsNone(game.undo_uid)

    def test_stale_backgammon_undo_never_overwrites_new_board(self):
        game = BackgammonGame('UNDO05', 1, 2, variant='short')
        game.phase = 'playing'
        game.turn = 1
        game.board = [0] * 24
        game.board[10] = 2
        game.dice = [1, 3]
        self.assertIsNotNone(game.move(1, 10, 11))
        # Simulate a newer accepted state (e.g. a fresh roll or restored poll)
        # arriving while an old undo snapshot still exists.
        game.board[11] += 1
        game.dice = [2, 5]
        expected_board = list(game.board)
        self.assertIsNone(game.undo_move(1))
        self.assertEqual(game.board, expected_board)
        self.assertIsNone(game.undo_snapshot)
        self.assertIsNone(game.undo_expected)

    def test_backgammon_undo_guard_survives_json_restart(self):
        import json
        game = BackgammonGame('UNDO06', 1, 2, variant='short')
        game.phase = 'playing'
        game.turn = 1
        game.board = [0] * 24
        game.board[10] = 1
        game.dice = [1, 2]
        self.assertIsNotNone(game.move(1, 10, 11))
        restored = BackgammonGame.from_dict(json.loads(json.dumps(game.to_dict())))
        self.assertIsNotNone(restored.undo_expected)
        self.assertIsNotNone(restored.undo_move(1))
        self.assertEqual(restored.board[10], 1)
        self.assertEqual(restored.board[11], 0)


if __name__ == '__main__':
    unittest.main()
