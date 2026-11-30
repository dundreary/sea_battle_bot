"""Server-authoritative Filler game engine (8 columns by 7 rows)."""
from collections import deque
import random
import time

from base_game import BaseGame


WIDTH = 8
HEIGHT = 7
CELL_COUNT = WIDTH * HEIGHT
COLOR_IDS = ("red", "green", "yellow", "blue", "purple", "dark")
COLOR_HEX = {
    "red": "#e05a52",
    "green": "#7fbf6a",
    "yellow": "#e8c34a",
    "blue": "#5aa9e6",
    "purple": "#6f529b",
    "dark": "#333e38",
}


def _neighbors(index):
    row, col = divmod(index, WIDTH)
    if row:
        yield index - WIDTH
    if row + 1 < HEIGHT:
        yield index + WIDTH
    if col:
        yield index - 1
    if col + 1 < WIDTH:
        yield index + 1


class FillerGame(BaseGame):
    """Two-player color-flood game. Player 1 starts at bottom-left."""

    def __init__(self, code, player1_id, player2_id=None, solo=False, difficulty=2,
                 rng=None):
        if solo and player2_id is None:
            player2_id = 0
        super().__init__(code, player1_id, player2_id, solo, difficulty)
        rng = rng or random
        self.board = []
        for index in range(CELL_COUNT):
            row, col = divmod(index, WIDTH)
            forbidden = set()
            if col:
                forbidden.add(self.board[index - 1])
            if row:
                forbidden.add(self.board[index - WIDTH])
            choices = tuple(color for color in COLOR_IDS if color not in forbidden)
            self.board.append(rng.choice(choices))

        # The player's base is the lower-left cell; the opponent starts in
        # the opposite upper-right corner. Keep both base colors distinct
        # without breaking the no-equal-neighbours board rule.
        player_base = (HEIGHT - 1) * WIDTH
        opponent_base = WIDTH - 1
        if self.board[player_base] == self.board[opponent_base]:
            opponent_neighbors = (opponent_base - 1, opponent_base + WIDTH)
            choices = tuple(
                color for color in COLOR_IDS
                if color != self.board[player_base]
                and all(self.board[neighbor] != color for neighbor in opponent_neighbors)
            )
            self.board[opponent_base] = rng.choice(choices)
        self.owners = [0] * CELL_COUNT
        self.owners[player_base] = 1
        self.owners[opponent_base] = 2
        self.player_colors = {1: self.board[player_base], 2: self.board[opponent_base]}
        self.turn = 1
        self.phase = "playing" if solo else "waiting"
        self.winner = None
        self.draw = False
        self.move_count = 0

    def player_num(self, uid):
        return super().player_num(uid)

    @staticmethod
    def _counts(owners):
        return {1: owners.count(1), 2: owners.count(2)}

    def _capture(self, player, color):
        self.player_colors[player] = color
        queue = deque(i for i, owner in enumerate(self.owners) if owner == player)
        seen = set(queue)
        captured = 0
        while queue:
            index = queue.popleft()
            for neighbor in _neighbors(index):
                if neighbor not in seen and self.owners[neighbor] == 0 and self.board[neighbor] == color:
                    seen.add(neighbor)
                    self.owners[neighbor] = player
                    queue.append(neighbor)
                    captured += 1
        return captured

    def legal_colors(self, player):
        if player not in (1, 2):
            return []
        blocked = set(self.player_colors.values())
        return [color for color in COLOR_IDS if color not in blocked]

    def move(self, uid, color):
        player = self.player_num(uid)
        if (player is None or self.phase != "playing" or self.turn != player
                or not isinstance(color, str) or color not in self.legal_colors(player)):
            return None
        self._capture(player, color)
        self.move_count += 1
        counts = self._counts(self.owners)
        if 0 not in self.owners:
            self.phase = "finished"
            self.draw = counts[1] == counts[2]
            self.winner = None if self.draw else (1 if counts[1] > counts[2] else 2)
            self.finished_at = time.time()
        else:
            self.turn = 3 - player
        return self.get_state(uid)

    def bot_move(self):
        if not self.solo or self.phase != "playing" or self.turn != 2:
            return None
        choices = self.legal_colors(2)
        if not choices:
            return None
        # Evaluate every legal color against a detached board and choose the
        # largest immediate territory gain; random tie-breaking avoids a
        # deterministic, repetitive bot without giving it hidden information.
        best = []
        best_gain = -1
        for color in choices:
            owners = self.owners[:]
            queue = deque(i for i, owner in enumerate(owners) if owner == 2)
            seen = set(queue)
            gain = 0
            while queue:
                index = queue.popleft()
                for neighbor in _neighbors(index):
                    if neighbor not in seen and owners[neighbor] == 0 and self.board[neighbor] == color:
                        seen.add(neighbor)
                        owners[neighbor] = 2
                        queue.append(neighbor)
                        gain += 1
            if gain > best_gain:
                best, best_gain = [color], gain
            elif gain == best_gain:
                best.append(color)
        self._capture(2, random.choice(best))
        self.move_count += 1
        counts = self._counts(self.owners)
        if 0 not in self.owners:
            self.phase = "finished"
            self.draw = counts[1] == counts[2]
            self.winner = None if self.draw else (1 if counts[1] > counts[2] else 2)
            self.finished_at = time.time()
        else:
            self.turn = 1
        return self.get_state(self.player1_id)

    def surrender(self, uid):
        player = self.player_num(uid)
        if player is None or self.phase in ("finished", "cancelled"):
            return None
        self.winner = 3 - player
        self.draw = False
        self.phase = "finished"
        self.finished_at = time.time()
        return self.get_state(uid)

    def get_state(self, uid):
        player = self.player_num(uid)
        if player is None:
            return None
        counts = self._counts(self.owners)
        opponent = 3 - player
        return {
            "code": self.code,
            "phase": self.phase,
            "board": list(self.board),
            "owners": list(self.owners),
            "colors": {"mine": self.player_colors[player], "opponent": self.player_colors[opponent]},
            "scores": {"mine": counts[player], "opponent": counts[opponent]},
            "turn": self.turn,
            "my_turn": self.phase == "playing" and self.turn == player,
            "my_player": player,
            "solo": self.solo,
            "opponent_joined": self.solo or self.player2_id is not None,
            "available_colors": self.legal_colors(player) if self.phase == "playing" and self.turn == player else [],
            "winner": self.winner,
            "draw": self.draw,
            "move_count": self.move_count,
        }

    def to_dict(self):
        data = self.to_dict_common()
        data.update({
            "board": list(self.board), "owners": list(self.owners),
            "player_colors": {str(k): v for k, v in self.player_colors.items()},
            "turn": self.turn, "phase": self.phase, "winner": self.winner,
            "draw": self.draw, "move_count": self.move_count,
        })
        return data

    @staticmethod
    def from_dict(data):
        game = FillerGame.__new__(FillerGame)
        game._from_dict_common(data)
        game.board = list(data["board"])
        game.owners = list(data["owners"])
        game.player_colors = {int(k): v for k, v in data["player_colors"].items()}
        game.turn = data["turn"]
        game.phase = data.get("phase", "playing")
        game.winner = data.get("winner")
        game.draw = data.get("draw", False)
        game.move_count = data.get("move_count", 0)
        if (len(game.board) != CELL_COUNT or any(c not in COLOR_IDS for c in game.board)
                or len(game.owners) != CELL_COUNT or any(o not in (0, 1, 2) for o in game.owners)
                or game.turn not in (1, 2)
                or set(game.player_colors) != {1, 2}
                or any(c not in COLOR_IDS for c in game.player_colors.values())):
            raise ValueError("invalid persisted Filler state")
        return game
