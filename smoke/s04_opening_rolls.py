# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("SOLO opening rolls resolve for Checkers / Poker Dice / Backgammon:")
def drive_solo_roll(roll_fn, reroll_fn, code, uid):
    """Drive a solo game's opening roll to a decisive result.

    Mimics the client: it shows the opening-roll screen (phase 'roll'),
    the human clicks roll, and on a tie it clicks reroll. The bot can't
    click anything, so the handlers are responsible for the bot's die.
    """
    g = None
    if 'checkers_games' in dir(api):
        g = api.checkers_games.get(code) or api.pd_games.get(code) or api.bg_games.get(code)
    # Put the game into the roll phase with a clean dice slate, exactly as the
    # frontend does when it renders the opening-roll screen in solo mode.
    g.phase = "roll"
    g.reset_first_roll()
    out = unwrap(roll_fn({"code": code}, uid, code))
    guard = 0
    while out.get("roll", {}).get("tie") and guard < 40:
        reroll_fn({"code": code}, uid, code)
        out = unwrap(roll_fn({"code": code}, uid, code))
        guard += 1
    return out

print("  Checkers solo opening roll:")
uid_c = 3002
res = unwrap(api._handle_checkers_new_solo({"difficulty": 3}, uid_c, None))
code_c = res["code"]
out = drive_solo_roll(api._handle_checkers_roll_first, api._handle_checkers_reroll_first, code_c, uid_c)
check(out.get("roll_resolved"), "checkers solo roll resolved")
st_c = out["state"]
check(st_c["my_roll"] is not None and st_c["opp_roll"] is not None,
      "checkers solo both dice set")
check(st_c["phase"] == "playing", "checkers solo -> playing phase")
# Real assertion (replaces a tautological check: get_state() itself sets
# my_turn = (turn == my_color) and my_color = color, so the old expression was
# always true even for a corrupted state). Re-enter _handle_checkers_roll_first
# on purpose: the roll already resolved (phase "playing", dice differ), so a
# repeat click deterministically hits the `game.phase != "roll"` ("not rolling")
# branch. That is exactly where api.py used to pass a player NUMBER
# (game.player_num(uid)) into checkers.get_state, which expects a telegram uid
# -- yielding my_color=None and swapped my_roll/opp_roll. A re-fetch must not
# change what the state means.
out_c2 = unwrap(api._handle_checkers_roll_first({"code": code_c}, uid_c, code_c))
st_c2 = out_c2["state"]
check(out_c2["ok"] is True, "checkers re-fetch: handler reports ok")
check(st_c2["my_color"] is not None,
      "checkers re-fetch: my_color resolved (not None) -- catches uid/player_num bug")
check((st_c2["my_color"], st_c2["my_roll"], st_c2["opp_roll"], st_c2["turn"], st_c2["phase"])
      == (st_c["my_color"], st_c["my_roll"], st_c["opp_roll"], st_c["turn"], st_c["phase"]),
      "checkers re-fetch: state contract stable (identity fields unchanged)")

print("  Poker Dice solo opening roll:")
pd_res=unwrap(api._handle_pd_new_solo({'difficulty':2},4904,None)); pd_code=pd_res['code']; pd_game=api.pd_games[pd_code]
pd_game.first_roll={1:1,2:6}
pd_open=unwrap(api._handle_pd_roll_first({},4904,pd_code))
check(pd_open.get('roll_resolved') and pd_open.get('needs_bot_turn') and pd_game.turn==2, 'poker bot wins opening roll')

print("  Backgammon solo opening roll:")
uid_b = 5003
res = unwrap(api._handle_bg_new_solo({"difficulty": 2}, uid_b, None))
code_b = res["code"]
out = drive_solo_roll(api._handle_bg_roll_first, api._handle_bg_reroll_first, code_b, uid_b)
check(out.get("roll_resolved"), "backgammon solo roll resolved")
st_b = out["state"]
check(st_b["my_roll"] is not None and st_b["opp_roll"] is not None,
      "backgammon solo both dice set")
check(st_b["phase"] == "playing", "backgammon solo -> playing phase")
# Backgammon uses turn=-1 for BLACK (bot), turn=1 for WHITE (human)
# Human moves first if my_roll > opp_roll
check(st_b["turn"] == (1 if st_b["my_roll"] > st_b["opp_roll"] else -1),
      "backgammon solo: opening-roll winner moves first")

print("  Checkers solo opening roll (bot wins -> bot opens first):")
uid_cb = 3003
res = unwrap(api._handle_checkers_new_solo({"difficulty": 3}, uid_cb, None))
code_cb = res["code"]
gcb = api.checkers_games[code_cb]
gcb.phase = "roll"
gcb.reset_first_roll()
gcb.first_roll = {1: 2, 2: 5}  # bot (player 2) wins clearly
out = unwrap(api._handle_checkers_roll_first({"code": code_cb}, uid_cb, code_cb))
check(out.get("roll_resolved"), "checkers bot-win roll resolved")
st_cb = out["state"]
check(st_cb["my_roll"] is not None and st_cb["opp_roll"] is not None,
      "checkers bot-win both dice set")
check(st_cb["my_roll"] < st_cb["opp_roll"],
      "checkers bot-win -> human's die shown correctly as the LOWER (losing) die")
check(st_cb["phase"] == "playing", "checkers bot-win -> playing phase")
# The roll winner (the bot) is swapped into WHITE/player1 and moves first; the
# human (loser) becomes BLACK and sits at the bottom, moving second.
check(st_cb["my_color"] == 2, "checkers bot-win -> human is BLACK (loser)")
check(st_cb["turn"] == 1, "checkers bot-win -> WHITE (bot) turn, bot opens first")
check(st_cb["my_turn"] is False, "checkers bot-win -> not human's turn (bot opens)")
# The bot (now WHITE) must actually make its opening move via the dedicated
# bot-turn endpoint -- exactly what the client's ckRunBotTurn triggers.
bot_out = unwrap(api._handle_checkers_bot_turn({"code": code_cb}, uid_cb, code_cb))
check(bot_out.get("ok"), "checkers bot-win bot opening move ok")
check(bot_out.get("bot_move") is not None, "checkers bot-win bot actually moved")
st_cb2 = bot_out["state"]
check(st_cb2["my_color"] == 2, "checkers bot-win human still BLACK after bot move")
check(st_cb2["my_turn"] is True, "checkers bot-win control returns to human (BLACK) after bot move")

print("  Backgammon solo opening roll (bot wins -> bot opens first):")
uid_bb = 5004
res = unwrap(api._handle_bg_new_solo({"difficulty": 2}, uid_bb, None))
code_bb = res["code"]
gbb = api.bg_games[code_bb]
gbb.phase = "roll"
gbb.reset_first_roll()
gbb.first_roll = {1: 2, 2: 5}  # bot (player 2) wins clearly
out = unwrap(api._handle_bg_roll_first({"code": code_bb}, uid_bb, code_bb))
check(out.get("roll_resolved"), "backgammon bot-win roll resolved")
st_bb = out["state"]
check(st_bb["my_roll"] is not None and st_bb["opp_roll"] is not None,
      "backgammon bot-win both dice set")
check(st_bb["phase"] == "playing", "backgammon bot-win -> playing phase")
check(st_bb["turn"] == -1, "backgammon bot-win -> bot turn (BLACK)")
check(st_bb["my_turn"] is False, "backgammon bot-win -> bot opens first")
