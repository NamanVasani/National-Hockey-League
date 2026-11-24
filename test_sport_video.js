'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/sport-video.js', 'utf8');

function boot(reduced = false, reject = false) {
  const events = {}, documentEvents = {}, button = {attributes: {}, setAttribute(k, v) { this.attributes[k] = v; },
    addEventListener(_, fn) { this.click = fn; }};
  const video = {paused: true, plays: 0, addEventListener(k, fn) { events[k] = fn; },
    play() {
      this.plays++;
      if (reject) return Promise.reject(new Error('Autoplay refused'));
      this.paused = false; events.play?.(); return Promise.resolve();
    },
    pause() { if (!this.paused) { this.paused = true; events.pause?.(); } }};
  const preference = {matches: reduced, addEventListener(_, fn) { this.change = fn; }};
  const document = {hidden: false, querySelector: s => s === '#sport-film' ? video : button,
    addEventListener(k, fn) { documentEvents[k] = fn; }};
  let intersection;
  vm.runInNewContext(source, {document, matchMedia: () => preference,
    IntersectionObserver: class { constructor(fn) { intersection = fn; } observe() {} }});
  return {video, button, preference, document, events, documentEvents,
    visibility(value) { document.hidden = value; documentEvents.visibilitychange(); },
    intersection(value) { intersection([{isIntersecting: value}]); }};
}

(async () => {
  const normal = boot();
  assert.equal(normal.video.paused, false);
  normal.visibility(true); assert.equal(normal.video.paused, true);
  normal.visibility(false); assert.equal(normal.video.paused, false);
  normal.intersection(false); assert.equal(normal.video.paused, true);
  normal.intersection(true); assert.equal(normal.video.paused, false);
  normal.button.click(); assert.equal(normal.video.paused, true);
  normal.visibility(true); normal.visibility(false); assert.equal(normal.video.paused, true);
  normal.button.click(); assert.equal(normal.video.paused, false);
  normal.video.pause(); normal.visibility(true); normal.visibility(false);
  assert.equal(normal.video.paused, true, 'Native pause must survive backgrounding');
  const reduced = boot(true);
  assert.equal(reduced.video.plays, 0);
  reduced.button.click(); assert.equal(reduced.video.paused, false);
  reduced.preference.matches = true; reduced.preference.change(); assert.equal(reduced.video.paused, true);
  const denied = boot(false, true); await Promise.resolve();
  assert.equal(denied.button.textContent, 'Play animation');
  denied.events.error(); assert.equal(denied.button.disabled, true);
  vm.runInNewContext(source, {document: {querySelector: () => null}});
  console.log('Sports films: reduced motion, native/menu controls, visibility, offscreen pause and media failures OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
