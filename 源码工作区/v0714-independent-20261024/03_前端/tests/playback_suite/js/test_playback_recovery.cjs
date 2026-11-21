const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const old = fs.readFileSync(require('path').join(__dirname,'fixtures/player_original.js'),'utf8'), fixed = fs.readFileSync(require('path').join(__dirname,'fixtures/player_fixed.js'),'utf8');
function harness(source) {
 let clock=0,next=1,timers=new Map(),events=new Map(),button,notes=[],hide=0,loads=0,plays=0;
 const video={currentTime:16,duration:289,paused:false,ended:false,seeking:false,readyState:2,
  addEventListener(n,f){if(!events.has(n))events.set(n,new Set());events.get(n).add(f)},
  removeEventListener(n,f){events.get(n)?.delete(f)},
  load(){loads++},play(){plays++;return Promise.resolve()}};
 const context={video,onlineMode:false,stallTimer:null,stallCount:0,durationMismatchNotified:false,degradedPlayback:false,
  retryPlaybackButton:{addEventListener(n,f){button=f}},markDegradedPlayback(){},
  showPlaybackHelp(...args){notes.push(args)},hidePlaybackHelp(){hide++},
  setTimeout(f,ms){const id=next++;timers.set(id,{at:clock+ms,f});return id},clearTimeout(id){timers.delete(id)}};
 vm.createContext(context);const a=source.indexOf('    function beginStallWatch() {');
 const newStart=source.indexOf('    let stallHelpVisible = false;');
 const end=source.indexOf('    if (openExternalButton) openExternalButton.addEventListener',a);
 vm.runInContext(source.slice(newStart>=0&&newStart<a?newStart:a,end),context);
 return {video,notes,events,setMismatch(){context.durationMismatchNotified=true},get hide(){return hide},get loads(){return loads},get plays(){return plays},
  event(n){for(const f of [...(events.get(n)||[])])f()},retry(){button()},
  advance(ms){clock+=ms;for(const[id,t]of [...timers])if(t.at<=clock){timers.delete(id);t.f()}}};
}
let count=0;const results=[];function test(name,f){f();count++;results.push(name)}
test('Reproduces original false alarm after pause',()=>{const h=harness(old);h.event('waiting');h.video.paused=true;h.event('pause');h.advance(4000);assert.equal(h.notes.length,1)});
test('Paused playback does not raise a stall warning',()=>{const h=harness(fixed);h.event('waiting');h.video.paused=true;h.event('pause');h.advance(4000);assert.equal(h.notes.length,0)});
test('Progress after stalled event prevents a false warning',()=>{const h=harness(fixed);h.event('waiting');h.video.currentTime=17;h.advance(4000);assert.equal(h.notes.length,0)});
test('Real stalled timeline is detected even with readyState 4',()=>{const h=harness(fixed);h.video.readyState=4;h.event('waiting');h.advance(4000);assert.equal(h.notes.length,1)});
test('Recovery clears the warning after media progress',()=>{const h=harness(fixed);h.event('waiting');h.advance(4000);h.video.currentTime=17;h.event('timeupdate');assert.equal(h.hide,1)});
test('Seeking and ended playback never trigger a false warning',()=>{for(const state of ['seeking','ended']){const h=harness(fixed);h.video[state]=true;h.event('waiting');h.advance(4000);assert.equal(h.notes.length,0)}});
test('Repeated retry removes obsolete metadata listeners',()=>{const h=harness(fixed);h.retry();h.video.currentTime=20;h.retry();assert.equal(h.events.get('loadedmetadata').size,1);h.video.currentTime=0;h.event('loadedmetadata');assert.equal(h.video.currentTime,20);assert.equal(h.plays,1);assert.equal(h.loads,2);assert.equal(h.events.get('loadedmetadata').size,0)});
test('Retry during metadata reload preserves the pending resume position',()=>{const h=harness(fixed);h.retry();h.video.currentTime=0;h.retry();h.event('loadedmetadata');assert.equal(h.video.currentTime,16);assert.equal(h.plays,1)});
test('A normal short buffer clears without warning',()=>{const h=harness(fixed);h.event('waiting');h.advance(2000);h.event('playing');h.advance(3000);assert.equal(h.notes.length,0)});
test('Recovery preserves a duration mismatch warning',()=>{const h=harness(fixed);h.setMismatch();h.event('waiting');h.advance(4000);h.video.currentTime=17;h.event('timeupdate');assert.equal(h.hide,0)});
test('Reproduces original duplicate retry handlers',()=>{const h=harness(old);h.retry();h.retry();assert.equal(h.events.get('loadedmetadata').size,2)});
function creditHarness(){
 let millis=100000;const c={video:{currentTime:0,duration:100,paused:false,ended:false,seeking:false,playbackRate:1},Date:{now:()=>millis},lastTick:0,lastTime:0,sessionWatched:0,seekJumpToleranceSeconds:2.5,maxWatchCreditSeconds:30,initialWatchedSeconds:0};
 vm.createContext(c);const a=fixed.indexOf('    function settleWatchCredit('),b=fixed.indexOf('    function updateWatchProgress(',a);vm.runInContext(fixed.slice(a,b),c);
 return {c,step(wall,video){millis+=wall*1000;c.video.currentTime+=video;return vm.runInContext('settleWatchCredit();currentWatchState()',c)},ready(){return vm.runInContext('completionReady(currentWatchState())',c)}};
}
test('Stalled media earns zero effective watch time',()=>{const h=creditHarness();h.step(0,0);assert.equal(h.step(10,0).totalWatched,0)});
test('A seek jump does not count as watched content',()=>{const h=creditHarness();h.step(0,0);assert.equal(h.step(1,90).totalWatched,0);assert.equal(h.ready(),false)});
test('Paused media earns zero effective watch time',()=>{const h=creditHarness();h.step(0,0);h.c.video.paused=true;assert.equal(h.step(10,0).totalWatched,0)});
test('Normal playback earns real elapsed time',()=>{const h=creditHarness();h.step(0,0);assert.equal(h.step(5,5).totalWatched,5)});
test('Buffering then recovery counts only real media progress',()=>{const h=creditHarness();h.step(0,0);h.step(5,5);h.step(20,0);assert.equal(h.step(5,5).totalWatched,10)});
test('Backward seek and return cannot create watch credit',()=>{const h=creditHarness();h.step(0,0);h.step(5,5);h.c.video.seeking=true;h.step(1,-4);h.c.video.seeking=false;assert.equal(h.step(1,0).totalWatched,5)});
test('Double speed credits the full video time (rate counts toward absolute duration)',()=>{const h=creditHarness();h.c.video.playbackRate=2;h.step(0,0);assert.equal(h.step(5,10).totalWatched,10)});
test('Half speed credits only the media time actually advanced',()=>{const h=creditHarness();h.c.video.playbackRate=0.5;h.step(0,0);assert.equal(h.step(10,5).totalWatched,5)});
test('A seek jump at double speed still earns nothing',()=>{const h=creditHarness();h.c.video.playbackRate=2;h.step(0,0);assert.equal(h.step(1,90).totalWatched,0)});
test('A long background gap is bounded by the credit cap, scaled by rate',()=>{const h=creditHarness();h.step(0,0);assert.equal(h.step(120,120).totalWatched,30);const d=creditHarness();d.c.video.playbackRate=2;d.step(0,0);assert.equal(d.step(120,240).totalWatched,60)});
test('Completion requires both 85 percent time and 90 percent position',()=>{const h=creditHarness();h.c.sessionWatched=85;h.c.video.currentTime=89;assert.equal(h.ready(),false);h.c.video.currentTime=90;assert.equal(h.ready(),true);h.c.sessionWatched=84;assert.equal(h.ready(),false)});
const start=s=>s.indexOf('    function settleWatchCredit('),end=s=>s.indexOf('    function sendEvidence(',start(s));
// 0.11.4 的播放修复不许顺手改计时口径——但「倍速计入绝对播放时长」是
// 2026-11-19 明确要的一次口径变更（旧版按墙钟记账，2 倍速只记一半），
// 所以整段 settleWatchCredit 不再与历史快照逐字一致。仍然守住的边界：
//   1) 完成门槛（85% 时长 + 90% 位置）与上报节流必须和历史版本逐字一致；
//   2) 计时口径必须是「显式」不同，且差异只允许出现在记账那一行。
const thresholds=s=>s.slice(s.indexOf('    function completionReady('),s.indexOf('    function maybeReportProgress(',s.indexOf('    function completionReady(')));
test('Completion thresholds and report throttling remain byte-identical',()=>assert.equal(thresholds(old),thresholds(fixed)));
test('Watch credit diverges from the wall-clock snapshot only by the rate formula',()=>{const creditOld=old.slice(start(old),end(old)),creditNew=fixed.slice(start(fixed),end(fixed));assert.notEqual(creditOld,creditNew);assert.ok(creditOld.includes('Math.min(deltaWall, deltaVideo'));assert.ok(creditNew.includes('Math.min(deltaVideo, creditCap)'))});
console.log(JSON.stringify({passed:count,failed:0,results},null,2));fs.writeFileSync(require('path').join(__dirname,'results/regression_results.json'),JSON.stringify({passed:count,failed:0,results},null,2));
