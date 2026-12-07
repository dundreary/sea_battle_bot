const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('static/common.js', 'utf8');
const code = src.slice(src.indexOf('let _sbAuthFired='), src.indexOf('async function fetchBotInfo'));
let sessions = 0, requests = 0, now = 1000000;
class Clock extends Date { static now() { return now; } }
const context = {Date:Clock, Promise, location:{hash:'',search:''}, setTimeout, clearTimeout, AbortController, API:'', lang:'en',
 window:{Telegram:{WebApp:{initData:'signed'}}}, handleAuthFailed(){}, setStatus(){},
 fetch:async (url,options)=>{ if(url==='/api/session'){ sessions++; await new Promise(r=>setTimeout(r,5)); return {json:async()=>({ok:true,session:{token:'token'+sessions,exp:Math.floor(now/1000)+120,deadline:999999}})}; } requests++; return {json:async()=>({ok:true})}; }};
vm.createContext(context); vm.runInContext(code,context);
(async()=>{await Promise.all([context.api('/api/a',{}),context.api('/api/b',{})]); assert.strictEqual(sessions,1); assert.strictEqual(requests,2); now+=70000; await Promise.all([context.api('/api/a',{}),context.api('/api/b',{})]); assert.strictEqual(sessions,2); assert.strictEqual(requests,4); console.log('session single-flight and renewal: passed');})().catch(e=>{console.error(e); process.exitCode=1});
