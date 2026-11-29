import unittest
from unittest.mock import patch

from checkers import (BLACK, WHITE, WHITE_KING, BLACK_KING, _endgame_draw_limit,
                      apply_move, get_legal_moves, find_multi_captures)
from game import Board
from backgammon import BackgammonGame
import persist


class AuditFixTests(unittest.TestCase):
    def test_null_resolve_code_is_a_validation_error(self):
        import json
        import api
        self.assertEqual(api.handle_api('/api/resolve_code', json.dumps({'code': None})),
                         {'error': 'invalid_code'})

    def test_confirm_retry_and_surrender_retry_are_idempotent(self):
        import api
        uid = 81001
        with patch.object(api, 'save'), patch.object(api, '_mark_active'), \
                patch.object(api, '_notify_recipient', return_value=[]), \
                patch.object(api._stats, 'record_match') as record:
            created = api._do_new_solo({'difficulty': 1}, uid)
            code = created['code']
            placed = api._handle_place_auto({'code': code}, uid, code)
            self.assertTrue(placed['ok'])
            first_confirm = api._handle_confirm({'code': code}, uid, code)
            second_confirm = api._handle_confirm({'code': code}, uid, code)
            self.assertTrue(first_confirm[0]['ok'])
            self.assertTrue(second_confirm[0]['ok'])
            first_surrender = api._handle_surrender({'code': code}, uid, code)
            second_surrender = api._handle_surrender({'code': code}, uid, code)
            self.assertTrue(first_surrender[0]['ok'])
            self.assertTrue(second_surrender[0]['ok'])
            self.assertTrue(second_surrender[0]['already_finished'])
            self.assertEqual(record.call_count, 1)
        api.games.pop(code, None)
        api.player_games.pop(str(uid), None)

    def test_method_game_surrender_retry_is_idempotent(self):
        import api
        from checkers import CheckersGame
        game = CheckersGame('SURREN', 821, 822)
        game.phase = 'playing'
        with patch.dict(api.checkers_games, {game.code: game}), \
                patch.object(api, 'save'), patch.object(api, '_mark_active'), \
                patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api._stats, 'record_match') as record:
            first = api._surrender_game(api.checkers_games, api.checkers_player_games,
                                        game.code, 821, 'surrender', 'surrender', 'checkers')
            second = api._surrender_game(api.checkers_games, api.checkers_player_games,
                                         game.code, 821, 'surrender', 'surrender', 'checkers')
            self.assertTrue(first[0]['ok'])
            self.assertTrue(second[0]['ok'])
            self.assertTrue(second[0]['already_finished'])
            self.assertIn(game.code, api.checkers_games)
            self.assertEqual(record.call_count, 1)
        api.checkers_games.pop(game.code, None)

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

    def test_board_serialization_is_detached(self):
        from game import Board
        board = Board()
        serialized = board.to_dict()
        serialized['grid'][0][0] = 99
        self.assertNotEqual(board.grid[0][0], 99)

    def test_evict_game_removes_only_its_players(self):
        import api
        from game import Game
        game = Game('EVICT', 31, 32)
        games_dict = {game.code: game}
        player_map = {'31': game.code, 32: game.code, '99': 'OTHER'}
        api._evict_game(game.code, games_dict, player_map)
        self.assertEqual(games_dict, {})
        self.assertEqual(player_map, {'99': 'OTHER'})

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

    def test_http_server_backlog_is_bounded_above_default(self):
        import main
        self.assertEqual(main.AppHTTPServer.request_queue_size, 64)
        self.assertEqual(main.MainHandler.protocol_version, 'HTTP/1.1')
        self.assertTrue(hasattr(main.MainHandler, 'do_HEAD'))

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
        import api
        api.games[restored.code] = restored
        try:
            recovered = list(notifications._restored_pending())
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0][1]['recipient'], 2)
        finally:
            api.games.pop(restored.code, None)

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

    def test_surrender_clears_stale_rematch_votes(self):
        import api
        from game import Game
        game = Game('REMATCH', 811, 812)
        game.phase = 'placing'
        game.rematch = {1: True, 2: False}
        with patch.dict(api.games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api._stats, 'record_match'):
            result = api._handle_surrender({'code': game.code}, 812, game.code)
        self.assertTrue(result[0]['ok'])
        self.assertEqual(game.rematch, {1: False, 2: False})
        self.assertFalse(game.request_rematch(812))
        api.games.pop(game.code, None)

    def test_invalid_initial_dice_are_never_used(self):
        from poker_dice import PokerDiceGame, evaluate, score_for_category
        game = PokerDiceGame('DICE01', 901, solo=True, difficulty=1)
        plan = game.prepare_bot_play()
        for invalid in ([0] * 5, [1, 2, 3, 4, 100], ['1'] * 5, []):
            with self.subTest(dice=invalid), patch('poker_dice.random.randint', return_value=3):
                out = game.compute_bot_play(dict(plan), initial_dice=invalid)
                self.assertTrue(all(type(die) is int and 1 <= die <= 6
                                    for die in out['dice']))
        self.assertEqual(score_for_category([], 'full_house'), 0)
        self.assertEqual(evaluate([])['score'], 0)

    def test_long2_bar_checker_can_reenter(self):
        from backgammon import legal_moves_for_die, apply_move, BLACK, WHITE
        board = [0] * 24
        board[15] = 1
        board[14] = -1
        bar = [0, 0]
        off = [0, 0]
        head_black = apply_move(board, 0, bar, off, WHITE, 15, 14, 'long2')
        self.assertEqual(bar[1], 1)
        self.assertEqual(legal_moves_for_die(board, head_black, bar, off,
                                             BLACK, 1, 'long2'), [(-1, 23)])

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

    def test_membership_rejects_outsider_but_join_is_allowed(self):
        import api
        from game import Game
        game = Game('MEMBER', 11, 22)
        games = {game.code: game}
        self.assertEqual(api._get_game(games, game.code, 99)[1], {'error': 'not_in_game'})
        self.assertIs(api._get_game(games, game.code, 11)[0], game)
        self.assertIs(api._get_game(games, game.code, 22)[0], game)
        self.assertIs(api._get_game(games, game.code, 99, allow_join=True)[0], game)
        self.assertIsNone(game.player_num(99))

    def test_existing_member_can_rejoin_without_full_error(self):
        import api
        from game import Game
        game = Game('REJOIN', 21, 22)
        with patch.dict(api.games, {game.code: game}):
            result = api._handle_join({'code': game.code}, 22, game.code)
        self.assertTrue(result['ok'])
        self.assertTrue(result['already_joined'])

    def test_solo_strip_creation_is_rejected(self):
        import api
        before = set(api.games)
        self.assertEqual(api._do_new_solo({'strip': True}, 31),
                         {'error': 'strip_requires_opponent'})
        self.assertEqual(set(api.games), before)


if __name__ == '__main__':
    unittest.main()
