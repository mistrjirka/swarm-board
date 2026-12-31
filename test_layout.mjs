import test from 'node:test';
import assert from 'node:assert/strict';
import {cardPages, floorPlan, pairGuests} from './web/office.js';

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
