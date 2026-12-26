'use strict';

const $ = (selector) => document.querySelector(selector);
const page = document.body.dataset.page;
const performanceStart = document.body.dataset.performanceStart;
const earliestLiveDay = page === 'performance' ? performanceStart
  : nhlGameDay(new Date(Date.now() - 30 * 86400000));
const usesLiveFeed = ['live', 'performance', 'predictions'].includes(page);
function setText(selector, text) {
  const element = $(selector);
  if (element) element.textContent = text;
}
// Honest freshness line. Online (Render) the page reads a copy published about every 30 minutes,
// so it reports the age of that copy instead of a fixed "every 15s" (fixed 20 Dec).
// Plain "13 min ago" wording instead of raw seconds (audit 21 Dec).
function ageText(seconds) {
  const s = Math.max(0, Math.round(Number(seconds)));
  if (s < 60) return 'just now';
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 24 ? `${h} ${h === 1 ? 'hour' : 'hours'} ago` : `${Math.round(h / 24)} ${Math.round(h / 24) === 1 ? 'day' : 'days'} ago`;
}
function updatedText(payload) {
  // Finished or upcoming days cannot be "delayed": the warning only shows while a game is really being played.
  const games = payload.games || [], age = Number(payload.data_age_seconds);
  const playing = games.some((game) => ['LIVE', 'CRIT'].includes(game.state));
  if (!playing) return games.length && games.every((game) => game.state === 'OFF') ? 'All games finished' : '';
  if (payload.feed_stale) return `Live scores are running late · last update ${ageText(Number.isFinite(age) ? age : 0)}`;
  return Number.isFinite(age) && age >= 90 ? `Updated ${ageText(age)}` : `Updated ${IceD ? IceD.time(payload.polled_at) : 'just now'}`;
}
// Plain period names for people new to hockey: "3rd period", "Overtime", "Shootout".
function periodWords(period, type) {
  if (type === 'SO') return 'Shootout';
  if (type === 'OT') return 'Overtime';
  const n = Number(period);
  if (!n) return 'Period unavailable';
  return n > 3 ? 'Overtime' : `${['1st', '2nd', '3rd'][n - 1]} period`;
}
function latestGoalText(game) {
  if (game.period_type === 'SO' && game.state === 'OFF') return 'Won in shootout';
  const goal = game.latest_goal;
  return `Latest goal · ${goal.team} · ${goal.scorer || 'Scorer pending'} · ${periodWords(goal.period)} ${goal.time}`;
}
const dayWithYear = (day) => (IceD ? IceD.dayLabel(day, {year: 'numeric'}) : day);
// "montreal" finds Montréal and "st louis" finds St. Louis (accents and dots are ignored).
const plainName = (text) => String(text || '').normalize('NFD').replace(/[\u0300-\u036f.]/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
function findTeam(teams, text) {
  const query = plainName(text);
  if (!query) return null;
  return teams.find((team) => [team.name, team.abbreviation].some((name) => plainName(name) === query)) ||
    teams.find((team) => plainName(team.name).includes(query)) || null;
}
// "No games on this day" also offers the way to the next game day (theme.js finds it from the schedule).
async function showNextGames(message, day, isCurrent) {
  if (!IceD || typeof window.IceNextGames !== 'function') return;
  const next = await window.IceNextGames(day);
  if (!next || !isCurrent()) return;
  const link = node('a', 'module-inline-link next-games-link', `Next games: ${dayWords(next)} →`);
  link.href = (page !== 'schedule' && next <= liveMaxDay() ? (page === 'live' ? '/live' : '/predictions') : '/schedule') + '?day=' + encodeURIComponent(next);
  message.append(' ', link);
}

// Win-chance bars in club colours (team-colors.js): away colour on the left, home colour on the right, widths =
// probabilities. Clashing colours switch to a secondary colour; text on a colour is black or white (4.5:1 or more).
const TeamColors = (typeof window !== 'undefined' && window.IceTeamColors) || null;
function teamPair(away, home) {
  return TeamColors ? TeamColors.pair(away, home, TeamColors.currentTheme())
    : {away: '#2F6FB2', home: '#8A94A3', awayText: '#FFFFFF', homeText: '#111111'};
}
function paintTeams(element, away, home) {
  const pair = teamPair(away, home);
  element.style.setProperty('--away-color', pair.away);
  element.style.setProperty('--home-color', pair.home);
  return pair;
}
const shortPercent = (value) => `${Math.round(Number(value) * 100)}%`;
// label: e.g. "Pregame" or "Live estimate"; names are shown in the accessible label and tooltip.
function winBar(game, awayProbability, label) {
  const pAway = Math.max(0, Math.min(1, Number(awayProbability)));
  const pHome = 1 - pAway;
  const pair = teamPair(game.away, game.home);
  const wrap = node('div', 'win-bar-wrap');
  wrap.setAttribute('data-away', game.away);
  wrap.setAttribute('data-home', game.home);
  if (label) wrap.append(node('div', 'win-bar-label', label));
  const bar = node('div', 'win-bar');
  bar.setAttribute('role', 'img');
  const words = `${game.away_name || game.away} ${percent(pAway)}, ${game.home_name || game.home} ${percent(pHome)}`;
  bar.setAttribute('aria-label', (label ? label + ': ' : '') + words);
  bar.setAttribute('data-tip', words);
  for (const [side, value, color, ink, code] of [['away', pAway, pair.away, pair.awayText, game.away], ['home', pHome, pair.home, pair.homeText, game.home]]) {
    const part = node('span', `win-bar-${side}`);
    part.style.width = `${(value * 100).toFixed(1)}%`;
    part.style.background = color;
    part.style.color = ink;
    part.setAttribute('data-color', color);
    // Room for "STL 52%" from about 22%, for "52%" from about 11%; thinner slices rely on the line below the bar.
    part.textContent = value >= 0.22 ? `${code} ${shortPercent(value)}` : value >= 0.11 ? shortPercent(value) : '';
    bar.append(part);
  }
  wrap.append(bar);
  if (pAway < 0.11 || pHome < 0.11) wrap.append(node('div', 'win-bar-values', `${game.away} ${percent(pAway)} · ${game.home} ${percent(pHome)}`));
  return wrap;
}
const SVG_NS = 'http://www.w3.org/2000/svg';
function svgNode(tag, attributes) {
  const item = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attributes || {})) item.setAttribute(key, String(value));
  return item;
}
// A ring that fills only to its value (58% = 58% of the circle), sweeping in with easing.
function ringSVG(fraction, stroke = 10) {
  const radius = 50 - stroke / 2, length = 2 * Math.PI * radius;
  const value = Math.max(0, Math.min(1, Number(fraction) || 0)) * length;
  const svg = svgNode('svg', {viewBox: '0 0 100 100', 'aria-hidden': 'true'});
  svg.append(svgNode('circle', {cx: 50, cy: 50, r: radius, fill: 'none', 'stroke-width': stroke, class: 'track-arc'}));
  const arc = svgNode('circle', {cx: 50, cy: 50, r: radius, fill: 'none', 'stroke-width': stroke, 'stroke-linecap': 'round',
    'stroke-dasharray': `${value} ${length}`, class: 'value-arc ie-arc'});
  arc.style.setProperty('--L', String(value));
  svg.append(arc);
  return svg;
}
// Half-circle accuracy gauge with the "always pick home" marker.
function gaugeSVG(fraction, homeBaseline) {
  // Donut (owner request 26 Dec 2026): ring = share of correct picks, tick = always-pick-home.
  const r = 80, length = 2 * Math.PI * r, value = Math.max(0, Math.min(1, fraction)) * length;
  const svg = svgNode('svg', {viewBox: '0 0 200 200', role: 'img', class: 'ie-donut', 'aria-label': `Accuracy ${percent(fraction)}` + (typeof homeBaseline === 'number' ? `; always picking home scores ${percent(homeBaseline)}` : '')});
  svg.append(svgNode('circle', {cx: 100, cy: 100, r, fill: 'none', 'stroke-width': 22, class: 'track-arc'}));
  const arc = svgNode('circle', {cx: 100, cy: 100, r, fill: 'none', 'stroke-width': 22, 'stroke-linecap': 'round',
    'stroke-dasharray': `${value} ${length}`, transform: 'rotate(-90 100 100)', class: 'value-arc'});
  svg.append(arc);
  if (typeof homeBaseline === 'number') {
    const angle = 2 * Math.PI * homeBaseline - Math.PI / 2;
    const point = (d) => [100 + d * Math.cos(angle), 100 + d * Math.sin(angle)];
    const [x1, y1] = point(64), [x2, y2] = point(96);
    const mark = svgNode('line', {x1, y1, x2, y2, 'stroke-width': 4, 'stroke-linecap': 'round', class: 'home-mark'});
    const title = svgNode('title'); title.textContent = `Always pick home: ${percent(homeBaseline)}`;
    mark.append(title); svg.append(mark);
  }
  return svg;
}
function nhlGameDay(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-US', {timeZone: 'America/New_York',
    year: 'numeric', month: '2-digit', day: '2-digit'}).formatToParts(now);
  const value = type => parts.find(part => part.type === type).value;
  return `${value('year')}-${value('month')}-${value('day')}`;
}
let nhlToday = nhlGameDay();
// India dates (21 Dec): Live, Match predictions and Schedule pick and group days by the viewer's own date
// (theme.js IceDates; India time for India). The server still answers per NHL (New York) date, so a local day
// reads the one or two NHL dates whose games start on it and keeps only those games. Performance does the same
// (all pages, 21 Dec): its daily scores are still stored per NHL date and are regrouped on screen only.
const IceD = (typeof window !== 'undefined' && window.IceDates) || null;
const localMode = Boolean(IceD) && ['live', 'predictions', 'schedule', 'performance'].includes(page);
// "Model data" cut-off is an NHL (New York) date; its evening games end on the next India date.
const cutoffDay = (cutoff) => (IceD && cutoff ? IceD.dayLabel(IceD.dayOf(Date.parse(cutoff + 'T19:00:00-05:00')) || cutoff) : cutoff);
const cutoffWords = (cutoff) => (!cutoff ? '' : IceD ? `Model data includes games up to ${cutoffDay(cutoff)} (${IceD.zoneWords}).` : `Model data through ${cutoff}.`);
// Server notes may carry NHL ISO dates (e.g. "verified model through 2026-12-19"): show them as India dates.
const niceNote = (text) => (!IceD || !text ? text || '' : String(text)
  .replace(/through (\d{4}-\d{2}-\d{2})/g, (_, d) => `with games up to ${cutoffDay(d)} (${IceD.zoneWords})`)
  .replace(/\b(\d{4}-\d{2}-\d{2})\b/g, (_, d) => IceD.dayLabel(d)));
const dayWords = (day, opts) => (IceD ? IceD.dayLabel(day, opts) : day);
// Performance rows: per-game results regrouped by the viewer's date of puck drop (falls back to NHL dates).
const localScoreDays = (payload) => (IceD && localMode && Array.isArray(payload.games)
  ? IceD.regroup(payload.games, (result) => result, {success_points: 0, failure_points: 0, pending: 0, not_scored: 0})
  : payload.days);
const viewToday = () => (localMode ? IceD.today() : nhlGameDay());
let viewDay = viewToday();
// Latest local day that still holds games of today's NHL date (in India: tonight's games fall on tomorrow's date).
const liveMaxDay = () => (IceD ? [IceD.today(), IceD.dayOf(Date.parse(nhlGameDay() + 'T23:30:00-05:00'))].sort().at(-1) : nhlGameDay());
let liveDate = viewDay;
const requestedDay = new URLSearchParams(window.location.search).get('day');
let liveDayPinned = false;
if (requestedDay && /^\d{4}-\d{2}-\d{2}$/.test(requestedDay) && requestedDay <= liveMaxDay() &&
    requestedDay >= earliestLiveDay) {
  liveDate = requestedDay;
  liveDayPinned = true;
}
const futureLimit = new Date(Date.now() + 365 * 86400000).toISOString().slice(0, 10);
const scheduleDay = requestedDay && /^\d{4}-\d{2}-\d{2}$/.test(requestedDay) && requestedDay >= '2025-07-01' && requestedDay <= futureLimit ? requestedDay : viewDay;
const previousScores = new Map();
let liveLoading = false;
let liveRequest = 0;
let scheduleLoading = false;
let scheduleRequest = 0;
let historyRequest = 0;
let scheduleReady = false;
let dashboardTeams = [];
let archiveSeason = null;
let archiveRequest = 0;
let archiveRefreshAt = 0;
let archiveLoading = false;
const requestedSeason = new URLSearchParams(window.location.search).get('season');
const selectedSeason = requestedSeason && /^\d{4}$/.test(requestedSeason)
  ? Number(requestedSeason) * 10000 + Number(requestedSeason) + 1 : Number(requestedSeason);

// "Will my team win?" shows the viewer's own dates like every other page (review 26 Dec). The model only
// forecasts tonight's NHL date, so the card allows the local days on which those games start.
function gameDayRange() {
  if (!IceD) return {min: nhlToday, max: nhlToday, value: nhlToday};
  const first = IceD.dayOf(Date.parse(nhlToday + 'T12:00:00-05:00')), last = IceD.dayOf(Date.parse(nhlToday + 'T23:00:00-05:00'));
  const today = IceD.today();
  return {min: first, max: last, value: today >= first && today <= last ? today : last};
}
function setGameDayRange(keepValue) {
  const input = $('#game-date');
  if (!input) return;
  const range = gameDayRange();
  input.min = range.min;
  input.max = range.max;
  if (!keepValue || !input.value || input.value < range.min || input.value > range.max) input.value = range.value;
}
setGameDayRange(false);
if ($('#schedule-date')) {
  const input = $('#schedule-date');
  input.value = scheduleDay;
  input.min = '2025-07-01';
  input.max = futureLimit;
}
// "Will my team win?" keeps its NHL (New York) game-day box (the model needs it); a plain line under it says
// which date that is in the viewer's own time (tonight's games are overnight in India).
function gameDayHint() {
  const input = $('#game-date');
  if (!input || !IceD) return;
  let hint = document.getElementById('game-date-hint');
  if (!hint) {
    hint = node('small', 'field-hint');
    hint.id = 'game-date-hint';
    (input.closest('label') || input).after(hint);
  }
  const first = IceD.dayOf(Date.parse(nhlToday + 'T12:00:00-05:00')), last = IceD.dayOf(Date.parse(nhlToday + 'T23:00:00-05:00'));
  hint.textContent = `These games start ${first === last ? 'on ' + IceD.dayLabel(first) : IceD.dayLabel(first) + ' night to ' + IceD.dayLabel(last) + ' morning'} (${IceD.zoneWords}).`;
}
gameDayHint();
if ($('#live-date')) {
  $('#live-date').value = liveDate;
  $('#live-date').max = liveMaxDay();
  $('#live-date').min = earliestLiveDay;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Team records audit (26 Dec): a first visit could catch the server mid-start and show "The local server returned
// an invalid response". Reads now retry quietly (3 tries) and never show that wording to people.
const BUSY_MESSAGE = 'This is taking longer than usual. It will update by itself in a moment.';
async function api(url, options) {
  const reading = !options || !options.method || options.method === 'GET';
  let response, payload;
  for (let attempt = 0; ; attempt++) {
    response = await fetch(url, options);  // network errors keep their own message
    // A busy or restarting server can answer with a non-JSON page: retry reads, never show the raw parser error.
    let invalid = false;
    try { payload = await response.json(); } catch (_error) { invalid = true; }
    const busy = invalid || (response.status >= 502 && response.status <= 504);
    if (!busy) break;
    if (!reading || attempt >= 2) throw new Error(BUSY_MESSAGE);
    await sleep(700 * (attempt + 1));
  }
  if (response.status === 401) {
    window.location.assign('/login');
    throw new Error('Your session expired. Sign in again.');
  }
  if (!response.ok) {
    const error = new Error(payload.error || 'Request failed.');
    error.status = response.status;  // 400 = the visitor's choice was invalid, not a broken feed (deep QA 4)
    throw error;
  }
  return payload;
}

function percent(value) {
    return `${(Number(value) * 100).toFixed(1)}%`;
}

function forecastCaution(probability) {
  const p = Number(probability);
  if (!Number.isFinite(p) || p < 0 || p > 1) return 'Win estimate unavailable';
  // A near-even probability is not a calibrated confidence interval or accuracy claim.
  // Plain reliability bands from this season's saved picks (see the Performance page).
  const top = Math.max(p, 1 - p);
  if (top < .55) return 'Close matchup · picks this close come true only about half the time';
  if (top < .62) return 'Slight favourite · picks like this come true about 6 times in 10';
  return 'Clear favourite · picks like this come true about 3 times in 4, never certain';
}

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function setLoading(message, loadingText) {
  message.textContent = loadingText;
  message.classList.add('loading');
}

function setMessage(message, text) {
  message.textContent = text;
  message.classList.remove('loading');
}

function addTeamOptions(select, teams) {
  if (!select) return;
  const fragment = document.createDocumentFragment();
  for (const team of teams) {
    const option = document.createElement('option');
    option.value = team.abbreviation;
    option.textContent = `${team.name} · ${team.abbreviation}`;
    fragment.append(option);
  }
  select.replaceChildren(fragment);
}

function formatRefresh(value) {
  if (!value) return 'Data refresh time unavailable';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Data refresh time unavailable';
  return `Data refreshed ${date.toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'})}`;
}

async function initialize() {
  const message = $('#page-message');
  try {
    const status = await api('/api/status');
    dashboardTeams = status.teams;
    if ($('#archive-seasons')) {
      const seasons = status.archive_seasons;
      archiveSeason = seasons.some((season) => season.season === selectedSeason)
        ? selectedSeason : seasons.at(-1).season;
      renderSeasonButtons(seasons);
    }
    $('#club-options').replaceChildren(...status.teams.map((team) => {
      const option = node('option');
      option.value = team.name;
      option.label = team.abbreviation;
      return option;
    }));
    setText('#hero-cutoff', cutoffDay(status.data_cutoff));
    setText('#hero-team-count', String(status.team_count));
    setText('#refresh-status', formatRefresh(status.refreshed_at));
    const currentSeason = seasonForCurrentDate(nhlToday);
    setText('#page-kicker', 'NHL · ' + String(currentSeason).slice(0, 4) + '–' + String(currentSeason).slice(6) + ' season');
    const abbreviations = new Set(status.teams.map((team) => team.abbreviation));
    const requestedTeam = new URLSearchParams(window.location.search).get('team');
    for (const [id, fallback] of [['away-team', 'VGK'], ['home-team', 'COL'], ['history-team', 'WPG']]) {
      const select = $('#' + id);
      if (!select) continue;
      addTeamOptions(select, status.teams);
      select.value = id === 'history-team' && abbreviations.has(requestedTeam)
        ? requestedTeam : abbreviations.has(fallback) ? fallback : status.teams[0].abbreviation;
    }
    const jobs = [];
    if (page === 'schedule') jobs.push(loadSchedule($('#schedule-date').value));
    if (usesLiveFeed) jobs.push(loadLive(liveDate));
    if ($('#archive-games')) jobs.push(loadArchiveSeason(archiveSeason));
    if ($('#history-team')) jobs.push(loadTeamHistory($('#history-team').value));
    if (page === 'teams' && $('#standings')) jobs.push(loadOfficialStandings());
    await Promise.all(jobs);
  } catch (error) {
    setMessage(message, error.message);
  }
}

$('#prediction-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  const message = $('#prediction-message');
  if ($('#away-team').value && $('#away-team').value === $('#home-team').value) {
    $('#prediction-result').hidden = true;
    setMessage(message, 'Home and away teams must be different.');
    return;
  }
  button.disabled = true;
  setLoading(message, 'Preparing the latest matchup forecast…');
  $('#prediction-result').hidden = true;
  try {
    const result = await api('/api/predict', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        away: $('#away-team').value,
        home: $('#home-team').value,
        game_date: nhlToday,  // the local day picked above always holds tonight's NHL games
      }),
    });
    const winnerProbability = result.winner === result.home
      ? result.home_probability : result.away_probability;
    $('#winner-name').textContent = result.winner_name;
    $('#winner-probability').textContent = percent(winnerProbability);
    $('#probability-ring').style.setProperty('--probability', percent(winnerProbability));
    const pair = paintTeams($('#prediction-result'), result.away, result.home);
    $('#prediction-result').style.setProperty('--winner-color', result.winner === result.home ? pair.home : pair.away);
    const ringHost = $('#probability-ring'), oldRing = ringHost.querySelector('svg');
    if (oldRing && typeof oldRing.remove === 'function') oldRing.remove();
    (ringHost.prepend || ringHost.append).call(ringHost, ringSVG(winnerProbability));
    $('#matchup-bar').replaceChildren(winBar({away: result.away, home: result.home,
      away_name: result.away_name, home_name: result.home_name}, result.away_probability));
    $('#prediction-result').hidden = false;
    setMessage(message, [forecastCaution(winnerProbability), result.forecast_message].filter(Boolean).join(' '));
  } catch (error) {
    setMessage(message, error.message);
  } finally {
    button.disabled = false;
  }
});

function teamBadge(code) {
  return TeamColors && TeamColors.badge ? TeamColors.badge(code) : node('span', 'team-shield', code);
}

// One rectangle card for Match schedule and Season archive: status on top, one row and one score per team.
function sheetCard({chip, final, when, teams, extra}) {
  const card = node('article', 'sheet-card');
  const head = node('div', 'sheet-head');
  head.append(node('span', 'dash-chip' + (final ? ' final' : ''), chip), node('span', 'sheet-when', when));
  const rows = node('div', 'sheet-teams');
  const scores = teams.map((team) => team.score);
  const played = scores.every((score) => score !== null && score !== undefined);
  for (const team of teams) {
    const row = node('div', 'sheet-team' + (final && played && team.score === Math.max(...scores) ? ' is-winner' : ''));
    row.append(teamBadge(team.code), node('span', 'sheet-name', team.name));
    if (team.note) row.append(node('small', 'sheet-note', team.note));
    if (played) row.append(node('strong', 'sheet-score', String(team.score)));
    rows.append(row);
  }
  card.append(head, rows, ...extra.filter(Boolean));
  return card;
}
function gameCard(game, index) {
  const status = liveState(game);
  const played = ['LIVE', 'CRIT', 'OFF'].includes(game.state);
  const start = game.start_time_utc;
  const source = node('a', 'module-inline-link', 'NHL game ↗');
  source.href = `https://www.nhl.com/gamecenter/${Number(game.game_id)}`;
  source.target = '_blank';
  source.rel = 'noopener noreferrer';
  const foot = node('div', 'sheet-foot');
  foot.append(node('span', '', [game.game_type || 'NHL match', game.venue].filter(Boolean).join(' · ')), source);
  const card = sheetCard({final: game.state === 'OFF',
    chip: status.label + (status.detail && status.label !== 'Upcoming' ? ' · ' + status.detail : ''),
    when: IceD ? IceD.dateTime(start) : new Date(start).toLocaleString([], {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}),
    teams: [{code: game.away, name: game.away_name, score: played ? game.away_score : null},
      {code: game.home, name: game.home_name, score: played ? game.home_score : null}], extra: [foot]});
  card.style.setProperty('--card-index', String(index));
  return card;
}

function liveState(game) {
  if (game.state === 'CANCELLED') return {label:'Cancelled',detail:''};
  if (game.time_confirmed === false && game.state !== 'OFF') return {label:'Delayed',detail:'Schedule unconfirmed'};
  if (['FUT', 'PRE'].includes(game.state)) return {label: 'Upcoming', detail: IceD ? IceD.time(game.start_time_utc) : new Date(game.start_time_utc).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})};
  if (game.state === 'OFF') return {label: 'Final', detail: ['OT','SO'].includes(game.period_type) ? periodWords(0, game.period_type) : ''};
  if (!['LIVE','CRIT'].includes(game.state)) return {label:'Delayed',detail:'Status unavailable'};
  const period = periodWords(game.period, game.period_type);
  return {label: 'Live', detail: `${period} · ${game.clock || 'Clock unavailable'}`};
}

function liveGameCard(game, index) {
  const card = node('article', `live-game ${game.state === 'LIVE' || game.state === 'CRIT' ? 'is-live' : ''}`);
  card.style.setProperty('--card-index', String(index));
  paintTeams(card, game.away, game.home);
  const oldScore = previousScores.get(game.game_id);
  const score = `${game.away_score}-${game.home_score}`;
  if (oldScore && oldScore !== score) card.classList.add('goal-flash');
  previousScores.set(game.game_id, score);

  const status = liveState(game);
  const top = node('div', 'live-game-top');
  top.append(node('span', `state-tag ${status.label.toLowerCase()}`, status.label), node('strong', '', localMode && status.label === 'Upcoming' && game.start_time_utc ? '' : status.detail));
  if (localMode && game.start_time_utc) top.append(node('small', 'game-start', IceD.dateTime(game.start_time_utc)));

  const board = node('div', 'scoreboard');
  const upcoming = ['FUT', 'PRE'].includes(game.state);
  const showScore = ['LIVE','CRIT','OFF'].includes(game.state);
  const away = node('div', 'score-team away');
  away.append(teamBadge(game.away), node('b', '', game.away_name));
  if (showScore) away.append(node('strong', '', String(game.away_score)));
  const divider = node('span', 'score-divider', upcoming ? 'vs' : '—');
  const home = node('div', 'score-team home');
  if (showScore) home.append(node('strong', '', String(game.home_score)));
  home.append(node('b', '', game.home_name), teamBadge(game.home));
  board.append(away, divider, home);
  const latestGoal = () => node('small', 'latest-goal', latestGoalText(game));

  if (page !== 'predictions') {
    card.append(top, board);
    if (game.latest_goal) card.append(latestGoal());
    return withGameCentre(card, game);
  }

  if (game.forecasts_ready === false) {
    card.append(top, board, node('p', 'latest-goal', game.prediction_error || 'Pregame forecast is being prepared; automatic retry is active.'));
    return withGameCentre(card, game);
  }

  const probability = node('div', 'live-probability');
  const picks = node('div', 'prediction-calls');
  if (game.estimate_kind === 'final') {
    // After the final the bar shows what was predicted before the game, not a 100% / 0% "result" (review 26 Dec).
    const pregameHome = Number(game.pregame_home_probability);
    if (Number.isFinite(pregameHome) && game.pregame_recorded !== false) probability.append(winBar(game, 1 - pregameHome, 'Pregame'));
    const actualWinner = game.home_score > game.away_score ? game.home_name : game.away_name;
    const correct = game.pregame_result === 'true';
    const verdict = game.pregame_result === 'not_scored' ? 'not scored' : correct ? 'right' : 'wrong';
    picks.append(
      node('span', 'result-line', `Winner · ${actualWinner}`),
      node('span', game.pregame_result === 'not_scored' ? '' : correct ? 'pick-correct' : 'pick-missed',
        game.pregame_recorded === false ? 'No pregame pick saved · not scored' : `Pick · ${game.pregame_winner_name} · ${verdict}`),
    );
  } else {
    probability.append(winBar(game, game.away_probability, game.estimate_kind === 'live' ? 'Live estimate' : 'Pregame'));
    picks.append(node('span', '', `Pick · ${game.pregame_winner_name}`));
    if (game.estimate_kind === 'live' && game.winner_name !== game.pregame_winner_name) picks.append(node('span', 'live-call', `Now leaning · ${game.winner_name}`));
  }
  probability.append(picks);
  if (game.estimate_kind !== 'final') probability.append(node('p', 'forecast-caution', forecastCaution(game.home_probability)));
  if (game.latest_goal) probability.append(latestGoal());
  card.append(top, board, probability);
  return withGameCentre(card, game);
}

// The whole card opens the game centre (goalies, special teams, shots); no separate "Game centre" row (review 26 Dec).
const openCentres = new Set();  // keeps an opened game centre open across the 15-second refresh
function withGameCentre(card, game) {
  if (game.state === 'CANCELLED' || !game.game_id) return card;
  const centre = gameCentre(game);
  const id = String(game.game_id);
  card.append(centre);
  card.classList.add('has-centre');
  card.tabIndex = 0;
  card.setAttribute('role', 'button');
  card.setAttribute('aria-expanded', 'false');
  card.setAttribute('aria-label', `${game.away_name} at ${game.home_name}: open game centre`);
  const toggle = (event) => {
    if (event.target.closest('a, button, summary, .match-centre-body')) return;
    centre.open = !centre.open;
  };
  card.addEventListener('click', toggle);
  card.addEventListener('keydown', (event) => {
    if ((event.key === 'Enter' || event.key === ' ') && event.target === card) { event.preventDefault(); centre.open = !centre.open; }
  });
  centre.onCentreToggle = () => {
    if (centre.open) openCentres.add(id); else openCentres.delete(id);
    card.classList.toggle('centre-open', centre.open);
    card.setAttribute('aria-expanded', String(centre.open));
    card.setAttribute('aria-label', `${game.away_name} at ${game.home_name}: ${centre.open ? 'close' : 'open'} game centre`);
  };
  if (openCentres.has(id)) centre.open = true;
  return card;
}

// [new] Game centre: goalie matchup, special teams, shots and injuries from the free NHL / ESPN public feeds.
const gameCentreCache = new Map();
function centreTable(title, rows, game, format) {
  const block = node('div', 'centre-block');
  block.append(node('h4', '', title));
  const table = node('table', 'centre-table');
  const head = node('tr');
  head.append(node('th', '', game.away), node('th', '', ''), node('th', '', game.home));
  table.append(head);
  for (const row of rows) {
    const line = node('tr');
    const a = format(row, 'away'), h = format(row, 'home');
    const better = typeof row.away === 'number' && typeof row.home === 'number' && row.away !== row.home
      ? ((row.key === 'goalsAgainstPerGamePlayed' || row.key === 'pim' || row.key === 'giveaways') ? (row.away < row.home ? 'away' : 'home') : (row.away > row.home ? 'away' : 'home')) : '';
    line.append(node('td', better === 'away' ? 'centre-lead' : '', a), node('th', '', row.label), node('td', better === 'home' ? 'centre-lead' : '', h));
    table.append(line);
  }
  block.append(table);
  return block;
}
function statValue(row, side) {
  const value = row[side];
  if (value === null || value === undefined) return '—';
  const rank = row[side + '_rank'] ? ` (#${row[side + '_rank']})` : '';
  return (row.percent ? percent(value) : String(value)) + rank;
}
function goalieColumn(team, data) {
  const column = node('div', 'centre-goalie');
  column.append(node('strong', '', team));
  if (!data || (!data.goalies.length && !data.team_record)) { column.append(node('small', '', 'No goalie data yet')); return column; }
  if (data.team_record) column.append(node('small', '', `Team ${data.team_record}${data.team_save_pct ? ' · Save rate ' + percent(data.team_save_pct) : ''}`));
  for (const goalie of data.goalies) {
    column.append(node('span', '', `${goalie.name} · ${goalie.record || '—'} · Goals against per game ${goalie.gaa ?? '—'} · Save rate ${goalie.save_pct ? percent(goalie.save_pct) : '—'}`));
  }
  return column;
}
function renderGameCentre(body, game, data) {
  const parts = [];
  if (data.goalies_in_game) {
    const block = node('div', 'centre-block');
    block.append(node('h4', '', 'Goalies in this game'));
    const row = node('div', 'centre-goalies');
    for (const [side, team] of [['away', game.away], ['home', game.home]]) {
      const column = node('div', 'centre-goalie');
      column.append(node('strong', '', team));
      for (const g of data.goalies_in_game[side]) column.append(node('span', '', `${g.name} · ${g.saves ?? '—'}/${g.shots ?? '—'} saves${g.save_pct ? ' · Save rate ' + percent(g.save_pct) : ''}${g.decision ? ' · ' + ({W: 'Win', L: 'Loss', O: 'Overtime loss'}[g.decision] || g.decision) : ''}`));
      row.append(column);
    }
    block.append(row); parts.push(block);
  }
  if (data.game_stats) parts.push(centreTable('Shots, power play & physical play', data.game_stats, game, statValue));
  if (data.shots_by_period) parts.push(centreTable('Shots by period', data.shots_by_period.map(r => ({...r, label: r.period})), game, statValue));
  if (data.goalie_matchup && !data.goalies_in_game) {
    const block = node('div', 'centre-block');
    block.append(node('h4', '', 'Goalie matchup · season'));
    const row = node('div', 'centre-goalies');
    row.append(goalieColumn(game.away, data.goalie_matchup.away), goalieColumn(game.home, data.goalie_matchup.home));
    block.append(row); parts.push(block);
  }
  if (data.special_teams) parts.push(centreTable('Special teams · season (league rank)', data.special_teams, game, statValue));
  if (data.season_series) parts.push(node('p', 'centre-series', `Season series · ${game.away} ${data.season_series.away_wins} – ${data.season_series.home_wins} ${game.home}`));
  if (data.injuries) {
    const block = node('div', 'centre-block');
    block.append(node('h4', '', 'Injuries'));
    const row = node('div', 'centre-goalies');
    for (const [side, team] of [['away', game.away], ['home', game.home]]) {
      const column = node('div', 'centre-goalie');
      column.append(node('strong', '', team));
      const list = data.injuries[side];
      if (list === null) column.append(node('small', '', 'Injury list unavailable'));
      else if (!list.length) column.append(node('small', '', 'No listed injuries'));
      else for (const p of list) column.append(node('span', '', `${p.name}${p.position ? ' (' + p.position + ')' : ''} · ${p.status}`));
      row.append(column);
    }
    block.append(row); parts.push(block);
  }
  if (!parts.length) parts.push(node('p', 'forecast-caution', 'The NHL feed has no game-centre numbers for this game yet.'));
  body.replaceChildren(...parts);
}
function gameCentre(game) {
  const details = node('details', 'match-centre game-centre');
  const summary = node('summary', 'visually-hidden', 'Game centre');
  const body = node('div', 'match-centre-body');
  details.append(summary, body);
  const key = String(game.game_id);
  const load = async () => {
    const cached = gameCentreCache.get(key);
    if (cached && cached.until > Date.now()) { renderGameCentre(body, game, cached.data); return; }
    body.replaceChildren(node('p', 'sport-empty', 'Loading game centre…'));
    try {
      const data = await api(`/api/nhl/game-centre?game=${encodeURIComponent(key)}`);
      gameCentreCache.set(key, {data, until: Date.now() + (['LIVE', 'CRIT'].includes(game.state) ? 30000 : 300000)});
      renderGameCentre(body, game, data);
    } catch (error) { body.replaceChildren(node('p', 'forecast-caution', error.message)); }
  };
  details.addEventListener('toggle', () => { if (details.onCentreToggle) details.onCentreToggle(); return details.open ? load() : undefined; });
  return details;
}

// [improved] Official NHL standings on the Teams page, grouped by division.
async function loadOfficialStandings() {
  const host = $('#standings');
  if (!host) return;
  try {
    const data = await api('/api/nhl/standings');
    if (!data.divisions.length) return;
    const heading = node('h3', '', `Official NHL standings · ${dayWithYear(data.date)} `);
    const parts = [heading];
    const selected = $('#history-team')?.value;
    for (const division of data.divisions) {
      const wrap = node('div', 'history-table-wrap');
      const table = node('table', 'standings-table');
      const head = node('tr');
      // Column keys let phones keep only Team, GP, Pts and Last 10 without sideways scrolling.
      const keys = ['team', 'gp', 'w', 'l', 'otl', 'pts', 'pct', 'gf', 'ga', 'diff', 'l10', 'streak'];
      head.append(...[[division.name, ''], ['GP', 'Games played'], ['W', 'Wins'], ['L', 'Losses'], ['OTL', 'Overtime losses'], ['Pts', 'Points'], ['P%', 'Share of possible points won'], ['GF', 'Goals for'], ['GA', 'Goals against'], ['Goal diff', 'Goals for minus goals against'], ['Last 10', 'Record in the last 10 games'], ['Streak', 'Current run of wins or losses']].map(([label, help], index) => { const cell = node('th', `st-${keys[index]}`, label); if (help) cell.title = help; return cell; }));
      table.append(head);
      for (const team of division.teams) {
        const row = node('tr', team.abbrev === selected ? 'standings-selected' : '');
        const values = [`${team.division_rank ?? ''}. ${team.name}`, team.played, team.wins, team.losses, team.ot_losses, team.points,
          team.point_pct === null ? '—' : team.point_pct.toFixed(3), team.goals_for, team.goals_against,
          team.goal_diff > 0 ? `+${team.goal_diff}` : team.goal_diff, team.last10 || '—', team.streak || '—'];
        row.append(...values.map((value, index) => node('td', `st-${keys[index]}`, String(value ?? '—'))));
        row.children?.[0]?.setAttribute?.('data-short', `${team.division_rank ?? ''}. ${team.abbrev || team.name}`);
        table.append(row);
      }
      wrap.append(table);
      parts.push(wrap);
    }

    host.replaceChildren(...parts);
    host.hidden = false;
  } catch (error) {
    host.replaceChildren(node('p', 'forecast-caution', error.message));
    host.hidden = false;
  }
}

function renderPredictionLedger(games) {
  const body = $('#prediction-ledger-body');
  if (!body) return;
  const rows = games.map((game) => {
    const row = node('tr');
    const match = node('td');
    match.append(node('strong', '', `${game.away} @ ${game.home}`), node('small', '', `${game.away_name} · ${game.home_name}`));
    const pick = node('td');
    if (game.pregame_recorded === false || game.forecasts_ready === false) {
      pick.append(node('strong', '', game.prediction_retryable ? 'Preparing forecast' : 'No recorded pregame prediction'));
    } else {
      pick.append(node('strong', '', game.pregame_winner_name), node('small', '', `Picked before the game · ${game.pregame_winner}`));
    }
    const current = node('td');
    if (game.state === 'OFF') {
      const winner = game.home_score > game.away_score ? game.home_name : game.away_name;
      current.append(node('strong', '', `${game.away_score} — ${game.home_score}`), node('small', '', `Winner · ${winner}`));
    } else if (game.state === 'FUT') {
      current.append(node('strong', '', 'Awaiting puck drop'), node('small', '', IceD ? IceD.dateTime(game.start_time_utc) : new Date(game.start_time_utc).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })));
    } else {
      current.append(node('strong', '', `${game.away_score} — ${game.home_score}`));
      if (game.winner_name) current.append(node('small', '', `Live pick · ${game.winner_name}`));
    }
    const result = game.pregame_result === 'true' ? 'Right' : game.pregame_result === 'false' ? 'Wrong' : game.pregame_result === 'not_scored' ? 'Not scored' : 'Pending';
    const verdict = node('td', `ledger-result ${game.pregame_result}`, result);
    row.append(match, pick, current, verdict);
    return row;
  });
  body.replaceChildren(...rows);
}

async function loadPredictionScore(gameDate, request, scores) {
  if (!$('#accuracy-chart')) return;
  const payload = scores || await api('/api/predictions');
  if (request !== liveRequest) return;
  const days = localScoreDays(payload);
  renderAccuracyChart(days, payload.reliability?.overall?.home_baseline);
  renderAccuracyBars(days);
  // Day score box and the 4-number strip removed from Performance (owner request, 26 Dec 2026).
  renderReliability(payload.reliability);
}

// One local (viewer) day = the games from its one or two NHL dates that start on that local day.
async function localDayGames(path, day) {
  const days = IceD.nhlDays(day).filter((nhlDay) => path === '/api/schedule' || nhlDay <= nhlToday);
  if (!days.length) return {payloads: [], games: []};
  const settled = await Promise.allSettled(days.map((nhlDay) => api(`${path}?date=${encodeURIComponent(nhlDay)}`)));
  const payloads = settled.filter((item) => item.status === 'fulfilled').map((item) => item.value);
  if (!payloads.length) throw settled.find((item) => item.status === 'rejected').reason;
  const seen = new Set();
  const games = payloads.flatMap((payload) => payload.games || []).filter((game) => {
    const key = game.game_id || `${game.away}-${game.home}-${game.start_time_utc}`;
    if (IceD.dayOf(game.start_time_utc) !== day || seen.has(key)) return false;
    seen.add(key);
    return true;
  }).sort((a, b) => String(a.start_time_utc).localeCompare(String(b.start_time_utc)));
  return {payloads, games};
}

function mergeLocalPayload(payloads, games) {
  const base = {...payloads.at(-1), games};
  base.data_age_seconds = Math.max(...payloads.map((payload) => Number(payload.data_age_seconds) || 0));
  base.feed_stale = payloads.some((payload) => payload.feed_stale);
  base.forecast_message = payloads.map((payload) => payload.forecast_message).find(Boolean) || '';
  const coverages = payloads.map((payload) => payload.coverage).filter(Boolean);
  if (coverages.length) {
    const ids = new Set(games.map((game) => game.game_id));
    const pick = (field) => [...new Set(coverages.flatMap((coverage) => coverage[field] || []))].filter((id) => ids.has(id));
    const missing = pick('missing_game_ids');
    const scheduled = games.filter((game) => !game.game_type || game.game_type === 'Regular season').length;
    base.coverage = {scheduled, predicted: Math.max(0, scheduled - missing.length), missing_game_ids: missing,
      retrying_game_ids: pick('retrying_game_ids'), unscored_game_ids: pick('unscored_game_ids'),
      missing_score_feed_game_ids: [...new Set(coverages.flatMap((coverage) => coverage.missing_score_feed_game_ids || []))]};
  }
  return base;
}

async function loadLive(gameDate, silent = false) {
  if (page === 'performance' && gameDate < performanceStart) {
    gameDate = liveDate = performanceStart;
    $('#live-date').value = gameDate;
  }
  if (silent && (liveLoading || document.hidden)) return;
  const request = ++liveRequest;
  liveLoading = true;
  const message = $('#live-message') || $('#page-message');
  if (!silent) {
    setLoading(message, 'Opening the official NHL live feed…');
    ($('#live-games') || $('#prediction-games'))?.replaceChildren();
    $('#prediction-ledger-body')?.replaceChildren();
    setText('#live-updated', 'Connecting…');
  }
  try {
    const endpoint = ['predictions', 'performance'].includes(page) ? '/api/estimates' : '/api/live';
    let payload;
    if (localMode) {
      const {payloads, games: all} = await localDayGames(endpoint, gameDate);
      // Performance tracking starts on an NHL date; earlier games that start on the same local day stay out.
      const games = page === 'performance' ? all.filter((game) => !game.game_date || game.game_date >= performanceStart) : all;
      payload = payloads.length ? mergeLocalPayload(payloads, games)
        : {games: [], data_cutoff: '', refreshed_at: null, polled_at: new Date().toISOString(), forecast_message: ''};
    } else {
      payload = await api(`${endpoint}?date=${encodeURIComponent(gameDate)}`);
    }
    if (request !== liveRequest) return;
    setText('#hero-cutoff', cutoffDay(payload.data_cutoff));
    // One freshness line per page (audit 21 Dec): the feed age sits in #live-updated; the footer names the model
    // update only where picks are shown (not on Live scores, review 26 Dec).
    if (page !== 'live') $('#refresh-status').textContent = formatRefresh(payload.refreshed_at).replace('Data refreshed', 'Model updated');
    const host = $('#live-games') || $('#prediction-games');
    if (host) host.replaceChildren(...payload.games.map(liveGameCard));
    renderDayScores(payload.games);
    renderPredictionLedger(payload.games);
    if ($('#prediction-ledger-empty')) {
      const ledgerEmpty = $('#prediction-ledger-empty'), ledger = $('.prediction-ledger');
      if (ledgerEmpty) ledgerEmpty.hidden = payload.games.length > 0;
      if (ledger) ledger.hidden = payload.games.length === 0;
    }
    await loadPredictionScore(gameDate, request, payload.prediction_scores);
    if (request !== liveRequest) return;
    // Review 26 Dec: no technical counters ("11/11 official games…", "Model data includes games up to…").
    // Only what a visitor needs: an empty day, or picks that are still being prepared.
    const retrying = payload.coverage?.retrying_game_ids || [];
    setMessage(message, !payload.games.length ? `No games on this day${localMode ? ' (' + IceD.zoneWords + ')' : ''}.`
      : retrying.length && page === 'predictions' ? 'Some picks are still being prepared and will appear shortly.' : '');
    if (!payload.games.length && page !== 'performance' && gameDate >= viewDay) showNextGames(message, gameDate, () => request === liveRequest);
    setText('#live-updated', updatedText(payload));
  } catch (error) {
    if (request !== liveRequest) return;
    setMessage(message, error.message);
    setText('#live-updated', error.status === 400 ? 'Pick another day' : 'Feed temporarily unavailable');
  } finally {
    if (request === liveRequest) liveLoading = false;
  }
}

async function loadSchedule(gameDate, silent = false) {
  if (silent && scheduleLoading) return;
  const request = ++scheduleRequest;
  scheduleLoading = true;
  const message = $('#schedule-message');
  const list = $('#schedule-list');
  setLoading(message, 'Contacting official NHL schedule…');
  list.replaceChildren();
  try {
    const payload = localMode ? await localDayGames('/api/schedule', gameDate)
      : await api(`/api/schedule?date=${encodeURIComponent(gameDate)}`);
    if (request !== scheduleRequest) return;
    scheduleReady = true;
    if (!payload.games.length) {
      setMessage(message, `No games on this day${localMode ? ' (' + IceD.zoneWords + ')' : ''}. Choose another day.`);
      if (gameDate >= viewDay) showNextGames(message, gameDate, () => request === scheduleRequest);
      return;
    }
    setMessage(message, `${payload.games.length} match${payload.games.length === 1 ? '' : 'es'} · ${localMode ? 'times in ' + IceD.zoneWords : 'times shown locally'}`);
    const fragment = document.createDocumentFragment();
    payload.games.forEach((game, index) => fragment.append(gameCard(game, index)));
    list.append(fragment);
  } catch (error) {
    if (request !== scheduleRequest) return;
    scheduleReady = false;
    setMessage(message, error.message);
  } finally {
    if (request === scheduleRequest) scheduleLoading = false;
  }
}

// Team records: show the latest few games first, with a button that opens the full list (no inner scroll box).
const HISTORY_PREVIEW_ROWS = 5;
function setHistoryExpanded(expanded, total) {
  const wrap = $('#history-wrap');
  const button = $('#history-more');
  if (wrap) wrap.classList.toggle('history-collapsed', !expanded);
  if (!button) return;
  button.hidden = !(total > HISTORY_PREVIEW_ROWS);
  button.textContent = expanded ? 'Show fewer games' : `Show all ${total} games`;
  button.setAttribute('aria-expanded', String(expanded));
  button.dataset && (button.dataset.total = String(total));
}
$('#history-more')?.addEventListener('click', () => {
  const wrap = $('#history-wrap');
  const expanded = !(wrap && !wrap.classList.contains?.('history-collapsed'));
  setHistoryExpanded(expanded, Number($('#history-more').dataset?.total || 0));
});

async function loadTeamHistory(team) {
  const request = ++historyRequest;
  const message = $('#history-message');
  const stats = $('#history-stats');
  const games = $('#history-games');
  setLoading(message, 'Loading official standings and completed games…');
  stats.hidden = true;
  games.replaceChildren();
  setHistoryExpanded(false, 0);
  setText('#form-value', '—');
  setText('#form-caption', 'Loading selected club…');
  $('#club-form').replaceChildren();
  try {
    const history = await api(`/api/history?team=${encodeURIComponent(team)}`);
    if (request !== historyRequest) return;
    history.games = history.games.filter((game) => game.season >= 20252026);
    history.total_games = history.games.length;
    renderClubForm(history);
    const values = [
      // "Last 10" is the form card above and "Season completed" repeated games played: not shown twice.
      ['Games played', history.games_played], ['Record', `${history.wins}-${history.losses}-${history.ot_losses}`],
      ['Points', history.points], ['Goals for', history.goals_for], ['Goals against', history.goals_against],
      ['Streak', history.streak],
    ];
    stats.replaceChildren(...values.map(([label, value]) => {
      const card = node('article');
      card.append(node('span', '', label), node('strong', '', String(value)));
      return card;
    }));
    stats.hidden = false;
    games.replaceChildren(...history.games.map((game) => {
      const row = node('tr');
      // Each cell carries its column name so phones can show the row as a small labelled card.
      const cells = [
        ['Date', node('td', 'history-date', dayWithYear((IceD && game.start_time_utc && IceD.dayOf(game.start_time_utc)) || game.game_date))],
        ['Venue', node('td', 'history-venue', game.home_away)],
        ['Opponent', node('td', 'history-opponent', `${game.opponent_name} · ${game.opponent}`)],
        ['Score', node('td', 'history-score', `${game.team_score} — ${game.opponent_score}`)],
        ['Result', node('td', `history-result ${game.result.toLowerCase()}`, game.result)],
        ['Saved pregame prediction', node('td', 'history-pick', savedPickText(game))],
        ['Prediction result', node('td', `ledger-result ${game.pregame_result || 'not_scored'}`, savedPickResult(game))],
      ];
      for (const [label, cell] of cells) cell.setAttribute('data-label', label);
      row.append(...cells.map(([, cell]) => cell));
      return row;
    }));
    setHistoryExpanded(false, history.games.length);
    setMessage(message, '');
  } catch (error) {
    if (request !== historyRequest) return;
    stats.hidden = true;
    games.replaceChildren();
    setMessage(message, error.message);
  }
}

let archiveCard = null;
let archiveCardSeasons = [];
let archiveDateInput = null;
function syncArchiveCard() {
  if (!archiveCard) return;
  const chosen = archiveCardSeasons.find((season) => season.value === archiveSeason) || archiveCardSeasons[0];
  const input = archiveDateInput;
  if (chosen && input) {
    const today = IceD ? IceD.today() : new Date().toISOString().slice(0, 10);
    input.min = chosen.start;
    input.max = chosen.end < today ? chosen.end : today;
    if (!input.value || input.value < input.min || input.value > input.max) input.value = input.max;
  }
  archiveCard.setSeasons(archiveCardSeasons, archiveSeason);
}
function archiveSeasonList(seasons) {
  return seasons.map((season) => {
    const start = Number(String(season.season).slice(0, 4));
    return {value: season.season, label: String(season.label).replace(/ season$/i, ''), start: start + '-07-01', end: (start + 1) + '-06-30'};
  });
}
function jumpToArchiveDay(day) {
  showArchiveDays(day);
  const hit = [...($('#archive-games')?.querySelectorAll('.archive-day[data-day]') || [])].find((group) => group.getAttribute('data-day') <= day);
  if (hit) hit.scrollIntoView({block: 'start'});
}
function renderSeasonButtons(seasons) {
  if (window.IceDateCard && seasons.length) {
    // Shared date card (Season + Manual date + week strip): season loads that season, a date jumps to its games.
    const list = archiveSeasonList(seasons);
    if (!archiveCard) {
      const input = node('input');
      input.type = 'date';
      input.name = 'archive-day';
      archiveDateInput = input;
      input.setAttribute('aria-label', 'Jump to a game day in this season');
      const holder = node('label');
      holder.append(input);
      $('#archive-seasons').replaceChildren(holder);
      archiveCard = window.IceDateCard(input, {seasons: list, season: archiveSeason,
        onSeason: (value) => loadArchiveSeason(value), choose: (el) => jumpToArchiveDay(el.value)});
      input.addEventListener('change', () => jumpToArchiveDay(input.value));
    }
    archiveCardSeasons = list;
    syncArchiveCard();
    return;
  }
  $('#archive-seasons').replaceChildren(...seasons.map((season) => {
    const button = node('button', 'season-button', season.label);
    button.type = 'button';
    button.classList.toggle('selected', season.season === archiveSeason);
    button.setAttribute('aria-pressed', String(season.season === archiveSeason));
    button.addEventListener('click', () => loadArchiveSeason(season.season));
    return button;
  }));
}

function savedPickText(game) {
  const pick = game.pregame;
  if (!pick) return 'No recorded pregame prediction';
  const probability = pick.predicted_winner === pick.home ? pick.home_probability : 1 - pick.home_probability;
  return `${pick.predicted_winner_name} · ${percent(probability)}`;
}

function savedPickResult(game) {
  return ({true: 'Right', false: 'Wrong', pending: 'Pending', not_scored: 'Not scored'})[game.pregame_result] || 'Not scored';
}

const resultWords = (result) => ({WIN: 'Win', LOSS: 'Loss', OTL: 'Overtime loss', DRAW: 'Draw'}[result] ||
  (result ? result.charAt(0) + result.slice(1).toLowerCase() : ''));
function archiveGameCard(game) {
  const final = game.state === 'FINAL';
  const label = final ? 'Final' + (['OT', 'SO'].includes(game.period_type) ? ' · ' + periodWords(0, game.period_type) : '') :
    ['LIVE', 'CRIT'].includes(game.state) ? 'In progress' : ['FUT', 'PRE'].includes(game.state) ? 'Upcoming' : game.state;
  const pick = game.pregame;
  const bar = pick && Number.isFinite(Number(pick.home_probability)) ? winBar({away: game.away.abbreviation, home: game.home.abbreviation,
    away_name: game.away.name, home_name: game.home.name}, 1 - Number(pick.home_probability), 'Win chance before the game') : null;
  const verdict = node('div', 'sheet-foot');
  verdict.append(node('span', '', (pick ? 'Winner pick · ' : '') + savedPickText(game)),
    node('strong', `ledger-result ${game.pregame_result || 'not_scored'}`, savedPickResult(game)));
  const foot = node('div', 'sheet-foot');
  foot.append(node('span', '', [game.game_type, game.venue].filter(Boolean).join(' · ')));
  if (pick && game.game_date >= performanceStart) {
    const link = node('a', 'module-inline-link', 'That day’s results ↗');
    link.href = '/performance?day=' + encodeURIComponent(IceD && game.start_time_utc ? IceD.dayOf(game.start_time_utc) : game.game_date);
    foot.append(link);
  }
  return sheetCard({final, chip: label, when: IceD && game.start_time_utc ? IceD.time(game.start_time_utc) : '',
    teams: [game.away, game.home].map((team) => ({code: team.abbreviation, name: team.name, score: team.score, note: resultWords(team.result)})),
    extra: [bar, verdict, foot]});
}

// A few days at a time on the normal page scroll; the date card and "Show more days" open the rest.
const ARCHIVE_STEP = 4;
let archiveDays = [];
let archiveDayKeys = [];
let archiveShown = ARCHIVE_STEP;
function renderArchiveDays() {
  const parts = archiveDays.slice(0, archiveShown).map((build) => build());
  if (archiveDays.length > archiveShown) {
    const more = node('button', 'secondary-button archive-more', 'Show more days');
    more.type = 'button';
    more.addEventListener('click', () => { archiveShown += ARCHIVE_STEP; renderArchiveDays(); });
    parts.push(more);
  }
  $('#archive-games').replaceChildren(...parts);
}
function showArchiveDays(day) {
  const index = archiveDayKeys.findIndex((key) => key <= day);
  if (index >= archiveShown) { archiveShown = index + ARCHIVE_STEP; renderArchiveDays(); }
}

async function loadArchiveSeason(season, silent = false) {
  if (silent && archiveLoading) return;
  const request = ++archiveRequest;
  archiveLoading = true;
  const message = $('#archive-message');
  archiveSeason = Number(season);
  syncArchiveCard();
  for (const button of [...$('#archive-seasons').children].filter((child) => child.tagName === 'BUTTON' || child.tagName === undefined && !archiveCard)) {
    const selected = button.textContent.startsWith(String(archiveSeason).slice(0, 4));
    button.classList.toggle('selected', selected);
    button.setAttribute('aria-pressed', String(selected));
  }
  if (!silent) {
    setLoading(message, 'Loading all played matches for the full NHL season…');
    message.classList.remove('archive-status');
    $('#archive-summary').hidden = true;
    $('#archive-games').replaceChildren();
  }
  try {
    const archive = await api('/api/archive?season=' + encodeURIComponent(season));
    if (request !== archiveRequest) return;
    renderSeasonButtons(archive.seasons);
    const groups = new Map();
    // Group by the viewer's own calendar day (India first), not the NHL's US date.
    const viewerDay = (game) => (IceD && game.start_time_utc && IceD.dayOf(game.start_time_utc)) || game.game_date;
    for (const game of archive.games) {
      const day = viewerDay(game);
      if (!groups.has(day)) groups.set(day, []);
      groups.get(day).push(game);
    }
    archiveDays = [...groups].sort((a, b) => b[0].localeCompare(a[0])).map(([day, matches]) => () => {
      const group = node('section', 'archive-day');
      group.setAttribute('data-day', day);
      const header = node('div', 'archive-day-head');
      header.append(node('h3', '', dayWithYear(day)), node('span', '', matches.length + (matches.length === 1 ? ' match' : ' matches')));
      const games = node('div', 'archive-games');
      games.append(...matches.map(archiveGameCard));
      group.append(header, games);
      return group;
    });
    archiveDayKeys = [...groups.keys()].sort().reverse();
    if (!silent) archiveShown = ARCHIVE_STEP;
    renderArchiveDays();
    const summary = $('#archive-summary');
    summary.replaceChildren(...[
      ['Matches so far', archive.total_games],
      ...(archive.completed_games === archive.total_games ? [] : [['Completed', archive.completed_games]]),  // the same number twice says nothing
      ['Goals scored', archive.total_goals],
    ].map(([label, value]) => {
      const item = node('div');
      item.append(node('strong', '', String(value)), node('span', '', label));
      return item;
    }));
    summary.hidden = false;
    setMessage(message, '');
    if (!archive.games.length) $('#archive-games').append(node('p', 'archive-empty', 'No played matches have been recorded for this season yet.'));
    archiveRefreshAt = Date.now();
  } catch (error) {
    if (request !== archiveRequest) return;
    if (!silent) {
      $('#archive-summary').hidden = true;
      $('#archive-games').replaceChildren();
    }
    message.classList.remove('archive-status');
    setMessage(message, error.message);
    archiveRefreshAt = Date.now();
  } finally {
    if (request === archiveRequest) archiveLoading = false;
  }
}

$('#schedule-date')?.addEventListener('change', () => { if ($('#schedule-date').value) $('#schedule-form').requestSubmit(); });
// The date card is the only day control on the schedule (old Load / Previous / Today / Next removed, review 26 Dec).
$('#schedule-form')?.addEventListener('submit', (event) => {
  event.preventDefault();
  loadSchedule($('#schedule-date').value);
});

// Team records load as soon as a club is chosen (no "Load full record" button, review 26 Dec).
$('#history-form')?.addEventListener('submit', (event) => {
  event.preventDefault();
  loadTeamHistory($('#history-team').value);
});
$('#history-team')?.addEventListener('change', () => {
  loadTeamHistory($('#history-team').value);
  if (window.history?.replaceState) window.history.replaceState(null, '', '/teams?team=' + encodeURIComponent($('#history-team').value));
});

initialize();

function seasonForCurrentDate(day) {
  const year = Number(day.slice(0, 4)) - (Number(day.slice(5, 7)) < 7 ? 1 : 0);
  return year * 10000 + year + 1;
}

function refreshLive() {
  const newNhl = nhlGameDay();
  if (newNhl !== nhlToday) {
    const oldNhl = nhlToday;
    nhlToday = newNhl;
    if ($('#live-date')) $('#live-date').max = liveMaxDay();
    setGameDayRange(false);
    gameDayHint();
  }
  const newDay = viewToday();
  if (newDay !== viewDay) {
    const oldDay = viewDay;
    viewDay = newDay;
    const schedule = $('#schedule-date');
    if (schedule && schedule.value === oldDay) schedule.value = newDay;
    if ($('#live-date')) $('#live-date').max = liveMaxDay();
    if (!liveDayPinned && liveDate === oldDay) {
      liveDate = newDay;
      if ($('#live-date')) $('#live-date').value = newDay;
      if ($('#schedule-list') && $('#schedule-date').value === newDay) loadSchedule(newDay);
    }
  }
  if (!document.hidden) {
    if (usesLiveFeed) loadLive(liveDate, true);
    if ($('#schedule-list') && (!scheduleReady || $('#schedule-date').value === viewDay)) loadSchedule($('#schedule-date').value, true);
    if ($('#archive-games') && archiveSeason === seasonForCurrentDate(nhlToday) &&
        Date.now() - archiveRefreshAt > 60_000) loadArchiveSeason(archiveSeason, true);
  }
}

setInterval(refreshLive, 15_000);

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refreshLive();
});

$('#live-date')?.addEventListener('change', () => {
  if (!$('#live-date').value) { $('#live-date').value = liveDate; return; }
  liveDate = $('#live-date').value;
  liveDayPinned = true;
  loadLive(liveDate);
});

$('#signout').addEventListener('click', async () => {
  try {
    await api('/api/auth/logout', {method: 'POST'});
  } finally {
    window.location.assign('/login');
  }
});

// Charts use the same real records as the gameboard; no demo statistics.
function chartSVG(label) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 280 100');
  svg.setAttribute('role', 'img');
  svg.setAttribute('preserveAspectRatio', 'none');  // charts stretch to fill their card (review 26 Dec)
  svg.setAttribute('aria-label', label);
  for (const y of [15, 45, 75]) {
    const line = document.createElementNS(svg.namespaceURI, 'line');
    for (const [key, value] of Object.entries({x1: 8, x2: 272, y1: y, y2: y, stroke: '#344052', 'stroke-width': 0.6})) line.setAttribute(key, value);
    svg.append(line);
  }
  return svg;
}

function svgPart(svg, tag, attributes, title) {
  const part = document.createElementNS(svg.namespaceURI, tag);
  for (const [key, value] of Object.entries(attributes)) part.setAttribute(key, String(value));
  if (title) {
    const description = document.createElementNS(svg.namespaceURI, 'title');
    description.textContent = title;
    part.append(description);
  }
  svg.append(part);
  return part;
}

function renderConfidentPicks(confident) {
  const grid = $('#performance');
  if (!grid || !confident) return;
  // Created here on first render, so it is not a static page control.
  let card = document.getElementById('confident-card');
  if (!card) {
    card = node('article', 'analytics-card');
    card.id = 'confident-card';
    grid.append(card);
  }
  const share = Math.round(confident.threshold * 100);
  const value = node('div', 'chart-number', confident.accuracy === null ? '—' : percent(confident.accuracy));
  value.append(node('small', '', confident.scored ? `${confident.success_points} / ${confident.scored} correct` : 'No settled confident picks'));
  const ringRow = node('div', 'ie-ring-row');
  if (confident.accuracy !== null) {
    const ring = node('div', 'ie-ring');
    const label = node('div');
    label.append(node('strong', '', percent(confident.accuracy)), node('small', '', `${confident.success_points} / ${confident.scored}`));
    ring.append(ringSVG(confident.accuracy), label);
    ringRow.append(ring);
    value.classList.add('visually-hidden');
  }
  card.replaceChildren(
    node('div', 'chart-heading', ''), value, ringRow,
    node('p', 'chart-caption', `Settled picks where the model gave the picked team ${share}% or more before the game. Part of the overall record above, not a separate model.`));
  if (typeof confident.coverage === 'number' && confident.settled) {
    // Honest coverage: how many of all settled picks reach the confident threshold.
    card.append(node('p', 'chart-caption', `Covers ${percent(confident.coverage)} of settled picks (${confident.scored} of ${confident.settled}). Held-out 2025-26 test: picks at ${share}%+ were about 61% right on roughly 30% of games.`));
  }
  card.firstChild.append(node('h3', '', `Confident picks (${share}%+)`));
}

function renderReliability(reliability) {
  const grid = $('#performance');
  if (!grid || !reliability || !reliability.overall) return;
  // Owner request 26 Dec 2026: only one area chart — weekly accuracy, likely range, expected, always home.
  let card = document.getElementById('reliability-card');
  if (!card) {
    card = node('article', 'analytics-card');
    card.id = 'reliability-card';
    grid.append(card);
  }
  const overall = reliability.overall;
  const weeks = reliability.windows || [];
  // Draw at the card's real width so labels stay 16px on phones too.
  const W = Math.max(320, Math.round((card.clientWidth || 840) - 48)), H = W < 560 ? 260 : 300, L = 52, R = 16, T = 16, B = 40;
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('class', 'track-area');
  svg.setAttribute('aria-label', 'Weekly accuracy: ' + weeks.map((w) => `${w.start} ${percent(w.accuracy)}`).join(', '));
  const lo = 0.3, hi = 0.8;
  const x = (i) => weeks.length <= 1 ? (L + W - R) / 2 : L + i * (W - L - R) / (weeks.length - 1);
  const y = (r) => T + (1 - Math.min(Math.max((r - lo) / (hi - lo), 0), 1)) * (H - T - B);
  for (const r of [0.3, 0.4, 0.5, 0.6, 0.7, 0.8]) {
    svgPart(svg, 'line', {x1: L, x2: W - R, y1: y(r), y2: y(r), class: 'track-grid'});
    const t = svgPart(svg, 'text', {x: L - 10, y: y(r) + 5, 'text-anchor': 'end', class: 'track-axis'}); t.textContent = `${Math.round(r * 100)}%`;
  }
  if (weeks.length > 1) {
    const band = [...weeks.map((w, i) => `${x(i)},${y(w.high)}`), ...weeks.map((w, i) => `${x(i)},${y(w.low)}`).reverse()];
    svgPart(svg, 'polygon', {points: band.join(' '), class: 'track-band'}, 'Likely range');
    const top = weeks.map((w, i) => `${x(i)},${y(w.accuracy)}`);
    svgPart(svg, 'polygon', {points: [`${x(0)},${y(lo)}`, ...top, `${x(weeks.length - 1)},${y(lo)}`].join(' '), class: 'track-fill'});
    svgPart(svg, 'polygon', {points: band.join(' '), class: 'track-band-edge'});
    svgPart(svg, 'polyline', {points: top.join(' '), class: 'track-line'});
  }
  svgPart(svg, 'line', {x1: L, x2: W - R, y1: y(overall.expected), y2: y(overall.expected), class: 'track-expected'}, `Expected: ${percent(overall.expected)}`);
  svgPart(svg, 'line', {x1: L, x2: W - R, y1: y(overall.home_baseline), y2: y(overall.home_baseline), class: 'track-home'}, `Always home: ${percent(overall.home_baseline)}`);
  weeks.forEach((w, i) => {
    svgPart(svg, 'circle', {cx: x(i), cy: y(w.accuracy), r: 5, class: 'track-dot'},
      `Week of ${w.start}: ${percent(w.accuracy)} (${w.success_points}/${w.scored}), likely range ${percent(w.low)}–${percent(w.high)}`);
    const step = Math.max(1, Math.ceil(weeks.length / Math.max(2, Math.floor(W / 140))));
    const last = weeks.length - 1;
    if (i === last || (i % step === 0 && x(last) - x(i) >= 120)) {
      const t = svgPart(svg, 'text', {x: x(i), y: H - 12, 'text-anchor': 'middle', class: 'track-axis'});
      if (i === weeks.length - 1 && weeks.length > 1) t.setAttribute('text-anchor', 'end');
      t.textContent = IceD ? IceD.dayLabel(w.start, {day: 'numeric', month: 'short'}) : w.start;
    }
  });
  const legend = node('p', 'chart-legend');
  for (const [cls, text] of [['lg-week', 'Right each week'], ['lg-band', 'Normal ups and downs'], ['lg-expected', `Expected ${percent(overall.expected)}`], ['lg-home', `Always home ${percent(overall.home_baseline)}`]]) {
    const item = node('span', cls); item.append(node('i'), document.createTextNode(text)); legend.append(item);
  }
  const defs = svgNode('defs'), fade = svgNode('linearGradient', {id: 'track-fade', x1: 0, y1: 0, x2: 0, y2: 1});
  fade.append(svgNode('stop', {offset: '0%', class: 'fade-top'}), svgNode('stop', {offset: '100%', class: 'fade-end'}));
  defs.append(fade); svg.prepend(defs);
  const of100 = (rate) => Math.round(rate * 100);
  const state = overall.expected < overall.low ? 'Better than expected.' : overall.expected > overall.high ? 'Not right now.' : 'Yes.';
  const answer = node('p', 'track-answer');
  answer.append(node('strong', '', state), ` About ${of100(overall.accuracy)} of every 100 winner picks are right this season. We expected about ${of100(overall.expected)}. Always picking the home team gets about ${of100(overall.home_baseline)}.`);
  const plot = node('div', 'chart-plot track-plot');
  plot.append(svg);
  card.replaceChildren(node('div', 'chart-heading', ''), answer, plot, legend);
  card.firstChild.append(node('h3', '', 'Is the model on track?'));
}


let accuracyBarsMode = 'week';
let accuracyBarsData = null;
function renderAccuracyBars(days) {
  // Owner request 26 Dec 2026: must make sense to anyone. One bar = one day/week/month; right + wrong picks, real counts.
  const host = $('#accuracy-chart');
  if (!host) return;
  if (days) accuracyBarsData = days;
  if (!accuracyBarsData) return;
  const mode = accuracyBarsMode;
  const label = host.parentElement && host.parentElement.querySelector('.accuracy-trend-label');
  if (label) label.textContent = 'Right and wrong winner picks';
  const groups = new Map();
  const keyOf = (date) => {
    if (mode === 'day') return date;
    if (mode === 'month') return date.slice(0, 7);
    const d = new Date(`${date}T12:00:00Z`); d.setUTCDate(d.getUTCDate() - (d.getUTCDay() + 6) % 7);
    return d.toISOString().slice(0, 10);
  };
  const scored = accuracyBarsData.filter((d) => d.success_points + d.failure_points > 0)
    .sort((a, b) => a.date.localeCompare(b.date));
  for (const d of scored) {
    const k = keyOf(d.date), g = groups.get(k) || {key: k, right: 0, wrong: 0};
    g.right += d.success_points; g.wrong += d.failure_points; groups.set(k, g);
  }
  const bars = [...groups.values()].slice(-{day: 14, week: 8, month: 12}[mode]);
  const show = (iso, opts) => new Date(`${iso}T12:00:00Z`).toLocaleDateString('en-IN', {timeZone: 'UTC', ...opts});
  const name = (g) => mode === 'month' ? show(`${g.key}-01`, {month: 'short'}) : show(g.key, {day: 'numeric', month: 'short'});
  const long = (g) => mode === 'month' ? show(`${g.key}-01`, {month: 'long', year: 'numeric'})
    : mode === 'week' ? `Week of ${name(g)}` : show(g.key, {weekday: 'short', day: 'numeric', month: 'short'});
  const words = (g) => `${long(g)}: ${g.right} right, ${g.wrong} wrong`;
  const tabs = node('div', 'acc-tabs');
  tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', 'Show picks by');
  for (const [value, text] of [['day', 'Day'], ['week', 'Week'], ['month', 'Month']]) {
    const btn = node('button', 'acc-tab' + (value === mode ? ' is-on' : ''), text);
    btn.type = 'button'; btn.setAttribute('aria-pressed', String(value === mode));
    btn.addEventListener('click', () => { accuracyBarsMode = value; renderAccuracyBars(); host.querySelector('.acc-tab.is-on')?.focus(); });
    tabs.append(btn);
  }
  if (!bars.length) { host.replaceChildren(tabs, node('p', 'empty-state', 'Bars appear after the first games finish.')); return; }
  const right = bars.reduce((sum, g) => sum + g.right, 0), all = right + bars.reduce((sum, g) => sum + g.wrong, 0);
  const period = mode === 'month' ? 'This season' : bars.length === 1 ? `Last ${mode === 'day' ? 'game day' : 'week'}`
    : `Last ${bars.length} ${mode === 'day' ? 'game days' : 'weeks'}`;
  const summary = node('p', 'acc-summary');
  summary.append(`${period}: `, node('strong', '', `${right} of ${all}`), ' winner picks were right.');
  const W = Math.max(280, Math.round(host.clientWidth || 480)), H = 250, L = 4, R = 4, T = 10, B = 30;
  const most = Math.max(...bars.map((g) => g.right + g.wrong)), scale = (H - T - B) / most, base = H - B;
  const svg = svgNode('svg', {viewBox: `0 0 ${W} ${H}`, role: 'group', class: 'ie-picks', 'aria-label': 'Right and wrong winner picks'});
  const put = (parent, tag, attrs, text) => { const el = svgNode(tag, attrs); if (text != null) el.textContent = text; parent.append(el); return el; };
  put(svg, 'line', {x1: L, x2: W - R, y1: base, y2: base, class: 'picks-base'});
  const slot = (W - L - R) / bars.length, bw = Math.min(64, slot * 0.74), last = bars.length - 1;
  const every = Math.max(1, Math.ceil(62 / slot));
  const detail = node('p', 'acc-detail');
  detail.setAttribute('aria-live', 'polite');
  const groupsOnScreen = [];
  const pick = (index) => { detail.textContent = words(bars[index]); groupsOnScreen.forEach((el, i) => el.classList.toggle('is-picked', i === index)); };
  bars.forEach((g, i) => {
    const cx = L + slot * (i + 0.5), rh = g.right * scale, wh = g.wrong * scale;
    const bar = put(svg, 'g', {class: 'picks-bar', role: 'button', tabindex: '0', 'aria-label': words(g)});
    put(bar, 'rect', {x: cx - slot / 2, y: 0, width: slot, height: H, class: 'picks-hit'});
    if (g.right) put(bar, 'rect', {x: cx - bw / 2, y: base - rh, width: bw, height: rh, class: 'picks-right'});
    if (g.wrong) put(bar, 'rect', {x: cx - bw / 2, y: base - rh - wh, width: bw, height: Math.max(1, wh - (g.right ? 2 : 0)), class: 'picks-wrong'});
    if (bw >= 24 && rh >= 22) put(bar, 'text', {x: cx, y: base - rh / 2 + 6, 'text-anchor': 'middle', class: 'picks-count'}, String(g.right));
    if (bw >= 24 && wh >= 22) put(bar, 'text', {x: cx, y: base - rh - wh / 2 + 5, 'text-anchor': 'middle', class: 'picks-count'}, String(g.wrong));
    if (i === last || (i % every === 0 && last - i >= every)) {
      put(bar, 'text', {x: i === last && every > 1 ? W - R : i === 0 && every > 1 ? L : cx, y: H - 7,
        'text-anchor': i === last && every > 1 ? 'end' : i === 0 && every > 1 ? 'start' : 'middle', class: 'picks-date'}, name(g));
    }
    for (const event of ['click', 'pointerenter', 'focus']) bar.addEventListener(event, () => pick(i));
    bar.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); pick(i); } });
    groupsOnScreen.push(bar);
  });
  pick(last);
  const legend = node('p', 'chart-legend picks-legend');
  for (const [cls, text] of [['lg-right', 'Right'], ['lg-wrong', 'Wrong']]) { const it = node('span', cls); it.append(node('i'), document.createTextNode(text)); legend.append(it); }
  host.replaceChildren(tabs, summary, legend, svg, detail);
}

function renderAccuracyChart(days, homeBaseline) {
  const scored = days.filter((day) => day.accuracy !== null &&
    day.success_points + day.failure_points > 0);
  const successes = scored.reduce((sum, day) => sum + day.success_points, 0);
  const total = scored.reduce((sum, day) => sum + day.success_points + day.failure_points, 0);
  $('#trend-value').textContent = total ? percent(successes / total) : '—';
  $('#trend-value').append(node('small', '', total ? `${successes} of ${total} right` : 'No settled picks'));
  const gaugeHost = $('#accuracy-gauge');
  if (gaugeHost) {
    if (total) {
      const text = node('div', 'ie-gauge-text');
      text.append(node('strong', '', percent(successes / total)), node('small', '', `${successes} of ${total} right`));
      gaugeHost.replaceChildren(gaugeSVG(successes / total, homeBaseline), text);
      if (typeof homeBaseline === 'number') {
        const legend = node('p', 'ie-legend');
        legend.append(node('i'), node('span', '', `Always pick home: ${percent(homeBaseline)}`));
        gaugeHost.append(legend);
      }
      gaugeHost.hidden = false;
      $('#trend-value').classList.add('visually-hidden');
    } else {
      gaugeHost.hidden = true;
      $('#trend-value').classList.remove('visually-hidden');
    }
  }
  // 7-day trend replaced by the calibration curve (renderCalibration), owner request 26 Dec 2026.
}

// The bell's box itself is filled by theme.js on every page.
function renderDayScores(games) {
  $('.notification-dot').hidden = !games.some((game) => ['LIVE', 'CRIT'].includes(game.state) && game.latest_goal);
}

function renderClubForm(history) {
  const recent = [...history.games].sort((a, b) => b.game_date.localeCompare(a.game_date)).slice(0, 10);
  const count = (result) => recent.filter((game) => game.result === result).length;
  $('#form-value').textContent = `${count('W')}–${count('L')}–${count('OTL')}`;
  $('#form-value').append(node('small', '', `Last ${recent.length}`));
  $('#form-caption').textContent = `${history.team_name} · oldest → latest`;
  $('#club-form').replaceChildren(...recent.reverse().map((game) => {
    const marker = node('span', game.result === 'L' ? 'loss' : game.result === 'OTL' ? 'ot' : '', game.result === 'OTL' ? 'OT' : game.result);
    marker.title = `${dayWithYear(game.game_date)} · ${game.opponent_name} · ${game.team_score}–${game.opponent_score} · ${game.result}`;
    return marker;
  }));
}

$('#club-search').addEventListener('submit', async (event) => {
  event.preventDefault();
  const team = findTeam(dashboardTeams, $('#club-query').value);
  if (!team) {
    const words = 'No team found. Try a name like Boston or a code like BOS.';
    if (typeof window.IceSearchNote === 'function') window.IceSearchNote(words); else setMessage($('#page-message'), words);
    return;
  }
  if (page !== 'teams') {
    window.location.assign('/teams?team=' + encodeURIComponent(team.abbreviation));
    return;
  }
  if (typeof window.IceCloseMenu === 'function') window.IceCloseMenu();
  $('#history-team').value = team.abbreviation;
  await loadTeamHistory(team.abbreviation);
});

// ---------- Dashboard: today's picks, live games and recent accuracy (review 26 Dec: it was only an animation) ----------
function dashDay(offset = 0) {
  const base = IceD ? IceD.today() : nhlGameDay();
  return offset ? new Date(Date.parse(base + 'T12:00:00Z') + offset * 86400000).toISOString().slice(0, 10) : base;
}
async function dayGames(path, day) {
  if (IceD) return (await localDayGames(path, day)).games;
  return (await api(`${path}?date=${encodeURIComponent(day)}`)).games || [];
}
// Option B (26 Dec): rectangle game cards with team rows, win bar, winner pick and goal pick, plus working filters.
let dashFilter = 'all';
const dashAll = (selector) => Array.from((typeof document.querySelectorAll === 'function' && document.querySelectorAll(selector)) || []);
function dashKind(game) {
  if (['LIVE', 'CRIT'].includes(game.state)) return 'live';
  if (game.state === 'OFF') return 'final';
  return 'upcoming';
}
function dashTime(value) {
  if (!value) return '';
  const words = IceD ? IceD.time(value) : new Date(value).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  return IceD && IceD.india && !/IST/.test(words) ? `${words} IST` : words;
}
function applyDashFilter() {
  const cards = dashAll('#dash-picks .dash-card');
  let shown = 0;
  for (const card of cards) {
    const show = dashFilter === 'all' || card.getAttribute('data-kind') === dashFilter;
    card.hidden = !show;
    if (show) shown++;
  }
  for (const button of dashAll('#dash-filters .dash-filter')) {
    const on = button.getAttribute('data-filter') === dashFilter;
    button.classList.toggle('is-on', on);
    button.setAttribute('aria-pressed', String(on));
  }
  let empty = dashAll('#dash-picks .dash-filter-empty')[0];
  if (cards.length && !shown) {
    if (!empty) { empty = node('p', 'empty-state dash-filter-empty', ''); $('#dash-picks').append(empty); }
    empty.textContent = {live: 'No live games right now.', upcoming: 'No games still to start today.', final: 'No finished games yet today.'}[dashFilter] || '';
  } else if (empty) empty.remove();
}
function dashCounts(games) {
  const count = (kind) => games.filter((game) => kind === 'all' || dashKind(game) === kind).length;
  for (const kind of ['all', 'live', 'upcoming', 'final']) setText(`#dash-count-${kind}`, String(count(kind)));
}
async function dashGoalPicks(day) {
  // Goal picks come from the same saved board as the Goal prediction page (read only).
  const days = IceD && IceD.nhlDays ? IceD.nhlDays(day) : [day];
  const picks = new Map();
  await Promise.all(days.map(async (nhlDay) => {
    try {
      const response = await fetch('/api/goals?' + new URLSearchParams({sport: 'nhl', competition: 'nhl', action: 'board', date: nhlDay}));
      if (!response.ok) return;
      const payload = await response.json();
      for (const row of (payload.fixed_pair && payload.fixed_pair.records) || []) {
        if (row.prediction && Array.isArray(row.prediction.score)) picks.set(String(row.game_id || row.away + row.home), row);
      }
    } catch (_error) { /* goal picks are optional on the dashboard */ }
  }));
  return picks;
}
function dashTeamRow(code, name, probability, score, picked) {
  const row = node('div', `dash-team${picked ? ' is-pick' : ''}`);
  row.append(node('b', 'dash-code', code || ''), node('span', 'dash-name', name || code || ''));
  if (score !== undefined && score !== null && score !== '') row.append(node('strong', 'dash-score', String(score)));
  row.append(node('strong', 'dash-prob', Number.isFinite(probability) ? shortPercent(probability) : '—'));
  return row;
}
function dashPickRow(game, goals) {
  const kind = dashKind(game);
  const row = node('a', `dash-pick dash-card is-${kind}`);
  row.setAttribute('data-kind', kind);
  row.href = '/predictions?day=' + encodeURIComponent(IceD && game.start_time_utc ? IceD.dayOf(game.start_time_utc) : game.game_date || '');
  const status = liveState(game);
  const head = node('div', 'dash-pick-head');
  const chip = node('span', `dash-chip ${status.label.toLowerCase()}`, status.label);
  let when;
  if (kind === 'live') when = `${game.away} ${game.away_score}–${game.home_score} ${game.home}${status.detail ? ' · ' + status.detail : ''}`;
  else if (kind === 'final') when = `${game.away} ${game.away_score}–${game.home_score} ${game.home}${status.detail ? ' · ' + status.detail : ''}`;
  else when = status.label === 'Upcoming' ? dashTime(game.start_time_utc) : `${dashTime(game.start_time_utc)}${status.detail ? ' · ' + status.detail : ''}`;
  head.append(chip, node('span', `dash-when ${status.label.toLowerCase()}`, when));
  row.append(head);
  const ready = game.forecasts_ready !== false;
  const finalHome = Number(game.pregame_home_probability);
  const away = kind === 'final' ? (Number.isFinite(finalHome) ? 1 - finalHome : NaN) : Number(game.away_probability);
  const pickName = game.pregame_winner_name || '';
  const pickedAway = pickName && pickName === game.away_name;
  const pickedHome = pickName && pickName === game.home_name;
  const showScore = kind !== 'upcoming';
  const teams = node('div', 'dash-teams');
  teams.append(dashTeamRow(game.away, game.away_name, ready ? away : NaN, showScore ? game.away_score : null, pickedAway),
    dashTeamRow(game.home, game.home_name, ready ? 1 - away : NaN, showScore ? game.home_score : null, pickedHome));
  row.append(teams);
  if (!ready) { row.append(node('small', 'dash-note', 'Pick is being prepared')); return row; }
  if (Number.isFinite(away)) row.append(winBar(game, away, kind === 'live' ? 'Live estimate' : 'Pregame'));
  const boxes = node('div', 'dash-boxes');
  const winner = node('div', 'dash-box');
  const pickProb = pickedHome ? finalHome : pickedAway ? 1 - finalHome : NaN;
  winner.append(node('span', '', 'Winner pick'), node('strong', '', pickName ? `${pickedAway ? game.away : pickedHome ? game.home : pickName}${Number.isFinite(pickProb) ? ' · ' + shortPercent(pickProb) : ''}` : '—'));
  const goal = node('div', 'dash-box');
  const goalRow = goals && goals.get(String(game.game_id));
  // prediction.score is [home, away]; show it away first like the teams above.
  goal.append(node('span', '', 'Goal pick'), node('strong', '', goalRow ? `${game.away} ${goalRow.prediction.score[1]}–${goalRow.prediction.score[0]} ${game.home}` : 'Not saved yet'));
  boxes.append(winner, goal);
  row.append(boxes);
  if (kind === 'final') {
    const verdict = game.pregame_result === 'true' ? 'Winner pick right' : game.pregame_result === 'false' ? 'Winner pick wrong' : 'Winner pick not scored';
    row.append(node('small', game.pregame_result === 'true' ? 'pick-correct' : game.pregame_result === 'false' ? 'pick-missed' : 'dash-note', verdict));
  }
  return row;
}
async function loadDashboard() {
  if (page !== 'dashboard' || !$('#dashboard')) return;
  const message = $('#dash-picks-message');
  const today = dashDay();
  const picksJob = (async () => {
    let games;
    try { games = await dayGames('/api/estimates', today); } catch (error) { setMessage(message, error.message); return; }
    const live = games.filter((game) => ['LIVE', 'CRIT'].includes(game.state)).length;
    setText('#dash-games', String(games.length));
    setText('#dash-live', String(live));
    setText('#dash-live-note', live ? 'scores update by themselves' : games.some((game) => game.state === 'OFF') ? 'finished games below' : 'none right now');
    if (games.length) {
      const first = games.find((game) => ['FUT', 'PRE'].includes(game.state));
      setText('#dash-games-note', first ? `next at ${IceD ? IceD.time(first.start_time_utc) : new Date(first.start_time_utc).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}` : 'all started');
      setMessage(message, '');
      setText('#dash-picks-title', 'Today’s picks');
      dashCounts(games);
      const goals = await dashGoalPicks(today);
      $('#dash-picks').replaceChildren(...games.map((game) => dashPickRow(game, goals)));
      applyDashFilter();
      return;
    }
    // No games today: show the next game day from the schedule (future picks are not shown early).
    for (let offset = 1; offset <= 10; offset++) {
      const day = dashDay(offset);
      let upcoming = [];
      try { upcoming = await dayGames('/api/schedule', day); } catch (_error) { break; }
      if (!upcoming.length) continue;
      // Tonight's NHL games fall on tomorrow's India date, so their picks can already be saved: show them.
      const picked = new Map();
      if (day <= liveMaxDay()) {
        try { for (const game of await dayGames('/api/estimates', day)) if (game.forecasts_ready !== false && game.pregame_winner_name) picked.set(String(game.game_id), game); } catch (_error) { /* the fixtures still show */ }
      }
      const goals = picked.size ? await dashGoalPicks(day) : null;
      setText('#dash-picks-title', `Next games · ${dayWords(day)}`);
      setText('#dash-games-note', `next games ${dayWords(day)}`);
      setMessage(message, picked.size ? '' : 'Picks for these games are not out yet.');
      dashCounts(upcoming);
      $('#dash-picks').replaceChildren(...upcoming.map((game) => {
        const estimate = picked.get(String(game.game_id));
        if (estimate) return dashPickRow(estimate, goals);
        const row = node('a', 'dash-pick dash-card dash-fixture');
        row.setAttribute('data-kind', 'upcoming');
        row.href = '/schedule?day=' + encodeURIComponent(day);
        const head = node('div', 'dash-pick-head');
        head.append(node('span', 'dash-chip upcoming', dayWords(day)), node('span', 'dash-when', dashTime(game.start_time_utc)));
        const teams = node('div', 'dash-teams');
        for (const [code, name] of [[game.away, game.away_name], [game.home, game.home_name]]) {
          const line = node('div', 'dash-team'); line.append(node('b', 'dash-code', code || ''), node('span', 'dash-name', name || code || '')); teams.append(line);
        }
        row.append(head, teams);
        return row;
      }));
      applyDashFilter();
      return;
    }
    dashCounts([]);
    $('#dash-picks').replaceChildren();
    setText('#dash-games-note', 'no games soon');
    setMessage(message, 'No games in the next few days.');
  })();
  const recordJob = (async () => {
    let payload;
    try { payload = await api('/api/predictions'); } catch (error) { $('#dash-recent').replaceChildren(node('p', 'empty-state', error.message)); return; }
    const days = (IceD && Array.isArray(payload.games)
      ? IceD.regroup(payload.games, (result) => result, {success_points: 0, failure_points: 0, pending: 0, not_scored: 0}) : payload.days)
      .filter((day) => day.success_points + day.failure_points > 0);
    const sum = (list) => list.reduce((acc, day) => [acc[0] + day.success_points, acc[1] + day.success_points + day.failure_points], [0, 0]);
    const [right, total] = sum(days);
    setText('#dash-accuracy', total ? percent(right / total) : '—');
    setText('#dash-accuracy-note', total ? `${right} of ${total} picks right` : 'no finished picks yet');
    const weekStart = dashDay(-6);  // today and the 6 days before it = 7 dates
    const [weekRight, weekTotal] = sum(days.filter((day) => day.date >= weekStart));
    setText('#dash-week', weekTotal ? percent(weekRight / weekTotal) : '—');
    setText('#dash-week-note', weekTotal ? `${weekRight} of ${weekTotal} right` : 'no finished picks');
    const recent = [...days].sort((a, b) => b.date.localeCompare(a.date)).slice(0, 6);
    if (!recent.length) { $('#dash-recent').replaceChildren(node('p', 'empty-state', 'Results appear after the first finished games.')); return; }
    $('#dash-recent').replaceChildren(...recent.map((day) => {
      const scored = day.success_points + day.failure_points;
      const row = node('a', 'dash-day');
      row.href = '/performance?day=' + encodeURIComponent(day.date);
      const meter = node('span', 'dash-day-meter');
      const fill = node('i');
      fill.style.width = `${(day.success_points / scored * 100).toFixed(1)}%`;
      meter.append(fill);
      meter.setAttribute('aria-hidden', 'true');
      row.append(node('span', 'dash-day-date', dayWords(day.date)), meter,
        node('strong', '', shortPercent(day.success_points / scored)), node('small', '', `${day.success_points} of ${scored}`));
      return row;
    }));
  })();
  await Promise.all([picksJob, recordJob]);
}
if (page === 'dashboard') {
  if ($('#dash-date') && IceD) setText('#dash-date', `${IceD.dayLabel ? IceD.dayLabel(IceD.today(), {weekday: 'short', day: 'numeric', month: 'short'}) : IceD.today()} · ${IceD.zoneWords}`);
  for (const button of dashAll('#dash-filters .dash-filter')) {
    button.addEventListener('click', () => { dashFilter = button.getAttribute('data-filter'); applyDashFilter(); });
  }
  loadDashboard();
  setInterval(() => { if (!document.hidden) loadDashboard(); }, 60_000);
}

// ---------- Account page: email, change-password link, sign out ----------
if (page === 'account') {
  const show = (me) => {
    setText('#account-email', me.email);
    const canEmail = me.verification_available !== false;
    setText('#account-verified', me.email_verified ? 'Verified' : canEmail ? 'Not verified yet' : 'Email checks are not available yet. Your account works without one.');
    if (!me.email_verified && canEmail && $('#account-verified')) {
      const link = node('a', 'module-inline-link', 'Verify now ↗');
      link.href = '/verify-email';
      $('#account-verified').append(' · ', link);
    }
    // What cannot work is not offered: without email delivery there is no link to send.
    $('#account-password').hidden = !canEmail;
    setText('#account-password-state', canEmail ? 'We can email you a link to change it.' : 'Password change by email is not available yet.');
    $('#account-password').dataset.email = me.email;
  };
  api('/api/account').then(show).catch((error) => setText('#account-message', error.message));
  $('#account-password')?.addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await api('/api/auth/recovery/request', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({email: button.dataset.email})});
      setText('#account-message', result.message || 'Check your inbox for the link.');
    } catch (error) {
      setText('#account-message', error.message);
      button.disabled = false;
    }
  });
  $('#account-signout')?.addEventListener('click', () => $('#signout').click());
}

// Repaint the club-colour bars when the theme switches (colours are tuned per theme).
if (typeof MutationObserver !== 'undefined') new MutationObserver(() => {
  for (const wrap of document.querySelectorAll('.win-bar-wrap')) {
    const pair = teamPair(wrap.getAttribute('data-away'), wrap.getAttribute('data-home'));
    for (const [side, color, ink] of [['away', pair.away, pair.awayText], ['home', pair.home, pair.homeText]]) {
      const part = wrap.querySelector('.win-bar-' + side);
      if (part) { part.style.background = color; part.style.color = ink; part.setAttribute('data-color', color); }
    }
  }
}).observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
