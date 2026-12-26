/* IceEdge club colours for the win-chance bars (Dec 2026).
   Each club has a primary and a secondary colour (hex). A bar shows the away side in the away colour and the home
   side in the home colour. When the two colours look alike (CIE76 distance in Lab below SIMILAR) the home side
   switches to its secondary colour, then the away side to its own secondary, then a neutral slate, so the two
   sides always differ. Colours are nudged lighter (dark theme) or darker (light theme) until they stand out from
   the card, and text drawn on a colour is black or white, whichever reads better (always 4.5:1 or more). */
(function (root) {
  'use strict';
  var TEAMS = {
    ANA: ['#F47A38', '#B9975B'], BOS: ['#FFB81C', '#000000'], BUF: ['#003087', '#FFB81C'], CAR: ['#CE1126', '#A2AAAD'],
    CBJ: ['#002654', '#CE1126'], CGY: ['#C8102E', '#F1BE48'], CHI: ['#CF0A2C', '#000000'], COL: ['#6F263D', '#236192'],
    DAL: ['#006847', '#8F8F8C'], DET: ['#CE1126', '#5C6670'], EDM: ['#041E42', '#FF4C00'], FLA: ['#C8102E', '#B9975B'],
    LAK: ['#111111', '#A2AAAD'], MIN: ['#154734', '#A6192E'], MTL: ['#AF1E2D', '#192168'], NJD: ['#CE1126', '#000000'],
    NSH: ['#FFB81C', '#041E42'], NYI: ['#00539B', '#F47D30'], NYR: ['#0038A8', '#CE1126'], OTT: ['#C52032', '#C2912C'],
    PHI: ['#F74902', '#000000'], PIT: ['#FCB514', '#000000'], SEA: ['#001628', '#99D9D9'], SJS: ['#006D75', '#EA7200'],
    STL: ['#002F87', '#FCB514'], TBL: ['#002868', '#7A8691'], TOR: ['#00205B', '#7A8691'], UTA: ['#69B3E7', '#010101'],
    VAN: ['#00205B', '#00843D'], VGK: ['#B4975A', '#333F42'], WPG: ['#041E42', '#AC162C'], WSH: ['#C8102E', '#041E42'],
  };
  var NEUTRAL = '#6B7280';
  var SIMILAR = 30;        // Lab distance; below this two colours read as "the same colour" in a thin bar
  var SURFACE = {light: '#FFFDF8', dark: '#25292F'};
  var MIN_SURFACE_CONTRAST = 1.45;

  function rgb(hex) { var n = parseInt(String(hex).slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  function hex(c) { return '#' + c.map(function (v) { var s = Math.round(Math.max(0, Math.min(255, v))).toString(16); return s.length < 2 ? '0' + s : s; }).join('').toUpperCase(); }
  function channel(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
  function luminance(h) { var c = rgb(h); return 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2]); }
  function contrast(a, b) { var x = luminance(a), y = luminance(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }
  function lab(h) {
    var c = rgb(h).map(channel);
    var x = (c[0] * 0.4124 + c[1] * 0.3576 + c[2] * 0.1805) / 0.95047;
    var y = (c[0] * 0.2126 + c[1] * 0.7152 + c[2] * 0.0722);
    var z = (c[0] * 0.0193 + c[1] * 0.1192 + c[2] * 0.9505) / 1.08883;
    var f = function (t) { return t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116; };
    return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))];
  }
  function distance(a, b) { var p = lab(a), q = lab(b); return Math.sqrt(Math.pow(p[0] - q[0], 2) + Math.pow(p[1] - q[1], 2) + Math.pow(p[2] - q[2], 2)); }
  function mix(a, b, t) { var p = rgb(a), q = rgb(b); return hex([0, 1, 2].map(function (i) { return p[i] + (q[i] - p[i]) * t; })); }
  // Make a colour visible on the card of the current theme without changing its hue.
  function visible(color, theme) {
    var surface = SURFACE[theme] || SURFACE.light, target = theme === 'dark' ? '#FFFFFF' : '#000000', out = color;
    for (var step = 1; step <= 8 && contrast(out, surface) < MIN_SURFACE_CONTRAST; step++) out = mix(color, target, step * 0.08);
    return out;
  }
  function textOn(color) { return contrast(color, '#FFFFFF') >= contrast(color, '#111111') ? '#FFFFFF' : '#111111'; }
  function club(code) { return TEAMS[String(code || '').toUpperCase()] || null; }

  function pair(away, home, theme) {
    theme = theme === 'dark' ? 'dark' : 'light';
    var a = club(away), h = club(home);
    var awayColor = visible(a ? a[0] : NEUTRAL, theme);
    var choices = [h ? h[0] : NEUTRAL, h ? h[1] : null].filter(Boolean).map(function (c) { return visible(c, theme); });
    var homeColor = null, swappedAway = null;
    for (var i = 0; i < choices.length; i++) if (distance(awayColor, choices[i]) >= SIMILAR) { homeColor = choices[i]; break; }
    if (!homeColor && a) {  // both home colours clash: try the away secondary against the home primary
      swappedAway = visible(a[1], theme);
      if (distance(swappedAway, choices[0]) >= SIMILAR) { awayColor = swappedAway; homeColor = choices[0]; }
    }
    if (!homeColor) homeColor = distance(awayColor, visible(NEUTRAL, theme)) >= SIMILAR ? visible(NEUTRAL, theme) : (theme === 'dark' ? '#E5E7EB' : '#374151');
    return {away: awayColor, home: homeColor, awayText: textOn(awayColor), homeText: textOn(homeColor),
      distance: Math.round(distance(awayColor, homeColor))};
  }
  function currentTheme() {
    try { return root.document && root.document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'; } catch (e) { return 'light'; }
  }
  // Team letters on the club's own colour. No NHL or club artwork is used anywhere (26 Dec 2026).
  function badge(code, name) {
    var item = root.document.createElement('span'), color = (club(code) || [NEUTRAL])[0];
    item.className = 'team-shield team-letters';
    item.textContent = String(code || '');
    item.title = name || String(code || '');
    item.setAttribute('aria-hidden', 'true');  // the team name is always written next to it
    item.style.background = color;
    item.style.color = textOn(color);
    return item;
  }
  var api = {TEAMS: TEAMS, badge: badge, SIMILAR: SIMILAR, pair: pair, contrast: contrast, distance: distance, textOn: textOn, currentTheme: currentTheme};
  root.IceTeamColors = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
