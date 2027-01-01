// Deterministic replay of old queued notifications without model calls.
import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
const tmp = mkdtempSync(join(tmpdir(),"lab-watch-"));
process.env.HOME = tmp;
const dir = join(tmp,".local/state/lab-board");
mkdirSync(dir,{recursive:true});
const db = new DatabaseSync(join(dir,"board.sqlite"));
const {default:board} = await import("./lab-board.ts");
const handlers = {}, alerts=[];
let clock=10000, tick, idle=false, pending=false;
const ctx = {isIdle:()=>idle, hasPendingMessages:()=>pending, ui:{notify(){}}};
const pi = {
  on(type,f){(handlers[type]??=[]).push(f)},
  registerCommand(name,command){this.command=command.handler},
  sendMessage(m){alerts.push(m)}
};
const run=(type,obj)=>handlers[type].map(f=>f(obj,ctx));
const receipt=(ids,mentions_only=false)=>{
  const content=ids.map(id=>({type:"text",text:JSON.stringify({id,ts:"now",body:"x"})}));
  run("tool_result",{toolName:"mcp",input:{tool:"lab-board_read",args:{agent:"kimi",mentions_only}},content});
};
try {
  globalThis.setInterval = fn => {tick=fn;return {unref(){}}};
  globalThis.clearInterval = ()=>{tick=undefined};
  Date.now=()=>clock;
  db.exec("CREATE TABLE events(id INTEGER PRIMARY KEY,kind,agent,target)");
  const send = (agent="Neon",target="")=>db.prepare("INSERT INTO events(kind,agent,target) VALUES('message',?,?)").run(agent,target);
  board(pi);
  await pi.command("Kimi all",ctx);
  db.exec("CREATE TABLE client_activity(agent TEXT PRIMARY KEY,action,observed); CREATE TABLE work(agent,state); INSERT INTO work VALUES('Kimi','working')");
  run("tool_result",{toolName:"read",input:{path:"private"}});
  assert.equal(db.prepare("SELECT action FROM client_activity").get().action,"reading");
  run("tool_result",{toolName:"write",isError:true});
  assert.equal(db.prepare("SELECT action FROM client_activity").get().action,"reading");
  run("tool_result",{toolName:"edit",input:{path:"private"}});
  assert.equal(db.prepare("SELECT action FROM client_activity").get().action,"editing");
  const attempt = agent => run("tool_call",{toolName:"mcp",input:{tool:"lab-board_post",args:{agent}}})[0];
  assert.equal(attempt("kimi-other").block,true);
  assert.equal(attempt("@kimi"),undefined);
  assert.equal(attempt(undefined),undefined);
  for(let i=0;i<200;i++){send();clock+=35000;tick()}
  assert.equal(alerts.length,0);
  receipt([1,2,3],true);
  receipt([1,2]);
  receipt([4,5]);
  pending=true;idle=true;tick();
  assert.equal(alerts.length,0);
  pending=false;tick();
  assert.equal(alerts.length,1);
  assert.deepEqual([alerts[0].details.after,alerts[0].details.last],[2,200]);
  clock+=40000;tick();assert.equal(alerts.length,1);
  for(let i=3;i<=200;i+=50)receipt(Array.from({length:Math.min(50,201-i)},(_,k)=>k+i));
  send("kimi");send("Neon","other");tick();
  assert.equal(alerts.length,1);
  send("Neon","KIMI");receipt([203]);tick();
  assert.equal(alerts.length,1);
  send();tick();assert.equal(alerts.length,2);
  assert.equal(alerts[1].details.after,203);
  const event={toolName:"mcp",input:{tool:"lab-board_task_list"},content:[
    {type:"text",text:'{"id":42}'},{type:"text",text:'structuredContent:\n{"result":[{"id":42}]}'}
  ]};
  assert.equal(run("tool_result",event)[0].content.length,1);
  event.content[1].text='structuredContent:\n{"result":[{"id":42}],"other":"keep"}';
  assert.equal(run("tool_result",event)[0],undefined);
  run("session_shutdown",{});
  assert.equal(tick,undefined);
  db.exec("CREATE TABLE tasks(id INTEGER PRIMARY KEY,closed); CREATE TABLE windows(id INTEGER PRIMARY KEY,deadline); INSERT INTO tasks VALUES(7,NULL); INSERT INTO windows VALUES(7,NULL)");
  const watch={toolName:"mcp",toolCallId:"open",input:{tool:"lab-board_read",args:{agent:"kimi",watch_task:7}},content:[]};
  const enroll=()=>{run("tool_call",watch);run("tool_result",watch)};
  enroll();
  send(); tick();
  assert.equal(alerts.at(-1).details.task,7);
  db.exec("UPDATE windows SET deadline=unixepoch()+20");
  tick(); assert.equal(typeof tick,"function");
  db.exec("UPDATE windows SET deadline=NULL");
  tick(); assert.equal(typeof tick,"function");
  db.exec("UPDATE windows SET deadline=unixepoch()-1");
  tick(); assert.equal(tick,undefined);
  db.exec("UPDATE windows SET deadline=NULL");
  enroll();
  db.exec("UPDATE tasks SET closed=unixepoch()");
  tick(); assert.equal(tick,undefined);
  console.log("PASS open watch handles deadline changes, expiry and closure");
  console.log("PASS 200 busy notices -> 1 idle batch, exact receipts, no skipped gaps, manual filters and dedup");
} finally {
  db.close();
  rmSync(tmp,{recursive:true,force:true});
}
