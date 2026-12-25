'use strict';
// Offline DOM smoke check: execute the real shared script against each rendered page.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const pages = JSON.parse(execFileSync('python3', ['-c',
  'import app,json; print(json.dumps({path: {"key": meta[0], "html": app.render_page(path)} for path,meta in app.PAGE_ROUTES.items()}))'],
  {encoding: 'utf8', env: {...process.env, PYTHONDONTWRITEBYTECODE: '1'}}));
const source = fs.readFileSync('web/app.js', 'utf8').replace('\ninitialize();\n', '\n');

class Element {
  constructor(tag = 'div') {
    this.tag = tag; this.children = []; this.attributes = {}; this.events = {}; this.value = '';
    this.style = {setProperty() {}}; this.classes = new Set(); this.scrollTop = 0;
    this.classList = {add: x => this.classes.add(x), remove: x => this.classes.delete(x),
      toggle: (x, on) => on ? this.classes.add(x) : this.classes.delete(x)};
  }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return (this.text || '') + this.children.map(x => x.textContent).join(' '); }
  append(...items) { for (const item of items) this.children.push(...(item.tag === 'fragment' ? item.children : [item])); }
  replaceChildren(...items) { this.children = []; this.text = ''; this.append(...items); }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.events[key] = callback; }
  querySelector() { return new Element('button'); }
}

async function checkPage(route, page) {
  // The dashboard animation and its pause control were removed (review 26 Dec).
  assert.equal(page.html.includes('id="motion-toggle"'), false, 'No page shows the old pause control');
  const controls = Object.fromEntries([...page.html.matchAll(/\bid="([^"]+)"/g)].map(([, id]) => ['#' + id, new Element()]));
  const today = new Intl.DateTimeFormat('en-CA', {timeZone:'America/New_York', year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const teams = [{abbreviation: 'WPG', name: 'Winnipeg Jets'}, {abbreviation: 'DET', name: 'Detroit Red Wings'}];
  const seasons = [{season: 20252026, label: '2025–26 season'}, {season: 20262027, label: '2026–27 season'}];
  const game = {game_id: 1, state: 'OFF', away: 'WPG', home: 'DET', away_name: teams[0].name,
    home_name: teams[1].name, away_score: 3, home_score: 2, away_probability: 1, home_probability: 0,
    winner_name: teams[0].name, pregame_winner_name: teams[0].name, pregame_winner: 'WPG',
    pregame_result: 'true', estimate_kind: 'final', start_time_utc: today + 'T12:00:00Z'};
  const calls = [];
  const context = {
    console, Date, URLSearchParams, setInterval() {}, window: {location: {search: '', assign() {}}},
    document: {body: {dataset: {page: page.key,
      performanceStart: page.html.match(/data-performance-start="([^"]+)"/)[1]}}, hidden: false,
      querySelector: selector => selector === '.notification-dot' ? new Element() : controls[selector] || null,
      createElement: tag => new Element(tag), createElementNS: (_ns, tag) => new Element(tag),
      createTextNode: text => { const e = new Element('text'); e.textContent = text; return e; },
      createDocumentFragment: () => new Element('fragment'), addEventListener() {}},
    fetch: async url => {
      calls.push(url);
      const path = url.split('?')[0];
      const payload = {
        '/api/status': {teams, archive_seasons: seasons, data_cutoff: today, team_count: 2},
        '/api/live': {games: [game], data_cutoff: today, polled_at: new Date().toISOString(), refresh_seconds: 15},
        '/api/predictions': {days: [{date: today, success_points: 3, failure_points: 1, pending: 0, accuracy: .75}]},
        '/api/estimates': {games: [game], data_cutoff: today, polled_at: new Date().toISOString(), refresh_seconds: 15},
        '/api/schedule': {games: [{...game, game_type: 'Regular season'}]},
        '/api/history': {games: [], team_name: teams[0].name},
        '/api/nhl/standings': {date: today, note: 'Official points.', source: 'Official NHL standings', team_count: 2, divisions: [
          {name: 'Central', conference: 'Western', teams: [{abbrev: 'WPG', name: 'Winnipeg Jets', division_rank: 1, played: 30, wins: 20, losses: 8, ot_losses: 2, points: 42, point_pct: .7, goals_for: 100, goals_against: 80, goal_diff: 20, last10: '7-2-1', streak: 'W3'}]},
          {name: 'Atlantic', conference: 'Eastern', teams: [{abbrev: 'DET', name: 'Detroit Red Wings', division_rank: 1, played: 30, wins: 15, losses: 12, ot_losses: 3, points: 33, point_pct: .55, goals_for: 90, goals_against: 95, goal_diff: -5, last10: null, streak: null}]}]},
        '/api/archive': {seasons, season_label: '2026–27 season', games: [], total_games: 0, completed_games: 0, total_goals: 0},
      }[path];
      assert.ok(payload, 'Unexpected endpoint: ' + url);
      return {ok: true, status: 200, json: async () => payload};
    },
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  assert.equal(context.nhlGameDay(new Date('2026-10-07T01:30:00Z')), '2026-10-06');
  assert.equal(context.nhlGameDay(new Date('2026-10-07T04:00:00Z')), '2026-10-07');
  assert.equal(context.nhlGameDay(new Date('2026-01-07T04:30:00Z')), '2026-01-06');
  assert.equal(context.nhlGameDay(new Date('2026-01-07T05:00:00Z')), '2026-01-07');
  assert.match(context.forecastCaution(.52), /^Close matchup/);
  assert.match(context.forecastCaution(.48), /^Close matchup/);
  assert.match(context.forecastCaution(.58), /^Slight favourite/);
  assert.match(context.forecastCaution(.9), /^Clear favourite.*never certain/);
  assert.equal(context.forecastCaution(NaN), 'Win estimate unavailable');
  await context.initialize();
  for (const id of ['page-message', 'live-message', 'schedule-message', 'archive-message', 'history-message']) {
    assert.doesNotMatch(controls['#' + id]?.textContent || '', /TypeError|undefined|null|not a function/, route + ' failed');
  }
  const paths = calls.map(url => url.split('?')[0]);
  for (const [endpoint, owner] of [['/api/archive', 'archive'], ['/api/history', 'teams'],
    ['/api/predictions', 'performance'], ['/api/schedule', 'schedule']]) {
    // The dashboard summarises today's picks and the record, so it also reads predictions and the schedule (review 26 Dec).
    const shared = page.key === 'dashboard' && ['/api/predictions', '/api/schedule'].includes(endpoint);
    if (!shared) assert.equal(paths.includes(endpoint), page.key === owner, route + ' loaded the wrong module: ' + endpoint);
  }
  assert.equal(paths.includes('/api/live'), page.key === 'live');
  assert.equal(paths.includes('/api/nhl/standings'), page.key === 'teams', route + ' standings ownership');
  if (page.key === 'teams') {
    assert.equal(controls['#standings'].hidden, false);
    assert.match(controls['#standings'].textContent, /Official NHL standings.*Central.*1\. Winnipeg Jets 30 20 8 2 42 0\.700 100 80 \+20 7-2-1 W3.*Atlantic.*Detroit Red Wings.*-5 — —/);
  }
  assert.equal(paths.includes('/api/estimates'), ['predictions', 'performance', 'dashboard'].includes(page.key));
  if (['live', 'predictions', 'performance'].includes(page.key)) {
    assert.ok(calls.some(url => url === `/api/${page.key === 'live' ? 'live' : 'estimates'}?date=${today}`), 'Use NHL game day, not UTC day');
    assert.equal(controls['#live-date'].value, today);
  }
  if (page.key === 'live') assert.doesNotMatch(controls['#live-games'].textContent, /Pregame|prediction|win estimate|%/i);
  if (page.key === 'schedule') assert.doesNotMatch(controls['#schedule-list'].textContent, /Pregame|prediction|win estimate|%/i);
  if (page.key === 'predictions') assert.match(controls['#prediction-games'].textContent, /Winner · .*Pick · /);
  const upcoming = context.liveGameCard({...game, state: 'FUT', estimate_kind: 'pregame',
    away_score: 0, home_score: 0}, 0);
  assert.match(upcoming.textContent, /vs/);
  assert.doesNotMatch(upcoming.textContent, /Live estimate|0 — 0/);
  if (page.key === 'predictions') {
    assert.equal(context.liveState({...game,period_type:'SO'}).detail,'SO');
    assert.match(context.liveState({...game,state:'LIVE',period_type:'SO',clock:'00:00'}).detail,/^SO/);
    assert.match(context.liveState({...game,state:'LIVE',period_type:'OT',clock:'03:21'}).detail,/^OT · 03:21$/);
    assert.match(context.liveState({...game,state:'LIVE'}).detail,/Clock unavailable/);
    assert.equal(context.liveState({...game,state:'FUT',time_confirmed:false}).label,'Delayed');
    assert.equal(context.liveState({...game,state:'CANCELLED'}).label,'Cancelled');
    assert.doesNotMatch(context.liveGameCard({...game,state:'CANCELLED',away_score:0,home_score:0},0).textContent,/0 — 0/);
    assert.match(context.gameCard({...game,period_type:'SO'},0).textContent,/Final · SO/);
    assert.equal(context.liveState({...game, state: 'PRE'}).label, 'Upcoming');
    // The external game link was removed; the whole card opens the game centre (review 26 Dec).
    assert.match(context.liveGameCard({...game, forecasts_ready: false, prediction_error: 'History unavailable; retrying'}, 0).textContent,
      /History unavailable; retrying/);
    assert.match(context.liveGameCard({...game, state:'FUT', estimate_kind:'pregame', home_probability:.52, away_probability:.48}, 0).textContent,
      /Close matchup/);
    assert.doesNotMatch(context.liveGameCard(game, 0).textContent, /Close matchup|Slight favourite|Clear favourite/);
    assert.match(upcoming.textContent, /Pregame/);
    assert.match(context.liveGameCard({...game, state: 'LIVE', estimate_kind: 'live'}, 0).textContent,
      /Live estimate/);
    // [new] game centre: lazy-loaded goalie matchup, special teams and injuries
    const centreCard = context.liveGameCard({...game, game_id: 2026020499, state: 'FUT', estimate_kind: 'pregame'}, 0);
    const centre = centreCard.children.find(child => child.tag === 'details');
    assert.match(centre.textContent, /Game centre/);
    const saved = context.fetch; const seen = [];
    context.fetch = async url => { seen.push(url); return {ok: true, status: 200, json: async () => ({
      state: 'FUT', note: 'Official feed numbers.', sources: ['NHL feed'], season_series: {away_wins: 1, home_wins: 0},
      goalie_matchup: {away: {team_record: '22-7-4', team_save_pct: .898, goalies: [{name: 'D. Levi', record: '15-4-0', gaa: 2.62, save_pct: .902}]},
                       home: {team_record: null, goalies: []}},
      special_teams: [{key: 'ppPctg', label: 'Power play %', percent: true, away: .29, home: .16, away_rank: 2, home_rank: 29}],
      game_stats: null, shots_by_period: null, goalies_in_game: null,
      injuries: {away: [], home: [{name: 'P. Player', position: 'D', status: 'Out'}]}})}; };
    centre.open = true; await centre.events.toggle();
    assert.deepEqual(seen, ['/api/nhl/game-centre?game=2026020499']);
    assert.match(centre.textContent, /Goalie matchup.*D\. Levi.*15-4-0.*SV 0\.902/);
    assert.match(centre.textContent, /No goalie data yet/);
    assert.match(centre.textContent, /29\.0% \(#2\) Power play % 16\.0% \(#29\)/);
    assert.match(centre.textContent, /Season series · WPG 1 – 0 DET/);
    assert.match(centre.textContent, /No listed injuries.*P\. Player \(D\) · Out/);
    assert.doesNotMatch(centre.textContent, /undefined|NaN/);
    context.fetch = saved;
  }
  if (page.key === 'my-team') {
    assert.ok(controls['#prediction-form'].events.submit);
    context.fetch = async () => ({ok: true, status: 200, json: async () => ({
      home: 'DET', away: 'WPG', winner: 'DET', winner_name: 'Detroit Red Wings',
      home_probability: .6, away_probability: .4,
      forecast_message: 'Results check delayed. Using verified history.'})});
    controls['#away-team'].value = 'WPG'; controls['#home-team'].value = 'DET';
    await controls['#prediction-form'].events.submit({preventDefault() {}, currentTarget: controls['#prediction-form']});
    assert.equal(controls['#winner-name'].textContent, 'Detroit Red Wings');
    assert.match(controls['#prediction-message'].textContent, /Results check delayed/);
  }
  if (page.key === 'performance') {
    assert.equal(controls['#daily-accuracy'].textContent, '75.0%');
    assert.equal(controls['#live-date'].min, '2026-10-08');
    context.renderPredictionLedger([{...game, pregame_recorded: false, forecasts_ready: false,
      pregame_result: 'not_scored', prediction_retryable: false}]);
    const ledger = controls['#prediction-ledger-body'].textContent;
    assert.match(ledger, /No recorded pregame prediction/);
    assert.match(ledger, /Winner · Winnipeg Jets/);
    assert.match(ledger, /Not scored/);
    assert.doesNotMatch(ledger, /Frozen pregame pick|Preparing forecast|Awaiting puck drop/);
  }
  if (page.key === 'archive') {
    assert.equal(controls['#archive-seasons'].children.length, 2);
    const archived = {...game, state: 'FINAL', game_date: today, game_type: 'Regular season',
      away: {abbreviation: 'WPG', name: teams[0].name, score: 3, result: 'WIN'},
      home: {abbreviation: 'DET', name: teams[1].name, score: 2, result: 'LOSS'}};
    const pregame = {predicted_winner: 'WPG', predicted_winner_name: teams[0].name, home: 'DET', home_probability: .35};
    assert.match(context.archiveGameCard({...archived, pregame}).textContent, /Winnipeg Jets · 65.0%.*Correct/);
    assert.match(context.archiveGameCard({...archived, pregame, pregame_result: 'false'}).textContent, /Missed/);
    assert.match(context.archiveGameCard({...archived, pregame: null, pregame_result: 'not_scored'}).textContent,
      /No recorded pregame prediction.*Not scored/);
  }
  return {context, controls, game};
}

function pendingResponses(context) {
  const pending = [];
  context.fetch = url => new Promise((resolve, reject) => {
    pending.push({url, reject, reply: payload => resolve({ok: true, status: 200, json: async () => payload})});
  });
  return pending;
}

async function checkSelectionRequests() {
  const older = '2026-10-08', selected = '2026-10-09';
  for (const route of ['/schedule', '/live', '/teams']) {
    const {context, controls, game} = await checkPage(route, pages[route]);
    const requests = pendingResponses(context);
    const load = route === '/schedule' ? context.loadSchedule : route === '/live' ? context.loadLive : context.loadTeamHistory;
    const first = load(route === '/teams' ? 'WPG' : older);
    const latest = load(route === '/teams' ? 'DET' : selected);
    assert.equal(requests.length, 2, route + ' dropped a new selection while loading');
    if (route !== '/teams') {
      await load(selected, true);
      assert.equal(requests.length, 2, 'Polling must wait for the selected request');
    }
    const payload = name => ({games: [{...game, away_name: name, season: 20262027,
      game_date: selected, result: 'W'}], team_name: name,
      polled_at: new Date().toISOString(), refresh_seconds: 15});
    requests[1].reply(payload('Latest selection'));
    await latest;
    requests[0].reply(payload('Outdated selection'));
    await first;
    const content = route === '/schedule' ? controls['#schedule-list'] : route === '/live' ? controls['#live-games'] : controls['#form-caption'];  // the team name now shows on the form card (review 26 Dec)
    assert.match(content.textContent, /Latest selection/, route);
    assert.doesNotMatch(content.textContent, /Outdated selection/);

    const staleFailure = load(route === '/teams' ? 'WPG' : older);
    const success = load(route === '/teams' ? 'DET' : selected);
    requests[3].reply(payload('Latest selection'));
    await success;
    requests[2].reject(new Error('Outdated request failed'));
    await staleFailure;
    const message = controls[route === '/schedule' ? '#schedule-message' : route === '/live' ? '#live-message' : '#history-message'];
    assert.doesNotMatch(message.textContent, /Outdated request failed/);
    assert.match(content.textContent, /Latest selection/);

    const failure = load(route === '/teams' ? 'WPG' : older);
    requests[4].reject(new Error('Selected request failed'));
    await failure;
    assert.match(message.textContent, /Selected request failed/);
    const results = controls[route === '/schedule' ? '#schedule-list' : route === '/live' ? '#live-games' : '#history-games'];
    assert.equal(results.children.length, 0, 'Do not show another selection after a failed request');
    if (route === '/teams') assert.equal(controls['#form-value'].textContent, '—');
    if (route === '/schedule') {
      // The old previous/next buttons were removed; the date card drives the schedule (review 26 Dec).
      const count = requests.length;
      controls['#schedule-date'].value = '';
      controls['#schedule-date'].events.change();
      assert.equal(requests.length, count, 'An empty day must not trigger a request');
    } else if (route === '/live') {
      const count = requests.length;
      controls['#live-date'].value = '';
      controls['#live-date'].events.change();
      assert.match(controls['#live-date'].value, /^\d{4}-\d{2}-\d{2}$/);
      assert.equal(requests.length, count, 'An empty day must not trigger an invalid request');
    }
  }

  const {context, controls, game} = await checkPage('/performance', pages['/performance']);
  const requests = pendingResponses(context);
  const old = context.loadLive(older);
  requests[0].reply({games: [game], polled_at: new Date().toISOString(), refresh_seconds: 15});
  await new Promise(setImmediate);
  assert.equal(requests[1].url, '/api/predictions');
  const latest = context.loadLive(selected);
  requests[2].reply({games: [], polled_at: new Date().toISOString(), refresh_seconds: 15});
  await new Promise(setImmediate);
  requests[3].reply({days: [{date: selected, success_points: 1, failure_points: 3, pending: 0, accuracy: .25}]});
  await latest;
  requests[1].reply({days: [{date: older, success_points: 3, failure_points: 1, pending: 0, accuracy: .75}]});
  await old;
  assert.equal(controls['#daily-accuracy'].textContent, '25.0%');
  assert.match(controls['#live-message'].textContent, /No games on this day/);
}

async function checkPerformanceCutoff() {
  const {context, controls} = await checkPage('/performance', pages['/performance']);
  const days = Array.from({length: 8}, (_, i) => ({date: `2026-10-${String(8 + i).padStart(2, '0')}`,
    success_points: 1, failure_points: 0, pending: 0, accuracy: 1}));
  const requested = [];
  const fetch = context.fetch;
  context.fetch = async url => {
    requested.push(url);
    return url === '/api/predictions' ? {ok: true, status: 200, json: async () => ({days})} : fetch(url);
  };
  await context.loadLive('2026-10-07');
  assert.equal(requested[0], '/api/estimates?date=2026-10-08');
  assert.equal(controls['#live-date'].value, '2026-10-08');
  assert.equal(controls['#score-history'].children.length, 8, 'Keep all current-model dates available');
  // Dates follow the viewer's locale: "Oct 8" (en-US) or "8 Oct" (en-IN, en-GB).
  assert.match(controls['#score-history'].textContent, /Oct 8|8 Oct/);
}

async function checkBundledLiveScores() {
  const {context, controls, game} = await checkPage('/performance', pages['/performance']);
  const requests = pendingResponses(context);
  const loading = context.loadLive('2026-10-13');
  requests[0].reply({games: [game], polled_at: new Date().toISOString(), refresh_seconds: 15,
    feed_stale: true, data_age_seconds: 22,
    prediction_scores: {days: [{date: '2026-10-13', success_points: 9, failure_points: 7,
      pending: 0, accuracy: 9 / 16}]}});
  await loading;
  assert.equal(requests.length, 1, 'A live poll must not fetch scores separately when bundled');
  assert.equal(controls['#daily-accuracy'].textContent, '56.3%');
  // One freshness line (audit 21 Dec): the delay and plain age live in #live-updated, not the message.
  assert.match(controls['#live-updated'].textContent, /Live feed delayed · Data from just now/);
  assert.doesNotMatch(controls['#live-message'].textContent, /seconds ago/);
}

async function checkSignInForm() {
  const html = fs.readFileSync('web/login.html', 'utf8');
  const controls = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(([, id]) => ['#' + id, new Element()]));
  controls['#auth-submit'].firstChild = new Element('text');
  controls['#auth-email'].value = 'website-check@example.test';
  controls['#auth-password'].value = 'isolated-test-password';
  const locations = [];
  const context = {URLSearchParams, document: {querySelector: selector => controls[selector]},
    window: {location: {search: '?next=/verify-email', hash: '#token=synthetic-token', assign: url => locations.push(url)}},
    fetch: async () => ({ok: true, json: async () => ({google: false, apple: false})})};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('web/login.js', 'utf8'), context);
  await controls['#google-login'].events.click({preventDefault() {}});
  assert.match(controls['#auth-message'].textContent, /Google sign-in is currently unavailable/);
  assert.equal(locations.length, 0);
  controls['#auth-toggle'].events.click();
  assert.equal(controls['#auth-password'].autocomplete, 'new-password');
  context.fetch = async (url, options) => {
    assert.equal(url, '/api/auth/signup');
    assert.equal(JSON.parse(options.body).email, 'website-check@example.test');
    return {ok: false, json: async () => ({error: 'An account already exists.'})};
  };
  await controls['#auth-form'].events.submit({preventDefault() {}});
  assert.equal(controls['#auth-submit'].disabled, false);
  assert.equal(controls['#auth-message'].textContent, 'An account already exists.');
  controls['#auth-toggle'].events.click();
  assert.equal(controls['#auth-password'].autocomplete, 'current-password');
  context.fetch = async url => {
    assert.equal(url, '/api/auth/login');
    return {ok: true, json: async () => ({})};
  };
  await controls['#auth-form'].events.submit({preventDefault() {}});
  assert.deepEqual(locations, ['/verify-email#token=synthetic-token']);
}

(async () => {
  for (const [route, page] of Object.entries(pages)) if (!route.startsWith('/goal-')) await checkPage(route, page);
  await checkSelectionRequests();
  await checkPerformanceCutoff();
  await checkBundledLiveScores();
  await checkSignInForm();
  console.log('All module pages, latest selections, delayed scores/errors, and sign-in/signup UI: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
