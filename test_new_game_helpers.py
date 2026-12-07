"""Characterization tests for game creation, difficulty validation and
``cancel_waiting`` in poker dice, checkers and backgammon.
Run: python3 -m unittest -v test_new_game_helpers
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "new-game-test-token")

import api

P1, P2 = 1001, 2002


def split(result):
    return (result[0], result[1]) if isinstance(result, tuple) else (result, [])


class NewGameHelperTests(unittest.TestCase):
    def setUp(self):
        for d in (api.pd_games, api.pd_player_games, api.checkers_games,
                  api.checkers_player_games, api.bg_games, api.bg_player_games):
            d.clear()
        for target in ("save", "flush"):
            p = patch.object(api, target, lambda: None)
            p.start()
            self.addCleanup(p.stop)

    def test_solo_games_start_in_roll_phase(self):
        cases = [
            ("pd", api.pd_games, api._do_pd_new_solo),
            ("checkers", api.checkers_games, api._do_checkers_new_solo),
            ("bg", api.bg_games, api._do_bg_new_solo),
        ]
        for name, games, new_solo in cases:
            with self.subTest(game=name):
                r = new_solo({"difficulty": 2}, P1)
                self.assertTrue(r["ok"])
                game = games[r["code"]]
                self.assertTrue(game.solo)
                self.assertEqual(game.phase, "roll")
                self.assertEqual(game.difficulty, 2)
                self.assertEqual(game.first_roll, {1: None, 2: None})
                self.assertIn("state", r)

    def test_bot_player_id_is_zero_in_solo(self):
        self.assertEqual(api.pd_games[api._do_pd_new_solo({"difficulty": 1}, P1)["code"]].player2_id, 0)
        self.assertEqual(api.bg_games[api._do_bg_new_solo({"difficulty": 1}, P1)["code"]].player2_id, 0)
        ck = api.checkers_games[api._do_checkers_new_solo({"difficulty": 1}, P1)["code"]]
        self.assertEqual(ck.player2_id, 0)

    def test_multi_games_wait_for_opponent(self):
        for name, games, new_multi in [
            ("pd", api.pd_games, api._do_pd_new_multi),
            ("checkers", api.checkers_games, api._do_checkers_new_multi),
            ("bg", api.bg_games, api._do_bg_new_multi),
        ]:
            with self.subTest(game=name):
                r = new_multi({}, P1)
                game = games[r["code"]]
                self.assertFalse(game.solo)
                self.assertEqual(game.phase, "waiting")
                self.assertIsNone(game.player2_id)

    def test_difficulty_validation(self):
        for name, new_solo in [("checkers", api._do_checkers_new_solo), ("bg", api._do_bg_new_solo)]:
            with self.subTest(game=name):
                for bad in (0, 5, "3", 2.0, True, None):
                    self.assertEqual(new_solo({"difficulty": bad}, P1), {"error": "invalid_difficulty"}, bad)
                self.assertTrue(new_solo({"difficulty": 4}, P1)["ok"])
        # poker dice keeps its looser behaviour: any int() value is accepted here
        self.assertTrue(api._do_pd_new_solo({"difficulty": 5}, P1)["ok"])

    def test_backgammon_variant_is_kept(self):
        r = api._do_bg_new_solo({"difficulty": 1, "variant": "long"}, P1)
        self.assertEqual(api.bg_games[r["code"]].variant, "long2")
        r = api._do_bg_new_multi({"variant": "long"}, P1)
        self.assertEqual(api.bg_games[r["code"]].variant, "long2")
        r = api._do_bg_new_multi({}, P1)
        self.assertEqual(api.bg_games[r["code"]].variant, "short")

    def test_cancel_waiting(self):
        cases = [
            ("checkers", api.checkers_games, api.checkers_player_games,
             api._do_checkers_new_multi, api._handle_checkers_surrender, api._handle_checkers_join),
            ("bg", api.bg_games, api.bg_player_games,
             api._do_bg_new_multi, api._handle_bg_surrender, api._handle_bg_join),
        ]
        for name, games, player_games, new_multi, surrender, join in cases:
            with self.subTest(game=name):
                code = new_multi({}, P1)["code"]
                # somebody else cannot cancel
                other, _ = split(surrender({"cancel_waiting": True}, P2, code))
                self.assertNotEqual(other, {"ok": True, "cancelled": True})
                self.assertIn(code, games)
                # the creator can
                r, _ = split(surrender({"cancel_waiting": True}, P1, code))
                self.assertEqual(r, {"ok": True, "cancelled": True})
                self.assertNotIn(code, games)
                self.assertNotIn(str(P1), player_games)

    def test_cancel_waiting_after_join_is_refused(self):
        for name, new_multi, surrender, join, games in [
            ("checkers", api._do_checkers_new_multi, api._handle_checkers_surrender,
             api._handle_checkers_join, api.checkers_games),
            ("bg", api._do_bg_new_multi, api._handle_bg_surrender,
             api._handle_bg_join, api.bg_games),
        ]:
            with self.subTest(game=name):
                code = new_multi({}, P1)["code"]
                with patch.object(api, "_notify_opponent", lambda *a, **k: []):
                    join({}, P2, code)
                r, _ = split(surrender({"cancel_waiting": True}, P1, code))
                self.assertEqual(r, {"error": "cannot_cancel_started_game"})
                self.assertIn(code, games)

    def test_cancel_waiting_on_solo_game_is_refused(self):
        # a solo game is never in the "waiting" phase
        code = api._do_checkers_new_solo({"difficulty": 1}, P1)["code"]
        r, _ = split(api._handle_checkers_surrender({"cancel_waiting": True}, P1, code))
        self.assertEqual(r, {"error": "cannot_cancel_started_game"})


if __name__ == "__main__":
    unittest.main()
