/* Durak (throw-in) – UI module. Depends on common.js helpers/globals. */
let dkCode = null, dkState = null, dkSelectedAttack = null, _lastDkSig = null;
let dkSeq = 0, dkBotRunning = false, dkPendingResult = null;
const _dkRenderCache = new Map();

function dkSetHtml(id, html){
 const el=$(id);
 const signature=String(dkCode||'')+'\0'+html;
 if(_dkRenderCache.get(id)!==signature){el.innerHTML=html;_dkRenderCache.set(id,signature);}
}

const DK_SUIT_SYMBOL = {S:'♠', H:'♥', D:'♦', C:'♣'};
const DK_RANK_LABEL = {11:'J', 12:'Q', 13:'K', 14:'A'};

function dkRank(card){ return DK_RANK_LABEL[card.rank] || String(card.rank); }
function dkSuit(card){ return DK_SUIT_SYMBOL[card.suit] || card.suit; }
function dkCardHtml(card, small){
 const cls = (['H','D'].indexOf(card.suit) >= 0 ? 'red' : 'black') + (small ? ' small' : '');
 return `<span class="dk-card ${cls}" role="img" aria-label="${dkRank(card)}${dkSuit(card)}"><span class="dk-rank-chip">${dkRank(card)}</span><span class="dk-suit">${dkSuit(card)}</span></span>`;
}
function dkValid(code, seq){ return code===dkCode && seq===dkSeq; }

function showDurak(){
 dkSeq++; dkPendingResult=null;
 hideAllGameAreas();
 document.querySelectorAll('.overlay').forEach(o=>o.remove());
 currentGameType='durak'; setHelpVisible(true);
 currentScreen='durak';
 try{ window.Telegram?.WebApp?.BackButton?.show(); }catch(e){}
 document.title=t('durak');
 $('gameInfo').textContent='';
 setStatus('');
 $('actions').className='btn-row stack';
 const saved=localStorage.getItem('dk_game');
 const resumeHtml = saved ? `<div class="active-game-row" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" onclick="resumeDk('${saved}')"><div class="info"><span class="label">🃏</span><span class="code">${saved}</span></div><span class="badge playing"> ${t('durakContinue')}</span></div>` : '';
 $('actions').innerHTML = `
 ${resumeHtml}
 <div class="game-card" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" aria-label="${t('durakNewSolo')}" onclick="dkStartSolo()">
 <img src="/static/mode-bot.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="card-name">${t('durakNewSolo')}</div>
 </div>
 <div class="game-card" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" aria-label="${t('durakNewMulti')}" onclick="dkNewMulti()">
 <img src="/static/mode-friend.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="card-name">${t('durakNewMulti')}</div>
 </div>
 <button class="btn outline quit-btn" onclick="showMainMenu()">${t('quit')}</button>
 `;
}

async function dkStartSolo(){
 dkSeq++; dkPendingResult=null;
 const seq=dkSeq;
 currentGameType='durak'; setHelpVisible(false); currentScreen='durak';
 try{ window.Telegram?.WebApp?.BackButton?.show(); }catch(e){}
 const res=await api('/api/durak_new_solo',{difficulty:getDifficulty()});
 if(seq!==dkSeq) return;
 if(res===null){ showRetry(t('error'), ()=>dkStartSolo()); return; }
 if(!res||!res.ok){ setStatus(t('error')); return; }
 dkCode=res.code; dkSelectedAttack=null; _lastDkSig=null;
 res.state.needs_bot_turn = !!res.needs_bot_turn;
 localStorage.setItem('dk_game', dkCode);
 dkShowGame(res.state);
 if(res.needs_bot_turn) dkRunBot();
}

async function dkNewMulti(){
 dkSeq++; dkPendingResult=null;
 const seq=dkSeq;
 currentGameType='durak'; setHelpVisible(false); currentScreen='durak';
 const res=await api('/api/durak_new_multi',{});
 if(seq!==dkSeq) return;
 if(res===null){ showRetry(t('error'), ()=>dkNewMulti()); return; }
 if(!res||!res.ok){ setStatus(t('error')); return; }
 dkCode=res.code; dkSelectedAttack=null; _lastDkSig=null;
 localStorage.setItem('dk_game', dkCode);
 dkShowGame(res.state);
 setStatus(t('durakCodeHint')+': '+dkCode, '');
}

async function resumeDk(code){
 if(!code) return;
 dkSeq++; dkPendingResult=null;
 const seq=dkSeq;
 dkCode=code; dkSelectedAttack=null; _lastDkSig=null;
 const res=await api('/api/durak_state',{code});
 if(seq!==dkSeq || code!==dkCode) return;
 if(res===null){ showRetry(t('error'), ()=>resumeDk(code)); return; }
 if(!res||!res.ok){
 if(res && res.error==='not_found'){
 localStorage.removeItem('dk_game');
 setStatus(t('joinError'));
 showDurak();
 } else {
 showRetry(t('error'), ()=>resumeDk(code));
 }
 return;
 }
 localStorage.setItem('dk_game', dkCode);
 dkShowGame(res.state);
 if(res.state.needs_bot_turn) dkRunBot();
}

function dkShowGame(st){
 if(!st) return;
 dkState=st;
 hideAllGameAreas();
 $('actions').innerHTML='';
 $('dkArea').style.display='';
 $('dkArea').insertBefore($('dkTable'),$('dkHint'));
 $('dkArea').classList.add('dk-wide-flat-table');
 currentGameType='durak'; currentScreen='durak';
 try{ window.Telegram?.WebApp?.BackButton?.show(); }catch(e){}
 if(Array.isArray(st.messages) && st.messages.length) showIncomingMessages(st.messages);
 dkRender(st);
 if(st.phase==='finished') dkFinish(st);
 else startGamePoll('durak', dkCode, dkRefreshState);
}

function dkFinish(st){
 stopGamePoll('durak');
 dkState=st;
 dkPendingResult={state:st, code:dkCode, seq:dkSeq};
 dkMaybeShowResult();
}

function dkMaybeShowResult(){
 const pending=dkPendingResult;
 if(!pending) return;
 if(!dkValid(pending.code,pending.seq)){
 dkPendingResult=null;
 return;
 }
 if(document.querySelector('.overlay')){
 setTimeout(dkMaybeShowResult, 300);
 return;
 }
 dkPendingResult=null;
 dkShowResult(pending.state);
 if(pending.code===dkCode && localStorage.getItem('dk_game')===pending.code) localStorage.removeItem('dk_game');
}

async function dkRefreshState(){
 if(!dkCode) return;
 const code=dkCode, seq=dkSeq;
 const res=await api('/api/durak_state',{code});
 if(!dkValid(code,seq)) return;
 notePollResult('durak', res!==null);
 if(res===null || (res && !res.ok && res.error!=='not_found')) return;
 if(!res||!res.ok){
 localStorage.removeItem('dk_game');
 stopGamePoll('durak');
 showDurak();
 return;
 }
 const st=res.state;
 // Messages are consumed by the server on this poll; deliver them before
 // deduplication, otherwise an unchanged revision would drop them forever.
 if(Array.isArray(st.messages) && st.messages.length) showIncomingMessages(st.messages);
 if(st.code===code && dkState && st.revision < dkState.revision) return;
 const sig=JSON.stringify([st.phase,st.revision,st.hand,st.table,st.legal_actions,st.winner]);
 if(sig===_lastDkSig) return;
 _lastDkSig=sig;
 dkState=st;
 if(st.phase==='finished'){ dkFinish(st); return; }
 dkRender(st);
 if(st.needs_bot_turn) dkRunBot();
}

function dkRender(st){
 const role = st.role==='attacker' ? t('durakRoleAttack') : t('durakRoleDefend');
 const mine = st.phase==='waiting' ? t('durakWaiting') :
   (st.my_turn ? t('durakYourTurn') : t('durakOpponentTurn'));
 dkSetHtml('dkInfo', `<span class="dk-top-title"><b>${t('durak')}</b> · ${st.code}</span><span class="dk-phase-chip">${st.phase==='waiting'?mine:role+' · '+mine}</span>`);
 const opponentLabel={ru:'Соперник',uk:'Суперник',en:'Opponent'}[lang]||'Opponent';
 const opponentCount=Math.max(0,Number(st.opponent_count)||0);
 const backs=Array.from({length:Math.min(opponentCount,6)},()=>'<span class="dk-opponent-back" aria-hidden="true"></span>').join('');
 const trump=st.trump_card?dkSuit(st.trump_card):'—';
 dkSetHtml('dkStats', `<div class="dk-opponent-count"><span>${opponentLabel}: <b>${opponentCount} ${t('durakCardsLeft')}</b></span><span> · ${t('durakDeck')}: <b>${Math.max(0,Number(st.deck_count)||0)}</b></span><span> · ${t('durakTrump')} ${trump}</span></div><div class="dk-opponent-backs" aria-hidden="true">${backs}</div>`);
 let hint='';
 if(st.phase==='waiting') hint=t('durakCodeHint');
 else if(st.phase==='finished') hint='';
 else if(st.role==='attacker' && st.phase==='attack') hint=t('durakHintAttack');
 else if(st.role==='attacker' && st.phase==='throw') hint=t('durakHintThrow');
 else if(st.role==='defender' && st.phase==='defend') hint=t('durakHintDefend');
 else if(st.role==='defender' && st.phase==='throw') hint=t('durakHintWait');
 const handLabel={ru:'В руке',uk:'У руці',en:'In hand'}[lang]||'In hand';
 dkSetHtml('dkHint', `<span class="dk-hand-count">${handLabel} · ${st.hand.length}</span><span class="dk-hint-text">${hint}</span>`);
 if(!st.table.length){
 dkSetHtml('dkTable', `<span style="color:var(--text-hint);font-size:13px">${t('durakTable')}: —</span>`);
 } else {
 dkSetHtml('dkTable', st.table.map((pair,i)=>{
 const selected = dkSelectedAttack===pair.id;
 const attack = pair.defense
   ? dkCardHtml(pair.attack)
   : `<button type="button" class="dk-attack${selected?' selected':''}" data-id="${pair.id}" aria-pressed="${selected}" aria-label="${t('durakAttack')} ${i+1}">${dkCardHtml(pair.attack)}</button>`;
 const defense = pair.defense ? dkCardHtml(pair.defense) : '<span class="dk-card-slot" aria-hidden="true"></span>';
 return `<span class="dk-pair">${attack}<span class="dk-pair-marker" aria-hidden="true">→</span>${defense}</span>`;
 }).join(''));
 }
 const legalIds=new Set((st.legal_actions||[]).map(a=>a.card_id).filter(v=>v!=null));
 const handActive=legalIds.size>0;
 const hand=$('dkHand');
 if(hand.dataset.dkDelegated!=='1'){
 hand.dataset.dkDelegated='1';
 hand.addEventListener('click', e=>{
 const btn=e.target.closest('button[data-id]');
 if(btn && hand.contains(btn)) dkPlayCard(Number(btn.dataset.id));
 });
 }
 const table=$('dkTable');
 if(table.dataset.dkDelegated!=='1'){
 table.dataset.dkDelegated='1';
 table.addEventListener('click', e=>{
 const el=e.target.closest('.dk-attack[data-id]');
 if(el && table.contains(el)){
 dkSelectedAttack=Number(el.dataset.id);
 dkRender(dkState);
 }
 });
 }
 dkSetHtml('dkHand', st.hand.length
   ? st.hand.map(c=>`<button type="button" class="dk-card ${['H','D'].indexOf(c.suit)>=0?'red':'black'} ${legalIds.has(c.id)?'legal':(handActive?'idle':'')}" data-id="${c.id}" aria-label="${dkRank(c)}${dkSuit(c)}${legalIds.has(c.id)?', '+t('durakCardAvailable'):''}" ${legalIds.has(c.id)?'':'disabled'}><span class="dk-rank-chip">${dkRank(c)}</span><span class="dk-suit">${dkSuit(c)}</span></button>`).join('')
   : `<span style="color:var(--text-hint);font-size:13px">—</span>`);
 const acts=[];
 for(const a of st.legal_actions){
 if(a.action==='take') acts.push(`<button class="btn outline" onclick="dkAct('take')">${t('durakTake')}</button>`);
 if(a.action==='end_attack') acts.push(`<button class="btn primary" onclick="dkAct('end_attack')">${t('durakEnd')}</button>`);
 }
 let info = '';
 if(st.phase==='waiting'){
 info = `<span style="color:var(--text-hint);font-size:13px">${t('durakCode')}: ${st.code}</span>`;
 acts.push(`<button class="btn primary" onclick="shareGameLink(dkCode)">${t('durakInvite')}</button>`);
 }
 acts.push(`<button class="btn outline" onclick="dkMinimize()">${t('quit')}</button>`);
 if(st.phase!=='waiting' && st.phase!=='finished'){
 acts.push(`<button class="btn outline" onclick="dkSurrender()">${t('surrender')}</button>`);
 }
 dkSetHtml('dkActions', info + acts.join(''));
}

function dkAfter(res, code, seq){
 if(!dkValid(code,seq)) return;
 if(res===null){ showRetry(t('error'), ()=>dkRefreshState()); return; }
 if(!res || !res.ok){
 if(res && res.error==='stale_revision'){
 setStatus(t('dkStale'));
 _lastDkSig=null;
 dkRefreshState();
 } else {
 setStatus(apiErrorMessage(res && res.error));
 }
 return;
 }
 if(res.state && res.state.code===code && dkState && res.state.revision < dkState.revision) return;
 _lastDkSig=null;
 res.state.needs_bot_turn = !!res.needs_bot_turn;
 dkCode=code;
 dkShowGame(res.state);
 if(res.needs_bot_turn) dkRunBot();
}

async function dkPlayCard(cardId){
 const st=dkState;
 if(!st || st.phase==='finished') return;
 const code=dkCode, seq=dkSeq, revision=st.revision;
 const legal=st.legal_actions||[];
 const defend=legal.filter(a=>a.action==='defend' && a.card_id===cardId);
 if(defend.length){
 let target=dkSelectedAttack;
 if(!target || !defend.some(a=>a.attack_id===target)) target=defend[0].attack_id;
 const res=await api('/api/durak_defend',{code,attack_id:target,card_id:cardId,revision});
 dkSelectedAttack=null;
 dkAfter(res,code,seq);
 return;
 }
 if(legal.some(a=>a.action==='attack' && a.card_id===cardId)){
 const res=await api('/api/durak_attack',{code,card_id:cardId,revision});
 dkAfter(res,code,seq);
 }
}

async function dkAct(action){
 if(!dkState) return;
 const code=dkCode, seq=dkSeq, revision=dkState.revision;
 const res=await api('/api/durak_'+action,{code,revision});
 dkAfter(res,code,seq);
}

async function dkRunBot(){
 if(!dkState || !dkState.needs_bot_turn || dkBotRunning) return;
 dkBotRunning=true;
 const code=dkCode, seq=dkSeq, revision=dkState.revision;
 try{
 const res=await api('/api/durak_bot_turn',{code,revision});
 if(!dkValid(code,seq)) return;
 if(res===null){ showRetry(t('error'), ()=>dkRunBot()); return; }
 if(!res || !res.ok){
 if(res && res.error==='stale_revision'){ setStatus(t('dkStale')); _lastDkSig=null; dkRefreshState(); }
 else setStatus(apiErrorMessage(res && res.error));
 return;
 }
 if(res.state && res.state.code===code && dkState && res.state.revision < dkState.revision) return;
 _lastDkSig=null;
 res.state.needs_bot_turn = !!res.needs_bot_turn;
 dkShowGame(res.state);
 if(res.needs_bot_turn) setTimeout(()=>dkRunBot(), 220);
 } finally { dkBotRunning=false; }
}

function dkShowResult(st){
 const outcome = st.draw ? 'draw' : (st.winner===st.you ? 'win' : 'lose');
 const title = st.draw ? t('durakDraw') : (outcome==='win' ? t('durakWin') : t('durakLose'));
 showResult('🃏', title, t('durak'), false, 'dkStartSolo()', t('again'), outcome);
}

function dkMinimize(){
 dkSeq++; dkPendingResult=null;
 stopGamePoll('durak');
 dkCode=null; dkState=null; dkSelectedAttack=null; _lastDkSig=null;
 showMainMenu();
}

function dkSurrender(){
 const code=dkCode, seq=dkSeq, revision=dkState && dkState.revision;
 if(!code) return;
 confirmDialog(t('surrender'),{ru:'Сдаться и завершить партию?',uk:'Здатися та завершити партію?',en:'Surrender and end this game?'}[lang],async()=>{
 const res=await api('/api/durak_surrender',{code,revision});
 if(!dkValid(code,seq)) return;
 if(res===null){ showRetry(t('error'), ()=>dkSurrender()); return; }
 if(!res||!res.ok){ setStatus(apiErrorMessage(res && res.error)); return; }
 _lastDkSig=null;
 dkShowGame(res.state);
 });
}

function dkLeave(){ dkMinimize(); }
