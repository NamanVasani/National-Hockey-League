import * as THREE from './vendor/three.module.min.js';
import {GLTFLoader} from './vendor/GLTFLoader.js';
import {clone} from './vendor/SkeletonUtils.js';
import {solveJoint,ease,mix} from './football-state.mjs?v=turf-human-3';

let assets;
export async function loadHumanAssets(){
  if(!assets){const loader=new GLTFLoader();const [athlete,hair]=await Promise.all([loader.loadAsync('/football-assets/athlete.glb?v=1'),loader.loadAsync('/football-assets/hair.glb?v=1')]);assets={athlete,hair};}
  return assets;
}
const vec=a=>new THREE.Vector3(...a),up=new THREE.Vector3(0,1,0);
const mat=color=>new THREE.MeshStandardMaterial({color,roughness:.9});
function worldQuaternion(bone,quaternion){bone.quaternion.copy(bone.parent.getWorldQuaternion(new THREE.Quaternion()).invert().multiply(quaternion));bone.updateWorldMatrix(false,true);}
function pointBone(bone,child,target){
  const start=bone.getWorldPosition(new THREE.Vector3()),from=child.getWorldPosition(new THREE.Vector3()).sub(start).normalize(),to=target.clone().sub(start).normalize();
  const delta=new THREE.Quaternion().setFromUnitVectors(from,to);worldQuaternion(bone,delta.multiply(bone.getWorldQuaternion(new THREE.Quaternion())));
}
function ik(upper,lower,end,target,pole,weight){
  if(weight<=0)return;
  const a=upper.getWorldPosition(new THREE.Vector3()),b=lower.getWorldPosition(new THREE.Vector3()),c=end.getWorldPosition(new THREE.Vector3());
  const upperLength=a.distanceTo(b),lowerLength=b.distanceTo(c);target=c.lerp(target,weight);const joint=vec(solveJoint(a.toArray(),target.toArray(),upperLength,lowerLength,pole.toArray()));
  pointBone(upper,lower,joint);pointBone(lower,end,target);
}
function makeBoot(group,socks){
  const boot=new THREE.Group();group.add(boot);const leather=mat('#252b30'),sole=mat('#14191d');
  const shoe=new THREE.Mesh(new THREE.SphereGeometry(1,16,10),leather);shoe.position.set(0,.065,.07);shoe.scale.set(.063,.055,.17);boot.add(shoe);
  const base=new THREE.Mesh(new THREE.SphereGeometry(1,16,8),sole);base.position.set(0,.009,.05);base.scale.set(.055,.009,.14);boot.add(base);
  const cuff=new THREE.Mesh(new THREE.CylinderGeometry(.046,.043,.10,12),mat(socks));cuff.position.set(0,.15,0);boot.add(cuff);
  for(let i=0;i<4;i++){const lace=new THREE.Mesh(new THREE.BoxGeometry(.065,.005,.008),mat('#fff8e5'));lace.position.set(0,.113-i*.006,.025+i*.025);boot.add(lace);}
  boot.traverse(o=>{if(o.isMesh){o.castShadow=true;o.receiveShadow=true;}});return boot;
}
function dress(mesh,{shirt,shorts,socks,skin}){
  const geometry=mesh.geometry.clone(),p=geometry.attributes.position,normal=geometry.attributes.normal,source=geometry.index.array,indices=[];
  const region=(x,y)=>y<.125?4:y<.48?3:y<.75?0:y<1.015?2:y<1.565&&Math.abs(x)<.405&&(y<1.49||Math.abs(x)>.075)?1:0;
  for(let i=0;i<source.length;i+=3){const y=(p.getY(source[i])+p.getY(source[i+1])+p.getY(source[i+2]))/3;if(y>=.125)indices.push(source[i],source[i+1],source[i+2]);}
  geometry.clearGroups();geometry.setIndex(indices);
  // A little room at the shirt and shorts gives the kit a fabric silhouette.
  for(let i=0;i<p.count;i++){const k=region(p.getX(i),p.getY(i));if(k===1||k===2){p.setXYZ(i,p.getX(i)+normal.getX(i)*.014,p.getY(i)+normal.getY(i)*.008,p.getZ(i)+normal.getZ(i)*.014);}}
  p.needsUpdate=true;geometry.computeVertexNormals();mesh.geometry=geometry;
  const skinMat=mesh.material.clone();skinMat.color.set(skin);skinMat.roughness=.72;skinMat.normalScale.set(.65,.65);
  // Shade garment edges before skinning so mesh triangles cannot make ragged hems.
  skinMat.onBeforeCompile=shader=>{
    for(const [name,color] of Object.entries({kitShirt:shirt,kitShorts:shorts,kitSocks:socks}))shader.uniforms[name]={value:new THREE.Color(color)};
    shader.vertexShader='varying vec3 kitPosition;\n'+shader.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nkitPosition = position;');
    shader.fragmentShader='varying vec3 kitPosition;\nuniform vec3 kitShirt, kitShorts, kitSocks;\n'+shader.fragmentShader
      .replace('#include <map_fragment>',`#include <map_fragment>
        float kit = 0.0;
        if (kitPosition.y < .48) kit = 3.0;
        else if (kitPosition.y >= .75 && kitPosition.y < 1.015) kit = 2.0;
        else if (kitPosition.y >= 1.015 && kitPosition.y < 1.565 && abs(kitPosition.x) < .405 && (kitPosition.y < 1.49 || abs(kitPosition.x) > .075)) kit = 1.0;
        if (kit > .5) {
          vec3 clothColor = kit < 1.5 ? kitShirt : kit < 2.5 ? kitShorts : kitSocks;
          float weave = sin(kitPosition.x * 1400.0) * sin(kitPosition.y * 1400.0);
          float detail = 1.0 - smoothstep(.0005, .002, length(fwidth(kitPosition)));
          diffuseColor.rgb = clothColor * (.99 + .01 * weave * detail);
        }`)
      .replace('#include <normal_fragment_maps>','#include <normal_fragment_maps>\nif (kit > .5) normal = nonPerturbedNormal;')
      .replace('#include <roughnessmap_fragment>','#include <roughnessmap_fragment>\nif (kit > .5) roughnessFactor = .95;');
  };
  mesh.material=skinMat;
}
function addNumber(model,bone,name,number){
  if(typeof document==='undefined')return;
  const canvas=document.createElement('canvas');canvas.width=256;canvas.height=384;const ctx=canvas.getContext('2d');ctx.fillStyle='#fff0ce';ctx.textAlign='center';ctx.font='700 24px system-ui';ctx.fillText(name,128,48);ctx.font='800 220px system-ui';ctx.fillText(number,128,267);
  const tex=new THREE.CanvasTexture(canvas);tex.colorSpace=THREE.SRGBColorSpace;
  const panel=new THREE.Mesh(new THREE.PlaneGeometry(.26,.36),new THREE.MeshBasicMaterial({map:tex,transparent:true,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-2}));panel.position.set(0,1.28,-.166);panel.rotation.y=Math.PI;model.add(panel);model.updateMatrixWorld(true);bone.attach(panel);
}
export function createPlayer({shirt='#c5263e',shorts='#126344',socks='#a61d36',skin='#d2ac91',hairColor='#241c17',number='7',name='STRIKER',keeper=false,gait='Jog_Fwd_Loop'}={},loaded=assets){
  if(!loaded)throw new Error('Human model must load before the football scene starts');
  const group=new THREE.Group(),body=clone(loaded.athlete.scene);group.add(body);body.position.y=-.9491;
  const bones={};body.traverse(o=>{if(o.isBone)bones[o.name]=o;if(o.isMesh){o.castShadow=true;o.receiveShadow=true;o.frustumCulled=false;if(o.name==='SuperHero_Male')dress(o,{shirt,shorts,socks,skin});else {o.material=o.material.clone();if(o.name==='Eyebrows')o.material.color.set(hairColor);}}});
  body.updateMatrixWorld(true);
  const hair=loaded.hair.scene.clone(true);hair.traverse(o=>{if(o.isMesh){o.material=o.material.clone();o.material.color.set(hairColor);o.material.roughness=.95;o.castShadow=true;}});hair.updateMatrixWorld(true);
  const hairBox=new THREE.Box3().setFromObject(hair);hair.position.y+=1.85-hairBox.max.y;body.add(hair);body.updateMatrixWorld(true);bones.Head.attach(hair);
  addNumber(body,bones.spine_03,name,number);
  const rest={};for(const [key,bone] of Object.entries(bones))rest[key]={position:bone.position.clone(),quaternion:bone.quaternion.clone(),world:bone.getWorldQuaternion(new THREE.Quaternion())};
  const mixer=new THREE.AnimationMixer(body),actions={};
  for(const source of loaded.athlete.animations){const clip=source.clone();clip.tracks=clip.tracks.filter(t=>t.name.endsWith('.quaternion')||t.name==='pelvis.position'||t.name==='root.position');actions[clip.name]=mixer.clipAction(clip).play();}
  const limbs={};for(const [key,suffix] of [['left','r'],['right','l']]){
    const foot=bones['foot_'+suffix],hand=bones['hand_'+suffix];limbs[key]={boot:makeBoot(group,socks),hand,foot,thigh:bones['thigh_'+suffix],calf:bones['calf_'+suffix],upperArm:bones['upperarm_'+suffix],forearm:bones['lowerarm_'+suffix],side:key==='left'?-1:1};
    if(keeper){const glove=new THREE.Mesh(new THREE.SphereGeometry(1,12,10),mat('#e8e7d8'));glove.scale.set(.065,.11,.038);glove.position.y=.07;hand.add(glove);glove.castShadow=true;}
  }
  function updateBoots(){group.updateMatrixWorld(true);for(const l of Object.values(limbs)){
    const q=l.foot.getWorldQuaternion(new THREE.Quaternion()).multiply(rest[l.foot.name].world.clone().invert());
    const position=l.foot.getWorldPosition(new THREE.Vector3()).add(new THREE.Vector3(0,-.14,0).applyQuaternion(q));
    l.boot.position.copy(group.worldToLocal(position));l.boot.quaternion.copy(group.getWorldQuaternion(new THREE.Quaternion()).invert().multiply(q));
  }group.updateMatrixWorld(true);body.traverse(o=>{if(o.isSkinnedMesh)o.skeleton.update();});}
  function animate({distance=0,speed=0,time=0,crouch=0}={}){
    body.position.set(0,-.9491,0);const moving=ease(.04,.35,speed),walk=gait==='Jog_Fwd_Loop'?1-ease(1.4,2.3,speed):0;
    const weights={Idle_Loop:(1-crouch)*(1-moving),Crouch_Idle_Loop:crouch,Walk_Loop:(1-crouch)*moving*walk,[gait]:(1-crouch)*moving*(1-walk)};
    for(const [name,action] of Object.entries(actions)){action.setEffectiveWeight(weights[name]||0);const stride=name==='Walk_Loop'?1.35:2.2;action.time=name.includes('Idle')?time%action.getClip().duration:(distance/stride%1)*action.getClip().duration;}
    mixer.update(0);group.updateMatrixWorld(true);updateBoots();
    // Lift the complete rig to the planted sole; never sink a boot under the grass.
    let floor=Infinity;for(const l of Object.values(limbs)){for(const x of [-.055,.055])for(const z of [-.09,.19])floor=Math.min(floor,l.boot.localToWorld(new THREE.Vector3(x,0,z)).y);}
    body.position.y-=floor;group.updateMatrixWorld(true);updateBoots();
  }
  function pose({feet,footYaw={left:0,right:0},hands,lean=0,twist=0,roll=0,headTilt=0,weight=1,armWeight=weight}){
    if(weight>0){body.position.y=mix(body.position.y,-.9491,weight);group.updateMatrixWorld(true);}
    // The hips lead the strike; the chest unwinds later while IK keeps the support foot planted.
    bones.pelvis.quaternion.multiply(new THREE.Quaternion().setFromEuler(new THREE.Euler(0,twist*.35*weight,roll*weight)));
    bones.spine_01.quaternion.multiply(new THREE.Quaternion().setFromEuler(new THREE.Euler(lean*.55*weight,twist*.35*weight,-roll*.4*weight)));
    bones.spine_03.quaternion.multiply(new THREE.Quaternion().setFromEuler(new THREE.Euler(lean*.45*weight,twist*.3*weight,0)));
    bones.Head.quaternion.multiply(new THREE.Quaternion().setFromEuler(new THREE.Euler(headTilt,-twist*.65*weight,0)));group.updateMatrixWorld(true);
    for(const [key,l] of Object.entries(limbs)){
      const target=group.localToWorld(vec(feet[key])),pole=vec([0,0,1]).applyQuaternion(group.getWorldQuaternion(new THREE.Quaternion()));ik(l.thigh,l.calf,l.foot,target,pole,weight);
      const wanted=group.getWorldQuaternion(new THREE.Quaternion()).multiply(new THREE.Quaternion().setFromAxisAngle(up,footYaw[key]||0)).multiply(rest[l.foot.name].world);worldQuaternion(l.foot,l.foot.getWorldQuaternion(new THREE.Quaternion()).slerp(wanted,weight));
      if(hands){const handTarget=group.localToWorld(vec(hands[key])),elbowPole=vec([l.side*.3,-.7,-.4]).applyQuaternion(group.getWorldQuaternion(new THREE.Quaternion()));ik(l.upperArm,l.forearm,l.hand,handTarget,elbowPole,armWeight);}
    }
    updateBoots();
  }
  return {group,body,bones,limbs,pose,animate,updateBoots};
}
