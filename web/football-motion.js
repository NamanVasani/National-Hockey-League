'use strict';
(()=>{
  const canvas=document.querySelector('#arena-canvas');if(!canvas||document.body.dataset.sport!=='football')return;
  const intro=document.querySelector('.scene-intro h2');
  if(intro){const em=document.createElement('em');em.textContent='comes alive.';intro.replaceChildren('The pitch',document.createElement('br'),em);}
  for(const [selector,text] of [['.scene-intro .overline','A FOOTBALL MOTION STORY'],['.scene-intro>p:last-child','A player. A ball. One clean strike.'],['.arena-badge>span','3D FOOTBALL SCENE'],['.arena-badge>b','GENERIC PLAYER']]){const node=document.querySelector(selector);if(node)node.textContent=text;}
  const phase=document.querySelector('#arena-phase');if(phase)phase.textContent='Preparing the stadium…';
  import('/football-3d.mjs?v=turf-human-3').then(({startFootball3D})=>startFootball3D(canvas)).catch(error=>{
    console.error('Football 3D scene could not start',error);
    if(phase)phase.textContent='3D graphics unavailable. Enable WebGL and reload to play.';
    for(const id of ['#arena-toggle','#motion-toggle']){const button=document.querySelector(id);if(button){button.disabled=true;button.textContent='3D unavailable';}}
    document.body.classList.remove('intro-finished');
  });
})();
