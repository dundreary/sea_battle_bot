"""Card game «Durak» (throw-in / подкидной), two players.

Server-owned state: the deck, both hands and every move are validated here.
Clients only ever receive their own hand, public cards and legal actions.
"""
import secrets
import time
from typing import Any, Dict, List, Optional

from base_game import BaseGame

HAND_SIZE = 6
MAX_ATTACK_CARDS = 6
RANKS = list(range(6, 15))          # 6..10, J=11, Q=12, K=13, A=14
SUITS = ("S", "H", "D", "C")        # spades, hearts, diamonds, clubs
SUIT_SYMBOL = {"S": "♠", "H": "♥", "D": "♦", "C": "♣"}
RANK_LABEL = {11: "J", 12: "Q", 13: "K", 14: "A"}

PHASE_WAITING = "waiting"
PHASE_ATTACK = "attack"
PHASE_DEFEND = "defend"
PHASE_THROW = "throw"
PHASE_FINISHED = "finished"


def _new_deck() -> List[Dict[str, Any]]:
    """Build a deterministic 36-card deck with stable integer ids."""
    cards = []
    for suit_index, suit in enumerate(SUITS):
        for rank in RANKS:
            cards.append({
                "id": suit_index * len(RANKS) + (rank - 6),
                "rank": rank,
                "suit": suit,
            })
    return cards


def card_label(card: Optional[Dict[str, Any]]) -> str:
    if not card:
        return ""
    rank = RANK_LABEL.get(card["rank"], str(card["rank"]))
    return f"{rank}{SUIT_SYMBOL.get(card['suit'], card['suit'])}"


class DurakGame(BaseGame):
    def __init__(self, code: str, player1_id: int, player2_id: Optional[int] = None,
                 solo: bool = False, difficulty: int = 2, rng=None):
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        self.variant = "throw_in"
        self.rng = rng or secrets.SystemRandom()
        self.phase = PHASE_WAITING if (player2_id is None and not solo) else PHASE_ATTACK
        self.deck: List[Dict[str, Any]] = _new_deck()
        self.rng.shuffle(self.deck)
        self.trump_card: Optional[Dict[str, Any]] = self.deck.pop() if self.deck else None
        self.trump_suit: Optional[str] = self.trump_card["suit"] if self.trump_card else None
        self.hands: Dict[int, List[Dict[str, Any]]] = {1: [], 2: []}
        self.discard: List[Dict[str, Any]] = []
        # One entry per finished kon: who attacked, the pairs, beaten or taken.
        self.history: List[Dict[str, Any]] = []
        self.table: List[Dict[str, Any]] = []       # {id, attack, defense}
        self.take_ranks: List[int] = []
        self.attack_count = 0
        self.attack_limit = MAX_ATTACK_CARDS
        self.attacker = 1
        self.defender = 2
        self.took_this_kon = False
        self.take_pending = False
        self.revision = 0
        self.winner: Optional[int] = None
        self.draw = False
        self.surrendered: Optional[int] = None
        self.finished_at: Optional[float] = None
        self.started = False

    # ---------------------------------------------------------------- helpers
    def _member(self, uid: int) -> Optional[int]:
        if uid == self.player1_id:
            return 1
        if uid == self.player2_id:
            return 2
        return None

    def _hand(self, pnum: int) -> List[Dict[str, Any]]:
        return self.hands[pnum]

    def _card(self, pnum: int, card_id: int) -> Optional[Dict[str, Any]]:
        for card in self._hand(pnum):
            if card["id"] == card_id:
                return card
        return None

    def _remove_card(self, pnum: int, card_id: int) -> Optional[Dict[str, Any]]:
        hand = self._hand(pnum)
        for i, card in enumerate(hand):
            if card["id"] == card_id:
                return hand.pop(i)
        return None

    def _draw_to(self, pnum: int) -> None:
        hand = self._hand(pnum)
        while len(hand) < HAND_SIZE:
            if self.deck:
                hand.append(self.deck.pop())
            elif self.trump_card is not None:
                hand.append(self.trump_card)
                self.trump_card = None
            else:
                break

    def _beats(self, attack: Dict[str, Any], defense: Dict[str, Any]) -> bool:
        if attack["suit"] == defense["suit"]:
            return defense["rank"] > attack["rank"]
        return defense["suit"] == self.trump_suit and attack["suit"] != self.trump_suit

    def table_ranks(self) -> List[int]:
        """Ranks available for a throw-in: all cards on table plus taken ones."""
        ranks = list(self.take_ranks)
        for entry in self.table:
            for key in ("attack", "defense"):
                card = entry.get(key)
                if card and card["rank"] not in ranks:
                    ranks.append(card["rank"])
        return ranks

    def is_action_player(self, pnum: int) -> bool:
        """True when this player has an actionable move right now."""
        if pnum == self.attacker:
            return self.phase in (PHASE_ATTACK, PHASE_THROW)
        if pnum == self.defender:
            return self.phase == PHASE_DEFEND and not self.take_pending
        return False

    def _attack_options(self, pnum: int) -> List[int]:
        if pnum != self.attacker:
            return []
        if self.phase == PHASE_ATTACK:
            return [c["id"] for c in self._hand(pnum)]
        if self.phase == PHASE_THROW and self.attack_count < self.attack_limit:
            return [c["id"] for c in self._hand(pnum)
                    if c["rank"] in self.table_ranks()]
        return []

    def _defense_options(self, pnum: int) -> List[Dict[str, int]]:
        if pnum != self.defender or self.phase != PHASE_DEFEND or self.take_pending:
            return []
        options = []
        for entry in self.table:
            if entry["defense"] is not None:
                continue
            for card in self._hand(pnum):
                if self._beats(entry["attack"], card):
                    options.append({"attack_id": entry["id"], "card_id": card["id"]})
        return options

    def _needs_bot(self, pnum: Optional[int], defense_options=None) -> bool:
        if pnum is None:
            return False
        if not self.solo or pnum != 2 or self.phase in (PHASE_WAITING, PHASE_FINISHED):
            return False
        if pnum == self.attacker:
            return bool(self._attack_options(pnum)) or self.phase == PHASE_THROW
        if pnum == self.defender:
            if defense_options is None:
                defense_options = self._defense_options(pnum)
            return not self.take_pending and (
                bool(defense_options)
                or any(e["defense"] is None for e in self.table))
        return False

    def _maybe_finish(self) -> None:
        if self.deck or self.trump_card is not None:
            return
        p1_empty = not self.hands[1]
        p2_empty = not self.hands[2]
        if p1_empty or p2_empty:
            self.phase = PHASE_FINISHED
            self.finished_at = time.time()
            self.draw = p1_empty and p2_empty
            if not self.draw:
                self.winner = 1 if p1_empty else 2

    # -------------------------------------------------------------- lifecycle
    def start(self, uid: int) -> Optional[Dict[str, Any]]:
        """Deal cards and choose the first attacker by the lowest trump."""
        if not self.started:
            for _ in range(HAND_SIZE):
                self.hands[1].append(self.deck.pop())
                self.hands[2].append(self.deck.pop())
            trumps = []
            for pnum in (1, 2):
                for card in self.hands[pnum]:
                    if card["suit"] == self.trump_suit:
                        trumps.append((card["rank"], pnum))
            if trumps:
                self.attacker = min(trumps)[1]
            else:
                self.attacker = self.rng.choice((1, 2))
            self.defender = 3 - self.attacker
            self.attack_limit = min(MAX_ATTACK_CARDS, len(self._hand(self.defender)))
            self.started = True
            self.phase = PHASE_ATTACK
            self._maybe_finish()
        pnum = self._member(uid)
        return self.get_state(pnum) if pnum else None

    def attack(self, uid: int, card_id: int, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._member(uid)
        if pnum is None or pnum != self.attacker:
            return None
        if revision is not None and revision != self.revision:
            return None
        if self.phase not in (PHASE_ATTACK, PHASE_THROW):
            return None
        if self.attack_count >= self.attack_limit:
            return None
        card = self._card(pnum, card_id)
        if card is None:
            return None
        if self.phase == PHASE_THROW and card["rank"] not in self.table_ranks():
            return None
        card = self._remove_card(pnum, card_id)
        if card is None:
            return None
        self.table.append({
            "id": self.revision + 1, "attack": card, "defense": None,
        })
        if card["rank"] not in self.take_ranks:
            self.take_ranks.append(card["rank"])
        self.attack_count += 1
        # After a take, further cards are thrown into the same taken pile:
        # the defender no longer gets to answer them before end_attack.
        if not self.take_pending:
            self.phase = PHASE_DEFEND
        self.revision += 1
        self._auto_close_take()
        return self.get_state(pnum)

    def defend(self, uid: int, attack_id: int, card_id: int,
               revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._member(uid)
        if pnum is None or pnum != self.defender or self.phase != PHASE_DEFEND:
            return None
        if self.take_pending:
            return None
        if revision is not None and revision != self.revision:
            return None
        entry = next((e for e in self.table
                      if e["id"] == attack_id and e["defense"] is None), None)
        if entry is None:
            return None
        card = self._card(pnum, card_id)
        if card is None or not self._beats(entry["attack"], card):
            return None
        self._remove_card(pnum, card_id)
        entry["defense"] = card
        # Cards stay on the table until the whole kon is resolved. If the
        # defender later takes, they must take every card, including the ones
        # already beaten in this kon.
        self.phase = PHASE_DEFEND if any(e["defense"] is None for e in self.table) else PHASE_THROW
        self.revision += 1
        return self.get_state(pnum)

    def take(self, uid: int, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._member(uid)
        if pnum is None or pnum != self.defender or self.take_pending:
            return None
        if self.phase != PHASE_DEFEND or not self.table:
            return None
        if revision is not None and revision != self.revision:
            return None
        # Keep every rank ever shown in this kon available for throw-ins,
        # including ranks of cards that were beaten before the take.
        self.take_ranks = self.table_ranks()
        for entry in self.table:
            self._hand(pnum).append(entry["attack"])
            if entry["defense"] is not None:
                self._hand(pnum).append(entry["defense"])
        self.table = []
        self.took_this_kon = True
        self.take_pending = True
        self.phase = PHASE_THROW
        self.revision += 1
        self._maybe_finish()
        if self.phase != PHASE_FINISHED:
            self._auto_close_take()
        return self.get_state(pnum)

    def end_attack(self, uid: int, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._member(uid)
        if pnum is None or pnum != self.attacker or self.phase != PHASE_THROW:
            return None
        if revision is not None and revision != self.revision:
            return None
        if not self.take_pending and any(e["defense"] is None for e in self.table):
            return None  # defender still has to answer every attack card
        self._close_kon()
        return self.get_state(pnum)

    def _auto_close_take(self) -> None:
        """After «беру», close the kon by itself once the attacker has nothing
        left to throw in. Otherwise the defender waits with no buttons at all
        until the attacker presses «Пас»."""
        if (self.take_pending and self.phase == PHASE_THROW
                and not self._attack_options(self.attacker)):
            self._close_kon()

    def _close_kon(self) -> None:
        self.history.append({
            "attacker": self.attacker,
            "taken": bool(self.take_pending),
            "pairs": [{"attack": dict(e["attack"]),
                       "defense": dict(e["defense"]) if e["defense"] is not None else None}
                      for e in self.table],
        })
        del self.history[:-60]
        for entry in self.table:
            if self.take_pending:
                # Cards thrown in after a take belong to the defender too.
                self._hand(self.defender).append(entry["attack"])
                if entry["defense"] is not None:
                    self._hand(self.defender).append(entry["defense"])
            else:
                self.discard.append(entry["attack"])
                if entry["defense"] is not None:
                    self.discard.append(entry["defense"])
        self._draw_to(self.attacker)
        self._draw_to(self.defender)
        self.table = []
        self.take_ranks = []
        self.take_pending = False
        self.attack_count = 0
        if not self.took_this_kon:
            self.attacker, self.defender = self.defender, self.attacker
        self.took_this_kon = False
        self.attack_limit = min(MAX_ATTACK_CARDS, len(self._hand(self.defender)))
        self.phase = PHASE_ATTACK
        self.revision += 1
        self._maybe_finish()

    def surrender(self, uid: int) -> Optional[Dict[str, Any]]:
        pnum = self._member(uid)
        if pnum is None or self.phase in (PHASE_FINISHED, "cancelled"):
            return None
        if self.phase == PHASE_WAITING:
            # Nobody joined yet: this is a cancellation, not a lost match.
            self.phase = "cancelled"
            self.finished_at = time.time()
            self.revision += 1
            return self.get_state(pnum)
        self.surrendered = pnum
        self.winner = 3 - pnum
        self.draw = False
        self.phase = PHASE_FINISHED
        self.finished_at = time.time()
        self.revision += 1
        return self.get_state(pnum)

    def player_color(self, uid: int) -> Optional[int]:
        """Only used by active_games; attacker is shown as 'my turn'."""
        pnum = self._member(uid)
        return pnum if pnum is not None and pnum == self.attacker else None

    # ------------------------------------------------------------------- bot
    def bot_action(self) -> Optional[Dict[str, Any]]:
        """Choose a legal action for player 2 in solo mode."""
        pnum = 2
        if pnum != self.attacker and pnum != self.defender:
            return None
        if pnum == self.attacker and self.phase in (PHASE_ATTACK, PHASE_THROW):
            options = self._attack_options(pnum)
            if not options:
                if self.phase == PHASE_THROW:
                    return {"action": "end_attack"}
                return None
            if self.difficulty <= 1:
                return {"action": "attack", "card_id": self.rng.choice(options)}
            cards = {c["id"]: c for c in self._hand(pnum)}
            chosen = min(options, key=lambda cid: (cards[cid]["suit"] == self.trump_suit,
                                                   cards[cid]["rank"]))
            return {"action": "attack", "card_id": chosen}
        if pnum == self.defender and self.phase == PHASE_DEFEND and not self.take_pending:
            options = self._defense_options(pnum)
            if not options:
                return {"action": "take"}
            if self.difficulty <= 1:
                chosen = self.rng.choice(options)
                return {"action": "defend", "attack_id": chosen["attack_id"],
                        "card_id": chosen["card_id"]}
            cards = {c["id"]: c for c in self._hand(pnum)}
            attack_ranks = {entry["id"]: entry["attack"]["rank"] for entry in self.table}
            # Defend the hardest attack first with the cheapest card that beats it.
            options.sort(key=lambda o: (
                -attack_ranks[o["attack_id"]],
                cards[o["card_id"]]["suit"] == self.trump_suit,
                cards[o["card_id"]]["rank"],
            ))
            chosen = options[0]
            return {"action": "defend", "attack_id": chosen["attack_id"],
                    "card_id": chosen["card_id"]}
        if pnum == self.defender and self.phase == PHASE_THROW:
            return None
        return None

    def bot_turn(self, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        action = self.bot_action()
        if action is None:
            return None
        kind = action["action"]
        if kind == "attack":
            return self.attack(self.player2_id, action["card_id"], revision)
        if kind == "defend":
            return self.defend(self.player2_id, action["attack_id"], action["card_id"], revision)
        if kind == "take":
            return self.take(self.player2_id, revision)
        if kind == "end_attack":
            return self.end_attack(self.player2_id, revision)
        return None

    # ------------------------------------------------------------------ state
    def get_state(self, pnum: Optional[int], needs_bot_player: Optional[int] = None) -> Dict[str, Any]:
        if pnum not in (1, 2):
            return {}
        hand = self._hand(pnum)
        opp = self._hand(3 - pnum)
        role = "attacker" if pnum == self.attacker else "defender"
        legal = []
        defense_options = None
        if self.phase in (PHASE_WAITING, PHASE_FINISHED, "cancelled"):
            legal = []
        elif pnum == self.attacker:
            legal = [{"action": "attack", "card_id": cid} for cid in self._attack_options(pnum)]
            if self.phase == PHASE_THROW:
                legal.append({"action": "end_attack"})
        elif pnum == self.defender:
            defense_options = []
            if not self.take_pending:
                legal = [{"action": "take"}] if (self.phase == PHASE_DEFEND and self.table) else []
                defense_options = self._defense_options(pnum)
                legal.extend({"action": "defend", **o} for o in defense_options)
        return {
            "code": self.code,
            "variant": self.variant,
            "solo": self.solo,
            "phase": self.phase,
            "you": pnum,
            "role": role,
            "attacker": self.attacker,
            "defender": self.defender,
            "my_turn": self.is_action_player(pnum),
            "opponent_joined": self.player2_id is not None,
            "hand": [dict(c) for c in hand],
            "opponent_count": len(opp),
            "table": [
                {"id": e["id"], "attack": dict(e["attack"]),
                 "defense": dict(e["defense"]) if e["defense"] else None}
                for e in self.table
            ],
            "trump_suit": self.trump_suit,
            "trump_card": dict(self.trump_card) if self.trump_card else None,
            "deck_count": len(self.deck) + (1 if self.trump_card is not None else 0),
            "take_ranks": list(self.take_ranks),
            # Public facts for the table view: the defender announced «беру»,
            # and how many cards lie face down in the discard pile («бито»).
            "take_pending": bool(self.take_pending),
            "discard_count": len(self.discard),
            "history": [{"mine": h["attacker"] == pnum, "taken": h["taken"], "pairs": h["pairs"]}
                        for h in self.history],
            "attack_count": self.attack_count,
            "attack_limit": self.attack_limit,
            "legal_actions": legal,
            "revision": self.revision,
            "winner": self.winner,
            "winner_uid": (self.player1_id if self.winner == 1 else
                           self.player2_id if self.winner == 2 else None),
            "draw": self.draw,
            "surrendered": self.surrendered,
            "needs_bot_turn": self._needs_bot(
                pnum if needs_bot_player is None else needs_bot_player,
                defense_options if (needs_bot_player in (None, pnum)) else None),
        }

    # --------------------------------------------------------- serialization
    def to_dict(self) -> Dict[str, Any]:
        data = self.to_dict_common()
        data.update({
            "variant": self.variant,
            "phase": self.phase,
            "started": self.started,
            "deck": [dict(c) for c in self.deck],
            "trump_card": dict(self.trump_card) if self.trump_card else None,
            "trump_suit": self.trump_suit,
            "hands": {str(k): [dict(c) for c in v] for k, v in self.hands.items()},
            "discard": [dict(c) for c in self.discard],
            "history": [dict(h) for h in self.history],
            "table": [
                {"id": e["id"], "attack": dict(e["attack"]),
                 "defense": dict(e["defense"]) if e["defense"] else None}
                for e in self.table
            ],
            "take_ranks": list(self.take_ranks),
            "attack_count": self.attack_count,
            "attack_limit": self.attack_limit,
            "attacker": self.attacker,
            "defender": self.defender,
            "took_this_kon": self.took_this_kon,
            "take_pending": self.take_pending,
            "revision": self.revision,
            "winner": self.winner,
            "draw": self.draw,
            "surrendered": self.surrendered,
            "finished_at": self.finished_at,
        })
        return data

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'DurakGame':
        game = DurakGame.__new__(DurakGame)
        game._from_dict_common(data)
        game.rng = secrets.SystemRandom()
        game.variant = data.get("variant", "throw_in")
        game.phase = data.get("phase", PHASE_ATTACK)
        game.started = data.get("started", True)
        game.deck = [dict(c) for c in data.get("deck", [])]
        game.trump_card = dict(data["trump_card"]) if data.get("trump_card") else None
        game.trump_suit = data.get("trump_suit")
        game.hands = {int(k): [dict(c) for c in v]
                      for k, v in (data.get("hands") or {}).items()}
        game.hands.setdefault(1, [])
        game.hands.setdefault(2, [])
        game.discard = [dict(c) for c in data.get("discard", [])]
        game.history = [dict(h) for h in data.get("history", [])]
        game.table = [
            {"id": e["id"], "attack": dict(e["attack"]),
             "defense": dict(e["defense"]) if e.get("defense") else None}
            for e in data.get("table", [])
        ]
        game.take_ranks = list(data.get("take_ranks", []))
        game.attack_count = data.get("attack_count", 0)
        game.attack_limit = data.get("attack_limit", MAX_ATTACK_CARDS)
        game.attacker = data.get("attacker", 1)
        game.defender = data.get("defender", 2)
        game.took_this_kon = bool(data.get("took_this_kon", False))
        game.take_pending = bool(data.get("take_pending", False))
        game.revision = data.get("revision", 0)
        game.winner = data.get("winner")
        game.draw = bool(data.get("draw", False))
        game.surrendered = data.get("surrendered")
        game.finished_at = data.get("finished_at")
        return game
