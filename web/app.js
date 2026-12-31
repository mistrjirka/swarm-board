const get = id => document.getElementById(id);
let current, sceneKey, studio;
const sections = new Map();
const feed = new EventSource('/events');
function state(ok) {
  get('live').textContent = ok ? 'Live' : 'Disconnected · retrying';
  get('live').classList.toggle('ok',ok);
  studio?.connected(ok);
}
function clock(){
  if(!current)return;
  const time=new Date(Date.now()+current.offset*1000);
  get('clock').textContent=time.toISOString().slice(11,19)+' '+current.zone;
  studio?.setTime(time);
}
setInterval(clock,1000);
function tick(){
  for (const el of document.querySelectorAll('time[data-since]')) {
    const mins = Math.max(0,Math.floor((Date.now()/1000-Number(el.dataset.since))/60));
    el.textContent = mins ? mins+' min ago' : 'just now';
  }
}
setInterval(tick,15000);
feed.onerror = () => state(false);
feed.onmessage = event => {
  const {scene,offline,...parts} = JSON.parse(event.data);
  state(!offline);
  if (offline) return;
  for (const [id,html] of Object.entries(parts)) {
    if (sections.get(id)===html) continue;
    const target = get(id), top = target.scrollTop;
    target.innerHTML = html;
    target.scrollTop = top;
    sections.set(id,html);
  }
  tick();
  const key = JSON.stringify(scene);
  if (sceneKey!==key) {
    current=scene;
    sceneKey=key;
    studio?.update(scene);
    clock();
  }
};
import('./office.js').then(({office})=>{
  studio=office(get('stage'));
  get('hint').remove();
  studio.connected(get('live').classList.contains('ok'));
  if(current) studio.update(current);
  clock();
}).catch(()=>{
  get('hint').textContent='3D requires WebGL 2. Live activity is shown in Team.';
  document.querySelector('.controls').hidden=true;
});
