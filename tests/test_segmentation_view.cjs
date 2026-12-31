const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const code=fs.readFileSync('ui/static_tracking/app.js','utf8');
function snippet(start,end){
  const a=code.indexOf(start),b=code.indexOf(end,a);
  assert.ok(a>=0&&b>a);
  return code.slice(a,b);
}

test('segmentation flips invert screen coordinates in a zoomed, non-square view',()=>{
  const canvas={clientWidth:300,clientHeight:160,
    getBoundingClientRect:()=>({left:42,top:16,right:342,bottom:176})};
  for(const flipH of [false,true])for(const flipV of [false,true]){
    const context=vm.createContext({flipH,flipV,width:60,height:40,scale:2,cx:.4,cy:.55,$:()=>canvas});
    vm.runInContext(snippet('function canvasPoint','function setFlagMode')+
      snippet('function geometry','function paint')+
      snippet('function pixel','function clearDraft'),context);
    // 8 screen pixels per source pixel. Pixel (13,18) is centered at (66,52).
    const point=context.pixel({clientX:42+(flipH?234:66),clientY:16+(flipV?108:52)});
    assert.deepEqual(Array.from(point),[13,18]);
  }
});

test('manual flags persist once across scans and keep the review decision',()=>{
  const flagged={index:1,box:[0,0,10,8],kind:'Manual flag',points:[],flagged:true,skipped:true};
  const context=vm.createContext({events:[]});
  vm.runInContext(snippet('function keyOf','// The browser keeps'),context);
  context.restoreDecisions([flagged]);
  const first=context.events;
  context.events=[];
  context.restoreDecisions(first);
  assert.equal(context.events.length,1);
  assert.ok(context.events[0].skipped);
  assert.equal(context.events[0].flagged,true);
});

test('mixed edge regions, divisions and flags take priority over isolated small signals',()=>{
  const context=vm.createContext({});
  vm.runInContext(snippet('let contexts=new Map()', 'const filters=')+
    'this.setContext=(event,value)=>contexts.set(event,value);',context);
  const small={action:'spot'};
  assert.equal(context.priority(small),3);
  context.setContext(small,'mixed');
  assert.equal(context.priority(small),1);
  assert.equal(context.priority({kind:'Possible division'}),1);
  assert.equal(context.priority({flagged:true}),1);
});
