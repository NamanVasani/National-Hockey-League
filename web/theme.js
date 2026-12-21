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

  /* ---------- Week date strip (today highlighted) ---------- */
  // Chips and "today" follow the viewer's own date (India time for India), not the New York game day.
  function etToday() { return input_today(); }
  function input_today() { try { return IceDates.today(); } catch (e) { return new Date().toISOString().slice(0, 10); } }
  function addDays(day, n) { var d = new Date(day + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
  function setupStrip(input, choose) {
    var strip = document.createElement('div');
    strip.className = 'date-strip';
    strip.setAttribute('role', 'group');
    strip.setAttribute('aria-label', 'Pick a day this week (' + IceDates.zoneWords + ')');
    var anchor = input.closest('section, article') && input.closest('section, article').querySelector('.fixture-navigation');
    if (anchor) anchor.after(strip); else (input.closest('label') || input).after(strip);
    var shown = '';
    function render() {
      var value = input.value || etToday();
      var today = etToday(), key = value + '|' + input.min + '|' + input.max + '|' + today;
      if (key === shown) return;
      shown = key;
      var start = addDays(value, -new Date(value + 'T12:00:00Z').getUTCDay());
      strip.replaceChildren();
      for (var i = 0; i < 7; i++) {
        var day = addDays(start, i), date = new Date(day + 'T12:00:00Z');
        var b = document.createElement('button');
        b.type = 'button';
        var small = document.createElement('small');
        small.textContent = date.toLocaleDateString('en-IN', {weekday: 'short', timeZone: 'UTC'});
        b.append(small, document.createTextNode(String(date.getUTCDate())));
        b.setAttribute('aria-label', date.toLocaleDateString('en-IN', {weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC'}) + (day === today ? ' (today)' : ''));
        b.setAttribute('aria-pressed', String(day === value));
        if (day === today) b.classList.add('is-today');
        if ((input.min && day < input.min) || (input.max && day > input.max)) b.disabled = true;
        b.dataset.day = day;
        strip.append(b);
      }
    }
    strip.addEventListener('click', function (e) {
      var b = e.target.closest('button'); if (!b || b.disabled) return;
      input.value = b.dataset.day; choose(input); render();
    });
    render();
    setInterval(render, 600);
  }
  // Plain-words picker labels: these pickers now mean the viewer's own date. Performance too (India dates, 21 Dec).
  function setupPickerLabels() {
    var page = document.body.dataset.page;
    var ids = ['#schedule-date', '#fixed-date', '#goal-date'];
    if (page === 'live' || page === 'predictions' || page === 'performance') ids.push('#live-date');
    ids.forEach(function (sel) {
      var input = $(sel), label = input && input.closest('label'), span = label && label.querySelector('span');
      if (span) span.textContent = IceDates.pickerLabel;
    });
  }
  function setupStrips() {
    setupPickerLabels();
    var schedule = $('#schedule-date');
    if (schedule) setupStrip(schedule, function () { var f = $('#schedule-form'); if (f && f.requestSubmit) f.requestSubmit(); });
    ['#goal-date', '#fixed-date'].forEach(function (sel) {
      var input = $(sel);
      if (input && input.type === 'date') setupStrip(input, function (el) { el.dispatchEvent(new Event('change', {bubbles: true})); });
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

  function ready() {
    var button = $('#theme-toggle');
    apply(root.getAttribute('data-theme'));
    if (button) button.addEventListener('click', function () {
      var next = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      try { localStorage.setItem(KEY, next); } catch (e) { /* private mode: still switch for this page */ }
      apply(next);
    });
    setupMenu();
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
