import * as T from './vendor/three.module.min.js';

export function office(stage) {
  const renderer = new T.WebGLRenderer({antialias:true,alpha:true});
  renderer.setPixelRatio(Math.min(2,window.devicePixelRatio));
  renderer.shadowMap.enabled=true;
  renderer.shadowMap.type=T.PCFSoftShadowMap;
  stage.append(renderer.domElement);
  const scene=new T.Scene(), camera=new T.OrthographicCamera(-7,7,5,-5,.1,100);
  const light=new T.DirectionalLight(0xffedd7,2.1);
  light.position.set(6,12,8);
  light.castShadow=true;
  light.shadow.mapSize.set(1024,1024);
  Object.assign(light.shadow.camera,{left:-10,right:10,bottom:-10,top:10});
  light.shadow.normalBias=.018;
  scene.add(light,new T.HemisphereLight(0xfff4e3,0xffd0b1,1.95));
  let room,people=[],yaw=.36,angle=.36,active=false,dirty=true,last=0;
  let paused=matchMedia('(prefers-reduced-motion: reduce)').matches;
  const pause=document.querySelector('#pause');
  function labelPause(){pause.textContent=paused?'Resume motion':'Pause motion'}
  labelPause();
  pause.onclick=()=>{paused=!paused;labelPause();dirty=true};
  document.querySelector('#rotate').onclick=()=>{yaw=yaw>.1?-.38:.36;dirty=true};
  const cube=new T.BoxGeometry(),ball=new T.SphereGeometry(.5,16,12);
  const drum=new T.CylinderGeometry(.5,.5,1,16), mats=new Map();
  function group(parent,x,y,z) {
    const obj=new T.Group();
    obj.position.set(x,y,z);parent.add(obj);return obj;
  }
  function shape(geo,parent,color,x,y,z,w,h,d){
    if(!mats.has(color)) mats.set(color,new T.MeshStandardMaterial({color,roughness:.82}));
    const m=new T.Mesh(geo,mats.get(color));
    m.position.set(x,y,z);m.scale.set(w,h,d);m.castShadow=true;m.receiveShadow=true;
    parent.add(m);return m;
  }
  const box=(...a)=>shape(cube,...a), sphere=(...a)=>shape(ball,...a), cyl=(...a)=>shape(drum,...a);
  const ink=0x343338,oak=0xb87341,cream=0xffe8bc,sage=0x59866c;
  const palette=[0xc96143,0x437771,0xcb8b2f,0x596884,0x885467,0x709448];
  function tag(parent,text,x,y,z,color){
    const c=document.createElement('canvas');c.width=512;c.height=88;
    const g=c.getContext('2d');g.font='600 40px system-ui';g.textAlign='center';
    g.fillStyle=color;g.beginPath();g.roundRect(0,0,512,88,36);g.fill();
    g.fillStyle='white';g.fillText(text,256,58,468);
    const map=new T.CanvasTexture(c);map.colorSpace=T.SRGBColorSpace;
    const sprite=new T.Sprite(new T.SpriteMaterial({map,depthTest:false,depthWrite:false}));
    sprite.position.set(x,y,z);sprite.scale.set(2.44,.42,1);sprite.renderOrder=10;
    parent.add(sprite);
  }
  function plant(x,z,size=1,base=0){
    const p=group(room,x,base,z);p.scale.setScalar(size);
    cyl(p,0xb85737,0,.24,0,.56,.47,.56);
    cyl(p,0xe68c63,0,.45,0,.64,.12,.64);
    cyl(p,0x62402e,0,.52,0,.52,.02,.52);
    for(let i=0;i<9;i++){
      const branch=group(p,0,.5,0);branch.rotation.y=i*2.4;
      sphere(branch,[0x427757,0x739650,0x326c54][i%3],.19,.46+i*.035,0,.32,1+i*.054,.18).rotation.z=-.42+i*.028;
    }
  }
  function desk(x,z,a,i){
    const d=group(room,x,0,z);d.rotation.y=-.83;
    box(d,oak,0,.81,.19,1.95,.11,.93);
    for(const side of [-1,1]){
      box(d,0x663f2c,side*.83,.4,.19,.09,.8,.82);
      box(d,ink,side*.83,.06,.19,.15,.09,.94);
    }
    const typing=a.status==='Working';
    box(d,ink,0,1.04,.47,.07,.35,.08);
    box(d,ink,0,.89,.47,.44,.05,.22);
    box(d,0x3f4547,0,1.38,.49,1.07,.69,.085);
    box(d,typing?0x284952:0x505054,0,1.38,.44,1,.6,.025);
    if(typing)for(let k=0;k<5;k++)box(d,k%2?0x8dd6ac:0xf9cb72,-.16+k%3*.065,1.58-k*.094,.418,.48-k*.042,.035,.01);
    box(d,0xbfc4b7,0,.893,.01,.68,.045,.24);
    for(let j=0;j<3;j++)box(d,0x666569,0,.919,-.06+j*.068,.61,.009,.025);
    cyl(d,cream,.72,1.0,.38,.2,.26,.2);cyl(d,0x68351a,.72,1.135,.38,.16,.012,.16);
    const chair=group(d,0,0,-.65);
    cyl(chair,ink,0,.28,0,.105,.52,.105);
    box(chair,ink,0,.1,0,.71,.075,.09);box(chair,ink,0,.1,0,.09,.075,.71);
    box(chair,0x485453,0,.57,0,.76,.14,.71);
    box(chair,0x485453,0,.96,-.36,.74,.85,.13);
    const shirt=palette[i%palette.length],skin=[0xbd7953,0xf2bc8a,0xe8a677,0x92573e][i%4];
    const hair=[0x3a2521,0x8a4c26,0x281e25,0x422c2a][i%4];
    const body=group(chair,0,.64,0);
    sphere(body,shirt,0,.37,0,.72,.93,.62);
    const head=group(body,0,1.03,0);
    sphere(head,skin,0,0,0,.69,.72,.68);
    sphere(head,hair,0,.17,-.045,.76,.52,.74);
    sphere(head,hair,0,.03,-.17,.735,.64,.48);
    if(i%2)sphere(head,hair,0,.39,-.21,.36,.34,.38);
    const hands=[];
    for(const side of [-1,1]){
      sphere(head,ink,.137*side,.0,.313,.051,.072,.044);
      sphere(head,skin,.323*side,-.04,0,.12,.17,.12);
      box(body,ink,.187*side,.02,.28,.26,.24,.63);
      box(body,ink,.187*side,-.2,.51,.21,.6,.22);
      sphere(body,shirt,side*.327,.446,.09,.275,.48,.29).rotation.x=-.44;
      const arm=group(body,side*.336,.285,.158);
      sphere(arm,shirt,0,.02,.18,.218,.204,.5);
      sphere(arm,skin,0,.021,.449,.186,.16,.206);
      arm.rotation.y=-side*.32;
      hands.push(arm);
    }
    people.push({body,head,hands,typing,phase:2.1*i});
    tag(room,a.name,x,2.53,z,typing?'#2f6955':a.status==='Blocked'?'#9c4834':'#705b49');
  }
  function rack(x,z,d){
    const m=group(room,x,0,z);
    box(m,0x394244,0,.78,0,1.14,1.56,.86);
    for(let i=0;i<4;i++){
      box(m,0x566367,0,.24+.35*i,.452,1,.265,.06);
      box(m,0x242b2c,-.12,.24+.35*i,.49,.59,.08,.04);
      sphere(m,d.busy?0x9fe681:0xf5c777,.365,.24+.35*i,.49,.09,.09,.06);
    }
    tag(room,(d.host||d.name)+' · '+d.kind.toUpperCase(),x,1.89,z,d.busy?'#8a502a':'#444948');
  }
  let width=10,depth=7;
  function update(data){
    if(room){
      room.traverse(o=>{if(o.isSprite){o.material.map.dispose();o.material.dispose()}});
      scene.remove(room);
    }
    room=group(scene,0,0,0);people=[];
    const cols=Math.max(2,Math.ceil(Math.sqrt(data.agents.length)));
    const rows=Math.max(1,Math.ceil(data.agents.length/cols));
    width=Math.max(9,cols*2.8+1.9,data.devices.length*2.35+3.3);
    depth=rows*2.85+2.35;
    const back=-depth/2,left=-width/2;
    box(room,0xa7724b,0,-.18,0,width+.14,.3,depth+.14);
    for(let j=0;j<Math.ceil(depth/.48);j++){
      const step=depth/Math.ceil(depth/.48);
      box(room,[0xd7a36f,0xd19a64,0xd9a772][j%3],0,-.028,back+step*(j+.5),width,.05,step-.012);
    }
    box(room,0xf2d6ad,0,1.82,back,width,.16+3.5,.14);
    box(room,0xba7954,0,3.69,back,width+.14,.12,.21);
    box(room,0xbb7950,0,.13,back+.08,width,.26,.08);
    const win=left+2.85;
    box(room,0x915431,win,2.18,back+.09,3.75,2.21,.1);
    box(room,0xabdbdc,win,2.18,back+.15,3.55,2,.07);
    sphere(room,0xffdb82,win+.76,2.64,back+.2,.61,.61,.02);
    for(let j=0;j<7;j++)box(room,j%2?0x709796:0x91b3ad,win-1.48+j*.49,1.43,back+.21,.47,.51+(.23*j)% .56,.06);
    for(let j=-1;j<2;j++)box(room,cream,win+j*.89,2.18,back+.26,.068,2.04,.1);
    box(room,cream,win,2.18,back+.26,3.62,.07,.1);
    box(room,oak,win,1.08,back+.23,3.95,.13,.42);
    const book=width/2-1.28;
    box(room,0x8b532e,book,1.39,back+.29,1.96,2.78,.53);
    for(let k=0;k<4;k++){
      box(room,0x64402c,book,.39+k*.66,back+.56,1.76,.55,.09);
      for(let j=0;j<8;j++){
        const h=.29+((k+4)*j%5)*.045;
        box(room,[cream,sage,0xdb8b43,0x983f27,0x608893][(k+j)%5],book-.71+j*.186,.125+k*.66+h/2,back+.62,.145,h,.23);
      }
    }
    plant(book,back+.34,.5,2.78);
    plant(left+.58,back+.68,1.14);
    plant(width/2-.55,depth/2-.7,.89);
    const clock=book-1.95;
    for(const [color,r,z] of [[ink,.91,.16],[cream,.8,.23]])cyl(room,color,clock,2.67,back+z,r,.09,r).rotation.x=Math.PI/2;
    box(room,ink,clock,2.8,back+.29,.04,.27,.03);
    box(room,ink,clock+.1,2.67,back+.29,.24,.036,.03);
    box(room,0xab6042,0,.012,.78,width-1.65,.018,depth-2.36);
    box(room,0xe6bc86,0,.024,.78,width-1.88,.013,depth-2.59);
    box(room,0xc6734d,0,.034,.78,width-2.04,.01,depth-2.75);
    data.devices.forEach((v,i)=>rack((i-(data.devices.length-1)/2)*2.34,back+.86,v));
    data.agents.forEach((a,i)=>{
      const row=Math.floor(i/cols),count=Math.min(cols,data.agents.length-row*cols);
      desk((i%cols-(count-1)/2)*3.24,back+3.18+row*2.85,a,i);
    });
    dirty=true;
  }
  new ResizeObserver(()=>{dirty=true}).observe(stage);
  function frame(t){
    requestAnimationFrame(frame);
    const anim=!paused&&active&&people.some(p=>p.typing);
    if(document.hidden||(!dirty&&!anim)||t-last<1000/24)return;
    last=t;
    if(dirty){
      angle=paused?yaw:angle+(yaw-angle)*.18;
      dirty=Math.abs(yaw-angle)>.002;
      const w=stage.clientWidth,h=stage.clientHeight,aspect=w/h;
      if(!w||!h)return;
      if(renderer.domElement.clientWidth!==w||renderer.domElement.clientHeight!==h||renderer.getSize(new T.Vector2()).x!==w||renderer.getSize(new T.Vector2()).y!==h)renderer.setSize(w,h,false);
      camera.position.set(16*Math.sin(angle),11,16*Math.cos(angle));camera.lookAt(0,1.42,0);
      const half=Math.max((width+depth*Math.abs(Math.sin(angle))+.7)/aspect,depth*.54+width*.2+3.65)/2;
      Object.assign(camera,{top:half,bottom:-half,left:-half*aspect,right:half*aspect});
      camera.updateProjectionMatrix();
    }
    for(const p of people){
      const on=p.typing&&active,phase=t*.009+p.phase;
      p.body.rotation.x=on?.09:-.16;
      p.head.rotation.y=on?.12*Math.sin(phase*.21):.42;
      p.head.rotation.x=on?.13+.045*Math.sin(phase):-.08;
      p.hands.forEach((hand,i)=>hand.rotation.x=on?.1+.13*Math.sin(phase*1.8+i*Math.PI):.75);
    }
    renderer.render(scene,camera);
  }
  requestAnimationFrame(frame);
  return {update,connected(value){active=value;dirty=true}};
}
