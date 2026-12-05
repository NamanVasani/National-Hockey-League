'use strict';

const DURATION = 24;
const clamp = n => Math.max(0, Math.min(1, n));
const smooth = (a, b, n) => { const p = clamp((n - a) / (b - a)); return p * p * (3 - 2 * p); };
// Anchors match the photographic sheet: pelvis/skate baseline and stick blade tip.
// ponytail: Six photographic poses; use recorded footage if fluid filmed motion is required.
const PLAYER_FRAMES = [
  {rect:[0,0,510,543], anchor:[250,460], blade:[488,448]},
  {rect:[540,0,485,543], anchor:[220,460], blade:[450,448]},
  {rect:[1080,0,368,543], anchor:[150,470], blade:[320,452]},
  {rect:[0,543,570,543], anchor:[220,470], clip:[[0,0],[570,0],[570,400],[535,400],[535,543],[0,543]]},
  {rect:[540,543,485,543], anchor:[170,477], clip:[[35,0],[485,0],[485,543],[0,543],[0,400],[35,400]]},
  {rect:[1080,543,368,543], anchor:[150,470]},
];
const SHOT_TIME = 13.4, GOAL_TIME = 14.5;
function sceneAt(seconds) {
  const wrapped = (Number.isFinite(seconds) ? seconds : 0) % DURATION;
  const t = wrapped < 0 ? wrapped + DURATION : wrapped;
  const approach = smooth(4.5, 12.6, t), travel = clamp((t - SHOT_TIME) / (GOAL_TIME - SHOT_TIME));
  const pose = t < 12.6 ? Math.floor(Math.max(0,t-4.5)*3)%2 : t < SHOT_TIME ? 2 : t < 13.8 ? 3 : t < 15.2 ? 4 : 5;
  const player = t >= 4.5 && t < 20 ? {x:-380+1140*approach, y:780-134*approach,
    scale:1.08-.26*approach, pose, alpha:1-smooth(18,20,t)} : null;
  let puck = null;
  if (player && t < SHOT_TIME) {
    const {anchor,blade} = PLAYER_FRAMES[pose];
    puck = {x:player.x+(blade[0]-anchor[0])*player.scale,
      y:player.y+(blade[1]-anchor[1])*player.scale, radius:10*player.scale};
  } else if (t >= SHOT_TIME && t < GOAL_TIME+.35) {
    const start = {x:760+(320-150)*.82, y:646+(452-470)*.82};
    puck = {x:start.x+(1260-start.x)*travel, y:start.y+(488-start.y)*travel,
      radius:8.2-2.2*travel};
  }
  return {t, travel, player, puck,
    goal:smooth(GOAL_TIME,15.1,t)*(1-smooth(18,19,t)), brand:smooth(19.5,22,t)*(1-smooth(23.2,24,t)),
    phase:t<4.5?'The rink wakes':t<12.6?'The player takes the ice':t<SHOT_TIME?'Set the shot':t<GOAL_TIME?'The release':t<20?'Into the net':'IceEdge · read the moment'};
}
if (typeof module !== 'undefined') module.exports = {sceneAt, DURATION, PLAYER_FRAMES, SHOT_TIME, GOAL_TIME};

if (typeof document !== 'undefined') {
  const canvas = document.getElementById('arena-canvas'), ctx = canvas && canvas.getContext('2d');
  if (canvas && ctx) {
    const photo = new Image(); photo.src = '/arena-realistic.png';
    const athlete = new Image(); athlete.src = '/arena-player.png';
    const pref = window.matchMedia('(prefers-reduced-motion: reduce)');
    const buttons = ['motion-toggle', 'arena-toggle'].map(id => document.getElementById(id)).filter(Boolean);
    const phase = document.getElementById('arena-phase'), intro = document.getElementById('scene-intro');
    const progress = document.querySelector('.arena-progress i'), mark = new Image(); mark.src = '/iceedge-mark.svg';
    let paused = pref.matches, elapsed = 0, previous = null, frame = null, scale = 1, ox = 0, oy = 0, width = 0, height = 0;
    function draw(s) {
      const d = Math.min(devicePixelRatio || 1, 1.5);
      ctx.setTransform(1,0,0,1,0,0); ctx.fillStyle='#07121d'; ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.setTransform(d*scale,0,0,d*scale,d*ox,d*oy);
      if (photo.complete && photo.naturalWidth) {
        const cover = Math.max(1600/photo.naturalWidth,900/photo.naturalHeight);
        const w=photo.naturalWidth*cover, h=photo.naturalHeight*cover;
        ctx.drawImage(photo,(1600-w)/2,(900-h)/2,w,h);
      } else { ctx.fillStyle='#101f2b'; ctx.fillRect(0,0,1600,900); }
      const shade=ctx.createLinearGradient(0,0,1600,0); shade.addColorStop(0,'rgba(3,10,18,.62)'); shade.addColorStop(.58,'rgba(3,10,18,.06)'); shade.addColorStop(1,'rgba(3,10,18,.12)');
      ctx.fillStyle=shade; ctx.fillRect(0,0,1600,900);
      const playerReady = athlete.complete && athlete.naturalWidth;
      if(s.player && playerReady) {
        const p=s.player, sprite=PLAYER_FRAMES[p.pose], [sx,sy,sw,sh]=sprite.rect;
        ctx.save(); ctx.globalAlpha=.25*p.alpha; ctx.beginPath(); ctx.ellipse(p.x,p.y+5,112*p.scale,12*p.scale,0,0,Math.PI*2); ctx.fillStyle='#07121d'; ctx.fill(); ctx.restore();
        ctx.save(); ctx.globalAlpha=p.alpha; ctx.translate(p.x,p.y); ctx.scale(p.scale,p.scale);
        ctx.translate(-sprite.anchor[0],-sprite.anchor[1]);
        if(sprite.clip) { ctx.beginPath(); sprite.clip.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y)); ctx.closePath(); ctx.clip(); }
        ctx.drawImage(athlete,sx,sy,sw,sh,0,0,sw,sh); ctx.restore();
      }
      if(s.puck && playerReady) {
        const {x,y}=s.puck;
        ctx.save(); ctx.globalAlpha=.42*s.travel; ctx.beginPath(); ctx.moveTo(x-155,y+30); ctx.lineTo(x-12,y+4); ctx.lineWidth=3; ctx.strokeStyle='#c9e8f4'; ctx.shadowColor='#a6dcf5'; ctx.shadowBlur=8; ctx.stroke(); ctx.restore();
        ctx.save(); ctx.translate(x,y); ctx.rotate(-.08); ctx.beginPath(); ctx.ellipse(0,0,s.puck.radius,s.puck.radius*.38,0,0,Math.PI*2); ctx.fillStyle='#090d11'; ctx.shadowColor='#000'; ctx.shadowBlur=8; ctx.shadowOffsetY=3; ctx.fill(); ctx.restore();
      }
      if(s.goal) { ctx.save(); ctx.globalAlpha=.22*s.goal; const g=ctx.createRadialGradient(1280,440,12,1280,440,260); g.addColorStop(0,'rgba(202,236,250,.52)'); g.addColorStop(1,'rgba(202,236,250,0)'); ctx.fillStyle=g; ctx.fillRect(1000,160,560,560); ctx.restore(); }
      if(s.brand) { ctx.save(); ctx.globalAlpha=s.brand; ctx.textAlign='center'; if(mark.complete&&mark.naturalWidth)ctx.drawImage(mark,748,315,104,114); ctx.font='700 62px -apple-system,BlinkMacSystemFont,sans-serif'; ctx.letterSpacing='12px'; ctx.fillStyle='#f0f9ff'; ctx.shadowColor='#70ceff'; ctx.shadowBlur=24; ctx.fillText('ICEEDGE',800,520); ctx.font='500 13px -apple-system,BlinkMacSystemFont,sans-serif'; ctx.letterSpacing='4px'; ctx.shadowBlur=0; ctx.fillStyle='#d0e0e9'; ctx.fillText('READ THE MOMENT',800,558); ctx.restore(); }
      if(phase&&phase.textContent!==s.phase) phase.textContent=s.phase;
      document.body.classList.toggle('intro-finished',s.t>=5);
      if(progress) progress.style.transform=`scaleX(${s.t/DURATION})`;
    }
    function resize() { const r=canvas.getBoundingClientRect(),d=Math.min(devicePixelRatio||1,1.5); width=r.width;height=r.height;canvas.width=Math.round(width*d);canvas.height=Math.round(height*d);scale=Math.min(width/1600,height/900);ox=(width-1600*scale)/2;oy=(height-900*scale)/2;draw(sceneAt(elapsed)); }
    function tick(now) { frame=null; if(paused||document.hidden){previous=null;return;} if(previous!==null)elapsed+=Math.min((now-previous)/1000,.1); previous=now; draw(sceneAt(elapsed)); frame=requestAnimationFrame(tick); }
    function sync() { document.body.classList.toggle('motion-paused',paused); for(const b of buttons){b.textContent=paused?'Play animation':'Pause animation';b.setAttribute('aria-pressed',String(paused));b.setAttribute('aria-label',paused?'Play IceEdge animation':'Pause IceEdge animation');} if(frame!==null)cancelAnimationFrame(frame);frame=null;previous=null;if(!paused&&!document.hidden)frame=requestAnimationFrame(tick); }
    for(const b of buttons)b.addEventListener('click',()=>{paused=!paused;sync();});
    photo.addEventListener('load',()=>draw(sceneAt(elapsed)));
    athlete.addEventListener('load',()=>draw(sceneAt(elapsed)));
    pref.addEventListener('change',()=>{paused=pref.matches;sync();});document.addEventListener('visibilitychange',sync);window.addEventListener('resize',resize);resize();sync();
  }
}
