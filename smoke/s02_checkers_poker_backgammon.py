# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("Checkers (solo move + AI reply + hint):")
uid = 3001
res = unwrap(api._handle_checkers_new_solo({"difficulty": 3}, uid, None))
code_ck = res["code"]
g = api.checkers_games[code_ck]
g.phase = "roll"
g.reset_first_roll()
g.first_roll = {1: 6, 2: 1}
unwrap(api._handle_checkers_roll_first({"code": code_ck}, uid, code_ck))
hint = unwrap(api._handle_checkers_hint({"code": code_ck}, uid, code_ck))
check(hint.get("ok") is True and isinstance(hint.get("hint"), dict)
      and isinstance(hint["hint"].get("start"), list)
      and isinstance(hint["hint"].get("end"), list), "checkers hint")
out = api._handle_checkers_move(
    {"code": code_ck, "start_r": 5, "start_c": 0, "end_r": 4, "end_c": 1}, uid, code_ck)
check(unwrap(out).get("ok"), "checkers move")

print("Checkers (multi join + state):")
uidA, uidB = 3101, 3102
res = unwrap(api._handle_checkers_new_multi({"difficulty": 2}, uidA, None))
code_ckm = res["code"]
join = unwrap(api._handle_checkers_join({"code": code_ckm}, uidB, code_ckm))
check(join.get("ok"), "checkers join")
state = unwrap(api._handle_checkers_state({"code": code_ckm}, uidB, code_ckm))
check(state.get("ok"), "checkers state")
check(state["state"]["phase"] == "roll", "checkers enters roll phase on join")
started = False
for _ in range(60):
    rollA = unwrap(api._handle_checkers_roll_first({"code": code_ckm}, uidA, code_ckm))["roll"]
    rollB = unwrap(api._handle_checkers_roll_first({"code": code_ckm}, uidB, code_ckm))["roll"]
    if rollA.get("tie") or rollB.get("tie"):
        api._handle_checkers_reroll_first({"code": code_ckm}, uidA, code_ckm)
        api._handle_checkers_reroll_first({"code": code_ckm}, uidB, code_ckm)
        continue
    st = unwrap(api._handle_checkers_state({"code": code_ckm}, uidA, code_ckm))["state"]
    if st["phase"] == "playing":
        started = True
        break
check(started, "checkers roll decides first move -> playing")

print("Poker Dice (solo roll + score):")
from unittest.mock import patch
uid_pd=4901
pd_res=unwrap(api._handle_pd_new_solo({"difficulty":2},uid_pd,None))
pd_code=pd_res['code']; pd_game=api.pd_games[pd_code]
pd_game.first_roll={1:6,2:1}
pd_open=unwrap(api._handle_pd_roll_first({},uid_pd,pd_code))
check(pd_open.get('roll_resolved') and pd_game.turn==1, 'poker solo opening winner')
with patch('poker_dice.random.randint',side_effect=[1,2,3,4,5]):
    pd_roll=unwrap(api._handle_pd_roll({'keep':[]},uid_pd,pd_code))
check(pd_roll.get('ok') and pd_game.players[1]['dice']==[1,2,3,4,5], 'poker solo deterministic roll')
pd_score=unwrap(api._handle_pd_score({'category':'chance'},uid_pd,pd_code))
check(pd_score.get('ok') and pd_game.players[1]['scorecard']['chance']==15, 'poker solo score')

print("Poker Dice (multi opening dice roll decides first move):")
uid_pd2=4902; uid_pd3=4903
pd_res=unwrap(api._handle_pd_new_multi({},uid_pd2,None)); pd_code=pd_res['code']
check(unwrap(api._handle_pd_join({},uid_pd3,pd_code)).get('ok'), 'poker multiplayer join')
pd_game=api.pd_games[pd_code]; pd_game.first_roll={1:2,2:6}
pd_open=unwrap(api._handle_pd_roll_first({},uid_pd3,pd_code))
check(pd_open.get('roll_resolved') and pd_game.turn==2, 'poker multiplayer opening winner')

print("Backgammon (solo roll + move + bot reply):")
uid = 5001
res = unwrap(api._handle_bg_new_solo({"difficulty": 2}, uid, None))
code_bg = res["code"]
g_bg = api.bg_games[code_bg]
g_bg.phase = "roll"
g_bg.reset_first_roll()
out = unwrap(api._handle_bg_roll_first({"code": code_bg}, uid, code_bg))
roll = out.get("roll", {})
guard = 0
# Drive the tie/reroll loop the client would: reroll on a tie. Also, if the
# bot wins the opening roll it takes the first turn, so the human can't call
# _handle_bg_roll yet -- keep rolling until the human opens (winner == 1),
# which is what the downstream assertions expect.
while (roll.get("tie") or roll.get("winner") == 2) and guard < 40:
    g_bg.phase = "roll"
    g_bg.dice = []
    g_bg.reset_first_roll()
    api._handle_bg_reroll_first({"code": code_bg}, uid, code_bg)
    out = unwrap(api._handle_bg_roll_first({"code": code_bg}, uid, code_bg))
    roll = out.get("roll", {})
    guard += 1
resp = {"ok": True, "state": g_bg.get_state(uid)}
check(bool(g_bg.dice), "backgammon uses opening dice")
moves = (resp.get("state") or {}).get("legal_moves") or []
if moves:
    f, t = moves[0][0]
    out = api._handle_bg_move({"code": code_bg, "from": f, "to": t}, uid, code_bg)
    check(unwrap(out).get("ok"), "backgammon move")
    if unwrap(out).get("needs_bot_turn"):
        out = api._handle_bg_bot_turn({"code": code_bg}, uid, code_bg)
    # In solo the bot must take its turn and hand control back to the human.
    st = (unwrap(out).get("state") or {})
    check(st.get("my_turn") is True, "control returns to human after move")
    # Play out the rest of the human's dice so the bot actually moves.
    guard = 0
    while (st.get("legal_moves")) and guard < 10:
        f, t = st["legal_moves"][0][0]
        out = api._handle_bg_move({"code": code_bg, "from": f, "to": t}, uid, code_bg)
        if unwrap(out).get("needs_bot_turn"):
            out = api._handle_bg_bot_turn({"code": code_bg}, uid, code_bg)
        st = (unwrap(out).get("state") or {})
        guard += 1
    check(st.get("my_turn") is True, "control still with human after full turn")
    check(st.get("turn") == 1, "turn is WHITE (human) after bot reply")

print("Backgammon (long narde: separate heads, no hitting, same direction):")
uid = 5002
res = unwrap(api._handle_bg_new_solo({"difficulty": 2, "variant": "long"}, uid, None))
code_bg_l = res["code"]
g_bg_l = api.bg_games[code_bg_l]
g_bg_l.phase = "roll"
g_bg_l.reset_first_roll()
out = unwrap(api._handle_bg_roll_first({"code": code_bg_l}, uid, code_bg_l))
roll = out.get("roll", {})
guard = 0
# Drive the tie/reroll loop the client would: reroll on a tie. Also, if the
# bot wins the opening roll it takes the first turn, so the human can't call
# _handle_bg_roll yet -- keep rolling until the human opens (winner == 1).
while (roll.get("tie") or roll.get("winner") == 2) and guard < 40:
    g_bg_l.phase = "roll"
    g_bg_l.reset_first_roll()
    api._handle_bg_reroll_first({"code": code_bg_l}, uid, code_bg_l)
    out = unwrap(api._handle_bg_roll_first({"code": code_bg_l}, uid, code_bg_l))
    roll = out.get("roll", {})
    guard += 1
# The opening dice are the actual first turn's dice for every variant; do not
# attempt a second roll after the opening result.
resp = unwrap(out)
check(resp.get("ok"), "long narde roll")
st = (resp.get("state") or {})
check(st.get("variant") == "long", "variant is long")
check(len(st.get("dice", [])) in (2, 4), "long narde opening dice stay available for first move")
check(st.get("board", [])[23] == 15, "white starts with 15 on the head")
check(st.get("board", [])[11] == -15, "black starts with 15 on its own head")
# a move from the head must be permitted
moves = st.get("legal_moves") or []
if moves:
    f, t = moves[0][0]
    out = api._handle_bg_move({"code": code_bg_l, "from": f, "to": t}, uid, code_bg_l)
    check(unwrap(out).get("ok"), "long narde move from head")
    # a second move from the head on the opening roll must be rejected
    st2 = (unwrap(out).get("state") or {})
    if st2.get("my_turn") and st2.get("legal_moves"):
        f2, t2 = st2["legal_moves"][0][0]
        if f2 == 23 and g_bg_l._head_limit() == 1:
            out2 = api._handle_bg_move({"code": code_bg_l, "from": f2, "to": t2}, uid, code_bg_l)
            check(unwrap(out2).get("ok") is not True, "2nd head move on opening roll rejected")
