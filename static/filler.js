// ---- Filler ----
let flCode=null, flState=null, _flRefreshing=false, _lastFLSig=null;

const FILLER_COLORS=[
 {id:'red',hex:'#e05a52',name:{ru:'Красный',uk:'Червоний',en:'Red'}},
 {id:'green',hex:'#7fbf6a',name:{ru:'Зелёный',uk:'Зелений',en:'Green'}},
 {id:'yellow',hex:'#e8c34a',name:{ru:'Жёлтый',uk:'Жовтий',en:'Yellow'}},
 {id:'blue',hex:'#5aa9e6',name:{ru:'Синий',uk:'Синій',en:'Blue'}},
 {id:'purple',hex:'#9b7bc4',name:{ru:'Фиолетовый',uk:'Фіолетовий',en:'Purple'}},
 {id:'dark',hex:'#333e38',name:{ru:'Тёмный',uk:'Темний',en:'Dark'}},
];

function showFiller(){
 currentGameType='filler'; setHelpVisible(true); setStripLockVisible(false);
 currentScreen='filler-menu'; hideAllGameAreas();
 if($('legend'))$('legend').style.display='none';
 $('header').classList.remove('in-game');
 document.title=t('filler'); $('gameInfo').textContent=''; setStatus('');
 $('actions').className='btn-row stack';
 const saved=localStorage.getItem('fill_game');
 $('actions').innerHTML=`
 ${saved?`<div class="active-game-row" role="button" tabindex="0" onclick="resumeFiller('${saved}')"><div class="info"><span class="label">🟩</span><span class="code">${saved}</span></div><span class="badge playing">${t('continue')}</span></div>`:''}
 <div class="game-card" role="button" tabindex="0" aria-label="${t('vsBot')}" onclick="fillerStartSolo()"><img src="/static/mode-bot.svg?v=${ASSET_V}" class="card-icon" alt=""><div class="card-name">${t('vsBot')}</div></div>
 <div class="game-card" role="button" tabindex="0" aria-label="${t('vsFriend')}" onclick="fillerNewMulti()"><img src="/static/mode-friend.svg?v=${ASSET_V}" class="card-icon" alt=""><div class="card-name">${t('vsFriend')}</div></div>
 <button class="btn outline quit-btn" onclick="showMainMenu()">${t('quit')}</button>`;
}

function fillerOpenState(st){
 if(!st)return;
 flState=st; _lastFLSig=JSON.stringify([lang,st]); currentScreen='filler'; currentGameType='filler'; setHelpVisible(false);
 hideAllGameAreas();
 $('fillerArea').style.display=''; $('header').classList.add('in-game');
 $('header').classList.add('filler-header');
 document.title=t('filler'); $('gameInfo').textContent=flCode||'';
 $('actions').innerHTML='';
 document.getElementById('app')?.classList.add('filler-mode');
 fillerRender(st);
}

async function fillerStartSolo(){
 currentScreen='filler'; currentGameType=null; setHelpVisible(false);
 try{window.Telegram?.WebApp?.BackButton?.show();}catch(e){}
 const res=await api('/api/filler_new_solo',{uid:getUid()});
 if(res===null){showRetry(t('error'),fillerStartSolo);return;}
 if(!res||!res.ok){setStatus(t('error'));return;}
 flCode=res.code; localStorage.setItem('fill_game',flCode);
 fillerOpenState(res.state); startGamePoll('filler',flCode,fillerRefreshState);
}

async function fillerNewMulti(){
 currentScreen='filler'; currentGameType=null; setHelpVisible(false);
 try{window.Telegram?.WebApp?.BackButton?.show();}catch(e){}
 const res=await api('/api/filler_new_multi',{uid:getUid()});
 if(res===null){showRetry(t('error'),fillerNewMulti);return;}
 if(!res||!res.ok){setStatus(t('error'));return;}
 flCode=res.code; localStorage.setItem('fill_game',flCode);
 fillerOpenState(res.state); startGamePoll('filler',flCode,fillerRefreshState);
}

async function fillerRefreshState(){
 if(!flCode||_flRefreshing)return;
 _flRefreshing=true;
 try{
  const res=await api('/api/filler_state',{uid:getUid(),code:flCode});
  notePollResult('filler',res!==null);
  if(!res||!res.ok){if(res&&res.error==='not_found'){stopGamePoll('filler');localStorage.removeItem('fill_game');showMainMenu();}return;}
  // Idle poll: same state as on screen, so skip the 56-cell rebuild.
  if(JSON.stringify([lang,res.state])===_lastFLSig)return;
  fillerOpenState(res.state);
 }finally{_flRefreshing=false;}
}

async function fillerChooseColor(color){
 if(!flCode||!flState?.my_turn||!flState.available_colors?.includes(color))return;
 const buttons=document.querySelectorAll('.filler-chip'); buttons.forEach(b=>b.disabled=true);
 const res=await api('/api/filler_move',{uid:getUid(),code:flCode,color});
 if(res===null){showRetry(t('error'),()=>fillerChooseColor(color));return;}
 if(!res||!res.ok){setStatus(t('error'));fillerRefreshState();return;}
 fillerOpenState(res.state);
}

function fillerRender(st){
 const board=$('fillerBoard'); if(!board)return;
 board.replaceChildren();
 for(let i=0;i<56;i++){
  const cell=document.createElement('div');
  const owner=st.owners[i];
  cell.className='filler-cell'+(owner?' owned':'');
  cell.style.backgroundColor=owner===1?FILLER_COLORS.find(c=>c.id===st.colors.mine).hex:owner===2?FILLER_COLORS.find(c=>c.id===st.colors.opponent).hex:FILLER_COLORS.find(c=>c.id===st.board[i]).hex;
  cell.setAttribute('aria-hidden','true'); board.appendChild(cell);
 }
 $('fillerScoreMe').textContent=String(st.scores.mine).padStart(2,'0');
 $('fillerScoreOpp').textContent=String(st.scores.opponent).padStart(2,'0');
 $('fillerScoreYouLabel').textContent=t('fillerScoreYou');
 $('fillerScoreOppLabel').textContent=t('fillerScoreOpponent');
 const turn=$('fillerTurn');
 if(st.phase==='waiting')turn.textContent=t('fillerWaiting');
 else if(st.phase==='finished')turn.textContent=st.draw?t('fillerDraw'):(st.winner===st.my_player?t('fillerWin'):t('fillerLose'));
 else turn.textContent=st.my_turn?t('fillerYourTurn'):t('fillerOpponentTurn');
 const picker=$('fillerPicker'); picker.replaceChildren();
 for(const color of FILLER_COLORS){
  const chip=document.createElement('button'); chip.type='button'; chip.className='filler-chip';
  chip.style.backgroundColor=color.hex; chip.setAttribute('aria-label',color.name[lang]||color.name.en);
  const blocked=st.phase!=='playing'||!st.my_turn||!st.available_colors.includes(color.id);
  chip.disabled=blocked; chip.title=color.name[lang]||color.name.en;
  if(st.colors.mine===color.id||st.colors.opponent===color.id)chip.classList.add('current-color');
  chip.addEventListener('click',()=>fillerChooseColor(color.id)); picker.appendChild(chip);
 }
 const hint=$('fillerHint');
 hint.textContent=st.phase==='waiting'?t('fillerWaiting'):st.phase==='finished'?'':t('fillerSelect');
 const actions=$('fillerActions'); actions.replaceChildren();
 if(st.phase==='waiting'){
  const code=document.createElement('button');code.className='btn outline';code.textContent=`${t('codeShare').replace('<b>','').replace('</b>','').replace('{}',flCode||'')}`;
  code.onclick=()=>shareGameLink(flCode); actions.appendChild(code);
  const invite=document.createElement('button');invite.className='btn primary';invite.textContent=t('fillerShare');invite.onclick=()=>shareGameLink(flCode);actions.appendChild(invite);
 }else if(st.phase==='finished'){
  const result=document.createElement('div');result.className='filler-result';
  result.textContent=st.draw?t('fillerDraw'):(st.winner===st.my_player?t('fillerWin'):t('fillerLose')); actions.appendChild(result);
  const again=document.createElement('button');again.className='btn primary';again.textContent=t('fillerPlayAgain');again.onclick=()=>st.solo?fillerStartSolo():fillerNewMulti();actions.appendChild(again);
 }else{
  if(st.solo){const bot=document.createElement('span');bot.className='filler-opponent-label';bot.textContent=st.my_turn?t('fillerOpponentTurn'):t('fillerYourTurn');actions.appendChild(bot);}
  const giveup=document.createElement('button');giveup.className='btn outline';giveup.textContent=t('fillerSurrender');giveup.onclick=fillerSurrender;actions.appendChild(giveup);
 }
}

async function fillerSurrender(){
 if(!flCode)return;
 const res=await api('/api/filler_surrender',{uid:getUid(),code:flCode});
 if(res===null){showRetry(t('error'),fillerSurrender);return;}
 if(res&&res.ok&&res.state)fillerOpenState(res.state);
 else if(res&&res.cancelled){localStorage.removeItem('fill_game');showMainMenu();}
}

function resumeFiller(code){
 currentScreen='filler'; currentGameType=null; setHelpVisible(false); setStripLockVisible(false);
 try{window.Telegram?.WebApp?.BackButton?.show();}catch(e){}
 flCode=code; localStorage.setItem('fill_game',code); $('actions').innerHTML='';
 fillerRefreshState(); startGamePoll('filler',flCode,fillerRefreshState);
}
