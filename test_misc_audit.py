"""MiscAudit tests (moved out of test_audit_fixes.py)."""
import unittest
import json
from unittest.mock import patch
from game import Board
from backgammon import BackgammonGame


class MiscAuditTests(unittest.TestCase):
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

    def test_null_resolve_code_is_a_validation_error(self):
        import json
        import api
        self.assertEqual(api.handle_api('/api/resolve_code', json.dumps({'code': None})),
                         {'error': 'invalid_code'})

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
