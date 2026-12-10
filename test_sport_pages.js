'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const pages = JSON.parse(execFileSync(process.env.ICEEDGE_TEST_PYTHON || 'python3', ['-B', '-c',
  'import app,json; print(json.dumps({s:{p:app.render_page(p,s) for p in app.PAGE_ROUTES} for s in app.SPORTS if s!="nhl"}))'], {encoding:'utf8'}));
const {sportsSceneAt} = require('./web/sport-motion.js');
class Element {
  constructor(tag='div') { this.tag=tag; this.children=[]; this.events={}; this.style={}; this.value=''; this.hidden=false; }
  set textContent(value) { this.text=value==null?'':String(value); this.children=[]; }
  get textContent() { return (this.text||'')+this.children.map(item=>item.textContent).join(' '); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=[]; this.text=''; this.append(...items); }
  addEventListener(event, handler) { this.events[event]=handler; }
  get options() { return this.children; }
  set selectedIndex(index) { this.value=this.children[index]?.value; }
  querySelector() { return new Element('button'); }
  querySelectorAll() { return []; }
  get classList() { const self=this; self.classes=self.classes||new Set(); return {toggle(name,on){ if(on) self.classes.add(name); else self.classes.delete(name); }, contains:name=>self.classes.has(name)}; }
  setAttribute(name,value) { this['attr_'+name]=String(value); }
  remove() {}
}
async function run(sport,path,html,excluded=false,accuracySelection=false) {
  const key=html.match(/data-page="([^"]+)"/)[1],competition=html.match(/data-competition="([^"]+)"/)[1];
  const controls=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(([,id])=>['#'+id,new Element()]));
  const calls=[]; const participants=[{id:'1',name:'Away participant'},{id:'2',name:'Home participant'}];
  const day=new Date().toISOString().slice(0,10);
  const game={game_id:'one',game_date:day,start_time_utc:day+'T16:00:00Z',state:'FUT',away:'1',home:'2',away_name:participants[0].name,home_name:participants[1].name,
    source_url:'https://www.espn.com/tennis/scoreboard',
    away_participant:participants[0],home_participant:participants[1],away_score:0,home_score:0,season:2026,game_type:'Test competition',winner:excluded?null:'home',model_eligible:!excluded,pregame_result:excluded?'not_scored':'pending',
    pregame:{away_name:participants[0].name,home_name:participants[1].name,away_probability:.3,draw_probability:sport==='football'?.2:0,home_probability:sport==='football'?.5:.7,winner_name:participants[1].name,target:'match winner'}};
  const context={console,Date,URLSearchParams,URL,Map,location:{search:'',assign(){}},setInterval(){},
    document:{hidden:false,body:{dataset:{sport,competition,page:key}},querySelector:selector=>controls[selector]||null,createElement:tag=>new Element(tag),addEventListener(){}},
    fetch:async(url,options)=>{
      calls.push(url); assert.ok(url.startsWith(`/api/sports/${sport}/${competition}/`),'Cross-sport request: '+url);
      const action=url.split('/').pop().split('?')[0];
      const payload=['status','model'].includes(action)?{name:sport,competition_name:competition,source:'Fixture source',participants,seasons:[2026],model:{name:'test',trained_games:200,trained_through:day,version:'abcdef',target:'match winner',features:['Elo difference'],report:{test_accuracy:.6,test_log_loss:.65,test_games:40,baseline_accuracy:.5},comparison:{individual_count:7,ensemble_count:120,configurations:[{members:['test'],validation:{log_loss:.64},test:{accuracy:.6,log_loss:.65}}]}}}
        :action==='predictions'?{days:[],excluded:1,note:'Frozen baseline cohorts only',summary:{correct:1,scored:1,accuracy:1,accuracy_interval95:[.2,1],log_loss:.4,probability_scored:1,draws:{actual:0},baselines:{elo:{scored:1,accuracy:1,log_loss:.5,paired_model_log_loss:.4}},confidence_bins:[{low:.6,high:.7,scored:1,mean_confidence:.65,accuracy:1}]},versions:[{model_version:'abcdef',correct:1,scored:1,accuracy:1}],phases:[{phase:'regular-season',correct:1,scored:1,accuracy:1}]}:action==='predict'?{...game.pregame,model_name:'test',trained_through:day}:action==='standings'?{season:2026,points_rule:'3 win / 1 draw',note:'Computed',rows:[{rank:1,id:'2',name:'Home participant',played:2,wins:2,draws:0,losses:0,difference:3,points:sport==='football'?6:null,win_rate:1,form:['W','W']}]}:action==='summary'?{teams:[{id:'1',name:'Away participant',formation:'4-3-3',starters:[{name:'Keeper One',jersey:'1',position:'G'}],bench:7,injuries:[{name:'Hurt Player',status:'Out',position:'D'}]},{id:'2',name:'Home participant',formation:null,starters:[],bench:0,injuries:null}],team_stats:[{label:'Fouls',away:'12',home:'5'}],note:'Lineups appear later.',source:'ESPN public match summary'}:action==='matchup'?{note:'Collected',home:{last:[],wins:0,draws:0,losses:0},away:{last:[],wins:0,draws:0,losses:0},head_to_head:[],head_to_head_total:{meetings:0,home_wins:0,away_wins:0,draws:0}}: {games:[game],polled_at:new Date().toISOString(),refresh_seconds:30,
          coverage:{scheduled:2,predicted:1,missing:[{away_name:'Unseen away',home_name:'Unseen home',reason:'Waiting for source confirmation'}]}};
      if (accuracySelection && payload.model) payload.model.comparison.selection_metric=accuracySelection===true ? 'forward_validation_accuracy_with_log_loss_guard' : accuracySelection;
      if (accuracySelection==='forward_validation_accuracy_research' && payload.model) {
        payload.model.comparison.configurations.push({members:['unselected'],validation:{accuracy:.55,log_loss:.7},test:null});
        payload.model.comparison.test_games=40;
        payload.model.comparison.calibration={accepted:true};
        payload.model.comparison.configuration_scores_calibrated=true;
        payload.model.comparison.validation_folds=[{},{},{}];
        payload.model.comparison.accuracy_search={highest_validation_model:'random_forest_depth8',highest_validation:{accuracy:.7},highest_later_test:{accuracy:.65}};
      }
      return {ok:true,status:200,json:async()=>payload};
    }};
  vm.createContext(context);
  const source=fs.readFileSync('web/sport-app.js','utf8').replace('  initialize();','  globalThis.ready = initialize();');
  vm.runInContext(source,context); await context.ready;
  assert.doesNotMatch(controls['#page-message'].textContent,/TypeError|undefined|not a function/);
  if(key==='model') {
    const ui=fs.readFileSync('web/sport-ui.js','utf8').replace('  fetch(url).then','  globalThis.modelReady = fetch(url).then');
    vm.runInContext(ui,context); await context.modelReady;
    assert.match(controls['#model-content'].textContent,/Individual models and combinations/);
    assert.match(controls['#model-content'].textContent,/60.00%/);
    assert.match(controls['#model-content'].textContent,accuracySelection
      ? /maximizes earlier validation winner accuracy without increasing probability error/
      : /Selection uses earlier validation log loss/);
    if (accuracySelection==='forward_validation_accuracy_research') {
      assert.match(controls['#model-content'].textContent,/Not evaluated/);
      assert.match(controls['#model-content'].textContent,/random_forest_depth8.*70.00%.*65.00%/);
      assert.match(controls['#model-content'].textContent,/Configuration scores use calibration only where it improved earlier forward validation/);
    }
    assert.doesNotMatch(controls['#model-content'].textContent,/TypeError|undefined|not a function/);
  }

  if(key==='predictions') {
    assert.match(controls['#prediction-games'].textContent,/Frozen pregame prediction/);
    assert.match(controls['#prediction-games'].textContent,/View source schedule/);
    assert.match(controls['#prediction-coverage'].textContent,/1 \/ 2.*Waiting for source confirmation/);
    assert.equal(controls['#prediction-games'].textContent.includes('Draw'),sport==='football');
    assert.match(controls['#prediction-games'].textContent,/Match centre · form & head-to-head/);
    assert.match(controls['#prediction-games'].textContent,/Your call \(free, no money\)/);
    assert.match(controls['#prediction-slip'].textContent,/My prediction slip.*no money/);
    const centre=controls['#prediction-games'].children[0].children.find(item=>item.tag==='details');
    centre.open=true; await centre.events.toggle(); 
    assert.match(centre.textContent,/no collected meetings/);
    await new Promise(resolve=>setTimeout(resolve,0));
    if(['football','basketball','volleyball','rugby'].includes(sport)) {
      assert.match(centre.textContent,/Lineups, injuries & team stats.*new.*4-3-3.*1 · Keeper One \(G\).*7 on the bench.*Hurt Player \(D\) · Out.*Lineup not published yet.*No injury list.*12 Fouls 5/);
      assert.ok(calls.some(url=>url.includes('/summary?event=')));
    } else assert.ok(!calls.some(url=>url.includes('/summary?')),'No lineups request for individual sports');
    assert.doesNotMatch(controls['#prediction-games'].textContent,/undefined|NaN/);
    if(excluded) { assert.match(controls['#prediction-games'].textContent,/excluded from scoring/); assert.doesNotMatch(controls['#prediction-games'].textContent,/missed/); }
  }
  if(key==='schedule') assert.doesNotMatch(controls['#schedule-list'].textContent,/Frozen pregame|Estimated outcome/);
  if(key==='performance') {
    assert.match(controls['#sport-performance-evidence'].textContent,/Small sample/);
    assert.match(controls['#sport-performance-evidence'].textContent,/Frozen baseline comparisons/);
    assert.match(controls['#sport-performance-evidence'].textContent,/abcdef/);
    assert.doesNotMatch(controls['#sport-performance-evidence'].textContent,/undefined|NaN/);
  }
  if(key==='archive') {
    assert.match(controls['#archive-games'].textContent,/Frozen pregame prediction/);
    assert.match(controls['#archive-games'].textContent,new RegExp(day));
    const link=controls['#archive-games'].children[0].children.find(item=>item.tag==='a'&&item.href.startsWith('/performance?'));
    const url=new URL(link.href,'http://127.0.0.1:8000');
    assert.equal(url.searchParams.get('sport'),sport);
    assert.equal(url.searchParams.get('competition'),competition);
    assert.equal(url.searchParams.get('day'),day);
  }
  if(key==='teams') {
    assert.match(controls['#history-games'].textContent,/Home participant.*Pending/);
    assert.equal(controls['#standings'].hidden,false);
    assert.match(controls['#standings'].textContent,sport==='football'?/2026 table.*Home participant.*6/:/Home participant.*100.0%/);
  }
  if(key==='my-team') {
    controls['#home-team'].value='2'; controls['#away-team'].value='1';
    await controls['#prediction-form'].events.submit({preventDefault(){},currentTarget:new Element('form')});
    assert.equal(controls['#prediction-result'].hidden,false);
  }
  for(const id of ['live-message','history-message','archive-message']) assert.doesNotMatch(controls['#'+id]?.textContent||'',/TypeError|undefined|not a function/);
  for(const time of [-1,0,4.9,5,11,13.99,14,100]) {
    const scene=sportsSceneAt(sport,time); assert.ok(scene.t>=0&&scene.t<14); assert.ok(scene.celebration>=0&&scene.celebration<=1); assert.ok(scene.phase);
  }
  assert.equal(sportsSceneAt(sport,0).t,sportsSceneAt(sport,14).t);
}
async function runAutomatic(sport, html) {
  const ids=[...html.matchAll(/<option value="([^"]+)"/g)].map(match=>match[1]).filter(id=>id!=='auto');
  const first=html.match(/data-competition="([^"]+)"/)[1], next=ids.find(id=>id!==first);
  const select=new Element('select'), note=new Element('p'), timers=new Map(), assigned=[], replaced=[], calls=[];
  let timerId=0, payload={competition:first,checking:true,message:'Finding current competition'};
  const context={URL,URLSearchParams,console,
    window:{location:{href:`http://127.0.0.1:8000/live?sport=${sport}&competition=auto`,assign:url=>assigned.push(url),replace:url=>replaced.push(url)}},
    setTimeout(fn,delay){const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id),
    document:{hidden:false,body:{dataset:{sport,competition:first,page:'live',autoCompetition:'true'}},addEventListener(){},
      querySelector:selector=>selector==='#competition-switch'?select:selector==='#current-competition-note'?note:null},
    fetch:async url=>{calls.push(url);return {ok:true,json:async()=>payload};}};
  vm.createContext(context);
  const source=fs.readFileSync('web/sport-ui.js','utf8').replace('    checkCurrent();','    globalThis.currentReady = checkCurrent();');
  vm.runInContext(source,context);await context.currentReady;
  assert.deepEqual(calls,[`/api/sports/${sport}/current`]);
  assert.equal(replaced.length,0);assert.equal([...timers.values()][0].delay,3000);
  payload={competition:next,checking:false,message:'Playing now · Live tournament'};
  const [id,timer]=[...timers][0];timers.delete(id);await timer.fn();
  assert.equal(replaced.length,1);assert.match(replaced[0],/competition=auto/);
  assert.match(note.textContent,/Playing now/);
  select.events.change({target:{value:next}});
  assert.equal(new URL(assigned[0]).searchParams.get('competition'),next);
  const before=calls.length;
  for(const timer of timers.values())await timer.fn();
  assert.equal(calls.length,before,'Manual selection must stop automatic polling');
  // An automatic response completing after a manual choice must not take over navigation.
  let complete;
  const racedAssignments=[],racedReloads=[];
  const race={...context,window:{location:{href:context.window.location.href,assign:url=>racedAssignments.push(url),replace:url=>racedReloads.push(url)}},
    document:{...context.document,body:{dataset:{...context.document.body.dataset}}},
    fetch:()=>new Promise(resolve=>{complete=()=>resolve({ok:true,json:async()=>payload});})};
  vm.createContext(race);vm.runInContext(source,race);
  select.events.change({target:{value:next}});complete();await race.currentReady;
  assert.equal(racedReloads.length,0);assert.equal(racedAssignments.length,1);
}
(async()=>{let count=0; for(const [sport,routes] of Object.entries(pages)) for(const [path,html] of Object.entries(routes)){if(path.startsWith('/goal-'))continue;await run(sport,path,html);count++;}
  const predictionRoute=Object.keys(pages.tennis).find(path=>pages.tennis[path].includes('data-page="predictions"'));
  await run('tennis',predictionRoute,pages.tennis[predictionRoute],true);
  const modelRoute=Object.keys(pages.tennis).find(path=>pages.tennis[path].includes('data-page="model"'));
  await run('tennis',modelRoute,pages.tennis[modelRoute],false,true);
  await run('tennis',modelRoute,pages.tennis[modelRoute],false,'forward_validation_accuracy_research');
  for(const [sport,routes] of Object.entries(pages))await runAutomatic(sport,routes['/live']);
  console.log(`${count} new sport/module combinations: DOM execution, isolated requests, model rendering, automatic competition changes and manual-choice protection OK`);
})().catch(error=>{console.error(error);process.exitCode=1;});
