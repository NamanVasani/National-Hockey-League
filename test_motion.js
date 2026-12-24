'use strict';
const assert=require('node:assert/strict'); const fs=require('node:fs');
for(const file of ['web/index.html']){const html=fs.readFileSync(file,'utf8');assert.match(html,/id="arena-canvas"/);assert.match(html,/src="\/motion.js(?:\?[^"]*)?"/);assert.match(html,/Original animation · not a live match or prediction/);assert.doesNotMatch(html,/<video|iceedge-cinematic\.mp4|scene-beat/);}
// Sign-in page: full-screen shot scene (shot.js) built on the same original art, no text over the rink.
{const html=fs.readFileSync('web/login.html','utf8');assert.match(html,/id="shot-canvas"/);assert.match(html,/src="\/motion.js"[\s\S]*src="\/shot.js/);assert.doesNotMatch(html,/click anywhere|National Hockey League|NHL ID/i);
 const shot=fs.readFileSync('web/shot.js','utf8');assert.match(shot,/prefers-reduced-motion/);assert.match(shot,/visibilitychange/);assert.match(shot,/Escape/);assert.match(shot,/arena-player\.png/);assert.match(shot,/--ox/);}
const js=fs.readFileSync('web/motion.js','utf8');assert.match(js,/prefers-reduced-motion/);assert.match(js,/visibilitychange/);assert.match(js,/motion-toggle.*arena-toggle/);assert.match(js,/arena-realistic\.png/);assert.match(js,/photo\.naturalWidth/);assert.match((fs.readFileSync('app.py','utf8')+fs.readFileSync('web_common.py','utf8')),/arena-realistic\.png/);
assert.match(js,/arena-player\.png/); assert.match((fs.readFileSync('app.py','utf8')+fs.readFileSync('web_common.py','utf8')),/arena-player\.png/);
assert.ok(fs.statSync('web/arena-player.png').size>10000);
const css=fs.readFileSync('web/app.css','utf8');assert.match(css,/\.arena-canvas/);assert.match(css,/\.intro-finished \.scene-intro/);assert.doesNotMatch(css,/\.arena-film|arena-story-one|arena-camera/);assert.match(css,/--header-height:116px/);assert.match(css,/height:calc\(100vh - var\(--header-height\)\); height:calc\(100svh/);
console.log('Canvas story on login/dashboard, controls, reduced-motion and responsive layout: OK');
