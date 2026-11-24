'use strict';

(() => {
  const video = document.querySelector('#sport-film');
  if (!video) return;
  const toggle = document.querySelector('#motion-toggle');
  const preference = matchMedia('(prefers-reduced-motion: reduce)');
  let requested = !preference.matches, inView = true;

  function label() {
    if (!toggle) return;
    toggle.textContent = video.paused ? 'Play animation' : 'Pause animation';
    toggle.setAttribute('aria-pressed', String(video.paused));
  }
  function sync() {
    if (!requested || document.hidden || !inView) video.pause();
    else video.play().catch(() => {
      if (!document.hidden && inView) requested = false;
      label();
    });
    label();
  }
  toggle?.addEventListener('click', () => { requested = video.paused; sync(); });
  video.addEventListener('play', () => { requested = true; label(); });
  video.addEventListener('pause', () => {
    if (!document.hidden && inView) requested = false;
    label();
  });
  video.addEventListener('error', () => {
    requested = false;
    if (toggle) { toggle.textContent = 'Animation unavailable'; toggle.disabled = true; }
  });
  document.addEventListener('visibilitychange', sync);
  preference.addEventListener('change', () => { requested = !preference.matches; sync(); });
  if (typeof IntersectionObserver !== 'undefined') {
    new IntersectionObserver(entries => {
      inView = entries[0].isIntersecting;
      sync();
    }).observe(video);
  }
  sync();
})();
