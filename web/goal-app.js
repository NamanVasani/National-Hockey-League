'use strict';

(() => {
  const $ = selector => document.querySelector(selector);
  const {sport, competition, page} = document.body.dataset;
  const trackingStart = sport === 'nhl' && page === 'goal-performance' ? document.body.dataset.goalTrackingStart : null;
  const make = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  };
  const text = (selector, value) => { if ($(selector)) $(selector).textContent = value; };
  const pct = value => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : '—';
  const today = () => sport === 'nhl'
    ? new Intl.DateTimeFormat('en-CA', {timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit'}).format(new Date())
    : new Date().toLocaleDateString('en-CA');
  const dateLabel = value => new Date(value + 'T12:00:00').toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'});
  const startLabels = value => {
    const start = new Date(value);
    return Number.isNaN(start.valueOf()) ? ['Date unavailable', 'Start time unavailable'] : [
      start.toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'}),
      start.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', timeZoneName: 'short'})];
  };
  const integerScore = prediction => prediction.score || prediction.expected.map(value => Math.floor(value + .5));
  let busy = false, request = 0, lastPerformance;

  async function api(action, params = {}) {
    const response = await fetch('/api/goals?' + new URLSearchParams({sport, competition, action, ...params}));
    const payload = await response.json();
    if (response.status === 401) { window.location.assign('/login'); throw new Error('Sign in to continue.'); }
    if (!response.ok) throw new Error(payload.error || 'Score prediction unavailable.');
    return payload;
  }
  function badge(id, name) {
    const fallback = () => make('span', sport === 'nhl' && id ? id : name.split(' ').map(word => word[0]).slice(0, 3).join(''), 'team-shield badge-fallback');
    if (!id) return fallback();
    const image = make('img', undefined, 'team-shield');
    image.src = sport === 'nhl' ? `/logos/${encodeURIComponent(id)}.svg`
      : `/api/sports/${sport}/${competition}/badge?` + new URLSearchParams({id});
    image.alt = name; image.loading = 'lazy';
    image.addEventListener('error', () => image.replaceWith(fallback()), {once: true});
    return image;
  }
  function team(game, side, compact = false) {
    const item = make('div', undefined, compact ? 'goal-ledger-team' : 'score-team ' + side);
    const copy = make('div', undefined, 'goal-team-name');
    copy.append(make('b', game[side + '_name']), make('small', side === 'away' ? 'Away' : 'Home'));
    item.append(badge(game[side], game[side + '_name']), copy);
    return item;
  }
  const trialLabels = {exact: 'Exact', near_correct: 'Near-correct', missed: 'Missed', pending: 'Pending final',
    excluded: 'Excluded', missed_deadline: 'Missed capture deadline', scheduled: 'Scheduled', stale_feed: 'Stale feed',
    missing_history: 'Missing history', inference_failure: 'Inference failure'};
  function trialRecord(record) {
    const section = make('article', undefined, 'live-probability goal-forecast');
    section.append(make('h4', `${record.away_name} vs ${record.home_name}`),
      make('p', 'Start: ' + startLabels(record.start_time_utc).join(' · ')),
      make('p', record.score ? `Frozen prediction (away–home): ${record.score[1]}–${record.score[0]}. Captured ${startLabels(record.captured_at).join(' · ')}.` : 'No frozen prediction.'),
      make('p', `Actual final (away–home): ${Array.isArray(record.actual) ? record.actual[1] + '–' + record.actual[0] : '—'} · ${trialLabels[record.result] || record.result}.`));
    if (record.reason) section.append(make('p', record.reason, 'goal-fixture-meta'));
    return section;
  }
  function renderTrial(trial) {
    const host = $('#goal-trial');
    if (!host || !trial || trial.state === 'not_enabled') return;
    const p = trial.protocol, s = trial.summary;
    host.replaceChildren(make('h3', 'Experimental five-hour · three-day trial'),
      make('p', `${startLabels(p.starts_at).join(' · ')} to ${startLabels(p.ends_at).join(' · ')} · ${trial.state.replaceAll('_', ' ')}.`),
      make('p', `Frozen ${p.model_name} model ${p.release.slice(0, 8)} · training data through ${dateLabel(p.data_cutoff)}. No confirmed-starter inputs. Capture window: 5h02m to 5h before start; late captures are withheld.`),
      make('p', `Combined accuracy: ${pct(s.combined_accuracy)} · exact accuracy: ${pct(s.exact_accuracy)} · ${s.settled} settled predictions. ${s.exact} exact + ${s.near_correct} near-correct; ${s.missed} missed results.`),
      make('p', `${s.eligible} eligible fixtures · ${s.captured} captured · ${s.pending} pending finals · ${s.missed_deadline} missed capture deadlines · ${s.excluded} excluded.`),
      make('p', 'Success: both final scores exact, or one exact and the other within ±1. Both off by one fails. Pending, excluded and uncaptured fixtures do not enter accuracy. The 65% target remains unverified; a small trial does not establish future accuracy.'),
      make('p', 'All trial fixtures appear below, independently of the selected archive date. Scores are away–home.'));
    if (Object.keys(trial.poll_errors || {}).length) host.append(make('p', 'Feed checks: ' + Object.values(trial.poll_errors).join(' · '), 'forecast-caution'));
    host.append(...trial.records.map(trialRecord));
    if (!trial.records.length) host.append(make('p', 'No eligible fixtures observed yet. No forecasts have been backfilled.'));
  }
  function fixtureCard(game) {
    const live = ['LIVE', 'CRIT'].includes(game.state), final = game.state === 'OFF';
    const upcoming = ['FUT', 'PRE'].includes(game.state);
    const label = live ? 'Live' : final ? 'Final' : upcoming ? 'Upcoming' : game.state === 'CANCELLED' ? 'Cancelled' : 'Delayed';
    const card = make('article', undefined, 'live-game goal-match' + (live ? ' is-live' : ''));
    const top = make('div', undefined, 'live-game-top');
    top.append(make('span', label, 'state-tag ' + label.toLowerCase()),
      make('strong', live ? `Period ${game.period} · ${game.clock || 'Clock unavailable'}` : upcoming ? 'Not started' : label));
    const when = make('time', startLabels(game.start_time_utc).join(' · '), 'goal-fixture-time'); when.dateTime = game.start_time_utc;
    const names = make('h3', `${game.away_name} vs ${game.home_name}`, 'visually-hidden');
    const scoreboard = make('div', undefined, 'scoreboard');
    const away = team(game, 'away'), home = team(game, 'home');
    if (!upcoming && game.state !== 'CANCELLED') {
      away.append(make('strong', String(game.away_score))); home.append(make('strong', String(game.home_score)));
    }
    scoreboard.append(away, make('span', upcoming ? 'vs' : '—', 'score-divider'), home);
    card.append(names, top, when,
      make('p', [game.game_type, game.venue].filter(Boolean).join(' · '), 'goal-fixture-meta'),
      make('p', final ? 'Final score' : upcoming ? 'Matchup' : 'Current score', 'probability-label'), scoreboard);
    if (game.five_hour_prediction) card.append(make('p', 'Experimental five-hour trial'), trialRecord(game.five_hour_prediction));
    if (!final) {
      const savedPrediction = game.score_prediction;
      const currentEstimate = sport === 'nhl' && upcoming ? game.current_estimate : null;
      const prediction = currentEstimate || savedPrediction;
      if (prediction) {
        const values = integerScore(prediction), forecast = make('div', undefined, 'live-probability goal-forecast');
        const displayed = values;
        const scoreLabel = sport === 'nhl' ? (prediction.kind === 'live' ? 'Live most likely' : 'Most likely')
          : (prediction.kind === 'live' ? 'Live predicted' : 'Predicted');
        forecast.append(make('p', `${scoreLabel} ${sport === 'nhl' ? 'exact ' : ''}final ${prediction.unit}`, 'probability-label'));
        const score = make('div', undefined, 'goal-predicted-score');
        for (const [index, side] of ['away', 'home'].entries()) {
          if (index) score.append(make('span', '—', 'score-divider'));
          const column = make('div');
          const position = side === 'home' ? 0 : 1;
          column.append(make('small', `${side === 'away' ? 'Away' : 'Home'} · ${game[side + '_name']}`), make('strong', String(displayed[position])));
          score.append(column);
        }
        forecast.append(score);
        if (Number.isFinite(prediction.expected_goal_error)) forecast.append(make('p', `Expected absolute goal error: ${prediction.expected_goal_error.toFixed(2)} goals per team under the model.`, 'goal-fixture-meta'));
        forecast.append(make('p', 'Estimated final score; actual scores can be higher or lower.', 'goal-fixture-meta'));
        if (prediction.model_policy === 'nhl_strict_exact_v1') {
          forecast.append(make('p', `Exact forecast computed ${startLabels(prediction.computed_at).join(' · ')} from fresh verified player inputs.`, 'goal-fixture-meta'));
          if (prediction.tracking_pick) forecast.append(make('p', `First saved exact-score tracking pick (away–home): ${prediction.tracking_pick.score[1]}–${prediction.tracking_pick.score[0]}, captured ${startLabels(prediction.tracking_pick.captured_at).join(' · ')}. Performance grades that immutable first pick.`, 'goal-fixture-meta'));
        }
        const distribution = prediction.score_distribution;
        if (distribution) {
          forecast.append(make('p', `Estimated probability of the most-likely exact final: ${pct(distribution.point_probability)}.`, 'goal-fixture-meta'));
          const alternatives = distribution.top_scores.map(item => `${item.score[1]}–${item.score[0]} (${pct(item.probability)})`);
          forecast.append(make('p', `Most likely finals (away–home): ${alternatives.join(' · ')}.`, 'goal-fixture-meta'));
          const away = distribution.team_goals.away, home = distribution.team_goals.home;
          forecast.append(make('p', `80% model ranges per team: away ${away.range.join('–')} goals · home ${home.range.join('–')} goals.`, 'goal-fixture-meta'));
          forecast.append(make('p', `Five or more goals: ${game.away_name} ${pct(away.five_plus_probability)} · ${game.home_name} ${pct(home.five_plus_probability)}.`, 'goal-fixture-meta'));
          forecast.append(make('p', `Total goals: ${distribution.total_goals.range.join('–')} (80% model range).`, 'goal-fixture-meta'));
          forecast.append(make('p', 'Model probabilities and ranges are estimates; calibration is unverified.', 'forecast-caution'));
          if (distribution.game_stages) {
            const stages = distribution.game_stages;
            forecast.append(make('p', `Resolution probabilities: regulation ${pct(stages.regulation)} · overtime ${pct(stages.overtime)} · shootout ${pct(stages.shootout)}.`, 'goal-fixture-meta'));
          }
        }
        if (currentEstimate) {
          forecast.append(make('p', `Current estimate computed ${startLabels(currentEstimate.computed_at).join(' · ')} using the latest approved model.`, 'goal-fixture-meta'));
          if (currentEstimate.tracking_pick) {
            const tracked = currentEstimate.tracking_pick;
            forecast.append(make('p', `Saved whole-goal tracking pick (away–home): ${tracked.score[1]}–${tracked.score[0]}, captured ${startLabels(tracked.captured_at).join(' · ')}. Goal performance grades this first saved estimate; the current estimate can change before start.`, 'goal-fixture-meta'));
          } else if (savedPrediction?.captured_at) {
            const saved = integerScore(savedPrediction);
            forecast.append(make('p', `Saved tracking pick (away–home): ${saved[1]}–${saved[0]}, captured ${startLabels(savedPrediction.captured_at).join(' · ')}. Performance uses this fixed pick; the current estimate can change before start.`, 'goal-fixture-meta'));
          }
        } else {
          if (game.current_estimate_error) forecast.append(make('p', `Current estimate unavailable: ${game.current_estimate_error}. Showing the saved tracking pick.`, 'forecast-caution'));
          if (prediction.kind !== 'live' && prediction.captured_at) forecast.append(make('p', `Saved before the match: ${startLabels(prediction.captured_at).join(' · ')}. This pregame prediction stays fixed.`, 'goal-fixture-meta'));
        }
        if (sport === 'nhl' && prediction.kind !== 'live') {
          const evidence = prediction.pregame_evidence;
          if (evidence?.status === 'confirmed') {
            forecast.append(make('p', `Official starting goalies: away ${evidence.away.starting_goalie.name} · home ${evidence.home.starting_goalie.name}.`, 'goal-fixture-meta'));
            for (const side of ['away', 'home']) forecast.append(make('p', `${side === 'away' ? 'Away' : 'Home'} starting skaters: ${evidence[side].starting_skaters.map(player => player.name).join(', ')}.`, 'goal-fixture-meta'));
            forecast.append(make('p', evidence.used_by_model ? 'Confirmed active players and starter workload are inputs to this forecast.' : `Official roster observed ${startLabels(evidence.captured_at).join(' · ')}. These newly collected lineups are not yet used in the score forecast.`, 'forecast-caution'));
            const source = make('a', 'Official NHL roster report'); source.href = evidence.source;
            forecast.append(source);
          } else forecast.append(make('p', 'Starting goalie and lineup confirmation is unavailable. Goalie season leaders are not confirmed starters.', 'forecast-caution'));
        }
        if (prediction.limited_history) {
          const own = prediction.participant_samples;
          forecast.append(make('p', `Limited history${own ? ` (home ${own.home}, away ${own.away} previous matches)` : ''}: this pick uses the competition's typical score and the match-winner model, not the full score model.`, 'goal-fixture-meta'));
        } else if (prediction.samples) forecast.append(make('p', `History: home ${prediction.samples.home}, away ${prediction.samples.away} previous matches · minimum ${prediction.minimum_samples || 30} per participant.`, 'goal-fixture-meta'));
        if (prediction.data_cutoff) forecast.append(make('p', `Model data through ${dateLabel(prediction.data_cutoff)}.`, 'goal-fixture-meta'));
        if (prediction.unavailable_features?.length) forecast.append(make('p', 'Unavailable inputs: ' + prediction.unavailable_features.join('; ') + '.', 'forecast-caution'));
        if (prediction.kind === 'live' && prediction.unavailable_live_features?.length) forecast.append(make('p', 'Unavailable live inputs: ' + prediction.unavailable_live_features.join('; ') + '.', 'forecast-caution'));
        card.append(forecast);
      } else card.append(make('p', game.score_error || 'Waiting for a verified score forecast.', 'forecast-caution'));
    }
    const archived = sport === 'nhl' ? game.archived_goal_prediction : null;
    if (archived?.score?.length === 2 && archived.score.every(value => Number.isInteger(value) && value >= 0)) {
      const section = make('section', undefined, 'live-probability goal-forecast');
      section.append(make('p', 'Archived goal prediction · saved earlier', 'probability-label'));
      const score = make('div', undefined, 'goal-predicted-score goal-archived-score');
      for (const [side, position] of [['away', 1], ['home', 0]]) {
        if (side === 'home') score.append(make('span', '—', 'score-divider'));
        const column = make('div');
        column.append(make('small', `${side === 'away' ? 'Away' : 'Home'} · ${game[side + '_name']}`), make('strong', String(archived.score[position])));
        score.append(column);
      }
      section.append(score, make('p', `Saved ${startLabels(archived.captured_at).join(' · ')}. This frozen earlier estimate has not been refreshed under the new exact-score policy.`, 'goal-fixture-meta'));
      const link = make('a', 'See saved prediction results ↗', 'module-inline-link');
      link.href = '/goal-performance?' + new URLSearchParams({day: $('#goal-date').value});
      section.append(link);
      card.append(section);
    }
    return card;
  }
  function resultRow(record) {
    const row = make('tr'), match = make('td'), when = make('td');
    match.append(team(record, 'away', true), team(record, 'home', true));
    const [date, time] = startLabels(record.start_time_utc);
    when.append(make('strong', date), make('small', time));
    const predicted = make('td'), actual = make('td'), result = make('td');
    const values = integerScore(record);
    predicted.append(make('strong', `${values[1]} — ${values[0]}`), make('small', record.unit));
    actual.append(make('strong', Array.isArray(record.actual) ? `${record.actual[1]} — ${record.actual[0]}` : '—'));
    const labels = {correct: 'Correct', missed: 'Missed', pending: 'Pending', excluded: 'Not scored'};
    const classes = {correct: 'true', missed: 'false', pending: 'pending', excluded: ''};
    result.append(make('span', labels[record.result], 'ledger-result ' + classes[record.result]));
    if (record.result === 'pending') actual.append(make('small', 'Awaiting final score'));
    if (record.result === 'excluded') actual.append(make('small', 'Excluded from scoring'));
    row.append(match, when, predicted, actual, result);
    return row;
  }
  function renderPerformance(data) {
    renderTrial(data.five_hour_trial);
    const counts = sport === 'nhl' || $('#goal-mode').value === 'goal-count';
    const live = !counts && $('#goal-mode').value === 'live';
    const summary = counts ? data.goal_count.summary : live ? data.live_summary : data.summary;
    const rows = counts ? data.goal_count.recent : live ? data.live_recent : data.recent;
    const overall = counts ? data.goal_count.overall_summary : live ? data.live_overall_summary : data.overall_summary;
    const settled = overall.correct + overall.missed;
    text('#goal-total', overall.recorded); text('#goal-overall-correct', overall.correct);
    text('#goal-overall-wrong', overall.missed); text('#goal-overall-pending', overall.pending);
    text('#goal-overall-excluded', overall.excluded); text('#goal-overall-accuracy', pct(overall.accuracy));
    text('#goal-overall-record', counts ? 'Archived first saved whole-goal estimates' : live ? 'First saved live forecasts' : 'Original pregame picks');
    text('#goal-accuracy-calculation', settled
      ? `${overall.correct} correct ÷ ${settled} finished predictions × 100 = ${pct(overall.accuracy)}. Pending and not-scored matches are excluded. Correct means both teams’ final scores match exactly.`
      : 'No finished predictions yet. Accuracy will appear when a verified final score arrives. Pending and not-scored matches are excluded.'
        + (counts ? ' Only the current whole-goal estimates are included.' : ''));
    const near = !counts && !live && data.within_tolerance;
    let nearBox = $('#goal-within-tolerance');
    if (near && near.sides) {
      if (!nearBox) { nearBox = make('p', '', 'message'); nearBox.id = 'goal-within-tolerance'; $('#goal-accuracy-calculation')?.after(nearBox); }
      nearBox.textContent = `Separate measure · each side within ±${near.tolerance} ${near.unit || ''}: ${near.sides_within} of ${near.sides} (${pct(near.side_rate)}). Both sides within ±${near.tolerance}: ${near.both_within} of ${near.matches} (${pct(near.match_rate)}). Exact-score accuracy above is unchanged.`;
    } else if (nearBox) nearBox.remove();
    const totals = !live && data.totals;
    let totalsBox = $('#goal-total-measures');
    if (totals && totals.graded) {
      if (!totalsBox) { totalsBox = make('p', '', 'message'); totalsBox.id = 'goal-total-measures'; $('#goal-accuracy-calculation')?.after(totalsBox); }
      const unit = data.report?.unit || '';
      const band = totals.band ? `within ±${totals.band} ${unit}` : `exactly right (${unit})`;
      const ou = totals.over_under_graded ? ` Over/under ${totals.line === 'sets' ? '(2.5 sets best-of-3, 3.5 sets best-of-5)' : totals.line}: ${totals.over_under_correct} of ${totals.over_under_graded} (${pct(totals.over_under_rate)}).` : '';
      totalsBox.textContent = `Separate measure · original pregame picks, graded only · total ${band}: ${totals.total_within} of ${totals.graded} (${pct(totals.total_within_rate)}).${ou} Exact-score accuracy above is unchanged.`;
    } else if (totalsBox) totalsBox.remove();
    const rule = !counts && !live && data.within_tolerance?.user_rule;
    let ruleBox = $('#goal-user-rule');
    if (rule && rule.settled) {
      if (!ruleBox) { ruleBox = make('p', '', 'message'); ruleBox.id = 'goal-user-rule'; $('#goal-accuracy-calculation')?.after(ruleBox); }
      const exactText = rule.exact ? `within ±${rule.exact}` : 'exact', nearText = `±${rule.near ?? 1}`;
      ruleBox.textContent = `Your rule · predicted winner wins and one score ${exactText} or both within ${nearText}: ${rule.correct} of ${rule.settled} (${pct(rule.rate)}).`;
    } else if (ruleBox) ruleBox.remove();
    text('#goal-correct', summary.correct); text('#goal-missed', summary.missed);
    text('#goal-pending', summary.pending); text('#goal-accuracy', pct(summary.accuracy));
    text('#goal-daily-date', dateLabel($('#goal-date').value) + (counts ? ' · Whole-goal estimates' : live ? ' · First live forecasts' : ' · Before the match'));
    text('#goal-prospective', `Selected day, all saved models: ${summary.recorded} recorded matches · ${summary.excluded} not scored. Correct means both final scores match exactly.${counts ? ' Tracking starts with NHL game day ' + dateLabel(data.goal_count.tracking_start) + '. Previous predictions are excluded from this page and its accuracy. Each estimate is saved before the game.' : live ? ' Live results use the first saved estimate from each match.' : ''}`);
    const trial = !counts && sport === 'nhl' && data.probability_validation?.cohorts?.['15_minutes'];
    if (trial) $('#goal-prospective').textContent += ` Separate near-start probability trial: ${trial.settled} of ${trial.target_games} games settled, ${trial.captured} captured, ${trial.confirmed_lineup_games} with confirmed official lineups. Probability calibration remains unverified.`;
    const starter = !counts && sport === 'nhl' && data.starter_validation;
    if (starter?.state === 'trained_shadow' || starter?.state === 'fixed_review_ready') $('#goal-prospective').textContent += ` Starter-aware model trained through ${dateLabel(starter.data_cutoff)}: ${starter.captured} confirmed-starter research forecasts captured, ${starter.settled} of ${starter.target_games} settled. The headline forecast is unchanged.`;
    const body = $('#goal-ledger-body'); body.replaceChildren(...rows.map(resultRow));
    if (!rows.length) {
      const row = make('tr'), cell = make('td', 'No recorded predictions for this day. Select another date or prediction record.');
      cell.colSpan = 5; row.append(cell); body.append(row);
    }
    const days = counts ? data.goal_count.days : live ? data.live_days : data.days;
    $('#goal-score-history').replaceChildren(...days.map(day => {
      const button = make('button', undefined, 'score-day' + (day.date === $('#goal-date').value ? ' selected' : ''));
      button.type = 'button'; button.append(make('span', dateLabel(day.date)), make('strong', `${day.correct} correct · ${day.missed} wrong`), make('small', (counts ? 'Whole goals · ' : live ? 'First live · ' : 'Pregame · ') + (day.accuracy === null ? `${day.pending} pending` : pct(day.accuracy) + ' exact matches')));
      button.addEventListener('click', () => selectDay(day.date)); return button;
    }));
    const host = $('#goal-historical'), report = data.report; host.replaceChildren();
    if (sport === 'nhl' && data.strict_exact) {
      const strict = data.strict_exact, totals = strict.overall_summary;
      host.append(make('h3', 'Strict exact-score forecasts'),
        make('p', `${totals.correct} correct / ${totals.correct + totals.missed} finished · ${totals.pending} pending. New forecasts require fresh starters, scratches and a validated player-aware correlated model. Older goal-count results remain separate above.`));
      for (const row of strict.recent) host.append(make('p', `${row.away_name}–${row.home_name}: ${row.score[1]}–${row.score[0]} · exact probability ${pct(row.exact_match_probability)} · expected goal error ${row.expected_goal_error.toFixed(2)} goals per team · ${row.result}.`));
    }
    if (counts) host.append(make('h3', 'Archived whole-goal forecast check'),
      make('p', 'Only whole-goal forecasts saved before their matches from NHL game day ' + dateLabel(data.goal_count.tracking_start) + ' are evaluated here. Previous exact-score and live records do not enter these totals.'));
    else if (report) host.append(make('h3', 'Historical pregame check'),
      make('p', `${report.test_games} test matches · ${dateLabel(report.test_start)} to ${dateLabel(report.test_end || report.data_cutoff)}`),
      make('p', `Exact full-match accuracy: ${pct(report.test.exact_match_accuracy)}. Exact score per team: ${pct(report.test.exact_team_accuracy)}.`),
      make('p', `Average absolute error: ${report.test.mae.toFixed(3)} ${report.unit} per side. 60% full-match exact-score target: ${report.test.exact_match_accuracy > .6 ? 'exceeded' : 'not reached'}.`),
      make('p', `Recent history: ${report.minimum_samples || 30}–${report.window || 35} matches per participant. ${report.fitted_games} matches in the final model fit; ${report.excluded_low_history_games || 0} matches excluded for insufficient history.`),
      ...(report.constant_score_test ? [make('p', `Constant-score baseline: ${pct(report.constant_score_test.exact_match_accuracy)} exact matches. Model choice uses earlier validation only.`)] : []),
      make('p', data.evidence_note || 'Different model releases and first-live forecasts are evaluated separately.'),
      make('p', 'Historical results are separate from the daily records above and do not establish future accuracy.'));
    else host.append(make('p', 'No historical model report is available for this competition.'));
    const cohorts = counts ? data.goal_count.models : live ? data.live_models : data.models;
    if (cohorts?.length) {
      host.append(make('h3', counts ? 'Whole-goal results by saved model' : live ? 'First-live results by saved model' : 'Pregame results by saved model'));
      for (const cohort of cohorts) {
        const label = cohort.live_model_version ? `Live model ${cohort.live_model_version.slice(0, 8)} + pregame model ${cohort.pregame_model_version.slice(0, 8)}` : `Model ${cohort.model_version.slice(0, 8)}`;
        host.append(make('p', `${label}: ${cohort.correct} correct / ${cohort.correct + cohort.missed} settled · ${pct(cohort.accuracy)} exact matches · ${cohort.pending} pending.`));
      }
    }
    text('#goal-updated', 'Updated ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}));
  }
  async function performance() {
    const number = ++request;
    const data = await api('performance', {date: $('#goal-date').value});
    if (number !== request) return;
    lastPerformance = data; renderPerformance(data);
  }
  async function board() {
    const number = ++request;
    const data = await api('board', {date: $('#goal-date').value});
    if (number !== request) return;
    renderTrial(data.five_hour_trial);
    if (sport === 'nhl') {
      let note = data.note || 'Forecast status is unavailable.';
      const check = data.training_check;
      if (check?.source === 'official_nhl_api_json' && check.reference_only) {
        note += ` API-trained reference: ${check.games.toLocaleString()} verified historical games through ${dateLabel(check.data_cutoff)}. Historical exact-score accuracy: ${pct(check.exact_accuracy)} across ${check.test_games.toLocaleString()} test games. This is a historical reference. The 65% combined five-hour target is unverified.`;
      }
      text('#goal-model-note', note);
    }
    $('#goal-board').replaceChildren(...data.games.map(fixtureCard));
    if (!data.games.length) $('#goal-board').append(make('p', 'No matches scheduled for this date. Choose another match day.', 'sport-empty'));
    else if (data.note && sport !== 'nhl') $('#goal-board').append(make('p', data.note, 'sport-empty'));
    text('#goal-match-count', data.games.length);
    text('#goal-live-count', data.games.filter(game => ['LIVE', 'CRIT'].includes(game.state)).length);
    text('#goal-upcoming-count', data.games.filter(game => ['FUT', 'PRE'].includes(game.state)).length);
    text('#goal-final-count', data.games.filter(game => game.state === 'OFF').length);
    text('#goal-updated', data.feed_stale ? 'Feed delayed · waiting for fresh scores' : 'Updated ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}));
  }
  async function load() {
    try { if (page === 'goal-performance') await performance(); else await board(); text('#page-message', ''); }
    catch (error) { text('#page-message', error.message); }
  }
  function selectDay(day) { $('#goal-date').value = trackingStart && day < trackingStart ? trackingStart : day; lastPerformance = null; return load(); }
  async function initialize() {
    $('#goal-date').value = new URLSearchParams(window.location.search || '').get('day') || today();
    if (trackingStart && $('#goal-date').value < trackingStart) $('#goal-date').value = trackingStart;
    $('#goal-date').addEventListener('change', () => selectDay($('#goal-date').value));
    for (const [id, offset] of [['goal-prev', -1], ['goal-next', 1]]) $('#' + id).addEventListener('click', () => {
      const date = new Date($('#goal-date').value + 'T12:00:00Z'); date.setUTCDate(date.getUTCDate() + offset);
      return selectDay(date.toISOString().slice(0, 10));
    });
    $('#goal-today').addEventListener('click', () => selectDay(today()));
    $('#goal-mode')?.addEventListener('change', () => lastPerformance ? renderPerformance(lastPerformance) : load());
    await load();
    text('#dashboard-date', dateLabel(today()));
    if (page !== 'goal-performance' && sport !== 'nhl') {
      try {
        const data = await api('status');
        text('#goal-model-note', !data.report ? 'A score model is not available for this competition yet.' : data.unit === 'sets'
          ? 'Forecasts show completed sets. Rally points are unavailable in this feed.'
          : `Forecasts require at least ${data.minimum_samples || 30} prior matches per participant and use up to ${data.window || 35}. Live matches update every 15 seconds; provider updates may lag.`
            + (sport === 'nhl' ? ' Goal counts are whole-number estimates; there is no three-goal limit.' : ''));
      } catch (error) { text('#goal-model-note', error.message); }
    }
  }
  async function refresh() {
    if (busy || document.hidden) return;
    busy = true;
    try { await load(); } finally { busy = false; }
  }
  initialize();
  setInterval(refresh, 15000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
})();
