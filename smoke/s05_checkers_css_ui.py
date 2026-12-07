# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("Checkers v7-pulsar king style (ocean theme):")
print("  Checking CSS rules for v7-pulsar king styling...")
import re
with open("static/style.css", "r") as f:
    css_content = f.read()

with open("static/checkers.js", "r") as f:
    js_content = f.read()

# --- 1. White king v7-pulsar styling (ocean theme) ---
check(".ck-piece.white.king.v7-pulsar::after" in css_content,
      "white king v7-pulsar style exists in CSS")
check(".ck-piece.black.king.v7-pulsar::after" in css_content,
      "black king v7-pulsar style exists in CSS")

# --- 2. No grid/crosshatch (key requirement: "king sun без сетки") ---
# v7-pulsar should use simple dot + glow, NOT crosshatch like v9-sun
v7_white_match = re.search(r'\.ck-piece\.white\.king\.v7-pulsar::after[^{]*\{([^}]+)\}', css_content)
v7_black_match = re.search(r'\.ck-piece\.black\.king\.v7-pulsar::after[^{]*\{([^}]+)\}', css_content)
check(v7_white_match is not None and v7_black_match is not None,
      "v7-pulsar CSS rules found for both colors")

# Check NO crosshatch/grid (repeating-linear-gradient)
if v7_white_match:
    check("repeating-linear-gradient" not in v7_white_match.group(1),
          "v7-pulsar white king has NO crosshatch grid")
    check("box-shadow" in v7_white_match.group(1),
          "v7-pulsar white king has glow effect")

# --- 3. Forest theme override ---
check(".ck-piece.white.king.v7-pulsar.forest::after" in css_content,
      "forest theme override for white v7-pulsar king exists")
check(".ck-piece.black.king.v7-pulsar.forest::after" in css_content,
      "forest theme override for black v7-pulsar king exists")

# --- 4. Reg-glow for all pieces (including kings) ---
check(".ck-piece .reg-glow.ocean" in css_content,
      "reg-glow ocean applies to all pieces")
check(".ck-piece .reg-glow.forest" in css_content,
      "reg-glow forest applies to all pieces")

# --- 5. JS rendering logic ---
check('isKing' in js_content and 'v7-pulsar' in js_content,
      "checkers.js detects kings and adds v7-pulsar class")
check('reg-glow' in js_content and 'boardTheme' in js_content,
      "checkers.js adds reg-glow div with theme class for all pieces")
check('el.classList.add(\'forest\')' in js_content,
      "checkers.js adds forest class to pieces for theme styling")

# Verify reg-glow is inside piece rendering block (all pieces)
piece_block = js_content[js_content.find('if(isDark&&piece!==0)'):js_content.find('if(lastCells.has(visIdx)')]
check('reg-glow' in piece_block and 'v7-pulsar' in piece_block,
      "reg-glow and v7-pulsar both in piece rendering block")

print("  Checking v7-pulsar has simple dot (not grid)...")
check("repeating-linear-gradient" not in css_content[css_content.find('.ck-piece.white.king.v7-pulsar'):css_content.find('.ck-piece.white.king.v7-pulsar.forest')],
      "v7-pulsar has no crosshatch grid (simple dot with glow only)")

print("Checkers header height and dice popup logic:")
# --- 1. Header height for .header.in-game ---
check(".header.in-game{padding:0 6px;padding-top:env(safe-area-inset-top)}" in css_content,
      "header.in-game has reduced padding (not fully hidden, safe-area inset for notch)")

# --- 2. New game checkers - dice roll popup shows (_rollAckShown = false on start) ---
ckjs = open("static/checkers.js").read()
check("_rollAckShown[ckCode] = false" in ckjs and "ckStartSolo" in ckjs,
      "new checkers game sets _rollAckShown to false (dice popup will show)")

# --- 3. The guard phase !== 'playing' was removed ---
# Guard removed in favor of backend roll_resolved flag (checked in test 3b)
check("phase !== 'playing'" not in ckjs,
       "checkers dice popup has no phase guard (removed)")

# --- 3b. Verify backend provides roll_resolved for playing games ---
# This backend flag tells frontend the roll was already decided on resume
# Frontend will use this to set _rollAckShown=true and prevent popup re-show

# --- Additional test: resume game in playing phase should have both dice set ---
# This verifies the server state for a game that has already completed the opening roll
uid_r = 7001
res_r = unwrap(api._handle_checkers_new_solo({"difficulty": 3}, uid_r, None))
code_r = res_r["code"]
g_r = api.checkers_games[code_r]
# Simulate a game that has already completed the opening roll and is now in playing phase
g_r.phase = "playing"
g_r.reset_first_roll()
g_r.first_roll = {1: 5, 2: 2}  # Non-tie roll decided
# Get state as if resuming (simulating ckRefreshState -> ckShowGame)
state_r = unwrap(api._handle_checkers_state({"code": code_r}, uid_r, code_r))
st_r = state_r["state"]
check(st_r["phase"] == "playing", "resumed checkers game has playing phase")
check(st_r["my_roll"] is not None and st_r["opp_roll"] is not None, "resumed checkers game has both dice set")
check(st_r["roll_resolved"] == True, "resumed checkers game has roll_resolved=True for playing phase")

print("\nCheckers dice popup smoke tests:")

# Test 1: New solo checkers game - dice popup should show (_rollAckShown set to false on start)
uid_solo = 8001
res_solo = unwrap(api._handle_checkers_new_solo({"difficulty": 3}, uid_solo, None))
check(res_solo.get("ok"), "ckNewSolo: game created")
code_solo = res_solo["code"]
# Check that game is in roll phase after creation
g_solo = api.checkers_games[code_solo]
check(g_solo.phase == "roll", "ckNewSolo: game starts in roll phase (dice popup needed)")

# Test 2: New multiplayer checkers game waits for the joiner.
uid_multi = 8002
res_multi = unwrap(api._handle_checkers_new_multi({"difficulty": 2}, uid_multi, None))
check(res_multi.get("ok"), "ckNewMulti: game created")
code_multi = res_multi["code"]
g_multi = api.checkers_games[code_multi]
check(g_multi.phase == "waiting", "ckNewMulti: game waits for opponent")

# Test 3: Join multiplayer checkers game - dice popup should show when opponent joins
uid_joiner = 8003
join_res = unwrap(api._handle_checkers_join({"code": code_multi}, uid_joiner, code_multi))
check(join_res.get("ok"), "ckJoin: join succeeds")
state_joiner = join_res["state"]
check(state_joiner["phase"] == "roll", "ckJoin: joiner enters roll phase (dice popup shows)")
# Also verify the creator's state - they should now be in roll phase too
state_creator_after_join = unwrap(api._handle_checkers_state({"code": code_multi}, uid_multi, code_multi))
check(state_creator_after_join["state"]["phase"] == "roll", "ckJoin: creator also enters roll phase after join")

# Test 4: Resume checkers game in playing phase - dice popup should NOT show
# The guard was removed, but backend now provides roll_resolved flag for frontend
uid_resume = 8004
# Create a fresh game and set it to playing phase (simulating completed roll)
res_resume = unwrap(api._handle_checkers_new_solo({"difficulty": 3}, uid_resume, None))
code_resume = res_resume["code"]
g_resume = api.checkers_games[code_resume]
g_resume.phase = "playing"
g_resume.reset_first_roll()
g_resume.first_roll = {1: 4, 2: 2}  # Non-tie, roll decided
state_after = unwrap(api._handle_checkers_state({"code": code_resume}, uid_resume, code_resume))
check(state_after.get("ok"), "resume: state fetched for playing game")
st_after = state_after["state"]
check(st_after["phase"] == "playing", "resume: game is in playing phase")
check(st_after["my_roll"] is not None, "resume: my_roll is set")
check(st_after["opp_roll"] is not None, "resume: opp_roll is set")
check(st_after["my_roll"] != st_after["opp_roll"], "resume: roll is decided (non-tie)")
check(st_after.get("roll_resolved") == True, "resume: roll_resolved=true prevents popup re-show")
