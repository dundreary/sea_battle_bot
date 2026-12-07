# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("Filler (engine + solo bot + multiplayer invitation):")
from filler import CELL_COUNT, COLOR_HEX, FillerGame
filler_new = unwrap(api._handle_filler_new_solo({}, 8801, None))
filler_game = api.filler_games[filler_new["code"]]
check(len(filler_game.board) == 56 and len(filler_game.owners) == CELL_COUNT
      and COLOR_HEX == {"red": "#e05a52", "green": "#7fbf6a", "yellow": "#e8c34a",
                        "blue": "#5aa9e6", "purple": "#6f529b", "dark": "#333e38"}
      and filler_game.owners[48] == 1 and filler_game.owners[7] == 2,
      "Filler creates a 8x7 board with six configured colors")
check(all(filler_game.board[i] != filler_game.board[i + 1]
          for i in range(CELL_COUNT) if i % 8 < 7)
      and all(filler_game.board[i] != filler_game.board[i + 8]
              for i in range(CELL_COUNT - 8)),
      "Filler random board has no matching orthogonal neighbors")
filler_color = filler_game.legal_colors(1)[0]
filler_state = unwrap(api._handle_filler_move(
    {"code": filler_new["code"], "color": filler_color}, 8801, filler_new["code"]))
check(filler_state.get("ok") and filler_state["state"]["move_count"] == 2
      and filler_state["state"]["turn"] == 1,
      "Filler solo move and bot response are resolved by the server")
filler_multi = unwrap(api._handle_filler_new_multi({}, 8802, None))
filler_code = filler_multi["code"]
filler_joined = unwrap(api._handle_filler_join({"code": filler_code}, 8803, filler_code))
check(filler_joined.get("ok") and filler_joined["state"]["phase"] == "playing"
      and api._handle_resolve_code({"code": filler_code}, None, filler_code).get("game") == "filler",
      "Filler invitation code resolves and starts a multiplayer game")
_filler_src = Path("static/filler.js").read_text(encoding="utf-8")
check('repeat(8,minmax(0,1fr))' in css_content
      and '.main.filler-mode{max-width:100%;min-height:calc(100vh - 56px);background:linear-gradient(160deg,#f2f2f2,#c9c9c9)' in css_content
      and '#164a38' in css_content
      and '.filler-scores>div{flex:1;display:flex;justify-content:space-between;align-items:center;padding:7px 10px;background:#164a38;border:0;' in css_content
      and '.filler-field{width:100%;background:#164a38;border:0;' in css_content
      and '.filler-chip{width:38px;height:38px;flex:0 1 38px;padding:0;border-radius:4px;border:0;outline:none;box-shadow:none;' in css_content
      and '.filler-chip:focus-visible{outline:none}' in css_content
      and '.filler-picker{display:flex;justify-content:center;align-items:center;gap:8px;margin:auto auto 0' in css_content
      and "fillerOpenState(res.state)" in _filler_src
      and "available_colors" in _filler_src,
      "Filler UI uses the approved board palette and server-provided legal colors")

# A tie on the opening roll changes only my_roll/opp_roll: the waiting player's
# poll must still re-render, or both players wait forever.
_pd_js_audit = open("static/poker_dice.js").read()
_bg_js_audit = open("static/backgammon.js").read()
check("st.opponent_joined, st.my_roll, st.opp_roll]);" in _pd_js_audit
      and "st.rematch, st.my_roll, st.opp_roll]);" in _bg_js_audit,
      "poker dice and backgammon polls re-render on an opening-roll tie")
check("/api/pd_bot_keep" not in api._HANDLERS and "/api/pd_bot_keep" not in api.UNLOCKED_PATHS,
      "unused unlocked pd_bot_keep endpoint is removed")
check("st.opponent_hand_score ?? diceTotal(dice)" in _pd_js_audit,
      "opponent hand label shows the combination's points, not the dice sum")
_surr_common = _read_common_sources()
check("function confirmSurrender({pollKey, endpoint, areaId, storageKey, getCode, clearState})" in _surr_common
      and "confirmSurrender({pollKey:'checkers'" in open("static/checkers.js").read()
      and "confirmSurrender({pollKey:'backgammon'" in open("static/backgammon.js").read()
      and "Сдаться? Игра будет завершена." not in open("static/checkers.js").read()
      and "Сдаться? Игра будет завершена." not in open("static/backgammon.js").read(),
      "checkers and backgammon surrender share confirmSurrender() from common.js")
