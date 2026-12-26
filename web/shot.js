'use strict';
// IceEdge "take the shot" sign-in scene.
// Art: shot-arena.jpg (centre-ice arena with the player, all league/team marks removed)
// and shot-stick.png (the lower stick, cut out so it can swing). The puck, streak,
// spray and glow are drawn here. Image coordinates below are in shot-arena.jpg pixels.
(function () {
  const canvas = document.getElementById('shot-canvas');
  const card = document.getElementById('auth-card');
  const opener = document.getElementById('shot-open');
  if (!canvas || !card) return;
  const ctx = canvas.getContext('2d');
  const IW = 2688, IH = 1512;
  const arena = new Image(); arena.src = '/shot-arena.jpg';
  const stick = new Image(); stick.src = '/shot-stick.png';
  const STICK = {x: 770, y: 975, pivot: [800, 985]};   // sprite top-left + hands-side pivot
  const PUCK = {x: 1212, y: 1240, r: 24};                // puck resting at the blade
  const CARD_LEFT = 1784;                                // where the owner's picture puts the card
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');

  // Shot timeline (ms after the click).
  const T = {windup: 230, release: 300, stop: 820, open: 860, fade: 1250, settle: 1500};
  const CLOSE_MS = 650;
  const clamp = n => Math.max(0, Math.min(1, n));
  const easeOut = n => 1 - Math.pow(1 - clamp(n), 3);
  const easeInOut = n => { n = clamp(n); return n < .5 ? 4 * n * n * n : 1 - Math.pow(-2 * n + 2, 3) / 2; };

  let state = 'idle', t0 = 0, w = 0, h = 0, dpr = 1, frame = null, viaKeyboard = false, released = false;
  let view = {s: 1, ox: 0, oy: 0}, start = {x: 0, y: 0}, stop = {x: 0, y: 0};
  let spray = [];

  const narrow = () => w < 900;
  const toScreen = (x, y) => ({x: view.ox + x * view.s, y: view.oy + y * view.s});

  function fitView() {
    const s = Math.max(w / IW, h / IH);
    let ox = (w - IW * s) / 2;
    // Phones: keep the player's head and the blade in view (the back of the player may crop).
    if (narrow()) ox = Math.min(0, Math.max(w - IW * s, w - 16 - 1290 * s));
    view = {s, ox, oy: (h - IH * s) / 2};
  }
  // The card sits where the picture puts it; the puck stops at its left edge, level with the
  // Remember-me row, and the card grows out of that point.
  function placeCard() {
    const cw = card.offsetWidth, ch = card.offsetHeight;
    card.style.top = Math.max(12, (h - ch) / 2) + 'px';
    if (narrow()) card.style.left = Math.max(12, (w - cw) / 2) + 'px';
    else card.style.left = Math.max(w * .45, Math.min(toScreen(CARD_LEFT, 0).x, w - cw - 28)) + 'px';
    const row = card.querySelector('.auth-row');
    const top = card.offsetTop, left = card.offsetLeft;
    let rowY = row ? top + row.offsetTop + row.offsetHeight / 2 : top + ch / 2;
    rowY = Math.min(rowY, h - 60);
    stop = narrow() ? {x: left + cw * .82, y: rowY} : {x: left + 10, y: rowY};
    card.style.setProperty('--ox', (stop.x - left) + 'px');
    card.style.setProperty('--oy', (stop.y - top) + 'px');
  }
  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = window.innerWidth; h = window.innerHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    fitView();
    start = toScreen(PUCK.x, PUCK.y);
    placeCard();
    draw(performance.now());
  }

  // Stick angle (degrees): small wind-up back, a quick sweep that lifts the blade towards
  // the target, then it eases back down.
  function stickAngle(el) {
    if (state !== 'shooting' && state !== 'open') return 0;
    if (el < T.windup) return 3 * easeOut(el / T.windup);
    if (el < T.release) return 3 - 13 * easeOut((el - T.windup) / (T.release - T.windup));
    if (el < T.settle) return -10 + 10 * easeInOut((el - T.release) / (T.settle - T.release));
    return 0;
  }
  // Puck path: nearly straight, slightly bowed, up and to the right like the picture's streak.
  function puckAt(p) {
    const cx = start.x + (stop.x - start.x) * .45, cy = start.y + (stop.y - start.y) * .62;
    const a = (1 - p) * (1 - p), b = 2 * (1 - p) * p, c = p * p;
    return {x: a * start.x + b * cx + c * stop.x, y: a * start.y + b * cy + c * stop.y};
  }
  const puckRadius = p => PUCK.r * view.s * (1 + 1.5 * p);

  function drawPuck(x, y, r, alpha, tilt) {
    if (alpha <= 0) return;
    ctx.save(); ctx.globalAlpha = alpha; ctx.translate(x, y); ctx.rotate(tilt || 0);
    const t = r * .55; // side thickness
    const side = ctx.createLinearGradient(-r, 0, r, 0);
    side.addColorStop(0, '#07090b'); side.addColorStop(.55, '#232a31'); side.addColorStop(1, '#0a0d10');
    ctx.shadowColor = 'rgba(0,0,0,.45)'; ctx.shadowBlur = r * .6; ctx.shadowOffsetY = r * .25;
    ctx.beginPath(); ctx.ellipse(0, t, r, r * .42, 0, 0, Math.PI); ctx.lineTo(-r, 0); ctx.lineTo(r, 0); ctx.closePath();
    ctx.fillStyle = side; ctx.fill(); ctx.shadowColor = 'transparent';
    ctx.fillRect(-r, 0, r * 2, t);
    ctx.strokeStyle = 'rgba(255,255,255,.08)'; ctx.lineWidth = Math.max(.6, r * .03);
    for (let i = -r + 3; i < r; i += Math.max(2, r * .09)) { ctx.beginPath(); ctx.moveTo(i, t * .25); ctx.lineTo(i, t * .9); ctx.stroke(); }
    const top = ctx.createRadialGradient(-r * .3, -r * .15, r * .1, 0, 0, r);
    top.addColorStop(0, '#3d4650'); top.addColorStop(1, '#14181d');
    ctx.beginPath(); ctx.ellipse(0, 0, r, r * .42, 0, 0, Math.PI * 2); ctx.fillStyle = top; ctx.fill();
    ctx.lineWidth = Math.max(1, r * .05); ctx.strokeStyle = 'rgba(150,215,255,.55)'; ctx.stroke();
    ctx.restore();
  }
  function drawStreak(p, alpha) {
    if (alpha <= 0 || p <= .01) return;
    const from = Math.max(0, p - .85), n = 30, pts = [];
    for (let i = 0; i <= n; i++) { const k = i / n, q = from + (p - from) * k; pts.push({pt: puckAt(q), k, r: puckRadius(q)}); }
    // Unit normal of the path at each point, so the ribbon keeps its width along the curve.
    pts.forEach((o, i) => {
      const a = pts[Math.max(0, i - 1)].pt, b = pts[Math.min(n, i + 1)].pt;
      const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1;
      o.nx = -dy / len; o.ny = dx / len;
    });
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    [[1.25, .16, 26], [.7, .3, 10], [.25, .75, 3]].forEach(([wid, op, blur]) => {
      ctx.beginPath();
      pts.forEach((o, i) => { const r = o.r * wid * Math.pow(o.k, 1.3); const x = o.pt.x + o.nx * r, y = o.pt.y + o.ny * r; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      for (let i = n; i >= 0; i--) { const o = pts[i], r = o.r * wid * Math.pow(o.k, 1.3); ctx.lineTo(o.pt.x - o.nx * r, o.pt.y - o.ny * r); }
      ctx.closePath();
      const a = pts[0].pt, b = pts[n].pt, g = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
      g.addColorStop(0, 'rgba(120,200,255,0)'); g.addColorStop(.6, `rgba(150,215,255,${op * .6 * alpha})`); g.addColorStop(1, `rgba(240,250,255,${op * alpha})`);
      ctx.fillStyle = g; ctx.shadowColor = 'rgba(90,190,255,.9)'; ctx.shadowBlur = blur; ctx.fill();
    });
    ctx.restore();
  }
  function drawGlow(x, y, radius, alpha) {
    if (alpha <= 0) return;
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    const g = ctx.createRadialGradient(x, y, 0, x, y, radius);
    g.addColorStop(0, `rgba(210,240,255,${.8 * alpha})`); g.addColorStop(.35, `rgba(90,190,255,${.4 * alpha})`); g.addColorStop(1, 'rgba(90,190,255,0)');
    ctx.fillStyle = g; ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2); ctx.restore();
  }
  function addSpray(x, y, count, spread, now) {
    for (let i = 0; i < count; i++) spray.push({born: now, x, y, life: 450 + Math.random() * 400,
      vx: (Math.random() * 1.2 - .2) * spread, vy: -(Math.random() * .9 + .1) * spread * .7, r: .8 + Math.random() * 2.2});
  }

  function drawScene(angle) {
    ctx.fillStyle = '#0b1622'; ctx.fillRect(0, 0, w, h);
    if (!(arena.complete && arena.naturalWidth)) return;
    ctx.drawImage(arena, view.ox, view.oy, IW * view.s, IH * view.s);
    if (stick.complete && stick.naturalWidth) {
      const pv = toScreen(STICK.pivot[0], STICK.pivot[1]);
      ctx.save(); ctx.translate(pv.x, pv.y); ctx.rotate(angle * Math.PI / 180);
      ctx.drawImage(stick, (STICK.x - STICK.pivot[0]) * view.s, (STICK.y - STICK.pivot[1]) * view.s, stick.naturalWidth * view.s, stick.naturalHeight * view.s);
      ctx.restore();
    }
  }
  function bladePuck(angle) {
    // The puck rides with the blade during the wind-up.
    const pv = toScreen(STICK.pivot[0], STICK.pivot[1]), a = angle * Math.PI / 180;
    const dx = start.x - pv.x, dy = start.y - pv.y;
    return {x: pv.x + dx * Math.cos(a) - dy * Math.sin(a), y: pv.y + dx * Math.sin(a) + dy * Math.cos(a)};
  }

  function draw(now) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const el = now - t0, angle = stickAngle(el), r0 = PUCK.r * view.s;
    drawScene(angle);
    if (state === 'idle') drawPuck(start.x, start.y, r0, 1, 0);
    else if (state === 'shooting' || state === 'open') {
      if (el < T.release) { const p = bladePuck(Math.max(0, angle)); drawPuck(p.x, p.y, r0, 1, 0); }
      else {
        const p = easeOut((el - T.release) / (T.stop - T.release)), pt = puckAt(p);
        const fade = 1 - clamp((el - T.open) / (T.fade - T.open));
        drawStreak(p, 1 - clamp((el - T.stop) / 380));
        drawGlow(stop.x, stop.y, 70 * view.s + 90, clamp((el - T.stop + 140) / 140) * fade);
        drawPuck(pt.x, pt.y, puckRadius(p), fade, -.18 * p);
      }
    } else if (state === 'closing') {
      const k = clamp(el / CLOSE_MS);
      drawGlow(stop.x, stop.y, 60 * view.s + 70, (1 - k) * .7);
      drawPuck(stop.x, stop.y, puckRadius(1), clamp(1 - k * 2.2), -.18);
      drawPuck(start.x, start.y, r0, clamp(k * 2 - .8), 0);
    }
    for (const d of spray) {
      const age = (now - d.born) / d.life; if (age < 0 || age > 1) continue;
      ctx.save(); ctx.globalAlpha = (1 - age) * .95; ctx.fillStyle = '#f2fbff';
      ctx.beginPath(); ctx.arc(d.x + d.vx * age, d.y + d.vy * age + 60 * age * age, d.r, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    }
  }
  function loop(now) {
    frame = null;
    if (document.hidden) return;
    const el = now - t0;
    if (state === 'shooting' && el >= T.release && !released) { released = true; addSpray(start.x, start.y + 6 * view.s, 26, view.s * 340, now); }
    if (state === 'shooting' && el >= T.open) openCard();
    if (state === 'closing' && el >= CLOSE_MS) { state = 'idle'; card.classList.remove('is-closing'); }
    draw(now);
    const busy = state === 'shooting' || state === 'closing' || (state === 'open' && el < T.settle + 900);
    if (busy) frame = requestAnimationFrame(loop);
  }
  function kick() { if (frame === null && !document.hidden) frame = requestAnimationFrame(loop); }

  function openCard(direct) {
    state = direct ? 'direct' : 'open';
    placeCard();
    card.removeAttribute('inert');
    card.classList.remove('is-closing');
    card.classList.add('is-open');
    document.body.classList.add('card-open');
    if (direct || viaKeyboard) setTimeout(() => { const e = document.getElementById('auth-email'); if (e && viaKeyboard) e.focus({preventScroll: true}); }, direct ? 0 : 450);
  }
  function shoot() {
    if (state !== 'idle') return;
    if (reduce.matches) { t0 = performance.now(); openCard(); draw(t0); return; }
    placeCard();
    state = 'shooting'; t0 = performance.now(); spray = []; released = false;
    kick();
  }
  function closeCard() {
    if (state !== 'open' && state !== 'direct') return;
    card.classList.add('is-closing');
    card.classList.remove('is-open');
    card.setAttribute('inert', '');
    document.body.classList.remove('card-open');
    if (viaKeyboard && opener) opener.focus({preventScroll: true});
    else if (card.contains(document.activeElement)) document.activeElement.blur();
    if (reduce.matches) { state = 'idle'; card.classList.remove('is-closing'); draw(performance.now()); return; }
    state = 'closing'; t0 = performance.now(); kick();
  }

  document.addEventListener('click', event => {
    if (event.target.closest('#auth-card')) return;
    if (event.target === opener) { viaKeyboard = event.detail === 0; shoot(); return; }
    // Once the form is open, a click beside it does nothing, so typed text is never lost (Esc still closes it).
    if (state === 'idle') { viaKeyboard = false; shoot(); }
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') { if (state === 'open' || state === 'direct') closeCard(); return; }
    if ((event.key === 'Enter' || event.key === ' ') && state === 'idle' && (event.target === document.body || event.target === document.documentElement)) {
      event.preventDefault(); viaKeyboard = true; shoot();
    }
  });
  arena.addEventListener('load', () => draw(performance.now()));
  stick.addEventListener('load', () => draw(performance.now()));
  window.addEventListener('resize', resize);
  document.addEventListener('visibilitychange', kick);
  reduce.addEventListener('change', kick);

  resize();
  // Links that carry a message or a task (errors, verify return, sign-up) open the card straight away.
  const q = new URLSearchParams(window.location.search);
  const direct = ['error', 'next', 'verify', 'mode', 'signup', 'message'].some(k => q.has(k)) || /\/signup\/?$/.test(window.location.pathname);
  if (direct) openCard(true);
  // Review 26 Dec: a new visitor saw only the photo. Play the shot once by itself, so the sign-in form appears
  // without a click (reduced motion opens it at once).
  else setTimeout(() => { if (state === 'idle') { viaKeyboard = false; shoot(); } }, 400);
  kick();
})();
