"""Durak with three or four seats: bots next to the player or a friend."""
import os
import random
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "durak-test-token")

import api
import stats
from durak import DurakGame, PHASE_ATTACK, PHASE_DEFEND, PHASE_THROW, PHASE_FINISHED


def card(card_id, rank, suit):
    return {"id": card_id, "rank": rank, "suit": suit}


def three_seat_table(hands, trump="S"):
    """Solo game with two bots and fixed hands; the deck keeps the game alive."""
    g = DurakGame("MULTI3", 100, solo=True, bots=2, rng=random.Random(1))
    g.started = True
    g.hands = {p: list(h) for p, h in hands.items()}
    g.trump_card, g.trump_suit = None, trump
    g.deck = [card(990 + i, 7, "C") for i in range(20)]
    g.attacker, g.defender = 1, 2
    g.phase = PHASE_ATTACK
    g.attack_limit = 6
    g.table, g.take_ranks, g.passed = [], [], []
    g.revision = 0
    return g


class DurakSeatsTests(unittest.TestCase):
    def test_seats_and_bots(self):
        self.assertEqual(DurakGame("A", 1, solo=True, bots=3).bot_seats, [2, 3, 4])
        self.assertEqual(DurakGame("B", 1, bots=2).bot_seats, [3, 4])
        self.assertEqual(DurakGame("C", 1).bot_seats, [])
        self.assertEqual(DurakGame("D", 1, solo=True).bot_seats, [2])
        # Never more than four seats.
        self.assertEqual(DurakGame("E", 1, bots=9).num_players, 4)
        self.assertEqual(DurakGame("F", 1, solo=True, bots=0).num_players, 2)

    def test_deal_for_four(self):
        g = DurakGame("G", 1, solo=True, bots=3, rng=random.Random(3))
        g.start(1)
        for p in (1, 2, 3, 4):
            self.assertEqual(len(g.hands[p]), 6)
        self.assertEqual(len(g.deck) + 1, 36 - 24)
        self.assertEqual(g.defender, g.attacker % 4 + 1)
        st = g.get_state(1)
        self.assertEqual(len(st["players"]), 4)
        self.assertNotIn("hands", st)

    def test_other_player_throws_in_and_attacker_must_say_beaten(self):
        g = three_seat_table({
            1: [card(1, 9, "H"), card(9, 12, "D")],
            2: [card(2, 10, "H"), card(8, 13, "D")],
            3: [card(3, 10, "D"), card(7, 6, "C")],
        })
        self.assertTrue(g._attack_p(1, 1))
        self.assertTrue(g._defend_p(2, 1, 2))      # 10♥ on the table now
        self.assertEqual(g.phase, PHASE_THROW)
        self.assertEqual(g._attack_options(3), [3])  # seat 3 may throw 10♦
        self.assertTrue(g._pass_p(1))               # attacker: «бито»
        self.assertEqual(g.phase, PHASE_THROW)      # seat 3 still may throw
        self.assertTrue(g._attack_p(3, 3))
        self.assertEqual(g.phase, PHASE_DEFEND)
        self.assertTrue(g._defend_p(2, g.table[-1]["id"], 8))
        self.assertEqual(g.passed, [])              # new rank: everyone again
        self.assertTrue(g._pass_p(1))
        # Seat 3 has nothing that fits: the kon closes by itself.
        self.assertEqual(g.phase, PHASE_ATTACK)
        self.assertEqual(len(g.discard), 4)
        self.assertEqual((g.attacker, g.defender), (2, 3))

    def test_take_passes_the_attack_past_the_taker(self):
        g = three_seat_table({
            1: [card(1, 9, "H")],
            2: [card(2, 6, "C")],
            3: [card(3, 6, "D")],
        })
        g._attack_p(1, 1)
        self.assertTrue(g._take_p(2))
        self.assertEqual(g.phase, PHASE_ATTACK)     # nobody can throw: closed
        self.assertEqual((g.attacker, g.defender), (3, 1))

    def test_game_ends_when_one_player_keeps_cards(self):
        g = three_seat_table({
            1: [card(1, 9, "H")],
            2: [card(2, 10, "H")],
            3: [card(3, 6, "C")],
        })
        g.deck = []
        g._attack_p(1, 1)
        g._defend_p(2, 1, 2)
        g._pass_p(1)
        self.assertEqual(g.phase, PHASE_FINISHED)
        self.assertEqual(g.loser, 3)
        self.assertIsNone(g.winner)
        self.assertEqual(g.result_for(1), "win")
        self.assertEqual(g.result_for(3), "loss")

    def test_out_players_are_skipped(self):
        g = three_seat_table({
            1: [card(1, 9, "H"), card(4, 11, "C")],
            2: [card(2, 10, "H")],
            3: [card(3, 6, "C"), card(5, 8, "C")],
        })
        g.deck = []
        g._attack_p(1, 1)
        g._defend_p(2, 1, 2)                        # seat 2 is out now
        g._pass_p(1)
        self.assertNotEqual(g.phase, PHASE_FINISHED)
        self.assertEqual((g.attacker, g.defender), (3, 1))
        self.assertTrue(g.get_state(1)["players"][1]["out"])

    def test_bot_waits_for_people_to_throw_in(self):
        # Seat 1 (person) attacks, bot 2 beats, bot 3 could throw 10♦ too:
        # it must wait until the person throws or says «бито».
        g = three_seat_table({
            1: [card(1, 9, "H"), card(4, 10, "C")],
            2: [card(2, 10, "H"), card(8, 13, "D"), card(6, 14, "C")],
            3: [card(3, 10, "D"), card(7, 6, "C")],
        })
        g._attack_p(1, 1)
        self.assertEqual(g.bot_action()["seat"], 2)   # the defender answers
        g.bot_turn()
        self.assertEqual(g.phase, PHASE_THROW)
        self.assertIsNone(g.bot_action())             # person first
        self.assertTrue(g._pass_p(1))
        self.assertEqual(g.bot_action(), {"action": "attack", "card_id": 3, "seat": 3})

    def test_others_throw_in_cards_stay_private(self):
        g = three_seat_table({
            1: [card(1, 9, "H")],
            2: [card(2, 10, "H"), card(8, 13, "D")],
            3: [card(3, 10, "D"), card(7, 6, "C")],
        })
        g._attack_p(1, 1)
        g._defend_p(2, 1, 2)
        g._pass_p(1)
        self.assertEqual(g.phase, PHASE_THROW)          # seat 3 could throw 10♦
        seat3 = g.get_state(2)["players"][2]
        self.assertFalse(seat3["acting"])

    def test_player_who_is_out_cannot_surrender(self):
        g = three_seat_table({
            1: [], 2: [card(2, 10, "H")], 3: [card(3, 6, "C")],
        })
        g.deck = []
        g.attacker, g.defender = 2, 3
        self.assertIsNone(g.surrender(100))
        self.assertNotEqual(g.phase, PHASE_FINISHED)

    def test_serialization_keeps_seats(self):
        g = DurakGame("S", 1, 2, bots=2, rng=random.Random(5))
        g.start(1)
        r = DurakGame.from_dict(g.to_dict())
        self.assertEqual(r.num_players, 4)
        self.assertEqual(r.bot_seats, [3, 4])
        self.assertEqual(r.get_state(1)["hand"], g.get_state(1)["hand"])

    def test_random_games_always_finish(self):
        for seed in range(150):
            for bots in (1, 2, 3):
                g = DurakGame("R", 1, solo=True, bots=bots, rng=random.Random(seed),
                              difficulty=1 + seed % 2)
                g.start(1)
                rnd = random.Random(seed)
                for _ in range(2000):
                    if g.phase == PHASE_FINISHED:
                        break
                    if g.bot_turn() is not None:
                        continue
                    legal = g.get_state(1)["legal_actions"]
                    self.assertTrue(legal, f"stuck seed={seed} bots={bots}")
                    a = rnd.choice(legal)
                    kind = a["action"]
                    if kind == "attack":
                        ok = g.attack(1, a["card_id"])
                    elif kind == "defend":
                        ok = g.defend(1, a["attack_id"], a["card_id"])
                    elif kind == "take":
                        ok = g.take(1)
                    else:
                        ok = g.end_attack(1)
                    self.assertIsNotNone(ok)
                self.assertEqual(g.phase, PHASE_FINISHED, f"seed={seed} bots={bots}")
                total = sum(len(h) for h in g.hands.values()) + len(g.discard)
                self.assertEqual(total, 36)


class DurakSeatsApiTests(unittest.TestCase):
    def setUp(self):
        api.durak_games.clear()
        api.durak_player_games.clear()
        for uid in (1001, 1002, 1003, 2002):
            stats.reset_stats(uid)
        for p in (patch.object(api, "save", lambda: None),
                  patch.object(api, "flush", lambda: None),
                  patch.object(api, "_notify_opponent", lambda *a, **k: [])):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(api.durak_games.clear)
        self.addCleanup(api.durak_player_games.clear)

    @staticmethod
    def unwrap(r):
        return r[0] if isinstance(r, tuple) else r

    def test_new_solo_with_bots(self):
        r = self.unwrap(api._handle_durak_new_solo({"difficulty": 2, "bots": 3}, 1001, None))
        self.assertTrue(r["ok"])
        self.assertEqual(r["state"]["num_players"], 4)
        r = self.unwrap(api._handle_durak_new_solo({"bots": 99}, 1002, None))
        self.assertEqual(r["state"]["num_players"], 4)
        r = self.unwrap(api._handle_durak_new_solo({"bots": "x"}, 1003, None))
        self.assertEqual(r["state"]["num_players"], 2)

    def test_one_client_drives_the_bots(self):
        from api_durak import _is_bot_driver, BOT_DRIVER_IDLE
        r = self.unwrap(api._handle_durak_new_multi({"bots": 1}, 1001, None))
        game = api.durak_games[r["code"]]
        game.player2_id = 2002
        now = 1000.0
        game.last_activity = {"1001": now - 1, "2002": now - 1}
        self.assertTrue(_is_bot_driver(game, 1, now))
        self.assertFalse(_is_bot_driver(game, 2, now))
        game.last_activity["1001"] = now - BOT_DRIVER_IDLE - 1   # creator went quiet
        self.assertFalse(_is_bot_driver(game, 1, now))
        self.assertTrue(_is_bot_driver(game, 2, now))

    def test_non_driver_bot_request_moves_nothing(self):
        r = self.unwrap(api._handle_durak_new_multi({"bots": 2}, 1001, None))
        code = r["code"]
        self.unwrap(api._handle_durak_join({"code": code}, 2002, code))
        game = api.durak_games[code]
        import time as _t
        game.last_activity = {"1001": _t.time(), "2002": _t.time()}
        rev = game.revision
        out = self.unwrap(api._handle_durak_bot_turn({"code": code, "revision": rev}, 2002, code))
        self.assertTrue(out["ok"])
        self.assertEqual(game.revision, rev)
        self.assertFalse(out["needs_bot_turn"])

    def test_multi_difficulty_overflow_is_not_a_crash(self):
        r = self.unwrap(api._handle_durak_new_multi({"difficulty": float("inf")}, 1001, None))
        self.assertTrue(r["ok"])

    def test_friend_with_bots_plays_to_the_end(self):
        r = self.unwrap(api._handle_durak_new_multi({"bots": 2}, 1001, None))
        code = r["code"]
        self.assertEqual(r["state"]["phase"], "waiting")
        self.assertFalse(r["state"]["needs_bot_turn"])
        self.unwrap(api._handle_durak_join({"code": code}, 2002, code))
        game = api.durak_games[code]
        self.assertEqual(game.num_players, 4)
        rnd = random.Random(7)
        for _ in range(3000):
            if game.phase == PHASE_FINISHED:
                break
            st = game.get_state(1)
            if st["needs_bot_turn"]:
                uid = rnd.choice((1001, 2002))
                out = self.unwrap(api._handle_durak_bot_turn(
                    {"code": code, "revision": st["revision"]}, uid, code))
                self.assertTrue(out.get("ok"), out)
                continue
            moved = False
            for uid, pnum in ((1001, 1), (2002, 2)):
                legal = game.get_state(pnum)["legal_actions"]
                if not legal:
                    continue
                a = rnd.choice(legal)
                route = {"attack": api._handle_durak_attack, "defend": api._handle_durak_defend,
                         "take": api._handle_durak_take, "end_attack": api._handle_durak_end_attack}[a["action"]]
                payload = dict(a, code=code, revision=game.revision)
                out = self.unwrap(route(payload, uid, code))
                self.assertTrue(out.get("ok"), out)
                moved = True
                break
            self.assertTrue(moved, "nobody can move")
        self.assertEqual(game.phase, PHASE_FINISHED)
        totals = [stats.get_stats(u)["total"] for u in (1001, 2002)]
        self.assertEqual(totals, [1, 1])
        self.assertEqual(stats.get_stats(1001)["history"][0]["opponent"], 2002)
        self.assertEqual(stats.get_stats(2002)["history"][0]["opponent"], 1001)
        results = {game.result_for(1), game.result_for(2)}
        self.assertTrue(results <= {"win", "loss", "draw"})


if __name__ == "__main__":
    unittest.main()
