"""Engine and API coverage for the server-authoritative Filler game."""
import os
import random
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "filler-test-token")

import api
import stats
from filler import CELL_COUNT, COLOR_IDS, FillerGame


class FixedColors:
    def __init__(self):
        self._colors = iter(("red", "blue", "green", "yellow", "purple", "dark"))

    def choice(self, values):
        try:
            color = next(self._colors)
            return color if color in values else values[0]
        except StopIteration:
            return values[0]


class FillerEngineTests(unittest.TestCase):
    def game(self, solo=False):
        return FillerGame("FILL01", 1001, None if solo else 2002,
                          solo=solo, rng=FixedColors())

    def test_board_shape_palette_and_opposite_bases(self):
        game = self.game()
        self.assertEqual(len(game.board), CELL_COUNT)
        self.assertEqual(len(game.owners), CELL_COUNT)
        self.assertTrue(set(game.board).issubset(set(COLOR_IDS)))
        player_base = 6 * 8
        opponent_base = 7
        self.assertEqual((game.owners[player_base], game.owners[opponent_base]), (1, 2))
        self.assertNotEqual(game.player_colors[1], game.player_colors[2])
        self.assertEqual(game.get_state(1001)["scores"], {"mine": 1, "opponent": 1})

    def test_random_boards_have_no_equal_orthogonal_neighbors(self):
        boards = [FillerGame("SEED%02d" % seed, 1001,
                             rng=random.Random(seed)).board for seed in range(12)]
        for board in boards:
            for row in range(7):
                for col in range(8):
                    index = row * 8 + col
                    if col < 7:
                        self.assertNotEqual(board[index], board[index + 1])
                    if row < 6:
                        self.assertNotEqual(board[index], board[index + 8])
        self.assertGreater(len({tuple(board) for board in boards}), 1)

    def test_move_claims_connected_color_only_and_alternates_turn(self):
        game = self.game()
        game.board = ["dark"] * CELL_COUNT
        game.board[0] = "red"
        game.board[-1] = "blue"
        # Two adjacent purple cells are captured together; a disconnected one
        # remains neutral. The opponent's territory is never absorbed.
        game.board[1] = game.board[2] = game.board[20] = "purple"
        game.owners = [0] * CELL_COUNT
        game.owners[0] = 1
        game.owners[-1] = 2
        game.player_colors = {1: "red", 2: "blue"}
        game.phase = "playing"
        state = game.move(1001, "purple")
        self.assertEqual(game.owners[1:3], [1, 1])
        self.assertEqual(game.owners[20], 0)
        self.assertEqual(game.owners[-1], 2)
        self.assertEqual(state["turn"], 2)
        self.assertFalse(state["my_turn"])

    def test_rejects_outsider_wrong_turn_and_either_current_color(self):
        game = self.game()
        self.assertIsNone(game.move(9999, "purple"))
        self.assertIsNone(game.move(2002, "purple"))
        self.assertIsNone(game.move(1001, game.player_colors[1]))
        self.assertIsNone(game.move(1001, game.player_colors[2]))
        self.assertEqual(game.move_count, 0)

    def test_solo_bot_moves_after_player_and_returns_turn(self):
        game = self.game(solo=True)
        human_state = game.move(1001, game.legal_colors(1)[0])
        self.assertEqual(human_state["turn"], 2)
        bot_state = game.bot_move()
        self.assertIsNotNone(bot_state)
        self.assertEqual(bot_state["turn"], 1)
        self.assertTrue(bot_state["my_turn"])
        self.assertEqual(game.move_count, 2)

    def test_round_trip_preserves_board_owners_and_turn(self):
        game = self.game()
        game.move(1001, game.legal_colors(1)[0])
        restored = FillerGame.from_dict(game.to_dict())
        self.assertEqual(restored.board, game.board)
        self.assertEqual(restored.owners, game.owners)
        self.assertEqual(restored.turn, game.turn)
        self.assertEqual(restored.get_state(2002), game.get_state(2002))

    def test_invalid_persisted_board_is_rejected(self):
        data = self.game().to_dict()
        data["board"] = ["red"]
        with self.assertRaises(ValueError):
            FillerGame.from_dict(data)

    def test_final_claim_ends_game_and_scores_owned_cells(self):
        game = self.game()
        game.phase = "playing"
        game.owners = [2] * CELL_COUNT
        game.owners[0] = 1
        game.owners[1] = 0
        game.board = ["dark"] * CELL_COUNT
        game.board[0] = "red"
        game.board[1] = "purple"
        game.player_colors = {1: "red", 2: "blue"}
        state = game.move(1001, "purple")
        self.assertEqual(state["phase"], "finished")
        self.assertEqual(state["winner"], 2)
        self.assertEqual(state["scores"], {"mine": 2, "opponent": 54})


class FillerApiTests(unittest.TestCase):
    def setUp(self):
        api.fl.clear()
        stats.reset_stats(71001)
        stats.reset_stats(71002)
        self.patches = [
            patch.object(api, "save", lambda: None),
            patch.object(api, "flush", lambda: None),
            patch.object(api, "_notify_opponent", lambda *a, **k: []),
        ]
        for patcher in self.patches:
            patcher.start()
        self.addCleanup(self.stop_patches)
        self.addCleanup(api.fl.clear)

    def stop_patches(self):
        for patcher in reversed(self.patches):
            patcher.stop()

    @staticmethod
    def unwrap(result):
        return result[0] if isinstance(result, tuple) else result

    def test_multiplayer_invitation_join_turn_and_membership(self):
        created = self.unwrap(api._handle_filler_new_multi({}, 71001, None))
        code = created["code"]
        self.assertEqual(created["state"]["phase"], "waiting")
        self.assertEqual(api._handle_resolve_code({"code": code}, None, code)["game"], "filler")
        active = api._handle_active_games({"offset": 0}, 71001, None)
        active_filler = next(item for item in active["games"] if item["code"] == code)
        self.assertEqual(active_filler["phase"], "waiting")
        self.assertFalse(active_filler["my_turn"])
        joined = self.unwrap(api._handle_filler_join({"code": code}, 71002, code))
        self.assertEqual(joined["state"]["phase"], "playing")
        self.assertFalse(joined["state"]["my_turn"])
        first_player_state = self.unwrap(api._handle_filler_state(
            {"code": code}, 71001, code))
        self.assertTrue(first_player_state["state"]["my_turn"])
        outsider = api._handle_filler_state({"code": code}, 99999, code)
        self.assertEqual(outsider["error"], "not_in_game")
        moved = self.unwrap(api._handle_filler_move(
            {"code": code, "color": api.filler_games[code].legal_colors(1)[0]}, 71001, code))
        self.assertFalse(moved["state"]["my_turn"])
        self.assertEqual(moved["state"]["turn"], 2)

    def test_solo_endpoint_performs_bot_turn_server_side(self):
        created = self.unwrap(api._handle_filler_new_solo({}, 71001, None))
        code = created["code"]
        color = created["state"]["available_colors"][0]
        moved = self.unwrap(api._handle_filler_move({"code": code, "color": color}, 71001, code))
        self.assertEqual(moved["state"]["turn"], 1)
        self.assertTrue(moved["state"]["my_turn"])
        self.assertEqual(moved["state"]["move_count"], 2)

    def test_final_move_records_multiplayer_stats_once(self):
        created = self.unwrap(api._handle_filler_new_multi({}, 71001, None))
        code = created["code"]
        self.unwrap(api._handle_filler_join({"code": code}, 71002, code))
        game = api.filler_games[code]
        game.phase = "playing"
        game.turn = 1
        game.owners = [2] * CELL_COUNT
        game.owners[0] = 1
        game.owners[1] = 0
        game.board = ["dark"] * CELL_COUNT
        game.board[0] = "red"
        game.board[1] = "purple"
        game.player_colors = {1: "red", 2: "blue"}
        result = self.unwrap(api._handle_filler_move(
            {"code": code, "color": "purple"}, 71001, code))
        self.assertEqual(result["state"]["phase"], "finished")
        self.assertEqual(stats.get_stats(71001)["by_game"]["filler"]["losses"], 1)
        self.assertEqual(stats.get_stats(71002)["by_game"]["filler"]["wins"], 1)


if __name__ == "__main__":
    unittest.main()
