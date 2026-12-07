"""Characterization tests for the opening-roll handlers of poker dice,
checkers and backgammon. They pin the exact response shape so the handlers can
be refactored into shared functions without changing behaviour.
Run: python3 -m unittest -v test_first_roll_handlers
"""
import os
import unittest
from collections import deque
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "first-roll-test-token")

import api

P1, P2 = 1001, 2002

GAMES = {
    "pd": dict(
        games=lambda: api.pd_games, player_games=lambda: api.pd_player_games,
        new_solo=api._handle_pd_new_solo, new_multi=api._handle_pd_new_multi, join=api._handle_pd_join,
        roll=api._handle_pd_roll_first, reroll=api._handle_pd_reroll_first,
        text="🎲 Ваш ход в игре «Покер в кости».", needs_bot_turn=True),
    "checkers": dict(
        games=lambda: api.checkers_games, player_games=lambda: api.checkers_player_games,
        new_solo=api._handle_checkers_new_solo, new_multi=api._handle_checkers_new_multi,
        join=api._handle_checkers_join,
        roll=api._handle_checkers_roll_first, reroll=api._handle_checkers_reroll_first,
        text="♟ Ваш ход в Шашках.", needs_bot_turn=True),
    "bg": dict(
        games=lambda: api.bg_games, player_games=lambda: api.bg_player_games,
        new_solo=api._handle_bg_new_solo, new_multi=api._handle_bg_new_multi, join=api._handle_bg_join,
        roll=api._handle_bg_roll_first, reroll=api._handle_bg_reroll_first,
        text="🎲 Ваш ход в Нардах.", needs_bot_turn=False),
}


def split(result):
    """Handlers return either a dict or (dict, pending_notifications)."""
    if isinstance(result, tuple):
        return result[0], result[1]
    return result, []


class FirstRollHandlerTests(unittest.TestCase):
    def setUp(self):
        self.notified = []
        self.dice = deque()
        for cfg in GAMES.values():
            cfg["games"]().clear()
            cfg["player_games"]().clear()

        def fake_notify(game, uid, text, event, *a, **k):
            self.notified.append((uid, text, event))
            return [("pending", uid, text, event)]

        def fake_randint(a, b):
            return self.dice.popleft()

        patches = [
            patch.object(api, "save", lambda: None),
            patch.object(api, "flush", lambda: None),
            patch.object(api, "_notify_recipient", fake_notify),
            patch("base_game.random.randint", fake_randint),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def new_solo(self, cfg):
        r, _ = split(cfg["new_solo"]({"difficulty": 2}, P1, None))
        return r["code"]

    def new_multi(self, cfg):
        r, _ = split(cfg["new_multi"]({}, P1, None))
        code = r["code"]
        j, _ = split(cfg["join"]({}, P2, code))
        self.assertTrue(j.get("ok"), j)
        return code

    def check_needs_bot_turn(self, cfg, resp, expected):
        if cfg["needs_bot_turn"]:
            self.assertIn("needs_bot_turn", resp)
            self.assertIs(resp["needs_bot_turn"], expected)
        else:
            self.assertNotIn("needs_bot_turn", resp)

    def test_solo_roll_first_human_wins(self):
        for name, cfg in GAMES.items():
            with self.subTest(game=name):
                self.notified.clear()
                code = self.new_solo(cfg)
                self.dice.extend([2, 5])  # bot die first, then the human's
                resp, pending = split(cfg["roll"]({}, P1, code))
                self.assertTrue(resp["ok"])
                self.assertTrue(resp["roll_resolved"])
                self.assertEqual(resp["roll"]["winner"], 1)
                self.assertIn("state", resp)
                self.check_needs_bot_turn(cfg, resp, False)
                self.assertEqual(len(pending), 1)
                self.assertEqual([n[1:] for n in self.notified], [(cfg["text"], "started")])

    def test_solo_roll_first_bot_wins(self):
        for name, cfg in GAMES.items():
            with self.subTest(game=name):
                self.notified.clear()
                code = self.new_solo(cfg)
                self.dice.extend([6, 1])
                resp, pending = split(cfg["roll"]({}, P1, code))
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["roll"]["winner"], 2)
                self.check_needs_bot_turn(cfg, resp, True if cfg["needs_bot_turn"] else False)
                self.assertEqual([n[1:] for n in self.notified], [(cfg["text"], "started")])

    def test_solo_tie_then_reroll(self):
        for name, cfg in GAMES.items():
            with self.subTest(game=name):
                self.notified.clear()
                code = self.new_solo(cfg)
                self.dice.extend([3, 3])
                resp, pending = split(cfg["roll"]({}, P1, code))
                self.assertTrue(resp["ok"])
                self.assertFalse(resp["roll_resolved"])
                self.assertTrue(resp["roll"]["tie"])
                self.assertEqual(pending, [])
                self.assertEqual(self.notified, [])
                self.check_needs_bot_turn(cfg, resp, False)

                self.dice.extend([4, 1])  # reroll: human die first, then the bot's
                resp, pending = split(cfg["reroll"]({}, P1, code))
                self.assertTrue(resp["ok"])
                self.assertTrue(resp["roll_resolved"])
                self.assertEqual(resp["roll"]["winner"], 1)
                self.assertIn("state", resp)
                self.check_needs_bot_turn(cfg, resp, False)
                self.assertEqual(len(pending), 1)
                self.assertEqual([n[1:] for n in self.notified], [(cfg["text"], "started")])

    def test_multi_roll_flow_and_reroll(self):
        for name, cfg in GAMES.items():
            with self.subTest(game=name):
                self.notified.clear()
                code = self.new_multi(cfg)
                self.dice.append(3)
                resp, pending = split(cfg["roll"]({}, P1, code))
                self.assertTrue(resp["ok"])
                self.assertFalse(resp["roll_resolved"])
                self.assertEqual(pending, [])
                self.check_needs_bot_turn(cfg, resp, False)

                self.dice.append(3)
                resp, pending = split(cfg["roll"]({}, P2, code))
                self.assertFalse(resp["roll_resolved"])
                self.assertTrue(resp["roll"]["tie"])
                self.assertEqual(self.notified, [])

                # friend mode: reroll only re-throws the caller's die and returns the state
                self.dice.append(5)
                resp, pending = split(cfg["reroll"]({}, P1, code))
                self.assertEqual(set(resp), {"ok", "state"})
                self.assertTrue(resp["ok"])
                self.assertEqual(pending, [])

                self.dice.append(2)
                resp, pending = split(cfg["roll"]({}, P2, code))
                self.assertTrue(resp["roll_resolved"])
                self.assertEqual(resp["roll"]["winner"], 1)
                self.assertEqual(len(pending), 1)
                self.assertEqual([n[1:] for n in self.notified], [(cfg["text"], "started")])

    def test_not_rolling_cases(self):
        for name, cfg in GAMES.items():
            with self.subTest(game=name):
                # waiting game: nobody joined, no dice thrown
                r, _ = split(cfg["new_multi"]({}, P1, None))
                code = r["code"]
                self.assertEqual(split(cfg["roll"]({}, P1, code))[0], {"ok": False, "error": "not_rolling"})
                self.assertEqual(split(cfg["reroll"]({}, P1, code))[0], {"ok": False, "error": "not_rolling"})

                # resolved game: reroll is refused, roll_first just replays the decided roll
                self.notified.clear()
                solo = self.new_solo(cfg)
                self.dice.extend([2, 5])
                cfg["roll"]({}, P1, solo)
                self.assertEqual(split(cfg["reroll"]({}, P1, solo))[0], {"ok": False, "error": "not_rolling"})
                resp, pending = split(cfg["roll"]({}, P1, solo))
                self.assertTrue(resp["ok"])
                self.assertEqual(set(resp), {"ok", "state", "roll", "roll_resolved"})
                self.assertEqual(pending, [])


if __name__ == "__main__":
    unittest.main()
