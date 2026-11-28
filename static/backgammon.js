// ---- Backgammon ----
let bgCode=null, bgState=null, bgSeenRoll='';
let bgSelected=null, bgMoveTargets=[], bgVariant='short';
let _lastBGSig=null;
let _bgRefreshing=false;
let _bgLastDiceSig='';

const BG_CHECKER_COLORS = {1:'white',[-1]:'black'};

function showBackgammon(){
 currentGameType='backgammon'; setHelpVisible(true);
 var lb=$('langBar');if(lb)lb.style.display='none';
 setStripLockVisible(false);
 hideAllGameAreas();
 if($('legend'))$('legend').style.display='none';
 $('header').classList.remove('in-game');
 document.title=t('backgammon');
 $('gameInfo').textContent='';
 setStatus('');
 $('actions').className='btn-row stack';
 var savedBg = localStorage.getItem('bg_game');
 var resumeHtml = '';
 if(savedBg){
 resumeHtml = `<div class="active-game-row" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" onclick="resumeBg('${savedBg}')">
 <div class="info"><span class="label"> </span><span class="code">${savedBg}</span></div>
 <span class="badge playing"> ${t('continue')}</span>
 </div>`;
 }
 $('actions').innerHTML=`
 ${resumeHtml}
 <div class="bg-variant-row">
 <button class="bg-variant-btn ${bgVariant==='short'?'active':''}" onclick="bgSetVariant('short')">${t('bgVariantShort')}</button>
 <button class="bg-variant-btn ${bgVariant==='long'?'active':''}" onclick="bgSetVariant('long')">${t('bgVariantLong')}</button>
 </div>
 <div class="game-card" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" aria-label="${t('vsBot')}" onclick="bgStartSolo()" style="margin-bottom:8px">
 <img src="/static/mode-bot.svg" class="card-icon" alt="">
 <div class="card-name">${t('vsBot')}</div>
 </div>
 ${!savedBg ? `
 <div class="game-card" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" aria-label="${t('vsFriend')}" onclick="bgNewMulti()" style="margin-bottom:8px">
 <img src="/static/mode-friend.svg" class="card-icon" alt="">
 <div class="card-name">${t('vsFriend')}</div>
 </div>
 ` : ''}
 <button class="btn outline quit-btn" onclick="showMainMenu()">${t('quit')}</button>
 `;
}

function bgSetVariant(v){
 bgVariant=v;
 showBackgammon();
}

async function bgStartSolo(){
 currentGameType=null; setHelpVisible(false);
 currentScreen='backgammon';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.show(); }catch(e){}
 const res=await api('/api/bg_new_solo',{uid:getUid(), difficulty: getDifficulty(), variant: bgVariant});
 if(res===null){ showRetry(t('error'), ()=>bgStartSolo()); return; }
 if(!res||!res.ok){setStatus(t('error'));return}
 bgCode=res.code;
 _lastBGSig=null;
 _bgLastDiceSig='';
 localStorage.setItem('bg_game',bgCode);
 const _sb=$('sbOppHistory'); if(_sb) _sb.innerHTML='';
 $('actions').innerHTML='';
 bgShowGame(res.state);
}

async function bgNewMulti(){
 currentGameType=null; setHelpVisible(false);
 currentScreen='backgammon';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.show(); }catch(e){}
 const res=await api('/api/bg_new_multi',{uid:getUid(), variant: bgVariant});
 if(res===null){ showRetry(t('error'), () => bgNewMulti()); return; }
 if(!res.ok){setStatus(t('error'));return}
 bgCode=res.code;
 _lastBGSig=null;
 _bgLastDiceSig='';
 localStorage.setItem('bg_game',bgCode);
 bgShowGame(res.state);
 startGamePoll('backgammon', bgCode, bgRefreshState);
}

async function bgJoin(code){
 const res=await api('/api/bg_join',{uid:getUid(),code:code.toUpperCase()});
 if(res===null){ showRetry(t('error'), () => bgJoin(code)); return; }
 if(!res.ok){setStatus(t('joinError'));return}
 bgCode=code.toUpperCase();
 _lastBGSig=null;
 _bgLastDiceSig='';
 localStorage.setItem('bg_game',bgCode);
 bgShowGame(res.state);
 startGamePoll('backgammon', bgCode, bgRefreshState);
}

async function bgRefreshState(){
 if(!bgCode)return;
 if(_bgRefreshing)return;
 _bgRefreshing=true;
 try{
 const res=await api('/api/bg_state',{uid:getUid(),code:bgCode});
 notePollResult('backgammon', res!==null);
 if(res===null || (res && !res.ok && res.error!=='not_found')) return;
 if(!res||!res.ok){
 localStorage.removeItem('bg_game');
 bgCode=null;
 stopGamePoll('backgammon');
 showBackgammon();
 return;
 }
 if(!bgCode)return;
 const st=res.state;
 // Real-time opponent reveal: when the friend just rolled (their dice are
 // surfaced) and it is now our turn, announce what they threw.
 if(!st.solo && st.last_roller!==st.my_color && st.last_roll && st.last_roll.length && st.turn===st.my_color){
 const key=st.last_roll.join(',')+':'+st.last_roller;
 if(key!==bgSeenRoll){
 bgSeenRoll=key;
 const dice=st.last_roll.map(d=>[1,2,3,4,5,6][d-1]||d).join('');
 showRevealBanner({ru:'Соперник выбросил '+dice,uk:'Суперник викидав '+dice,en:'Opponent rolled '+dice}[lang]);
 }
 }
 const sig = JSON.stringify([st.phase, st.board, st.bar, st.off, st.turn, st.my_color, st.my_turn, st.solo, st.opponent_joined, st.winner, st.last_move, st.last_roll, st.last_roller, st.dice, st.used_dice, st.legal_moves]);
 if(sig===_lastBGSig) return;
 _lastBGSig = sig;
 bgShowGame(res.state);
 }finally{
 _bgRefreshing=false;
 }
}

async function bgShowGame(st, keepSelection=false){
 if(!st || !bgCode || st.code !== bgCode) return;
 bgState=st;
 showIncomingMessages(st.messages);
 if(!keepSelection){
 bgSelected=null;
 bgMoveTargets=[];
 }
 hideAllGameAreas();
 $('bgArea').style.display='';
 // Backgammon's board is 24 thin points wide, not a single square -- give
 // it the full phone width instead of being squeezed by .main's normal
 // side gutters (see .main.bg-mode in style.css).
 const _app=$('app'); if(_app) _app.classList.add('bg-mode');
 setThemeSelectorVisibility(false);
 $('header').classList.add('in-game');
 document.title=t('backgammon');
 $('gameInfo').textContent='';
 $('actions').innerHTML='';
 $('actions').className='btn-row';
 $('bgActions').innerHTML='';

 const rollDecided = st.my_roll != null && st.opp_roll != null && st.my_roll !== st.opp_roll;
 if(st.phase==='roll'|| (rollDecided && !_rollAckShown[bgCode])){
 if(rollDecided && _rollAckShown[bgCode]){
 closeFirstRollPopup();
 } else {
 $('bgBoard').innerHTML='';
 setStatus(''+t('rollTitle'),'');
 const el=$('bgActions');
 el.className='btn-col';
 // Opening toss now renders in the modal popup; surrender stays reachable
 // outside it. The popup re-renders idempotently on each poll.
 showFirstRollPopup(st, 'bgRollFirst', 'bgRerollFirst', { solo: st.solo, code: bgCode, proceedFn: () => { _lastBGSig = null; bgRefreshState(); } });
 const _ov = document.getElementById('firstRollPopupOverlay'); if(_ov) _ov.classList.add('bg-roll-popup');
 el.innerHTML = `<button class="btn outline" onclick="bgSurrender()">${st.solo ? t('quit') : t('surrender')}</button>`;
 return;
 }
 }
 if(st.phase==='playing'&& st.solo && !st.my_turn && !_bgBotOpening){
 _bgBotOpening = true;
 try{
 setStatus(''+{ru:'ХОД СОПЕРНИКА...',uk:'ХІД СУПЕРНИКА...',en:"OPPONENT'S TURN..."}[lang],'');
 await bgRunBotTurn();
 }finally{
 _bgBotOpening = false;
 }
 return;
 }

 closeFirstRollPopup();
 bgRenderBoard(st);
 if(st.phase==='finished'){
 stopGamePoll('backgammon');
 localStorage.removeItem('bg_game');
 const won = st.winner === st.you;
 const icon=won?'':'';
 const title=won?t('bgWin'):t('bgLose');
 const desc=t('backgammon');
 showResult(icon,title,desc,false,'bgStartSolo()',t('bgPlayAgain'),won?'win':'lose');
 const el=$('bgActions');
 el.className='btn-col';
 el.innerHTML=`
 <button class="btn success" onclick="bgStartSolo()">${t('bgPlayAgain')}</button>
 <button class="btn outline" onclick="showBackgammon()">${t('close')}</button>
 `;
 return;
 }
 bgRenderDice(st);
 bgRenderActions(st);
}

function bgRenderBoard(st){
 const cont=$('bgBoard');
 cont.innerHTML='';
 const board=st.board;
 const bar=st.bar||[0,0];
 const off=st.off||[0,0];
 const flip = st.variant === 'long'? false : (st.my_color === -1);
 const myTurn = st.my_turn;

 // Cells the AI (solo) just moved from / to, so they can be flashed.
 const aiCells = new Set();
 if(st.last_move){
 for(const lm of st.last_move){
 if(lm[0] >= 0) aiCells.add(lm[0]);
 if(lm[1] >= 0) aiCells.add(lm[1]);
 }
 }

 // Build legal moves lookup: from -> Set<to>
 const moveMap = {};
 if(myTurn && st.legal_moves){
 for(const seq of st.legal_moves){
 for(const m of seq){
 const f=m[0], t=m[1];
 if(!moveMap[f]) moveMap[f]=new Set();
 moveMap[f].add(t);
 }
 }
 }

 const wrap=document.createElement('div');
 wrap.className='bg-board-h';

 const MAX_VIS = 5;
 const makeStack = (count, color, idx, isTop) => {
 const stack=document.createElement('div');
 stack.className='bg-stack';
 const vis=Math.min(count, MAX_VIS);
 for(let j=0;j<vis;j++){
 const ch=document.createElement('div');
 ch.className='bg-checker '+BG_CHECKER_COLORS[color];
 ch.setAttribute('role','img');
 ch.setAttribute('aria-label', color===1?t('bgWhiteChecker'):t('bgBlackChecker'));
 if(bgSelected===idx){ ch.classList.add('bg-selected'); }
 if(aiCells.has(idx)){ ch.classList.add('ai-move'); }
 if(myTurn && bgSelected===null && moveMap[idx]){
 ch.style.cursor='pointer';
 ch.onclick=(e)=>{e.stopPropagation();bgSelectSource(idx);};
 }
 if(bgSelected===idx && moveMap[idx] && moveMap[idx].has(-1)){
 ch.style.cursor='pointer';
 ch.onclick=(e)=>{e.stopPropagation();bgDoMove(bgSelected,-1);};
 }
 stack.appendChild(ch);
 }
 if(count>MAX_VIS){
 const pill=document.createElement('div');
 pill.className='bg-count '+BG_CHECKER_COLORS[color];
 pill.textContent='+'+(count-MAX_VIS);
 stack.appendChild(pill);
 }
 return stack;
 };

 const renderRow=(start,end)=>{
 const row=document.createElement('div');
 row.className='bg-row';
 const isTop = start>=12;
 let col=0;
 for(let i=start;i!==end;i+=end>start?1:-1){
 const idx=flip?23-i:i;
 const pt=document.createElement('div');
 // Alternate the two classic triangle colours, offset between the top and
 // bottom rows so the points interlock in a zig-zag like a real board.
 const dark = ((col + (isTop?0:1)) % 2) === 1;
 pt.className='bg-point'+(isTop?' top':'')+(dark?' alt':'');
 const inner=document.createElement('div');
 inner.className='bg-point-inner';
 const whiteCount = board[idx] > 0 ? board[idx] : 0;
 const blackCount = (st.variant === 'long'&& st.board_version !== 2 && idx === 23)
 ? (st.head_black || 0)
 : (board[idx] < 0 ? -board[idx] : 0);
 const twoColors = whiteCount>0 && blackCount>0;
 if(twoColors){
 // Long narde head: both colours share the point — show two columns.
 inner.classList.add('bg-point-split');
 if(isTop) inner.classList.add('top');
 inner.appendChild(makeStack(whiteCount, 1, idx, isTop));
 inner.appendChild(makeStack(blackCount, -1, idx, isTop));
 } else if(whiteCount>0){
 inner.appendChild(makeStack(whiteCount, 1, idx, isTop));
 } else if(blackCount>0){
 inner.appendChild(makeStack(blackCount, -1, idx, isTop));
 }
 pt.appendChild(inner);
 // Select a source by tapping anywhere on a movable point.
 if(myTurn && bgSelected===null && moveMap[idx]){
 pt.style.cursor='pointer';
 const sel=document.createElement('div');
 sel.style.cssText='position:absolute;inset:0;z-index:1';
 sel.onclick=(e)=>{e.stopPropagation();bgSelectSource(idx);};
 sel.setAttribute('role','button');
 sel.tabIndex=0;
 sel.setAttribute('aria-label', t('bgPointSelect', idx+1));
 sel.onkeydown=(e)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();bgSelectSource(idx);}};
 pt.appendChild(sel);
 }
 // Tap a destination point to move there.
 if(myTurn && bgSelected!==null && bgSelected!==idx && moveMap[bgSelected] && moveMap[bgSelected].has(idx)){
 pt.classList.add('bg-target');
 pt.style.cursor='pointer';
 const hitArea=document.createElement('div');
 hitArea.style.cssText='position:absolute;inset:0;z-index:2';
 hitArea.onclick=(e)=>{e.stopPropagation();bgDoMove(bgSelected,idx);};
 hitArea.setAttribute('role','button');
 hitArea.tabIndex=0;
 hitArea.setAttribute('aria-label', t('bgPointMove', idx+1));
 hitArea.onkeydown=(e)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();bgDoMove(bgSelected,idx);}};
 pt.appendChild(hitArea);
 }
 row.appendChild(pt);
 col++;
 }
 return row;
 };

 // Left half: top points 12-17, bottom points 11-6
 const leftHalf=document.createElement('div');
 leftHalf.className='bg-half';
 leftHalf.appendChild(renderRow(12,18));
 leftHalf.appendChild(renderRow(11,5));

 // Center bar
 const barCol=document.createElement('div');
 barCol.className='bg-bar-v';

 // Right half: top points 18-23, bottom points 5-0
 const rightHalf=document.createElement('div');
 rightHalf.className='bg-half';
 rightHalf.appendChild(renderRow(18,24));
 rightHalf.appendChild(renderRow(5,-1));

 // Off (bear-off) column on the right
 const offCol=document.createElement('div');
 offCol.className='bg-off-col';
 if(off[0]>0||off[1]>0){
 offCol.innerHTML=`<div> ${off[0]}</div><div> ${off[1]}</div>`;
 }
 if(bgSelected!==null && moveMap[bgSelected] && moveMap[bgSelected].has(-1)){
 offCol.classList.add('bg-target');
 offCol.style.cursor='pointer';
 offCol.onclick=(e)=>{e.stopPropagation();bgDoMove(bgSelected,-1);};
 offCol.setAttribute('role','button');
 offCol.tabIndex=0;
 offCol.setAttribute('aria-label', t('bgBearOff'));
 offCol.onkeydown=(e)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();bgDoMove(bgSelected,-1);}};
 }

 wrap.appendChild(leftHalf);
 wrap.appendChild(barCol);
 wrap.appendChild(rightHalf);
 const barSummary=document.createElement('div');
 barSummary.className='bg-bar-summary'+(bar[0]||bar[1]?' has-checkers':'');
 const barLabel={ru:'Бар',uk:'Бар',en:'Bar'}[lang] || 'Bar';
 if(st.variant!=='long'){
 for(const [index,color] of [[1,'black'],[0,'white']]){
 const item=document.createElement(bar[index]>0 && myTurn && st.my_color===(index===0?1:-1) && moveMap[-1] ? 'button':'span');
 item.className='bg-bar-item'+(bgSelected===-1 && st.my_color===(index===0?1:-1)?' selected':'');
 const chip=document.createElement('span'); chip.className='bg-bar-chip '+color;
 const count=document.createElement('span'); count.textContent=barLabel+' '+bar[index];
 item.append(chip,count);
 if(item.tagName==='BUTTON'){
 item.type='button'; item.setAttribute('aria-label',t('bgBarSelect')+' ('+bar[index]+')');
 item.onclick=(e)=>{e.stopPropagation();bgSelectSource(-1);};
 }
 barSummary.append(item);
 }
 }
 if(bgSelected!==null && moveMap[bgSelected] && moveMap[bgSelected].has(-1)){
 const bearOff=document.createElement('button');
 bearOff.className='bg-bear-off';
 bearOff.textContent=t('bgBearOff');
 bearOff.onclick=(e)=>{e.stopPropagation();bgDoMove(bgSelected,-1);};
 barSummary.replaceChildren(bearOff);
 }
 wrap.appendChild(barSummary);

 cont.innerHTML='';
 const labels={ru:['Соперник','Вы','Снято'],uk:['Суперник','Ви','Знято'],en:['Opponent','You','Off']}[lang] || ['Opponent','You','Off'];
 const myIndex=st.my_color===-1?1:0;
 const playerRow=(name,count)=>{
 const row=document.createElement('div');
 row.className='bg-player-row';
 const label=document.createElement('span'); label.textContent=name;
 const score=document.createElement('span'); score.textContent=labels[2]+' '+count;
 row.append(label,score); return row;
 };
 const opponentRow=playerRow((myIndex===0?'● ':'○ ')+labels[0],off[1-myIndex]||0);
 if(st.last_roller && st.last_roller!==st.my_color && st.last_roll && st.last_roll.length){
 const roll=document.createElement('span');
 const rollLabel={ru:'Бросок',uk:'Кидок',en:'Roll'}[lang] || 'Roll';
 roll.textContent=rollLabel+': '+st.last_roll.slice(0,2).join(' · ');
 opponentRow.insertBefore(roll,opponentRow.lastChild);
 }
 cont.append(opponentRow,wrap,playerRow((myIndex===0?'○ ':'● ')+labels[1],off[myIndex]||0));
 cont.onclick=()=>{
 if(bgSelected!==null){
 bgSelected=null;
 bgMoveTargets=[];
 bgShowGame(bgState);
 setStatus({ru:'Нажми на шашку',uk:'Натисни на шашку',en:'Tap a checker to move'}[lang],'battle');
 }
 };
}

function bgRenderDice(st){
 const cont=$('bgActions');
 const dice=st.dice||[];
 if(!dice.length){
 if(st.my_turn && st.phase==='playing'&& (st.solo || st.opponent_joined)){
 const rollBtn=document.createElement('button');
 rollBtn.className='btn success';
 rollBtn.style.cssText='width:100%;margin:8px 0';
 rollBtn.textContent=t('bgRoll');
 rollBtn.onclick=()=>bgDoRoll();
 cont.appendChild(rollBtn);
 }
 return;
 }
 if(!st.my_turn) return;
 const diceDiv=document.createElement('div');
 diceDiv.className='bg-dice';
 const used=st.used_dice||0;
 for(let i=0;i<dice.length;i++){
 const die=document.createElement('div');
 die.className='bg-die'+(i<used?'used':'');
 die.textContent=dice[i];
 diceDiv.appendChild(die);
 }
 const movePanel=document.createElement('div');
 movePanel.className='bg-move-panel';
 movePanel.appendChild(diceDiv);
 cont.appendChild(movePanel);
 // Animate a fresh toss (only when the dice actually changed) so the tumble
 // plays once on roll, not on every poll re-render.
 const sig = (dice||[]).join(',');
 if(sig && sig !== _bgLastDiceSig){
 diceDiv.querySelectorAll('.bg-die:not(.used)').forEach(d => {
 d.classList.add('rolling');
 setTimeout(() => d.classList.remove('rolling'), 900);
 });
 }
 _bgLastDiceSig = sig;
 if(st.my_turn && bgSelected===null){
 const moveHint=document.createElement('div');
 moveHint.className='bg-info';
 const noMoves = !st.legal_moves || !st.legal_moves.length;
 if(noMoves){
 moveHint.textContent={ru:'Нет доступных ходов',uk:'Немає доступних ходів',en:'No moves available'}[lang];
 const passBtn=document.createElement('button');
 passBtn.className='btn outline';
 passBtn.textContent=''+{ru:'Пропустить',uk:'Пропустити',en:'Pass'}[lang];
 passBtn.onclick=()=>bgPassTurn();
 movePanel.appendChild(passBtn);
 } else {
 moveHint.textContent={ru:'Нажми на шашку',uk:'Натисни на шашку',en:'Tap a checker to move'}[lang];
 }
 movePanel.appendChild(moveHint);
 }
}

function bgRenderActions(st){
 const el=$('bgActions');
 el.className='btn-col';
 let html='';
 if(st.phase==='playing'&& !st.solo && !st.opponent_joined){
 setStatus({ru:'Ожидание друга...',uk:'Очікування друга...',en:'Waiting for opponent...'}[lang],'');
 }else if(st.my_turn && st.phase==='playing'){
 setStatus(t('bgYourTurn'),'battle');
 const inviteBtn=st.solo||st.opponent_joined?'':`<button class="btn primary" onclick="shareBgGame()"> ${t('inviteFriend')}</button>`;
 if(inviteBtn) html+=`<div class="btn-row">${inviteBtn}</div>`;
 }else if(st.phase==='playing'){
 setStatus(t('bgOppTurn'),'');
 }
 if(!st.solo && st.phase==='playing'){
 html+=`<div class="btn-row" style="margin-top:8px">
 <button class="btn outline" onclick="sendOpponentMessage('backgammon',bgCode,bgState)">${t('message')}</button>
 <button class="btn outline" onclick="leaveBgGame()">${t('minimize')}</button>
 </div>
 <button class="btn outline" onclick="bgSurrender()">${t('surrender')}</button>`;
 }else if(st.phase==='playing'){
 html+=`<div class="btn-row" style="margin-top:8px">
 <button class="btn outline" onclick="bgSurrender()">${t('quit')}</button>
 <button class="btn outline" onclick="leaveBgGame()" title="${t('gameSaved')}">${t('minimize')}</button>
 </div>`;
 }
 el.insertAdjacentHTML('beforeend', html);
}

async function bgDoRoll(){
 sfxRoll();
 const res=await api('/api/bg_roll',{uid:getUid(),code:bgCode});
 if(res===null){ showRetry(t('error'), () => bgDoRoll()); return; }
 if(!res.ok){setStatus(t('error'));return}
 bgShowGame(res.state);
}

async function bgSelectSource(idx){
 if(bgSelected===idx){
 bgSelected=null;
 bgMoveTargets=[];
 bgShowGame(bgState);
 setStatus({ru:'Нажми на шашку',uk:'Натисни на шашку',en:'Tap a checker to move'}[lang],'battle');
 return;
 }
 bgSelected=idx;
 bgMoveTargets=[];
 if(bgState && bgState.legal_moves){
 for(const seq of bgState.legal_moves){
 for(const m of seq){
 if(m[0]===idx && !bgMoveTargets.includes(m[1])) bgMoveTargets.push(m[1]);
 }
 }
 }
 // Re-render with visual feedback, preserving the current selection
 bgShowGame(bgState, true);
 setStatus(''+(bgMoveTargets.length ? {ru:'Выбери пункт назначения',uk:'Обери пункт призначення',en:'Choose destination'}[lang] : {ru:'Нет ходов этой шашкой',uk:'Немає ходів цією шашкою',en:'No moves for this checker'}[lang]),'battle');
}

async function bgDoMove(from,to){
 bgSelected=null;
 const res=await api('/api/bg_move',{uid:getUid(),code:bgCode,from,to:to>=0?to:null});
 if(res===null){ showRetry(t('error'), () => bgDoMove(from,to)); return; }
 if(!res.ok){setStatus(t('error'));return}
 sfxHit();
 // Render your own move immediately -- the AI's turn (roll + all die moves)
 // is now a separate follow-up step (see bgRunBotTurn), triggered right
 // after this paints, instead of being computed synchronously here.
 bgShowGame(res.state);
 if(res.needs_bot_turn) await bgRunBotTurn();
}

async function bgRunBotTurn(){
 if(!bgCode) return;
 const myCode = bgCode;
 try {
 await _aiDelay(250);
 const res = await api('/api/bg_bot_turn', {uid:getUid(), code:bgCode});
 if(!res || !res.ok) return;
 if(!bgCode) return;
 if(bgCode !== myCode) return;
 bgShowGame(res.state);
 } finally {
 hideAiThinking();
 }
}

async function bgPassTurn(){
 const res=await api('/api/bg_move',{uid:getUid(),code:bgCode,from:-1,to:-1});
 if(res===null){ showRetry(t('error'), () => bgPassTurn()); return; }
 if(!res.ok){setStatus(t('error'));return}
 bgSelected=null;
 bgShowGame(res.state);
 if(res.needs_bot_turn) await bgRunBotTurn();
}

function leaveBgGame(){
 stopGamePoll('backgammon');
 _bgBotOpening=false;
 bgCode=null; bgState=null;
 $('bgArea').style.display='none';
 showMainMenu();
}

function shareBgGame(){
 if(!bgCode)return;
 shareGameLink(bgCode);
}

async function bgSurrender(){
 const msg = {ru:'Сдаться? Игра будет завершена.',uk:'Здатися? Гра буде завершена.',en:'Surrender? The game will end.'}[lang];
 confirmDialog(t('surrender')||'Surrender?', msg, () => {
 stopGamePoll('backgammon');
 const code = bgCode;
 bgCode=null;bgState=null;
 $('bgArea').style.display='none';
 localStorage.removeItem('bg_game');
 api('/api/bg_surrender',{uid:getUid(),code}).then(()=>showMainMenu());
 });
}

function resumeBg(code){
 currentGameType=null; setHelpVisible(false); setStripLockVisible(false);
 currentScreen='backgammon';
 try{window.Telegram?.WebApp?.BackButton?.show();}catch(e){}
 bgCode=code;
 _lastBGSig=null;
 localStorage.setItem('bg_game',code);
 $('actions').innerHTML='';
 bgRefreshState();
 startGamePoll('backgammon', bgCode, bgRefreshState);
}
