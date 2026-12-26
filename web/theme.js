/* IceEdge Graphite Ice: light/dark switch (remembered; default follows the system), phone menu,
   week date strip, count-up numbers and tooltips. Loaded in <head> so the theme is set before first paint. */
(function () {
  'use strict';
  var KEY = 'iceedge-theme';
  var root = document.documentElement;
  var system = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function saved() { try { var v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : null; } catch (e) { return null; } }
  function apply(theme) {
    root.setAttribute('data-theme', theme);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'light' ? '#F8F4EC' : '#1C1F24');
    var button = document.getElementById('theme-toggle');
    if (button) {
      var next = theme === 'light' ? 'dark' : 'light';
      button.setAttribute('aria-label', 'Switch to ' + next + ' mode');
      button.setAttribute('title', 'Switch to ' + next + ' mode');
    }
  }
  apply(saved() || (system && system.matches ? 'light' : 'dark'));
  if (system && system.addEventListener) system.addEventListener('change', function (e) { if (!saved()) apply(e.matches ? 'light' : 'dark'); });

  function $(s, el) { return (el || document).querySelector(s); }

  /* ---------- Viewer dates (India-first) ----------
     Stored data stays keyed by the NHL (New York) game date. Everything a person sees — day chips, list
     grouping, "today", card dates and times — uses the viewer's own clock (browser time zone; Asia/Kolkata if
     the browser does not say). A local day maps to the one or two NHL dates whose games can start on it. */
  var IceDates = (function () {
    var tz = 'Asia/Kolkata';
    try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || tz; new Intl.DateTimeFormat('en-CA', {timeZone: tz}); } catch (e) { tz = 'Asia/Kolkata'; }
    var india = tz === 'Asia/Kolkata' || tz === 'Asia/Calcutta';
    var ymd = function (zone) { return new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'}); };
    var localYmd = ymd(tz), nhlYmd = ymd('America/New_York');
    function valid(d) { return d instanceof Date && !isNaN(d.valueOf()); }
    function dayOf(value) { var d = new Date(value); return valid(d) ? localYmd.format(d) : ''; }
    function nhlDayOf(value) { var d = new Date(value); return valid(d) ? nhlYmd.format(d) : ''; }
    function today() { return localYmd.format(new Date()); }
    function nhlDays(day) {
      // Sample the local day every 30 minutes and collect the New York dates it touches (handles any zone and DST).
      var base = Date.parse(day + 'T00:00:00Z'), out = [];
      for (var t = base - 15 * 3600000; t <= base + 39 * 3600000; t += 1800000) {
        if (localYmd.format(new Date(t)) !== day) continue;
        var n = nhlYmd.format(new Date(t));
        if (out.indexOf(n) < 0) out.push(n);
      }
      return out.sort();
    }
    function shortName(d) {
      if (india) return 'IST';
      try { var p = new Intl.DateTimeFormat('en-IN', {timeZone: tz, timeZoneName: 'short'}).formatToParts(d);
        for (var i = 0; i < p.length; i++) if (p[i].type === 'timeZoneName') return p[i].value; } catch (e) { /* ignore */ }
      return '';
    }
    function time(value) {
      var d = new Date(value); if (!valid(d)) return 'Time unavailable';
      var t = d.toLocaleTimeString('en-IN', {timeZone: tz, hour: 'numeric', minute: '2-digit', hour12: true}).replace(/\s?(AM|PM)$/i, function (m) { return ' ' + m.trim().toLowerCase(); });
      var z = shortName(d);
      return z ? t + ' ' + z : t;
    }
    function date(value, opts) {
      var d = new Date(value); if (!valid(d)) return 'Date unavailable';
      return d.toLocaleDateString('en-IN', Object.assign({timeZone: tz, weekday: 'short', day: 'numeric', month: 'short'}, opts || {}));
    }
    function dateTime(value) { var d = new Date(value); return valid(d) ? date(d) + ' · ' + time(d) : 'Date unavailable'; }
    function dayLabel(day, opts) { return new Date(day + 'T12:00:00Z').toLocaleDateString('en-IN', Object.assign({timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short'}, opts || {})); }
    // Regroup per-game results (stored by NHL date) into the viewer's own dates of puck drop. A game without a
    // saved start time is placed at 7 pm New York on its NHL date (the usual start). Totals never change.
    function regroup(games, fieldOf, blank) {
      var days = {};
      (games || []).forEach(function (g) {
        var day = g.start_time_utc ? dayOf(g.start_time_utc) : dayOf(Date.parse(g.date + 'T19:00:00-05:00'));
        if (!day) day = g.date;
        var entry = days[day] || (days[day] = Object.assign({date: day, nhl_dates: []}, blank));
        if (entry.nhl_dates.indexOf(g.date) < 0) entry.nhl_dates.push(g.date);
        var field = fieldOf(g.result);
        if (field && field in entry) entry[field] += 1;
      });
      return Object.keys(days).sort().reverse().map(function (k) {
        var e = days[k], scored = e.success_points + e.failure_points;
        e.scored = scored; e.accuracy = scored ? e.success_points / scored : null; e.nhl_dates.sort();
        return e;
      });
    }
    function niceDay(day, opts) { return /^\d{4}-\d{2}-\d{2}/.test(String(day || '')) ? dayLabel(String(day).slice(0, 10), opts) : String(day || ''); }
    var zoneWords = india ? 'India time' : (tz.split('/').pop().replace(/_/g, ' ') + ' time');
    return {tz: tz, india: india, zoneWords: zoneWords, pickerLabel: 'Your date (' + zoneWords + ')',
      dayOf: dayOf, nhlDayOf: nhlDayOf, today: today, nhlDays: nhlDays, time: time, date: date, dateTime: dateTime, dayLabel: dayLabel, regroup: regroup, niceDay: niceDay};
  })();
  window.IceDates = IceDates;

  /* ---------- Shared helpers for every page (26 Dec) ---------- */
  // The next day (viewer's date) that has NHL games, from the schedule; null when none is found within 10 days.
  var nextGames = {};
  window.IceNextGames = function (day) {
    if (!nextGames[day]) nextGames[day] = (async function () {
      var seen = {};
      for (var n = 1; n <= 10; n++) {
        var next = addDays(day, n), nhl = IceDates.nhlDays(next);
        for (var i = 0; i < nhl.length; i++) {
          if (!seen[nhl[i]]) seen[nhl[i]] = fetch('/api/schedule?date=' + nhl[i], {credentials: 'same-origin'})
            .then(function (r) { return r.ok ? r.json() : {games: []}; });
          var games = (await seen[nhl[i]]).games || [];
          if (games.some(function (g) { return IceDates.dayOf(g.start_time_utc) === next; })) return next;
        }
      }
      return null;
    })().catch(function () { delete nextGames[day]; return null; });
    return nextGames[day];
  };
  // A day without games says so in plain words and names the next game day (Naman, 26 Dec 2026).
  // opts.link(next) gives the address of that day, or nothing when the page already shows those games.
  window.IceNoGames = async function (box, day, opts) {
    opts = opts || {};
    var full = {weekday: 'long', day: 'numeric', month: 'long'}, today = IceDates.today();
    var next = await window.IceNextGames(day);
    if (opts.isCurrent && !opts.isCurrent()) return;
    var card = el('div', 'no-games'), words = el('div', 'no-games-words');
    words.append(el('strong', '', day === today ? 'No games today' : 'No games on ' + IceDates.dayLabel(day, full)));
    if (next) {
      var line = el('span', '', next < today ? 'The next games were on ' : 'The next games are on ');
      line.append(el('b', '', IceDates.dayLabel(next, full))); words.append(line);
    }
    card.append(words);
    var href = next && opts.link ? opts.link(next) : '';
    if (href) { var a = el('a', 'no-games-link', 'See these games →'); a.href = href; card.append(a); }
    box.replaceChildren(card);
  };
  // Search messages appear right under the search box, where the person is looking.
  window.IceSearchNote = function (words) {
    var form = $('#club-search'); if (!form) return;
    var note = $('#club-search-note');
    if (!note) {
      note = el('p', 'club-search-note'); note.id = 'club-search-note'; note.setAttribute('role', 'status');
      form.append(note);
      form.addEventListener('input', function () { note.hidden = true; });
    }
    note.hidden = !words; note.textContent = words || '';
  };
  window.IceCloseMenu = function () { document.body.classList.remove('nav-open'); var b = $('#menu-toggle'); if (b) { b.setAttribute('aria-expanded', 'false'); b.setAttribute('aria-label', 'Open menu'); } };

  // Header boxes (bell, account): opening one closes the other; a click outside or Esc closes them.
  function setupPopovers() {
    var menus = Array.prototype.slice.call(document.querySelectorAll('.notification-menu, .profile-menu'));
    menus.forEach(function (menu) {
      menu.addEventListener('toggle', function () {
        if (!menu.open) return;
        menus.forEach(function (other) { if (other !== menu) other.open = false; });
        if (menu.classList.contains('notification-menu')) fillBell();
      });
    });
    document.addEventListener('click', function (e) { menus.forEach(function (menu) { if (menu.open && !menu.contains(e.target)) menu.open = false; }); });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      menus.forEach(function (menu) { if (menu.open) { menu.open = false; var s = menu.querySelector('summary'); if (s) s.focus(); } });
    });
  }
  // The bell: today's games with their scores, or the next game day.
  function fillBell() {
    var box = $('#match-notifications'); if (!box) return;
    var day = IceDates.today(), nhl = IceDates.nhlDays(day);
    function link(text, href) { var a = el('a', '', text); a.href = href; return a; }
    Promise.all(nhl.map(function (d) { return fetch('/api/schedule?date=' + d, {credentials: 'same-origin'}).then(function (r) { if (!r.ok) throw new Error(); return r.json(); }); })).then(async function (all) {
      var games = [].concat.apply([], all.map(function (p) { return p.games || []; })).filter(function (g) { return IceDates.dayOf(g.start_time_utc) === day; });
      if (games.length) {
        var list = el('ul', 'bell-list');
        games.slice(0, 6).forEach(function (g) {
          var scored = g.home_score != null && g.away_score != null && g.state !== 'FUT' && g.state !== 'PRE';
          list.append(el('li', '', scored ? g.away + ' ' + g.away_score + ' – ' + g.home_score + ' ' + g.home : g.away + ' vs ' + g.home + ' · ' + IceDates.time(g.start_time_utc)));
        });
        box.replaceChildren(el('p', '', 'Today: ' + games.length + (games.length === 1 ? ' game' : ' games')), list, link('Open Live scores →', '/live'));
        return;
      }
      var next = await window.IceNextGames(day);
      box.replaceChildren(el('p', '', 'No games today.' + (next ? ' Next games: ' + IceDates.dayLabel(next) + '.' : '')), link(next ? 'See the schedule →' : 'Open Live scores →', next ? '/schedule?day=' + next : '/live'));
    }).catch(function () { box.replaceChildren(el('p', '', 'Scores could not be loaded just now.'), link('Open Live scores →', '/live')); });
  }
  // Phones and small tablets: search, account and sign out live inside the menu, because the header has no room.
  function setupPhoneMenu() {
    var sidebar = $('#sidebar'), search = $('#club-search'), actions = $('.header-actions');
    if (!sidebar || !window.matchMedia) return;
    var account = el('div', 'sidebar-account'), settings = el('a', '', 'Account settings'), out = el('button', '', 'Sign out');
    settings.href = '/account'; out.type = 'button';
    out.addEventListener('click', function () { var b = $('#signout'); if (b) b.click(); });
    account.append(el('p', 'nav-group', 'Account'), settings, out);
    var nav = $('#site-nav'); if (nav) nav.after(account);
    if (!search || !actions) return;
    var small = window.matchMedia('(max-width: 900px)');
    function place() { if (small.matches) { if (nav) nav.before(search); } else actions.prepend(search); }
    place();
    if (small.addEventListener) small.addEventListener('change', place);
  }

  /* ---------- Phone menu ---------- */
  function setupMenu() {
    var button = $('#menu-toggle'), sidebar = $('#sidebar');
    if (!button || !sidebar) return;
    var backdrop = document.createElement('div');
    backdrop.className = 'nav-backdrop';
    backdrop.setAttribute('aria-hidden', 'true');
    document.body.appendChild(backdrop);
    function set(open) {
      document.body.classList.toggle('nav-open', open);
      button.setAttribute('aria-expanded', String(open));
      button.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
      if (open) { var first = sidebar.querySelector('a'); if (first) first.focus(); }
    }
    button.addEventListener('click', function () { set(!document.body.classList.contains('nav-open')); });
    backdrop.addEventListener('click', function () { set(false); button.focus(); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && document.body.classList.contains('nav-open')) { set(false); button.focus(); } });
    sidebar.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('a')) set(false); });
  }

  /* ---------- Date card: Season + Pick a date + week strip (one shared component, Dec 2026) ---------- */
  // Every manual date / season picker uses this card. Dates are the viewer's own date (India time for India);
  // the page's own input stays the source of truth, so its existing listeners and India-date logic are unchanged.
  function todayLocal() { try { return IceDates.today(); } catch (e) { return new Date().toISOString().slice(0, 10); } }
  function addDays(day, n) { var d = new Date(day + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
  function seasonOf(day) { return Number(day.slice(0, 4)) - (Number(day.slice(5, 7)) < 7 ? 1 : 0); }
  function seasonLabel(y) { return y + '–' + String(y + 1).slice(2); }
  function el(tag, cls, txt) { var n = document.createElement(tag); if (cls) n.className = cls; if (txt != null) n.textContent = txt; return n; }
  var cardCount = 0;
  // opts: {seasons:[{value,label,start,end}], season: value, onSeason(value), choose(input)}
  function dateCard(input, opts) {
    opts = opts || {};
    var id = 'ie-dc-' + (++cardCount);
    var card = el('div', 'ie-date-card');
    card.setAttribute('role', 'group');
    card.setAttribute('aria-label', 'Choose a date (' + IceDates.zoneWords + ')');
    var fields = el('div', 'ie-dc-fields');
    var seasonField = el('label', 'ie-dc-field'), seasonSel = el('select', 'ie-dc-season');
    seasonSel.id = id + '-season';
    seasonField.append(el('span', 'ie-dc-label', 'Season'), el('span', 'ie-dc-control ie-dc-select'));
    seasonField.lastChild.append(seasonSel);
    var dateField = el('label', 'ie-dc-field'), dateWrap = el('span', 'ie-dc-control ie-dc-date');
    dateField.append(el('span', 'ie-dc-label', 'Pick a date'), dateWrap);
    var oldLabel = input.closest('label');
    if (oldLabel && oldLabel.contains(input)) oldLabel.replaceWith(card); else if (input.parentNode) input.replaceWith(card);
    if (!input.getAttribute('aria-label')) input.setAttribute('aria-label', 'Pick a date');
    dateWrap.append(input);
    fields.append(seasonField, dateField);
    var head = el('div', 'ie-dc-head'), month = el('strong', 'ie-dc-month'), side = el('div', 'ie-dc-side');
    var prev = el('button', 'ie-dc-arrow', '‹'), next = el('button', 'ie-dc-arrow', '›');
    prev.type = next.type = 'button';
    prev.setAttribute('aria-label', 'Previous week'); next.setAttribute('aria-label', 'Next week');
    side.append(el('span', 'ie-dc-zone', IceDates.india ? 'India time (IST)' : IceDates.zoneWords), prev, next);
    head.append(month, side);
    var strip = el('div', 'ie-dc-strip');
    strip.setAttribute('role', 'group');
    strip.setAttribute('aria-label', 'Pick a day (' + IceDates.zoneWords + ')');
    card.append(fields, el('hr', 'ie-dc-divider'), head, strip);

    var weekStart = '', shown = '';
    function seasons() {
      if (opts.seasons) return opts.seasons;
      var today = todayLocal(), lo = seasonOf(input.min || '2025-07-01'), hi = seasonOf(input.max || today), out = [];
      if (input.value) { lo = Math.min(lo, seasonOf(input.value)); hi = Math.max(hi, seasonOf(input.value)); }
      for (var y = hi; y >= lo; y--) out.push({value: y, label: seasonLabel(y), start: y + '-07-01', end: (y + 1) + '-06-30'});
      return out;
    }
    function currentSeason(list) {
      if (opts.seasons) return opts.season != null ? opts.season : list[0] && list[0].value;
      return seasonOf(input.value || todayLocal());
    }
    function inRange(day) { return !((input.min && day < input.min) || (input.max && day > input.max)); }
    function pick(day) {
      if (!inRange(day) || input.value === day) { render(true); return; }
      input.value = day;
      render(true);
      (opts.choose || function (i) { i.dispatchEvent(new Event('change', {bubbles: true})); })(input);
    }
    function render(force) {
      var value = input.value || todayLocal(), today = todayLocal(), list = seasons();
      var start = addDays(value, -new Date(value + 'T12:00:00Z').getUTCDay());
      var key = value + '|' + input.min + '|' + input.max + '|' + today + '|' + list.length + '|' + currentSeason(list);
      if (!force && key === shown) return;
      if (key !== shown) weekStart = start;
      shown = key;
      var sv = String(currentSeason(list));
      if (seasonSel.options.length !== list.length || seasonSel.dataset.key !== list.map(function (s) { return s.value; }).join()) {
        seasonSel.replaceChildren.apply(seasonSel, list.map(function (s) { var o = el('option', '', s.label); o.value = String(s.value); return o; }));
        seasonSel.dataset.key = list.map(function (s) { return s.value; }).join();
      }
      seasonSel.value = sv;
      seasonSel.disabled = list.length < 2;
      var mid = new Date(addDays(weekStart, 3) + 'T12:00:00Z');
      month.textContent = mid.toLocaleDateString('en-IN', {month: 'long', year: 'numeric', timeZone: 'UTC'});
      prev.disabled = Boolean(input.min) && addDays(weekStart, -1) < input.min;
      next.disabled = Boolean(input.max) && addDays(weekStart, 7) > input.max;
      strip.replaceChildren();
      for (var i = 0; i < 7; i++) {
        var day = addDays(weekStart, i), date = new Date(day + 'T12:00:00Z');
        var b = el('button', 'ie-dc-day');
        b.type = 'button';
        b.append(el('small', '', date.toLocaleDateString('en-IN', {weekday: 'short', timeZone: 'UTC'})), el('strong', '', String(date.getUTCDate())));
        b.setAttribute('aria-label', date.toLocaleDateString('en-IN', {weekday: 'long', month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC'}) + (day === today ? ' (today)' : ''));
        b.setAttribute('aria-pressed', String(day === input.value));
        if (day === today) b.classList.add('is-today');
        if (!inRange(day)) b.disabled = true;
        b.dataset.day = day;
        strip.append(b);
      }
    }
    strip.addEventListener('click', function (e) { var b = e.target.closest('button'); if (b && !b.disabled) pick(b.dataset.day); });
    prev.addEventListener('click', function () { weekStart = addDays(weekStart, -7); render(true); });
    next.addEventListener('click', function () { weekStart = addDays(weekStart, 7); render(true); });
    input.addEventListener('change', function () { render(); });
    seasonSel.addEventListener('change', function () {
      var list = seasons(), s = list.filter(function (x) { return String(x.value) === seasonSel.value; })[0];
      if (!s) return;
      var cur = input.value || todayLocal(), today = todayLocal();
      if (opts.onSeason) { opts.season = s.value; opts.onSeason(s.value); }
      // Same month and day inside the chosen season, kept within what the page allows.
      var target = seasonOf(today) === Number(String(s.value).slice(0, 4)) && !opts.seasons ? today
        : (Number(cur.slice(5, 7)) >= 7 ? String(s.start).slice(0, 4) : String(s.end).slice(0, 4)) + cur.slice(4);
      var lo = s.start, hi = s.end;
      if (input.min && input.min > lo) lo = input.min;
      if (input.max && input.max < hi) hi = input.max;
      if (target < lo) target = lo; if (target > hi) target = hi;
      if (lo > hi) { render(true); return; }
      if (input.value === target) { render(true); return; }
      input.value = target;
      render(true);
      (opts.choose || function (i) { i.dispatchEvent(new Event('change', {bubbles: true})); })(input);
    });
    render(true);
    setInterval(render, 600);  // follows value/min/max changes made by page scripts (midnight rollover, URL day)
    return {card: card, render: render, setSeasons: function (list, value) { opts.seasons = list; opts.season = value; render(true); }};
  }
  window.IceDateCard = dateCard;
  function setupStrips() {
    var schedule = $('#schedule-date');
    if (schedule) dateCard(schedule, {choose: function () { var f = $('#schedule-form'); if (f && f.requestSubmit) f.requestSubmit(); }});
    ['#live-date', '#goal-date', '#fixed-date', '#game-date'].forEach(function (sel) {
      var input = $(sel);
      if (input && input.type === 'date') dateCard(input);
    });
  }
  /* ---------- Count-up numbers ---------- */
  var COUNT = '.daily-score strong, .chart-number, .history-stats strong, .archive-summary strong, .perf-strip strong, .ie-strip strong, #winner-probability, .model-stats strong, .goal-count-strip strong';
  var seen = {};
  function ease(t) { return 1 - Math.pow(1 - t, 3); }
  function countUp(el) {
    var node = el.firstChild;
    if (!node || node.nodeType !== 3) return;
    var text = node.data;
    if (el.__ieFinal === text) return;
    // Root cause of the audit's wrong numbers: any page change (the clock ticks every second) re-scans, and the
    // scan used to read the animation's own half-way value as a new target, so the number froze part-way.
    if (el.__ieAnimating && node === el.__ieNode) return;
    el.__ieFinal = text;
    // Audit 21 Dec: numbers were caught mid-animation (36 settled picks next to 130 correct; 1.39% for 3 of 20).
    // Animate a number only once per page view, never in a hidden tab, and always snap to the true value.
    var key = (el.id || el.className || el.tagName) + '|' + text;
    if (reduce || document.hidden || seen[key]) return;
    seen[key] = true;
    var m = text.match(/-?[\d,]*\.?\d+/);
    if (!m) return;
    var raw = m[0], target = parseFloat(raw.replace(/,/g, ''));
    if (!isFinite(target) || target === 0) return;
    var dec = (raw.split('.')[1] || '').length, comma = raw.indexOf(',') >= 0;
    var pre = text.slice(0, m.index), post = text.slice(m.index + raw.length);
    function fmt(v) { var s = v.toFixed(dec); if (comma) { var p = s.split('.'); p[0] = p[0].replace(/\B(?=(\d{3})+(?!\d))/g, ','); s = p.join('.'); } return pre + s + post; }
    var dur = 900 + Math.min(600, Math.abs(target) * 2), t0 = null;
    function step(ts) {
      if (node.parentNode !== el || el.__ieFinal !== text) return; // the app replaced it: stop
      if (t0 === null) t0 = ts;
      var u = Math.min(1, (ts - t0) / dur);
      node.data = u < 1 ? fmt(target * ease(u)) : text;
      if (u < 1) requestAnimationFrame(step); else if (el.__ieNode === node) el.__ieAnimating = false;
    }
    el.__ieAnimating = true; el.__ieNode = node;
    node.data = fmt(0);
    requestAnimationFrame(step);
    setTimeout(function () { if (el.__ieNode === node) el.__ieAnimating = false; if (node.parentNode === el && el.__ieFinal === text) node.data = text; }, dur + 150);
  }
  function scanCounts() { var els = document.querySelectorAll(COUNT); for (var i = 0; i < els.length; i++) countUp(els[i]); }

  /* ---------- Tooltips (chart points, form pills, info marks) ---------- */
  function setupTips() {
    var tip = document.createElement('div');
    tip.className = 'ie-tipbox';
    tip.setAttribute('role', 'tooltip');
    tip.id = 'ie-tip';
    document.body.appendChild(tip);
    var current = null;
    function textFor(el) {
      if (el.dataset.tip) return el.dataset.tip;
      var t = el.querySelector && el.querySelector(':scope > title');
      return t ? t.textContent : '';
    }
    function show(el) {
      var text = textFor(el); if (!text) return;
      current = el; tip.textContent = text;
      var r = el.getBoundingClientRect();
      tip.style.left = '0px'; tip.style.top = '0px'; tip.classList.add('show');
      var w = tip.offsetWidth, h = tip.offsetHeight;
      var left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2 + window.scrollX));
      var top = r.top + window.scrollY - h - 10;
      if (top < window.scrollY + 4) top = r.bottom + window.scrollY + 10;
      tip.style.left = left + 'px'; tip.style.top = top + 'px';
    }
    function hide() { current = null; tip.classList.remove('show'); }
    function target(e) { return e.target.closest && e.target.closest('main [data-tip], main svg [title], main svg circle, main svg rect, main svg line'); }
    document.addEventListener('mouseover', function (e) { var el = target(e); if (el && el !== current) show(el); else if (!el && current) hide(); });
    document.addEventListener('focusin', function (e) { var el = target(e); if (el) show(el); });
    document.addEventListener('focusout', hide);
    window.addEventListener('scroll', hide, {passive: true});
    // Form pills: turn the native title into the styled tooltip.
    new MutationObserver(function () {
      var pills = document.querySelectorAll('.form-chart span[title]');
      for (var i = 0; i < pills.length; i++) { pills[i].dataset.tip = pills[i].title; pills[i].removeAttribute('title'); pills[i].tabIndex = 0; }
    }).observe(document.documentElement, {childList: true, subtree: true});
  }

  /* ---------- Account name in the header (instead of a generic label) ---------- */
  function setupProfile() {
    var name = $('#profile-name');
    if (!name || !window.fetch) return;
    fetch('/api/account', {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (me) {
      if (!me || !me.email) return;
      var email = String(me.email), local = email.split('@')[0];
      name.textContent = local.length > 18 ? local.slice(0, 17) + '…' : local;
      name.title = email;
      var full = $('#profile-email'); if (full) full.textContent = email;
      var avatar = $('#profile-avatar'); if (avatar) avatar.textContent = local.slice(0, 2).toUpperCase();
      var verify = $('#profile-verify'); if (verify) verify.hidden = Boolean(me.email_verified) || me.verification_available === false;
      document.dispatchEvent(new CustomEvent('iceedge:account', {detail: me}));
    }).catch(function () { /* keep the generic label */ });
  }

  function ready() {
    var button = $('#theme-toggle');
    apply(root.getAttribute('data-theme'));
    if (button) button.addEventListener('click', function () {
      var next = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      try { localStorage.setItem(KEY, next); } catch (e) { /* private mode: still switch for this page */ }
      apply(next);
    });
    var kicker = $('#page-kicker'), season = seasonOf(todayLocal());
    if (kicker) kicker.textContent = 'NHL · ' + seasonLabel(season) + ' season';
    setupPhoneMenu();
    setupMenu();
    setupPopovers();
    setupProfile();
    setupStrips();
    setupTips();
    scanCounts();
    var pending = false;
    new MutationObserver(function () {
      if (pending) return; pending = true;
      requestAnimationFrame(function () { pending = false; scanCounts(); });
    }).observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ready); else ready();
})();
