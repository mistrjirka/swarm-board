const el=id=>document.getElementById(id);
const same=(a,b)=>a?.toLowerCase()===b?.toLowerCase();
const short=(s,n)=>s.length>n?s.slice(0,n-1)+'…':s;
const when=ts=>new Date(ts*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false});
const date=ts=>new Date(ts*1000).toLocaleDateString([],{day:'numeric',month:'short'})+' '+when(ts);
const current=w=>['working','blocked'].includes(w.state);
function node(tag,text,cls){
  const n=document.createElement(tag);
  if(cls)n.className=cls;
  if(text!=null)n.textContent=text;
  return n;
}
function badge(status){return node('span',status,'badge '+status)}
function row(type,id,...contents){
  const b=node('button',null,'row');
  b.dataset.type=type;
  b.dataset.key=id;
  b.append(...contents);
  return b;
}
function text(value,limit=84){
  const n=node('span',short(value,limit));
  n.title=value;
  return n;
}
function since(ts){
  const n=node('time',date(ts));
  n.dataset.since=ts;
  n.title=date(ts);
  return n;
}
function workLabel(w){return w.expired?'Expired':w.offline?'Offline':w.state}
function workLine(w){
  const b=row('task',w.task,node('strong','W'+w.id+' · '+w.agent),badge(workLabel(w)),since(w.updated));
  b.append(node('div',w.approach,'body'));
  if(w.stage&&!w.offline&&!w.expired)b.append(node('span',w.stage+(w.device?' · '+w.device:''),'badge'));
  if(w.note)b.append(node('div',w.note,'body note'));
  return b;
}
function message(m,full=false){
  return row('message',m.id,node('strong',m.agent+' → '+(m.target||'Everyone')),
    node('time',full?date(m.updated):when(m.updated)),node('div',full?m.body:short(m.body,124),'body'));
}
// A reservation is an association, never proof that the owner launched a kernel.
export function agentView(agent, claims, devices){
  const owned=devices.filter(d=>d.bookings.some(b=>claims.some(w=>w.id===b.work)));
  const loaded=owned.some(d=>d.signal==='loaded');
  const reported=claims.find(w=>w.stage);
  const stage=reported?.stage;
  const phase=stage || (loaded?'monitoring':owned.length?'reserved':null);
  const attention=agent.action || phase ||
    (claims.some(w=>w.state==='working')?(agent.status==='Quiet'?'quiet':'assigned'):
     claims.length?'waiting':agent.chatting?'talking':'coffee');
  const labels={editing:'Editing',reading:'Reading',preparing:'Preparing',scoring:'Scoring',
    running:'Running',monitoring:'Monitoring',reserved:'Reserved',waiting:'Waiting',
    quiet:'Quiet',assigned:'On task',talking:'Talking',coffee:'Idle'};
  const label=labels[attention];
  const quote=agent.quote?{...agent.quote,text:short(agent.quote.text,32)}:null;
  return {...agent,quote,mode:attention,label,phase,devices:owned.map(d=>d.name),
    title:[label,phase&&attention!==phase?labels[phase]:null,stage==='waiting'?reported.device:null,...owned.map(d=>d.name)].filter(Boolean).join(' · ')};
}

export function inspector(onScene,onSelect,skin){
  let raw,data,selection,tab='office';
  const project=el('project'),detail=el('detail'),grid=document.querySelector('.grid');
  const matches=(type,id)=>selection?.type===type&&selection.id===String(id);
  function highlight(){
    for(const n of document.querySelectorAll('[data-type]')){
      n.classList.toggle('selected',matches(n.dataset.type,n.dataset.key));
    }
    onSelect(selection);
  }
  function select(type,id){
    selection={type,id:String(id)};
    renderDetail();
    detail.scrollTop=0;
    highlight();
    if(innerWidth<=940||detail.getBoundingClientRect().bottom<100)detail.scrollIntoView({block:'nearest'});
  }
  grid.addEventListener('click',e=>{
    const b=e.target.closest('[data-type]');
    if(b)select(b.dataset.type,b.dataset.key);
  });
  for(const button of document.querySelectorAll('[data-tab]'))button.onclick=()=>{
    tab=button.dataset.tab;
    grid.dataset.view=tab;
    for(const b of document.querySelectorAll('[data-tab]'))b.setAttribute('aria-pressed',String(b===button));
  };
  function renderDetail(){
    const {team,tasks,work,messages,devices}=data;
    const {type,id}=selection;
    const a=team.find(a=>a.name===id),t=tasks.find(t=>t.id===Number(id));
    const box=node('div');
    function heading(title,state){
      const h=node('h2',title);
      if(state)h.append(badge(state));
      box.append(h);
    }
    function criteria(task){
      box.append(node('h3','Task criteria'),node('div',task.check_result,'body criteria'));
      if(task.conclusion)box.append(node('h3','Conclusion'),node('div',task.conclusion,'body'));
    }
    function recent(list){
      box.append(node('h3','Recent messages'));
      if(!list.length)box.append(node('p','No messages in the latest 60 posts.'));
      for(const m of list.slice(0,8))box.append(message(m));
    }
    if(type==='agent'&&a){
      heading(a.name,a.status);
      const change=node('button','Change skin','change');
      change.onclick=()=>skin(a.name);
      if(a.status!=='Offline')box.append(change);
      else box.append(node('p','Offline. Claims and bookings may outlive this agent.'));
      if(a.view)box.append(node('h3',a.view.label+(a.view.chatting?' · In conversation':'')));
      for(const d of devices.filter(d=>d.bookings.some(b=>same(b.agent,a.name)))){
        box.append(row('device',d.name,d.name,badge(d.display),d.sample?d.sample.busy+'%':''));
      }
      box.append(node('h3',a.status==='Offline'?'Unreleased claims':'Current work'));
      const claims=work.filter(w=>same(w.agent,id)&&current(w)&&[...a.work,...a.blocked].includes(w.task));
      if(!claims.length)box.append(node('p','No current claim.'));
      for(const w of claims){
        const task=tasks.find(t=>t.id===w.task);
        const b=workLine(w);
        b.prepend(node('strong','T'+w.task+' · '+task.goal,'body'));
        box.append(b);
      }
      const last=node('p','Last contact · ');
      last.append(since(a.last));
      box.append(last);
      if(claims.length===1)criteria(tasks.find(t=>t.id===claims[0].task));
      else if(claims.length)box.append(node('p','Select a task to see its criteria.'));
      recent(messages.filter(m=>same(m.agent,id)||same(m.target,id)));
    }else if(type==='task'&&t){
      heading('T'+id,t.lane);
      box.append(node('strong',t.goal,'body'));
      if(t.deadline)box.append(node('p','Deadline · '+date(t.deadline)));
      criteria(t);
      box.append(node('h3','Contributors'));
      for(const w of work.filter(w=>w.task===t.id)){
        const b=workLine(w);
        if(team.some(a=>same(a.name,w.agent))){
          b.dataset.type='agent';
          b.dataset.key=team.find(a=>same(a.name,w.agent)).name;
        }else b.disabled=true;
        box.append(b);
      }
    }else if(type==='message'){
      const m=messages.find(m=>m.id===Number(id));
      if(m){
        heading('Message');
        box.append(node('p',date(m.updated)));
        for(const name of [m.agent,m.target].filter(Boolean)){
          const person=team.find(a=>same(a.name,name));
          box.append(person?row('agent',person.name,name,badge(person.status)):node('b',name));
        }
        box.append(node('div',m.body,'body criteria'));
        if(m.target)recent(messages.filter(r=>r!==m&&(
          same(r.agent,m.agent)&&same(r.target,m.target)||same(r.agent,m.target)&&same(r.target,m.agent))));
      }
    }else if(type==='device'){
      const d=devices.find(d=>d.name===id);
      if(d){
        const lock=d.lock;
        const state=d.display;
        heading(d.kind.toUpperCase(),state);
        box.append(node('strong',id),node('p',(d.host||'Unlabelled host')+' · '+d.location),
          node('h3',d.bookings.length+' / '+d.capacity+' slots reserved on the board'),
          node('p',d.sample?(d.sample.free_mib??'—')+' MiB free · '+(d.sample.busy??'—')+'% load':'No live telemetry'));
        if(d.sample)box.append(node('p','Sampled '+when(d.sample.ts)+' · load is device-wide'));
        if(d.signal==='unowned')box.append(node('p','No live booking. Process owner unknown.'));
        if(d.transfer)box.append(node('p',d.transfer.sender+' → '+d.transfer.recipient));
        if(lock){
          const label=lock.held===null?'Host lock unknown':lock.held?'Host lock held':'Host lock clear';
          box.append(node('p',label+(lock.waiting===null?'':' · '+lock.waiting+' waiting')));
        }
        for(const b of d.bookings){
          const w=work.find(w=>w.id===b.work);
          const title='W'+b.work+' · '+b.agent+(b.offline?' (offline)':'')+(b.exclusive?' · Exclusive':'')+' until '+date(b.until);
          box.append(node('p',b.workload));
          box.append(w?row('task',w.task,title):node('p',title));
        }
        for(const r of d.requests)box.append(node('p','Recent request · '+r.agent+' · W'+r.work));
        if(d.offers)box.append(node('p',d.offers+' pending transfers'));
        for(const root of d.roots)if(tasks.some(t=>t.id===root))box.append(row('task',root,'Project T'+root));
      }
    }
    if(!box.childElementCount)box.append(node('h2','Office'),node('p','Select a person, task, message or resource.'));
    const scroll=detail.scrollTop;
    detail.replaceChildren(box);
    detail.scrollTop=scroll;
  }
  function refresh(){
    const {scene,details}=raw;
    const root=Number(project.value);
    const cards=new Map(scene.cards.map(c=>[c.id,c]));
    const tasks=details.tasks.filter(t=>!root||t.root===root).map(t=>({...t,lane:cards.get(t.id)?.lane}));
    const ids=new Set(tasks.map(t=>t.id));
    const work=details.work.filter(w=>ids.has(w.task));
    const involved=new Set(work.map(w=>w.agent.toLowerCase()));
    const team=details.team.filter(a=>!root||involved.has(a.name.toLowerCase()))
      .map(a=>({...a,work:a.work.filter(id=>ids.has(id)),blocked:a.blocked.filter(id=>ids.has(id))}));
    const messages=details.messages.filter(m=>!root||involved.has(m.agent.toLowerCase())||involved.has(m.target?.toLowerCase()));
    const devices=details.devices.filter(d=>!root||!d.roots.length||d.roots.includes(root));
    data={team,tasks,work,messages,devices};
    const agents=[];
    for(const a of team){
      if(a.status==='Offline')continue;
      const actor=scene.agents.find(b=>same(b.name,a.name));
      if(!actor)continue;
      const claims=work.filter(w=>same(a.name,w.agent)&&current(w)&&[...a.work,...a.blocked].includes(w.task));
      if(root&&!claims.length&&actor.status!=='Idle'){
        a.status='Elsewhere';
        continue;
      }
      const quote=actor.quote&&team.some(b=>same(b.name,actor.quote.target))?actor.quote:null;
      const status=claims.length&&!claims.some(w=>w.state==='working')?'Blocked':actor.status;
      const view=agentView({...actor,status,quote,chatting:Boolean(quote)},claims,devices);
      a.view=view;
      agents.push(view);
    }
    const display={...scene,agents,cards:tasks.map(t=>({...cards.get(t.id),title:t.goal})),
      devices};
    if(!selection||!selection.id||selection.id==='undefined'){
      const a=agents.find(a=>a.status==='Working')||agents[0];
      selection=a?{type:'agent',id:a.name}:{type:'task',id:String(tasks[0]?.id)};
    }
    const open=tasks.filter(t=>!t.closed&&t.lane!=='Expired');
    el('metrics').replaceChildren(...['Working','Blocked','Ready'].map(s=>{
      const count=s==='Working'?agents.filter(a=>a.status===s&&a.mode!=='waiting').length:open.filter(t=>t.lane===s).length;
      const b=badge(s);b.append('  '+count);b.title=s==='Working'?'Working agents':s+' tasks';return b;
    }));
    const due=open.map(t=>t.deadline).filter(Boolean).sort((a,b)=>a-b)[0];
    el('deadline').textContent=due?'Deadline · '+date(due):'';
    const queue=el('queue');
    queue.replaceChildren();
    const header=node('div',null,'row headings');
    header.append('Task',node('span','Assignee'),node('span','State'));
    queue.append(header);
    for(const t of tasks){
      const owners=work.filter(w=>w.task===t.id&&current(w)).map(w=>w.agent+(team.some(a=>same(a.name,w.agent)&&a.status==='Offline')?' (Offline)':''));
      queue.append(row('task',t.id,text('T'+t.id+' · '+t.goal,65),text(owners.join(', ')||'—',32),badge(t.lane)));
    }
    if(!tasks.length)queue.append(node('p','No open tasks.'));
    const timeline=el('timeline');
    timeline.replaceChildren();
    if(root)timeline.append(node('p','Includes messages from project participants across the board.'));
    for(const item of [...messages,...work].sort((a,b)=>b.updated-a.updated).slice(0,80)){
      timeline.append('body' in item?message(item):row('task',item.task,node('strong','W'+item.id+' · '+item.agent+' · '+workLabel(item)),
        node('time',when(item.updated)),node('div',short(item.note||item.approach,120),'body')));
    }
    el('people').replaceChildren(...team.map(a=>row('agent',a.name,a.name,badge(a.view?.label??a.status),since(a.last))));
    el('equipment').replaceChildren(...devices.map(d=>row('device',d.name,d.name+' · '+d.location,badge(d.display),d.sample?d.sample.busy+'%':d.status)));
    if(!devices.length)el('equipment').append(node('p','No registered resources.'));
    renderDetail();
    onScene(display);
    highlight();
  }
  project.onchange=()=>{selection=null;refresh()};
  return {select,update(frame){
    raw=frame;
    const value=project.value;
    const roots=new Map(frame.details.tasks.map(t=>[t.root,t]));
    for(const t of frame.details.tasks)if(t.root===t.id)roots.set(t.id,t);
    project.replaceChildren(new Option('All projects',''),...[...roots].map(([id,t])=>new Option('T'+id+' · '+short(t.goal,38),id)));
    project.value=roots.has(Number(value))?value:'';
    refresh();
  }};
}
