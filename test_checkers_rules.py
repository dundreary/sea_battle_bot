"""CheckersRules tests (moved out of test_audit_fixes.py)."""
import unittest
import json
import time
from unittest.mock import patch
from checkers import BLACK, WHITE, WHITE_KING, BLACK_KING, _endgame_draw_limit, apply_move, get_legal_moves, find_multi_captures
from backgammon import BackgammonGame


class CheckersRulesTests(unittest.TestCase):
    def test_checkers_opponent_state_does_not_generate_hidden_moves(self):
        from checkers import CheckersGame
        game = CheckersGame('CKSTATECOST', 11, 22)
        with patch.object(game, 'get_moves_for_color', wraps=game.get_moves_for_color) as moves:
            state = game.get_state(22)
            self.assertEqual(state['valid_dests'], {})
            moves.assert_not_called()
            own_state = game.get_state(11)
            self.assertTrue(own_state['valid_dests'])
            moves.assert_called_once_with(game.turn)

    def test_checkers_state_counts_both_colors_in_one_pass(self):
        from checkers import CheckersGame, piece_color
        game = CheckersGame('CKCOUNTS', 11, 22)
        game.phase = 'waiting'
        with patch('checkers.piece_color', wraps=piece_color) as color_of:
            state = game.get_state(11)
        self.assertEqual(color_of.call_count, 64)
        self.assertEqual(state['piece_counts']['white'], 12)
        self.assertEqual(state['piece_counts']['black'], 12)

    def test_checkers_evaluation_table_matches_reference_formula(self):
        import random
        from checkers import BLACK, EMPTY, WHITE, WHITE_KING, BLACK_KING, piece_color, is_king
        from checkers_ai import evaluate_board
        rng = random.Random(7717)
        for _ in range(100):
            board = [[rng.choice([EMPTY, EMPTY, EMPTY, WHITE, BLACK, WHITE_KING, BLACK_KING])
                      for _ in range(8)] for _ in range(8)]
            for color in (WHITE, BLACK):
                expected = 0
                for r in range(8):
                    for c in range(8):
                        piece = board[r][c]
                        if piece == EMPTY:
                            continue
                        pc = piece_color(piece)
                        king = is_king(piece)
                        value = 200 if king else 100
                        if not king:
                            value += ((7 - r) if pc == WHITE else r) * 4
                        value -= int(abs(r - 3.5) + abs(c - 3.5))
                        if not king and ((pc == WHITE and r == 7) or (pc == BLACK and r == 0)):
                            value += 12
                        expected += value if pc == color else -value
                self.assertEqual(evaluate_board(board, color), expected)

    def test_checkers_alpha_beta_reuses_transposition_across_depths(self):
        import time
        from checkers import WHITE, initial_board
        from checkers_ai import alpha_beta
        board = initial_board()
        deadline = time.monotonic() + 5
        expected = alpha_beta(board, 3, float('-inf'), float('inf'), True, WHITE, deadline)
        table = {}
        actual = alpha_beta(board, 3, float('-inf'), float('inf'), True, WHITE,
                            deadline, table)
        self.assertEqual(actual[0], expected[0])
        self.assertGreater(len(table), 0)
        with patch('checkers_ai.get_legal_moves', side_effect=AssertionError('expected cached root')):
            shallower = alpha_beta(board, 2, float('-inf'), float('inf'), True, WHITE,
                                   deadline, table)
        self.assertEqual(shallower, actual)

    def test_checkers_repetition_history_serializes_compactly_and_loads_legacy(self):
        import json
        import random
        from checkers import CheckersGame
        rng = random.Random(451)
        game = CheckersGame('SEENCOMPACT', 11, 22)
        game._seen = {(tuple(rng.randrange(5) for _ in range(64)), i % 2 + 1): i % 3 + 1
                      for i in range(400)}
        saved = game.to_dict()
        restored = CheckersGame.from_dict(saved)
        self.assertEqual(restored._seen, game._seen)
        legacy = dict(saved)
        legacy['seen'] = [[list(position), turn, count]
                          for (position, turn), count in game._seen.items()]
        self.assertEqual(CheckersGame.from_dict(legacy)._seen, game._seen)
        self.assertLess(len(json.dumps(saved['seen'])), len(json.dumps(legacy['seen'])) * 0.5)

    def test_checkers_solo_rejects_unsupported_difficulty(self):
        import api
        with patch.object(api, '_register_new_game') as register:
            result = api._do_checkers_new_solo({'difficulty': 5}, 7654321)
        self.assertEqual(result, {'error': 'invalid_difficulty'})
        register.assert_not_called()

    def test_checkers_and_backgammon_last_move_types_survive_json_roundtrip(self):
        from checkers import CheckersGame, WHITE
        from backgammon import BackgammonGame
        ck = CheckersGame('CKMOVE', 11, 22, solo=False)
        ck.make_move(ck.get_moves_for_color(WHITE)[0])
        ck_restored = CheckersGame.from_dict(json.loads(json.dumps(ck.to_dict())))
        self.assertIsInstance(ck_restored.last_move, tuple)
        self.assertIsInstance(ck_restored.last_move[0], tuple)

        bg = BackgammonGame('BGMOVE', 11, 22, solo=False)
        bg.last_move = [(5, 8)]
        bg_restored = BackgammonGame.from_dict(json.loads(json.dumps(bg.to_dict())))
        self.assertIsInstance(bg_restored.last_move[0], tuple)

    def test_checkers_terminal_board_remains_available_to_both_players(self):
        import api
        from checkers import CheckersGame, WHITE, BLACK
        game = CheckersGame('CKFINAL', 911, 912)
        game.board = [[0] * 8 for _ in range(8)]
        game.board[2][1] = WHITE
        game.board[1][2] = BLACK
        game.turn = WHITE
        game.phase = 'playing'
        with patch.dict(api.checkers_games, {game.code: game}), \
                patch.object(api, '_record_match_stats'), patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api, '_mark_active'), patch.object(api, 'flush'):
            response, _ = api._handle_checkers_move({
                'start_r': 2, 'start_c': 1, 'end_r': 0, 'end_c': 3,
                'path': [[2, 1], [0, 3]],
            }, 911, game.code)
            self.assertTrue(response['finished'])
            self.assertIs(api.checkers_games[game.code], game)
            for uid in (911, 912):
                state = api._handle_checkers_state({'code': game.code}, uid, game.code)
                self.assertTrue(state['ok'])
                self.assertEqual(state['state']['phase'], 'finished')

    def test_checkers_bot_opens_when_it_wins_first_roll(self):
        import api
        from checkers import CheckersGame
        game = CheckersGame('BOTOPEN', 981, solo=True)
        game.phase = 'roll'
        game.first_roll = {1: 1, 2: 6}
        result = game.apply_first_roll(1)
        self.assertEqual(result['winner'], 2)
        self.assertEqual(game.player_color(0), game.turn)
        self.assertTrue(api._checkers_bot_to_move(game))

    def test_checkers_endgame_draw_limits_match_material_and_kings(self):
        board = [[0] * 8 for _ in range(8)]
        board[7][0] = WHITE_KING
        board[0][7] = BLACK_KING
        self.assertEqual(_endgame_draw_limit(board), 10)
        board[5][0] = WHITE_KING
        board[2][7] = BLACK_KING
        self.assertEqual(_endgame_draw_limit(board), 60)
        board[5][2] = WHITE_KING
        board[2][5] = BLACK_KING
        self.assertEqual(_endgame_draw_limit(board), 120)
        board[4][3] = WHITE
        self.assertEqual(_endgame_draw_limit(board), 120)
        board[5][2] = 0
        board[2][5] = 0
        self.assertEqual(_endgame_draw_limit(board), 60)
        board[0][7] = BLACK
        board[2][7] = BLACK
        self.assertIsNone(_endgame_draw_limit(board))

    def test_checkers_move_builds_one_shared_post_move_state(self):
        import api
        from checkers import CheckersGame
        game = CheckersGame('CKSTATEONCE', 11, 22, solo=False)
        game.phase = 'playing'
        game.turn = game.player_color(11)
        move = game.get_moves_for_color(game.turn)[0]
        with patch.object(api, '_get_game', return_value=(game, None)), \
                patch.object(api, '_mark_active'), patch.object(api, 'save'), \
                patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api, '_checkers_bot_to_move', return_value=False), \
                patch.object(game, 'get_state', wraps=game.get_state) as get_state:
            result, _pending = api._handle_checkers_move({
                'start_r': move[0][0], 'start_c': move[0][1],
                'end_r': move[1][-1][0], 'end_c': move[1][-1][1],
                'path': [list(p) for p in move[1]],
            }, 11, game.code)
        self.assertEqual(get_state.call_count, 1)
        self.assertIs(result['state'], result['player_state'])

    def test_checkers_fast_move_existence_matches_full_generator(self):
        import random
        from checkers import (EMPTY, WHITE, BLACK, WHITE_KING, BLACK_KING,
                              get_legal_moves, has_legal_moves)
        rng = random.Random(445566)
        pieces = [EMPTY] * 16 + [WHITE, BLACK, WHITE_KING, BLACK_KING]
        for _ in range(250):
            board = [[rng.choice(pieces) for _ in range(8)] for _ in range(8)]
            for color in (WHITE, BLACK):
                self.assertEqual(has_legal_moves(board, color), bool(get_legal_moves(board, color)))

    def test_checkers_alpha_beta_leaf_keeps_terminal_detection_without_full_list(self):
        import checkers_ai
        from checkers import EMPTY, WHITE
        board = [[EMPTY] * 8 for _ in range(8)]
        with patch.object(checkers_ai, 'has_legal_moves', return_value=False), \
                patch.object(checkers_ai, 'get_legal_moves', side_effect=AssertionError('full list built')):
            value, move = checkers_ai.alpha_beta(
                board, 0, float('-inf'), float('inf'), True, WHITE, time.monotonic() + 1)
        self.assertEqual(value, float('-inf'))
        self.assertIsNone(move)

    def test_king_rejects_phantom_capture_landing_on_own_checker(self):
        from checkers import EMPTY
        rows = ['.W.b....', '..B.....', '.......W', '........',
                '...B....', '........', '.W......', '......W.']
        values = {'.': EMPTY, 'w': WHITE, 'b': BLACK, 'W': WHITE_KING,
                  'B': BLACK_KING}
        board = [[values[ch] for ch in row] for row in rows]
        # The old ray loop also emitted routes landing on the friendly piece at
        # (6, 1). The current generator must reject that phantom capture.
        target = ((0, 1), [(3, 4), (6, 1)], [(1, 2), (4, 3)])
        self.assertNotIn(target, find_multi_captures(board, 0, 1))

    def test_king_can_finish_four_capture_route_after_captured_cells_clear(self):
        from checkers import EMPTY, get_legal_moves, apply_move, count_pieces
        board = [[EMPTY] * 8 for _ in range(8)]
        board[0][3] = WHITE_KING
        for r, c in ((5, 2), (6, 5), (1, 4), (5, 4), (5, 0), (2, 1), (1, 0), (4, 3)):
            board[r][c] = BLACK
        expected = ((0, 3), [(3, 0), (6, 3), (3, 6), (0, 3)],
                    [(2, 1), (5, 2), (5, 4), (1, 4)])
        self.assertIn(expected, get_legal_moves(board, WHITE))
        result = apply_move(board, expected)
        self.assertEqual(count_pieces(board, BLACK) - count_pieces(result, BLACK), 4)

    def test_king_moves_and_mandatory_long_capture(self):
        board = [[0] * 8 for _ in range(8)]
        board[7][0] = WHITE_KING
        moves = get_legal_moves(board, WHITE)
        self.assertEqual({m[1][-1] for m in moves}, {(i, 7-i) for i in range(7)})
        board[4][3] = BLACK
        moves = get_legal_moves(board, WHITE)
        self.assertEqual({m[1][-1] for m in moves}, {(3, 4), (2, 5), (1, 6), (0, 7)})
        self.assertTrue(all(m[2] == [(4, 3)] for m in moves))
        result = apply_move(board, moves[0])
        self.assertEqual(result[4][3], 0)
        self.assertEqual(board[4][3], BLACK)

    def test_ai_scores_terminal_child_even_at_leaf(self):
        import checkers_ai as ai
        from checkers import EMPTY, BLACK
        rows = ["........", "........", ".....W..", "........",
                ".......W", "......W.", ".W......", "b......."]
        values = {'.': EMPTY, 'w': WHITE, 'b': BLACK, 'W': WHITE_KING,
                  'B': BLACK_KING}
        board = [[values[ch] for ch in row] for row in rows]
        with patch.object(ai.time, 'monotonic', side_effect=[0.0] * 13 + [10.0] * 100):
            selected = ai.get_ai_move(board, WHITE, difficulty=2, time_budget=.5)
        self.assertIsNotNone(selected)
        self.assertFalse(get_legal_moves(apply_move(board, selected), BLACK))


if __name__ == '__main__':
    unittest.main()
