// Deploy version of static files, taken from this script's own ?v=.
// Images get it too, so Telegram's WebView cannot keep an old icon after a deploy.
const ASSET_V=(()=>{try{return new URL(document.currentScript.src).searchParams.get('v')||''}catch(e){return ''}})();

const API = window.location.origin;
let state = null, uid = null, gameCode = null, lang = 'ru';
let botUsername = '';

const _elementCache=new Map();
function $(id){
 let element=_elementCache.get(id);
 if(element?.isConnected)return element;
 element=document.getElementById(id);
 if(element)_elementCache.set(id,element);
 else _elementCache.delete(id);
 return element;
}

function hideAllGameAreas(){
 const own=$('ownBoardWrap'); if(own && !own.classList.contains('hidden')) own.classList.add('hidden');
 const opp=$('oppBoardWrap'); if(opp && !opp.classList.contains('hidden')) opp.classList.add('hidden');
 for(const id of ['pdArea','ckArea','bgArea','dkArea','fillerArea']){
  const area=$(id); if(area && area.style.display!=='none') area.style.display='none';
 }
 const _sh=$('shipHint'); if(_sh && _sh.innerHTML) _sh.innerHTML='';
 // The backgammon board bleeds .main's side padding to use the full phone
 // width (see .main.bg-mode in style.css). Any other screen taking over
 // must drop that class, or its own content would inherit the wider layout.
 const _app=$('app'); if(_app && _app.classList.contains('bg-mode')) _app.classList.remove('bg-mode');
 if(_app && _app.classList.contains('filler-mode')) _app.classList.remove('filler-mode');
 const _header=$('header'); if(_header && _header.classList.contains('filler-header')) _header.classList.remove('filler-header');
}

function ensureStatusFirst(){
 const app=$('app'),status=$('status');
 if(app&&status&&app.firstChild!==status)app.insertBefore(status,app.firstChild);
}

let _snd=localStorage.getItem('sb_snd')!=='0',_vibe=localStorage.getItem('sb_vibe')!=='0';
const preferenceKeys=['sb_theme','sb_lang','sb_snd','sb_vibe','sb_name'];
const initialPreferences=Object.fromEntries(preferenceKeys.map(k=>[k,localStorage.getItem(k)]));
let initializingPreferences=true;
const changedPreferences=new Set();
let _sbNameCloudTimer=null;
function savePreference(key,value){
 localStorage.setItem(key,value);
 if(initializingPreferences)return;
 changedPreferences.add(key);
 if(key==='sb_name'){
  if(_sbNameCloudTimer)clearTimeout(_sbNameCloudTimer);
  _sbNameCloudTimer=setTimeout(()=>{_sbNameCloudTimer=null;_writeCloudPreference(key,value);},350);
  return;
 }
 _writeCloudPreference(key,value);
}
function _writeCloudPreference(key,value){try{window.Telegram?.WebApp?.CloudStorage?.setItem(key,value,()=>{});}catch(e){}}
function flushPlayerNamePreference(){
 if(_sbNameCloudTimer){clearTimeout(_sbNameCloudTimer);_sbNameCloudTimer=null;}
 _writeCloudPreference('sb_name',playerName);
}
let _actx=null;
function actx(){if(!_actx)_actx=new(window.AudioContext||window.webkitAudioContext)();return _actx}
function tone(f,d,t='sine',v=0.15){if(!_snd)return;try{const c=actx(),o=c.createOscillator(),g=c.createGain();o.type=t;o.frequency.value=f;g.gain.setValueAtTime(v,c.currentTime);g.gain.exponentialRampToValueAtTime(0.001,c.currentTime+d);o.connect(g).connect(c.destination);o.start();o.stop(c.currentTime+d)}catch(e){}}
function haptic(s){if(!_vibe)return;try{const h=window.Telegram?.WebApp?.HapticFeedback;if(h)h.impactOccurred(s)}catch(e){}}
function hapticN(t){if(!_vibe)return;try{const h=window.Telegram?.WebApp?.HapticFeedback;if(h)h.notificationOccurred(t)}catch(e){}}
function sfxHit(){tone(800,0.08,'square',0.12);haptic('medium')}
function sfxMiss(){tone(200,0.12,'sine',0.08);haptic('light')}
function sfxSunk(){tone(500,0.15,'square',0.1);setTimeout(()=>tone(300,0.15,'square',0.1),100);setTimeout(()=>tone(150,0.2,'square',0.1),200);haptic('heavy')}
function sfxPlace(){tone(400,0.04,'sine',0.06);haptic('light')}
function sfxWin(){tone(523,0.15,'sine',0.1);setTimeout(()=>tone(659,0.15,'sine',0.1),150);setTimeout(()=>tone(784,0.3,'sine',0.1),300);hapticN('success')}
function sfxLose(){tone(400,0.2,'sine',0.08);setTimeout(()=>tone(300,0.2,'sine',0.08),200);setTimeout(()=>tone(200,0.4,'sine',0.08),400);hapticN('error')}
function sfxChime(){tone(1000,0.25,'sine',0.12);haptic('medium')}
function sfxClick(){tone(600,0.02,'sine',0.04);haptic('light')}
function sfxTick(){tone(1200,0.04,'sine',0.06)}
function sfxRoll(){
 if(!_snd)return;
 try{
  const c=actx(),start=c.currentTime;
  for(let i=0;i<8;i++){
   const at=start+i*0.07,o=c.createOscillator(),g=c.createGain();
   o.type='square';o.frequency.setValueAtTime(800+Math.random()*400,at);
   g.gain.setValueAtTime(0.04,at);g.gain.exponentialRampToValueAtTime(0.001,at+0.03);
   o.connect(g).connect(c.destination);o.start(at);o.stop(at+0.03);
  }
 }catch(e){}
}

// ---- AI "thinking" + reveal UX ------------------------------------------------
// In solo games the AI move is computed on the server and returned together with
// the player's own move. To remove the "did I move or is it lagging?" confusion
// we show an explicit "AI is thinking" beat, then reveal what the AI did
// (the dice it threw, the pieces it moved / dice it kept). These helpers are
// also reused to surface an opponent's action the moment a poll delivers it.
function _aiDelay(ms){ return new Promise(r => setTimeout(r, ms)); }
let _revealBanner=null,_revealTimer=null,_revealRemoveTimer=null;
function showRevealBanner(html){
 const b = _revealBanner && _revealBanner.isConnected ? _revealBanner : document.createElement('div');
 if(_revealTimer) clearTimeout(_revealTimer);
 if(_revealRemoveTimer) clearTimeout(_revealRemoveTimer);
 b.className = 'ai-reveal-banner';
 b.innerHTML = html;
 if(!b.isConnected) document.body.appendChild(b);
 _revealBanner=b;
 requestAnimationFrame(() => b.classList.add('show'));
 _revealTimer=setTimeout(() => {
  _revealTimer=null;
  b.classList.remove('show');
  _revealRemoveTimer=setTimeout(() => {
   _revealRemoveTimer=null;
   if(_revealBanner===b){b.remove();_revealBanner=null;}
  },400);
 },2400);
}

// Small, non-blocking "AI is thinking" overlay for games that compute the bot's
// move on the server (Checkers / Backgammon). pointer-events:none so it never
// intercepts taps on the board. Always paired with hideAiThinking() in a
// finally block so it clears even on error.
let _aiThinkEl = null;
function showAiThinking(msg){
 hideAiThinking();
 const o = document.createElement('div');
 o.className = 'ai-think-overlay';
 o.innerHTML = `<div class="ai-think-box"> ${msg || {ru:'Думает…',uk:'Думає…',en:'Thinking…'}[lang]}</div>`;
 document.body.appendChild(o);
 _aiThinkEl = o;
}
function hideAiThinking(){
 if(_aiThinkEl){ _aiThinkEl.remove(); _aiThinkEl = null; }
}

function toggleSnd(){_snd=!_snd;savePreference('sb_snd',_snd?'1':'0');updateSettingsUI()}
function toggleVibe(){_vibe=!_vibe;savePreference('sb_vibe',_vibe?'1':'0');updateSettingsUI()}
function updateSettingsUI(){
 const sndBtn=document.getElementById('sndBtn');
 const vibeBtn=document.getElementById('vibeBtn');
 const sndBtnPd=document.getElementById('sndBtnPd');
 const vibeBtnPd=document.getElementById('vibeBtnPd');
 const sndBtnCk=document.getElementById('sndBtnCk');
 const vibeBtnCk=document.getElementById('vibeBtnCk');
 const chk = on => on ? 'OK': '';
 const sndIcon=chk(_snd), vibeIcon=chk(_vibe);
 if(sndBtn)sndBtn.textContent=sndIcon;
 if(vibeBtn)vibeBtn.textContent=vibeIcon;
 if(sndBtnPd)sndBtnPd.textContent=sndIcon;
 if(vibeBtnPd)vibeBtnPd.textContent=vibeIcon;
 if(sndBtnCk)sndBtnCk.textContent=sndIcon;
 if(vibeBtnCk)vibeBtnCk.textContent=vibeIcon;
}
function setTheme(themeName){
 const validThemes = ['ocean', 'forest', 'classic'];
 if(!validThemes.includes(themeName)) return;

 document.documentElement.className = 'palette-'+ themeName;
 if(!initializingPreferences){
  for(const key of ['--bg-dark','--text-secondary','--text-hint','--accent-primary']) document.documentElement.style.removeProperty(key);
  savePreference('sb_theme', themeName);
  try{
   const bg=getComputedStyle(document.documentElement).getPropertyValue('--bg-dark').trim();
   if(/^#[0-9a-f]{6}$/i.test(bg)){window.Telegram?.WebApp?.setHeaderColor?.(bg);window.Telegram?.WebApp?.setBackgroundColor?.(bg);}
  }catch(e){}
 }

 const btns = document.querySelectorAll('.theme-btn');
 btns.forEach(btn => {
 btn.classList.remove('active');
 if(btn.dataset.theme === themeName) btn.classList.add('active');
 });
}

function initTheme(){
 const saved = localStorage.getItem('sb_theme') || 'ocean';
 setTheme(saved);
}

function showSettings(){
 const oldSettings=$('settingsOverlay');
 const oldFocus=oldSettings ? Array.from(oldSettings.querySelectorAll('button,input')).indexOf(document.activeElement) : -1;
 const returnFocus=oldSettings?oldSettings._returnFocus:document.activeElement;
 const previousScreen=oldSettings?oldSettings._previousScreen:currentScreen;
 const previousGameType=oldSettings?oldSettings._previousGameType:currentGameType;
 setStripLockVisible(false);
 currentGameType=null; setHelpVisible(false);
 currentScreen='settings';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.show(); }catch(e){}
 const existing=$('settingsOverlay');
 if(existing){existing.remove()}
 const o=document.createElement('div');o.className='overlay';o.id='settingsOverlay';
 o.setAttribute('role','dialog');o.setAttribute('aria-modal','true');o.setAttribute('aria-label',t('settings'));
 o._returnFocus=returnFocus;
 o._previousScreen=previousScreen;
 o._previousGameType=previousGameType;
 const curTheme = document.documentElement.className.indexOf('classic')>=0 ? 'classic' : document.documentElement.className.indexOf('forest')>=0 ? 'forest': 'ocean';
 const chk = on => on ? 'OK': '';
 const AR = `role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}"`;
 o.innerHTML=`
 <div class="modal settings-compact">
 <h2> ${t('settings')}</h2>

 <div class="sett-sec">${t('theme')}</div>
 <div class="sett-chips">
 <button class="sett-chip ${curTheme==='ocean'?'on':''}" ${AR} onclick="setTheme('ocean');showSettings()"> Ocean</button>
 <button class="sett-chip ${curTheme==='forest'?'on':''}" ${AR} onclick="setTheme('forest');showSettings()"> Forest</button>
	<button class="sett-chip ${curTheme==='classic'?'on':''}" ${AR} onclick="setTheme('classic');showSettings()"> Classic</button>
 </div>

 <div class="sett-sec">${t('sound')} / ${t('vibration')}</div>
 <div class="sett-chips">
 <button class="sett-chip ${_snd?'on':''}" ${AR} onclick="toggleSnd();showSettings()"> ${t('sound')}</button>
 <button class="sett-chip ${_vibe?'on':''}" ${AR} onclick="toggleVibe();showSettings()"> ${t('vibration')}</button>
 </div>

 <div class="sett-sec">${t('selectDifficulty')}</div>
 <div class="sett-chips">
 <button class="sett-chip ${gameDifficulty===2?'on':''}" ${AR} onclick="setDifficulty(2);showSettings()"> ${t('stMedium')}</button>
 <button class="sett-chip ${gameDifficulty===4?'on':''}" ${AR} onclick="setDifficulty(4);showSettings()"> ${t('stExpert')}</button>
 </div>

 <div class="sett-sec">${t('language')}</div>
 <div class="sett-chips">
 <button class="sett-chip ${lang==='ru'?'on':''}" ${AR} onclick="setLang('ru');showSettings()">RU</button>
 <button class="sett-chip ${lang==='uk'?'on':''}" ${AR} onclick="setLang('uk');showSettings()">UA</button>
 <button class="sett-chip ${lang==='en'?'on':''}" ${AR} onclick="setLang('en');showSettings()">EN</button>
 </div>
 <div class="sett-name-row">
 <label for="nameInput" class="sett-sec" style="padding:0"> ${t('playerName')||'Ваше имя'}</label>
 <input id="nameInput" class="sett-input" maxlength="24" value="${getPlayerName().replace(/"/g,'&quot;')}" oninput="savePlayerName(this.value)" onblur="flushPlayerNamePreference()" placeholder="${t('playerNamePlaceholder')||'Введите имя'}" />
 </div>
 <button class="btn outline settings-close">${t('close')}</button>
 </div>`;
 document.body.appendChild(o);
 const controls=Array.from(o.querySelectorAll('button,input'));
 const close=()=>{o.remove();currentScreen=previousScreen;currentGameType=previousGameType;if(returnFocus && returnFocus.isConnected) returnFocus.focus();};
 o.querySelector('.settings-close').onclick=close;
 o.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.preventDefault();close();return;}
  if(e.key==='Tab' && controls.length){
   if(e.shiftKey && document.activeElement===controls[0]){e.preventDefault();controls[controls.length-1].focus();}
   else if(!e.shiftKey && document.activeElement===controls[controls.length-1]){e.preventDefault();controls[0].focus();}
  }
 });
 (controls[oldFocus>=0?oldFocus:0]||o).focus();
}

function detectLang(){
 try{var saved=localStorage.getItem('sb_lang');if(['ru','uk','en'].includes(saved))return saved}catch(e){}
 try{
 const tg = (window.Telegram.WebApp.initDataUnsafe?.user?.language_code || '').slice(0,2).toLowerCase();
 if(['ru','uk','en'].includes(tg))return tg;
 }catch(e){}
 const nav = (navigator.language || '').slice(0,2);
 if(nav==='uk')return'uk';
 if(nav==='en')return'en';
 return 'ru';
}

function t(key, ...args){
 let s = (LANG[lang] || LANG.ru)[key] || LANG.ru[key] || key;
 if(args.length){
 s = s.replace(/\{\{(\d+)\}\}/g, (m,i)=> (args[+i]!==undefined?args[+i]:m))
 .replace(/\{(\d+)\}/g, (m,i)=> (args[+i]!==undefined?args[+i]:m));
 }
 return s;
}

function apiErrorMessage(error){
 if(error==='invalid_phase') return t('invalidPhase');
 return error || t('error');
}

function setLang(l){
 if(!['ru','uk','en'].includes(l)) l='ru';
 lang = l;
 document.documentElement.lang = l;
 try{if(!initializingPreferences)savePreference('sb_lang', l)}catch(e){}
 document.querySelectorAll('.lang-btn').forEach(b => b.classList.toggle('active', b.dataset.lang === l));
 applyLang();
 if(state) updateUI();
}

function syncTopControlLabels(){
 const labels=[['statsBtn','statsMenu'],['settingsBtn','settings'],['helpBtn','helpLabel']];
 labels.forEach(([id,key])=>{const b=$(id);if(b){b.title=t(key);b.setAttribute('aria-label',t(key));}});
 const lock=$('stripLockBtn');if(lock){const key=stripUnlocked?'stripUnlockedLabel':'stripLockLabel';lock.title=t(key);lock.setAttribute('aria-label',t(key));}
}

function applyLang(){
 syncTopControlLabels();
 $('lblOwn').textContent = t('ownBoard');
 $('lblOpp').textContent = t('oppBoard');
 if((currentScreen==='stats' || (currentScreen==='settings' && $('settingsOverlay')?._previousScreen==='stats')) && _lastStats){document.title=t('statsTitle');setStatus(t('statsTitle'));renderStats(_lastStats);}
 else if(currentScreen==='menu' && !state && !gameCode) showMenu();
 else document.title=t('title')
}

function initTG(){
 try{
 const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
 if(!tg){
  if(document.documentElement.dataset.telegramSdkError==='1' || /tgWebAppData=/.test(location.hash+location.search)) setStatus({ru:'Не удалось загрузить Telegram. Откройте игру заново.',uk:'Не вдалося завантажити Telegram. Відкрийте гру заново.',en:'Could not load Telegram. Reopen the game.'}[lang], 'battle');
  return;
 }
 tg.ready(); tg.expand();
 // Full screen, no swipe-down minimise. Each call needs a newer Bot API, so each is guarded.
 try{tg.disableVerticalSwipes?.();}catch(e){}
 try{if(tg.requestFullscreen && !tg.isFullscreen) tg.requestFullscreen();}catch(e){}
 const applyTgInsets=()=>{try{
  const a=tg.safeAreaInset||{}, c=tg.contentSafeAreaInset||{};
  document.documentElement.style.setProperty('--tg-top',((a.top||0)+(c.top||0))+'px');
  document.documentElement.style.setProperty('--tg-safe',(a.top||0)+'px');
  document.documentElement.style.setProperty('--tg-bar',(c.top||0)+'px');
 }catch(e){}};
 applyTgInsets();
 try{tg.onEvent?.('safeAreaChanged',applyTgInsets);tg.onEvent?.('contentSafeAreaChanged',applyTgInsets);tg.onEvent?.('fullscreenChanged',applyTgInsets);}catch(e){}
 const applyTelegramTheme=()=>{
  // A manually selected theme always takes precedence over Telegram colours.
  if(localStorage.getItem('sb_theme')) return;
  const params=tg.themeParams||{}, root=document.documentElement;
  for(const [property,key] of [['--bg-dark','bg_color'],['--text-secondary','text_color'],['--text-hint','hint_color'],['--accent-primary','button_color']]){
   if(/^#[0-9a-f]{6}$/i.test(params[key]||'')) root.style.setProperty(property,params[key]);
  }
  try{if(params.bg_color){tg.setHeaderColor?.(params.bg_color);tg.setBackgroundColor?.(params.bg_color);}}catch(e){}
 };
 applyTelegramTheme();
 try{tg.onEvent?.('themeChanged',applyTelegramTheme);}catch(e){}
 if(tg._sbBackRegistered) return; tg._sbBackRegistered=true;
 if(typeof tg.BackButton !== 'undefined'&& tg.BackButton){
 try{ tg.BackButton.onClick(()=>{ if(typeof window.__sbBack === 'function') window.__sbBack(); }); }catch(e){}
 }
 }catch(e){}
}
// Telegram's SDK loads independently of the app bundle. If it finishes later,
// initialize the WebApp bridge then; the normal startup call below handles the
// case where the SDK was already available.
window.__sbTelegramSdkReady=()=>{initTG();if(!window.Telegram?.WebApp)settleTelegramSDK(false);};
window.__sbTelegramSdkFailed=()=>{initTG();settleTelegramSDK(false);};
// Browsers (and especially Telegram's WebView) suspend the AudioContext until
// a user gesture occurs. Resume it once, on the first pointer interaction, so
// SFX are not silently dropped after a navigation/refresh.
document.addEventListener('pointerdown', function(){ if(!_snd)return; try{ const a=actx(); if(a&&a.resume) a.resume(); }catch(e){} }, {once:true});
function getUid(){
 if(uid)return uid;
 try{uid=window.Telegram.WebApp.initDataUnsafe?.user?.id||localStorage.getItem('sb_uid')||Date.now()}catch(e){uid=localStorage.getItem('sb_uid')||Date.now()}
 localStorage.setItem('sb_uid',uid);
 return uid
}

function setStatus(text,cls=''){const s=$('status');s.innerHTML=text;s.className='status'+(cls?' '+cls:'')}

let gameMessageQueue=[];
function showIncomingMessages(messages){
 if(Array.isArray(messages)&&messages.length) gameMessageQueue.push(...messages.slice(-50));
 if(gameMessageQueue.length>50) gameMessageQueue=gameMessageQueue.slice(-50);
 if(document.querySelector('.game-message-overlay')||!gameMessageQueue.length)return;
 const item=gameMessageQueue.shift();
 const voice=(item && typeof item==='object' && item.voice) ? item.voice : null;
 const label=voice ? VOICE_TEXT.title[lang] : t('message');
 const o=document.createElement('div');
 o.className='overlay game-message-overlay';
 o.setAttribute('role','dialog'); o.setAttribute('aria-modal','true'); o.setAttribute('aria-label',label);
 const modal=document.createElement('div');
 modal.className='modal';
 const title=document.createElement('h2'); title.textContent=label;
 if(voice) title.insertAdjacentHTML('afterbegin',VOICE_MIC_SVG);
 let body, audio=null;
 if(voice){
  audio=document.createElement('audio');
  audio.controls=true; audio.preload='auto'; audio.className='voice-player';
  audio.src='data:'+voice.mime+';base64,'+voice.audio;
  body=audio;
 }else{
  body=document.createElement('p'); body.style.whiteSpace='pre-wrap'; body.textContent=String(item);
 }
 const close=document.createElement('button'); close.className='btn primary'; close.style.width='100%'; close.textContent=t('ok');
 close.onclick=()=>{if(audio){audio.pause();audio.removeAttribute('src');}o.remove();showIncomingMessages([])};
 modal.append(title,body,close); o.appendChild(modal); document.body.appendChild(o); close.focus();
 // Autoplay works only if the page already had a user gesture; otherwise the
 // player controls stay for a manual tap.
 if(audio){ try{ const p=audio.play(); if(p&&p.catch)p.catch(()=>{}); }catch(e){} }
}

// ---- Voice messages ---------------------------------------------------------
const VOICE_MAX_SECONDS=30;
const VOICE_TEXT={
 title:{ru:'Голосовое сообщение',uk:'Голосове повідомлення',en:'Voice message'},
 button:{ru:'Голос',uk:'Голос',en:'Voice'},
 left:{ru:'Осталось',uk:'Залишилось',en:'Left'},
 sec:{ru:'с',uk:'с',en:'s'},
 send:{ru:'Отправить',uk:'Надіслати',en:'Send'},
 sent:{ru:'Голосовое отправлено',uk:'Голосове надіслано',en:'Voice message sent'},
 noMic:{ru:'Нет доступа к микрофону',uk:'Немає доступу до мікрофона',en:'No microphone access'},
 error:{ru:'Не удалось отправить голосовое',uk:'Не вдалося надіслати голосове',en:'Could not send the voice message'},
 tooShort:{ru:'Слишком короткая запись',uk:'Занадто короткий запис',en:'Recording is too short'},
};

const VOICE_MIC_SVG='<svg class="voice-mic-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z"/><path d="M5 10a7 7 0 0 0 14 0M12 17v4M8 21h8"/></svg>';
const VOICE_RING_LEN=2*Math.PI*44;

function voiceButtonHtml(onclick){
 return `<button class="btn outline voice-btn" onclick="${onclick}">${VOICE_MIC_SVG}<span>${VOICE_TEXT.button[lang]}</span></button>`;
}

function voiceSupported(){
 return typeof window.MediaRecorder==='function' && !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
}

function pickVoiceMime(){
 const list=['audio/webm;codecs=opus','audio/mp4','audio/ogg;codecs=opus','audio/webm','audio/aac'];
 try{ for(const m of list){ if(MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) return m; } }catch(e){}
 return '';
}

function showIncomingVoice(list){
 if(!Array.isArray(list)||!list.length) return;
 showIncomingMessages(list.filter(v=>v&&v.audio&&v.mime).map(v=>({voice:v})));
}

let _voiceRecording=false;
async function sendOpponentVoice(game, code, gameState){
 if(!gameState || gameState.solo || !code || _voiceRecording) return;
 if(!voiceSupported()){ setStatus(VOICE_TEXT.noMic[lang],'battle'); return; }
 let stream;
 try{ stream=await navigator.mediaDevices.getUserMedia({audio:true}); }
 catch(e){ setStatus(VOICE_TEXT.noMic[lang],'battle'); return; }
 _voiceRecording=true;
 const mime=pickVoiceMime();
 let rec;
 try{ rec=mime ? new MediaRecorder(stream,{mimeType:mime}) : new MediaRecorder(stream); }
 catch(e){ stream.getTracks().forEach(tr=>tr.stop()); _voiceRecording=false; setStatus(VOICE_TEXT.noMic[lang],'battle'); return; }
 const chunks=[];
 let cancelled=false, timer=null, started=0;
 const returnFocus=document.activeElement;
 const o=document.createElement('div'); o.className='overlay voice-rec-overlay';
 o.setAttribute('role','dialog'); o.setAttribute('aria-modal','true'); o.setAttribute('aria-label',VOICE_TEXT.title[lang]);
 o.innerHTML=`<div class="modal voice-rec-card">
 <div class="voice-ring">
  <svg class="voice-ring-svg" viewBox="0 0 100 100" aria-hidden="true"><circle class="voice-ring-track" cx="50" cy="50" r="44"/><circle class="voice-ring-bar" cx="50" cy="50" r="44" stroke-dasharray="${VOICE_RING_LEN.toFixed(1)}" stroke-dashoffset="${VOICE_RING_LEN.toFixed(1)}"/><circle class="voice-ring-core" cx="50" cy="50" r="32"/></svg>
  ${VOICE_MIC_SVG}
 </div>
 <p class="voice-rec-time" aria-live="off">0:00</p>
 <p class="voice-rec-left">${VOICE_TEXT.left[lang]} ${VOICE_MAX_SECONDS} ${VOICE_TEXT.sec[lang]}</p>
 <div class="voice-rec-actions">
 <button class="btn outline" data-act="cancel">${t('cancel')}</button>
 <button class="btn success" data-act="send">${VOICE_TEXT.send[lang]}</button>
 </div></div>`;
 document.body.appendChild(o);
 const timeEl=o.querySelector('.voice-rec-time');
 const leftEl=o.querySelector('.voice-rec-left');
 const ringEl=o.querySelector('.voice-ring-bar');
 let shownSec=-1;
 const finish=()=>{
  clearInterval(timer);
  o.remove();
  stream.getTracks().forEach(tr=>tr.stop());
  if(returnFocus && returnFocus.isConnected) returnFocus.focus();
 };
 const stop=(cancel)=>{
  cancelled=cancel;
  if(rec.state!=='inactive'){ try{ rec.stop(); }catch(e){ finish(); _voiceRecording=false; } }
 };
 o.querySelector('[data-act="send"]').onclick=()=>stop(false);
 o.querySelector('[data-act="cancel"]').onclick=()=>stop(true);
 o.addEventListener('keydown',e=>{ if(e.key==='Escape'){ e.preventDefault(); stop(true); } });
 rec.ondataavailable=e=>{ if(e.data && e.data.size) chunks.push(e.data); };
 rec.onstop=async()=>{
  const duration=Math.min(VOICE_MAX_SECONDS,(performance.now()-started)/1000);
  finish();
  try{
   if(cancelled) return;
   if(duration<0.5 || !chunks.length){ setStatus(VOICE_TEXT.tooShort[lang],'battle'); return; }
   const type=(rec.mimeType||mime||chunks[0].type||'audio/webm');
   const blob=new Blob(chunks,{type});
   const dataUrl=await new Promise((resolve,reject)=>{ const fr=new FileReader(); fr.onload=()=>resolve(fr.result); fr.onerror=reject; fr.readAsDataURL(blob); });
   const audio=String(dataUrl).split(',',2)[1]||'';
   const res=await api('/api/voice_opponent',{uid:getUid(),code,game,mime:type,duration:Math.round(duration*10)/10,audio});
   setStatus(res && res.ok ? VOICE_TEXT.sent[lang] : VOICE_TEXT.error[lang], res && res.ok ? '' : 'battle');
  }catch(e){
   setStatus(VOICE_TEXT.error[lang],'battle');
  }finally{
   _voiceRecording=false;
  }
 };
 started=performance.now();
 rec.start();
 o.querySelector('[data-act="send"]').focus();
 timer=setInterval(()=>{
  const sec=Math.min(VOICE_MAX_SECONDS,Math.floor((performance.now()-started)/1000));
  // The card changes once per second: timer text, seconds left and the ring.
  if(sec!==shownSec){
   shownSec=sec;
   timeEl.textContent=`${Math.floor(sec/60)}:${String(sec%60).padStart(2,'0')}`;
   leftEl.textContent=`${VOICE_TEXT.left[lang]} ${VOICE_MAX_SECONDS-sec} ${VOICE_TEXT.sec[lang]}`;
   ringEl.setAttribute('stroke-dashoffset',(VOICE_RING_LEN*(1-sec/VOICE_MAX_SECONDS)).toFixed(1));
  }
  if(sec>=VOICE_MAX_SECONDS) stop(false);
 },250);
}

// ---- In-app confirm/prompt (replace native browser dialogs) ----------------
function confirmDialog(title, message, onYes, yesLabel, noLabel){
 const returnFocus=document.activeElement;
 const close=()=>{o.remove();if(returnFocus && returnFocus.isConnected)returnFocus.focus();};
 yesLabel = yesLabel || t('ok');
 noLabel = noLabel || t('cancel');
 const o=document.createElement('div'); o.className='overlay';
 o.setAttribute('role','dialog'); o.setAttribute('aria-modal','true'); o.setAttribute('aria-label',title);
 o.innerHTML=`<div class="modal"><h2>${title}</h2><p>${message}</p>
 <button class="btn success" style="width:100%;margin:6px 0" id="cdYes">${yesLabel}</button>
 <button class="btn outline" style="width:100%;margin:6px 0" id="cdNo">${noLabel}</button></div>`;
 document.body.appendChild(o);
 const yesBtn=o.querySelector('#cdYes');
 const noBtn=o.querySelector('#cdNo');
 yesBtn.onclick=()=>{ close(); onYes(); };
 noBtn.onclick=close;
 yesBtn.focus();
 o.addEventListener('keydown',(e)=>{
 if(e.key==='Escape'){ e.preventDefault(); close(); return; }
 if(e.key==='Tab'){
 const f=[yesBtn,noBtn], first=f[0], last=f[f.length-1];
 if(e.shiftKey && document.activeElement===first){ e.preventDefault(); last.focus(); }
 else if(!e.shiftKey && document.activeElement===last){ e.preventDefault(); first.focus(); }
 }
 });
}

// auth_failed => the signed Telegram initData is missing/expired/forged (the
// auth_date freshness check failed -- see references/security.md). A reload
// can't refresh it: initData keeps its original auth_date, so reopening the
// Mini App from the Telegram chat is the only way to get a fresh initData.
// Surface a precise "session expired" message (instead of the generic
// "connection error" the !res.ok fallback below shows) and, on confirm, close
// the Mini App via the Telegram SDK (the recovery/reopen path -> tg.close()).
function handleAuthFailed(){
 confirmDialog(
  {ru:'Сессия истекла',uk:'Сесія закінчила',en:'Session expired'}[lang]||'Session expired',
  {ru:'Откройте игру заново через бота в Telegram. Сохранённую партию можно открыть в списке активных игр.',uk:'Відкрийте гру заново через бота в Telegram. Збережену партію можна відкрити у списку активних ігор.',en:'Reopen the game through the bot in Telegram. Your saved game is in the active games list.'}[lang]||'Reopen the game through the bot in Telegram.',
  function(){ try{ if(window.Telegram && window.Telegram.WebApp){ window.Telegram.WebApp.close(); } }catch(e){} },
  {ru:'Вернуться в Telegram',uk:'Повернутися до Telegram',en:'Return to Telegram'}[lang]||'Return to Telegram',
  {ru:'Выйти',uk:'Вийти',en:'Quit'}[lang]||'Quit');
}

function promptDialog(title, placeholder, onDone, maxLength=64){
 const returnFocus=document.activeElement;
 const o=document.createElement('div'); o.className='overlay';
 o.setAttribute('role','dialog'); o.setAttribute('aria-modal','true'); o.setAttribute('aria-label',title);
 o.innerHTML=`<div class="modal"><h2>${title}</h2>
 <input id="pdInput" class="sett-input" maxlength="${maxLength}" placeholder="${placeholder}">
 <button class="btn success" style="width:100%;margin:6px 0" id="pdOk">OK</button>
 <button class="btn outline" style="width:100%;margin:6px 0" id="pdNo">${t('cancel')}</button></div>`;
 document.body.appendChild(o);
 const inp=o.querySelector('#pdInput');
 inp.setAttribute('aria-label',title);
 const okBtn=o.querySelector('#pdOk');
 const noBtn=o.querySelector('#pdNo');
 inp.focus();
 const close=()=>{o.remove();if(returnFocus && returnFocus.isConnected)returnFocus.focus();};
 const done=()=>{ const v=inp.value.trim(); close(); if(v) onDone(v); };
 okBtn.onclick=done;
 noBtn.onclick=close;
 inp.addEventListener('keydown',e=>{ if(e.key==='Enter') done(); });
 o.addEventListener('keydown',(e)=>{
 if(e.key==='Escape'){ e.preventDefault(); close(); return; }
 if(e.key==='Tab'){
 const f=[inp,okBtn,noBtn], first=f[0], last=f[f.length-1];
 if(e.shiftKey && document.activeElement===first){ e.preventDefault(); last.focus(); }
 else if(!e.shiftKey && document.activeElement===last){ e.preventDefault(); first.focus(); }
 }
 });
}

function wireModalDialog(overlay, label, returnFocus=document.activeElement){
 overlay.setAttribute('role','dialog');
 overlay.setAttribute('aria-modal','true');
 overlay.setAttribute('aria-label',label);
 const focusable=()=>Array.from(overlay.querySelectorAll('button:not([disabled]),a[href],input:not([disabled]),[tabindex]:not([tabindex="-1"])'));
 const close=()=>{overlay.remove();if(returnFocus && returnFocus.isConnected)returnFocus.focus();};
 overlay.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.preventDefault();close();return;}
  if(e.key==='Tab'){
   const nodes=focusable();
   if(!nodes.length){e.preventDefault();overlay.focus();return;}
   if(e.shiftKey && document.activeElement===nodes[0]){e.preventDefault();nodes[nodes.length-1].focus();}
   else if(!e.shiftKey && document.activeElement===nodes[nodes.length-1]){e.preventDefault();nodes[0].focus();}
  }
 });
 const first=focusable()[0];
 if(first)first.focus();else{overlay.tabIndex=-1;overlay.focus();}
}

// Retry helper for network failures after api()'s internal retry has been
// exhausted. Renders a small tappable "" in the status line; clicking it
// re-runs the failed action (e.g. a shot) without losing game state.
let _retryFn=null;
function showRetry(msg, fn){
 _retryFn=fn;
 setStatus(`${msg} <button type="button" id="retryBtn">${{ru:'Повторить',uk:'Повторити',en:'Retry'}[lang]||'Retry'}</button>`,'battle');
 const b=document.getElementById('retryBtn'); if(b) b.onclick=()=>{ if(_retryFn) _retryFn(); };
}

// Localized reassurance shown on the "minimize" (Свернуть) button: the game
// is only minimized, not ended, so progress is saved.
function minimizeTitle(){ return {ru:'Игра сохранится',uk:'Гру збережено',en:'Game will be saved'}[lang]||'Game will be saved'; }

let _sbAuthFired=false; let _sbRateLimitedAt=0;
function reportAuthFailure(){if(!_sbAuthFired){_sbAuthFired=true;handleAuthFailed();}}
let _telegramSdkWaiters=[];
function settleTelegramSDK(available){
 const waiters=_telegramSdkWaiters.splice(0);
 for(const resolve of waiters)resolve(available);
}
function waitForTelegramSDK(timeoutMs=8000){
 if(window.Telegram?.WebApp)return Promise.resolve(true);
 if(document.documentElement.dataset.telegramSdkError==='1')return Promise.resolve(false);
 return new Promise(resolve=>{
  let settled=false;
  const finish=available=>{
   if(settled)return;
   settled=true;
   clearTimeout(timer);
   const index=_telegramSdkWaiters.indexOf(finish);
   if(index>=0)_telegramSdkWaiters.splice(index,1);
   resolve(available);
  };
  const timer=setTimeout(()=>finish(!!window.Telegram?.WebApp),timeoutMs);
  _telegramSdkWaiters.push(finish);
 });
}
let _session=null, _sessionPromise=null, _sessionInitData=null;
async function ensureSession(initData){
 if(_session && _session.exp*1000>Date.now()+60000 && initData===_sessionInitData) return _session;
 if(_sessionPromise) return _sessionPromise;
 _sessionPromise=(async()=>{
  const payload=_session?{session_token:_session.token,init_data:initData}:{init_data:initData};
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),8000);
  let result;
  try{
   const r=await fetch(API+'/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:controller.signal});
   result=await r.json();
  } finally{clearTimeout(timeout);}
  if(!result.ok){
   if(result.error==='session_expired'||result.error==='auth_failed')reportAuthFailure();
   return {error:result.error||'auth_failed'};
  }
  const next=result.session;
  if(next && next.exp*1000>Date.now()) { _session=next; _sessionInitData=initData; }
  if(_session && _session.exp*1000>Date.now()) return _session;
  reportAuthFailure();
  return {error:'session_expired'};
 })();
 try{return await _sessionPromise;}finally{_sessionPromise=null;}
}

const API_RETRY_SAFE=new Set(['/api/state','/api/active_games','/api/stats','/api/bot_info','/api/resolve_code','/api/pd_state','/api/checkers_state','/api/bg_state','/api/durak_state','/api/checkers_hint']);
async function api(method,data,_isRetry){
 try{
 data = data || {};
 data.lang = lang;
 const authFree = method==='/api/bot_info'||method==='/api/resolve_code';
 const telegramLaunch = /tgWebAppData=/.test(location.hash+location.search);
 try{ data.init_data = window.Telegram?.WebApp?.initData || ''; }catch(e){ data.init_data = ''; }
 // The SDK is async. The initial active-games request can run before Telegram
 // has exposed initData; wait for the script callback instead of sending an
 // unauthenticated request that would surface a false "Session expired".
 if(!authFree && telegramLaunch && !data.init_data && !window.Telegram?.WebApp){
  await waitForTelegramSDK();
  try{ data.init_data = window.Telegram?.WebApp?.initData || ''; }catch(e){ data.init_data = ''; }
  if(!data.init_data){
   setStatus({ru:'Не удалось загрузить Telegram. Откройте игру заново.',uk:'Не вдалося завантажити Telegram. Відкрийте гру заново.',en:'Could not load Telegram. Reopen the game.'}[lang], 'battle');
   return {error:'telegram_unavailable'};
  }
 }
 if(data.init_data && !authFree){
  const session=await ensureSession(data.init_data);
  if(!session || session.error)return {error:session?.error||'session_expired'};
  data.session_token=session.token;
  delete data.init_data;
 }
 const ctrl = new AbortController();
 const to = setTimeout(()=>ctrl.abort(), 8000);
 let res;
 try{
 const r = await fetch(API+method,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:ctrl.signal});
 res = await r.json();
 } finally { clearTimeout(to); }
 if(res && (res.error === 'auth_failed'||res.error === 'session_expired')) reportAuthFailure();
 if(res && res.error === 'rate_limited' && (Date.now() - _sbRateLimitedAt > 10000)){
  _sbRateLimitedAt = Date.now();
  setStatus({ru:'Слишком часто, подождите',uk:'Надто часто, зачекайте',en:'Too many requests, please wait'}[lang]||'Too many requests, please wait', '');
 }
 return res;
 }catch(e){
 if(!_isRetry && API_RETRY_SAFE.has(method)){ await new Promise(res=>setTimeout(res,800)); return api(method,data,true); }
 return null;
 }
}

async function fetchBotInfo(retries=2){
 try {
 const res = await api('/api/bot_info', {});
 if(res && res.ok && res.bot_username){
 botUsername = res.bot_username;
 } else if(res === null && retries > 0) {
 await new Promise(r => setTimeout(r, 500));
 return fetchBotInfo(retries - 1);
 }
 } catch(e){}
}

// ---- Opening dice roll (multiplayer: decides who moves first) --------------
// Redesigned: both dice (mine + opponent's) are visible together from the
// moment the roll phase starts, in a single "Roll" screen, instead of the
// old flow where the opponent's die only appeared after they'd already
// rolled. A tie shows an explicit "Reroll" button (see reroll_first on the
// server) rather than silently auto-clearing and hoping the player notices.
const DIE_PIPS = {
 1: [[50,50]],
 2: [[28,28],[72,72]],
 3: [[28,28],[50,50],[72,72]],
 4: [[28,28],[28,72],[72,28],[72,72]],
 5: [[28,28],[28,72],[50,50],[72,28],[72,72]],
 6: [[28,28],[28,50],[28,72],[72,28],[72,50],[72,72]],
};
function diceFace(n){ return (n>=1&&n<=6) ? String(n) : '?'; }

function _dieSvg(n, extraClass){
 const pips = DIE_PIPS[n] || [];
 const dots = pips.map(([x,y]) => `<circle cx="${x}" cy="${y}" r="9"></circle>`).join('');
 return `<div class="roll-die3d${extraClass ? ' '+extraClass : ''}"><svg viewBox="0 0 100 100">${dots}</svg></div>`;
}

// ---- Opening roll MODAL POPUP --------------------------------------------
// Replaces the inline firstRollHTML rendering. Shows BOTH dice (yours +
// opponent's) in a centered modal and owns the whole opening-roll flow: the
// PvP "waiting for opponent" transition, the tie auto-reroll, and the
// decisive "Continue" step. It is idempotent: if the overlay already exists
// its inner content is re-rendered from the new state so polling refreshes
// update it instead of stacking duplicate popups.
let _rollPopupEl = null;
let _rollPopupCode = null;
let _rollPopupProceed = null;
function createBoundedCodeMap(limit=32){
 const values=Object.create(null);
 return new Proxy(values,{set(target,key,value){
  if(!Object.prototype.hasOwnProperty.call(target,key)&&Object.keys(target).length>=limit){
   delete target[Object.keys(target)[0]];
  }
  target[key]=value;
  return true;
 }});
}
const _rollPopupClosed = createBoundedCodeMap(); // code -> true once the PvP "waiting" popup closed
const _rollAutoRerollCount = createBoundedCodeMap(); // code -> auto-reroll attempts so far (cap)
const _rollPopupIntroDone = createBoundedCodeMap(); // code -> true after first board reveal delay
let _rollWaitScheduled = false;
let _rollWaitTimer = null;
let _rollRerollScheduled = false;
let _rollRerollTimer = null;
let _rollProceedScheduled = false;
let _rollProceedTimer = null;

function _rollPopupInner(st, rollFn, rerollFn, o){
 const solo = o.solo;
 const label = (txt, sub)=>`<div class="roll-die-label">${txt}${sub?`<span>${sub}</span>`:''}</div>`;
 const mySide = (n, waiting)=>`<div class="roll-die-col">${_dieSvg(n||1, waiting?'roll-die-pending':'')}${label(t('rollYou'))}</div>`;
 const oppSide = (n, waiting)=>`<div class="roll-die-col">${_dieSvg(n||1, waiting?'roll-die-pending':'')}${label('')}</div>`;
 const dieRow = `<div class="roll-die-row">${mySide(st.my_roll, st.my_roll==null)}<div class="roll-vs">VS</div>${oppSide(st.opp_roll, st.opp_roll==null)}</div>`;

 // Each branch fills titleSlot (top, fixed height) and footSlot (bottom, fixed height).
 // The dice row is always rendered in the middle fixed slot -> constant vertical position.
 let titleSlot = '';
 let footSlot = '';

 if(st.my_roll==null && st.opp_roll==null){
 titleSlot = `<div class="roll-title">${t('rollTitle')}</div>`;
 footSlot = `<button class="btn primary roll-cta" id="rollBtn" onclick="window['${rollFn}']()">${t('rollBtn')}</button>`;
 }
 else if(!solo && st.my_roll!=null && st.opp_roll==null){
 footSlot = `<div class="roll-wait">${t('rollWaitOpp')}</div><button class="btn outline roll-cta" id="closeRollBtn" onclick="__rollPopupCloseWait()">${t('close')}</button>`;
 }
 else if(st.my_roll!=null && st.opp_roll!=null && st.my_roll===st.opp_roll){
 const count = o.code ? (_rollAutoRerollCount[o.code]||0) : 0;
 if(count >= 6){
 footSlot = `<div class="roll-result roll-tie">${t('rollTie')}</div><button class="btn primary roll-cta" id="rerollBtn" onclick="window['${rerollFn}']()"> ${t('reroll')}</button>`;
 } else {
 footSlot = `<div class="roll-result roll-tie">${t('rollRerolling')}</div>`;
 }
 }
 else if(st.my_roll==null && st.opp_roll!=null){
 titleSlot = `<div class="roll-title">${t('rollTitle')}</div>`;
 footSlot = `<button class="btn primary roll-cta" id="rollBtn" onclick="window['${rollFn}']()">${t('rollBtn')}</button>`;
 }
else {
  // Decisive: both rolled, different -> winner line in the foot slot, no title.
  // No manual "Continue" button here -- the popup auto-advances on its own
  // (see the decisive/proceedFn timer in showFirstRollPopup below), so a
  // button that's redundant with the ~1.5s auto-close only invites a
  // pointless tap.
  const won = st.my_roll > st.opp_roll;
  footSlot = `<div class="roll-result ${won?'roll-win':'roll-lose'}">${won ? t('rollYouFirst') : t('rollOppFirst')}</div>`;
  }

 return `<div class="roll-stage">
 <div class="roll-title-slot">${titleSlot}</div>
 ${dieRow}
 <div class="roll-foot-slot">${footSlot}</div>
 </div>`;
}

// Called from each game's roll-phase block. Idempotent: reuses the existing
// overlay element (re-rendering its content from the new state) instead of
// stacking popups on every polling refresh.
function showFirstRollPopup(st, rollFn, rerollFn, opts){
 opts = opts || {};
 const code = opts.code || st.code || '';
 const solo = !!opts.solo;
 const proceedFn = (typeof opts.proceedFn === 'function') ? opts.proceedFn : null;

 const myRolled = st.my_roll != null;
 const oppRolled = st.opp_roll != null;
 const tie = myRolled && oppRolled && st.my_roll === st.opp_roll;
 const waiting = !solo && myRolled && !oppRolled;
 const decisive = myRolled && oppRolled && !tie;

 // Fresh roll (nothing thrown yet) -> (re)arm per-code guards for this game.
 if(st.my_roll==null && st.opp_roll==null){
 _rollPopupClosed[code] = false;
 _rollAutoRerollCount[code] = 0;
 }

 // PvP waiting guard: once closed (auto or manually) polling must not reopen.
 if(waiting && _rollPopupClosed[code]){
 return;
 }

 if(!_rollPopupEl || !_rollPopupEl.isConnected){
 _rollPopupEl = document.createElement('div');
 _rollPopupEl.className = 'overlay';
 _rollPopupEl.id = 'firstRollPopupOverlay';
 _rollPopupEl.setAttribute('role','dialog');
 _rollPopupEl.setAttribute('aria-modal','true');
 _rollPopupEl._onKey = (e)=>{
 if(e.key === 'Escape'){
 const s = _rollPopupEl && _rollPopupEl._st;
 const wait = !!(s && !s.solo && s.my_roll != null && s.opp_roll == null);
 if(wait) __rollPopupCloseWait();
 }
 };
 document.addEventListener('keydown', _rollPopupEl._onKey);
 document.body.appendChild(_rollPopupEl);
 }
 _rollPopupEl._st = st;
 // Only clear a pending proceed timer when switching to a DIFFERENT game's
 // popup. For the same code re-rendering the same decisive state (normal
 // polling), we must NOT clear it, or the auto-start would never fire.
 if(code !== _rollPopupCode && _rollProceedTimer){
 clearTimeout(_rollProceedTimer);
 _rollProceedTimer = null;
 _rollProceedScheduled = false;
 }
 _rollPopupCode = code;
 _rollPopupProceed = proceedFn;
 const popupSignature=JSON.stringify([code,st.my_roll,st.opp_roll,solo,rollFn,rerollFn]);
 if(_rollPopupEl._signature===popupSignature) return;
 _rollPopupEl._signature=popupSignature;
 _rollPopupEl.innerHTML = `<div class="modal roll-popup">${_rollPopupInner(st, rollFn, rerollFn, {solo, code})}</div>`;

 // Focus the primary action for keyboard users.
 const focusBtn = _rollPopupEl.querySelector('#rollBtn, #closeRollBtn');
 if(focusBtn) focusBtn.focus();

 // PvP waiting -> auto-close after a short beat (a Close button is offered).
 if(waiting){
 if(!_rollWaitScheduled){
 _rollWaitScheduled = true;
 _rollWaitTimer = setTimeout(()=>{
 _rollWaitScheduled = false;
 if(code) _rollPopupClosed[code] = true;
 closeFirstRollPopup();
 }, 1500);
 }
 } else {
 if(_rollWaitTimer){ clearTimeout(_rollWaitTimer); _rollWaitTimer = null; }
 _rollWaitScheduled = false;
 }

 // Auto-reroll on a tie when both sides have already rolled. Capped per code.
 if(tie){
 const count = _rollAutoRerollCount[code] || 0;
 if(count < 6 && !_rollRerollScheduled){
 _rollRerollScheduled = true;
 const codeAtSchedule = code;
 const fn = rerollFn;
 _rollRerollTimer = setTimeout(()=>{
 _rollRerollScheduled = false;
 _rollAutoRerollCount[codeAtSchedule] = (_rollAutoRerollCount[codeAtSchedule]||0) + 1;
 if(typeof window[fn] === 'function') window[fn]();
 }, 900);
 }
 } else {
 if(_rollRerollTimer){ clearTimeout(_rollRerollTimer); _rollRerollTimer = null; }
 _rollRerollScheduled = false;
 }

 // Decisive (both rolled, not a tie) and a proceed callback is provided:
 // auto-advance after a short beat so the game starts on its own (matching the
 // Poker/Checkers/Backgammon behaviour). No manual "Continue" button is shown
 // for any game -- the roll popup is purely informational and the game starts
 // itself. The timer is armed once per (code, decisive-resolution) and is NOT
 // cleared by re-entrant polling renders (only on a code change), so it always
 // fires even if refreshState re-enters this popup several times beforehand.
 if(decisive && proceedFn && !_rollProceedScheduled){
 _rollProceedScheduled = true;
 _rollProceedTimer = setTimeout(()=>{
 _rollProceedScheduled = false;
 if(_rollPopupCode === code) __rollPopupContinue();
 _rollProceedTimer = null;
 }, 1500);
 }
}

function closeFirstRollPopup(){
 if(_rollWaitTimer){ clearTimeout(_rollWaitTimer); _rollWaitTimer = null; }
 if(_rollRerollTimer){ clearTimeout(_rollRerollTimer); _rollRerollTimer = null; }
 if(_rollProceedTimer){ clearTimeout(_rollProceedTimer); _rollProceedTimer = null; }
 _rollWaitScheduled = false;
 _rollRerollScheduled = false;
 _rollProceedScheduled = false;
 if(_rollPopupEl){
 if(_rollPopupEl._onKey) document.removeEventListener('keydown', _rollPopupEl._onKey);
 _rollPopupEl.remove();
 _rollPopupEl = null;
 }
 _rollPopupCode = null;
 _rollPopupProceed = null;
}

// Continue button: mark the roll acknowledged (so it never reappears), close
// the popup, then run the game's proceed callback (e.g. ackRoll / refresh).
function __rollPopupContinue(){
 const code = _rollPopupCode;
 if(code) _rollAckShown[code] = true;
 const fn = _rollPopupProceed;
 closeFirstRollPopup();
 if(typeof fn === 'function') fn();
}

// PvP waiting "Close": remember that we already showed the waiting popup for
// this code so polling does not reopen it.
function __rollPopupCloseWait(){
 const code = _rollPopupCode;
 if(code) _rollPopupClosed[code] = true;
 closeFirstRollPopup();
}

// One-shot guard keyed by game code: mark the first-roll popup acknowledged
// so polling does not reopen it.
const _rollAckShown = {};
const _sbAutoAck = {};

// Confirm + leave a game that is simply abandoned on the server (checkers, backgammon):
// stop polling, forget the local game, hide its area, notify the server, show the menu.
function confirmSurrender({pollKey, endpoint, areaId, storageKey, getCode, clearState}){
 const msg = {ru:'Сдаться? Игра будет завершена.',uk:'Здатися? Гра буде завершена.',en:'Surrender? The game will end.'}[lang];
 confirmDialog(t('surrender')||'Surrender?', msg, () => {
 stopGamePoll(pollKey);
 const code = getCode();
 clearState();
 $(areaId).style.display='none';
 localStorage.removeItem(storageKey);
 api(endpoint,{uid:getUid(),code}).then(()=>showMainMenu());
 });
}

async function doFirstRoll(endpoint, codeVal, refreshFn, afterRoll, deferAck=false){
 const btn = document.getElementById('rollBtn');
 if(btn) btn.disabled = true;
 const spinEls = Array.from(document.querySelectorAll('#firstRollPopupOverlay .roll-die3d'));
 spinEls.forEach(d => { d.classList.remove('roll-die-pending'); d.classList.add('roll-die-spinning'); });
 try{ sfxRoll(); }catch(e){}
 const res = await api(endpoint, {uid:getUid(), code:codeVal});
 spinEls.forEach(d => d.classList.remove('roll-die-spinning'));
 if(res===null){ showRetry(t('error'), ()=>doFirstRoll(endpoint, codeVal, refreshFn, afterRoll, deferAck)); return; }
 await refreshFn();
 if(res && res.roll_resolved && !deferAck){ _rollAckShown[codeVal] = true; }
 if(res && res.needs_bot_turn && typeof afterRoll === 'function'){ afterRoll(res); }
}

async function doRerollFirst(endpoint, codeVal, refreshFn, afterRoll, deferAck=false){
 const btn = document.getElementById('rerollBtn');
 if(btn) btn.disabled = true;
 const spinEls = Array.from(document.querySelectorAll('#firstRollPopupOverlay .roll-die3d'));
 spinEls.forEach(d => { d.classList.add('roll-die-spinning'); });
 try{ sfxClick(); }catch(e){}
 const res = await api(endpoint, {uid:getUid(), code:codeVal});
 spinEls.forEach(d => d.classList.remove('roll-die-spinning'));
 if(res===null){ showRetry(t('error'), ()=>doRerollFirst(endpoint, codeVal, refreshFn, afterRoll, deferAck)); return; }
 await refreshFn();
 if(res && res.roll_resolved && !deferAck){ _rollAckShown[codeVal] = true; }
 if(res && res.needs_bot_turn && typeof afterRoll === 'function'){ afterRoll(res); }
}

function rollFirst(){ return doFirstRoll('/api/roll_first', gameCode, refreshState); }
function rerollFirst(){ return doRerollFirst('/api/reroll_first', gameCode, refreshState); }
async function ackRoll(){
 if(!state) return;
 _rollAckShown[gameCode] = true;
 // In solo, if the bot won the opening roll it owes its first shot. Take it
 // now (the dice-result screen has already been shown to the human).
 if(state.solo && state.phase==='playing'&& state.turn===2){
 const res = await api('/api/bot_opening_shot', {uid:getUid(), code:gameCode});
 if(res && res.ok){
 if(res.state){ state = res.state; updateUI(); }
 const bs = res.bot_shots;
 if(bs && bs.length){
 sbRenderOppHistory(bs);
 const last = bs[bs.length-1];
 if(state) state._lastOppShot = {r:last.r, c:last.c};
 }
 if(state.all_sunk||state.my_all_sunk){
 if(!document.querySelector('.overlay')){
 showResult('', state.all_sunk ? t('win') : t('lose'), state.all_sunk ? t('winDesc') : t('loseDesc'), state.strip, null, null, state.all_sunk?'win':'lose');
 }
 return;
 }
 return;
 }
 }
 if(state && state.phase==='playing'){ updateUI(); }
 else { await refreshState(); }
}
function ckRollFirst(){ return doFirstRoll('/api/checkers_roll_first', ckCode, ckRefreshState, ckAfterOpeningRoll); }
function ckRerollFirst(){ return doRerollFirst('/api/checkers_reroll_first', ckCode, ckRefreshState); }
function ckAfterOpeningRoll(res){
 if(res && res.needs_bot_turn) ckRunBotTurn();
}
function pdRollFirst(){ pdOppRollSpun=''; return doFirstRoll('/api/pd_roll_first', pdCode, pdRefreshState, pdAfterOpeningRoll, true); }
function pdRerollFirst(){ pdOppRollSpun=''; return doRerollFirst('/api/pd_reroll_first', pdCode, pdRefreshState, pdAfterOpeningRoll, true); }
function bgRollFirst(){ return doFirstRoll('/api/bg_roll_first', bgCode, bgRefreshState); }
function bgRerollFirst(){ return doRerollFirst('/api/bg_reroll_first', bgCode, bgRefreshState); }

let _soloStartPending=false;

function compressImage(dataUrl, maxW=800, quality=0.7){
 return new Promise(resolve => {
 const img = new Image();
 img.onload = () => {
 try {
 const c = document.createElement('canvas');
 let w = img.width, h = img.height;
 if(w > maxW || h > maxW){
 const ratio = Math.min(maxW/w, maxW/h);
 w = Math.round(w * ratio);
 h = Math.round(h * ratio);
 }
 c.width = w; c.height = h;
 const ctx = c.getContext('2d');
 ctx.drawImage(img, 0, 0, w, h);
 resolve(c.toDataURL('image/jpeg', quality));
 } catch(e){ resolve(dataUrl); }
 };
 // If the image cannot be decoded (e.g. an unsupported format like
 // HEIC), never leave the promise hanging — fall back to the raw
 // data URL so the upload can still proceed.
 img.onerror = () => resolve(dataUrl);
 img.src = dataUrl;
 });
}

function showLoadingOverlay(msg){
 const existing = document.querySelector('.loading-overlay');
 if(existing) existing.remove();
 const o = document.createElement('div');
 o.className = 'loading-overlay';
 o.innerHTML = `<div class="modal"><div class="spinner"></div><p>${msg || ''}</p></div>`;
 document.body.appendChild(o);
}

function hideLoadingOverlay(){
 const o = document.querySelector('.loading-overlay');
 if(o) o.remove();
}

const STRIP_LOADING_MSGS = {
 ru: { camera: 'Подготовка камеры…', process: 'Обработка фото…', create: 'Создание игры…', send: 'Отправка фото…'},
 uk: { camera: 'Підготовка камери…', process: 'Обробка фото…', create: 'Створення гри…', send: 'Надсилання фото…'},
 en: { camera: 'Preparing camera…', process: 'Processing photo…', create: 'Creating game…', send: 'Sending photo…'},
};

function showStripInfoOverlay(){
 const o = document.createElement('div');
 o.className = 'overlay';
 o.innerHTML = `
 <div class="modal">
 <p>${t('stripInfoDesc')}</p>
 <button class="btn strip-btn" style="width:100%;margin:4px 0" onclick="this.closest('.overlay').remove();captureAndUploadStake()">${t('stripStakeBtn')}</button>
 <button class="btn outline" style="width:100%;margin:4px 0" onclick="this.closest('.overlay').remove()">${t('close')}</button>
 </div>`;
 document.body.appendChild(o);
}

// Opens the camera/file picker and resolves with a compressed
// data-URL, or null if the user cancels.
function captureStripPhoto(){
 return new Promise((resolve) => {
 const input = document.createElement('input');
 input.type = 'file';
 input.accept = 'image/*';
 input.capture = 'environment';
 // `resolved` guards against the classic race in Telegram's WebView (most
 // visible on Android): the window can regain focus *before* the file
 // input's change event actually lands, especially for camera captures
 // that need a moment to encode the photo. The old code started a 600ms
 // "did they cancel?" timer on focus and called resolve(null) if change
 // hadn't fired yet -- but a Promise only resolves once, so if change
 // fired a moment later it was silently dropped and the upload never
 // happened (yet nothing told the user it failed). Now the timer is only
 // a *fallback* for a genuine cancel, it's much longer, and both paths
 // check `resolved` first so whichever settles first wins cleanly.
 let resolved = false;
 let opened = false;
 const finish = (value) => {
 if(resolved) return;
 resolved = true;
 window.removeEventListener('focus', onFocus);
 window.removeEventListener('blur', onBlur);
 resolve(value);
 };
 const onBlur = () => { opened = true; };
 const onFocus = () => {
 // Only treat a focus as "returned from the picker" if the picker
 // actually opened first (window blurred). Some browsers fire a stray
 // focus when the camera is launched, which must be ignored.
 if(!opened) return;
 // Give the file 'change'event a generous window to land before
 // deciding the user cancelled -- camera capture in particular can take
 // a couple seconds to hand the photo back on slower devices.
 setTimeout(() => finish(null), 2000);
 };
 window.addEventListener('blur', onBlur);
 window.addEventListener('focus', onFocus);
 input.onchange = async (e) => {
 const file = e.target.files[0];
 if(!file){finish(null);return}
 const reader = new FileReader();
 reader.onerror = () => finish(null);
 reader.onload = async (ev) => { finish(await compressImage(ev.target.result)); };
 reader.readAsDataURL(file);
 };
 input.click();
 });
}

// Captures a "stake" photo and uploads it before the game starts.
async function captureAndUploadStake(){
 const data = await captureStripPhoto();
 if(!data) return;
 showLoadingOverlay(STRIP_LOADING_MSGS[lang].send);
 const res = await api('/api/upload_stake',{uid:getUid(),code:gameCode,photo:data,lang:lang});
 hideLoadingOverlay();
 if(!(res&&res.ok)){ setStatus(t('error')); return; }
 // Flip the stake flag immediately so the action button switches to
 // "start" right away, independent of poll/refresh timing. The server
 // stays the source of truth via refreshState below.
 if(state){ state.strip_stake = true; updateUI(); }
 await refreshState();
}

function shareGame(){
 if(!gameCode) return;
 shareGameLink(gameCode);
}

async function shareGameLink(code){
 if(!botUsername){
 setStatus({ru:'Подготавливаем ссылку…',uk:'Готуємо посилання…',en:'Preparing link…'}[lang], '');
 await fetchBotInfo(2);
 if(!botUsername){showRetry({ru:'Не удалось получить данные бота',uk:'Не вдалося отримати дані бота',en:'Could not get bot details'}[lang],()=>shareGameLink(code));return;}
 }
 const link=`https://t.me/${botUsername}?startapp=${encodeURIComponent(code)}`;
 // Best option: an invite card with a "Play" button (Bot API 8.0 shareMessage).
 // The friend taps the button and lands straight in this game.
 if(await shareInviteCard(code)) return;
 const shareText={ru:'Сыграем? Нажми ссылку — игра откроется сразу:',uk:'Зіграємо? Натисни посилання — гра відкриється одразу:',en:'Let\'s play! Tap the link to open the game:'}[lang];
 const shareUrl=`https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent(shareText)}`;
 if(window.Telegram?.WebApp?.openTelegramLink){
 window.Telegram?.WebApp?.openTelegramLink?.(shareUrl);
 }else if(navigator.share){
 try{await navigator.share({url:link});}catch(e){promptDialog({ru:'Ссылка на игру',uk:'Посилання на гру',en:'Game link'}[lang], link, ()=>{});}
 }else if(navigator.clipboard){
 try{await navigator.clipboard.writeText(link); setStatus({ru:'Ссылка скопирована',uk:'Посилання скопійовано',en:'Link copied'}[lang], '');}
 catch(e){setStatus(t('error'), '');}
 }else{
 promptDialog({ru:'Ссылка на игру',uk:'Посилання на гру',en:'Game link'}[lang], link, ()=>{});
 }
}

let _inviteSharing=false;
async function shareInviteCard(code){
 const tg=window.Telegram?.WebApp;
 if(!tg?.shareMessage || (tg.isVersionAtLeast && !tg.isVersionAtLeast('8.0'))) return false;
 if(_inviteSharing) return true;
 _inviteSharing=true;
 try{
  const res=await api('/api/prepare_invite',{code});
  if(!res?.ok || !res.id) return false;
  await new Promise(resolve=>{
   const timer=setTimeout(resolve,30000); // never leave the button locked
   try{ tg.shareMessage(res.id, ()=>{clearTimeout(timer);resolve();}); }catch(e){ clearTimeout(timer); resolve(); }
  });
  return true;
 }catch(e){ return false; }
 finally{ _inviteSharing=false; }
}

function copyToClipboard(text, msg){
 if(navigator.clipboard){
 navigator.clipboard.writeText(text).then(()=>{
 if(msg) setStatus('OK '+ msg, '');
 }).catch(()=>{ if(msg) setStatus('OK '+ msg, ''); });
 } else if(msg) {
 setStatus('OK '+ msg, '');
 }
}

async function joinByCode(code){
 try{ if(typeof dkSeq!=='undefined') dkSeq++; if(typeof dkPendingResult!=='undefined') dkPendingResult=null; }catch(e){}
 const joinSeq = (typeof dkSeq!=='undefined') ? dkSeq : 0;
 const resolveRes = await api('/api/resolve_code', {code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(resolveRes===null){
 showRetry(t('error'), ()=>joinByCode(code));
 return;
 }
 if(!resolveRes || !resolveRes.ok){
 setStatus(t('joinError'), '');
 return;
 }
 const gameType = resolveRes.game;
 if(gameType === 'sea_battle'){
 const res = await api('/api/join', {uid: getUid(), code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(res===null){ showRetry(t('error'), ()=>joinByCode(code)); return; }
 if(!res || !res.ok){ setStatus(t('joinError')); return; }
 gameCode = code;
 if(state) state._lastOppShot=null;
 localStorage.setItem('sb_game', code);
 $('actions').innerHTML = '';
 await refreshState();
 startGamePoll('sea_battle', code, refreshState);
 } else if(gameType === 'poker_dice'){
 const res = await api('/api/pd_join', {uid: getUid(), code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(res===null){ showRetry(t('error'), ()=>joinByCode(code)); return; }
 if(!res || !res.ok){ setStatus(t('joinError')); return; }
 pdCode = code;
 localStorage.setItem('pd_game', code);
 $('actions').innerHTML = '';
 pdShowGame(res.state);
 startGamePoll('poker_dice', code, pdRefreshState);
 } else if(gameType === 'checkers'){
 const res = await api('/api/checkers_join', {uid: getUid(), code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(res===null){ showRetry(t('error'), ()=>joinByCode(code)); return; }
 if(!res || !res.ok){ setStatus(t('joinError')); return; }
 ckCode = code;
 localStorage.setItem('ck_game', code);
 $('actions').innerHTML = '';
 ckShowGame(res.state);
 startGamePoll('checkers', code, ckRefreshState);
 } else if(gameType === 'backgammon'){
 const res = await api('/api/bg_join', {uid: getUid(), code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(res===null){ showRetry(t('error'), ()=>joinByCode(code)); return; }
 if(!res || !res.ok){ setStatus(t('joinError')); return; }
 bgCode = code;
 localStorage.setItem('bg_game', code);
 $('actions').innerHTML = '';
 bgShowGame(res.state);
 startGamePoll('backgammon', code, bgRefreshState);
 } else if(gameType === 'durak'){
 const res = await api('/api/durak_join', {code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(res===null){ showRetry(t('error'), ()=>joinByCode(code)); return; }
 if(!res || !res.ok){ setStatus(t('joinError')); return; }
 dkCode = code;
 localStorage.setItem('dk_game', code);
 $('actions').innerHTML = '';
 dkShowGame(res.state);
 startGamePoll('durak', code, dkRefreshState);
 } else if(gameType === 'filler'){
 const res = await api('/api/filler_join', {uid:getUid(), code});
 if(typeof dkSeq!=='undefined' && dkSeq!==joinSeq) return;
 if(res===null){ showRetry(t('error'), ()=>joinByCode(code)); return; }
 if(!res || !res.ok){ setStatus(t('joinError')); return; }
 flCode=code;
 localStorage.setItem('fill_game',code);
 $('actions').innerHTML='';
 fillerOpenState(res.state);
 startGamePoll('filler', code, fillerRefreshState);
 }
}

async function universalJoinGame(){
 promptDialog(t('joinTitle'), t('joinPlaceholder'), (code)=>{
 if(code) joinByCode(code.toUpperCase());
 });
}

const _polls = {};
let _pollFailStreak = {};
let _pollInterval = {};
let _pollMeta = {};
let _pollInFlight = {};
let _connDotEl = null;

// (Re)start a type's poll interval at a specific delay. The captured `code`
// and `refreshFn` come from the arguments so a restarted interval uses the
// latest known code/meta.
function _restartPoll(type, code, refreshFn, iv){
 if(_polls[type]) clearInterval(_polls[type]);
 _pollInterval[type] = iv;
 _polls[type] = setInterval(async () => {
 if(!code){ stopGamePoll(type); return; }
 if(_pollInFlight[type])return;
 _pollInFlight[type]=true;
 try{await refreshFn();}finally{_pollInFlight[type]=false;}
 }, iv);
}

function startGamePoll(type, code, refreshFn){
 stopGamePoll(type);
 _pollMeta[type] = { code, refreshFn };
 _restartPoll(type, code, refreshFn, _pollInterval[type] || 2000);
}
function stopGamePoll(type){
 if(_polls[type]){ clearInterval(_polls[type]); delete _polls[type]; }
 delete _pollMeta[type];
 delete _pollInterval[type];
 delete _pollFailStreak[type];
}
function stopAllPolls(){ for(const k in _polls) stopGamePoll(k); }

// Pause/resume all active game polls when the tab/WebApp becomes hidden or
// visible again. Clearing the interval while hidden avoids wasted requests (and
// the exponential backoff that kicks in after 3+ failures). On resume we
// restart each poll safely; a visibility bounce shorter than one second does
// not trigger an extra request on top of the regular interval.
function pauseAllPolls(){
 let paused=false;
 for(const type in _pollMeta){
 if(_polls[type]){ clearInterval(_polls[type]); delete _polls[type]; paused=true; }
 }
 if(paused) _pollsPausedAt=Date.now();
}
let _pollsPausedAt=0;
function resumeAllPolls(){
 if(!_pollsPausedAt || document.hidden) return;
 const shouldRefresh=Date.now()-_pollsPausedAt>=1000;
 _pollsPausedAt=0;
 for(const type in _pollMeta){
 const meta = _pollMeta[type];
 if(!meta) continue;
 // Resume the saved timer directly. startGamePoll() is a fresh-game path and
 // calls stopGamePoll(), which intentionally clears backoff state.
 if(!_polls[type])_restartPoll(type, meta.code, meta.refreshFn, _pollInterval[type] || 2000);
 if(shouldRefresh) try{ meta.refreshFn(); }catch(e){}
 }
}

function currentCodeFor(t){ return _pollMeta[t] ? _pollMeta[t].code : null; }
function currentRefreshFor(t){ return _pollMeta[t] ? _pollMeta[t].refreshFn : null; }

// Reflect connectivity in the header dot. ok=true -> green, ok=false -> red.
function setConnDot(ok){
 if(!_connDotEl) _connDotEl = document.getElementById('connDot');
 if(_connDotEl){
 _connDotEl.textContent = ok ? '': '';
 _connDotEl.classList.toggle('off', !ok);
 }
}

// Track per-type poll outcomes and apply exponential backoff after repeated
// failures (3+ consecutive misses), returning to 2000ms once a poll succeeds.
function notePollResult(type, ok){
 if(ok){
 _pollFailStreak[type] = 0;
 const iv = _pollInterval[type] || 2000;
 if(iv !== 2000 && _pollMeta[type]){
 _restartPoll(type, currentCodeFor(type), currentRefreshFor(type), 2000);
 }
 } else {
 _pollFailStreak[type] = (_pollFailStreak[type] || 0) + 1;
 if(_pollFailStreak[type] >= 3){
 const streak = _pollFailStreak[type] - 3;
 const iv = Math.min(2000 * Math.pow(2, streak), 30000);
 if(_pollMeta[type]) _restartPoll(type, currentCodeFor(type), currentRefreshFor(type), iv);
 }
 }
}

let _lastSBSig=null; // last serialized state signature for poll dedup
let _sbRefreshing=false; // in-flight guard so a slow poll can't overlap
let _sbShooting=false; // in-flight guard so a second /api/shoot can't fire while one is pending
let _stripPhotoWaitTimer=null, _ckBotOpening=false, _bgBotOpening=false;
// True while a rematch on the same code is pending, so the finished-game
// cleanup (stop polling / drop saved code) is skipped until the new round
// actually starts.
let rematchPending=false;

function showMainMenu(){
 // Invalidate in-flight Durak requests when leaving the game screen.
 try{ if(typeof dkSeq!=='undefined') dkSeq++; if(typeof dkPendingResult!=='undefined') dkPendingResult=null; }catch(e){}
 hideAllGameAreas();
 if(_stripPhotoWaitTimer){clearTimeout(_stripPhotoWaitTimer);_stripPhotoWaitTimer=null;}
 gameMessageQueue=[];
 document.querySelectorAll('.overlay').forEach(o=>o.remove()); // clear stray modal if a nav happens while one is open
 closeFirstRollPopup();
 currentGameType=null; setHelpVisible(false);
 currentScreen='menu';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.hide(); }catch(e){}
 stripUnlocked=false; _stripTaps=0; syncTopControlLabels();
 setStripLockVisible(false);
 delete _rollAckShown[gameCode];
 $('ownBoardWrap').classList.add('hidden');
 $('oppBoardWrap').classList.add('hidden');
 gameCode=null;state=null;
 pdCode=null;pdState=null;
 ckCode=null;ckState=null;
 bgCode=null;bgState=null;
 const sbOpp=$('sbOppHistory'); if(sbOpp) sbOpp.innerHTML='';
 bgCode=null;bgState=null;
 dkCode=null;dkState=null;
 flCode=null;flState=null;
 stopAllPolls();
 // Note: saved game codes (sb_game/pd_game/ck_game/fill_game) are intentionally
 // NOT cleared here anymore — quitting a game only minimizes it, so it must
 // stay resumable from the active-games bar below.
 $('pdArea').style.display='none';
 $('ckArea').style.display='none';
 document.title = t('seaBattle');
 $('gameInfo').textContent='';
 renderPlayerName();
 $('header').classList.remove('in-game');
 document.querySelectorAll('.board').forEach(b => b.classList.remove('my-turn'));
 ensureStatusFirst();
 setStatus('');
 var lb=$('langBar');if(lb)lb.style.display='flex';
 $('actions').className='btn-row stack';
 const AR = `role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}"`;
 $('actions').innerHTML=`
 <div id="activeGamesContainer"></div>
 <div class="game-grid">
 <div class="game-card" ${AR} aria-label="${t('seaBattle')}" onclick="showSeaBattleMenu()" style="margin-bottom:8px">
 <img src="/static/sb-navy.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name" style="color:var(--accent-primary)">${t('seaBattle')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('pdTitle')}" onclick="showPokerDice()" style="margin-bottom:8px">
 <img src="/static/pd-green.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name" style="color:var(--pd-accent)">${t('pdTitle')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('checkers')}" onclick="showCheckers()" style="margin-bottom:8px">
 <img src="/static/checkers-icon.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name" style="color:var(--ck-accent)">${t('checkers')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('backgammon')}" onclick="showBackgammon()" style="margin-bottom:8px">
 <img src="/static/backgammon-icon.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name" style="color:var(--bg-accent)">${t('backgammon')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('durak')}" onclick="showDurak()" style="margin-bottom:8px">
 <img src="/static/durak-icon.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name" style="color:var(--durak-accent)">${t('durak')}</div>
 </div>
 <div class="game-card" ${AR} aria-label="${t('filler')}" onclick="showFiller()" style="margin-bottom:8px">
 <img src="/static/filler-icon.svg?v=${ASSET_V}" class="card-icon" alt="">
 <div class="name" style="color:var(--accent-primary)">${t('filler')}</div>
 </div>
 </div>
 `;
 fetchActiveGames();
}

function showMenu(){ showMainMenu(); }

function showHelp(){
 let game=currentGameType;
 let body;
 const previousScreen=currentScreen;
 currentScreen='help';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.show(); }catch(e){}
 if(!game){
 body={ru:'Откройте игру, чтобы увидеть правила',uk:'Відкрийте гру, щоб побачити правила',en:'Open a game to see the rules'}[lang];
 } else if(game==='sea_battle'){
 body=t('rulesSeaBattle');
 } else if(game==='poker_dice'){
 body=t('rulesPokerDice');
 } else if(game==='checkers'){
 body=t('rulesCheckers');
 } else if(game==='durak'){
 body=t('rulesDurak');
 } else if(game==='filler'){
 body=t('rulesFiller');
 } else {
 body=t('rulesBackgammon');
 }
 const returnFocus=document.activeElement;
 const o=document.createElement('div'); o.className='overlay';
 o.setAttribute('role','dialog'); o.setAttribute('aria-modal','true'); o.setAttribute('aria-label',t('rules'));
 o.id='helpOverlay';
 o.innerHTML=`<div class="modal"><h2>? ${t('rules')}</h2><p style="white-space:pre-line">${body}</p>
 <button class="btn primary" style="width:100%;margin:6px 0" id="helpClose">${t('close')||'Закрыть'}</button></div>`;
 document.body.appendChild(o);
 const cb=o.querySelector('#helpClose');
 cb.focus();
 const closeHelp=()=>{o.remove();currentScreen=previousScreen;if(returnFocus && returnFocus.isConnected)returnFocus.focus();};
 cb.onclick=closeHelp;
 o.addEventListener('keydown',(e)=>{
 if(e.key==='Escape'){ e.preventDefault(); closeHelp(); return; }
 if(e.key==='Tab'){
 const f=[cb], first=f[0], last=f[f.length-1];
 if(e.shiftKey && document.activeElement===first){ e.preventDefault(); last.focus(); }
 else if(!e.shiftKey && document.activeElement===last){ e.preventDefault(); first.focus(); }
 }
 });
}

// ---- Player stats (winrate + recent match history) -------------------------
const STATS_GAME_LABEL = {sea_battle:'seaBattle', poker_dice:'pdTitle', checkers:'checkers', backgammon:'backgammon', durak:'durak', filler:'filler'};
const STATS_GAME_ICON = {sea_battle:'', poker_dice:'', checkers:'', backgammon:'', durak:'🃏', filler:'🟩'};
const STATS_RESULT_LABEL = {win:'statsResWin', loss:'statsResLoss', draw:'statsResDraw'};

let _lastStats=null;
async function showStats(){
 document.querySelectorAll('.overlay').forEach(o=>o.remove()); // clear stray modal if a nav happens while one is open
 currentGameType=null; setHelpVisible(false);
 currentScreen='stats';
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.show(); }catch(e){}
 var lb=$('langBar');if(lb)lb.style.display='none';
 setStripLockVisible(false);
 hideAllGameAreas();
 document.title = t('statsTitle');
 setStatus('' + t('statsTitle'));
 $('gameInfo').textContent='';
 $('header').classList.remove('in-game');
 ensureStatusFirst();
 $('actions').className='btn-col';
 $('actions').innerHTML = `<div class="stats-loading" role="status" aria-live="polite"><span>${{ru:'Загрузка статистики…',uk:'Завантаження статистики…',en:'Loading statistics…'}[lang]}</span><div class="stats-skeleton-summary"></div><div class="stats-skeleton-row"></div><div class="stats-skeleton-row"></div></div>`;
 const res = await api('/api/stats', {uid:getUid()});
 if(res===null){
 showRetry(t('error'), ()=>showStats());
 return;
 }
 if(!res || !res.ok){
 showRetry(t('error'), ()=>showStats());
 $('actions').innerHTML = `<button class="btn outline quit-btn" onclick="showMainMenu()">${t('quit')}</button>`;
 return;
 }
 renderStats(res.stats);
}

const _statsNumberFormatters=Object.create(null);
function statsNumberFormatter(locale=lang){
 return _statsNumberFormatters[locale]||(_statsNumberFormatters[locale]=new Intl.NumberFormat(locale));
}
function renderStats(st){
 _lastStats=st;
 const formatNumber = statsNumberFormatter(lang);
 const winrateStr = st.winrate==null ? '—': formatNumber.format(st.winrate)+'%';
 let html = `
 <div class="stats-summary">
 <div class="stats-big">${winrateStr}</div>
 <div class="stats-big-label">${t('statsWinrate')}</div>
 <div class="stats-row">
 <div class="stats-cell win"><b>${formatNumber.format(st.wins)}</b><span>${t('statsWins')}</span></div>
 <div class="stats-cell loss"><b>${formatNumber.format(st.losses)}</b><span>${t('statsLosses')}</span></div>
 <div class="stats-cell draw"><b>${formatNumber.format(st.draws)}</b><span>${t('statsDraws')}</span></div>
 </div>
 <div class="stats-total">${t('statsTotal')}: ${formatNumber.format(st.total)}</div>
 </div>`;
 html += `<h3 class="stats-hist-title">${t('statsHistory')}</h3>`;
 if(!st.history || !st.history.length){
 html += `<div class="stats-empty">${t('statsNoGames')}</div>`;
 } else {
 html += '<div class="stats-history">';
 for(const h of st.history.slice(0,20)){
 const icon = STATS_GAME_ICON[h.game] || '';
 const gname = t(STATS_GAME_LABEL[h.game] || h.game);
 const resLabel = t(STATS_RESULT_LABEL[h.result] || h.result);
 html += `<div class="stats-hist-row ${h.result}"><span class="stats-hist-icon">${icon}</span><span class="stats-hist-name">${gname}</span><span class="stats-hist-result ${h.result}">${resLabel}</span></div>`;
 }
 html += '</div>';
 }
 html += `<button class="btn danger" style="margin-top:12px" onclick="resetStats()"> ${t('resetStats') || 'Reset statistics'}</button>`;
 html += `<button class="btn outline quit-btn" style="margin-top:12px" onclick="showMainMenu()">${t('quit')}</button>`;
 $('actions').innerHTML = html;
}

function resetStats(){
 confirmDialog(t('resetStats'), t('resetStatsConfirm'), ()=>{
 api('/api/reset_stats', {uid:getUid()}).then(res=>{
 if(res && res.ok){ renderStats(res.stats); }
 else { showResult('', t('resetStats'), t('resetStatsFailed'), false); }
 }).catch(()=>showResult('', t('resetStats'), t('resetStatsFailed'), false));
 }, t('resetStats'), t('cancel'));
 return;
}

let gameDifficulty = 4;
(function(){ const d = localStorage.getItem('sb_diff'); if(d==='2'||d==='4') gameDifficulty = +d; })();
function getDifficulty(){ return gameDifficulty===2 ? 2 : 4; }
function setDifficulty(v){ gameDifficulty = (v===2?2:4); try{localStorage.setItem('sb_diff', String(gameDifficulty));}catch(e){} }
let stripUnlocked=false; let _stripTaps=0, _stripLastTap=0;

let playerName = localStorage.getItem('sb_name') || '';
function getPlayerName(){
 if(playerName) return playerName;
 try{ const fn = window.Telegram?.WebApp?.initDataUnsafe?.user?.first_name; if(fn) return fn; }catch(e){}
 return '';
}
function renderPlayerName(){
 // player name hidden
}
function savePlayerName(v){
 playerName = (v||'').trim().slice(0,24);
 try{ savePreference('sb_name', playerName); }catch(e){}
 renderPlayerName();
}

function tapStripLock(){
 const now=Date.now();
 if(now-_stripLastTap>1800)_stripTaps=0; // reset if gap between taps > 1.8s (not "normal pace")
 _stripLastTap=now; _stripTaps++;
 const btn=document.getElementById('stripLockBtn');
 if(_stripTaps>=5){
 stripUnlocked=true; _stripTaps=0;
 if(btn)btn.classList.add('strip-unlocked');
 syncTopControlLabels();
 const c=document.getElementById('stripCard'); if(c)c.style.display='';
 } else if(btn){
 btn.classList.remove('strip-unlocked');
 }
}

function setStripLockVisible(v){
 const b=document.getElementById('stripLockBtn');
 if(b)b.style.display = v ? '': 'none';
}

// Tracks which game-selection screen the user is currently on (null once a
// game is actually started or on any non-selection screen). Drives the ?
// help button so it only shows on the four selection screens.
let currentGameType = null;
let currentScreen = 'menu';
window.__sbBack = function(){
 const helpClose=document.querySelector('#helpOverlay #helpClose');
 if(helpClose){helpClose.click();return;}
 if(currentScreen==='settings'){document.querySelector('#settingsOverlay .settings-close')?.click();return;}
 if(currentScreen==='menu'){
 try{ if(typeof window.Telegram!=='undefined'&& window.Telegram.WebApp && window.Telegram.WebApp.BackButton) window.Telegram.WebApp.BackButton.hide(); }catch(e){}
 return;
 }
 showMainMenu();
};
function setHelpVisible(v){
 const b=document.getElementById('helpBtn');
 if(b) b.style.display = v ? '': 'none';
}

async function sendOpponentMessage(game='sea_battle', code=gameCode, gameState=state){
 if(!gameState || gameState.solo || !code)return;
 promptDialog(t('message'), t('messagePrompt'), (message)=>{
 if(!message) return;
 const text = message.trim();
 if(!text)return;
 api('/api/message_opponent',{uid:getUid(),code,message:text,game}).then(res=>{
 setStatus(res && res.ok ? t('messageSent') : t('messageError'), res && res.ok ? '': 'battle');
 });
 },280);
}

let _activeResultOverlay=null;
function showResult(icon,title,desc,strip,playAgainFn,playAgainLabel,outcome='neutral'){
 closeFirstRollPopup();
 const resultKey=JSON.stringify([icon,title,desc,!!strip,playAgainFn||null,playAgainLabel||null,outcome]);
 if(_activeResultOverlay?.isConnected && _activeResultOverlay.dataset.resultKey===resultKey)return;
 if(_activeResultOverlay?.isConnected)_activeResultOverlay.remove();
 const returnFocus=document.activeElement;
 setStripLockVisible(false);
 currentGameType=null; setHelpVisible(false);
 stripUnlocked=false; syncTopControlLabels();
 const o=document.createElement('div');
 o.className='overlay';
 o.dataset.resultKey=resultKey;
 _activeResultOverlay=o;
 const won = outcome==='win';
 if(outcome==='win')sfxWin();else if(outcome==='lose')sfxLose();

 if(strip && outcome==='lose'){
 // The loser's stake photo was already committed (and
 // delivered to the winner) before the game started.
 o.innerHTML=`
 <div class="modal">
 <div class="result-icon"></div>
 <h2>${title}</h2>
 <p>${desc}</p>
 <button class="btn success" style="margin:4px 0;width:100%" onclick="this.closest('.overlay').remove();requestRematch()"> ${t('rematchLose')}</button>
 <button class="btn outline quit-btn" style="margin:4px 0;width:100%" onclick="this.closest('.overlay').remove();showMenu()">${t('quit')}</button>
 </div>`;
 document.body.appendChild(o);
 wireModalDialog(o,title,returnFocus);
 return;
 }

 if(strip && outcome==='win'){
 const photo = state && (state.opp_stake || state.strip_photo) ? (state.opp_stake || state.strip_photo) : null;
 o.innerHTML=`
 <div class="modal">
 <div class="result-icon"></div>
 <h2>${title}</h2>
 <p>${desc}</p>
 ${photo ? `<img src="${photo}" style="max-width:90%;max-height:320px;border-radius:8px;margin:12px auto;display:block;object-fit:contain">` : ''}
 <button class="btn success" style="margin-top:8px" onclick="this.closest('.overlay').remove();requestRematch()"> ${t('rematchWin')}</button>
 <button class="btn outline" style="margin-top:8px" onclick="this.closest('.overlay').remove();showMenu()">${t('quit')}</button>
 </div>`;
 document.body.appendChild(o);
 wireModalDialog(o,title,returnFocus);
 return;
 }

 // Non-strip results (sea battle and the other games that reuse this modal).
 // Sea battle defaults to a same-code rematch; other games pass their own
 // "play again" action so they don't call the sea-battle rematch endpoint.
 const paFn = playAgainFn || 'requestRematch()';
 const paLabel = playAgainLabel || (won ? t('rematchWin') : t('rematchLose'));
 o.innerHTML=`
 <div class="modal">
 <div class="result-icon">${icon}</div>
 <h2>${title}</h2>
 <p>${desc}</p>
 ${outcome==='neutral'?'':`<button class="btn success" style="margin-top:8px" onclick="this.closest('.overlay').remove();${paFn}">${paLabel}</button>`}
 <button class="btn outline" style="margin-top:8px" onclick="this.closest('.overlay').remove();showMenu()">${t('quit')}</button>
 </div>`;
 document.body.appendChild(o);
 wireModalDialog(o,title,returnFocus);
}

async function leaveGame(surrender){
 closeFirstRollPopup();
 stripUnlocked=false; syncTopControlLabels();
 delete _rollAckShown[gameCode];
 if(surrender){
 const msg = {ru:'Сдаться? Игра будет завершена.',uk:'Здатися? Гра буде завершена.',en:'Surrender? The game will end.'}[lang];
 confirmDialog(t('surrender')||'Surrender?', msg, ()=>{
 stopGamePoll('sea_battle');
 const _code = gameCode;
 localStorage.removeItem('sb_game');
 gameCode=null;if(state) state._lastOppShot=null;state=null;
 $('ownBoardWrap').classList.add('hidden');
 $('oppBoardWrap').classList.add('hidden');
 api('/api/surrender',{uid:getUid(),code:_code});
 showMainMenu();
 });
 return;
 }
 // Clear poll timer BEFORE any async operation to prevent refreshState/updateUI from re-showing boards
 stopGamePoll('sea_battle');
 const _code = gameCode;
 if(surrender) localStorage.removeItem('sb_game');
 gameCode=null;if(state) state._lastOppShot=null;state=null;
 // Hide boards BEFORE clearing other game data to ensure UI consistency
 $('ownBoardWrap').classList.add('hidden');
 $('oppBoardWrap').classList.add('hidden');
 if(surrender){
 await api('/api/surrender',{uid:getUid(),code:_code});
 }
 showMainMenu();
}

const AG_ICONS={sea_battle:['sb-navy.svg','seaBattle'],poker_dice:['pd-green.svg','pdTitle'],checkers:['checkers-icon.svg','checkers'],backgammon:['backgammon-icon.svg','backgammon'],durak:['durak-icon.svg','durak'],filler:['filler-icon.svg','filler']};
function agInfo(type){
 const [icon,key]=AG_ICONS[type]||['',''];
 return '<div class="info"><img class="ag-icon" src="/static/'+icon+'?v='+ASSET_V+'" alt=""><span class="ag-name">'+t(key)+'</span></div>';
}

async function fetchActiveGames(offset=0){
 const cont=$('activeGamesContainer');
 if(!cont)return;
 const res=await api('/api/active_games',{uid:getUid(),offset});
 if(!res||!res.ok||!res.games||!res.games.length){
 cont.innerHTML='';
 return;
 }
 var html='<div class="active-games"><h3>'+t('activeGames')+'</h3>';
 for(const g of res.games){
 // Durak: a player already out of a 3-4 seat game has nothing to surrender.
 const exitBtn=g.can_surrender===false ? '' : '<button class="active-game-exit" aria-label="'+{ru:'Сдаться',uk:'Здатися',en:'Surrender'}[lang]+'" title="'+{ru:'Сдаться',uk:'Здатися',en:'Surrender'}[lang]+'" onclick="event.stopPropagation();abandonGame(\''+g.type+'\',\''+g.code+'\')">x</button>';
 if(g.type==='sea_battle'){
 var badge=g.my_turn?'<span class="badge playing"> '+t('yourTurn')+'</span>':'<span class="badge"> '+{ru:'ожидание…',uk:'очікування…',en:'waiting…'}[lang]+'</span>';
 html+='<div class="active-game-row" onclick="resumeSB(\''+g.code+'\')">'+agInfo(g.type)+''+badge+exitBtn+'</div>';
 }
 else if(g.type==='poker_dice'){
 var badge=g.my_turn?'<span class="badge playing"> '+t('yourTurn')+'</span>':'<span class="badge"> '+{ru:'ожидание…',uk:'очікування…',en:'waiting…'}[lang]+'</span>';
 html+='<div class="active-game-row" onclick="resumePd(\''+g.code+'\')">'+agInfo(g.type)+''+badge+exitBtn+'</div>';
 }
 else if(g.type==='checkers'){
 var badge=g.my_turn?'<span class="badge playing"> '+t('yourTurn')+'</span>':'<span class="badge"> '+{ru:'ожидание…',uk:'очікування…',en:'waiting…'}[lang]+'</span>';
 html+='<div class="active-game-row" onclick="resumeCk(\''+g.code+'\')">'+agInfo(g.type)+''+badge+exitBtn+'</div>';
 }
 else if(g.type==='backgammon'){
 var badge=g.my_turn?'<span class="badge playing"> '+t('bgYourTurn')+'</span>':'<span class="badge"> '+{ru:'ожидание…',uk:'очікування…',en:'waiting…'}[lang]+'</span>';
 html+='<div class="active-game-row" onclick="resumeBg(\''+g.code+'\')">'+agInfo(g.type)+''+badge+exitBtn+'</div>';
 }
 else if(g.type==='durak'){
 var badge=g.my_turn?'<span class="badge playing"> '+t('yourTurn')+'</span>':'<span class="badge"> '+{ru:'ожидание…',uk:'очікування…',en:'waiting…'}[lang]+'</span>';
 html+='<div class="active-game-row" onclick="resumeDk(\''+g.code+'\')">'+agInfo(g.type)+''+badge+exitBtn+'</div>';
 }
 else if(g.type==='filler'){
 var fillerBadge=g.phase==='waiting'?t('fillerWaiting'):g.my_turn?t('fillerYourTurn'):t('fillerOpponentTurn');
 var badge=g.phase==='playing'&&g.my_turn?'<span class="badge playing"> '+fillerBadge+'</span>':'<span class="badge"> '+fillerBadge+'</span>';
 html+='<div class="active-game-row" onclick="resumeFiller(\''+g.code+'\')">'+agInfo(g.type)+''+badge+exitBtn+'</div>';
 }
 }
 if(offset>0) html+=`<button class="btn outline" onclick="fetchActiveGames(${Math.max(0,offset-25)})">${{ru:'Назад',uk:'Назад',en:'Previous'}[lang]}</button>`;
 if(offset+res.games.length<res.total) html+=`<button class="btn outline" onclick="fetchActiveGames(${offset+25})">${{ru:'Далее',uk:'Далі',en:'Next'}[lang]}</button>`;
 html+='</div>';
 cont.innerHTML=html;
 cont.querySelectorAll('.active-game-row').forEach(row=>{
  row.setAttribute('role','button'); row.tabIndex=0;
  row.addEventListener('keydown',e=>{if(e.target===row&&(e.key==='Enter'||e.key===' ')){e.preventDefault();row.click();}});
 });
}

async function abandonGame(type, code){
 if(!code) return;
 confirmDialog(t('surrender'),{ru:'Сдаться и завершить партию?',uk:'Здатися та завершити партію?',en:'Surrender and end this game?'}[lang],()=>confirmAbandonGame(type,code));
}
async function confirmAbandonGame(type, code){
 let endpoint = null;
 if(type==='poker_dice') endpoint='/api/pd_surrender';
 else if(type==='sea_battle') endpoint='/api/surrender';
 else if(type==='checkers') endpoint='/api/checkers_surrender';
 else if(type==='backgammon') endpoint='/api/bg_surrender';
 else if(type==='durak') endpoint='/api/durak_surrender';
 else if(type==='filler') endpoint='/api/filler_surrender';
 if(!endpoint) return;
 const key = type==='poker_dice'?'pd_game':type==='sea_battle'?'sb_game':type==='checkers'?'ck_game':type==='durak'?'dk_game':type==='filler'?'fill_game':'bg_game';
 const body={uid:getUid(), code:code};
 if(type==='durak'){
 // Never use a global dkState here: the active-games bar works after the
 // Durak screen was minimised, and may show several different codes.
 for(let attempt=0;attempt<2;attempt++){
 const fresh=await api('/api/durak_state',{code});
 if(!fresh || !fresh.ok || !fresh.state){
 if(fresh===null){ showRetry(t('error'),()=>confirmAbandonGame(type,code)); return; }
 setStatus(t('joinError')); return;
 }
 body.revision=fresh.state.revision;
 const durakRes=await api(endpoint, body);
 if(durakRes && durakRes.ok){
 if(localStorage.getItem(key)===code) localStorage.removeItem(key);
 fetchActiveGames();
 return;
 }
 if(durakRes && durakRes.error==='stale_revision' && attempt===0) continue;
 setStatus(apiErrorMessage(durakRes && durakRes.error));
 return;
 }
 return;
 }
 const res=await api(endpoint, body);
 if(!res || !res.ok){showRetry(t('error'),()=>confirmAbandonGame(type,code));return;}
 if(localStorage.getItem(key)===code) localStorage.removeItem(key);
 fetchActiveGames();
}

function resumeCk(code){
  currentGameType=null; setHelpVisible(false); setStripLockVisible(false);
  ckCode=code;
  localStorage.setItem('ck_game',code);
  $('actions').innerHTML='';
  _lastCKSig=null; _lastCKBoardSig=null; currentScreen='checkers';
  try{window.Telegram?.WebApp?.BackButton?.show();}catch(e){}
  // Reset ckArea visibility
  if($('ckArea')) $('ckArea').style.display='';
  // Reset the bot opening flag so the game renders correctly
  _ckBotOpening=false;
  // Note: _rollAckShown[code] is NOT reset here - the guard in ckShowGame
  // (st.phase !== 'playing') prevents showing the dice popup on resume
  // if the game is already in the playing phase
  ckRefreshState();
  setTimeout(()=>startGamePoll('checkers', ckCode, ckRefreshState),500);
}
function tryReconnect(){
  showMenu();
 fetchBotInfo();
}

lang = detectLang();
setLang(lang);
initTheme();
renderPlayerName();
// Invite code from the launch URL. Telegram puts the start parameter into the
// URL as tgWebAppStartParam (hash or query) before its SDK is loaded; the bot's
// /start CODE button passes it as ?startapp=CODE.
function readStartParamFromUrl(){
 for(const raw of [location.hash.replace(/^#/,''), location.search.replace(/^\?/,'')]){
  try{
   const p=new URLSearchParams(raw);
   const v=p.get('tgWebAppStartParam')||p.get('startapp');
   if(v) return v;
  }catch(e){}
 }
 return '';
}
let _startParamHandled=false;
async function handleStartParam(){
 if(_startParamHandled) return;
 let code=readStartParamFromUrl();
 if(!code){
  // The Telegram SDK loads async; start_param is only known after it is ready.
  await waitForTelegramSDK();
  try{ code=window.Telegram?.WebApp?.initDataUnsafe?.start_param || ''; }catch(e){}
 }
 code=(code||'').trim().toUpperCase();
 if(_startParamHandled || !/^[A-Z0-9]{4,8}$/.test(code)) return;
 _startParamHandled=true;
 setStatus({ru:'Подключаемся к игре…',uk:'Підключаємося до гри…',en:'Joining the game…'}[lang], '');
 joinByCode(code);
}

initTG();
tryReconnect();
handleStartParam();
if(document.documentElement.dataset.telegramSdkError==='1' && /tgWebAppData=/.test(location.hash+location.search)) setStatus({ru:'Не удалось загрузить Telegram. Откройте игру заново.',uk:'Не вдалося завантажити Telegram. Відкрийте гру заново.',en:'Could not load Telegram. Reopen the game.'}[lang],'battle');
initializingPreferences=false;
try{
 window.Telegram?.WebApp?.CloudStorage?.getItems(preferenceKeys,(error,values)=>{
  if(error||!values)return;
  for(const key of preferenceKeys){
   if(initialPreferences[key]!==null || changedPreferences.has(key) || !values[key])continue;
   const value=values[key];
   if(key==='sb_theme' && ['ocean','forest','classic'].includes(value)) setTheme(value);
   else if(key==='sb_lang' && ['ru','uk','en'].includes(value)){if(currentScreen==='menu')setLang(value);}
   else if(key==='sb_snd' && ['0','1'].includes(value)){_snd=value==='1';localStorage.setItem(key,value);}
   else if(key==='sb_vibe' && ['0','1'].includes(value)){_vibe=value==='1';localStorage.setItem(key,value);}
   else if(key==='sb_name'){playerName=value.slice(0,24);localStorage.setItem(key,playerName);renderPlayerName();}
  }
 });
}catch(e){}

// Pause polling while the tab/WebApp is hidden; resume (and force a refresh)
// when it becomes visible again. Guarded so we never double-start a poll.
document.addEventListener('visibilitychange', function(){
 if(document.hidden){
 pauseAllPolls();
 } else {
 resumeAllPolls();
 }
});
