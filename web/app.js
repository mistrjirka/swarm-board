import {inspector} from './details.js';
const get=id=>document.getElementById(id);
let current,sceneKey,studio,selected;
const feed=new EventSource('/events');
function state(ok){
  get('live').textContent=ok?'Live':'Reconnecting';
  get('live').classList.toggle('ok',ok);
  studio?.connected(ok);
}
function tick(){
  if(!current)return;
  const time=new Date(Date.now()+current.offset*1000);
  get('clock').textContent=time.toISOString().slice(11,19)+' '+current.zone;
  studio?.setTime(time);
  for(const el of document.querySelectorAll('time[data-since]')){
    const mins=Math.floor((Date.now()/1000-Number(el.dataset.since))/60);
    el.textContent=mins>0?mins+' min ago':'just now';
  }
}
setInterval(tick,1000);
const ui=inspector(scene=>{
  const key=JSON.stringify(scene);
  if(key!==sceneKey){
    current=scene;
    sceneKey=key;
    studio?.update(scene);
  }
  tick();
},s=>{selected=s;studio?.select(s)},name=>studio?.skin(name));
function expire(){feed.close();location.replace('/')}
feed.addEventListener('expired',expire);
feed.onerror=()=>{
  state(false);
  if(feed.readyState===EventSource.CLOSED)expire();
};
window.addEventListener('pageshow',e=>{if(e.persisted)expire()});
feed.onmessage=event=>{
  const frame=JSON.parse(event.data);
  state(!frame.offline);
  if(frame.offline)return;
  get('pending').textContent=frame.pending;
  get('receipts').innerHTML=frame.receipts;
  ui.update(frame);
};
import('./office.js').then(({office})=>{
  studio=office(get('stage'),ui.select);
  get('hint').remove();
  studio.connected(get('live').classList.contains('ok'));
  if(current){studio.update(current);studio.select(selected)}
  tick();
}).catch(error=>{
  console.error(error);
  get('hint').textContent='3D requires WebGL 2. Live activity is shown in Team.';
  document.querySelector('.controls').hidden=true;
});
