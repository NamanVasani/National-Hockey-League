'use strict';
// Execute the actual score-page script for the NHL (the only sport since 2026-12-16) and both modules.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const pages = JSON.parse(execFileSync('python3', ['-c',
  'import app,json; from sports import SPORTS; from unittest.mock import patch; original=app.Path.is_file; patch.object(app.Path,"is_file",lambda path:False if path.name=="fixed-pair.json" else original(path)).start(); print(json.dumps([{ "sport":s,"competition":c["competitions"][0][0],"html":app.render_page(p,s)} for s,c in SPORTS.items() for p in ("/goal-prediction","/goal-performance")]))'], {encoding:'utf8', maxBuffer:8*1024*1024}));
class Element {
  constructor(tag='div') { this.tag=tag;this.children=[];this.events={};this.value=''; }
  set textContent(value) { this.text=String(value);this.children=[]; }
  get textContent() { return (this.text||'')+this.children.map(child=>child.textContent).join(' '); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text='';this.children=children; }
  addEventListener(name,fn) { this.events[name]=fn; }
  querySelector() { return new Element('button'); }
}
async function check(data) {
  const {sport,competition,html}=data;
  if(sport==='nhl') assert.doesNotMatch(html,/goal & point predictions/);
  const unit=['tennis','volleyball','table-tennis'].includes(sport)?'sets':['basketball','rugby'].includes(sport)?'points':'goals';
  const metric={games:20,team_scores:40,exact_team_accuracy:.25,exact_match_accuracy:.1,tolerance:1,
    within_tolerance_accuracy:.75,both_within_tolerance_accuracy:.6,mae:1.2,rmse:1.5,total_mae:1.8,
    exceeds_60_percent_exact:false,exceeds_60_percent_within_tolerance:true};
  const report={name:'ridge',unit,fitted_games:100,training_games:60,validation_games:20,test_games:20,
    test_start:'2025-01-01',test_end:'2025-04-16',data_cutoff:'2025-12-31',selection:'earlier validation exact full-match accuracy',window:35,minimum_samples:30,
    test:metric,baseline_test:{mae:1.4},note:'Historical results; future accuracy is unknown.'};
  const status={report,unit,participants:[{id:'a',name:'Participant A'},{id:'b',name:'Participant B'}]};
  const base={home:'a',away:'b',home_name:'Participant A',away_name:'Participant B',score:[3,1],unit,
    start_time_utc:'2026-11-01T18:00:00Z',game_day:'2026-11-01',captured_at:'2026-11-01T12:00:00Z'};
  const rows=[{...base,result:'correct',actual:[3,1]}, {...base,result:'missed',actual:[2,0]},
    {...base,result:'pending',actual:null}, {...base,result:'excluded',actual:{excluded:'Fixture changed'}}];
  const summary={recorded:4,correct:1,missed:1,pending:1,excluded:1,accuracy:.5};
  const performance={report,summary,live_summary:{...summary,recorded:1,correct:0,missed:0,pending:1,excluded:0,accuracy:null},
    overall_summary:{recorded:10,correct:6,missed:2,pending:1,excluded:1,accuracy:.75},
    live_overall_summary:{recorded:3,correct:0,missed:0,pending:3,excluded:0,accuracy:null},live_days:[],
    goal_count:{tracking_start:'2026-11-02',summary,overall_summary:{recorded:12,correct:4,missed:6,pending:2,excluded:0,accuracy:.4},recent:rows,
      days:[{date:'2026-11-02',...summary}],models:[{model_version:'count-model',correct:1,missed:1,pending:1,accuracy:.5}]},
    models:[{model_version:'pregame-model',correct:1,missed:1,pending:1,accuracy:.5}],
    live_models:[{model_version:'live-model',pregame_model_version:'pregame-model',live_model_version:'live-model',correct:0,missed:0,pending:1,accuracy:null}],
    prospective:{recorded:4,settled:2,pending:1},recent:rows,live_recent:[{...base,result:'pending',actual:null}],
    days:[{date:'2026-11-01',...summary}]};
  if(sport==='nhl') performance.probability_validation={cohorts:{'15_minutes':{settled:2,target_games:200,captured:4,confirmed_lineup_games:3}}};
  if(sport==='nhl') performance.starter_validation={state:'trained_shadow',data_cutoff:'2026-11-01',captured:3,settled:1,target_games:500};
  const fiveHour = sport === 'nhl' ? {state:'collecting',
    protocol:{starts_at:'2026-11-05T12:00:00Z',ends_at:'2026-11-08T12:00:00Z',release:'a'.repeat(32),model_name:'ridge',data_cutoff:'2026-11-04'},
    summary:{eligible:4,captured:3,settled:2,exact:1,near_correct:1,missed:0,pending:1,missed_deadline:1,excluded:0,exact_accuracy:.5,combined_accuracy:1},
    records:[{...base,result:'near_correct',actual:[3,2]}, {...base,score:null,result:'missed_deadline',actual:null,captured_at:null}]} : null;
  performance.five_hour_trial = fiveHour;
  const page=html.match(/data-page="([^"]+)"/)[1];
  const controls=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(([,id])=>['#'+id,new Element()]));
  if(page==='goal-performance') controls['#goal-mode'].value=sport==='nhl'?'goal-count':'pregame';
  const people=status.participants;
  const prediction={home:'a',away:'b',home_name:people[0].name,away_name:people[1].name,score:[3,1],kind:'live',samples:{home:35,away:35},window:35,minimum_samples:30,unit:status.unit,data_cutoff:status.report.data_cutoff};
  if(sport==='nhl') prediction.estimated_goals=[3.42,1.68];
  if(sport==='nhl') prediction.score_distribution={point_probability:.07,
    top_scores:[{score:[3,1],probability:.07},{score:[3,2],probability:.065},{score:[4,1],probability:.06}],
    team_goals:{away:{range:[1,5],five_plus_probability:.18},home:{range:[2,6],five_plus_probability:.25}},
    total_goals:{range:[3,10]}};
  if(sport==='nhl') prediction.pregame_evidence={status:'confirmed',captured_at:'2026-11-01T12:00:00Z',source:'https://www.nhl.com/scores/htmlreports/20262027/RO020235.HTM',
    away:{starting_goalie:{name:'Away Goalie'},starting_skaters:[{name:'Away Skater'}]},
    home:{starting_goalie:{name:'Home Goalie'},starting_skaters:[{name:'Home Skater'}]}};
  const boardGames=[
    {...prediction,game_id:1,state:'LIVE',home_score:2,away_score:1,period:2,clock:'10:00',start_time_utc:'2026-11-01T12:00:00Z',score_prediction:prediction},
    {...prediction,game_id:2,state:'OFF',home_score:4,away_score:2,start_time_utc:'2026-11-01T10:00:00Z',score_prediction:null},
    {...prediction,game_id:3,state:'FUT',start_time_utc:'2026-11-01T18:00:00Z',score_prediction:{...prediction,kind:'pregame',captured_at:'2026-11-01T12:00:00Z'},current_estimate_error:sport==='nhl'?'Current model unavailable':null}
  ];
  if(sport==='nhl') {
    boardGames[1].five_hour_prediction = fiveHour.records[0];
    boardGames[2].archived_goal_prediction={score:[4,2],captured_at:'2026-11-01T12:00:00Z',archived:true};
    const current={...prediction,kind:'pregame',score:[3,2],estimated_goals:[3.87,2.63],goal_count_estimate:[4,2],computed_at:'2026-11-01T15:00:00Z',tracking_pick:{score:[4,2],captured_at:'2026-11-01T12:00:00Z'}};
    const game={...prediction,game_id:4,state:'FUT',start_time_utc:'2026-11-01T20:00:00Z',score_prediction:{...prediction,kind:'pregame',captured_at:'2026-11-01T12:00:00Z'},current_estimate:current};
    boardGames.push(game,{...game,game_id:5,current_estimate:{...current,goal_count_estimate:[4.5,2]}});
  }
  const calls=[];
  const context={console,Date,URLSearchParams,setInterval(_fn,delay){assert.equal(delay,15000);},window:{location:{search:'?day=2026-11-01',assign(){}}},
    document:{addEventListener(){},body:{dataset:{sport,competition,page,goalTrackingStart:html.match(/data-goal-tracking-start="([^"]+)"/)?.[1]}},hidden:false,
      querySelector:selector=>controls[selector]||null,createElement:tag=>new Element(tag)},
    fetch:async url=>{
      calls.push(url);const action=new URL(url,'http://localhost').searchParams.get('action');
      const payload={status,performance,board:{games:boardGames,five_hour_trial:fiveHour,
        training_check:sport==='nhl'?{source:'official_nhl_api_json',games:25000,test_games:1312,exact_accuracy:.07,data_cutoff:'2026-11-01',reference_only:true}:null,
        note:sport==='nhl'?'No qualified exact-score model is active; earlier predictions are archived.':''}}[action];
      assert.ok(payload,'Unexpected score endpoint: '+url);return {ok:true,status:200,json:async()=>payload};
    }};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('web/goal-app.js','utf8').replace('  initialize();','  globalThis.ready = initialize();'),context);
  await context.ready;
  assert.equal(controls['#page-message'].textContent,'');
  if(sport==='nhl') {
    const trialText=controls['#goal-trial'].textContent;
    assert.match(trialText,/Experimental five-hour.*three-day trial/);
    assert.match(trialText,/Combined accuracy: 100.0%.*exact accuracy: 50.0%.*2 settled/);
    assert.match(trialText,/5h02m to 5h before start/);
    assert.match(trialText,/Near-correct.*No frozen prediction.*Missed capture deadline/);
    assert.match(trialText,/65% target remains unverified/);
    assert.doesNotMatch(trialText,/undefined|NaN/);
  }
  if(sport==='nhl' && page==='goal-prediction') {
    assert.match(controls['#goal-model-note'].textContent,/Historical exact-score accuracy: 7.0%/);
    assert.match(controls['#goal-model-note'].textContent,/65% combined five-hour target is unverified/);
  }
  if(page==='goal-performance') {
    assert.equal(controls['#goal-correct'].textContent,'1');
    assert.equal(controls['#goal-accuracy'].textContent,'50.0%');
    assert.match(controls['#goal-prospective'].textContent,/all saved models/);
    assert.equal(controls['#goal-total'].textContent,sport==='nhl'?'12':'10');
    assert.equal(controls['#goal-overall-accuracy'].textContent,sport==='nhl'?'40.0%':'75.0%');
    assert.equal(controls['#goal-overall-pending'].textContent,sport==='nhl'?'2':'1');
    assert.match(controls['#goal-accuracy-calculation'].textContent,sport==='nhl'?/4 correct ÷ 10 finished predictions/:/6 correct ÷ 8 finished predictions/);
    assert.match(controls['#goal-ledger-body'].textContent,/Participant B.*Participant A/);
    assert.match(controls['#goal-ledger-body'].textContent,/Correct.*Missed.*Pending.*Not scored/);
    assert.match(controls['#goal-ledger-body'].textContent,/1 — 3/);
    assert.doesNotMatch(controls['#goal-ledger-body'].textContent,/T18:00:00|undefined|NaN/);
    if(sport!=='nhl') {
      assert.match(controls['#goal-historical'].textContent,/Exact score per team/);
      assert.doesNotMatch(controls['#goal-historical'].textContent,/Dec 31|31 Dec/);
      assert.match(controls['#goal-historical'].textContent,/Apr 16|16 Apr/);
      assert.match(controls['#goal-historical'].textContent,/60% full-match exact-score target: not reached/);
    }
    assert.match(controls['#goal-historical'].textContent,sport==='nhl'?/Model count-mo: 1 correct \/ 2 settled/:/Model pregame-: 1 correct \/ 2 settled/);
    if(sport==='nhl') {
      assert.match(html,/<option value="goal-count" selected>Archived whole-goal estimates/);
      assert.doesNotMatch(html,/<option value="pregame"|<option value="live"|Historical model check/);
      assert.match(html,/min="2026-11-02"/);
      assert.match(controls['#goal-prospective'].textContent,/Previous predictions are excluded from this page and its accuracy/);
      assert.doesNotMatch(controls['#goal-historical'].textContent,/Exact score per team|Historical pregame|6\.4%/);
      controls['#goal-mode'].value='pregame'; controls['#goal-mode'].events.change();
      assert.equal(controls['#goal-total'].textContent,'12');
      assert.equal(controls['#goal-overall-accuracy'].textContent,'40.0%');
      assert.doesNotMatch(controls['#goal-prospective'].textContent,/probability trial|Starter-aware model/);
      await controls['#goal-prev'].events.click();
      assert.equal(controls['#goal-date'].value,'2026-11-02');
    }
    controls['#goal-mode'].value='live';
    controls['#goal-mode'].events.change();
    assert.equal(controls['#goal-correct'].textContent,sport==='nhl'?'1':'0');
    assert.equal(controls['#goal-accuracy'].textContent,sport==='nhl'?'50.0%':'—');
    assert.equal(controls['#goal-total'].textContent,sport==='nhl'?'12':'3');
    assert.equal(controls['#goal-overall-accuracy'].textContent,sport==='nhl'?'40.0%':'—');
    if(sport!=='nhl') assert.match(controls['#goal-accuracy-calculation'].textContent,/No finished predictions yet/);
    assert.doesNotMatch(controls['#goal-accuracy-calculation'].textContent,/NaN|Infinity/);
    assert.equal(controls['#goal-ledger-body'].children.length,sport==='nhl'?4:1);
    if(sport!=='nhl') assert.match(controls['#goal-historical'].textContent,/Live model live-mod \+ pregame model pregame-: 0 correct \/ 0 settled/);
    assert.equal(new URL(calls[0],'http://localhost').searchParams.get('date'),sport==='nhl'?'2026-11-02':'2026-11-01');
  } else {
    const content=controls['#goal-board'].textContent;
    if(sport==='nhl') {
      assert.match(content,/Archived goal prediction · saved earlier/);
      assert.match(content,/This frozen earlier estimate has not been refreshed under the new exact-score policy/);
      assert.match(controls['#goal-model-note'].textContent,/No qualified exact-score model is active/);
    }
    assert.match(content,/Participant B.*Participant A/);
    assert.match(content,/Away.*Home/);
    assert.match(content,sport==='nhl'?/Live most likely exact final/:/Live predicted final/);
    assert.match(content,/Estimated final score; actual scores can be higher or lower/);
    assert.match(content,/Current score/);
    assert.match(content,/home 35, away 35 previous matches/);
    assert.match(content,/Final score/);
    assert.match(content,/Saved before the match:.*This pregame prediction stays fixed/);
    assert.doesNotMatch(content,/T12:00:00|T10:00:00|3\.00|Expected|undefined/i);
    if(sport==='nhl') {
      assert.match(content,/Most likely exact final goals/);
      assert.doesNotMatch(content,/1\.68|3\.42|2\.63|3\.87|4\.5|Projected averages/);
      assert.doesNotMatch(content,/Targets lower average goal error/);
      assert.match(content,/Current estimate computed.*latest approved model/);
      assert.match(content,/Saved whole-goal tracking pick \(away–home\): 2–4.*Goal performance grades this first saved estimate/);
      assert.match(content,/Current estimate unavailable: Current model unavailable.*Showing the saved tracking pick/);
      assert.match(content,/Estimated probability of the most-likely exact final: 7\.0%/);
      assert.match(content,/Most likely finals \(away–home\): 1–3 \(7\.0%\)/);
      assert.match(content,/80% model ranges per team/);
      assert.match(content,/Five or more goals: Participant B 18\.0%.*Participant A 25\.0%/);
      assert.match(content,/calibration is unverified/);
      assert.match(content,/Official starting goalies: away Away Goalie.*home Home Goalie/);
      assert.match(content,/Away starting skaters: Away Skater/);
      assert.match(content,/newly collected lineups are not yet used in the score forecast/);
    } else assert.doesNotMatch(content,/Estimated probability of this exact score|model ranges/i);
    const scores=[];
    function collectScores(item){if(item.className==='goal-predicted-score')scores.push(item);for(const child of item.children)collectScores(child);}
    collectScores(controls['#goal-board']);
    const scoreValues=scores.map(score=>score.children.filter(child=>child.tag==='div').map(column=>column.children.find(child=>child.tag==='strong').textContent));
    assert.ok(scoreValues.flat().every(value=>/^\d+$/.test(value)),'Every displayed goal score must be a whole number');
    if(sport==='nhl') {
      assert.deepEqual(scoreValues.at(-2),['2','3'],'The main score must use the joint exact-score decision');
      assert.deepEqual(scoreValues.at(-1),['2','3'],'Fractional goal-count inputs must fall back to the legal integer score');
    }
    assert.equal(controls['#goal-match-count'].textContent,sport==='nhl'?'5':'3');
    assert.equal(controls['#goal-live-count'].textContent,'1');
    const images=[];function walk(item){if(sport==='nhl'?String(item.className||'').includes('team-shield'):item.tag==='img')images.push(item);for(const child of item.children)walk(child);}walk(controls['#goal-board']);
    assert.ok(images.length>=4,'Both teams need badges in each card');
    assert.ok(images.every(item=>sport==='nhl'?item.tag!=='img'&&/^[A-Za-z]{1,3}$/.test(item.textContent):item.src.startsWith('/api/sports/'+sport+'/')));
    assert.equal(controls['#goal-form'],undefined);
    assert.equal(calls.some(url=>url.includes('action=predict')),false);
    await controls['#goal-prev'].events.click();
    assert.equal(controls['#goal-date'].value,'2026-10-31');
    if(['tennis','volleyball','table-tennis'].includes(sport)) assert.match(controls['#goal-model-note'].textContent,/Rally points are unavailable/);
  }
}
(async()=>{const selected=pages.filter(data=>!process.env.NHL_ONLY||data.sport==='nhl');for(const data of selected) await check(data);console.log(`${selected.length} goal prediction/performance pages: DOM rendering, team badges, local dates/times, integer scores, date navigation and performance results OK`);})().catch(error=>{console.error(error);process.exitCode=1;});
