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
  const age = Number(payload.data_age_seconds);
  if (Number.isFinite(age) && (age >= 90 || payload.feed_stale)) {
    return `${payload.feed_stale ? 'Live feed delayed · ' : ''}Data from ${ageText(age)} · refreshes about every 30 minutes`;
  }
  return `Updated ${new Date(payload.polled_at).toLocaleTimeString()}`;
}

// Team colours for win bars and rings (primary club colours; light ones kept readable on both themes).
const TEAM_COLORS = {ANA: '#F47A38', BOS: '#FFB81C', BUF: '#2E5BBA', CGY: '#C8102E', CAR: '#CE1126', CHI: '#CF0A2C',
  COL: '#8A2D4F', CBJ: '#2B4A8C', DAL: '#00845A', DET: '#CE1126', EDM: '#FF4C00', FLA: '#C8102E', LAK: '#8F969A',
  MIN: '#2E7D57', MTL: '#AF1E2D', NSH: '#FFB81C', NJD: '#CE1126', NYI: '#2D6CC0', NYR: '#2A5BD7', OTT: '#C52032',
  PHI: '#F74902', PIT: '#FCB514', SJS: '#00848E', SEA: '#68A2B9', STL: '#2D5BC4', TBL: '#2B57A8', TOR: '#2B5FB8',
  UTA: '#6CACE4', VAN: '#1F6FB2', VGK: '#B4975A', WSH: '#C8102E', WPG: '#3C5C8F'};
function paintTeams(element, away, home) {
  const awayColor = TEAM_COLORS[away], homeColor = TEAM_COLORS[home];
  if (awayColor) element.style.setProperty('--away-color', awayColor);
  // Two clubs with the same colour: keep the home side neutral so the split stays readable.
  if (homeColor && homeColor !== awayColor) element.style.setProperty('--home-color', homeColor);
  else element.style.removeProperty('--home-color');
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
  const length = Math.PI * 90, value = Math.max(0, Math.min(1, fraction)) * length;
  const svg = svgNode('svg', {viewBox: '0 0 200 112', role: 'img', 'aria-label': `Accuracy ${percent(fraction)}` + (homeBaseline ? `; always picking home scores ${percent(homeBaseline)}` : '')});
  svg.append(svgNode('path', {d: 'M10 100 A90 90 0 0 1 190 100', fill: 'none', 'stroke-width': 16, 'stroke-linecap': 'round', class: 'track-arc'}));
  const arc = svgNode('path', {d: 'M10 100 A90 90 0 0 1 190 100', fill: 'none', 'stroke-width': 16, 'stroke-linecap': 'round',
    'stroke-dasharray': `${value} ${length}`, class: 'value-arc ie-arc'});
  arc.style.setProperty('--L', String(value));
  svg.append(arc);
  if (typeof homeBaseline === 'number') {
    const angle = Math.PI * (1 - homeBaseline);
    const point = (r) => [100 + r * Math.cos(angle), 100 - r * Math.sin(angle)];
    const [x1, y1] = point(76), [x2, y2] = point(104);
    const mark = svgNode('line', {x1, y1, x2, y2, 'stroke-width': 3, 'stroke-linecap': 'round', class: 'home-mark'});
    const title = svgNode('title');
    title.textContent = `Always pick home: ${percent(homeBaseline)}`;
    mark.append(title);
    svg.append(mark);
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
const liveMaxDay = () => (localMode ? [viewToday(), IceD.dayOf(Date.parse(nhlGameDay() + 'T23:30:00-05:00'))].sort().at(-1) : nhlGameDay());
let liveDate = viewDay;
const requestedDay = new URLSearchParams(window.location.search).get('day');
let liveDayPinned = false;
if (requestedDay && /^\d{4}-\d{2}-\d{2}$/.test(requestedDay) && requestedDay <= liveMaxDay() &&
    requestedDay >= earliestLiveDay) {
  liveDate = requestedDay;
  liveDayPinned = true;
}
const futureLimit = new Date(Date.now() + 365 * 86400000).toISOString().slice(0, 10);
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

for (const input of [$('#game-date'), $('#schedule-date')].filter(Boolean)) {
  input.value = input === $('#schedule-date') ? viewDay : nhlToday;
  input.min = input === $('#schedule-date') ? '2025-07-01' : nhlToday;
  input.max = input === $('#schedule-date') ? futureLimit : nhlToday;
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

function updateClocks() {
  const now = new Date();
  $('#utc-clock').textContent = `Your time · ${now.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'})}`;
  setText('#local-clock', now.toLocaleTimeString([], {
    hour: '2-digit', minute: '2-digit', hour12: false,
  }));
}

updateClocks();
setInterval(updateClocks, 1000);

async function api(url, options) {
  const response = await fetch(url, options);
  let payload;
  try {
    payload = await response.json();
  } catch (_error) {
    throw new Error('The local server returned an invalid response.');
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
        game_date: $('#game-date').value,
      }),
    });
    const winnerProbability = result.winner === result.home
      ? result.home_probability : result.away_probability;
    $('#winner-name').textContent = result.winner_name;
    $('#winner-probability').textContent = percent(winnerProbability);
    $('#probability-ring').style.setProperty('--probability', percent(winnerProbability));
    paintTeams($('#prediction-result'), result.away, result.home);
    const winnerColor = TEAM_COLORS[result.winner];
    if (winnerColor) $('#prediction-result').style.setProperty('--winner-color', winnerColor);
    const ringHost = $('#probability-ring'), oldRing = ringHost.querySelector('svg');
    if (oldRing && typeof oldRing.remove === 'function') oldRing.remove();
    (ringHost.prepend || ringHost.append).call(ringHost, ringSVG(winnerProbability));
    $('#away-label').textContent = `${result.away} · Away`;
    $('#home-label').textContent = `${result.home} · Home`;
    $('#away-value').textContent = percent(result.away_probability);
    $('#home-value').textContent = percent(result.home_probability);
    $('#away-bar').style.width = percent(result.away_probability);
    $('#home-bar').style.width = percent(result.home_probability);
    $('#prediction-result').hidden = false;
    setMessage(message, [forecastCaution(winnerProbability), result.forecast_message].filter(Boolean).join(' '));
  } catch (error) {
    setMessage(message, error.message);
  } finally {
    button.disabled = false;
  }
});

function teamBlock(code, name, probability) {
  const wrapper = node('div');
  const top = node('div', 'team-code');
  top.append(teamBadge(code), node('strong', '', name));
  wrapper.append(top, node('small', '', probability === undefined ? code : `${code} · ${percent(probability)}`));
  return wrapper;
}

function teamBadge(code) {
  const badge = node('img', 'team-shield');
  badge.src = `/logos/${encodeURIComponent(code)}.svg`;
  badge.alt = code;
  badge.decoding = 'async';
  badge.addEventListener('error', () => badge.replaceWith(node('span', 'team-shield', code)), {once: true});
  return badge;
}

function gameCard(game, index) {
  const card = node('article', 'game-card');
  card.style.setProperty('--card-index', String(index));

  const start = new Date(game.start_time_utc);
  const time = node('div', 'game-time');
  time.append(
    node('span', '', IceD ? IceD.date(start) : start.toLocaleDateString([], {month: 'short', day: 'numeric'})),
    node('strong', '', IceD ? IceD.time(start) : start.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})),
  );

  const content = node('div', 'game-content');
  const teams = node('div', 'game-teams');
  teams.append(
    teamBlock(game.away, game.away_name),
    node('b', '', game.state === 'OFF' ? `${game.away_score} — ${game.home_score}` : 'vs'),
    teamBlock(game.home, game.home_name),
  );
  const status = liveState(game);
  const detail = node('div', 'fixture-detail', `${status.label}${game.state === 'OFF' && status.detail ? ' · '+status.detail : ''} · ${game.game_type || 'NHL match'}${game.venue ? ' · ' + game.venue : ''}`);
  const source = node('a', 'module-inline-link', 'NHL game ↗');
  source.href = `https://www.nhl.com/gamecenter/${Number(game.game_id)}`;
  source.target = '_blank';
  source.rel = 'noopener noreferrer';
  content.append(teams, detail, source);
  card.append(time, content);
  return card;
}

function liveState(game) {
  if (game.state === 'CANCELLED') return {label:'Cancelled',detail:''};
  if (game.time_confirmed === false && game.state !== 'OFF') return {label:'Delayed',detail:'Schedule unconfirmed'};
  if (['FUT', 'PRE'].includes(game.state)) return {label: 'Upcoming', detail: IceD ? IceD.time(game.start_time_utc) : new Date(game.start_time_utc).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})};
  if (game.state === 'OFF') return {label: 'Final', detail: ['OT','SO'].includes(game.period_type) ? game.period_type : ''};
  if (!['LIVE','CRIT'].includes(game.state)) return {label:'Delayed',detail:'Status unavailable'};
  const period = ['OT','SO'].includes(game.period_type) ? game.period_type : game.period ? `P${game.period}` : 'Period unavailable';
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
  const source = node('a', 'module-inline-link', 'NHL game ↗');
  source.href = `https://www.nhl.com/gamecenter/${Number(game.game_id)}`;
  source.target = '_blank';
  source.rel = 'noopener noreferrer';
  top.append(source);
  if (localMode && game.start_time_utc) top.append(node('small', 'game-start', `Starts ${IceD.dateTime(game.start_time_utc)}`));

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

  if (page !== 'predictions') {
    card.append(top, board);
    if (game.latest_goal) card.append(node('small', 'latest-goal', `Latest goal · ${game.latest_goal.team} · ${game.latest_goal.scorer || 'Scorer pending'} · P${game.latest_goal.period} ${game.latest_goal.time}`));
    if (game.state !== 'CANCELLED' && game.game_id) card.append(gameCentre(game));
    return card;
  }

  if (game.forecasts_ready === false) {
    card.append(top, board, node('p', 'latest-goal', game.prediction_error || 'Pregame forecast is being prepared; automatic retry is active.'));
    return card;
  }

  const probability = node('div', 'live-probability');
  const label = game.estimate_kind === 'live' ? 'Live win estimate' : game.estimate_kind === 'final' ? 'Final result' : 'Pregame estimate';
  probability.append(node('div', 'probability-label', label));
  const values = node('div', 'live-prob-values');
  values.append(node('span', '', `${game.away} ${percent(game.away_probability)}`), node('span', '', `${game.home} ${percent(game.home_probability)}`));
  const meter = node('div', 'live-meter');
  const awayMeter = node('i', 'away-meter');
  awayMeter.style.width = percent(game.away_probability);
  meter.setAttribute('role', 'img');
  meter.setAttribute('aria-label', `${game.away} ${percent(game.away_probability)}, ${game.home} ${percent(game.home_probability)}`);
  meter.setAttribute('data-tip', `${game.away_name} ${percent(game.away_probability)} · ${game.home_name} ${percent(game.home_probability)}`);
  meter.append(awayMeter);
  probability.append(values, meter);
  const picks = node('div', 'prediction-calls');
  if (game.estimate_kind === 'final') {
    const actualWinner = game.home_score > game.away_score ? game.home_name : game.away_name;
    const correct = game.pregame_result === 'true';
    const verdict = game.pregame_result === 'not_scored' ? 'not scored' : correct ? 'correct' : 'missed';
    picks.append(
      node('span', '', `Winning team · ${actualWinner}`),
      node('span', game.pregame_result === 'not_scored' ? '' : correct ? 'pick-correct' : 'pick-missed',
        game.pregame_recorded === false ? 'No recorded pregame prediction · not scored' : `Pregame prediction · ${game.pregame_winner_name} · ${verdict}`),
    );
  } else {
    picks.append(node('span', '', `Pregame prediction · ${game.pregame_winner_name}`));
    if (game.estimate_kind === 'live') picks.append(node('span', 'live-call', `Current live prediction · ${game.winner_name}`));
  }
  probability.append(picks);
  if (game.estimate_kind !== 'final') probability.append(node('p', 'forecast-caution', forecastCaution(game.home_probability)));
  if (game.latest_goal) probability.append(node('small', 'latest-goal', `Latest goal · ${game.latest_goal.team} · ${game.latest_goal.scorer || 'Scorer pending'} · P${game.latest_goal.period} ${game.latest_goal.time}`));
  card.append(top, board, probability);
  if (game.state !== 'CANCELLED' && game.game_id) card.append(gameCentre(game));
  return card;
}

// [new] Game centre: goalie matchup, special teams, shots and injuries from the free NHL / ESPN public feeds.
const gameCentreCache = new Map();
function newTag() { return node('span', 'new-tag', 'new'); }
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
  if (data.team_record) column.append(node('small', '', `Team ${data.team_record}${data.team_save_pct ? ' · SV ' + data.team_save_pct.toFixed(3) : ''}`));
  for (const goalie of data.goalies) {
    column.append(node('span', '', `${goalie.name} · ${goalie.record || '—'} · GAA ${goalie.gaa ?? '—'} · SV ${goalie.save_pct ? goalie.save_pct.toFixed(3) : '—'}`));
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
      for (const g of data.goalies_in_game[side]) column.append(node('span', '', `${g.name} · ${g.saves ?? '—'}/${g.shots ?? '—'} saves${g.save_pct ? ' · SV ' + g.save_pct.toFixed(3) : ''}${g.decision ? ' · ' + g.decision : ''}`));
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
  parts.push(node('p', 'model-note', `${data.note} Sources: ${data.sources.join(' · ')}.`));
  body.replaceChildren(...parts);
}
function gameCentre(game) {
  const details = node('details', 'match-centre game-centre');
  const summary = node('summary', '', 'Game centre · goalies, special teams, shots ');
  summary.append(newTag());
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
  details.addEventListener('toggle', () => (details.open ? load() : undefined));
  return details;
}

// [improved] Official NHL standings on the Teams page, grouped by division.
async function loadOfficialStandings() {
  const host = $('#standings');
  if (!host) return;
  try {
    const data = await api('/api/nhl/standings');
    if (!data.divisions.length) return;
    const heading = node('h3', '', `Official NHL standings · ${dayWords(data.date, {day: 'numeric', month: 'short', year: 'numeric'})} `);
    heading.append(node('span', 'improved-tag', 'improved'));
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
    parts.push(node('p', 'model-note', `${data.note} Source: ${data.source}.`));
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
    const result = game.pregame_result === 'true' ? 'True' : game.pregame_result === 'false' ? 'False' : game.pregame_result === 'not_scored' ? 'Not scored' : 'Pending';
    const verdict = node('td', `ledger-result ${game.pregame_result}`, result);
    row.append(match, pick, current, verdict);
    return row;
  });
  body.replaceChildren(...rows);
}

async function loadPredictionScore(gameDate, request, scores) {
  if (!$('#daily-score')) return;
  const payload = scores || await api('/api/predictions');
  if (request !== liveRequest) return;
  const current = payload.current_model;
  setText('#model-performance', current ? `The model retrains itself each day, so these days mix several daily versions. Today’s version: ${current.scored} finished picks, ${current.pending} still to play; ${current.accuracy === null ? 'no results yet' : percent(current.accuracy) + ' right'}. A few days are too few to judge the model — look at the overall record.` : 'Daily history includes all model versions.');
  const days = localScoreDays(payload);
  const today = days.find((day) => day.date === gameDate) || {
    date: gameDate, success_points: 0, failure_points: 0, pending: 0, accuracy: null,
  };
  $('#success-points').textContent = String(today.success_points);
  $('#failure-points').textContent = String(today.failure_points);
  $('#pending-points').textContent = String(today.pending);
  $('#daily-accuracy').textContent = today.accuracy === null ? '—' : percent(today.accuracy);
  renderAccuracyChart(days, payload.reliability?.overall?.home_baseline);
  renderPerformanceStrip(days, payload.reliability?.overall);
  // Confident picks card removed from Performance (owner request, 21 Dec 2026).
  renderReliability(payload.reliability);
  $('#daily-score-date').textContent = IceD ? IceD.dayLabel(today.date, {weekday: 'long', year: 'numeric', month: 'short', day: 'numeric'})
    + (localMode ? ` · ${IceD.zoneWords}` : '') : new Date(`${today.date}T12:00:00Z`).toLocaleDateString([], {
    weekday: 'long', year: 'numeric', month: 'short', day: 'numeric',
  });
  $('#score-history').replaceChildren(...days.map((day) => {
    const item = node('button', 'score-day');
    item.type = 'button';
    item.classList.toggle('selected', day.date === gameDate);
    item.setAttribute('aria-pressed', String(day.date === gameDate));
    item.addEventListener('click', () => {
      liveDate = day.date;
      liveDayPinned = true;
      if ($('#live-date')) $('#live-date').value = liveDate;
      loadLive(liveDate);
    });
    item.append(
      node('span', '', IceD ? IceD.dayLabel(day.date) : new Date(`${day.date}T12:00:00Z`).toLocaleDateString([], {month: 'short', day: 'numeric'})),
      node('strong', '', `${day.success_points} success · ${day.failure_points} failure`),
      node('small', '', day.accuracy === null
        ? day.not_scored ? `${day.not_scored} not scored · no pregame record` : `${day.pending} pending`
        : `${percent(day.accuracy)} accuracy`),
    );
    return item;
  }));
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
    for (const id of ['success-points', 'failure-points', 'pending-points', 'daily-accuracy']) setText('#' + id, '—');
    setText('#daily-score-date', localMode ? `${dayWords(gameDate)} · ${IceD.zoneWords}` : `NHL game day ${gameDate}`);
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
    // One freshness line per page (audit 21 Dec): the feed age sits in #live-updated; the footer names the model update.
    $('#refresh-status').textContent = formatRefresh(payload.refreshed_at).replace('Data refreshed', 'Model updated');
    const host = $('#live-games') || $('#prediction-games');
    if (host) host.replaceChildren(...payload.games.map(liveGameCard));
    renderDayScores(payload.games, gameDate);
    renderPredictionLedger(payload.games);
    await loadPredictionScore(gameDate, request, payload.prediction_scores);
    if (request !== liveRequest) return;
    const coverage = payload.coverage;
    const retrying = coverage?.retrying_game_ids || [];
    const unscored = coverage?.unscored_game_ids || [];
    const coverageMessage = coverage ? `${coverage.predicted}/${coverage.scheduled} official games have saved pregame picks.`
      + (retrying.length ? ' Upcoming picks retrying: ' + retrying.join(', ') + '.' : '')
      + (coverage.missing_score_feed_game_ids?.length ? ' Score feed is missing scheduled games: ' + coverage.missing_score_feed_game_ids.join(', ') + '.' : '')
      + (unscored.length ? ' No pregame record for ' + unscored.join(', ') + '; these games stay unscored. Predictions cannot be recreated after start.' : '') : '';
    setMessage(message, [coverageMessage, /games up to/.test(niceNote(payload.forecast_message) || '') ? '' : cutoffWords(payload.data_cutoff),
      niceNote(payload.forecast_message) || (page === 'performance'
      ? `${localMode ? dayWords(gameDate, {weekday: 'long', day: 'numeric', month: 'short'}) + ' · games that start on this date in ' + IceD.zoneWords : 'NHL game day ' + gameDate + ' · Eastern time'}. Accuracy uses settled pregame picks only; live games stay pending.`
      : payload.games.length ? '' : `No NHL games on this day${localMode ? ' (' + IceD.zoneWords + ')' : ''}.`)].filter(Boolean).join(' '));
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
      setMessage(message, `No NHL fixtures found for this date${localMode ? ' (' + IceD.zoneWords + ')' : ''}. Choose another day.`);
      return;
    }
    setMessage(message, `${payload.games.length} match${payload.games.length === 1 ? '' : 'es'} · ${localMode ? 'dates and times in ' + IceD.zoneWords : 'times shown locally'} · no predictions`);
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
      ['Games played', history.games_played], ['Record', `${history.wins}-${history.losses}-${history.ot_losses}`],
      ['Points', history.points], ['Last 10', history.last_ten],
      ['Goals for', history.goals_for], ['Goals against', history.goals_against],
      ['Streak', history.streak], ['Season completed', history.season_completed],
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
        ['Date', node('td', 'history-date', new Date(`${(IceD && game.start_time_utc && IceD.dayOf(game.start_time_utc)) || game.game_date}T12:00:00Z`).toLocaleDateString([], {year: 'numeric', month: 'short', day: 'numeric'}))],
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
    setMessage(message, `${history.team_name} · ${history.total_games} previous regular-season games available`);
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
  const hit = $('#archive-games')?.querySelector(`.archive-game[data-day="${day}"]`) ||
    [...($('#archive-games')?.querySelectorAll('.archive-game[data-day]') || [])].find((card) => card.getAttribute('data-day') <= day);
  if (hit) hit.scrollIntoView({block: 'center'});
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
  return ({true: 'Correct', false: 'Missed', pending: 'Pending', not_scored: 'Not scored'})[game.pregame_result] || 'Not scored';
}

function archiveGameCard(game) {
  const card = node('article', 'archive-game');
  card.setAttribute('data-day', IceD && game.start_time_utc ? IceD.dayOf(game.start_time_utc) : game.game_date);
  const top = node('div', 'archive-game-head');
  const label = game.state === 'FINAL' ? 'Final' + (['OT', 'SO'].includes(game.period_type) ? ' · ' + game.period_type : '') :
    ['LIVE', 'CRIT'].includes(game.state) ? 'In progress' :
    ['FUT', 'PRE'].includes(game.state) ? 'Upcoming' : game.state;
  top.append(node('span', 'state-tag ' + (game.state === 'FINAL' ? 'final' : 'upcoming'), label),
    node('span', '', game.game_type));
  const board = node('div', 'archive-scoreboard');
  for (const [index, team] of [game.away, game.home].entries()) {
    if (index) board.append(node('span', 'archive-divider', '—'));
    const block = node('div', 'archive-team ' + (index ? 'home' : 'away'));
    const copy = node('div', 'archive-team-copy');
    copy.append(node('small', '', index ? 'Home' : 'Away'), node('strong', '', team.name));
    block.append(teamBadge(team.abbreviation), copy,
      node('b', 'archive-score', team.score === null ? '—' : String(team.score)));
    block.append(node('span', 'archive-outcome ' + (team.result ? team.result.toLowerCase() : 'pending'),
      team.result ? team.result.charAt(0) + team.result.slice(1).toLowerCase() : 'Not settled'));
    board.append(block);
  }
  const footer = node('div', 'archive-game-footer');
  footer.append(node('strong', '', game.winner_name ? 'Winner · ' + game.winner_name :
    game.state === 'FINAL' ? 'Draw · no winning team' : 'Win / loss is shown after the final result.'));
  if (game.venue) footer.append(node('span', '', game.venue));
  footer.append(node('span', '', 'Saved pregame prediction · ' + savedPickText(game)),
    node('strong', `ledger-result ${game.pregame_result || 'not_scored'}`, savedPickResult(game)));
  if (game.pregame && game.game_date >= performanceStart) {
    const link = node('a', 'module-inline-link', 'View daily prediction performance ↗');
    link.href = '/performance?day=' + encodeURIComponent(IceD && game.start_time_utc ? IceD.dayOf(game.start_time_utc) : game.game_date);
    footer.append(link);
  }
  card.append(top, board, footer);
  return card;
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
    const fragment = document.createDocumentFragment();
    for (const [day, matches] of [...groups].sort((a, b) => b[0].localeCompare(a[0]))) {
      const group = node('section', 'archive-day');
      const header = node('div', 'archive-day-head');
      const label = new Date(day + 'T12:00:00Z').toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'});
      header.append(node('h3', '', label), node('span', '', matches.length + (matches.length === 1 ? ' match' : ' matches')));
      const games = node('div', 'archive-games');
      games.append(...matches.map(archiveGameCard));
      group.append(header, games);
      fragment.append(group);
    }
    const scrollPosition = silent ? $('#archive-games').scrollTop : 0;
    $('#archive-games').replaceChildren(fragment);
    $('#archive-games').scrollTop = scrollPosition;
    const summary = $('#archive-summary');
    summary.replaceChildren(...[
      ['Matches so far', archive.total_games], ['Completed', archive.completed_games], ['Goals scored', archive.total_goals],
    ].map(([label, value]) => {
      const item = node('div');
      item.append(node('strong', '', String(value)), node('span', '', label));
      return item;
    }));
    summary.hidden = false;
    setMessage(message, archive.season_label + ' · ' + archive.total_games + ' matches so far (' + archive.completed_games + ' completed) · newest game days first');
    message.classList.add('archive-status');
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
$('#schedule-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  try {
    await loadSchedule($('#schedule-date').value);
  } finally {
    button.disabled = false;
  }
});


for (const [id, offset] of [['schedule-prev', -1], ['schedule-next', 1], ['schedule-today', 0]]) {
  $('#' + id)?.addEventListener('click', () => {
    const input = $('#schedule-date');
    const day = offset === 0 ? viewDay : new Date(Date.parse((input.value || viewDay) + 'T12:00:00Z') + offset * 86400000).toISOString().slice(0, 10);
    if (day < input.min || day > input.max) return;
    input.value = day;
    loadSchedule(day);
  });
}

$('#history-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  try {
    await loadTeamHistory($('#history-team').value);
  } finally {
    button.disabled = false;
  }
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
    const game = $('#game-date');
    if (game) { game.min = newNhl; game.max = newNhl; if (game.value === oldNhl) game.value = newNhl; }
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
  // Weekly live accuracy with a 95% band, against what honest probabilities and
  // always-pick-home would score. Built on first render, like the confident card.
  let card = document.getElementById('reliability-card');
  if (!card) {
    card = node('article', 'analytics-card');
    card.id = 'reliability-card';
    grid.append(card);
  }
  const overall = reliability.overall;
  const weeks = reliability.windows;
  const value = node('div', 'chart-number', percent(overall.accuracy));
  value.append(node('small', '', `95% range ${percent(overall.low)}–${percent(overall.high)} · expected ${percent(overall.expected)}`));
  const x = (index) => weeks.length === 1 ? 140 : 12 + index * 256 / (weeks.length - 1);
  const y = (rate) => 90 - Math.min(Math.max((rate - 0.2) / 0.8, 0), 1) * 85;
  const svg = chartSVG('Weekly live pick accuracy with 95% range: ' + weeks.map((week) => `${week.start}: ${percent(week.accuracy)} of ${week.scored}`).join(', '));
  if (weeks.length > 1) {
    const band = [...weeks.map((week, index) => `${x(index)},${y(week.high)}`), ...weeks.map((week, index) => `${x(index)},${y(week.low)}`).reverse()];
    svgPart(svg, 'polygon', {points: band.join(' '), fill: '#69c1ff22'});
  }
  for (const [rate, color, label] of [[overall.expected, '#f4c95d', 'Expected if probabilities are honest'], [overall.home_baseline, '#a4afbe', 'Always pick the home team'], [0.5, '#5b6678', 'Coin flip']]) {
    svgPart(svg, 'line', {x1: 8, x2: 272, y1: y(rate), y2: y(rate), stroke: color, 'stroke-width': 1, 'stroke-dasharray': '3 3'}, `${label}: ${percent(rate)}`);
  }
  if (weeks.length > 1) {
    svgPart(svg, 'polyline', {points: weeks.map((week, index) => `${x(index)},${y(week.accuracy)}`).join(' '), fill: 'none', stroke: '#69c1ff', 'stroke-width': 2, 'stroke-linejoin': 'round'});
  }
  weeks.forEach((week, index) => {
    svgPart(svg, 'circle', {cx: x(index), cy: y(week.accuracy), r: 3, fill: '#f4f6fb', stroke: '#69c1ff', 'stroke-width': 1.5},
      `Week of ${week.start}: ${percent(week.accuracy)} (${week.success_points}/${week.scored}), 95% range ${percent(week.low)}–${percent(week.high)}`);
  });
  const plot = node('div', 'chart-plot');
  plot.append(svg);
  const bins = reliability.bins.map((bin) => `${Math.round(bin.from * 100)}${bin.to >= 1 ? '%+' : '–' + Math.round(bin.to * 100) + '%'} said → ${percent(bin.accuracy)} hit (${bin.scored} picks)`).join(' · ');
  const range = node('div', 'ie-range');
  range.setAttribute('role', 'img');
  range.setAttribute('aria-label', `Accuracy ${percent(overall.accuracy)}, 95% range ${percent(overall.low)} to ${percent(overall.high)}, expected ${percent(overall.expected)}`);
  const band = node('i'); band.style.left = percent(overall.low); band.style.width = percent(overall.high - overall.low);
  const dot = node('b'); dot.style.left = percent(overall.accuracy); dot.setAttribute('data-tip', `Recorded accuracy ${percent(overall.accuracy)}`);
  const expected = node('em'); expected.style.left = percent(overall.expected); expected.setAttribute('data-tip', `Expected if probabilities are honest: ${percent(overall.expected)}`);
  range.append(band, expected, dot);
  const scale = node('div', 'ie-range-scale');
  scale.append(node('span', '', '0%'), node('span', '', '50%'), node('span', '', '100%'));
  const binList = node('div', 'ie-bins');
  binList.append(node('h4', '', 'How often picks came true at each confidence level'));
  for (const bin of reliability.bins) {
    const row = node('div', 'ie-bin');
    const bar = node('div', 'ie-bar');
    const fill = node('i');
    fill.style.width = percent(bin.accuracy || 0);
    bar.append(fill);
    row.setAttribute('data-tip', `${bin.scored} picks`);
    row.append(node('span', '', `${Math.round(bin.from * 100)}${bin.to >= 1 ? '%+' : '–' + Math.round(bin.to * 100) + '%'} said`), bar, node('b', '', percent(bin.accuracy)));
    binList.append(row);
  }
  card.replaceChildren(node('div', 'chart-heading', ''), value, range, scale, binList, plot,
    node('p', 'chart-caption', `Weekly accuracy (blue) with its 95% range (shaded). Yellow dashes: what honest probabilities should score. Grey: always pick home (${percent(overall.home_baseline)}). How often picks came true at each confidence level: ${bins}.`));
  card.firstChild.append(node('h3', '', 'Is the model on track?'));
}

function renderPerformanceStrip(days, overall) {
  const strip = $('#perf-strip');
  if (!strip) return;
  const scored = days.filter((day) => day.accuracy !== null && day.success_points + day.failure_points > 0);
  const successes = scored.reduce((sum, day) => sum + day.success_points, 0);
  const total = scored.reduce((sum, day) => sum + day.success_points + day.failure_points, 0);
  const cell = (label, value, note) => {
    const item = node('div');
    item.append(node('span', '', label), node('strong', '', value), node('small', '', note));
    return item;
  };
  const cells = [cell('Settled picks', String(total), 'this season · pending games excluded'),
    cell('Picks that came true', String(successes), total ? `${percent(successes / total)} of ${total} settled picks` : 'saved before each game')];
  if (overall) {
    cells.push(cell('Expected for honest odds', percent(overall.expected), `this season · 95% range ${percent(overall.low)}–${percent(overall.high)}`),
      cell('Always pick home', percent(overall.home_baseline), 'same games this season'));
  }
  strip.replaceChildren(...cells);
  strip.hidden = false;
}

function renderAccuracyChart(days, homeBaseline) {
  const scored = days.filter((day) => day.accuracy !== null &&
    day.success_points + day.failure_points > 0);
  const successes = scored.reduce((sum, day) => sum + day.success_points, 0);
  const total = scored.reduce((sum, day) => sum + day.success_points + day.failure_points, 0);
  $('#trend-value').textContent = total ? percent(successes / total) : '—';
  $('#trend-value').append(node('small', '', total ? `${successes} / ${total} correct` : 'No settled picks'));
  const gaugeHost = $('#accuracy-gauge');
  if (gaugeHost) {
    if (total) {
      const text = node('div', 'ie-gauge-text');
      text.append(node('strong', '', percent(successes / total)), node('small', '', `${successes} / ${total} correct`));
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
  const recent = scored.sort((a, b) => a.date.localeCompare(b.date)).slice(-7);
  if (!recent.length) {
    $('#accuracy-chart').replaceChildren(node('p', 'empty-state', 'A trend appears after picks are settled.'));
    return;
  }
  const svg = chartSVG('Daily pregame prediction accuracy: ' + recent.map((day) => `${day.date}: ${percent(day.accuracy)}`).join(', '));
  const points = recent.map((day, index) => [recent.length === 1 ? 140 : 12 + index * 256 / (recent.length - 1), 78 - day.accuracy * 65]);
  if (points.length > 1) {
    svgPart(svg, 'polygon', {points: [`${points[0][0]},80`, ...points.map(([x, y]) => `${x},${y}`), `${points.at(-1)[0]},80`].join(' '), fill: '#69c1ff22'});
    svgPart(svg, 'polyline', {points: points.map(([x, y]) => `${x},${y}`).join(' '), fill: 'none', stroke: '#69c1ff', 'stroke-width': 2, 'stroke-linejoin': 'round'});
  }
  points.forEach(([cx, cy], index) => {
    const day = recent[index];
    svgPart(svg, 'circle', {cx, cy, r: 3, fill: '#f4f6fb', stroke: '#69c1ff', 'stroke-width': 1.5}, `${day.date}: ${percent(day.accuracy)} · ${day.success_points} correct, ${day.failure_points} missed`);
  });
  const fmt = (value) => new Date(`${value}T12:00:00Z`).toLocaleDateString([], {month: 'short', day: 'numeric'});
  const labels = node('div', 'chart-labels');
  labels.append(node('span', '', fmt(recent[0].date)), node('span', '', fmt(recent.at(-1).date)));
  $('#accuracy-chart').replaceChildren(svg, labels);
}

function renderDayScores(games, day) {
  $('#dashboard-date').textContent = new Date(`${day}T12:00:00Z`).toLocaleDateString([], {weekday: 'short', month: 'short', day: 'numeric', year: 'numeric'});
  const updates = games.filter((game) => game.latest_goal).map((game) =>
    node('p', '', `${game.away} @ ${game.home} · ${game.latest_goal.team} goal · ${game.latest_goal.scorer || 'Scorer pending'} · P${game.latest_goal.period} ${game.latest_goal.time}`));
  $('#match-notifications').replaceChildren(node('p', '', `Game day · ${dayWords(day)}`), ...updates.slice(0, 5));
  if (!updates.length) $('#match-notifications').append(node('p', '', 'No goal updates for the selected day yet.'));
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
    marker.title = `${game.game_date} · ${game.opponent_name} · ${game.team_score}–${game.opponent_score} · ${game.result}`;
    return marker;
  }));
}

$('#club-search').addEventListener('submit', async (event) => {
  event.preventDefault();
  const query = $('#club-query').value.trim().toLowerCase();
  const team = dashboardTeams.find((club) => [club.name, club.abbreviation].some((name) => name.toLowerCase() === query)) ||
    (query ? dashboardTeams.find((club) => club.name.toLowerCase().includes(query)) : null);
  if (!team) {
    setMessage($('#page-message'), 'Choose an NHL team name or abbreviation from the search list.');
    return;
  }
  if (page !== 'teams') {
    window.location.assign('/teams?team=' + encodeURIComponent(team.abbreviation));
    return;
  }
  $('#history-team').value = team.abbreviation;
  await loadTeamHistory(team.abbreviation);
});
