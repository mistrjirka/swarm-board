import * as T from './vendor/three.module.min.js';

// Generate the room's surfaces once. A stream update only repositions meshes.
function surface(size, paint) {
  const c=document.createElement('canvas');
  c.width=c.height=size;
  const ctx=c.getContext('2d');
  ctx.scale(size/1024,size/1024);
  paint(ctx);
  const texture=new T.CanvasTexture(c);
  texture.colorSpace=T.SRGBColorSpace;
  texture.anisotropy=4;
  return texture;
}

function rounded(radius) {
  const geo=new T.BoxGeometry(1,1,1,6,6,6);
  const pos=geo.attributes.position, normals=geo.attributes.normal;
  const point=new T.Vector3(), center=new T.Vector3();
  const edge=.5-radius;
  for(let i=0;i<pos.count;i++){
    point.fromBufferAttribute(pos,i);
    // Keep broad faces flat, concentrate the segments on the bevel.
    for(const axis of ['x','y','z']){
      const v=point[axis];
      if(v)point[axis]=Math.sign(v)*(edge+radius*Math.abs(v)*2);
    }
    center.copy(point).clampScalar(-edge,edge);
    point.sub(center).normalize();
    normals.setXYZ(i,point.x,point.y,point.z);
    center.addScaledVector(point,radius);
    pos.setXYZ(i,center.x,center.y,center.z);
  }
  return geo;
}

export function studioKit(shape, group, box, cyl, sphere){
  let seed=43;
  function random(){
    seed=(Math.imul(seed,1664525)+1013904223)>>>0;
    return seed/4294967296;
  }
  const softGeo=rounded(.35),bevelGeo=rounded(.09);
  const soft=(...args)=>shape(softGeo,...args);
  const bevel=(...args)=>shape(bevelGeo,...args);
  const plane=new T.PlaneGeometry();
  function decal(parent,material,x,y,z,w,h,vertical=false){
    const m=new T.Mesh(plane,material);
    m.scale.set(w,h,1);
    m.position.set(x,y,z);
    if(!vertical)m.rotation.x=-Math.PI/2;
    m.raycast=()=>{};
    parent.add(m);
    return m;
  }
  function bloom(color,opacity){
    const map=surface(128,ctx=>{
      const g=ctx.createRadialGradient(512,512,0,512,512,512);
      g.addColorStop(0,'white');g.addColorStop(.46,'#ffffff83');g.addColorStop(1,'#ffffff00');
      ctx.fillStyle=g;ctx.fillRect(0,0,1024,1024);
    });
    return new T.MeshBasicMaterial({map,color,transparent:true,opacity,depthWrite:false});
  }
  const shade=bloom(0x371907,.65),glow=bloom(0xffcd6f,.68);
  const shadow=(p,x,y,z,w,d)=>decal(p,shade,x,y,z,w,d);
  const lampLight=new T.MeshBasicMaterial({color:0xfff1b5});
  const oak=new T.MeshStandardMaterial({roughness:.74,map:surface(512,ctx=>{
    ctx.fillStyle='#ca905c';ctx.fillRect(0,0,1024,1024);
    for(let i=0;i<630;i++){
      ctx.strokeStyle=i%3?'#7b41151c':'#ffe6b829';
      ctx.lineWidth=1+random()*5;
      const y=random()*1024;
      ctx.beginPath();ctx.moveTo(0,y);
      ctx.bezierCurveTo(250,y+22,700,y-25,1024,y+random()*10);
      ctx.stroke();
    }
  })});
  const floor=new T.MeshStandardMaterial({roughness:.88,map:surface(1024,ctx=>{
    ctx.fillStyle='#926848';ctx.fillRect(0,0,1024,1024);
    for(let j=0;j<24;j++){
      const y=j*1024/24;
      for(let x=-random()*300;x<1024;x+=305){
        ctx.fillStyle=['#e3b37f','#e9bb8a','#e6b781','#dcab77','#e6b486'][Math.floor(random()*5)];
        ctx.fillRect(x,y,304.5,42.15);
        for(let i=0;i<55;i++){
          ctx.fillStyle=i%2?'#8646110c':'#fff4cf19';
          ctx.fillRect(x+random()*132,y+random()*40,random()*170,1+random()*1.5);
        }
      }
    }
    ctx.save();ctx.transform(1,.34,-.24,1,0,0);
    for(let i=-1;i<6;i++){
      const shaft=ctx.createLinearGradient(0,0,740,0);
      shaft.addColorStop(0,'#fff6cdb0');shaft.addColorStop(1,'#fff6cd00');
      ctx.fillStyle=shaft;ctx.fillRect(0,i*185,740,165);
    }
    ctx.restore();
    const vignette=ctx.createRadialGradient(475,460,310,500,500,735);
    vignette.addColorStop(0,'#6a371000');vignette.addColorStop(1,'#62301080');
    ctx.fillStyle=vignette;ctx.fillRect(0,0,1024,1024);
  })});
  const garden=new T.MeshBasicMaterial({map:surface(512,ctx=>{
    const sky=ctx.createLinearGradient(0,0,0,1024);
    sky.addColorStop(0,'#bcdde1');sky.addColorStop(.36,'#fff3cb');sky.addColorStop(1,'#799353');
    ctx.fillStyle=sky;ctx.fillRect(0,0,1024,1024);
    for(let i=0;i<1300;i++){
      const x=random()*1024,y=290+Math.sin(x*.012)*100+random()*740;
      ctx.fillStyle=['#44673c66','#81994f99','#bbc76e99','#efd98b88','#f9f8c677'][i%5];
      ctx.beginPath();ctx.arc(x,y,5+random()*45,0,Math.PI*2);ctx.fill();
    }
    ctx.filter='blur(8px)';ctx.drawImage(ctx.canvas,0,0,1024,1024);
  })});
  const weave=new T.MeshStandardMaterial({roughness:1,map:surface(512,ctx=>{
    ctx.fillStyle='#e7c393';ctx.fillRect(0,0,1024,1024);
    for(let r=12;r<512;r+=7){
      ctx.strokeStyle=r%3?'#b47b4860':'#fff5bdaa';ctx.lineWidth=4;
      ctx.beginPath();ctx.arc(512,512,r,0,2*Math.PI);ctx.stroke();
    }
  })});
  const brass=0xb28651,black=0x392d23;
  function lamp(parent,x,y,z){
    cyl(parent,brass,x,y+.24,z,.038,.45,.038);
    cyl(parent,black,x,y+.1,z,.17,.19,.17);
    const shade=shape(shadeGeo,parent,black,x,y,z,.48,.28,.48);
    shade.castShadow=false;
    cyl(parent,lampLight,x,y-.126,z,.46,.085,.46);
    decal(parent,glow,x,y-.28,z+.27,1.75,1.49,true);
  }
  const shadeGeo=new T.CylinderGeometry(.28,.5,1,18);
  function plant(parent,x,y,z,size=1,pot=0xbe7547){
    const p=group(parent,x,y,z);p.scale.setScalar(size);
    shadow(p,0,.01,0,1.04,.84);
    cyl(p,pot,0,.23,0,.56,.45,.56);
    cyl(p,pot,0,.44,0,.6,.095,.6);
    cyl(p,0x563423,0,.49,0,.49,.015,.49);
    for(let j=0;j<11;j++){
      const s=group(p,0,.44,0);
      s.rotation.y=j*2.4;
      const h=.55+(j%4)*.19;
      const leaf=group(s,0,h*.54,0);
      leaf.rotation.z=-.42-(j%3)*.24;
      sphere(leaf,[0x476637,0x889944,0x406040,0x718537][j%4],0,.09,0,.32,h,.135);
      leaf.position.x=.15+.03*(j%3);
    }
  }
  function windows(room,left,depth){
    const frame=group(room,left,0,0);
    frame.rotation.y=Math.PI/2;
    const bays=Math.max(2,Math.round(depth/1.76));
    const pitch=depth/bays;
    box(frame,oak,0,.65,0,depth,1.3,.16);
    box(frame,0x986237,0,4.92,0,depth,.44,.16);
    for(let x=-depth/2+.11;x<depth/2;x+=.22)box(frame,0x965b30,x,.68,.088,.022,1.28,.018);
    for(let j=0;j<bays;j+=4){
      const size=Math.min(bays-j,4)*pitch;
      decal(frame,garden,-depth/2+j*pitch+size/2,3,-.06,size,3.54,true);
    }
    for(let j=0;j<=bays;j++)box(frame,black,j*pitch-depth/2,3,0,.088,3.54,.14);
    for(const y of [1.32,2.77,4.7])box(frame,black,0,y,0,depth,.094,.14);
    box(frame,oak,0,1.32,.19,depth,.14,.56);
    for(let j=0;j<bays;j++){
      if(j%3!==1)plant(frame,depth/2-(j+.5)*pitch,1.4,.22,j%2?.48:.73,j%2?0xa35e3a:0xf0cd96);
    }
    // A low rail completes the cutaway side without hiding the desks.
    const rail=group(frame,0,0,-2*left);
    box(rail,oak,0,.72,0,depth,.14,.2);
    const posts=Math.ceil(depth/.55);
    for(let i=1;i<posts;i++)box(rail,oak,i*depth/posts-depth/2,.35,0,.08,.7,.08);
    return frame;
  }
  const selection=new T.MeshBasicMaterial({color:0xffbd4a});
  return {selection,soft,bevel,shadow,lamp,plant,windows,oak,weave,floor,glow,decal,lampLight};
}
