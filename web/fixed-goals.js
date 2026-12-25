'use strict';
(() => {
  const $ = id => document.querySelector(id);
  const make = (tag, value, className) => {
    const item = document.createElement(tag);
    if (value !== undefined) item.textContent = value;
    if (className) item.className = className;
    return item;
  };
  const label = {scheduled:'Waiting for five-hour capture',captured:'Saved · waiting for the result',
    exact:'Successful · both exact',near_correct:'Successful · near-correct',missed:'Failed',
    excluded:'Excluded',missed_deadline:'Capture missed',stale_feed:'Feed delayed',inference_failure:'Capture error'};
  // India dates (21 Dec): the picker, "today" and every card use the viewer's own date and clock (IceDates in
  // theme.js). Stored boards stay keyed by the NHL (New York) date; a local day reads the one or two NHL dates
  // whose games start on it and keeps only those games. Without IceDates (old cached theme.js) nothing changes.
  const D = typeof window!=='undefined' && window.IceDates || null;
  const local = value => D ? D.dateTime(value) : new Date(value).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'short'});
  const today = () => D ? D.today() : new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const text = (id,value) => {if($(id)) $(id).textContent=value;};
  $('#signout')?.addEventListener('click',async()=>{
    try {const response=await fetch('/api/auth/logout',{method:'POST'});if(!response.ok)throw new Error('Sign out failed');window.location.assign('/login');}
    catch(error){text('#page-message',error.message);}
  });
  $('#club-search')?.addEventListener('submit',async event=>{
    event.preventDefault();
    try {
      const response=await fetch('/api/status');if(!response.ok)throw new Error('Team search unavailable');
      const {teams}=await response.json(),query=$('#club-query').value.trim().toLowerCase();
      const team=teams.find(t=>[t.name,t.abbreviation].some(n=>n.toLowerCase()===query)) ||
        (query&&teams.find(t=>t.name.toLowerCase().includes(query)));
      if(!team)throw new Error('Choose an NHL team name or abbreviation.');
      window.location.assign('/teams?team='+encodeURIComponent(team.abbreviation));
    } catch(error){text('#page-message',error.message);}
  });
  let request = 0, shownDay = null;
  function card(row) {
    const item = make('article',undefined,'live-game goal-match');
    item.append(make('h3',row.away_name+' vs '+row.home_name),make('p',local(row.start_time_utc),'goal-fixture-meta'));
    const teams = make('div',undefined,'scoreboard');
    for (const [side,index] of [['away',1],['home',0]]) {
      if(side==='home') teams.append(make('span','—','score-divider'));
      const team = make('div',undefined,'score-team '+side),image=make('img');
      image.src='/logos/'+encodeURIComponent(row[side])+'.svg';image.alt=row[side+'_name'];image.className='team-shield';
      team.append(image,make('b',row[side]),make('strong',row.prediction ? String(row.prediction.score[index]) : '—'));
      teams.append(team);
    }
    item.append(teams,make('p',label[row.result]||row.result,'ledger-result'));
    if (row.captured_at) item.append(make('p','Captured '+local(row.captured_at),'goal-fixture-meta'));
    else if(row.result==='scheduled') item.append(make('p','Capture by '+local(new Date(new Date(row.start_time_utc).valueOf()-5*3600000).toISOString()),'goal-fixture-meta'));
    if (row.actual) item.append(make('p','Final: '+row.away+' '+row.actual[1]+' – '+row.actual[0]+' '+row.home));
    if(row.reason) item.append(make('p',row.reason,'forecast-caution'));
    return item;
  }
  // Goal performance page: the same layout as the winner "Prediction performance" page, judged by the user's rule.
  const isPerformance = document.body.dataset.page==='goal-performance';
  const pct = v => v===null||v===undefined ? '—' : (v*100).toFixed(1)+'%';
  const dayLabel = (d, opts) => D ? D.dayLabel(d, opts) : new Date(d+'T12:00:00Z').toLocaleDateString([], opts||{month:'short',day:'numeric'});
  const ratio = (wins, total) => total ? wins+' of '+total+' = '+(wins/total*100).toFixed(1)+'%' : 'no finished matches yet';
  const STRICT_WORDS = 'the exact score, or one team exact and the other within 1 goal';
  const WINNER_WORDS = 'the predicted winner wins, and one score is exact or both are within ±1 goal';
  function buildPerformanceLayout() {
    const center=document.querySelector('.goal-center'); if(!center||$('#goal-rule-panel')) return;
    // Review 26 Dec: one row of equal tiles instead of two uneven boxes. Same figures as before, presentation only.
    const grid=make('section',undefined,'perf-strip goal-rule-strip');grid.id='goal-rule-cards';grid.setAttribute('aria-label','Goal prediction record');
    for(const [label,id,note] of [['Winner rule','goal-rule-overall','goal-rule-overall-note'],['Exact-score rule','goal-rule-strict','goal-rule-strict-note'],
      ['Finished matches','goal-rule-settled','goal-rule-settled-note'],['No prediction saved','goal-rule-missing','goal-rule-missing-note']]){
      const tile=make('div');const value=make('strong','—');value.id=id;const small=make('small','');small.id=note;
      tile.append(make('span',label),value,small);grid.append(tile);
    }
    center.before(grid);
    const panel=make('div',undefined,'daily-score-wrap');panel.id='goal-rule-panel';
    const head=make('div',undefined,'ledger-head');const hl=make('div');
    hl.append(make('h3','Day score · winner rule'));
    const date=make('p','','');date.id='goal-rule-date';head.append(hl,date);
    const score=make('div',undefined,'daily-score');
    for(const [label,id] of [['Success points','goal-rule-success'],['Failure points','goal-rule-failure'],['Pending','goal-rule-pending'],['Accuracy','goal-rule-accuracy']]){
      const box=make('article');const value=make('strong','0');value.id=id;box.append(make('span',label),value);score.append(box);
    }
    // The date card picks the day; the extra day buttons (and their note) are gone (review 26 Dec).
    const rule=make('p','','goal-rule-text');rule.id='goal-rule-text';
    panel.append(head,score,rule);
    const ledger=make('div',undefined,'prediction-ledger-wrap');
    const lh=make('div',undefined,'ledger-head');const lt=make('div');
    lt.append(make('h3','Goal prediction record'));
    lh.append(lt,make('p','Saved before each game starts.'));
    const region=make('div',undefined,'prediction-ledger');region.setAttribute('role','region');region.tabIndex=0;
    const table=make('table');const thead=make('thead');const tr=make('tr');
    for(const label of ['Match','Goal prediction','Current / final','True / false']) tr.append(make('th',label));
    thead.append(tr);const body=make('tbody');body.id='goal-rule-ledger';table.append(thead,body);region.append(table);ledger.append(lh,region);
    $('#fixed-status').after(panel,ledger);
    $('#fixed-games').hidden=true;  // success-rate boxes stay visible here (moved from Goal prediction, 21 Dec)
  }
  function chart(days) {
    const scored=days.filter(d=>d.accuracy!==null).sort((a,b)=>a.date.localeCompare(b.date)).slice(-7);
    const host=$('#goal-rule-chart');
    if(!host) return;
    if(!scored.length){host.replaceChildren(make('p','A trend appears after predictions are settled.','empty-state'));return;}
    const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 280 100');svg.setAttribute('role','img');
    svg.setAttribute('aria-label','Daily goal prediction accuracy: '+scored.map(d=>d.date+' '+pct(d.accuracy)).join(', '));
    const part=(tag,attrs)=>{const el=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);svg.append(el);return el;};
    const pts=scored.map((d,i)=>[scored.length===1?140:12+i*256/(scored.length-1),78-d.accuracy*65]);
    if(pts.length>1){part('polygon',{points:[pts[0][0]+',80',...pts.map(p=>p.join(',')),pts.at(-1)[0]+',80'].join(' '),fill:'#69c1ff22'});
      part('polyline',{points:pts.map(p=>p.join(',')).join(' '),fill:'none',stroke:'#69c1ff','stroke-width':2,'stroke-linejoin':'round'});}
    pts.forEach(([cx,cy],i)=>{const dot=part('circle',{cx,cy,r:3,fill:'#f4f6fb',stroke:'#69c1ff','stroke-width':1.5});
      const tip=document.createElementNS(ns,'title');tip.textContent=scored[i].date+': '+pct(scored[i].accuracy);dot.append(tip);});
    const day=v=>dayLabel(v);
    const labels=make('div','','chart-labels');labels.append(make('span',day(scored[0].date)),make('span',day(scored.at(-1).date)));
    host.replaceChildren(svg,labels);
  }
  function renderRule(rule, day, strict, localRecords) {
    buildPerformanceLayout();
    const o=rule.overall,settled=o.success_points+o.failure_points;
    $('#goal-rule-overall').textContent=settled?pct(o.accuracy):'—';
    text('#goal-rule-overall-note',settled?o.success_points+' of '+settled+' right':'no finished matches yet');
    const strictSettled=strict?strict.settled||0:0;
    $('#goal-rule-strict').textContent=strictSettled?pct((strict.successful||0)/strictSettled):'—';
    text('#goal-rule-strict-note',strictSettled?(strict.successful||0)+' of '+strictSettled+' right':'no finished matches yet');
    $('#goal-rule-settled').textContent=String(settled);
    text('#goal-rule-settled-note',o.pending?o.pending+' still to play':'since tracking began');
    // India dates (all pages, 21 Dec): regroup the per-game results by the viewer's date of puck drop.
    if(D&&Array.isArray(rule.games)) rule={...rule,days:D.regroup(rule.games,r=>({true:'success_points',false:'failure_points',pending:'pending',not_predicted:'not_predicted'})[r],
      {success_points:0,failure_points:0,pending:0,not_predicted:0})};
    chart(rule.days);
    $('#goal-rule-missing').textContent=String(o.not_predicted);
    $('#goal-rule-missing-note').textContent='not counted either way';
    let today=rule.days.find(d=>d.date===day)||{success_points:0,failure_points:0,pending:0,not_predicted:0,accuracy:null};
    if(localRecords){  // the picked day is a local (India) day: count its own games
      const n=r=>localRecords.filter(x=>x.result===r).length,sp=n('true'),fp=n('false');
      today={success_points:sp,failure_points:fp,pending:n('pending'),not_predicted:n('not_predicted'),accuracy:sp+fp?sp/(sp+fp):null};
      rule={...rule,records:localRecords};
    }
    $('#goal-rule-success').textContent=String(today.success_points);$('#goal-rule-failure').textContent=String(today.failure_points);
    $('#goal-rule-pending').textContent=String(today.pending);$('#goal-rule-accuracy').textContent=today.accuracy===null?'—':pct(today.accuracy);
    $('#goal-rule-date').textContent=dayLabel(day,{weekday:'long',year:'numeric',month:'short',day:'numeric'})+(today.not_predicted?' · '+today.not_predicted+' not predicted':'');
    $('#goal-rule-text').textContent='Correct means: '+rule.rule;
    if($('#goal-rule-history')) $('#goal-rule-history').replaceChildren(...rule.days.map(d=>{
      // Days are already local when regrouped; older payloads without per-game lines use the 7 pm New York rule.
      const target=!D||rule.games?d.date:D.dayOf(Date.parse(d.date+'T19:00:00-05:00'));
      const item=make('button',undefined,'score-day');item.type='button';item.classList.toggle('selected',target===day);item.setAttribute('aria-pressed',String(target===day));
      item.addEventListener('click',()=>{$('#fixed-date').value=target;load();});
      item.append(make('span',(D&&rule.games?'':'NHL ')+dayLabel(d.date)),make('strong',d.success_points+' success · '+d.failure_points+' failure'),
        make('small',d.accuracy===null?(d.pending?d.pending+' pending':d.not_predicted+' not predicted'):pct(d.accuracy)+' accuracy'+(d.not_predicted?' · '+d.not_predicted+' not predicted':'')));
      return item;}));
    const verdict={true:'True',false:'False',pending:'Pending',not_predicted:'Not predicted'};
    const css={true:'true',false:'false',pending:'pending',not_predicted:'not_scored'};
    $('#goal-rule-ledger').replaceChildren(...rule.records.map(r=>{
      const row=make('tr');const match=make('td');match.append(make('strong',r.away+' @ '+r.home),make('small',r.away_name+' · '+r.home_name));
      const pick=make('td');
      if(r.prediction) pick.append(make('strong',r.away+' '+r.prediction[1]+' — '+r.prediction[0]+' '+r.home),make('small','Saved before the game · '+local(r.captured_at)));
      else pick.append(make('strong',r.result==='not_predicted'?'No prediction saved':'Waiting for capture'),make('small',r.result==='not_predicted'?'No prediction saved before the start':'Capture by '+local(new Date(new Date(r.start_time_utc).valueOf()-5*3600000).toISOString())));
      const current=make('td');
      if(r.actual) current.append(make('strong',r.away+' '+r.actual[1]+' — '+r.actual[0]+' '+r.home),make('small','Final · winner '+(r.actual[0]>r.actual[1]?r.home_name:r.away_name)));
      else if(r.result==='not_predicted') current.append(make('strong',new Date(r.start_time_utc)>new Date()?'Not scored':'Played · not scored'),make('small','No saved prediction to check · '+local(r.start_time_utc)));
      else current.append(make('strong',new Date(r.start_time_utc)>new Date()?'Awaiting puck drop':'Awaiting final'),make('small',local(r.start_time_utc)));
      row.append(match,pick,current,make('td',verdict[r.result],'ledger-result '+css[r.result]));return row;}));
    if(!rule.records.length){const row=make('tr');const cell=make('td','No NHL games on this day'+(D?' ('+D.zoneWords+').':'.'));cell.colSpan=4;row.append(cell);$('#goal-rule-ledger').append(row);}
  }
  function render(payload) {
    const fixed=payload.fixed_pair;
    if(isPerformance && fixed?.user_rule) renderRule(fixed.user_rule, $('#fixed-date').value, fixed.summary, payload.local_rule_records);
    if(!fixed) throw new Error('Selected model unavailable');
    // The page subtitle explains the model in one line; no "Experimental" tag inside the card (review 26 Dec).
    if($('#fixed-model')) $('#fixed-model').hidden=true;
    // Review 26 Dec: the rates now sit once in the tile row at the top of Goal performance; the strict / winner
    // boxes, "Both numbers are right", "More details" and the totals note repeated them and are gone.
    const summary=$('#fixed-summary');if(summary){summary.replaceChildren();summary.hidden=true;}
    // Real picks first; games whose capture was missed go last and look quieter.
    const quiet=new Set(['missed_deadline','inference_failure']);
    const ordered=[...fixed.records.filter(r=>!quiet.has(r.result)),...fixed.records.filter(r=>quiet.has(r.result))];
    if(D) ordered.sort((a,b)=>String(a.start_time_utc).localeCompare(String(b.start_time_utc))||0);
    $('#fixed-games').replaceChildren(...ordered.map(row=>{const item=card(row);if(quiet.has(row.result))item.className+=' goal-capture-missed';return item;}));
    if(!fixed.records.length) $('#fixed-games').append(make('p','No NHL games on this day'+(D?' ('+D.zoneWords+')':'')+'.','sport-empty'));
    $('#fixed-status').textContent=fixed.error|| (payload.feed_stale ? 'Feed delayed' : '');
    text('#refresh-status',payload.feed_stale||fixed.error?'Feed delayed':'Feed checked '+new Date().toLocaleTimeString());
    // The retired goal model's results are no longer shown (review 26 Dec).
  }
  async function load() {
    if(!$('#fixed-date').value) $('#fixed-date').value=today();
    const current=++request;
    if(shownDay!==$('#fixed-date').value){$('#fixed-games').replaceChildren();$('#fixed-summary').replaceChildren();$('#fixed-status').textContent='Loading…';}
    try {
      const day=$('#fixed-date').value;
      const one=async nhlDay=>{
        const response=await fetch('/api/goals?'+new URLSearchParams({sport:'nhl',competition:'nhl',
          action:document.body.dataset.page==='goal-performance'?'performance':'board',date:nhlDay}));
        if(response.status===401) {window.location.assign('/login');return null;}
        const payload=await response.json();
        if(!response.ok)throw new Error(payload.error||'Prediction feed unavailable');
        return payload;
      };
      let payload;
      if(!D) payload=await one(day);
      else {
        const nhl=D.nhlDays(day),settled=await Promise.allSettled(nhl.map(one));
        if(settled.some(r=>r.status==='fulfilled'&&r.value===null)) return;
        const ok=settled.map((r,i)=>r.status==='fulfilled'&&r.value?.fixed_pair?[nhl[i],r.value]:null).filter(Boolean);
        if(!ok.length){const bad=settled.find(r=>r.status==='rejected');throw bad?bad.reason:new Error('Prediction feed unavailable');}
        const mine=(rows)=>{const seen=new Set();return rows.filter(r=>{const k=r.game_id||r.away+r.home+r.start_time_utc;
          if(D.dayOf(r.start_time_utc)!==day||seen.has(k))return false;seen.add(k);return true;});};
        const base=(ok.find(([n])=>n===day)||ok.at(-1))[1];
        const records=mine(ok.flatMap(([,p])=>p.fixed_pair.records||[]));
        const ruleRecords=mine(ok.flatMap(([,p])=>p.fixed_pair.user_rule?.records||[]));
        payload={...base,feed_stale:ok.some(([,p])=>p.feed_stale),local_rule_records:base.fixed_pair.user_rule?ruleRecords:undefined,
          fixed_pair:{...base.fixed_pair,records,error:ok.map(([,p])=>p.fixed_pair.error).find(Boolean)||null}};
      }
      if(current!==request||!payload)return;
      render(payload);
      shownDay=$('#fixed-date').value;
    } catch(error) {if(current===request){$('#fixed-status').textContent=error.message;text('#refresh-status','Feed unavailable');}}
  }
  $('#fixed-date').value=new URLSearchParams(window.location.search).get('day')||today();
  $('#fixed-date').addEventListener('change',load);
  for(const [id,offset] of [['#fixed-prev',-1],['#fixed-next',1],['#fixed-today',0]]) $(id)?.addEventListener('click',()=>{
    const value=new Date(($('#fixed-date').value||today())+'T12:00:00Z');value.setUTCDate(value.getUTCDate()+offset);
    $('#fixed-date').value=offset ? value.toISOString().slice(0,10):today();load();
  });
  // Midnight rollover (India dates, 21 Dec): if the picker still shows the old "today", move it to the new today.
  let shownToday=today();
  load();setInterval(()=>{const now=today();if(now!==shownToday){if($('#fixed-date').value===shownToday)$('#fixed-date').value=now;shownToday=now;}
    if(!document.hidden)load();},15000);
})();
