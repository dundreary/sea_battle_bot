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
function dkEsc(v){ return String(v==null?'':v).replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch])); }
// Card face: rank and suit in the top-left corner, a large suit bottom-right. Shared by the table, the trump and the hand.
function dkFaceHtml(card){
 // U+FE0E keeps the suit a text glyph: iOS would draw ♥ as a colour emoji.
 const r=dkRank(card), s=dkSuit(card)+'\uFE0E';
 return `<span class="dk-corner" aria-hidden="true"><b>${r}</b><i>${s}</i></span>`
  + `<span class="dk-pip" aria-hidden="true">${s}</span>`;
}
function dkCardHtml(card, small){
 const cls = (['H','D'].indexOf(card.suit) >= 0 ? 'red' : 'black') + (small ? ' small' : '');
 return `<span class="dk-card ${cls}" role="img" aria-label="${dkRank(card)}${dkSuit(card)}">${dkFaceHtml(card)}</span>`;
}
function dkValid(code, seq){ return code===dkCode && seq===dkSeq; }

function showDurak(){
 dkSeq++; dkPendingResult=null; _dkWasMyTurn=null;
 hideAllGameAreas();
 document.querySelectorAll('.overlay').forEach(o=>o.remove());
 currentGameType='durak'; setHelpVisible(true);
 currentScreen='durak';
 try{ window.Telegram?.WebApp?.BackButton?.show(); }catch(e){}
 document.title=t('durak');
 $('gameInfo').textContent='';
 setStatus('');
 $('actions').className='btn-row stack';
 const rawSaved=localStorage.getItem('dk_game');
 const saved=/^[A-Za-z0-9_-]{1,32}$/.test(rawSaved||'') ? rawSaved : null;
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
 $('dkArea').classList.add('dk-wide-flat-table');
 currentGameType='durak'; currentScreen='durak';
 try{ window.Telegram?.WebApp?.BackButton?.show(); }catch(e){}
 if(Array.isArray(st.messages) && st.messages.length) showIncomingMessages(st.messages);
 if(Array.isArray(st.voice) && st.voice.length){ showIncomingVoice(st.voice); st.voice=[]; }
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
 if(Array.isArray(st.voice) && st.voice.length){ showIncomingVoice(st.voice); st.voice=[]; }
 if(st.code===code && dkState && st.revision < dkState.revision) return;
 const sig=JSON.stringify([st.phase,st.revision,st.hand,st.table,st.legal_actions,st.winner]);
 if(sig===_lastDkSig) return;
 _lastDkSig=sig;
 dkState=st;
 if(st.phase==='finished'){ dkFinish(st); return; }
 dkRender(st);
 if(st.needs_bot_turn) dkRunBot();
}

// Seen table card ids, to animate only cards that just arrived (event-bound).
let _dkSeenTable = null, _dkSeenCode = null;

function dkSeat(status, statusCls, active){
 return `<div class="dk-seat${active?' active':''}"><span class="dk-status ${statusCls}">${status||'&nbsp;'}</span></div>`;
}

// Haptic tick once, when the turn passes to the player (event-bound, not per redraw).
let _dkWasMyTurn=null;
function dkNotifyTurn(mine){
 if(_dkWasMyTurn===false && mine){
  try{ navigator.vibrate && navigator.vibrate(40); }catch(e){}
  try{ window.Telegram?.WebApp?.HapticFeedback?.impactOccurred('light'); }catch(e){}
 }
 _dkWasMyTurn=mine;
}

function dkRender(st){
 const playing = st.phase!=='waiting' && st.phase!=='finished';
 const meAttacker = st.role==='attacker';
 const take = !!st.take_pending;
 dkSetHtml('dkInfo', '');

 // Opponent: fanned backs, seat label, deck with the trump under it, discard pile.
 const opponentCount=Math.max(0,Number(st.opponent_count)||0);
 const backs='<span class="dk-back" aria-hidden="true"></span>'.repeat(opponentCount);
 const oppName = st.solo ? t('durakBot') : t('durakOpponent');
 let oppStatus='', oppCls='';
 if(st.phase==='waiting'){ oppStatus=t('durakWaiting'); oppCls='wait'; }
 else if(playing && meAttacker && take){ oppStatus=t('durakTakeShort'); oppCls='take'; }
 else if(playing && !meAttacker && take){ oppStatus=t('durakThrowing'); oppCls='turn'; }
 else if(playing && !st.my_turn){ oppStatus=t('durakMoves'); oppCls='turn'; }
 const oppRole = playing ? (meAttacker ? t('durakDefends') : t('durakAttacks')) : '';
 const deckCount=Math.max(0,Number(st.deck_count)||0);
 const trumpSym = st.trump_suit ? (DK_SUIT_SYMBOL[st.trump_suit]||st.trump_suit) : '—';
 const trumpRed = ['H','D'].indexOf(st.trump_suit)>=0;
 let deck='';
 if(deckCount>1) deck+=`<span class="dk-back dk-deck-top" aria-hidden="true"><span class="dk-deck-count">${deckCount}</span></span>`;
 if(st.trump_card) deck+=`<span class="dk-trump-card${trumpRed?' red':''}${deckCount>1?'':' solo'}" role="img" aria-label="${t('durakTrump')} ${dkRank(st.trump_card)}${dkSuit(st.trump_card)}"><b>${dkRank(st.trump_card)}</b><i>${dkSuit(st.trump_card)}\uFE0E</i></span>`;
 if(!deck) deck=`<span class="dk-trump-big ${trumpRed?'red':'black'}" aria-hidden="true">${trumpSym}</span>`;
 const discard=Math.max(0,Number(st.discard_count)||0);
 const deckLabel=`${t('durakDeck')}: ${deckCount}, ${t('durakTrump')} ${trumpSym}`;
 dkSetHtml('dkStats',
  `<div class="dk-opp-hand" style="--n:${Math.max(1,opponentCount-1)}" role="img" aria-label="${oppName}: ${opponentCount} ${t('durakCardsLeft')}">${backs}</div>`
  + `<div class="dk-mid">`
  + `<div class="dk-deck" role="img" aria-label="${deckLabel}">${deck}</div>`
  + dkSeat(oppStatus, oppCls, playing && !st.my_turn)
  + `<button type="button" class="dk-seat dk-discard" onclick="dkShowHistory()" aria-label="${t('durakHistory')}"><span class="dk-role">${t('durakBeaten')}</span><span class="dk-pile${discard?'':' empty'}" aria-hidden="true"></span><span class="dk-role">${discard}</span></button>`
  + `</div>`);

 // Table: attack cards in a grid, the defence card lies across the lower right.
 const seen=(_dkSeenCode===st.code && _dkSeenTable) ? _dkSeenTable : null;
 const now=new Set();
 const enter=(card, mine)=>{
  now.add(card.id);
  return seen && !seen.has(card.id) ? (mine?' dk-enter-me':' dk-enter-opp') : '';
 };
 const iDefend = st.role==='defender';
 const defending = iDefend && st.phase==='defend' && !take;
 dkSetHtml('dkTable', st.table.map((pair,i)=>{
  const selected = dkSelectedAttack===pair.id;
  const aCls = enter(pair.attack, !iDefend);
  const attack = (pair.defense || !defending)
    ? `<span class="dk-slot-a${aCls}">${dkCardHtml(pair.attack)}</span>`
    : `<button type="button" class="dk-attack dk-slot-a${aCls}${selected?' selected':''}" data-id="${pair.id}" aria-pressed="${selected}" aria-label="${t('durakAttack')} ${i+1}: ${dkRank(pair.attack)}${dkSuit(pair.attack)}">${dkCardHtml(pair.attack)}</button>`;
  const defense = pair.defense ? `<span class="dk-slot-d${enter(pair.defense, iDefend)}">${dkCardHtml(pair.defense)}</span>` : '';
  return `<span class="dk-pair">${attack}${defense}</span>`;
 }).join(''));
 _dkSeenTable=now; _dkSeenCode=st.code;

 // Player: seat label only (no hint text).
 let myStatus='', myCls='';
 if(playing && iDefend && take){ myStatus=t('durakTakeShort'); myCls='take'; }
 else if(playing && st.my_turn){ myStatus=t('durakYourTurn'); myCls='turn mine'; }
 dkNotifyTurn(playing && st.my_turn && !(iDefend && take));
 const myRole = playing ? (meAttacker ? t('durakYouAttack') : t('durakYouDefend')) : '';
 dkSetHtml('dkHint', `<div class="dk-me">${dkSeat(myStatus, myCls, playing && st.my_turn)}</div>`);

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
 hand.style.setProperty('--n', String(Math.max(1, st.hand.length-1)));
 dkSetHtml('dkHand', st.hand.map(c=>`<button type="button" class="dk-card ${['H','D'].indexOf(c.suit)>=0?'red':'black'} ${legalIds.has(c.id)?'legal':(handActive?'idle':'')}" data-id="${c.id}" aria-label="${dkRank(c)}${dkSuit(c)}${legalIds.has(c.id)?', '+t('durakCardAvailable'):''}" ${legalIds.has(c.id)?'':'disabled'}>${dkFaceHtml(c)}</button>`).join(''));

 // Main move (Беру / Бито / Пас) spans the full width on top; quit and
 // surrender sit in one row under it.
 const acts=[], subs=[];
 for(const a of st.legal_actions){
 if(a.action==='take') acts.push(`<button class="btn dk-btn-take dk-btn-main" onclick="dkAct('take')">${t('durakTakeShort')}</button>`);
 if(a.action==='end_attack') acts.push(`<button class="btn primary dk-btn-main" onclick="dkAct('end_attack')">${take?t('durakPass'):t('durakBeaten')}</button>`);
 }
 let info = '';
 if(st.phase==='waiting'){
 info = '';
 acts.push(`<button class="btn primary dk-btn-main" onclick="shareGameLink(dkCode)">${t('durakInvite')}</button>`);
 }
 subs.push(`<button class="btn outline" onclick="dkMinimize()">${t('quit')}</button>`);
 if(playing){
 subs.push(`<button class="btn outline" onclick="dkSurrender()">${t('surrender')}</button>`);
 }
 // Game with a friend: text and voice messages, as in backgammon.
 let chat='';
 if(playing && !st.solo){
 chat=`<div class="dk-sub-actions dk-chat-actions"><button class="btn outline" onclick="sendOpponentMessage('durak',dkCode,dkState)">${t('message')}</button>`
  + (voiceSupported()?voiceButtonHtml("sendOpponentVoice('durak',dkCode,dkState)"):'') + `</div>`;
 }
 dkSetHtml('dkActions', info + `<div class="dk-main-slot">${acts.join('')}</div>` + chat + `<div class="dk-sub-actions">${subs.join('')}</div>`);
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
 confirmDialog(t('surrender'),t('durakSurrenderAsk'),async()=>{
 const res=await api('/api/durak_surrender',{code,revision});
 if(!dkValid(code,seq)) return;
 if(res===null){ showRetry(t('error'), ()=>dkSurrender()); return; }
 if(!res||!res.ok){ setStatus(apiErrorMessage(res && res.error)); return; }
 _lastDkSig=null;
 dkShowGame(res.state);
 });
}

function dkLeave(){ dkMinimize(); }


// Move history: tap the «Бито» pile. One row per finished kon, newest first.
function dkShowHistory(){
 const st=dkState; if(!st) return;
 document.querySelectorAll('.dk-hist-overlay').forEach(o=>o.remove());
 const hist=(st.history||[]).slice().reverse();
 const opp=st.solo ? t('durakBot') : t('durakOpponent');
 const n=(st.history||[]).length;
 const rows=hist.map((h,i)=>{
  const no=n-i;
  const result=h.taken ? (h.mine ? t('durakHistOppTook') : t('durakHistYouTook')) : t('durakHistBeaten');
  const pairs=h.pairs.map(p=>`<span class="dk-hist-pair">${dkCardHtml(p.attack)}${p.defense?`<span class="dk-hist-def">${dkCardHtml(p.defense)}</span>`:''}</span>`).join('');
  return `<div class="dk-hist-row"><div class="dk-hist-head"><span>${no}. ${h.mine?t('durakHistYou'):t('durakHistOpp')}</span><b class="${h.taken?'take':''}">${result}</b></div><div class="dk-hist-cards">${pairs}</div></div>`;
 }).join('');
 const o=document.createElement('div');
 o.className='overlay dk-hist-overlay';
 o.innerHTML=`<div class="dk-hist" role="dialog" aria-modal="true" aria-label="${t('durakHistory')}"><div class="dk-hist-title">${t('durakHistory')}</div><div class="dk-hist-list">${rows||`<div class="dk-hist-empty">${t('durakHistEmpty')}</div>`}</div><button class="btn outline dk-hist-close">${t('close')}</button></div>`;
 document.body.appendChild(o);
 const close=()=>o.remove();
 o.querySelector('.dk-hist-close').onclick=close;
 o.addEventListener('click',e=>{ if(e.target===o) close(); });
 o.addEventListener('keydown',e=>{ if(e.key==='Escape') close(); });
 o.querySelector('.dk-hist-close').focus();
}
