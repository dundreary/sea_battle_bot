# Section of smoke_test.py (executed in its shared namespace). Do not run directly.
print("\n# p2-frontend-hardening — static/common.js, static/poker_dice.js, static/style.css:")
# Files read once here; subsequent item sections reuse these locals.
_common_src = _read_common_sources()
check('document.documentElement.lang = l;' in _common_src,
      "setLang keeps the document language synchronized for assistive tech")
# --- Item 1: native alert() replaced by the app modal in the reset-stats path ---
check("alert(" not in _common_src,
      "no native alert() in common.js (Telegram WebView modal contract)")
check("showResult('', t('resetStats'), t('resetStatsFailed'), false)" in _common_src,
      "resetStats failure path calls the app modal showResult")
check(_common_src.count("resetStatsFailed:") == 3,
      "resetStatsFailed defined in ru/uk/en language dicts")
# --- Item 2: no [PD_DEBUG] state dumps; bot-turn error logs type only, no raw `e` ---
_pd_src = open("static/poker_dice.js").read()
check(_pd_src.count("[PD_DEBUG]") == 0,
      "no [PD_DEBUG] state dumps in poker_dice.js")
check("bot turn failed', e)" not in _pd_src,
      "bot-turn error log does not dump raw game state (no bare ', e)' form)")
check("bot turn failed:', e?.constructor?.name" in _pd_src,
      "bot-turn failure still logged (message + error type only, not swallowed)")
# --- Item 3: dynamic viewport height on <body>; deliberate .bg-checker landscape clamp ---
check("min-height:100vh;min-height:100dvh" in css_content,
      "body min-height escalates 100vh -> 100dvh (dynamic viewport units, not 100vh-only)")
check("clamp(30px,6vh,44px)" in css_content,
      ".bg-checker landscape keeps 6vh clamp (deliberate: stable checker piece on board grid)")
# --- Item 4: game-card accent hexes -> theme-scoped CSS vars; declared in all 4 palettes ---
check("#ff9800" not in _common_src and "#D4A96A" not in _common_src and "#8B5C2A" not in _common_src,
      "inline game-card hexes (#ff9800/#D4A96A/#8B5C2A) replaced by CSS vars in common.js")
check("var(--pd-accent)" in _common_src and "var(--ck-accent)" in _common_src and "var(--bg-accent)" in _common_src,
      "each game-card accent (poker/checkers/backgammon) references a CSS accent variable")
check(css_content.count("--pd-accent:") == 4 and css_content.count("--ck-accent:") == 4 and css_content.count("--bg-accent:") == 4,
      "accent vars --pd-accent/--ck-accent/--bg-accent declared in all 4 palette blocks")
check("function syncTopControlLabels()" in _common_src and "setAttribute('aria-label',t(key))" in _common_src
      and all(f'id="{control}"' in Path("static/index.html").read_text(encoding="utf-8")
              for control in ("stripLockBtn", "statsBtn", "settingsBtn", "helpBtn")),
      "top controls have localized title/aria-label synchronization and stable IDs")
_durak_js = Path("static/durak.js").read_text(encoding="utf-8")
check("t('durakCardAvailable')" in _durak_js and _common_src.count("durakCardAvailable:") == 3
      and "доступна'" not in _durak_js,
      "Durak playable-card screen-reader label uses all three UI locales")
_checkers_js = Path("static/checkers.js").read_text(encoding="utf-8")
check("res.player_state && JSON.stringify(res.player_state)!==JSON.stringify(res.state)" in _checkers_js,
      "checkers client skips duplicate player_state rendering when it equals state")
check("function apiErrorMessage(error)" in _common_src and _common_src.count("invalidPhase:") == 3
      and "apiErrorMessage(res && res.error)" in _durak_js,
      "invalid_phase API errors have localized UI copy")
check("const returnFocus=document.activeElement;" in _common_src
      and "if(returnFocus && returnFocus.isConnected)returnFocus.focus();" in _common_src,
      "settings, help, confirm and prompt overlays restore focus to their opener")
check("if(!res || !res.ok){\n showRetry(t('error'), ()=>showStats());" in _common_src,
      "stats API errors expose a retry action as well as quit")
_index_html = Path("static/index.html").read_text(encoding="utf-8")
_viewport_tag = _index_html[_index_html.find('<meta name="viewport"'):]
_viewport_tag = _viewport_tag[:_viewport_tag.find('>') + 1]
check("maximum-scale=1" in _viewport_tag and "user-scalable=no" in _viewport_tag,
      "page zoom is disabled in the viewport meta (owner requirement)")
check("ЗУМ ЗАПРЕЩЁН" in _index_html,
      "viewport meta carries an explicit zoom-forbidden comment")
check("function wireModalDialog(overlay, label" in _common_src
      and "wireModalDialog(o,title,returnFocus)" in _common_src
      and "e.key==='Escape'" in _common_src,
      "result overlays have dialog semantics, keyboard focus trap and Escape handling")
check("const label=voice ? VOICE_TEXT.title[lang] : t('message');" in _common_src
      and "aria-label',label" in _common_src and "close.textContent=t('ok')" in _common_src,
      "game-message modal is labelled and its close action is localized")
check("let focusCandidate=boardEl.contains(document.activeElement)?document.activeElement:null;" in _common_src
      and "ArrowLeft:[0,-1]" in _common_src and "target.focus();" in _common_src
      and "cell.tabIndex=cell===focusCandidate?0:-1;" in _common_src
      and "Array.from(cells).forEach(item=>item.tabIndex=item===target?0:-1);" in _common_src,
      "sea-battle grid uses roving tabindex and arrow-key navigation")
check("result=await r.json();\n  } finally{clearTimeout(timeout);}" in _common_src
      and "res = await r.json();\n } finally { clearTimeout(to); }" in _common_src,
      "session and API request deadlines cover response-body parsing")
check("function createBoundedCodeMap(limit=32)" in _common_src
      and "createBoundedCodeMap(); // code ->" in _common_src,
      "roll-popup per-game state maps evict old codes at a fixed bound")
