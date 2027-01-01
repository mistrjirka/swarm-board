import {agentView} from './web/details.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import {avatarStyle, assignSeats, cardPages, floorPlan, pairGuests, officeRoute} from './web/office.js';

test('ten desks and five lounge tables fit in separate groups', () => {
  for(const wide of [true,false]){
    for(const devices of [0,1,2,7]){
      const {cols,rows,centers,width,depth}=floorPlan(10,5,devices,wide);
      assert.equal(cols,wide?5:3);
      assert.equal(rows,wide?2:4);
      assert.equal(centers.length,5);
      assert.equal(new Set(centers.map(c=>c.z)).size,wide?2:3);
      for(const [i,a] of centers.entries()){
        assert.ok(Math.abs(a.x)+2.72<=width/2);
        assert.ok(a.z+1.805<=depth/2);
        for(const b of centers.slice(i+1)){
          assert.ok(Math.abs(a.x-b.x)>=5.44||Math.abs(a.z-b.z)>=3.61);
        }
      }
    }
  }
});

test('a chat partner takes the adjacent chair before an idle visitor', () => {
  const people=[{name:'Ada',quote:{target:'sol'}},{name:'Bram'},
    {name:'Ivy',quote:{target:'missing'}},{name:'Sol',quote:{target:'Ada'}}];
  assert.deepEqual(pairGuests(people).map(p=>p.name),['Ada','Sol','Bram','Ivy']);
});

test('long columns page independently and clamp when work moves', () => {
  const cards=Array.from({length:11},(_,id)=>({id,lane:'Doing'}));
  cards.push({id:11,lane:'Blocked'});
  const seen=[];
  for(let page=0;page<3;page++){
    const {columns,count,index}=cardPages(cards,page);
    assert.equal(count,3);
    assert.equal(index,page);
    assert.equal(columns[1].visible[0].id,11);
    seen.push(...columns[0].visible.map(c=>c.id));
  }
  assert.deepEqual(seen,Array.from({length:11},(_,id)=>id));
  assert.equal(cardPages(cards.slice(0,10),2).index,1);
  assert.equal(cardPages([],1).index,0);
});

test('paths to the Kanban wall clear the furniture in each row', () => {
  for(const wide of [true,false]){
    for(const desks of [3,7,10]){
      const plan=floorPlan(desks,5,4,wide);
      const starts=plan.centers.flatMap(c=>[-1,1].map(s=>({x:c.x+s*1.59,z:c.z})));
      // Clearance envelopes include the walking agent's shoulders.
      const obstacles=[
        [plan.centers,2.95,1.43,0],
        [plan.stations,1.67,1.08,.22],
        [plan.stations,1.02,1.05,-.8],
        [plan.racks,1.27,1.03,0]
      ];
      for(const seat of [...plan.stations,...starts]){
        const route=officeRoute(plan,seat,starts.includes(seat),-2.6);
        assert.equal(route.at(-1).x,-2.6);
        assert.ok(Number.isFinite(route.at(-1).length));
        for(let i=1;i<route.length;i++){
          const a=route[i-1],b=route[i];
          assert.ok(a.x===b.x||a.z===b.z);
          for(const [items,rx,rz,offset] of obstacles){
            for(const o of items){
              const nearX=Math.max(Math.min(a.x,b.x),Math.min(o.x,Math.max(a.x,b.x)));
              const nearZ=Math.max(Math.min(a.z,b.z),Math.min(o.z+offset,Math.max(a.z,b.z)));
              assert.ok(Math.abs(nearX-o.x)>=rx||Math.abs(nearZ-o.z-offset)>=rz);
            }
          }
        }
      }
    }
  }
});

test('each agent keeps a distinct outfit when guests and workers swap places', () => {
  const agents=Array.from({length:24},(_,i)=>({name:'Agent '+i}));
  const first=assignSeats([],agents);
  const moved=assignSeats(first,agents.slice().reverse());
  assert.deepEqual(moved,first);
  const outfits=moved.map((_,i)=>avatarStyle(i));
  assert.equal(new Set(outfits.slice(0,12).map(a=>a.shirt)).size,12);
  assert.equal(new Set(outfits.map(a=>[a.shirt,a.hat,a.cut].join())).size,24);
});

test('conversation, reading and device activity can coexist',()=>{
  const agent={name:'Lee',status:'Quiet',chatting:true,quote:{text:'status'}};
  const work={id:1,state:'working'};
  const d={name:'lab/npu',signal:'loaded',bookings:[{work:1}]};
  const view=agentView(agent,[work],[d]);
  assert.equal(view.mode,'monitoring');
  assert.equal(view.quote.text,'status');
  const reading=agentView({...agent,action:'reading'},[work],[d]);
  assert.equal(reading.mode,'reading');
  assert.equal(reading.phase,'monitoring');
  assert.equal(agentView(agent,[work],[{...d,signal:'reserved'}]).mode,'reserved');
  assert.equal(agentView(agent,[work],[]).mode,'quiet');
  assert.equal(agentView(agent,[{...work,stage:'scoring'}],[]).mode,'scoring');
  assert.equal(agentView(agent,[{...work,stage:'waiting',device:d.name}],[]).title,'Waiting · lab/npu');
  assert.equal(agentView(agent,[],[]).mode,'talking');
  assert.equal(agentView({status:'Idle'},[],[d]).mode,'coffee');
});
