# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("Shared endpoints (active_games / bot_info / resolve_code):")
unwrap(api._handle_active_games({"code": None}, uid, None))
unwrap(api._handle_bot_info({}, uid, None))
rc = unwrap(api._handle_resolve_code({"code": code_sb}, uid, None))
check(rc.get("game") == "sea_battle", "resolve_code")

print("Mine shows as a mine (not a cross) when hit:")
_mg = _G("MINET", 1, 2)
_mg.board1.grid[3][3] = MINE
_mres = _mg.board1.receive_shot(3, 3)
check(_mres == "mine", "mine shot returns 'mine'")
check(_mg.board1.grid[3][3] == MINE_HIT, "hit mine cell is MINE_HIT, not HIT")
check(_mg.board1.cell_display(3, 3) == "*", "hit mine renders as mine glyph")
_mflat = _mg.board1.to_flat_list(hide_ships=True)
check(_mflat[3 * 10 + 3] == MINE_HIT, "hit mine stays visible on opponent board")

print("Rematch reuses the same code:")
_rg = _G("REMTC", 1, 2)
_rg.phase = "finished"
_r1 = _rg.request_rematch(1)
check(_r1 is False, "first rematch vote records but waits")
check(_rg.phase == "finished", "still finished after one vote")
_r2 = _rg.request_rematch(2)
check(_r2 is True, "second rematch vote restarts game")
check(_rg.phase == "placing", "game restarted to placing phase")
check(_rg.code == "REMTC", "same code preserved")
check(_rg.rematch == {1: False, 2: False}, "rematch votes reset")

print("Rematch via api handler:")
api.games["REMTA"] = _G("REMTA", 11, 22)
api.games["REMTA"].phase = "finished"
_res = unwrap(api._handle_rematch({"code": "REMTA"}, 11, "REMTA"))
check(_res.get("ok"), "rematch vote ok")
_res2 = unwrap(api._handle_rematch({"code": "REMTA"}, 22, "REMTA"))
check(_res2.get("ok") and _res2.get("restarted"), "rematch restarts on second vote")
check(api.games["REMTA"].phase == "placing", "api game restarted")

print("Player stats (winrate + history recorded on match finish):")
import stats as _stats_mod
# NOTE: this block intentionally uses hardcoded ids/codes (1001, 2001, 2002,
# a fresh code_stm -- not code_m) rather than the uid/uidA/uidB/code_m names
# from earlier tests: those get reassigned many times by the time execution
# reaches here, so reusing them would silently check the wrong player.

# 1) Solo: reuse the game the very first test above already played to a real
#    finish through the actual API (no shortcuts), and check the human's
#    (uid 1001) record was updated -- and that the bot's placeholder id (0)
#    never accumulates a phantom record of its own.
s_solo = unwrap(api._handle_stats({}, 1001, None))["stats"]
check(s_solo["total"] == 1, "solo match recorded exactly once for the human")
check(s_solo["wins"] + s_solo["losses"] == 1, "solo match recorded as a win or a loss")
check(s_solo["by_game"]["sea_battle"]["wins"] + s_solo["by_game"]["sea_battle"]["losses"] == 1,
      "per-game breakdown updated")
check(len(s_solo["history"]) == 1 and s_solo["history"][0]["solo"] is True,
      "match recorded in history, flagged as solo")
check(_stats_mod.get_stats(0)["total"] == 0, "bot's placeholder id (0) never accumulates a record")

# 2) Multiplayer: a fresh 2-human game, finished via surrender for a
#    deterministic, real API-driven result, then check both sides got the
#    mirrored outcome. Surrendered before ship placement on purpose -- this
#    is exactly the edge case that originally slipped through.
uidA_st, uidB_st = 2001, 2002
code_stm = unwrap(api._handle_new_multi({"strip": False}, uidA_st, None))["code"]
unwrap(api._handle_join({"code": code_stm}, uidB_st, code_stm))
surr = unwrap(api._handle_surrender({"code": code_stm}, uidA_st, code_stm))
check(surr.get("ok"), "surrender ends the multiplayer game")
sA = unwrap(api._handle_stats({}, uidA_st, None))["stats"]
sB = unwrap(api._handle_stats({}, uidB_st, None))["stats"]
check(sA["losses"] == 1 and sA["wins"] == 0, "surrendering player recorded as a loss")
check(sB["wins"] == 1 and sB["losses"] == 0, "opponent recorded as a win")
check(sB["winrate"] == 100.0, "winrate computed correctly")
check(sA["history"][0]["opponent"] == uidB_st and sB["history"][0]["opponent"] == uidA_st,
      "history on each side records the other as the opponent")
check(sA["history"][0]["solo"] is False, "multiplayer match not flagged as solo")

# 3) A brand-new player must get a well-formed, all-zero record, not an error.
s_fresh = unwrap(api._handle_stats({}, 424242, None))["stats"]
check(s_fresh["total"] == 0 and s_fresh["winrate"] is None, "unseen player gets a clean empty record")
