/* IceEdge wireframe: count-up numbers and the hero video pause button. */
(function(){
  if(window.__ieMotion)return;window.__ieMotion=1;
  var reduce=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
  function ease(t){return 1-Math.pow(1-t,3)}
  function count(el,i){
    el.setAttribute('data-done','1'); if(reduce)return;
    var txt=el.textContent, m=txt.match(/-?[\d,]*\.?\d+/); if(!m)return;
    var raw=m[0], target=parseFloat(raw.replace(/,/g,'')), dec=(raw.split('.')[1]||'').length, comma=raw.indexOf(',')>=0;
    var pre=txt.slice(0,m.index), post=txt.slice(m.index+raw.length);
    var dur=900+Math.min(700,Math.abs(target)*3), delay=120+i*70, t0=null;
    function fmt(v){var s=v.toFixed(dec);if(comma){var p=s.split('.');p[0]=p[0].replace(/\B(?=(\d{3})+(?!\d))/g,',');s=p.join('.')}return pre+s+post}
    el.textContent=fmt(0);
    function step(ts){if(!t0)t0=ts+delay;var u=Math.max(0,Math.min(1,(ts-t0)/dur));el.textContent=fmt(target*ease(u));if(u<1)requestAnimationFrame(step);else el.textContent=txt}
    requestAnimationFrame(step);
  }
  function scan(){
    var els=document.querySelectorAll('[data-count]:not([data-done])');for(var i=0;i<els.length;i++)count(els[i],i);
    var vs=document.querySelectorAll('video[data-hero]:not([data-ready])');
    for(var j=0;j<vs.length;j++){var v=vs[j];v.setAttribute('data-ready','1');v.muted=true;v.playbackRate=0.85;
      if(reduce){v.removeAttribute('autoplay');v.pause();var b=v.parentNode.querySelector('[data-vtoggle]');if(b)b.textContent='Play video'}
      else{var pr=v.play();if(pr&&pr.catch)pr.catch(function(){})}}
  }
  document.addEventListener('click',function(e){
    var b=e.target.closest&&e.target.closest('[data-vtoggle]');if(!b)return;
    var v=b.closest('[data-vwrap]').querySelector('video');if(!v)return;
    if(v.paused){v.play();b.textContent='Pause video';b.setAttribute('aria-pressed','false')}else{v.pause();b.textContent='Play video';b.setAttribute('aria-pressed','true')}
  });
  new MutationObserver(function(){scan()}).observe(document.documentElement,{childList:true,subtree:true});
  if(document.readyState!=='loading')scan();else document.addEventListener('DOMContentLoaded',scan);
})();
