# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
# ---------------------------------------------------------------------------
print("Sea Battle (solo, full play to finished):")
uid = 1001
res = unwrap(api._handle_new_solo({"strip": False, "difficulty": 2}, uid, None))
check(res.get("ok"), "new_solo")
code_sb = res["code"]
unwrap(api._handle_place_auto({"code": code_sb}, uid, code_sb))
res = unwrap(api._handle_confirm({"code": code_sb}, uid, code_sb))
check(res.get("ok"), "confirm_placement")
# Solo now opens with a die roll; throw the human's die to start play.
roll0 = unwrap(api._handle_roll_first({"code": code_sb}, uid, code_sb))
# The opening roll can be won by either side (or tie, requiring a reroll);
# handle all three so this test doesn't depend on how the dice landed.
guard = 0
while roll0.get("roll", {}).get("tie") and guard < 30:
    roll0 = unwrap(api._handle_reroll_first({"code": code_sb}, uid, code_sb))
    roll0 = unwrap(api._handle_roll_first({"code": code_sb}, uid, code_sb))
    guard += 1
if api.games[code_sb].bot_pending_first:
    # Bot won the opening roll; it only fires once the client acknowledges
    # the roll result screen, exactly as in real play.
    unwrap(api._handle_bot_opening_shot({"code": code_sb}, uid, code_sb))
finished = False
for r in range(10):
    for c in range(10):
        st = unwrap(api._handle_state({"code": code_sb}, uid, code_sb))["state"]
        if st["phase"] == "finished":
            finished = True
            break
        if st["my_turn"]:
            out = api._handle_shoot({"code": code_sb, "r": r, "c": c}, uid, code_sb)
            if unwrap(out).get("state", {}).get("phase") == "finished":
                finished = True
                break
    if finished:
        break
check(finished, "sea battle reaches finished phase")

print("Sea Battle (multi + join + message):")
uidA, uidB = 2001, 2002
res = unwrap(api._handle_new_multi({"strip": False}, uidA, None))
code_m = res["code"]
join = unwrap(api._handle_join({"code": code_m}, uidB, code_m))
check(join.get("ok"), "join multi game")
api.games[code_m].phase = 'playing'
msg = unwrap(api._handle_message_opponent(
    {"code": code_m, "game": "sea_battle", "message": "hi there"}, uidA, code_m))
check(msg.get("ok") is True, "message_opponent")

print("Sea Battle (multi opening dice roll decides first move):")
uidA, uidB = 2101, 2102
code_r = unwrap(api._handle_new_multi({"strip": False}, uidA, None))["code"]
unwrap(api._handle_join({"code": code_r}, uidB, code_r))
for u in (uidA, uidB):
    unwrap(api._handle_place_auto({"code": code_r}, u, code_r))
    unwrap(api._handle_confirm({"code": code_r}, u, code_r))
st = unwrap(api._handle_state({"code": code_r}, uidA, code_r))["state"]
check(st["phase"] == "roll", "enters roll phase after both confirm")
started = False
for _ in range(60):
    rollA = unwrap(api._handle_roll_first({"code": code_r}, uidA, code_r))["roll"]
    rollB = unwrap(api._handle_roll_first({"code": code_r}, uidB, code_r))["roll"]
    still_rolling = (
        rollA.get("tie") or rollB.get("tie")
        or unwrap(api._handle_state({"code": code_r}, uidA, code_r))["state"]["phase"] == "roll"
    )
    if still_rolling:
        unwrap(api._handle_reroll_first({"code": code_r}, uidA, code_r))
        unwrap(api._handle_reroll_first({"code": code_r}, uidB, code_r))
        continue
    st = unwrap(api._handle_state({"code": code_r}, uidA, code_r))["state"]
    if st["phase"] == "playing":
        started = True
        break
check(started and st["turn"] in (1, 2), "roll decides first turn -> playing")

print("Sea Battle (solo opening dice roll decides first move):")
uid = 2201
code_sr = unwrap(api._handle_new_solo({"strip": False, "difficulty": 2}, uid, None))["code"]
unwrap(api._handle_place_auto({"code": code_sr}, uid, code_sr))
res = unwrap(api._handle_confirm({"code": code_sr}, uid, code_sr))
check(res.get("ok"), "solo confirm_placement")
st = unwrap(api._handle_state({"code": code_sr}, uid, code_sr))["state"]
check(st["phase"] == "roll", "solo enters roll phase after confirm")
check(api.games[code_sr].first_roll[2] is not None, "bot die thrown server-side on confirm")
# Force the bot to win the opening roll deterministically, then verify the
# dice result screen is surfaced exactly like multiplayer: both dice present,
# phase already "playing", and the bot's opening shot is deferred (pending).
g = api.games[code_sr]
g.first_roll = {1: 2, 2: 5}
roll = unwrap(api._handle_roll_first({"code": code_sr}, uid, code_sr))
check(roll.get("roll_resolved"), "solo bot-win roll resolved")
st_botwin = roll["state"]
check(st_botwin["my_roll"] is not None and st_botwin["opp_roll"] is not None,
      "solo bot-win keeps both dice in state (result screen shows)")
check(st_botwin["phase"] == "playing" and st_botwin["turn"] == 2,
      "solo bot-win -> playing, bot turn")
check(g.bot_pending_first, "solo bot-win defers bot opening shot")
# The human acknowledges the dice screen; the bot then takes its opening shot.
bot_out = unwrap(api._handle_bot_opening_shot({"code": code_sr}, uid, code_sr))
check(bot_out.get("ok"), "solo bot opening shot ok")
check(not api.games[code_sr].bot_pending_first, "solo bot opening shot consumed")
# Symmetric case: fresh solo game where the human wins the opening roll.
uid_h = 2202
code_srh = unwrap(api._handle_new_solo({"strip": False, "difficulty": 2}, uid_h, None))["code"]
unwrap(api._handle_place_auto({"code": code_srh}, uid_h, code_srh))
unwrap(api._handle_confirm({"code": code_srh}, uid_h, code_srh))
gh = api.games[code_srh]
gh.first_roll = {1: 6, 2: 1}
roll2 = unwrap(api._handle_roll_first({"code": code_srh}, uid_h, code_srh))
st_humanwin = roll2["state"]
check(st_humanwin["my_roll"] is not None and st_humanwin["opp_roll"] is not None,
      "solo human-win keeps both dice in state (result screen shows)")
check(st_humanwin["phase"] == "playing" and st_humanwin["turn"] == 1,
      "solo human-win -> playing, human turn")
check(not api.games[code_srh].bot_pending_first, "solo human-win no pending bot shot")
