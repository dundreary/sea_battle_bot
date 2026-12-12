"""Card game «Durak» (throw-in / подкидной), two to four players.

Seats 1..N. Seat 1 is the creator; in a game with a friend seat 2 is the
friend. Every other seat is a bot, played by the server (``bot_turn``).

Server-owned state: the deck, every hand and every move are validated here.
Clients only ever receive their own hand, public cards and legal actions.
"""
import secrets
import time
from typing import Any, Dict, List, Optional

from base_game import BaseGame

HAND_SIZE = 6
MAX_ATTACK_CARDS = 6
MAX_PLAYERS = 4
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
                 solo: bool = False, difficulty: int = 2, rng=None, bots: Optional[int] = None):
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        humans = 1 if solo else 2
        if bots is None:
            bots = 1 if solo else 0
        bots = max(1 if solo else 0, min(int(bots), MAX_PLAYERS - humans))
        self.num_players = humans + bots
        self.variant = "throw_in"
        self.rng = rng or secrets.SystemRandom()
        self.phase = PHASE_WAITING if (player2_id is None and not solo) else PHASE_ATTACK
        self.deck: List[Dict[str, Any]] = _new_deck()
        self.rng.shuffle(self.deck)
        self.trump_card: Optional[Dict[str, Any]] = self.deck.pop() if self.deck else None
        self.trump_suit: Optional[str] = self.trump_card["suit"] if self.trump_card else None
        self.hands: Dict[int, List[Dict[str, Any]]] = {p: [] for p in self.seats()}
        self.discard: List[Dict[str, Any]] = []
        # One entry per finished kon: who attacked, the pairs, beaten or taken.
        self.history: List[Dict[str, Any]] = []
        self.table: List[Dict[str, Any]] = []       # {id, attack, defense}
        self.take_ranks: List[int] = []
        self.attack_count = 0
        self.attack_limit = MAX_ATTACK_CARDS
        self.attacker = 1
        self.defender = 2
        # Throwers who said «бито»/«пас» since the defender last answered.
        self.passed: List[int] = []
        self.took_this_kon = False
        self.take_pending = False
        self.revision = 0
        self.winner: Optional[int] = None
        self.loser: Optional[int] = None
        self.draw = False
        self.surrendered: Optional[int] = None
        self.finished_at: Optional[float] = None
        self.started = False

    # ---------------------------------------------------------------- seats
    def seats(self) -> List[int]:
        return list(range(1, self.num_players + 1))

    @property
    def bot_seats(self) -> List[int]:
        """Seats played by the server: everything after the human seats."""
        humans = 1 if self.solo else 2
        return list(range(humans + 1, self.num_players + 1))

    @property
    def has_bots(self) -> bool:
        return bool(self.bot_seats)

    def is_bot(self, pnum: int) -> bool:
        return pnum in self.bot_seats

    def _deck_left(self) -> bool:
        return bool(self.deck) or self.trump_card is not None

    def _in_play(self, pnum: int) -> bool:
        """A player is out once the deck is gone and their hand is empty."""
        return self._deck_left() or bool(self.hands.get(pnum))

    def _next_in_play(self, pnum: int, exclude: Optional[int] = None) -> int:
        n = self.num_players
        for step in range(1, n + 1):
            p = (pnum - 1 + step) % n + 1
            if p != exclude and self._in_play(p):
                return p
        return pnum

    def _throwers(self) -> List[int]:
        """Everyone who may throw in this kon, the main attacker first."""
        n = self.num_players
        order = [(self.attacker - 1 + step) % n + 1 for step in range(n)]
        return [p for p in order if p != self.defender
                and (p == self.attacker or self._in_play(p))]

    # ---------------------------------------------------------------- helpers
    def _member(self, uid: int) -> Optional[int]:
        if uid is None:
            return None
        if uid == self.player1_id:
            return 1
        if uid == self.player2_id and not self.solo:
            return 2
        return None

    def _hand(self, pnum: int) -> List[Dict[str, Any]]:
        return self.hands.setdefault(pnum, [])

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

    def _attack_options(self, pnum: int) -> List[int]:
        if self.phase == PHASE_ATTACK:
            return [c["id"] for c in self._hand(pnum)] if pnum == self.attacker else []
        if (self.phase == PHASE_THROW and pnum in self._throwers()
                and pnum not in self.passed and self.attack_count < self.attack_limit):
            ranks = self.table_ranks()
            return [c["id"] for c in self._hand(pnum) if c["rank"] in ranks]
        return []

    def _can_pass(self, pnum: int) -> bool:
        """«Бито»/«Пас»: the main attacker always says it; another thrower only
        while they still have something they could throw in."""
        if self.phase != PHASE_THROW or pnum in self.passed or pnum not in self._throwers():
            return False
        if not self.take_pending and any(e["defense"] is None for e in self.table):
            return False
        return pnum == self.attacker or bool(self._attack_options(pnum))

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

    def _legal(self, pnum: int, defense_options=None) -> List[Dict[str, Any]]:
        if self.phase in (PHASE_WAITING, PHASE_FINISHED, "cancelled"):
            return []
        if pnum == self.defender:
            if self.take_pending or self.phase != PHASE_DEFEND:
                return []
            if defense_options is None:
                defense_options = self._defense_options(pnum)
            legal = [{"action": "take"}] if self.table else []
            legal.extend({"action": "defend", **o} for o in defense_options)
            return legal
        legal = [{"action": "attack", "card_id": cid} for cid in self._attack_options(pnum)]
        if self._can_pass(pnum):
            legal.append({"action": "end_attack"})
        return legal

    def is_action_player(self, pnum: int) -> bool:
        """True when this player has an actionable move right now."""
        return bool(self._legal(pnum))

    def _needs_bot(self, pnum: Optional[int] = None, defense_options=None) -> bool:
        """True when some bot seat has a move to make. ``pnum`` is ignored:
        kept so older callers keep working."""
        if not self.has_bots or self.phase in (PHASE_WAITING, PHASE_FINISHED, "cancelled"):
            return False
        return self._bot_choice(defense_options) is not None

    def _maybe_finish(self) -> None:
        if self._deck_left():
            return
        active = [p for p in self.seats() if self.hands.get(p)]
        if len(active) > 1:
            return
        self.phase = PHASE_FINISHED
        self.finished_at = time.time()
        self.draw = not active
        self.loser = active[0] if active else None
        if self.num_players == 2 and not self.draw:
            self.winner = 3 - self.loser

    # -------------------------------------------------------------- lifecycle
    def start(self, uid: int) -> Optional[Dict[str, Any]]:
        """Deal cards and choose the first attacker by the lowest trump."""
        if not self.started:
            for _ in range(HAND_SIZE):
                for pnum in self.seats():
                    self._hand(pnum).append(self.deck.pop())
            trumps = []
            for pnum in self.seats():
                for card in self.hands[pnum]:
                    if card["suit"] == self.trump_suit:
                        trumps.append((card["rank"], pnum))
            if trumps:
                self.attacker = min(trumps)[1]
            else:
                self.attacker = self.rng.choice(tuple(self.seats()))
            self.defender = self._next_in_play(self.attacker)
            self.attack_limit = min(MAX_ATTACK_CARDS, len(self._hand(self.defender)))
            self.started = True
            self.phase = PHASE_ATTACK
            self._maybe_finish()
        pnum = self._member(uid)
        return self.get_state(pnum) if pnum else None

    def _check(self, uid: int, revision: Optional[int]) -> Optional[int]:
        pnum = self._member(uid)
        if pnum is None:
            return None
        if revision is not None and revision != self.revision:
            return None
        return pnum

    def attack(self, uid: int, card_id: int, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._check(uid, revision)
        if pnum is None or not self._attack_p(pnum, card_id):
            return None
        return self.get_state(pnum)

    def defend(self, uid: int, attack_id: int, card_id: int,
               revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._check(uid, revision)
        if pnum is None or not self._defend_p(pnum, attack_id, card_id):
            return None
        return self.get_state(pnum)

    def take(self, uid: int, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._check(uid, revision)
        if pnum is None or not self._take_p(pnum):
            return None
        return self.get_state(pnum)

    def end_attack(self, uid: int, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        pnum = self._check(uid, revision)
        if pnum is None or not self._pass_p(pnum):
            return None
        return self.get_state(pnum)

    # Seat-level moves: shared by people (through uid) and bots.
    def _attack_p(self, pnum: int, card_id: int) -> bool:
        if card_id not in self._attack_options(pnum):
            return False
        card = self._remove_card(pnum, card_id)
        if card is None:
            return False
        self.table.append({
            "id": self.revision + 1, "attack": card, "defense": None, "by": pnum,
        })
        if card["rank"] not in self.take_ranks:
            self.take_ranks.append(card["rank"])
        self.attack_count += 1
        # After a take, further cards are thrown into the same taken pile:
        # the defender no longer gets to answer them before the kon closes.
        if not self.take_pending:
            self.phase = PHASE_DEFEND
        self.revision += 1
        self._maybe_close()
        return True

    def _defend_p(self, pnum: int, attack_id: int, card_id: int) -> bool:
        if pnum != self.defender or self.phase != PHASE_DEFEND or self.take_pending:
            return False
        entry = next((e for e in self.table
                      if e["id"] == attack_id and e["defense"] is None), None)
        if entry is None:
            return False
        card = self._card(pnum, card_id)
        if card is None or not self._beats(entry["attack"], card):
            return False
        self._remove_card(pnum, card_id)
        entry["defense"] = card
        # Cards stay on the table until the whole kon is resolved. If the
        # defender later takes, they must take every card, including the ones
        # already beaten in this kon.
        if all(e["defense"] is not None for e in self.table):
            self.phase = PHASE_THROW
            self.passed = []   # a new rank is on the table: everyone may throw again
        self.revision += 1
        return True

    def _take_p(self, pnum: int) -> bool:
        if pnum != self.defender or self.take_pending:
            return False
        if self.phase != PHASE_DEFEND or not self.table:
            return False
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
        self.passed = []
        self.phase = PHASE_THROW
        self.revision += 1
        self._maybe_finish()
        if self.phase != PHASE_FINISHED:
            self._maybe_close()
        return True

    def _pass_p(self, pnum: int) -> bool:
        if not self._can_pass(pnum):
            return False
        self.passed.append(pnum)
        self.revision += 1
        self._maybe_close()
        return True

    def _maybe_close(self) -> None:
        """Close the kon once nobody is going to throw anything more.

        After «беру» the kon closes as soon as no thrower has a fitting card,
        so the defender never waits with no buttons. Otherwise the main
        attacker must say «бито», and every other thrower must have passed or
        have nothing to throw."""
        if self.phase != PHASE_THROW:
            return
        throwers = self._throwers()
        if self.take_pending and not any(self._attack_options(p) for p in throwers):
            self._close_kon()
            return
        if self.attacker not in self.passed:
            return
        if all(p in self.passed or not self._attack_options(p) for p in throwers):
            self._close_kon()

    def _close_kon(self) -> None:
        self.history.append({
            "attacker": self.attacker,
            "defender": self.defender,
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
        # Refill: the main attacker first, the other throwers in turn, the
        # defender last.
        for pnum in self._throwers():
            self._draw_to(pnum)
        self._draw_to(self.defender)
        self.table = []
        self.take_ranks = []
        self.passed = []
        self.take_pending = False
        self.attack_count = 0
        old_defender = self.defender
        if self.took_this_kon:
            # The defender who took skips their attack.
            self.attacker = self._next_in_play(old_defender, exclude=old_defender)
        elif self._in_play(old_defender):
            self.attacker = old_defender
        else:
            self.attacker = self._next_in_play(old_defender)
        self.defender = self._next_in_play(self.attacker)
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
        if not self.can_surrender(pnum):
            return None
        self.surrendered = pnum
        self.loser = pnum
        self.winner = 3 - pnum if self.num_players == 2 else None
        self.draw = False
        self.phase = PHASE_FINISHED
        self.finished_at = time.time()
        self.revision += 1
        return self.get_state(pnum)

    def can_surrender(self, pnum: int) -> bool:
        """A player already out (no cards, deck gone) has nothing to lose."""
        if self.phase in (PHASE_FINISHED, "cancelled"):
            return False
        return self.phase == PHASE_WAITING or self._in_play(pnum)

    def _acting_public(self, pnum: int) -> bool:
        """Whose move it is, from public facts only. Whether another thrower
        holds a fitting card is private, so only the main attacker shows as
        throwing in."""
        if self.phase == PHASE_DEFEND:
            return pnum == self.defender and not self.take_pending
        if self.phase == PHASE_ATTACK:
            return pnum == self.attacker
        if self.phase == PHASE_THROW:
            return pnum == self.attacker and pnum not in self.passed
        return False

    def result_for(self, pnum: int) -> Optional[str]:
        """'win' / 'loss' / 'draw' for a seat once the game is over. With more
        than two players everyone but the durak wins."""
        if self.phase != PHASE_FINISHED:
            return None
        if self.draw:
            return "draw"
        if self.loser is None:
            if self.winner is None:
                return None
            return "win" if self.winner == pnum else "loss"
        return "loss" if self.loser == pnum else "win"

    def player_color(self, uid: int) -> Optional[int]:
        """Only used by active_games; attacker is shown as 'my turn'."""
        pnum = self._member(uid)
        return pnum if pnum is not None and pnum == self.attacker else None

    # ------------------------------------------------------------------- bot
    def _bot_choice(self, defense_options=None):
        """(seat, action) for the next bot move, or None when no bot has one."""
        if self.phase in (PHASE_WAITING, PHASE_FINISHED, "cancelled"):
            return None
        bots = self.bot_seats
        if not bots:
            return None
        d = self.defender
        if self.phase == PHASE_DEFEND:
            if d in bots and not self.take_pending:
                if defense_options is None:
                    defense_options = self._defense_options(d)
                return d, self._bot_defend(d, defense_options)
            return None
        if self.phase == PHASE_ATTACK:
            if self.attacker in bots and self._attack_options(self.attacker):
                return self.attacker, self._bot_attack(self.attacker)
            return None
        throwers = self._throwers()
        # People throw in first: a bot waits until every human thrower has
        # passed or has nothing that fits, so it never takes the last free
        # slot from under a card the person is about to play.
        if any(p not in bots and (self._attack_options(p) or self._can_pass(p))
               for p in throwers):
            return None
        for p in throwers:
            if p not in bots:
                continue
            if self._attack_options(p):
                return p, self._bot_attack(p)
            if self._can_pass(p):
                return p, {"action": "end_attack"}
        return None

    def _bot_attack(self, pnum: int) -> Dict[str, Any]:
        options = self._attack_options(pnum)
        if self.difficulty <= 1:
            return {"action": "attack", "card_id": self.rng.choice(options)}
        cards = {c["id"]: c for c in self._hand(pnum)}
        chosen = min(options, key=lambda cid: (cards[cid]["suit"] == self.trump_suit,
                                               cards[cid]["rank"]))
        return {"action": "attack", "card_id": chosen}

    def _bot_defend(self, pnum: int, options: List[Dict[str, int]]) -> Dict[str, Any]:
        if not options:
            return {"action": "take"}
        if self.difficulty <= 1:
            chosen = self.rng.choice(options)
        else:
            cards = {c["id"]: c for c in self._hand(pnum)}
            attack_ranks = {entry["id"]: entry["attack"]["rank"] for entry in self.table}
            # Defend the hardest attack first with the cheapest card that beats it.
            chosen = min(options, key=lambda o: (
                -attack_ranks[o["attack_id"]],
                cards[o["card_id"]]["suit"] == self.trump_suit,
                cards[o["card_id"]]["rank"],
            ))
        return {"action": "defend", "attack_id": chosen["attack_id"],
                "card_id": chosen["card_id"]}

    def bot_action(self) -> Optional[Dict[str, Any]]:
        """The next bot move as an action dict (with its ``seat``), or None."""
        choice = self._bot_choice()
        if choice is None:
            return None
        seat, action = choice
        return dict(action, seat=seat)

    def bot_turn(self, revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Play one bot move. Returns player 1's view, or None if no bot moves."""
        if revision is not None and revision != self.revision:
            return None
        choice = self._bot_choice()
        if choice is None:
            return None
        seat, action = choice
        kind = action["action"]
        if kind == "attack":
            ok = self._attack_p(seat, action["card_id"])
        elif kind == "defend":
            ok = self._defend_p(seat, action["attack_id"], action["card_id"])
        elif kind == "take":
            ok = self._take_p(seat)
        elif kind == "end_attack":
            ok = self._pass_p(seat)
        else:
            ok = False
        return self.get_state(1) if ok else None

    # ------------------------------------------------------------------ state
    def _role(self, pnum: int) -> str:
        if pnum == self.attacker:
            return "attacker"
        if pnum == self.defender:
            return "defender"
        return "thrower"

    def get_state(self, pnum: Optional[int], needs_bot_player: Optional[int] = None) -> Dict[str, Any]:
        """``needs_bot_player`` is accepted for older callers and ignored."""
        if pnum not in self.seats():
            return {}
        hand = self._hand(pnum)
        playing = self.phase not in (PHASE_WAITING, PHASE_FINISHED, "cancelled")
        defense_options = None
        if playing and self.phase == PHASE_DEFEND and not self.take_pending:
            defense_options = self._defense_options(self.defender)
        legal = self._legal(pnum, defense_options if pnum == self.defender else None)
        nxt = pnum % self.num_players + 1
        humans = 1 if self.solo else 2
        players = []
        for p in self.seats():
            players.append({
                "seat": p,
                "you": p == pnum,
                "bot": p > humans,
                "bot_no": p - humans if p > humans else None,
                "joined": p != 2 or self.solo or self.player2_id is not None,
                "count": len(self._hand(p)),
                "role": self._role(p) if playing else "",
                "out": playing and not self._in_play(p),
                "passed": p in self.passed,
                "acting": playing and (bool(legal) if p == pnum else self._acting_public(p)),
            })
        return {
            "code": self.code,
            "variant": self.variant,
            "solo": self.solo,
            "phase": self.phase,
            "you": pnum,
            "role": self._role(pnum),
            "attacker": self.attacker,
            "defender": self.defender,
            "num_players": self.num_players,
            "players": players,
            "my_turn": bool(legal),
            "opponent_joined": self.solo or self.player2_id is not None,
            "hand": [dict(c) for c in hand],
            "opponent_count": len(self._hand(nxt)),
            "table": [
                {"id": e["id"], "attack": dict(e["attack"]),
                 "defense": dict(e["defense"]) if e["defense"] else None,
                 "by": e.get("by")}
                for e in self.table
            ],
            "trump_suit": self.trump_suit,
            "trump_card": dict(self.trump_card) if self.trump_card else None,
            "deck_count": len(self.deck) + (1 if self.trump_card is not None else 0),
            "take_ranks": list(self.take_ranks),
            # Public facts for the table view: the defender announced «беру»,
            # and how many cards lie face down in the discard pile («бито»).
            "take_pending": bool(self.take_pending),
            "passed": list(self.passed),
            "discard_count": len(self.discard),
            "history": [{"mine": h["attacker"] == pnum, "attacker": h["attacker"],
                         "defender": h.get("defender"), "taken": h["taken"],
                         "pairs": h["pairs"]}
                        for h in self.history],
            "attack_count": self.attack_count,
            "attack_limit": self.attack_limit,
            "legal_actions": legal,
            "revision": self.revision,
            "winner": self.winner,
            "loser": self.loser,
            "result": self.result_for(pnum),
            "winner_uid": (self.player1_id if self.winner == 1 else
                           self.player2_id if self.winner == 2 and not self.solo else None),
            "draw": self.draw,
            "surrendered": self.surrendered,
            "needs_bot_turn": self._needs_bot(defense_options=defense_options),
        }

    # --------------------------------------------------------- serialization
    def to_dict(self) -> Dict[str, Any]:
        data = self.to_dict_common()
        data.update({
            "variant": self.variant,
            "phase": self.phase,
            "started": self.started,
            "num_players": self.num_players,
            "deck": [dict(c) for c in self.deck],
            "trump_card": dict(self.trump_card) if self.trump_card else None,
            "trump_suit": self.trump_suit,
            "hands": {str(k): [dict(c) for c in v] for k, v in self.hands.items()},
            "discard": [dict(c) for c in self.discard],
            "history": [dict(h) for h in self.history],
            "table": [
                {"id": e["id"], "attack": dict(e["attack"]),
                 "defense": dict(e["defense"]) if e["defense"] else None,
                 "by": e.get("by")}
                for e in self.table
            ],
            "take_ranks": list(self.take_ranks),
            "attack_count": self.attack_count,
            "attack_limit": self.attack_limit,
            "attacker": self.attacker,
            "defender": self.defender,
            "passed": list(self.passed),
            "took_this_kon": self.took_this_kon,
            "take_pending": self.take_pending,
            "revision": self.revision,
            "winner": self.winner,
            "loser": self.loser,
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
        try:
            num = int(data.get("num_players", 2))
        except (TypeError, ValueError):
            num = 2
        game.num_players = max(2, min(MAX_PLAYERS, num))
        game.deck = [dict(c) for c in data.get("deck", [])]
        game.trump_card = dict(data["trump_card"]) if data.get("trump_card") else None
        game.trump_suit = data.get("trump_suit")
        game.hands = {int(k): [dict(c) for c in v]
                      for k, v in (data.get("hands") or {}).items()}
        for p in game.seats():
            game.hands.setdefault(p, [])
        game.discard = [dict(c) for c in data.get("discard", [])]
        game.history = [dict(h) for h in data.get("history", [])]
        game.table = [
            {"id": e["id"], "attack": dict(e["attack"]),
             "defense": dict(e["defense"]) if e.get("defense") else None,
             "by": e.get("by")}
            for e in data.get("table", [])
        ]
        game.take_ranks = list(data.get("take_ranks", []))
        game.attack_count = data.get("attack_count", 0)
        game.attack_limit = data.get("attack_limit", MAX_ATTACK_CARDS)
        game.attacker = data.get("attacker", 1)
        game.defender = data.get("defender", 2)
        game.passed = [p for p in data.get("passed", []) if type(p) is int]
        game.took_this_kon = bool(data.get("took_this_kon", False))
        game.take_pending = bool(data.get("take_pending", False))
        game.revision = data.get("revision", 0)
        game.winner = data.get("winner")
        game.loser = data.get("loser")
        if game.loser is None and game.winner in (1, 2) and game.num_players == 2:
            game.loser = 3 - game.winner
        game.draw = bool(data.get("draw", False))
        game.surrendered = data.get("surrendered")
        game.finished_at = data.get("finished_at")
        return game
