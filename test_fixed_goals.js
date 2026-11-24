'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
class Element {
 constructor(){this.children=[];this.text='';this.value='';this.events={};}
 set textContent(v){this.text=String(v);this.children=[];}
 get textContent(){return this.text+' '+this.children.map(x=>x.textContent).join(' ');}
 append(...nodes){this.children.push(...nodes);}
 replaceChildren(...nodes){this.text='';this.children=nodes;}
 addEventListener(name,fn){this.events[name]=fn;}
}
async function check(page){
 const controls=Object.fromEntries(['fixed-date','fixed-model','fixed-summary','fixed-games','fixed-status','fixed-history','fixed-prev','fixed-next','fixed-today','utc-clock','refresh-status','signout','club-search','club-query','page-message'].map(id=>['#'+id,new Element()]));
 const calls=[];
 const fixture={home:'BOS',away:'VGK',home_name:'Boston Bruins',away_name:'Vegas Golden Knights',start_time_utc:'2026-11-18T00:00:00Z',prediction:{score:[3,2]},result:'captured',captured_at:'2026-11-17T18:58:30Z',actual:null};
 const payload={fixed_pair:{summary:{settled:10,successful:3,missed:7,success_rate:.3,captured:1},records:[fixture],error:null},feed_stale:false};
 let failing=false;const locations=[];
 const scope={URLSearchParams,Date,Intl,window:{location:{search:'',assign(url){locations.push(url);}}},setInterval(){},document:{body:{dataset:{page}},hidden:false,querySelector:id=>controls[id],createElement:()=>new Element()},fetch:async url=>{calls.push(url);if(failing)throw new Error('Offline');return {ok:true,status:200,json:async()=>url==='/api/status'?{teams:[{name:'Boston Bruins',abbreviation:'BOS'}]}:payload};}};
 vm.runInNewContext(fs.readFileSync('web/fixed-goals.js','utf8'),scope);
 await new Promise(resolve=>setImmediate(resolve));
 assert.match(calls[0],new RegExp('action='+(page==='goal-performance'?'performance':'board')));
 assert.match(controls['#fixed-summary'].textContent,/Matches tested\s+10/);
 assert.match(controls['#fixed-summary'].textContent,/Successful predictions\s+3/);
 assert.match(controls['#fixed-summary'].textContent,/30.00%/);
 assert.match(controls['#fixed-games'].textContent,/Frozen · awaiting result/);
 const board=controls['#fixed-games'].children[0].children.find(node=>node.className==='scoreboard');
 assert.equal(board.children.length,3);
 assert.equal(board.children[1].className,'score-divider');
 assert.equal(board.children[2].className,'score-team home');
 assert.match(board.children[0].textContent,/VGK.*2/);
 assert.match(board.children[2].textContent,/BOS.*3/);
 assert.doesNotMatch(controls['#fixed-model'].textContent,/65%|qualified model/);
 payload.fixed_pair.records=[{...fixture,prediction:null,captured_at:null,result:'scheduled'}];
 await controls['#fixed-next'].events.click();await new Promise(resolve=>setImmediate(resolve));
 assert.match(controls['#fixed-games'].textContent,/Waiting for five-hour capture/);
 assert.match(controls['#fixed-games'].textContent,/Capture by/);
 controls['#fixed-date'].value='';
 await controls['#fixed-next'].events.click();await new Promise(resolve=>setImmediate(resolve));
 assert.match(controls['#fixed-date'].value,/^\d{4}-\d{2}-\d{2}$/);
 controls['#fixed-date'].value='';
 await controls['#fixed-date'].events.change();await new Promise(resolve=>setImmediate(resolve));
 assert.match(controls['#fixed-date'].value,/^\d{4}-\d{2}-\d{2}$/);
 assert.doesNotMatch(controls['#utc-clock'].textContent,/--/);
 controls['#club-query'].value='Boston';
 await controls['#club-search'].events.submit({preventDefault(){}});
 assert.equal(locations.at(-1),'/teams?team=BOS');
 await controls['#signout'].events.click();assert.equal(locations.at(-1),'/login');
 failing=true;
 await controls['#fixed-next'].events.click();await new Promise(resolve=>setImmediate(resolve));
 assert.equal(controls['#fixed-summary'].children.length,0);
 assert.equal(controls['#fixed-games'].children.length,0);
 assert.match(controls['#fixed-status'].textContent,/Offline/);
}
async function checkModel(){
 const host=new Element();
 const context={document:{body:{dataset:{sport:'nhl',page:'model'}},addEventListener(){},querySelector:id=>id==='#model-content'?host:null,createElement:()=>new Element()},
  fetch:async()=>({ok:true,json:async()=>({source:'Official NHL API',selected_goal_model:{name:'Fixed selected pair',trained_through:'2026-11-16',release:'fixed'},model:{name:'Winner model',features:[]}})})};
 vm.runInNewContext(fs.readFileSync('web/sport-ui.js','utf8'),context);
 await new Promise(resolve=>setImmediate(resolve));
 assert.match(host.textContent,/Selected goal model.*Fixed selected pair.*experimental/);
 assert.match(host.textContent,/Both off by one fails/);
 assert.match(host.textContent,/Winner model/);
}
(async()=>{await check('goal-prediction');await check('goal-performance');await checkModel();console.log('Fixed NHL pages: counts, dates, loading/errors, header actions and model information OK');})().catch(e=>{console.error(e);process.exitCode=1;});
