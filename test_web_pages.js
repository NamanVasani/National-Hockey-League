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
    document: {body: {dataset: {page: page.key}}, hidden: false,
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
  assert.equal(context.forecastCaution(.52), 'Close matchup · uncertain outcome');
  assert.equal(context.forecastCaution(.48), 'Close matchup · uncertain outcome');
  assert.equal(context.forecastCaution(.9), 'Estimated chance · outcome not guaranteed');
  assert.equal(context.forecastCaution(NaN), 'Win estimate unavailable');
  await context.initialize();
  for (const id of ['page-message', 'live-message', 'schedule-message', 'archive-message', 'history-message']) {
    assert.doesNotMatch(controls['#' + id]?.textContent || '', /TypeError|undefined|null|not a function/, route + ' failed');
  }
  const paths = calls.map(url => url.split('?')[0]);
  for (const [endpoint, owner] of [['/api/archive', 'archive'], ['/api/history', 'teams'],
    ['/api/predictions', 'performance'], ['/api/schedule', 'schedule']]) {
    assert.equal(paths.includes(endpoint), page.key === owner, route + ' loaded the wrong module: ' + endpoint);
  }
  assert.equal(paths.includes('/api/live'), page.key === 'live');
  assert.equal(paths.includes('/api/estimates'), ['predictions', 'performance'].includes(page.key));
  if (['live', 'predictions', 'performance'].includes(page.key)) {
    assert.ok(calls.some(url => url === `/api/${page.key === 'live' ? 'live' : 'estimates'}?date=${today}`), 'Use NHL game day, not UTC day');
    assert.equal(controls['#live-date'].value, today);
  }
  if (page.key === 'live') assert.doesNotMatch(controls['#live-games'].textContent, /Pregame|prediction|win estimate|%/i);
  if (page.key === 'schedule') assert.doesNotMatch(controls['#schedule-list'].textContent, /Pregame|prediction|win estimate|%/i);
  if (page.key === 'predictions') assert.match(controls['#prediction-games'].textContent, /Pregame prediction/);
  const upcoming = context.liveGameCard({...game, state: 'FUT', estimate_kind: 'pregame',
    away_score: 0, home_score: 0}, 0);
  assert.match(upcoming.textContent, /vs/);
  assert.doesNotMatch(upcoming.textContent, /Current live prediction|0 — 0/);
  if (page.key === 'predictions') {
    assert.match(context.liveGameCard({...game, state:'FUT', estimate_kind:'pregame', home_probability:.52, away_probability:.48}, 0).textContent,
      /Close matchup/);
    assert.doesNotMatch(context.liveGameCard(game, 0).textContent, /Close matchup|outcome not guaranteed/);
    assert.match(upcoming.textContent, /Pregame prediction/);
    assert.match(context.liveGameCard({...game, state: 'LIVE', estimate_kind: 'live'}, 0).textContent,
      /Current live prediction/);
  }
  if (page.key === 'my-team') assert.ok(controls['#prediction-form'].events.submit);
  if (page.key === 'performance') assert.equal(controls['#daily-accuracy'].textContent, '75.0%');
  if (page.key === 'archive') assert.equal(controls['#archive-seasons'].children.length, 2);
}

(async () => {
  for (const [route, page] of Object.entries(pages)) await checkPage(route, page);
  console.log('All eight pages initialize; fixtures and live scores contain no predictions: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
