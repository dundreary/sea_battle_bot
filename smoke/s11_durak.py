# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("\n# durak — integration source checks:")
_durak_html = open("static/index.html").read()
_durak_main = open("main.py").read()
_durak_api_src = _read_api_sources()
_durak_persist = open("persist.py").read()
_durak_stats = open("stats.py").read()
_durak_bot = open("bot.py").read()
_durak_registry = open("registry.py").read()
check('/static/durak.js?v=__ASSET_VERSION__' in _durak_html and 'id="dkArea"' in _durak_html,
      "index.html loads durak.js and defines dkArea")
check('"durak.js"' in _durak_main, "main.py cache-busts durak.js")
check('showDurak()' in _common_src and 'resumeDk(' in _common_src,
      "common.js menu and resume hooks for Durak")
check('/api/durak_join' in _common_src and '/api/durak_surrender' in _common_src,
      "common.js routes join/surrender for Durak")
check('durak:' in _common_src and 'rulesDurak:' in _common_src,
      "Durak translations exist in common.js")
check(css_content.count("--durak-accent:") == 4,
      "--durak-accent declared in all 4 palette blocks")
for route in ("/api/durak_new_solo", "/api/durak_new_multi", "/api/durak_join",
              "/api/durak_state", "/api/durak_attack", "/api/durak_defend",
              "/api/durak_take", "/api/durak_end_attack", "/api/durak_bot_turn",
              "/api/durak_surrender"):
    check(f'"{route}":' in _durak_api_src, f"api.py registers {route}")
check('"durak": GameRegistry()' in _durak_registry,
      "registry.py owns a durak game registry")
check("durak_games" in _durak_persist and "durak_player_games" in _durak_persist,
      "persist.py saves and restores durak games")
check('"durak"' in _durak_stats and '"durak": {"wins": 0' in _durak_stats,
      "stats.py tracks durak results")
check(_durak_bot.count("Дурак") + _durak_bot.count("Durak") == 3,
      "bot.py welcome text lists Durak in ru/uk/en")
import os as _durak_os
check(_durak_os.path.isfile("static/durak-icon.svg") and _durak_os.path.isfile("static/durak.js"),
      "Durak icon and JS module exist")
_dk_js = open("static/durak.js").read()
check("hand.dataset.dkDelegated!=='1'" in _dk_js and "table.dataset.dkDelegated!=='1'" in _dk_js
      and "querySelectorAll('button[data-id]').forEach" not in _dk_js,
      "durak.js delegates hand and table card clicks once")
check("const _dkRenderCache = new Map()" in _dk_js and "dkSetHtml('dkHand'" in _dk_js,
      "durak.js preserves unchanged card-hand DOM between selection renders")
check("function dkValid(code, seq)" in _dk_js and _dk_js.count("dkValid(code,seq)") >= 4,
      "durak.js guards stale responses with dkValid")
check("dkSeq++" in _dk_js and _dk_js.count("dkSeq++") >= 4,
      "durak.js invalidates pending navigation on every start/minimize")
check("dkCardHtml(pair.defense)" in _dk_js,
      "durak.js renders both attack and defense cards")
check("function dkFinish" in _dk_js and "stopGamePoll('durak')" in _dk_js,
      "durak.js stops polling and centralises finished state")
check("/api/durak_state',{code}" in _common_src and "/api/durak_surrender" in _common_src,
      "common.js fetches fresh revision before Durak surrender from active games")
check(_common_src.count("dkSeq++") >= 2,
      "common.js invalidates Durak requests on menu/join navigation")
check("function dkMaybeShowResult" in _dk_js and "dkPendingResult" in _dk_js,
      "durak.js queues the finish result until overlays close")
check(_dk_js.count("res.state.revision < dkState.revision") >= 2,
      "durak.js drops out-of-order responses with older revision")
check(_common_src.count("dkStale:") == 3,
      "stale-state message exists in ru/uk/en")
check("code:dkCode, seq:dkSeq" in _dk_js and "dkValid(pending.code,pending.seq)" in _dk_js,
      "durak.js finish queue is bound to code/seq")
check("showIncomingMessages(st.messages)" in _dk_js,
      "durak.js delivers poll messages before dedup")
check(_common_src.count("dkSeq!==joinSeq") >= 5,
      "joinByCode checks navigation generation after every await")
check("['H','D'].indexOf(c.suit)>=0?'red':'black'" in _dk_js,
      "durak.js hand cards get red/black suit classes")
_dk_api_src2 = _read_api_sources()
check("was_waiting = game.phase == PHASE_WAITING" in _dk_api_src2 and '"cancelled": True' in _dk_api_src2,
      "waiting Durak surrender cancels without stats")
check('"cancelled"' in open("durak.py").read(),
      "durak.py has an explicit cancelled phase")
_bot_src2 = open("bot.py").read()
check("startapp" in _bot_src2 and "context.args" in _bot_src2,
      "bot.py passes /start CODE into WebApp startapp")
check("function handleStartParam" in _common_src and "start_param" in _common_src,
      "common.js auto-joins a game from the Mini App start parameter")
check('"/api/bg_undo_first_roll"' in _dk_api_src2,
      "api.py registers the backgammon first-die undo route")
check("function bgUndoMove" in open("static/backgammon.js").read(),
      "backgammon.js exposes last-move undo action")
check('"/api/bg_undo_move"' in _dk_api_src2,
      "api.py registers the backgammon last-move undo route")
check("legalIds.has(c.id)" in _dk_js and "dkHint" in _dk_js,
      "durak.js highlights playable cards and shows phase hints")
_roll_src = _common_src[_common_src.find('function showFirstRollPopup'):_common_src.find('function closeFirstRollPopup')]
check("if(decisive && proceedFn && !_rollProceedScheduled)" in _roll_src,
      "opening roll auto-advances into the game")
_first_roll_calls = _common_src[_common_src.index('async function doFirstRoll'): _common_src.index('function bgRollFirst')]
check("if(res && res.roll_resolved && !deferAck)" in _first_roll_calls
      and "pdAfterOpeningRoll, true" in _first_roll_calls
      and "afterRoll, deferAck" in _first_roll_calls,
      "poker dice waits for its opening-roll result before acknowledging it")

# Contract checks through handle_api (hundreds of handlers above call handlers
# directly and unwrap tuples, which hid several response-shape regressions).
import backgammon as _bg_mod
from unittest.mock import patch as _patch
api.bg.games.clear(); api.bg.player_games.clear()
with _patch.object(api, '_authenticate', lambda data: 4242):
    _out = api.handle_api('/api/bg_new_solo', '{"difficulty":2}', client_ip='contract')
    check(isinstance(_out, dict) and _out.get('ok'), "handle_api /api/bg_new_solo returns a dict")
    _code = _out.get('code')
    _out2 = api.handle_api('/api/bg_reroll_first', json.dumps({'code': _code}), client_ip='contract')
    check(isinstance(_out2, dict) and not isinstance(_out2, tuple),
          "handle_api /api/bg_reroll_first returns a dict, not a tuple")
    _out3 = api.handle_api('/api/bg_undo_move', json.dumps({'code': _code}), client_ip='contract')
    check(isinstance(_out3, dict) and _out3.get('error') == 'cannot_undo_move',
          "handle_api /api/bg_undo_move returns a dict error")

_bg_js = open("static/backgammon.js").read()
# Doubles = roll + four moves, so the client replays up to six events and the
# server sends the same window; dwell times are named constants.
check(".filter(e=>e.actor!==st.my_color).slice(-6)" in _bg_js
      and "event.kind==='roll'?(fromWait?BG_LAND_DWELL_MS:BG_ROLL_DWELL_MS):BG_MOVE_DWELL_MS" in _bg_js
      and "'visual_events': list(self.visual_events[-6:])" in open("backgammon.py").read(),
      "backgammon limits opponent replay and leaves time to follow each move")
_arrow_frag = _bg_js[_bg_js.index('barSummary.insertBefore(diceDiv'):_bg_js.index('const bearOff=document.createElement')]
check('if(st.can_undo_move){' in _arrow_frag,
      "undo arrow renders outside the bear-off selection branch")
# Click handlers live in the board skeleton (built once) and read the live view.
_bg_board_render = _bg[_bg.index('function bgBuildBoardSkeleton'): _bg.index('function bgUpdateSelectionVisuals')]
_bg_selection_render = _bg[_bg.index('function bgUpdateSelectionVisuals'): _bg.index('function bgRenderDice')]
check('v.legal_moves?.some(seq=>seq.some(m=>m[0]===idx))' in _bg_board_render
      and 'legal.some(seq=>seq.some(m=>m[0]===idx))' in _bg_selection_render,
      "backgammon source selection checks moves inside legal move sequences")
_bg_show_game = _bg_js[_bg_js.index('async function bgShowGame'): _bg_js.index('function bgRenderBoard')]
_bg_bar_select = _bg_js[_bg_js.index('function bgMustEnterFromBar'): _bg_js.index('function bgUpdateSelectionVisuals')]
check('if(bgMustEnterFromBar(st)) bgSelectBarEntry(st);' in _bg_show_game
      and "const ownBar=(st.bar||[])[st.my_color===1?0:1]||0;" in _bg_bar_select
      and "bgSelected=-1;" in _bg_bar_select and "move[0]===-1" in _bg_bar_select
      and 'if(bgMustEnterFromBar(bgState)) return;' in _bg_board_render
      and 'if(idx===-1 && bgMustEnterFromBar(bgState)) return;' in _bg_js,
      "backgammon automatically selects and keeps mandatory bar entry selected")
check('cont.append(wrap);' in _bg_js and 'bg-player-row' not in _bg_js
      and 'st.last_roll.slice' not in _bg_js
      and '.bg-center-dice{display:flex;flex-wrap:nowrap;gap:7px' in css_content
      and "opponentRoll?' opponent-roll':''" in _bg_js
      and '.bg-center-dice .opponent-roll{border:0!important;box-shadow:none!important}' in css_content,
      "backgammon hides player/roll captions and spaces the shared dice")
_bg_select_fn = _bg_js[_bg_js.index('async function bgSelectSource'): _bg_js.index('async function bgDoMove')]
check('bgUpdateSelectionVisuals(bgState)' in _bg_select_fn
      and 'bgRenderBoard(bgState)' not in _bg_select_fn
      and "classList.toggle('bg-target',target)" in _bg_js,
      "backgammon selection updates highlights without rebuilding point DOM")
check('if game.solo:' in _read_api_sources().split('def _handle_durak_join')[1].split('def ')[0],
      "durak join rejects solo games")
_zoom_idx = _durak_html.find('<meta name="viewport"')
_durak_viewport = _durak_html[_zoom_idx:_zoom_idx+300]
check('maximum-scale=1' in _durak_viewport
      and 'user-scalable=no' in _durak_viewport,
      "page zoom stays disabled for Durak v2")
_poll_source = _read_common_sources()
_http_server_src = open("main.py").read()
check("const _elementCache=new Map();" in _poll_source
      and "if(element?.isConnected)return element;" in _poll_source,
      "DOM id lookups reuse connected elements and refresh detached nodes")
_board_renderer = _poll_source[_poll_source.index('function renderBoard('): _poll_source.index('async function refreshState')]
check("if(cell._renderKey===renderKey&&!needsFocus)continue;" in _board_renderer
      and "if(boardEl.getAttribute('role')!=='grid')" in _board_renderer,
      "Sea Battle board renderer skips unchanged cells while preserving focus")
_ck_renderer_src = open("static/checkers.js").read()
_ck_renderer = _ck_renderer_src[_ck_renderer_src.index('function ckRenderBoard'): _ck_renderer_src.index('function ckComputeDests')]
check("if(cell._renderKey===renderKey){idx++;continue;}" in _ck_renderer
      and "const renderKey=[lang,boardTheme" in _ck_renderer,
      "Checkers board renderer diffs unchanged cells")
check(_index_html.count('<link rel="preload" as="image"') == 6
      and '/static/durak-icon.svg' in _index_html
      and '/static/filler-icon.svg' in _index_html
      and '/static/mode-bot.svg' not in _index_html
      and '/static/mode-friend.svg' not in _index_html
      and '/static/mode-shirt.svg' not in _index_html
      and '/static/mode-join.svg' not in _index_html,
      "deferred mode icons are not preloaded on initial page load")
check("max_workers = 64" in _http_server_src
      and "503 Service Unavailable" in _http_server_src,
      "HTTP worker count is capped and overload receives a retryable 503")
check("API_RETRY_SAFE.has(method)" in _poll_source
      and "if(_pollInFlight[type])return;" in _poll_source,
      "poll retries are read-only and periodic refreshes cannot overlap")
check("if(shouldRefresh) try{ meta.refreshFn(); }catch(e){}" in _poll_source
      and "const shouldRefresh=Date.now()-_pollsPausedAt>=1000;" in _poll_source
      and "if(!_polls[type])_restartPoll(type, meta.code, meta.refreshFn, _pollInterval[type] || 2000);" in _poll_source,
      "rapid visibility bounces do not force redundant poll requests")
_resume_fn = _poll_source[_poll_source.index('function resumeAllPolls'): _poll_source.index('function currentCodeFor')]
check('startGamePoll(type, meta.code, meta.refreshFn)' not in _resume_fn
      and '_restartPoll(type, meta.code, meta.refreshFn, _pollInterval[type] || 2000)' in _resume_fn,
      "visibility resume preserves polling backoff instead of resetting it")
_bg_state_src = open("backgammon.py").read()
_bg_client_src = open("static/backgammon.js").read()
check("'visual_events': list(self.visual_events[-6:])" in _bg_state_src
      and "'visual_seq': self.visual_seq" in _bg_state_src
      and "st.legal_moves, st.visual_seq" in _bg_client_src,
      "backgammon polls send recent animation events and compare sequence ids")
_hide_areas = _poll_source[_poll_source.index('function hideAllGameAreas'): _poll_source.index("let _snd=")]
check("classList.contains('hidden')" in _hide_areas
      and "area.style.display!=='none'" in _hide_areas,
      "hideAllGameAreas skips redundant DOM writes")
check("function ensureStatusFirst()" in _poll_source
      and "if(app&&status&&app.firstChild!==status)app.insertBefore(status,app.firstChild);" in _poll_source,
      "status node is moved only when its container position changes")
check("let _activeResultOverlay=null" in _poll_source
      and "_activeResultOverlay.dataset.resultKey===resultKey)return" in _poll_source,
      "result overlays are idempotent for duplicate game state")
check("function(){ if(!_snd)return; try{ const a=actx();" in _poll_source,
      "disabled sound does not create or resume an AudioContext on pointer input")
check('async src="https://telegram.org/js/telegram-web-app.js"' in open("static/index.html").read()
      and "window.__sbTelegramSdkReady=()=>{initTG();" in _poll_source
      and "window.__sbTelegramSdkFailed=()=>{initTG();" in _poll_source,
      "Telegram SDK loads without blocking app scripts and initializes when ready")
_api_auth_slice = _poll_source[_poll_source.index('async function api('):_poll_source.index('async function fetchBotInfo')]
check("function waitForTelegramSDK" in _poll_source
      and "await waitForTelegramSDK()" in _api_auth_slice
      and _api_auth_slice.index("await waitForTelegramSDK()") < _api_auth_slice.index("data.init_data = window.Telegram?.WebApp?.initData || ''", _api_auth_slice.index("await waitForTelegramSDK()")),
      "Telegram startup waits for async SDK before first authenticated API request")
check("let _soloStartPending=false" in _poll_source
      and "if(_soloStartPending)return;" in _poll_source,
      "new solo start ignores duplicate taps while its request is pending")
_reveal_banner = _poll_source[_poll_source.index('function showRevealBanner'): _poll_source.index('// Small, non-blocking')]
check("if(_revealTimer) clearTimeout(_revealTimer);" in _reveal_banner
      and "_revealBanner=b;" in _reveal_banner,
      "reveal banners reuse one node and cancel stale timers")
_bot_info_src = _poll_source[_poll_source.index('async function fetchBotInfo'): _poll_source.index('function renderBoard')]
check('async function fetchBotInfo(retries=2)' in _bot_info_src
      and 'else if(res === null && retries > 0)' in _bot_info_src,
      "bot info retries only transient network failures, with a bounded retry count")
_pd_src = open("static/poker_dice.js").read()
_pd_scorecard = _pd_src[_pd_src.index('function pdRenderScorecard'): _pd_src.index('function pdRenderDice')]
check('if(cont._scorecardSig===scorecardSig)return;' in _pd_scorecard
      and 'const scorecardSig=JSON.stringify' in _pd_scorecard,
      "poker dice does not rebuild an unchanged scorecard on every roll")
_pd_anim = _pd_src[_pd_src.index('async function pdAnimateBotTurn'): _pd_src.index('function pdToggleKeep')]
check("cont.style.minHeight = 'calc(36px + min(58px, 14.6vw))';" in _pd_anim
      and 'cont.offsetHeight' not in _pd_anim,
      "poker dice animation reserves height without forced layout")
_pd_roll = _pd_src[_pd_src.index('async function pdShowGame'): _pd_src.index('function pdRenderScorecard')]
check("if(rollDecided && !_rollAckShown[pdCode])" in _pd_roll
      and "showFirstRollPopup(st, 'pdRollFirst'" in _pd_roll
      and "showRevealBanner(resultText)" not in _pd_roll,
      "poker dice keeps the opening roll popup visible until its result is acknowledged")
_pd_dice = _pd_src[_pd_src.index('function pdRenderDice'): _pd_src.index('async function pdMaybeAnimateOpponent')]
check("label.textContent = labelText" in _pd_dice
      and "pdYourHand" in _pd_dice and "pdOppHand" in _pd_dice
      and "opponent-turn" not in _pd_dice and "label.textContent = isFirst" in _pd_anim,
      "poker dice keeps turn captions and reroll counts without opponent outline")
check("if(showOpp) die.classList.add('opponent-result');" in _pd_dice
      and '.pd-dot-die.opponent-result{box-shadow:0 0 0 3px var(--accent-primary-light)' in css_content,
      "poker dice highlights the opponent's completed dice with the light kept-die outline")
check("await _aiDelay(220)" in _pd_anim and "await _aiDelay(280)" in _pd_anim
      and "await _aiDelay(600)" in _pd_anim,
      "poker dice bot pauses between decisions and rerolls")
_pd_tray_css = _css[_css.index('#pdDice{'): _css.index('.pd-dot-die{')]
check("#pdDice{display:flex" in _pd_tray_css and "gap:12px" not in _pd_tray_css
      and ".pd-dot-die{width:min(52px,14vw)" in _css
      and ".pd-dot-die.opponent-turn" not in _css
      and ".pd-scorecard td{padding:6px 5px" in _css,
      "poker dice restores original die size and spacing without opponent outline")
check('const _statsNumberFormatters=Object.create(null);' in _poll_source
      and 'new Intl.NumberFormat(locale)' in _poll_source,
      "stats number formatters are reused by locale")
check("if(key==='sb_name')" in _poll_source and "onblur=\"flushPlayerNamePreference()\"" in _poll_source,
      "player-name CloudStorage writes are debounced and flushed on blur")
_dk_js3 = open("static/durak.js").read()
check('id="dkStats"' in _durak_html
      and _durak_html.index('id="dkTable"') < _durak_html.index('id="dkHint"')
      and "#dkTable{--w:" in css_content and "height:calc(var(--w)*1.4*1.3*2" in css_content
      and "#dkHand{--w:" in css_content and "container-type:inline-size" in css_content,
      "Durak felt table: fixed two-row table height, fanned hand sized by container")
check('"take_pending"' in open("durak.py").read() and "st.take_pending" in _dk_js3
      and "dk-hint-text" not in _dk_js3,
      "Durak: take_pending in state; hint text above the hand removed (owner request)")
check("\\uFE0E" in _dk_js3 and "dk-enter-me" in _dk_js3 and "@media (prefers-reduced-motion:reduce){.dk-enter-me" in css_content,
      "Durak suits stay text glyphs; new table cards animate once and respect reduced motion")
_durak_js = open("static/durak.js").read()
check('dk-corner' in _durak_js and 'dk-pip' in _durak_js and 'function dkFaceHtml(card)' in _durak_js
      and '.dk-card{position:relative;display:block;flex:0 0 auto;width:var(--w,56px);aspect-ratio:5/7' in css_content
      and 'background:#2b0f16;box-shadow:inset 0 0 0 4px #2b0f16' in css_content
      and '#dkArea.dk-wide-flat-table' in css_content and 'radial-gradient(ellipse 85% 45% at 50% 47%,#7a2b3a 0%,#5c1f2c 60%,#431621 100%)' in css_content
      and 'dk-opp-hand' in _durak_js and 'dk-trump-card' in _durak_js and 'dk-deck-top' in _durak_js
      and 'dk-rank-chip' not in _durak_js and 'dk-phase-chip' not in _durak_js
      and "insertBefore($('dkTable'),$('dkHint'))" not in _durak_js,
      "Durak cards use corner-index faces with a centre pip, a burgundy back and the burgundy table")
check('.bg-checker.white{background:radial-gradient(circle,#e9e2d4 0 54%,#c9bfac 55% 60%,#e9e2d4 61%);border:0;' in css_content
      and '.bg-checker.black{background:radial-gradient(circle,#262626 0 54%,#474747 55% 60%,#262626 61%);border:0;' in css_content
      and '.bg-checker::after{' not in css_content
      and 'border-width:1px !important' not in css_content,
      "Backgammon checkers use the approved flat minimal style (checkers game keeps its own pieces)")
