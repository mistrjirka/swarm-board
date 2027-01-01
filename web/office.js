import {studioKit} from './studio.js';
import {skinPicker,animateSkin} from './skins.js';
import * as T from './vendor/three.module.min.js';

export function stroke(phase,side){
  return -.139+.08*Math.sin(phase*1.8+side*Math.PI);
}

// Body-local coordinates. At full tilt the near rim meets the lower lip.
export function sipPose(lift){
  const tilt=-.24*lift;
  const y=.91-.11*Math.cos(tilt)-.1*Math.sin(tilt);
  const z=.33-.11*Math.sin(tilt)+.1*Math.cos(tilt);
  return {x:-.21*(1-lift),y:.48+(y-.48)*lift,z:.55+(z-.55)*lift,tilt};
}

// Reserve positions independently of where the occupants are standing.
export function assignSeats(previous, agents){
  const names=new Set(agents.map(a=>a.name));
  const seats=previous.map(name=>names.has(name)?name:null);
  for(const name of names){
    if(seats.includes(name))continue;
    const vacancy=seats.indexOf(null);
    if(vacancy<0)seats.push(name);
    else seats[vacancy]=name;
  }
  return seats;
}

const colors=[0xc36031,0x788344,0x435f83,0x974667,0x258683,0xd09526,
  0x73589b,0x3c6149,0xc04b40,0x85acc0,0x643e30,0xe5c68e];

export function avatarStyle(index){
  const turn=Math.floor(index/colors.length);
  return {
    shirt:colors[index%colors.length],
    hat:colors[(index+turn*5)%colors.length],
    cut:['cap','knit','hair','beret'][(index+turn)%4],
    glasses:(index+turn)%3===2,
    skin:[0xffd99d,0xf5c38e,0xc3865e,0xffdcaa,0xe9a775,0x975e44][index%6],
    hair:[0x3a2521,0x8a4c26,0x281e25,0xad6e35,0x52332a][index%5]
  };
}

// Reserve adjacent seats for agents who exchanged direct messages.
export function pairGuests(guests){
  const remaining=new Map(guests.map(a=>[a.name.toLowerCase(),a]));
  const pairs=[];
  for(const a of guests){
    const partner=remaining.get(a.quote?.target?.toLowerCase());
    if(!partner||partner===a||!remaining.has(a.name.toLowerCase()))continue;
    pairs.push(a,partner);
    remaining.delete(a.name.toLowerCase());
    remaining.delete(partner.name.toLowerCase());
  }
  return pairs.concat([...remaining.values()]);
}

export function floorPlan(desks,tables,devices,wide){
  const cols=wide?Math.min(desks,desks>8?5:4):3;
  const rows=Math.ceil(desks/cols);
  const rowPitch=3.85;
  const tableCols=Math.min(tables,wide?3:2);
  const tableRows=Math.ceil(tables/tableCols);
  const rackCols=Math.min(2,devices);
  const reserved=rackCols*1.95;
  const tablePitch=6.6;
  const width=Math.max(wide?15.6:13,cols*4+2.7,tableCols*tablePitch+reserved+1.6);
  const extraDepth=Math.max((tableRows-1)*4.15,Math.max(0,Math.ceil(devices/2)-1)*2.1);
  const depth=7.8+rows*rowPitch+extraDepth;
  const lounge=-depth/2+5.25+rows*rowPitch;
  const centers=Array.from({length:tables},(_,i)=>{
    const row=Math.floor(i/tableCols);
    const count=Math.min(tableCols,tables-row*tableCols);
    const x=(tables===1&&devices<=1 ? .65 : reserved/2)+(i%tableCols-(count-1)/2)*tablePitch;
    return {x,z:lounge+row*4.15};
  });
  const racks=Array.from({length:devices},(_,i)=>({
    x:-width/2+(tables===1?2.16:1.48)+(i%2)*1.95,z:lounge+Math.floor(i/2)*2.1
  }));
  const stations=Array.from({length:desks},(_,i)=>{
    const row=Math.floor(i/cols),count=Math.min(cols,desks-row*cols);
    return {x:(i%cols-(count-1)/2)*Math.min(4.35,(width-2.7)/cols),z:-depth/2+4.57+row*rowPitch};
  });
  return {cols,rows,rowPitch,width,depth,centers,racks,stations,lounge};
}

// Walk down the nearest aisle in each row. The last row can be shorter
// and offset, so one straight line to the board can run through furniture.
export function officeRoute(plan,seat,fromLounge,cardX){
  const route=[];
  function add(x,z){
    const last=route.at(-1);
    const length=last?Math.hypot(x-last.x,z-last.z):0;
    if(last&&length<.001)return;
    route.push({x,z,length:(last?.length??0)+length});
  }
  let x=seat.x;
  function aisle(items,z,offset){
    const row=items.filter(item=>item.z===z);
    const gaps=row.flatMap(item=>[item.x-offset,item.x+offset]);
    const options=gaps.filter(v=>Math.abs(v)<plan.width/2-.75&&
      !plan.racks.some(r=>Math.abs(r.z-z)<2.5&&Math.abs(v-r.x)<1.46));
    const distance=v=>Math.abs(v-x)+.2*Math.abs(v-cardX);
    return options.sort((a,b)=>distance(a)-distance(b))[0];
  }
  if(fromLounge){
    // Exit through the open front of the armchair, then round the table.
    add(x,seat.z+1.56);
    for(const z of [...new Set(plan.centers.map(c=>c.z))].reverse()){
      if(z>seat.z)continue;
      x=aisle(plan.centers,z,3.3);
      add(x,route.at(-1).z);
      add(x,z-2.03);
    }
  }else{
    // Step sideways out of the pulled-back chair before turning.
    add(x+(x>0?-1:1)*1.03,seat.z-1.11);
    add(route[0].x,seat.z-2.06);
    x=route[0].x;
  }
  for(const z of [...new Set(plan.stations.map(d=>d.z))].reverse()){
    if(z>=seat.z)continue;
    x=aisle(plan.stations,z,2.01);
    add(x,route.at(-1).z);
    add(x,z-2.06);
  }
  add(cardX,route.at(-1).z);
  add(cardX,-plan.depth/2+1.04);
  return route;
}

function alongRoute(route,fraction,reverse){
  const distance=route.at(-1).length*fraction;
  let i=1;
  while(i<route.length-1&&route[i].length<distance)i++;
  const a=route[i-1],b=route[i],u=(distance-a.length)/(b.length-a.length);
  return {x:a.x+(b.x-a.x)*u,z:a.z+(b.z-a.z)*u,
    yaw:Math.atan2(b.x-a.x,b.z-a.z)+(reverse?Math.PI:0)};
}

const perLane=5;
export function cardPages(cards,page){
  const columns=['Doing','Blocked','Ready','Offline','Expired','Closed'].map(lane=>({
    lane,cards:cards.filter(c=>c.lane===lane)
  })).filter(c=>['Doing','Blocked','Ready'].includes(c.lane)||c.cards.length);
  const count=Math.max(1,...columns.map(c=>Math.ceil(c.cards.length/perLane)));
  const index=Math.max(0,Math.min(count-1,page));
  for(const column of columns){
    // Short columns keep their last page visible.
    const last=Math.max(0,Math.ceil(column.cards.length/perLane)-1);
    const start=Math.min(index,last)*perLane;
    column.visible=column.cards.slice(start,start+perLane);
  }
  return {columns,count,index};
}

export function office(stage,choose) {
  const renderer = new T.WebGLRenderer({antialias:true,alpha:true});
  renderer.setPixelRatio(Math.min(2,window.devicePixelRatio));
  renderer.shadowMap.enabled=true;
  renderer.shadowMap.type=T.PCFSoftShadowMap;
  stage.append(renderer.domElement);
  const scene=new T.Scene(), camera=new T.PerspectiveCamera(26,1,.1,130);
  const light=new T.DirectionalLight(0xfff0d7,2.36);
  light.position.set(-7,10,5);
  light.castShadow=true;
  light.shadow.mapSize.set(1024,1024);
  Object.assign(light.shadow.camera,{left:-10,right:10,bottom:-10,top:10});
  light.shadow.normalBias=.022;light.shadow.bias=-.0002;
  scene.add(light,new T.HemisphereLight(0xfff8ea,0xffdabd,1.63));
  const rim=new T.DirectionalLight(0xffe6ad,1.1);
  rim.position.set(1,4,-6);
  scene.add(rim);
  let motionTime=0;
  let room,people=[],yaw=.29,angle=.29,active=false,dirty=true,last=0;
  let paused=matchMedia('(prefers-reduced-motion: reduce)').matches;
  const pause=document.querySelector('#pause');
  function labelPause(){pause.textContent=paused?'Resume motion':'Pause motion'}
  labelPause();
  pause.onclick=()=>{paused=!paused;labelPause();dirty=true};
  document.querySelector('#rotate').onclick=()=>{yaw=-yaw;dirty=true};
  const cube=new T.BoxGeometry(),ball=new T.SphereGeometry(.5,16,12);
  const drum=new T.CylinderGeometry(.5,.5,1,16), mats=new Map();
  function group(parent,x,y,z) {
    const obj=new T.Group();
    obj.position.set(x,y,z);parent.add(obj);return obj;
  }
  function shape(geo,parent,color,x,y,z,w,h,d){
    if(!color.isMaterial&&!mats.has(color)) mats.set(color,new T.MeshStandardMaterial({color,roughness:.82}));
    const m=new T.Mesh(geo,color.isMaterial?color:mats.get(color));
    m.position.set(x,y,z);m.scale.set(w,h,d);m.castShadow=true;m.receiveShadow=true;
    parent.add(m);return m;
  }
  const box=(...a)=>shape(cube,...a), sphere=(...a)=>shape(ball,...a), cyl=(...a)=>shape(drum,...a);
  const kit=studioKit(shape,group,box,cyl,sphere);
  const {soft,bevel,shadow,oak}=kit;
  const ink=0x383430,cream=0xffe8bc,sage=0x63734a;
  let appearances=[];
  const skins=skinPicker(()=>{if(latest)update(latest)});
  let selected,page=0,speakers=[],meters=[];
  const pager=document.querySelector('#pager');
  function turnPage(step){
    if(trip)trip.finish();
    page+=step;
    panel.draw();
    dirty=true;
  }
  pager.querySelector('.prev').onclick=()=>turnPage(-1);
  pager.querySelector('.next').onclick=()=>turnPage(1);
  function select(selection){
    const redraw=selected?.type==='task'||selection?.type==='task';
    if(selection?.type==='task'&&selection!==selected&&panel){
      const card=latest.cards.find(c=>String(c.id)===selection.id);
      if(card&&!panel.slots.has(card.id)){
        const column=latest.cards.filter(c=>c.lane===card.lane);
        page=Math.floor(column.indexOf(card)/perLane);
      }
    }
    selected=selection;
    if(redraw&&panel&&!trip)panel.draw();
    for(const p of people){
      const on=selection?.type==='agent'&&selection.id===p.name;
      if(p.outline)p.outline.visible=on&&!p.standing;
      p.label.el.classList.toggle('selected',on);
    }
    dirty=true;
  }
  function pick(event){
    const rect=renderer.domElement.getBoundingClientRect();
    const ray=new T.Raycaster();
    ray.setFromCamera({
      x:2*(event.clientX-rect.left)/rect.width-1,
      y:1-2*(event.clientY-rect.top)/rect.height
    },camera);
    const targets=[];
    room.traverseVisible(obj=>{if(obj.isMesh)targets.push(obj)});
    for(const hit of ray.intersectObjects(targets,false)){
      if(hit.object===panel.face){
        const id=panel.cardAt(hit.uv);
        if(id&&event.type==='click')choose('task',id);
        return;
      }
      for(let obj=hit.object;obj;obj=obj.parent){
        const person=people.find(p=>p.body===obj||p.legs?.includes(obj)||p.station===obj);
        if(person){
          event.preventDefault();
          if(event.type==='contextmenu')skins.show(person.name);
          else choose('agent',person.name);
          return;
        }
        if(obj.userData.device){
          if(event.type==='click')choose('device',obj.userData.device);
          return;
        }
      }
    }
  }
  renderer.domElement.addEventListener('contextmenu',pick);
  renderer.domElement.addEventListener('click',pick);
  const tags=[];
  function tag(parent,text,x,y,z,color,element='button'){
    const el=document.createElement(element);
    el.className='desk-label';
    el.textContent=text;
    el.title=text;
    el.style.setProperty('--accent',color);
    stage.append(el);
    tags.push({el,anchor:group(parent,x,y,z),fullText:text});
  }
  function positionTags(w,h){
    const placed=[];
    const compact=people.length>6||w<620;
    stage.classList.toggle('compact',compact);
    const bounds=stage.getBoundingClientRect();
    for(const control of [pager,pause.parentNode,document.querySelector('#clock')]){
      if(control.hidden)continue;
      const r=control.getBoundingClientRect();
      placed.push({left:r.left-bounds.left,right:r.right-bounds.left,top:r.top-bounds.top,bottom:r.bottom-bounds.top});
    }
    const point=new T.Vector3();
    camera.updateMatrixWorld();
    function reserve(x,y,z,rx,ry){
      point.set(x,y,z).project(camera);
      const cx=(1+point.x)*w/2,cy=(1-point.y)*h/2;
      placed.push({left:cx-rx,right:cx+rx,top:cy-ry,bottom:cy+ry});
    }
    const unit=h/(2*Math.tan(camera.fov*Math.PI/360)*camera.position.length());
    const clock=clockHands[0].position;
    reserve(clock.x,clock.y,clock.z,unit*.68,unit*.68);
    for(const {x,y} of panel.slots.values())reserve(x,y,-depth/2+.195,unit*.85,unit*.18);
    reserve(0,3.8,-depth/2+.195,unit*panel.face.geometry.parameters.width/2,unit*.45);
    for(const p of people){
      const pos=p.head.getWorldPosition(point);
      reserve(pos.x,pos.y,pos.z,unit*.65,unit*.74);
    }
    // Give names first choice of space. A crowded speech bubble can be skipped.
    for(const {el,anchor} of tags){
      if(el.hidden)continue;
      anchor.getWorldPosition(point).project(camera);
      const width=el.offsetWidth,height=el.offsetHeight;
      const cx=(1+point.x)*w/2,cy=(1-point.y)*h/2;
      const clampX=x=>Math.round(Math.max(4,Math.min(w-width-4,x-width/2)));
      const clampY=y=>Math.round(Math.max(3,Math.min(h-height-4,y-height/2)));
      let left=clampX(cx),top=clampY(cy),cost=Infinity;
      function consider(x,y){
        const distance=Math.abs(x+width/2-cx)+Math.abs(y+height/2-cy)*1.6;
        if(distance>=cost)return;
        if(placed.some(p=>x<p.right+2&&x+width+2>p.left&&y<p.bottom+2&&y+height+2>p.top))return;
        left=x;top=y;cost=distance;
      }
      // Slide labels sideways before moving them away from their subject.
      for(const dy of [0,-1,1,-2,2,-3,3,-4,4]){
        for(const dx of [0,-.25,.25,-.5,.5,-.75,.75,-1,1]){
          consider(clampX(cx+dx*width),clampY(cy+dy*(height+3)));
        }
        if(cost<1)break;
      }
      if(!Number.isFinite(cost)){
        for(let y=4;y+height<h-4;y+=height+3){
          for(let x=4;x+width<w-4;x+=Math.max(8,Math.floor(width/3)))consider(x,y);
        }
      }
      const omit=el.dataset.type==='message'&&cost>Math.max(80,w*.19);
      el.style.visibility=omit?'hidden':'';
      if(omit)continue;
      el.style.left=left+'px';
      el.style.top=top+'px';
      placed.push({left,right:left+width,top,bottom:top+height});
    }
  }
  function plant(x,z,size=1,base=0){kit.plant(room,x,base,z,size)}
  let clockHands=[],lastTime,clockDirty=false;
  function wallClock(x,z){
    for(const [color,r,d] of [[ink,1.22,.16],[cream,1.11,.22]])cyl(room,color,x,3.15,z+d,r,.09,r).rotation.x=Math.PI/2;
    for(let i=0;i<12;i++){
      const mark=group(room,x,3.15,z+.28);
      mark.rotation.z=i*Math.PI/6;
      box(mark,ink,0,.465,0,.028,i%3?.06:.11,.015);
    }
    clockHands=[.265,.405,.435].map((len,i)=>{
      const hand=group(room,x,3.15,z+.3+.025*i);
      box(hand,i===2?0xc84020:ink,0,len/2,0,[.057,.04,.019][i],len,.014);
      return hand;
    });
    sphere(room,ink,x,3.15,z+.38,.08,.08,.04);
    setTime(lastTime||new Date());
  }
  function setTime(date){
    lastTime=date;
    const sec=date.getUTCSeconds(), min=date.getUTCMinutes()+sec/60;
    const turns=[(date.getUTCHours()+min/60)/12,min/60,sec/60];
    clockHands.forEach((h,i)=>h.rotation.z=-turns[i]*Math.PI*2);
    clockDirty=true;
  }
  function mug(parent,x,y,z){
    cyl(parent,cream,x,y,z,.2,.22,.2);
    cyl(parent,0x603824,x,y+.112,z,.16,.01,.16);
    box(parent,cream,x+.118,y,z,.07,.095,.044);
  }
  function espresso(x,z){
    const c=group(room,x,0,z);
    box(c,oak,0,.5,0,2.35,.96,.83);
    for(const side of [-1,1]){
      box(c,0x865437,side*.56,.49,.43,1.05,.82,.05);
      box(c,cream,side*.19,.68,.48,.06,.17,.04);
    }
    box(c,cream,0,1.02,0,2.48,.105,.95);
    box(c,0x9f4330,0,1.51,-.14,1.05,.91,.52);
    box(c,ink,0,1.43,.14,.86,.54,.11);
    box(c,0xc85634,0,1.88,.16,1.08,.32,.49);
    box(c,ink,0,1.13,.19,1.04,.08,.56);
    for(const s of [-1,1]){
      cyl(c,0xb7b9aa,.24*s,1.687,.27,.15,.135,.15);
      sphere(c,cream,.32*s,1.89,.412,.11,.11,.04);
      mug(c,.24*s,1.28,.27);
    }
    box(c,0x8ac9a5,0,1.89,.412,.33,.13,.025);
    cyl(c,0x56372c,0,2.165,-.035,.52,.28,.52);
    cyl(c,ink,0,2.31,-.035,.56,.05,.56);
    mug(c,-.87,1.19,.08);
  }
  function board(data,back){
    const base=group(room,0,2.55,back+.12);
    const span=wide?8.14:6.4;
    box(base,0x794622,0,0,0,span+.2,3.39,.12);
    for(const side of [-1,1])kit.lamp(room,side*span*.26,4.55,back+.49);
    const canvas=document.createElement('canvas');
    canvas.width=1600;canvas.height=700;
    const ctx=canvas.getContext('2d'),texture=new T.CanvasTexture(canvas);
    texture.colorSpace=T.SRGBColorSpace;
    const face=new T.Mesh(new T.PlaneGeometry(span,3.2),new T.MeshBasicMaterial({map:texture}));
    face.position.z=.075;base.add(face);
    const colors={Doing:['#d7e4ba','#7b964e'],Blocked:['#f4caba','#b75536'],Ready:['#f6dfa7','#d39b49'],
      Closed:['#d7e1d7','#87a07a'],Offline:['#d5d9de','#6a7480'],Expired:['#e4d3d0','#965b51']};
    const slots=new Map(),hits=[];
    function draw(exclude){
      hits.length=0;
      slots.clear();
      const {columns,count,index}=cardPages(data.cards,page);
      page=index;
      pager.hidden=count===1;
      pager.querySelector('span').textContent='Kanban '+(index+1)+' / '+count;
      pager.querySelector('.prev').disabled=index===0;
      pager.querySelector('.next').disabled=index===count-1;
      const boardLight=ctx.createLinearGradient(0,0,0,700);
      boardLight.addColorStop(0,'#fff7dd');boardLight.addColorStop(1,'#eadac0');
      ctx.fillStyle=boardLight;ctx.fillRect(0,0,1600,700);
      ctx.fillStyle='#402e1e';ctx.font='bold 59px system-ui';ctx.fillText('Kanban',112,76);
      ctx.lineWidth=7;ctx.strokeStyle='#493622';
      ctx.strokeRect(38,28,51,48);ctx.fillRect(51,30,6,45);ctx.fillRect(70,30,6,45);
      ctx.fillRect(38,42,50,5);
      const size=1560/columns.length;
      columns.forEach(({lane,cards,visible},i)=>{
        const x=20+i*size;
        ctx.fillStyle='#f0e6d6';ctx.fillRect(x,105,size-14,570);
        ctx.fillStyle=colors[lane][0];ctx.fillRect(x,105,size-14,84);
        ctx.fillStyle='#44362a';ctx.font='bold 47px system-ui';
        ctx.fillText((lane==='Doing'?'Working':lane)+' ('+cards.length+')',x+18,163,size-40);
        visible.forEach((card,j)=>{
          const y=202+j*93;
          slots.set(card.id,{x:((x+size/2)/1600-.5)*span,y:2.55+1.6-(y+39)*3.2/700});
          if(card.id===exclude)return;
          ctx.fillStyle='#cebc9f';ctx.beginPath();ctx.roundRect(x+12,y+5,size-38,79,12);ctx.fill();
          ctx.fillStyle=selected?.type==='task'&&selected.id===String(card.id)?'#ffe4aa':'#fffaf0';
          ctx.beginPath();ctx.roundRect(x+12,y,size-38,79,12);ctx.fill();
          ctx.fillStyle=colors[lane][1];ctx.fillRect(x+18,y+14,9,51);
          ctx.fillStyle='#392d24';ctx.font='600 46px system-ui';
          let title=card.title;
          title=title.slice(0,35);
          while(title.length>1&&ctx.measureText(title+'…').width>size-72)title=title.slice(0,-1);
          ctx.fillText(title+(title===card.title?'':'…'),x+38,y+55);
          hits.push({x,y,id:card.id,size});
        });
      });
      texture.needsUpdate=true;
    }
    function cardAt(uv){
      const x=uv.x*1600,y=(1-uv.y)*700;
      return hits.find(h=>x>=h.x&&x<h.x+h.size&&y>=h.y&&y<h.y+82)?.id;
    }
    draw();
    return {face,cardAt,draw,slots,dispose(){texture.dispose();face.geometry.dispose();face.material.dispose()}};
  }
  function coffee(person,x,z,side,index){
    const g=group(room,x,0,z);
    g.rotation.y=side*.92;g.scale.setScalar(1.13);
    g.add(person.body);
    person.body.position.set(0,.66,0);
    const cup=group(person.body,0,0,0);
    const handleLeft=group(cup,0,0,0);
    handleLeft.rotation.y=Math.PI;
    mug(handleLeft,0,0,0);
    const bubble=group(g,0,2.42,.26);
    sphere(bubble,cream,0,0,0,.71,.34,.28);
    for(let j=-1;j<2;j++)sphere(bubble,ink,j*.14,0,.132,.066,.066,.066);
    bubble.visible=false;
    Object.assign(person,{standing:g,cup,bubble,side,index});
  }

  const shoulder=new T.Vector3(-.327,.59,.04);
  const forearm=new T.Vector3(0,.021,.449);
  const forearmAxis=forearm.clone().normalize(),up=new T.Vector3(0,1,0);
  const reach=new T.Vector3(),bend=new T.Vector3(),wrist=new T.Vector3();
  function drink(p,lift){
    const pose=sipPose(lift);
    p.cup.position.set(pose.x,pose.y,pose.z);
    p.cup.rotation.x=pose.tilt;
    // Solve the elbow from fixed shoulder and wrist positions. Bend down and out.
    wrist.set(pose.x-.168,pose.y-.018,pose.z);
    reach.subVectors(wrist,shoulder);
    const span=reach.length(),upperLength=.34;
    reach.normalize();
    const along=(span*span+upperLength*upperLength-forearm.lengthSq())/(2*span);
    bend.set(-.6,-1,0);
    bend.addScaledVector(reach,-bend.dot(reach)).normalize();
    const arm=p.hands[0];
    arm.position.copy(shoulder).addScaledVector(reach,along)
      .addScaledVector(bend,Math.sqrt(Math.max(0,upperLength*upperLength-along*along)));
    arm.quaternion.setFromUnitVectors(forearmAxis,reach.subVectors(wrist,arm.position).normalize());
    p.sleeve.position.lerpVectors(shoulder,arm.position,.5);
    p.sleeve.quaternion.setFromUnitVectors(up,reach.subVectors(shoulder,arm.position).normalize());
  }

  let panel,trip;
  function startTrip(person,from,to,id,back,plan){
    const body=person.body, parent=body.parent;
    stage.dataset.moving=String(id);
    const seat=person.standing?.position??person.station.position;
    const origin=body.getWorldPosition(new T.Vector3());
    const seatYaw=(person.standing??person.station).rotation.y;
    const outbound=officeRoute(plan,seat,!!person.standing,from.x);
    const inbound=officeRoute(plan,seat,!!person.standing,to.x);
    const walk=Math.max(1.65,Math.min(3.8,Math.max(outbound.at(-1).length,inbound.at(-1).length)/5));
    const walker=group(room,outbound[0].x,0,outbound[0].z);
    const original=body.position.clone(),originalTilt=body.rotation.x;
    const label=person.label;
    const labelStart=label.anchor.position.clone();
    walker.add(body);body.position.set(0,.84,0);
    person.seated.forEach(o=>o.visible=false);
    if(person.standing)person.standing.visible=false;
    const legs=[-1,1].map(side=>{
      const leg=group(walker,side*.17,.89,0);
      box(leg,ink,0,-.38,0,.235,.77,.26);
      box(leg,0x493326,0,-.78,.06,.25,.14,.38);
      return leg;
    });
    if(person.skin?.part==='body')for(const leg of legs)leg.visible=false;
    const card=box(room,0xf7c253,0,0,0,.82,.345,.033);
    card.visible=false;
    const targetZ=outbound.at(-1).z;
    if(person.cup){
      person.cup.visible=false;
      person.hands[0].position.set(-.336,.32,.158);
      person.hands[0].rotation.set(0,.32,0);
      person.sleeve.position.set(-.327,.446,.09);
      person.sleeve.rotation.set(-.44,0,0);
    }
    let picked=false,placed=false;
    function finish(){
      parent.add(body);body.position.copy(original);body.rotation.x=originalTilt;
      if(person.standing){person.standing.visible=true;person.cup.visible=person.skin?.part!=='body';}
      person.seated.forEach(o=>o.visible=person.skin?.part!=='body');
      room.remove(walker,card,trip.note);label.anchor.position.copy(labelStart);
      delete stage.dataset.moving;
      panel.draw();trip=null;dirty=true;
    }
    const start=performance.now();
    trip={person,finish,step(t){
      const rise=.36;
      const elapsed=(t-start)/1000;
      const total=2*(walk+rise)+1.9;
      if(elapsed>=total||paused||!active){finish();return}
      const seconds=Math.max(0,Math.min(elapsed-rise,total-2*rise));
      const atWall=seconds-walk;
      const smooth=n=>n*n*(3-2*n);
      const mix=(a,b,f)=>a+(b-a)*smooth(f);
      const v=Math.min(1,Math.max(0,(atWall-.2)/1.4));
      const destX=mix(from.x,to.x,v);
      const going=atWall<0,returning=atWall>1.9;
      const {x,z,yaw}=going?alongRoute(outbound,seconds/walk,false):
        returning?alongRoute(inbound,1-(atWall-1.9)/walk,true):{x:destX,z:targetZ,yaw:Math.PI};
      const stride=Math.sin(seconds*13);
      const stepOut=Math.min(1,elapsed/rise,(total-elapsed)/rise);
      walker.position.set(mix(origin.x,x,stepOut),.04*Math.abs(stride),mix(origin.z,z,stepOut));
      const turn=Math.atan2(Math.sin(yaw-seatYaw),Math.cos(yaw-seatYaw));
      walker.rotation.y=seatYaw+turn*smooth(stepOut);
      const seated=stepOut<.54;
      person.seated.forEach(o=>o.visible=seated&&person.skin?.part!=='body');
      legs.forEach(o=>o.visible=!seated&&person.skin?.part!=='body');
      legs.forEach((leg,j)=>leg.rotation.x=(j?1:-1)*stride*(going||returning?.46:.12));
      body.rotation.x=.025;
      person.head.rotation.set(-.12,0,0);
      const reach=Math.min(1,Math.max(0,(atWall+.4)*2.5),Math.max(0,(2.25-atWall)*2.5));
      person.hands.forEach((arm,j)=>arm.rotation.x=1.18-reach*(j?1.6:.56));
      if(atWall>=.15&&!picked){trip.note.visible=false;picked=true}
      if(atWall>=1.68&&!placed){panel.draw();placed=true}
      card.visible=picked&&!placed;
      card.position.set(destX,mix(from.y,to.y,v),back+.34+.16*Math.sin(v*Math.PI));
      label.anchor.position.set(walker.position.x,2.95,walker.position.z);
      dirty=true;
    }};
  }


  function desk(x,z,a,spot){
    const d=group(room,x,0,z);d.rotation.y=-.12;d.scale.setScalar(1.12);
    shadow(d,.08,.008,-.02,3.55,3.11);
    const outline=box(d,kit.selection,0,.037,-.1,2.77,.028,2.36);
    outline.visible=false;
    box(d,0x99936c,0,.055,-.1,2.58,.04,2.15);
    box(d,0x80815a,0,.077,-.1,2.42,.012,1.99);
    shadow(d,0,.089,.02,2.95,1.95);
    bevel(d,oak,0,.79,.19,2.08,.15,1);
    bevel(d,0x9b6236,0,.69,.19,1.9,.12,.87);
    for(const side of [-1,1]){
      bevel(d,oak,side*.83,.4,.19,.21,.8,.86);
      shadow(d,side*.83,.093,.19,.57,1.28);
    }
    const typing=!spot&&a?.mode==='editing';
    const watching=!spot&&a&&['monitoring','running','preparing','scoring'].includes(a.mode);
    const reading=!spot&&a?.mode==='reading';
    box(d,ink,0,1.04,.47,.07,.35,.08);
    box(d,ink,0,.89,.47,.44,.05,.22);
    bevel(d,0x413e39,0,1.33,.49,1.04,.64,.105);
    bevel(d,0x373632,0,1.31,.545,.27,.15,.032);
    shadow(d,0,.869,.41,1.15,.54);
    box(d,typing||watching||reading?0x284952:0x505054,0,1.33,.44,.98,.58,.025);
    if(watching){
      for(let k=0;k<8;k++){
        const h=.09+.31*Math.abs(Math.sin(k*1.14+.7));
        box(d,0x84e3cd,-.36+k*.103,1.12+h/2,.418,.06,h,.01);
      }
    }else if(reading){
      for(let k=0;k<5;k++)box(d,0xbce0f7,-.04,1.52-k*.09,.418,.72-k%2*.16,.033,.01);
    }else if(!spot&&a?.mode==='waiting'){
      for(let k=-1;k<=1;k++)sphere(d,0xffcb70,.14*k,1.33,.418,.07,.07,.04);
    }
    if(typing)for(let k=0;k<5;k++)box(d,k%2?0x8dd6ac:0xf9cb72,-.16+k%3*.065,1.58-k*.094,.418,.48-k*.042,.035,.01);
    box(d,0xbfc4b7,0,.893,.01,.68,.045,.24);
    for(let j=0;j<3;j++)box(d,0x666569,0,.919,-.06+j*.068,.61,.009,.025);
    mug(d,.78,.976,.39);
    shadow(d,.78,.87,.36,.51,.5);
    kit.plant(d,-.77,.87,.48,.27,cream);
    const chair=group(d,0,0,-.65);
    cyl(chair,ink,0,.28,0,.105,.52,.105);
    box(chair,ink,0,.1,0,.71,.075,.09);box(chair,ink,0,.1,0,.09,.075,.71);
    box(chair,0x71442b,0,.57,0,.76,.14,.71);
    box(chair,0x71442b,0,.96,-.36,.74,.85,.13);
    for(let k=0;k<3;k++){
      const book=box(d,[0x556b56,0xefddb6,0xb86536][k],-.74,.905+.075*k,-.015,.39,.069,.38);
      book.rotation.y=.12*k;
    }
    return {station:d,chair,outline,typing,x,z};
  }

  function occupant(a,spot,desk){
    const i=appearances.indexOf(a.name);
    const {station,chair,outline,typing,x,z}=desk;
    const {shirt,hat,cut,glasses,skin,hair}=avatarStyle(i);
    const body=group(chair,0,.64,0);
    soft(body,shirt,0,.36,0,.76,.9,.61);
    const head=group(body,0,1.03,0);
    // Keep the front of the face at z=.33 so sipping still meets the lip.
    soft(head,skin,0,.06,-.105,1.02,.81,.87);
    soft(head,hair,0,.15,-.285,1.075,.85,.66);
    if(cut==='hair'){
      soft(head,hair,0,.4,-.085,1.09,.49,.95);
      for(const side of [-1,1])soft(head,hair,side*.4,.26,.23,.26,.35,.29);
      soft(head,hair,-.17,.35,.31,.52,.28,.22).rotation.z=.22;
    }else if(cut==='beret'){
      soft(head,hat,0,.27,-.055,1.14,.18,1.02);
      soft(head,hat,.075,.48,-.07,1.26,.43,1.07).rotation.z=-.16;
      sphere(head,hat,.02,.69,-.04,.13,.14,.13);
    }else{
      soft(head,hat,0,.39,-.06,1.125,.61,1.03);
      if(cut==='cap'){
        soft(head,hat,0,.691,-.065,.124,.085,.124);
        bevel(head,hat,0,.314,.361,.93,.069,.365).rotation.x=-.14;
      }else{
        soft(head,hat,0,.259,-.055,1.17,.169,1.065);
        sphere(head,cream,0,.735,-.065,.22,.21,.22);
      }
    }
    soft(head,ink,0,.349,-.119,1.196,.762,.165);
    if(glasses)box(head,ink,0,.053,.359,.11,.033,.036);
    const hands=[], seated=[],sleeves=[];
    for(const side of [-1,1]){
      const ear=group(head,side*.52,.015,-.09);
      soft(ear,ink,0,0,0,.189,.43,.365);
      soft(ear,shirt,side*.057,0,0,.17,.35,.30);
      soft(ear,ink,side*.128,0,0,.043,.235,.213);
      soft(head,0x2d1f17,.21*side,.052,.334,.084,.173,.05);
      if(glasses){
        for(const sign of [-1,1]){
          bevel(head,ink,side*.21,.046+sign*.141,.371,.342,.035,.038);
          bevel(head,ink,side*.21+sign*.154,.046,.371,.035,.30,.038);
        }
      }
      sphere(head,0xf3a873,.33*side,-.053,.3,.091,.044,.031);
      seated.push(soft(body,ink,.187*side,.02,.28,.285,.28,.63));
      seated.push(soft(body,ink,.187*side,-.2,.51,.246,.56,.27));
      seated.push(soft(body,0x61412b,.187*side,-.46,.57,.269,.18,.4));
      const sleeve=sphere(body,shirt,side*.327,.446,.09,.275,.48,.29);
      sleeve.rotation.x=-.44;
      sleeves.push(sleeve);
      const arm=group(body,side*.336,.32,.158);
      sphere(arm,shirt,0,.02,.18,.218,.204,.5);
      sphere(arm,skin,0,.021,.449,.186,.16,.206);
      arm.rotation.y=-side*.32;
      hands.push(arm);
    }
    const person={station,outline,body,head,hands,seated,sleeve:sleeves[0],typing,phase:2.1*i,name:a.name,chatting:a.chatting,mode:a.mode,caption:a.label};
    people.push(person);
    const title=a.name+(a.title?' · '+a.title:'');
    if(spot)coffee(person,...spot);
    const [tx,tz]=spot?[spot[0],spot[1]]:[x+.09,z-.66];
    if(a.quote){
      tag(room,a.quote.text,tx,3.83,tz,cream);
      person.quote=tags.at(-1);
      person.quote.el.classList.add('quote');
      person.quote.el.dataset.type='message';
      person.quote.el.dataset.key=a.quote.id;
    }
    const accent={waiting:'#b6542d',quiet:'#817360',reserved:'#bc852a',reading:'#477ea2',
      monitoring:'#1a827d',running:'#1a827d',coffee:'#a97338',talking:'#a97338'};
    tag(room,title,tx,3.1,tz,accent[a.mode]||'#2f6955');
    person.label=tags.at(-1);
    person.label.el.dataset.activity=a.mode==='editing'?'typing':a.mode;
    if(a.chatting)person.label.el.dataset.conversation='true';
  }
  function rack(x,z,d){
    const m=group(room,x,0,z);m.scale.setScalar(1.22);
    m.userData.device=d.name;
    shadow(m,0,.012,.05,2.2,1.69);
    bevel(m,0x433e38,0,.81,0,1.16,1.63,.93);
    for(let k=0;k<8;k++)box(m,oak,.577,.81,k*.105-.37,.065,1.47,.05);
    const lamps=[];
    const color={loaded:0x83efac,unowned:0xff905d,handoff:0x92d8ff,locked:0xf9cb72,reserved:0xf9cb72};
    for(let i=0;i<4;i++){
      box(m,0x566367,0,.24+.35*i,.452,1,.265,.06);
      box(m,0x242b2c,-.12,.24+.35*i,.49,.59,.08,.04);
      const lit=d.sample?Math.ceil(d.sample.busy/25):0;
      const tint=d.transfer?0x8be4ff:i<lit?color[d.signal]??0x9fe681:
        i===0 && d.signal!=='loaded'?color[d.signal]??0x919ca4:0x404c50;
      lamps.push(sphere(m,tint,.365,.24+.35*i,.49,.09,.09,.06));
    }
    if(d.transfer)meters.push(lamps);
    const load=d.sample?d.sample.busy+'%':'';
    const title=d.transfer?d.transfer.sender+' → '+d.transfer.recipient:
      [d.name,load,d.display].filter(Boolean).join(' · ');
    tag(room,title,x+.73,.89,z+.63,d.busy?'#774621':'#444948');
    const label=tags.at(-1).el;
    label.dataset.signal=d.signal;
    if(d.transfer)label.dataset.transfer='true';
    label.dataset.type='device';
    label.dataset.key=d.name;
  }
  const zoom=document.querySelector('#zoom');
  zoom.oninput=()=>{dirty=true};
  document.querySelector('#fit').onclick=()=>{zoom.value=100;dirty=true};
  let windows,width=10,depth=7,latest,wide,lounges=1,seats=[null,null,null];
  const landscape=()=>stage.clientWidth/stage.clientHeight>1.22;
  function update(data){
    const previous=latest;
    const before=panel?.slots;
    if(trip)trip.finish();
    panel?.dispose();
    latest=data;
    wide=landscape();
    if(room){
      for(const {el} of tags.splice(0))el.remove();
      scene.remove(room);
    }
    room=group(scene,0,0,0);people=[];meters=[];
    const guests=pairGuests(data.agents.filter(a=>a.mode==='coffee'||a.mode==='talking'));
    // A visitor who arrives in the lounge needs a desk only after starting work.
    // Once assigned, keep the same desk even while the owner steps away.
    // Keep an agent's look when they move between the desk and the lounge.
    appearances=assignSeats(appearances,data.agents);
    seats=assignSeats(seats,data.agents.filter(a=>!guests.includes(a)||seats.includes(a.name)));
    const occupants=new Map(data.agents.map(a=>[a.name,a]));
    stage.dataset.desks=String(seats.length);
    lounges=Math.max(lounges,Math.ceil(guests.length/2));
    const plan=floorPlan(seats.length,lounges,data.devices.length,wide);
    ({width,depth}=plan);
    const {centers,stations,racks}=plan;
    const extent=Math.max(10,Math.hypot(width,depth)/2+1);
    Object.assign(light.shadow.camera,{left:-extent,right:extent,bottom:-extent,top:extent});
    light.shadow.camera.updateProjectionMatrix();
    const back=-depth/2,left=-width/2;
    box(room,oak,0,-.17,0,width+.14,.3,depth+.14);
    box(room,kit.floor,0,-.025,0,width,.05,depth);
    box(room,0xe6cfb0,0,2.55,back,width,5.1,.14);
    box(room,oak,0,.13,back+.08,width,.26,.08);
    box(room,oak,0,5.08,back,width+.14,.13,.22);
    shadow(room,0,.005,back+.11,width,1.8);
    windows=kit.windows(room,left,depth);
    // Warm pools of light on plaster and the wall under the bookcase.
    for(const side of [-1,1])kit.decal(room,kit.glow,side*2,4.23,back+.09,2.4,1.85,true);
    kit.decal(room,kit.glow,left+2.35,2.61,back+.093,2.88,3.54,true);
    const shelf=wide?2.3:2.05;
    box(room,oak,left+shelf,2.79,back+.38,1.62,.12,.58);
    plant(left+shelf-.35,back+.42,.76,2.85);
    for(let i=0;i<4;i++)box(room,[sage,cream,ink,oak][i],left+shelf+.14+i*.155,3.17,back+.42,.14,.64,.31);
    cyl(room,0x675441,left+shelf+.43,1.47,back+.77,.085,.9,.085);
    cyl(room,kit.lampLight,left+shelf+.43,1.96,back+.77,.53,.45,.53);
    kit.decal(room,kit.glow,left+shelf+.43,1.94,back+1.07,1.48,1.54,true);
    espresso(left+shelf-.51,back+.85);

    plant(left+.66,back+5.84,.87);
    plant(left+.72,back+6.96,.68);
    plant(width/2-.66,back+5.9,.92);
    const front=depth/2;
    for(let i=0;i<Math.floor(width/.53);i++){
      box(room,oak,left+.3+i*.53,.32,front,.086,.74,.1);
    }
    bevel(room,oak,0,.73,front,width,.14,.23);
    for(const side of [-1,1]){
      box(room,oak,side*(width/2-.08),.86,front,.19,1.75,.22);
      plant(side*(width/2-.79),front-.6,1.12);
    }
    panel=board(data,back);
    const book=width/2-(wide?1.04:.96);
    if(wide){
      box(room,oak,book,1.49,back+.19,1.96,3,.32);
      for(const side of [-1,1])box(room,oak,book+side*.94,1.5,back+.41,.115,3,.78);
      for(let i=0;i<=4;i++)box(room,oak,book,.29+i*.66,back+.45,1.95,.105,.76);
      for(let k=0;k<4;k++){
        box(room,0x64402c,book,.39+k*.66,back+.56,1.76,.55,.09);
        for(let j=0;j<8;j++){
          const h=.29+((k+4)*j%5)*.045;
          box(room,[cream,sage,0xdb8b43,0x983f27,0x608893][(k+j)%5],book-.71+j*.186,.125+k*.66+h/2,back+.62,.145,h,.23);
        }
      }
      plant(book,back+.34,.76,3);
    }
    if(wide)plant(left+.91,back+1.97,.75);
    plant(width/2-1.87,depth/2-.51,.72);
    wallClock(wide?book-1.83:width/4+1.65,back);
    for(const {x,z} of centers){
      cyl(room,0xc9945f,x,.025,z,5.44,.04,3.61);
      cyl(room,kit.weave,x,.051,z,5.3,.02,3.49);
      shadow(room,x,.07,z,2.42,2.05);
      for(const dx of [-.32,.32])for(const dz of [-.32,.32])cyl(room,oak,x+dx,.41,z+dz,.12,.68,.12);
      cyl(room,oak,x,.79,z,1.53,.145,1.53);
      plant(x+.19,z-.19,.34,.87);
      for(let j=0;j<2;j++)box(room,j?0xb58a52:0x535f55,x-.16,.904+j*.064,z+.18,.53,.06,.36).rotation.y=-.17+j*.29;
      for(const side of [-1,1]){
        const seat=group(room,x+side*1.59,0,z);
        seat.rotation.y=-side*.92;
        shadow(seat,0,.072,0,2.69,2.48);
        seat.scale.setScalar(1.17);
        cyl(seat,0x974930,0,.31,0,1.18,.54,1.15);
        cyl(seat,0xd58052,0,.58,0,1.19,.15,1.17);
        soft(seat,0xb85b36,0,.82,-.42,1.32,1.12,.54);
        for(const arm of [-1,1])soft(seat,0xce7046,arm*.53,.71,0,.35,.54,1.14);
      }
    }
    data.devices.forEach((v,i)=>rack(racks[i].x,racks[i].z,v));
    seats.forEach((name,i)=>{
      const a=occupants.get(name);
      const visiting=guests.includes(a);
      const {x,z}=stations[i];
      const station=desk(x,z,a,visiting);
      if(a&&!visiting)occupant(a,null,station);
    });
    guests.forEach((a,n)=>{
      const side=n%2?-1:1;
      const {x,z}=centers[Math.floor(n/2)];
      const spot=[x-side*1.59,z,side,n];
      occupant(a,spot,{chair:room});
    });
    speakers=people.filter(p=>p.quote);
    skins.sync(people);
    for(const p of people){
      const name=document.createElement('span');
      name.textContent=p.name;
      p.label.el.replaceChildren(name,' · '+p.caption);
      p.label.el.title=p.label.fullText+' · Right-click to change skin';
      p.label.el.setAttribute('aria-label',p.label.fullText);
      p.label.el.dataset.type='agent';
      p.label.el.dataset.key=p.name;
    }
    tags.sort((a,b)=>Number(!!b.el.dataset.activity)-Number(!!a.el.dataset.activity));
    select(selected);
    if(previous && previous!==data && active && !paused){
      for(const card of data.cards){
        const old=previous.cards.find(c=>c.id===card.id);
        const actor=people.find(p=>p.name.toLowerCase()===card.agent?.toLowerCase());
        if(old && old.lane!==card.lane && !['Offline','Expired'].includes(card.lane) && actor && before.has(card.id) && panel.slots.has(card.id)){
          panel.draw(card.id);
          const origin=before.get(card.id);
          const note=box(room,0xf7c253,origin.x,origin.y,back+.24,.82,.345,.033);
          startTrip(actor,origin,panel.slots.get(card.id),card.id,back,plan);
          trip.note=note;
          break;
        }
      }
    }
    dirty=true;
  }
  new ResizeObserver(()=>{
    if(latest && wide!==landscape())update(latest);
    dirty=true;
  }).observe(stage);
  function frame(t){
    requestAnimationFrame(frame);
    const anim=!paused&&active&&(meters.length||people.some(p=>p.mode!=='quiet'||p.quote||p.skin?.clips.size));
    if(document.hidden||(!dirty&&!anim&&!clockDirty&&!trip)||t-last<1000/24)return;
    const elapsed=!paused&&active?Math.min(100,t-last):0;
    motionTime+=elapsed;
    last=t;clockDirty=false;
    trip?.step(t);
    for(const lamps of meters)lamps.forEach((lamp,i)=>{
      const pulse=1+.8*Math.max(0,Math.sin(motionTime*.008-i*1.4));
      lamp.scale.set(.09*pulse,.09*pulse,.06);
    });
    if(dirty){
      if(!windows)return;
      angle=paused?yaw:angle+(yaw-angle)*.18;
      dirty=Math.abs(yaw-angle)>.002;
      const w=stage.clientWidth,h=stage.clientHeight,aspect=w/h;
      if(!w||!h){dirty=true;return}
      if(renderer.domElement.clientWidth!==w||renderer.domElement.clientHeight!==h||renderer.getSize(new T.Vector2()).x!==w||renderer.getSize(new T.Vector2()).y!==h)renderer.setSize(w,h,false);
      const crowded=seats.length>6||lounges>2;
      const distance=Math.max(21,depth*2.2);
      const yawAngle=angle*(crowded ? .55 : .86);
      const targetY=crowded?1.2:1.62;
      camera.position.set(distance*Math.sin(yawAngle),targetY+distance*(crowded ? .77 : .49),distance*Math.cos(yawAngle));
      camera.lookAt(0,targetY,0);
      const framing=crowded?Math.max((width*1.04+depth*.08)/aspect,depth*.61+width*.075+3.65)
        :Math.max((width+.6)/aspect,depth*.4+width*.09+3.79);
      const span=framing*100/Number(zoom.value);
      camera.far=Math.max(130,distance*2);
      camera.aspect=aspect;
      camera.fov=T.MathUtils.radToDeg(2*Math.atan(span/(2*camera.position.length())));
      windows.position.x=angle>0?-width/2:width/2;
      windows.rotation.y=angle>0?Math.PI/2:-Math.PI/2;
      camera.updateProjectionMatrix();
      positionTags(w,h);
    }
    for(const p of people){
      if(p.quote){
        const turn=Math.floor(motionTime/3500);
        const speaking=speakers[turn%speakers.length]===p;
        const visible=p!==trip?.person&&speaking;
        if(p.quote.el.hidden===visible){p.quote.el.hidden=!visible;dirty=true}
      }
      if(p.skin){
        const state=p===trip?.person?'walk':p.standing?(p.chatting?'talk':'coffee'):p.typing?'typing':'idle';
        animateSkin(p,state,elapsed/1000);
        if(p.skin.part==='body'){
          if(p.bubble){
            p.bubble.visible=!p.quote&&active&&state==='talk'&&(Math.floor(motionTime/1700)+p.index)%2===0;
            p.bubble.rotation.y=-p.standing.rotation.y;
          }
          continue;
        }
      }
      if(p===trip?.person)continue;
      const phase=motionTime*.009+p.phase;
      if(p.standing){
        const talking=active&&p.chatting;
        const sip=Math.max(0,Math.sin(phase*.14))**4;
        const speaking=talking&&sip<.3&&(Math.floor(motionTime/1700)+p.index)%2===0;
        p.bubble.visible=speaking&&!p.quote;
        p.bubble.rotation.y=-p.standing.rotation.y;
        p.head.rotation.y=.12*Math.sin(phase*.21)*(1-sip);
        p.head.rotation.x=(speaking?.11:.052)*Math.sin(phase*.69)*(1-sip);
        drink(p,sip);
        p.hands[1].rotation.x=speaking?.35+.32*Math.sin(phase):1;
        continue;
      }
      const on=p.typing&&active;
      const waiting=p.mode==='waiting'||p.mode==='quiet';
      const scan=p.mode==='reading'?.32:.12;
      p.body.rotation.x=waiting?-.13:on?0:-.045;
      p.head.rotation.y=waiting?.3+.1*Math.sin(phase*.1):scan*Math.sin(phase*.22);
      p.head.rotation.x=waiting?-.05:on?.18+.045*Math.sin(phase):.08+.05*Math.sin(phase*.11);
      // The wrist stays above the key tops even at the bottom of a stroke.
      p.hands.forEach((hand,i)=>hand.rotation.x=on?stroke(phase,i):.75);
    }
    renderer.render(scene,camera);
  }
  requestAnimationFrame(frame);
  return {update,setTime,select,skin:skins.show,connected(value){active=value;dirty=true}};
}
