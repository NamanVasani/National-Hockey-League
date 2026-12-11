'use strict';
// QA 2026-12-09: friendly errors, empty search, slip highlight + cross-day grading, archive paging, local "today".
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor(tag='div') { this.tag=tag; this.children=[]; this.events={}; this.style={}; this.value=''; this.hidden=false; this.classes=new Set(); this.attrs={}; }
  set textContent(value) { this.text=value==null?'':String(value); this.children=[]; }
  get textContent() { return (this.text||'')+this.children.map(item=>item.textContent).join(' '); }
  set className(value) { this.classes=new Set(String(value).split(' ').filter(Boolean)); }
  get className() { return [...this.classes].join(' '); }
  append(...items) { for (const item of items) { if (typeof item==='object') item.parent=this; this.children.push(item); } }
  replaceChildren(...items) { this.children=[]; this.text=''; this.append(...items); }
  remove() { if (this.parent) this.parent.children=this.parent.children.filter(item=>item!==this); }
  replaceWith() {}
  addEventListener(event, handler) { this.events[event]=handler; }
  get options() { return this.children; }
  set selectedIndex(index) { this.value=this.children[index]?.value; }
  get classList() { return {toggle:(name,on)=>on?this.classes.add(name):this.classes.delete(name), contains:name=>this.classes.has(name)}; }
  setAttribute(name,value) { this.attrs[name]=String(value); }
  all() { return this.children.flatMap(child=>typeof child==='object'?[child,...child.all()]:[]); }
  querySelectorAll(selector) { return this.all().filter(item=>item.classes.has(selector.slice(1))); }
  querySelector() { return new Element('button'); }
}
const ids = ['page-message','page-kicker','refresh-status','club-search','club-query','club-options','prediction-games','prediction-slip',
  'live-message','live-date','archive-seasons','archive-games','archive-message','archive-summary','signout','utc-clock','dashboard-date','live-updated'];
async function run({page='predictions', handler, storage={}, account='u1'}) {
  const controls=Object.fromEntries(ids.map(id=>['#'+id,new Element()]));
  const calls=[];
  const context={console,Date,URLSearchParams,URL,Map,Set,location:{search:'',assign(){}},setInterval(){},
    localStorage:{getItem:key=>storage[key]??null,setItem:(key,value)=>{storage[key]=value;},removeItem:key=>{delete storage[key];}},
    document:{hidden:false,body:{dataset:{sport:'football',competition:'eng.1',page}},querySelector:s=>controls[s]||null,createElement:tag=>new Element(tag),addEventListener(){}},
    fetch:async url=>{ calls.push(url); if (url==='/api/account') return {ok:true,status:200,json:async()=>({id:account})}; return handler(url.split('/').pop().split('?')[0], new URLSearchParams(url.split('?')[1]||'')); }};
  context.globalThis=context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('web/sport-app.js','utf8').replace('  initialize();','  globalThis.ready = initialize();'),context);
  await context.ready; await new Promise(resolve=>setTimeout(resolve,10));
  return {controls,calls,storage};
}
const ok = payload => ({ok:true,status:200,json:async()=>payload});
const status = {name:'Football',competition_name:'Premier League',source:'src',participants:[{id:'1',name:'Arsenal'},{id:'2',name:'Chelsea'}],seasons:[2025],model:{}};
const game = (id, day, extra={}) => ({game_id:id,game_date:day,start_time_utc:new Date(Date.now()+3600000).toISOString(),state:'FUT',away:'1',home:'2',away_name:'Arsenal',home_name:'Chelsea',
  away_score:0,home_score:0,game_type:'League',pregame_result:'pending',...extra});
(async () => {
  // 1. Rate-limited status call: friendly text, never a raw JS error.
  let r = await run({handler:()=>({ok:false,status:429,json:async()=>({error:'Too many requests. Try again in one minute.'})})});
  for (const id of ['#page-message','#live-message']) assert.doesNotMatch(r.controls[id].textContent,/undefined|TypeError|Cannot read/);
  assert.match(r.controls['#page-message'].textContent,/wait a minute/);
  // 2. Non-JSON / network failure.
  r = await run({handler:()=>{ throw new TypeError('Failed to fetch'); }});
  assert.match(r.controls['#page-message'].textContent,/Connection problem/);
  // 3. Empty and unknown team search after a board without participant objects.
  const today = new Date().toLocaleDateString('en-CA');
  r = await run({handler:action=>ok(action==='status'?status:{games:[game('g1',today)],polled_at:new Date().toISOString()})});
  r.controls['#club-query'].value='   ';
  r.controls['#club-search'].events.submit({preventDefault(){}});
  assert.match(r.controls['#page-message'].textContent,/Type a team or player name/);
  r.controls['#club-query'].value='zzz';
  r.controls['#club-search'].events.submit({preventDefault(){}});
  assert.match(r.controls['#page-message'].textContent,/Choose a participant/);
  // 4. Slip: chosen side highlighted; pick from another day graded from that day's results.
  const card = r.controls['#prediction-games'].children[0];
  const buttons = card.querySelectorAll('.slip-choice');
  assert.ok(buttons.length >= 2);
  buttons[0].events.click();
  assert.ok(buttons[0].classes.has('is-picked') && !buttons[1].classes.has('is-picked'));
  assert.equal(buttons[0].attrs['aria-pressed'],'true');
  // Deep QA 2026-12-11: once kickoff has passed, a click closes calls instead of saving a pick.
  r = await run({handler:action=>ok(action==='status'?status:{games:[game('g2',today,{start_time_utc:new Date(Date.now()-60000).toISOString()})],polled_at:new Date().toISOString()})});
  const late = r.controls['#prediction-games'].children[0].querySelectorAll('.slip-choice')[0];
  late.events.click();
  assert.equal(r.storage['iceedge.slip.v2:u1'], undefined);
  const storage = {'iceedge.slip.v2:u1':JSON.stringify([{sport:'football',competition:'eng.1',game_id:'old',game_date:'2026-12-01',label:'Arsenal vs Chelsea',pick:'home',pick_name:'Chelsea'}])};
  r = await run({storage,handler:(action,query)=>ok(action==='status'?status:action==='live'&&query.get('date')==='2026-12-01'
    ?{games:[game('old','2026-12-01',{state:'OFF',winner:'home',model_eligible:true})]}:{games:[],polled_at:new Date().toISOString()})});
  assert.ok(r.calls.some(url=>url.includes('live?date=2026-12-01')));
  assert.match(r.controls['#prediction-slip'].textContent,/Correct/);
  assert.doesNotMatch(r.controls['#prediction-slip'].textContent,/Pending/);
  // 4b. Deep QA 2026-12-11: a second account on the same device does not see the first account's slip.
  const r2 = await run({storage:{...storage}, account:'u2', handler:(action)=>ok(action==='status'?status:{games:[],polled_at:new Date().toISOString()})});
  assert.doesNotMatch(r2.controls['#prediction-slip'].textContent,/Arsenal vs Chelsea/);
  // 5. Archive renders one page at a time with a "Show more" button.
  const many = Array.from({length:150},(_,i)=>game('a'+i,'2025-03-01',{state:'OFF',winner:'home',model_eligible:true}));
  r = await run({page:'archive',handler:action=>ok(action==='status'?status:{games:many})});
  const host = r.controls['#archive-games'];
  assert.equal(host.children.filter(c=>c.tag==='article').length,60);
  const more = host.children.at(-1); assert.match(more.textContent,/Show more · 60 of 150/);
  more.events.click(); assert.equal(host.children.filter(c=>c.tag==='article').length,120);
  host.children.at(-1).events.click(); assert.equal(host.children.filter(c=>c.tag==='article').length,150);
  assert.ok(!host.children.some(c=>/Show more/.test(c.textContent||'')));
  console.log('sport page resilience OK');
})().catch(error=>{ console.error(error); process.exit(1); });
