"""Unit tests for the Durak engine. Run: python3 -m unittest -v test_durak"""
import unittest

from durak import DurakGame, PHASE_ATTACK, PHASE_DEFEND, PHASE_THROW, PHASE_FINISHED


def card(card_id, rank, suit):
    return {"id": card_id, "rank": rank, "suit": suit}


class FixedRNG:
    """Deterministic shuffle/choice so deal order is reproducible."""
    def shuffle(self, items):
        items.reverse()

    def choice(self, seq):
        return seq[0]


class DurakEngineTests(unittest.TestCase):
    def make_game(self, solo=False):
        g = DurakGame("DURAK1", 100, 200 if not solo else 0, solo=solo, rng=FixedRNG())
        return g

    def setup_table(self, hand1, hand2, trump="S"):
        g = self.make_game()
        g.started = True
        g.hands = {1: list(hand1), 2: list(hand2)}
        g.trump_card = None
        g.trump_suit = trump
        g.deck = [card(998, 7, "C"), card(999, 8, "D")]  # keep the game alive across refills
        g.attacker, g.defender = 1, 2
        g.phase = PHASE_ATTACK
        g.attack_limit = 6
        g.take_ranks = []
        g.table = []
        g.revision = 0
        return g

    def test_deal_and_lowest_trump_starts(self):
        g = self.make_game()
        g.start(100)
        self.assertEqual(len(g.hands[1]), 6)
        self.assertEqual(len(g.hands[2]), 6)
        trumps = [(c["rank"], p) for p in (1, 2) for c in g.hands[p]
                  if c["suit"] == g.trump_suit]
        expected = min(trumps)[1] if trumps else g.attacker
        self.assertEqual(g.attacker, expected)
        self.assertEqual(g.defender, 3 - g.attacker)

    def test_attack_defend_round_and_role_swap(self):
        g = self.setup_table(
            [card(1, 10, "H"), card(3, 9, "D")],
            [card(2, 13, "H"), card(4, 8, "C")],
        )
        self.assertIsNotNone(g.attack(100, 1))
        self.assertEqual(g.phase, PHASE_DEFEND)
        self.assertIsNotNone(g.defend(200, g.table[0]["id"], 2))
        self.assertEqual(g.phase, PHASE_THROW)
        self.assertEqual(g.discard, [])
        self.assertEqual(len(g.table), 1)
        self.assertIsNotNone(g.table[0]["defense"])
        g.end_attack(100)
        self.assertEqual(len(g.discard), 2)
        self.assertEqual(g.table, [])
        self.assertEqual(g.attacker, 2)
        self.assertEqual(g.defender, 1)
        self.assertEqual(g.phase, PHASE_ATTACK)

    def test_take_keeps_attacker_and_allows_second_attack(self):
        g = self.setup_table(
            [card(1, 10, "H"), card(2, 10, "D"), card(5, 10, "C")],
            [card(3, 14, "H")],
        )
        g.attack(100, 1)
        g.take(200)
        self.assertEqual(len(g.hands[2]), 2)  # own card + taken attack card
        self.assertEqual(g.phase, PHASE_THROW)
        self.assertIsNotNone(g.attack(100, 2))  # same rank may be thrown in
        self.assertEqual(g.phase, PHASE_THROW)
        self.assertTrue(g.get_state(2)["legal_actions"] == [])  # no re-defence after take
        self.assertIsNone(g.defend(200, g.table[0]["id"], 3))
        g.end_attack(100)
        self.assertEqual(g.attacker, 1)
        self.assertEqual(g.defender, 2)

    def test_trump_rules(self):
        g = self.setup_table([card(1, 14, "H")], [card(2, 6, "S"), card(3, 8, "D")])
        g.attack(100, 1)
        self.assertIsNotNone(g.defend(200, g.table[0]["id"], 2))  # trump beats non-trump ace
        g2 = self.setup_table([card(1, 14, "S")], [card(2, 6, "H")])
        g2.attack(100, 1)
        self.assertIsNone(g2.defend(200, g2.table[0]["id"], 2))  # non-trump cannot beat trump

    def test_revision_membership_and_stale_moves(self):
        g = self.setup_table([card(1, 10, "H")], [card(2, 13, "H")])
        self.assertIsNone(g.attack(999, 1))          # not a player
        self.assertIsNone(g.attack(100, 1, revision=5))  # stale revision
        self.assertIsNotNone(g.attack(100, 1, revision=0))
        self.assertIsNone(g.attack(100, 2, revision=0))  # already applied

    def test_serialization_mid_kon(self):
        g = self.setup_table([card(1, 10, "H"), card(2, 9, "D")],
                             [card(3, 13, "H")])
        g.attack(100, 1)
        restored = DurakGame.from_dict(g.to_dict())
        self.assertEqual(restored.revision, g.revision)
        self.assertEqual(restored.phase, g.phase)
        self.assertEqual([c["id"] for c in restored.hands[1]],
                         [c["id"] for c in g.hands[1]])
        self.assertEqual(restored.table[0]["attack"]["id"], 1)
        self.assertIsNotNone(restored.defend(200, 1, 3))

    def test_finish_and_draw(self):
        g = self.setup_table([], [card(2, 9, "H")])
        g.deck = []
        g._maybe_finish()
        self.assertEqual(g.phase, PHASE_FINISHED)
        self.assertEqual(g.winner, 1)  # empty hand wins
        self.assertFalse(g.draw)

        d = self.setup_table([], [])
        d.deck = []
        d._maybe_finish()
        self.assertTrue(d.draw)

    def test_bot_defender_takes_when_it_cannot_beat(self):
        g = DurakGame("BOT1", 100, 0, solo=True, rng=FixedRNG())
        g.started = True
        g.hands = {1: [card(1, 14, "S")], 2: [card(2, 6, "H")]}
        g.trump_suit, g.trump_card = "S", None
        g.deck = [card(999, 7, "C")]
        g.attacker, g.defender = 1, 2
        g.phase = PHASE_ATTACK
        g.attack(100, 1)
        action = g.bot_action()
        self.assertEqual(action["action"], "take")
        self.assertIsNotNone(g.bot_turn())

    def test_bot_defender_state_reuses_defense_options(self):
        from unittest.mock import patch
        g = self.make_game(solo=True)
        g.started = True
        g.hands = {1: [card(1, 6, "C")], 2: [card(2, 8, "C")]}
        g.attacker, g.defender = 1, 2
        g.phase = PHASE_DEFEND
        g.trump_suit = "S"
        g.table = [{"id": 1, "attack": card(3, 7, "C"), "defense": None}]
        with patch.object(g, "_defense_options", wraps=g._defense_options) as options:
            state = g.get_state(2)
        self.assertTrue(state["needs_bot_turn"])
        self.assertEqual(len([a for a in state["legal_actions"] if a["action"] == "defend"]), 1)
        options.assert_called_once_with(2)

    def test_last_attack_waits_for_kon_resolution(self):
        g = self.setup_table(
            [card(1, 6, "H")], [card(2, 7, "H"), card(3, 8, "C")]
        )
        g.deck = []
        g.trump_card = None
        g.attack(100, 1)
        self.assertEqual(g.phase, PHASE_DEFEND)
        self.assertNotEqual(g.phase, "finished")
        self.assertIsNotNone(g.defend(200, 1, 2))
        self.assertNotEqual(g.phase, "finished")
        g.end_attack(100)
        self.assertEqual(g.phase, "finished")
        self.assertEqual(g.winner, 1)  # attacker got rid of the last card

    def test_taken_cards_include_previously_beaten_pairs(self):
        g = self.setup_table(
            [card(1, 10, "H"), card(2, 10, "D"), card(5, 13, "C")],
            [card(3, 13, "H"), card(4, 6, "C")],
        )
        g.attack(100, 1)
        g.defend(200, 1, 3)          # first pair beaten but still on table
        g.attack(100, 2)             # second attack: phase becomes defend again
        self.assertEqual(len(g.table), 2)
        g.take(200)                  # takes every card on the table
        self.assertEqual([c["id"] for c in g.hands[2]], [4, 1, 3, 2])
        self.assertEqual(g.discard, [])
        self.assertTrue(g.take_pending)

    def test_thrown_cards_after_take_go_to_defender(self):
        g = self.setup_table(
            [card(1, 10, "H"), card(2, 10, "D")],
            [card(3, 13, "H")],
        )
        g.attack(100, 1)
        g.take(200)
        g.attack(100, 2)
        g.end_attack(100)
        self.assertIn(2, [c["id"] for c in g.hands[2]])
        self.assertEqual(g.discard, [])

    def test_take_closes_kon_when_attacker_cannot_throw_more(self):
        # 8♣ attack, «беру», 8♥ thrown in: nothing else fits, so the kon
        # closes by itself instead of leaving the defender with no buttons.
        g = self.setup_table(
            [card(1, 8, "C"), card(2, 8, "H"), card(4, 12, "D")],
            [card(3, 6, "H")],
        )
        g.attack(100, 1)
        g.take(200)
        self.assertEqual(g.phase, PHASE_THROW)  # 8♥ can still be thrown in
        g.attack(100, 2)
        self.assertEqual(g.phase, PHASE_ATTACK)
        self.assertFalse(g.take_pending)
        self.assertEqual(g.attacker, 1)
        self.assertTrue({1, 2, 3} <= {c["id"] for c in g.hands[2]})

    def test_take_closes_kon_at_once_when_nothing_to_throw(self):
        g = self.setup_table(
            [card(1, 8, "C"), card(4, 12, "D")],
            [card(3, 6, "H")],
        )
        g.attack(100, 1)
        g.take(200)
        self.assertEqual(g.phase, PHASE_ATTACK)
        self.assertEqual(g.attacker, 1)
        self.assertIn(1, [c["id"] for c in g.hands[2]])

    def test_take_keeps_defense_rank_for_throw_in(self):
        g = self.setup_table(
            [card(1, 6, "H"), card(2, 7, "D")],
            [card(3, 7, "H")],
        )
        g.attack(100, 1)
        g.defend(200, 1, 3)
        g.take(200)
        self.assertIn(7, g.table_ranks())
        self.assertIn(2, g._attack_options(1))

    def test_take_not_allowed_after_all_attacks_beaten(self):
        g = self.setup_table(
            [card(1, 10, "H")], [card(2, 13, "H")]
        )
        g.attack(100, 1)
        g.defend(200, 1, 2)
        self.assertEqual(g.phase, PHASE_THROW)
        self.assertNotIn({"action": "take"}, g.get_state(2)["legal_actions"])
        self.assertIsNone(g.take(200))

    def test_throw_in_by_defense_card_rank(self):
        g = self.setup_table(
            [card(1, 10, "H"), card(2, 7, "D")],
            [card(3, 13, "H")],
        )
        g.attack(100, 1)
        g.defend(200, 1, 3)          # defence card has rank 13
        self.assertNotIn(2, g._attack_options(1))  # rank 7 is not on table
        g2 = self.setup_table(
            [card(1, 10, "H"), card(2, 13, "D")],
            [card(3, 13, "H")],
        )
        g2.attack(100, 1)
        g2.defend(200, 1, 3)         # rank 13 is now a legal throw-in rank
        self.assertIn(2, g2._attack_options(1))

    def test_normal_bot_defends_after_player_attack(self):
        # Regression: the smart defence read entry["rank"], which table entries
        # do not have, so the bot crashed instead of beating the card.
        g = self.setup_table([card(1, 9, "H"), card(3, 6, "C")],
                             [card(2, 12, "H"), card(4, 7, "S")])
        g.solo = True
        g.difficulty = 2
        g.player2_id = 0
        g.attack(100, 1)
        state = g.bot_turn()
        self.assertIsNotNone(state)
        self.assertEqual(g.table[0]["defense"]["id"], 2)  # cheapest non-trump that beats 9H

    def test_no_secret_leak_in_state(self):
        g = self.setup_table([card(1, 10, "H")], [card(2, 13, "H")])
        st = g.get_state(1)
        self.assertEqual(len(st["hand"]), 1)
        self.assertEqual(st["opponent_count"], 1)
        self.assertNotIn("hands", st)
        self.assertNotIn("deck", st)
        self.assertNotIn("discard", st)


if __name__ == "__main__":
    unittest.main()
