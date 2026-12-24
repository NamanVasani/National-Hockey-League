'use strict';
// IceEdge "take the shot" sign-in scene.
// Art: arena-realistic.png and arena-player.png are IceEdge's own generated images
// (see arena-player.prompt.txt); plain navy kit, no league or team marks.
// PLAYER_FRAMES comes from motion.js (loaded first).
(function () {
  const canvas = document.getElementById('shot-canvas');
  const card = document.getElementById('auth-card');
  const opener = document.getElementById('shot-open');
  if (!canvas || !card) return;
  const ctx = canvas.getContext('2d');
  const FRAMES = typeof PLAYER_FRAMES !== 'undefined' ? PLAYER_FRAMES : null;
  const photo = new Image(); photo.src = '/arena-realistic.png';
  const athlete = new Image(); athlete.src = '/arena-player.png';
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');

  // Shot timeline in milliseconds after the click.
  const T = {release: 190, follow: 420, stop: 880, open: 980, fade: 1350, glide: 1700};
  const CLOSE_MS = 400;
  const clamp = n => Math.max(0, Math.min(1, n));
  const easeOut = n => 1 - Math.pow(1 - clamp(n), 3);

  let state = 'idle', t0 = 0, w = 0, h = 0, dpr = 1, frame = null, viaKeyboard = false;
  let stopPoint = {x: 0, y: 0}, startPoint = {x: 0, y: 0};
  const spray = [];

  function layout() {
    const narrow = w < 900;
    const s = narrow ? Math.min(h / 900, w / 560) * 1.05 : Math.min(h / 900, w / 1440) * 1.32;
    const foot = narrow ? {x: w * .26, y: h * .9} : {x: w * .2, y: h * .88};
    return {s, foot};
  }
  function bladePoint(L) {
    const f = FRAMES ? FRAMES[2] : {anchor: [150, 470], blade: [320, 452]};
    return {x: L.foot.x + (f.blade[0] - f.anchor[0]) * L.s, y: L.foot.y + (f.blade[1] - f.anchor[1]) * L.s};
  }
  // The puck stops where the card's centre will be; the card grows out of that point.
  function placeCard() {
    const ch = card.offsetHeight;
    card.style.top = Math.max(16, (h - ch) / 2) + 'px';
    const r = {left: card.offsetLeft, top: card.offsetTop, width: card.offsetWidth, height: card.offsetHeight};
    const visibleH = Math.min(r.height, h - r.top);
    stopPoint = {x: r.left + r.width / 2, y: r.top + Math.min(visibleH, h) / 2};
    card.style.setProperty('--ox', (stopPoint.x - r.left) + 'px');
    card.style.setProperty('--oy', (stopPoint.y - r.top) + 'px');
  }
  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = window.innerWidth; h = window.innerHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    placeCard();
    startPoint = bladePoint(layout());
    draw(performance.now());
  }

  function drawBackground() {
    ctx.fillStyle = '#07121d'; ctx.fillRect(0, 0, w, h);
    if (photo.complete && photo.naturalWidth) {
      const c = Math.max(w / photo.naturalWidth, h / photo.naturalHeight);
      const pw = photo.naturalWidth * c, ph = photo.naturalHeight * c;
      // Keep the goal (right side of the photo) in view on wide screens, centre on phones.
      const px = w < 900 ? (w - pw) * .62 : (w - pw) / 2;
      ctx.drawImage(photo, px, (h - ph) / 2, pw, ph);
    }
    const shade = ctx.createLinearGradient(0, 0, w, 0);
    shade.addColorStop(0, 'rgba(3,10,18,.45)'); shade.addColorStop(.55, 'rgba(3,10,18,.08)'); shade.addColorStop(1, 'rgba(3,10,18,.35)');
    ctx.fillStyle = shade; ctx.fillRect(0, 0, w, h);
  }
  function drawPlayer(L, pose, bob) {
    if (!FRAMES || !(athlete.complete && athlete.naturalWidth)) return;
    const f = FRAMES[pose], [sx, sy, sw, sh] = f.rect;
    ctx.save(); ctx.globalAlpha = .3; ctx.beginPath();
    ctx.ellipse(L.foot.x, L.foot.y + 6 * L.s, 120 * L.s, 13 * L.s, 0, 0, Math.PI * 2); ctx.fillStyle = '#04090f'; ctx.fill(); ctx.restore();
    ctx.save(); ctx.translate(L.foot.x, L.foot.y + bob); ctx.scale(L.s, L.s); ctx.translate(-f.anchor[0], -f.anchor[1]);
    if (f.clip) { ctx.beginPath(); f.clip.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.closePath(); ctx.clip(); }
    ctx.drawImage(athlete, sx, sy, sw, sh, 0, 0, sw, sh); ctx.restore();
  }
  function puckAt(p) {
    // A gentle rising arc from the blade to the stop point.
    const lift = Math.min(160, Math.abs(stopPoint.x - startPoint.x) * .18);
    const cx = (startPoint.x + stopPoint.x) / 2, cy = Math.min(startPoint.y, stopPoint.y) + (startPoint.y - stopPoint.y) * .15 - lift * .2;
    const a = (1 - p) * (1 - p), b = 2 * (1 - p) * p, c = p * p;
    return {x: a * startPoint.x + b * cx + c * stopPoint.x, y: a * startPoint.y + b * cy + c * stopPoint.y};
  }
  function drawPuck(x, y, r, alpha) {
    ctx.save(); ctx.globalAlpha = alpha; ctx.translate(x, y); ctx.rotate(-.12);
    ctx.shadowColor = 'rgba(0,0,0,.7)'; ctx.shadowBlur = r * .8; ctx.shadowOffsetY = r * .25;
    ctx.beginPath(); ctx.ellipse(0, r * .18, r, r * .42, 0, 0, Math.PI * 2); ctx.fillStyle = '#050709'; ctx.fill();
    ctx.shadowColor = 'transparent';
    ctx.beginPath(); ctx.ellipse(0, 0, r, r * .42, 0, 0, Math.PI * 2); ctx.fillStyle = '#1b2026'; ctx.fill();
    ctx.lineWidth = Math.max(1, r * .06); ctx.strokeStyle = 'rgba(160,210,240,.45)'; ctx.stroke();
    ctx.restore();
  }
  function drawStreak(p, alpha, r) {
    const steps = 22, from = Math.max(0, p - .45);
    for (let i = 0; i < steps; i++) {
      const q = from + (p - from) * (i / steps), pt = puckAt(q), k = i / steps;
      ctx.save(); ctx.globalAlpha = alpha * k * .55; ctx.beginPath();
      ctx.arc(pt.x, pt.y, r * (.25 + .7 * k), 0, Math.PI * 2);
      ctx.fillStyle = '#bfe9ff'; ctx.shadowColor = '#5fc4ff'; ctx.shadowBlur = 18; ctx.fill(); ctx.restore();
    }
  }
  function drawGlow(x, y, radius, alpha) {
    if (alpha <= 0) return;
    const g = ctx.createRadialGradient(x, y, 0, x, y, radius);
    g.addColorStop(0, `rgba(190,235,255,${.75 * alpha})`); g.addColorStop(.4, `rgba(90,190,255,${.35 * alpha})`); g.addColorStop(1, 'rgba(90,190,255,0)');
    ctx.fillStyle = g; ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
  }

  function draw(now) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawBackground();
    const L = layout(), el = now - t0, pr = 14 * L.s;
    let pose = 2, bob = reduce.matches ? 0 : Math.sin(now / 520) * 2 * L.s;
    if (state === 'shooting' || state === 'open' || state === 'closing') {
      bob = 0;
      pose = state === 'open' && el > T.glide ? 5 : el < T.release ? 2 : el < T.follow ? 3 : 4;
      if (state === 'closing') pose = 5;
    }
    if (state === 'direct') { pose = 5; bob = 0; }
    drawPlayer(L, pose, bob);
    // Ice spray at release.
    for (const d of spray) {
      const age = (now - d.born) / 600; if (age > 1) continue;
      ctx.save(); ctx.globalAlpha = (1 - age) * .9; ctx.fillStyle = '#eaf7ff';
      ctx.beginPath(); ctx.arc(d.x + d.vx * age, d.y + d.vy * age + 40 * age * age, d.r, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    }
    if (state === 'idle') drawPuck(startPoint.x, startPoint.y + bob * .2, pr, 1);
    else if (state === 'shooting' || state === 'open') {
      if (el < T.release) {
        const pull = easeOut(el / T.release) * 10 * L.s;
        drawPuck(startPoint.x - pull, startPoint.y, pr, 1);
      } else {
        const p = easeOut((el - T.release) / (T.stop - T.release));
        const pt = puckAt(p), r = pr * (1 + .9 * p);
        const fade = 1 - clamp((el - T.stop) / (T.fade - T.stop));
        if (p < 1) drawStreak(p, 1, r);
        drawGlow(stopPoint.x, stopPoint.y, 90 * L.s + 60, clamp((el - T.stop + 120) / 120) * fade);
        if (fade > 0) drawPuck(pt.x, pt.y, r, fade);
      }
    } else if (state === 'closing') {
      const k = clamp(el / CLOSE_MS);
      drawGlow(stopPoint.x, stopPoint.y, 80 * L.s + 50, (1 - k) * .8);
      drawPuck(stopPoint.x, stopPoint.y, pr * 1.9, k < .5 ? k * 2 : 2 - k * 2);
    }
  }
  function loop(now) {
    frame = null;
    if (document.hidden) return;
    const el = now - t0;
    if (state === 'shooting' && el >= T.open) openCard();
    if (state === 'closing' && el >= CLOSE_MS) { state = 'idle'; card.classList.remove('is-closing'); }
    draw(now);
    const busy = state === 'shooting' || state === 'closing' || (state === 'open' && el < T.glide + 50) || (state === 'idle' && !reduce.matches);
    if (busy) frame = requestAnimationFrame(loop);
  }
  function kick() { if (frame === null && !document.hidden) frame = requestAnimationFrame(loop); }

  function openCard(direct) {
    if (direct) { state = 'direct'; }
    else state = 'open';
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
    state = 'shooting'; t0 = performance.now();
    for (let i = 0; i < 14; i++) spray.push({born: t0 + T.release, x: startPoint.x, y: startPoint.y,
      vx: (Math.random() - .3) * 90, vy: -Math.random() * 60, r: 1 + Math.random() * 2});
    if (spray.length > 60) spray.splice(0, spray.length - 60);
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
    if (state === 'idle') { viaKeyboard = false; shoot(); }
    else if (state === 'open' || state === 'direct') closeCard();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') { if (state === 'open' || state === 'direct') closeCard(); return; }
    if ((event.key === 'Enter' || event.key === ' ') && state === 'idle' && (event.target === document.body || event.target === document.documentElement)) {
      event.preventDefault(); viaKeyboard = true; shoot();
    }
  });
  photo.addEventListener('load', () => draw(performance.now()));
  athlete.addEventListener('load', () => draw(performance.now()));
  window.addEventListener('resize', resize);
  document.addEventListener('visibilitychange', kick);
  reduce.addEventListener('change', kick);

  resize();
  // Links that carry a message or a task (errors, verify return, sign-up) open the card straight away.
  const q = new URLSearchParams(window.location.search);
  const direct = ['error', 'next', 'verify', 'mode', 'signup', 'message'].some(k => q.has(k)) || /\/signup\/?$/.test(window.location.pathname);
  if (direct) openCard(true);
  kick();
})();
