'use strict';
(() => {
  const clamp = (v) => Math.max(0, Math.min(1, v));
  const mix = (a, b, v) => a + (b - a) * clamp(v);
  // Fictional choreography only. Never consumes game data or prediction results.
  function sceneAt(seconds) {
    const t = Math.max(0, seconds) % 25;
    const first = {x: 735, y: 645, direction: -1, skate: false, celebrate: false, sad: false, alpha: 1};
    const second = {x: 865, y: 645, direction: 1, skate: false, celebrate: false, sad: false, alpha: 1};
    let puck = null, save = false, outcome = '', phase = 'Two stars. One ice.';
    if (t >= 5 && t < 13.5) {
      first.direction = 1;
      first.x = mix(390, 1040, (t - 5) / 5);
      first.y = mix(690, 635, (t - 5) / 5);
      first.skate = t < 10;
      second.alpha = .18;
      phase = 'McDavid takes the ice';
      if (t < 10) puck = {x: first.x + 130, y: first.y + 3};
      else if (t < 10.8) puck = {x: mix(1170, 1360, (t - 10) / .8), y: mix(638, 564, (t - 10) / .8)};
      else { first.celebrate = true; outcome = 'GOAL'; phase = 'A finish worth celebrating'; }
    } else if (t >= 14 && t < 23) {
      second.x = mix(390, 1040, (t - 14) / 5);
      second.y = mix(690, 635, (t - 14) / 5);
      second.skate = t < 19;
      first.alpha = .18;
      phase = 'Matthews takes the ice';
      if (t < 19) puck = {x: second.x + 130, y: second.y + 3};
      else if (t < 19.8) puck = {x: mix(1170, 1270, (t - 19) / .8), y: mix(638, 531, (t - 19) / .8)};
      else { save = true; second.sad = true; outcome = 'SAVED'; phase = 'This time, the goalie wins'; }
    }
    return {t, first, second, puck, save, outcome, phase,
      crowd: outcome === 'GOAL' ? 'cheer' : save ? 'mixed' : 'watch'};
  }
  if (typeof document === 'undefined') { module.exports = {sceneAt}; return; }
  const canvas = document.getElementById('arena-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const toggles = ['motion-toggle','arena-toggle'].map(id=>document.getElementById(id)).filter(Boolean);
  const phase = document.getElementById('arena-phase');
  let paused = motion.matches, elapsed = 0, previous = null, frame = null, lastDraw = 0;
  let width = 1600, height = 900, scale = 1, offsetX = 0, offsetY = 0;
  const background = document.createElement('canvas');
  const bg = background.getContext('2d');
  const clubs = {};
  for (const code of ['EDM', 'TOR']) {
    const badge = new Image(); badge.src = '/logos/' + code + '.svg';
    badge.onload = () => { clubs[code] = badge; if (paused) draw(); };
  }
  function path(context, d, fill, stroke, lineWidth = 1) {
    const p = new Path2D(d);
    if (fill) { context.fillStyle = fill; context.fill(p); }
    if (stroke) { context.strokeStyle = stroke; context.lineWidth = lineWidth; context.stroke(p); }
  }
  function ellipse(context, x, y, rx, ry, fill) {
    context.beginPath(); context.ellipse(x, y, rx, ry, 0, 0, Math.PI * 2);
    context.fillStyle = fill; context.fill();
  }
  function line(context, points, color, thickness) {
    context.beginPath(); points.forEach(([x,y], i) => i ? context.lineTo(x,y) : context.moveTo(x,y));
    context.strokeStyle = color; context.lineWidth = thickness;
    context.lineJoin = 'round'; context.lineCap = 'round'; context.stroke();
  }
  function arena() {
    background.width = 1600; background.height = 900;
    const dark = bg.createLinearGradient(0,0,0,900);
    dark.addColorStop(0,'#030b12'); dark.addColorStop(.55,'#102e40'); dark.addColorStop(1,'#719aaf');
    bg.fillStyle = dark; bg.fillRect(0,0,1600,900);
    for (let row = 0; row < 6; row++) for (let n = 0; n < 62; n++) {
      ellipse(bg, 13+n*27+(row%2)*12, 280+row*18, 4, 5,
        ['#294251','#355264','#20323f'][(row+n)%3]);
    }
    for (const x of [230, 660, 1110, 1470]) {
      const light = bg.createRadialGradient(x,145,5,x,220,255);
      light.addColorStop(0,'#e2f6ff80'); light.addColorStop(.15,'#a8d8f42b'); light.addColorStop(1,'#78c9ff00');
      bg.fillStyle = light; bg.fillRect(x-260,0,520,490);
      for (let n = -2; n <= 2; n++) ellipse(bg,x+n*14,145,4,5,'#e6f8ff');
      path(bg,`M${x-9} 160 ${x-145} 640 ${x+230} 640 ${x+9} 160Z`,'#98d8ff05');
    }
    path(bg,'M0 409Q800 360 1600 410L1600 520Q800 455 0 523Z','#c4d8e2');
    path(bg,'M0 502Q800 439 1600 500L1600 515Q800 451 0 518Z','#a98d42');
    for (let n=0;n<14;n++) line(bg,[[n*123,290],[n*123,495]],'#64839355',2);
    const ice = bg.createLinearGradient(0,480,0,900);
    ice.addColorStop(0,'#b6d2df'); ice.addColorStop(.5,'#83adbf'); ice.addColorStop(1,'#16364b');
    path(bg,'M0 518Q800 452 1600 515V900H0Z',ice);
    bg.strokeStyle='#52799755'; bg.lineWidth=3;
    bg.beginPath(); bg.ellipse(770,715,500,120,0,0,Math.PI*2); bg.stroke();
    line(bg,[[800,483],[760,900]],'#98445660',5);
    line(bg,[[265,505],[100,900]],'#22609670',7);
    line(bg,[[1270,490],[1460,900]],'#22609670',7);
    for (let n=0;n<80;n++) line(bg,[[((n*137)%1600),530+(n*29)%340],
      [((n*137)%1600)+70,533+(n*29)%340]],'#e8f9ff10',1);
    ellipse(bg,1330,647,188,47,'#315e8c33');
    const shade = bg.createLinearGradient(0,0,1600,0);
    shade.addColorStop(0,'#020912aa'); shade.addColorStop(.45,'#02091200'); shade.addColorStop(1,'#02091233');
    bg.fillStyle=shade; bg.fillRect(0,0,1600,900);
  }
  function net() {
    ctx.save();
    ellipse(ctx,1370,663,150,20,'#0c243b55');
    path(ctx,'M1250 461 1445 455 1492 642 1265 658Z','#daeaf215','#dceaf377',2);
    for(let n=0;n<=13;n++) line(ctx,[[1250+n*15,461],[1265+n*17,658-n]],'#dceaf369',1);
    for(let n=0;n<=12;n++) line(ctx,[[1250+n,462+n*15],[1445+n*4,455+n*15]],'#dceaf369',1);
    line(ctx,[[1250,650],[1250,463],[1445,457],[1445,650]],'#ae343e',9);
    line(ctx,[[1251,466],[1444,460]],'#f08082',2);
    ctx.restore();
  }
  function crowd(reaction, time) {
    for(let row=0;row<3;row++) for(let n=0;n<30;n++) {
      const x=55+n*51+(row%2)*20, y=348+row*26;
      const happy=reaction==='cheer'||reaction==='mixed'&&n%3!==0;
      const sad=reaction==='mixed'&&!happy;
      const bounce=happy?Math.sin(time*8+n)*4:0;
      const shirt=n%3===0?'#5485b5':n%3===1?'#bc724b':'#789da7';
      ellipse(ctx,x,y+17-bounce,10,14,shirt);
      ellipse(ctx,x,y-bounce+(sad?4:0),7,8,'#bea592');
      const armY=happy?y-16-bounce:sad?y+19:y+9;
      line(ctx,[[x-8,y+9-bounce],[x-17,armY]],shirt,5);
      line(ctx,[[x+8,y+9-bounce],[x+17,armY]],shirt,5);
      if(sad) line(ctx,[[x+8,y+7],[x+4,y+5]],shirt,5);
    }
    // A closer row makes fan emotion visible during the two outcome moments.
    if(reaction!=='watch') for(let n=0;n<7;n++) {
      const x=230+n*165, y=383;
      const happy=reaction==='cheer'||n%2===0;
      const shirt=n%2===0?'#d67840':'#2d6ba7';
      const bounce=happy?Math.sin(time*7+n)*8:0;
      path(ctx,`M${x-20} ${y+25-bounce}Q${x} ${y+13-bounce} ${x+20} ${y+25-bounce}L${x+24} 461H${x-24}Z`,shirt);
      ellipse(ctx,x,y+8-bounce+(happy?0:8),13,15,'#d2b09a');
      line(ctx,[[x-16,y+29-bounce],[x-35,happy?y-15-bounce:y+66]],shirt,12);
      line(ctx,[[x+16,y+29-bounce],[x+35,happy?y-18-bounce:y+66]],shirt,12);
      if(!happy) line(ctx,[[x-35,y+66],[x-10,y+19]],shirt,10);
      else {ellipse(ctx,x-35,y-20-bounce,6,8,'#d2b09a');ellipse(ctx,x+35,y-23-bounce,6,8,'#d2b09a');}
    }
  }
  function goalie(save, conceded) {
    ctx.save(); ctx.translate(1312,645);
    ellipse(ctx,0,8,71,13,'#0c243b66');
    path(ctx,'M-30-85-49 0-13 0-5-65 8 0 44 0 28-85Z','#dde8ee','#8097a5',3);
    for(const x of [-28,24]) { line(ctx,[[x,-72],[x-5,-8]],'#48617a',5); line(ctx,[[x+8,-70],[x+3,-8]],'#a8bac5',2); }
    path(ctx,'M-37-159-57-102-29-77 30-77 52-105 33-159Z','#e8eff2','#9cb5c3',2);
    path(ctx,'M-38-120 37-120 34-106-33-106Z','#274f6f');
    ellipse(ctx,0,-173,21,25,'#d2e2eb');
    path(ctx,'M-15-184H15L13-159H-13Z','#172f46','#819daf',2);
    for(const y of [-177,-169]) line(ctx,[[-14,y],[14,y]],'#abc5d3',2);
    const gloveX = save ? -42 : conceded ? 52 : -52;
    line(ctx,[[-34,-143],[gloveX,-114]],'#dbe8ee',22);
    ellipse(ctx,gloveX,save ? -114 : -111,25,29,'#d1e2eb');
    line(ctx,[[39,-143],[58,-99]],'#dbe8ee',19);
    line(ctx,[[57,-107],[48,-15],[94,0]],'#132a3d',6);
    if(save) ellipse(ctx,gloveX,-114,8,4,'#07121e');
    ctx.restore();
  }
  function player(p, club, number, name, time) {
    ctx.save(); ctx.globalAlpha=p.alpha;
    ctx.translate(p.x,p.y);
    ellipse(ctx,0,9,95,17,'#071b3055');
    const stride=p.skate ? Math.sin(time*10)*29 : 0;
    const jump=p.celebrate ? Math.abs(Math.sin(time*7))*17 : 0;
    ctx.translate(0,-jump); ctx.scale(p.direction,1);
    const blue=club==='EDM' ? '#103d78' : '#155194';
    const trim=club==='EDM' ? '#ee7635' : '#f0f6fb';
    // Opposite-facing silhouettes share the same back line in the opening pose.
    path(ctx,'M-56-175 30-175 40-118-45-117Z',blue,'#071d35',3);
    line(ctx,[[-35,-125],[-44+stride,-70],[-28-stride,0]],'#123259',28);
    line(ctx,[[15,-125],[35-stride,-71],[47+stride,0]],'#14345b',30);
    for(const [x,s] of [[-28,-stride],[47,stride]]) {
      line(ctx,[[x+s,-46],[x+s,-14]],blue,22);
      line(ctx,[[x+s,-40],[x+s,-31]],trim,23);
      path(ctx,`M${x+s-13}-14 ${x+s+13}-14 ${x+s+30}0 ${x+s-14}0Z`,'#09131e','#456071',2);
      line(ctx,[[x+s-14,5],[x+s+30,5]],'#c7dae7',3);
    }
    path(ctx,'M-58-285Q-67-277-65-253L-48-173Q-2-160 36-179L39-253Q39-279 17-287Z',blue,'#173451',3);
    path(ctx,'M-46-197Q-7-186 36-200L36-181Q-5-167-49-180Z',trim);
    path(ctx,'M-56-280Q-9-306 31-278L27-263Q-12-280-58-266Z',trim);
    ctx.save(); ctx.scale(p.direction,1);
    if(clubs[club]) ctx.drawImage(clubs[club],-27,-259,48,48);
    ctx.font='800 20px -apple-system,sans-serif'; ctx.fillStyle='#f4f8fc'; ctx.textAlign='center';
    ctx.fillText(number,-1,-191); ctx.restore();
    const hand=p.celebrate ? [95,-339] : [84,-208];
    line(ctx,[[21,-267],[62,p.celebrate?-302:-225],hand],blue,31);
    line(ctx,[[55,p.celebrate?-294:-230],[71,p.celebrate?-316:-217]],trim,20);
    ellipse(ctx,...hand,17,14,'#112a43');
    const shaftEnd=p.celebrate ? [132,-425] : [126,3];
    line(ctx,[[hand[0]-14,hand[1]-75],shaftEnd,[shaftEnd[0]+42,shaftEnd[1]+3]],'#0a1928',7);
    line(ctx,[[hand[0]-12,hand[1]-75],[hand[0]-10,hand[1]-26]],'#c9dde8',3);
    line(ctx,[[-54,-265],p.celebrate ? [-87,-310] : [-70,-212]],blue,30);
    ellipse(ctx,p.celebrate?-87:-70,p.celebrate?-321:-207,17,15,'#112a43');
    ctx.save(); ctx.translate(-6,-312); if(p.sad) ctx.rotate(.30);
    path(ctx,'M-13 7-12 29 15 31 18 7Z','#d5ab94');
    path(ctx,'M-17-25Q16-31 30-8L35 3 25 6 21 27Q-4 38-22 17Z','#d7b29b');
    if(club==='TOR') path(ctx,'M16 13 28 15 24 20 15 19Z','#443c37');
    else path(ctx,'M-19 15Q-5 34 20 22L16 32Q-5 42-21 22Z','#816852');
    path(ctx,'M-26-22Q-21-47 5-43 29-43 34-20L16-18-4-8-26-10Z',blue,'#739ab6',2);
    path(ctx,'M10-19 39-14 35-2 10-7Z','#b8eaff45','#aecddb',1);
    line(ctx,[[26,2],[29,2]],'#243342',2);
    ctx.restore(); ctx.restore();
    ctx.save(); ctx.globalAlpha=p.alpha;
    ctx.textAlign='center'; ctx.font='600 11px -apple-system,sans-serif'; ctx.fillStyle='#c1dbe9';
    ctx.fillText(name.toUpperCase()+' · '+club+' #'+number,p.x,p.y+47); ctx.restore();
  }
  function draw() {
    const scene=sceneAt(elapsed);
    ctx.setTransform(1,0,0,1,0,0); ctx.clearRect(0,0,canvas.width,canvas.height);
    const ratio=Math.min(window.devicePixelRatio||1,1.5);
    ctx.setTransform(ratio*scale,0,0,ratio*scale,ratio*offsetX,ratio*offsetY);
    ctx.drawImage(background,0,0); crowd(scene.crowd,scene.t); net(); goalie(scene.save,scene.outcome==='GOAL');
    player(scene.first,'EDM','97','Connor McDavid',scene.t);
    player(scene.second,'TOR','34','Auston Matthews',scene.t);
    if(scene.puck) {
      ellipse(ctx,scene.puck.x,scene.puck.y+6,15,3,'#15354b33');
      ellipse(ctx,scene.puck.x,scene.puck.y,11,4,'#07121e');
      if(scene.t>=10&&scene.t<10.8||scene.t>=19&&scene.t<19.8)
        line(ctx,[[scene.puck.x-45,scene.puck.y+13],[scene.puck.x-15,scene.puck.y+3]],'#d0eeff66',2);
    }
    if(scene.outcome) { ctx.textAlign='center'; ctx.fillStyle=scene.save?'#c5ddeb':'#9edcff';
      ctx.font='800 31px -apple-system,sans-serif'; ctx.fillText(scene.outcome,1320,393); }
    if(phase&&phase.textContent!==scene.phase) phase.textContent=scene.phase;
    if(elapsed>=5) document.body.classList.add('intro-finished');
  }
  function resize() {
    const rect=canvas.getBoundingClientRect(); width=rect.width; height=rect.height;
    const ratio=Math.min(window.devicePixelRatio||1,1.5);
    canvas.width=Math.round(width*ratio); canvas.height=Math.round(height*ratio);
    scale=Math.min(width/1600,height/900);
    offsetX=(width-1600*scale)/2; offsetY=(height-900*scale)/2;
    draw();
  }
  function tick(now) {
    frame=null;
    if(paused||document.hidden) {previous=null; return;}
    if(previous!==null) elapsed+=Math.min((now-previous)/1000,.1);
    previous=now;
    if(now-lastDraw>=1000/30) { draw(); lastDraw=now; }
    frame=requestAnimationFrame(tick);
  }
  function updateMotion() {
    document.body.classList.toggle('motion-paused',paused);
    for(const toggle of toggles) { toggle.textContent=paused?'Play animation':'Pause animation'; toggle.setAttribute('aria-pressed',String(paused)); }
    if(frame!==null) cancelAnimationFrame(frame);
    frame=null; previous=null;
    if(!paused&&!document.hidden) frame=requestAnimationFrame(tick);
  }
  for(const toggle of toggles) toggle.addEventListener('click',()=>{paused=!paused; updateMotion();});
  motion.addEventListener('change',()=>{paused=motion.matches; updateMotion();});
  document.addEventListener('visibilitychange',updateMotion);
  window.addEventListener('resize',resize);
  arena(); resize(); updateMotion();
})();
