// ---- Backgammon ----
let bgCode=null, bgState=null, bgSeenRoll='';
let bgSelected=null, bgMoveTargets=[], bgVariant='short';
let _lastBGSig=null;
let _bgRefreshing=false;
let _bgLastDiceSig='';
let _bgEventCode=null, _bgEventCursor=null, _bgPlaying=false, _bgPendingState=null;
let _bgDieTimers=[];
let _bgBotRunning=false, _bgAutoPassTimer=null, _bgWaitSince=0;
const BG_ROLL_DWELL_MS=1100, BG_LAND_DWELL_MS=700, BG_MIN_TUMBLE_MS=700, BG_MOVE_DWELL_MS=300, BG_FLIGHT_MS=450;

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
 <img src="/static/mode-bot.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="card-name">${t('vsBot')}</div>
 </div>
 ${!savedBg ? `
 <div class="game-card" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" aria-label="${t('vsFriend')}" onclick="bgNewMulti()" style="margin-bottom:8px">
 <img src="/static/mode-friend.svg?v=${ASSET_V}" class="card-icon" alt="">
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
 if(st.messages && st.messages.length){ showIncomingMessages(st.messages); st.messages=[]; }
 if(st.voice && st.voice.length){ showIncomingVoice(st.voice); st.voice=[]; }
 const sig = JSON.stringify([st.phase, st.board, st.bar, st.off, st.turn, st.my_color, st.my_turn, st.solo, st.opponent_joined, st.winner, st.last_move, st.last_roll, st.last_roller, st.dice, st.used_dice, st.legal_moves, st.visual_seq, st.rematch, st.my_roll, st.opp_roll]);
 if(sig===_lastBGSig) return;
 _lastBGSig = sig;
 bgShowGame(res.state);
 }finally{
 _bgRefreshing=false;
 }
}

async function bgUndoMove(){
 const res=await api('/api/bg_undo_move',{uid:getUid(),code:bgCode});
 if(res===null){ showRetry(t('error'), ()=>bgUndoMove()); return; }
 if(!res||!res.ok){ setStatus(apiErrorMessage(res && res.error)); return; }
 _lastBGSig=null;
 bgShowGame(res.state);
}

async function bgShowGame(st, keepSelection=false){
 if(!st || !bgCode || st.code !== bgCode) return;
 if(_bgPlaying){_bgPendingState=st;return;}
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
 if(_bgEventCode!==bgCode){_bgEventCode=bgCode;_bgEventCursor=null;}
 const events=st.visual_events||[];
 if(_bgEventCursor===null){
  _bgEventCursor=events.length?events[events.length-1].id:0;
 }else{
  const unseen=events.filter(e=>e.id>_bgEventCursor);
  if(unseen.length)_bgEventCursor=unseen[unseen.length-1].id;
  // Polling can accumulate a complete turn while the client was backgrounded.
  // Replay only the most recent six events (roll + four moves on doubles) so stale history cannot block
  // the current board; pauses let the player follow each opponent move.
  const opponentEvents=unseen.filter(e=>e.actor!==st.my_color).slice(-6);
  if(opponentEvents.length){
   _bgPlaying=true;
   const code=bgCode;
   try{
    for(const event of opponentEvents){
     if(bgCode!==code) break;
     // The bot's dice were already tumbling while the server thought: let them
     // tumble a little longer, then land on the result without a second spin.
     let fromWait=false;
     if(event.kind==='roll' && _bgWaitSince){
      fromWait=true;
      const left=BG_MIN_TUMBLE_MS-(performance.now()-_bgWaitSince);
      _bgWaitSince=0;
      if(left>0) await _aiDelay(left);
      if(bgCode!==code) break;
     }
     // Measure where the checker is now, redraw, then fly a copy to its new point.
     const flight=(event.kind==='move' && event.move)?bgPrepareFlight(event.move[0],event.actor):null;
     const view={...st,board:event.board,bar:event.bar,off:event.off,head_black:event.head_black,
      my_turn:false,legal_moves:[],last_move:event.move?[event.move]:[],last_roller:event.actor,_displayDice:event.dice,
      _animateDice:event.kind==='roll' && !fromWait};
     bgRenderBoard(view);
     if(event.kind==='roll') _bgLastDiceSig=(event.dice||[]).slice().sort((a,b)=>a-b).join(',');
     $('bgActions').innerHTML='';
     setStatus({ru:'Ход соперника…',uk:'Хід суперника…',en:'Opponent’s turn…'}[lang],'');
     if(event.kind==='roll'){ try{sfxRoll();}catch(e){} }
     if(flight) await bgRunFlight(flight,event.move[1]);
     if(event.kind==='move'){ try{tone(620,0.07,'square',0.09);}catch(e){} }
     // Keep the roll and each move on screen long enough to follow them.
     await _aiDelay(event.kind==='roll'?(fromWait?BG_LAND_DWELL_MS:BG_ROLL_DWELL_MS):BG_MOVE_DWELL_MS);
    }
   }finally{_bgPlaying=false;}
   if(bgCode!==code){const next=_bgPendingState;_bgPendingState=null;if(next && next.code===bgCode) bgShowGame(next);return;}
   const next=_bgPendingState||st; _bgPendingState=null;
   return bgShowGame(next);
  }
 }
 if(st.phase==='playing'&& st.solo && !st.my_turn && !_bgBotOpening){
 _bgBotOpening = true;
 try{
 // Draw the player's own move at once and show the bot's dice tumbling
 // while the server picks its moves, instead of freezing the old board.
 _bgWaitSince=performance.now();
 bgRenderBoard({...st,my_turn:false,legal_moves:[],_botWait:true});
 $('bgActions').innerHTML='';
 setStatus(''+{ru:'ХОД СОПЕРНИКА...',uk:'ХІД СУПЕРНИКА...',en:"OPPONENT'S TURN..."}[lang],'');
 await bgRunBotTurn();
 }finally{
 _bgBotOpening = false;
 }
 return;
 }

 closeFirstRollPopup();
 if(bgMustEnterFromBar(st)) bgSelectBarEntry(st);
 bgRenderBoard(st);
 if(st.phase==='finished'){
 if(!st.solo && st.rematch && st.rematch.me){
 // Rematch requested: keep polling until the friend agrees.
 setStatus(t('rematchWait'),'battle');
 const wait=$('bgActions');
 wait.className='btn-col';
 wait.innerHTML=`<button class="btn outline" onclick="leaveBgGame()">${t('close')}</button>`;
 return;
 }
 stopGamePoll('backgammon');
 localStorage.removeItem('bg_game');
 const won = st.winner === st.you;
 const icon=won?'':'';
 const title=won?t('bgWin'):t('bgLose');
 const winKey={gammon:'bgGammon',backgammon:'bgBackgammon',mars:'bgMars'}[st.win_type];
 const desc=(won&&winKey)?t(winKey):t('backgammon');
 showResult(icon,title,desc,false,'bgRematch()',t('bgPlayAgain'),won?'win':'lose');
 const el=$('bgActions');
 el.className='btn-col';
 el.innerHTML=`
 <button class="btn success" onclick="bgRematch()">${t('bgPlayAgain')}</button>
 <button class="btn outline" onclick="showBackgammon()">${t('close')}</button>
 `;
 return;
 }
 bgRenderDice(st);
 bgRenderActions(st);
}


// ---- Checker flight: a copy of the moved checker glides from old to new point ----
function bgReducedMotion(){return !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);}

// Outermost checker of a colour on a point: first in a bottom stack, last in a top stack.
function bgOuterChecker(point,cls){
 const list=[...point.querySelectorAll('.bg-checker.'+cls)];
 if(!list.length) return null;
 return point.classList.contains('top')?list[list.length-1]:list[0];
}

// Call BEFORE redrawing: remember the centre of the checker that is about to move.
function bgPrepareFlight(src,color){
 if(bgReducedMotion()) return null;
 const cont=$('bgBoard'); const cls=BG_CHECKER_COLORS[color];
 if(!cont || !cls) return null;
 let el=null;
 if(src>=0){const pt=cont.querySelector('[data-bg-point="'+src+'"]'); if(pt) el=bgOuterChecker(pt,cls);}
 else el=cont.querySelector('.bg-bar-chip.'+cls);
 if(!el) return null;
 const r=el.getBoundingClientRect();
 if(!r.width) return null;
 return {cx:r.left+r.width/2,cy:r.top+r.height/2,cls};
}

// Call AFTER redrawing: hide the arrived checker and fly a copy to it (transform only).
async function bgRunFlight(fl,dst){
 if(!fl || dst<0) return;
 const cont=$('bgBoard'); if(!cont) return;
 const pt=cont.querySelector('[data-bg-point="'+dst+'"]'); if(!pt) return;
 const target=bgOuterChecker(pt,fl.cls); if(!target) return;
 const tr=target.getBoundingClientRect(); if(!tr.width) return;
 const clone=document.createElement('div');
 clone.className='bg-checker '+fl.cls;
 Object.assign(clone.style,{position:'fixed',left:(fl.cx-tr.width/2)+'px',top:(fl.cy-tr.height/2)+'px',
  width:tr.width+'px',height:tr.height+'px',margin:'0',zIndex:'60',pointerEvents:'none',transition:'none'});
 target.style.visibility='hidden';
 document.body.appendChild(clone);
 try{
  const dx=tr.left+tr.width/2-fl.cx, dy=tr.top+tr.height/2-fl.cy;
  await clone.animate([{transform:'translate(0,0)'},{transform:'translate('+dx+'px,'+dy+'px)'}],
   {duration:BG_FLIGHT_MS,easing:'ease-in-out',fill:'forwards'}).finished;
 }catch(e){}
 finally{clone.remove(); target.style.visibility='';}
}

// ---- Board rendering ----
// The board skeleton (24 points, bar column, bar summary) is built once per
// orientation. Every later render only touches what changed: a point whose
// checker counts changed, the bar summary when dice/bar/undo changed. Idle
// renders and selection changes do not rebuild DOM or restart CSS animations.
let _bgView=null; // state the board was last drawn from; click handlers read it live
const BG_MAX_VIS=5;

function bgMakeStack(count,color,idx,aiMove){
 const stack=document.createElement('div');
 stack.className='bg-stack';
 const vis=Math.min(count, BG_MAX_VIS);
 for(let j=0;j<vis;j++){
  const ch=document.createElement('div');
  ch.className='bg-checker '+BG_CHECKER_COLORS[color];
  ch.setAttribute('role','img');
  ch.setAttribute('aria-label', color===1?t('bgWhiteChecker'):t('bgBlackChecker'));
  if(bgSelected===idx){ ch.classList.add('bg-selected'); }
  if(aiMove){ ch.classList.add('ai-move'); }
  stack.appendChild(ch);
 }
 if(count>BG_MAX_VIS){
  const pill=document.createElement('div');
  pill.className='bg-count '+BG_CHECKER_COLORS[color];
  pill.textContent='+'+(count-BG_MAX_VIS);
  stack.appendChild(pill);
 }
 return stack;
}

function bgBuildBoardSkeleton(cont,flip){
 const wrap=document.createElement('div');
 wrap.className='bg-board-h';
 const points={};
 const renderRow=(start,end)=>{
  const row=document.createElement('div');
  row.className='bg-row';
  const isTop=start>=12;
  let col=0;
  for(let i=start;i!==end;i+=end>start?1:-1){
   const idx=flip?23-i:i;
   const pt=document.createElement('div');
   // Alternate the two classic triangle colours, offset between the top and
   // bottom rows so the points interlock in a zig-zag like a real board.
   const dark=((col+(isTop?0:1))%2)===1;
   pt.className='bg-point'+(isTop?' top':'')+(dark?' alt':'');
   pt.dataset.bgPoint=String(idx);
   const inner=document.createElement('div');
   inner.className='bg-point-inner';
   pt.appendChild(inner);
   // Handlers read the live view, so they never go stale between renders.
   pt.onclick=(e)=>{
    const v=_bgView;
    if(!v||!v.my_turn)return;
    if(bgSelected===idx){e.stopPropagation();bgSelectSource(idx);return;}
    if(bgSelected!==null && bgMoveTargets.includes(idx)){e.stopPropagation();bgDoMove(bgSelected,idx);return;}
    if(bgSelected===null && v.legal_moves?.some(seq=>seq.some(m=>m[0]===idx))){
     e.stopPropagation();bgSelectSource(idx);
    }
   };
   pt.onkeydown=(e)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();pt.click();}};
   points[idx]={pt,inner,isTop,sig:null};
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
 wrap.appendChild(leftHalf);
 wrap.appendChild(barCol);
 wrap.appendChild(rightHalf);
 const barSummary=document.createElement('div');
 barSummary.className='bg-bar-summary';
 wrap.appendChild(barSummary);
 cont.innerHTML='';
 cont.append(wrap);
 cont.onclick=()=>{
  if(bgSelected!==null){
   if(bgMustEnterFromBar(bgState)) return;
   bgSelected=null;
   bgMoveTargets=[];
   bgUpdateSelectionVisuals(bgState);
   setStatus({ru:'Нажми на шашку',uk:'Натисни на шашку',en:'Tap a checker to move'}[lang],'battle');
  }
 };
 cont._bg={key:String(flip),wrap,points,barSummary,barSig:null};
}

function bgFillBarSummary(barSummary,st,moveMap,displayDice,ghost,animate,wait){
 const bar=st.bar||[0,0];
 const myTurn=st.my_turn;
 for(const timer of _bgDieTimers)clearTimeout(timer);
 _bgDieTimers=[];
 barSummary.replaceChildren();
 const barLabel={ru:'Бар',uk:'Бар',en:'Bar'}[lang] || 'Bar';
 if(st.variant!=='long'){
  for(const [index,color] of [[1,'black'],[0,'white']]){
   if(!bar[index]) continue;
   const item=document.createElement(bar[index]>0 && myTurn && st.my_color===(index===0?1:-1) && moveMap[-1] ? 'button':'span');
   item.className='bg-bar-item'+(bgSelected===-1 && st.my_color===(index===0?1:-1)?' selected':'');
   item.setAttribute('aria-label',barLabel+': '+bar[index]);
   for(let n=0;n<Math.min(bar[index],5);n++){
    const chip=document.createElement('span'); chip.className='bg-bar-chip '+color; item.appendChild(chip);
   }
   if(bar[index]>5){const count=document.createElement('span');count.className='bg-bar-overflow';count.textContent='+'+(bar[index]-5);item.appendChild(count);}
   if(item.tagName==='BUTTON'){
    item.type='button'; item.setAttribute('aria-label',t('bgBarSelect')+' ('+bar[index]+')');
    item.onclick=(e)=>{e.stopPropagation();bgSelectSource(-1);};
   }
   barSummary.append(item);
  }
 }
 if(displayDice.length){
  const diceDiv=document.createElement('div');
  diceDiv.className='bg-dice bg-center-dice';
  const opponentRoll=ghost || wait || (st.last_roller!=null && st.last_roller!==st.my_color);
  for(let i=0;i<displayDice.length;i++){
   const die=document.createElement('span');
   die.className='bg-die pd-dot-die'+(opponentRoll?' opponent-roll':'')+(!st._displayDice && !ghost && !wait && i<(st.used_dice||0)?' used':'')+(animate?' rolling':'')+(wait?' waiting':'');
   die.innerHTML=pdDieInner();
   const faces=die.querySelector('.pd-faces');
   if(faces) faces.style.transform='translateY(-'+((displayDice[i]-1)*100/6)+'%)';
   die.setAttribute('role','img');
   die.setAttribute('aria-label',({ru:'Кость',uk:'Кістка',en:'Die'}[lang]||'Die')+(wait?'':': '+displayDice[i]));
   // Same length as the CSS roll animation (.45s) so faces stop together with the fade-in.
   if(animate)_bgDieTimers.push(setTimeout(()=>die.classList.remove('rolling'),640));
   diceDiv.appendChild(die);
  }
  barSummary.insertBefore(diceDiv,barSummary.children[1]||null);
 }
 if(st.can_undo_move){
  const undo=document.createElement('button');
  undo.className='bg-undo-arrow';
  const depth=st.undo_depth||1;
  undo.textContent=depth>1?'↩'+depth:'↩';
  undo.setAttribute('aria-label',t('bgUndoMove')+(depth>1?' ('+depth+')':''));
  undo.title=t('bgUndoMove');
  undo.onclick=(e)=>{e.stopPropagation();bgUndoMove();};
  barSummary.appendChild(undo);
 }
 const bearOff=document.createElement('button');
 bearOff.className='bg-bear-off';
 bearOff.textContent={ru:'Снять',uk:'Зняти',en:'Bear off'}[lang];
 bearOff.setAttribute('aria-label',t('bgBearOff'));
 bearOff.style.display='none';
 bearOff.onclick=(e)=>{e.stopPropagation();bgDoMove(bgSelected,-1);};
 barSummary.appendChild(bearOff);
}

function bgRenderBoard(st){
 const cont=$('bgBoard');
 const board=st.board;
 const bar=st.bar||[0,0];
 const flip = st.variant === 'long'? false : (st.my_color === -1);
 const myTurn = st.my_turn;
 _bgView=st;

 if(!cont._bg || cont._bg.key!==String(flip) || cont.firstChild!==cont._bg.wrap) bgBuildBoardSkeleton(cont,flip);
 const ui=cont._bg;

 // Cells the AI (solo) just moved from / to, so they can be flashed.
 // The opponent's last move stays marked until the player makes a move of their own.
 const aiCells = new Set(), fromCells = new Set();
 const showTrail = st.last_roller!==st.my_color || (st.my_turn && !(st.used_dice||0));
 if(st.last_move && showTrail){
  for(const lm of st.last_move){
   if(lm[0] >= 0){ aiCells.add(lm[0]); fromCells.add(lm[0]); }
   if(lm[1] >= 0) aiCells.add(lm[1]);
  }
 }

 // Legal moves lookup: from -> Set<to>
 const moveMap = {};
 if(myTurn && st.legal_moves){
  for(const seq of st.legal_moves){
   for(const m of seq){
    const f=m[0], to=m[1];
    if(!moveMap[f]) moveMap[f]=new Set();
    moveMap[f].add(to);
   }
  }
 }

 // Points: rebuild only those whose content changed.
 for(const key in ui.points){
  const idx=Number(key);
  const ref=ui.points[key];
  const whiteCount = board[idx] > 0 ? board[idx] : 0;
  const blackCount = (st.variant === 'long'&& st.board_version !== 2 && idx === 23)
   ? (st.head_black || 0)
   : (board[idx] < 0 ? -board[idx] : 0);
  const ai=aiCells.has(idx);
  ref.pt.classList.toggle('bg-last-from',fromCells.has(idx));
  const sig=whiteCount+'|'+blackCount+'|'+(ai?1:0)+'|'+lang;
  if(ref.sig===sig) continue;
  ref.sig=sig;
  const inner=ref.inner;
  inner.replaceChildren();
  const twoColors=whiteCount>0 && blackCount>0;
  inner.className='bg-point-inner'+(twoColors?' bg-point-split'+(ref.isTop?' top':''):'');
  if(twoColors){
   // Long narde head: both colours share the point — show two columns.
   inner.appendChild(bgMakeStack(whiteCount, 1, idx, ai));
   inner.appendChild(bgMakeStack(blackCount, -1, idx, ai));
  } else if(whiteCount>0){
   inner.appendChild(bgMakeStack(whiteCount, 1, idx, ai));
  } else if(blackCount>0){
   inner.appendChild(bgMakeStack(blackCount, -1, idx, ai));
  }
 }

 // Dice. After the opponent's turn ends the server keeps their last roll
 // (last_roll/last_roller); show it, unanimated, until the player rolls.
 let displayDice=st._displayDice||st.dice||[];
 let ghost=false, wait=false;
 if(st._botWait){displayDice=[1,1];wait=true;}
 else if(!displayDice.length && !st._displayDice && st.phase==='playing' && Array.isArray(st.last_roll) && st.last_roll.length
    && st.last_roller!=null && st.last_roller!==st.my_color){
  displayDice=st.last_roll;
  ghost=true;
 }
 let animate=false;
 if(wait){
  // Placeholder dice: faces tumble, no number is shown, signature untouched.
 }else if(displayDice.length){
  // Dice order changes when dice are consumed; a sorted signature keeps the
  // animation tied to a new roll, not to using an already rolled die.
  const signature=displayDice.slice().sort((a,b)=>a-b).join(',');
  animate=!ghost && (!!st._animateDice || (!st._displayDice && signature!==_bgLastDiceSig));
  if(!st._displayDice) _bgLastDiceSig=ghost?'':signature;
 }else if(!st._displayDice){_bgLastDiceSig='';}

 // Bar summary: bar chips, dice, undo, bear-off. Rebuilt only when it changed
 // (or when a new roll must play its animation).
 const barSig=JSON.stringify([bar,displayDice,ghost,wait,st.used_dice||0,!!st._displayDice,st.last_roller===st.my_color,
  !!st.can_undo_move,st.undo_depth||0,!!myTurn,st.my_color,!!moveMap[-1],st.variant,lang]);
 if(animate || ui.barSig!==barSig){
  ui.barSig=barSig;
  bgFillBarSummary(ui.barSummary,st,moveMap,displayDice,ghost,animate,wait);
 }
 ui.barSummary.classList.toggle('has-checkers',!!(bar[0]||bar[1]));
 bgUpdateSelectionVisuals(st);
}

function bgMustEnterFromBar(st=bgState){
 if(!st || !st.my_turn || st.phase!=='playing') return false;
 const ownBar=(st.bar||[])[st.my_color===1?0:1]||0;
 return ownBar>0 && (st.legal_moves||[]).some(seq=>seq.some(move=>move[0]===-1));
}

function bgSelectBarEntry(st=bgState){
 if(!bgMustEnterFromBar(st)) return false;
 bgSelected=-1;
 bgMoveTargets=[];
 for(const seq of st.legal_moves||[]){
  for(const move of seq){
   if(move[0]===-1 && !bgMoveTargets.includes(move[1])) bgMoveTargets.push(move[1]);
  }
 }
 return bgMoveTargets.length>0;
}

function bgUpdateSelectionVisuals(st=bgState){
 const cont=$('bgBoard');
 if(!cont||!st)return;
 const legal=st.legal_moves||[];
 for(const point of cont.querySelectorAll('.bg-point[data-bg-point]')){
  const idx=Number(point.dataset.bgPoint);
  const source=!!st.my_turn&&bgSelected===null&&legal.some(seq=>seq.some(m=>m[0]===idx));
  const target=!!st.my_turn&&bgSelected!==null&&bgMoveTargets.includes(idx);
  point.classList.toggle('bg-target',target);
  point.style.cursor=(source||target)?'pointer':'';
  for(const checker of point.querySelectorAll('.bg-checker')) checker.classList.toggle('bg-selected',bgSelected===idx);
  if(source||target){
   point.setAttribute('role','button');point.tabIndex=0;
   point.setAttribute('aria-label',source?t('bgPointSelect',idx+1):t('bgPointMove',idx+1));
  }else{
   point.removeAttribute('role');point.removeAttribute('tabindex');point.removeAttribute('aria-label');
  }
 }
 const offCol=cont.querySelector('.bg-off-col');
 const canBearOff=!!st.my_turn&&bgSelected!==null&&bgMoveTargets.includes(-1);
 if(offCol){
  offCol.classList.toggle('bg-target',canBearOff);offCol.style.cursor=canBearOff?'pointer':'';
  if(canBearOff){offCol.setAttribute('role','button');offCol.tabIndex=0;offCol.setAttribute('aria-label',t('bgBearOff'));offCol.onclick=e=>{e.stopPropagation();bgDoMove(bgSelected,-1);};offCol.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();bgDoMove(bgSelected,-1);}};}
  else{offCol.removeAttribute('role');offCol.removeAttribute('tabindex');offCol.removeAttribute('aria-label');offCol.onclick=null;offCol.onkeydown=null;}
 }
 const bearOff=cont.querySelector('.bg-bear-off');
 if(bearOff)bearOff.style.display=canBearOff?'':'none';
 for(const item of cont.querySelectorAll('.bg-bar-item')) item.classList.toggle('selected',bgSelected===-1&&item.tagName==='BUTTON');
}

function bgRenderDice(st){
 if(_bgAutoPassTimer){clearTimeout(_bgAutoPassTimer);_bgAutoPassTimer=null;}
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
 const movePanel=document.createElement('div');
 movePanel.className='bg-move-panel';
 cont.appendChild(movePanel);
 if(st.my_turn && bgSelected===null){
 const moveHint=document.createElement('div');
 moveHint.className='bg-info';
 const noMoves = !st.legal_moves || !st.legal_moves.length;
 if(noMoves){
 moveHint.textContent={ru:'Нет доступных ходов — ход перейдёт сам',uk:'Немає доступних ходів — хід перейде сам',en:'No moves available — turn passes automatically'}[lang];
 // Nothing to decide: show the message briefly, then pass on the player's behalf.
 const passCode=bgCode;
 _bgAutoPassTimer=setTimeout(()=>{_bgAutoPassTimer=null; if(bgCode===passCode && bgState===st && st.my_turn) bgPassTurn();},1600);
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
 if(!st.solo && !st.opponent_joined && (st.phase==='waiting'||st.phase==='playing')){
 setStatus(t('bgWaiting'),'');
 html+=`<div class="btn-row"><button class="btn primary" onclick="shareBgGame()">${t('inviteFriend')}</button><button class="btn outline" onclick="bgCancelWaitingGame()">${t('cancel')}</button></div>`;
 }else if(st.my_turn && st.phase==='playing'){
 setStatus(t('bgYourTurn'),'battle');
 }else if(st.phase==='playing'){
 setStatus(t('bgOppTurn'),'');
 }
 if(!st.solo && st.phase==='playing'){
 html+=`<div class="btn-row" style="margin-top:8px">
 <button class="btn outline" onclick="sendOpponentMessage('backgammon',bgCode,bgState)">${t('message')}</button>
 ${voiceSupported()?voiceButtonHtml("sendOpponentVoice('backgammon',bgCode,bgState)"):''}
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
 if(idx===-1 && bgMustEnterFromBar(bgState)) return;
 bgSelected=null;
 bgMoveTargets=[];
 bgUpdateSelectionVisuals(bgState);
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
 // Keep point/checker nodes stable and only toggle selection state.
 bgUpdateSelectionVisuals(bgState);
 setStatus(''+(bgMoveTargets.length ? {ru:'Выбери пункт назначения',uk:'Обери пункт призначення',en:'Choose destination'}[lang] : {ru:'Нет ходов этой шашкой',uk:'Немає ходів цією шашкою',en:'No moves for this checker'}[lang]),'battle');
}

async function bgDoMove(from,to){
 bgSelected=null;
 const res=await api('/api/bg_move',{uid:getUid(),code:bgCode,from,to:to>=0?to:null});
 if(res===null){ showRetry(t('error'), () => bgDoMove(from,to)); return; }
 if(!res.ok){setStatus(t('error'));return}
 sfxHit();
 const flight=_bgPlaying?null:bgPrepareFlight(from,bgState&&bgState.my_color);
 // Render your own move immediately -- the AI's turn (roll + all die moves)
 // is now a separate follow-up step (see bgRunBotTurn), triggered right
 // after this paints, instead of being computed synchronously here.
 bgShowGame(res.state);
 if(flight) bgRunFlight(flight,to);
 if(res.needs_bot_turn) await bgRunBotTurn();
}

// "Play again": same code, same opponent. Solo restarts at once with the same
// variant and difficulty; with a friend both players must agree.
async function bgRematch(){
 if(!bgCode) return;
 const ov=document.querySelector('.overlay'); if(ov) ov.remove();
 const res=await api('/api/bg_rematch',{uid:getUid(),code:bgCode});
 if(res===null){ showRetry(t('error'), ()=>bgRematch()); return; }
 if(!res.ok){ setStatus(apiErrorMessage(res.error)); return; }
 localStorage.setItem('bg_game',bgCode);
 _rollAckShown[bgCode]=false;
 _lastBGSig=null;
 _bgLastDiceSig='';
 _bgBotOpening=false;
 if(!res.state.solo) startGamePoll('backgammon', bgCode, bgRefreshState);
 bgShowGame(res.state);
}

async function bgRunBotTurn(){
 if(!bgCode) return;
 // bgShowGame and bgDoMove can both ask for the bot turn: run only one request.
 if(_bgBotRunning) return;
 _bgBotRunning = true;
 const myCode = bgCode;
 try {
 const res = await api('/api/bg_bot_turn', {uid:getUid(), code:bgCode});
 if(!res || !res.ok){
  // Any failure (network, rate limit, server error) leaves the bot's turn
  // open, and polling won't retry it because the state did not change.
  _bgWaitSince=0;
  if(bgCode!==myCode) return;
  if(bgState) bgRenderBoard({...bgState,my_turn:false,legal_moves:[]});
  showRetry(t('error'), ()=>bgRunBotTurn());
  return;
 }
 if(!bgCode) return;
 if(bgCode !== myCode) return;
 bgShowGame(res.state);
 } finally {
 _bgBotRunning = false;
 hideAiThinking();
 }
}

async function bgPassTurn(){
 if(_bgAutoPassTimer){clearTimeout(_bgAutoPassTimer);_bgAutoPassTimer=null;}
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

function bgCancelWaitingGame(){
 const code=bgCode;
 if(!code || !bgState || bgState.phase!=='waiting')return;
 const msg={ru:'Отменить игру и закрыть приглашение?',uk:'Скасувати гру та закрити запрошення?',en:'Cancel the game and close the invitation?'}[lang];
 confirmDialog(t('cancel'),msg,()=>bgCancelWaitingGameRequest(code),t('cancel'),t('continue'));
}

async function bgCancelWaitingGameRequest(code){
 stopGamePoll('backgammon');
 const res=await api('/api/bg_surrender',{uid:getUid(),code,cancel_waiting:true});
 if(res===null){showRetry(t('error'),()=>bgCancelWaitingGameRequest(code));return;}
 if(!res.ok && res.error!=='not_found'){setStatus(apiErrorMessage(res.error));startGamePoll('backgammon',code,bgRefreshState);return;}
 if(bgCode!==code)return;
 bgCode=null;bgState=null;
 localStorage.removeItem('bg_game');
 $('bgArea').style.display='none';
 showBackgammon();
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
