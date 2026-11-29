import unittest
import json
import threading
import time
from unittest.mock import patch

from checkers import (BLACK, WHITE, WHITE_KING, BLACK_KING, _endgame_draw_limit,
                      apply_move, get_legal_moves, find_multi_captures)
from game import Board
from backgammon import BackgammonGame
import persist


class AuditFixTests(unittest.TestCase):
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
        self.assertEqual(len(paths), 38328)
        self.assertTrue(all(len(path) == 4 for path in paths))
        self.assertEqual(hashlib.sha256(repr(paths).encode()).hexdigest(),
                         'c1e7a3eefea16d8c8d352fc2f802e6625b2a3b1bb08977dcf5f5ddadb0e7fe62')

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

    def test_notification_recovery_indexes_only_games_with_outbox(self):
        import notifications
        from registry import REGISTRIES
        class DummyGame:
            def __init__(self, code, outbox=None):
                self.code = code
                self.notification_outbox = outbox or []
        pending = DummyGame('OUTBOX', [{'recipient': 77, 'event_key': 'evt', 'text': 'retry',
                                        'retry_at': time.time() + 3600}])
        fillers = {f'EMPTY{i}': DummyGame(f'EMPTY{i}') for i in range(1000)}
        try:
            with patch.dict(REGISTRIES['sea_battle'].games, {**fillers, pending.code: pending}):
                notifications.rebuild_outbox_index()
                restored = list(notifications._restored_pending())
                self.assertEqual([(game.code, entry['event_key']) for game, entry in restored],
                                 [('OUTBOX', 'evt')])
                self.assertEqual(set(notifications._pending_outbox_games), {id(pending)})
        finally:
            pending.notification_outbox.clear()
            notifications._track_outbox_game(pending)
            notifications.rebuild_outbox_index()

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

    def test_adversarial_normal_placement_uses_catalog_masks(self):
        from game import Board, SHIPS, auto_place_ships_adversarial
        board = Board()
        with patch.object(Board, 'can_place', side_effect=AssertionError('slow placement path')):
            auto_place_ships_adversarial(board, difficulty=4)
        self.assertEqual(len(board.ships), len(SHIPS))
        occupied = [cell for ship in board.ships for cell in ship.cells]
        self.assertEqual(len(occupied), len(set(occupied)))
        for i, ship in enumerate(board.ships):
            for other in board.ships[i + 1:]:
                self.assertTrue(all(max(abs(r - r2), abs(c - c2)) > 1
                                    for r, c in ship.cells for r2, c2 in other.cells))

    def test_adversarial_fast_sampler_matches_reference_for_same_seed(self):
        import random
        from game import Board, SHIPS, _EXPOSURE, auto_place_ships, auto_place_ships_adversarial
        old_state = random.getstate()
        try:
            random.seed(20261129)
            best = None
            best_score = None
            for _ in range(200):
                candidate = Board()
                auto_place_ships(candidate)
                score = sum(_EXPOSURE[r][c] for ship in candidate.ships for r, c in ship.cells)
                if best_score is None or score < best_score:
                    best, best_score = candidate, score
            expected = tuple(tuple(ship.cells) for ship in best.ships)

            random.seed(20261129)
            actual_board = Board()
            auto_place_ships_adversarial(actual_board, difficulty=4)
            actual = tuple(tuple(ship.cells) for ship in actual_board.ships)
            actual_score = sum(_EXPOSURE[r][c] for ship in actual_board.ships for r, c in ship.cells)
            self.assertEqual(actual, expected)
            self.assertEqual(actual_score, best_score)
            self.assertEqual(len(actual), len(SHIPS))
        finally:
            random.setstate(old_state)

    def test_http_json_uses_compact_wire_encoding(self):
        import io
        import main
        class Handler:
            def __init__(self):
                self.wfile = io.BytesIO()
            def send_response(self, code):
                self.code = code
            def send_header(self, *args):
                pass
            def end_headers(self):
                pass
            def _send_cors_headers(self):
                pass
        handler = Handler()
        main.MainHandler._json(handler, {'a': [1, 2], 'b': True})
        self.assertEqual(handler.wfile.getvalue(), b'{"a":[1,2],"b":true}')

    def test_static_files_support_conditional_304_responses(self):
        import io
        import os
        import tempfile
        import main
        class Handler:
            def __init__(self, headers=None):
                self.headers = headers or {}
                self.response = None
                self.sent = {}
                self.wfile = io.BytesIO()
            def send_response(self, code):
                self.response = code
            def send_header(self, name, value):
                self.sent[name] = value
            def end_headers(self):
                pass
            def _json(self, data, code=200):
                self.response = code
        with tempfile.TemporaryDirectory() as tempdir:
            with open(os.path.join(tempdir, 'asset.txt'), 'wb') as asset:
                asset.write(b'cached asset')
            with patch.object(main, 'STATIC_DIR', tempdir):
                initial = Handler()
                main.MainHandler._serve_file(initial, 'asset.txt', 'text/plain')
                self.assertEqual(initial.response, 200)
                self.assertEqual(initial.wfile.getvalue(), b'cached asset')
                etag = initial.sent['ETag']
                last_modified = initial.sent['Last-Modified']
                for headers in ({'If-None-Match': etag},
                                {'If-Modified-Since': last_modified}):
                    cached = Handler(headers)
                    main.MainHandler._serve_file(cached, 'asset.txt', 'text/plain')
                    self.assertEqual(cached.response, 304)
                    self.assertEqual(cached.wfile.getvalue(), b'')

    def test_http_server_rejects_requests_over_worker_limit(self):
        import threading
        import main
        class Socket:
            def __init__(self): self.data = b''
            def sendall(self, data): self.data += data
        server = object.__new__(main.AppHTTPServer)
        server._worker_slots = threading.BoundedSemaphore(0)
        server.shutdown_request = lambda request: setattr(server, 'closed', request)
        request = Socket()
        main.AppHTTPServer.process_request(server, request, ('127.0.0.1', 1))
        self.assertTrue(request.data.startswith(b'HTTP/1.1 503 Service Unavailable'))
        self.assertIs(server.closed, request)

    def test_static_text_assets_are_gzipped_and_cache_validators_match_variant(self):
        import gzip
        import io
        import os
        import tempfile
        import main
        class Handler:
            def __init__(self, headers=None):
                self.headers = headers or {}
                self.response = None
                self.sent = {}
                self.wfile = io.BytesIO()
            def send_response(self, code): self.response = code
            def send_header(self, name, value): self.sent[name] = value
            def end_headers(self): pass
            def _json(self, data, code=200): self.response = code
        with tempfile.TemporaryDirectory() as tempdir:
            payload = (b'body{background:#123456;color:#fff}\n' * 256)
            with open(os.path.join(tempdir, 'large.css'), 'wb') as asset:
                asset.write(payload)
            with patch.object(main, 'STATIC_DIR', tempdir):
                compressed = Handler({'Accept-Encoding': 'br, gzip;q=1'})
                main.MainHandler._serve_file(compressed, 'large.css', 'text/css')
                self.assertEqual(compressed.response, 200)
                self.assertEqual(compressed.sent.get('Content-Encoding'), 'gzip')
                self.assertIn('Accept-Encoding', compressed.sent.get('Vary', ''))
                self.assertEqual(gzip.decompress(compressed.wfile.getvalue()), payload)
                cached = Handler({'Accept-Encoding': 'gzip', 'If-None-Match': compressed.sent['ETag']})
                main.MainHandler._serve_file(cached, 'large.css', 'text/css')
                self.assertEqual(cached.response, 304)
                self.assertEqual(cached.wfile.getvalue(), b'')
                plain = Handler({'Accept-Encoding': 'gzip;q=0'})
                main.MainHandler._serve_file(plain, 'large.css', 'text/css')
                self.assertNotIn('Content-Encoding', plain.sent)
                self.assertEqual(plain.wfile.getvalue(), payload)
        self.assertFalse(main._accepts_gzip('gzip;q=0, *;q=1'))
        self.assertTrue(main._accepts_gzip('br, gzip;q=0.5'))

    def test_active_strip_state_does_not_repeat_stake_photo(self):
        import json
        import api
        from game import Game
        game = Game('STAKE1', 101, 202, solo=False, strip=True)
        game.strip_stakes[1] = 'data:image/jpeg;base64,' + ('x' * 200_000)
        state = api.as_dict(game, 101)
        self.assertIs(state['strip_stake'], True)
        self.assertEqual(state['opp_stake'], '')
        self.assertLess(len(json.dumps(state)), 5000)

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

    def test_active_games_uses_player_index_and_keeps_multiple_games(self):
        import api
        from game import Game
        uid = 909090
        registry = {
            'IDX001': Game('IDX001', uid, 21),
            'IDX002': Game('IDX002', uid, 22),
        }
        class NoScanDict(dict):
            def items(self): raise AssertionError('active_games scanned registry')
            def values(self): raise AssertionError('active_games scanned registry')
        previous_index = {key: dict(value) for key, value in api._active_games_by_uid.items()}
        previous_ready = api._active_games_index_ready
        try:
            api._active_games_by_uid.clear()
            api._active_games_index_ready = False
            with patch.object(api, '_ACTIVE_GAME_REGISTRIES', (('sea_battle', registry),)), \
                 patch.object(api, '_ACTIVE_GAME_MAPS', {'sea_battle': registry}):
                api._rebuild_active_games_index()
                with patch.object(api, '_ACTIVE_GAME_MAPS', {'sea_battle': NoScanDict(registry)}):
                    result = api._handle_active_games({}, uid, None)
            self.assertEqual([entry['code'] for entry in result['games']], ['IDX001', 'IDX002'])
        finally:
            api._active_games_by_uid.clear()
            api._active_games_by_uid.update(previous_index)
            api._active_games_index_ready = previous_ready

    def test_ship_density_checks_each_cell_for_openness_once(self):
        from game import Board, BotAI, SIZE
        board = Board()
        bot = BotAI(4)
        with patch.object(bot, '_open_unshot', wraps=bot._open_unshot) as open_cell:
            density = bot._density(board, False)
        self.assertEqual(open_cell.call_count, SIZE * SIZE)
        self.assertEqual(len(density), SIZE)
        self.assertTrue(any(value > 0 for row in density for value in row))

    def test_poker_state_computes_each_upper_sum_once(self):
        import poker_dice
        game = poker_dice.PokerDiceGame('UPPER', 11, 22, solo=False)
        with patch.object(poker_dice, '_upper_sum', wraps=poker_dice._upper_sum) as upper_sum:
            game.get_state(1)
        self.assertEqual(upper_sum.call_count, 2)

    def test_api_flush_is_deferred_until_after_state_lock(self):
        import api
        lock_states = []
        with patch.object(api, '_persist_flush', side_effect=lambda: lock_states.append(api._state_lock._is_owned())):
            result = api._run_locked(lambda: (api.flush(), 'done')[1])
        self.assertEqual(result, 'done')
        self.assertEqual(lock_states, [False])

    def test_rematch_response_does_not_consume_in_game_messages(self):
        import api
        from game import Game
        game = Game('REMMSG', 11, 22)
        game.phase = 'finished'
        game.in_game_messages = [{'recipient': 11, 'text': 'preserve me', 'sent_at': 1}]
        with patch.dict(api.games, {game.code: game}), \
             patch.object(game, 'request_rematch', return_value=False), \
             patch.object(api, 'save'), patch.object(api, '_mark_active'), \
             patch.object(api, '_notify_opponent', return_value=[]):
            response = api._handle_rematch({}, 11, game.code)
        self.assertEqual(response[0]['state']['messages'], [])
        self.assertEqual(game.in_game_messages, [{'recipient': 11, 'text': 'preserve me', 'sent_at': 1}])

    def test_checkers_solo_rejects_unsupported_difficulty(self):
        import api
        with patch.object(api, '_register_new_game') as register:
            result = api._do_checkers_new_solo({'difficulty': 5}, 7654321)
        self.assertEqual(result, {'error': 'invalid_difficulty'})
        register.assert_not_called()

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

    def test_ship_hits_serialize_in_stable_order_across_roundtrip(self):
        from game import Game, Ship
        game = Game('HITS', 11, 22)
        ship = Ship([(0, c) for c in range(10)])
        ship.hits = {(0, 7), (0, 1), (0, 9), (0, 3), (0, 5)}
        game.board1.ships = [ship]
        before = game.to_dict()
        after = Game.from_dict(before).to_dict()
        self.assertEqual(before['board1']['ships'][0]['hits'], after['board1']['ships'][0]['hits'])

    def test_invalid_durak_throw_preserves_hand_order(self):
        from durak import DurakGame, PHASE_THROW
        game = DurakGame('DKORDER', 11, 22)
        game.phase = PHASE_THROW
        game.started = True
        game.table = [{'id': 1, 'attack': {'rank': 7, 'suit': 'H'}, 'defense': None}]
        game.hands[1] = [
            {'id': card_id, 'rank': rank, 'suit': 'S'}
            for card_id, rank in zip([1, 24, 20, 5, 11], [2, 4, 6, 8, 10])
        ]
        before = [card['id'] for card in game.hands[1]]
        self.assertIsNone(game.attack(11, 1, game.revision))
        self.assertEqual([card['id'] for card in game.hands[1]], before)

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

    def test_bot_polling_retries_then_propagates_to_supervisor(self):
        import main
        calls = []
        delays = []
        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError('injected bot crash')
            return 'running'
        with patch.object(main, 'run_bot', flaky):
            self.assertEqual(main.run_bot_with_retries(5, delays.append), 'running')
        self.assertEqual(len(calls), 3)
        self.assertEqual(delays, [1, 2])

        calls.clear()
        def always_crash():
            calls.append(1)
            raise RuntimeError('persistent bot crash')
        with patch.object(main, 'run_bot', always_crash), self.assertRaises(RuntimeError):
            main.run_bot_with_retries(3, lambda _: None)
        self.assertEqual(len(calls), 3)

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

    def test_rematch_clears_stale_finished_notification_outbox(self):
        from game import Game
        game = Game('REMATCH', 901, solo=True)
        game.phase = 'finished'
        game.notification_outbox = [
            {'recipient': 901, 'text': 'old finished', 'event_key': 'finished'}]
        self.assertTrue(game.request_rematch(901))
        self.assertEqual(game.phase, 'placing')
        self.assertEqual(game.notification_outbox, [])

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

    def test_in_game_messages_survive_all_game_serializers(self):
        from checkers import CheckersGame
        from poker_dice import PokerDiceGame
        from backgammon import BackgammonGame
        from durak import DurakGame
        games = [
            (CheckersGame('MSGCK', 101, 102), CheckersGame.from_dict),
            (PokerDiceGame('MSGPD', 101, 102), PokerDiceGame.from_dict),
            (BackgammonGame('MSGBG', 101, 102), BackgammonGame.from_dict),
            (DurakGame('MSGDK', 101, 102), DurakGame.from_dict),
        ]
        expected = [{'recipient': 102, 'text': 'persist this'}]
        for game, restore in games:
            with self.subTest(game=game.code):
                game.in_game_messages = list(expected)
                restored = restore(game.to_dict())
                self.assertEqual(restored.in_game_messages, expected)

    def test_notification_recovery_bypasses_continuously_busy_queue(self):
        import os, subprocess, sys
        code = r'''
import queue, threading, time
original_start = threading.Thread.start
threading.Thread.start = lambda self: None
import notifications
threading.Thread.start = original_start
q = queue.Queue(maxsize=100)
notifications._notification_queue = q
for _ in range(100): q.put_nowait((999, 'filler'))
class Game: pass
game = Game()
game.notification_outbox = [{'recipient': 42, 'text': 'restored', 'event_key': 'old'}]
notifications._restored_pending = lambda: iter((game, e) for e in game.notification_outbox)
notifications._remove_outbox_item = lambda g, key, uid: setattr(g, 'notification_outbox', [])
delivered = threading.Event()
def send(uid, text):
    if text == 'restored': delivered.set()
    return True
notifications.send_telegram_message = send
stop = threading.Event()
def fill():
    while not stop.is_set():
        try: q.put_nowait((999, 'filler'))
        except queue.Full: pass
threading.Thread(target=fill, daemon=True).start()
threading.Thread(target=notifications._notification_worker, daemon=True).start()
print('restored_delivered=', delivered.wait(2))
stop.set()
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH='.agent_artifacts/deps:.')
        output = subprocess.check_output([sys.executable, '-c', code],
                                         text=True, env=env, stderr=subprocess.DEVNULL)
        self.assertEqual(output.strip(), 'restored_delivered= True')

    def test_notification_enqueue_deduplicates_concurrent_event(self):
        import os, subprocess, sys
        code = r'''
import queue, threading
original_start = threading.Thread.start
threading.Thread.start = lambda self: None
import notifications
threading.Thread.start = original_start
notifications._notification_queue = queue.Queue(maxsize=10)
import persist
persist.save = lambda: None
class Game: pass
game = Game()
item = notifications._PendingNotification(77, 'turn', game, 'move:1:1')
barrier = threading.Barrier(3)
def enqueue():
    barrier.wait()
    notifications._enqueue_notifications([item])
threads = [threading.Thread(target=enqueue) for _ in range(2)]
for thread in threads: thread.start()
barrier.wait()
for thread in threads: thread.join()
print('queued=', notifications._notification_queue.qsize())
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH='.agent_artifacts/deps:.')
        output = subprocess.check_output([sys.executable, '-c', code],
                                         text=True, env=env, stderr=subprocess.DEVNULL)
        self.assertEqual(output.strip(), 'queued= 1')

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

    def test_main_flushes_persisted_state_on_sigterm(self):
        import os, subprocess, sys, tempfile, time
        marker = tempfile.mktemp(prefix='codex-sigterm-flush-')
        code = r'''
import main, persist, signal, os
marker = os.environ['FLUSH_MARKER']
def dump():
    with open(marker, 'w') as f: f.write('flushed')
persist._dump = dump
main.load_state = lambda: None
main.keepalive.start = lambda: None
main.run_http = lambda: None
def run_bot():
    with open(marker + '.ready', 'w') as f: f.write('ready')
    signal.pause()
main.run_bot = run_bot
persist._dirty = True
main.main()
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH='.agent_artifacts/deps:.', FLUSH_MARKER=marker)
        process = subprocess.Popen([sys.executable, '-c', code], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while not os.path.exists(marker + '.ready') and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(os.path.exists(marker + '.ready'), 'child did not reach signal wait')
            process.terminate()
            self.assertNotEqual(process.wait(timeout=5), 0)
            with open(marker) as f:
                self.assertEqual(f.read(), 'flushed')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for path in (marker, marker + '.ready'):
                if os.path.exists(path): os.unlink(path)

    def test_null_resolve_code_is_a_validation_error(self):
        import json
        import api
        self.assertEqual(api.handle_api('/api/resolve_code', json.dumps({'code': None})),
                         {'error': 'invalid_code'})

    def test_http_cors_preflight_is_scoped_to_app_origin(self):
        import main
        class Request:
            def __init__(self, origin):
                self.headers = {'Origin': origin, 'Host': 'app.example.test'}
        with patch.object(main.config, 'WEBAPP_URL', 'https://app.example.test/'):
            self.assertEqual(main.MainHandler._cors_origin(Request('https://app.example.test')),
                             'https://app.example.test')
            self.assertIsNone(main.MainHandler._cors_origin(Request('https://evil.example')))

    def test_unhashable_lang_does_not_break_finished_strip_shot(self):
        from types import SimpleNamespace
        import api
        class Board:
            def __init__(self, sunk): self.sunk = sunk
            def all_sunk(self): return self.sunk
        game = SimpleNamespace(
            code='LANG01', player1_id=1, player2_id=2, phase='finished', strip=True,
            board1=Board(True), board2=Board(False), strip_stakes={1: 'photo'},
            player_num=lambda uid: 1, opponent_id=lambda uid: 2,
            current_player=lambda: 1)
        with patch.dict(api.games, {'LANG01': game}), patch.object(api, 'shoot', return_value={'ok': True}), \
                patch.object(api, 'as_dict', return_value={}), patch.object(api, '_mark_active'), \
                patch.object(api, '_record_match_stats'), patch.object(api, '_notify_opponent', return_value=[]), \
                patch.object(api, 'save'), patch.object(api, 'flush') as flush:
            response = api._handle_shoot({'r': 0, 'c': 0, 'lang': []}, 1, 'LANG01')
        self.assertEqual(response[0]['ok'], True)
        flush.assert_called_once_with()

    def test_unhashable_game_type_returns_validation_error(self):
        import api
        self.assertEqual(api._handle_message_opponent({'game': []}, 1, None),
                         {'ok': False, 'error': 'unknown_game'})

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

    def test_backgammon_move_notifications_use_unique_turn_key(self):
        import api
        class FakeGame:
            code = 'BGNOTIF'
            player1_id, player2_id = 815, 816
            solo = False
            phase = 'playing'
            turn = 1
            visual_seq = 0
            def player_color(self, uid): return 1 if uid == self.player1_id else -1
            def opponent_id(self, uid): return self.player2_id if uid == self.player1_id else self.player1_id
            def get_state(self, uid): return {'turn': self.turn}
            def move(self, uid, _src, _dst):
                self.visual_seq += 1
                self.turn = -1 if uid == self.player1_id else 1
                return self.get_state(uid)
        game = FakeGame()
        events = []
        with patch.dict(api.bg_games, {game.code: game}), patch.object(api, 'save'), \
                patch.object(api, '_mark_active'), \
                patch.object(api, '_notify_opponent', side_effect=lambda g,u,t,e,*a,**k: events.append(e) or []):
            for uid in (game.player1_id, game.player2_id, game.player1_id):
                api._handle_bg_move({'from': 1, 'to': 2}, uid, game.code)
        self.assertEqual(len(events), 3)
        self.assertEqual(len(set(events)), 3)

    def test_durak_easy_bot_uses_different_legal_attack_policy(self):
        import random
        from durak import DurakGame, PHASE_ATTACK
        hand = [
            {'id': 11, 'rank': 6, 'suit': 'hearts'},
            {'id': 12, 'rank': 9, 'suit': 'hearts'},
            {'id': 13, 'rank': 12, 'suit': 'hearts'},
        ]
        easy = DurakGame('DKEASY', 1, 0, solo=True, difficulty=1, rng=random.Random(0))
        medium = DurakGame('DKMED', 1, 0, solo=True, difficulty=2, rng=random.Random(0))
        for game in (easy, medium):
            game.rng = random.Random(0)
            game.phase = PHASE_ATTACK
            game.attacker = 2
            game.hands[2] = [dict(card) for card in hand]
            game.trump_suit = 'spades'
        easy_action = easy.bot_action()
        self.assertEqual(easy_action['action'], 'attack')
        self.assertEqual(easy_action['card_id'], 12)
        self.assertEqual(medium.bot_action()['card_id'], 11)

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

    def test_backgammon_multiplayer_starts_waiting(self):
        import api
        uid = 982
        with patch.object(api, 'save'):
            created = api._do_bg_new_multi({'variant': 'short'}, uid)
        self.assertEqual(api.bg_games[created['code']].phase, 'waiting')
        api._evict_game(created['code'], api.bg_games, api.bg_player_games)

    def test_poker_dice_surrender_retry_uses_player_number_state(self):
        import api
        from poker_dice import PokerDiceGame
        game = PokerDiceGame('PDSURR', 983, 984)
        game.phase = 'finished'
        with patch.dict(api.pd_games, {game.code: game}):
            response = api._handle_pd_surrender({'code': game.code}, 984, game.code)
        self.assertTrue(response[0]['already_finished'])
        self.assertEqual(response[0]['state']['you'], 2)

    def test_confirm_retry_and_surrender_retry_are_idempotent(self):
        import api
        uid = 81001
        with patch.object(api, 'save'), patch.object(api, 'flush') as flush, patch.object(api, '_mark_active'), \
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
            api.games[code].bot_pending_first = True
            first_surrender = api._handle_surrender({'code': code}, uid, code)
            second_surrender = api._handle_surrender({'code': code}, uid, code)
            self.assertTrue(first_surrender[0]['ok'])
            self.assertTrue(second_surrender[0]['ok'])
            self.assertTrue(second_surrender[0]['already_finished'])
            self.assertFalse(api.games[code].bot_pending_first)
            self.assertEqual(record.call_count, 1)
            flush.assert_called_once_with()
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

    def test_notification_outbox_trim_also_releases_dropped_event_keys(self):
        import notifications
        class Game:
            solo = False
            notification_events = set()
            notification_outbox = []
            last_activity = {}
        game = Game()
        with patch('notifications.time.time', return_value=10_000):
            for n in range(600):
                notifications.notify_recipient(game, 1, 'move', f'evt:{n}', force=True)
        retained = {entry['event_key'] for entry in game.notification_outbox}
        self.assertEqual(len(game.notification_outbox), 500)
        self.assertEqual(game.notification_events, retained)

    def test_terminal_game_suppresses_queued_turn_reminder_only(self):
        import notifications
        class Game:
            phase = 'finished'
        game = Game()
        turn = notifications._PendingNotification(2, '⚓ Ваш ход в игре.', game, 'move:1')
        surrender = notifications._PendingNotification(2, 'Соперник сдался.', game, 'surrender')
        self.assertTrue(notifications._is_stale_turn_notification(turn))
        self.assertFalse(notifications._is_stale_turn_notification(surrender))
        game.phase = 'playing'
        self.assertFalse(notifications._is_stale_turn_notification(turn))

    def test_notify_queue_order_matches_serialized_state_mutations(self):
        import api
        entered_first_enqueue = threading.Event()
        queued = []
        def handler(data, uid, code):
            return {'ok': True}, [(uid, data['label'])]
        def enqueue(pending):
            label = pending[0][1]
            if label == 'first':
                entered_first_enqueue.set()
                time.sleep(0.05)
            queued.append(label)
        def request(label):
            api.handle_api('/api/join', json.dumps({'code': 'ORDER', 'label': label}))
        with patch.object(api, '_authenticate', return_value=99), \
                patch.dict(api._HANDLERS, {'/api/join': handler}), \
                patch.object(api, '_enqueue_notifications', side_effect=enqueue):
            first = threading.Thread(target=request, args=('first',))
            second = threading.Thread(target=request, args=('second',))
            first.start()
            self.assertTrue(entered_first_enqueue.wait(1))
            second.start()
            first.join(1); second.join(1)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(queued, ['first', 'second'])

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

    def test_backgammon_expert_lookahead_excludes_candidate_die(self):
        import backgammon
        game = BackgammonGame('BGEXPERTDIE', 11, 22, solo=True, difficulty=4)
        game.dice = [6, 1]
        game.used_dice = 0
        with patch.object(backgammon, 'legal_moves_for_die', return_value=[(0, 1)]), \
                patch.object(backgammon, 'apply_move', return_value=0), \
                patch.object(backgammon, '_score_sequence', return_value=0) as score, \
                patch.object(backgammon, '_expert_board_score', return_value=0), \
                patch.object(backgammon, 'evaluate_move', return_value=0):
            self.assertEqual(game._choose_expert_move(1), (0, 1))
        self.assertEqual(score.call_args.args[-1], [6])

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
        from types import SimpleNamespace
        isolated = {'test': SimpleNamespace(games={restored.code: restored})}
        # The notification worker runs in the background and shares the live
        # outbox index. Keep this fixture in private index/lock/event objects
        # so rebuilding it cannot race with other tests or mutate global state.
        with patch.object(notifications, 'REGISTRIES', isolated), \
                patch.object(notifications, '_pending_outbox_games', {}), \
                patch.object(notifications, '_outbox_index_lock', threading.Lock()), \
                patch.object(notifications, '_recover_outbox', threading.Event()):
            notifications.rebuild_outbox_index()
            recovered = list(notifications._restored_pending())
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0][1]['recipient'], 2)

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

    def test_http_body_framing_accepts_chunked_identity_and_rejects_ambiguity(self):
        import io
        from email.message import Message
        from types import SimpleNamespace
        import main

        def handler(headers, body):
            return SimpleNamespace(headers=headers, rfile=io.BytesIO(body))

        headers = Message(); headers['Transfer-Encoding'] = 'chunked'
        self.assertEqual(main._read_request_body(handler(
            headers, b'7\r\n{"x":1}\r\n0\r\n\r\n')), b'{"x":1}')

        headers = Message(); headers['Transfer-Encoding'] = 'identity'; headers['Content-Length'] = '2'
        self.assertEqual(main._read_request_body(handler(headers, b'{}')), b'{}')

        for invalid in ('+2', '1_0', '-1'):
            headers = Message(); headers['Content-Length'] = invalid
            with self.subTest(content_length=invalid), self.assertRaises(main.RequestBodyError):
                main._read_request_body(handler(headers, b'{}'))

        headers = Message(); headers['Content-Length'] = '1'; headers['Content-Length'] = '1'
        with self.assertRaises(main.RequestBodyError):
            main._read_request_body(handler(headers, b'{}'))

        headers = Message(); headers['Transfer-Encoding'] = 'chunked'; headers['Content-Length'] = '7'
        with self.assertRaises(main.RequestBodyError):
            main._read_request_body(handler(headers, b'7\r\n{"x":1}\r\n0\r\n\r\n'))

    def test_http_duplicate_content_length_sends_one_error_response(self):
        import io
        from email.message import Message
        import main
        class Handler:
            def __init__(self):
                self.headers = Message()
                self.headers['Content-Length'] = '1'
                self.headers['Content-Length'] = '1'
                self.rfile = io.BytesIO(b'{}')
                self.close_connection = False
                self.responses = []
            def _json(self, payload, status=200):
                self.responses.append((payload, status))
        handler = Handler()
        main.MainHandler.do_POST(handler)
        self.assertTrue(handler.close_connection)
        self.assertEqual(handler.responses, [({'error': 'ambiguous_request_framing'}, 400)])

    def test_http_access_log_is_debug_level(self):
        import main
        with patch.object(main.logger, 'debug') as debug, \
                patch.object(main.logger, 'info') as info:
            main.MainHandler.log_message(None, 'request %s', 'GET /health')
        debug.assert_called_once_with('HTTP %s', 'GET /health')
        info.assert_not_called()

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

    def test_bot_shared_code_rejects_markup_and_escapes_valid_code(self):
        from bot import format_shared_game_code
        self.assertIsNone(format_shared_game_code('<b>EVIL</b>', 'en'))
        self.assertIsNone(format_shared_game_code(None, 'en'))
        result = format_shared_game_code('<SCRIPT>', 'en')
        self.assertIsNone(result)
        result = format_shared_game_code('ab12cd', 'en')
        self.assertIn('<b>AB12CD</b>', result)
        self.assertNotIn('<SCRIPT>', result)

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

    def test_long2_bar_entry_cannot_complete_six_point_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        # The entry point already contains one checker; entering from the bar
        # would make it a closed point and complete the six-point block.
        board[18] = -1
        for point in range(19, 24):
            board[point] = -2
        self.assertNotIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

    def test_long2_bar_entry_single_does_not_complete_a_six_point_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        for point in range(19, 24):
            board[point] = -2
        self.assertIn((-1, 18), legal_moves_for_die(
            board, 0, [0, 1], [0, 0], BLACK, 6, 'long2'))

    def test_long2_singletons_do_not_complete_a_six_point_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        board[19] = -2
        for point in range(20, 24):
            board[point] = -1
        self.assertIn((19, 18), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

    def test_long2_bar_checker_must_enter_before_board_moves(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        board[20] = -2
        moves = legal_moves_for_die(board, 0, [0, 1], [0, 0], BLACK, 1, 'long2')
        self.assertEqual(moves, [(-1, 23)])

    def test_long2_single_checkers_do_not_form_a_six_point_block(self):
        from backgammon import legal_moves_for_die, BLACK
        board = [0] * 24
        for point in range(14, 21):
            board[point] = -1
        self.assertIn((20, 19), legal_moves_for_die(
            board, 0, [0, 0], [0, 0], BLACK, 1, 'long2'))

    def test_long2_single_opponent_checker_remains_a_legal_hit(self):
        from backgammon import legal_moves_for_die, WHITE
        board = [0] * 24
        board[19] = -1
        board[20] = 1
        self.assertIn((20, 19), legal_moves_for_die(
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
