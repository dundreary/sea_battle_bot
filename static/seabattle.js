// ---- Sea Battle (client) ----
// Moved out of common.js. Classic script: functions are globals and use the shared state
// (state, gameCode, _lastSBSig, ...) declared in common.js, which loads after this file.
// Only function declarations live here, so nothing runs at load time.

function renderBoard(boardEl,grid,isOpponent,gameOver, shipsData, isStrip){
 if(boardEl.getAttribute('role')!=='grid')boardEl.setAttribute('role','grid');
 const EMPTY=0,SHIP=1,HIT=2,MISS=3,SUNK=4,DEAD=5,MINE=6,MINE_HIT=7;
 const COLS='ABCDEFGHIJ';
 // Screen-reader labels for each cell, kept in the currently selected UI
 // language. Purely additive (aria-label + keyboard activation for
 // shootable cells) -- doesn't change the existing visual/click behaviour.
 const STATE_LABEL=({
 ru:{empty:'пусто',ship:'корабль',hit:'попадание',miss:'мимо',sunk:'потоплен',mine:'мина'},
 uk:{empty:'порожньо',ship:'корабель',hit:'влучання',miss:'повз',sunk:'потоплено',mine:'міна'},
 en:{empty:'empty',ship:'ship',hit:'hit',miss:'miss',sunk:'sunk',mine:'mine'},
 })[lang] || {empty:'empty',ship:'ship',hit:'hit',miss:'miss',sunk:'sunk',mine:'mine'};

 // Build the 100 cell nodes exactly once so DOM identity (and therefore
 // keyboard focus) is preserved across re-renders -- this is the A11Y-2 fix
 // and also avoids a full reflow on every poll refresh.
 if(boardEl.childElementCount !== 100){
 boardEl.innerHTML='';
 for(let r=0;r<10;r++)for(let c=0;c<10;c++){
 const cell=document.createElement('div');
 cell.className='cell';
 cell.dataset.r=r;
 cell.dataset.c=c;
 boardEl.appendChild(cell);
 }
 }

 const cells = boardEl.children;
 let focusCandidate=boardEl.contains(document.activeElement)?document.activeElement:null;
 if(!focusCandidate){
  const previousFocus=Array.from(cells).find(cell=>cell.tabIndex===0);
  if(previousFocus){
   const previousIndex=+previousFocus.dataset.r*10 + +previousFocus.dataset.c;
   const previousValue=grid[previousIndex];
   if(isOpponent&&!gameOver&&(previousValue===EMPTY||previousValue===SHIP))focusCandidate=previousFocus;
  }
 }
 if(focusCandidate){
  const focusIndex=+focusCandidate.dataset.r*10 + +focusCandidate.dataset.c;
  if(!isOpponent||gameOver||(grid[focusIndex]!==EMPTY&&grid[focusIndex]!==SHIP))focusCandidate=null;
 }
 for(let i=0;i<100;i++){
 const cell=cells[i];
 const r=+cell.dataset.r, c=+cell.dataset.c;
 const v=grid[i];
 const enemyLast=!isOpponent && state && state._lastOppShot &&
  state._lastOppShot.r===r && state._lastOppShot.c===c;
 const renderKey=[lang,v,isOpponent?1:0,gameOver?1:0,isStrip?1:0,enemyLast?1:0].join(':');
 const shootable=isOpponent&&!gameOver&&(v===EMPTY||v===SHIP);
 const needsFocus=shootable&&!focusCandidate;
 if(cell._renderKey===renderKey&&!needsFocus)continue;
 cell._renderKey=renderKey;
 cell.className='cell';
 cell.textContent='';
 let sw=STATE_LABEL.empty;
 if(v===EMPTY||v===SHIP||v===MINE){cell.classList.add('empty');if(v===SHIP){cell.classList.add(isStrip?'strip-ship':'ship');sw=STATE_LABEL.ship;if(isOpponent&&gameOver)cell.classList.add('enemy-reveal')}else if(v===MINE){cell.classList.add('mine');sw=STATE_LABEL.mine;if(isOpponent&&gameOver)cell.classList.add('enemy-reveal')}}
 else if(v===HIT){cell.classList.add('hit');cell.textContent='X';sw=STATE_LABEL.hit}
 else if(v===MINE_HIT){cell.classList.add('mine','mine-hit');sw=STATE_LABEL.mine;if(isOpponent&&gameOver)cell.classList.add('enemy-reveal')}
 else if(v===MISS){cell.classList.add('miss');cell.textContent='·';sw=STATE_LABEL.miss}
 else if(v===SUNK){cell.classList.add('sunk');cell.textContent='X';sw=STATE_LABEL.sunk}
 else if(v===DEAD){cell.classList.add('dead');cell.textContent='·'}
 else cell.classList.add('empty');
 // Highlight the opponent's most recent shot on the HUMAN's OWN board
 // (bot_shots land on ownBoard), analogous to the Checkers/Backgammon
 // "last move" flashes. Cleared automatically on the next render because
 // we reset className at the top of the loop.
 if(enemyLast){
 cell.classList.add('enemy-last');
 }
 cell.setAttribute('aria-label', COLS[c]+(r+1)+': '+sw);
 if(shootable){
 cell.classList.add('shootable');
 cell.setAttribute('role','button');
 if(!focusCandidate)focusCandidate=cell;
 cell.tabIndex=cell===focusCandidate?0:-1;
 if(!cell._wired){
 cell.onclick=()=>handleShot(+cell.dataset.r,+cell.dataset.c);
 cell.onkeydown=(e)=>{
  if(e.key==='Enter'||e.key===' '){ e.preventDefault(); handleShot(+cell.dataset.r,+cell.dataset.c); return; }
  const delta={ArrowLeft:[0,-1],ArrowRight:[0,1],ArrowUp:[-1,0],ArrowDown:[1,0]}[e.key];
  if(!delta)return;
  e.preventDefault();
  let nr=+cell.dataset.r+delta[0], nc=+cell.dataset.c+delta[1];
  while(nr>=0&&nr<10&&nc>=0&&nc<10){
   const target=cells[nr*10+nc];
   if(target.classList.contains('shootable')){
    Array.from(cells).forEach(item=>item.tabIndex=item===target?0:-1);
    target.focus();
    return;
   }
   nr+=delta[0];nc+=delta[1];
  }
 };
 cell._wired=true;
 }
 }else{
 cell.classList.remove('shootable');
 cell.removeAttribute('role');
 cell.tabIndex=-1;
 cell.onclick=null;
 cell.onkeydown=null;
 cell._wired=false;
 }
 }
}

async function refreshState(){
 if(!gameCode)return;
 if(_sbRefreshing)return; // a previous poll is still in flight; skip
 _sbRefreshing=true;
 try{
 const res=await api('/api/state',{uid:getUid(),code:gameCode});
 if(res === null){
 // transient network failure (api already retried once) — keep the saved game,
 // just tell the user we're reconnecting; the poll will retry.
 notePollResult('sea_battle', false);
 setStatus({ru:'Переподключение…',uk:'Перепідключення…',en:'Reconnecting…'}[lang], '');
 return;
 }
 if(!res.ok){
 if(res.error!=='not_found' && res.error!=='no game') return;
 localStorage.removeItem('sb_game');
 stopGamePoll('sea_battle');
 gameCode=null;
 setStatus(t('gameOver'));
 $('actions').className='btn-row';
 $('actions').innerHTML=`<button class="btn primary" onclick="startSolo()">${t('startBtn')}</button>`;
 return;
 }
 notePollResult('sea_battle', true);
 if(!gameCode)return;
 if(!res.state)return;
 state=res.state;
 if(state.messages && state.messages.length){ showIncomingMessages(state.messages); state.messages=[]; }
 // Dedup idle polls: only re-render when something actually changed.
 const sig = JSON.stringify([state.own,state.opp,state.turn,state.phase,state.my_roll,state.opp_roll,state.all_sunk,state.my_all_sunk,state.ready,state.solo]);
 if(sig===_lastSBSig) return; // idle poll: nothing changed, skip full re-render
 _lastSBSig = sig;
 updateUI();
 } finally {
 _sbRefreshing=false;
 }
}

// updateUI() is split by screen; the helpers share the same page state.
function _sbRenderGameOver(s){
 if(rematchPending){
 // A rematch on the same code is in progress: keep polling and wait for
 // the opponent (or the server) to restart the round. No result overlay.
 setStatus(t('rematchWait'), 'battle');
 return;
 }
 if(s.all_sunk && s.strip && !s.opp_stake && !s.strip_photo){
 setStatus('' + {ru:'Ожидание фото…',uk:'Очікування фото…',en:'Waiting for photo…'}[lang], 'battle');
 if(!_stripPhotoWaitTimer){
 _stripPhotoWaitTimer = setTimeout(() => {
 _stripPhotoWaitTimer = null;
 stopGamePoll('sea_battle');
 localStorage.removeItem('sb_game');
 showResult('',t('win'),{ru:'Соперник не отправил фото',uk:'Суперник не надіслав фото',en:'Opponent did not send a photo'}[lang], true, null, null, 'win');
 }, 60000);
 }
 return;
 }
 if(_stripPhotoWaitTimer){clearTimeout(_stripPhotoWaitTimer);_stripPhotoWaitTimer=null;}
 stopGamePoll('sea_battle');
 const won = s.all_sunk;
 const resultTitle = won ? t('win') : t('lose');
 const resultDesc = won ? t('winDesc') : t('loseDesc');
 // At game over the opponent board reveals the full enemy layout. Relabel
 // it so the loser understands these are the opponent's ships they missed.
 $('lblOpp').textContent = won
 ? {ru:'Флот соперника потоплен',uk:'Флот суперника потоплено',en:" Opponent's fleet sunk"}[lang]
 : {ru:'Корабли соперника',uk:'Кораблі суперника',en:" Opponent's ships"}[lang];
 setStatus(`${resultTitle} ${resultDesc}`, 'battle');
 $('actions').className = 'btn-col';
 $('actions').innerHTML = `<div class="result-notice ${won ? 'win': 'lose'}">${resultTitle}<br><span style="font-size:13px;font-weight:400">${resultDesc}</span></div>`;
 if(!rematchPending) localStorage.removeItem('sb_game');
 ensureStatusFirst();
 if(won)showResult('',resultTitle,resultDesc,s.strip,null,null,'win');
 else if(s.my_all_sunk)showResult('',resultTitle,resultDesc,s.strip,null,null,'lose');
 return;
}

function _sbRenderPlacing(s, ownEl, oppEl){
 $('header').classList.add('in-game');
 ownEl.classList.remove('my-turn');
 oppEl.classList.remove('my-turn');
 ensureStatusFirst();
 const alreadyConfirmed = s.ready && s.pnum && s.ready[s.pnum];
 const c = s.code;
 // During ship placement only the player's own board is shown (clean,
 // focused). The opponent board appears later, at the dice-roll step.
 $('oppBoardWrap').classList.add('hidden');
 $('actions').className = 'btn-col';
 if(alreadyConfirmed && !s.solo){
 setStatus(` <b>${c}</b> — ${t('waitOpp')} OK`, '');
 $('status').style.cursor='pointer';
 $('status').title=t('copyCode');
 $('status').onclick=()=>navigator.clipboard.writeText(c).then(()=>setStatus('OK '+c+''+{ru:'скопирован',uk:'скопійовано',en:'copied'}[lang],''));
 $('actions').innerHTML=`
 <button class="btn success" disabled style="opacity:0.5;cursor:default">${t('confirm')}</button>
 ${s.pnum === 1 ? `<button class="btn primary" onclick="shareGame()"> ${t('inviteFriend')}</button>` : ''}
 <button class="btn outline" onclick="leaveGame(true)">${s.solo ? t('quit') : t('surrender')}</button>
 <button class="btn outline" onclick="leaveGame()" title="${minimizeTitle()}">${t('minimize')}</button>
 `;
 }else{
 if(!s.solo){
 setStatus(` <b>${c}</b> — ${t('waitOpp')}`, '');
 $('status').style.cursor='pointer';
 $('status').title=t('copyCode');
 $('status').onclick=()=>navigator.clipboard.writeText(c).then(()=>setStatus('OK '+c+''+{ru:'скопирован',uk:'скопійовано',en:'copied'}[lang],''));
 }else{
 setStatus(s.strip ? t('stripPlace') : t('placing'),'');
 $('status').style.cursor='';
 $('status').onclick=null;
 }
 // In strip mode each player must commit a stake photo before
 // starting. The main action button doubles as the upload step:
 // it shows the "upload photo" label until a stake photo exists,
 // then switches to the normal start label once it's uploaded.
 const needStake = s.strip && !s.strip_stake;
 const startBtnClass = needStake ? 'btn strip-btn': 'btn primary';
 const startOnclick = needStake ? 'showStripInfoOverlay()': 'confirmPlace()';
 const startLabel = needStake ? t('stripStakeBtn') : (s.strip ? t('stripStart') : t('confirm'));
 $('actions').innerHTML=`
 <button class="btn success" onclick="autoPlace()">${t('reroll')}</button>
 ${!s.solo && s.pnum === 1 ? `<button class="btn primary" onclick="shareGame()"> ${t('inviteFriend')}</button>` : ''}
 <button class="${startBtnClass}" onclick="${startOnclick}">${startLabel}</button>
 ${!s.solo ? `<button class="btn outline" onclick="leaveGame(true)">${t('surrender')}</button>` : ''}
 ${!s.solo ? `<button class="btn outline" onclick="leaveGame()" title="${minimizeTitle()}">${t('minimize')}</button>` : ''}
 `;
 }
 delete _rollAckShown[gameCode];
 delete _sbAutoAck[gameCode];
 return;
}

// Returns true when the opening-roll screen was drawn (updateUI must then stop).
function _sbRenderRoll(s, ownEl, oppEl){
 // Route to the roll screen purely by phase. Note: my_roll/opp_roll stay
 // populated on the backend even after phase flips to 'playing'(kept
 // around because the opening-roll winner is shown inside the shared
 // #firstRollPopupOverlay, with no separate post-popup banner), so they must
 // NOT be part of this check -- doing so used to make this screen (and its
 // "Continue" button) re-render forever after a decisive roll, since
 // refreshing state would always find the same still-set, still-decisive
 // my_roll/opp_roll and show the roll screen again instead of the board.
 const rollDecided = s.my_roll != null && s.opp_roll != null && s.my_roll !== s.opp_roll;
 if(s.phase==='roll'|| (rollDecided && !_rollAckShown[gameCode])){
 if(rollDecided && _rollAckShown[gameCode]){
 // Already acknowledged (user clicked Continue): drop the popup and let
 // the playing render below take over (board).
 closeFirstRollPopup();
 } else {
 ownEl.classList.remove('my-turn');
 oppEl.classList.remove('my-turn');
 ensureStatusFirst();
 // Reveal the opponent board with a soft fade/slide as the roll begins.
 const ow = $('oppBoardWrap');
 const wasHidden=ow.classList.contains('hidden');
 ow.classList.remove('hidden');
 if(wasHidden){
 ow.style.opacity = '0';
 ow.style.transform = 'translateY(12px)';
 requestAnimationFrame(() => requestAnimationFrame(() => {
 ow.style.opacity = '';
 ow.style.transform = '';
 }));
 }
 setStatus(''+t('rollTitle'),'');
 // The popup now owns the opening-roll result. Continue runs ackRoll (which handles the solo
 // bot opening shot and the _rollAckShown guard).
 showFirstRollPopup(s, 'rollFirst', 'rerollFirst', { solo: s.solo, code: gameCode, proceedFn: () => ackRoll() });
 $('actions').className='btn-col';
 $('actions').innerHTML = `<button class="btn outline" onclick="leaveGame(true)">${s.solo ? t('quit') : t('surrender')}</button>`;
 return true;
 }
 }
 return false;
}

function _sbRenderPlaying(s){
 $('oppBoardWrap').classList.remove('hidden');
 closeFirstRollPopup();
 updateSettingsUI();
 $('ownBoardWrap').after($('status'));

 if(s.my_turn){
 setStatus(t('yourTurn'),'battle');
 $('actions').className='btn-col';
 $('actions').innerHTML=`
 ${s.solo
 ? `<div class="btn-row" style="margin-top:8px"><button class="btn outline" onclick="leaveGame(true)">${t('quit')}</button><button class="btn outline" onclick="leaveGame()" title="${minimizeTitle()}">${t('minimize')}</button></div>`
 : `<div class="btn-row"><button class="btn outline" onclick="sendOpponentMessage()">${t('message')}</button><button class="btn outline" onclick="leaveGame(true)">${t('surrender')}</button></div>
 <button class="btn outline" onclick="leaveGame()" title="${minimizeTitle()}">${t('minimize')}</button>`}
 `;
 }else{
 setStatus(t('oppTurn'),'');
 $('actions').className='btn-col';
 $('actions').innerHTML=`
 ${s.solo
 ? `<div class="btn-row" style="margin-top:8px"><button class="btn outline" onclick="leaveGame(true)">${t('quit')}</button><button class="btn outline" onclick="leaveGame()" title="${minimizeTitle()}">${t('minimize')}</button></div>`
 : `<div class="btn-row"><button class="btn outline" onclick="sendOpponentMessage()">${t('message')}</button><button class="btn outline" onclick="leaveGame(true)">${t('surrender')}</button></div>
 <button class="btn outline" onclick="leaveGame()" title="${minimizeTitle()}">${t('minimize')}</button>`}
 `;
 }
}

function updateUI(){
 if(!state)return;
 const s=state;
 // A round that left the 'finished'phase means the rematch (if any) has
 // started, so stop treating the game as pending a rematch.
 if(s.phase!=='finished') rematchPending=false;
 showIncomingMessages(s.messages);
 const gameOver=s.all_sunk||s.my_all_sunk;
 const isPlacing = s.phase==='placing'||s.phase==='placing1'||s.phase==='placing2';
 $('pdArea').style.display='none';
 $('ckArea').style.display='none';
 $('ownBoardWrap').classList.remove('hidden');
 $('oppBoardWrap').classList.remove('hidden');
 renderBoard($('ownBoard'),s.own,false,gameOver,s.own_ships,s.strip);
 renderBoard($('oppBoard'),s.opp,true,gameOver,null,s.strip);

 $('gameInfo').textContent = '';
 $('header').classList.add('in-game');
 document.title = s.strip ? t('stripTitle') : t('title');

 const ownEl=$('ownBoard'), oppEl=$('oppBoard');
 ownEl.classList.remove('my-turn');
 oppEl.classList.remove('my-turn');
 if(s.my_turn){
 oppEl.classList.add('my-turn');
 }else{
 ownEl.classList.add('my-turn');
 }
 if(gameOver){ _sbRenderGameOver(s); return; }

 if(s.phase==='placing'||s.phase==='placing1'||s.phase==='placing2'){ _sbRenderPlacing(s, ownEl, oppEl); return; }

 if(_sbRenderRoll(s, ownEl, oppEl)) return;

 _sbRenderPlaying(s);
}

async function startSolo(){
 if(_soloStartPending)return;
 _soloStartPending=true;
 try{
 setStripLockVisible(false);
 currentGameType=null; setHelpVisible(false);
 const res=await api('/api/new_solo',{uid:getUid(), difficulty: gameDifficulty});
 if(res===null){ showRetry(t('error'), ()=>startSolo()); return; }
 if(!res||!res.ok){setStatus(t('error'));return}
 gameCode=res.code;
 if(state) state._lastOppShot=null;
 localStorage.setItem('sb_game',gameCode);
 const _sb=$('sbOppHistory'); if(_sb) _sb.innerHTML='';
 $('actions').innerHTML='';
 await refreshState();
 }finally{
  _soloStartPending=false;
 }
}

async function newMulti(strip=false){
 setStripLockVisible(false);
 currentGameType=null; setHelpVisible(false);
 const res=await api('/api/new_multi',{uid:getUid(),strip:strip});
 if(res===null){ showRetry(t('error'), ()=>newMulti()); return; }
 if(!res||!res.ok){setStatus(t('error'));return}
 gameCode=res.code;
 localStorage.setItem('sb_game',gameCode);
 setStatus('', '');
 await refreshState();
 startGamePoll('sea_battle', gameCode, refreshState);
}

function showSeaBattleMenu(){
 currentGameType='sea_battle'; setHelpVisible(true);
 currentScreen='sea_battle';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.show(); }catch(e){}
 const AR = `role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}"`;
 var lb=$('langBar');if(lb)lb.style.display='none';
 setStripLockVisible(true);
 stripUnlocked=false; _stripTaps=0; syncTopControlLabels();
 const lb2=document.getElementById('stripLockBtn'); if(lb2){lb2.classList.remove('strip-unlocked');}
 const sc=document.getElementById('stripCard'); if(sc)sc.style.display='none';
 hideAllGameAreas();
 document.title = t('seaBattle');
 setStatus('');
 $('gameInfo').textContent='';
 $('header').classList.remove('in-game');
 ensureStatusFirst();
 $('actions').className='btn-row stack';
 $('actions').innerHTML=`
 <div class="game-card" ${AR} aria-label="${t('vsBot')}" onclick="startSolo()" style="margin-bottom:8px">
 <img src="/static/mode-bot.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="card-name">${t('vsBot')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('vsFriend')}" onclick="chooseMultiMode()" style="margin-bottom:8px">
 <img src="/static/mode-friend.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="card-name">${t('vsFriend')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('stripMode')}" onclick="newMulti(true)" id="stripCard" style="display:none;margin-bottom:8px">
 <img src="/static/mode-shirt.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name">${t('stripMode')}</div>
 <div class="card-desc">${t('stripDesc')}</div>
 </div>
 <button class="btn outline quit-btn" onclick="showMainMenu()">${t('quit')}</button>
 `;
 fetchActiveGames();
}

function chooseMultiMode(){
 setStripLockVisible(false);
 currentGameType=null; setHelpVisible(false);
 newMulti(false);
}

async function autoPlace(){
 const res=await api('/api/place_auto',{uid:getUid(),code:gameCode});
 if(res===null){ showRetry(t('error'), ()=>autoPlace()); return; }
 if(!res||!res.ok)return;
 sfxPlace();
 await refreshState();
 setStatus(t('again'),'');
}

async function confirmPlace(){
 const res=await api('/api/confirm',{uid:getUid(),code:gameCode});
 if(res===null){ showRetry(t('error'), ()=>confirmPlace()); return; }
 if(!res||!res.ok){
 setStatus('! '+ {ru:'Сначала расставь корабли!',uk:'Спочатку розстав кораблі!',en:'Place all ships first!'}[lang],'');
 return;
 }
 sfxClick();
 await refreshState();
}

function sbRenderOppHistory(_bs){
 // bot labels removed
}

async function handleShot(r,c){
 if(!state||!state.my_turn)return;
 if(_sbShooting) return; // block a second shot while one is in flight
 let cell=null, _ab=$('actions');
 try{
 _sbShooting=true;
 if(_ab) _ab.classList.add('actions-disabled');
 cell=document.querySelector('.cell.shootable[data-r="'+r+'"][data-c="'+c+'"]');
 if(cell) cell.classList.add('shooting');
 setStatus({ru:'Ожидание…',uk:'Очікування…',en:'Waiting…'}[lang],'battle');
 const res=await api('/api/shoot',{uid:getUid(),code:gameCode,r,c});
 if(res===null){ showRetry(t('error'), ()=>handleShot(r,c)); return; } // network failure after api's internal retry
 if(!res.ok){ setStatus(t('errorShot')); return; }

 let msg='';
 if(res.result.result==='hit'){msg=t('hit');sfxHit()}
 else if(res.result.result==='sunk'){msg=t('sunk');sfxSunk()}
 else if(res.result.result==='mine'){
 msg= {ru:'МИНА! Твой корабль поврежден!',uk:'МІНА! Твій корабель пошкоджено!',en:'MINE! Your ship is damaged!'}[lang];
 sfxSunk();
 }
 else {msg=t('miss');sfxMiss()}

 const bs=res.result.bot_shots;
 if(bs&&bs.length){
 sbRenderOppHistory(bs);
 const last=bs[bs.length-1];
 if(state) state._lastOppShot={r:last.r,c:last.c};
 }
 // Render the final board from the shot response immediately. This avoids a
 // race with polling and makes the win/loss result appear without delay.
 if(res.state){
 state=res.state;
 if(bs&&bs.length){const last=bs[bs.length-1];state._lastOppShot={r:last.r,c:last.c};}
 updateUI();
 if(state.all_sunk||state.my_all_sunk){
 if(!document.querySelector('.overlay')){
 showResult('', state.all_sunk ? t('win') : t('lose'), state.all_sunk ? t('winDesc') : t('loseDesc'), state.strip, null, null, state.all_sunk?'win':'lose');
 }
 return;
 }
 }else{
 await refreshState();
 }
 if(msg)setStatus(msg,'battle');
 } finally {
 _sbShooting=false;
 if(cell) cell.classList.remove('shooting');
 if(_ab) _ab.classList.remove('actions-disabled');
 }
}

async function requestRematch(){
 if(rematchPending) return;
 // Both this player and the opponent must opt in; the server restarts the
 // SAME game (same code) once both agree, so nobody re-enters the code.
 const ov = document.querySelector('.overlay');
 if(ov) ov.remove();
 rematchPending = true;
 if(state) state._lastOppShot=null;
 setStatus(t('rematchWait'), 'battle');
 startGamePoll('sea_battle', gameCode, refreshState);
 const r=await api('/api/rematch', {uid:getUid(), code:gameCode});
 if(r===null){ showRetry(t('error'), ()=>requestRematch()); return; }
}

function showSeaBattle(){ showSeaBattleMenu(); }

function resumeSB(code){
 currentScreen='sea_battle';
 try{window.Telegram?.WebApp?.BackButton?.show();}catch(e){}
 gameCode=code;
 _lastSBSig=null;
 localStorage.setItem('sb_game',code);
 $('actions').innerHTML='';
 refreshState();
 setTimeout(()=>{if(gameCode===code) startGamePoll('sea_battle', code, refreshState);},500);
}
