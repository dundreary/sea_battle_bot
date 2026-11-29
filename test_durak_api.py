"""API-level tests for Durak. Run: python3 -m unittest -v test_durak_api"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "durak-test-token")

import api
import stats
from durak import DurakGame
from test_durak import FixedRNG


class DurakApiTests(unittest.TestCase):
    def setUp(self):
        api.dk.games.clear()
        api.dk.player_games.clear()
        stats.reset_stats(1001)
        stats.reset_stats(2002)
        self.patches = [
            patch.object(api, "save", lambda: None),
            patch.object(api, "flush", lambda: None),
            patch.object(api, "_notify_opponent", lambda *a, **k: []),
            patch.object(api, "_durak_rng_factory", FixedRNG),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(self.stop_patches)

    def stop_patches(self):
        for p in reversed(self.patches):
            p.stop()

    @staticmethod
    def take_action(result):
        return result[0] if isinstance(result, tuple) else result

    def play_solo(self, uid=1001):
        r = self.take_action(api._handle_durak_new_solo({"difficulty": 1}, uid, None))
        code = r["code"]
        for _ in range(400):
            r = self.take_action(api._handle_durak_state({"code": code}, uid, code))
            if "state" not in r:
                return code, {"phase": "finished", "winner": None}
            st = r["state"]
            if st["phase"] == "finished":
                return code, st
            result = None
            if st["needs_bot_turn"]:
                result = self.take_action(api._handle_durak_bot_turn(
                    {"code": code, "revision": st["revision"]}, uid, code))
            else:
                legal = st["legal_actions"]
                if not st["my_turn"]:
                    self.fail(f"nobody can move in phase {st['phase']}")
                move = next((a for a in legal if a["action"] == "defend"), None)
                if move:
                    result = self.take_action(api._handle_durak_defend(
                        {"code": code, "attack_id": move["attack_id"],
                         "card_id": move["card_id"], "revision": st["revision"]}, uid, code))
                elif any(a["action"] == "take" for a in legal):
                    result = self.take_action(api._handle_durak_take(
                        {"code": code, "revision": st["revision"]}, uid, code))
                else:
                    move = next((a for a in legal if a["action"] == "attack"), None)
                    if move:
                        result = self.take_action(api._handle_durak_attack(
                            {"code": code, "card_id": move["card_id"],
                             "revision": st["revision"]}, uid, code))
                    else:
                        move = next((a for a in legal if a["action"] == "end_attack"), None)
                        if move:
                            result = self.take_action(api._handle_durak_end_attack(
                                {"code": code, "revision": st["revision"]}, uid, code))
                        else:
                            self.fail(f"no legal action in phase {st['phase']}")
            if result and result.get("state", {}).get("phase") == "finished":
                return code, result["state"]
        self.fail("game did not finish in 400 steps")

    def test_solo_game_reaches_finished(self):
        code, st = self.play_solo()
        self.assertEqual(st["phase"], "finished")
        self.assertIn(st["winner"], (1, 2, None))
        self.assertIn(code, api.durak_games)  # result stays available to both players
        result = api._handle_durak_state({"code": code}, 1001, code)
        self.assertEqual(result["state"]["phase"], "finished")
        record = stats.get_stats(1001)
        self.assertGreaterEqual(record["total"], 1)

    def test_solo_state_computes_bot_turn_once(self):
        game = DurakGame("BOTSTATE", 1001, solo=True, rng=FixedRNG())
        game.start(1001)
        api.durak_games[game.code] = game
        expected = game._needs_bot(2)
        with patch.object(game, "_needs_bot", wraps=game._needs_bot) as needs_bot:
            response = api._handle_durak_state({"code": game.code}, 1001, game.code)
        self.assertTrue(response["ok"])
        self.assertEqual(needs_bot.call_count, 1)
        self.assertEqual(response["state"]["needs_bot_turn"], expected)

    def test_finished_surrender_retry_is_idempotent(self):
        code, _ = self.play_solo()
        before = stats.get_stats(1001)["total"]
        state = api.durak_games[code].get_state(1)
        retry = api._handle_durak_surrender(
            {"code": code, "revision": state["revision"]}, 1001, code)
        self.assertTrue(retry["ok"])
        self.assertTrue(retry["already_finished"])
        self.assertEqual(stats.get_stats(1001)["total"], before)

    def test_multi_membership_and_revision(self):
        r = self.take_action(api._handle_durak_new_multi({}, 1001, None))
        code = r["code"]
        self.assertEqual(r["state"]["phase"], "waiting")
        joined = self.take_action(api._handle_durak_join({"code": code}, 2002, code))
        self.assertEqual(joined["state"]["phase"], "attack")
        self.assertIn(joined["state"]["you"], (1, 2))
        # Outsider cannot see or mutate the game.
        outsider = api._handle_durak_state({"code": code}, 9999, code)
        self.assertEqual(outsider["error"], "not_in_game")
        attack = api._handle_durak_attack({"code": code, "card_id": 1}, 9999, code)
        self.assertEqual(attack["error"], "not_in_game")
        # Stale revision is rejected.
        st = self.take_action(api._handle_durak_state({"code": code}, 1001, code))["state"]
        move = next(a for a in st["legal_actions"] if a["action"] == "attack")
        card_id = move["card_id"]
        stale = api._handle_durak_attack(
            {"code": code, "card_id": card_id, "revision": st["revision"] + 5}, 1001, code)
        self.assertEqual(stale["error"], "stale_revision")
        missing = api._handle_durak_attack({"code": code, "card_id": card_id}, 1001, code)
        self.assertEqual(missing["error"], "stale_revision")
        first = self.take_action(api._handle_durak_attack(
            {"code": code, "card_id": card_id, "revision": st["revision"]}, 1001, code))
        self.assertTrue(first["ok"])
        replay = api._handle_durak_attack(
            {"code": code, "card_id": card_id, "revision": st["revision"]}, 1001, code)
        self.assertEqual(replay["error"], "stale_revision")

    def test_solo_game_cannot_be_joined(self):
        r = self.take_action(api._handle_durak_new_solo({"difficulty": 1}, 1001, None))
        code = r["code"]
        out = api._handle_durak_join({"code": code}, 2002, code)
        self.assertEqual(out["error"], "not_found")
        self.assertIsNone(api.durak_games[code].player2_id)

    def test_waiting_game_cancel_has_no_result_or_stats(self):
        r = self.take_action(api._handle_durak_new_multi({}, 1001, None))
        code = r["code"]
        result = self.take_action(api._handle_durak_surrender(
            {"code": code, "revision": r["state"]["revision"]}, 1001, code))
        self.assertTrue(result["cancelled"])
        self.assertIsNone(result["state"].get("winner"))
        self.assertEqual(stats.get_stats(1001)["total"], 0)
        self.assertNotIn(code, api.durak_games)
        again = api._handle_durak_surrender(
            {"code": code, "revision": 0}, 1001, code)
        self.assertEqual(again["error"], "not_found")

    def test_persistence_roundtrip(self):
        r = self.take_action(api._handle_durak_new_solo({"difficulty": 1}, 1001, None))
        code = r["code"]
        st = self.take_action(api._handle_durak_state({"code": code}, 1001, code))["state"]
        if st["needs_bot_turn"]:
            api._handle_durak_bot_turn({"code": code, "revision": st["revision"]}, 1001, code)
        dump = api.dk.games[code].to_dict()
        restored = DurakGame.from_dict(dump)
        self.assertEqual(restored.revision, api.dk.games[code].revision)
        self.assertEqual(restored.get_state(1)["hand"], api.dk.games[code].get_state(1)["hand"])


if __name__ == "__main__":
    unittest.main()
