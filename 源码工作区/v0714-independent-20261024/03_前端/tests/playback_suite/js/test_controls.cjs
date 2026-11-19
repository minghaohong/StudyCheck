const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
function exercise(source){
 let reads=0,writes=0,textWrites=0,ariaWrites=0,width=300,clock='',attrs={};
 const style=new Proxy({}, {set(o,k,v){writes++;o[k]=v;return true}});
 const c={video:{currentTime:20,duration:100,paused:false},playerSeek:{get clientWidth(){reads++;return width},getAttribute:k=>attrs[k],setAttribute(k,v){ariaWrites++;attrs[k]=v}},playerMarker:{style,querySelector:()=>null},playerFill:{style},playerTime:{get textContent(){return clock},set textContent(v){textWrites++;clock=v}},playerPlayIcon:null,lastPausedRendered:null,playerSeekWidth:300,lastMarkerX:''};
 vm.createContext(c);
 const a=source.indexOf('    function formatClock('), b=source.indexOf('    function seekPlayerFromPointer(',a);
 vm.runInContext(source.slice(a,b),c);
 for(let i=0;i<600;i++)vm.runInContext('syncPlayerControls()',c);
 const result={reads,writes,textWrites,ariaWrites};
 width=500;c.playerSeekWidth=500;vm.runInContext('syncPlayerControls()',c);
 assert.equal(c.playerMarker.style.left,'106.6px');
 return result;
}
const original=exercise(fs.readFileSync(require('path').join(__dirname,'fixtures/player_original.js'),'utf8'));
const fixed=exercise(fs.readFileSync(require('path').join(__dirname,'fixtures/player_fixed.js'),'utf8'));
assert.equal(original.reads,600);assert.equal(fixed.reads,0);
assert.equal(fixed.writes,2);assert.equal(fixed.textWrites,1);assert.equal(fixed.ariaWrites,1);
const results={passed:1,failed:0,description:'600 unchanged control updates and resized marker position',original,fixed};
fs.writeFileSync(require('path').join(__dirname,'results/performance_results.json'),JSON.stringify(results,null,2));console.log(JSON.stringify(results,null,2));
