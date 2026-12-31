import * as T from './vendor/three.module.min.js';

let database;
function openStore(){
  return database??=new Promise((resolve,reject)=>{
    const req=indexedDB.open('swarm-board-skins',1);
    req.onupgradeneeded=()=>req.result.createObjectStore('agents');
    req.onerror=()=>reject(req.error);
    req.onsuccess=()=>resolve(req.result);
  });
}

async function record(name,value){
  const db=await openStore();
  return new Promise((resolve,reject)=>{
    const tx=db.transaction('agents',value===undefined?'readonly':'readwrite');
    const store=tx.objectStore('agents');
    const req=value===undefined?store.get(name):value?store.put(value,name):store.delete(name);
    tx.oncomplete=()=>resolve(req.result);
    tx.onabort=()=>reject(tx.error);
  });
}

function dispose(skin){
  if(!skin)return;
  skin.root.removeFromParent();
  skin.mixer.stopAllAction();
  const textures=new Set();
  skin.root.traverse(o=>{
    o.geometry?.dispose();
    o.skeleton?.dispose();
    for(const m of [o.material].flat()){
      if(!m)continue;
      for(const v of Object.values(m))if(v?.isTexture)textures.add(v);
      m.dispose();
    }
  });
  for(const texture of textures){
    texture.dispose();
    texture.image?.close?.();
  }
}

async function decode({file,part}){
  if(file.size>10*1024*1024)throw Error('Choose a file under 10 MiB.');
  const bytes=await file.arrayBuffer();
  if(new TextDecoder().decode(bytes.slice(0,4))!=='glTF')throw Error('Choose a binary .glb model.');
  const {GLTFLoader}=await import('./vendor/GLTFLoader.min.js');
  const manager=new T.LoadingManager();
  manager.setURLModifier(url=>{
    if(!url.startsWith('blob:'))throw Error('Embed all textures and buffers in the GLB.');
    return url;
  });
  const {scene,animations}=await new GLTFLoader(manager).parseAsync(bytes,'');
  const root=new T.Group();
  root.add(scene);
  scene.traverse(o=>{
    if(o.isLight)o.visible=false;
    if(o.isMesh)o.castShadow=true;
  });
  const bounds=new T.Box3().setFromObject(scene,true);
  const size=bounds.getSize(new T.Vector3());
  const extent=Math.max(size.x,size.y,size.z);
  const skin={root,part,mixer:new T.AnimationMixer(scene),clips:new Map(),file:file.name};
  if(!Number.isFinite(extent)||!extent){
    dispose(skin);
    throw Error('The model has no visible geometry.');
  }
  scene.position.sub(bounds.getCenter(new T.Vector3()));
  if(part==='body')scene.position.y+=size.y/2;
  root.scale.setScalar((part==='head'?.78:2.22)/extent);
  for(const clip of animations)skin.clips.set(clip.name.toLowerCase(),clip);
  return skin;
}

export function animateSkin(person,state,seconds){
  const skin=person.skin;
  if(!skin)return;
  if(skin.part==='body')skin.root.position.y=state==='walk'?-.84:-.64;
  const clip=skin.clips.get(state)??skin.clips.get('idle');
  if(clip!==skin.clip){
    skin.mixer.stopAllAction();
    if(clip)skin.mixer.clipAction(clip).play();
    skin.clip=clip;
  }
  if(clip)skin.mixer.update(seconds);
}

export function skinPicker(redraw){
  const get=id=>document.getElementById('skin-'+id);
  const dialog=document.getElementById('skin'),file=get('file'),part=get('part');
  const status=get('status'),save=get('save'),reset=get('reset');
  const entries=new Map();
  let selected,busy=false;
  function show(name){
    if(busy||dialog.open)return;
    selected=name;
    get('agent').textContent=name;
    file.value='';
    const skin=entries.get(name)?.skin;
    part.value=skin?.part??'body';
    status.textContent=skin?skin.file:'Using the default character.';
    dialog.showModal();
  }
  get('close').onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(busy)e.preventDefault()};
  async function change(value){
    busy=save.disabled=reset.disabled=get('close').disabled=true;
    status.textContent='Saving…';
    let skin;
    try{
      skin=value?await decode(value):null;
      await record(selected,value);
    }catch(error){
      dispose(skin);
      status.textContent=error.message||'Cannot save this model in this browser.';
      return;
    }finally{
      busy=save.disabled=reset.disabled=get('close').disabled=false;
    }
    const entry=entries.get(selected);
    dispose(entry?.skin);
    if(entry)entries.set(selected,{skin});
    else dispose(skin);
    dialog.close();
    redraw();
  }
  save.onclick=()=>{
    if(!file.files.length){status.textContent='Choose a GLB file first.';return}
    change({file:file.files[0],part:part.value});
  };
  reset.onclick=()=>change(null);

  // Keep one decoded model per visible agent across streamed room updates.
  async function load(name,entry){
    try{
      const data=await record(name);
      if(!data)return;
      const skin=await decode(data);
      if(entries.get(name)!==entry){dispose(skin);return}
      entry.skin=skin;
      redraw();
    }catch(error){console.warn('Cannot restore agent skin',error)}
  }
  function sync(people){
    const visible=new Set(people.map(p=>p.name));
    for(const [name,entry] of entries){
      if(visible.has(name))continue;
      dispose(entry.skin);
      entries.delete(name);
    }
    for(const p of people){
      const label=p.label.el;
      label.title=p.name+' · Right-click to change skin';
      label.oncontextmenu=e=>{e.preventDefault();show(p.name)};
      if(!entries.has(p.name)){
        const entry={};
        entries.set(p.name,entry);
        load(p.name,entry);
      }
      const skin=entries.get(p.name).skin;
      if(!skin)continue;
      p.skin=skin;
      label.dataset.skin=skin.part;
      const parent=skin.part==='head'?p.head:p.body;
      for(const child of parent.children)child.visible=false;
      if(skin.part==='body')for(const leg of p.legs??[])leg.visible=false;
      parent.add(skin.root);
    }
  }
  return {sync,show};
}
