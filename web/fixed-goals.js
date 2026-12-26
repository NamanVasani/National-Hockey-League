'use strict';
(() => {
  const $ = id => document.querySelector(id);
  const make = (tag, value, className) => {
    const item = document.createElement(tag);
    if (value !== undefined) item.textContent = value;
    if (className) item.className = className;
    return item;
  };
  // One label everywhere, by the owner's winner rule: the predicted winner wins, and one score is exact or both are
  // within 1 goal (the same check as score_decision.rule_success; older published copies have no rule_result yet).
  const NO_PICK = ['missed_deadline','inference_failure'];
  function ruleRight(pick, actual) {
    const [ph,pa]=pick,[ah,aa]=actual;
    if(ph===ah&&pa===aa) return true;
    if(ph===pa) return ah===aa&&Math.abs(ph-ah)<=1;
    if((ph>pa)!==(ah>aa)||ah===aa) return false;
    return ph===ah||pa===aa||(Math.abs(ph-ah)<=1&&Math.abs(pa-aa)<=1);
  }
  function verdict(row) {
    if(row.result==='excluded') return 'excluded';
    if(NO_PICK.includes(row.result)) return 'not_predicted';
    if(row.captured_at&&row.prediction&&row.actual)
      return (typeof row.rule_result==='boolean'?row.rule_result:ruleRight(row.prediction.score,row.actual))?'true':'false';
    if(!row.captured_at&&new Date(row.start_time_utc)<new Date()) return 'not_predicted';  // started without a saved pick
    return 'pending';
  }
  const words = row => ({true:'Right',false:'Wrong',not_predicted:'No pick saved',excluded:'Not counted'})[verdict(row)] ||
    (row.captured_at?'Pick saved':'Pick not out yet');
  const tone = row => ({true:'pick-correct',false:'pick-missed'})[verdict(row)] || '';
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
      const plain=v=>String(v||'').normalize('NFD').replace(/[\u0300-\u036f.]/g,'').replace(/\s+/g,' ').trim().toLowerCase();
      const {teams}=await response.json(),query=plain($('#club-query').value);
      const team=teams.find(t=>[t.name,t.abbreviation].some(n=>plain(n)===query)) ||
        (query&&teams.find(t=>plain(t.name).includes(query)));
      if(!team)throw new Error('No team found. Try a name like Boston or a code like BOS.');
      window.location.assign('/teams?team='+encodeURIComponent(team.abbreviation));
    } catch(error){if(typeof window.IceSearchNote==='function')window.IceSearchNote(error.message);else text('#page-message',error.message);}
  });
  let request = 0, shownDay = null, totals = null;
  const badge = (code,name) => window.IceTeamColors?.badge ? window.IceTeamColors.badge(code,name) : make('span',code,'team-shield');
  const pickBy = row => local(new Date(new Date(row.start_time_utc).valueOf()-5*3600000).toISOString());
  // One rectangle per game: the predicted and the final score side by side under equally clear headings.
  function card(row) {
    const item = make('article',undefined,'sheet-card goal-card goal-match');
    const head=make('div',undefined,'sheet-head');
    head.append(make('span',words(row),('dash-chip '+tone(row)).trim()),make('span',local(row.start_time_utc),'sheet-when'));
    const table=make('div',undefined,'goal-table'),titles=make('div',undefined,'goal-row goal-titles');
    const final=make('span','Final');final.append(make('span',' score','goal-long'));
    titles.append(make('span','Team'),make('span','Predicted'),final);
    table.append(titles);
    for (const [side,index] of [['away',1],['home',0]]) {
      const line=make('div',undefined,'goal-row'),team=make('div',undefined,'goal-team');
      team.append(badge(row[side],row[side+'_name']),make('span',row[side+'_name'],'sheet-name'));
      line.append(team,make('strong',row.prediction?String(row.prediction.score[index]):'–'),make('strong',row.actual?String(row.actual[index]):'–'));
      table.append(line);
    }
    item.append(make('h3',row.away_name+' vs '+row.home_name,'visually-hidden'),head,table);
    const v=verdict(row);
    item.append(make('p',row.captured_at?'Pick saved '+local(row.captured_at):v==='not_predicted'?'No pick was saved before this game, so it is not counted.'
      :v==='excluded'?'The game changed after the pick, so it is not counted.':'The pick appears by '+pickBy(row)+'.','sheet-foot'));
    return item;
  }
  // Goal performance page: the same layout as the winner "Prediction performance" page, judged by the user's rule.
  const isPerformance = document.body.dataset.page==='goal-performance';
  const pct = v => v===null||v===undefined ? '—' : (v*100).toFixed(1)+'%';
  const dayLabel = (d, opts) => D ? D.dayLabel(d, opts) : new Date(d+'T12:00:00Z').toLocaleDateString([], opts||{month:'short',day:'numeric'});
  const RULE_WORDS = 'A pick is right when the predicted winner wins, and one score is exact or both are within 1 goal.';
  const OFFICIAL_START = '2026-12-21';  // India date of the official goal pick record
  function buildPerformanceLayout() {
    const center=document.querySelector('.goal-center'); if(!center||$('#goal-rule-panel')) return;
    // Owner request 26 Dec: a donut and a line graph of the same finished picks, two equal boxes in one container.
    const box=make('section',undefined,'panel goal-charts');box.id='goal-charts';box.setAttribute('aria-label','Goal picks so far');
    const boxes=make('div',undefined,'goal-charts-grid'),donut=make('div',undefined,'goal-chart-box'),line=make('div',undefined,'goal-chart-box');
    donut.id='goal-donut';line.id='goal-line';boxes.append(donut,line);
    const note=make('p','','goal-charts-note');note.id='goal-charts-note';
    box.append(make('h2','Goal picks so far'),boxes,note);
    center.before(box);
    const panel=make('div',undefined,'daily-score-wrap');panel.id='goal-rule-panel';
    const head=make('div',undefined,'ledger-head');const hl=make('div');
    hl.append(make('h3','Results on this day'));
    const date=make('p','','');date.id='goal-rule-date';head.append(hl,date);
    const score=make('div',undefined,'daily-score');
    for(const [label,id] of [['Right','goal-rule-success'],['Wrong','goal-rule-failure'],['Still to finish','goal-rule-pending'],['Accuracy','goal-rule-accuracy']]){
      const box=make('article');const value=make('strong','0');value.id=id;box.append(make('span',label),value);score.append(box);
    }
    // The date card picks the day; the extra day buttons (and their note) are gone (review 26 Dec).
    panel.append(head,score);
    const ledger=make('div',undefined,'prediction-ledger-wrap');
    const lh=make('div',undefined,'ledger-head');const lt=make('div');
    lt.append(make('h3','Goal prediction record'));
    lh.append(lt,make('p','Saved before each game starts.'));
    const region=make('div',undefined,'prediction-ledger');region.setAttribute('role','region');region.tabIndex=0;
    const table=make('table');const thead=make('thead');const tr=make('tr');
    for(const label of ['Match','Predicted score','Final score','Result']) tr.append(make('th',label));
    thead.append(tr);const body=make('tbody');body.id='goal-rule-ledger';table.append(thead,body);region.append(table);ledger.append(lh,region);
    $('#fixed-status').after(panel,ledger);
    $('#fixed-games').hidden=true;  // success-rate boxes stay visible here (moved from Goal prediction, 21 Dec)
  }
  // ---- Donut + line graph (Goal performance) ----
  const SVG='http://www.w3.org/2000/svg';
  const shape=(tag,attrs,value)=>{const el=document.createElementNS(SVG,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,String(v));if(value!==undefined)el.textContent=value;return el;};
  let lineMode='week', lineDays=[], lineWidth=0, emptyWords='no finished picks yet';
  function drawDonut(right,total) {
    const host=$('#goal-donut'); if(!host) return;
    const wrap=make('div',undefined,'goal-donut-wrap'),r=80,round=2*Math.PI*r,share=total?right/total:0;
    const svg=shape('svg',{viewBox:'0 0 200 200',role:'img','aria-label':total?right+' of '+total+' goal picks right':'No finished goal picks yet'});
    svg.append(shape('circle',{cx:100,cy:100,r,class:'donut-track'}));
    if(right) svg.append(shape('circle',{cx:100,cy:100,r,class:'donut-value','stroke-dasharray':share*round+' '+round,transform:'rotate(-90 100 100)'}));
    const mid=make('div',undefined,'goal-donut-text');
    mid.append(make('strong',total?pct(share):'—'),make('span',total?right+' of '+total+' right':emptyWords));
    wrap.append(svg,mid);
    host.replaceChildren(make('h3','Share of right goal picks'),wrap,make('p',RULE_WORDS,'goal-chart-words'));
  }
  function lineGroups(days,mode) {
    const groups=new Map();
    for(const d of [...days].sort((a,b)=>a.date.localeCompare(b.date))) {
      if(!(d.success_points+d.failure_points)) continue;  // days without finished picks are left out, never drawn as 0
      let key=d.date;
      if(mode==='month') key=key.slice(0,7);
      else if(mode==='week'){const x=new Date(key+'T12:00:00Z');x.setUTCDate(x.getUTCDate()-(x.getUTCDay()+6)%7);key=x.toISOString().slice(0,10);}
      const g=groups.get(key)||{key,right:0,wrong:0};g.right+=d.success_points;g.wrong+=d.failure_points;groups.set(key,g);
    }
    return [...groups.values()].slice(-{day:14,week:8,month:12}[mode]);
  }
  function drawLine() {
    const host=$('#goal-line'); if(!host) return;
    const mode=lineMode,points=lineGroups(lineDays,mode);
    const show=(iso,opts)=>new Date(iso+'T12:00:00Z').toLocaleDateString('en-IN',{timeZone:'UTC',...opts});
    const name=g=>mode==='month'?show(g.key+'-01',{month:'short'}):show(g.key,{day:'numeric',month:'short'});
    const long=g=>mode==='month'?show(g.key+'-01',{month:'long',year:'numeric'}):mode==='week'?'Week of '+name(g):show(g.key,{weekday:'short',day:'numeric',month:'short'});
    const say=g=>long(g)+': '+g.right+' right, '+g.wrong+' wrong';
    const tabs=make('div',undefined,'acc-tabs');tabs.setAttribute('role','group');tabs.setAttribute('aria-label','Show goal picks by');
    for(const [value,title] of [['day','Day'],['week','Week'],['month','Month']]) {
      const b=make('button',title,'acc-tab'+(value===mode?' is-on':''));b.type='button';b.setAttribute('aria-pressed',String(value===mode));
      b.addEventListener('click',()=>{lineMode=value;drawLine();host.querySelector('.acc-tab.is-on')?.focus();});tabs.append(b);
    }
    const heading=make('h3','Right goal picks over time');
    if(!points.length){host.replaceChildren(heading,tabs,make('p',emptyWords==='updating'?'The line appears after the next data update.':'The line appears after the first games finish.','goal-chart-words'));return;}
    const right=points.reduce((n,g)=>n+g.right,0),all=right+points.reduce((n,g)=>n+g.wrong,0);
    const unit={day:'game day',week:'week',month:'month'}[mode];
    const intro=make('p',undefined,'goal-chart-words');
    intro.append((points.length===1?'Last '+unit:'Last '+points.length+' '+unit+'s')+': ',make('strong',right+' of '+all),' goal picks were right.');
    const W=Math.max(260,Math.round(host.clientWidth-42||420)),H=250,L=38,R=16,T=26,B=32;lineWidth=host.clientWidth;
    const x=i=>points.length===1?(L+W-R)/2:L+14+i*(W-L-R-28)/(points.length-1),y=v=>T+(1-v/100)*(H-T-B);
    const svg=shape('svg',{viewBox:'0 0 '+W+' '+H,role:'group',class:'goal-line-svg','aria-label':'Right goal picks out of every 100, by '+mode});
    for(const v of [0,25,50,75,100]){svg.append(shape('line',{x1:L,x2:W-R,y1:y(v),y2:y(v),class:'line-grid'}),shape('text',{x:L-8,y:y(v)+5,'text-anchor':'end',class:'line-axis'},String(v)));}
    const value=g=>g.right/(g.right+g.wrong)*100;
    if(points.length>1) svg.append(shape('polyline',{points:points.map((g,i)=>x(i)+','+y(value(g))).join(' '),class:'line-path'}));
    const gap=points.length>1?x(1)-x(0):W,every=Math.max(1,Math.ceil(62/gap)),last=points.length-1;
    const detail=make('p','','acc-detail');detail.setAttribute('aria-live','polite');
    const dots=[],pick=i=>{detail.textContent=say(points[i]);dots.forEach((d,n)=>d.classList.toggle('is-picked',n===i));};
    points.forEach((g,i)=>{
      const dot=shape('g',{class:'line-point',role:'button',tabindex:0,'aria-label':say(g)}),half=Math.min(gap/2,60),v=value(g);
      dot.append(shape('rect',{x:x(i)-half,y:T-14,width:half*2,height:H-T-B+20,class:'line-hit'}),shape('circle',{cx:x(i),cy:y(v),r:6,class:'line-dot'}));
      if(gap>=34) dot.append(shape('text',{x:x(i),y:y(v)-13,'text-anchor':'middle',class:'line-value'},String(Math.round(v))));
      if(i===last||(i%every===0&&last-i>=every)) dot.append(shape('text',{x:i===last&&last?Math.min(x(i),W-24):x(i),y:H-8,'text-anchor':'middle',class:'line-axis'},name(g)));
      for(const e of ['click','pointerenter','focus']) dot.addEventListener(e,()=>pick(i));
      dot.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();pick(i);}});
      dots.push(dot);svg.append(dot);
    });
    host.replaceChildren(heading,tabs,intro,svg,detail,make('p','Higher is better. 30 means 30 right out of every 100 picks.','goal-chart-axis'));
    pick(last);
  }
  if(isPerformance&&typeof window.addEventListener==='function') window.addEventListener('resize',()=>{const h=$('#goal-line');if(h&&h.clientWidth!==lineWidth)drawLine();});
  let drawn='';
  function renderCharts(rule, summary) {
    // India dates: every finished pick is placed on the viewer's own date of puck drop.
    const days=D&&Array.isArray(rule.games)?D.regroup(rule.games,r=>({true:'success_points',false:'failure_points'})[r],{success_points:0,failure_points:0}):rule.days;
    const add=list=>list.reduce((n,d)=>[n[0]+d.success_points,n[1]+d.success_points+d.failure_points],[0,0]);
    const [right,total]=add(days),[since,sinceAll]=add(days.filter(d=>d.date>=OFFICIAL_START));
    const none=rule.overall.not_predicted||0,exact=summary?.exact||0;
    const key=JSON.stringify([days,none,exact]); if(key===drawn) return; drawn=key;  // the 15-second refresh keeps a tapped dot
    // A copy published before this version counts only the newest model release: say it is updating, not "none".
    emptyWords=!total&&(summary?.settled||0)>0?'updating':'no finished picks yet';
    lineDays=days;drawDonut(right,total);drawLine();
    const parts=[];
    if(total) parts.push('Both scores exactly right: '+exact+' of '+total+'.');
    if(none) parts.push('No pick was saved for '+none+' games, so they are not counted.');
    if(total>sinceAll) parts.push('This includes test picks from before the official record. Official record since '+dayLabel(OFFICIAL_START,{day:'numeric',month:'short'})+': '+since+' of '+sinceAll+' right. Before that: '+(right-since)+' of '+(total-sinceAll)+'.');
    text('#goal-charts-note',parts.join(' '));
  }
  function renderRule(rule, day, summary, records) {
    buildPerformanceLayout();
    renderCharts(rule, summary);
    const rows=records.filter(r=>verdict(r)!=='excluded'),count=v=>rows.filter(r=>verdict(r)===v).length;
    const sp=count('true'),fp=count('false'),none=count('not_predicted');
    text('#goal-rule-success',String(sp));text('#goal-rule-failure',String(fp));
    text('#goal-rule-pending',String(count('pending')));text('#goal-rule-accuracy',sp+fp?pct(sp/(sp+fp)):'—');
    text('#goal-rule-date',dayLabel(day,{year:'numeric'})+(none?' · '+none+' with no pick saved':''));
    $('#goal-rule-ledger').replaceChildren(...rows.map(r=>{
      const v=verdict(r),row=make('tr'),match=make('td');match.append(make('strong',r.away+' @ '+r.home),make('small',r.away_name+' · '+r.home_name));
      const pick=make('td');
      if(r.prediction) pick.append(make('strong',r.away+' '+r.prediction.score[1]+' – '+r.prediction.score[0]+' '+r.home),make('small','Saved '+local(r.captured_at)));
      else pick.append(make('strong',v==='not_predicted'?'No pick saved':'Not out yet'),make('small',v==='not_predicted'?'Not counted':'Appears by '+pickBy(r)));
      const final=make('td');
      if(r.actual) final.append(make('strong',r.away+' '+r.actual[1]+' – '+r.actual[0]+' '+r.home),make('small','Winner: '+(r.actual[0]>r.actual[1]?r.home_name:r.away_name)));
      else final.append(make('strong',new Date(r.start_time_utc)>new Date()?'Not started':v==='not_predicted'?'Finished':'Waiting for the final score'),make('small',local(r.start_time_utc)));
      pick.dataset.label='Predicted';final.dataset.label='Final';
      row.append(match,pick,final,make('td',v==='pending'?'Waiting':words(r),'ledger-result '+({true:'true',false:'false',pending:'pending'}[v]||'not_scored')));return row;}));
    if(!rows.length){const row=make('tr'),cell=make('td','No NHL games on this day'+(D?' ('+D.zoneWords+').':'.'));cell.colSpan=4;row.append(cell);$('#goal-rule-ledger').append(row);}
  }
  function render(payload) {
    const fixed=payload.fixed_pair;
    if(isPerformance && fixed?.user_rule) renderRule(payload.totals.user_rule, $('#fixed-date').value, payload.totals.summary, fixed.records);
    if(!fixed) throw new Error('Selected model unavailable');
    // The page subtitle explains the model in one line; no "Experimental" tag inside the card (review 26 Dec).
    if($('#fixed-model')) $('#fixed-model').hidden=true;
    // Review 26 Dec: the rates now sit once in the tile row at the top of Goal performance; the strict / winner
    // boxes, "Both numbers are right", "More details" and the totals note repeated them and are gone.
    const summary=$('#fixed-summary');if(summary){summary.replaceChildren();summary.hidden=true;}
    // Games in start order; one without a saved pick looks quieter.
    const ordered=[...fixed.records];
    if(D) ordered.sort((a,b)=>String(a.start_time_utc).localeCompare(String(b.start_time_utc))||0);
    $('#fixed-games').replaceChildren(...ordered.map(row=>{const item=card(row);if(verdict(row)==='not_predicted')item.className+=' goal-capture-missed';return item;}));
    if(!fixed.records.length) $('#fixed-games').append(make('p','No NHL games on this day'+(D?' ('+D.zoneWords+')':'')+'.','sport-empty'));
    // A delay only matters while a game of this day is being played; finished and future days say nothing.
    const playing=fixed.records.some(r=>!r.actual&&r.captured_at&&Date.now()-new Date(r.start_time_utc)>0&&Date.now()-new Date(r.start_time_utc)<4*3600000);
    $('#fixed-status').textContent=fixed.error|| (payload.feed_stale&&playing ? 'Scores are running late and will update by themselves.' : '');
    const day=$('#fixed-date').value;
    if(!fixed.records.length&&day>=today()&&typeof window.IceNextGames==='function') window.IceNextGames(day).then(next=>{
      if(!next||$('#fixed-date').value!==day||$('#fixed-status').querySelector('a')) return;
      const link=make('a','Next games: '+dayLabel(next)+' →','module-inline-link next-games-link');
      link.href=window.location.pathname+'?day='+encodeURIComponent(next);$('#fixed-status').append(link);});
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
        payload={...base,feed_stale:ok.some(([,p])=>p.feed_stale),
          fixed_pair:{...base.fixed_pair,records,error:ok.map(([,p])=>p.fixed_pair.error).find(Boolean)||null}};
      }
      if(!payload) return;
      if(isPerformance&&payload.fixed_pair) {
        // Totals cover the whole record, so they come from the newest published day, whichever day is picked.
        const nhlToday=new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
        if(!totals||Date.now()-totals.at>60000) {try{const p=await one(nhlToday);if(p?.fixed_pair?.user_rule)totals={at:Date.now(),pair:p.fixed_pair};}catch(_e){/* the picked day's copy is used */}}
        payload.totals=totals?totals.pair:payload.fixed_pair;
      }
      if(current!==request)return;
      render(payload);
      shownDay=$('#fixed-date').value;
    } catch(error) {if(current===request){$('#fixed-status').textContent=error.message;}}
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
